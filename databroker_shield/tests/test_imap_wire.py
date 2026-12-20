"""Tests for parsing the IMAP responses the scan uses, shaped as imaplib returns them."""

import base64
import re
import unittest
from datetime import UTC, datetime

from databroker_shield.imap_wire import (
    SEARCH_KEYS,
    SEARCH_LIMIT,
    CandidateParseError,
    Folder,
    Mail,
    Part,
    candidate_searches,
    choose_folders,
    dsn_parts,
    parse_dsn,
    parse_fetch,
    parse_fetch_items,
    parse_from,
    parse_head,
    parse_internaldate,
    parse_list,
    parse_search,
    read_text,
    text_part,
)
from databroker_shield.matching import FolderRole, Sender
from databroker_shield.replies import Dsn

GMAIL_LIST = [
    b'(\\HasNoChildren) "/" "INBOX"',
    b'(\\HasChildren \\Noselect) "/" "[Gmail]"',
    b'(\\All \\HasNoChildren) "/" "[Gmail]/All Mail"',
    b'(\\HasNoChildren \\Junk) "/" "[Gmail]/Spam"',
    b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Sent Mail"',
    b'(\\HasNoChildren \\Trash) "/" "[Gmail]/Trash"',
]
DATE = b'INTERNALDATE "17-Dec-2026 09:00:00 +0100"'
HEADER = b'From: "Name" <a@Sub.Example.COM>\r\n\r\n'


def _folder(token: bytes, *flags: str) -> Folder:
    return Folder(token=token, flags=frozenset(flags))


class ListTest(unittest.TestCase):
    def test_gmail_folders_keep_their_raw_tokens_and_lowercased_flags(self) -> None:
        folders = parse_list(GMAIL_LIST)

        self.assertEqual(folders[2], _folder(b'"[Gmail]/All Mail"', "\\all", "\\hasnochildren"))
        self.assertEqual(len(folders), 6)

    def test_gmail_roles_are_all_mail_and_spam(self) -> None:
        roles = choose_folders(parse_list(GMAIL_LIST))

        self.assertEqual(
            {role: folder.token for role, folder in roles.items()},
            {FolderRole.MAIN: b'"[Gmail]/All Mail"', FolderRole.JUNK: b'"[Gmail]/Spam"'},
        )
        self.assertEqual(list(roles), [FolderRole.MAIN, FolderRole.JUNK])

    def test_without_special_use_flags_inbox_is_main_and_there_is_no_junk(self) -> None:
        folders = parse_list([b'(\\HasNoChildren) "/" Archive', b'(\\HasNoChildren) "/" inbox'])

        self.assertEqual(
            choose_folders(folders), {FolderRole.MAIN: _folder(b"inbox", "\\hasnochildren")}
        )

    def test_quoted_inbox_is_found_and_no_inbox_means_no_main(self) -> None:
        self.assertEqual(
            choose_folders(parse_list([b'() "." "INBOX"'])),
            {FolderRole.MAIN: _folder(b'"INBOX"')},
        )
        self.assertEqual(choose_folders(parse_list([b'() "/" Archive'])), {})

    def test_literal_name_is_kept_byte_for_byte_and_quoted_for_sending(self) -> None:
        data = [(b'(\\Junk) "/" {18}', b'Spam "quoted" n\\me'), b"", b'() "/" INBOX']

        folders = parse_list(data)

        self.assertEqual(folders[0], _folder(b'"Spam \\"quoted\\" n\\\\me"', "\\junk"))
        self.assertEqual(folders[1], _folder(b"INBOX"))

    def test_modified_utf7_name_is_kept_byte_for_byte(self) -> None:
        [folder] = parse_list([b'(\\Junk) "/" "&AMQ-rger"'])

        self.assertEqual(folder.token, b'"&AMQ-rger"')

    def test_flag_with_a_non_ascii_byte_does_not_raise(self) -> None:
        [folder] = parse_list([b'(\\All \\X\xff) "/" Mail'])

        self.assertEqual(folder.flags, frozenset({"\\all", "\\x\ufffd"}))

    def test_nil_delimiter_and_unreadable_lines_are_handled(self) -> None:
        folders = parse_list([b"() NIL Flat", b"garbage", None, b'(\\Junk) "/"'])

        self.assertEqual(folders, (_folder(b"Flat"),))


class SearchTest(unittest.TestCase):
    def test_uids_are_read_in_order(self) -> None:
        self.assertEqual(parse_search([b"5 9 12"]), (5, 9, 12))

    def test_empty_search_gives_no_uid(self) -> None:
        for data in ([b""], [None], []):
            with self.subTest(data=data):
                self.assertEqual(parse_search(data), ())


class FetchTest(unittest.TestCase):
    def test_uid_and_date_before_the_literal(self) -> None:
        data = [(b"1 (UID 5 " + DATE + b" BODY[HEADER.FIELDS (FROM)] {37}", HEADER), b")"]

        batch = parse_fetch(data)

        self.assertEqual(
            batch.mails,
            (
                Mail(
                    uid=5,
                    received=datetime(2026, 12, 17, 8, 0, tzinfo=UTC),
                    sender=Sender(local="a", domain="sub.example.com"),
                ),
            ),
        )
        self.assertEqual(batch.skipped, 0)

    def test_uid_and_date_after_the_literal_parse_the_same(self) -> None:
        before = [(b"1 (UID 5 " + DATE + b" BODY[HEADER.FIELDS (FROM)] {37}", HEADER), b")"]
        after = [(b"1 (BODY[HEADER.FIELDS (FROM)] {37}", HEADER), b" UID 5 " + DATE + b")"]

        self.assertEqual(parse_fetch(after), parse_fetch(before))

    def test_unsolicited_flag_update_is_dropped_and_not_counted(self) -> None:
        data = [
            (b"1 (UID 5 " + DATE + b" BODY[HEADER.FIELDS (FROM)] {37}", HEADER),
            b")",
            b"1 (FLAGS (\\Seen))",
            (b"2 (BODY[HEADER.FIELDS (FROM)] {37}", HEADER),
            b" UID 6 " + DATE + b")",
            b"2 (FLAGS (\\Seen))",
        ]

        batch = parse_fetch(data)

        self.assertEqual([mail.uid for mail in batch.mails], [5, 6])
        self.assertEqual(batch.skipped, 0)

    def test_unreadable_sender_or_date_is_skipped_and_counted(self) -> None:
        data = [
            (b"1 (UID 5 " + DATE + b" BODY[HEADER.FIELDS (FROM)] {9}", b"From: \r\n\r\n"),
            b")",
            (b'2 (UID 6 INTERNALDATE "31-Feb-2026 09:00:00 +0100" BODY[] {37}', HEADER),
            b")",
            b"3 (UID 7 " + DATE + b")",
            (b"5 (UID 9 BODY[HEADER.FIELDS (FROM)] {37}", HEADER),
            b")",
            (b"4 (UID 8 " + DATE + b" BODY[HEADER.FIELDS (FROM)] {37}", HEADER),
            b")",
        ]

        batch = parse_fetch(data)

        self.assertEqual([mail.uid for mail in batch.mails], [8])
        self.assertEqual(batch.skipped, 4)

    def test_stray_trailer_before_any_message_is_ignored(self) -> None:
        data = [b")", (b"1 (UID 5 " + DATE + b" BODY[HEADER.FIELDS (FROM)] {37}", HEADER), b")"]

        self.assertEqual([mail.uid for mail in parse_fetch(data).mails], [5])

    def test_nothing_in_the_answer_gives_an_empty_batch(self) -> None:
        batch = parse_fetch([None])

        self.assertEqual((batch.mails, batch.skipped), ((), 0))


class InternalDateTest(unittest.TestCase):
    def test_offset_is_converted_to_utc(self) -> None:
        self.assertIs(parse_internaldate(b"17-Dec-2026 09:00:00 +0100").tzinfo, UTC)
        self.assertEqual(
            parse_internaldate(b"17-Dec-2026 09:00:00 +0100"),
            datetime(2026, 12, 17, 8, 0, tzinfo=UTC),
        )
        self.assertEqual(
            parse_internaldate(b"31-Dec-2026 23:30:15 -0545"),
            datetime(2027, 1, 1, 5, 15, 15, tzinfo=UTC),
        )

    def test_space_padded_day_parses(self) -> None:
        self.assertEqual(
            parse_internaldate(b" 7-Dec-2026 09:00:00 +0100"),
            datetime(2026, 12, 7, 8, 0, tzinfo=UTC),
        )

    def test_every_month_name_is_known(self) -> None:
        names = (b"Jan", b"Feb", b"Mar", b"Apr", b"May", b"Jun")
        names += (b"Jul", b"Aug", b"Sep", b"Oct", b"Nov", b"Dec")
        for month, name in enumerate(names, start=1):
            with self.subTest(name=name):
                parsed = parse_internaldate(b"01-" + name + b"-2026 00:00:00 +0000")
                self.assertEqual(parsed, datetime(2026, month, 1, tzinfo=UTC))

    def test_malformed_dates_give_none(self) -> None:
        for text in (
            b"",
            b"17-Dez-2026 09:00:00 +0100",
            b"31-Feb-2026 09:00:00 +0100",
            b"17-Dec-2026 25:00:00 +0100",
            b"17-Dec-2026 09:00:00 +2400",
            b"17-Dec-2026 09:00:00",
            b"17-Dec-2026 09:00:00 +0100 trailing",
            b"x17-Dec-2026 09:00:00 +0100",
            b"01-Jan-0001 00:30:00 +0100",
            b"31-Dec-9999 23:30:00 -0100",
        ):
            with self.subTest(text=text):
                self.assertIsNone(parse_internaldate(text))


class FromTest(unittest.TestCase):
    def test_display_name_and_case_are_dropped(self) -> None:
        self.assertEqual(
            parse_from(b'From: "Name" <a@Sub.Example.COM>\r\n\r\n'),
            Sender(local="a", domain="sub.example.com"),
        )

    def test_encoded_word_display_name_parses(self) -> None:
        self.assertEqual(
            parse_from(b"From: =?utf-8?q?J=C3=BCrgen?= <news@shop.example>\r\n\r\n"),
            Sender(local="news", domain="shop.example"),
        )

    def test_folded_header_parses(self) -> None:
        self.assertEqual(
            parse_from(b'From: "A long name"\r\n <news@shop.example>\r\n\r\n'),
            Sender(local="news", domain="shop.example"),
        )

    def test_raw_utf8_header_parses_or_gives_none_without_raising(self) -> None:
        self.assertEqual(
            parse_from("From: Jürgen <news@bücher.example>\r\n\r\n".encode()),
            Sender(local="news", domain="xn--bcher-kva.example"),
        )
        self.assertIsNone(parse_from(b"From: J\xfcrgen <news@b\xfccher.example>\r\n\r\n"))

    def test_unreadable_senders_give_none(self) -> None:
        for header in (
            b"",
            b"From: \r\n\r\n",
            b"From: a@x.example, b@y.example\r\n\r\n",
            b"From: alice@evil.test <bob@broker.test>\r\n\r\n",
            b"From: a@x.example\r\nFrom: b@y.example\r\n\r\n",
            b"From: <a@x\x1bc.example.com>\r\n\r\n",
            "From: <a@ü.xn--zz>\r\n\r\n".encode(),
            b"From: undisclosed-recipients:;\r\n\r\n",
            b"From: bob@broker.test (alice\r\n\r\n",
            b"Subject: no sender\r\n\r\n",
        ):
            with self.subTest(header=header):
                self.assertIsNone(parse_from(header))


LETTER_SENT = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
_BASE32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
# Gmail-shaped recorded answers. The header literal comes first, the structure after it.
HEAD_ITEM = (
    b"BODY[HEADER.FIELDS (FROM MESSAGE-ID IN-REPLY-TO REFERENCES SUBJECT AUTO-SUBMITTED"
    b" PRECEDENCE LIST-UNSUBSCRIBE CONTENT-TYPE)]"
)
REPLY_HEADER = (
    b"From: Privacy Team <privacy@broker.example>\r\n"
    b"Subject: =?UTF-8?Q?Re:_Auskunftsersuchen_[DBS-ABCDEFGHJK]_gel=C3=B6scht?=\r\n"
    b"Message-ID: <reply-1@broker.example>\r\n"
    b"In-Reply-To: <original-1@mail.example.org>\r\n"
    b"References: <older@broker.example>\r\n <original-1@mail.example.org>\r\n"
    b"Auto-Submitted: auto-replied\r\n"
    b"Precedence: bulk\r\n"
    b"List-Unsubscribe: <mailto:leave@broker.example>\r\n\r\n"
)
ALTERNATIVE = (
    b'(("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "QUOTED-PRINTABLE" 1532 31 NIL NIL NIL NIL)'
    b'("TEXT" "HTML" ("CHARSET" "UTF-8") NIL NIL "QUOTED-PRINTABLE" 6210 124 NIL NIL NIL NIL)'
    b' "ALTERNATIVE" ("BOUNDARY" "000000000000a1b2c3") NIL NIL NIL)'
)
WITH_ATTACHMENT = (
    b'(("TEXT" "PLAIN" ("CHARSET" "ISO-8859-1") NIL NIL "7BIT" 20 1 NIL'
    b' ("ATTACHMENT" ("FILENAME" "notes (1).txt")) NIL NIL)'
    b'("TEXT" "HTML" ("CHARSET" "UTF-8") NIL NIL "BASE64" 900 12 NIL ("INLINE" NIL) NIL NIL)'
    b'("MESSAGE" "RFC822" NIL NIL NIL "7BIT" 400'
    b" (NIL NIL NIL NIL NIL NIL NIL NIL NIL NIL)"
    b' ("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "7BIT" 100 3 NIL NIL NIL NIL) 9 NIL NIL NIL NIL)'
    b' "MIXED" ("BOUNDARY" "b1") NIL NIL NIL)'
)
DSN_HEADERS = (
    b'(("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "7BIT" 512 12 NIL NIL NIL NIL)'
    b'("MESSAGE" "DELIVERY-STATUS" NIL NIL NIL "7BIT" 330 NIL NIL NIL NIL)'
    b'("TEXT" "RFC822-HEADERS" ("CHARSET" "UTF-8") NIL NIL "7BIT" 420 10 NIL NIL NIL NIL)'
    b' "REPORT" ("REPORT-TYPE" "delivery-status" "BOUNDARY" "000000000000d5n1") NIL NIL NIL)'
)
DSN_MESSAGE = (
    b'(("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "7BIT" 512 12 NIL NIL NIL NIL)'
    b'("MESSAGE" "DELIVERY-STATUS" NIL NIL NIL "QUOTED-PRINTABLE" 330 NIL NIL NIL NIL)'
    b'("MESSAGE" "RFC822" NIL NIL NIL "7BIT" 2400 (NIL NIL NIL NIL NIL NIL NIL NIL NIL NIL)'
    b' ("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "QUOTED-PRINTABLE" 1900 40 NIL NIL NIL NIL)'
    b" 52 NIL NIL NIL NIL)"
    b' "REPORT" ("REPORT-TYPE" "delivery-status" "BOUNDARY" "b2") NIL NIL NIL)'
)
DELIVERY_STATUS = (
    b"Reporting-MTA: dns; mx.mail.example.org\r\n"
    b"Arrival-Date: Tue, 01 Dec 2026 10:00:05 -0800 (PST)\r\n\r\n"
    b"Final-Recipient: rfc822; privacy@broker.example\r\n"
    b"Action: failed\r\n"
    b"Status: 5.1.1\r\n"
    b"Remote-MTA: dns; mx.broker.example. (192.0.2.7, the server for\r\n"
    b" the domain broker.example.)\r\n"
    b"Diagnostic-Code: smtp; 550-5.1.1 The email account that you tried to reach\r\n"
    b" does not exist.\r\n\r\n"
    b"Final-Recipient: rfc822; copy@broker.example\r\n"
    b"Action: delayed\r\n"
    b"Status: 4.4.1\r\n"
)
# A follow-up refers to the original letter: only its own Message-ID names the bounced mail.
RETURNED_HEADERS = (
    b"From: shield@mail.example.org\r\n"
    b"To: privacy@broker.example\r\n"
    b"Subject: Reminder [DBS-ABCDEFGHJK]\r\n"
    b"Message-ID: <follow-up-1@mail.example.org>\r\n"
    b"In-Reply-To: <original-1@mail.example.org>\r\n"
    b"References: <original-1@mail.example.org>\r\n\r\n"
)


def _literal(text: bytes, literal: bytes) -> tuple[bytes, bytes]:
    return text + b" {%d}" % len(literal), literal


def _head_answer(number: int, uid: int, header: bytes, structure: bytes) -> list:
    meta = b'%d (UID %d INTERNALDATE "18-Dec-2026 10:15:00 +0100" ' % (number, uid)
    return [_literal(meta + HEAD_ITEM, header), b" BODYSTRUCTURE " + structure + b")"]


def _parts_answer(number: int, uid: int, *sections: tuple[bytes, bytes]) -> list:
    items = []
    for index, (section, data) in enumerate(sections):
        lead = b"%d (UID %d " % (number, uid) if index == 0 else b" "
        items.append(_literal(lead + b"BODY[" + section + b"]<0>", data))
    return [*items, b")"]


def _head(structure: bytes, header: bytes = REPLY_HEADER):
    [fetched] = parse_fetch_items(_head_answer(1, 41, header, structure))
    return parse_head(fetched)


def _part(section: str, mime_type: str, *, charset: str | None, encoding: str) -> Part:
    return Part(
        section=section, mime_type=mime_type, charset=charset, encoding=encoding, attachment=False
    )


def _text(data: bytes, *, charset: str | None = "utf-8", encoding: str = "7bit") -> str:
    [fetched] = parse_fetch_items(_parts_answer(1, 41, (b"1", data)))
    return read_text(fetched, _part("1", "text/plain", charset=charset, encoding=encoding))


def _keys(criteria: str) -> list[str]:
    return re.findall(r'(?:HEADER \S+|SUBJECT|BODY) "[^"]*"', criteria)


class CandidateSearchTest(unittest.TestCase):
    def test_threading_reference_and_report_searches_are_or_chains_bounded_by_since(self) -> None:
        ids = ["<a@mail.example.org>", "<b@mail.example.org>", "<c@mail.example.org>"]

        searches = candidate_searches(
            message_ids=ids, references=["ABCDEFGHJK", "KLMNPQRSTU"], since=LETTER_SENT
        )

        self.assertEqual(
            searches,
            (
                "SINCE 30-Nov-2026 OR OR OR OR OR OR OR"
                ' HEADER In-Reply-To "<a@mail.example.org>"'
                ' HEADER References "<a@mail.example.org>"'
                ' HEADER In-Reply-To "<b@mail.example.org>"'
                ' HEADER References "<b@mail.example.org>"'
                ' HEADER In-Reply-To "<c@mail.example.org>"'
                ' HEADER References "<c@mail.example.org>"'
                ' SUBJECT "DBS-ABCDEFGHJK" SUBJECT "DBS-KLMNPQRSTU"',
                'SINCE 30-Nov-2026 FROM "mailer-daemon" OR OR BODY "<a@mail.example.org>"'
                ' BODY "<b@mail.example.org>" BODY "<c@mail.example.org>"',
            ),
        )

    def test_one_key_needs_no_or_and_no_message_id_needs_no_report_search(self) -> None:
        self.assertEqual(
            candidate_searches(message_ids=[], references=["ABCDEFGHJK"], since=LETTER_SENT),
            ('SINCE 30-Nov-2026 SUBJECT "DBS-ABCDEFGHJK"',),
        )
        self.assertEqual(candidate_searches(message_ids=[], references=[], since=LETTER_SENT), ())

    def test_since_is_a_day_early_and_spelled_with_english_month_names(self) -> None:
        for sent, day in (
            (datetime(2026, 1, 1, 0, 30, tzinfo=UTC), "31-Dec-2025"),
            (datetime(2026, 3, 10, 23, 0, tzinfo=UTC), "9-Mar-2026"),
            (datetime(2026, 5, 2, 12, 0, tzinfo=UTC), "1-May-2026"),
        ):
            with self.subTest(day=day):
                [search] = candidate_searches(message_ids=[], references=["ABCDEFGHJK"], since=sent)
                self.assertTrue(search.startswith(f"SINCE {day} SUBJECT"))

    def test_twelve_hundred_letters_are_split_into_chunks_under_both_limits(self) -> None:
        ids = [f"<{index:026d}@mail.example.org>" for index in range(1200)]
        references = [
            "".join(_BASE32[(index >> (5 * shift)) & 31] for shift in range(10))
            for index in range(1200)
        ]

        searches = candidate_searches(message_ids=ids, references=references, since=LETTER_SENT)

        self.assertGreater(len(searches), 10)
        keys = []
        for criteria in searches:
            # RFC 7162 section 4: a command line of about 8192 octets, tag and CRLF included.
            self.assertLessEqual(len(criteria), SEARCH_LIMIT)
            self.assertLessEqual(len(f"Z9999 UID SEARCH {criteria}\r\n"), 8192)
            self.assertTrue(criteria.startswith("SINCE 30-Nov-2026 "))
            chunk = _keys(criteria)
            self.assertLessEqual(len(chunk), SEARCH_KEYS)
            self.assertEqual(criteria.split().count("OR"), len(chunk) - 1)
            keys += chunk
        self.assertEqual(len(keys), len(set(keys)))
        expected = {
            f'HEADER {name} "{id_}"' for id_ in ids for name in ("In-Reply-To", "References")
        }
        expected |= {f'SUBJECT "DBS-{reference}"' for reference in references}
        expected |= {f'BODY "{id_}"' for id_ in ids}
        self.assertEqual(set(keys), expected)
        reports = [criteria for criteria in searches if "BODY" in criteria]
        self.assertTrue(all('SINCE 30-Nov-2026 FROM "mailer-daemon" ' in c for c in reports))
        self.assertTrue(all("HEADER" not in c and "SUBJECT" not in c for c in reports))

    def test_a_value_that_could_break_out_of_its_quotes_is_refused(self) -> None:
        for message_id in (
            '<a"b@mail.example.org>',
            "<a\\b@mail.example.org>",
            "<a@mail.example.org>\r\nA1 STORE",
            "<a b@mail.example.org>",
            "<ä@mail.example.org>",
            "a@mail.example.org",
            "<a@mail.example.org",
            "<@mail.example.org>",
        ):
            with self.subTest(message_id=message_id), self.assertRaises(ValueError):
                candidate_searches(message_ids=[message_id], references=[], since=LETTER_SENT)
        for reference in ('ABCDEFGHJ"', "abcdefghjk", "ABCDEFGHJ", "ABCDEFGHJ\n"):
            with self.subTest(reference=reference), self.assertRaises(ValueError):
                candidate_searches(message_ids=[], references=[reference], since=LETTER_SENT)


class FetchItemsTest(unittest.TestCase):
    def test_two_messages_with_a_header_and_a_body_literal_each_parse_into_two_mails(self) -> None:
        data = [
            *_parts_answer(
                1, 41, (b"HEADER.FIELDS (SUBJECT)", b"Subject: a\r\n\r\n"), (b"1", b"one")
            ),
            b"1 (FLAGS (\\Seen))",
            *_parts_answer(
                2, 42, (b"HEADER.FIELDS (SUBJECT)", b"Subject: b\r\n\r\n"), (b"1", b"two")
            ),
        ]

        first, second = parse_fetch_items(data)

        part = _part("1", "text/plain", charset="utf-8", encoding="7bit")
        self.assertEqual((first.uid, read_text(first, part)), (41, "one"))
        self.assertEqual((second.uid, read_text(second, part)), (42, "two"))

    def test_a_literal_inside_the_structure_and_a_quoted_parenthesis_parse(self) -> None:
        structure = (
            b'(("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "7BIT" 20 1 NIL NIL NIL NIL)'
            b'("APPLICATION" "PDF" ("NAME" '
        )
        data = [
            _literal(
                b'1 (UID 41 INTERNALDATE "18-Dec-2026 10:15:00 +0100" ' + HEAD_ITEM, REPLY_HEADER
            ),
            _literal(b" BODYSTRUCTURE " + structure, b'a "b" (c).pdf'),
            b') NIL NIL "BASE64" 900 NIL NIL NIL NIL) "MIXED" ("BOUNDARY" "x)y") NIL NIL NIL))',
        ]

        [fetched] = parse_fetch_items(data)
        head = parse_head(fetched)

        self.assertEqual(
            [(part.section, part.mime_type) for part in head.structure.parts],
            [("1", "text/plain"), ("2", "application/pdf")],
        )

    def test_unsolicited_answers_and_unreadable_messages_are_dropped(self) -> None:
        data = [
            b"1 (FLAGS (\\Seen))",
            b'2 (UID 42 BODY[1]<0> "unclosed)',
            b"3 (UID 43 BODY[1]<0> NIL",
            b"4 (UID x)",
            *_parts_answer(5, 45, (b"1", b"fine")),
        ]

        self.assertEqual([fetched.uid for fetched in parse_fetch_items(data)], [45])

    def test_a_missing_section_raises_the_typed_error(self) -> None:
        [fetched] = parse_fetch_items(_parts_answer(1, 41, (b"2", b"other")))

        with self.assertRaises(CandidateParseError):
            read_text(fetched, _part("1", "text/plain", charset="utf-8", encoding="7bit"))


class HeadTest(unittest.TestCase):
    def test_reply_headers_are_read_and_the_subject_stays_out_of_the_repr(self) -> None:
        head = _head(ALTERNATIVE)

        self.assertEqual(head.uid, 41)
        self.assertEqual(head.received, datetime(2026, 12, 18, 9, 15, tzinfo=UTC))
        self.assertEqual(head.sender, Sender(local="privacy", domain="broker.example"))
        self.assertEqual(head.message_id, "<reply-1@broker.example>")
        self.assertEqual(head.in_reply_to, ("<original-1@mail.example.org>",))
        self.assertEqual(
            head.references, ("<older@broker.example>", "<original-1@mail.example.org>")
        )
        self.assertEqual(head.subject, "Re: Auskunftsersuchen [DBS-ABCDEFGHJK] gelöscht")
        self.assertEqual(
            (head.auto_submitted, head.precedence, head.list_unsubscribe),
            ("auto-replied", "bulk", True),
        )
        for content in ("Auskunft", "broker.example", "mail.example.org"):
            self.assertNotIn(content, repr(head))

    def test_absent_headers_give_none_empty_and_false(self) -> None:
        head = _head(ALTERNATIVE, b"Subject: =?x-unknown?q?a?=\r\n\r\n")

        self.assertEqual(
            (head.sender, head.message_id, head.in_reply_to, head.references),
            (None, None, (), ()),
        )
        self.assertEqual(head.subject, "=?x-unknown?q?a?=")
        self.assertEqual(
            (head.auto_submitted, head.precedence, head.list_unsubscribe), (None, None, False)
        )

    def test_a_subject_with_a_non_ascii_charset_name_stays_as_sent(self) -> None:
        subject = "=?\u00fctf-8?q?a?="

        head = _head(ALTERNATIVE, f"Subject: {subject}\r\n\r\n".encode())

        self.assertEqual(head.subject, subject)

    def test_multipart_alternative_gives_plain_then_html(self) -> None:
        """Covers the U4 structure scenario."""
        structure = _head(ALTERNATIVE).structure

        self.assertEqual(structure.mime_type, "multipart/alternative")
        self.assertEqual(
            structure.parts,
            (
                _part("1", "text/plain", charset="UTF-8", encoding="quoted-printable"),
                _part("2", "text/html", charset="UTF-8", encoding="quoted-printable"),
            ),
        )
        self.assertEqual(text_part(structure), structure.parts[0])
        self.assertIsNone(dsn_parts(structure))

    def test_attachments_and_an_attached_mail_are_never_the_text_part(self) -> None:
        structure = _head(WITH_ATTACHMENT).structure

        self.assertEqual(
            [(part.section, part.mime_type, part.attachment) for part in structure.parts],
            [("1", "text/plain", True), ("2", "text/html", False), ("3", "message/rfc822", False)],
        )
        self.assertEqual(text_part(structure).section, "2")

    def test_a_single_part_mail_is_part_one_and_without_text_there_is_none(self) -> None:
        single = _head(b'("TEXT" "PLAIN" NIL NIL NIL "BASE64" 300 4 NIL NIL NIL NIL)').structure
        image = _head(b'("IMAGE" "PNG" NIL NIL NIL "BASE64" 300)').structure

        self.assertEqual(single.parts, (_part("1", "text/plain", charset=None, encoding="base64"),))
        self.assertIsNone(text_part(image))

    def test_nested_multipart_numbers_its_parts_by_their_position(self) -> None:
        structure = _head(
            b'((("TEXT" "PLAIN" NIL NIL NIL "7BIT" 1 1)("TEXT" "HTML" NIL NIL NIL "7BIT" 1 1)'
            b' "ALTERNATIVE")("IMAGE" "PNG" NIL NIL NIL "BASE64" 3) "RELATED")'
        ).structure

        self.assertEqual([part.section for part in structure.parts], ["1.1", "1.2", "2"])

    def test_malformed_structure_raises_the_typed_error(self) -> None:
        for structure in (
            b"NIL",
            b'"TEXT"',
            b'("TEXT" "PLAIN")',
            b'("TEXT" "PLAIN" NIL NIL NIL NIL 3 1)',
            b'("TEXT" "PLAIN" ("CHARSET") NIL NIL "7BIT" 3 1)',
            b'("TEXT" ("PLAIN") NIL NIL NIL "7BIT" 3 1)',
            b'(("TEXT" "PLAIN" NIL NIL NIL "7BIT" 3 1))',
            b'(("TEXT" "PLAIN" NIL NIL NIL "7BIT" 3 1) NIL)',
            # Deep enough to exhaust the interpreter's stack if the parse followed it.
            b"(" * 1500 + b'"TEXT" "PLAIN" NIL NIL NIL "7BIT" 3 1)' + b' "MIXED")' * 1499,
        ):
            with self.subTest(structure=structure), self.assertRaises(CandidateParseError):
                _head(structure)

    def test_a_missing_date_header_or_structure_raises_the_typed_error(self) -> None:
        dated = b'1 (UID 41 INTERNALDATE "18-Dec-2026 10:15:00 +0100" '
        invalid = b'1 (UID 41 INTERNALDATE "31-Feb-2026 10:15:00 +0100" '
        structure = b" BODYSTRUCTURE " + ALTERNATIVE + b")"
        for data in (
            [_literal(b"1 (UID 41 " + HEAD_ITEM, REPLY_HEADER), structure],
            [dated + structure[1:]],
            [_literal(dated + HEAD_ITEM, REPLY_HEADER), b")"],
            [_literal(invalid + HEAD_ITEM, REPLY_HEADER), structure],
        ):
            [fetched] = parse_fetch_items(data)
            with self.subTest(data=data), self.assertRaises(CandidateParseError):
                parse_head(fetched)

    def test_every_cut_of_a_structure_parses_or_raises_only_the_typed_error(self) -> None:
        for structure in (ALTERNATIVE, WITH_ATTACHMENT, DSN_MESSAGE):
            for end in range(len(structure) + 1):
                data = _head_answer(1, 41, REPLY_HEADER, structure[:end])
                for fetched in parse_fetch_items(data):
                    with self.subTest(end=end):
                        try:
                            parse_head(fetched)
                        except CandidateParseError:
                            pass


class DecodeTest(unittest.TestCase):
    def test_base64_cut_in_the_middle_of_a_quartet_decodes(self) -> None:
        text = "Ihre Daten wurden gelöscht. " * 800
        encoded = base64.b64encode(text.encode())
        lines = b"\r\n".join(encoded[start : start + 72] for start in range(0, len(encoded), 72))
        cut = lines[:16384]
        self.assertEqual(len(cut.replace(b"\r\n", b"")) % 4, 2)

        decoded = _text(cut, encoding="base64")

        self.assertGreater(len(decoded), 11000)
        self.assertTrue(text.startswith(decoded.rstrip("\ufffd")))

    def test_base64_with_crlf_and_junk_characters_decodes(self) -> None:
        self.assertEqual(_text(b"SGFs\r\nbG8h\r\n*", encoding="BASE64"), "Hallo!")

    def test_broken_base64_padding_raises_the_typed_error(self) -> None:
        with self.assertRaises(CandidateParseError):
            _text(b"QQ=a", encoding="base64")

    def test_quoted_printable_cut_in_an_escape_drops_the_partial_escape(self) -> None:
        for cut, expected in (
            (b"Gel=C3=B6scht=C", "Gelöscht"),
            (b"Gel=C3=B6scht=", "Gelöscht"),
            (b"Gel=C3=B6scht=\r", "Gelöscht"),
            (b"Gel=C3=B6scht=\r\nweiter", "Gelöschtweiter"),
            (b"Gel=C3=B6", "Gelö"),
        ):
            with self.subTest(cut=cut):
                self.assertEqual(_text(cut, encoding="quoted-printable"), expected)

    def test_a_cut_multibyte_character_becomes_a_replacement_character(self) -> None:
        self.assertEqual(_text("Gelö".encode()[:-1]), "Gel\ufffd")

    def test_charset_is_used_and_an_unknown_or_unusable_one_falls_back_to_utf8(self) -> None:
        self.assertEqual(_text("Gelöscht".encode("latin-1"), charset="ISO-8859-1"), "Gelöscht")
        self.assertEqual(_text("Gelöscht".encode(), charset=None), "Gelöscht")
        for charset in ("x-unknown", "idna", "undefined", "hex", "a\x00b"):
            with self.subTest(charset=charset):
                self.assertEqual(_text("Gelöscht".encode(), charset=charset), "Gelöscht")

    def test_identity_and_unknown_transfer_encodings_keep_the_bytes(self) -> None:
        for encoding in ("7bit", "8bit", "binary", "x-uuencode"):
            with self.subTest(encoding=encoding):
                self.assertEqual(_text("Gelöscht".encode(), encoding=encoding), "Gelöscht")


class DsnTest(unittest.TestCase):
    def report(self, structure: bytes, *sections: tuple[bytes, bytes]):
        parts = dsn_parts(_head(structure).structure)
        [fetched] = parse_fetch_items(_parts_answer(1, 41, *sections))
        return parts, parse_dsn(fetched, parts)

    def test_report_gives_each_recipients_action_and_status_and_the_returned_id(self) -> None:
        parts, report = self.report(DSN_HEADERS, (b"2", DELIVERY_STATUS), (b"3", RETURNED_HEADERS))

        self.assertEqual(parts.sections, ("2", "3"))
        self.assertEqual(
            report.recipients,
            (Dsn(action="failed", status="5.1.1"), Dsn(action="delayed", status="4.4.1")),
        )
        # The follow-up's own Message-ID, never the original's from its References.
        self.assertEqual(report.returned_message_id, "<follow-up-1@mail.example.org>")

    def test_an_attached_returned_mail_is_read_by_its_header_section_only(self) -> None:
        status = DELIVERY_STATUS.replace(b"Status: 5.1.1", b"Status: =35.1.1")
        parts, report = self.report(DSN_MESSAGE, (b"2", status), (b"3.HEADER", RETURNED_HEADERS))

        self.assertEqual(parts.sections, ("2", "3.HEADER"))
        self.assertEqual(report.recipients[0], Dsn(action="failed", status="5.1.1"))
        self.assertEqual(report.returned_message_id, "<follow-up-1@mail.example.org>")

    def test_report_without_returned_headers_has_no_returned_id(self) -> None:
        structure = DSN_HEADERS.replace(b'"RFC822-HEADERS"', b'"PLAIN"')
        parts, report = self.report(structure, (b"2", DELIVERY_STATUS))

        self.assertEqual(parts.sections, ("2",))
        self.assertIsNone(report.returned_message_id)

    def test_only_a_report_with_a_delivery_status_part_is_a_dsn(self) -> None:
        for structure in (
            DSN_HEADERS.replace(b'"DELIVERY-STATUS"', b'"DISPOSITION-NOTIFICATION"'),
            DSN_HEADERS.replace(b'"REPORT"', b'"MIXED"'),
        ):
            with self.subTest(structure=structure):
                self.assertIsNone(dsn_parts(_head(structure).structure))

    def test_truncated_report_raises_the_typed_error(self) -> None:
        cut = DELIVERY_STATUS.index(b"Status: 5.1.1")
        for status in (
            DELIVERY_STATUS[:cut],
            DELIVERY_STATUS[: cut + 9],
            DELIVERY_STATUS.split(b"\r\n\r\n")[0],
            b"",
        ):
            with self.subTest(status=status), self.assertRaises(CandidateParseError):
                self.report(DSN_HEADERS, (b"2", status), (b"3", RETURNED_HEADERS))

    def test_a_missing_returned_section_raises_the_typed_error(self) -> None:
        with self.assertRaises(CandidateParseError):
            self.report(DSN_HEADERS, (b"2", DELIVERY_STATUS))

    def test_every_cut_of_a_report_parses_or_raises_only_the_typed_error(self) -> None:
        for end in range(len(DELIVERY_STATUS) + 1):
            with self.subTest(end=end):
                try:
                    self.report(
                        DSN_HEADERS, (b"2", DELIVERY_STATUS[:end]), (b"3", RETURNED_HEADERS[:end])
                    )
                except CandidateParseError:
                    pass


if __name__ == "__main__":
    unittest.main()

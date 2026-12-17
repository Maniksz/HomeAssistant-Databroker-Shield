"""Tests for parsing the IMAP responses the scan uses, shaped as imaplib returns them."""

import unittest
from datetime import UTC, datetime

from databroker_shield.imap_wire import (
    Folder,
    Mail,
    choose_folders,
    parse_fetch,
    parse_from,
    parse_internaldate,
    parse_list,
    parse_search,
)
from databroker_shield.matching import FolderRole, Sender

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


if __name__ == "__main__":
    unittest.main()

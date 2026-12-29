"""Tests for the reply classifier: bounces, auto-replies, phrase families, vetoes and cuts."""

import unittest

from databroker_shield.replies import (
    Dsn,
    Reply,
    ReplyClass,
    classify,
    header_token,
    redirect_address,
)

RECEIPT = ReplyClass.RECEIPT
DELETED = ReplyClass.DELETED
NO_DATA = ReplyClass.NO_DATA
DEMAND = ReplyClass.DEMAND
REDIRECT = ReplyClass.REDIRECT
EXTENSION = ReplyClass.EXTENSION
REFUSED = ReplyClass.REFUSED
BOUNCE_GONE = ReplyClass.BOUNCE_GONE
BOUNCE_OTHER = ReplyClass.BOUNCE_OTHER
ANSWERED = ReplyClass.ANSWERED

DELETION = "Your personal data has been deleted."


def _classify(
    text: str,
    *,
    auto_submitted: str | None = None,
    dsn: Dsn | None = None,
    templates: tuple[str, ...] = (),
    excluded: frozenset[str] = frozenset(),
) -> ReplyClass | None:
    reply = Reply(auto_submitted=auto_submitted, bulk=False, dsn=dsn, text=text)
    return classify(reply, templates=templates, excluded=excluded)


def _address(
    text: str, *, excluded: frozenset[str] = frozenset(), auto_submitted: str | None = None
) -> str | None:
    reply = Reply(auto_submitted=auto_submitted, bulk=False, dsn=None, text=text)
    return redirect_address(reply, templates=(), excluded=excluded)


class ReplyShapeTest(unittest.TestCase):
    def test_class_values_match_the_stored_names(self) -> None:
        self.assertEqual(
            [member.value for member in ReplyClass],
            [
                "receipt",
                "deleted",
                "no_data",
                "demand",
                "redirect",
                "extension",
                "refused",
                "bounce_gone",
                "bounce_other",
                "answered",
            ],
        )

    def test_repr_never_shows_the_text(self) -> None:
        reply = Reply(auto_submitted=None, bulk=False, dsn=None, text="Anna Example")

        self.assertNotIn("Anna", repr(reply))


class DsnTest(unittest.TestCase):
    def test_failed_5_1_x_is_a_gone_address(self) -> None:
        for status in ("5.1.1", "5.1.10", " 5.1.1 (bad destination mailbox address)"):
            with self.subTest(status=status):
                dsn = Dsn(action="failed", status=status)
                self.assertEqual(_classify("", dsn=dsn), BOUNCE_GONE)

    def test_other_failed_5_x_x_is_another_hard_bounce(self) -> None:
        for status in ("5.2.2", "5.7.1", "5.10.0", "5.0.0"):
            with self.subTest(status=status):
                dsn = Dsn(action="failed", status=status)
                self.assertEqual(_classify("", dsn=dsn), BOUNCE_OTHER)

    def test_action_is_compared_without_case_and_padding(self) -> None:
        self.assertEqual(_classify("", dsn=Dsn(action=" Failed ", status="5.1.1")), BOUNCE_GONE)

    def test_a_dsn_that_is_no_hard_bounce_is_ignored(self) -> None:
        for action, status in (
            ("delayed", "4.4.7"),
            ("failed", "4.4.7"),
            ("delivered", "2.0.0"),
            ("relayed", "5.1.1"),
            ("failed", "unknown"),
            ("failed", ""),
        ):
            with self.subTest(action=action, status=status):
                self.assertIsNone(_classify("", dsn=Dsn(action=action, status=status)))

    def test_the_text_of_a_dsn_is_never_classified(self) -> None:
        dsn = Dsn(action="delayed", status="4.4.7")

        self.assertIsNone(_classify(DELETION, dsn=dsn))

    def test_a_bounce_wins_over_an_auto_reply(self) -> None:
        dsn = Dsn(action="failed", status="5.1.1")

        self.assertEqual(_classify("", auto_submitted="auto-replied", dsn=dsn), BOUNCE_GONE)


class AutoSubmittedTest(unittest.TestCase):
    def test_auto_replied_is_at_most_a_receipt(self) -> None:
        for value in ("auto-replied", "Auto-Replied; owner-email=privacy@broker.example.org"):
            for text in (DELETION, "Ihre Daten wurden gelöscht.", "We are unable to comply."):
                with self.subTest(value=value, text=text):
                    self.assertEqual(_classify(text, auto_submitted=value), RECEIPT)

    def test_an_auto_reply_that_points_to_a_form_is_a_demand(self) -> None:
        """A broker's auto-reply that refuses mail and names a form asks for an action."""
        for text in (
            "Thank you for your email. We do not accept privacy requests received via email."
            " Please submit your request via this form (https://forms.example.org/r/abc).",
            "Bitte nutzen Sie unser Webformular.",
        ):
            with self.subTest(text=text):
                self.assertEqual(_classify(text, auto_submitted="auto-replied"), DEMAND)

    def test_an_auto_reply_with_a_search_result_is_no_data(self) -> None:
        text = "We searched our database for your details and did not find a matching record."

        self.assertEqual(_classify(text, auto_submitted="auto-replied"), NO_DATA)
        self.assertEqual(
            _classify(f"{text} Please use our web form.", auto_submitted="auto-replied"), DEMAND
        )

    def test_other_automated_mail_runs_the_full_rules(self) -> None:
        for value in ("auto-generated", "auto-notified", "no", "auto-replied-later"):
            with self.subTest(value=value):
                self.assertEqual(_classify(DELETION, auto_submitted=value), DELETED)


class HeaderTokenTest(unittest.TestCase):
    def test_the_first_token_before_any_parameter_lowercased(self) -> None:
        self.assertEqual(header_token(" Auto-Replied ; owner-email=x@example.org"), "auto-replied")
        self.assertEqual(header_token(""), "")


class PhraseTest(unittest.TestCase):
    """One sample per phrase in each family, German and English for every class."""

    SAMPLES = (
        # refused
        ("We are unable to comply with your request.", REFUSED),
        ("We must decline your request.", REFUSED),
        ("Your request has been rejected.", REFUSED),
        ("Wir können Ihrem Antrag leider nicht nachkommen.", REFUSED),
        ("Ihr Antrag wurde abgelehnt.", REFUSED),
        ("Daher lehnen wir Ihren Antrag ab.", REFUSED),
        # demand
        ("Please use our web form at https://broker.example.org/privacy", DEMAND),
        ("To file an opt-out request, please complete the form at the link below.", DEMAND),
        ("Further requests must be made through our privacy choices page.", DEMAND),
        ("All opt-out requests must be submitted through the web form above.", DEMAND),
        ("Please fill in our online form.", DEMAND),
        ("Please use our portal.", DEMAND),
        ("Please send a copy of your ID.", DEMAND),
        ("Please send a copy of a government-issued photo ID.", DEMAND),
        ("We need to verify your identity first.", DEMAND),
        ("Click the link to confirm your request.", DEMAND),
        ("Please submit your request via this form (https://forms.example.org/r/abc).", DEMAND),
        ("Submit your privacy request through our online form.", DEMAND),
        ("We do not accept privacy requests received via email.", DEMAND),
        ("We cannot process requests sent by e-mail.", DEMAND),
        ("Bitte nutzen Sie unser Webformular.", DEMAND),
        ("Anfragen per E-Mail können wir leider nicht bearbeiten.", DEMAND),
        ("Bitte stellen Sie Ihren Antrag über unser Online-Formular.", DEMAND),
        ("Bitte senden Sie uns eine Ausweiskopie.", DEMAND),
        ("Bitte senden Sie uns eine Kopie Ihres Personalausweises.", DEMAND),
        ("Um Ihre Identität zu bestätigen, antworten Sie bitte.", DEMAND),
        ("Bitte klicken Sie auf den Link, um Ihre Anfrage zu bestätigen.", DEMAND),
        # extension
        ("We need a further two months.", EXTENSION),
        ("We are extending the deadline for our answer.", EXTENSION),
        ("The deadline has been extended by two months.", EXTENSION),
        ("Wir verlängern die Frist.", EXTENSION),
        ("Wir nehmen eine Fristverlängerung in Anspruch.", EXTENSION),
        ("Wir benötigen weitere zwei Monate.", EXTENSION),
        ("Die Frist wird um zwei Monate verlängert.", EXTENSION),
        # no data
        ("We do not hold any personal data about you.", NO_DATA),
        ("We don't store your data.", NO_DATA),
        ("We have no records associated with your email address.", NO_DATA),
        ("We could not find any records matching your email address.", NO_DATA),
        ("Zu Ihrer Person sind keine Daten gespeichert.", NO_DATA),
        ("Es liegen uns keine Daten zu Ihrer Person vor.", NO_DATA),
        ("Wir speichern keine personenbezogenen Daten über Sie.", NO_DATA),
        # deleted
        ("We have deleted your personal data.", DELETED),
        ("We erased all records about you last week.", DELETED),
        ("Ihre Daten wurden gelöscht.", DELETED),
        ("Wir haben Ihre personenbezogenen Daten vollständig gelöscht.", DELETED),
        ("Wir bestätigen, dass Ihre Daten gelöscht wurden.", DELETED),
        # receipt
        ("We have received your request.", RECEIPT),
        ("We confirm receipt of your email.", RECEIPT),
        ("We will respond within one month.", RECEIPT),
        ("Ihre Anfrage ist bei uns eingegangen.", RECEIPT),
        ("Wir bestätigen den Eingang Ihres Schreibens.", RECEIPT),
        ("Ihre Daten werden nach Prüfung gelöscht.", RECEIPT),
        ("We do not retain any consumer data.", NO_DATA),
        ("The company does not keep or store any information on individuals.", NO_DATA),
        ("We do not retain any consumer data longer than 90 days.", ANSWERED),
        ("Your ticket (48213) has been received.", RECEIPT),
        ("Your message is being reviewed by our compliance staff.", RECEIPT),
        ("We are away until Monday and will reply to your message when we return.", RECEIPT),
        ("The details you sent will be suppressed from our mailing lists in due time.", RECEIPT),
        # answered
        ("Please find attached a copy of the data we hold.", ANSWERED),
        ("Anbei erhalten Sie eine Kopie der über Sie gespeicherten Daten.", ANSWERED),
        ("Nous avons supprimé vos données personnelles.", ANSWERED),
        ("", ANSWERED),
    )

    def test_each_phrase_gives_its_class(self) -> None:
        for text, expected in self.SAMPLES:
            with self.subTest(text=text):
                self.assertEqual(_classify(text), expected)

    def test_case_and_whitespace_are_folded(self) -> None:
        self.assertEqual(_classify("IHRE  DATEN\n  WURDEN\tGELÖSCHT"), DELETED)

    def test_decomposed_umlauts_are_composed(self) -> None:
        self.assertEqual(_classify("Ihre Daten wurden gelo\u0308scht."), DELETED)


class NearMissTest(unittest.TestCase):
    """Ordinary wording that resembles a phrase must not trigger an automatic step."""

    def test_requests_and_plans_to_delete_are_not_deleted(self) -> None:
        for text, expected in (
            ("We have received your request to have your personal data deleted.", RECEIPT),
            ("Your data has been scheduled to be deleted.", ANSWERED),
            ("Sie haben beantragt, dass Ihre Daten gelöscht werden.", ANSWERED),
        ):
            with self.subTest(text=text):
                self.assertEqual(_classify(text), expected)

    def test_no_data_needs_the_person_as_its_object(self) -> None:
        for text in (
            "We do not have any information about the source of your data.",
            "We could not find any records of the source.",
            "Wir haben keine Daten zur Herkunft gespeichert.",
        ):
            with self.subTest(text=text):
                self.assertEqual(_classify(text), ANSWERED)

    def test_a_possible_extension_is_no_extension(self) -> None:
        for text, expected in (
            ("This period may be extended by two further months.", ANSWERED),
            ("We may need a further two months.", ANSWERED),
            ("Die Frist kann um weitere zwei Monate verlängert werden.", ANSWERED),
            (f"{DELETION} Backups are kept for another 30 days.", DELETED),
            ("Ihre Daten wurden gelöscht. Sicherungen werden weitere 30 Tage aufbewahrt.", DELETED),
        ):
            with self.subTest(text=text):
                self.assertEqual(_classify(text), expected)

    def test_a_link_or_form_without_a_demand_is_no_demand(self) -> None:
        for text, expected in (
            (f"{DELETION} Click the link below to view our privacy policy.", DELETED),
            ("Klicken Sie hier, um sich abzumelden.", ANSWERED),
            ("Sie erreichen uns auch über unser Kontaktformular.", ANSWERED),
            ("You can track your request via our portal.", ANSWERED),
            ("Our web form is also available.", ANSWERED),
            ("You can also submit feedback via this form.", ANSWERED),
            ("We do not accept attachments sent by email.", ANSWERED),
        ):
            with self.subTest(text=text):
                self.assertEqual(_classify(text), expected)


class SearchedAndFoundNothingTest(unittest.TestCase):
    """A broker that searched and found nothing holds no data, however it words it."""

    def test_a_search_without_a_match_is_no_data(self) -> None:
        for text in (
            "We're unable to locate any data connected to the email provided.",
            "We searched our systems for your data and found no matching records.",
            "We did not find a profile linked to these addresses.",
            "We looked and couldn't find any record matching the details you sent.",
            "We were not able to find any data associated with the address you provided.",
            "We have not been able to identify any records matching your details.",
            "At this time, we were unable to locate personal information relating to the consumer.",
            "We were unable to locate a matching consumer record in our database.",
            "We currently do not hold any information associated with the identifiers provided.",
            "We did not find your information in our records.",
            "We do not have your details in our database.",
            "We located no records associated with any of them.",
            "We hold no personal information responsive to this request.",
            "We have no record that we can associate with the information you provided.",
            "No matching records were found.",
            "No data found based on the identifiers you provided.",
            "No records matching the information you have provided exist in our database.",
            "A search based on your name and email has provided no results.",
            "We have none of the personal data provided regarding this individual.",
            "Example Ltd. does not process personal data concerning the data subject in question.",
            "There is no personal data in our systems to erase.",
            "We searched with the information you provided and could not find any data about you.",
            "We used the details provided and did not find any record belonging to this person.",
            "We found no matching record, so there is no source to report.",
            "Our team is unable to find that information in our databases.",
            "We are unable to locate any record of a business relationship with you.",
            "Nous ne détenons aucune donnée personnelle vous concernant.",
        ):
            with self.subTest(text=text):
                self.assertEqual(_classify(text), NO_DATA)

    def test_holding_nothing_about_people_abroad_is_no_data(self) -> None:
        for text in (
            "We do not maintain, sell or process consumer data for individuals who reside"
            " outside of the United States.",
            "We do not collect or process any personal data of data subjects in the EU or UK.",
        ):
            with self.subTest(text=text):
                self.assertEqual(_classify(text), NO_DATA)

    def test_an_offer_to_search_again_takes_nothing_back(self) -> None:
        text = (
            "We could not find any records matching your details."
            " If we have no data under another address either, we let you know."
        )

        self.assertEqual(_classify(text), NO_DATA)

    def test_wording_that_only_resembles_it_is_not_no_data(self) -> None:
        for text in (
            "We have no data protection officer.",
            "We do not have any information related to the source of the data provided.",
            "We cannot locate a record matching your request without the link to your profile.",
            "A general link is not enough to locate your listing.",
            "If we find no matching records, we let you know.",
            "We do not store data outside the EU.",
            "We do not store your data outside the United States.",
            "We found matching records.",
            "Without this, we are unable to identify whether we hold data relating to you.",
            "We cannot identify which data in our systems belongs to you.",
        ):
            with self.subTest(text=text):
                self.assertNotEqual(_classify(text), NO_DATA)


class CompletedDeletionTest(unittest.TestCase):
    def test_a_completed_deletion_request_is_deleted(self) -> None:
        for text in (
            "We have processed your request and removed any personal information about you.",
            "We have successfully processed your request to delete your personal information.",
            "Your opt-out and/or deletion request has been processed.",
            "We confirm that your right to erasure request has been completed.",
            "Your request to exercise your Right to Erasure has been completed.",
        ):
            with self.subTest(text=text):
                self.assertEqual(_classify(text), DELETED)

    def test_another_or_an_open_request_is_not_deleted(self) -> None:
        for text in (
            "Your request to exercise your right to opt out has been completed.",
            "Your deletion request has not been completed.",
            "Once your deletion request has been processed, we write to you.",
            "We have processed your request to opt out of the sale of your data.",
            "Your name was removed from the waiting list.",
            "Your deletion request has been received.",
        ):
            with self.subTest(text=text):
                self.assertNotEqual(_classify(text), DELETED)


class NegatedRefusalTest(unittest.TestCase):
    def test_a_denied_refusal_is_none(self) -> None:
        self.assertEqual(
            _classify(
                "We hold no records matching your details. No part of your request was denied."
            ),
            NO_DATA,
        )
        self.assertNotEqual(_classify("If we deny your request, we give the reason."), REFUSED)

    def test_one_real_refusal_beside_a_negated_one_still_refuses(self) -> None:
        text = "We are unable to fulfill your request. We may deny your request again later."

        self.assertEqual(_classify(text), REFUSED)


class PriorityTest(unittest.TestCase):
    def test_the_earlier_family_wins(self) -> None:
        for text, expected in (
            ("We are unable to comply with your request. Please use our web form.", REFUSED),
            ("Please use our web form. We need a further two months.", DEMAND),
            ("We are extending the deadline. We have no records about you yet.", EXTENSION),
            ("We do not hold any personal data about you. Old logs were deleted.", NO_DATA),
            ("We have received your request and have deleted your data.", DELETED),
        ):
            with self.subTest(text=text):
                self.assertEqual(_classify(text), expected)


NEGATORS = (
    *("not", "no", "never", "none", "nothing", "neither", "nor", "cannot"),
    *("nicht", "kein", "keine", "keinen", "keinem", "keiner", "keines", "keineswegs"),
    *("nie", "niemals", "nichts", "weder"),
)
CONDITIONALS = (
    *("if", "once", "when", "whenever", "unless", "provided", "upon", "until"),
    *("will", "would", "shall", "should", "could", "may", "might"),
    *("wenn", "falls", "sofern", "sobald", "nachdem", "bevor"),
    *("wird", "werden", "würde", "würden", "soll", "sollen", "sollte", "sollten"),
    *("könnte", "könnten"),
)
POSSIBILITIES = (
    *("may", "might", "can", "could", "if"),
    *("kann", "können", "könnte", "könnten", "falls", "wenn", "sofern"),
)


class VetoTest(unittest.TestCase):
    def test_a_negated_deletion_is_not_deleted(self) -> None:
        for text in (
            "We have not deleted your data.",
            "We haven't yet deleted your data.",
            "Your data has not yet been deleted.",
            "We cannot confirm that your data has been deleted.",
            "Ihre Daten wurden nicht gelöscht.",
            "Wir haben Ihre Daten noch nicht gelöscht.",
            "Ihre Daten sind keineswegs gelöscht worden, sondern gesperrt.",
            "Wir können nicht bestätigen, dass Ihre Daten gelöscht wurden.",
        ):
            with self.subTest(text=text):
                self.assertEqual(_classify(text), ANSWERED)

    def test_a_conditional_deletion_is_not_deleted(self) -> None:
        for text, expected in (
            ("Once verified we will delete your data.", RECEIPT),
            ("Nach Prüfung werden wir löschen.", RECEIPT),
            ("Sobald Ihre Identität bestätigt wurde, werden Ihre Daten gelöscht.", RECEIPT),
            ("Once your data has been deleted, you get a confirmation.", ANSWERED),
            ("If it was deleted, nothing is left.", ANSWERED),
        ):
            with self.subTest(text=text):
                self.assertEqual(_classify(text), expected)

    def test_every_negator_and_conditional_vetoes_inside_a_deletion(self) -> None:
        self.assertEqual(_classify("Your data has really been deleted."), DELETED)
        for word in (*NEGATORS, *CONDITIONALS, "to"):
            with self.subTest(word=word):
                self.assertNotEqual(_classify(f"Your data has {word} been deleted."), DELETED)

    def test_every_negator_and_conditional_vetoes_before_no_data(self) -> None:
        self.assertEqual(_classify("So we have no records about you."), NO_DATA)
        for word in (*NEGATORS, *CONDITIONALS):
            with self.subTest(word=word):
                self.assertEqual(_classify(f"{word} we have no records about you."), ANSWERED)

    def test_every_possibility_vetoes_an_extension(self) -> None:
        self.assertEqual(_classify("Die Frist wurde verlängert."), EXTENSION)
        for word in POSSIBILITIES:
            with self.subTest(word=word):
                self.assertEqual(_classify(f"Die Frist {word} verlängert."), ANSWERED)

    def test_the_veto_reaches_five_words_before_the_phrase(self) -> None:
        self.assertEqual(_classify("Nothing at all of yours was deleted."), ANSWERED)
        self.assertEqual(_classify("No problem at all, your data was deleted."), DELETED)
        self.assertEqual(_classify("Never mind it, we have no records about you."), ANSWERED)
        self.assertEqual(_classify("No worries at all, we have no records about you."), NO_DATA)

    def test_to_vetoes_only_inside_a_deletion(self) -> None:
        self.assertEqual(_classify("Further to your request, your data has been deleted."), DELETED)

    def test_the_veto_stops_at_the_sentence(self) -> None:
        self.assertEqual(_classify("Nothing else. Your data was deleted."), DELETED)

    def test_one_vetoed_deletion_vetoes_the_class(self) -> None:
        text = "We have deleted your marketing data. Your account data has not been deleted."

        self.assertEqual(_classify(text), ANSWERED)

    def test_a_negated_or_conditional_no_data_is_not_no_data(self) -> None:
        for text in (
            "We cannot confirm that we hold no data about you.",
            "If we have no records about you, we let you know.",
            "Wir können nicht bestätigen, dass keine Daten zu Ihrer Person vorliegen.",
            "Falls zu Ihrer Person keine Daten gespeichert sind, teilen wir Ihnen das mit.",
        ):
            with self.subTest(text=text):
                self.assertEqual(_classify(text), ANSWERED)


class QuoteCutTest(unittest.TestCase):
    """Each quote marker cuts a payload that would classify as deleted if it stayed."""

    def test_quoted_lines_are_cut(self) -> None:
        text = f"Thanks, noted.\n> {DELETION}\n  >> Ihre Daten wurden gelöscht."

        self.assertEqual(_classify(text), ANSWERED)

    def test_only_quoted_lines_are_cut(self) -> None:
        text = "> Some question.\nYour personal data has been deleted."

        self.assertEqual(_classify(text), DELETED)

    def test_english_attribution_cuts_the_rest(self) -> None:
        for attribution in (
            "On Mon, 14 Dec 2026 at 10:00, Anna Example <anna@example.org> wrote:",
            "On Mon, 14 Dec 2026 at 10:00, Anna Example <\nanna@example.org> wrote:",
        ):
            with self.subTest(attribution=attribution):
                text = f"Thanks, noted.\n\n{attribution}\n{DELETION}"
                self.assertEqual(_classify(text), ANSWERED)

    def test_german_attribution_cuts_the_rest(self) -> None:
        text = (
            "Danke, notiert.\n\n"
            "Am 14.12.2026 um 10:00 schrieb Anna Example <anna@example.org>:\n"
            "Ihre Daten wurden gelöscht."
        )

        self.assertEqual(_classify(text), ANSWERED)

    def test_the_first_marker_cuts(self) -> None:
        text = (
            "Thanks, noted.\n"
            "On Mon, 14 Dec 2026 at 10:00, Anna Example <anna@example.org> wrote:\n"
            f"{DELETION}\n"
            "Am 01.12.2026 um 09:00 schrieb Privacy Team <privacy@broker.example.org>:\n"
            "Wir melden uns."
        )

        self.assertEqual(_classify(text), ANSWERED)

    def test_original_message_separator_cuts_the_rest(self) -> None:
        for separator in ("-----Original Message-----", "-----Ursprüngliche Nachricht-----"):
            with self.subTest(separator=separator):
                text = f"Thanks, noted.\n{separator}\n{DELETION}"
                self.assertEqual(_classify(text), ANSWERED)

    def test_header_block_cuts_the_rest(self) -> None:
        for block in (
            "From: Anna Example <anna@example.org>\nSent: Monday, 14 December 2026 10:00",
            "Von: Anna Example <anna@example.org>\nGesendet: Montag, 14. Dezember 2026",
            "From: Anna Example\nTo: privacy@broker.example.org\nSubject: Request",
            "Von: Anna Example\nAn: privacy@broker.example.org\nBetreff: Antrag",
            "From: Anna Example\nDate: 14 Dec 2026\nTo: privacy@broker.example.org",
            "Von: Anna Example\nDatum: 14.12.2026\nAn: privacy@broker.example.org",
        ):
            with self.subTest(block=block):
                text = f"Thanks, noted.\n{block}\n\n{DELETION}"
                self.assertEqual(_classify(text), ANSWERED)

    def test_a_from_line_without_a_header_block_cuts_nothing(self) -> None:
        text = f"From: our privacy team\n{DELETION}"

        self.assertEqual(_classify(text), DELETED)


class TemplateCutTest(unittest.TestCase):
    SENTENCE = "Please confirm in writing that all my personal data has been deleted."

    def test_template_sentences_are_cut_whatever_their_wrapping_and_case(self) -> None:
        text = "Thanks.\nPLEASE CONFIRM in writing that all\nmy personal data has been deleted."

        self.assertEqual(_classify(text, templates=(self.SENTENCE,)), ANSWERED)
        self.assertEqual(_classify(text), DELETED)

    def test_an_empty_template_cuts_nothing(self) -> None:
        self.assertEqual(_classify(DELETION, templates=("", "  ")), DELETED)


class HtmlTest(unittest.TestCase):
    def test_text_in_a_table_cell_is_read(self) -> None:
        text = (
            "<html><body><table><tr><td>Status</td>"
            "<td>Ihre Daten wurden gel&ouml;scht</td></tr></table></body></html>"
        )

        self.assertEqual(_classify(text), DELETED)

    def test_cells_are_separate_words(self) -> None:
        for cell in ("td", "th"):
            with self.subTest(cell=cell):
                text = f"<table><tr><{cell}>Ihre Daten wurden<{cell}>gelöscht</table>"
                self.assertEqual(_classify(text), DELETED)

    def test_every_block_starts_a_line_for_the_quote_cut(self) -> None:
        for tag in ("br", "div", "p", "li", "tr"):
            with self.subTest(tag=tag):
                text = f"Thanks.<{tag}>On Mon, 14 Dec 2026, Anna Example wrote:<{tag}>{DELETION}"
                self.assertEqual(_classify(text), ANSWERED)

    def test_blocks_are_separate_lines_for_the_quote_cut(self) -> None:
        text = (
            "<div>Thanks, noted.</div>"
            "<div>On Mon, 14 Dec 2026, Anna Example &lt;anna@example.org&gt; wrote:<br></div>"
            f"<div>{DELETION}</div>"
        )

        self.assertEqual(_classify(text), ANSWERED)

    def test_line_breaks_start_lines_for_the_quote_cut(self) -> None:
        text = (
            "Thanks, noted.<br>"
            "On Mon, 14 Dec 2026, Anna Example &lt;anna@example.org&gt; wrote:<br>"
            f"{DELETION}"
        )

        self.assertEqual(_classify(text), ANSWERED)

    def test_quotes_styles_and_scripts_are_not_read(self) -> None:
        for text in (
            f"<p>Thanks, noted.</p><blockquote><p>{DELETION}</p></blockquote>",
            f"<style>/* {DELETION} */</style><p>Thanks, noted.</p>",
            f"<script>// {DELETION}</script><p>Thanks, noted.</p>",
            f"<head><title>{DELETION}</title></head><p>Thanks, noted.</p>",
        ):
            with self.subTest(text=text):
                self.assertEqual(_classify(text), ANSWERED)

    def test_text_after_a_quote_is_read_again(self) -> None:
        text = f"<blockquote><blockquote>Old</blockquote>Older</blockquote><p>{DELETION}</p>"

        self.assertEqual(_classify(text), DELETED)

    def test_a_stray_quote_end_hides_nothing(self) -> None:
        text = f"<p>Hello</p></blockquote><p>{DELETION}</p>"

        self.assertEqual(_classify(text), DELETED)

    def test_plain_text_with_angle_brackets_is_read(self) -> None:
        text = f"Privacy Team <privacy@broker.example.org>\n{DELETION} See <https://broker.example.org>."

        self.assertEqual(_classify(text), DELETED)


REDIRECTS = (
    "Please send your request to privacy@broker.example.org.",
    "Privacy requests must be submitted to DSAR@Broker.example.org.",
    "This mailbox is no longer monitored. Please direct all data subject requests to our"
    " privacy team at privacy@broker.example.org.",
    "Kindly forward your deletion request to compliance@broker.example.org, thank you.",
    "Bitte senden Sie Ihre Anfrage an datenschutz@broker.example.org.",
    "Für Datenschutzanfragen wenden Sie sich bitte an datenschutz@broker.example.org.",
    "Anfragen zum Datenschutz richten Sie bitte an datenschutz@broker.example.org.",
    "Ihren Antrag bitte an datenschutz@broker.example.org senden.",
)
"""Invented paraphrases of replies that name another address for the request."""


class RedirectTest(unittest.TestCase):
    """A reply that names another address for the request, and that address."""

    def test_each_phrase_names_its_address(self) -> None:
        for text in REDIRECTS:
            with self.subTest(text=text):
                self.assertEqual(_classify(text), REDIRECT)
                address = _address(text)
                self.assertIsNotNone(address)
                assert address is not None
                self.assertEqual(address, address.lower())
                self.assertTrue(address.endswith("@broker.example.org"), address)

    def test_an_automatic_reply_can_redirect(self) -> None:
        text = (
            "This inbox is not monitored. Please send your request to privacy@broker.example.org."
        )
        for header in ("auto-replied", "auto-generated"):
            with self.subTest(header=header):
                self.assertEqual(_classify(text, auto_submitted=header), REDIRECT)
                self.assertEqual(
                    _address(text, auto_submitted=header), "privacy@broker.example.org"
                )

    def test_a_redirect_beats_a_form_demand_and_a_receipt(self) -> None:
        for text in (
            "We received your request. Please send requests to privacy@broker.example.org.",
            "Please use our web form or send your request to privacy@broker.example.org.",
        ):
            with self.subTest(text=text):
                self.assertEqual(_classify(text), REDIRECT)

    def test_a_deletion_refusal_or_no_data_wins_over_an_address(self) -> None:
        tail = " Please send any further requests to privacy@broker.example.org."
        for text, expected in (
            (DELETION, DELETED),
            ("We do not hold any personal data about you.", NO_DATA),
            ("We are unable to comply with your request.", REFUSED),
        ):
            with self.subTest(text=text):
                self.assertEqual(_classify(text + tail), expected)

    def test_a_contact_line_for_questions_is_no_redirect(self) -> None:
        for text in (
            "If you have any questions, please contact us at help@broker.example.org.",
            "Should you have questions, send them to help@broker.example.org.",
            "Don't hesitate to send us a note at help@broker.example.org.",
            "Bei Fragen wenden Sie sich bitte an hilfe@broker.example.org.",
            "Falls Sie Rückfragen haben, schreiben Sie an hilfe@broker.example.org.",
            "Our office is reachable at office@broker.example.org.",
            "I am out of the office. For urgent matters please contact my colleague"
            " jane@broker.example.org.",
            "Ich bin nicht im Büro. In dringenden Fällen wenden Sie sich an"
            " vertretung@broker.example.org.",
            "This email is confidential. If you received it by mistake, please notify us by"
            " e-mail at postmaster@broker.example.org and delete it.",
            "E-mail us at hello@broker.example.org.",
            "To unsubscribe, write to leave@broker.example.org.",
            "If you have further questions or issues that are not answered by the text"
            " above, please contact us at help@broker.example.org.",
            "Requests for information on how to use our API can be sent to api@broker.example.org.",
        ):
            with self.subTest(text=text):
                self.assertEqual(_classify(text), ANSWERED)
                self.assertIsNone(_address(text))

    def test_a_mailbox_no_one_reads_makes_any_named_address_a_redirect(self) -> None:
        text = "This mailbox is no longer monitored. Please write to help@broker.example.org."

        self.assertEqual(_classify(text), REDIRECT)
        self.assertEqual(_address(text), "help@broker.example.org")

    def test_the_ask_needs_its_request_in_the_same_sentence(self) -> None:
        text = "We received your request. Please send it to help@broker.example.org."

        self.assertEqual(_classify(text), RECEIPT)
        self.assertIsNone(_address(text))

    def test_an_address_the_app_already_uses_is_no_redirect(self) -> None:
        text = "Please send your request to Privacy@broker.example.org."
        excluded = frozenset({"privacy@broker.example.org"})

        self.assertEqual(_classify(text, excluded=excluded), ANSWERED)
        self.assertIsNone(_address(text, excluded=excluded))

    def test_two_addresses_redirect_without_an_address(self) -> None:
        text = "Please send your request to a@broker.example.org or b@broker.example.org."

        self.assertEqual(_classify(text), REDIRECT)
        self.assertIsNone(_address(text))

    def test_the_same_address_twice_is_one(self) -> None:
        text = (
            "Please send your request to privacy@broker.example.org."
            " Again: requests must be sent to PRIVACY@broker.example.org."
        )

        self.assertEqual(_address(text), "privacy@broker.example.org")

    def test_a_quoted_or_html_address_is_read_only_outside_the_quote(self) -> None:
        quoted = (
            "Thanks, noted.\n\nOn Mon, 14 Dec 2026 at 10:00, Work <work@example.org> wrote:\n"
            "> Please send your request to privacy@broker.example.org."
        )
        html = (
            '<p>Please send your request to <a href="mailto:dsar@broker.example.org">'
            "dsar@broker.example.org</a>.</p>"
        )

        self.assertEqual(_classify(quoted), ANSWERED)
        self.assertIsNone(_address(quoted))
        self.assertEqual(_classify(html), REDIRECT)
        self.assertEqual(_address(html), "dsar@broker.example.org")

    def test_an_address_in_a_reply_without_a_redirect_is_none(self) -> None:
        self.assertIsNone(_address(f"{DELETION} privacy@broker.example.org"))
        self.assertIsNone(_address("Please send your request to us."))


if __name__ == "__main__":
    unittest.main()

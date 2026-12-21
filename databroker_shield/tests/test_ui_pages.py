"""Tests for the panel's pages: rendering every view to escaped, script-free HTML."""

import dataclasses
import importlib.resources
import re
import unittest
from datetime import UTC, datetime, timedelta, timezone
from html.parser import HTMLParser

from databroker_shield import metrics, ui_pages, ui_text
from databroker_shield.approval import AttentionLetter, BrokerRow, LawLetter, Review
from databroker_shield.imap_client import MailboxFailure
from databroker_shield.mailbox_check import Failed, LastCheck, Ok, Unexpected
from databroker_shield.requests import CodeState, LetterState, NothingToDraft, OutcomeState
from databroker_shield.sending import Hold, Pause, PauseReason
from databroker_shield.matching import FolderRole
from databroker_shield.people import (
    Email,
    HaUser,
    IdentityStatus,
    ListedPlace,
    Person,
    PersonRegion,
    Phone,
    PostalAddress,
    StoredIdentity,
)
from databroker_shield.settings import MailboxSettings, Secret
from databroker_shield.ui_forms import Field, FieldError, Form, FormErrors, Problem, mint_token
from databroker_shield.ui_text import Banner, FixedPage, Notice

_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")


class _Element:
    def __init__(self, tag: str, attrs: dict[str, str | None], raw_tag: str) -> None:
        self.tag = tag
        self.raw_tag = raw_tag
        """The tag name as written in the page; ``tag`` is lowercased by the parser."""
        self.attrs = attrs
        self.text = ""


class Parsed(HTMLParser):
    """A page's elements in document order, its visible text, and its forms."""

    def __init__(self, page: bytes) -> None:
        super().__init__(convert_charrefs=True)
        self.elements: list[_Element] = []
        self.forms: list[ParsedForm] = []
        self.text = ""
        self._open: list[_Element] = []
        self._form: ParsedForm | None = None
        self.feed(page.decode("utf-8"))
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        raw = re.match(r"<([^\s/>]+)", self.get_starttag_text() or "")
        element = _Element(tag, dict(attrs), raw[1] if raw else "")
        self.elements.append(element)
        if tag == "form":
            self._form = ParsedForm(element)
            self.forms.append(self._form)
        elif self._form is not None:
            self._form.elements.append(element)
        if tag not in {"input", "meta", "link", "br"}:
            self._open.append(element)

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._form = None
        if self._open and self._open[-1].tag == tag:
            self._open.pop()

    def handle_data(self, data: str) -> None:
        self.text += data
        for element in self._open:
            element.text += data
        if self._form is not None:
            self._form.text += data

    def by_tag(self, tag: str) -> list[_Element]:
        return [element for element in self.elements if element.tag == tag]

    def by_class(self, name: str) -> list[_Element]:
        return [
            element
            for element in self.elements
            if name in (element.attrs.get("class") or "").split()
        ]

    def forms_to(self, action: str) -> list[ParsedForm]:
        return [form for form in self.forms if form.attrs.get("action") == action]

    def form(self, action: str, **hidden: str) -> ParsedForm:
        """The one form posting to ``action`` whose hidden fields hold ``hidden``."""
        found = [
            form
            for form in self.forms
            if form.attrs.get("action") == action
            and all(form.value(name) == value for name, value in hidden.items())
        ]
        if len(found) != 1:
            raise AssertionError(f"{len(found)} forms post to {action} with {hidden}")
        return found[0]


class ParsedForm:
    def __init__(self, element: _Element) -> None:
        self.attrs = element.attrs
        self.elements: list[_Element] = []
        self.text = ""

    def fields(self, name: str) -> list[_Element]:
        return [
            element
            for element in self.elements
            if element.tag in {"input", "select", "button"} and element.attrs.get("name") == name
        ]

    def field(self, name: str) -> _Element:
        (element,) = self.fields(name)
        return element

    def value(self, name: str) -> str | None:
        fields = self.fields(name)
        return fields[0].attrs.get("value") if len(fields) == 1 else None

    def by_tag(self, tag: str, **attrs: str) -> list[_Element]:
        return [
            element
            for element in self.elements
            if element.tag == tag
            and all(element.attrs.get(name) == value for name, value in attrs.items())
        ]

    def after(self, element: _Element) -> _Element:
        """The element that starts right after ``element`` in this form."""
        return self.elements[self.elements.index(element) + 1]


FIXED_PAGES = tuple(FixedPage)
KEY = b"k" * 32
USER = HaUser(id="user-a")
TOKENS = {form: mint_token(KEY, USER, form) for form in Form}
"""The tokens every rendered form must carry; pages get theirs from ``form_tokens``."""
ERIKA_MAIL = StoredIdentity(
    id=11,
    value=Email(address="erika@example.org"),
    status=IdentityStatus.CURRENT,
    verified_at=None,
)
OLD_PHONE = StoredIdentity(
    id=12, value=Phone(number="+15550100123"), status=IdentityStatus.FORMER, verified_at=None
)
HOME = StoredIdentity(
    id=13,
    value=PostalAddress(
        street="Musterweg 1", postal_code="12345", city="Musterstadt", country="DE"
    ),
    status=IdentityStatus.CURRENT,
    verified_at=None,
)


def person(**changes: object) -> Person:
    fields: dict[str, object] = {
        "id": 7,
        "display_name": "Erika Muster",
        "owner": USER,
        "identities": (ERIKA_MAIL, OLD_PHONE, HOME),
        "regions": (),
    }
    fields.update(changes)
    return Person(**fields)  # type: ignore[arg-type]


PLACES = (
    ListedPlace(code="eu", label="European Union", first_buildout=True),
    ListedPlace(code="california", label="California", first_buildout=True),
    ListedPlace(code="brazil", label="Brazil", first_buildout=False),
    ListedPlace(code="us_other", label="Other US states", first_buildout=True),
)


DIGEST = "ab" * 32


def review(**changes: object) -> Review:
    """What the page shows about requests; by default a person without any."""
    fields: dict[str, object] = {
        "drafts": 0,
        "approved": 0,
        "sent": 0,
        "laws": (),
        "holds": {},
        "letters": 0,
        "days": None,
        "approvable": False,
        "digest": DIGEST,
        "attention": (),
        "sent_letters": 0,
        "continuation": True,
    }
    fields.update(changes)
    return Review(**fields)  # type: ignore[arg-type]


def person_page(**changes: object) -> bytes:
    view = {
        "tokens": ui_pages.form_tokens(KEY, USER),
        "person": person(),
        "places": PLACES,
        "brokers": 0,
        "review": review(),
        "nothing_to_draft": None,
        "sending": False,
        "pause": None,
        "blocked": False,
        "codes": {},
        "outcomes": (),
        "waiting_rounds": 0,
        "now": AT,
    }
    view.update(changes)
    return ui_pages.person_page(ui_pages.PersonView(**view))  # type: ignore[arg-type]


MAILBOX = MailboxSettings(
    host="imap.example.org",
    port=993,
    user="sentinel-user@example.org",
    password=Secret("sentinel-password-81f3"),
    address="sentinel-address@example.org",
)
AT = datetime(2026, 12, 17, 10, 15, 3, tzinfo=UTC)


def mailbox_page(**changes: object) -> bytes:
    view: dict[str, object] = {
        "tokens": ui_pages.form_tokens(KEY, USER),
        "mailbox": MAILBOX,
        "last": None,
        "sending": True,
        "pause": None,
        "blocked": False,
    }
    view.update(changes)
    return ui_pages.mailbox_page(ui_pages.MailboxView(**view))  # type: ignore[arg-type]


def overview(**changes: object) -> bytes:
    fields: dict[str, object] = {
        "tokens": ui_pages.form_tokens(KEY, USER),
        "persons": (),
        "mailbox_ready": True,
        "metrics": metrics.NOTHING,
    }
    fields.update(changes)
    return ui_pages.overview_page(ui_pages.OverviewView(**fields))  # type: ignore[arg-type]


class FixedPageTest(unittest.TestCase):
    def test_document_skeleton(self) -> None:
        self.assertEqual(
            ui_pages.fixed_page(FixedPage.NOT_FOUND),
            (
                "<!DOCTYPE html>\n"
                '<html lang="de"><head><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                "<title>Nicht gefunden – Databroker Shield</title>"
                '<link rel="stylesheet" href="style.css"></head>'
                '<body><header class="top"><a class="brand" href="./">Databroker Shield</a>'
                '<nav><a class="tab" href="./">Personen</a>'
                '<a class="tab" href="mailbox">Postfach</a></nav></header>'
                "<main><h1>Nicht gefunden</h1>"
                '<p class="card">Diese Seite oder dieser Eintrag existiert nicht.</p>'
                '<p><a href="./">Zur Übersicht</a></p></main></body></html>\n'
            ).encode(),
        )

    def test_every_fixed_page_links_back_to_the_overview(self) -> None:
        for page in FIXED_PAGES:
            with self.subTest(page=page):
                parsed = Parsed(ui_pages.fixed_page(page))
                main_links = [a.attrs.get("href") for a in parsed.by_tag("a")]
                self.assertEqual(main_links[-1], "./")
                self.assertEqual(parsed.by_tag("a")[-1].text, "Zur Übersicht")

    def test_fixed_pages_say_what_happened(self) -> None:
        cases = {
            FixedPage.NO_USER: "Kein Home-Assistant-Nutzer",
            FixedPage.FORBIDDEN: "Formular abgelaufen",
            FixedPage.NOT_FOUND: "Nicht gefunden",
            FixedPage.ERROR: "Unerwarteter Fehler",
            FixedPage.RETRY: "Gerade beschäftigt, bitte erneut senden",
            FixedPage.BAD_REQUEST: "Ungültige Anfrage",
        }
        self.assertEqual(set(cases), set(FixedPage))
        for page, heading in cases.items():
            with self.subTest(page=page):
                (h1,) = Parsed(ui_pages.fixed_page(page)).by_tag("h1")
                self.assertEqual(h1.text, heading)

    def test_forbidden_page_asks_to_reload_and_send_again_without_a_form(self) -> None:
        parsed = Parsed(ui_pages.fixed_page(FixedPage.FORBIDDEN))

        self.assertIn("Bitte lade die Seite neu und sende das Formular erneut.", parsed.text)
        self.assertEqual(parsed.forms, [])
        self.assertEqual(parsed.by_tag("input"), [])

    def test_no_user_page_holds_no_form(self) -> None:
        parsed = Parsed(ui_pages.fixed_page(FixedPage.NO_USER))

        self.assertIn("Seitenleiste von Home Assistant", parsed.text)
        self.assertEqual(parsed.forms, [])


class HeaderTest(unittest.TestCase):
    def test_the_tab_of_the_page_is_marked_current(self) -> None:
        cases = {
            "overview": (overview(), "./"),
            "person": (person_page(), "./"),
            "mailbox": (mailbox_page(), "mailbox"),
        }
        for name, (page, current) in cases.items():
            with self.subTest(page=name):
                tabs = Parsed(page).by_class("tab")
                self.assertEqual([tab.attrs["href"] for tab in tabs], ["./", "mailbox"])
                marked = [tab.attrs["href"] for tab in tabs if "aria-current" in tab.attrs]
                self.assertEqual(marked, [current])
                (shown,) = [tab for tab in tabs if tab.attrs["href"] == current]
                self.assertEqual(shown.attrs["aria-current"], "page")

    def test_a_fixed_page_marks_no_tab(self) -> None:
        for page in FIXED_PAGES:
            with self.subTest(page=page):
                tabs = Parsed(ui_pages.fixed_page(page)).by_class("tab")
                self.assertEqual(len(tabs), 2)
                self.assertFalse(any("aria-current" in tab.attrs for tab in tabs))


class ParseNoticeTest(unittest.TestCase):
    def test_every_notice_code_parses_to_its_notice(self) -> None:
        for notice in Notice:
            with self.subTest(notice=notice):
                self.assertIs(ui_pages.parse_notice(notice.value), notice)

    def test_unknown_or_missing_code_is_no_notice(self) -> None:
        for code in (None, "", "ADDED", "added ", "<b>", "erika@example.org"):
            with self.subTest(code=code):
                self.assertIsNone(ui_pages.parse_notice(code))

    def test_notice_codes_are_fixed(self) -> None:
        self.assertEqual(
            [notice.value for notice in Notice],
            [
                "added",
                "saved",
                "deleted",
                "removed",
                "unchanged",
                "test-run",
                "busy",
                "cooling",
                "blocked",
                "code-queued",
                "confirmed",
                "approved",
                "approval-unchanged",
                "withdrawn",
                "withdrawn-in-transit",
                "requeued",
                "requeue-needs-approval",
            ],
        )


class FormTokensTest(unittest.TestCase):
    def test_every_form_has_the_token_minted_for_the_user(self) -> None:
        self.assertEqual(ui_pages.form_tokens(KEY, USER), TOKENS)

    def test_tokens_differ_per_form_user_and_key(self) -> None:
        tokens = ui_pages.form_tokens(KEY, USER)
        self.assertEqual(len(set(tokens.values())), len(Form))
        self.assertNotEqual(ui_pages.form_tokens(KEY, HaUser(id="user-b")), tokens)
        self.assertNotEqual(ui_pages.form_tokens(b"j" * 32, USER), tokens)


class OverviewPageTest(unittest.TestCase):
    def test_no_person_shows_the_add_form_and_no_list(self) -> None:
        parsed = Parsed(overview())

        self.assertEqual(parsed.by_tag("ul"), [])
        (empty,) = parsed.by_class("empty-state")
        self.assertEqual(
            empty.text,
            "Noch keine Person angelegt."
            "Lege dich selbst oder ein Familienmitglied an."
            " Danach wählst du Regionen; die Antrags-Entwürfe entstehen von selbst.",
        )
        (adder,) = parsed.by_tag("details")
        self.assertIn("open", adder.attrs)
        self.assertEqual([s.text for s in parsed.by_tag("summary")], ["Person hinzufügen"])
        form = parsed.form("add-person")
        self.assertEqual(form.attrs["method"], "post")
        self.assertEqual(
            form.field("csrf").attrs,
            {"type": "hidden", "name": "csrf", "value": TOKENS[Form.ADD_PERSON]},
        )
        self.assertEqual(
            form.field("name").attrs,
            {
                "id": "add-person-name",
                "type": "text",
                "name": "name",
                "maxlength": "120",
                "required": None,
            },
        )
        self.assertEqual(
            form.field("email").attrs,
            {
                "id": "add-person-email",
                "type": "text",
                "name": "email",
                "inputmode": "email",
                "required": None,
            },
        )
        labels = {label.attrs["for"]: label.text for label in parsed.by_tag("label")}
        self.assertEqual(
            labels, {"add-person-name": "Name *", "add-person-email": "Mail-Adresse *"}
        )
        (button,) = form.by_tag("button")
        self.assertEqual((button.attrs, button.text), ({"class": "button"}, "Hinzufügen"))
        self.assertIn("Wird unbestätigt gespeichert – noch nicht geschützt.", form.text)

    def test_persons_are_listed_with_a_link_each(self) -> None:
        second = person(id=9, display_name="Max Muster")
        parsed = Parsed(overview(persons=(person(), second)))

        (listing,) = parsed.by_tag("ul")
        self.assertEqual(listing.attrs, {"class": "list"})
        self.assertEqual([li.attrs for li in parsed.by_tag("li")], [{"class": "item person"}] * 2)
        links = [(a.attrs, a.text) for a in parsed.by_tag("a")[3:]]
        self.assertEqual(
            links,
            [
                ({"class": "row-link", "href": "person?id=7"}, "Erika MusterRegion fehlt"),
                ({"class": "row-link", "href": "person?id=9"}, "Max MusterRegion fehlt"),
            ],
        )
        self.assertNotIn("Noch keine Person angelegt.", parsed.text)
        (adder,) = parsed.by_tag("details")
        self.assertNotIn("open", adder.attrs)

    def test_each_row_says_how_many_regions_or_that_one_is_missing(self) -> None:
        eu = PersonRegion(code="eu", listed=True, first_buildout=True)
        us = PersonRegion(code="us_other", listed=True, first_buildout=True)
        persons = (person(), person(id=8, regions=(eu,)), person(id=9, regions=(eu, us)))
        parsed = Parsed(overview(persons=persons))

        rows = [(e.text, e.attrs.get("class")) for e in parsed.by_class("supporting")]
        self.assertEqual(
            rows,
            [
                ("Region fehlt", "supporting"),
                ("1 Region", "supporting"),
                ("2 Regionen", "supporting"),
            ],
        )
        (missing,) = parsed.by_class("warn")
        self.assertEqual(missing.text, "Region fehlt")

    def test_without_mailbox_the_overview_points_to_the_mailbox_page(self) -> None:
        parsed = Parsed(overview(mailbox_ready=False))

        (hint,) = parsed.by_class("setup")
        self.assertEqual(
            hint.text,
            "Das Arbeits-Postfach ist noch nicht eingerichtet."
            " Ohne Postfach findet die App keine Post von Brokern. Postfach einrichten",
        )
        (link,) = [a for a in parsed.by_tag("a") if a.text == "Postfach einrichten"]
        self.assertEqual(link.attrs["href"], "mailbox")
        self.assertEqual(Parsed(overview()).by_class("setup"), [])

    def test_person_name_is_escaped(self) -> None:
        page = overview(persons=(person(display_name="<script>alert(1)</script>"),))

        self.assertNotIn(b"<script>alert(1)", page)
        self.assertIn(b"&lt;script&gt;alert(1)&lt;/script&gt;", page)

    def test_refused_form_shows_the_posted_values_and_errors_next_to_their_fields(self) -> None:
        refill = FormErrors(
            form=Form.ADD_PERSON,
            person_id=None,
            values={"name": 'Erika "<b>"', "email": "erika<at>example.org"},
            errors={
                Field.NAME: FieldError(problem=Problem.TOO_LONG),
                Field.EMAIL: FieldError(
                    problem=Problem.INVALID,
                    detail="email address 'erika<at>example.org' needs exactly one @",
                ),
            },
        )
        page = overview(refill=refill)
        parsed = Parsed(page)

        form = parsed.form("add-person")
        self.assertEqual(form.field("name").attrs["value"], 'Erika "<b>"')
        self.assertEqual(form.field("name").attrs["aria-invalid"], "true")
        self.assertEqual(form.field("name").attrs["aria-describedby"], "add-person-name-error")
        self.assertEqual(form.field("email").attrs["value"], "erika<at>example.org")
        errors = {e.attrs["id"]: e.text for e in parsed.by_class("field-error")}
        self.assertEqual(
            errors,
            {
                "add-person-name-error": "Höchstens 120 Zeichen.",
                "add-person-email-error": (
                    "Ungültige Eingabe. email address 'erika<at>example.org' needs exactly one @"
                ),
            },
        )
        (detail,) = form.by_tag("span", lang="en")
        self.assertEqual(detail.text, "email address 'erika<at>example.org' needs exactly one @")
        self.assertNotIn(b"<at>", page)
        self.assertNotIn(b'"<b>"', page)
        self.assertIn(b"&#x27;erika&lt;at&gt;example.org&#x27;", page)
        self.assertEqual(form.after(form.field("name")).attrs.get("class"), "field-error")
        self.assertEqual(form.after(form.field("email")).attrs.get("class"), "field-error")

    def test_busy_banner_keeps_the_posted_values(self) -> None:
        refill = FormErrors(
            form=Form.ADD_PERSON,
            person_id=None,
            values={"name": "Erika Muster", "email": "erika@example.org"},
            errors={},
        )
        parsed = Parsed(overview(refill=refill, banner=Banner.BUSY))

        (banner,) = parsed.by_class("banner")
        self.assertEqual(
            (banner.attrs["role"], banner.text),
            ("alert", "Gerade beschäftigt, bitte erneut senden."),
        )
        form = parsed.form("add-person")
        self.assertEqual(form.field("name").attrs["value"], "Erika Muster")
        self.assertEqual(form.field("email").attrs["value"], "erika@example.org")
        self.assertNotIn("aria-invalid", form.field("name").attrs)
        self.assertEqual(parsed.by_class("field-error"), [])

    def test_notice_is_shown_as_status(self) -> None:
        parsed = Parsed(overview(notice=Notice.DELETED))

        (notice,) = parsed.by_class("notice")
        self.assertEqual((notice.attrs["role"], notice.text), ("status", "Gelöscht."))
        self.assertEqual(parsed.by_class("banner"), [])


class PersonPageTest(unittest.TestCase):
    def test_identities_show_their_kind_status_and_confirmation(self) -> None:
        parsed = Parsed(person_page())

        self.assertEqual(parsed.by_tag("h1")[0].text, "Erika Muster")
        items = [item.text for item in parsed.by_class("identity")]
        self.assertEqual(
            items,
            [
                "erika@example.orgMail-Adresseaktuellunbestätigt – noch nicht geschützt"
                "Als veraltet markierenLöschen",
                "+15550100123TelefonnummerveraltetAls aktuell markierenLöschen",
                "Musterweg 1, 12345 Musterstadt, DE"
                "PostanschriftaktuellAls veraltet markierenLöschen",
            ],
        )
        (contacts,) = [s for s in parsed.by_tag("section") if s.text.startswith("Kontaktdaten")]
        self.assertEqual(len(parsed.by_class("identity")), 3)
        self.assertEqual(contacts.attrs["class"], "card")
        headings = [h2.text for h2 in parsed.by_tag("h2")]
        self.assertEqual(
            headings, ["Person umbenennen", "Person löschen", "Stand", "Kontaktdaten", "Regionen"]
        )

    def test_confirmed_mail_shows_no_unconfirmed_hint(self) -> None:
        confirmed = StoredIdentity(
            id=11,
            value=Email(address="erika@example.org"),
            status=IdentityStatus.CURRENT,
            verified_at="2026-12-01T10:00:00+00:00",
        )
        parsed = Parsed(person_page(person=person(identities=(confirmed,)), sending=True))

        (item,) = parsed.by_class("identity")
        self.assertEqual(
            item.text,
            "erika@example.orgMail-Adresseaktuellbestätigt – geschützt"
            "Als veraltet markierenLöschen",
        )
        (badge,) = [b for b in parsed.by_class("badge") if b.text == "bestätigt – geschützt"]
        self.assertEqual(badge.attrs["class"], "badge ok")
        self.assertEqual(
            [f.attrs["action"] for f in parsed.forms if "code" in f.attrs["action"]], []
        )

    def test_kind_without_identity_shows_only_its_add_form(self) -> None:
        parsed = Parsed(person_page(person=person(identities=(ERIKA_MAIL,))))

        self.assertEqual(len(parsed.by_class("identity")), 1)
        self.assertNotIn("Noch keine.", parsed.text)
        parsed.form("add-identity", kind="phone")
        parsed.form("add-identity", kind="postal_address")

    def test_each_identity_has_a_status_and_a_delete_form(self) -> None:
        parsed = Parsed(person_page())

        for identity, other in ((11, "former"), (12, "current"), (13, "former")):
            with self.subTest(identity=identity):
                status = parsed.form("set-identity-status", identity=str(identity))
                self.assertEqual(status.attrs["method"], "post")
                self.assertEqual(status.value("person"), "7")
                self.assertEqual(status.value("status"), other)
                self.assertEqual(status.value("csrf"), TOKENS[Form.SET_IDENTITY_STATUS])
                (button,) = status.by_tag("button")
                self.assertEqual(button.attrs, {"class": "button secondary"})
                delete = parsed.form("delete-identity", identity=str(identity))
                self.assertEqual(delete.value("person"), "7")
                self.assertEqual(delete.value("csrf"), TOKENS[Form.DELETE_IDENTITY])
                (button,) = delete.by_tag("button")
                self.assertEqual(
                    (button.attrs, button.text), ({"class": "button danger"}, "Löschen")
                )

    def test_one_add_form_per_kind_with_its_fields(self) -> None:
        parsed = Parsed(person_page())
        cases = {
            "email": {"email": ("Mail-Adresse *", None)},
            "phone": {"phone": ("Telefonnummer *", None)},
            "postal_address": {
                "street": ("Straße und Hausnummer *", "200"),
                "postal_code": ("Postleitzahl *", "20"),
                "city": ("Ort *", "200"),
                "country": ("Land *", None),
            },
        }
        labels = {label.attrs["for"]: label.text for label in parsed.by_tag("label")}
        for kind, fields in cases.items():
            with self.subTest(kind=kind):
                form = parsed.form("add-identity", kind=kind)
                self.assertEqual(form.attrs["method"], "post")
                self.assertEqual(form.value("person"), "7")
                self.assertEqual(form.value("csrf"), TOKENS[Form.ADD_IDENTITY])
                texts = [e for e in form.elements if e.tag == "input" and e.attrs["type"] == "text"]
                self.assertEqual([e.attrs["name"] for e in texts], list(fields))
                for element in texts:
                    label, maxlength = fields[element.attrs["name"]]
                    self.assertEqual(labels[element.attrs["id"]], label)
                    self.assertEqual(element.attrs.get("maxlength"), maxlength)
                    self.assertIn("required", element.attrs)
                    self.assertNotIn("value", element.attrs)
                radios = form.fields("status")
                self.assertEqual(
                    [(r.attrs["type"], r.attrs["value"], "checked" in r.attrs) for r in radios],
                    [("radio", "current", True), ("radio", "former", False)],
                )
                self.assertEqual([labels[r.attrs["id"]] for r in radios], [" aktuell", " veraltet"])
                (legend,) = form.by_tag("legend")
                self.assertEqual(legend.text, "Status")
        hints = {
            kind: [p.text for p in parsed.form("add-identity", kind=kind).by_tag("p")]
            for kind in cases
        }
        self.assertEqual(
            hints,
            {
                "email": ["Wird unbestätigt gespeichert – noch nicht geschützt."],
                "phone": ["International, beginnend mit +."],
                "postal_address": ["Zweistelliger Ländercode, etwa DE oder US."],
            },
        )
        modes = {
            name: parsed.form("add-identity", kind=name).field(name).attrs["inputmode"]
            for name in ("email", "phone")
        }
        self.assertEqual(modes, {"email": "email", "phone": "tel"})
        adders = [d for d in parsed.by_class("add") if d.tag == "details"]
        self.assertEqual(
            [d.text.split("hinzufügen")[0] + "hinzufügen" for d in adders],
            [
                "Mail-Adresse hinzufügen",
                "Telefonnummer hinzufügen",
                "Postanschrift hinzufügen",
                "Region hinzufügen",
            ],
        )
        self.assertEqual(
            [s.text for s in parsed.by_tag("summary")],
            [
                "Mail-Adresse hinzufügen",
                "Telefonnummer hinzufügen",
                "Postanschrift hinzufügen",
                "Region hinzufügen",
                "Weitere Länder (noch keine Anträge)",
            ],
        )
        # A fresh page folds the contact forms; the region form is open while none is chosen.
        self.assertEqual(["open" in d.attrs for d in adders], [False, False, False, True])

    def test_refused_identity_refills_only_its_own_kind_and_escapes_the_message(self) -> None:
        detail = "email address 'x\"<i>' needs exactly one @ and no spaces"
        refill = FormErrors(
            form=Form.ADD_IDENTITY,
            person_id=7,
            values={"person": "7", "kind": "email", "status": "former", "email": 'x"<i>'},
            errors={Field.EMAIL: FieldError(problem=Problem.INVALID, detail=detail)},
        )
        page = person_page(refill=refill)
        parsed = Parsed(page)

        email = parsed.form("add-identity", kind="email")
        self.assertEqual(email.field("email").attrs["value"], 'x"<i>')
        self.assertEqual(email.after(email.field("email")).text, f"Ungültige Eingabe. {detail}")
        self.assertEqual(
            [r.attrs["value"] for r in email.fields("status") if "checked" in r.attrs], ["former"]
        )
        phone = parsed.form("add-identity", kind="phone")
        self.assertNotIn("value", phone.field("phone").attrs)
        self.assertEqual(
            [r.attrs["value"] for r in phone.fields("status") if "checked" in r.attrs], ["current"]
        )
        self.assertEqual(len(parsed.by_class("field-error")), 1)
        opened = [d.text.split(" ")[0] for d in parsed.by_tag("details") if "open" in d.attrs]
        self.assertEqual(opened, ["Mail-Adresse", "Region"])
        self.assertNotIn(b"<i>", page)
        self.assertIn(b"&#x27;x&quot;&lt;i&gt;&#x27;", page)

    def test_postal_parts_too_long_name_their_limit(self) -> None:
        refill = FormErrors(
            form=Form.ADD_IDENTITY,
            person_id=7,
            values={"person": "7", "kind": "postal_address", "status": "bogus", "street": "x"},
            errors={
                Field.STREET: FieldError(problem=Problem.TOO_LONG),
                Field.POSTAL_CODE: FieldError(problem=Problem.TOO_LONG),
                Field.COUNTRY: FieldError(problem=Problem.REQUIRED),
            },
        )
        parsed = Parsed(person_page(refill=refill))

        form = parsed.form("add-identity", kind="postal_address")
        errors = {e.attrs["id"]: e.text for e in parsed.by_class("field-error")}
        self.assertEqual(
            errors,
            {
                "add-postal_address-street-error": "Höchstens 200 Zeichen.",
                "add-postal_address-postal_code-error": "Höchstens 20 Zeichen.",
                "add-postal_address-country-error": "Bitte ausfüllen.",
            },
        )
        self.assertEqual(
            [r.attrs["value"] for r in form.fields("status") if "checked" in r.attrs], ["current"]
        )

    def test_person_name_and_postal_parts_are_escaped(self) -> None:
        street = StoredIdentity(
            id=14,
            value=PostalAddress(street='"&<>', postal_code="1", city="<b>", country="DE"),
            status=IdentityStatus.CURRENT,
            verified_at=None,
        )
        page = person_page(
            person=person(display_name="<script>alert(1)</script>", identities=(street,))
        )

        self.assertNotIn(b"<script>alert", page)
        self.assertNotIn(b"<b>", page)
        self.assertIn(b"<h1>&lt;script&gt;alert(1)&lt;/script&gt;</h1>", page)
        self.assertIn(b"&quot;&amp;&lt;&gt;, 1 &lt;b&gt;, DE", page)

    def test_region_picker_offers_each_supported_region_eu_first(self) -> None:
        parsed = Parsed(person_page())

        form = parsed.form("add-region")
        self.assertEqual(form.attrs["method"], "post")
        self.assertEqual(form.value("person"), "7")
        self.assertEqual(form.value("csrf"), TOKENS[Form.ADD_REGION])
        radios = form.fields("region")
        self.assertEqual(
            [r.attrs for r in radios],
            [
                {
                    "id": f"add-region-region-{code}",
                    "type": "radio",
                    "name": "region",
                    "value": code,
                    "required": None,
                }
                for code in ("eu", "california", "us_other")
            ],
        )
        labels = {label.attrs.get("for"): label.text for label in form.by_tag("label")}
        self.assertEqual(
            [labels[r.attrs["id"]] for r in radios],
            [
                "EU, Norwegen, Island und LiechtensteinAlle EU-Länder, etwa Deutschland,"
                " Österreich, Frankreich",
                "Kalifornien (USA)",
                "Anderer Bundesstaat (USA)",
            ],
        )
        (legend,) = form.by_tag("legend")
        self.assertEqual(legend.text, "Region *")
        self.assertEqual(parsed.by_tag("select"), [])

    def test_regions_without_requests_are_folded_and_cannot_be_chosen(self) -> None:
        parsed = Parsed(person_page())

        (more,) = parsed.by_class("more")
        self.assertEqual(more.tag, "details")
        self.assertNotIn("open", more.attrs)
        self.assertEqual(
            more.text,
            "Weitere Länder (noch keine Anträge)"
            "Für diese Länder legt die App noch keine Anträge an.Brasilien",
        )
        brazil = [
            e for e in parsed.elements if e.tag == "input" and e.attrs.get("value") == "brazil"
        ]
        self.assertEqual(brazil, [])
        self.assertNotIn(
            "brazil", [r.attrs["value"] for r in parsed.form("add-region").fields("region")]
        )

    def test_a_held_region_is_not_offered_again(self) -> None:
        eu = PersonRegion(code="eu", listed=True, first_buildout=True)
        form = Parsed(person_page(person=person(regions=(eu,)))).form("add-region")

        self.assertEqual(
            [r.attrs["value"] for r in form.fields("region")], ["california", "us_other"]
        )

    def test_with_every_supported_region_held_the_picker_says_so(self) -> None:
        held = tuple(
            PersonRegion(code=place.code, listed=True, first_buildout=True)
            for place in PLACES
            if place.first_buildout
        )
        parsed = Parsed(person_page(person=person(regions=held)))

        self.assertEqual([f for f in parsed.forms if f.attrs["action"] == "add-region"], [])
        self.assertIn("Alle Regionen, für die es Anträge gibt, sind gewählt.", parsed.text)
        self.assertEqual(len(parsed.by_class("more")), 1)

    def test_refused_region_keeps_the_choice_and_shows_the_error(self) -> None:
        refill = FormErrors(
            form=Form.ADD_REGION,
            person_id=7,
            values={"person": "7", "region": "california"},
            errors={Field.REGION: FieldError(problem=Problem.NOT_LISTED)},
        )
        form = Parsed(person_page(refill=refill)).form("add-region")

        checked = [r.attrs["value"] for r in form.fields("region") if "checked" in r.attrs]
        self.assertEqual(checked, ["california"])
        for radio in form.fields("region"):
            self.assertEqual(radio.attrs["aria-invalid"], "true")
        (error,) = form.by_tag("p", id="add-region-region-error")
        self.assertEqual(error.text, "Diese Region steht nicht zur Wahl.")

    def test_place_label_without_german_name_is_escaped_in_the_picker(self) -> None:
        places = (ListedPlace(code="atlantis", label="<b>Atlantis</b> & co", first_buildout=True),)
        page = person_page(places=places)

        self.assertNotIn(b"<b>Atlantis", page)
        self.assertIn(b"&lt;b&gt;Atlantis&lt;/b&gt; &amp; co", page)

    def test_without_places_the_picker_says_regions_come_after_the_first_sync(self) -> None:
        parsed = Parsed(person_page(places=()))

        self.assertEqual([f for f in parsed.forms if f.attrs["action"] == "add-region"], [])
        self.assertEqual(parsed.by_class("more"), [])
        self.assertIn(
            "Regionen stehen nach der ersten erfolgreichen Synchronisierung der Broker-Liste"
            " zur Wahl.",
            parsed.text,
        )

    def test_held_regions_show_their_label_hint_and_a_remove_button(self) -> None:
        regions = (
            PersonRegion(code="atlantis", listed=False, first_buildout=False),
            PersonRegion(code="brazil", listed=True, first_buildout=False),
            PersonRegion(code="california", listed=True, first_buildout=True),
            PersonRegion(code="eu", listed=True, first_buildout=True),
        )
        parsed = Parsed(person_page(person=person(regions=regions)))

        items = [item.text for item in parsed.by_class("region")]
        self.assertEqual(
            items,
            [
                "atlantisnicht mehr gelistetEntfernen",
                "Brasiliennoch keine Anträge (Erstausbau EU/USA)Entfernen",
                "EU, Norwegen, Island und LiechtensteinEntfernen",
                "Kalifornien (USA)Entfernen",
            ],
        )
        (picker,) = [d for d in parsed.by_tag("details") if d.text.startswith("Region")]
        self.assertNotIn("open", picker.attrs)
        for region in regions:
            with self.subTest(region=region.code):
                form = parsed.form("remove-region", region=region.code)
                self.assertEqual(form.attrs["method"], "post")
                self.assertEqual(form.value("person"), "7")
                self.assertEqual(form.value("csrf"), TOKENS[Form.REMOVE_REGION])
                (button,) = form.by_tag("button")
                self.assertEqual(button.attrs, {"class": "button secondary"})

    def test_person_without_regions_says_so(self) -> None:
        parsed = Parsed(person_page())

        self.assertEqual(parsed.by_class("region"), [])
        self.assertIn("Noch keine Region gewählt.", parsed.text)

    def test_delete_needs_a_confirmation_that_mentions_backups(self) -> None:
        parsed = Parsed(person_page())

        form = parsed.form("delete-person")
        self.assertEqual(form.attrs["method"], "post")
        self.assertEqual(form.value("person"), "7")
        self.assertEqual(form.value("csrf"), TOKENS[Form.DELETE_PERSON])
        self.assertEqual(
            form.field("confirm").attrs,
            {
                "id": "delete-person-confirm",
                "type": "checkbox",
                "name": "confirm",
                "value": "yes",
                "required": None,
            },
        )
        self.assertIn("Frühere Backups enthalten die Daten weiterhin.", parsed.text)
        (label,) = form.by_tag("label")
        self.assertEqual(label.text, "Ja, diese Person endgültig löschen *")
        cancel, button = form.by_tag("button")
        self.assertEqual(cancel.text, "Abbrechen")
        self.assertEqual(
            (button.attrs, button.text), ({"class": "button loud-danger"}, "Person löschen")
        )

    def test_delete_opens_as_a_dialog_from_a_button_beside_the_name(self) -> None:
        parsed = Parsed(person_page())

        (head,) = parsed.by_class("page-head")
        self.assertEqual(head.text, "Erika MusterUmbenennenPerson löschen")
        opener = [
            b for b in parsed.by_tag("button") if b.attrs.get("popovertarget") == "delete-person"
        ]
        self.assertEqual(
            [(b.attrs, b.text) for b in opener],
            [
                (
                    {"class": "button danger", "type": "button", "popovertarget": "delete-person"},
                    "Person löschen",
                ),
                (
                    {
                        "class": "button secondary",
                        "type": "button",
                        "popovertarget": "delete-person",
                        "popovertargetaction": "hide",
                    },
                    "Abbrechen",
                ),
            ],
        )
        (dialog,) = [e for e in parsed.elements if e.attrs.get("id") == "delete-person"]
        self.assertEqual(
            dialog.attrs,
            {
                "class": "dialog",
                "id": "delete-person",
                "popover": None,
                "role": "dialog",
                "aria-labelledby": "delete-person-heading",
            },
        )
        self.assertTrue(dialog.text.startswith("Person löschenLöscht die Person"))
        # The popover covers the page and catches every click outside its box, so none
        # reaches a button behind the scrim; the box holds the whole dialog.
        _rename, box = parsed.by_class("dialog-box")
        self.assertEqual(box.text, dialog.text)
        rules = style_rules()
        cover = rules[".dialog:popover-open"]
        self.assertEqual((cover["position"], cover["inset"]), ("fixed", "0"))
        self.assertEqual((cover["width"], cover["height"]), ("100%", "100%"))

    def test_a_refused_delete_shows_its_form_open_on_the_page(self) -> None:
        refused = FormErrors(
            form=Form.DELETE_PERSON,
            person_id=7,
            values={"person": "7"},
            errors={Field.CONFIRM: FieldError(problem=Problem.REQUIRED)},
        )
        parsed = Parsed(person_page(refill=refused))

        (dialog,) = [e for e in parsed.elements if e.attrs.get("id") == "delete-person"]
        self.assertEqual(dialog.attrs["class"], "card")
        self.assertNotIn("popover", dialog.attrs)
        self.assertNotIn("Abbrechen", dialog.text)

    def test_unconfirmed_delete_shows_its_error_and_a_busy_retry_keeps_the_tick(self) -> None:
        refused = FormErrors(
            form=Form.DELETE_PERSON,
            person_id=7,
            values={"person": "7", "confirm": " "},
            errors={Field.CONFIRM: FieldError(problem=Problem.REQUIRED)},
        )
        busy = FormErrors(
            form=Form.DELETE_PERSON,
            person_id=7,
            values={"person": "7", "confirm": "yes"},
            errors={},
        )

        refused_form = Parsed(person_page(refill=refused)).form("delete-person")
        self.assertNotIn("checked", refused_form.field("confirm").attrs)
        self.assertEqual(refused_form.field("confirm").attrs["aria-invalid"], "true")
        (error,) = refused_form.by_tag("p", id="delete-person-confirm-error")
        self.assertEqual(error.text, "Bitte ausfüllen.")
        busy_form = Parsed(person_page(refill=busy, banner=Banner.BUSY)).form("delete-person")
        self.assertIn("checked", busy_form.field("confirm").attrs)

    def test_refusal_banner_shows_above_the_identity_list(self) -> None:
        page = person_page(banner=Banner.LAST_CURRENT_EMAIL)
        parsed = Parsed(page)

        (banner,) = parsed.by_class("banner")
        self.assertEqual(banner.attrs["role"], "alert")
        self.assertEqual(
            banner.text,
            "Eine Person behält mindestens eine aktuelle Mail-Adresse."
            " Füge erst eine weitere hinzu oder lösche die ganze Person.",
        )
        self.assertLess(page.index(b'class="banner"'), page.index(b'class="item identity"'))
        self.assertLess(page.index(b"<h1>"), page.index(b'class="banner"'))

    def test_notice_shows_on_the_person_page(self) -> None:
        parsed = Parsed(person_page(notice=Notice.UNCHANGED))

        (notice,) = parsed.by_class("notice")
        self.assertEqual(notice.text, "War schon vorhanden; nichts geändert.")


class CodeItemTest(unittest.TestCase):
    """Covers R1, R2, R21: each current, unconfirmed address shows where its code stands."""

    SECOND = StoredIdentity(
        id=14,
        value=Email(address="erika.alt@example.org"),
        status=IdentityStatus.CURRENT,
        verified_at=None,
    )
    FORMER = StoredIdentity(
        id=15,
        value=Email(address="old@example.org"),
        status=IdentityStatus.FORMER,
        verified_at=None,
    )

    def page(self, codes=None, **changes) -> Parsed:
        mails = person(identities=(ERIKA_MAIL, self.SECOND, self.FORMER))
        view = {"person": mails, "sending": True, "codes": codes or {}} | changes
        return Parsed(person_page(**view))

    def code_forms(self, parsed: Parsed) -> list[tuple[str, str | None]]:
        return [
            (form.attrs["action"], form.value("identity"))
            for form in parsed.forms
            if "code" in form.attrs["action"]
        ]

    def item(self, parsed: Parsed, address: str) -> str:
        (text,) = [i.text for i in parsed.by_class("identity") if i.text.startswith(address)]
        return text

    def test_an_address_without_a_code_offers_to_send_one(self) -> None:
        parsed = self.page()

        self.assertEqual(self.code_forms(parsed), [("request-code", "11"), ("request-code", "14")])
        form = parsed.form("request-code", identity="11")
        self.assertEqual(form.value("person"), "7")
        (button,) = form.by_tag("button")
        self.assertEqual(
            (button.attrs, button.text), ({"class": "button secondary"}, "Code senden")
        )
        self.assertEqual(parsed.by_class("setup"), [])

    def test_only_current_unconfirmed_mail_addresses_get_a_code(self) -> None:
        parsed = Parsed(person_page(sending=True))

        self.assertEqual(self.code_forms(parsed), [("request-code", "11")])

    def test_a_queued_code_shows_that_it_is_being_sent(self) -> None:
        parsed = self.page({11: CodeState.QUEUED})

        self.assertEqual(self.code_forms(parsed), [("request-code", "14")])
        self.assertEqual(
            self.item(parsed, "erika@example.org"),
            "erika@example.orgMail-Adresseaktuellunbestätigt – noch nicht geschützt"
            "Code wird gesendetAls veraltet markierenLöschen",
        )

    def test_a_sent_code_shows_a_field_to_enter_it_and_a_way_to_ask_again(self) -> None:
        parsed = self.page({11: CodeState.SENT})

        self.assertEqual(
            self.code_forms(parsed),
            [("confirm-code", "11"), ("request-code", "11"), ("request-code", "14")],
        )
        # The code step is one row under the address: field, confirm, ask again.
        self.assertEqual(
            self.item(parsed, "erika@example.org"),
            "erika@example.orgMail-Adresseaktuellunbestätigt – noch nicht geschützt"
            "Als veraltet markierenLöschenCode aus der MailBestätigenNeuen Code senden",
        )
        again = parsed.form("request-code", identity="11")
        self.assertEqual(again.by_tag("button")[0].text, "Neuen Code senden")
        form = parsed.form("confirm-code", identity="11")
        self.assertEqual(form.value("person"), "7")
        field = form.field("code")
        self.assertEqual(
            field.attrs,
            {
                "id": "code-11",
                "type": "text",
                "name": "code",
                "inputmode": "numeric",
                "autocomplete": "one-time-code",
                "maxlength": "6",
                "required": None,
            },
        )
        (label,) = form.by_tag("label", **{"for": "code-11"})
        self.assertEqual(label.text, "Code aus der Mail")
        (button,) = form.by_tag("button")
        self.assertEqual((button.attrs, button.text), ({"class": "button"}, "Bestätigen"))

    def test_a_refused_code_shows_its_error_at_its_own_address_without_the_code(self) -> None:
        refill = FormErrors(
            form=Form.CONFIRM_CODE,
            person_id=7,
            values={"person": "7", "identity": "14"},
            errors={Field.CODE: FieldError(problem=Problem.NOT_A_CODE)},
        )
        parsed = self.page({11: CodeState.SENT, 14: CodeState.SENT}, refill=refill)

        (error,) = parsed.by_class("field-error")
        self.assertEqual(
            (error.attrs["id"], error.text),
            ("code-14-error", "Bitte die sechs Ziffern aus der Mail eingeben."),
        )
        field = parsed.form("confirm-code", identity="14").field("code")
        self.assertEqual(field.attrs["aria-invalid"], "true")
        self.assertNotIn("value", field.attrs)
        self.assertNotIn(
            "aria-invalid", parsed.form("confirm-code", identity="11").field("code").attrs
        )

    def test_former_and_confirmed_addresses_offer_no_code(self) -> None:
        confirmed = dataclasses.replace(ERIKA_MAIL, verified_at="2026-12-01T10:00:00+00:00")
        parsed = Parsed(
            person_page(
                person=person(identities=(confirmed, self.FORMER)),
                sending=True,
                codes={15: CodeState.SENT},
            )
        )

        self.assertEqual(self.code_forms(parsed), [])

    def test_without_sending_no_code_is_offered_and_the_page_says_how_to_set_it_up(self) -> None:
        """Covers AE3 (part)."""
        parsed = self.page({11: CodeState.SENT, 14: CodeState.QUEUED}, sending=False)

        self.assertEqual(self.code_forms(parsed), [])
        self.assertNotIn("Code senden", parsed.text)
        self.assertNotIn("Code wird gesendet", parsed.text)
        (setup,) = parsed.by_class("setup")
        self.assertEqual(
            setup.text,
            "Mail-Adressen lassen sich erst bestätigen, wenn die App Mails senden kann:"
            " SMTP-Server im Tab „Konfiguration“ der App eintragen und die App neu starten.",
        )

    def test_without_an_unconfirmed_current_address_there_is_no_setup_hint(self) -> None:
        confirmed = dataclasses.replace(ERIKA_MAIL, verified_at="2026-12-01T10:00:00+00:00")
        parsed = Parsed(person_page(person=person(identities=(confirmed, self.FORMER))))

        self.assertEqual(parsed.by_class("setup"), [])


DRAFTS_HEADING = "Stand"


def drafts_section(page: bytes) -> tuple[str, Parsed]:
    """The status card's text, with the counts and the draft lines, and the page parsed."""
    parsed = Parsed(page)
    (section,) = [
        element for element in parsed.by_tag("section") if element.text.startswith(DRAFTS_HEADING)
    ]
    return section.text, parsed


def draft_forms(parsed: Parsed) -> list[str]:
    """The forms posting to a drafts path; none since drafts follow their inputs."""
    return [form.attrs["action"] for form in parsed.forms if "drafts" in form.attrs["action"]]


DRAFTS_FOLLOW = (
    "Entwürfe folgen den Regionen der Person von selbst. Gesendet wird erst, wenn du sie freigibst."
)
PROGRESS = "0 freigegeben0 gesendet0 Zustellung unklar oder abgelehnt"
SENDING_OFF = (
    "Versand aus Zum Senden den SMTP-Server im Tab „Konfiguration“ der App eintragen"
    " und die App neu starten."
)


class DraftsSectionTest(unittest.TestCase):
    def test_without_drafts_it_shows_zero_and_that_drafts_follow_without_any_form(self) -> None:
        """Covers R27: the panel has no button to create or discard drafts."""
        text, parsed = drafts_section(person_page())

        self.assertEqual(
            text,
            f"Stand0 Regionen0 zutreffende Broker0 Entwürfe{PROGRESS}{DRAFTS_FOLLOW}{SENDING_OFF}",
        )
        self.assertEqual(draft_forms(parsed), [])
        self.assertEqual(parsed.by_class("card-actions"), [])
        self.assertNotIn("create-drafts", list(Form))
        self.assertNotIn("discard-drafts", list(Form))

    def test_with_drafts_it_shows_their_count_and_no_form(self) -> None:
        text, parsed = drafts_section(person_page(review=review(drafts=231)))

        self.assertEqual(
            text,
            f"Stand0 Regionen0 zutreffende Broker231 Entwürfe{PROGRESS}{DRAFTS_FOLLOW}"
            f"{SENDING_OFF}",
        )
        self.assertEqual(draft_forms(parsed), [])

    def test_nothing_to_draft_shows_why(self) -> None:
        reasons = {
            NothingToDraft.NO_BROKER_LIST: (
                "Regionen stehen nach der ersten erfolgreichen Synchronisierung der"
                " Broker-Liste zur Wahl."
            ),
            NothingToDraft.NO_REGION: "Wähle eine Region; dann entstehen die Entwürfe von selbst.",
            NothingToDraft.OUTSIDE_FIRST_BUILDOUT: "noch keine Anträge (Erstausbau EU/USA)",
        }
        for reason, why in reasons.items():
            for drafts in (0, 3):
                with self.subTest(reason=reason, drafts=drafts):
                    page = person_page(review=review(drafts=drafts), nothing_to_draft=reason)
                    text, parsed = drafts_section(page)

                    self.assertEqual(
                        text,
                        f"Stand0 Regionen0 zutreffende Broker{drafts} Entwürfe{PROGRESS}"
                        f"{DRAFTS_FOLLOW}{why}{SENDING_OFF}",
                    )
                    self.assertEqual(parsed.by_class("card-actions"), [])
                    (shown,) = [e for e in parsed.by_class("empty") if e.text == why]
                    self.assertEqual(shown.tag, "p")

    def test_status_card_counts_regions_brokers_and_drafts_before_the_details(self) -> None:
        regions = (
            PersonRegion(code="eu", listed=True, first_buildout=True),
            PersonRegion(code="brazil", listed=True, first_buildout=False),
        )
        page = person_page(
            person=person(regions=regions),
            brokers=807,
            review=review(drafts=12, approved=3, sent=2, attention=(UNKNOWN,)),
        )
        parsed = Parsed(page)

        stats = [(s.text, s.tag) for s in parsed.by_class("stat")]
        self.assertEqual(
            stats,
            [
                ("2 Regionen", "p"),
                ("807 zutreffende Broker", "p"),
                ("12 Entwürfe", "p"),
                ("3 freigegeben", "p"),
                ("2 gesendet", "p"),
                ("1 Zustellung unklar oder abgelehnt", "p"),
            ],
        )
        self.assertEqual(texts(page, "h2")[2:], [DRAFTS_HEADING, "Kontaktdaten", "Regionen"])
        (columns,) = parsed.by_class("columns")
        self.assertEqual(columns.tag, "div")

    def test_delete_says_it_deletes_the_requests_and_letters_too(self) -> None:
        self.assertIn(
            "Löscht die Person mit allen Mail-Adressen, Telefonnummern, Postanschriften,"
            " Regionen, Anträgen und Briefen.",
            Parsed(person_page()).text,
        )


PREVIEW = (
    "To <broker name>,\n\nMy name is Erika Muster. You may hold personal data about me"
    " under these email addresses:\n- erika@example.org\n"
)
GDPR = LawLetter(
    key="gdpr",
    name="GDPR Article 17 erasure",
    preview=PREVIEW,
    brokers=(
        BrokerRow(key="b-acme", name="Acme <Data>", recipient="privacy@acme.example"),
        BrokerRow(key="b-form", name="Formular GmbH", recipient=None),
    ),
    sendable=1,
)
CCPA = LawLetter(
    key="ccpa",
    name="CCPA",
    preview="CCPA letter",
    brokers=(BrokerRow(key="b-acme", name="Acme <Data>", recipient="privacy@acme.example"),),
    sendable=0,
)
UNKNOWN = AttentionLetter(id=41, broker="Acme <Data>", state=LetterState.UNKNOWN, created_at=AT)
REFUSED = AttentionLetter(
    id=42,
    broker="Formular GmbH",
    state=LetterState.REFUSED,
    created_at=AT + timedelta(days=1),
)
READY = review(
    drafts=2,
    laws=(GDPR,),
    holds={Hold.NO_MAIL_CONTACT: 1},
    letters=1,
    days=1,
    approvable=True,
)


def by_id(parsed: Parsed, element_id: str) -> list[_Element]:
    return [e for e in parsed.elements if e.attrs.get("id") == element_id]


def card(parsed: Parsed, heading: str) -> _Element:
    (section,) = [e for e in parsed.by_tag("section") if e.text.startswith(heading)]
    return section


class LettersCardTest(unittest.TestCase):
    """Covers R9, AE3: the letter of each law and the brokers it goes to, before approving."""

    def test_each_law_shows_its_letter_and_its_brokers_folded(self) -> None:
        page = person_page(review=review(drafts=3, laws=(CCPA, GDPR)), sending=True)
        parsed = Parsed(page)

        letters = card(parsed, "Briefe")
        self.assertIn(
            "So lautet der Brief je Gesetz an jeden Broker, mit Name und bestätigten"
            " Mail-Adressen. Broker-Name und Aktenzeichen setzt die App beim Senden ein.",
            letters.text,
        )
        folds = [e for e in parsed.by_tag("details") if "law" in e.attrs.get("class", "")]
        self.assertEqual(len(folds), 2)
        summaries = [e.text for e in parsed.by_tag("summary")]
        self.assertIn("CCPA – 1 Broker", summaries)
        self.assertIn("GDPR Article 17 erasure – 2 Broker", summaries)
        self.assertEqual([e.text for e in parsed.by_class("letter")], ["CCPA letter", PREVIEW])
        self.assertEqual({e.tag for e in parsed.by_class("letter")}, {"pre"})
        rows = [e.text for e in parsed.by_class("broker")]
        self.assertEqual(
            rows,
            [
                "Acme <Data>privacy@acme.example",
                "Acme <Data>privacy@acme.example",
                "Formular GmbHnur per Formular",
            ],
        )
        self.assertIn(b"Acme &lt;Data&gt;", page)
        self.assertIn(b"To &lt;broker name&gt;,", page)

    def test_every_fold_is_closed_until_the_owner_opens_it(self) -> None:
        parsed = Parsed(person_page(review=READY, sending=True))

        folds = [e for e in parsed.by_tag("details") if e.attrs.get("class") in ("law", "brokers")]
        self.assertEqual(len(folds), 2)
        for fold in folds:
            self.assertNotIn("open", fold.attrs)

    def test_without_open_requests_there_is_no_letters_card(self) -> None:
        parsed = Parsed(person_page(review=review(drafts=0, approved=3)))

        self.assertEqual(
            texts(person_page(), "h2")[2:], [DRAFTS_HEADING, "Kontaktdaten", "Regionen"]
        )
        self.assertNotIn("Briefe", [e.text for e in parsed.by_tag("h2")])

    def test_the_approval_button_appears_only_when_something_can_be_approved(self) -> None:
        """Covers R8, R21: never without SMTP settings, never with nothing sendable."""
        cases = {
            "approvable": (READY, True, True),
            "nothing to approve": (dataclasses.replace(READY, approvable=False), True, False),
            "without SMTP settings": (READY, False, False),
        }
        for name, (shown, sending, offered) in cases.items():
            with self.subTest(name):
                parsed = Parsed(person_page(review=shown, sending=sending))
                openers = [
                    b
                    for b in parsed.by_tag("button")
                    if b.attrs.get("popovertarget") == "approve-all"
                ]
                self.assertEqual(len(openers), 2 if offered else 0)
                self.assertEqual(len(parsed.forms_to("approve-all")), 1 if offered else 0)
                self.assertIn("Formular GmbH", parsed.text)

    def test_the_approval_dialog_shows_counts_reasons_and_the_estimate(self) -> None:
        shown = dataclasses.replace(
            READY,
            laws=(GDPR, dataclasses.replace(CCPA, sendable=1)),
            holds={Hold.NO_MAIL_CONTACT: 1, Hold.INTERVAL: 2},
            letters=807,
            days=9,
        )
        parsed = Parsed(person_page(review=shown, sending=True))

        (cancel, opener) = [
            b for b in parsed.by_tag("button") if b.attrs.get("popovertarget") == "approve-all"
        ]
        self.assertEqual(
            (opener.attrs, opener.text),
            (
                {"class": "button", "type": "button", "popovertarget": "approve-all"},
                "Freigeben…",
            ),
        )
        (dialog,) = by_id(parsed, "approve-all")
        self.assertEqual(
            dialog.attrs,
            {
                "class": "dialog",
                "id": "approve-all",
                "popover": None,
                "role": "dialog",
                "aria-labelledby": "approve-all-heading",
            },
        )
        text = dialog.text
        self.assertTrue(text.startswith("Anträge freigeben"), text)
        for line in (
            "GDPR Article 17 erasure: 1 Entwurf",
            "CCPA: 1 Entwurf",
            "1 Entwurf: nur per Formular, keine Mail-Adresse",
            "2 Entwürfe: Broker in den letzten 6 Monaten schon angeschrieben",
            "807 Briefe, beim Tageslimit ≈ 9 Tage",
        ):
            self.assertIn(line, text)
        form = parsed.form("approve-all")
        self.assertEqual(
            (form.value("csrf"), form.value("person"), form.value("digest")),
            (TOKENS[Form.APPROVE_ALL], "7", DIGEST),
        )
        self.assertEqual(
            form.field("confirm").attrs,
            {
                "id": "approve-all-confirm",
                "type": "checkbox",
                "name": "confirm",
                "value": "yes",
                "required": None,
            },
        )
        cancel_button, submit = form.by_tag("button")
        self.assertEqual(cancel_button.text, "Abbrechen")
        self.assertEqual((submit.attrs, submit.text), ({"class": "button"}, "Jetzt freigeben"))

    def test_the_approval_dialog_says_what_an_approval_covers(self) -> None:
        """Covers R16: one approval also covers follow-ups and later rounds."""
        (dialog,) = by_id(Parsed(person_page(review=READY, sending=True)), "approve-all")

        self.assertIn(
            "Die App sendet jedem Broker einen Brief vom Arbeits-Postfach, nach und nach unter"
            " dem Tageslimit. Neue Broker warten auf die nächste Freigabe.",
            dialog.text,
        )
        self.assertIn(
            "Die Freigabe gilt auch für Erinnerungen, Einwände gegen verlangte Formulare oder"
            " Ausweise, ein erneutes Senden nach einer Unzustellbarkeitsmeldung und die nächsten"
            " Runden, solange der Brief gleich bleibt.",
            dialog.text,
        )

    def test_the_approval_tick_says_the_person_agrees_beside_its_box(self) -> None:
        """The owner confirms the person's consent; the text sits beside the box, not above."""
        form = Parsed(person_page(review=READY, sending=True)).form("approve-all")
        shapes = [".".join([e.tag, *(e.attrs.get("class") or "").split()]) for e in form.elements]
        start = shapes.index("div.field.confirm")
        label = form.elements[start + 1]

        self.assertEqual(shapes[start + 1 : start + 5], ["label", "input", "span", "span.required"])
        self.assertEqual(
            label.text,
            "Ja, die Person ist einverstanden, dass die App diese Anträge in ihrem Namen sendet *",
        )

    def test_the_letters_card_says_whether_the_approval_continues(self) -> None:
        """Covers R16: on until the owner withdraws, then off until the next approval."""
        cases = {
            True: (
                "Automatische Fortsetzung: an",
                "badge ok",
                "Erinnerungen, Einwände und die nächsten Runden gehen ohne neue Freigabe"
                " hinaus, solange der Brief gleich bleibt.",
            ),
            False: (
                "Automatische Fortsetzung: aus",
                "badge",
                "Erinnerungen, Einwände und spätere Runden ruhen bis zur nächsten Freigabe.",
            ),
        }
        for on, (label, badge, sentence) in cases.items():
            with self.subTest(on=on):
                shown = dataclasses.replace(READY, continuation=on)
                parsed = Parsed(person_page(review=shown, sending=True))

                (line,) = parsed.by_class("continuation")
                self.assertEqual(line.text, f"{label} {sentence}")
                self.assertIn(line.text, card(parsed, "Briefe").text)
                first = parsed.elements[parsed.elements.index(line) + 1]
                self.assertEqual((first.text, first.attrs["class"]), (label, badge))

    def test_an_approval_without_the_tick_shows_its_form_as_a_card_with_the_error(self) -> None:
        refused = FormErrors(
            form=Form.APPROVE_ALL,
            person_id=7,
            values={"person": "7", "digest": DIGEST},
            errors={Field.CONFIRM: FieldError(problem=Problem.REQUIRED)},
        )
        parsed = Parsed(person_page(review=READY, sending=True, refill=refused))

        (dialog,) = by_id(parsed, "approve-all")
        self.assertEqual(dialog.attrs["class"], "card")
        self.assertNotIn("popover", dialog.attrs)
        form = parsed.form("approve-all")
        self.assertEqual(form.field("confirm").attrs["aria-invalid"], "true")
        (error,) = form.by_tag("p", id="approve-all-confirm-error")
        self.assertEqual(error.text, "Bitte ausfüllen.")
        self.assertEqual([b.text for b in form.by_tag("button")], ["Jetzt freigeben"])


class ProgressTest(unittest.TestCase):
    """Covers R11, R16: reasons, letters that need attention, withdrawing and the sending state."""

    def test_reasons_a_draft_cannot_go_out_are_short_lines_in_the_status_card(self) -> None:
        holds = {Hold.NO_CONFIRMED_ADDRESS: 1, Hold.NAME_NOT_USABLE: 3}
        parsed = Parsed(person_page(review=review(drafts=4, holds=holds)))

        (reasons,) = parsed.by_class("reasons")
        self.assertEqual(
            [li.text for li in parsed.by_tag("li") if li.text.startswith(("1 ", "3 "))],
            [
                "1 Entwurf: wartet auf eine bestätigte Mail-Adresse",
                "3 Entwürfe: Der Name enthält Zeichen, die ein Brief nicht nennen kann;"
                " bitte umbenennen",
            ],
        )
        self.assertIn(reasons.text, card(parsed, "Stand").text)

    def test_every_reason_has_its_text(self) -> None:
        for hold in Hold:
            with self.subTest(hold):
                parsed = Parsed(person_page(review=review(drafts=1, holds={hold: 1})))
                (reasons,) = parsed.by_class("reasons")
                self.assertTrue(reasons.text.startswith("1 Entwurf: "))
                self.assertGreater(len(reasons.text), len("1 Entwurf: "))

    def test_letters_that_need_attention_list_broker_state_date_and_a_requeue_form(self) -> None:
        shown = review(approved=2, attention=(UNKNOWN, REFUSED))
        parsed = Parsed(person_page(review=shown, sending=True))

        rows = parsed.by_class("letter-row")
        self.assertEqual(
            [row.text for row in rows],
            [
                "Acme <Data>kam vielleicht an17.12.2026, 10:15:03 UTC"
                "Erneutes Senden kann einen zweiten Brief bringen.Erneut senden",
                "Formular GmbHnicht zugestellt18.12.2026, 10:15:03 UTCErneut senden",
            ],
        )
        for letter_id in ("41", "42"):
            form = parsed.form("requeue-letter", letter=letter_id)
            self.assertEqual(form.value("person"), "7")
            self.assertEqual(form.value("csrf"), TOKENS[Form.REQUEUE])

    def test_without_smtp_settings_a_letter_is_listed_but_not_offered_again(self) -> None:
        """Covers R21: sending again needs the SMTP settings, as approving does."""
        parsed = Parsed(person_page(review=review(attention=(REFUSED,)), sending=False))

        (row,) = parsed.by_class("letter-row")
        self.assertTrue(row.text.startswith("Formular GmbHnicht zugestellt"))
        self.assertEqual(parsed.forms_to("requeue-letter"), [])

    def test_withdrawing_is_offered_while_something_is_approved(self) -> None:
        for approved, offered in ((0, False), (3, True)):
            with self.subTest(approved=approved):
                parsed = Parsed(person_page(review=review(approved=approved)))
                forms = parsed.forms_to("withdraw-approval")
                self.assertEqual(len(forms), int(offered))
                hints = [e for e in parsed.by_class("hint") if "ruhen" in e.text]
                self.assertEqual(len(hints), int(offered))
        form = Parsed(person_page(review=review(approved=3))).form("withdraw-approval")
        self.assertEqual(form.value("person"), "7")
        (button,) = form.by_tag("button")
        self.assertEqual(
            (button.attrs, button.text), ({"class": "button secondary"}, "Freigabe zurücknehmen")
        )

    def test_withdrawing_says_what_stops_until_the_next_approval(self) -> None:
        """Covers R16."""
        parsed = Parsed(person_page(review=review(approved=3)))

        (actions,) = parsed.by_class("card-actions")
        hint = parsed.elements[parsed.elements.index(actions) - 1]
        self.assertEqual(
            (hint.tag, hint.attrs, hint.text),
            (
                "p",
                {"class": "hint"},
                "Danach ruhen Erinnerungen, Einwände und spätere Runden bis zur nächsten Freigabe.",
            ),
        )
        self.assertIn(hint.text + actions.text, card(parsed, "Stand").text)

    def test_withdrawing_is_offered_after_every_letter_went_out_while_rounds_continue(
        self,
    ) -> None:
        """Covers R16: the owner can stop later rounds also when nothing is approved now."""
        cases = {"continuing": (True, 1), "already off": (False, 0), "nothing sent": (True, 0)}
        for name, (on, offered) in cases.items():
            with self.subTest(name):
                sent = 0 if name == "nothing sent" else 2
                shown = review(sent=sent, sent_letters=sent, continuation=on)
                parsed = Parsed(person_page(review=shown))

                self.assertEqual(len(parsed.forms_to("withdraw-approval")), offered)

    def test_the_sending_line_says_off_stopped_ready_or_paused_until_when_and_why(self) -> None:
        until = AT + timedelta(hours=24)
        pause = Pause(until=until, reason=PauseReason.QUOTA)
        stopped = (
            "Versand gestoppt Der Mailserver hat die Anmeldung abgelehnt. Bis zum nächsten Start"
            " der App wird nichts gesendet. Prüfe das App-Passwort im Tab „Konfiguration“."
        )
        cases = {
            "off": (False, None, False, SENDING_OFF, "badge"),
            "off, also when blocked": (False, pause, True, SENDING_OFF, "badge"),
            "ready": (True, None, False, "Versand bereit", "badge ok"),
            "paused": (
                True,
                pause,
                False,
                "Versand pausiert bis 18.12.2026, 10:15:03 UTC:"
                " Der Mailserver meldet sein Tageslimit erreicht.",
                "badge warn",
            ),
            "stopped, also when paused": (True, pause, True, stopped, "badge warn"),
        }
        for name, (sending, pause, blocked, text, badge) in cases.items():
            with self.subTest(name):
                parsed = Parsed(person_page(sending=sending, pause=pause, blocked=blocked))
                line, *_ = parsed.by_class("sending")
                self.assertEqual((line.tag, line.text), ("p", text))
                self.assertIn(line.text, card(parsed, "Stand").text)
                first = parsed.elements[parsed.elements.index(line) + 1]
                self.assertEqual((first.tag, first.attrs["class"]), ("span", badge))

    def test_every_pause_reason_has_its_text(self) -> None:
        for reason in PauseReason:
            with self.subTest(reason):
                pause = Pause(until=AT, reason=reason)
                parsed = Parsed(person_page(sending=True, pause=pause))
                line, beside_addresses = parsed.by_class("sending")
                self.assertEqual(beside_addresses.text, line.text)
                self.assertRegex(line.text, r"UTC: Der Mailserver .+\.$")

    def test_a_pause_shows_beside_the_addresses_too(self) -> None:
        pause = Pause(until=AT, reason=PauseReason.SPAM)
        paused = Parsed(person_page(sending=True, pause=pause))
        ready = Parsed(person_page(sending=True))

        self.assertIn("Versand pausiert", card(paused, "Kontaktdaten").text)
        self.assertNotIn("Versand", card(ready, "Kontaktdaten").text)

    def test_a_refused_login_shows_beside_the_addresses_too(self) -> None:
        blocked = Parsed(person_page(sending=True, blocked=True))

        self.assertIn("Versand gestoppt", card(blocked, "Kontaktdaten").text)


def sent(**changes: object) -> ui_pages.LetterOutcome:
    """A handed-over letter as the page lists it; by default waiting, due in 30 days."""
    fields: dict[str, object] = {
        "broker": "Acme <Data>",
        "delivery": LetterState.SENT,
        "state": OutcomeState.WAITING,
        "deadline_at": AT + timedelta(days=30),
        "rebutted_at": None,
        "reminded_at": None,
        "bounced_at": None,
        "rebuttal_refused": False,
        "reminder_refused_at": None,
    }
    fields.update(changes)
    return ui_pages.LetterOutcome(**fields)  # type: ignore[arg-type]


OUTCOME_WORDS = {
    OutcomeState.WAITING: ("wartet", "neutral", "Erinnerung am 17.12.2026"),
    OutcomeState.RECEIPT: ("Eingang bestätigt", "neutral", "Erinnerung am 17.12.2026"),
    OutcomeState.ANSWERED: ("geantwortet", "neutral", "Erinnerung am 17.12.2026"),
    OutcomeState.EXTENDED: ("verlängert", "neutral", "Erinnerung am 17.12.2026"),
    OutcomeState.DEMAND: ("Formular/Ausweis verlangt", "warn", "Einspruch geht raus"),
    OutcomeState.REBUTTED: ("Einspruch gesendet", "warn", "Erinnerung am 17.12.2026"),
    OutcomeState.REDIRECT: (
        "andere Adresse genannt",
        "warn",
        "Brief geht an die genannte Adresse",
    ),
    OutcomeState.REDIRECTED: (
        "an genannte Adresse gesendet",
        "neutral",
        "Erinnerung am 17.12.2026",
    ),
    OutcomeState.REMINDED: ("erinnert", "warn", "ohne Ergebnis am 17.12.2026"),
    OutcomeState.BOUNCED: ("unzustellbar, Neuversand folgt", "warn", "Neuversand am 17.12.2026"),
    OutcomeState.DELETED: ("gelöscht", "ok", "keine weiteren Schritte"),
    OutcomeState.NO_DATA: ("keine Daten", "ok", "keine weiteren Schritte"),
    OutcomeState.REFUSED: ("abgelehnt", "error", "keine weiteren Schritte"),
    OutcomeState.NO_RESULT: ("ohne Ergebnis", "error", "keine weiteren Schritte"),
    OutcomeState.UNDELIVERABLE: ("unzustellbar", "error", "keine weiteren Schritte"),
    OutcomeState.CLOSED: ("abgelöst", "neutral", "keine weiteren Schritte"),
}
"""The plan's table (U10): label, badge variant and next step, a dated step on AT."""


def outcome_rows(parsed: Parsed) -> list[_Element]:
    return parsed.by_class("outcome")


def badge_of(parsed: Parsed, row: _Element) -> tuple[str, str]:
    """The text and class of the first badge inside ``row``."""
    start = parsed.elements.index(row)
    badge = next(e for e in parsed.elements[start:] if "badge" in e.attrs.get("class", ""))
    return badge.text, badge.attrs["class"]


def state_of(parsed: Parsed, row: _Element) -> tuple[str, str]:
    """The state badge of the fold ``row`` is listed in."""
    (fold,) = [f for f in parsed.by_class("outcomes") if row.text in f.text]
    return badge_of(parsed, fold)


def groups(parsed: Parsed) -> list[tuple[str, bool, list[str]]]:
    """Each outcome group: its summary, whether it is open, and its brokers in order."""
    found = []
    for fold in parsed.by_class("outcomes"):
        start = parsed.elements.index(fold)
        summary = parsed.elements[start + 1]
        brokers = [
            e.text
            for e in parsed.elements[start:]
            if e.attrs.get("class") == "value" and e.text in fold.text
        ]
        rows = [row for row in outcome_rows(parsed) if row.text in fold.text]
        found.append(
            (
                summary.text,
                "open" in fold.attrs,
                [b for b in brokers if any(b in r.text for r in rows)],
            )
        )
    return found


class OutcomesTest(unittest.TestCase):
    """Covers R18: per broker the outcome, the deadline and the next automatic step."""

    def test_every_outcome_state_has_a_label_badge_and_next_step(self) -> None:
        for state in OutcomeState:
            with self.subTest(state=state):
                words = ui_text.OUTCOMES[state]
                self.assertIsInstance(words.badge, ui_text.Badge)
                self.assertEqual(
                    (words.label, words.badge.value, ui_text.next_step(words.step, AT)),
                    OUTCOME_WORDS[state],
                )

    def test_a_deleted_letter_shows_the_badge_and_no_further_step(self) -> None:
        parsed = Parsed(person_page(outcomes=(sent(state=OutcomeState.DELETED),)))

        (row,) = outcome_rows(parsed)
        self.assertEqual(state_of(parsed, row), ("gelöscht", "badge ok"))
        self.assertIn("keine weiteren Schritte", row.text)
        self.assertNotIn(" am ", row.text)
        self.assertIn(row.text, card(parsed, "Briefe").text)

    def test_a_line_names_the_broker_its_deadline_and_the_reminder_date(self) -> None:
        letter = sent(state=OutcomeState.ANSWERED, deadline_at=datetime(2027, 1, 15, 9, tzinfo=UTC))
        parsed = Parsed(person_page(outcomes=(letter,)))

        (row,) = outcome_rows(parsed)
        self.assertEqual(row.text, "Acme <Data>Frist bis 15.01.2027Erinnerung am 16.01.2027")

    def test_the_reminder_waits_14_days_after_a_rebuttal(self) -> None:
        letter = sent(
            state=OutcomeState.REBUTTED,
            deadline_at=datetime(2027, 1, 15, 9, tzinfo=UTC),
            rebutted_at=datetime(2027, 1, 10, 9, tzinfo=UTC),
        )
        (row,) = outcome_rows(Parsed(person_page(outcomes=(letter,))))

        self.assertTrue(row.text.endswith("Erinnerung am 24.01.2027"), row.text)

    def test_a_reminded_letter_shows_the_date_of_no_result_as_next_step(self) -> None:
        letter = sent(state=OutcomeState.REMINDED, reminded_at=datetime(2027, 1, 16, 9, tzinfo=UTC))
        parsed = Parsed(person_page(outcomes=(letter,)))

        (row,) = outcome_rows(parsed)
        self.assertEqual(state_of(parsed, row), ("erinnert", "badge warn"))
        self.assertTrue(row.text.endswith("ohne Ergebnis am 30.01.2027"), row.text)

    def test_a_demand_whose_rebuttal_was_refused_shows_the_reminder_after_the_deadline(
        self,
    ) -> None:
        """The rebuttal never goes again: the reminder follows a grace day past the deadline."""
        letter = sent(
            state=OutcomeState.DEMAND,
            deadline_at=datetime(2027, 1, 15, 9, tzinfo=UTC),
            rebuttal_refused=True,
        )
        (row,) = outcome_rows(Parsed(person_page(outcomes=(letter,))))

        self.assertTrue(row.text.endswith("Erinnerung am 16.01.2027"), row.text)

    def test_a_refused_reminder_shows_no_result_14_days_after_it_was_queued(self) -> None:
        for state in (OutcomeState.WAITING, OutcomeState.DEMAND):
            with self.subTest(state=state):
                letter = sent(
                    state=state,
                    deadline_at=datetime(2027, 1, 15, 9, tzinfo=UTC),
                    rebuttal_refused=state is OutcomeState.DEMAND,
                    reminder_refused_at=datetime(2027, 1, 16, 9, tzinfo=UTC),
                )
                (row,) = outcome_rows(Parsed(person_page(outcomes=(letter,))))

                self.assertTrue(row.text.endswith("ohne Ergebnis am 30.01.2027"), row.text)

    def test_a_bounced_letter_shows_the_resend_a_day_after_the_bounce(self) -> None:
        letter = sent(state=OutcomeState.BOUNCED, bounced_at=datetime(2026, 12, 18, 9, tzinfo=UTC))
        (row,) = outcome_rows(Parsed(person_page(outcomes=(letter,))))

        self.assertTrue(row.text.endswith("Neuversand am 19.12.2026"), row.text)

    def test_a_refused_letter_shows_the_error_badge(self) -> None:
        parsed = Parsed(person_page(outcomes=(sent(state=OutcomeState.REFUSED),)))

        (row,) = outcome_rows(parsed)
        self.assertEqual(state_of(parsed, row), ("abgelehnt", "badge error"))

    def test_the_delivery_state_shows_only_while_it_is_not_sent(self) -> None:
        letters = (sent(broker="Acme"), sent(broker="Beta", delivery=LetterState.UNKNOWN))
        parsed = Parsed(person_page(outcomes=letters))

        acme, beta = outcome_rows(parsed)
        self.assertNotIn("kam vielleicht an", acme.text)
        self.assertEqual(badge_of(parsed, beta), ("kam vielleicht an", "badge warn"))
        self.assertNotIn("wartet", beta.text)

    def test_a_redirect_says_where_the_letter_goes_or_asks_the_owner(self) -> None:
        on_domain = sent(
            broker="Named", state=OutcomeState.REDIRECT, redirect_to="dsar@broker.example.org"
        )
        foreign = sent(broker="Foreign", state=OutcomeState.REDIRECT)
        parsed = Parsed(person_page(outcomes=(on_domain, foreign)))

        other, named = outcome_rows(parsed)  # by deadline, then broker name
        self.assertEqual(state_of(parsed, named), ("andere Adresse genannt", "badge warn"))
        self.assertTrue(named.text.endswith("Brief geht an die genannte Adresse"), named.text)
        self.assertTrue(
            other.text.endswith("Adresse selbst prüfen: nicht die Domain des Brokers"), other.text
        )

    def test_the_reminder_waits_14_days_after_the_redirect(self) -> None:
        letter = sent(
            state=OutcomeState.REDIRECTED,
            deadline_at=datetime(2027, 1, 15, 9, tzinfo=UTC),
            redirect_to="dsar@broker.example.org",
            redirected_at=datetime(2027, 1, 12, 9, tzinfo=UTC),
        )
        (row,) = outcome_rows(Parsed(person_page(outcomes=(letter,))))

        self.assertTrue(row.text.endswith("Erinnerung am 26.01.2027"), row.text)

    def test_a_row_shows_no_state_badge_beside_its_fold(self) -> None:
        """The fold says the state; a badge on every row would repeat it."""
        letters = (
            sent(broker="Plain", deadline_at=datetime(2027, 1, 15, 9, tzinfo=UTC)),
            sent(broker="Receipt", state=OutcomeState.RECEIPT),
        )
        parsed = Parsed(person_page(outcomes=letters))

        receipt, plain = outcome_rows(parsed)
        self.assertEqual(plain.text, "PlainFrist bis 15.01.2027Erinnerung am 16.01.2027")
        for row in (receipt, plain):
            start = parsed.elements.index(row)
            inside = parsed.elements[start + 1 : start + 6]
            self.assertFalse(any("badge" in e.attrs.get("class", "") for e in inside))
        self.assertEqual(state_of(parsed, receipt), ("Eingang bestätigt", "badge"))
        self.assertEqual(state_of(parsed, plain), ("wartet", "badge"))

    def test_each_state_has_its_fold_and_news_come_before_plain_waiting(self) -> None:
        letters = (
            sent(broker="Early plain", deadline_at=AT + timedelta(days=5)),
            sent(
                broker="Late receipt",
                state=OutcomeState.RECEIPT,
                deadline_at=AT + timedelta(days=30),
            ),
            sent(
                broker="Answered", state=OutcomeState.ANSWERED, deadline_at=AT + timedelta(days=20)
            ),
            sent(broker="Later plain", deadline_at=AT + timedelta(days=9)),
        )
        parsed = Parsed(person_page(outcomes=letters))

        self.assertEqual(
            groups(parsed),
            [
                ("geantwortet (1)", False, ["Answered"]),
                ("Eingang bestätigt (1)", False, ["Late receipt"]),
                ("wartet (2)", False, ["Early plain", "Later plain"]),
            ],
        )

    def test_a_long_fold_shows_25_letters_and_folds_the_rest(self) -> None:
        letters = tuple(
            sent(broker=f"Broker {chr(65 + n // 26)}{chr(65 + n % 26)}") for n in range(30)
        )
        parsed = Parsed(person_page(outcomes=letters))

        (more,) = parsed.by_class("more-letters")
        self.assertEqual(more.tag, "details")
        self.assertNotIn("open", more.attrs)
        start = parsed.elements.index(more)
        self.assertEqual(parsed.elements[start + 1].text, "Weitere 5 anzeigen")
        rows = outcome_rows(parsed)
        self.assertEqual(len(rows), 30)
        self.assertEqual([row in rows[25:] for row in rows].count(True), 5)
        self.assertTrue(all(row.text in more.text for row in rows[25:]))
        self.assertFalse(any(row.text in more.text for row in rows[:25]))

    def test_overdue_and_steps_come_first_and_open_then_waiting_then_closed(self) -> None:
        """Overdue letters fold together, with their state; final ones come last, folded."""
        letters = (
            sent(broker="Waiting", deadline_at=AT + timedelta(days=30)),
            sent(broker="Deleted", state=OutcomeState.DELETED),
            sent(
                broker="Reminded",
                state=OutcomeState.REMINDED,
                deadline_at=AT - timedelta(days=20),
                reminded_at=AT - timedelta(days=18),
            ),
            sent(broker="Late", deadline_at=AT - timedelta(days=2)),
            sent(broker="Demand", state=OutcomeState.DEMAND, deadline_at=AT + timedelta(days=9)),
            sent(broker="Closed", state=OutcomeState.CLOSED, deadline_at=AT - timedelta(days=90)),
        )
        parsed = Parsed(person_page(outcomes=letters))

        self.assertEqual(
            groups(parsed),
            [
                ("überfällig (2)", True, ["Reminded", "Late"]),
                ("Formular/Ausweis verlangt (1)", True, ["Demand"]),
                ("wartet (1)", False, ["Waiting"]),
                ("gelöscht (1)", False, ["Deleted"]),
                ("abgelöst (1)", False, ["Closed"]),
            ],
        )

    def test_an_overdue_letter_says_so_and_one_within_its_grace_day_does_not(self) -> None:
        letters = (
            sent(broker="Late", deadline_at=AT - timedelta(days=1)),
            sent(broker="Grace", deadline_at=AT - timedelta(hours=23)),
        )
        parsed = Parsed(person_page(outcomes=letters))

        late, grace = outcome_rows(parsed)
        self.assertEqual(state_of(parsed, late), ("überfällig", "badge warn"))
        self.assertEqual(state_of(parsed, grace), ("wartet", "badge"))
        self.assertEqual(groups(parsed)[0][2], ["Late"])

    def test_an_overdue_letter_keeps_its_state_on_its_row(self) -> None:
        letter = sent(broker="Late", state=OutcomeState.RECEIPT, deadline_at=AT - timedelta(days=3))
        parsed = Parsed(person_page(outcomes=(letter,)))

        (row,) = outcome_rows(parsed)
        self.assertEqual(badge_of(parsed, row), ("Eingang bestätigt", "badge"))
        self.assertNotIn("überfällig", row.text)

    def test_a_final_letter_past_its_deadline_is_not_overdue(self) -> None:
        letter = sent(state=OutcomeState.NO_RESULT, deadline_at=AT - timedelta(days=60))
        parsed = Parsed(person_page(outcomes=(letter,)))

        (row,) = outcome_rows(parsed)
        self.assertNotIn("überfällig", row.text)
        self.assertEqual([summary for summary, _, _ in groups(parsed)], ["ohne Ergebnis (1)"])

    def test_sent_letters_keep_the_letters_card_and_the_continuation_line(self) -> None:
        """With nothing open the card stays, without the explanation of the open letters."""
        parsed = Parsed(person_page(outcomes=(sent(),), review=review(sent=1, sent_letters=1)))

        letters = card(parsed, "Briefe")
        (line,) = parsed.by_class("continuation")
        self.assertIn(line.text, letters.text)
        self.assertNotIn("So lautet der Brief je Gesetz", letters.text)
        self.assertEqual(parsed.by_class("law"), [])

    def test_a_sent_letter_without_an_outcome_keeps_the_continuation_line(self) -> None:
        parsed = Parsed(person_page(review=review(sent=1, sent_letters=1)))

        (line,) = parsed.by_class("continuation")
        self.assertIn(line.text, card(parsed, "Briefe").text)

    def test_a_waiting_next_round_is_listed_under_attention_without_a_broker(self) -> None:
        shown = dataclasses.replace(READY, attention=(UNKNOWN,))
        parsed = Parsed(person_page(review=shown, waiting_rounds=1, sending=True))

        status = card(parsed, "Stand")
        self.assertIn(
            "2 Zustellung unklar oder abgelehnt", [s.text for s in parsed.by_class("stat")]
        )
        rows = parsed.by_class("letter-row")
        self.assertEqual(len(rows), 2)
        round_row = rows[1]
        self.assertEqual(
            round_row.text,
            "Neue Rundewartet auf FreigabeDer Brief oder eine Adresse hat sich geändert;"
            " deshalb geht die neue Runde erst nach deiner Freigabe hinaus."
            " Freigeben über „Freigeben…“ unter „Briefe“.",
        )
        self.assertIn(round_row.text, status.text)
        self.assertNotIn("Acme", round_row.text)
        self.assertEqual(len(parsed.forms_to("requeue-letter")), 1)

    def test_several_waiting_rounds_share_one_row_and_count_each(self) -> None:
        parsed = Parsed(person_page(review=READY, waiting_rounds=2, sending=True))

        (row,) = parsed.by_class("letter-row")
        self.assertTrue(row.text.startswith("2 neue Rundenwartet auf Freigabe"), row.text)
        self.assertIn(
            "2 Zustellung unklar oder abgelehnt", [s.text for s in parsed.by_class("stat")]
        )

    def test_without_an_approval_button_the_round_row_points_nowhere(self) -> None:
        parsed = Parsed(person_page(review=READY, waiting_rounds=1, sending=False))

        (row,) = parsed.by_class("letter-row")
        self.assertNotIn("Freigeben über", row.text)


class ProgressBarTest(unittest.TestCase):
    """The letters card leads with how far the person's letters are, in a bar and in words."""

    LETTERS = (
        sent(broker="Deleted", state=OutcomeState.DELETED),
        sent(broker="No data", state=OutcomeState.NO_DATA),
        sent(broker="Refused", state=OutcomeState.REFUSED),
        sent(broker="Closed", state=OutcomeState.CLOSED),
        sent(broker="Demand", state=OutcomeState.DEMAND),
        sent(broker="Late", deadline_at=AT - timedelta(days=3)),
        sent(broker="Receipt", state=OutcomeState.RECEIPT),
        sent(broker="Waiting"),
    )

    def page(self, letters: int = 4) -> Parsed:
        shown = review(sent=7, sent_letters=7, approved=letters, letters=letters)
        return Parsed(person_page(outcomes=self.LETTERS, review=shown))

    def test_the_words_count_each_part_and_leave_out_closed_letters(self) -> None:
        """A letter closed by the next round counts there; a step or an overdue one needs one."""
        parsed = self.page()

        (progress,) = parsed.by_class("progress")
        self.assertIn(progress.text, card(parsed, "Briefe").text)
        (head,) = parsed.by_class("progress-head")
        self.assertEqual(head.text, "7 von 11 Briefen gesendet, 2 erledigt")
        self.assertEqual(
            [item.text for item in parsed.by_class("legend-item")],
            [
                "2 gelöscht oder keine Daten",
                "1 ohne Erfolg beendet",
                "2 braucht einen Schritt",
                "2 wartet auf Antwort",
                "4 noch nicht gesendet",
            ],
        )

    def test_the_bar_draws_each_part_as_its_share(self) -> None:
        parsed = self.page()

        (bar,) = parsed.by_tag("svg")
        self.assertEqual(bar.attrs.get("role"), "img")
        self.assertEqual(bar.attrs.get("aria-label"), "7 von 11 Briefen gesendet, 2 erledigt")
        rects = parsed.by_tag("rect")
        self.assertEqual(
            [(r.attrs["class"], r.attrs["x"], r.attrs["width"]) for r in rects],
            [
                ("part done", "0%", "18.18%"),
                ("part ended", "18.18%", "9.09%"),
                ("part step", "27.27%", "18.18%"),
                ("part waiting", "45.45%", "18.18%"),
                ("part unsent", "63.64%", "36.36%"),
            ],
        )

    def test_a_part_without_letters_is_left_out(self) -> None:
        parsed = self.page(letters=0)

        self.assertNotIn("noch nicht gesendet", parsed.text)
        self.assertEqual(len(parsed.by_tag("rect")), 4)

    def test_without_any_letter_there_is_no_bar(self) -> None:
        parsed = Parsed(person_page(review=review(letters=0)))

        self.assertEqual(parsed.by_class("progress"), [])


class PersonLayoutTest(unittest.TestCase):
    def test_contacts_and_regions_come_before_the_letters(self) -> None:
        parsed = Parsed(person_page(outcomes=(sent(),), review=review(sent=1, sent_letters=1)))

        cards = {"Stand", "Kontaktdaten", "Regionen", "Briefe"}
        headings = [e.text for e in parsed.by_tag("h2") if e.text in cards]
        self.assertEqual(headings, ["Stand", "Kontaktdaten", "Regionen", "Briefe"])

    def test_the_sent_letters_fill_the_width_in_a_grid(self) -> None:
        parsed = Parsed(person_page(outcomes=(sent(), sent(broker="Beta"))))

        (fold,) = parsed.by_class("outcomes")
        lists = [e for e in parsed.by_tag("ul") if e.text and e.text in fold.text]
        self.assertTrue(lists)
        self.assertTrue(all("grid" in e.attrs["class"].split() for e in lists))


class ResumeTest(unittest.TestCase):
    """Covers R16: with the continuation off and nothing open, the owner can switch it on."""

    PAUSED = review(sent=2, sent_letters=2, continuation=False)

    def openers(self, parsed: Parsed) -> list[_Element]:
        return [
            b
            for b in parsed.by_tag("button")
            if b.attrs.get("popovertarget") == "approve-all"
            and "popovertargetaction" not in b.attrs
        ]

    def test_the_approval_form_switches_the_continuation_on_again(self) -> None:
        parsed = Parsed(person_page(review=self.PAUSED, outcomes=(sent(),), sending=True))

        (opener,) = self.openers(parsed)
        self.assertEqual(opener.text, "Fortsetzung einschalten…")
        self.assertIn(opener.text, card(parsed, "Briefe").text)
        (dialog,) = by_id(parsed, "approve-all")
        self.assertEqual(
            dialog.text,
            "Automatische Fortsetzung einschalten"
            "Erinnerungen, Einwände, ein erneutes Senden nach einer Unzustellbarkeitsmeldung"
            " und die nächsten Runden gehen dann wieder ohne neue Freigabe hinaus, solange der"
            " Brief gleich bleibt.Ja, für diese Person wieder einschalten *"
            "AbbrechenJetzt einschalten",
        )
        form = parsed.form("approve-all")
        self.assertEqual((form.value("person"), form.value("digest")), ("7", DIGEST))

    def test_it_is_offered_only_when_off_after_a_sent_letter_with_sending_and_nothing_open(
        self,
    ) -> None:
        cases = {
            "paused": (self.PAUSED, True, True),
            "continuing": (dataclasses.replace(self.PAUSED, continuation=True), True, False),
            "only a letter of unknown delivery": (
                dataclasses.replace(self.PAUSED, sent_letters=0),
                True,
                True,
            ),
            "without SMTP settings": (self.PAUSED, False, False),
        }
        for name, (shown, sending, offered) in cases.items():
            with self.subTest(name):
                letters = (sent(delivery=LetterState.UNKNOWN),)
                parsed = Parsed(person_page(review=shown, outcomes=letters, sending=sending))
                self.assertEqual(len(self.openers(parsed)), int(offered))
                self.assertEqual(len(parsed.forms_to("approve-all")), int(offered))

    def test_nothing_is_offered_before_any_letter_went_out(self) -> None:
        shown = dataclasses.replace(self.PAUSED, sent_letters=0)
        parsed = Parsed(person_page(review=shown, sending=True))

        self.assertEqual(self.openers(parsed), [])
        self.assertEqual(parsed.forms_to("approve-all"), [])

    def test_with_something_to_approve_the_usual_dialog_switches_it_on_too(self) -> None:
        shown = dataclasses.replace(READY, sent_letters=2, continuation=False)
        parsed = Parsed(person_page(review=shown, sending=True))

        (opener,) = self.openers(parsed)
        self.assertEqual(opener.text, "Freigeben…")

    def test_the_unchanged_notice_says_the_continuation_is_on(self) -> None:
        self.assertEqual(
            ui_text.NOTICES[Notice.APPROVAL_UNCHANGED],
            "Es war schon alles freigegeben. Die automatische Fortsetzung ist an.",
        )


def readings(**values: object) -> metrics.Readings:
    found = dict(metrics.NOTHING.values) | {
        metric: value
        for name, value in values.items()
        for metric in metrics.SPECS
        if metric.value == name
    }
    return metrics.Readings(values=found, persons={})


FILLED = readings(
    letters_sent=12,
    answered=5,
    deleted=3,
    no_data=1,
    refused=0,
    undeliverable=2,
    reminders_sent=4,
    answer_rate=42.0,
    median_days_to_answer=12.0,
    overdue=1,
)


class StatisticsTest(unittest.TestCase):
    """Covers R21: the overview shows the sensors' numbers."""

    def test_before_any_letter_went_out_it_says_so(self) -> None:
        parsed = Parsed(overview())

        section = card(parsed, "Statistik")
        self.assertEqual(section.text, "StatistikNoch keine Anfragen gesendet")
        self.assertEqual(parsed.by_class("stat"), [])

    def test_numbers_without_a_counted_letter_still_show(self) -> None:
        """Letters handed over before the counters existed still have outcomes to measure."""
        for name, shown in {
            "overdue": readings(overdue=0),
            "answered": readings(answered=1),
        }.items():
            with self.subTest(name):
                parsed = Parsed(overview(metrics=shown))
                self.assertNotIn(ui_text.NO_LETTERS_SENT, parsed.text)
                self.assertEqual(len(parsed.by_class("stat")), 10)

    def test_counters_lead_then_rate_and_median_and_the_rest_folded(self) -> None:
        parsed = Parsed(overview(metrics=FILLED))

        tiles = [s.text for s in parsed.by_class("stat")]
        self.assertEqual(
            tiles,
            [
                "5 geantwortet",
                "3 gelöscht",
                "1 überfällig",
                "42 % Antwortquote",
                "12 Tage bis zur Antwort (Median)",
                "12 Briefe gesendet",
                "1 keine Daten",
                "0 abgelehnt",
                "2 unzustellbar",
                "4 Erinnerungen gesendet",
            ],
        )
        self.assertEqual(parsed.by_class("figures"), [])
        self.assertNotIn("Weitere Zahlen", parsed.text)

    def test_the_numbers_come_before_the_persons(self) -> None:
        parsed = Parsed(overview(persons=(person(),), metrics=FILLED))

        sections = [e.text.split("\n")[0][:9] for e in parsed.by_tag("section")]
        self.assertTrue(sections[0].startswith("Statistik"), sections)
        self.assertIn("Erika Muster", parsed.by_tag("section")[1].text)

    def test_unknown_values_show_a_dash_and_fractions_a_comma(self) -> None:
        cases = {
            "unknown": (
                readings(letters_sent=1),
                [
                    "0 geantwortet",
                    "0 gelöscht",
                    "– überfällig",
                    "– Antwortquote",
                    "– bis zur Antwort (Median)",
                ],
            ),
            "fractions": (
                readings(
                    letters_sent=3,
                    answered=2,
                    answer_rate=66.7,
                    median_days_to_answer=1.0,
                    overdue=0,
                ),
                [
                    "2 geantwortet",
                    "0 gelöscht",
                    "0 überfällig",
                    "67 % Antwortquote",
                    "1 Tag bis zur Antwort (Median)",
                ],
            ),
            "half days round up, as the card does": (
                readings(letters_sent=3, median_days_to_answer=10.5),
                [
                    "0 geantwortet",
                    "0 gelöscht",
                    "– überfällig",
                    "– Antwortquote",
                    "11 Tage bis zur Antwort (Median)",
                ],
            ),
        }
        for name, (shown, lead) in cases.items():
            with self.subTest(name):
                tiles = [s.text for s in Parsed(overview(metrics=shown)).by_class("stat")]
                self.assertEqual(tiles[:5], lead)

    def test_every_metric_has_a_label(self) -> None:
        for metric in metrics.SPECS:
            with self.subTest(metric=metric):
                label = ui_text.METRIC_LABELS[metric]
                self.assertTrue(label)


class RenameTest(unittest.TestCase):
    """Covers R29, AE10: a rename dialog beside the delete button."""

    def test_rename_opens_as_a_dialog_from_a_button_beside_delete(self) -> None:
        parsed = Parsed(person_page())

        (head,) = parsed.by_class("page-head")
        self.assertEqual(head.text, "Erika MusterUmbenennenPerson löschen")
        (dialog,) = by_id(parsed, "rename-person")
        self.assertEqual(
            dialog.attrs,
            {
                "class": "dialog",
                "id": "rename-person",
                "popover": None,
                "role": "dialog",
                "aria-labelledby": "rename-person-heading",
            },
        )
        self.assertNotIn("open", dialog.attrs)
        self.assertTrue(dialog.text.startswith("Person umbenennenEin Brief nennt die Person"))
        form = parsed.form("rename-person")
        self.assertEqual(
            (form.value("person"), form.value("csrf")), ("7", TOKENS[Form.RENAME_PERSON])
        )
        self.assertEqual(form.field("name").attrs["value"], "Erika Muster")
        self.assertEqual([b.text for b in form.by_tag("button")], ["Abbrechen", "Speichern"])

    def test_a_refused_name_shows_the_form_as_a_card_with_the_posted_name_and_error(self) -> None:
        refused = FormErrors(
            form=Form.RENAME_PERSON,
            person_id=7,
            values={"person": "7", "name": "Erika <2>"},
            errors={Field.NAME: FieldError(problem=Problem.NAME_NOT_USABLE)},
        )
        page = person_page(refill=refused)
        parsed = Parsed(page)

        (dialog,) = by_id(parsed, "rename-person")
        self.assertEqual(dialog.attrs["class"], "card")
        form = parsed.form("rename-person")
        self.assertEqual(form.field("name").attrs["value"], "Erika <2>")
        self.assertIn(b'value="Erika &lt;2&gt;"', page)
        (error,) = form.by_tag("p", id="rename-person-name-error")
        self.assertEqual(
            error.text,
            "Nur Buchstaben, Leerzeichen, Bindestriche, Apostrophe und Punkte;"
            " so kann ein Brief den Namen nennen.",
        )
        self.assertEqual([b.text for b in form.by_tag("button")], ["Speichern"])

    def test_the_add_form_words_the_name_rule_too(self) -> None:
        refused = FormErrors(
            form=Form.ADD_PERSON,
            person_id=None,
            values={"name": "Erika 2", "email": "e@example.org"},
            errors={Field.NAME: FieldError(problem=Problem.NAME_NOT_USABLE)},
        )
        parsed = Parsed(overview(refill=refused))

        (error,) = [e for e in parsed.by_class("field-error")]
        self.assertTrue(error.text.startswith("Nur Buchstaben, Leerzeichen"))

    def test_the_delete_dialog_names_the_sent_letters_and_what_replies_do(self) -> None:
        none_sent = Parsed(person_page())
        sent = Parsed(person_page(review=review(sent=3, sent_letters=2)))

        self.assertNotIn("Briefe gesendet", by_id(none_sent, "delete-person")[0].text)
        self.assertIn(
            "Bisher 2 Briefe gesendet. Antworten, die danach eintreffen, ordnet die App"
            " der Person nicht mehr zu.",
            by_id(sent, "delete-person")[0].text,
        )


class MailboxPageTest(unittest.TestCase):
    def test_page_says_status_and_test_use_the_settings_from_the_last_start(self) -> None:
        for mailbox in (MAILBOX, None):
            with self.subTest(configured=mailbox is not None):
                parsed = Parsed(mailbox_page(mailbox=mailbox))
                self.assertIn(
                    "Status und Test nutzen die Einstellungen vom letzten Start der App.",
                    parsed.text,
                )

    def test_the_sending_state_shows_in_the_setup_card(self) -> None:
        """Covers R16: the same line as on a person's page."""
        pause = Pause(until=AT, reason=PauseReason.RATE_LIMITED)
        cases = {
            "ready": ({}, "Versand bereit"),
            "paused": (
                {"pause": pause},
                "Versand pausiert bis 17.12.2026, 10:15:03 UTC: Der Mailserver bremst den Versand.",
            ),
            "off": ({"sending": False}, SENDING_OFF),
        }
        for name, (changes, text) in cases.items():
            with self.subTest(name):
                parsed = Parsed(mailbox_page(**changes))
                (line,) = parsed.by_class("sending")
                self.assertEqual(line.text, text)
                self.assertIn(text, card(parsed, "Einrichtung").text)

    def test_configured_mailbox_shows_server_and_port_only(self) -> None:
        page = mailbox_page()
        parsed = Parsed(page)

        terms = [
            (dt.text, dd.text)
            for dt, dd in zip(parsed.by_tag("dt"), parsed.by_tag("dd"), strict=True)
        ]
        self.assertEqual(terms, [("Server", "imap.example.org"), ("Port", "993")])
        for secret in (b"sentinel-user", b"sentinel-address", b"sentinel-password", b"Secret"):
            with self.subTest(secret=secret):
                self.assertNotIn(secret, page)
        self.assertNotIn("nicht eingerichtet", parsed.text)

    def test_configured_mailbox_offers_the_test(self) -> None:
        form = Parsed(mailbox_page()).form("mailbox-test")

        self.assertEqual(form.attrs["method"], "post")
        inputs = [e.attrs for e in form.by_tag("input")]
        self.assertEqual(
            inputs, [{"type": "hidden", "name": "csrf", "value": TOKENS[Form.MAILBOX_TEST]}]
        )
        (button,) = form.by_tag("button")
        self.assertEqual((button.attrs, button.text), ({"class": "button"}, "Verbindung testen"))

    def test_server_name_is_escaped(self) -> None:
        mailbox = MailboxSettings(
            host="<b>imap</b>.example.org",
            port=993,
            user="u",
            password=Secret("p"),
            address="a@example.org",
        )
        page = mailbox_page(mailbox=mailbox)

        self.assertIn(b"<dd>&lt;b&gt;imap&lt;/b&gt;.example.org</dd>", page)

    def test_without_mailbox_it_lists_the_setup_steps_and_offers_no_test(self) -> None:
        parsed = Parsed(mailbox_page(mailbox=None, sending=False))

        (state,) = parsed.by_class("state")
        self.assertEqual(
            (state.text, state.attrs["class"]), ("nicht eingerichtet", "badge warn state")
        )
        steps = [li.text for li in parsed.by_tag("li")]
        self.assertEqual(
            steps,
            [
                "Ein eigenes Mail-Konto für die App anlegen, etwa bei Gmail,"
                " und dort ein App-Passwort erzeugen.",
                "Server, Benutzer und App-Passwort im Tab „Konfiguration“ der App eintragen."
                " Den Tab öffnen nur Administratoren.",
                "Die App neu starten.",
                "Hier die Verbindung testen.",
            ],
        )
        (listing,) = parsed.by_tag("ol")
        self.assertEqual(listing.attrs, {"class": "steps"})
        self.assertEqual(parsed.by_tag("dl"), [])
        self.assertEqual(parsed.forms, [])
        self.assertIn("Der Test ist erst nach der Einrichtung möglich.", parsed.text)

    def test_configured_mailbox_says_so_and_where_it_is_changed(self) -> None:
        parsed = Parsed(mailbox_page())

        (state,) = parsed.by_class("state")
        self.assertEqual((state.text, state.attrs["class"]), ("eingerichtet", "badge ok state"))
        self.assertEqual(parsed.by_tag("ol"), [])
        self.assertIn(
            "Ändern lässt es sich im Tab „Konfiguration“ der App; danach die App neu starten.",
            parsed.text,
        )

    def test_page_says_what_the_work_mailbox_is_for(self) -> None:
        (lead,) = Parsed(mailbox_page()).by_class("lead")
        self.assertEqual(
            lead.text,
            "Ein gemeinsames Postfach für alle Personen. Die App liest dort Post von Brokern;"
            " von hier gehen auch die freigegebenen Anträge an die Broker.",
        )

    def test_before_the_first_test_it_says_no_test_yet(self) -> None:
        parsed = Parsed(mailbox_page())

        self.assertIn("Letzter Test: noch kein Test", parsed.text)
        self.assertEqual(parsed.by_class("result"), [])

    def test_a_login_the_sender_saw_refused_blocks_the_test_before_the_first_one(self) -> None:
        parsed = Parsed(mailbox_page(blocked=True))

        self.assertIn("Letzter Test: noch kein Test", parsed.text)
        (blocked,) = parsed.by_class("blocked")
        self.assertTrue(
            blocked.text.startswith("Bis zum nächsten Start der App läuft kein weiterer")
        )
        self.assertEqual(parsed.forms, [])

    def test_last_outcome_is_worded_with_its_time(self) -> None:
        cases = {
            Ok(roles=(FolderRole.MAIN, FolderRole.JUNK)): (
                "Verbindung erfolgreich. Gefundene Ordner: Hauptordner, Spam-Ordner."
            ),
            Ok(roles=(FolderRole.MAIN,)): "Verbindung erfolgreich. Gefundene Ordner: Hauptordner.",
            Ok(roles=()): "Verbindung erfolgreich. Gefundene Ordner: keine.",
            Failed(category=MailboxFailure.CONNECT): "Keine Verbindung zum Mailserver möglich.",
            Failed(category=MailboxFailure.TLS): "TLS-Prüfung des Mailservers fehlgeschlagen.",
            Failed(category=MailboxFailure.LOST): "Verbindung zum Mailserver abgebrochen.",
            Failed(category=MailboxFailure.PROTOCOL): "Unerwartete Antwort vom Mailserver.",
            Failed(category=MailboxFailure.LOGIN): "Anmeldung vom Mailserver abgelehnt.",
            Unexpected(name="<OSError>"): "Unerwarteter Fehler: <OSError>.",
        }
        for outcome, text in cases.items():
            with self.subTest(outcome=outcome):
                page = mailbox_page(last=LastCheck(outcome=outcome, at=AT))
                parsed = Parsed(page)
                (result,) = parsed.by_class("result")
                self.assertEqual(result.text, text)
                good = "ok" if isinstance(outcome, Ok) else "failed"
                self.assertEqual(result.attrs["class"], f"result {good}")
                self.assertIn("Letzter Test: 17.12.2026, 10:15:03 UTC", parsed.text)
                self.assertNotIn(b"<OSError>", page)

    def test_time_is_shown_in_utc(self) -> None:
        at = datetime(2026, 12, 17, 11, 15, 3, tzinfo=timezone(timedelta(hours=1)))
        parsed = Parsed(mailbox_page(last=LastCheck(outcome=Ok(roles=()), at=at)))

        self.assertIn("Letzter Test: 17.12.2026, 10:15:03 UTC", parsed.text)

    def test_refused_login_blocks_further_tests_until_restart(self) -> None:
        last = LastCheck(outcome=Failed(category=MailboxFailure.LOGIN), at=AT)
        for notice in (None, Notice.TEST_RUN, Notice.BLOCKED):
            with self.subTest(notice=notice):
                parsed = Parsed(mailbox_page(last=last, notice=notice, blocked=True))
                (blocked,) = parsed.by_class("blocked")
                self.assertTrue(
                    blocked.text.startswith("Bis zum nächsten Start der App läuft kein weiterer")
                )
                self.assertEqual(parsed.forms, [])

    def test_other_outcomes_keep_the_test_available(self) -> None:
        for outcome in (Ok(roles=()), Failed(category=MailboxFailure.CONNECT)):
            with self.subTest(outcome=outcome):
                parsed = Parsed(mailbox_page(last=LastCheck(outcome=outcome, at=AT)))
                self.assertEqual(parsed.by_class("blocked"), [])
                parsed.form("mailbox-test")

    def test_cooling_notice_says_when_the_next_test_may_run(self) -> None:
        last = LastCheck(outcome=Ok(roles=()), at=AT)
        cooling = Parsed(mailbox_page(last=last, notice=Notice.COOLING))
        other = Parsed(mailbox_page(last=last, notice=Notice.TEST_RUN))

        (notice,) = cooling.by_class("notice")
        self.assertEqual(
            notice.text,
            "Der letzte Test ist weniger als 60 Sekunden her. Bitte warte kurz und teste erneut.",
        )
        self.assertIn("Nächster Test frühestens um 17.12.2026, 10:16:03 UTC.", cooling.text)
        self.assertNotIn("Nächster Test", other.text)
        self.assertNotIn("Nächster Test", Parsed(mailbox_page(notice=Notice.COOLING)).text)

    def test_test_notices_are_worded(self) -> None:
        cases = {
            Notice.TEST_RUN: "Test ausgeführt; das Ergebnis steht unten.",
            Notice.BUSY: "Gerade läuft schon ein Test. Bitte lade die Seite gleich neu.",
            Notice.BLOCKED: "Kein weiterer Test bis zum Neustart der App.",
        }
        for notice, text in cases.items():
            with self.subTest(notice=notice):
                (shown,) = Parsed(mailbox_page(notice=notice)).by_class("notice")
                self.assertEqual(shown.text, text)


def every_page() -> dict[str, bytes]:
    """Every view in every state the tests know, rendered."""
    regions = (
        PersonRegion(code="atlantis", listed=False, first_buildout=False),
        PersonRegion(code="brazil", listed=True, first_buildout=False),
        PersonRegion(code="eu", listed=True, first_buildout=True),
    )
    refused = FormErrors(
        form=Form.ADD_IDENTITY,
        person_id=7,
        values={"person": "7", "kind": "phone", "status": "former", "phone": "/x"},
        errors={Field.PHONE: FieldError(problem=Problem.INVALID, detail="phone '/x' is bad")},
    )
    blocked = LastCheck(outcome=Failed(category=MailboxFailure.LOGIN), at=AT)
    pages = {f"fixed {page.value}": ui_pages.fixed_page(page) for page in FixedPage}
    pages |= {
        "overview empty": overview(),
        "overview": overview(persons=(person(),), banner=Banner.BUSY, notice=Notice.ADDED),
        "overview without mailbox": overview(persons=(person(),), mailbox_ready=False),
        "overview with statistics": overview(persons=(person(),), metrics=FILLED),
        "person": person_page(
            person=person(regions=regions),
            refill=refused,
            banner=Banner.LAST_CURRENT_EMAIL,
            notice=Notice.SAVED,
        ),
        "person without places": person_page(
            places=(), nothing_to_draft=NothingToDraft.NO_BROKER_LIST
        ),
        "person with drafts": person_page(review=review(drafts=12), notice=Notice.ADDED),
        "person with codes": person_page(
            person=person(identities=(ERIKA_MAIL, CodeItemTest.SECOND, CodeItemTest.FORMER)),
            sending=True,
            codes={11: CodeState.SENT, 14: CodeState.QUEUED},
            refill=FormErrors(
                form=Form.CONFIRM_CODE,
                person_id=7,
                values={"person": "7", "identity": "11"},
                errors={Field.CODE: FieldError(problem=Problem.NOT_A_CODE)},
            ),
            banner=Banner.CODE_WRONG,
            notice=Notice.CODE_QUEUED,
        ),
        "person with a code to ask for": person_page(sending=True, notice=Notice.CONFIRMED),
        "person with letters to approve": person_page(
            review=dataclasses.replace(
                READY,
                laws=(GDPR, CCPA),
                approved=2,
                sent=1,
                sent_letters=1,
                attention=(UNKNOWN, REFUSED),
            ),
            sending=True,
            pause=Pause(until=AT, reason=PauseReason.RATE_LIMITED),
            notice=Notice.APPROVED,
        ),
        "person with refused approval and rename": person_page(
            review=READY,
            sending=True,
            refill=FormErrors(
                form=Form.APPROVE_ALL,
                person_id=7,
                values={"person": "7", "digest": DIGEST},
                errors={Field.CONFIRM: FieldError(problem=Problem.REQUIRED)},
            ),
            banner=Banner.DATA_CHANGED,
        ),
        "person with a refused rename": person_page(
            refill=FormErrors(
                form=Form.RENAME_PERSON,
                person_id=7,
                values={"person": "7", "name": "Erika 2"},
                errors={Field.NAME: FieldError(problem=Problem.NAME_NOT_USABLE)},
            ),
        ),
        "person with outcomes and a waiting round": person_page(
            review=dataclasses.replace(READY, attention=(UNKNOWN,), sent=4, sent_letters=4),
            outcomes=tuple(
                sent(broker=f"Broker {state}", state=state, deadline_at=AT - timedelta(days=3))
                for state in OutcomeState
            )
            + (sent(broker="Unclear", delivery=LetterState.UNKNOWN),),
            waiting_rounds=1,
            sending=True,
        ),
        "person with the continuation off": person_page(
            review=review(sent=1, sent_letters=1, continuation=False),
            outcomes=(sent(state=OutcomeState.DELETED),),
            sending=True,
            notice=Notice.APPROVAL_UNCHANGED,
        ),
        "person with drafts outside the first build-out": person_page(
            review=review(drafts=2), nothing_to_draft=NothingToDraft.OUTSIDE_FIRST_BUILDOUT
        ),
        "person without region": person_page(
            nothing_to_draft=NothingToDraft.NO_REGION, notice=Notice.REMOVED
        ),
        "mailbox": mailbox_page(last=LastCheck(outcome=Ok(roles=()), at=AT)),
        "mailbox cooling": mailbox_page(
            last=LastCheck(outcome=Ok(roles=()), at=AT), notice=Notice.COOLING
        ),
        "mailbox blocked": mailbox_page(last=blocked, notice=Notice.BLOCKED, blocked=True),
        "mailbox not configured": mailbox_page(mailbox=None, sending=False),
        "mailbox paused": mailbox_page(pause=Pause(until=AT, reason=PauseReason.SPAM)),
        "mailbox untested": mailbox_page(),
    }
    return pages


HTML_TAGS = frozenset(
    "html head meta title link body header nav main a h1 h2 p section ul ol li form input"
    " button div label span fieldset legend dl dt dd details summary strong pre svg rect".split()
)
"""Every tag the panel writes, lowercase as the pages write them."""

_ROUTE = re.compile(r"\./|mailbox|style\.css|person\?id=[1-9][0-9]*")


class PageSafetyTest(unittest.TestCase):
    def test_links_and_targets_are_relative_routes(self) -> None:
        for name, page in every_page().items():
            for element in Parsed(page).elements:
                for attr in ("href", "action", "src"):
                    value = element.attrs.get(attr)
                    if value is None:
                        continue
                    with self.subTest(page=name, attr=attr, value=value):
                        self.assertFalse(value.startswith("/"))
                        self.assertIsNone(_SCHEME.match(value))
                        if attr == "action":
                            self.assertIn(value, set(Form))
                        else:
                            self.assertRegex(value, rf"\A(?:{_ROUTE.pattern})\Z")

    def test_no_script_event_handler_or_inline_style(self) -> None:
        for name, page in every_page().items():
            with self.subTest(page=name):
                self.assertNotIn(b"<script", page.lower())
                for element in Parsed(page).elements:
                    self.assertNotEqual(element.tag, "script")
                    for attr in element.attrs:
                        self.assertFalse(attr.startswith("on"), attr)
                        self.assertNotEqual(attr, "style")

    def test_every_element_is_a_known_lowercase_html_tag(self) -> None:
        for name, page in every_page().items():
            for element in Parsed(page).elements:
                with self.subTest(page=name, tag=element.raw_tag):
                    self.assertIn(element.raw_tag, HTML_TAGS)

    def test_every_form_posts_with_its_own_token(self) -> None:
        for name, page in every_page().items():
            for form in Parsed(page).forms:
                with self.subTest(page=name, action=form.attrs["action"]):
                    self.assertEqual(form.attrs["method"], "post")
                    self.assertEqual(form.value("csrf"), TOKENS[Form(form.attrs["action"])])
                    self.assertEqual(form.field("csrf").attrs["type"], "hidden")

    def test_every_page_is_a_german_document_with_the_stylesheet(self) -> None:
        for name, page in every_page().items():
            with self.subTest(page=name):
                parsed = Parsed(page)
                self.assertTrue(page.startswith(b'<!DOCTYPE html>\n<html lang="de">'))
                (link,) = parsed.by_tag("link")
                self.assertEqual(link.attrs, {"rel": "stylesheet", "href": "style.css"})

    def test_every_class_a_page_uses_has_a_rule_in_the_stylesheet(self) -> None:
        classes = {
            name
            for page in every_page().values()
            for element in Parsed(page).elements
            for name in (element.attrs.get("class") or "").split()
        }
        self.assertGreater(len(classes), 10)
        for name in sorted(classes):
            with self.subTest(cls=name):
                self.assertRegex(STYLE, rf"\.{re.escape(name)}(?![\w-])")

    def test_a_button_class_styles_nothing_but_buttons(self) -> None:
        """A class shared by a button and a text line lets the line's margin move the
        button: in a row, "Als veraltet markieren" sat 4px below "Löschen"."""
        on_buttons: set[str] = set()
        on_others: set[str] = set()
        for page in every_page().values():
            for element in Parsed(page).elements:
                names = set((element.attrs.get("class") or "").split())
                (on_buttons if "button" in names else on_others).update(names)
        self.assertGreater(len(on_buttons), 3)
        self.assertEqual(on_buttons & on_others, set())


STYLE = (importlib.resources.files("databroker_shield") / "style.css").read_text("utf-8")
_DARK_BLOCK = re.compile(
    r"@media \(prefers-color-scheme: dark\)\s*\{\s*:root\s*\{(?P<body>[^{}]*)\}\s*\}"
)
_ROOT_BLOCK = re.compile(r":root\s*\{(?P<body>[^{}]*)\}")
_RULE = re.compile(r"(?P<selector>[^{}]+)\{(?P<body>[^{}]*)\}")
_HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
_VAR = re.compile(r"var\((--[a-z0-9-]+)\)")
SURFACES = ("--bg", "--card")
"""The backgrounds text without its own background sits on: the page and a card."""


def style_rules() -> dict[str, dict[str, str]]:
    """Each rule's declarations by its selector, without the comment before it."""
    return {
        rule["selector"].split("*/")[-1].strip(): declarations(rule["body"])
        for rule in _RULE.finditer(STYLE)
    }


def declarations(body: str) -> dict[str, str]:
    pairs = (part.split(":", 1) for part in body.split(";") if ":" in part)
    return {name.strip(): value.strip() for name, value in pairs}


def colours(body: str) -> dict[str, str]:
    found = declarations(body)
    for value in found.values():
        if not re.fullmatch(r"#[0-9a-f]{6}", value):
            raise AssertionError(f"colour token {value!r} is not a six-digit lowercase hex")
    return found


def schemes() -> tuple[dict[str, str], dict[str, str], str]:
    """Light tokens, dark tokens, and the rules outside both token blocks."""
    dark = _DARK_BLOCK.search(STYLE)
    assert dark is not None
    rest = STYLE[: dark.start()] + STYLE[dark.end() :]
    light = _ROOT_BLOCK.search(rest)
    assert light is not None
    rules = rest[: light.start()] + rest[light.end() :]
    return colours(light["body"]), colours(dark["body"]), rules


def colour_pairs(rules: str) -> set[tuple[str, str]]:
    """Each text colour with the background it is drawn on, from the rules."""
    pairs = set()
    for rule in _RULE.finditer(rules):
        found = declarations(rule["body"])
        if "color" not in found:
            continue
        (foreground,) = _VAR.fullmatch(found["color"]).groups()  # type: ignore[union-attr]
        background = found.get("background-color")
        if background is None:
            pairs |= {(foreground, surface) for surface in SURFACES}
        else:
            pairs.add((foreground, _VAR.fullmatch(background)[1]))  # type: ignore[index]
    return pairs


def luminance(colour: str) -> float:
    channels = (int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5))
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(first: str, second: str) -> float:
    lighter, darker = sorted((luminance(first), luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


class StyleSheetTest(unittest.TestCase):
    def test_contrast_formula(self) -> None:
        self.assertAlmostEqual(contrast("#000000", "#ffffff"), 21.0)
        self.assertAlmostEqual(contrast("#ffffff", "#ffffff"), 1.0)
        self.assertAlmostEqual(contrast("#777777", "#ffffff"), 4.48, places=2)

    def test_every_text_pair_reaches_4_5_to_1_in_light_and_dark(self) -> None:
        light, dark, rules = schemes()
        pairs = colour_pairs(rules)
        expected = {
            ("--text", "--bg"),
            ("--text", "--card"),
            ("--link", "--bg"),
            ("--link", "--card"),
            ("--muted", "--card"),
            ("--error", "--card"),
            ("--on-button", "--button"),
            ("--on-danger", "--danger"),
            ("--notice-text", "--notice-bg"),
            ("--banner-text", "--banner-bg"),
        }
        self.assertLessEqual(expected, pairs)
        for scheme, tokens in (("light", light), ("dark", dark)):
            for foreground, background in sorted(pairs):
                with self.subTest(scheme=scheme, fg=foreground, bg=background):
                    ratio = contrast(tokens[foreground], tokens[background])
                    self.assertGreaterEqual(ratio, 4.5)

    def test_both_schemes_define_the_same_tokens_with_ha_colours(self) -> None:
        light, dark, _ = schemes()

        self.assertEqual(set(light), set(dark))
        self.assertEqual((light["--primary"], dark["--primary"]), ("#009ac7", "#18bcf2"))
        # HA's neutral text, background and card colours (frontend color.globals.ts).
        self.assertEqual((light["--text"], dark["--text"]), ("#141414", "#e1e1e1"))
        self.assertEqual((light["--muted"], dark["--muted"]), ("#5e5e5e", "#9b9b9b"))
        self.assertEqual((light["--bg"], dark["--bg"]), ("#fafafa", "#111111"))
        self.assertEqual((light["--card"], dark["--card"]), ("#ffffff", "#1c1c1c"))
        # HA's loud danger fill: red-50 in light, red-40 in dark.
        self.assertEqual((light["--danger"], dark["--danger"]), ("#dc3146", "#b30532"))
        self.assertEqual(dark["--button"], "#18bcf2")
        self.assertLess(luminance(light["--button"]), luminance(light["--primary"]))
        self.assertLess(luminance(light["--link"]), luminance(light["--primary"]))
        self.assertLess(luminance(dark["--on-button"]), 0.05)

    def test_colours_come_only_from_the_token_blocks(self) -> None:
        _, _, rules = schemes()

        self.assertEqual(_HEX.findall(rules), [])
        self.assertEqual(STYLE.count("@media"), 1)
        for rule in _RULE.finditer(rules):
            for name, value in declarations(rule["body"]).items():
                if name in {"color", "background-color"}:
                    with self.subTest(selector=rule["selector"].strip(), name=name):
                        self.assertRegex(value, rf"\A{_VAR.pattern}\Z")

    def test_no_font_or_asset_is_loaded(self) -> None:
        for forbidden in ("url(", "@import", "@font-face"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, STYLE)
        self.assertRegex(STYLE, r"font-family: Roboto, ")

    def test_ha_shapes(self) -> None:
        rules = style_rules()
        # ha-card: 12px corners, a divider border, no shadow.
        self.assertEqual(rules[".card"]["border-radius"], "12px")
        self.assertEqual(rules[".card"]["border"], "1px solid var(--border)")
        self.assertNotIn("box-shadow", rules[".card"])
        # ha-button: 40px pill, 16px inline padding, medium weight.
        self.assertEqual(rules[".button"]["height"], "40px")
        self.assertEqual(rules[".button"]["border-radius"], "9999px")
        self.assertEqual(rules[".button"]["padding"], "0 16px")
        self.assertEqual(rules[".button"]["font-weight"], "500")
        # A row's own buttons are plain: no fill of their own.
        for variant in (".button.secondary", ".button.danger"):
            with self.subTest(variant=variant):
                self.assertEqual(rules[variant]["background-color"], "var(--card)")
        # ha-formfield: a tick's text in body size beside its box, centred on it.
        tick = rules[".field.confirm label"]
        self.assertEqual(tick["display"], "flex")
        self.assertEqual(tick["align-items"], "center")
        self.assertEqual(tick["gap"], "8px")
        self.assertEqual(tick["font-size"], "14px")
        self.assertEqual(tick["color"], "var(--text)")
        # A dialog's action stays greyed, as HA's disabled button, until its tick is set.
        waiting = rules[
            'form:has(input[type="checkbox"][required]:not(:checked)) .button:not(.secondary)'
        ]
        self.assertEqual(waiting["opacity"], "0.38")
        self.assertEqual(waiting["pointer-events"], "none")
        # A filled text field: tinted fill, a bottom line, top corners rounded.
        field = rules['input[type="text"]']
        self.assertEqual(field["background-color"], "var(--field)")
        self.assertEqual(field["border-bottom"], "1px solid var(--field-line)")
        self.assertEqual(field["border-radius"], "4px 4px 0 0")

    def test_spacing_stays_on_the_4px_grid(self) -> None:
        spacing = {"margin", "padding", "gap", "row-gap", "column-gap"}
        lengths = [
            int(n)
            for rule in _RULE.finditer(STYLE)
            for name, value in declarations(rule["body"]).items()
            if name.split("-")[0] in spacing or name in spacing
            for n in re.findall(r"(\d+)px", value)
        ]
        self.assertGreater(len(lengths), 20)
        self.assertEqual({n for n in lengths if n % 4 and n != 2}, set())


def outline(page: bytes) -> list[str]:
    """Every element inside ``main`` as ``tag.class``, in document order."""
    elements = Parsed(page).elements
    start = next(i for i, element in enumerate(elements) if element.tag == "main")
    return [
        ".".join([element.tag, *(element.attrs.get("class") or "").split()])
        for element in elements[start + 1 :]
    ]


FIELD = ["div.field", "label", "span.required", "input"]
STATUS = ["fieldset.field", "legend", "label", "input", "label", "input"]
ADD_IDENTITY = ["form", "input", "input", "input"]


class OutlineTest(unittest.TestCase):
    """The element structure the stylesheet relies on, per view."""

    def test_overview(self) -> None:
        self.assertEqual(
            outline(overview(persons=(person(),), notice=Notice.ADDED, mailbox_ready=False)),
            [
                "h1",
                "p.notice",
                "p.setup",
                "a",
                "section.card",
                "ul.list",
                "li.item.person",
                "a.row-link",
                "span.value",
                "span.supporting",
                "span.badge.warn",
                "details.add",
                "summary",
                "form",
                "input",
                *FIELD,
                *FIELD,
                "p.hint",
                "div.form-actions",
                "button.button",
                "section.card",
                "h2",
                "p.empty",
            ],
        )
        stat = ["p.stat", "span.stat-num", "span.stat-label"]
        self.assertEqual(
            outline(overview(metrics=FILLED))[:35],
            ["h1", "section.card", "h2", "div.stats", *stat * 10, "section.card"],
        )
        self.assertEqual(
            outline(overview())[:5],
            ["h1", "section.card", "div.empty-state", "strong", "p"],
        )

    def test_person(self) -> None:
        page = person_page(
            person=person(
                identities=(ERIKA_MAIL,),
                regions=(PersonRegion(code="brazil", listed=True, first_buildout=False),),
            ),
            places=PLACES[2:3],
            banner=Banner.BUSY,
            review=review(drafts=4),
            nothing_to_draft=NothingToDraft.OUTSIDE_FIRST_BUILDOUT,
        )
        add_identity = ["details.add", "summary", *ADD_IDENTITY]
        stat = ["p.stat", "span.stat-num", "span.stat-label"]
        self.assertEqual(
            outline(page),
            [
                "a.back",
                "div.page-head",
                "h1",
                "div.head-actions",
                "button.button.secondary",
                "button.button.danger",
                "p.banner",
                "div.dialog",
                "div.dialog-box",
                "h2",
                "p",
                "form",
                "input",
                "input",
                *FIELD,
                "div.dialog-actions",
                "button.button.secondary",
                "button.button",
                "div.dialog",
                "div.dialog-box",
                "h2",
                "p",
                "form",
                "input",
                "input",
                "div.field.confirm",
                "label",
                "input",
                "span",
                "span.required",
                "div.dialog-actions",
                "button.button.secondary",
                "button.button.loud-danger",
                "section.card",
                "h2",
                "div.stats",
                *stat * 6,
                "p.hint",
                "p.empty",
                "p.sending",
                "span.badge",
                "div.columns",
                "section.card",
                "h2",
                "p.setup",
                "ul.list",
                "li.item.identity",
                "div.item-text",
                "span.value",
                "span.supporting",
                "span",
                "span.badge",
                "span.badge.warn",
                "div.actions",
                "form",
                *["input"] * 4,
                "button.button.secondary",
                "form",
                *["input"] * 3,
                "button.button.danger",
                *add_identity,
                *FIELD,
                "p.hint",
                *STATUS,
                "div.form-actions",
                "button.button",
                *add_identity,
                *FIELD,
                "p.hint",
                *STATUS,
                "div.form-actions",
                "button.button",
                *add_identity,
                *FIELD * 4,
                "p.hint",
                *STATUS,
                "div.form-actions",
                "button.button",
                "section.card",
                "h2",
                "ul.list",
                "li.item.region",
                "div.item-text",
                "span.value",
                "span.supporting",
                "span.badge",
                "div.actions",
                "form",
                *["input"] * 3,
                "button.button.secondary",
                "details.add",
                "summary",
                "p.empty",
                "details.more",
                "summary",
                "p.hint",
                "p",
            ],
        )

    def test_mailbox(self) -> None:
        last = LastCheck(outcome=Failed(category=MailboxFailure.LOGIN), at=AT)
        intro = ["h1", "p.lead"]
        setup = ["section.card", "div.card-head", "h2", "span.badge.ok.state"]
        test = ["section.card", "h2", "p.hint"]
        self.assertEqual(
            outline(mailbox_page(last=last, notice=Notice.COOLING, blocked=True)),
            [
                *intro,
                "p.notice",
                *setup,
                *["dl", "dt", "dd", "dt", "dd"],
                "p.sending",
                "span.badge.warn",
                "p.hint",
                *test,
                *["p", "p.result.failed", "p.blocked", "p.hint"],
            ],
        )
        self.assertEqual(
            outline(mailbox_page(mailbox=None, sending=False)),
            [
                *intro,
                "section.card",
                "div.card-head",
                "h2",
                "span.badge.warn.state",
                "ol.steps",
                *["li"] * 4,
                "p.sending",
                "span.badge",
                "p.hint",
                *test,
                "p.empty",
            ],
        )
        self.assertEqual(
            outline(mailbox_page())[-5:],
            ["p", "div.card-actions", "form", "input", "button.button"],
        )

    def test_fixed_page(self) -> None:
        self.assertEqual(outline(ui_pages.fixed_page(FixedPage.ERROR)), ["h1", "p.card", "p", "a"])


def texts(page: bytes, tag: str) -> list[str]:
    return [element.text for element in Parsed(page).by_tag(tag)]


class HeadingsAndLinkageTest(unittest.TestCase):
    """Headings, fixed texts, button labels and the ids that tie errors to fields."""

    def test_overview_headings(self) -> None:
        page = overview()

        self.assertEqual(texts(page, "title"), ["Personen – Databroker Shield"])
        self.assertEqual(texts(page, "h1"), ["Personen"])
        self.assertEqual(texts(page, "h2"), ["Statistik"])
        self.assertEqual(texts(page, "summary"), ["Person hinzufügen"])

    def test_person_headings_and_buttons(self) -> None:
        page = person_page(person=person(identities=(ERIKA_MAIL,)))
        parsed = Parsed(page)

        self.assertEqual(texts(page, "title"), ["Erika Muster – Databroker Shield"])
        for kind in ("email", "phone", "postal_address"):
            with self.subTest(kind=kind):
                form = parsed.form("add-identity", kind=kind)
                self.assertEqual([b.text for b in form.by_tag("button")], ["Hinzufügen"])
                ids = [radio.attrs["id"] for radio in form.fields("status")]
                self.assertEqual(ids, [f"add-{kind}-status-current", f"add-{kind}-status-former"])
        picker = parsed.form("add-region")
        self.assertEqual([b.text for b in picker.by_tag("button")], ["Hinzufügen"])

    def test_unlisted_region_is_marked_with_a_warning_badge(self) -> None:
        regions = (PersonRegion(code="atlantis", listed=False, first_buildout=False),)
        parsed = Parsed(person_page(person=person(regions=regions)))

        (item,) = parsed.by_class("region")
        badges = [(e.tag, e.attrs.get("class"), e.text) for e in parsed.by_class("warn")]
        self.assertEqual(
            badges,
            [
                ("span", "badge warn", "unbestätigt – noch nicht geschützt"),
                ("span", "badge warn", "nicht mehr gelistet"),
            ],
        )

    def test_region_and_confirm_errors_are_tied_to_their_fields(self) -> None:
        cases = {
            Form.ADD_REGION: ("region", "add-region-region", Problem.NOT_LISTED),
            Form.DELETE_PERSON: ("confirm", "delete-person-confirm", Problem.REQUIRED),
        }
        for form, (name, field_id, problem) in cases.items():
            with self.subTest(form=form):
                refill = FormErrors(
                    form=form,
                    person_id=7,
                    values={"person": "7"},
                    errors={Field(name): FieldError(problem=problem)},
                )
                parsed = Parsed(person_page(refill=refill)).form(form.value)
                # A radio group ties each of its buttons to the error.
                for field in parsed.fields(name):
                    self.assertEqual(field.attrs["aria-describedby"], f"{field_id}-error")
                (error,) = parsed.by_tag("p", id=f"{field_id}-error")
                self.assertEqual(error.attrs["class"], "field-error")

    def test_fresh_fields_carry_no_error_linkage(self) -> None:
        parsed = Parsed(person_page())

        for form, name in (("add-region", "region"), ("delete-person", "confirm")):
            with self.subTest(form=form):
                for field in parsed.form(form).fields(name):
                    self.assertNotIn("aria-describedby", field.attrs)
                    self.assertNotIn("aria-invalid", field.attrs)

    def test_mailbox_headings_and_explanations(self) -> None:
        page = mailbox_page()

        self.assertEqual(texts(page, "title"), ["Arbeits-Postfach – Databroker Shield"])
        self.assertEqual(texts(page, "h1"), ["Arbeits-Postfach"])
        self.assertEqual(texts(page, "h2"), ["Einrichtung", "Verbindungstest"])
        self.assertEqual(
            [e.text for e in Parsed(page).by_class("hint")],
            [
                "Status und Test nutzen die Einstellungen vom letzten Start der App."
                " Ändern lässt es sich im Tab „Konfiguration“ der App; danach die App neu starten.",
                "Der Test verbindet sich per TLS, meldet sich an, listet die Ordner und meldet"
                " sich ab. Er liest und sendet keine Mail.",
            ],
        )

    def test_attribute_names_lose_only_one_trailing_underscore(self) -> None:
        parsed = Parsed(person_page())

        self.assertTrue(all("class_" not in e.attrs for e in parsed.elements))
        labels = parsed.by_tag("label")
        self.assertTrue(labels)
        self.assertTrue(all("for" in label.attrs for label in labels))

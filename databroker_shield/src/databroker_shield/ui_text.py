"""Every German text of the panel, and the fixed codes that select one.

This module owns the panel's wording, as ``report`` owns the command line's.
Its texts are plain and unescaped; ``ui_pages`` escapes every text it puts
into a page. A function here may repeat a value, such as a server name, which
the page escapes as well.
"""

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from enum import Enum, StrEnum

from databroker_shield.imap_client import MailboxFailure
from databroker_shield.mailbox_check import CheckOutcome, Failed, Ok, Unexpected
from databroker_shield.matching import FolderRole
from databroker_shield.people import IdentityKind, IdentityStatus, PostalAddress
from databroker_shield.requests import NothingToDraft
from databroker_shield.ui_forms import Problem


class Notice(StrEnum):
    """What a redirected page reports; the value is the code in its ``done`` query."""

    ADDED = "added"
    SAVED = "saved"
    DELETED = "deleted"
    REMOVED = "removed"
    UNCHANGED = "unchanged"
    TEST_RUN = "test-run"
    BUSY = "busy"
    COOLING = "cooling"
    BLOCKED = "blocked"
    DRAFTED = "drafted"
    DISCARDED = "discarded"


class Banner(StrEnum):
    """Why an action was not carried out; shown at the top of the page it came from."""

    LAST_CURRENT_EMAIL = "last-current-email"
    BUSY = "busy"


class FixedPage(Enum):
    """A page that shows no data: the same bytes for every user and request."""

    NO_USER = "no-user"
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not-found"
    ERROR = "error"
    RETRY = "retry"
    BAD_REQUEST = "bad-request"


APP_NAME = "Databroker Shield"
NAV_PERSONS = "Personen"
NAV_MAILBOX = "Postfach"
BACK_TO_OVERVIEW = "Zur Übersicht"
REQUIRED_MARK = "*"


def title(heading: str) -> str:
    return f"{heading} – {APP_NAME}"


BUSY = "Gerade beschäftigt, bitte erneut senden."

FIXED_PAGES: Mapping[FixedPage, tuple[str, str]] = {
    FixedPage.NO_USER: (
        "Kein Home-Assistant-Nutzer",
        "Diese Seite ist nur über die Seitenleiste von Home Assistant erreichbar.",
    ),
    FixedPage.FORBIDDEN: (
        "Formular abgelaufen",
        "Das Formular ist ungültig oder veraltet, etwa nach einem Neustart der App."
        " Bitte lade die Seite neu und sende das Formular erneut.",
    ),
    FixedPage.NOT_FOUND: ("Nicht gefunden", "Diese Seite oder dieser Eintrag existiert nicht."),
    FixedPage.ERROR: (
        "Unerwarteter Fehler",
        "Die Anfrage konnte nicht bearbeitet werden. Bitte versuche es später erneut.",
    ),
    FixedPage.RETRY: (
        "Gerade beschäftigt, bitte erneut senden",
        "Die Datenbank ist gerade belegt. Bitte lade die Seite neu oder sende erneut.",
    ),
    FixedPage.BAD_REQUEST: ("Ungültige Anfrage", "Diese Anfrage kann die App nicht bearbeiten."),
}
"""Heading and text of each fixed page."""

NOTICES: Mapping[Notice, str] = {
    Notice.ADDED: "Hinzugefügt.",
    Notice.SAVED: "Gespeichert.",
    Notice.DELETED: "Gelöscht.",
    Notice.REMOVED: "Entfernt.",
    Notice.UNCHANGED: "War schon vorhanden; nichts geändert.",
    Notice.TEST_RUN: "Test ausgeführt; das Ergebnis steht unten.",
    Notice.BUSY: "Gerade läuft schon ein Test. Bitte lade die Seite gleich neu.",
    Notice.COOLING: (
        "Der letzte Test ist weniger als 60 Sekunden her. Bitte warte kurz und teste erneut."
    ),
    Notice.BLOCKED: "Kein weiterer Test bis zum Neustart der App.",
    Notice.DRAFTED: "Entwürfe angelegt; nichts wurde gesendet.",
    Notice.DISCARDED: "Alle Entwürfe verworfen.",
}

BANNERS: Mapping[Banner, str] = {
    Banner.LAST_CURRENT_EMAIL: (
        "Eine Person behält mindestens eine aktuelle Mail-Adresse."
        " Füge erst eine weitere hinzu oder lösche die ganze Person."
    ),
    Banner.BUSY: BUSY,
}

# Overview
PERSONS_HEADING = "Personen"
NO_PERSONS = "Noch keine Person angelegt."
FIRST_PERSON_HINT = (
    "Lege dich selbst oder ein Familienmitglied an."
    " Danach wählst du Regionen und legst Antrags-Entwürfe an."
)
REGION_MISSING = "Region fehlt"
MAILBOX_MISSING = (
    "Das Arbeits-Postfach ist noch nicht eingerichtet."
    " Ohne Postfach findet die App keine Post von Brokern."
)
SET_UP_MAILBOX = "Postfach einrichten"


def region_count(count: int) -> str:
    return "1 Region" if count == 1 else f"{count} Regionen"


ADD_PERSON_HEADING = "Person hinzufügen"
NAME_LABEL = "Name"
FIRST_EMAIL_HINT = "Wird unbestätigt gespeichert – noch nicht geschützt."
ADD_BUTTON = "Hinzufügen"

# Person page
BACK_TO_PERSONS = "Alle Personen"
CONTACTS_HEADING = "Kontaktdaten"
KIND_ADD_HEADINGS: Mapping[IdentityKind, str] = {
    IdentityKind.EMAIL: "Mail-Adresse hinzufügen",
    IdentityKind.PHONE: "Telefonnummer hinzufügen",
    IdentityKind.POSTAL_ADDRESS: "Postanschrift hinzufügen",
}
STATUS_LEGEND = "Status"
STATUSES: Mapping[IdentityStatus, str] = {
    IdentityStatus.CURRENT: "aktuell",
    IdentityStatus.FORMER: "veraltet",
}
MARK_AS: Mapping[IdentityStatus, str] = {
    IdentityStatus.CURRENT: "Als aktuell markieren",
    IdentityStatus.FORMER: "Als veraltet markieren",
}
UNCONFIRMED = "unbestätigt – noch nicht geschützt"
DELETE_BUTTON = "Löschen"
EMAIL_LABEL = "Mail-Adresse"
PHONE_LABEL = "Telefonnummer"
POSTAL_LABEL = "Postanschrift"
KIND_LABELS: Mapping[IdentityKind, str] = {
    IdentityKind.EMAIL: EMAIL_LABEL,
    IdentityKind.PHONE: PHONE_LABEL,
    IdentityKind.POSTAL_ADDRESS: POSTAL_LABEL,
}
"""The kind of a contact entry, shown in its row."""
PHONE_HINT = "International, beginnend mit +."
STREET_LABEL = "Straße und Hausnummer"
POSTAL_CODE_LABEL = "Postleitzahl"
CITY_LABEL = "Ort"
COUNTRY_LABEL = "Land"
COUNTRY_HINT = "Zweistelliger Ländercode, etwa DE oder US."

REGIONS_HEADING = "Regionen"
NO_REGIONS = "Noch keine Region gewählt."
REGION_LABEL = "Region"
ADD_REGION_HEADING = "Region hinzufügen"
NO_REQUESTS_YET = "noch keine Anträge (Erstausbau EU/USA)"
"""What a region outside the first build-out gets, by the settled decision."""
MORE_REGIONS_HEADING = "Weitere Länder (noch keine Anträge)"
MORE_REGIONS_TEXT = "Für diese Länder legt die App noch keine Anträge an."
ALL_REGIONS_CHOSEN = "Alle Regionen, für die es Anträge gibt, sind gewählt."
NOT_LISTED = "nicht mehr gelistet"
REMOVE_BUTTON = "Entfernen"
REGIONS_AFTER_SYNC = (
    "Regionen stehen nach der ersten erfolgreichen Synchronisierung der Broker-Liste zur Wahl."
)

STATUS_HEADING = "Stand"
STAT_REGIONS = "Regionen"
STAT_BROKERS = "zutreffende Broker"
STAT_DRAFTS = "Entwürfe"
DRAFTS_NOT_SENT = "Entwürfe werden noch nicht gesendet."
CREATE_DRAFTS_BUTTON = "Entwürfe anlegen"
DISCARD_DRAFTS_BUTTON = "Alle Entwürfe verwerfen"
NO_REGION_FOR_DRAFTS = "Wähle zuerst eine Region; dann lassen sich Entwürfe anlegen."
NOTHING_TO_DRAFT: Mapping[NothingToDraft, str] = {
    NothingToDraft.NO_BROKER_LIST: REGIONS_AFTER_SYNC,
    NothingToDraft.NO_REGION: NO_REGION_FOR_DRAFTS,
    NothingToDraft.OUTSIDE_FIRST_BUILDOUT: NO_REQUESTS_YET,
}
"""Why a press can draft nothing; shown instead of the create button."""


DELETE_PERSON_HEADING = "Person löschen"
DELETE_PERSON_TEXT = (
    "Löscht die Person mit allen Mail-Adressen, Telefonnummern, Postanschriften,"
    " Regionen und Antrags-Entwürfen. Frühere Backups enthalten die Daten weiterhin."
)
DELETE_PERSON_CONFIRM = "Ja, diese Person endgültig löschen"
DELETE_PERSON_BUTTON = "Person löschen"
CANCEL_BUTTON = "Abbrechen"

PROBLEMS: Mapping[Problem, str] = {
    Problem.REQUIRED: "Bitte ausfüllen.",
    Problem.TOO_LONG: "Höchstens {limit} Zeichen.",
    Problem.INVALID: "Ungültige Eingabe.",
    Problem.NOT_LISTED: "Diese Region steht nicht zur Wahl.",
}


def problem_text(problem: Problem, limit: int | None) -> str:
    return PROBLEMS[problem].format(limit=limit)


def postal_line(address: PostalAddress) -> str:
    return f"{address.street}, {address.postal_code} {address.city}, {address.country}"


# Mailbox page
MAILBOX_HEADING = "Arbeits-Postfach"
MAILBOX_EXPLAINED = (
    "Ein gemeinsames Postfach für alle Personen. Die App liest dort Post von Brokern;"
    " später gehen auch die Anträge von hier aus."
)
SETUP_HEADING = "Einrichtung"
CONFIGURED = "eingerichtet"
NOT_CONFIGURED = "nicht eingerichtet"
SETUP_STEPS = (
    "Ein eigenes Mail-Konto für die App anlegen, etwa bei Gmail,"
    " und dort ein App-Passwort erzeugen.",
    "Server, Benutzer und App-Passwort im Tab „Konfiguration“ der App eintragen."
    " Den Tab öffnen nur Administratoren.",
    "Die App neu starten.",
    "Hier die Verbindung testen.",
)
"""How a work mailbox gets set up, in order; the page lists them while there is none."""
SETTINGS_FROM_START = (
    "Status und Test nutzen die Einstellungen vom letzten Start der App."
    " Ändern lässt es sich im Tab „Konfiguration“ der App; danach die App neu starten."
)
TEST_AFTER_SETUP = "Der Test ist erst nach der Einrichtung möglich."
SERVER_LABEL = "Server"
PORT_LABEL = "Port"
TEST_HEADING = "Verbindungstest"
TEST_EXPLAINED = (
    "Der Test verbindet sich per TLS, meldet sich an, listet die Ordner und meldet sich ab."
    " Er liest und sendet keine Mail."
)
TEST_BUTTON = "Verbindung testen"
NO_TEST_YET = "Letzter Test: noch kein Test"
BLOCKED_UNTIL_RESTART = (
    "Bis zum nächsten Start der App läuft kein weiterer Test, damit der Mailserver"
    " das Konto nicht sperrt. Prüfe das App-Passwort im Tab „Konfiguration“."
)

FAILURES: Mapping[MailboxFailure, str] = {
    MailboxFailure.CONNECT: "Keine Verbindung zum Mailserver möglich",
    MailboxFailure.TLS: "TLS-Prüfung des Mailservers fehlgeschlagen",
    MailboxFailure.LOGIN: "Anmeldung vom Mailserver abgelehnt",
    MailboxFailure.LOST: "Verbindung zum Mailserver abgebrochen",
    MailboxFailure.PROTOCOL: "Unerwartete Antwort vom Mailserver",
}
FOLDER_ROLES: Mapping[FolderRole, str] = {
    FolderRole.MAIN: "Hauptordner",
    FolderRole.JUNK: "Spam-Ordner",
}


def moment(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%d.%m.%Y, %H:%M:%S UTC")


def last_test(at: datetime) -> str:
    return f"Letzter Test: {moment(at)}"


def next_test(at: datetime) -> str:
    return f"Nächster Test frühestens um {moment(at)}."


def outcome_text(outcome: CheckOutcome) -> str:
    match outcome:
        case Ok(roles=roles):
            return f"Verbindung erfolgreich. Gefundene Ordner: {_roles(roles)}."
        case Failed(category=category):
            return f"{FAILURES[category]}."
        case Unexpected(name=name):
            return f"Unerwarteter Fehler: {name}."


def _roles(roles: Iterable[FolderRole]) -> str:
    return ", ".join(FOLDER_ROLES[role] for role in roles) or "keine"

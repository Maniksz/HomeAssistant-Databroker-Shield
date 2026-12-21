"""Every German text of the panel, and the fixed codes that select one.

This module owns the panel's wording, as ``report`` owns the command line's.
Its texts are plain and unescaped; ``ui_pages`` escapes every text it puts
into a page. A function here may repeat a value, such as a server name, which
the page escapes as well.
"""

import dataclasses
import math
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from enum import Enum, StrEnum

from databroker_shield.imap_client import MailboxFailure
from databroker_shield.mailbox_check import CheckOutcome, Failed, Ok, Unexpected
from databroker_shield.matching import FolderRole
from databroker_shield.metrics import Counter, Gauge, Metric, Tally, Value
from databroker_shield.people import IdentityKind, IdentityStatus, PostalAddress
from databroker_shield.requests import LetterState, NothingToDraft, OutcomeState
from databroker_shield.sending import Hold, PauseReason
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
    CODE_QUEUED = "code-queued"
    CONFIRMED = "confirmed"
    APPROVED = "approved"
    APPROVAL_UNCHANGED = "approval-unchanged"
    WITHDRAWN = "withdrawn"
    WITHDRAWN_IN_TRANSIT = "withdrawn-in-transit"
    REQUEUED = "requeued"
    REQUEUE_NEEDS_APPROVAL = "requeue-needs-approval"


class Banner(StrEnum):
    """Why an action was not carried out; shown at the top of the page it came from."""

    LAST_CURRENT_EMAIL = "last-current-email"
    BUSY = "busy"
    CODE_WORK_MAILBOX = "code-work-mailbox"
    CODE_TOO_SOON = "code-too-soon"
    CODE_LIMIT = "code-limit"
    CODE_WRONG = "code-wrong"
    CODE_EXPIRED = "code-expired"
    NO_CODE = "no-code"
    DATA_CHANGED = "data-changed"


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
    Notice.CODE_QUEUED: "Der Code wird gleich an die Adresse gesendet. Er gilt 24 Stunden.",
    Notice.CONFIRMED: "Adresse bestätigt; sie ist jetzt geschützt.",
    Notice.APPROVED: "Freigegeben. Die Briefe gehen nach und nach unter dem Tageslimit hinaus.",
    Notice.APPROVAL_UNCHANGED: (
        "Es war schon alles freigegeben. Die automatische Fortsetzung ist an."
    ),
    Notice.WITHDRAWN: "Freigabe zurückgenommen; die Anträge sind wieder Entwürfe.",
    Notice.WITHDRAWN_IN_TRANSIT: (
        "Freigabe zurückgenommen. Ein Brief wird gerade an den Mailserver übergeben;"
        " kommt die Übergabe nicht zustande, werden seine Anträge wieder Entwürfe."
    ),
    Notice.REQUEUED: "Der Brief wird erneut gesendet.",
    Notice.REQUEUE_NEEDS_APPROVAL: (
        "Die Freigabe für diesen Brief wurde zurückgenommen; seine Anträge sind wieder"
        " Entwürfe. Er geht erst nach einer neuen Freigabe hinaus."
    ),
}

BANNERS: Mapping[Banner, str] = {
    Banner.LAST_CURRENT_EMAIL: (
        "Eine Person behält mindestens eine aktuelle Mail-Adresse."
        " Füge erst eine weitere hinzu oder lösche die ganze Person."
    ),
    Banner.BUSY: BUSY,
    Banner.CODE_WORK_MAILBOX: (
        "Das ist das Arbeits-Postfach selbst. Es kann keine Adresse einer Person sein;"
        " dafür geht kein Code hinaus."
    ),
    Banner.CODE_TOO_SOON: "Ein neuer Code geht frühestens 10 Minuten nach dem letzten.",
    Banner.CODE_LIMIT: (
        "Höchstens 3 Codes am Tag je Adresse und je Person, die sie anfordert."
        " Bitte versuche es morgen erneut."
    ),
    Banner.CODE_WRONG: "Der Code stimmt nicht. Nach fünf falschen Eingaben verfällt er.",
    Banner.CODE_EXPIRED: "Der Code ist abgelaufen. Lass dir einen neuen senden.",
    Banner.NO_CODE: "Für diese Adresse gilt gerade kein Code. Lass dir einen neuen senden.",
    Banner.DATA_CHANGED: (
        "Die Daten haben sich geändert, bitte erneut prüfen. Nichts wurde freigegeben."
    ),
}

# Overview
PERSONS_HEADING = "Personen"
STATISTICS_HEADING = "Statistik"
NO_LETTERS_SENT = "Noch keine Anfragen gesendet"
OVERDUE = "überfällig"
METRIC_LABELS: Mapping[Metric, str] = {
    Tally.LETTERS_SENT: "Briefe gesendet",
    Counter.ANSWERED: "geantwortet",
    Counter.DELETED: "gelöscht",
    Counter.NO_DATA: "keine Daten",
    Counter.REFUSED: "abgelehnt",
    Counter.UNDELIVERABLE: "unzustellbar",
    Tally.REMINDERS_SENT: "Erinnerungen gesendet",
    Gauge.ANSWER_RATE: "Antwortquote",
    Gauge.MEDIAN_DAYS_TO_ANSWER: "bis zur Antwort (Median)",
    Gauge.OVERDUE: OVERDUE,
}
"""The label under each metric's value; the value carries the unit where it needs one."""
UNKNOWN = "–"


def metric_value(metric: Metric, value: Value) -> str:
    """A metric's value as the tile shows it: "42 %", "12 Tage", or "–" while unknown."""
    if value is None:
        return UNKNOWN
    whole = _whole(value)
    match metric:
        case Gauge.ANSWER_RATE:
            return f"{whole} %"
        case Gauge.MEDIAN_DAYS_TO_ANSWER:
            return "1 Tag" if whole == 1 else f"{whole} Tage"
        case _:
            return str(whole)


def _whole(value: float) -> int:
    """The value rounded half up to a whole number, as the card's Math.round does."""
    return math.floor(value + 0.5)


NO_PERSONS = "Noch keine Person angelegt."
FIRST_PERSON_HINT = (
    "Lege dich selbst oder ein Familienmitglied an."
    " Danach wählst du Regionen; die Antrags-Entwürfe entstehen von selbst."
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
CONFIRMED = "bestätigt – geschützt"
REQUEST_CODE_BUTTON = "Code senden"
RESEND_CODE_BUTTON = "Neuen Code senden"
CODE_SENDING = "Code wird gesendet"
CODE_LABEL = "Code aus der Mail"
CONFIRM_CODE_BUTTON = "Bestätigen"
SENDING_MISSING = (
    "Mail-Adressen lassen sich erst bestätigen, wenn die App Mails senden kann:"
    " SMTP-Server im Tab „Konfiguration“ der App eintragen und die App neu starten."
)
"""Shown instead of the code buttons while the app started without SMTP settings (R21)."""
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
STAT_APPROVED = "freigegeben"
STAT_SENT = "gesendet"
STAT_ATTENTION = "Zustellung unklar oder abgelehnt"
DRAFTS_FOLLOW_REGIONS = (
    "Entwürfe folgen den Regionen der Person von selbst. Gesendet wird erst, wenn du sie freigibst."
)
NO_REGION_FOR_DRAFTS = "Wähle eine Region; dann entstehen die Entwürfe von selbst."
NOTHING_TO_DRAFT: Mapping[NothingToDraft, str] = {
    NothingToDraft.NO_BROKER_LIST: REGIONS_AFTER_SYNC,
    NothingToDraft.NO_REGION: NO_REGION_FOR_DRAFTS,
    NothingToDraft.OUTSIDE_FIRST_BUILDOUT: NO_REQUESTS_YET,
}
"""Why the person gets no draft now; shown below the counts."""

HOLDS: Mapping[Hold, str] = {
    Hold.NO_OWNER: "gehört keinem Home-Assistant-Nutzer",
    Hold.NO_CONFIRMED_ADDRESS: "wartet auf eine bestätigte Mail-Adresse",
    Hold.NAME_NOT_USABLE: (
        "Der Name enthält Zeichen, die ein Brief nicht nennen kann; bitte umbenennen"
    ),
    Hold.NO_LONGER_APPLIES: "Broker gilt nicht mehr für die Regionen",
    Hold.NO_MAIL_CONTACT: "nur per Formular, keine Mail-Adresse",
    Hold.INTERVAL: "Broker in den letzten 6 Monaten schon angeschrieben",
}
"""Why a draft may not go out, as R10 checks it."""


def drafts_count(count: int) -> str:
    return "1 Entwurf" if count == 1 else f"{count} Entwürfe"


def letters_count(count: int) -> str:
    return "1 Brief" if count == 1 else f"{count} Briefe"


def held(hold: Hold, count: int) -> str:
    return f"{drafts_count(count)}: {HOLDS[hold]}"


SENDING_OFF = "Versand aus"
SENDING_OFF_TEXT = (
    "Zum Senden den SMTP-Server im Tab „Konfiguration“ der App eintragen und die App neu starten."
)
SENDING_READY = "Versand bereit"
SENDING_PAUSED = "Versand pausiert"
SENDING_BLOCKED = "Versand gestoppt"
SENDING_BLOCKED_TEXT = (
    "Der Mailserver hat die Anmeldung abgelehnt. Bis zum nächsten Start der App wird nichts"
    " gesendet. Prüfe das App-Passwort im Tab „Konfiguration“."
)
PAUSE_REASONS: Mapping[PauseReason, str] = {
    PauseReason.QUOTA: "Der Mailserver meldet sein Tageslimit erreicht",
    PauseReason.RATE_LIMITED: "Der Mailserver bremst den Versand",
    PauseReason.SPAM: "Der Mailserver hält die Mails für Spam",
}


def paused_until(until: datetime, reason: PauseReason) -> str:
    return f"bis {moment(until)}: {PAUSE_REASONS[reason]}."


ATTENTION_STATES: Mapping[LetterState, str] = {
    LetterState.UNKNOWN: "kam vielleicht an",
    LetterState.REFUSED: "nicht zugestellt",
}
DUPLICATE_HINT = "Erneutes Senden kann einen zweiten Brief bringen."
REQUEUE_BUTTON = "Erneut senden"
WITHDRAW_BUTTON = "Freigabe zurücknehmen"
WITHDRAW_TEXT = "Danach ruhen Erinnerungen, Einwände und spätere Runden bis zur nächsten Freigabe."

LETTERS_HEADING = "Briefe"
LETTERS_EXPLAINED = (
    "So lautet der Brief je Gesetz an jeden Broker, mit Name und bestätigten Mail-Adressen."
    " Broker-Name und Aktenzeichen setzt die App beim Senden ein."
)
CONTINUATION_ON = "Automatische Fortsetzung: an"
CONTINUATION_ON_TEXT = (
    "Erinnerungen, Einwände und die nächsten Runden gehen ohne neue Freigabe hinaus,"
    " solange der Brief gleich bleibt."
)
CONTINUATION_OFF = "Automatische Fortsetzung: aus"
CONTINUATION_OFF_TEXT = "Erinnerungen, Einwände und spätere Runden ruhen bis zur nächsten Freigabe."
RECIPIENTS = "Broker und ihre Adressen"
FORM_ONLY = "nur per Formular"


def law_summary(name: str, brokers: int) -> str:
    return f"{name} – {brokers} Broker"


APPROVE_BUTTON = "Freigeben…"
APPROVE_HEADING = "Anträge freigeben"
APPROVE_TEXT = (
    "Die App sendet jedem Broker einen Brief vom Arbeits-Postfach, nach und nach unter dem"
    " Tageslimit. Neue Broker warten auf die nächste Freigabe."
)
APPROVE_COVERS = (
    "Die Freigabe gilt auch für Erinnerungen, Einwände gegen verlangte Formulare oder Ausweise,"
    " ein erneutes Senden nach einer Unzustellbarkeitsmeldung und die nächsten Runden,"
    " solange der Brief gleich bleibt."
)
APPROVE_CONFIRM = (
    "Ja, die Person ist einverstanden, dass die App diese Anträge in ihrem Namen sendet"
)
APPROVE_NOW = "Jetzt freigeben"


RESUME_BUTTON = "Fortsetzung einschalten…"
RESUME_HEADING = "Automatische Fortsetzung einschalten"
RESUME_TEXT = (
    "Erinnerungen, Einwände, ein erneutes Senden nach einer Unzustellbarkeitsmeldung und die"
    " nächsten Runden gehen dann wieder ohne neue Freigabe hinaus, solange der Brief gleich"
    " bleibt."
)
RESUME_CONFIRM = "Ja, für diese Person wieder einschalten"
RESUME_NOW = "Jetzt einschalten"


class Badge(StrEnum):
    """How loud an outcome's badge is."""

    NEUTRAL = "neutral"
    WARN = "warn"
    OK = "ok"
    ERROR = "error"


class NextStep(Enum):
    """What the app does next for a letter; a dated step names the day it is due."""

    REMINDER = "reminder"
    REBUTTAL = "rebuttal"
    NO_RESULT = "no-result"
    RESEND = "resend"
    REDIRECT = "redirect"
    """The letter goes to the address the broker named."""
    CHECK_ADDRESS = "check-address"
    """The named address is not on the broker's domain, or there were several."""
    NONE = "none"


@dataclasses.dataclass(frozen=True, slots=True)
class OutcomeWords:
    label: str
    badge: Badge
    step: NextStep


OUTCOMES: Mapping[OutcomeState, OutcomeWords] = {
    OutcomeState.WAITING: OutcomeWords("wartet", Badge.NEUTRAL, NextStep.REMINDER),
    OutcomeState.RECEIPT: OutcomeWords("Eingang bestätigt", Badge.NEUTRAL, NextStep.REMINDER),
    OutcomeState.ANSWERED: OutcomeWords("geantwortet", Badge.NEUTRAL, NextStep.REMINDER),
    OutcomeState.EXTENDED: OutcomeWords("verlängert", Badge.NEUTRAL, NextStep.REMINDER),
    OutcomeState.DEMAND: OutcomeWords("Formular/Ausweis verlangt", Badge.WARN, NextStep.REBUTTAL),
    OutcomeState.REBUTTED: OutcomeWords("Einspruch gesendet", Badge.WARN, NextStep.REMINDER),
    OutcomeState.REDIRECT: OutcomeWords("andere Adresse genannt", Badge.WARN, NextStep.REDIRECT),
    OutcomeState.REDIRECTED: OutcomeWords(
        "an genannte Adresse gesendet", Badge.NEUTRAL, NextStep.REMINDER
    ),
    OutcomeState.REMINDED: OutcomeWords("erinnert", Badge.WARN, NextStep.NO_RESULT),
    OutcomeState.BOUNCED: OutcomeWords(
        "unzustellbar, Neuversand folgt", Badge.WARN, NextStep.RESEND
    ),
    OutcomeState.DELETED: OutcomeWords("gelöscht", Badge.OK, NextStep.NONE),
    OutcomeState.NO_DATA: OutcomeWords("keine Daten", Badge.OK, NextStep.NONE),
    OutcomeState.REFUSED: OutcomeWords("abgelehnt", Badge.ERROR, NextStep.NONE),
    OutcomeState.NO_RESULT: OutcomeWords("ohne Ergebnis", Badge.ERROR, NextStep.NONE),
    OutcomeState.UNDELIVERABLE: OutcomeWords("unzustellbar", Badge.ERROR, NextStep.NONE),
    OutcomeState.CLOSED: OutcomeWords("abgelöst", Badge.NEUTRAL, NextStep.NONE),
}
"""Each outcome's label, badge and next step on the person's page (R18)."""

_DATED_STEPS: Mapping[NextStep, str] = {
    NextStep.REMINDER: "Erinnerung am {}",
    NextStep.NO_RESULT: "ohne Ergebnis am {}",
    NextStep.RESEND: "Neuversand am {}",
}
_PLAIN_STEPS: Mapping[NextStep, str] = {
    NextStep.REBUTTAL: "Einspruch geht raus",
    NextStep.REDIRECT: "Brief geht an die genannte Adresse",
    NextStep.CHECK_ADDRESS: "Adresse selbst prüfen: nicht die Domain des Brokers",
    NextStep.NONE: "keine weiteren Schritte",
}


def next_step(step: NextStep, at: datetime | None) -> str | None:
    """The step's text; a dated step without its day has none."""
    if step in _PLAIN_STEPS:
        return _PLAIN_STEPS[step]
    return None if at is None else _DATED_STEPS[step].format(day(at))


def deadline(at: datetime) -> str:
    return f"Frist bis {day(at)}"


class Part(Enum):
    """The parts of the letters card's progress bar, in the order drawn."""

    DONE = "done"
    ENDED = "ended"
    STEP = "step"
    WAITING = "waiting"
    UNSENT = "unsent"


PARTS: Mapping[Part, str] = {
    Part.DONE: "gelöscht oder keine Daten",
    Part.ENDED: "ohne Erfolg beendet",
    Part.STEP: "braucht einen Schritt",
    Part.WAITING: "wartet auf Antwort",
    Part.UNSENT: "noch nicht gesendet",
}


def progress(sent: int, total: int, done: int) -> str:
    return f"{sent} von {total} Briefen gesendet, {done} erledigt"


def fold_count(count: int) -> str:
    return f"({count})"


def more_letters(count: int) -> str:
    return f"Weitere {count} anzeigen"


ROUND_WAITING = "wartet auf Freigabe"
ROUND_WAITING_TEXT = (
    "Der Brief oder eine Adresse hat sich geändert;"
    " deshalb geht die neue Runde erst nach deiner Freigabe hinaus."
)
ROUND_WAITING_POINTER = "Freigeben über „Freigeben…“ unter „Briefe“."


def waiting_rounds(count: int) -> str:
    return "Neue Runde" if count == 1 else f"{count} neue Runden"


def law_drafts(name: str, count: int) -> str:
    return f"{name}: {drafts_count(count)}"


def estimate(letters: int, days: int) -> str:
    return f"{letters_count(letters)}, beim Tageslimit ≈ {days} Tage"


RENAME_BUTTON = "Umbenennen"
RENAME_HEADING = "Person umbenennen"
RENAME_TEXT = "Ein Brief nennt die Person mit diesem Namen."
SAVE_BUTTON = "Speichern"


DELETE_PERSON_HEADING = "Person löschen"
DELETE_PERSON_TEXT = (
    "Löscht die Person mit allen Mail-Adressen, Telefonnummern, Postanschriften,"
    " Regionen, Anträgen und Briefen. Frühere Backups enthalten die Daten weiterhin."
)
DELETE_PERSON_CONFIRM = "Ja, diese Person endgültig löschen"
DELETE_PERSON_BUTTON = "Person löschen"


def delete_letters(count: int) -> str:
    """What deleting does to the person's letters; shown once any was sent."""
    return (
        f"Bisher {letters_count(count)} gesendet. Antworten, die danach eintreffen, ordnet die App"
        " der Person nicht mehr zu."
    )


CANCEL_BUTTON = "Abbrechen"

PROBLEMS: Mapping[Problem, str] = {
    Problem.REQUIRED: "Bitte ausfüllen.",
    Problem.TOO_LONG: "Höchstens {limit} Zeichen.",
    Problem.INVALID: "Ungültige Eingabe.",
    Problem.NOT_LISTED: "Diese Region steht nicht zur Wahl.",
    Problem.NOT_A_CODE: "Bitte die sechs Ziffern aus der Mail eingeben.",
    Problem.NAME_NOT_USABLE: (
        "Nur Buchstaben, Leerzeichen, Bindestriche, Apostrophe und Punkte;"
        " so kann ein Brief den Namen nennen."
    ),
}


def problem_text(problem: Problem, limit: int | None) -> str:
    return PROBLEMS[problem].format(limit=limit)


def postal_line(address: PostalAddress) -> str:
    return f"{address.street}, {address.postal_code} {address.city}, {address.country}"


# Mailbox page
MAILBOX_HEADING = "Arbeits-Postfach"
MAILBOX_EXPLAINED = (
    "Ein gemeinsames Postfach für alle Personen. Die App liest dort Post von Brokern;"
    " von hier gehen auch die freigegebenen Anträge an die Broker."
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


def day(at: datetime) -> str:
    """The day of ``at`` in UTC, as ``moment`` counts it."""
    return at.astimezone(UTC).strftime("%d.%m.%Y")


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

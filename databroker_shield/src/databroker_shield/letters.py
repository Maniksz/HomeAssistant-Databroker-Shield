"""The request letter, its preview and the code mail, rendered from fixed templates.

Pure module: plain values in, one ``EmailMessage`` or one text out. No
database, no clock, no network. Randomness only where a value must be
unguessable: ``new_reference`` and ``new_message_id`` take their random bytes
from a function the caller may replace, and the renderers take the results as
values, so the sender can store them before anything goes out.

A letter goes to one broker in the person's voice and covers every law of the
person's approved requests to it. It names the person and the person's
confirmed addresses, current and former, and nothing else about them: a phone
number, a postal address or an unconfirmed address never reaches this module's
output, because ``data_subject`` keeps only confirmed email addresses. It names
the work mailbox only as the address the mail comes from, so the preview needs
no mail settings.

The preview of a law is the same text as a letter covering that law alone,
with placeholders for the broker part, the reference and an earlier round. Its
SHA-256 (``text_sha``) and the SHA-256 of the broker part as rendered
(``broker_sha``) let approval and the sender compare what the owner saw with
what would go out.

The letter asks for the broker's answer at the address it comes from, the work
mailbox the app reads, and asks it not to write to the listed addresses, which
the app never reads and which only serve to find the person's data.

Follow-ups are fixed English texts that thread to the original letter: a
reminder, a rebuttal of a form or ID demand, and a resend of the letter itself.
They are not part of ``text_sha``, so changing them needs no new approval, and
they carry nothing about the person the letter did not. ``TEMPLATE_SENTENCES``
lists the fixed sentences of every mail to a broker, so a reply quoting one is
not read as the broker's own words.

The code mail is a fixed German text whose only variable is the code.
"""

import base64
import dataclasses
import hashlib
import re
import secrets
from collections.abc import Callable, Mapping
from datetime import date
from email.message import EmailMessage

from databroker_shield.people import Email, Person
from databroker_shield.sync import StoredRecord
from databroker_shield.upstream import Law, RecordKey, RecordKind

FIXED_SUBJECT = "Data protection request"
PLACEHOLDER_BROKER = "<broker name>"
PLACEHOLDER_REFERENCE = "<reference>"
PLACEHOLDER_PREVIOUS = "<earlier request: its date and reference, for a broker written to before>"
PLACEHOLDER_ADDRESSES = "<no confirmed address yet>"

LINE_LIMIT = 120
"""The longest broker name or subject from upstream that a letter uses."""
_REFERENCE_MARK = "[DBS-"
_REFERENCE = re.compile(r"[A-Z2-7]{10}")
_BASE32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
_CODE = re.compile(r"[0-9]{6}")

type RandomBytes = Callable[[int], bytes]

_OPENING_SENTENCES = (
    "I am writing to you about the personal data you hold about me.",
    "I chose the address this email comes from for this correspondence; please send your"
    " reply there.",
)
_ADDRESSES_SENTENCE = "You may hold personal data about me under these email addresses:"
_GDPR_ACCESS_SENTENCES = (
    "Under Article 15 of the General Data Protection Regulation, I request access to the"
    " personal data you process about me: a copy of the data, the purposes of the"
    " processing, the categories of data, the recipients to whom the data have been or will"
    " be disclosed, and the period for which the data will be stored.",
    "Under Article 15(1)(g), I also request all available information about the source from"
    " which you obtained my data.",
)
_GDPR_ERASURE_SENTENCES = (
    "Unless you can show a lawful basis under Article 6(1) for processing my personal data,"
    " it has been processed unlawfully and must be erased under Article 17(1)(d).",
    "Under Article 18(1)(d), I request that you restrict the processing of my personal data"
    " while you verify my objection; under Article 18(2), you may then only store it, so do"
    " not disclose, sell or share it.",
)
"""Follow upstream's erasure and objection: the ground for erasure, and restriction meanwhile."""
_CCPA_SENTENCES = (
    "Under the California Consumer Privacy Act, Cal. Civ. Code sections 1798.110 and"
    " 1798.115, I request to know the categories and specific pieces of personal"
    " information you have collected about me, the categories of sources from which you"
    " collected it, the business or commercial purpose for collecting, selling or sharing"
    " it, and the categories of third parties to whom you disclosed it.",
    "Under section 1798.105, I request that you delete the personal information you hold"
    " about me and direct your service providers and contractors to do the same.",
    "Under sections 1798.120 and 1798.135, I opt out of the sale and sharing of my personal"
    " information.",
)
_NOT_TO_LISTED = (
    "Please do not write to the email addresses listed in my request; they are there only so"
    " that you can find my data."
)
_CLOSING_SENTENCES = (
    "Please send every message about this request only to the address this email comes from.",
    _NOT_TO_LISTED,
    "Please handle this request by email: I will not fill in a form, confirm through a link"
    " or send an identity document.",
    "If you cannot handle it, please tell me the reason in your answer.",
)
_QUOTE_REFERENCE = "Please quote it in your reply."
_REMINDER_SENTENCES = (
    "I am writing again about my data protection request, sent to you from this address.",
    "The request has not been completed.",
    "I have received neither a confirmation that you have erased my personal data nor a"
    " confirmation that you hold no personal data about me.",
)
_REBUTTAL_SENTENCES = (
    "Thank you for your answer to my data protection request.",
    "This request does not require a form, and I will not send an identity document.",
)
_REBUTTAL_GDPR_SENTENCES = (
    "Under Article 12(2) GDPR, you must facilitate the exercise of my rights.",
    "Under Article 12(6) GDPR, you may request additional information only where you have"
    " reasonable doubts about my identity, and only the information necessary to confirm"
    " it.",
    "The European Data Protection Board's Guidelines 01/2022 on the right of access add that"
    " asking for a copy of an identity document is in general disproportionate.",
)
_REBUTTAL_CCPA_SENTENCES = (
    "Under section 7060 of the CCPA regulations (Cal. Code Regs. tit. 11), you may not"
    " require me to verify my identity to opt out of the sale or sharing of my personal"
    " information, and you must generally avoid requesting additional information for"
    " verification.",
)
_COMPLETE = "Please complete the request and send your answer to the address this email comes from."

_REDIRECT_SENTENCES = (
    "As asked in your reply, I am sending my request to this address.",
    "The time limit to answer runs from my first request, which reached you under the same"
    " reference.",
)

FORMER_SENTENCES = (
    "Please send your answer to the address this email comes from.",
    "If you need to verify my identity, you may send a confirmation email to one of the"
    " addresses listed above; I will confirm this request from there.",
    "Please do not ask for an identity document.",
    "If you need to verify my identity, you may send a confirmation email to one of the"
    " addresses listed in my request; I will confirm this request from there.",
    "Under section 7063, if you treat this request as made through an authorized agent, you"
    " may ask me to verify my identity directly with you, which I will do from one of the"
    " addresses listed in my request.",
)
"""Sentences of mails sent before 0.8.3; replies still quote them."""

TEMPLATE_SENTENCES = (
    *_OPENING_SENTENCES,
    _ADDRESSES_SENTENCE,
    *_GDPR_ACCESS_SENTENCES,
    *_GDPR_ERASURE_SENTENCES,
    *_CCPA_SENTENCES,
    *_CLOSING_SENTENCES,
    _QUOTE_REFERENCE,
    *_REMINDER_SENTENCES,
    *_REBUTTAL_SENTENCES,
    *_REBUTTAL_GDPR_SENTENCES,
    *_REBUTTAL_CCPA_SENTENCES,
    _COMPLETE,
    *_REDIRECT_SENTENCES,
    *FORMER_SENTENCES,
)
"""The app's own sentences in a mail to a broker, without placeholders, as sent now or before.

Section headings, the deadline line, the earlier-round line, greeting and sign-off
are left out, and so is upstream's law text, which is data, not a constant.
"""

_GDPR_ACCESS = " ".join(_GDPR_ACCESS_SENTENCES)
_GDPR_ERASURE = " ".join(_GDPR_ERASURE_SENTENCES)
_CCPA = " ".join(_CCPA_SENTENCES)
_OPENING = (
    "To {broker},\n"
    "\n"
    f"{' '.join(_OPENING_SENTENCES)}\n"
    "\n"
    f"My name is {{name}}. {_ADDRESSES_SENTENCE}\n"
    "{addresses}"
)
_PREVIOUS = "This request follows my earlier request of {sent_on}, reference DBS-{reference}."
_SECTION = "{heading}\n\n{text}\n\nPlease respond within {days} days of receiving this request."
_SIGN_OFF = f"Reference: [DBS-{{reference}}]. {_QUOTE_REFERENCE}\n\nKind regards,\n{{name}}\n"
_CLOSING = f"{' '.join(_CLOSING_SENTENCES)}\n\n{_SIGN_OFF}"
_REMINDER = "\n\n".join(
    ["To {broker},", " ".join(_REMINDER_SENTENCES), _NOT_TO_LISTED, _COMPLETE, _SIGN_OFF]
)

_CODE_SUBJECT = "Dein Bestätigungscode"
_CODE_BODY = (
    "Hallo,\n"
    "\n"
    "dein Bestätigungscode lautet:\n"
    "\n"
    "{code}\n"
    "\n"
    "Mit diesem Code bestätigst du, dass diese Mail-Adresse dir gehört. Danach schickt das"
    " Arbeitspostfach deines Haushalts in deinem Namen Datenschutzanfragen an"
    " Datenhändler: Auskunft, Löschung und Widerspruch. Wenn du den Code an die Person"
    " weitergibst, die ihn angefordert hat, stimmst du dem zu.\n"
    "\n"
    "Der Code gilt 24 Stunden und nur einmal. Hast du keinen Code erwartet, gib ihn nicht"
    " weiter und lösche diese Mail.\n"
)


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class DataSubject:
    """The person as a letter names them. Create with ``data_subject``."""

    name: str
    """One line without control characters."""
    addresses: tuple[str, ...]
    """Confirmed email addresses, current and former, sorted."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class LawPart:
    """One law a letter covers, with its law-table entry."""

    key: str
    law: Law


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Recipient:
    """The broker as upstream lists it, with the address its letter goes to."""

    key: str
    name: str | None
    address: str
    request_subject: str | None


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class PreviousRound:
    """The broker's letter of the round before. Raises ``ValueError`` on a malformed reference."""

    reference: str
    sent_on: date

    def __post_init__(self) -> None:
        _check_reference(self.reference)


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Letter:
    """Everything one letter is rendered from.

    Raises ``ValueError`` without a law, with a law twice, without a confirmed
    address or with a malformed reference.
    """

    person: DataSubject
    recipient: Recipient
    laws: tuple[LawPart, ...]
    reference: str
    previous: PreviousRound | None
    work_address: str
    message_id: str

    def __post_init__(self) -> None:
        keys = [part.key for part in self.laws]
        if not keys or len(set(keys)) != len(keys):
            raise ValueError("a letter covers at least one law, each once")
        if not self.person.addresses:
            raise ValueError("a letter names at least one confirmed address")
        _check_reference(self.reference)


def law_part(records: Mapping[RecordKey, StoredRecord], key: str) -> LawPart:
    """The law-table entry of ``key`` as stored, also once upstream no longer lists it.

    Approval and the sender both build the part here, so the previews they hash agree.
    """
    fields = records[(RecordKind.LAW, key)].fields
    law = Law(**{field.name: fields[field.name] for field in dataclasses.fields(Law)})
    return LawPart(key=key, law=law)


def data_subject(person: Person) -> DataSubject:
    """The person's name on one line and confirmed email addresses, and nothing else."""
    addresses = {
        identity.value.address
        for identity in person.identities
        if isinstance(identity.value, Email) and identity.verified_at is not None
    }
    return DataSubject(name=_one_line(person.display_name), addresses=tuple(sorted(addresses)))


def new_reference(randbytes: RandomBytes = secrets.token_bytes) -> str:
    """Ten random base32 characters; never derived from a row ID, which SQLite reuses."""
    return "".join(_BASE32[byte % len(_BASE32)] for byte in randbytes(10))


def new_message_id(work_address: str, randbytes: RandomBytes = secrets.token_bytes) -> str:
    """A random Message-ID at the work address's domain, without process ID or time."""
    token = base64.b32encode(randbytes(16)).decode().rstrip("=").lower()
    return f"<{token}@{work_address.rpartition('@')[2]}>"


def letter_message(letter: Letter) -> EmailMessage:
    """The letter as a plain-text UTF-8 mail from the work address to the broker."""
    return _message(
        sender=letter.work_address,
        recipient=letter.recipient.address,
        subject=_letter_subject(letter),
        message_id=letter.message_id,
        body=_letter_body(letter),
    )


def redirect_message(letter: Letter, *, message_id: str) -> EmailMessage:
    """``letter`` again, to the address the broker named, saying why and that the time runs.

    ``letter.recipient.address`` is the named address; the reference stays, so the
    broker finds the first letter, from which the time limit still runs.
    """
    redirect = _message(
        sender=letter.work_address,
        recipient=letter.recipient.address,
        subject=_letter_subject(letter),
        message_id=message_id,
        body=f"{' '.join(_REDIRECT_SENTENCES)}\n\n{_letter_body(letter)}",
    )
    _thread(redirect, letter.message_id)
    return redirect


def _letter_body(letter: Letter) -> str:
    previous = letter.previous
    return _body(
        letter.person,
        letter.laws,
        broker=_broker_name(letter.recipient),
        reference=letter.reference,
        previous=None
        if previous is None
        else _PREVIOUS.format(sent_on=previous.sent_on.isoformat(), reference=previous.reference),
    )


def reminder_message(letter: Letter, *, message_id: str) -> EmailMessage:
    """The reminder to ``letter``: the request is not completed, no confirmation arrived."""
    body = _REMINDER.format(
        broker=_broker_name(letter.recipient),
        reference=letter.reference,
        name=letter.person.name,
    )
    return _follow_up(letter, message_id=message_id, body=body)


def rebuttal_message(letter: Letter, *, message_id: str) -> EmailMessage:
    """The one answer to a form or ID demand, citing the law of the letter's requests.

    It points to the addresses of the request instead of listing them, so an address
    confirmed after the owner's approval never reaches the broker.

    CCPA gets its regulations; every other law, GDPR or not, gets the GDPR paragraph,
    and a letter covering both gets both.
    """
    keys = {part.key for part in letter.laws}
    paragraphs = [" ".join(_REBUTTAL_SENTENCES), _NOT_TO_LISTED]
    if keys - {"ccpa"}:
        paragraphs.append(" ".join(_REBUTTAL_GDPR_SENTENCES))
    if "ccpa" in keys:
        paragraphs.append(" ".join(_REBUTTAL_CCPA_SENTENCES))
    paragraphs.append(_COMPLETE)
    opening = f"To {_broker_name(letter.recipient)},"
    sign_off = _SIGN_OFF.format(reference=letter.reference, name=letter.person.name)
    body = "\n\n".join([opening, *paragraphs, sign_off])
    return _follow_up(letter, message_id=message_id, body=body)


def resend_message(letter: Letter, *, message_id: str) -> EmailMessage:
    """``letter`` again, as rendered first, under a new Message-ID and its own subject."""
    resend = letter_message(dataclasses.replace(letter, message_id=message_id))
    _thread(resend, letter.message_id)
    return resend


def preview(person: DataSubject, part: LawPart) -> str:
    """The letter of one law as any broker would get it, with placeholders for the broker part."""
    return _body(
        person,
        (part,),
        broker=PLACEHOLDER_BROKER,
        reference=PLACEHOLDER_REFERENCE,
        previous=PLACEHOLDER_PREVIOUS,
    )


def text_sha(person: DataSubject, part: LawPart) -> str:
    """SHA-256 of the law's preview: what the owner saw, compared again at sending."""
    return hashlib.sha256(preview(person, part).encode()).hexdigest()


def broker_sha(recipient: Recipient) -> str:
    """SHA-256 of the broker name and subject as a letter renders them.

    The address is left out: approval stores it and the sender compares it on its own.
    """
    rendered = f"{_broker_name(recipient)}\n{_subject(recipient)}"
    return hashlib.sha256(rendered.encode()).hexdigest()


def code_message(code: str, *, recipient: str, work_address: str, message_id: str) -> EmailMessage:
    """The fixed German code mail. Raises ``ValueError`` unless ``code`` is six ASCII digits."""
    if not _CODE.fullmatch(code):
        raise ValueError("a confirmation code is six digits")
    return _message(
        sender=work_address,
        recipient=recipient,
        subject=_CODE_SUBJECT,
        message_id=message_id,
        body=_CODE_BODY.format(code=code),
    )


def _body(
    person: DataSubject,
    laws: tuple[LawPart, ...],
    *,
    broker: str,
    reference: str,
    previous: str | None,
) -> str:
    addresses = person.addresses or (PLACEHOLDER_ADDRESSES,)
    opening = _OPENING.format(
        broker=broker,
        name=person.name,
        addresses="".join(f"- {address}\n" for address in addresses),
    )
    blocks = [opening if previous is None else f"{opening}\n{previous}\n"]
    blocks += [_section(part) for part in sorted(laws, key=lambda part: part.key)]
    blocks.append(_CLOSING.format(reference=reference, name=person.name))
    return "\n".join(blocks)


def _section(part: LawPart) -> str:
    """One law's request: upstream's GDPR text framed by the app's own; own CCPA text."""
    match part.key:
        case "gdpr":
            heading = "Request under the General Data Protection Regulation (GDPR)"
            text = f"{_GDPR_ACCESS}\n\n{part.law.text}\n\n{_GDPR_ERASURE}"
        case "ccpa":
            heading = "Request under the California Consumer Privacy Act (CCPA)"
            text = _CCPA
        case _:
            heading, text = part.law.name, part.law.text
    return _SECTION.format(heading=heading, text=text, days=part.law.deadline_days) + "\n"


def _follow_up(letter: Letter, *, message_id: str, body: str) -> EmailMessage:
    message = _message(
        sender=letter.work_address,
        recipient=letter.recipient.address,
        subject=f"Re: {_letter_subject(letter)}",
        message_id=message_id,
        body=body,
    )
    _thread(message, letter.message_id)
    return message


def _thread(message: EmailMessage, original_id: str) -> None:
    message["In-Reply-To"] = original_id
    message["References"] = original_id


def _letter_subject(letter: Letter) -> str:
    return f"{_subject(letter.recipient)} [DBS-{letter.reference}]"


def _message(
    *, sender: str, recipient: str, subject: str, message_id: str, body: str
) -> EmailMessage:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = subject
    message["Message-ID"] = message_id
    message.set_content(body, charset="utf-8", cte="quoted-printable")
    return message


def _broker_name(recipient: Recipient) -> str:
    return recipient.name if _usable_line(recipient.name) else recipient.key


def _subject(recipient: Recipient) -> str:
    subject = recipient.request_subject
    return subject if _usable_line(subject) else FIXED_SUBJECT


def _usable_line(text: str | None) -> bool:
    """Whether untrusted upstream text fits a letter: one printable line, not too long."""
    return (
        text is not None
        and text.isprintable()
        and len(text) <= LINE_LIMIT
        and _REFERENCE_MARK not in text
    )


def _one_line(name: str) -> str:
    """The name without control characters, line breaks or runs of spaces."""
    printable = "".join(char for char in name if char.isspace() or char.isprintable())
    return " ".join(printable.split())


def _check_reference(reference: str) -> None:
    if not _REFERENCE.fullmatch(reference):
        raise ValueError("a reference is ten base32 characters")

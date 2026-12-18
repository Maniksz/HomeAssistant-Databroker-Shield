"""The panel's form submissions: body decoding, typed commands and CSRF tokens.

Pure: no I/O. The shell finds the form with ``form_for_path``, decodes the
POST body with ``decode_body``, checks its token with ``check_token``, then
turns the fields into one command with ``parse_command``.

A field the user fills in or picks yields a ``FieldError`` next to that field.
A body, hidden field or button value that no panel form produces raises
``BadForm``, whose message never repeats the input. Fields no form has are
ignored.
"""

import dataclasses
import hashlib
import hmac
import re
import urllib.parse
from collections.abc import Callable, Collection, Mapping
from enum import StrEnum

from databroker_shield import people
from databroker_shield.confirmation import Code
from databroker_shield.people import (
    Email,
    HaUser,
    IdentityKind,
    IdentityStatus,
    IdentityValue,
    RegionCode,
)

MAX_BODY_BYTES = 16 * 1024
# At most 18 digits, so every accepted ID fits SQLite's 64-bit integer.
_ROW_ID = re.compile(r"[1-9][0-9]{0,17}")
_DIGEST = re.compile(r"[0-9a-f]{64}")


class Form(StrEnum):
    """A panel form; its value is the flat, relative path the form posts to."""

    ADD_PERSON = "add-person"
    ADD_IDENTITY = "add-identity"
    SET_IDENTITY_STATUS = "set-identity-status"
    DELETE_IDENTITY = "delete-identity"
    ADD_REGION = "add-region"
    REMOVE_REGION = "remove-region"
    DELETE_PERSON = "delete-person"
    MAILBOX_TEST = "mailbox-test"
    REQUEST_CODE = "request-code"
    CONFIRM_CODE = "confirm-code"
    RENAME_PERSON = "rename-person"
    APPROVE_ALL = "approve-all"
    WITHDRAW_APPROVAL = "withdraw-approval"
    REQUEUE = "requeue-letter"


class Field(StrEnum):
    """The name of a form field in the page and in the posted body."""

    TOKEN = "csrf"
    PERSON = "person"
    IDENTITY = "identity"
    NAME = "name"
    KIND = "kind"
    STATUS = "status"
    EMAIL = "email"
    PHONE = "phone"
    STREET = "street"
    POSTAL_CODE = "postal_code"
    CITY = "city"
    COUNTRY = "country"
    REGION = "region"
    CONFIRM = "confirm"
    CODE = "code"
    DIGEST = "digest"
    LETTER = "letter"


FIELD_LIMITS: Mapping[Field, int] = {
    Field.NAME: 120,
    Field.STREET: 200,
    Field.POSTAL_CODE: 20,
    Field.CITY: 200,
}
"""The most characters a field holds after trimming; other fields follow their parsers."""

_POSTAL_PARTS = (Field.STREET, Field.POSTAL_CODE, Field.CITY)


class Problem(StrEnum):
    """Why a field the user fills in or picks was refused; the page words it."""

    REQUIRED = "required"
    TOO_LONG = "too_long"
    INVALID = "invalid"
    NOT_LISTED = "not_listed"
    NOT_A_CODE = "not_a_code"
    NAME_NOT_USABLE = "name_not_usable"
    """A name a letter cannot use (R29)."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class FieldError:
    problem: Problem
    detail: str = ""
    """For ``INVALID``, the value parser's English message, which may repeat the input."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class AddPerson:
    name: str
    email: Email


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class AddIdentity:
    person_id: int
    value: IdentityValue
    status: IdentityStatus


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class SetIdentityStatus:
    person_id: int
    """The person whose page the panel returns to."""
    identity_id: int
    status: IdentityStatus


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class DeleteIdentity:
    person_id: int
    """The person whose page the panel returns to."""
    identity_id: int


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class AddRegion:
    person_id: int
    region: RegionCode
    """A code upstream listed when the form was parsed."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class RemoveRegion:
    person_id: int
    region: RegionCode
    """Any region code, also one upstream no longer lists."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class DeletePerson:
    person_id: int


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class RequestCode:
    person_id: int
    """The person whose page the panel returns to."""
    identity_id: int


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ConfirmCode:
    person_id: int
    """The person whose page the panel returns to."""
    identity_id: int
    code: Code


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class RenamePerson:
    person_id: int
    name: str
    """Trimmed, within its limit, and usable in a letter."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ApproveAll:
    person_id: int
    digest: str
    """What the page showed, as ``approval.digest`` computes it: 64 lowercase hex digits."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class WithdrawApproval:
    person_id: int


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Requeue:
    person_id: int
    """The person whose page the panel returns to; the letter must be theirs."""
    letter_id: int


type Command = (
    AddPerson
    | AddIdentity
    | SetIdentityStatus
    | DeleteIdentity
    | AddRegion
    | RemoveRegion
    | DeletePerson
    | RequestCode
    | ConfirmCode
    | RenamePerson
    | ApproveAll
    | WithdrawApproval
    | Requeue
)


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class FormErrors:
    """A form refused for its fields, with what was posted, to show the form again."""

    form: Form
    person_id: int | None
    """The person whose page holds the form; None for the overview's form."""
    values: Mapping[str, str]
    """Every posted field except the token, as decoded; escape it before showing it."""
    errors: Mapping[Field, FieldError]


class BadForm(ValueError):
    """The submission is malformed beyond a field error; the message never shows the input."""


def form_for_path(path: str) -> Form | None:
    """The form posting to ``path``, given without a leading slash; None for any other path."""
    return Form(path) if path in Form else None


def parse_row_id(text: str | None) -> int | None:
    """A person or identity ID: a positive decimal without sign, space or leading zero."""
    if text is None or not _ROW_ID.fullmatch(text):
        return None
    return int(text)


def decode_body(body: bytes) -> dict[str, str]:
    """Decode an urlencoded body strictly: bounded, UTF-8 only, every field once."""
    if len(body) > MAX_BODY_BYTES:
        raise BadForm("form body is too long")
    pairs = _pairs_or_none(body)
    # Raised outside the except clause: the decode errors carry the posted content.
    if pairs is None:
        raise BadForm("form body is not valid urlencoded UTF-8")
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise BadForm("form body repeats a field")
    return fields


def _pairs_or_none(body: bytes) -> list[tuple[str, str]] | None:
    try:
        return urllib.parse.parse_qsl(
            body.decode("utf-8"),
            keep_blank_values=True,
            strict_parsing=True,
            encoding="utf-8",
            errors="strict",
        )
    except ValueError:
        return None


_NEVER_SHOWN = frozenset({Field.TOKEN, Field.CODE})


def posted_values(fields: Mapping[str, str]) -> dict[str, str]:
    """Every posted field except the token and a code, to show a refused form again."""
    return {name: value for name, value in fields.items() if name not in _NEVER_SHOWN}


def parse_command(
    form: Form, fields: Mapping[str, str], *, listed: Collection[str]
) -> Command | FormErrors:
    """Turn the decoded fields of ``form`` into its command, or the errors of its fields.

    ``listed`` holds the region codes upstream lists. The mailbox test carries no
    command: the shell runs it without parsing, and here it raises ``BadForm``.
    """
    parser = _PARSERS.get(form)
    if parser is None:
        raise BadForm(f"form {form.value} carries no command")
    reader = _Reader(fields, listed)
    command = parser(reader)
    if command is None:
        return FormErrors(
            form=form,
            person_id=reader.person_id,
            values=posted_values(fields),
            errors=reader.errors,
        )
    return command


@dataclasses.dataclass(slots=True)
class _Reader:
    """Reads fields, collecting one error per field the user fills in or picks."""

    fields: Mapping[str, str]
    listed: Collection[str]
    errors: dict[Field, FieldError] = dataclasses.field(default_factory=dict)
    person_id: int | None = None

    def fail(self, field: Field, problem: Problem, detail: str = "") -> None:
        self.errors[field] = FieldError(problem=problem, detail=detail)

    def required(self, field: Field) -> str | None:
        text = self.fields.get(field, "")
        if not text.strip():
            self.fail(field, Problem.REQUIRED)
            return None
        return text

    def text(self, field: Field) -> str:
        """A required text, trimmed and within its limit."""
        value = (self.required(field) or "").strip()
        if len(value) > FIELD_LIMITS[field]:
            self.fail(field, Problem.TOO_LONG)
        return value

    def name(self) -> str:
        """A person's name, under the rule a letter needs (R29)."""
        name = self.text(Field.NAME)
        if name and Field.NAME not in self.errors and not people.usable_name(name):
            self.fail(Field.NAME, Problem.NAME_NOT_USABLE)
        return name

    def value[T](self, field: Field, parse: Callable[[str], T]) -> T | None:
        """A required value made by one of ``people``'s parsers."""
        text = self.required(field)
        if text is None:
            return None
        try:
            return parse(text)
        except people.InvalidValue as error:
            self.fail(field, Problem.INVALID, str(error))
            return None

    def code(self, field: Field) -> Code | None:
        text = self.required(field)
        if text is None:
            return None
        code = _parsed_or_none(Code, text.strip())
        if code is None:
            self.fail(field, Problem.NOT_A_CODE)
        return code

    def listed_region(self, field: Field) -> RegionCode | None:
        text = self.required(field)
        if text is None:
            return None
        region = _parsed_or_none(people.parse_region_code, text)
        if region is None or region.code not in self.listed:
            self.fail(field, Problem.NOT_LISTED)
            return None
        return region

    def person(self) -> int:
        self.person_id = self.row_id(Field.PERSON)
        return self.person_id

    def row_id(self, field: Field) -> int:
        return self.hidden(field, parse_row_id)

    def hidden[T](self, field: Field, parse: Callable[[str], T | None]) -> T:
        """A field no user types, such as an ID or a button value; malformed means BadForm."""
        text = self.fields.get(field)
        value = None if text is None else _parsed_or_none(parse, text)
        if value is None:
            raise BadForm(f"form field {field.value} is missing or malformed")
        return value


def _parsed_or_none[T](parse: Callable[[str], T | None], text: str) -> T | None:
    try:
        return parse(text)
    except ValueError:
        return None


def _add_person(reader: _Reader) -> AddPerson | None:
    name = reader.name()
    email = reader.value(Field.EMAIL, people.parse_email)
    return None if reader.errors else AddPerson(name=name, email=email)


def _add_identity(reader: _Reader) -> AddIdentity | None:
    person_id = reader.person()
    kind = reader.hidden(Field.KIND, IdentityKind)
    status = reader.hidden(Field.STATUS, IdentityStatus)
    value = _IDENTITY_VALUES[kind](reader)
    if reader.errors:
        return None
    return AddIdentity(person_id=person_id, value=value, status=status)


def _postal_address(reader: _Reader) -> IdentityValue | None:
    street, postal_code, city = (reader.text(field) for field in _POSTAL_PARTS)
    if reader.errors:
        # The parser below would blame the country for the parts already refused.
        reader.required(Field.COUNTRY)
        return None
    return reader.value(
        Field.COUNTRY,
        lambda country: people.parse_postal_address(
            street=street, postal_code=postal_code, city=city, country=country
        ),
    )


_IDENTITY_VALUES: Mapping[IdentityKind, Callable[[_Reader], IdentityValue | None]] = {
    IdentityKind.EMAIL: lambda reader: reader.value(Field.EMAIL, people.parse_email),
    IdentityKind.PHONE: lambda reader: reader.value(Field.PHONE, people.parse_phone),
    IdentityKind.POSTAL_ADDRESS: _postal_address,
}


def _set_identity_status(reader: _Reader) -> SetIdentityStatus:
    return SetIdentityStatus(
        person_id=reader.person(),
        identity_id=reader.row_id(Field.IDENTITY),
        status=reader.hidden(Field.STATUS, IdentityStatus),
    )


def _delete_identity(reader: _Reader) -> DeleteIdentity:
    return DeleteIdentity(person_id=reader.person(), identity_id=reader.row_id(Field.IDENTITY))


def _add_region(reader: _Reader) -> AddRegion | None:
    person_id = reader.person()
    region = reader.listed_region(Field.REGION)
    return None if region is None else AddRegion(person_id=person_id, region=region)


def _remove_region(reader: _Reader) -> RemoveRegion:
    return RemoveRegion(
        person_id=reader.person(), region=reader.hidden(Field.REGION, people.parse_region_code)
    )


def _delete_person(reader: _Reader) -> DeletePerson | None:
    person_id = reader.person()
    confirmed = reader.required(Field.CONFIRM)
    return None if confirmed is None else DeletePerson(person_id=person_id)


def _request_code(reader: _Reader) -> RequestCode:
    return RequestCode(person_id=reader.person(), identity_id=reader.row_id(Field.IDENTITY))


def _confirm_code(reader: _Reader) -> ConfirmCode | None:
    person_id = reader.person()
    identity_id = reader.row_id(Field.IDENTITY)
    code = reader.code(Field.CODE)
    return (
        None
        if code is None
        else ConfirmCode(person_id=person_id, identity_id=identity_id, code=code)
    )


def _rename_person(reader: _Reader) -> RenamePerson | None:
    person_id = reader.person()
    name = reader.name()
    return None if reader.errors else RenamePerson(person_id=person_id, name=name)


def _approve_all(reader: _Reader) -> ApproveAll | None:
    person_id = reader.person()
    digest = reader.hidden(Field.DIGEST, lambda text: text if _DIGEST.fullmatch(text) else None)
    confirmed = reader.required(Field.CONFIRM)
    return None if confirmed is None else ApproveAll(person_id=person_id, digest=digest)


def _withdraw_approval(reader: _Reader) -> WithdrawApproval:
    return WithdrawApproval(person_id=reader.person())


def _requeue(reader: _Reader) -> Requeue:
    return Requeue(person_id=reader.person(), letter_id=reader.row_id(Field.LETTER))


_PARSERS: Mapping[Form, Callable[[_Reader], Command | None]] = {
    # Every form but the mailbox test, which the shell runs before parsing.
    Form.ADD_PERSON: _add_person,
    Form.ADD_IDENTITY: _add_identity,
    Form.SET_IDENTITY_STATUS: _set_identity_status,
    Form.DELETE_IDENTITY: _delete_identity,
    Form.ADD_REGION: _add_region,
    Form.REMOVE_REGION: _remove_region,
    Form.DELETE_PERSON: _delete_person,
    Form.REQUEST_CODE: _request_code,
    Form.CONFIRM_CODE: _confirm_code,
    Form.RENAME_PERSON: _rename_person,
    Form.APPROVE_ALL: _approve_all,
    Form.WITHDRAW_APPROVAL: _withdraw_approval,
    Form.REQUEUE: _requeue,
}


def mint_token(key: bytes, user: HaUser, form: str) -> str:
    """The CSRF token for ``user`` sending ``form``: HMAC-SHA256 under the process's key."""
    return _digest(key, user, form).hexdigest()


def check_token(key: bytes, user: HaUser, form: str, token: str | None) -> bool:
    """Whether ``token`` was minted for this key, user and form; compared in constant time.

    A missing, malformed or foreign token reads the same: False.
    """
    if token is None:
        return False
    expected = mint_token(key, user, form).encode("ascii")
    # Bytes, because compare_digest refuses a str with non-ASCII characters.
    return hmac.compare_digest(expected, token.encode("utf-8"))


def _digest(key: bytes, user: HaUser, form: str) -> hmac.HMAC:
    # Each part is length-prefixed: user IDs may hold '-' like the form names.
    parts = (user.id.encode("utf-8"), form.encode("utf-8"))
    message = b"".join(len(part).to_bytes(4, "big") + part for part in parts)
    return hmac.new(key, message, hashlib.sha256)

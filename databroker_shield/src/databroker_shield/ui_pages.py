"""The panel's pages: each view becomes one UTF-8 HTML document.

Pure: no clock, no randomness, no I/O. Every page is built with ``_el``,
which escapes every text and attribute value through ``_escape``; only
``Markup`` that ``_el`` built passes unescaped. Pages hold no script, no
inline style and no event attribute, and every link and form target is
relative. All wording comes from ``ui_text``.
"""

import dataclasses
import html
from collections.abc import Callable, Iterable, Mapping, Sequence

from databroker_shield import region_names, ui_text
from databroker_shield.mailbox_check import COOLDOWN, LOGIN_REFUSED, LastCheck, Ok
from databroker_shield.people import (
    Email,
    HaUser,
    IdentityKind,
    IdentityStatus,
    IdentityValue,
    ListedPlace,
    Person,
    PersonRegion,
    Phone,
    PostalAddress,
    StoredIdentity,
)
from databroker_shield.requests import CodeState, NothingToDraft
from databroker_shield.settings import MailboxSettings
from databroker_shield.ui_forms import FIELD_LIMITS, Field, FieldError, Form, FormErrors, mint_token
from databroker_shield.ui_text import Banner, FixedPage, Notice

type Tokens = Mapping[Form, str]
"""The CSRF token of every form, minted for the user the page is for."""


def form_tokens(key: bytes, user: HaUser) -> Tokens:
    """Every form's token for ``user``; a page takes each form's token from here."""
    return {form: mint_token(key, user, form) for form in Form}


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class OverviewView:
    tokens: Tokens
    persons: tuple[Person, ...]
    """The user's own persons, in the order shown."""
    mailbox_ready: bool
    """Whether the app started with a work mailbox; without one the page points to it."""
    refill: FormErrors | None = None
    """The add-person form as posted, with its errors; empty errors only refill the values."""
    banner: Banner | None = None
    notice: Notice | None = None


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class PersonView:
    tokens: Tokens
    person: Person
    places: tuple[ListedPlace, ...]
    """Every place upstream lists; empty before the first sync."""
    brokers: int
    """How many brokers apply to the person's regions; 0 when nothing can be drafted."""
    drafts: int
    """How many drafts the person has, as the last derivation left them."""
    nothing_to_draft: NothingToDraft | None
    """Why the person gets no draft now; None when drafts follow the regions."""
    sending: bool
    """Whether the app started with SMTP settings; without, no code is offered (R21)."""
    codes: Mapping[int, CodeState]
    """By identity ID, each code that can still be sent or entered; never the code itself."""
    refill: FormErrors | None = None
    """One form of this page as posted, with its errors; empty errors only refill the values."""
    banner: Banner | None = None
    notice: Notice | None = None


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class MailboxView:
    tokens: Tokens
    mailbox: MailboxSettings | None
    """The settings the app started with; the page shows only server and port."""
    last: LastCheck | None
    notice: Notice | None = None


class Markup(str):
    """HTML that ``_el`` built; inserted as it is, never escaped again."""

    __slots__ = ()


type Node = Markup | str | int | None | Iterable[Node]
"""Page content: Markup as it is, text escaped, None left out, iterables flattened."""

_VOID = frozenset({"input", "meta", "link"})


def _escape(text: str) -> str:
    """The one escaping helper: text and attribute values alike, quotes included."""
    return html.escape(text, quote=True)


def _el(tag: str, *children: Node, **attrs: str | int | bool | None) -> Markup:
    """One element. Attribute names drop one trailing ``_`` and turn ``_`` into ``-``.

    True writes a bare attribute; False and None leave it out.
    """
    opening = f"<{tag}{''.join(_attr(name, value) for name, value in attrs.items())}>"
    if tag in _VOID:
        return Markup(opening)
    return Markup(f"{opening}{_content(children)}</{tag}>")


def _attr(name: str, value: str | int | bool | None) -> str:
    if value is None or value is False:
        return ""
    shown = name.removesuffix("_").replace("_", "-")
    if value is True:
        return f" {shown}"
    return f' {shown}="{_escape(str(value))}"'


def _content(children: Iterable[Node]) -> str:
    return "".join(_node(child) for child in children)


def _node(child: Node) -> str:
    match child:
        case None:
            return ""
        case Markup():
            return child
        case str() | int():
            return _escape(str(child))
        case _:
            return _content(child)


_TABS = (("./", ui_text.NAV_PERSONS), ("mailbox", ui_text.NAV_MAILBOX))
"""The top bar's tabs: each route with its label."""


def _document(
    heading: str, *body: Node, tab: str | None = None, top_of_main: Node = None, wide: bool = False
) -> bytes:
    """A page; ``tab`` is the route of the tab it belongs to, None for a fixed page.

    ``top_of_main`` replaces the plain ``h1`` of ``heading``; a ``wide`` page has room
    for two columns.
    """
    head = _el(
        "head",
        _el("meta", charset="utf-8"),
        _el("meta", name="viewport", content="width=device-width, initial-scale=1"),
        _el("title", ui_text.title(heading)),
        _el("link", rel="stylesheet", href="style.css"),
    )
    top = _el(
        "header",
        _el("a", ui_text.APP_NAME, class_="brand", href="./"),
        _el(
            "nav",
            (
                _el("a", label, class_="tab", href=route, aria_current=route == tab and "page")
                for route, label in _TABS
            ),
        ),
        class_="top",
    )
    first = _el("h1", heading) if top_of_main is None else top_of_main
    main = _el("main", first, body, class_="wide" if wide else None)
    page = _el("html", head, _el("body", top, main), lang="de")
    return f"<!DOCTYPE html>\n{page}\n".encode()


def parse_notice(code: str | None) -> Notice | None:
    """The notice a ``done`` query code names; None for a missing or unknown code."""
    return Notice(code) if code in Notice else None


def fixed_page(page: FixedPage) -> bytes:
    """A page without data, such as "not found"; it links back to the overview."""
    heading, text = ui_text.FIXED_PAGES[page]
    back = _el("p", _el("a", ui_text.BACK_TO_OVERVIEW, href="./"))
    return _document(heading, _el("p", text, class_="card"), back)


def overview_page(view: OverviewView) -> bytes:
    """The user's persons as rows, and the folded form to add one."""
    refill = _refill_for(view.refill, Form.ADD_PERSON)
    add = _form(
        Form.ADD_PERSON,
        view.tokens,
        _text_field("add-person", Field.NAME, ui_text.NAME_LABEL, refill),
        _text_field(
            "add-person",
            Field.EMAIL,
            ui_text.EMAIL_LABEL,
            refill,
            hint=ui_text.FIRST_EMAIL_HINT,
            inputmode="email",
        ),
        _submit(ui_text.ADD_BUTTON),
    )
    setup = (
        None
        if view.mailbox_ready
        else _el(
            "p",
            ui_text.MAILBOX_MISSING,
            " ",
            _el("a", ui_text.SET_UP_MAILBOX, href="mailbox"),
            class_="setup",
        )
    )
    return _document(
        ui_text.PERSONS_HEADING,
        _alerts(view.banner, view.notice),
        setup,
        _el(
            "section",
            _person_list(view.persons),
            _folded(
                ui_text.ADD_PERSON_HEADING,
                add,
                open_=not view.persons or refill is not _FRESH,
            ),
            class_="card",
        ),
        tab="./",
    )


def _person_list(persons: tuple[Person, ...]) -> Markup:
    if not persons:
        return _el(
            "div",
            _el("strong", ui_text.NO_PERSONS),
            _el("p", ui_text.FIRST_PERSON_HINT),
            class_="empty-state",
        )
    items = (
        _el(
            "li",
            _el(
                "a",
                _el("span", person.display_name, class_="value"),
                _el("span", _region_summary(person), class_="supporting"),
                class_="row-link",
                href=f"person?id={person.id}",
            ),
            class_="item person",
        )
        for person in persons
    )
    return _el("ul", items, class_="list")


def _region_summary(person: Person) -> Markup | str:
    """How many regions a person has; a warning while there is none to draft for."""
    if not person.regions:
        return _el("span", ui_text.REGION_MISSING, class_="badge warn")
    return ui_text.region_count(len(person.regions))


def _alerts(banner: Banner | None, notice: Notice | None) -> Node:
    return (
        None
        if banner is None
        else _el("p", ui_text.BANNERS[banner], class_="banner", role="alert"),
        None
        if notice is None
        else _el("p", ui_text.NOTICES[notice], class_="notice", role="status"),
    )


def _card(heading: str, *content: Node) -> Markup:
    return _el("section", _el("h2", heading), content, class_="card")


def _button(text: str, variant: str | None = None) -> Markup:
    return _el("button", text, class_="button" if variant is None else f"button {variant}")


def _form(form: Form, tokens: Tokens, *content: Node, **hidden: str | int) -> Markup:
    """A form posting to its relative path, with its token and hidden fields first."""
    fields = [_hidden(Field.TOKEN, tokens[form])]
    fields += [_hidden(name, value) for name, value in hidden.items()]
    return _el("form", fields, content, action=form, method="post")


def _hidden(name: str, value: str | int) -> Markup:
    return _el("input", type="hidden", name=name, value=value)


@dataclasses.dataclass(frozen=True, slots=True)
class _Refill:
    """What a form shows again: the posted values and the errors of its fields."""

    values: Mapping[str, str]
    errors: Mapping[Field, FieldError]


_FRESH = _Refill({}, {})


def _refill_for(refill: FormErrors | None, form: Form, **hidden: str) -> _Refill:
    """The posted values and errors if ``refill`` belongs to this form, else a fresh form."""
    if refill is None or refill.form is not form:
        return _FRESH
    if any(refill.values.get(name) != value for name, value in hidden.items()):
        return _FRESH
    return _Refill(refill.values, refill.errors)


def _text_field(
    prefix: str,
    field: Field,
    label: str,
    refill: _Refill,
    *,
    hint: str | None = None,
    inputmode: str | None = None,
) -> Markup:
    """A required text field: label above, its error right after it, then its hint."""
    field_id = f"{prefix}-{field}"
    error = refill.errors.get(field)
    error_id = f"{field_id}-error"
    limit = FIELD_LIMITS.get(field)
    return _el(
        "div",
        _label(field_id, label),
        _el(
            "input",
            id=field_id,
            type="text",
            name=field,
            value=refill.values.get(field),
            maxlength=limit,
            inputmode=inputmode,
            required=True,
            aria_invalid=error and "true",
            aria_describedby=error and error_id,
        ),
        _field_error(error_id, error, limit),
        None if hint is None else _el("p", hint, class_="hint"),
        class_="field",
    )


def _label(field_id: str, text: str) -> Markup:
    return _el("label", text, " ", _required_mark(), for_=field_id)


def _required_mark() -> Markup:
    return _el("span", ui_text.REQUIRED_MARK, class_="required")


def _field_error(
    error_id: str, error: FieldError | None, limit: int | None = None
) -> Markup | None:
    """A field's error as text right after it; ``limit`` is the field's length limit, if any."""
    if error is None:
        return None
    text = ui_text.problem_text(error.problem, limit)
    detail = _el("span", error.detail, lang="en") if error.detail else None
    return _el("p", text, detail and " ", detail, class_="field-error", id=error_id)


def person_page(view: PersonView) -> bytes:
    """One person: name with the delete button, the status, contact data and regions."""
    person = view.person
    top = (
        _el("a", ui_text.BACK_TO_PERSONS, class_="back", href="./"),
        _el(
            "div",
            _el("h1", person.display_name),
            _el(
                "button",
                ui_text.DELETE_PERSON_BUTTON,
                class_="button danger",
                type="button",
                popovertarget=_DELETE_DIALOG,
            ),
            class_="page-head",
        ),
    )
    return _document(
        person.display_name,
        _alerts(view.banner, view.notice),
        _delete_dialog(view),
        _status_section(view),
        _el("div", _contacts_section(view), _region_section(view), class_="columns"),
        tab="./",
        top_of_main=top,
        wide=True,
    )


_DELETE_DIALOG = "delete-person"
"""The id of the delete dialog, which the button beside the name opens."""
_KIND_ORDER = (IdentityKind.EMAIL, IdentityKind.PHONE, IdentityKind.POSTAL_ADDRESS)
_OTHER_STATUS = {
    IdentityStatus.CURRENT: IdentityStatus.FORMER,
    IdentityStatus.FORMER: IdentityStatus.CURRENT,
}


def _status_section(view: PersonView) -> Markup:
    """The counts, that drafts follow the regions and wait for approval, and why there are none."""
    stats = _el(
        "div",
        _stat(len(view.person.regions), ui_text.STAT_REGIONS),
        _stat(view.brokers, ui_text.STAT_BROKERS),
        _stat(view.drafts, ui_text.STAT_DRAFTS),
        class_="stats",
    )
    why = (
        None
        if view.nothing_to_draft is None
        else _empty(ui_text.NOTHING_TO_DRAFT[view.nothing_to_draft])
    )
    return _card(
        ui_text.STATUS_HEADING,
        stats,
        _el("p", ui_text.DRAFTS_FOLLOW_REGIONS, class_="hint"),
        why,
    )


def _stat(count: int, label: str) -> Markup:
    return _el(
        "p",
        _el("span", count, class_="stat-num"),
        " ",
        _el("span", label, class_="stat-label"),
        class_="stat",
    )


def _contacts_section(view: PersonView) -> Markup:
    """Every identity in one list, by kind, then one folded add form per kind."""
    held = [
        identity
        for kind in _KIND_ORDER
        for identity in view.person.identities
        if identity.value.kind is kind
    ]
    items = [_identity_item(view, identity) for identity in held]
    setup = (
        _el("p", ui_text.SENDING_MISSING, class_="setup")
        if not view.sending and any(map(_confirmable, held))
        else None
    )
    return _card(
        ui_text.CONTACTS_HEADING,
        setup,
        _el("ul", items, class_="list") if items else None,
        (_add_identity_form(view, kind) for kind in _KIND_ORDER),
    )


def _empty(text: str) -> Markup:
    return _el("p", text, class_="empty")


def _confirmable(identity: StoredIdentity) -> bool:
    """A current mail address without confirmation: the only kind a code is for."""
    return (
        identity.value.kind is IdentityKind.EMAIL
        and identity.status is IdentityStatus.CURRENT
        and identity.verified_at is None
    )


def _identity_item(view: PersonView, identity: StoredIdentity) -> Markup:
    person_id = view.person.id
    other = _OTHER_STATUS[identity.status]
    is_email = identity.value.kind is IdentityKind.EMAIL
    unconfirmed = is_email and identity.verified_at is None
    code = view.codes.get(identity.id) if view.sending and _confirmable(identity) else None
    return _el(
        "li",
        _el(
            "div",
            _el("span", _value_text(identity.value), class_="value"),
            _el(
                "span",
                _el("span", ui_text.KIND_LABELS[identity.value.kind]),
                _el("span", ui_text.STATUSES[identity.status], class_="badge"),
                _el("span", ui_text.UNCONFIRMED, class_="badge warn") if unconfirmed else None,
                _el("span", ui_text.CONFIRMED, class_="badge ok")
                if is_email and not unconfirmed
                else None,
                _el("span", ui_text.CODE_SENDING, class_="badge")
                if code is CodeState.QUEUED
                else None,
                class_="supporting",
            ),
            class_="item-text",
        ),
        _el(
            "div",
            _request_code_form(view, identity, code)
            if view.sending and _confirmable(identity)
            else None,
            _form(
                Form.SET_IDENTITY_STATUS,
                view.tokens,
                _button(ui_text.MARK_AS[other], "secondary"),
                person=person_id,
                identity=identity.id,
                status=other,
            ),
            _form(
                Form.DELETE_IDENTITY,
                view.tokens,
                _button(ui_text.DELETE_BUTTON, "danger"),
                person=person_id,
                identity=identity.id,
            ),
            class_="actions",
        ),
        _code_entry(view, identity) if code is CodeState.SENT else None,
        class_="item identity",
    )


def _request_code_form(
    view: PersonView, identity: StoredIdentity, code: CodeState | None
) -> Markup | None:
    """Ask for a code, or for a new one once one was sent; nothing while one is being sent."""
    if code is CodeState.QUEUED:
        return None
    text = ui_text.REQUEST_CODE_BUTTON if code is None else ui_text.RESEND_CODE_BUTTON
    return _form(
        Form.REQUEST_CODE,
        view.tokens,
        _button(text, "secondary"),
        person=view.person.id,
        identity=identity.id,
    )


def _code_entry(view: PersonView, identity: StoredIdentity) -> Markup:
    """The field for the mailed code; it never shows a posted value, so no code is echoed."""
    field_id = f"code-{identity.id}"
    error = _refill_for(view.refill, Form.CONFIRM_CODE, identity=str(identity.id)).errors.get(
        Field.CODE
    )
    error_id = f"{field_id}-error"
    field = _el(
        "div",
        _label(field_id, ui_text.CODE_LABEL),
        _el(
            "input",
            id=field_id,
            type="text",
            name=Field.CODE,
            inputmode="numeric",
            autocomplete="one-time-code",
            maxlength=6,
            required=True,
            aria_invalid=error and "true",
            aria_describedby=error and error_id,
        ),
        _field_error(error_id, error),
        class_="field",
    )
    form = _form(
        Form.CONFIRM_CODE,
        view.tokens,
        field,
        _submit(ui_text.CONFIRM_CODE_BUTTON),
        person=view.person.id,
        identity=identity.id,
    )
    return _el("div", form, class_="code-entry")


def _value_text(value: IdentityValue) -> str:
    match value:
        case Email(address=address):
            return address
        case Phone(number=number):
            return number
        case PostalAddress():
            return ui_text.postal_line(value)


def _folded(summary: str, *content: Node, open_: bool) -> Markup:
    """A form folded under a line that opens it, without script."""
    return _el("details", _el("summary", summary), *content, class_="add", open=open_)


def _add_identity_form(view: PersonView, kind: IdentityKind) -> Markup:
    prefix = f"add-{kind}"
    refill = _refill_for(view.refill, Form.ADD_IDENTITY, kind=kind)
    form = _form(
        Form.ADD_IDENTITY,
        view.tokens,
        _IDENTITY_FIELDS[kind](prefix, refill),
        _status_choice(prefix, refill),
        _submit(ui_text.ADD_BUTTON),
        person=view.person.id,
        kind=kind,
    )
    return _folded(ui_text.KIND_ADD_HEADINGS[kind], form, open_=refill is not _FRESH)


def _submit(text: str) -> Markup:
    """A form's own button, at the end of its row."""
    return _el("div", _button(text), class_="form-actions")


_IDENTITY_FIELDS: Mapping[IdentityKind, Callable[[str, _Refill], Node]] = {
    IdentityKind.EMAIL: lambda prefix, refill: _text_field(
        prefix,
        Field.EMAIL,
        ui_text.EMAIL_LABEL,
        refill,
        hint=ui_text.FIRST_EMAIL_HINT,
        inputmode="email",
    ),
    IdentityKind.PHONE: lambda prefix, refill: _text_field(
        prefix, Field.PHONE, ui_text.PHONE_LABEL, refill, hint=ui_text.PHONE_HINT, inputmode="tel"
    ),
    IdentityKind.POSTAL_ADDRESS: lambda prefix, refill: (
        _text_field(prefix, Field.STREET, ui_text.STREET_LABEL, refill),
        _text_field(prefix, Field.POSTAL_CODE, ui_text.POSTAL_CODE_LABEL, refill),
        _text_field(prefix, Field.CITY, ui_text.CITY_LABEL, refill),
        _text_field(
            prefix, Field.COUNTRY, ui_text.COUNTRY_LABEL, refill, hint=ui_text.COUNTRY_HINT
        ),
    ),
}


def _status_choice(prefix: str, refill: _Refill) -> Markup:
    """Radio buttons with one always checked, so the form always sends a status."""
    posted = refill.values.get(Field.STATUS)
    chosen = IdentityStatus(posted) if posted in IdentityStatus else IdentityStatus.CURRENT
    choices = (
        _el(
            "label",
            _el(
                "input",
                id=f"{prefix}-status-{status}",
                type="radio",
                name=Field.STATUS,
                value=status,
                checked=status is chosen,
            ),
            " ",
            ui_text.STATUSES[status],
            for_=f"{prefix}-status-{status}",
        )
        for status in IdentityStatus
    )
    return _el("fieldset", _el("legend", ui_text.STATUS_LEGEND), choices, class_="field")


def _region_section(view: PersonView) -> Markup:
    labels = {place.code: region_names.name(place.code, place.label) for place in view.places}
    regions = sorted(
        view.person.regions, key=lambda region: _region_name(region, labels).casefold()
    )
    items = [_region_item(view, region, labels) for region in regions]
    listing = _el("ul", items, class_="list") if items else _empty(ui_text.NO_REGIONS)
    return _card(ui_text.REGIONS_HEADING, listing, _region_picker(view))


def _region_name(region: PersonRegion, labels: Mapping[str, str]) -> str:
    return labels.get(region.code, region.code)


def _region_item(view: PersonView, region: PersonRegion, labels: Mapping[str, str]) -> Markup:
    hint = _region_hint(region)
    return _el(
        "li",
        _el(
            "div",
            _el("span", _region_name(region, labels), class_="value"),
            None if hint is None else _el("span", hint, class_="supporting"),
            class_="item-text",
        ),
        _el(
            "div",
            _form(
                Form.REMOVE_REGION,
                view.tokens,
                _button(ui_text.REMOVE_BUTTON, "secondary"),
                person=view.person.id,
                region=region.code,
            ),
            class_="actions",
        ),
        class_="item region",
    )


def _region_hint(region: PersonRegion) -> Markup | None:
    # An unlisted region is never in the first build-out; "not listed" says more.
    if not region.listed:
        return _el("span", ui_text.NOT_LISTED, class_="badge warn")
    if not region.first_buildout:
        return _el("span", ui_text.NO_REQUESTS_YET, class_="badge")
    return None


def _region_picker(view: PersonView) -> Markup:
    """The folded region form, open while the person has no region or its error shows.

    It offers each region requests are drafted for and the person does not hold yet;
    the others are named under it, folded, with no way to pick them.
    """
    if not view.places:
        return _empty(ui_text.REGIONS_AFTER_SYNC)
    held = {region.code for region in view.person.regions}
    offered = sorted(
        (p for p in view.places if p.first_buildout and p.code not in held),
        key=lambda place: region_names.picker_order(place.code, place.label),
    )
    refill = _refill_for(view.refill, Form.ADD_REGION)
    form = _region_form(view, offered, refill) if offered else _empty(ui_text.ALL_REGIONS_CHOSEN)
    return _folded(
        ui_text.ADD_REGION_HEADING,
        form,
        _more_regions(view.places),
        open_=not view.person.regions or refill is not _FRESH,
    )


def _region_form(view: PersonView, offered: Sequence[ListedPlace], refill: _Refill) -> Markup:
    """One radio button per offered region; a refused form keeps the posted choice."""
    field_id = "add-region-region"
    error = refill.errors.get(Field.REGION)
    error_id = f"{field_id}-error"
    posted = refill.values.get(Field.REGION)
    choices = (
        _el(
            "label",
            _el(
                "input",
                id=f"{field_id}-{place.code}",
                type="radio",
                name=Field.REGION,
                value=place.code,
                required=True,
                checked=place.code == posted,
                aria_invalid=error and "true",
                aria_describedby=error and error_id,
            ),
            _el(
                "span",
                _el("span", region_names.name(place.code, place.label)),
                _hint_line(region_names.HINTS.get(place.code)),
                class_="choice-text",
            ),
            for_=f"{field_id}-{place.code}",
        )
        for place in offered
    )
    field = _el(
        "fieldset",
        _el("legend", ui_text.REGION_LABEL, " ", _required_mark()),
        choices,
        _field_error(error_id, error),
        class_="field choices",
    )
    return _form(
        Form.ADD_REGION, view.tokens, field, _submit(ui_text.ADD_BUTTON), person=view.person.id
    )


def _hint_line(hint: str | None) -> Markup | None:
    return None if hint is None else _el("span", hint, class_="supporting")


def _more_regions(places: Iterable[ListedPlace]) -> Markup | None:
    """The places no request is drafted for yet, folded and only named."""
    names = sorted(
        (region_names.name(p.code, p.label) for p in places if not p.first_buildout),
        key=str.casefold,
    )
    if not names:
        return None
    return _el(
        "details",
        _el("summary", ui_text.MORE_REGIONS_HEADING),
        _el("p", ui_text.MORE_REGIONS_TEXT, class_="hint"),
        _el("p", ", ".join(names)),
        class_="more",
    )


def _delete_dialog(view: PersonView) -> Markup:
    """The delete confirmation: a dialog the button opens, or a card while its error shows.

    A popover opens without script. The server cannot open it, so a refused delete
    shows the same form as a card on the page instead.
    """
    field_id = "delete-person-confirm"
    refill = _refill_for(view.refill, Form.DELETE_PERSON)
    error = refill.errors.get(Field.CONFIRM)
    error_id = f"{field_id}-error"
    as_dialog = refill is _FRESH
    confirm = _el(
        "input",
        id=field_id,
        type="checkbox",
        name=Field.CONFIRM,
        value="yes",
        checked=error is None and Field.CONFIRM in refill.values,
        required=True,
        aria_invalid=error and "true",
        aria_describedby=error and error_id,
    )
    field = _el(
        "div",
        _el(
            "label",
            confirm,
            " ",
            ui_text.DELETE_PERSON_CONFIRM,
            " ",
            _required_mark(),
            for_=field_id,
        ),
        _field_error(error_id, error),
        class_="field",
    )
    cancel = (
        _el(
            "button",
            ui_text.CANCEL_BUTTON,
            class_="button secondary",
            type="button",
            popovertarget=_DELETE_DIALOG,
            popovertargetaction="hide",
        )
        if as_dialog
        else None
    )
    form = _form(
        Form.DELETE_PERSON,
        view.tokens,
        field,
        _el(
            "div",
            cancel,
            _button(ui_text.DELETE_PERSON_BUTTON, "loud-danger"),
            class_="dialog-actions",
        ),
        person=view.person.id,
    )
    box = _el(
        "div",
        _el("h2", ui_text.DELETE_PERSON_HEADING, id=f"{_DELETE_DIALOG}-heading"),
        _el("p", ui_text.DELETE_PERSON_TEXT),
        form,
        class_="dialog-box",
    )
    # The popover itself covers the page, so a click beside the box lands on it and
    # never on a button behind the scrim; the box is what the user sees as the dialog.
    return _el(
        "div",
        box,
        class_="dialog" if as_dialog else "card",
        id=_DELETE_DIALOG,
        popover=as_dialog,
        role="dialog" if as_dialog else None,
        aria_labelledby=f"{_DELETE_DIALOG}-heading" if as_dialog else None,
    )


def mailbox_page(view: MailboxView) -> bytes:
    """What the work mailbox is for, whether it is set up, and the connection test."""
    return _document(
        ui_text.MAILBOX_HEADING,
        _el("p", ui_text.MAILBOX_EXPLAINED, class_="lead"),
        _alerts(None, view.notice),
        _setup_section(view.mailbox),
        _card(ui_text.TEST_HEADING, _el("p", ui_text.TEST_EXPLAINED, class_="hint"), _test(view)),
        tab="mailbox",
    )


def _setup_section(mailbox: MailboxSettings | None) -> Markup:
    """The state in the card's head; the steps while there is no mailbox, else server and port."""
    ready = mailbox is not None
    state = _el(
        "span",
        ui_text.CONFIGURED if ready else ui_text.NOT_CONFIGURED,
        class_="badge ok state" if ready else "badge warn state",
    )
    if mailbox is None:
        content: Node = _el("ol", (_el("li", step) for step in ui_text.SETUP_STEPS), class_="steps")
    else:
        content = _el(
            "dl",
            _el("dt", ui_text.SERVER_LABEL),
            _el("dd", mailbox.host),
            _el("dt", ui_text.PORT_LABEL),
            _el("dd", mailbox.port),
        )
    return _el(
        "section",
        _el("div", _el("h2", ui_text.SETUP_HEADING), state, class_="card-head"),
        content,
        _el("p", ui_text.SETTINGS_FROM_START, class_="hint"),
        class_="card",
    )


def _test(view: MailboxView) -> Node:
    if view.mailbox is None:
        return _empty(ui_text.TEST_AFTER_SETUP)
    last = view.last
    if last is None:
        return _el("p", ui_text.NO_TEST_YET), _test_form(view)
    blocked = last.outcome == LOGIN_REFUSED
    cooling = view.notice is Notice.COOLING
    good = "ok" if isinstance(last.outcome, Ok) else "failed"
    return (
        _el("p", ui_text.last_test(last.at)),
        _el("p", ui_text.outcome_text(last.outcome), class_=f"result {good}"),
        _el("p", ui_text.BLOCKED_UNTIL_RESTART, class_="blocked") if blocked else None,
        _el("p", ui_text.next_test(last.at + COOLDOWN), class_="hint") if cooling else None,
        None if blocked else _test_form(view),
    )


def _test_form(view: MailboxView) -> Markup:
    return _el(
        "div",
        _form(Form.MAILBOX_TEST, view.tokens, _button(ui_text.TEST_BUTTON)),
        class_="card-actions",
    )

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
from datetime import datetime

from databroker_shield import region_names, ui_text
from databroker_shield.approval import AttentionLetter, LawLetter, Review
from databroker_shield.deadlines import no_result_due, reminder_due
from databroker_shield.followups import resend_due
from databroker_shield.ha_state import SendingWord, sending_word
from databroker_shield.mailbox_check import COOLDOWN, LastCheck, Ok
from databroker_shield.metrics import NOTHING, SPECS, Counter, Gauge, Metric, Readings
from databroker_shield.outcomes import FINAL, SUCCESS, overdue_from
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
from databroker_shield.requests import CodeState, LetterState, NothingToDraft, OutcomeState
from databroker_shield.sending import Pause
from databroker_shield.settings import MailboxSettings
from databroker_shield.ui_forms import FIELD_LIMITS, Field, FieldError, Form, FormErrors, mint_token
from databroker_shield.ui_text import Badge, Banner, FixedPage, NextStep, Notice, Part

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
    metrics: Readings
    """The app-wide numbers, as the sensors show them (R21)."""
    refill: FormErrors | None = None
    """The add-person form as posted, with its errors; empty errors only refill the values."""
    banner: Banner | None = None
    notice: Notice | None = None


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class LetterOutcome:
    """A handed-over letter as the person's page lists it; never its reference or a reply."""

    broker: str
    """As upstream names the broker, else its key."""
    delivery: LetterState
    """Sent, or unknown while the mail server's confirmation is missing."""
    state: OutcomeState
    deadline_at: datetime
    """The deadline in force, extended or not."""
    rebutted_at: datetime | None
    reminded_at: datetime | None
    bounced_at: datetime | None
    """When the first bounce of the original that may pass arrived."""
    rebuttal_refused: bool
    """Whether the rebuttal was refused, so it never goes and the reminder comes next."""
    reminder_refused_at: datetime | None
    """When the refused reminder was queued; its no-result timer runs from then."""
    redirect_to: str | None = None
    """The address on the broker's domain the broker named; later mail goes there."""
    redirected_at: datetime | None = None


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class PersonView:
    tokens: Tokens
    person: Person
    places: tuple[ListedPlace, ...]
    """Every place upstream lists; empty before the first sync."""
    brokers: int
    """How many brokers apply to the person's regions; 0 when nothing can be drafted."""
    review: Review
    """The person's requests and letters, as the last derivation left them."""
    nothing_to_draft: NothingToDraft | None
    """Why the person gets no draft now; None when drafts follow the regions."""
    sending: bool
    """Whether the app started with SMTP settings; without, no code or approval is offered."""
    pause: Pause | None
    """The pause of all sending while it lasts."""
    blocked: bool
    """Whether a mail server refused the login; nothing is sent until the app restarts."""
    codes: Mapping[int, CodeState]
    """By identity ID, each code that can still be sent or entered; never the code itself."""
    outcomes: tuple[LetterOutcome, ...]
    """Every letter still handed over, with what came of it (R18)."""
    waiting_rounds: int
    """Rounds past the first whose drafts wait for the owner's approval (R15)."""
    now: datetime
    """The instant the page is for; a letter past its deadline and grace day is overdue."""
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
    sending: bool
    """Whether the app started with SMTP settings."""
    pause: Pause | None
    """The pause of all sending while it lasts."""
    blocked: bool
    """Whether a mail server refused the login; no test runs and nothing is sent until restart."""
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
    # The numbers lead once something was counted; before, the note stays below the
    # persons, so a new user meets the add form first.
    counted = view.metrics.values != NOTHING.values
    statistics = _statistics_section(view.metrics)
    return _document(
        ui_text.PERSONS_HEADING,
        _alerts(view.banner, view.notice),
        setup,
        statistics if counted else None,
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
        None if counted else statistics,
        tab="./",
    )


_LEAD_METRICS: tuple[Metric, ...] = (
    Counter.ANSWERED,
    Counter.DELETED,
    Gauge.OVERDUE,
    Gauge.ANSWER_RATE,
    Gauge.MEDIAN_DAYS_TO_ANSWER,
)
"""The numbers the Statistik card leads with; the others follow them."""


def _statistics_section(readings: Readings) -> Markup:
    """The sensors' numbers; one line while nothing was counted or measured yet (R21).

    Not ``letters_sent`` alone: letters handed over before the counters existed
    have outcomes the gauges measure while that counter is still zero.
    """
    values = readings.values
    if values == NOTHING.values:
        return _card(ui_text.STATISTICS_HEADING, _empty(ui_text.NO_LETTERS_SENT))

    shown = [*_LEAD_METRICS, *(metric for metric in SPECS if metric not in _LEAD_METRICS)]
    return _card(
        ui_text.STATISTICS_HEADING,
        _el(
            "div",
            (
                _stat(ui_text.metric_value(metric, values[metric]), ui_text.METRIC_LABELS[metric])
                for metric in shown
            ),
            class_="stats",
        ),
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
    """One person: name with rename and delete, the status, contacts and regions, the letters.

    The letters come last: a list of hundreds would push the contact data out of sight.
    """
    person = view.person
    top = (
        _el("a", ui_text.BACK_TO_PERSONS, class_="back", href="./"),
        _el(
            "div",
            _el("h1", person.display_name),
            _el(
                "div",
                _opener(ui_text.RENAME_BUTTON, Form.RENAME_PERSON, "secondary"),
                _opener(ui_text.DELETE_PERSON_BUTTON, Form.DELETE_PERSON, "danger"),
                class_="head-actions",
            ),
            class_="page-head",
        ),
    )
    return _document(
        person.display_name,
        _alerts(view.banner, view.notice),
        _rename_dialog(view),
        _delete_dialog(view),
        _approve_dialog(view),
        _status_section(view),
        _el("div", _contacts_section(view), _region_section(view), class_="columns"),
        _letters_section(view),
        tab="./",
        top_of_main=top,
        wide=True,
    )


def _opener(text: str, dialog: Form, variant: str | None = None) -> Markup:
    """A button that opens the dialog of ``dialog``, whose id is the form's path."""
    variant_class = "button" if variant is None else f"button {variant}"
    return _el("button", text, class_=variant_class, type="button", popovertarget=dialog)


_KIND_ORDER = (IdentityKind.EMAIL, IdentityKind.PHONE, IdentityKind.POSTAL_ADDRESS)
_OTHER_STATUS = {
    IdentityStatus.CURRENT: IdentityStatus.FORMER,
    IdentityStatus.FORMER: IdentityStatus.CURRENT,
}


def _status_section(view: PersonView) -> Markup:
    """The counts, why drafts cannot go out, the sending state and letters needing attention."""
    review = view.review
    stats = _el(
        "div",
        _stat(len(view.person.regions), ui_text.STAT_REGIONS),
        _stat(view.brokers, ui_text.STAT_BROKERS),
        _stat(review.drafts, ui_text.STAT_DRAFTS),
        _stat(review.approved, ui_text.STAT_APPROVED),
        _stat(review.sent, ui_text.STAT_SENT),
        _stat(len(review.attention) + view.waiting_rounds, ui_text.STAT_ATTENTION),
        class_="stats",
    )
    why = (
        None
        if view.nothing_to_draft is None
        else _empty(ui_text.NOTHING_TO_DRAFT[view.nothing_to_draft])
    )
    withdraw = (
        (
            _el("p", ui_text.WITHDRAW_TEXT, class_="hint"),
            _el(
                "div",
                _form(
                    Form.WITHDRAW_APPROVAL,
                    view.tokens,
                    _button(ui_text.WITHDRAW_BUTTON, "secondary"),
                    person=view.person.id,
                ),
                class_="card-actions",
            ),
        )
        if _withdrawable(review)
        else None
    )
    return _card(
        ui_text.STATUS_HEADING,
        stats,
        _el("p", ui_text.DRAFTS_FOLLOW_REGIONS, class_="hint"),
        why,
        _reasons(review),
        _sending_line(view.sending, view.pause, view.blocked),
        _attention_list(view),
        withdraw,
    )


def _withdrawable(review: Review) -> bool:
    """While something is approved, or later rounds would continue after a sent letter (R16)."""
    return bool(review.approved) or (review.continuation and review.sent_letters > 0)


def _reasons(review: Review) -> Markup | None:
    """Why drafts may not go out, one short line per reason."""
    if not review.holds:
        return None
    lines = (_el("li", ui_text.held(hold, count)) for hold, count in review.holds.items())
    return _el("ul", lines, class_="reasons")


def _sending_line(sending: bool, pause: Pause | None, blocked: bool) -> Markup:
    """Whether mail can go out now: off without SMTP settings, stopped, paused, or ready.

    Covers R16 and R21; the order is ``sending_word``'s, which the sensor shows too.
    """
    word = sending_word(configured=sending, blocked=blocked, paused=pause is not None)
    match word:
        case SendingWord.OFF:
            return _sending_badge(ui_text.SENDING_OFF, "badge", ui_text.SENDING_OFF_TEXT)
        case SendingWord.BLOCKED:
            return _sending_badge(
                ui_text.SENDING_BLOCKED, "badge warn", ui_text.SENDING_BLOCKED_TEXT
            )
        case SendingWord.PAUSED if pause is not None:
            return _sending_badge(
                ui_text.SENDING_PAUSED,
                "badge warn",
                ui_text.paused_until(pause.until, pause.reason),
            )
        case _:
            return _sending_badge(ui_text.SENDING_READY, "badge ok")


def _sending_badge(label: str, badge: str, text: str | None = None) -> Markup:
    if text is None:
        return _el("p", _el("span", label, class_=badge), class_="sending")
    return _el("p", _el("span", label, class_=badge), " ", text, class_="sending")


def _attention_list(view: PersonView) -> Markup | None:
    """Each letter whose delivery is unknown or refused, with a way to send it again.

    Then one row for the later rounds that wait for approval; it names no broker and
    points to the approval button instead of offering a button of its own (R15).
    """
    if not view.review.attention and not view.waiting_rounds:
        return None
    return _el(
        "ul",
        (_attention_item(view, letter) for letter in view.review.attention),
        _rounds_item(view) if view.waiting_rounds else None,
        class_="list",
    )


def _rounds_item(view: PersonView) -> Markup:
    pointer = ui_text.ROUND_WAITING_POINTER if _approvable(view) else None
    return _el(
        "li",
        _el(
            "div",
            _el("span", ui_text.waiting_rounds(view.waiting_rounds), class_="value"),
            _el(
                "span",
                _el("span", ui_text.ROUND_WAITING, class_="badge warn"),
                _el("span", ui_text.ROUND_WAITING_TEXT, pointer and " ", pointer),
                class_="supporting",
            ),
            class_="item-text",
        ),
        class_="item letter-row",
    )


def _attention_item(view: PersonView, letter: AttentionLetter) -> Markup:
    duplicate = letter.state is LetterState.UNKNOWN
    return _el(
        "li",
        _el(
            "div",
            _el("span", letter.broker, class_="value"),
            _el(
                "span",
                _el("span", ui_text.ATTENTION_STATES[letter.state], class_="badge warn"),
                _el("span", ui_text.moment(letter.created_at)),
                _el("span", ui_text.DUPLICATE_HINT) if duplicate else None,
                class_="supporting",
            ),
            class_="item-text",
        ),
        _requeue_form(view, letter) if view.sending else None,
        class_="item letter-row",
    )


def _requeue_form(view: PersonView, letter: AttentionLetter) -> Markup:
    """Send the letter again; offered only with SMTP settings, as approving is (R21)."""
    return _el(
        "div",
        _form(
            Form.REQUEUE,
            view.tokens,
            _button(ui_text.REQUEUE_BUTTON, "secondary"),
            person=view.person.id,
            letter=letter.id,
        ),
        class_="actions",
    )


def _letters_section(view: PersonView) -> Markup | None:
    """The sent letters by outcome, the open letter of each law, and the approval button.

    Covers R9 and R18. The card stays once a letter went out, so the continuation
    line and the way to switch it on again stay with the letters it governs.
    """
    review = view.review
    if not review.laws and not view.outcomes and not review.sent_letters:
        return None
    if _approvable(view):
        opener = ui_text.APPROVE_BUTTON
    elif _resumable(view):
        opener = ui_text.RESUME_BUTTON
    else:
        opener = None
    approve = (
        None
        if opener is None
        else _el("div", _opener(opener, Form.APPROVE_ALL), class_="card-actions")
    )
    return _card(
        ui_text.LETTERS_HEADING,
        _continuation_line(review.continuation),
        _progress(view),
        _outcome_groups(view),
        _el("p", ui_text.LETTERS_EXPLAINED, class_="hint") if review.laws else None,
        (_law_letter(law) for law in review.laws),
        approve,
    )


FOLD_SHOWN = 25
"""Letters a fold lists before it folds the rest, so a fold of hundreds stays short."""


_FOLDS: tuple[OutcomeState, ...] = (
    OutcomeState.REDIRECT,
    OutcomeState.DEMAND,
    OutcomeState.BOUNCED,
    OutcomeState.REMINDED,
    OutcomeState.REBUTTED,
    OutcomeState.ANSWERED,
    OutcomeState.RECEIPT,
    OutcomeState.EXTENDED,
    OutcomeState.REDIRECTED,
    OutcomeState.WAITING,
    OutcomeState.DELETED,
    OutcomeState.NO_DATA,
    OutcomeState.REFUSED,
    OutcomeState.NO_RESULT,
    OutcomeState.UNDELIVERABLE,
    OutcomeState.CLOSED,
)
"""The folds of the sent letters, one per state: steps first, then waiting, then final."""


def _outcome_groups(view: PersonView) -> Node:
    """The sent letters folded by state, overdue ones first in a fold of their own (R18).

    The fold names the state, so its rows carry no state badge; in the overdue fold
    each row keeps its state instead. Folds that need a step are open.
    """
    overdue = [letter for letter in view.outcomes if _overdue(letter, view.now)]
    by_state: dict[OutcomeState, list[LetterOutcome]] = {state: [] for state in _FOLDS}
    for letter in view.outcomes:
        if not _overdue(letter, view.now):
            by_state[letter.state].append(letter)
    folds = [
        _fold(ui_text.OVERDUE, Badge.WARN, overdue, view.now, with_state=True),
        *(
            _fold(ui_text.OUTCOMES[state].label, ui_text.OUTCOMES[state].badge, letters, view.now)
            for state, letters in by_state.items()
        ),
    ]
    return (fold for fold in folds if fold is not None)


def _fold(
    label: str,
    badge: Badge,
    letters: Sequence[LetterOutcome],
    now: datetime,
    *,
    with_state: bool = False,
) -> Markup | None:
    if not letters:
        return None
    ordered = sorted(letters, key=lambda one: (one.deadline_at, one.broker))
    return _el(
        "details",
        _el(
            "summary",
            _el("span", label, class_=_BADGE_CLASSES[badge]),
            " ",
            ui_text.fold_count(len(letters)),
        ),
        _outcome_list(ordered, now, with_state=with_state),
        class_="outcomes",
        open=badge is Badge.WARN,
    )


def _outcome_list(letters: Sequence[LetterOutcome], now: datetime, *, with_state: bool) -> Node:
    """The first ``FOLD_SHOWN`` letters, then the rest under a closed fold of its own."""
    shown, rest = letters[:FOLD_SHOWN], letters[FOLD_SHOWN:]

    def grid(part: Sequence[LetterOutcome]) -> Markup:
        return _el(
            "ul",
            (_outcome_item(letter, with_state=with_state) for letter in part),
            class_="list grid",
        )

    more = (
        _el(
            "details",
            _el("summary", ui_text.more_letters(len(rest))),
            grid(rest),
            class_="more-letters",
        )
        if rest
        else None
    )
    return (grid(shown), more)


def _part(letter: LetterOutcome, now: datetime) -> Part | None:
    """The letter's part of the progress bar; a letter closed by the next round has none."""
    if letter.state is OutcomeState.CLOSED:
        return None
    if letter.state in SUCCESS:
        return Part.DONE
    if letter.state in FINAL:
        return Part.ENDED
    if ui_text.OUTCOMES[letter.state].badge is Badge.WARN or _overdue(letter, now):
        return Part.STEP
    return Part.WAITING


def _progress(view: PersonView) -> Markup | None:
    """How far the person's letters are: a bar of the parts and the same counts in words.

    The unsent part is the letters the open requests still make, one per broker. The
    bar is SVG, since the panel's policy allows no inline style for a width.
    """
    counts = dict.fromkeys(Part, 0)
    for letter in view.outcomes:
        part = _part(letter, view.now)
        if part is not None:
            counts[part] += 1
    counts[Part.UNSENT] = view.review.letters
    total = sum(counts.values())
    if total == 0:
        return None
    head = ui_text.progress(total - counts[Part.UNSENT], total, counts[Part.DONE])
    drawn = [(part, count) for part, count in counts.items() if count]
    rects, before = [], 0
    for part, count in drawn:
        rects.append(
            _el(
                "rect",
                class_=f"part {part.value}",
                x=_percent(before, total),
                y="0",
                width=_percent(count, total),
                height="100%",
            )
        )
        before += count
    legend = (
        _el(
            "li",
            _el("span", class_=f"swatch {part.value}"),
            f"{count} {ui_text.PARTS[part]}",
            class_="legend-item",
        )
        for part, count in drawn
    )
    return _el(
        "div",
        _el("p", head, class_="progress-head"),
        _el("svg", rects, class_="bar", role="img", aria_label=head),
        _el("ul", legend, class_="legend"),
        class_="progress",
    )


def _percent(part: int, total: int) -> str:
    return f"{round(100 * part / total, 2):g}%"


def _overdue(letter: LetterOutcome, now: datetime) -> bool:
    """Past the deadline and its grace day and not final, as the overdue sensor counts it."""
    since = overdue_from(letter.state, letter.deadline_at)
    return since is not None and since <= now


def _outcome_item(letter: LetterOutcome, *, with_state: bool) -> Markup:
    """One letter: the broker, then badges, deadline and next step on one short line."""
    words = ui_text.OUTCOMES[letter.state]
    delivery = ui_text.ATTENTION_STATES.get(letter.delivery)
    next_ = _next_step(letter, words.step)
    step = ui_text.next_step(next_, _step_at(letter, next_))
    return _el(
        "li",
        _el(
            "div",
            _el("span", letter.broker, class_="value"),
            _el(
                "span",
                # The fold names the state; only the overdue fold needs it on the row.
                _el("span", words.label, class_=_BADGE_CLASSES[words.badge])
                if with_state and letter.state is not OutcomeState.WAITING
                else None,
                None if delivery is None else _el("span", delivery, class_="badge warn"),
                _el("span", ui_text.deadline(letter.deadline_at)),
                None if step is None else _el("span", step),
                class_="supporting",
            ),
            class_="item-text",
        ),
        class_="item outcome",
    )


_BADGE_CLASSES: Mapping[Badge, str] = {
    Badge.NEUTRAL: "badge",
    Badge.WARN: "badge warn",
    Badge.OK: "badge ok",
    Badge.ERROR: "badge error",
}


def _next_step(letter: LetterOutcome, step: NextStep) -> NextStep:
    """The outcome's step, past a rebuttal or reminder that was refused, as ``followups.due``.

    A refused follow-up never goes again: after a refused rebuttal the reminder
    comes next, and a refused reminder runs out on the no-result timer. A redirect
    without an address on the broker's domain waits for the owner.
    """
    if step is NextStep.REBUTTAL and letter.rebuttal_refused:
        step = NextStep.REMINDER
    if step is NextStep.REMINDER and letter.reminder_refused_at is not None:
        step = NextStep.NO_RESULT
    if step is NextStep.REDIRECT and letter.redirect_to is None:
        step = NextStep.CHECK_ADDRESS
    return step


def _step_at(letter: LetterOutcome, step: NextStep) -> datetime | None:
    """When a dated step is due."""
    tried = letter.reminded_at or letter.reminder_refused_at
    match step:
        case NextStep.REMINDER:
            sent = [at for at in (letter.rebutted_at, letter.redirected_at) if at is not None]
            return reminder_due(letter.deadline_at, max(sent, default=None))
        case NextStep.NO_RESULT if tried is not None:
            return no_result_due(tried)
        case NextStep.RESEND if letter.bounced_at is not None:
            return resend_due(letter.bounced_at)
        case _:
            return None


def _continuation_line(on: bool) -> Markup:
    """Whether the last approval carries into follow-ups and later rounds (R15, R16)."""
    if on:
        label, badge, text = ui_text.CONTINUATION_ON, "badge ok", ui_text.CONTINUATION_ON_TEXT
    else:
        label, badge, text = ui_text.CONTINUATION_OFF, "badge", ui_text.CONTINUATION_OFF_TEXT
    return _el("p", _el("span", label, class_=badge), " ", text, class_="continuation")


def _approvable(view: PersonView) -> bool:
    return view.sending and view.review.approvable


def _resumable(view: PersonView) -> bool:
    """Nothing to approve, but an approval would switch the continuation on again (R16).

    Offered once a letter went out or may have, as the letters card then shows it.
    """
    review = view.review
    handed_over = review.sent_letters > 0 or bool(view.outcomes)
    return view.sending and not review.approvable and not review.continuation and handed_over


def _law_letter(law: LawLetter) -> Markup:
    rows = (
        _el(
            "li",
            _el(
                "div",
                _el("span", row.name, class_="value"),
                _el("span", row.recipient or ui_text.FORM_ONLY, class_="supporting"),
                class_="item-text",
            ),
            class_="item broker",
        )
        for row in law.brokers
    )
    return _el(
        "details",
        _el("summary", ui_text.law_summary(law.name, len(law.brokers))),
        _el("pre", law.preview, class_="letter"),
        _el(
            "details",
            _el("summary", ui_text.RECIPIENTS),
            _el("ul", rows, class_="list"),
            class_="brokers",
        ),
        class_="law",
    )


def _stat(count: int | str, label: str) -> Markup:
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
    stopped = view.pause is not None or view.blocked
    paused = _sending_line(view.sending, view.pause, view.blocked) if stopped else None
    return _card(
        ui_text.CONTACTS_HEADING,
        setup,
        paused,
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
    offer_code = view.sending and _confirmable(identity)
    code = view.codes.get(identity.id) if offer_code else None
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
            _request_code_form(view, identity, code) if offer_code and code is None else None,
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
        _code_entry(view, identity, code) if code is CodeState.SENT else None,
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


def _code_entry(view: PersonView, identity: StoredIdentity, code: CodeState) -> Markup:
    """The code step in one row: the field, its confirm, and asking for a new code.

    The field never shows a posted value, so no code is echoed.
    """
    field_id = f"code-{identity.id}"
    error = _refill_for(view.refill, Form.CONFIRM_CODE, identity=str(identity.id)).errors.get(
        Field.CODE
    )
    error_id = f"{field_id}-error"
    field = _el(
        "div",
        # The form's only field: a required mark would tell nothing.
        _el("label", ui_text.CODE_LABEL, for_=field_id),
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
    return _el("div", form, _request_code_form(view, identity, code), class_="code-entry")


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


def _dialog(
    dialog: Form,
    view: PersonView,
    heading: str,
    intro: Node,
    fields: Node,
    *,
    submit: Markup,
    **hidden: str | int,
) -> Markup:
    """The dialog of one form: a popover its opener shows, or a card while its error shows.

    A popover opens without script. The server cannot open it, so a refused form
    shows the same content as a card on the page instead, without the cancel button.
    """
    as_dialog = _refill_for(view.refill, dialog) is _FRESH
    cancel = (
        _el(
            "button",
            ui_text.CANCEL_BUTTON,
            class_="button secondary",
            type="button",
            popovertarget=dialog,
            popovertargetaction="hide",
        )
        if as_dialog
        else None
    )
    form = _form(
        dialog,
        view.tokens,
        fields,
        _el("div", cancel, submit, class_="dialog-actions"),
        person=view.person.id,
        **hidden,
    )
    box = _el("div", _el("h2", heading, id=f"{dialog}-heading"), intro, form, class_="dialog-box")
    # The popover itself covers the page, so a click beside the box lands on it and
    # never on a button behind the scrim; the box is what the user sees as the dialog.
    return _el(
        "div",
        box,
        class_="dialog" if as_dialog else "card",
        id=dialog,
        popover=as_dialog,
        role="dialog" if as_dialog else None,
        aria_labelledby=f"{dialog}-heading" if as_dialog else None,
    )


def _confirm_field(form: Form, label: str, refill: _Refill) -> Markup:
    """The required tick of a dialog; a busy retry keeps it, a refused one shows the error."""
    field_id = f"{form}-confirm"
    error = refill.errors.get(Field.CONFIRM)
    error_id = f"{field_id}-error"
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
    return _el(
        "div",
        _el("label", confirm, _el("span", label, " ", _required_mark()), for_=field_id),
        _field_error(error_id, error),
        class_="field confirm",
    )


def _delete_dialog(view: PersonView) -> Markup:
    """The delete confirmation, with how many letters went out and what replies then do."""
    refill = _refill_for(view.refill, Form.DELETE_PERSON)
    sent = view.review.sent_letters
    return _dialog(
        Form.DELETE_PERSON,
        view,
        ui_text.DELETE_PERSON_HEADING,
        (
            _el("p", ui_text.DELETE_PERSON_TEXT),
            _el("p", ui_text.delete_letters(sent)) if sent else None,
        ),
        _confirm_field(Form.DELETE_PERSON, ui_text.DELETE_PERSON_CONFIRM, refill),
        submit=_button(ui_text.DELETE_PERSON_BUTTON, "loud-danger"),
    )


def _rename_dialog(view: PersonView) -> Markup:
    """A new name under the rule letters need; it starts with the current name (R29)."""
    refill = _refill_for(view.refill, Form.RENAME_PERSON)
    if refill is _FRESH:
        refill = _Refill({Field.NAME: view.person.display_name}, {})
    return _dialog(
        Form.RENAME_PERSON,
        view,
        ui_text.RENAME_HEADING,
        _el("p", ui_text.RENAME_TEXT),
        _text_field(Form.RENAME_PERSON, Field.NAME, ui_text.NAME_LABEL, refill),
        submit=_button(ui_text.SAVE_BUTTON),
    )


def _approve_dialog(view: PersonView) -> Markup | None:
    """Counts per law, the reasons, the estimate and the tick, for the drafts shown (R8, R9).

    With nothing to approve it only switches the continuation on again (R16).
    """
    review = view.review
    refill = _refill_for(view.refill, Form.APPROVE_ALL)
    if _resumable(view):
        return _dialog(
            Form.APPROVE_ALL,
            view,
            ui_text.RESUME_HEADING,
            _el("p", ui_text.RESUME_TEXT),
            _confirm_field(Form.APPROVE_ALL, ui_text.RESUME_CONFIRM, refill),
            submit=_button(ui_text.RESUME_NOW),
            digest=review.digest,
        )
    if not _approvable(view):
        return None
    counts = (_el("li", ui_text.law_drafts(law.name, law.sendable)) for law in review.laws)
    estimate = (
        None if review.days is None else _el("p", ui_text.estimate(review.letters, review.days))
    )
    return _dialog(
        Form.APPROVE_ALL,
        view,
        ui_text.APPROVE_HEADING,
        (
            _el("p", ui_text.APPROVE_TEXT),
            _el("p", ui_text.APPROVE_COVERS),
            _el("ul", counts, class_="reasons"),
            _reasons(review),
            estimate,
        ),
        _confirm_field(Form.APPROVE_ALL, ui_text.APPROVE_CONFIRM, refill),
        submit=_button(ui_text.APPROVE_NOW),
        digest=review.digest,
    )


def mailbox_page(view: MailboxView) -> bytes:
    """What the work mailbox is for, whether it is set up, and the connection test."""
    return _document(
        ui_text.MAILBOX_HEADING,
        _el("p", ui_text.MAILBOX_EXPLAINED, class_="lead"),
        _alerts(None, view.notice),
        _setup_section(view),
        _card(ui_text.TEST_HEADING, _el("p", ui_text.TEST_EXPLAINED, class_="hint"), _test(view)),
        tab="mailbox",
    )


def _setup_section(view: MailboxView) -> Markup:
    """The state in the card's head; the steps or server and port; whether mail goes out."""
    mailbox = view.mailbox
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
        _sending_line(view.sending, view.pause, view.blocked),
        _el("p", ui_text.SETTINGS_FROM_START, class_="hint"),
        class_="card",
    )


def _test(view: MailboxView) -> Node:
    if view.mailbox is None:
        return _empty(ui_text.TEST_AFTER_SETUP)
    last = view.last
    blocked = _el("p", ui_text.BLOCKED_UNTIL_RESTART, class_="blocked") if view.blocked else None
    if last is None:
        return _el("p", ui_text.NO_TEST_YET), blocked, None if view.blocked else _test_form(view)
    cooling = view.notice is Notice.COOLING
    good = "ok" if isinstance(last.outcome, Ok) else "failed"
    return (
        _el("p", ui_text.last_test(last.at)),
        _el("p", ui_text.outcome_text(last.outcome), class_=f"result {good}"),
        blocked,
        _el("p", ui_text.next_test(last.at + COOLDOWN), class_="hint") if cooling else None,
        None if view.blocked else _test_form(view),
    )


def _test_form(view: MailboxView) -> Markup:
    return _el(
        "div",
        _form(Form.MAILBOX_TEST, view.tokens, _button(ui_text.TEST_BUTTON)),
        class_="card-actions",
    )

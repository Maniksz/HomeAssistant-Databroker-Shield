"""The class of a broker's reply, decided by fixed German and English rules.

Pure module: a reply's relevant header values and decoded text in, one class
out. No database, no clock, no network, no AI. The text lives only in memory;
``Reply`` keeps it out of its repr so it cannot leak into a log.

A delivery-status report is decided by its action and status alone, never by
its text, which quotes the app's own letter. A failed 5.1.x report means the
address does not exist, any other failed 5.x.x report is another hard bounce,
and every other report (delayed, delivered, a 4.x.x status) is no reply at all,
so ``classify`` returns ``None`` for it and the caller ignores the mail.

Every other reply goes through the phrase families in a fixed order, the first
family that holds wins, and a reply no family holds for is "answered". Unsure
means answered, because answered keeps the reminder path alive while a false
"deleted" would end it. Before matching, quoted text and the sentences of the
app's own letter are cut, so a broker that quotes the request never confirms
it by accident. Deleted and no data also need a statement that is neither
negated nor conditional, and an extension must be announced, not merely
possible: a veto word within five words before the phrase (for deleted and
extension also inside it) vetoes the whole family for that reply. Demand and
extension phrases are tied to an asked action or an announced delay, because
each of them triggers a mail or moves a deadline.

The phrase lists are module data. A later version adds phrases here without
touching the rules, and each phrase has its own sample in the tests.
"""

import dataclasses
import re
import unicodedata
from html.parser import HTMLParser

from databroker_shield.requests import ReplyClass


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Dsn:
    """The ``Action`` and ``Status`` fields of a delivery-status report, as read."""

    action: str
    status: str


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Reply:
    auto_submitted: str | None
    """The raw ``Auto-Submitted`` header value, or ``None`` when the mail has none."""
    bulk: bool
    """Whether the mail is bulk or list mail. Carried for the caller; no rule reads it."""
    dsn: Dsn | None
    """Set for a delivery-status report; its text is then never classified."""
    text: str = dataclasses.field(repr=False)
    """The decoded text part, plain or HTML."""


def classify(
    reply: Reply,
    *,
    templates: tuple[str, ...],
    excluded: frozenset[str] = frozenset(),
    redirects: bool = True,
) -> ReplyClass | None:
    """Return the reply's class, or ``None`` for a report that is no hard bounce.

    ``templates`` are the sentences of the app's own letters, cut from the text
    before matching. ``excluded`` are lowercased addresses the app already uses
    (the letter's own, the work mailbox, the persons'); naming one redirects nothing.
    With ``redirects`` off, the class is the one the reply has without its redirect,
    for an address the app may not write to.
    """
    if reply.dsn is not None:
        return _bounce(reply.dsn)
    sentences = _sentences(reply.text, templates, excluded)
    redirect = redirects and bool(_redirected(sentences))
    if header_token(reply.auto_submitted or "") == "auto-replied":
        # An auto-reply confirms no deletion, but one that names an address or a form asks
        # for an action, and a privacy desk's ticket system sends its search result so too.
        if redirect:
            return ReplyClass.REDIRECT
        return next(
            (f.reply_class for f in (_DEMAND, _NO_DATA) if _holds(f, sentences)),
            ReplyClass.RECEIPT,
        )
    found = next(
        (family.reply_class for family in _FAMILIES if _holds(family, sentences)),
        ReplyClass.ANSWERED,
    )
    # An address to write to is the quickest way on, so it beats a form demand, a
    # receipt and a plain answer; a success, a refusal or an extension still wins.
    return ReplyClass.REDIRECT if redirect and found in _REDIRECTABLE else found


def redirect_address(
    reply: Reply, *, templates: tuple[str, ...], excluded: frozenset[str] = frozenset()
) -> str | None:
    """The one lowercased address the reply asks the request to go to, else ``None``.

    Only addresses in a sentence that asks to write there count; two different ones
    leave the choice open, so the app writes to neither.
    """
    addresses = _redirected(_sentences(reply.text, templates, excluded))
    if len(addresses) != 1:
        return None
    (address,) = addresses
    return address


def _bounce(dsn: Dsn) -> ReplyClass | None:
    status = _STATUS.match(dsn.status)
    if header_token(dsn.action) != "failed" or status is None:
        return None
    return ReplyClass.BOUNCE_GONE if int(status["subject"]) == 1 else ReplyClass.BOUNCE_OTHER


_STATUS = re.compile(r"\s*5\.(?P<subject>\d{1,3})\.\d{1,3}\b")


def header_token(value: str) -> str:
    """The first token of a header value, before any ``;`` parameter, lowercased."""
    return value.partition(";")[0].strip().lower()


# Text preparation ------------------------------------------------------------


@dataclasses.dataclass(frozen=True, slots=True)
class _Sentences:
    """The reply's sentences, each address in them replaced by a token of word letters."""

    parts: tuple[str, ...]
    addresses: tuple[str, ...]
    """Token number -> address; an excluded address has no number."""


def _sentences(text: str, templates: tuple[str, ...], excluded: frozenset[str]) -> _Sentences:
    """Strip HTML, cut quotes, mask addresses, fold, cut the app's own sentences, split.

    Folding drops ``@`` and a sentence ends at a dot, so addresses are masked first.
    """
    lowered = unicodedata.normalize("NFC", _strip_html(text)).lower()
    addresses: list[str] = []

    def mask(match: re.Match[str]) -> str:
        address = match[0]
        if address in excluded:
            return f" {_OWN_TOKEN} "
        if address not in addresses:
            addresses.append(address)
        return f" {_TOKEN.format(addresses.index(address))} "

    folded = _fold(_ADDRESS.sub(mask, _cut_quotes(lowered)))
    for template in templates:
        sentence = _fold(unicodedata.normalize("NFC", template).lower())
        if sentence:
            folded = folded.replace(sentence, " ")
    parts = tuple(part.strip() for part in _SENTENCE_END.split(folded))
    return _Sentences(parts=parts, addresses=tuple(addresses))


_ADDRESS = re.compile(
    r"[a-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*@[a-z0-9-]+(?:\.[a-z0-9-]+)+"
)
_TOKEN = "zzaddr{}zz"
_TOKEN_NUMBER = re.compile(r"zzaddr(\d+)zz")
_OWN_TOKEN = "zzownaddrzz"


_SENTENCE_END = re.compile(r"[.!?;]")
_PUNCTUATION = re.compile(r"[^\w\s'’.!?;-]")
_WHITESPACE = re.compile(r"\s+")


def _fold(text: str) -> str:
    """Drop punctuation that ends no sentence and collapse whitespace to single spaces."""
    return _WHITESPACE.sub(" ", _PUNCTUATION.sub(" ", text)).strip()


_QUOTED_LINE = re.compile(r"(?m)^[ \t]*>.*$")
_QUOTE_STARTS = (
    # "On Mon, 14 Dec 2026 at 10:00, Anna <anna@example.org> wrote:", maybe wrapped once.
    re.compile(r"(?m)^[ \t]*on\s[^\n]*(?:\n[^\n]*)?\swrote:[ \t]*$"),
    # "Am 14.12.2026 um 10:00 schrieb Anna <anna@example.org>:", maybe wrapped once.
    re.compile(r"(?m)^[ \t]*am\s[^\n]*(?:\n[^\n]*)?\sschrieb\s"),
    re.compile(r"(?m)^[ \t]*-{2,}\s*(?:original message|ursprüngliche nachricht)\s*-{2,}"),
    # A "From:" or "Von:" line followed within four lines by another header line.
    re.compile(
        r"(?m)^[ \t]*(?:from|von):[^\n]*\n(?:[^\n]*\n){0,3}?"
        r"[ \t]*(?:sent|gesendet|date|datum|to|an|subject|betreff):"
    ),
)


def _cut_quotes(text: str) -> str:
    """Drop ``>`` lines, and everything from the first reply header or separator on."""
    starts = [match.start() for pattern in _QUOTE_STARTS if (match := pattern.search(text))]
    return _QUOTED_LINE.sub("", text[: min(starts, default=len(text))])


_SKIPPED_TAGS = frozenset({"blockquote", "head", "script", "style"})
_BLOCK_TAGS = frozenset(
    {"br", "div", "p", "table", "tr", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6"}
)
_CELL_TAGS = frozenset({"td", "th"})


class _TextExtractor(HTMLParser):
    """Collects the visible text; blocks become lines, cells become words."""

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skipping = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIPPED_TAGS:
            self._skipping += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")
        elif tag in _CELL_TAGS:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIPPED_TAGS:
            self._skipping = max(0, self._skipping - 1)
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self.parts.append(data)


def _strip_html(text: str) -> str:
    """The text without markup. Plain text passes through with its lines intact."""
    extractor = _TextExtractor()
    extractor.feed(text)
    extractor.close()
    return "".join(extractor.parts)


# Phrase families -------------------------------------------------------------

_NEGATORS = frozenset(
    {
        *("not", "no", "never", "none", "nothing", "neither", "nor", "cannot"),
        *("nicht", "kein", "keine", "keinen", "keinem", "keiner", "keines", "keineswegs"),
        *("nie", "niemals", "nichts", "weder"),
    }
)
"""Words that negate a statement; any word ending in ``n't`` negates too."""
_CONDITIONALS = frozenset(
    {
        *("if", "once", "when", "whenever", "unless", "provided", "upon", "until"),
        *("will", "would", "shall", "should", "could", "may", "might"),
        *("wenn", "falls", "sofern", "sobald", "nachdem", "bevor"),
        *("wird", "werden", "würde", "würden", "soll", "sollen", "sollte", "sollten"),
        *("könnte", "könnten"),
    }
)
"""Words that make a statement conditional or future."""
_POSSIBILITIES = frozenset(
    {
        *("may", "might", "can", "could", "if"),
        *("kann", "können", "könnte", "könnten", "falls", "wenn", "sofern"),
    }
)
"""Words that make an extension a mere possibility, as in a receipt's legal boilerplate."""
_VETO_WINDOW = 5
_WORD = re.compile(r"[\w'’]+")
_GIVEN = re.compile(
    r"\b(you|(?:information|details|data|identifiers?|address(?:es)?)(?:\s+(?:was|were))?)"
    r"\s+(?:have\s+)?provided\b"
)
"""What the person provided; only a "provided" that is none of this is a condition."""


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _Veto:
    """Words that veto a phrase; any word ending in ``n't`` vetoes too."""

    before: frozenset[str]
    """Vetoes within the five words before the phrase."""
    inside: frozenset[str] | None
    """Vetoes inside the phrase; ``None`` for phrases that carry their own negator ("keine
    Daten"). "to" counts only here, so "further to your request" vetoes nothing."""


def _vetoed(veto: _Veto, sentence: str, match: re.Match[str]) -> bool:
    before = _WORD.findall(_GIVEN.sub(r"\1", sentence[: match.start()]))[-_VETO_WINDOW:]
    if any(_negates(word) or word in veto.before for word in before):
        return True
    if veto.inside is None:
        return False
    return any(_negates(word) or word in veto.inside for word in _WORD.findall(match[0]))


def _negates(word: str) -> bool:
    return word.endswith(("n't", "n’t"))


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class _Family:
    reply_class: ReplyClass
    patterns: tuple[re.Pattern[str], ...]
    veto: _Veto | None = None
    any_match: bool = False
    """One match without a veto is enough; else one vetoed match vetoes the family."""


def _holds(family: _Family, sentences: _Sentences) -> bool:
    """A family holds when a phrase matches and no match of it, or not each, is vetoed."""
    matches = [
        (sentence, match)
        for sentence in sentences.parts
        for pattern in family.patterns
        for match in pattern.finditer(sentence)
    ]
    veto = family.veto
    if veto is None:
        return bool(matches)
    vetoed = [_vetoed(veto, sentence, match) for sentence, match in matches]
    return bool(matches) and not (all(vetoed) if family.any_match else any(vetoed))


def _phrases(*patterns: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(pattern) for pattern in patterns)


_GAP = r"(?:[\w'’-]+\s+)"
"""One word and the space after it, for "up to n words between" in a phrase."""
_ABOUT_YOU = (
    r"(?:about|on|of|for|regarding|concerning|matching|relating to|related to"
    r"|associated with|linked to)\s+(?:you|your)\b"
)
"""The person as the object, so "no information about the source" is no "no data"."""

_RECORD = (
    r"(?:data(?!\s+protection)|information|records?|profiles?|accounts?|details|match(?:es)?)\b"
)
_NOT_FOUND = (
    r"(?:\b(?:could|can|ca|do|does|did|were|was|are|is)(?:\s+not|n['’]t)|\bnot|\bunable|\bcannot)"
    r"\s+(?:been\s+)?(?:able\s+)?(?:to\s+)?(?:currently\s+)?"
    r"(?:find|locate|identify|hold|have|maintain)\s+(?!(?:whether|which|if)\b)"
)
"""A search or holding that is denied, its auxiliary included so "could" vetoes nothing."""
_HOLDING = r"(?:(?<=\bhold )|(?<=\bholds )|(?<=\bhave )|(?<=\bhas )|(?<=\bfound )|(?<=\blocated ))"
"""The verb before "no records", outside the match so the veto counts from "no"."""
_TIED = (
    r"\b(?:match\w*|connected|linked|associate\w*|tied|relat(?:ed|ing)|belong\w*|responsive"
    r"|provided|supplied|submitted|about you|with you)\b"
)
"""What ties the missing record to the request, so "no information" alone says nothing."""
_NO_CONDITION = (
    r"(?![^.!?;]*\b(?:unless|without|until|(?:about|on|of|to|regarding)\s+(?:the\s+)?"
    r"(?:source|origin))\b)"
)
"""Not followed by a condition or by the source of the data in the same sentence."""
_PEOPLE = r"\b(?:individuals|consumers|anyone|people|persons|residents|subjects)\b"

_FAMILIES = (
    _Family(
        reply_class=ReplyClass.REFUSED,
        patterns=_phrases(
            r"\bunable to (?:comply|fulfil|fulfill|honour|honor|grant)\b",
            r"\b(?:decline|reject|refuse|deny) your request\b",
            r"\byour request (?:has been|was|is) (?:declined|rejected|refused|denied)\b",
            r"\bnicht\s+(?:nachkommen|entsprechen|stattgeben)\b",
            rf"\b(?:antrag|anfrage|ersuchen)\w*\s+{_GAP}{{0,3}}?abgelehnt\b",
            rf"\blehnen wir\s+{_GAP}{{0,3}}?ab\b",
        ),
        # "No part of your request was denied"; one real refusal beside it still refuses.
        veto=_Veto(
            before=_NEGATORS | {"if", "may", "might", "wenn", "falls", "sofern"}, inside=None
        ),
        any_match=True,
    ),
    # Each demand phrase asks for an action, because a demand sends a rebuttal mail.
    _Family(
        reply_class=ReplyClass.DEMAND,
        patterns=_phrases(
            rf"\b(?:use|submit|fill in|fill out|complete)\s+{_GAP}{{0,3}}?"
            r"(?:(?:web|online|request|privacy|deletion) ?form|portal)\b",
            r"\b(?:use|fill in|fill out|complete)\s+(?:the|our|this)\s+form\b",
            r"\brequests?\s+must\s+be\s+(?:made|submitted|filed|placed)\s+"
            r"(?:through|via|using|on|at|in)\b",
            r"\bsubmit\s+(?:your|the|a|any)\s+(?:[\w-]+\s+)?requests?\s+"
            r"(?:via|through|using|with|on|at|in)\s+(?:this|our|the|that)\s+(?:[\w-]+\s+)?"
            r"(?:form|portal)\b",
            r"(?:\bnot|n['’]t|\bcannot)\s+(?:accept|process|handle|respond to)\s+"
            rf"{_GAP}{{0,2}}?requests?\s+{_GAP}{{0,2}}?(?:via|by|through|over)\s+e-?mail\b",
            rf"\bcopy of (?:your|a|an)\s+{_GAP}{{0,2}}?(?:id|identification|identity|passport)\b",
            r"\b(?:verify|confirm) your identity\b",
            rf"\bclick\s+{_GAP}{{0,8}}?(?:confirm|verify)\b",
            rf"\b(?:nutzen|verwenden|benutzen|füllen|stellen)\s+{_GAP}{{0,5}}?[\w-]*formular",
            rf"\b(?:anfragen|anträge|antrag|ersuchen|anliegen)\s+per\s+e-?mail\s+{_GAP}{{0,4}}?"
            r"nicht\b",
            r"\b\w*ausweis(?:kopie|es|e)?\b",
            rf"\bidentität\s+{_GAP}{{0,2}}?(?:bestätigen|verifizieren|nachweisen)\b",
            rf"\bklicken\s+{_GAP}{{0,8}}?(?:bestätigen|verifizieren)\b",
        ),
    ),
    # Each extension phrase announces one, because an extension moves the deadline.
    _Family(
        reply_class=ReplyClass.EXTENSION,
        patterns=_phrases(
            rf"\b(?:need|require|take)\s+{_GAP}{{0,2}}?(?:further|additional|another)\s+"
            r"(?:\w+\s+)?(?:days|weeks|months?)\b",
            rf"\bextend\w*\s+{_GAP}{{0,2}}?(?:deadline|period|time limit|response time)\b",
            rf"\b(?:deadline|period|time limit)\s+{_GAP}{{0,3}}?"
            r"(?:is|has been|will be)\s+extended\b",
            rf"\bverlänger\w*\s+{_GAP}{{0,3}}?\w*frist\b",
            rf"\b(?:nehmen|machen)\s+{_GAP}{{0,3}}?fristverlängerung\b",
            rf"\b(?:benötigen|brauchen)\s+{_GAP}{{0,2}}?weitere\w*\s+(?:\w+\s+)?"
            r"(?:tage|wochen|monate)\b",
            rf"\bfrist\w*\s+{_GAP}{{0,5}}?verlängert\b",
        ),
        veto=_Veto(before=_NEGATORS | _POSSIBILITIES, inside=_NEGATORS | _POSSIBILITIES),
    ),
    _Family(
        reply_class=ReplyClass.NO_DATA,
        patterns=_phrases(
            r"(?:\bnot|n['’]t)\s+(?:hold|have|store|keep|possess)\s+(?:any\s+)?(?:of\s+)?"
            r"your\s+(?:personal\s+)?(?:data|information)\b(?!\s+(?:outside|beyond|longer|after)\b)",
            r"(?:\bnot|n['’]t)\s+(?:hold|have|store|keep|possess)\s+(?:any\s+)?"
            rf"(?:personal\s+)?(?:data|information|records?)\s+{_ABOUT_YOU}",
            rf"\bno\s+(?:personal\s+)?(?:data|information|records?)\s+{_ABOUT_YOU}",
            # The auxiliary belongs to the phrase, so "could" is no conditional before it.
            r"\b(?:could|ca|did|do|were|was)(?:\s+not|n['’]t)\s+(?:find|locate|identify)\s+"
            rf"(?:any\s+)?(?:personal\s+)?(?:data|information|records?|accounts?)\s+{_ABOUT_YOU}",
            # Holding nothing about anyone is no data about the person too; a time limit
            # after it ("longer than 90 days") is a retention rule, not an answer.
            r"(?:\bnot|n['’]t)\s+(?:retain|hold|store|keep)(?:\s+or\s+(?:retain|hold|store|keep))?"
            r"\s+any\s+(?:consumer\s+(?:data|information)|(?:data|information)\s+on\s+"
            r"(?:individuals|consumers))\b(?![^.!?]*\b(?:longer|beyond|after|unless|except)\b)",
            r"\bkeine\s+(?:personenbezogenen\s+)?(?:daten|informationen)\s+"
            r"(?:zu ihrer person|über sie|zu ihnen|von ihnen)\b",
            rf"\b(?:zu ihrer person|über sie)\s+{_GAP}{{0,3}}?keine\s+(?:personenbezogenen\s+)?"
            r"(?:daten|informationen)\b",
            # The broker searched and found nothing that belongs to the request.
            rf"{_NOT_FOUND}(?=[^.!?;]*{_TIED}){_NO_CONDITION}{_GAP}{{0,5}}?{_RECORD}",
            rf"{_NOT_FOUND}(?:your|that|this|the)\s+{_GAP}{{0,2}}?{_RECORD}\s+(?:in|on)\s+(?:any\s+of\s+)?our\b"
            rf"{_NO_CONDITION}",
            rf"{_HOLDING}no\s+(?=[^.!?;]*{_TIED}){_NO_CONDITION}"
            rf"{_GAP}{{0,2}}?{_RECORD}",
            rf"\bno\s+{_GAP}{{0,4}}?{_RECORD}\s+(?:(?:is|are|was|were)\s+)?"
            rf"(?:found|located|matching|associated|linked)\b{_NO_CONDITION}",
            r"\bsearch\b[^.!?;]*\bno\s+results\b",
            r"\b(?:détenons|disposons|possédons)\s+(?:d['’]\s*)?aucune\s+(?:donnée|information)",
            rf"\bnone\s+of\s+the\s+{_GAP}{{0,2}}?{_RECORD}\s+provided\b",
            r"\bnot\s+process\s+(?:any\s+)?personal\s+data\s+(?:concerning|about|of)\s+"
            r"(?:you|the\s+data\s+subject|this\s+(?:person|individual))\b",
            rf"\bno\s+(?:personal\s+)?data\s+{_GAP}{{0,3}}?to\s+(?:erase|delete|apply)\b",
            # Nothing about people abroad; "stored outside the EU" is a hosting statement.
            r"\bnot\s+(?:maintain|collect|process|hold|store|retain|keep)\s+"
            rf"{_GAP}{{0,6}}?(?:data|information|records)\b[^.!?;]*{_PEOPLE}[^.!?;]*"
            r"\b(?:outside\s+(?:of\s+)?the\s+u(?:nited\s+states|s)?|in\s+the\s+eu)\b",
        ),
        # "If we find no data …" beside a plain "we found none" takes nothing back.
        veto=_Veto(before=_NEGATORS | _CONDITIONALS, inside=None),
        any_match=True,
    ),
    # Deleted needs a past or perfect form; "to have ... deleted" and "gelöscht werden"
    # are requests or plans, never a confirmation.
    _Family(
        reply_class=ReplyClass.DELETED,
        patterns=_phrases(
            rf"(?<!\bto )\b(?:have|has|had|was|were|been)\s+{_GAP}{{0,4}}?(?:deleted|erased)\b",
            rf"\bwe\s+{_GAP}{{0,2}}?(?:deleted|erased)\b",
            rf"\b(?:wurden|wurde|sind|ist|haben|hat)\s+{_GAP}{{0,4}}?gelöscht\b"
            r"(?!\s+(?:werden|wird|würden|würde))",
            r"\bgelöscht\s+(?:wurden|wurde|worden|sind|ist|haben|hat)\b",
        ),
        veto=_Veto(before=_NEGATORS | _CONDITIONALS, inside=_NEGATORS | _CONDITIONALS | {"to"}),
    ),
    # A completed deletion request; these phrases carry their own "to".
    _Family(
        reply_class=ReplyClass.DELETED,
        patterns=_phrases(
            r"\b(?:deletion|erasure)\s+(?:request\s+)?(?:has\s+been|was|is)\s+"
            rf"{_GAP}{{0,2}}?(?:processed|completed|fulfilled)\b",
            r"\bprocessed\s+your\s+request\s+to\s+(?:delete|erase|remove)\b",
            rf"\b(?:have|has|been|we)\s+{_GAP}{{0,8}}?removed\s+{_GAP}{{0,3}}?"
            r"(?:personal\s+(?:data|information)|your\s+(?:data|information|records?|details))\b",
        ),
        veto=_Veto(before=_NEGATORS | _CONDITIONALS, inside=_NEGATORS | _CONDITIONALS),
    ),
    _Family(
        reply_class=ReplyClass.RECEIPT,
        patterns=_phrases(
            r"\b(?:received|receipt of)\s+(?:\w+\s+)?"
            r"(?:request|email|e-mail|message|letter|inquiry|enquiry)\b",
            r"\b(?:request|email|e-mail|message|letter|inquiry|enquiry|ticket)\b[^.!?]{0,24}?"
            r"\b(?:has|have) been (?:received|logged|registered)\b",
            r"\b(?:is|are) being (?:reviewed|processed|handled)\b",
            rf"\bwill\s+{_GAP}{{0,3}}?"
            r"(?:process|review|respond|reply|handle|delete|erase|suppress|processed|reviewed"
            r"|deleted|erased|suppressed)\b",
            rf"\b(?:anfrage|antrag|nachricht|e-mail|schreiben)\w*\s+{_GAP}{{0,3}}?"
            r"(?:erhalten|eingegangen)\b",
            r"\beingang ihre[rs]\b",
            rf"\b(?:werden|wird)\s+{_GAP}{{0,4}}?"
            r"(?:bearbeitet|bearbeiten|geprüft|prüfen|gelöscht|löschen|beantwortet|melden)\b",
        ),
    ),
)
"""The families in priority order; refusal comes first, receipt last."""
_DEMAND = next(family for family in _FAMILIES if family.reply_class is ReplyClass.DEMAND)
_NO_DATA = next(family for family in _FAMILIES if family.reply_class is ReplyClass.NO_DATA)
"""The two families an auto-reply is read for."""

_A = _TOKEN_NUMBER.pattern
_REDIRECTS = _phrases(
    # "please send your request to <address>", "requests must be submitted to <address>",
    # "direct all requests to our privacy team at <address>", "please contact <address>".
    r"\b(?:send|sent|direct|directed|forward|forwarded|submit|submitted|resubmit|resend"
    r"|re-send|address|addressed|e-?mail|e-?mailed|write|route|routed|contact|reach)\b"
    rf"(?:\s+[\w'’-]+){{0,10}}?\s+(?:to\s+|at\s+)?(?:[\w'’-]+\s+){{0,4}}?{_A}",
    # "bitte senden Sie Ihre Anfrage an <address>", "wenden Sie sich an <address>".
    r"\b(?:send\w*|schick\w*|richte\w*|wende\w*|übermittel\w*|leite\w*|schreib\w*)"
    rf"(?:\s+[\w'’-]+){{0,8}}?\s+an\s+(?:[\w-]+\s+){{0,3}}?{_A}",
    # "Ihren Antrag bitte an <address> senden".
    rf"\ban\s+{_A}\s+(?:[\w-]+\s+){{0,4}}?"
    r"(?:senden|schicken|richten|übermitteln|weiterleiten|wenden)\b",
)
_REDIRECT_VETO = _Veto(
    before=frozenset(
        {
            *("if", "question", "questions", "concerns", "feedback", "should", "urgent"),
            *("unsubscribe", "mistake", "error"),
            *("wenn", "falls", "frage", "fragen", "rückfragen", "anmerkungen", "dringend"),
            *("dringende", "dringenden", "irrtümlich", "abmelden"),
        }
    ),
    inside=None,
)
"""A contact line for questions, an absence or a footer names an address too, but asks for
no request there."""
_REQUEST_WORD = re.compile(
    r"\b(?:requests?|inquir\w*|enquir\w*|privacy|dsar\w*|data subject|deletion|erasure"
    r"|opt-out|rights|\w*anfrage\w*|\w*antr[aä]g\w*|anliegen|datenschutz\w*|auskunft\w*"
    r"|löschung\w*|betroffen\w*)"
)
"""The ask must name the request in its own sentence, so "e-mail us at" in a signature or
"contact my colleague" in an absence notice is no redirect."""
_UNREAD = re.compile(
    r"\b(?:mailbox|inbox|address|e-?mail account|postfach|adresse)\b[^.!?]{0,40}?"
    r"\b(?:not|no longer|nicht|nicht mehr)\s+(?:be\s+)?(?:monitored|checked|in use|read"
    r"|answered|überwacht|gelesen|genutzt|beantwortet|bearbeitet)\b|\bunmonitored\b"
)
"""A mailbox no one reads: then an ask to write elsewhere needs no request word."""
_ASKS_ABOUT = frozenset(
    {"information", "info", "api", "question", "questions", "issues", "fragen", "rückfragen"}
)
"""Anywhere before the ask, these make it an address for questions about something
("requests for information on our API can be sent to …"), not one for the request."""
_REDIRECTABLE = frozenset({ReplyClass.DEMAND, ReplyClass.RECEIPT, ReplyClass.ANSWERED})


def _redirected(sentences: _Sentences) -> frozenset[str]:
    """The addresses in sentences that ask to write there, no veto before the ask.

    The sentence names the request too, unless the reply says its mailbox is not read.
    """
    unread = any(_UNREAD.search(sentence) for sentence in sentences.parts)
    found: set[str] = set()
    for sentence in sentences.parts:
        if not unread and _REQUEST_WORD.search(sentence) is None:
            continue
        asks = (
            match
            for pattern in _REDIRECTS
            for match in pattern.finditer(sentence)
            if not _vetoed(_REDIRECT_VETO, sentence, match)
            and _ASKS_ABOUT.isdisjoint(_WORD.findall(sentence[: match.start()]))
        )
        if next(asks, None) is not None:
            found |= {sentences.addresses[int(n)] for n in _TOKEN_NUMBER.findall(sentence)}
    return frozenset(found)

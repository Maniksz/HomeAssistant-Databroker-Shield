"""The one SMTP connection: log in over TLS and hand over one mail, or only log in.

A thin adapter over ``smtplib``, and the only module that imports it. The
settings decide the TLS mode: implicit TLS, or STARTTLS, which the server must
offer. It runs the SMTP steps one at a time (EHLO, login, MAIL, RCPT, DATA,
QUIT), so it knows whether the content was already handed over. Every call ends
in one outcome of a closed set that keeps reply codes as numbers only: the
server's text can hold addresses and is dropped. No outcome or error keeps an
exception or a traceback, because their frames hold the connection, and
``SMTP.login`` stores the password on it.
"""

import contextlib
import dataclasses
import re
import smtplib
import ssl
from collections.abc import Callable
from email.message import EmailMessage
from enum import Enum, auto

from databroker_shield.settings import SmtpSecurity, SmtpSettings

TIMEOUT_SECONDS = 30
EHLO_NAME = "localhost"
"""Sent in EHLO instead of the container's host name, which no broker needs to see."""
_MECHANISMS = ("PLAIN", "LOGIN")
"""The AUTH mechanisms tried, in this order. The session is always TLS, so no
challenge mechanism is needed, and a server may offer CRAM-MD5 and still refuse it."""

type TlsContext = Callable[[], ssl.SSLContext]

_ENHANCED_CODE = re.compile(r"[245]\.\d{1,3}\.\d{1,3}")


@dataclasses.dataclass(frozen=True, slots=True)
class Sent:
    """The server took the mail: it answered 250 after the content."""


@dataclasses.dataclass(frozen=True, slots=True)
class LoggedIn:
    """The login check got through TLS and the login; nothing was sent."""


@dataclasses.dataclass(frozen=True, slots=True)
class Unknown:
    """The connection was lost, or the answer garbled, after DATA: the mail may have gone out."""


@dataclasses.dataclass(frozen=True, slots=True)
class Refused:
    """Any other 5xx answer to RCPT, to DATA or to the content: the mail itself is refused."""

    code: int


@dataclasses.dataclass(frozen=True, slots=True)
class Transient:
    """Any other 4xx, or any other 5xx before RCPT, which is about the session, not the mail."""

    code: int


@dataclasses.dataclass(frozen=True, slots=True)
class Quota:
    """The daily sending quota is used up (5.4.5)."""


@dataclasses.dataclass(frozen=True, slots=True)
class RateLimited:
    """The server asks to slow down (421 with 4.7.x, or 454)."""


@dataclasses.dataclass(frozen=True, slots=True)
class Spam:
    """The server suspects spam (5.7.1); all sending pauses."""

    code: int | None = None
    """The 5xx code when the answer came at RCPT or after the content: this mail is refused too."""


@dataclasses.dataclass(frozen=True, slots=True)
class LoginRefused:
    """The server refused the login (535 or 534), or offered no login at all."""


@dataclasses.dataclass(frozen=True, slots=True)
class ConnectFailed:
    """The server could not be reached, or the connection was lost or garbled before DATA."""


@dataclasses.dataclass(frozen=True, slots=True)
class TlsFailed:
    """TLS failed: certificate or host name check, or no STARTTLS on offer."""


type Failure = (
    Refused | Transient | Quota | RateLimited | Spam | LoginRefused | ConnectFailed | TlsFailed
)
type SendOutcome = Sent | Unknown | Failure
type LoginOutcome = LoggedIn | Failure


class UnexpectedError(Exception):
    """Any other error; it carries the class name only, because its text could hold a secret."""

    def __init__(self, name: str) -> None:
        super().__init__(f"unexpected {name}")
        self.name = name


class _Step(Enum):
    HELLO = auto()
    TLS = auto()
    LOGIN = auto()
    SENDER = auto()
    RECIPIENT = auto()
    CONTENT = auto()
    """DATA was sent: from here on the content may have been handed over."""


@dataclasses.dataclass(slots=True)
class _Progress:
    step: _Step = _Step.HELLO


def send(
    settings: SmtpSettings,
    message: EmailMessage,
    *,
    recipient: str,
    tls: TlsContext = ssl.create_default_context,
) -> SendOutcome:
    """Hand ``message`` over for ``recipient``, from the mailbox address."""
    # 7-bit, so UTF-8 text travels as base64 and no server needs 8BITMIME.
    content = message.as_bytes(policy=message.policy.clone(linesep="\r\n", cte_type="7bit"))

    def hand_over(conn: smtplib.SMTP, progress: _Progress) -> Sent:
        progress.step = _Step.SENDER
        _expect(conn.mail(settings.address), 250)
        progress.step = _Step.RECIPIENT
        _expect(conn.rcpt(recipient), 250, 251)
        progress.step = _Step.CONTENT
        _expect(conn.data(content), 250)
        return Sent()

    return _session(settings, tls, hand_over)


def log_in(settings: SmtpSettings, *, tls: TlsContext = ssl.create_default_context) -> LoginOutcome:
    """Connect and log in, then quit without sending anything."""
    return _session(settings, tls, lambda conn, progress: LoggedIn())


def _session[T](
    settings: SmtpSettings,
    tls: TlsContext,
    finish: Callable[[smtplib.SMTP, _Progress], T],
) -> T | Unknown | Failure:
    progress = _Progress()
    unexpected: str | None = None
    conn: smtplib.SMTP | None = None
    try:
        context = tls()
        conn = _client(settings.security, context)
        _open(conn, settings, context, progress)
        progress.step = _Step.LOGIN
        _authenticate(conn, settings)
        outcome = finish(conn, progress)
        with contextlib.suppress(OSError):
            conn.quit()
    except Exception as error:
        # Turned into a value here and raised below, so no error chains to this one.
        outcome = _failure(error, progress.step)
        if outcome is None:
            unexpected = type(error).__name__
    finally:
        # smtplib keeps the password on the connection: no reference may outlive the call.
        if conn is not None:
            with contextlib.suppress(OSError):
                conn.close()
        del conn
    if unexpected is not None:
        raise UnexpectedError(unexpected)
    return outcome


def _client(security: SmtpSecurity, context: ssl.SSLContext) -> smtplib.SMTP:
    """An unconnected client; the name keeps smtplib from looking up the machine's own."""
    if security is SmtpSecurity.IMPLICIT_TLS:
        return smtplib.SMTP_SSL(local_hostname=EHLO_NAME, timeout=TIMEOUT_SECONDS, context=context)
    return smtplib.SMTP(local_hostname=EHLO_NAME, timeout=TIMEOUT_SECONDS)


def _open(
    conn: smtplib.SMTP, settings: SmtpSettings, context: ssl.SSLContext, progress: _Progress
) -> None:
    _expect(conn.connect(settings.host, settings.port), 220)
    _expect(conn.ehlo(), 250)
    if settings.security is SmtpSecurity.STARTTLS:
        progress.step = _Step.TLS
        conn.starttls(context=context)
        progress.step = _Step.HELLO
        _expect(conn.ehlo(), 250)


def _authenticate(conn: smtplib.SMTP, settings: SmtpSettings) -> None:
    """Log in with one AUTH attempt: PLAIN when offered, else LOGIN.

    ``SMTP.login`` tries every mechanism the server offers, so one wrong app
    password would cost two refused logins at Gmail, which offers LOGIN and PLAIN.
    """
    if not conn.has_extn("auth"):
        raise smtplib.SMTPNotSupportedError("no AUTH on offer")
    offered = conn.esmtp_features["auth"].upper().split()
    mechanism = next((name for name in _MECHANISMS if name in offered), None)
    if mechanism is None:
        raise smtplib.SMTPException("no AUTH mechanism in common")
    conn.user, conn.password = settings.user, settings.password.reveal()
    method = getattr(conn, "auth_" + mechanism.lower())
    conn.auth(mechanism, method, initial_response_ok=True)


def _expect(reply: tuple[int, bytes], *success: int) -> None:
    code, text = reply
    if code not in success:
        raise smtplib.SMTPResponseException(code, text)


def _failure(error: Exception, step: _Step) -> Unknown | Failure | None:
    """The outcome of ``error`` at ``step``; None for an error no server causes."""
    match error:
        case smtplib.SMTPResponseException(smtp_code=code, smtp_error=text) if 400 <= code <= 599:
            return _answer(code, text, step)
        case _ if step is _Step.CONTENT:
            return Unknown()
        case OSError() if step is _Step.TLS:
            # Also no STARTTLS on offer, a refused STARTTLS or a garbled answer to it.
            return TlsFailed()
        case ssl.SSLError():
            return TlsFailed()
        case smtplib.SMTPServerDisconnected() | smtplib.SMTPResponseException():
            # A reply that is neither a success nor a 4xx or 5xx is as good as no reply.
            return ConnectFailed()
        case smtplib.SMTPException():
            # At the login: no login the server and smtplib share.
            return LoginRefused() if step is _Step.LOGIN else None
        case OSError():
            return ConnectFailed()
    return None


def _answer(code: int, text: bytes | str, step: _Step) -> Failure:
    """Classify a 4xx or 5xx reply; only the code, the enhanced code and the step count."""
    if step is _Step.TLS:
        return TlsFailed()
    if isinstance(text, bytes):
        text = text.decode("ascii", "replace")
    found = _ENHANCED_CODE.match(text)
    enhanced = "" if found is None else found.group()
    if code in (534, 535):
        return LoginRefused()
    if enhanced == "5.4.5":
        return Quota()
    if enhanced == "5.7.1":
        about_the_mail = code >= 500 and step in (_Step.RECIPIENT, _Step.CONTENT)
        return Spam(code=code) if about_the_mail else Spam()
    if code == 454 or (code == 421 and enhanced.startswith("4.7.")):
        return RateLimited()
    if code >= 500 and step in (_Step.RECIPIENT, _Step.CONTENT):
        return Refused(code=code)
    return Transient(code=code)

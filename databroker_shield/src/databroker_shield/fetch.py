"""Fetch the three upstream files, from GitHub pinned to one commit or from a directory.

All network access goes through an injectable opener so tests never touch the network.
"""

import http.client
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

DEFAULT_REPO = "gary23w/f-ck_data_brokers"
DEFAULT_REF = "main"
PACKAGE_PATH = "src/fuck_data_brokers"
DATA_PATH = f"{PACKAGE_PATH}/data"
BROKERS_FILE = "brokers.json"
MORE_FILE = "more_brokers.json"
LAWS_FILE = "laws.py"
TIMEOUT_SECONDS = 30
MAX_BODY_BYTES = 10 * 1024 * 1024

_API_PREFIX = "https://api.github.com/repos/"
_RAW_PREFIX = "https://raw.githubusercontent.com/"
_SHA_MEDIA_TYPE = "application/vnd.github.sha"
_USER_AGENT = "databroker-shield"
_SHA_PATTERN = re.compile(r"[0-9a-f]{40}")
_SEGMENT_PATTERN = re.compile(r"[A-Za-z0-9._-]+")
_RATE_LIMIT_STATUSES = (403, 429)


@dataclass(frozen=True, slots=True, kw_only=True)
class FetchedFiles:
    """The three upstream file bodies and where they came from."""

    brokers_body: bytes
    more_body: bytes
    laws_body: bytes
    source: str
    commit_sha: str | None


class FetchError(Exception):
    """A fetch failed; the message is one human-readable line."""


def fetch_from_github(
    repo: str = DEFAULT_REPO, ref: str = DEFAULT_REF, *, opener=urllib.request.urlopen
) -> FetchedFiles:
    """Resolve ``ref`` to one commit SHA, then fetch all three files at that SHA."""
    _validate_repo(repo)
    _validate_ref(ref)
    sha_body = _get(opener, f"{_API_PREFIX}{repo}/commits/{ref}", accept=_SHA_MEDIA_TYPE)
    commit_sha = _parse_commit_sha(sha_body)
    return FetchedFiles(
        brokers_body=_get(opener, _raw_url(repo, commit_sha, f"{DATA_PATH}/{BROKERS_FILE}")),
        more_body=_get(opener, _raw_url(repo, commit_sha, f"{DATA_PATH}/{MORE_FILE}")),
        laws_body=_get(opener, _raw_url(repo, commit_sha, f"{PACKAGE_PATH}/{LAWS_FILE}")),
        source=f"github:{repo}@{ref}",
        commit_sha=commit_sha,
    )


def read_from_dir(path: str | os.PathLike) -> FetchedFiles:
    """Read all three files from one flat local directory; there is no commit SHA."""
    directory = Path(path).resolve()
    return FetchedFiles(
        brokers_body=_read_file(directory, BROKERS_FILE),
        more_body=_read_file(directory, MORE_FILE),
        laws_body=_read_file(directory, LAWS_FILE),
        source=f"dir:{directory}",
        commit_sha=None,
    )


def _read_file(directory: Path, filename: str) -> bytes:
    try:
        return (directory / filename).read_bytes()
    except FileNotFoundError as error:
        raise FetchError(f"missing {filename} in {directory}") from error
    except OSError as error:
        raise FetchError(f"cannot read {filename} in {directory}: {_one_line(error)}") from error


def is_valid_repo(repo: str) -> bool:
    """Only ``owner/name``, so the repository can never change the URL's scheme or host."""
    segments = repo.split("/")
    return len(segments) == 2 and _are_safe_segments(segments)


def is_valid_ref(ref: str) -> bool:
    """A branch, tag or SHA made of safe path segments."""
    return _are_safe_segments(ref.split("/"))


def _validate_repo(repo: str) -> None:
    if not is_valid_repo(repo):
        raise FetchError(f"invalid repository {repo!r}: expected owner/name")


def _validate_ref(ref: str) -> None:
    if not is_valid_ref(ref):
        raise FetchError(f"invalid ref {ref!r}: use letters, digits, '.', '_', '-' and '/'")


def _are_safe_segments(segments: list[str]) -> bool:
    return all(_SEGMENT_PATTERN.fullmatch(segment) and segment.strip(".") for segment in segments)


def _parse_commit_sha(body: bytes) -> str:
    """Return the 40-hex commit SHA in ``body`` or raise FetchError."""
    text = body.decode("ascii", errors="replace").strip()
    if _SHA_PATTERN.fullmatch(text) is None:
        raise FetchError(f"GitHub did not return a commit SHA: {_one_line(text)[:80]!r}")
    return text


def _http_error_message(url: str, status: int, retry_after: str | None) -> str:
    """Describe a failed HTTP status in one line, naming Retry-After for rate limits."""
    message = f"request to {url} failed: HTTP {status}"
    if status in _RATE_LIMIT_STATUSES and retry_after:
        message += f" (Retry-After: {_one_line(retry_after)})"
    return message


def _one_line(text: object) -> str:
    return " ".join(str(text).split())


def _raw_url(repo: str, sha: str, path: str) -> str:
    return f"{_RAW_PREFIX}{repo}/{sha}/{path}"


def _get(opener, url: str, *, accept: str | None = None) -> bytes:
    headers = {"User-Agent": _USER_AGENT}
    if accept is not None:
        headers["Accept"] = accept
    request = urllib.request.Request(url, headers=headers)
    try:
        with opener(request, timeout=TIMEOUT_SECONDS) as response:
            body = response.read(MAX_BODY_BYTES + 1)
    except urllib.error.HTTPError as error:
        retry_after = error.headers.get("Retry-After") if error.headers else None
        raise FetchError(_http_error_message(url, error.code, retry_after)) from error
    except urllib.error.URLError as error:
        raise FetchError(f"request to {url} failed: {_one_line(error.reason)}") from error
    except (OSError, http.client.HTTPException) as error:
        raise FetchError(f"request to {url} failed: {_one_line(error)}") from error
    if len(body) > MAX_BODY_BYTES:
        raise FetchError(f"response from {url} exceeds {MAX_BODY_BYTES} bytes")
    return body

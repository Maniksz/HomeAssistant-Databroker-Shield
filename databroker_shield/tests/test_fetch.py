"""Tests for fetching the three upstream files, from GitHub or a local directory."""

import email.message
import http.client
import tempfile
import unittest
import urllib.error
from pathlib import Path

from databroker_shield import fetch

SHA = "e75fc42" + "0" * 33
BROKERS_BODY = b'{"brokers": []}'
MORE_BODY = b'{"more": []}'
LAWS_BODY = b"PLACES = {}\n"


class FakeResponse:
    """Stands in for an HTTP response; records the sizes passed to read()."""

    def __init__(self, body: bytes) -> None:
        self._body = body
        self.read_sizes: list[int] = []

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False

    def read(self, size: int = -1) -> bytes:
        self.read_sizes.append(size)
        return self._body if size < 0 else self._body[:size]


class FakeOpener:
    """Returns canned responses in order and records every request it receives."""

    def __init__(self, *outcomes: bytes | BaseException | FakeResponse) -> None:
        self._outcomes = list(outcomes)
        self.requests: list = []
        self.timeouts: list = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        self.timeouts.append(timeout)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        if isinstance(outcome, FakeResponse):
            return outcome
        return FakeResponse(outcome)

    @property
    def urls(self) -> list[str]:
        return [request.full_url for request in self.requests]


class FetchFromGitHubTest(unittest.TestCase):
    def test_raw_files_are_fetched_at_the_resolved_sha_not_the_ref(self) -> None:
        opener = FakeOpener(SHA.encode() + b"\n", BROKERS_BODY, MORE_BODY, LAWS_BODY)

        fetched = fetch.fetch_from_github("owner/repo", "main", opener=opener)

        self.assertEqual(
            opener.urls,
            [
                "https://api.github.com/repos/owner/repo/commits/main",
                f"https://raw.githubusercontent.com/owner/repo/{SHA}/{fetch.DATA_PATH}/brokers.json",
                f"https://raw.githubusercontent.com/owner/repo/{SHA}/{fetch.DATA_PATH}/more_brokers.json",
                f"https://raw.githubusercontent.com/owner/repo/{SHA}/src/fuck_data_brokers/laws.py",
            ],
        )
        self.assertEqual(fetched.brokers_body, BROKERS_BODY)
        self.assertEqual(fetched.more_body, MORE_BODY)
        self.assertEqual(fetched.laws_body, LAWS_BODY)
        self.assertEqual(fetched.commit_sha, SHA)
        self.assertEqual(fetched.source, "github:owner/repo@main")

    def test_defaults_point_at_the_public_upstream_repository(self) -> None:
        opener = FakeOpener(SHA.encode(), BROKERS_BODY, MORE_BODY, LAWS_BODY)

        fetched = fetch.fetch_from_github(opener=opener)

        self.assertEqual(fetched.source, "github:gary23w/f-ck_data_brokers@main")
        self.assertEqual(
            opener.urls[0], "https://api.github.com/repos/gary23w/f-ck_data_brokers/commits/main"
        )

    def test_requests_send_generic_headers_and_the_timeout(self) -> None:
        opener = FakeOpener(SHA.encode(), BROKERS_BODY, MORE_BODY, LAWS_BODY)

        fetch.fetch_from_github("owner/repo", "main", opener=opener)

        sha_request = opener.requests[0]
        self.assertEqual(sha_request.get_header("Accept"), "application/vnd.github.sha")
        for request in opener.requests:
            self.assertEqual(request.get_header("User-agent"), "databroker-shield")
        self.assertEqual(opener.timeouts, [30, 30, 30, 30])


class ShaResponseTest(unittest.TestCase):
    def test_sha_response_that_is_not_40_hex_characters_fails_before_raw_fetch(self) -> None:
        for body in (b"e75fc42", SHA.upper().encode(), b"<html>rate limited</html>", b"\xff" * 40):
            with self.subTest(body=body):
                opener = FakeOpener(body)

                with self.assertRaises(fetch.FetchError) as caught:
                    fetch.fetch_from_github("owner/repo", "main", opener=opener)

                self.assertIn("commit SHA", str(caught.exception))
                self.assertEqual(len(opener.requests), 1)


def http_error(code: int, headers: dict[str, str] | None = None) -> urllib.error.HTTPError:
    message = email.message.Message()
    for name, value in (headers or {}).items():
        message[name] = value
    return urllib.error.HTTPError("https://example.invalid", code, "error", message, None)


class RequestFailureTest(unittest.TestCase):
    def assert_fetch_fails(self, error: BaseException) -> str:
        opener = FakeOpener(error)
        with self.assertRaises(fetch.FetchError) as caught:
            fetch.fetch_from_github("owner/repo", "main", opener=opener)
        text = str(caught.exception)
        self.assertNotIn("\n", text)
        return text

    def test_http_403_reports_status_and_retry_after(self) -> None:
        text = self.assert_fetch_fails(http_error(403, {"Retry-After": "120"}))

        self.assertIn("403", text)
        self.assertIn("120", text)

    def test_http_429_without_retry_after_reports_status(self) -> None:
        text = self.assert_fetch_fails(http_error(429))

        self.assertIn("429", text)
        self.assertNotIn("Retry-After", text)

    def test_other_http_status_reports_status(self) -> None:
        self.assertIn("404", self.assert_fetch_fails(http_error(404)))

    def test_timeout_fails_with_one_line_reason(self) -> None:
        self.assertIn("timed out", self.assert_fetch_fails(TimeoutError("timed out")))

    def test_connection_error_fails_with_one_line_reason(self) -> None:
        error = urllib.error.URLError(ConnectionRefusedError(61, "Connection\nrefused"))

        self.assertIn("Connection refused", self.assert_fetch_fails(error))

    def test_os_error_fails_with_one_line_reason(self) -> None:
        self.assertIn(
            "Network is unreachable", self.assert_fetch_fails(OSError("Network is unreachable"))
        )

    def test_connection_dropped_mid_body_fails_with_one_line_reason(self) -> None:
        self.assertIn("IncompleteRead", self.assert_fetch_fails(http.client.IncompleteRead(b"par")))

    def test_http_error_on_the_laws_file_fails_the_whole_fetch(self) -> None:
        opener = FakeOpener(SHA.encode(), BROKERS_BODY, MORE_BODY, http_error(404))

        with self.assertRaises(fetch.FetchError) as caught:
            fetch.fetch_from_github("owner/repo", "main", opener=opener)

        self.assertIn("laws.py", str(caught.exception))
        self.assertIn("404", str(caught.exception))


class EndlessResponse(FakeResponse):
    """A body that never ends: every read returns as many bytes as asked for."""

    def __init__(self) -> None:
        super().__init__(b"")

    def read(self, size: int = -1) -> bytes:
        self.read_sizes.append(size)
        return b"x" * size


class BodyCapTest(unittest.TestCase):
    def test_body_larger_than_cap_fails_after_one_bounded_read(self) -> None:
        endless = EndlessResponse()
        opener = FakeOpener(SHA.encode(), endless)

        with self.assertRaises(fetch.FetchError) as caught:
            fetch.fetch_from_github("owner/repo", "main", opener=opener)

        self.assertEqual(endless.read_sizes, [fetch.MAX_BODY_BYTES + 1])
        self.assertIn("brokers.json", str(caught.exception))
        self.assertIn(str(fetch.MAX_BODY_BYTES), str(caught.exception))
        self.assertEqual(len(opener.requests), 2)

    def test_body_of_exactly_the_cap_is_accepted(self) -> None:
        body_at_cap = b"x" * fetch.MAX_BODY_BYTES
        opener = FakeOpener(SHA.encode(), body_at_cap, MORE_BODY, LAWS_BODY)

        fetched = fetch.fetch_from_github("owner/repo", "main", opener=opener)

        self.assertEqual(fetched.brokers_body, body_at_cap)


class InputValidationTest(unittest.TestCase):
    def test_invalid_repository_is_refused_before_any_request(self) -> None:
        for repo in (
            "http://example.com/owner/repo",
            "https://github.com/owner/repo",
            "owner",
            "owner/repo/extra",
            "owner/re po",
            "../repo",
            "",
        ):
            with self.subTest(repo=repo):
                opener = FakeOpener()

                with self.assertRaises(fetch.FetchError) as caught:
                    fetch.fetch_from_github(repo, "main", opener=opener)

                self.assertIn("repository", str(caught.exception))
                self.assertEqual(opener.requests, [])

    def test_invalid_ref_is_refused_before_any_request(self) -> None:
        for ref in ("", "main?x=1", "../../other", "a b", "http://x", "feature//x"):
            with self.subTest(ref=ref):
                opener = FakeOpener()

                with self.assertRaises(fetch.FetchError) as caught:
                    fetch.fetch_from_github("owner/repo", ref, opener=opener)

                self.assertIn("ref", str(caught.exception))
                self.assertEqual(opener.requests, [])

    def test_repository_and_ref_rules_are_plain_checks(self) -> None:
        self.assertTrue(fetch.is_valid_repo("owner/re.po_-1"))
        for repo in ("owner", "owner/repo/extra", "../repo", "owner/..", "", "owner/re po"):
            with self.subTest(repo=repo):
                self.assertFalse(fetch.is_valid_repo(repo))
        self.assertTrue(fetch.is_valid_ref("release/v1.2"))
        for ref in ("", "..", "feature//x", "a b", "main?x=1"):
            with self.subTest(ref=ref):
                self.assertFalse(fetch.is_valid_ref(ref))

    def test_ref_with_slashes_is_accepted(self) -> None:
        opener = FakeOpener(SHA.encode(), BROKERS_BODY, MORE_BODY, LAWS_BODY)

        fetched = fetch.fetch_from_github("owner/repo", "release/v1.2", opener=opener)

        self.assertEqual(fetched.source, "github:owner/repo@release/v1.2")
        self.assertTrue(all(url.startswith("https://") for url in opener.urls))


class ReadFromDirTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.directory = Path(self._tmp.name)

    def test_reads_all_three_files_without_a_commit_sha(self) -> None:
        (self.directory / "brokers.json").write_bytes(BROKERS_BODY)
        (self.directory / "more_brokers.json").write_bytes(MORE_BODY)
        (self.directory / "laws.py").write_bytes(LAWS_BODY)

        fetched = fetch.read_from_dir(self.directory)

        self.assertEqual(fetched.brokers_body, BROKERS_BODY)
        self.assertEqual(fetched.more_body, MORE_BODY)
        self.assertEqual(fetched.laws_body, LAWS_BODY)
        self.assertIsNone(fetched.commit_sha)
        self.assertEqual(fetched.source, f"dir:{self.directory.resolve()}")

    def test_missing_more_brokers_file_fails_naming_it(self) -> None:
        (self.directory / "brokers.json").write_bytes(BROKERS_BODY)

        with self.assertRaises(fetch.FetchError) as caught:
            fetch.read_from_dir(str(self.directory))

        self.assertIn("more_brokers.json", str(caught.exception))
        self.assertNotIn("\n", str(caught.exception))

    def test_missing_laws_file_fails_naming_it(self) -> None:
        (self.directory / "brokers.json").write_bytes(BROKERS_BODY)
        (self.directory / "more_brokers.json").write_bytes(MORE_BODY)

        with self.assertRaises(fetch.FetchError) as caught:
            fetch.read_from_dir(self.directory)

        self.assertIn("laws.py", str(caught.exception))
        self.assertNotIn("\n", str(caught.exception))

    def test_unreadable_file_fails_naming_it(self) -> None:
        (self.directory / "brokers.json").mkdir()

        with self.assertRaises(fetch.FetchError) as caught:
            fetch.read_from_dir(self.directory)

        self.assertIn("brokers.json", str(caught.exception))
        self.assertNotIn("\n", str(caught.exception))


if __name__ == "__main__":
    unittest.main()

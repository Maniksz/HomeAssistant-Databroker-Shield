"""Tests for domain normalization and for reading hosts out of a broker's website value."""

import unittest

from databroker_shield import domains
from databroker_shield.domains import DomainProblem, InvalidDomain


class NormalizeDomainTest(unittest.TestCase):
    def test_case_and_one_trailing_dot_are_normalized(self) -> None:
        self.assertEqual(domains.normalize_domain(" Example.ORG. "), "example.org")

    def test_unicode_domain_becomes_its_xn_form(self) -> None:
        self.assertEqual(domains.normalize_domain("Bücher.example"), "xn--bcher-kva.example")

    def test_rejected_domains_name_their_problem(self) -> None:
        cases = {
            "localhost": DomainProblem.NO_DOT,
            "a..example": DomainProblem.INVALID,
            "ü.xn--zz": DomainProblem.INVALID,
            "xn--a.ü.example": DomainProblem.INVALID,
            "\uff58\uff4e--zz.example": DomainProblem.INVALID,
            "straße.example": DomainProblem.CHANGES_WHEN_ENCODED,
            "x\x1bc.example.com": DomainProblem.NOT_LETTERS_DIGITS_HYPHENS,
            "under_score.example": DomainProblem.NOT_LETTERS_DIGITS_HYPHENS,
        }
        for text, problem in cases.items():
            with self.subTest(text=text), self.assertRaises(InvalidDomain) as caught:
                domains.normalize_domain(text)
            self.assertIs(caught.exception.problem, problem)

    def test_changing_domain_reports_its_encoded_form(self) -> None:
        with self.assertRaises(InvalidDomain) as caught:
            domains.encode_domain("straße.example")

        self.assertEqual(caught.exception.encoded, "strasse.example")

    def test_encode_keeps_an_ascii_domain_as_given(self) -> None:
        self.assertEqual(domains.encode_domain("XN--bcher-kva.example"), "XN--bcher-kva.example")


class WebsiteHostsTest(unittest.TestCase):
    def test_url_and_bare_host_give_the_same_host(self) -> None:
        for website in ("https://www.example.com/path", "example.com", "HTTP://Example.com:8080/"):
            with self.subTest(website=website):
                self.assertEqual(domains.website_hosts(website), frozenset({"example.com"}))

    def test_semicolon_list_gives_every_host_in_lowercase(self) -> None:
        website = (
            "AdvancedBackgroundChecks.com; CyberBackgroundChecks.com; FastBackgroundCheck.com;"
            " FastPeopleSearch.com; PeopleSearchNow.com; Phonebooks.com; SearchPeopleFree.com;"
            " SmartBackgroundChecks.com; USA-People-Search.com; USPhoneBook.com"
        )

        self.assertEqual(
            domains.website_hosts(website),
            frozenset(
                {
                    "advancedbackgroundchecks.com",
                    "cyberbackgroundchecks.com",
                    "fastbackgroundcheck.com",
                    "fastpeoplesearch.com",
                    "peoplesearchnow.com",
                    "phonebooks.com",
                    "searchpeoplefree.com",
                    "smartbackgroundchecks.com",
                    "usa-people-search.com",
                    "usphonebook.com",
                }
            ),
        )

    def test_comma_and_whitespace_also_separate_hosts(self) -> None:
        self.assertEqual(
            domains.website_hosts("a.example,b.example c.example\nd.example"),
            frozenset({"a.example", "b.example", "c.example", "d.example"}),
        )

    def test_tokens_without_a_host_give_nothing(self) -> None:
        for website in ("Online", "https", "https://", "", "http://[broken", "www.under_score.com"):
            with self.subTest(website=website):
                self.assertEqual(domains.website_hosts(website), frozenset())

    def test_only_a_leading_www_is_removed(self) -> None:
        self.assertEqual(
            domains.website_hosts("https://privacyportal.onetrust.com/webform/x"),
            frozenset({"privacyportal.onetrust.com"}),
        )
        self.assertEqual(
            domains.website_hosts("www.imvrs.transunion.com"), frozenset({"imvrs.transunion.com"})
        )
        self.assertEqual(domains.website_hosts("wwwexample.com"), frozenset({"wwwexample.com"}))

    def test_unicode_host_is_encoded(self) -> None:
        self.assertEqual(
            domains.website_hosts("https://www.bücher.example/"),
            frozenset({"xn--bcher-kva.example"}),
        )


if __name__ == "__main__":
    unittest.main()

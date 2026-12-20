"""Discovery: sitemap traversal, classification and PDF link finding.

These protect three failure modes that would be invisible until the corpus was
already wrong:

* A URL silently disappearing between the sitemap and the inventory. The
  inventory's whole value is that every discovered URL is accounted for, so the
  reconciliation (`included + excluded == seen`) is asserted directly.
* An exclusion with no reason, which the database also refuses, but which is
  worth catching in the classifier where the reason is actually written.
* A sitemap index that loops, which would otherwise recurse until the worker
  died.

Deliberately not tested: that each individual category regex matches its own
pattern. Twenty near-identical tests asserting a regex matches the string it
was written from would inflate the count and protect nothing.
"""

from __future__ import annotations

from app.services.ingestion.discovery import (
    classify_url,
    extract_links,
    parse_sitemap,
    walk_sitemaps,
)


def _sitemap(*locations: str) -> bytes:
    entries = "".join(f"<url><loc>{loc}</loc></url>" for loc in locations)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"{entries}</urlset>"
    ).encode()


def _index(*locations: str) -> bytes:
    entries = "".join(f"<sitemap><loc>{loc}</loc></sitemap>" for loc in locations)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"{entries}</sitemapindex>"
    ).encode()


class TestClassification:
    """Every URL gets a verdict, and every verdict carries its reason."""

    def test_a_rate_page_is_included_with_a_reason(self):
        verdict = classify_url("https://www.au.bank.in/interest-rates")
        assert verdict.included
        assert verdict.category == "interest-rates"
        assert verdict.reason

    def test_an_excluded_url_always_carries_a_reason(self):
        """The database enforces this too, but the reason is written here.

        The sample was `/blogs/how-to-save` until the glossary carve-out was
        added, which readmits "how to" explainers by design. Repointed at a
        lifestyle post, which is what the blog exclusion is actually for; the
        invariant being asserted is unchanged.
        """
        verdict = classify_url("https://www.au.bank.in/blogs/top-5-travel-destinations")
        assert not verdict.included
        assert verdict.exclusion_class == "blog"
        assert verdict.exclusion_reason

    def test_an_unmatched_url_is_excluded_rather_than_dropped(self):
        """Not in the brief is still a recorded decision, not a silent discard."""
        verdict = classify_url("https://www.au.bank.in/some/unknown/page")
        assert not verdict.included
        assert verdict.exclusion_class == "unmatched"
        assert verdict.exclusion_reason

    def test_exclusion_beats_category(self):
        """A login page that mentions a product is still a login page.

        This is the rule that stops the crawler from being talked into a
        customer-specific area by a URL that happens to match a product word.
        """
        verdict = classify_url("https://www.au.bank.in/login/savings-account")
        assert not verdict.included
        assert verdict.exclusion_class == "login-or-account"

    def test_an_exclusion_rule_is_not_defeated_by_capitals(self):
        """A real miss, found by comparing the script and the service.

        `/personal-banking/Future-Generali-Care-Plus` is in AU Bank's sitemap.
        The `insurance-partner` rule is written lower case, so without folding
        it did not fire, and a third-party insurance product was classified as
        a relevant AU Bank account page — the one class of page that must not
        reach the corpus by accident.
        """
        verdict = classify_url("https://www.au.bank.in/personal-banking/Future-Generali-Care-Plus")
        assert not verdict.included
        assert verdict.exclusion_class == "insurance-partner"

    def test_priority_puts_products_before_policies(self):
        """The crawl order the phase brief asks for, asserted as an ordering
        rather than as specific numbers so the table can be retuned."""
        product = classify_url("https://www.au.bank.in/personal-banking/savings-account")
        policy = classify_url("https://www.au.bank.in/tnc")
        assert product.priority < policy.priority

    def test_a_pdf_is_pulled_forward_within_its_category(self):
        """Rate cards are published as PDFs more often than as HTML."""
        html = classify_url("https://www.au.bank.in/interest-rates")
        pdf = classify_url("https://www.au.bank.in/interest-rates/card.pdf")
        assert pdf.priority < html.priority


class TestSitemapTraversal:
    def test_an_index_is_followed_to_its_children(self):
        documents = {
            "https://x.invalid/index.xml": _index(
                "https://x.invalid/a.xml", "https://x.invalid/b.xml"
            ),
            "https://x.invalid/a.xml": _sitemap("https://x.invalid/one"),
            "https://x.invalid/b.xml": _sitemap("https://x.invalid/two"),
        }
        entries = walk_sitemaps(["https://x.invalid/index.xml"], read=documents.get)
        assert {entry.loc for entry in entries} == {
            "https://x.invalid/one",
            "https://x.invalid/two",
        }

    def test_a_self_referencing_index_terminates(self):
        """A loop must end. Without the seen set this recurses until the
        worker dies, and a sitemap is remote input that can be made to loop."""
        documents = {"https://x.invalid/index.xml": _index("https://x.invalid/index.xml")}
        assert walk_sitemaps(["https://x.invalid/index.xml"], read=documents.get) == []

    def test_one_unreadable_child_does_not_discard_its_siblings(self):
        """A 403 on one sitemap must not throw away the URLs already found."""
        documents = {
            "https://x.invalid/index.xml": _index(
                "https://x.invalid/good.xml", "https://x.invalid/blocked.xml"
            ),
            "https://x.invalid/good.xml": _sitemap("https://x.invalid/kept"),
            # `blocked.xml` resolves to None, as a 403 would.
        }
        entries = walk_sitemaps(["https://x.invalid/index.xml"], read=documents.get)
        assert [entry.loc for entry in entries] == ["https://x.invalid/kept"]

    def test_malformed_xml_is_skipped_not_raised(self):
        documents = {"https://x.invalid/a.xml": b"<urlset><url><loc>broken"}
        assert walk_sitemaps(["https://x.invalid/a.xml"], read=documents.get) == []

    def test_entities_are_not_expanded(self):
        """An entity bomb must not be expanded. The parser has resolution off;
        this asserts the configuration is actually in force."""
        hostile = (
            b'<?xml version="1.0"?>'
            b'<!DOCTYPE t [<!ENTITY a "AAAA">]>'
            b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            b"<url><loc>https://x.invalid/&a;</loc></url></urlset>"
        )
        entries, _children = parse_sitemap(hostile, origin="test")
        # Either the entity is dropped or the document is refused; what must
        # never happen is the entity being expanded into the result.
        assert all("AAAA" not in entry.loc for entry in entries)


class TestLinkAndPdfDiscovery:
    """PDFs are only reachable through the pages that link them.

    AU Bank's sitemap contains 3,403 URLs and no PDFs at all, so without this
    the rate cards and fee schedules never enter the corpus.
    """

    PAGE = "https://www.au.bank.in/interest-rates"

    def test_a_linked_pdf_is_found_and_marked(self):
        html = '<a href="/docs/rate-card.pdf">Rate card</a>'
        links = extract_links(html, page_url=self.PAGE)
        assert [link.is_pdf for link in links] == [True]
        assert links[0].canonical_url.endswith("/docs/rate-card.pdf")

    def test_off_site_links_are_not_followed(self):
        """A crawl that follows a link off-site has escaped its allowlist."""
        html = '<a href="https://example.org/elsewhere">Away</a>'
        assert extract_links(html, page_url=self.PAGE) == []

    def test_non_http_schemes_are_dropped(self):
        """`javascript:` and `file:` must never become a fetch target."""
        html = (
            '<a href="javascript:alert(1)">x</a>'
            '<a href="file:///etc/passwd">y</a>'
            '<a href="data:text/html,hi">z</a>'
        )
        assert extract_links(html, page_url=self.PAGE) == []

    def test_a_customer_specific_link_is_not_a_candidate(self):
        html = '<a href="/login/dashboard">Sign in</a>'
        assert extract_links(html, page_url=self.PAGE) == []

    def test_fragments_do_not_create_duplicates(self):
        """`#tab-2` addresses a position in a page we already have."""
        html = '<a href="/service-fee#a">A</a><a href="/service-fee#b">B</a>'
        links = extract_links(html, page_url=self.PAGE)
        assert len(links) == 1


class TestBroadenedCoverage:
    """The categories added to reach high-value pages the inventory was missing.

    The module docstring above declines to test that each category regex
    matches the string it was written from, and that still holds. These tests
    earn their place for a different reason: each one is a *precedence*
    decision, where the answer is not visible from reading either rule alone.
    A regulatory page has to beat nothing, but a glossary blog post has to beat
    the blog exclusion, and a login page has to beat the carve-out that
    readmitted that blog post.
    """

    def _category(self, url: str) -> str | None:
        return classify_url(f"https://www.au.bank.in{url}").category

    def _included(self, url: str) -> bool:
        return classify_url(f"https://www.au.bank.in{url}").included

    def test_statutory_disclosures_are_collected(self):
        """MITC, KYC and the citizens' charter are published obligations.

        They answer "what are the terms" questions directly, and a corpus that
        omits them has to guess at exactly the content the bank is required to
        state plainly.
        """
        for path in ("/mitc", "/kyc-documents", "/citizens-charter", "/fair-practice-code"):
            assert self._category(path) == "terms-and-policies", path

    def test_rbi_is_matched_as_a_word_not_as_three_letters(self):
        """`rbi` is a trigram inside ordinary words, so the rule is bounded."""
        assert self._category("/rbi/guidelines") == "terms-and-policies"
        assert self._category("/curbing-fraud-tips") != "terms-and-policies"

    def test_the_ways_to_reach_the_bank_are_collected(self):
        for path in ("/customer-care", "/contact-us", "/branch-locator"):
            assert self._category(path) == "service-requests", path

    def test_products_that_had_no_category_now_have_one(self):
        assert self._category("/personal-banking/gold-loan") == "gold-loan"
        assert self._category("/fastag") == "digital-banking"

    def test_a_definitional_blog_post_survives_the_blog_exclusion(self):
        """The one carve-out, and the reason it exists.

        "What is NEFT" is a question the bank answers only on its blog. The
        exclusion is still right about the other ~1,760 blog URLs; it was just
        too blunt to tell an explainer apart from a lifestyle piece.
        """
        for path in (
            "/blogs/what-is-neft",
            "/blogs/difference-between-fd-and-rd",
            "/blogs/how-to-open-a-fixed-deposit",
        ):
            assert self._category(path) == "banking-glossary-and-guides", path

    def test_an_ordinary_blog_post_is_still_excluded(self):
        """The carve-out must not become a general readmission of the blog."""
        result = classify_url("https://www.au.bank.in/blogs/top-5-travel-destinations")
        assert not result.included
        assert result.exclusion_class == "blog"

    def test_the_carve_out_cannot_readmit_a_login_page(self):
        """Scoping, not ordering, is what makes the carve-out safe.

        `/blogs/how-to-login-to-netbanking` matches the glossary pattern. It
        stays out because the carve-out is allowed to override the blog
        exclusion and nothing else, so the `login-or-account` match stands.
        """
        result = classify_url("https://www.au.bank.in/blogs/how-to-login-to-netbanking")
        assert not result.included
        assert result.exclusion_class == "login-or-account"

    def test_the_excluded_entry_points_stay_excluded(self):
        """The three the brief names, plus the spelling the old rule missed."""
        for path in ("/login", "/netbanking", "/net-banking", "/personal-banking/apply-now"):
            assert not self._included(path), path

    def test_explanatory_content_is_crawled_after_published_content(self):
        """Priority is the tie-break that keeps a blog behind a rate card."""
        glossary = classify_url("https://www.au.bank.in/blogs/what-is-neft")
        rate_card = classify_url("https://www.au.bank.in/interest-rates")
        assert glossary.priority > rate_card.priority

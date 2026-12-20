"""Rule-based classification of discovered URLs.

Every rule carries the reason it fires. That is the whole point: a reviewer
looking at the inventory needs to see *why* a page was proposed or rejected,
not a score they have to trust. The same requirement runs the other way — a URL
that is excluded is excluded *with a reason*, and the database refuses to store
an exclusion without one.

These rules were previously inlined in `scripts/discover_sources.py`. They live
here now because the crawler and the admin API need the same verdicts the
offline script produced; two copies of a rule set that decides what a bank
assistant may read is one copy too many.

Precedence is deliberate and fixed:

1. An exclusion rule wins over any category rule. A login page that happens to
   mention "savings-account" is still a login page.
2. The first matching category rule wins, and the rules are ordered so that
   the more specific pattern appears first.
3. Anything that matches nothing is excluded as `unmatched` — not silently
   dropped, and not quietly included either.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

__all__ = [
    "CATEGORY_OVERRIDE_RULES",
    "CATEGORY_RULES",
    "EXCLUSION_RULES",
    "MUST_INCLUDE",
    "Classification",
    "classify_path",
    "classify_url",
    "path_of",
    "priority_for",
]


#: (category, regex, reason). Order matters: first match wins.
CATEGORY_RULES: tuple[tuple[str, str, str], ...] = (
    (
        "interest-rates",
        r"^interest-rates?(/|$)",
        "Published rate card; the single most answer-critical page type.",
    ),
    (
        "fees-and-charges",
        r"(service-fee|schedule-of-charges|fees-and-charges|charges)(/|$)",
        "Fee schedule; directly answers cost questions.",
    ),
    (
        "savings-account",
        r"savings-account|salary-account",
        "Savings/salary account product page.",
    ),
    (
        "current-account",
        r"current-account",
        "Current account product page.",
    ),
    (
        "fixed-deposit",
        r"fixed-deposit|/fd(/|$)|term-deposit",
        "Fixed deposit product or rate page.",
    ),
    (
        "recurring-deposit",
        r"recurring-deposit",
        "Recurring deposit product or rate page.",
    ),
    (
        "credit-card",
        r"credit-card",
        "Credit card product, fee or documentation page.",
    ),
    (
        "debit-card",
        r"debit-card",
        "Debit card product, fee or documentation page.",
    ),
    (
        "home-loan",
        r"home-loan|loan-against-property|mortgage",
        "Home or property loan product page.",
    ),
    (
        "vehicle-loan",
        r"vehicle-loan|car-loan|two-wheeler|commercial-vehicle|tractor",
        "Vehicle loan product page.",
    ),
    (
        "personal-loan",
        r"personal-loan|xpress-loan",
        "Personal loan product page.",
    ),
    (
        "business-loan",
        r"business-loan|micro-loan|supply-chain-finance|institutional-finance",
        "Business lending product page.",
    ),
    (
        "gold-loan",
        r"gold-loan",
        "Gold loan product page.",
    ),
    (
        "eligibility-and-documents",
        r"(eligibility|/documents?(/|$)|documentation)",
        "States eligibility criteria or required documents.",
    ),
    (
        "faq",
        r"(^faq(/|$)|/faqs?(/|$))",
        "Official FAQ page.",
    ),
    # Grievance is split out of the general support category because it is a
    # regulated disclosure with named officers and escalation timelines, and
    # the handoff workflow cites it directly.
    (
        "grievance-redressal",
        r"grievance|nodal-officer|ombudsman|complaint",
        "Grievance redressal / escalation channel; cited by the handoff workflow.",
    ),
    (
        "terms-and-policies",
        # `rbi` is bounded because the bare trigram also sits inside ordinary
        # words ("orbit", "curbing"); `kyc` and `mitc` do not occur as
        # substrings of anything else on a banking site, so they stay bare and
        # keep matching compounds such as "re-kyc" and "ckyc".
        r"(^tnc(/|$)|terms-and-conditions|privacy|policy|policies|disclosure|consent-for"
        r"|mitc|kyc|(^|[-/])rbi([-/]|$)|citizens?-charter|fair-practice)",
        "Terms, policy, regulatory or statutory disclosure document.",
    ),
    (
        "digital-banking",
        r"video-banking|au0101|mobile-banking|internet-banking|digital-banking"
        # `net-banking` is deliberately absent. It is a login surface, not a
        # description of one, and the `login-or-account` exclusion above
        # catches both spellings before this rule is ever reached.
        r"|upi(/|$)|whatsapp-banking|qr-code|fastag",
        "Digital banking channel page; describes a published service.",
    ),
    (
        "service-requests",
        r"^support(/|$)|(^|[-/])help([-/]|$)|customer-care|contact-us|branch-locator",
        "Customer service / how-do-I page; answers procedural questions.",
    ),
    # Definitional reference content. Kept separate from the product pages so
    # that a reader of the inventory can tell explanatory material apart from
    # published terms, and so it can be filtered out wholesale if a reviewer
    # decides an explainer is not an acceptable source for a given question.
    (
        "banking-glossary-and-guides",
        r"glossary|(^|[-/])guides?([-/]|$)|what-is|how-to|full-form|difference-between",
        "Explains a banking term or procedure; answers 'what is X' questions.",
    ),
    (
        "deposits-other",
        r"^interest-rate(/|$)|fcnr|mclr|nri-banking",
        "Rate or deposit page outside the main rate card.",
    ),
    (
        "cards-other",
        r"^cards(/|$)|tokenisation",
        "Card-related page.",
    ),
    (
        "accounts-other",
        r"^personal-banking(/|$)|^premium-banking(/|$)|^business-banking(/|$)",
        "Retail or business banking product page.",
    ),
)


#: Excluded outright. Each carries the reason, which is reported, not hidden.
EXCLUSION_RULES: tuple[tuple[str, str, str], ...] = (
    (
        "login-or-account",
        r"net-?banking|login|signin|sign-in|/apply-now(/|$)|aadhaar-services",
        "Login, application or customer-specific entry point.",
    ),
    (
        "marketing",
        r"^campaign|^campaigns|^offer|^offers|^brand-campaign|^events",
        "Campaign or promotional page; not reference content.",
    ),
    ("blog", r"^blogs?(/|$)", "Blog post; opinion and marketing, not published policy."),
    (
        "corporate",
        r"^investors|^careers|^research|^reports|^sustainability|^about-us|^media",
        "Corporate/IR content, not customer product information.",
    ),
    (
        "insurance-partner",
        r"insurance-mutual-funds|future-generali|fgli",
        "Third-party partner product; not AU Bank published terms.",
    ),
    (
        "interactive-tool",
        r"calculator",
        "Interactive calculator; the numbers live in JavaScript, not in text.",
    ),
)


#: Narrow carve-outs that readmit a page an exclusion rule would otherwise
#: drop. Each names the single exclusion class it is allowed to override, so a
#: carve-out written for one reason cannot quietly readmit a page excluded for
#: another: a `/blogs/how-to-login` URL still hits `login-or-account`, which is
#: matched first and is not overridable.
#:
#: There is exactly one entry, and it exists because the blog exclusion is too
#: blunt. "Blog post; opinion and marketing" is the right call for most of the
#: ~2,000 blog URLs on the site, but it also drops several hundred genuine
#: glossary explainers ("what is NEFT", "difference between FD and RD") that
#: are the only published answers to the "explain this banking term" class of
#: question.
#:
#: The safety argument for allowing it: this table decides *inventory
#: candidacy*, not authority. Nothing here approves a page — approval remains a
#: separate human gate, and these pages are never auto-approved. The risk being
#: accepted is that an explainer's illustrative figure ("AMB is typically
#: ₹5,000") could be quoted as if it were AU Bank's published fee. That is the
#: same defect class as the navigation-furniture bug, so reviewers must not
#: approve these pages as sources for rates, fees or policy.
CATEGORY_OVERRIDE_RULES: tuple[tuple[str, str, str, str], ...] = (
    (
        "banking-glossary-and-guides",
        "blog",
        r"^blogs?/[^?]*(what-is|how-to|glossary|meaning|full-form|difference-between)",
        "Definitional explainer on the bank's blog; explanatory, not authoritative.",
    ),
)


#: Pages that must appear regardless of any per-category budget. These are the
#: pages most questions actually resolve to, and losing one to a tie-break
#: would be a silent hole in the corpus.
MUST_INCLUDE: tuple[str, ...] = (
    "/interest-rates",
    "/interest-rates/savings-account-interest-rates",
    "/interest-rates/fixed-deposit-interest-rates",
    "/interest-rates/recurring-deposits-interest-rates",
    "/interest-rates/bulk-fixed-deposit-interest-rates",
    "/interest-rates/mclr",
    "/service-fee",
    "/personal-banking/savings-account",
    "/personal-banking/current-account",
    "/personal-banking/home-loan",
    "/personal-banking/personal-loan",
    "/cards",
    "/cards/credit-card",
    "/cards/credit-card/documents",
    "/cards/commercial-credit-card/documents",
    "/faq",
    "/tnc",
)


#: Crawl priority, lowest first, following the order the phase brief gives:
#: product pages, accounts, deposits, loans, rates, fees, eligibility, cards,
#: digital banking, FAQs, policies, support. The numbers are spaced so a
#: category can be slotted between two others later without renumbering, and
#: they are clamped to the 0..100 the `discovered_urls` CHECK allows.
_PRIORITY: dict[str, int] = {
    "accounts-other": 5,
    "savings-account": 10,
    "current-account": 10,
    "fixed-deposit": 15,
    "recurring-deposit": 15,
    "personal-loan": 20,
    "home-loan": 22,
    "vehicle-loan": 22,
    "business-loan": 22,
    "gold-loan": 22,
    "interest-rates": 25,
    "deposits-other": 27,
    "fees-and-charges": 30,
    "eligibility-and-documents": 35,
    "credit-card": 40,
    "debit-card": 40,
    "cards-other": 42,
    "digital-banking": 45,
    "faq": 50,
    "terms-and-policies": 55,
    "service-requests": 60,
    "grievance-redressal": 62,
    "product-document": 65,
    # Last of the known categories: explanatory content is the least
    # authoritative thing in the corpus, so it is crawled only after every
    # published page has been.
    "banking-glossary-and-guides": 68,
}

#: Used for a category the table above has not been taught yet. Mid-range, so
#: an unknown category is crawled after everything explicitly prioritised but
#: still ahead of nothing.
_DEFAULT_PRIORITY = 70

#: A PDF is pulled forward within its category. Rate cards and fee schedules
#: are published as PDFs far more often than as HTML, so a PDF found under a
#: priority category is usually the authoritative version of that page.
_PDF_BONUS = -3


# Compiled once: these run over thousands of URLs per discovery pass.
_CATEGORY_PATTERNS = tuple(
    (category, re.compile(pattern), reason) for category, pattern, reason in CATEGORY_RULES
)
_EXCLUSION_PATTERNS = tuple(
    (name, re.compile(pattern), reason) for name, pattern, reason in EXCLUSION_RULES
)
_OVERRIDE_PATTERNS = tuple(
    (category, excluded_class, re.compile(pattern), reason)
    for category, excluded_class, pattern, reason in CATEGORY_OVERRIDE_RULES
)


@dataclass(frozen=True, slots=True)
class Classification:
    """What the rules decided about one URL, and why."""

    included: bool
    category: str | None
    #: Set when `included`. Why this page is worth having.
    reason: str | None
    #: Set when not `included`. Which rule rejected it.
    exclusion_class: str | None
    exclusion_reason: str | None
    priority: int


def path_of(url: str) -> str:
    """The path a rule matches against: lower-cased, without the leading slash.

    Rules are written against the path alone so that a hostname change — the
    site moved from `www.aubank.in` to `www.au.bank.in` once already — cannot
    silently change what gets crawled.

    Case-folding is load-bearing, not tidiness. The rules are written in
    lower case, and AU Bank's sitemap mixes cases:
    `/personal-banking/Future-Generali-Care-Plus` did not match the lower-case
    `future-generali` exclusion, so a third-party insurance product was
    classified as a relevant AU Bank account page. Folding here is what makes
    an exclusion rule mean what it says.
    """
    path = urlsplit(url).path or "/"
    return path.lstrip("/").lower()


def priority_for(category: str | None, *, is_pdf: bool = False) -> int:
    """Crawl priority for a category; 0 is fetched first."""
    base = _PRIORITY.get(category or "", _DEFAULT_PRIORITY)
    if is_pdf:
        base += _PDF_BONUS
    return max(0, min(100, base))


def _override_for(excluded_class: str, normalized: str) -> tuple[str, str] | None:
    """Return the carve-out readmitting `normalized`, if one is allowed here.

    Scoped to the exclusion class that actually fired, so a carve-out can only
    ever undo the one exclusion it was written against.
    """
    for category, scope, pattern, reason in _OVERRIDE_PATTERNS:
        if scope == excluded_class and pattern.search(normalized):
            return category, reason
    return None


def classify_path(path: str, *, is_pdf: bool = False) -> Classification:
    """Classify a URL path. Exclusions win over categories.

    The one qualification is `CATEGORY_OVERRIDE_RULES`: a carve-out scoped to
    a single exclusion class can readmit a page that class would drop. See
    that table for why exactly one exists.

    Folds case here as well as in `path_of`, so a caller passing a raw path
    gets the same verdict as one passing a URL. The rules are lower case and a
    rule that only fires on lower-case input is a rule with a hole in it.
    """
    normalized = path.lstrip("/").lower()

    for name, pattern, reason in _EXCLUSION_PATTERNS:
        if not pattern.search(normalized):
            continue
        carve_out = _override_for(name, normalized)
        if carve_out is not None:
            category, carve_reason = carve_out
            return Classification(
                included=True,
                category=category,
                reason=carve_reason,
                exclusion_class=None,
                exclusion_reason=None,
                priority=priority_for(category, is_pdf=is_pdf),
            )
        return Classification(
            included=False,
            category=None,
            reason=None,
            exclusion_class=name,
            exclusion_reason=reason,
            priority=priority_for(None, is_pdf=is_pdf),
        )

    for category, pattern, reason in _CATEGORY_PATTERNS:
        if pattern.search(normalized):
            return Classification(
                included=True,
                category=category,
                reason=reason,
                exclusion_class=None,
                exclusion_reason=None,
                priority=priority_for(category, is_pdf=is_pdf),
            )

    # A PDF that survived every exclusion is kept even when its path says
    # nothing about its subject. Published PDFs on a bank's site are terms,
    # rate cards and product documents, and their filenames are frequently
    # opaque ("/docs/sf-2024-v3.pdf") in a way an HTML path is not — so for
    # this one content type, "unmatched" would throw away the authoritative
    # copy of exactly the content the corpus is for.
    if is_pdf:
        return Classification(
            included=True,
            category="product-document",
            reason="Published PDF on an approved path; subject not inferable from the path.",
            exclusion_class=None,
            exclusion_reason=None,
            priority=priority_for("product-document", is_pdf=True),
        )

    # Not an error and not a judgement about the page's quality — simply
    # outside the brief. Recorded so the count of "seen but not wanted" is
    # always reconcilable against the count of URLs discovered.
    return Classification(
        included=False,
        category=None,
        reason=None,
        exclusion_class="unmatched",
        exclusion_reason="Did not match any priority category in the corpus brief.",
        priority=priority_for(None, is_pdf=is_pdf),
    )


def classify_url(url: str, *, is_pdf: bool | None = None) -> Classification:
    """Classify a full URL.

    `is_pdf` is inferred from the extension when not supplied, which is the
    only signal available at discovery time — the content type is not known
    until the page is fetched.
    """
    path = path_of(url)
    pdf = path.lower().endswith(".pdf") if is_pdf is None else is_pdf
    return classify_path(path, is_pdf=pdf)

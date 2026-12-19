"""Build a candidate source inventory from AU Bank's official sitemaps.

This script **discovers and classifies**. It does not fetch page content, does
not register sources and does not ingest anything. Its output is a decision
document for an operator, who then approves sources through the admin API.

Why it is separate from the crawler
-----------------------------------
`WebFetcher` deliberately refuses any URL not on `config/approved_sources.yaml`,
including redirect destinations. That is correct for ingestion and useless for
discovery: you cannot allowlist a page before you know it exists. So discovery
reads the sitemap only, and every row it emits starts at `pending`.

Classification is rule-based and every rule carries the reason it fires, so a
reviewer can see *why* a URL was proposed rather than trusting a score.

Usage
-----
    python scripts/discover_sources.py --sitemap-dir var/discovery \\
        --out data/corpus/source-inventory.csv --limit 200
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

# The classification rules live with the service that also uses them at crawl
# time. Two copies of a rule set deciding what a bank assistant may read is one
# copy too many, so this script imports them rather than restating them.
# `pythonpath` in pyproject.toml only applies under pytest, hence the bootstrap.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

# lxml rather than xml.etree: a sitemap is remote, untrusted content, and the
# stdlib parser will happily expand entity bombs. lxml lets entity resolution
# and network access be switched off explicitly. It is already a dependency
# (BeautifulSoup uses it), so this adds nothing to the install.
from lxml import etree

from app.services.ingestion.discovery.classify import (
    CATEGORY_RULES,
    MUST_INCLUDE,
    classify_path,
)

#: Entities off, no network, no huge trees. All three matter for remote XML.
_SAFE_PARSER = etree.XMLParser(
    resolve_entities=False, no_network=True, huge_tree=False, load_dtd=False
)

SITEMAP_NS = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}


#: Categories named in the corpus brief, in priority order. The first rule that
#: matches a URL wins, so more specific patterns are listed first.
#:
#: Patterns match the path, lowercased, without the leading slash.
@dataclass(frozen=True, slots=True)
class Candidate:
    url: str
    path: str
    lastmod: str
    category: str
    reason: str
    content_type: str
    discovery_method: str


def _read_sitemap(path: Path) -> list[tuple[str, str]]:
    # S320: the documented mitigation is exactly _SAFE_PARSER above —
    # entities, DTD loading and network access are all disabled. The rule
    # flags the import site and cannot see the parser configuration.
    root = etree.parse(str(path), _SAFE_PARSER).getroot()  # noqa: S320
    out: list[tuple[str, str]] = []
    for node in root.findall("s:url", SITEMAP_NS):
        loc = node.findtext("s:loc", namespaces=SITEMAP_NS)
        if not loc:
            continue
        lastmod = node.findtext("s:lastmod", namespaces=SITEMAP_NS) or ""
        out.append((loc.strip(), lastmod.strip()))
    return out


def _classify(path: str) -> tuple[str, str] | None:
    """Return (category, reason), or None when the URL should be excluded."""
    verdict = classify_path(path)
    if not verdict.included:
        return None
    assert verdict.category is not None and verdict.reason is not None
    return verdict.category, verdict.reason


def _exclusion_reason(path: str) -> tuple[str, str]:
    """Why a URL was rejected. Never empty — a reason is always recorded."""
    verdict = classify_path(path)
    return (
        verdict.exclusion_class or "unmatched",
        verdict.exclusion_reason or "Did not match any priority category in the corpus brief.",
    )


def discover(
    sitemap_dir: Path, limit: int
) -> tuple[list[Candidate], list[tuple[str, str, str]], dict[str, int]]:
    seen: dict[str, tuple[str, str]] = {}
    duplicates: list[tuple[str, str, str]] = []
    sitemaps = sorted(sitemap_dir.glob("*.xml"))
    if not sitemaps:
        raise SystemExit(f"no sitemap XML found in {sitemap_dir}")

    for sitemap in sitemaps:
        try:
            entries = _read_sitemap(sitemap)
        except etree.XMLSyntaxError:
            continue  # sitemap-index has no <url> entries
        for loc, lastmod in entries:
            # Normalise: trailing slash and case differences are the same page.
            key = loc.rstrip("/").lower()
            if key in seen:
                duplicates.append((loc, "duplicate", f"Already listed as {seen[key][0]}"))
                continue
            seen[key] = (loc, lastmod)

    selected: list[Candidate] = []
    rejected: list[tuple[str, str, str]] = []

    for loc, lastmod in seen.values():
        path = re.sub(r"^https?://[^/]+/?", "", loc).lower().rstrip("/")
        verdict = _classify(path)
        if verdict is None:
            name, reason = _exclusion_reason(path)
            rejected.append((loc, name, reason))
            continue
        category, reason = verdict
        selected.append(
            Candidate(
                url=loc,
                path="/" + path,
                lastmod=lastmod,
                category=category,
                reason=reason,
                content_type="application/pdf" if path.endswith(".pdf") else "text/html",
                discovery_method="official sitemap (sitemap.xml / blog-sitemap.xml)",
            )
        )

    # Round-robin across categories rather than filling by priority.
    #
    # Straight priority ordering produced 68 credit-card pages and zero home
    # loan, personal loan, FAQ or terms pages — a corpus that answers one
    # question well and the rest not at all. Breadth across the brief's
    # categories matters more than depth in the first few, so each category
    # contributes one page per pass, in priority order, until the limit is hit.
    #
    # Within a category, most recently modified first: for rate and fee pages
    # staleness is the main risk.
    order = {name: i for i, (name, _, _) in enumerate(CATEGORY_RULES)}
    buckets: dict[str, list[Candidate]] = {}
    for candidate in selected:
        buckets.setdefault(candidate.category, []).append(candidate)
    for bucket in buckets.values():
        bucket.sort(key=lambda c: c.lastmod, reverse=True)

    ordered_categories = sorted(buckets, key=lambda name: order.get(name, 999))

    # Seed with the must-include pages, removed from their buckets so the
    # round-robin below cannot offer them twice.
    trimmed: list[Candidate] = []
    wanted = set(MUST_INCLUDE)
    for category in ordered_categories:
        keep = []
        for candidate in buckets[category]:
            if candidate.path in wanted:
                trimmed.append(candidate)
                wanted.discard(candidate.path)
            else:
                keep.append(candidate)
        buckets[category] = keep
    missing_required = sorted(wanted)

    exhausted = False
    while len(trimmed) < limit and not exhausted:
        exhausted = True
        for category in ordered_categories:
            if not buckets[category]:
                continue
            trimmed.append(buckets[category].pop(0))
            exhausted = False
            if len(trimmed) >= limit:
                break
    trimmed.sort(key=lambda c: (order.get(c.category, 999), c.url))
    stats = {
        "sitemap_entries_total": sum(1 for _ in seen) + len(duplicates),
        "unique_urls": len(seen),
        "duplicates": len(duplicates),
        "classified": len(selected),
        "excluded": len(rejected),
        "selected": len(trimmed),
        "required_pages_missing": len(missing_required),
    }
    if missing_required:
        # Loud, not silent: a must-include page absent from the sitemap means
        # the site moved it, and the rule list is now out of date.
        print("WARNING: required pages not found in the sitemap:", file=sys.stderr)
        for path in missing_required:
            print(f"  {path}", file=sys.stderr)
    return trimmed, rejected + duplicates, stats


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sitemap-dir", type=Path, default=Path("var/discovery"))
    parser.add_argument("--out", type=Path, default=Path("data/corpus/source-inventory.csv"))
    parser.add_argument("--rejected-out", type=Path, default=Path("data/corpus/excluded-urls.csv"))
    parser.add_argument("--limit", type=int, default=200)
    args = parser.parse_args()

    selected, rejected, stats = discover(args.sitemap_dir, args.limit)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "url",
                "path",
                "title",
                "category",
                "content_type",
                "last_modified",
                "discovery_method",
                "approval_status",
                "reason_for_inclusion",
            ]
        )
        for c in selected:
            writer.writerow(
                [
                    c.url,
                    c.path,
                    "",  # Title needs a fetch; left empty rather than guessed.
                    c.category,
                    c.content_type,
                    c.lastmod,
                    c.discovery_method,
                    "pending",
                    c.reason,
                ]
            )

    with args.rejected_out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["url", "exclusion_class", "reason"])
        writer.writerows(rejected)

    print(f"wrote {args.out} ({len(selected)} rows)")
    print(f"wrote {args.rejected_out} ({len(rejected)} rows)")
    for key, value in stats.items():
        print(f"  {key:24}: {value}")
    print()
    print("  category distribution:")
    for category, count in Counter(c.category for c in selected).most_common():
        print(f"    {category:28} {count}")
    print()
    print("  Every row is approval_status=pending. Nothing has been fetched or ingested.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

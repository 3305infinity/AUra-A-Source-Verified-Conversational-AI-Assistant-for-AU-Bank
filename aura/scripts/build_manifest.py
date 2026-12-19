"""Turn a directory of hand-saved pages into a manifest for import_corpus.py.

The pack is assembled by a person with a browser, because the crawler is
refused at the edge. People mistype filenames, save a page twice, or save the
wrong page under the right name. This script is the step that catches that
*before* anything enters the corpus.

    python scripts/build_manifest.py
    python scripts/build_manifest.py --pack var/supplied/pack-02 --supply-reference PACK-02

How a file is matched
---------------------
Target filenames come from docs/PAGES_TO_SAVE.md and look like
``07-cards-credit-card.pdf``. Matching is done on the ``NN`` prefix **and**
the slug, and both have to agree:

* The ``NN`` prefix selects a candidate row from the inventory ordering.
* The slug is then compared against the slug that row was issued.

A file whose number and slug point at different rows is **ambiguous**, not a
near-miss to be resolved by picking one. It is reported and left out.

The rule this script exists to enforce
--------------------------------------
**It never guesses.** Every file either matches exactly one inventory URL or
is printed as unmatched and omitted from the manifest. A wrong URL here would
attach a real AU Bank citation to the wrong document, which is worse than a
missing row by a wide margin: a missing row produces an abstention, and a
wrong row produces a confident citation to a page that does not say it.

Exit status is 1 if any file was unmatched or ambiguous, so a half-correct
pack cannot be imported by a script that only checks the manifest exists.

``effective_date`` comes from a side file
-----------------------------------------
The inventory carries ``last_modified`` from the sitemap. That is a hint about
when a page changed, not a date the bank stated on the document, and AUra must
never present an inferred date as the source's own.

So the date is never derived here. It is read from ``effective_dates.csv``
(``file,effective_date``) in the pack, filled in by hand from what the document
says in its own words. It lives in its own file because this manifest is
rewritten from scratch on every run: a date typed straight into manifest.csv
was silently blanked the next time the script ran.

Extra PDFs (``extras.csv``)
---------------------------
Several fee pages carry no figures at all -- they link to a PDF that does. Those
PDF URLs are not in docs/PAGES_TO_SAVE.md, because they are only discoverable by
opening the page. They are declared in ``extras.csv``
(``file,url,parent_page,title``) and matched by name rather than by ``NN``.

Every extra URL is checked against the operator-approved allowlist in
``config/approved_sources.yaml`` -- the same file the crawler obeys, not a second
list that could drift from it. A URL on a domain nobody approved is **left out
of the manifest and reported**; the domain has to be approved deliberately,
by a person, before its content can become a citation.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

#: The order pages were issued in docs/PAGES_TO_SAVE.md. The NN prefix in a
#: filename is an index into this, so it is data, not decoration.
PAGE_LIST = _ROOT / "docs" / "PAGES_TO_SAVE.md"

#: The operator-approved allowlist the crawler obeys. Extra URLs are checked
#: against this one rather than a copy kept here, because two allowlists that
#: must agree eventually do not, and the one the server enforces is the one
#: that decides whether an import can succeed at all.
APPROVED_SOURCES = _ROOT / "config" / "approved_sources.yaml"

#: `| [ ] | 07 | <https://…> | `07-cards-credit-card.pdf` |`
_ROW_RE = re.compile(
    r"^\|\s*\[.?\]\s*\|\s*(?P<nn>\d+)\s*\|\s*<(?P<url>[^>]+)>\s*\|\s*`(?P<filename>[^`]+)`\s*\|"
)

#: A saved file: two digits, a hyphen, a slug, an extension.
_FILE_RE = re.compile(r"^(?P<nn>\d{2})-(?P<slug>[a-z0-9-]+)\.(?P<ext>[a-z0-9]+)$", re.I)

#: Extensions the import endpoint accepts. A file outside this set is reported
#: rather than sent, because the API would refuse it anyway and the operator
#: should hear that here, not after a partial upload.
ALLOWED_SUFFIXES = {".pdf", ".html", ".htm", ".txt", ".md", ".docx"}

__all__ = [
    "APPROVED_SOURCES",
    "Expected",
    "MatchResult",
    "build_manifest",
    "check_extra_domains",
    "load_expected",
    "match_files",
    "read_effective_dates",
    "read_extras",
    "write_manifest",
]


@dataclass(frozen=True, slots=True)
class Expected:
    """One row of docs/PAGES_TO_SAVE.md."""

    nn: str
    url: str
    filename: str

    @property
    def slug(self) -> str:
        """The slug the page was issued under, without number or extension."""
        stem = self.filename.rsplit(".", 1)[0]
        return stem.split("-", 1)[1] if "-" in stem else stem


@dataclass(frozen=True, slots=True)
class MatchResult:
    """What the pack turned out to contain."""

    #: (path, Expected), in page order. These go into the manifest.
    matched: list[tuple[Path, Expected]]
    #: (path, reason). These do not, and each reason names what to do.
    rejected: list[tuple[Path, str]]
    #: Expected pages with no file. Not an error -- a short pack is allowed.
    missing: list[Expected]
    #: extras.csv rows on an approved domain. These go into the manifest too.
    extras: list[dict[str, str]] = field(default_factory=list)
    #: (row, reason) for extras that cannot be imported -- an unapproved
    #: domain, a missing file, or a row that omits what it needs.
    blocked: list[tuple[dict[str, str], str]] = field(default_factory=list)


def load_expected(page_list: Path = PAGE_LIST) -> list[Expected]:
    """Read the issued page list.

    Parsed out of the Markdown rather than kept in a second file. Two lists
    that have to agree eventually disagree, and the one a person reads while
    saving pages is the one that must win.
    """
    if not page_list.exists():
        raise FileNotFoundError(
            f"{page_list} is missing. It is generated in Phase A and is the "
            "only record of which URL each filename stands for."
        )

    expected: list[Expected] = []
    seen_nn: dict[str, str] = {}
    seen_file: dict[str, str] = {}
    for line in page_list.read_text(encoding="utf-8").splitlines():
        match = _ROW_RE.match(line.strip())
        if match is None:
            continue
        nn, url, filename = match["nn"], match["url"].strip(), match["filename"].strip()
        if nn in seen_nn:
            raise ValueError(f"{page_list}: number {nn} is used twice ({seen_nn[nn]}, {url})")
        if filename in seen_file:
            raise ValueError(f"{page_list}: filename {filename} is used twice")
        seen_nn[nn], seen_file[filename] = url, url
        expected.append(Expected(nn=nn, url=url, filename=filename))

    if not expected:
        raise ValueError(f"{page_list} contains no page rows. Has its table format changed?")
    return expected


def match_files(
    pack: Path, expected: list[Expected], *, declared_elsewhere: frozenset[str] = frozenset()
) -> MatchResult:
    """Match every file in the pack against the issued list.

    Returns rather than raises: the operator wants the whole picture in one
    pass, not the first problem.

    `declared_elsewhere` names files that extras.csv already accounts for.
    Those are skipped instead of rejected: an extra PDF is named by its own
    URL, so it has no ``NN`` prefix to match and reporting it as unmatched
    would be noise that hides a real mistake.
    """
    by_nn = {e.nn: e for e in expected}
    by_slug: dict[str, list[Expected]] = {}
    for e in expected:
        by_slug.setdefault(e.slug.lower(), []).append(e)

    matched: list[tuple[Path, Expected]] = []
    rejected: list[tuple[Path, str]] = []
    claimed: dict[str, Path] = {}

    for path in sorted(p for p in pack.iterdir() if p.is_file()):
        if path.name.lower() in {"manifest.csv", "extras.csv", "effective_dates.csv"}:
            continue
        if path.name.startswith("."):
            continue
        if path.name in declared_elsewhere:
            continue

        if path.suffix.lower() not in ALLOWED_SUFFIXES:
            allowed = ", ".join(sorted(ALLOWED_SUFFIXES))
            rejected.append(
                (path, f"extension {path.suffix or '(none)'} is not importable; allowed: {allowed}")
            )
            continue

        file_match = _FILE_RE.match(path.name)
        if file_match is None:
            rejected.append(
                (
                    path,
                    "name is not NN-slug.ext, so it cannot be tied to a page "
                    "in docs/PAGES_TO_SAVE.md",
                )
            )
            continue

        nn, slug = file_match["nn"], file_match["slug"].lower()
        by_number = by_nn.get(nn)
        by_name = by_slug.get(slug, [])

        if by_number is None and not by_name:
            rejected.append(
                (path, f"neither number {nn} nor slug '{slug}' appears in docs/PAGES_TO_SAVE.md")
            )
            continue
        if by_number is None:
            targets = ", ".join(e.filename for e in by_name)
            rejected.append(
                (path, f"number {nn} is not in the list, though the slug matches {targets}")
            )
            continue
        if by_number.slug.lower() != slug:
            rejected.append(
                (
                    path,
                    f"number {nn} is '{by_number.filename}' but the slug says '{slug}' -- "
                    "the number and the name disagree, so which page this is "
                    "cannot be decided here",
                )
            )
            continue

        # The number and the slug agree. Still refuse a second file claiming
        # the same page: two files cannot both be one document, and picking
        # the newer one would be a guess.
        if by_number.nn in claimed:
            rejected.append(
                (path, f"page {nn} is already supplied by {claimed[by_number.nn].name}")
            )
            continue

        claimed[by_number.nn] = path
        matched.append((path, by_number))

    missing = [e for e in expected if e.nn not in claimed]
    return MatchResult(matched=matched, rejected=rejected, missing=missing)


def read_effective_dates(pack: Path) -> dict[str, str]:
    """Read `effective_dates.csv`, the side file that survives a rerun.

    The manifest is regenerated from scratch every run, so a date typed into
    it by hand is lost the next time -- which happened, and is exactly the
    kind of silent loss that ends with a citation showing no date for a
    document that states one.

    Columns: ``file,effective_date``. A file with no row keeps a blank date
    and the UI labels it unavailable. Nothing is inferred here; a date only
    appears because somebody read it in the document.
    """
    source = pack / "effective_dates.csv"
    if not source.exists():
        return {}
    dates: dict[str, str] = {}
    with source.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            name = (row.get("file") or "").strip()
            value = (row.get("effective_date") or "").strip()
            # `#` lines carry the quote the date was read from, so the claim
            # can be checked against the document without reopening it.
            if name and value and not name.startswith("#"):
                dates[name] = value
    return dates


def read_extras(pack: Path) -> tuple[list[dict[str, str]], list[str]]:
    """Read `extras.csv`: PDFs linked *from* a listed page.

    A fee schedule page often holds no figures itself and links to the PDF
    that does. Those PDFs are not in docs/PAGES_TO_SAVE.md -- their URLs are
    only discoverable by opening the page -- so they are declared here
    instead, and the citation points at the PDF's own URL rather than the
    page that linked to it.

    Columns: ``file,url,parent_page,title``.

    Returns the usable rows and a list of problems. A row whose file is
    missing from the pack, or which omits ``file`` or ``url``, is reported
    rather than skipped quietly.
    """
    source = pack / "extras.csv"
    if not source.exists():
        return [], []

    rows: list[dict[str, str]] = []
    problems: list[str] = []
    with source.open(encoding="utf-8-sig", newline="") as handle:
        for number, row in enumerate(csv.DictReader(handle), start=2):
            name = (row.get("file") or "").strip()
            url = (row.get("url") or "").strip()
            if name.startswith("#") or (not name and not url):
                continue
            if not name or not url:
                problems.append(f"extras.csv line {number}: needs both 'file' and 'url'")
                continue
            if not (pack / name).is_file():
                problems.append(f"extras.csv line {number}: '{name}' is not in the pack")
                continue
            rows.append(
                {
                    "file": name,
                    "url": url,
                    "parent_page": (row.get("parent_page") or "").strip(),
                    "title": (row.get("title") or "").strip(),
                }
            )
    return rows, problems


def check_extra_domains(
    rows: list[dict[str, str]], allowlist_path: Path = APPROVED_SOURCES
) -> tuple[list[dict[str, str]], list[tuple[dict[str, str], str]]]:
    """Split extras into allowed and blocked, using the server's own allowlist.

    The check is delegated to `app.services.ingestion.web.allowlist` rather
    than reimplemented, so "approved" means here exactly what it means to the
    API that will be asked to register the source. A second implementation
    would be a second opinion, and the one that matters is the server's.

    Returns `(allowed, blocked)`. Nothing is approved by this function; it
    only reports what a person already approved in config/approved_sources.yaml.
    """
    if not rows:
        return [], []

    sys.path.insert(0, str(_ROOT / "apps" / "api"))
    from app.services.ingestion.web.allowlist import load_allowlist

    allowlist = load_allowlist(allowlist_path)

    allowed: list[dict[str, str]] = []
    blocked: list[tuple[dict[str, str], str]] = []
    for row in rows:
        decision = allowlist.check(row["url"])
        if decision.allowed:
            allowed.append(row)
        else:
            blocked.append((row, decision.reason))
    return allowed, blocked


def write_manifest(
    result: MatchResult,
    destination: Path,
    supply_reference: str,
    *,
    effective_dates: dict[str, str] | None = None,
    extras: list[dict[str, str]] | None = None,
) -> None:
    """Write the manifest import_corpus.py reads.

    Matched pages first, then any extras. `effective_date` comes only from
    `effective_dates.csv`; it is never derived from the inventory's
    `last_modified`, which is a sitemap hint rather than a date the bank
    stated.
    """
    dates = effective_dates or {}
    with destination.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["file", "url", "effective_date", "supply_reference"])
        for path, page in result.matched:
            writer.writerow([path.name, page.url, dates.get(path.name, ""), supply_reference])
        for extra in extras or []:
            writer.writerow(
                [extra["file"], extra["url"], dates.get(extra["file"], ""), supply_reference]
            )


def build_manifest(
    pack: Path,
    page_list: Path,
    supply_reference: str,
    *,
    allowlist_path: Path = APPROVED_SOURCES,
) -> MatchResult:
    """Match the pack and write its manifest. Returns what was found."""
    if not pack.is_dir():
        raise FileNotFoundError(f"{pack} does not exist. Create it and save the pages into it.")

    declared, problems = read_extras(pack)
    allowed, blocked = check_extra_domains(declared, allowlist_path)
    # A row naming a file that is not in the pack is blocked too, and keeping
    # both kinds in one list means one report covers everything that will not
    # be imported.
    blocked = [*blocked, *(({}, problem) for problem in problems)]

    base = match_files(
        pack, load_expected(page_list), declared_elsewhere=frozenset(r["file"] for r in declared)
    )
    result = MatchResult(
        matched=base.matched,
        rejected=base.rejected,
        missing=base.missing,
        extras=allowed,
        blocked=blocked,
    )
    write_manifest(
        result,
        pack / "manifest.csv",
        supply_reference,
        effective_dates=read_effective_dates(pack),
        extras=allowed,
    )
    return result


def _report(result: MatchResult, pack: Path) -> None:
    print(f"pack: {pack}")
    print(f"  matched   {len(result.matched)}")
    print(f"  extras    {len(result.extras)}")
    print(f"  rejected  {len(result.rejected)}")
    print(f"  blocked   {len(result.blocked)}")
    print(f"  missing   {len(result.missing)}")

    if result.rejected:
        print("\nNOT WRITTEN TO THE MANIFEST -- each of these needs a decision:")
        for path, reason in result.rejected:
            print(f"  {path.name}\n      {reason}")

    if result.blocked:
        print("\nEXTRAS LEFT OUT -- these need a decision before they can be imported:")
        for row, reason in result.blocked:
            name = row.get("file") or "(row)"
            print(f"  {name}\n      {reason}")
        print(
            "  An unapproved domain is not a configuration gap to work around. Add it to\n"
            f"  {APPROVED_SOURCES} only after a person has approved that domain, then rerun."
        )

    if result.missing:
        print(f"\nNo file supplied for {len(result.missing)} page(s):")
        for page in result.missing:
            print(f"  {page.filename}  <{page.url}>")
        print("  A short pack is fine. These pages simply will not be answerable.")

    rows = len(result.matched) + len(result.extras)
    if rows:
        print(f"\nWrote {pack / 'manifest.csv'} with {rows} row(s).")
        print("effective_date comes from effective_dates.csv and nowhere else -- fill in")
        print("only dates a document states in its own text. See the module docstring.")
    else:
        print("\nNothing matched, so the manifest has a header and no rows.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--pack", type=Path, default=_ROOT / "var" / "supplied" / "pack-01")
    parser.add_argument("--page-list", type=Path, default=PAGE_LIST)
    parser.add_argument("--supply-reference", default="PACK-01")
    parser.add_argument("--allowlist", type=Path, default=APPROVED_SOURCES)
    args = parser.parse_args(argv)

    try:
        result = build_manifest(
            args.pack, args.page_list, args.supply_reference, allowlist_path=args.allowlist
        )
    except (FileNotFoundError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    _report(result, args.pack)
    return 1 if result.rejected or result.blocked else 0


if __name__ == "__main__":
    raise SystemExit(main())

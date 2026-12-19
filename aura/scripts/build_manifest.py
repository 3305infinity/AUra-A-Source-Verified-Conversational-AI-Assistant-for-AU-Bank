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

``effective_date`` is always written blank
------------------------------------------
The inventory carries ``last_modified`` from the sitemap. That is a hint about
when a page changed, not a date the bank stated on the document, and AUra must
never present an inferred date as the source's own. Fill it in by hand for a
document that states one in its own text; otherwise leave it and the UI labels
it unavailable.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from dataclasses import dataclass
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

#: The order pages were issued in docs/PAGES_TO_SAVE.md. The NN prefix in a
#: filename is an index into this, so it is data, not decoration.
PAGE_LIST = _ROOT / "docs" / "PAGES_TO_SAVE.md"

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
    "Expected",
    "MatchResult",
    "build_manifest",
    "load_expected",
    "match_files",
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


def match_files(pack: Path, expected: list[Expected]) -> MatchResult:
    """Match every file in the pack against the issued list.

    Returns rather than raises: the operator wants the whole picture in one
    pass, not the first problem.
    """
    by_nn = {e.nn: e for e in expected}
    by_slug: dict[str, list[Expected]] = {}
    for e in expected:
        by_slug.setdefault(e.slug.lower(), []).append(e)

    matched: list[tuple[Path, Expected]] = []
    rejected: list[tuple[Path, str]] = []
    claimed: dict[str, Path] = {}

    for path in sorted(p for p in pack.iterdir() if p.is_file()):
        if path.name.lower() == "manifest.csv":
            continue
        if path.name.startswith("."):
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


def write_manifest(result: MatchResult, destination: Path, supply_reference: str) -> None:
    """Write the manifest import_corpus.py reads.

    Only matched files are written. `effective_date` is left blank for every
    row -- see the module docstring.
    """
    with destination.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["file", "url", "effective_date", "supply_reference"])
        for path, page in result.matched:
            writer.writerow([path.name, page.url, "", supply_reference])


def build_manifest(pack: Path, page_list: Path, supply_reference: str) -> MatchResult:
    """Match the pack and write its manifest. Returns what was found."""
    if not pack.is_dir():
        raise FileNotFoundError(f"{pack} does not exist. Create it and save the pages into it.")
    result = match_files(pack, load_expected(page_list))
    write_manifest(result, pack / "manifest.csv", supply_reference)
    return result


def _report(result: MatchResult, pack: Path) -> None:
    print(f"pack: {pack}")
    print(f"  matched   {len(result.matched)}")
    print(f"  rejected  {len(result.rejected)}")
    print(f"  missing   {len(result.missing)}")

    if result.rejected:
        print("\nNOT WRITTEN TO THE MANIFEST -- each of these needs a decision:")
        for path, reason in result.rejected:
            print(f"  {path.name}\n      {reason}")

    if result.missing:
        print(f"\nNo file supplied for {len(result.missing)} page(s):")
        for page in result.missing:
            print(f"  {page.filename}  <{page.url}>")
        print("  A short pack is fine. These pages simply will not be answerable.")

    if result.matched:
        print(f"\nWrote {pack / 'manifest.csv'} with {len(result.matched)} row(s).")
        print("effective_date is blank on every row by design -- fill in only dates a")
        print("document states in its own text. See the module docstring.")
    else:
        print("\nNothing matched, so the manifest has a header and no rows.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--pack", type=Path, default=_ROOT / "var" / "supplied" / "pack-01")
    parser.add_argument("--page-list", type=Path, default=PAGE_LIST)
    parser.add_argument("--supply-reference", default="PACK-01")
    args = parser.parse_args(argv)

    try:
        result = build_manifest(args.pack, args.page_list, args.supply_reference)
    except (FileNotFoundError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    _report(result, args.pack)
    return 1 if result.rejected else 0


if __name__ == "__main__":
    raise SystemExit(main())

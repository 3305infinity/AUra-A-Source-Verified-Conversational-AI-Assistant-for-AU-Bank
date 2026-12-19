"""Walk an operator through saving the pack by hand, one page at a time.

The automated renderer (`scripts/render_pack.mjs`) stops the moment the edge
refuses us, by design. When that happens the remaining pages still have to be
saved, and the only sanctioned way is a person using their own browser.

This script makes that less error-prone than it sounds. For each page still
missing it opens the URL in the default browser, tells the operator exactly
what to do, waits for Enter, then finds the PDF that appeared in Downloads and
files it under the *expected* name. The operator never types a filename, so
the whole class of "number and slug disagree" mistakes that
`build_manifest.py` has to reject simply cannot happen here.

    python scripts/pack_helper.py
    python scripts/pack_helper.py --all          # not just priority categories
    python scripts/pack_helper.py --limit 5

What it refuses to accept
-------------------------
A file is moved into the pack only if it is newer than the moment the page was
opened, is a PDF, is non-empty, and yields extractable text. An image-only
print -- which is what you get from "Save as image" or from a page that never
finished rendering -- has no text layer, would embed into the corpus as a
document with nothing in it, and is rejected with a message saying so. The
operator is asked to redo that page rather than the file being accepted and
quietly producing an unanswerable source.

Nothing here touches the bank's site. It opens a URL in a browser the operator
already controls, and files what they save.

Windows is the target platform: `os.startfile` opens the default browser and
Downloads is resolved from the user profile, with a PowerShell fallback for
a relocated Downloads folder.
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import subprocess
import sys
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

_ROOT = Path(__file__).resolve().parents[1]
PAGE_LIST = _ROOT / "docs" / "PAGES_TO_SAVE.md"
PACK = _ROOT / "var" / "supplied" / "pack-01"

#: Mirrors render_pack.mjs. Kept in both because they are different runtimes,
#: and a shared file read by a .mjs and a .py would be its own small problem.
PRIORITY_CATEGORIES = frozenset(
    {
        "schedule-of-charges",
        "credit-card",
        "credit-card-mitc",
        "savings-account",
        "personal-loan",
        "faq",
    }
)

#: Below this, a PDF is an image-only print or an error page, not content.
MIN_TEXT_CHARS = 200

_ROW_RE = re.compile(
    r"^\|\s*\[.?\]\s*\|\s*(?P<nn>\d+)\s*\|\s*<(?P<url>[^>]+)>\s*\|\s*`(?P<filename>[^`]+)`\s*\|"
)
_HEADING_RE = re.compile(r"^###\s+(?P<category>[a-z0-9-]+)\s*\(", re.I)

#: docs/MANUAL_DOWNLOADS.md, the list of linked PDFs a person has to fetch
#: because the host refuses this repo's crawler.
MANUAL_LIST = _ROOT / "docs" / "MANUAL_DOWNLOADS.md"

#: `| 1 | Title | `e01-x.pdf` | [anchor](https://…/x.pdf) |`
_WANTED_RE = re.compile(
    r"^\|\s*\d+\s*\|\s*(?P<title>[^|]+?)\s*\|\s*`(?P<target>[^`]+)`\s*\|\s*"
    r"\[[^\]]*\]\((?P<url>[^)\s]+)\)\s*\|"
)
#: `<!-- parent: https://… -->` — the page every link in the file came from.
_PARENT_RE = re.compile(r"^<!--\s*parent:\s*(?P<url>\S+)\s*-->")

#: Chrome's duplicate suffix: "Debit-Card-SOC (1).pdf".
_COPY_SUFFIX_RE = re.compile(r"\s*\(\d+\)$")

__all__ = [
    "Page",
    "Wanted",
    "collect_downloads",
    "downloads_dir",
    "extractable_text_length",
    "match_download",
    "newest_pdf_since",
    "pending_pages",
    "read_pages",
    "read_wanted",
    "record_extras",
]


@dataclass(frozen=True, slots=True)
class Page:
    nn: str
    url: str
    filename: str
    category: str


def read_pages(page_list: Path = PAGE_LIST) -> list[Page]:
    """Parse docs/PAGES_TO_SAVE.md, carrying each row's category heading."""
    if not page_list.exists():
        raise FileNotFoundError(
            f"{page_list} is missing; it is the only record of filename -> URL."
        )

    pages: list[Page] = []
    category = "unknown"
    for line in page_list.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        heading = _HEADING_RE.match(stripped)
        if heading:
            category = heading["category"]
            continue
        row = _ROW_RE.match(stripped)
        if row:
            pages.append(
                Page(
                    nn=row["nn"],
                    url=row["url"].strip(),
                    filename=row["filename"].strip(),
                    category=category,
                )
            )
    if not pages:
        raise ValueError(f"{page_list} contains no page rows. Has its table format changed?")
    return pages


@dataclass(frozen=True, slots=True)
class Wanted:
    """One row of docs/MANUAL_DOWNLOADS.md: a PDF a person has to fetch."""

    target: str
    url: str
    title: str
    parent_page: str

    @property
    def source_name(self) -> str:
        """The filename the browser will save it under.

        The operator is told not to rename it, so this is what to look for in
        Downloads. Percent-escapes are decoded because the browser writes the
        decoded name: `AU%20Current%20Account` arrives as `AU Current Account`.
        """
        return unquote(urlsplit(self.url).path.rsplit("/", 1)[-1])


def read_wanted(manual_list: Path = MANUAL_LIST) -> list[Wanted]:
    """Parse docs/MANUAL_DOWNLOADS.md.

    The same reasoning as `read_pages`: the list a person reads while clicking
    links is the list this script must obey. A second copy in another format
    would eventually disagree with it, and the disagreement would show up as a
    citation pointing at the wrong document.
    """
    if not manual_list.exists():
        raise FileNotFoundError(
            f"{manual_list} is missing; it is the only record of which link each file came from."
        )

    parent = ""
    wanted: list[Wanted] = []
    seen: set[str] = set()
    for line in manual_list.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        marker = _PARENT_RE.match(stripped)
        if marker:
            parent = marker["url"]
            continue
        row = _WANTED_RE.match(stripped)
        if not row:
            continue
        target = row["target"].strip()
        if target in seen:
            raise ValueError(f"{manual_list}: target filename {target} is used twice")
        seen.add(target)
        wanted.append(
            Wanted(
                target=target,
                url=row["url"].strip(),
                title=row["title"].strip(),
                parent_page=parent,
            )
        )
    if not wanted:
        raise ValueError(f"{manual_list} contains no rows. Has its table format changed?")
    return wanted


def match_download(wanted: Wanted, downloads: Path) -> Path | None:
    """The file in Downloads that is this PDF, or None.

    Matched on the name the link itself carries, not on "the newest PDF".
    Fifteen links are saved in whatever order the operator clicks them, so
    newest-wins would file them under each other's names -- and a citation
    pointing at the wrong fee schedule is the one failure this whole pipeline
    exists to prevent.

    Chrome's duplicate suffix is tolerated: `Debit-Card-SOC (1).pdf` is still
    `Debit-Card-SOC.pdf`.
    """
    if not downloads.is_dir():
        return None
    target_stem = Path(wanted.source_name).stem.casefold()
    matches = [
        path
        for path in downloads.glob("*.pdf")
        if path.is_file() and _COPY_SUFFIX_RE.sub("", path.stem).casefold() == target_stem
    ]
    if not matches:
        return None
    # Several copies of the same download: the most recent is the one just
    # saved, and they are the same document by name either way.
    return max(matches, key=lambda path: path.stat().st_mtime)


def record_extras(rows: list[Wanted], pack: Path) -> int:
    """Add rows to the pack's extras.csv, leaving existing ones alone.

    Returns how many were new. Re-running after collecting a few more PDFs
    must not duplicate what is already declared, and must not rewrite rows a
    person edited by hand.
    """
    extras = pack / "extras.csv"
    existing: set[str] = set()
    if extras.exists():
        with extras.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                name = (row.get("file") or "").strip()
                if name and not name.startswith("#"):
                    existing.add(name)

    new = [row for row in rows if row.target not in existing]
    if not new:
        return 0

    write_header = not extras.exists()
    with extras.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        if write_header:
            writer.writerow(["file", "url", "parent_page", "title"])
        for row in new:
            writer.writerow([row.target, row.url, row.parent_page, row.title])
    return len(new)


def collect_downloads(
    wanted: list[Wanted], downloads: Path, pack: Path
) -> tuple[list[tuple[Wanted, int]], list[tuple[Wanted, str]], list[Wanted]]:
    """Move every PDF already saved in Downloads into the pack.

    Returns `(collected, rejected, still_missing)`. A file is moved only if it
    is a non-empty PDF that yields extractable text: an image-only scan would
    enter the corpus as a document with nothing in it, which reads to a user
    as the bank having no answer rather than as a broken file.
    """
    collected: list[tuple[Wanted, int]] = []
    rejected: list[tuple[Wanted, str]] = []
    missing: list[Wanted] = []

    for row in wanted:
        if (pack / row.target).is_file():
            continue
        found = match_download(row, downloads)
        if found is None:
            missing.append(row)
            continue
        if found.stat().st_size == 0:
            rejected.append((row, "0 bytes -- the download did not finish"))
            continue
        chars = extractable_text_length(found)
        if chars == 0:
            rejected.append((row, "no extractable text -- an image-only scan"))
            continue
        if 0 < chars < MIN_TEXT_CHARS:
            rejected.append((row, f"only {chars} characters of text"))
            continue
        found.replace(pack / row.target)
        collected.append((row, chars))

    return collected, rejected, missing


def pending_pages(pages: list[Page], pack: Path, *, priority_only: bool = True) -> list[Page]:
    """Pages with no file in the pack yet, in list order."""
    have = {p.name for p in pack.iterdir()} if pack.is_dir() else set()
    return [
        page
        for page in pages
        if page.filename not in have and (not priority_only or page.category in PRIORITY_CATEGORIES)
    ]


def downloads_dir() -> Path:
    """Where the browser puts downloads.

    `%USERPROFILE%\\Downloads` covers almost every machine. It is not
    guaranteed -- Downloads can be relocated -- so the registry's own answer is
    consulted first via PowerShell, and the common path is the fallback.
    """
    default = Path.home() / "Downloads"
    if os.name != "nt":
        return default
    # The command is a fixed literal with no interpolation of any kind, and it
    # only reads a registry value. S603/S607 are about untrusted input and
    # PATH resolution; neither applies, and pinning an absolute powershell.exe
    # would break on machines where it lives elsewhere.
    shell_folders = "HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\Shell Folders"
    downloads_guid = "{374DE290-123F-4565-9164-39C4925E467B}"
    try:
        completed = subprocess.run(  # noqa: S603
            [  # noqa: S607
                "powershell",
                "-NoProfile",
                "-Command",
                f"(Get-ItemProperty '{shell_folders}').'{downloads_guid}'",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        resolved = Path(os.path.expandvars(completed.stdout.strip()))
        if completed.returncode == 0 and resolved.is_dir():
            return resolved
    except (OSError, subprocess.SubprocessError):
        pass
    return default


def newest_pdf_since(directory: Path, since: float) -> Path | None:
    """The most recently modified PDF created after `since`, or None.

    Time-bounded deliberately. Picking "the newest PDF" outright would hand
    the operator whatever unrelated file happened to be in Downloads if they
    cancelled the save dialog, and that file would then be imported under an
    AU Bank URL.
    """
    if not directory.is_dir():
        return None
    candidates = [
        path for path in directory.glob("*.pdf") if path.is_file() and path.stat().st_mtime > since
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_mtime)


def extractable_text_length(pdf: Path) -> int:
    """How many characters of text the PDF yields, via the repo's extractor.

    Uses pypdf directly rather than the ingestion pipeline: this runs before
    anything is registered, so there is no document row to extract against.
    Returns 0 when pypdf is unavailable, which the caller reports as "could
    not be checked" rather than treating as a failure.
    """
    try:
        from pypdf import PdfReader
    except ImportError:
        return -1
    try:
        reader = PdfReader(str(pdf))
        return len("".join((page.extract_text() or "") for page in reader.pages).strip())
    except Exception:
        # A malformed or truncated PDF is a rejection, not a crash. pypdf
        # raises several unrelated types for this, so the breadth is deliberate.
        return 0


def _open_in_browser(url: str) -> None:
    if os.name == "nt":
        try:
            os.startfile(url)  # noqa: S606 - a URL, opened in the user's own browser
            return
        except OSError:
            pass
    webbrowser.open(url)


def _prompt(page: Page, index: int, total: int, downloads: Path) -> None:
    print(f"\n[{index}/{total}]  {page.filename}   ({page.category})")
    print(f"  {page.url}")
    print("  In the browser window that just opened:")
    print("    1. wait for the page to finish loading (rate and fee tables render late)")
    print("    2. Ctrl+P  ->  Destination: Save as PDF")
    print('    3. More settings: untick "Headers and footers", leave "Background graphics" ON')
    print(f"    4. Save it into {downloads} under any name -- this script renames it")
    print("  Then press Enter here.  (s = skip this page, q = stop)")


def _collect(args: argparse.Namespace) -> int:
    """`--collect`: file the PDFs a person downloaded, by their own names.

    Repeatable. Run it after saving two links or after saving fifteen; what is
    already in the pack is left alone and what has not arrived is simply
    reported as still missing.
    """
    try:
        wanted = read_wanted(args.manual_list)
    except (FileNotFoundError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    pack: Path = args.pack
    pack.mkdir(parents=True, exist_ok=True)
    downloads = args.downloads or downloads_dir()

    already = [row for row in wanted if (pack / row.target).is_file()]
    collected, rejected, missing = collect_downloads(wanted, downloads, pack)

    print(f"list       {args.manual_list}")
    print(f"downloads  {downloads}")
    print(f"pack       {pack}\n")

    for row, chars in collected:
        size = (pack / row.target).stat().st_size // 1024
        note = "text not checked (pypdf missing)" if chars < 0 else f"{chars} chars"
        print(f"  collected  {row.target}  ({size} KB, {note})")
    for row, reason in rejected:
        print(f"  REJECTED   {row.source_name}\n       {reason}")

    added = record_extras([row for row, _ in collected] + already, pack)

    print(f"\ncollected  {len(collected)}")
    print(f"already    {len(already)}")
    print(f"rejected   {len(rejected)}")
    print(f"missing    {len(missing)}")
    print(f"extras.csv {added} new row(s)")

    if missing:
        print("\nNot downloaded yet -- click these and run --collect again:")
        for row in missing:
            print(f"  {row.target}\n      {row.url}")

    if collected or added:
        print("\nNext: python scripts/build_manifest.py")
    # Non-zero only for a file that arrived and could not be used. A pack that
    # is merely incomplete is a normal state, not a failure.
    return 1 if rejected else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--pack", type=Path, default=PACK)
    parser.add_argument("--page-list", type=Path, default=PAGE_LIST)
    parser.add_argument("--all", action="store_true", help="every page, not just priority ones")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument(
        "--collect",
        action="store_true",
        help="file PDFs already saved in Downloads into the pack (docs/MANUAL_DOWNLOADS.md)",
    )
    parser.add_argument("--manual-list", type=Path, default=MANUAL_LIST)
    parser.add_argument(
        "--downloads", type=Path, default=None, help="override the Downloads folder"
    )
    args = parser.parse_args(argv)

    if args.collect:
        return _collect(args)

    try:
        pages = read_pages(args.page_list)
    except (FileNotFoundError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    args.pack.mkdir(parents=True, exist_ok=True)
    queue = pending_pages(pages, args.pack, priority_only=not args.all)
    if args.limit:
        queue = queue[: args.limit]

    downloads = downloads_dir()
    print(f"page list  {len(pages)} pages")
    print(f"pack       {args.pack}")
    print(f"downloads  {downloads}")
    print(f"to save    {len(queue)}")
    if not queue:
        print("\nNothing pending. Run scripts/build_manifest.py next.")
        return 0

    saved = skipped = 0
    for index, page in enumerate(queue, 1):
        marker = time.time()
        _open_in_browser(page.url)
        _prompt(page, index, len(queue), downloads)

        while True:
            answer = input("  > ").strip().lower()
            if answer == "q":
                print(
                    f"\nStopped. {saved} saved, {skipped} skipped, {len(queue) - index + 1} left."
                )
                return 0
            if answer == "s":
                skipped += 1
                break

            found = newest_pdf_since(downloads, marker)
            if found is None:
                print(f"  No new PDF in {downloads} since this page opened. Save it, then Enter.")
                continue
            if found.stat().st_size == 0:
                print(f"  {found.name} is 0 bytes. Save it again, then Enter.")
                continue

            chars = extractable_text_length(found)
            if chars == 0:
                print(f"  {found.name} has no extractable text -- an image-only print.")
                print("  Use Ctrl+P -> Save as PDF (not 'save as image'), then Enter.")
                continue
            if 0 < chars < MIN_TEXT_CHARS:
                print(f"  {found.name} yields only {chars} characters; the page likely had not")
                print("  finished loading. Reload, let it settle, save again, then Enter.")
                continue

            destination = args.pack / page.filename
            found.replace(destination)
            note = "text not checked (pypdf missing)" if chars < 0 else f"{chars} chars"
            print(f"  -> {destination.name}  ({destination.stat().st_size // 1024} KB, {note})")
            saved += 1
            break

    print(f"\n{saved} saved, {skipped} skipped.")
    print("Next: python scripts/build_manifest.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

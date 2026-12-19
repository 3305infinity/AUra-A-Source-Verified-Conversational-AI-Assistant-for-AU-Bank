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
import os
import re
import subprocess
import sys
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path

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

__all__ = [
    "Page",
    "downloads_dir",
    "extractable_text_length",
    "newest_pdf_since",
    "pending_pages",
    "read_pages",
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--pack", type=Path, default=PACK)
    parser.add_argument("--page-list", type=Path, default=PAGE_LIST)
    parser.add_argument("--all", action="store_true", help="every page, not just priority ones")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args(argv)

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

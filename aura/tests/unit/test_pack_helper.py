"""The hand-save helper must never file the wrong PDF under a real AU Bank URL.

Two failure modes matter more than the rest, and most of what follows is
about them:

* picking up an unrelated file that was already sitting in Downloads, and
* accepting an image-only print, which embeds as a document with no text and
  then answers nothing while looking like a real source.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from pack_helper import (  # noqa: E402
    MIN_TEXT_CHARS,
    Page,
    extractable_text_length,
    newest_pdf_since,
    pending_pages,
    read_pages,
)

PAGE_LIST_BODY = """\
# Pages to save

### schedule-of-charges (2)

| | # | URL | Target filename |
|---|---|---|---|
| [ ] | 01 | <https://www.au.bank.in/service-fee> | `01-service-fee.pdf` |
| [x] | 02 | <https://www.au.bank.in/fincare-service-fee> | `02-fincare.pdf` |

### interest-rates (1)

| | # | URL | Target filename |
|---|---|---|---|
| [ ] | 03 | <https://www.au.bank.in/interest-rates/mclr> | `03-mclr.pdf` |
"""


@pytest.fixture
def page_list(tmp_path: Path) -> Path:
    path = tmp_path / "PAGES_TO_SAVE.md"
    path.write_text(PAGE_LIST_BODY, encoding="utf-8")
    return path


@pytest.fixture
def pack(tmp_path: Path) -> Path:
    directory = tmp_path / "pack-01"
    directory.mkdir()
    return directory


class TestReadingTheList:
    def test_it_carries_the_category_heading_onto_each_row(self, page_list: Path) -> None:
        pages = read_pages(page_list)
        assert [(p.nn, p.category) for p in pages] == [
            ("01", "schedule-of-charges"),
            ("02", "schedule-of-charges"),
            ("03", "interest-rates"),
        ]

    def test_a_ticked_box_is_still_a_row(self, page_list: Path) -> None:
        assert any(p.nn == "02" for p in read_pages(page_list))

    def test_a_missing_list_says_what_it_was_for(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError, match="filename -> URL"):
            read_pages(tmp_path / "absent.md")

    def test_a_list_with_no_rows_is_an_error(self, tmp_path: Path) -> None:
        path = tmp_path / "empty.md"
        path.write_text("# Pages\n\nnothing\n", encoding="utf-8")
        with pytest.raises(ValueError, match="no page rows"):
            read_pages(path)

    def test_the_real_list_parses_with_categories(self) -> None:
        pages = read_pages()
        assert len(pages) == 50
        assert "unknown" not in {p.category for p in pages}


class TestDecidingWhatIsStillPending:
    def test_a_saved_page_is_not_offered_again(self, page_list: Path, pack: Path) -> None:
        (pack / "01-service-fee.pdf").write_bytes(b"x")
        pending = pending_pages(read_pages(page_list), pack, priority_only=False)
        assert [p.nn for p in pending] == ["02", "03"]

    def test_priority_filtering_leaves_other_categories_out(
        self, page_list: Path, pack: Path
    ) -> None:
        pending = pending_pages(read_pages(page_list), pack, priority_only=True)
        assert [p.nn for p in pending] == ["01", "02"]

    def test_without_the_filter_every_category_is_offered(
        self, page_list: Path, pack: Path
    ) -> None:
        pending = pending_pages(read_pages(page_list), pack, priority_only=False)
        assert [p.nn for p in pending] == ["01", "02", "03"]

    def test_a_pack_that_does_not_exist_yet_means_everything_is_pending(
        self, page_list: Path, tmp_path: Path
    ) -> None:
        pending = pending_pages(read_pages(page_list), tmp_path / "nope", priority_only=False)
        assert len(pending) == 3

    def test_order_follows_the_list_not_the_filesystem(self, page_list: Path, pack: Path) -> None:
        pending = pending_pages(read_pages(page_list), pack, priority_only=False)
        assert [p.nn for p in pending] == sorted(p.nn for p in pending)


class TestFindingWhatTheOperatorJustSaved:
    def test_it_finds_a_pdf_created_after_the_marker(self, tmp_path: Path) -> None:
        marker = time.time()
        time.sleep(0.01)
        fresh = tmp_path / "print.pdf"
        fresh.write_bytes(b"%PDF-1.4")
        assert newest_pdf_since(tmp_path, marker) == fresh

    def test_a_file_that_was_already_there_is_ignored(self, tmp_path: Path) -> None:
        stale = tmp_path / "ticket.pdf"
        stale.write_bytes(b"%PDF-1.4")
        # The operator's unrelated download, predating this page being opened.
        # Accepting it would file a train ticket under an AU Bank URL.
        marker = time.time() + 1
        assert newest_pdf_since(tmp_path, marker) is None

    def test_the_newest_wins_when_several_are_fresh(self, tmp_path: Path) -> None:
        marker = time.time()
        first = tmp_path / "a.pdf"
        first.write_bytes(b"%PDF")
        time.sleep(0.02)
        second = tmp_path / "b.pdf"
        second.write_bytes(b"%PDF")
        assert newest_pdf_since(tmp_path, marker) == second

    def test_non_pdfs_are_not_considered(self, tmp_path: Path) -> None:
        marker = time.time()
        time.sleep(0.01)
        (tmp_path / "page.html").write_text("<html></html>", encoding="utf-8")
        assert newest_pdf_since(tmp_path, marker) is None

    def test_a_missing_downloads_folder_is_not_a_crash(self, tmp_path: Path) -> None:
        assert newest_pdf_since(tmp_path / "absent", time.time()) is None


class TestCheckingThePdfIsActuallyReadable:
    def test_a_real_pdf_yields_its_text(self, tmp_path: Path) -> None:
        pytest.importorskip("pypdf")
        from pypdf import PdfWriter

        source = Path("var/supplied/pack-01/01-service-fee-schedule-of-charges.pdf")
        if not source.exists():
            pytest.skip("no rendered pack PDF on this machine to read")
        assert extractable_text_length(source) > MIN_TEXT_CHARS
        assert PdfWriter is not None  # the import is the point of the skip guard

    def test_an_empty_page_pdf_reports_no_text(self, tmp_path: Path) -> None:
        pytest.importorskip("pypdf")
        from pypdf import PdfWriter

        # Stands in for an image-only print: structurally a PDF, no text layer.
        blank = tmp_path / "blank.pdf"
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        with blank.open("wb") as handle:
            writer.write(handle)
        assert extractable_text_length(blank) == 0

    def test_a_file_that_is_not_a_pdf_is_rejected_not_raised(self, tmp_path: Path) -> None:
        broken = tmp_path / "broken.pdf"
        broken.write_text("this is not a pdf at all", encoding="utf-8")
        assert extractable_text_length(broken) == 0

    def test_a_truncated_pdf_is_rejected_not_raised(self, tmp_path: Path) -> None:
        truncated = tmp_path / "truncated.pdf"
        truncated.write_bytes(b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog")
        assert extractable_text_length(truncated) == 0

    def test_the_threshold_is_high_enough_to_catch_an_error_page(self) -> None:
        # A 403 or "page not found" body is tens of characters, not hundreds.
        assert MIN_TEXT_CHARS >= 200


class TestPageRecord:
    def test_it_carries_everything_needed_to_file_the_result(self) -> None:
        page = Page(nn="01", url="https://www.au.bank.in/x", filename="01-x.pdf", category="faq")
        assert (page.nn, page.filename, page.category) == ("01", "01-x.pdf", "faq")

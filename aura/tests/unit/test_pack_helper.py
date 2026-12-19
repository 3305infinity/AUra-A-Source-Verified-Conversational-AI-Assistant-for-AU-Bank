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
    collect_downloads,
    extractable_text_length,
    match_download,
    newest_pdf_since,
    pending_pages,
    read_pages,
    read_wanted,
    record_extras,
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


# --------------------------------------------------------------------------- #
# --collect: filing the PDFs a person downloaded by hand.
#
# The host refuses this repo's crawler, so the linked fee PDFs arrive through
# a browser. Fifteen files are saved in whatever order the links are clicked,
# which is why matching is by the link's own filename and never by "newest".
# --------------------------------------------------------------------------- #

_HOST = "https://www.au.bank.in/pdf"
MANUAL_BODY = "\n".join(
    [
        "# PDFs to download by hand",
        "",
        "<!-- parent: https://www.au.bank.in/service-fee -->",
        "",
        "| # | Document | Target filename | Link |",
        "|---|---|---|---|",
        f"| 1 | Savings charges | `e01-savings-soc.pdf` | [a]({_HOST}/consolidated-SOC-EN.pdf) |",
        f"| 2 | Debit card | `e02-debit-card-soc.pdf` | [b]({_HOST}/Debit-Card-SOC.pdf) |",
        f"| 3 | Current basic | `e03-current.pdf` | [c]({_HOST}/AU%20Current%20Basic.pdf) |",
        "",
    ]
)


@pytest.fixture
def manual_list(tmp_path: Path) -> Path:
    path = tmp_path / "MANUAL_DOWNLOADS.md"
    path.write_text(MANUAL_BODY, encoding="utf-8")
    return path


@pytest.fixture
def downloads(tmp_path: Path) -> Path:
    directory = tmp_path / "Downloads"
    directory.mkdir()
    return directory


def a_real_pdf(path: Path, text: str = "Service fee schedule. " * 40) -> Path:
    """A PDF with a genuine text layer, written by hand.

    Built from raw PDF syntax rather than with a generator library so the test
    adds no dependency the application does not have. It is a real text layer:
    pypdf extracts it, which is exactly what the helper checks for.
    """
    lines = [text[i : i + 80] for i in range(0, len(text), 80)]
    stream = "BT /F1 11 Tf 40 800 Td 13 TL\n"
    stream += "".join(f"({line.replace('(', '').replace(')', '')}) Tj T*\n" for line in lines)
    stream += "ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        "/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = "%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n"
    start = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n"
    out += "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n"
    path.write_bytes(out.encode("latin-1"))
    return path


class TestReadingTheManualList:
    def test_each_row_carries_its_link_and_target(self, manual_list: Path) -> None:
        wanted = read_wanted(manual_list)
        assert [w.target for w in wanted] == [
            "e01-savings-soc.pdf",
            "e02-debit-card-soc.pdf",
            "e03-current.pdf",
        ]
        assert wanted[1].url.endswith("Debit-Card-SOC.pdf")

    def test_the_parent_page_is_carried_onto_every_row(self, manual_list: Path) -> None:
        # It becomes the provenance recorded in extras.csv and in the approval.
        assert all(
            w.parent_page == "https://www.au.bank.in/service-fee" for w in read_wanted(manual_list)
        )

    def test_a_percent_escaped_link_resolves_to_the_saved_name(self, manual_list: Path) -> None:
        # The browser writes the decoded name; matching on the escaped one
        # would never find the file.
        assert read_wanted(manual_list)[2].source_name == "AU Current Basic.pdf"

    def test_a_duplicate_target_is_an_error_not_a_silent_overwrite(self, tmp_path: Path) -> None:
        path = tmp_path / "dup.md"
        path.write_text(
            MANUAL_BODY + "| 4 | Again | `e01-savings-soc.pdf` | [x](https://x.invalid/y.pdf) |\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="used twice"):
            read_wanted(path)

    def test_a_missing_list_says_what_it_was_for(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError, match="which link each file came from"):
            read_wanted(tmp_path / "absent.md")

    def test_the_real_list_parses(self) -> None:
        wanted = read_wanted()
        assert len(wanted) == 15
        assert all(w.url.startswith("https://www.au.bank.in/") for w in wanted)
        assert all(w.parent_page for w in wanted)


class TestMatchingADownload:
    def test_it_matches_on_the_links_own_filename(self, manual_list: Path, downloads: Path) -> None:
        wanted = read_wanted(manual_list)
        (downloads / "Debit-Card-SOC.pdf").write_bytes(b"%PDF-1.4 ")
        assert match_download(wanted[1], downloads) is not None
        assert match_download(wanted[0], downloads) is None

    def test_chromes_duplicate_suffix_is_still_the_same_document(
        self, manual_list: Path, downloads: Path
    ) -> None:
        wanted = read_wanted(manual_list)
        (downloads / "Debit-Card-SOC (1).pdf").write_bytes(b"%PDF-1.4 ")
        found = match_download(wanted[1], downloads)
        assert found is not None and found.name == "Debit-Card-SOC (1).pdf"

    def test_an_unrelated_pdf_is_never_matched(self, manual_list: Path, downloads: Path) -> None:
        # The failure this whole helper exists to prevent: someone's ticket.pdf
        # filed under an AU Bank fee schedule's URL.
        (downloads / "ticket.pdf").write_bytes(b"%PDF-1.4 ")
        assert all(match_download(w, downloads) is None for w in read_wanted(manual_list))

    def test_newest_wins_is_not_how_this_works(self, manual_list: Path, downloads: Path) -> None:
        # Fifteen links clicked in any order: newest-wins would file each under
        # the wrong name. The newer, unrelated file must not be returned.
        wanted = read_wanted(manual_list)
        (downloads / "Debit-Card-SOC.pdf").write_bytes(b"%PDF-1.4 ")
        time.sleep(0.01)
        (downloads / "something-else.pdf").write_bytes(b"%PDF-1.4 ")
        found = match_download(wanted[1], downloads)
        assert found is not None and found.name == "Debit-Card-SOC.pdf"


class TestCollecting:
    def test_a_real_pdf_is_filed_under_its_target_name(
        self, manual_list: Path, downloads: Path, pack: Path
    ) -> None:
        a_real_pdf(downloads / "Debit-Card-SOC.pdf")
        collected, rejected, missing = collect_downloads(read_wanted(manual_list), downloads, pack)
        assert [w.target for w, _ in collected] == ["e02-debit-card-soc.pdf"]
        assert (pack / "e02-debit-card-soc.pdf").is_file()
        assert rejected == []
        assert len(missing) == 2

    def test_an_image_only_scan_is_rejected_not_imported(
        self, manual_list: Path, downloads: Path, pack: Path
    ) -> None:
        pytest.importorskip("pypdf")
        from pypdf import PdfWriter

        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        with (downloads / "Debit-Card-SOC.pdf").open("wb") as handle:
            writer.write(handle)

        collected, rejected, _ = collect_downloads(read_wanted(manual_list), downloads, pack)
        assert collected == []
        assert "image-only" in rejected[0][1]
        assert not (pack / "e02-debit-card-soc.pdf").exists()

    def test_an_unfinished_download_is_rejected(
        self, manual_list: Path, downloads: Path, pack: Path
    ) -> None:
        (downloads / "Debit-Card-SOC.pdf").write_bytes(b"")
        collected, rejected, _ = collect_downloads(read_wanted(manual_list), downloads, pack)
        assert collected == []
        assert "0 bytes" in rejected[0][1]

    def test_a_file_already_in_the_pack_is_left_alone(
        self, manual_list: Path, downloads: Path, pack: Path
    ) -> None:
        (pack / "e02-debit-card-soc.pdf").write_bytes(b"%PDF-1.4 already here")
        a_real_pdf(downloads / "Debit-Card-SOC.pdf")
        collected, _, missing = collect_downloads(read_wanted(manual_list), downloads, pack)
        assert collected == []
        assert (pack / "e02-debit-card-soc.pdf").read_bytes().endswith(b"already here")
        assert [w.target for w in missing] == ["e01-savings-soc.pdf", "e03-current.pdf"]


class TestRecordingExtras:
    def test_it_writes_the_pdfs_own_url_as_the_citation(
        self, manual_list: Path, pack: Path
    ) -> None:
        import csv

        wanted = read_wanted(manual_list)
        assert record_extras([wanted[1]], pack) == 1
        rows = list(csv.DictReader((pack / "extras.csv").open(encoding="utf-8")))
        assert rows[0]["file"] == "e02-debit-card-soc.pdf"
        assert rows[0]["url"] == f"{_HOST}/Debit-Card-SOC.pdf"
        assert rows[0]["parent_page"] == "https://www.au.bank.in/service-fee"

    def test_rerunning_does_not_duplicate_a_row(self, manual_list: Path, pack: Path) -> None:
        import csv

        wanted = read_wanted(manual_list)
        record_extras([wanted[1]], pack)
        assert record_extras([wanted[1]], pack) == 0
        rows = list(csv.DictReader((pack / "extras.csv").open(encoding="utf-8")))
        assert len(rows) == 1

    def test_a_row_a_person_edited_by_hand_is_not_rewritten(
        self, manual_list: Path, pack: Path
    ) -> None:
        (pack / "extras.csv").write_text(
            "file,url,parent_page,title\n"
            "e02-debit-card-soc.pdf,https://www.au.bank.in/corrected.pdf,,Corrected by hand\n",
            encoding="utf-8",
        )
        wanted = read_wanted(manual_list)
        assert record_extras([wanted[1]], pack) == 0
        assert "corrected.pdf" in (pack / "extras.csv").read_text(encoding="utf-8")

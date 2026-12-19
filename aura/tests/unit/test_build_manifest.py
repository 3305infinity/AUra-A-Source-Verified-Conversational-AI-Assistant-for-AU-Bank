"""The pack matcher must refuse to guess.

A wrong row in the manifest attaches a real AU Bank citation to the wrong
document. That is worse than a missing row: a missing row produces an
abstention, and a wrong row produces a confident citation to a page that does
not say it. So most of what follows checks that something is *rejected*.
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from build_manifest import (  # noqa: E402
    Expected,
    build_manifest,
    load_expected,
    match_files,
    write_manifest,
)

PAGE_LIST_BODY = """\
# Pages to save

| | # | URL | Target filename |
|---|---|---|---|
| [ ] | 01 | <https://www.au.bank.in/service-fee> | `01-service-fee.pdf` |
| [x] | 02 | <https://www.au.bank.in/personal-banking/savings-account> | `02-savings-hub.pdf` |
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


def touch(pack: Path, name: str, body: str = "x") -> Path:
    path = pack / name
    path.write_text(body, encoding="utf-8")
    return path


class TestReadingTheIssuedList:
    def test_it_reads_every_row(self, page_list: Path) -> None:
        expected = load_expected(page_list)
        assert [e.nn for e in expected] == ["01", "02", "03"]
        assert expected[0].url == "https://www.au.bank.in/service-fee"

    def test_a_ticked_checkbox_is_still_a_row(self, page_list: Path) -> None:
        # The operator ticks boxes as they go. That must not change parsing.
        assert any(e.nn == "02" for e in load_expected(page_list))

    def test_the_slug_drops_the_number_and_extension(self) -> None:
        assert Expected("07", "https://x/y", "07-cards-credit-card.pdf").slug == "cards-credit-card"

    def test_a_missing_list_says_what_it_was_for(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError, match="Phase A"):
            load_expected(tmp_path / "nope.md")

    def test_a_list_with_no_rows_is_an_error_not_an_empty_run(self, tmp_path: Path) -> None:
        path = tmp_path / "empty.md"
        path.write_text("# Pages to save\n\nnothing here\n", encoding="utf-8")
        with pytest.raises(ValueError, match="no page rows"):
            load_expected(path)

    def test_a_duplicated_number_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "dupe.md"
        path.write_text(
            PAGE_LIST_BODY + "| [ ] | 01 | <https://www.au.bank.in/other> | `01-other.pdf` |\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="number 01 is used twice"):
            load_expected(path)


class TestMatchingAFileToItsPage:
    def test_a_correctly_named_file_matches(self, pack: Path, page_list: Path) -> None:
        touch(pack, "01-service-fee.pdf")
        result = match_files(pack, load_expected(page_list))
        assert [p.name for p, _ in result.matched] == ["01-service-fee.pdf"]
        assert result.matched[0][1].url == "https://www.au.bank.in/service-fee"
        assert result.rejected == []

    def test_case_in_the_slug_does_not_matter(self, pack: Path, page_list: Path) -> None:
        touch(pack, "03-MCLR.pdf")
        result = match_files(pack, load_expected(page_list))
        assert len(result.matched) == 1

    @pytest.mark.parametrize(
        "name", ["01-service-fee.html", "01-service-fee.txt", "01-service-fee.md"]
    )
    def test_any_importable_extension_is_accepted(
        self, pack: Path, page_list: Path, name: str
    ) -> None:
        # The operator may download the bank's own HTML or PDF; both are fine.
        touch(pack, name)
        result = match_files(pack, load_expected(page_list))
        assert len(result.matched) == 1

    def test_pages_with_no_file_are_reported_but_are_not_failures(
        self, pack: Path, page_list: Path
    ) -> None:
        touch(pack, "01-service-fee.pdf")
        result = match_files(pack, load_expected(page_list))
        assert {e.nn for e in result.missing} == {"02", "03"}
        assert result.rejected == []

    def test_the_manifest_file_itself_is_skipped(self, pack: Path, page_list: Path) -> None:
        touch(pack, "manifest.csv", "file,url,effective_date,supply_reference\n")
        touch(pack, "01-service-fee.pdf")
        result = match_files(pack, load_expected(page_list))
        assert len(result.matched) == 1
        assert result.rejected == []

    def test_dotfiles_are_skipped(self, pack: Path, page_list: Path) -> None:
        touch(pack, ".DS_Store")
        result = match_files(pack, load_expected(page_list))
        assert result.rejected == []


class TestItRefusesToGuess:
    def test_a_number_and_slug_that_disagree_are_refused(self, pack: Path, page_list: Path) -> None:
        # The single most likely real mistake: right page, wrong number typed.
        # Both readings are plausible, so neither is chosen.
        path = touch(pack, "03-service-fee.pdf")
        result = match_files(pack, load_expected(page_list))
        assert result.matched == []
        assert result.rejected[0][0] == path
        assert "disagree" in result.rejected[0][1]

    def test_an_unknown_slug_with_a_known_number_is_refused(
        self, pack: Path, page_list: Path
    ) -> None:
        touch(pack, "01-something-else-entirely.pdf")
        result = match_files(pack, load_expected(page_list))
        assert result.matched == []
        assert "disagree" in result.rejected[0][1]

    def test_a_number_outside_the_list_is_refused(self, pack: Path, page_list: Path) -> None:
        touch(pack, "99-service-fee.pdf")
        result = match_files(pack, load_expected(page_list))
        assert result.matched == []
        assert "not in the list" in result.rejected[0][1]

    def test_a_file_matching_nothing_is_refused(self, pack: Path, page_list: Path) -> None:
        touch(pack, "88-unknown-page.pdf")
        result = match_files(pack, load_expected(page_list))
        assert result.matched == []
        assert "neither number" in result.rejected[0][1]

    def test_an_unnumbered_file_is_refused(self, pack: Path, page_list: Path) -> None:
        # A plain "service-fee.pdf" looks obvious to a human and is not
        # decidable here: the slug alone cannot prove which page was saved.
        touch(pack, "service-fee.pdf")
        result = match_files(pack, load_expected(page_list))
        assert result.matched == []
        assert "NN-slug.ext" in result.rejected[0][1]

    def test_two_files_claiming_one_page_do_not_silently_pick_one(
        self, pack: Path, page_list: Path
    ) -> None:
        touch(pack, "01-service-fee.pdf")
        touch(pack, "01-service-fee.html")
        result = match_files(pack, load_expected(page_list))
        assert len(result.matched) == 1
        assert len(result.rejected) == 1
        assert "already supplied by" in result.rejected[0][1]

    @pytest.mark.parametrize("name", ["01-service-fee.exe", "01-service-fee.zip", "01-service-fee"])
    def test_an_extension_the_api_would_refuse_is_reported_here(
        self, pack: Path, page_list: Path, name: str
    ) -> None:
        touch(pack, name)
        result = match_files(pack, load_expected(page_list))
        assert result.matched == []
        assert result.rejected

    def test_no_rejected_file_ever_reaches_the_manifest(self, pack: Path, page_list: Path) -> None:
        # The property that matters, asserted directly rather than inferred
        # from the individual cases above.
        for name in ["03-service-fee.pdf", "99-mclr.pdf", "service-fee.pdf", "01-service-fee.exe"]:
            touch(pack, name)
        touch(pack, "02-savings-hub.pdf")
        result = build_manifest(pack, page_list, "PACK-01")

        rows = list(csv.DictReader((pack / "manifest.csv").open(encoding="utf-8")))
        assert [r["file"] for r in rows] == ["02-savings-hub.pdf"]
        assert len(result.rejected) == 4


class TestTheManifestItWrites:
    def test_columns_match_what_import_corpus_reads(self, pack: Path, page_list: Path) -> None:
        touch(pack, "01-service-fee.pdf")
        build_manifest(pack, page_list, "PACK-01")
        with (pack / "manifest.csv").open(encoding="utf-8") as handle:
            assert next(csv.reader(handle)) == ["file", "url", "effective_date", "supply_reference"]

    def test_it_writes_the_filename_not_the_full_path(self, pack: Path, page_list: Path) -> None:
        # import_corpus.py resolves `file` relative to --pack.
        touch(pack, "01-service-fee.pdf")
        build_manifest(pack, page_list, "PACK-01")
        rows = list(csv.DictReader((pack / "manifest.csv").open(encoding="utf-8")))
        assert rows[0]["file"] == "01-service-fee.pdf"

    def test_the_url_is_the_one_the_page_list_issued(self, pack: Path, page_list: Path) -> None:
        touch(pack, "02-savings-hub.pdf")
        build_manifest(pack, page_list, "PACK-01")
        rows = list(csv.DictReader((pack / "manifest.csv").open(encoding="utf-8")))
        assert rows[0]["url"] == "https://www.au.bank.in/personal-banking/savings-account"

    def test_effective_date_is_always_blank(self, pack: Path, page_list: Path) -> None:
        # The inventory's last_modified is a sitemap hint, not a date the bank
        # stated. Writing it here would put an inferred date under a citation.
        for name in ["01-service-fee.pdf", "02-savings-hub.pdf", "03-mclr.pdf"]:
            touch(pack, name)
        build_manifest(pack, page_list, "PACK-01")
        rows = list(csv.DictReader((pack / "manifest.csv").open(encoding="utf-8")))
        assert [r["effective_date"] for r in rows] == ["", "", ""]

    def test_the_supply_reference_is_carried_through(self, pack: Path, page_list: Path) -> None:
        touch(pack, "01-service-fee.pdf")
        build_manifest(pack, page_list, "PACK-07")
        rows = list(csv.DictReader((pack / "manifest.csv").open(encoding="utf-8")))
        assert rows[0]["supply_reference"] == "PACK-07"

    def test_an_empty_pack_writes_a_header_and_no_rows(self, pack: Path, page_list: Path) -> None:
        result = build_manifest(pack, page_list, "PACK-01")
        assert result.matched == []
        assert list(csv.DictReader((pack / "manifest.csv").open(encoding="utf-8"))) == []

    def test_rows_come_out_in_page_order(self, pack: Path, page_list: Path) -> None:
        for name in ["03-mclr.pdf", "01-service-fee.pdf", "02-savings-hub.pdf"]:
            touch(pack, name)
        build_manifest(pack, page_list, "PACK-01")
        rows = list(csv.DictReader((pack / "manifest.csv").open(encoding="utf-8")))
        assert [r["file"][:2] for r in rows] == ["01", "02", "03"]

    def test_rerunning_replaces_rather_than_appends(self, pack: Path, page_list: Path) -> None:
        touch(pack, "01-service-fee.pdf")
        build_manifest(pack, page_list, "PACK-01")
        build_manifest(pack, page_list, "PACK-01")
        rows = list(csv.DictReader((pack / "manifest.csv").open(encoding="utf-8")))
        assert len(rows) == 1

    def test_a_missing_pack_directory_says_so(self, tmp_path: Path, page_list: Path) -> None:
        with pytest.raises(FileNotFoundError, match="does not exist"):
            build_manifest(tmp_path / "absent", page_list, "PACK-01")


class TestTheRealPageList:
    """The file generated in Phase A has to parse with this script."""

    def test_it_parses_and_holds_fifty_unique_pages(self) -> None:
        expected = load_expected()
        assert len(expected) == 50
        assert len({e.url for e in expected}) == 50
        assert len({e.filename for e in expected}) == 50

    def test_every_url_is_on_the_bank_s_own_host(self) -> None:
        for page in load_expected():
            assert page.url.startswith("https://www.au.bank.in/"), page.url

    def test_every_issued_filename_matches_its_own_rule(self, tmp_path: Path) -> None:
        # If a generated filename could not be matched back, the pack would be
        # unimportable no matter what the operator did.
        pack = tmp_path / "pack"
        pack.mkdir()
        expected = load_expected()
        for page in expected:
            (pack / page.filename).write_text("x", encoding="utf-8")
        result = match_files(pack, expected)
        assert len(result.matched) == 50
        assert result.rejected == []
        assert result.missing == []


class TestWriteManifestDirectly:
    def test_it_only_writes_matched_rows(self, tmp_path: Path) -> None:
        from build_manifest import MatchResult

        page = Expected("01", "https://www.au.bank.in/service-fee", "01-service-fee.pdf")
        result = MatchResult(
            matched=[(tmp_path / "01-service-fee.pdf", page)],
            rejected=[(tmp_path / "bad.pdf", "nope")],
            missing=[Expected("02", "https://www.au.bank.in/x", "02-x.pdf")],
        )
        destination = tmp_path / "manifest.csv"
        write_manifest(result, destination, "PACK-01")
        rows = list(csv.DictReader(destination.open(encoding="utf-8")))
        assert [r["file"] for r in rows] == ["01-service-fee.pdf"]

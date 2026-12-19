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

    def test_effective_date_is_blank_unless_the_side_file_states_one(
        self, pack: Path, page_list: Path
    ) -> None:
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


# --------------------------------------------------------------------------- #
# effective_dates.csv
#
# A date typed straight into manifest.csv was blanked the next time this script
# ran, because the manifest is rewritten from scratch. That is a silent loss:
# the citation then shows no date for a document that states one in its own
# text. The side file is the fix, and these tests are the regression.
# --------------------------------------------------------------------------- #


def write_dates(pack: Path, body: str) -> None:
    (pack / "effective_dates.csv").write_text(body, encoding="utf-8")


class TestTheEffectiveDateSideFile:
    def test_a_stated_date_reaches_the_manifest(self, pack: Path, page_list: Path) -> None:
        touch(pack, "01-service-fee.pdf")
        write_dates(pack, "file,effective_date\n01-service-fee.pdf,2026-04-05\n")
        build_manifest(pack, page_list, "PACK-01")
        rows = list(csv.DictReader((pack / "manifest.csv").open(encoding="utf-8")))
        assert rows[0]["effective_date"] == "2026-04-05"

    def test_rerunning_does_not_blank_it(self, pack: Path, page_list: Path) -> None:
        # The bug this file exists for.
        touch(pack, "01-service-fee.pdf")
        write_dates(pack, "file,effective_date\n01-service-fee.pdf,2026-04-05\n")
        build_manifest(pack, page_list, "PACK-01")
        build_manifest(pack, page_list, "PACK-01")
        rows = list(csv.DictReader((pack / "manifest.csv").open(encoding="utf-8")))
        assert rows[0]["effective_date"] == "2026-04-05"

    def test_a_file_with_no_row_stays_blank(self, pack: Path, page_list: Path) -> None:
        # Not an error. A document that states no date must show none, rather
        # than borrowing one from a document that does.
        touch(pack, "01-service-fee.pdf")
        touch(pack, "02-savings-hub.pdf")
        write_dates(pack, "file,effective_date\n01-service-fee.pdf,2026-04-05\n")
        build_manifest(pack, page_list, "PACK-01")
        rows = list(csv.DictReader((pack / "manifest.csv").open(encoding="utf-8")))
        assert {r["file"]: r["effective_date"] for r in rows} == {
            "01-service-fee.pdf": "2026-04-05",
            "02-savings-hub.pdf": "",
        }

    def test_a_blank_value_is_not_a_date(self, pack: Path, page_list: Path) -> None:
        touch(pack, "01-service-fee.pdf")
        write_dates(pack, "file,effective_date\n01-service-fee.pdf,   \n")
        build_manifest(pack, page_list, "PACK-01")
        rows = list(csv.DictReader((pack / "manifest.csv").open(encoding="utf-8")))
        assert rows[0]["effective_date"] == ""

    def test_a_comment_recording_the_quote_is_not_read_as_a_file(
        self, pack: Path, page_list: Path
    ) -> None:
        # The side file carries the sentence each date was read from, so the
        # claim can be checked without reopening the PDF.
        touch(pack, "01-service-fee.pdf")
        write_dates(
            pack,
            "file,effective_date\n"
            '# 01: "W.e.f 5th Apr 2026, the service fees have been revised."\n'
            "01-service-fee.pdf,2026-04-05\n",
        )
        build_manifest(pack, page_list, "PACK-01")
        rows = list(csv.DictReader((pack / "manifest.csv").open(encoding="utf-8")))
        assert [(r["file"], r["effective_date"]) for r in rows] == [
            ("01-service-fee.pdf", "2026-04-05")
        ]

    def test_the_side_file_is_not_itself_matched_as_a_page(
        self, pack: Path, page_list: Path
    ) -> None:
        write_dates(pack, "file,effective_date\n")
        (pack / "extras.csv").write_text("file,url,parent_page,title\n", encoding="utf-8")
        result = build_manifest(pack, page_list, "PACK-01")
        assert result.rejected == []


# --------------------------------------------------------------------------- #
# extras.csv
#
# Several fee pages carry no figures and link to a PDF that does. Those PDF
# URLs are not in the issued page list, so they are declared by hand -- and the
# domain they are on has to already be approved by a person.
# --------------------------------------------------------------------------- #

ALLOWLIST_BODY = """\
approved_sources:
  - domain: www.au.bank.in
    include_subdomains: false
"""

EXTRA_URL = "https://www.au.bank.in/documents/schedule-of-charges.pdf"
OFF_DOMAIN_URL = "https://cdn.example-assets.net/au/schedule-of-charges.pdf"


@pytest.fixture
def allowlist(tmp_path: Path) -> Path:
    path = tmp_path / "approved_sources.yaml"
    path.write_text(ALLOWLIST_BODY, encoding="utf-8")
    return path


def write_extras(pack: Path, body: str) -> None:
    (pack / "extras.csv").write_text(body, encoding="utf-8")


class TestExtraPdfsDeclaredByHand:
    def test_an_approved_extra_is_written_with_its_own_url(
        self, pack: Path, page_list: Path, allowlist: Path
    ) -> None:
        # The citation must point at the PDF, not at the page that linked it.
        touch(pack, "sa-schedule-of-charges.pdf")
        write_extras(
            pack,
            "file,url,parent_page,title\n"
            f"sa-schedule-of-charges.pdf,{EXTRA_URL},"
            "https://www.au.bank.in/service-fee,Savings Account charges\n",
        )
        result = build_manifest(pack, page_list, "PACK-01", allowlist_path=allowlist)
        rows = list(csv.DictReader((pack / "manifest.csv").open(encoding="utf-8")))
        assert [(r["file"], r["url"]) for r in rows] == [("sa-schedule-of-charges.pdf", EXTRA_URL)]
        assert result.blocked == []

    def test_an_extra_is_not_also_reported_as_an_unmatched_file(
        self, pack: Path, page_list: Path, allowlist: Path
    ) -> None:
        # It has no NN prefix by design. Rejecting it would be noise that hides
        # a real mistake in the same report.
        touch(pack, "sa-schedule-of-charges.pdf")
        write_extras(
            pack, f"file,url,parent_page,title\nsa-schedule-of-charges.pdf,{EXTRA_URL},,\n"
        )
        result = build_manifest(pack, page_list, "PACK-01", allowlist_path=allowlist)
        assert result.rejected == []

    def test_an_unapproved_domain_is_blocked_and_never_written(
        self, pack: Path, page_list: Path, allowlist: Path
    ) -> None:
        touch(pack, "off-domain.pdf")
        write_extras(pack, f"file,url,parent_page,title\noff-domain.pdf,{OFF_DOMAIN_URL},,\n")
        result = build_manifest(pack, page_list, "PACK-01", allowlist_path=allowlist)
        assert list(csv.DictReader((pack / "manifest.csv").open(encoding="utf-8"))) == []
        assert len(result.blocked) == 1
        assert "not on the approved-source allowlist" in result.blocked[0][1]

    def test_a_subdomain_is_not_approved_by_its_parent(
        self, pack: Path, page_list: Path, allowlist: Path
    ) -> None:
        # include_subdomains is false in the real allowlist. An asset host like
        # assets.au.bank.in is a new domain and needs its own decision.
        touch(pack, "asset.pdf")
        write_extras(
            pack,
            "file,url,parent_page,title\n"
            "asset.pdf,https://assets.au.bank.in/docs/charges.pdf,,\n",
        )
        result = build_manifest(pack, page_list, "PACK-01", allowlist_path=allowlist)
        assert len(result.blocked) == 1
        assert result.extras == []

    def test_an_empty_allowlist_blocks_everything(
        self, pack: Path, page_list: Path, tmp_path: Path
    ) -> None:
        # Fails closed: a missing allowlist must not read as "allow all".
        empty = tmp_path / "empty.yaml"
        empty.write_text("approved_sources: []\n", encoding="utf-8")
        touch(pack, "sa.pdf")
        write_extras(pack, f"file,url,parent_page,title\nsa.pdf,{EXTRA_URL},,\n")
        result = build_manifest(pack, page_list, "PACK-01", allowlist_path=empty)
        assert len(result.blocked) == 1
        assert result.extras == []

    def test_a_row_naming_a_file_that_is_not_there_is_reported(
        self, pack: Path, page_list: Path, allowlist: Path
    ) -> None:
        write_extras(pack, f"file,url,parent_page,title\nnot-saved.pdf,{EXTRA_URL},,\n")
        result = build_manifest(pack, page_list, "PACK-01", allowlist_path=allowlist)
        assert result.extras == []
        assert "not in the pack" in result.blocked[0][1]

    def test_a_row_without_a_url_is_reported_not_guessed(
        self, pack: Path, page_list: Path, allowlist: Path
    ) -> None:
        touch(pack, "sa.pdf")
        write_extras(pack, "file,url,parent_page,title\nsa.pdf,,https://www.au.bank.in/x,\n")
        result = build_manifest(pack, page_list, "PACK-01", allowlist_path=allowlist)
        assert result.extras == []
        assert "needs both" in result.blocked[0][1]

    def test_an_extra_takes_its_date_from_the_side_file_too(
        self, pack: Path, page_list: Path, allowlist: Path
    ) -> None:
        touch(pack, "sa.pdf")
        write_extras(pack, f"file,url,parent_page,title\nsa.pdf,{EXTRA_URL},,\n")
        write_dates(pack, "file,effective_date\nsa.pdf,2026-04-05\n")
        build_manifest(pack, page_list, "PACK-01", allowlist_path=allowlist)
        rows = list(csv.DictReader((pack / "manifest.csv").open(encoding="utf-8")))
        assert rows[0]["effective_date"] == "2026-04-05"

    def test_pages_and_extras_both_land_in_one_manifest(
        self, pack: Path, page_list: Path, allowlist: Path
    ) -> None:
        touch(pack, "01-service-fee.pdf")
        touch(pack, "sa.pdf")
        write_extras(pack, f"file,url,parent_page,title\nsa.pdf,{EXTRA_URL},,\n")
        build_manifest(pack, page_list, "PACK-01", allowlist_path=allowlist)
        rows = list(csv.DictReader((pack / "manifest.csv").open(encoding="utf-8")))
        assert [r["file"] for r in rows] == ["01-service-fee.pdf", "sa.pdf"]

    def test_a_blocked_extra_makes_the_command_exit_non_zero(
        self, pack: Path, page_list: Path, allowlist: Path
    ) -> None:
        # Otherwise a caller that only checks the exit status imports a pack
        # that is quietly missing the document holding the actual fees.
        from build_manifest import main

        touch(pack, "off-domain.pdf")
        write_extras(pack, f"file,url,parent_page,title\noff-domain.pdf,{OFF_DOMAIN_URL},,\n")
        status = main(
            [
                "--pack",
                str(pack),
                "--page-list",
                str(page_list),
                "--allowlist",
                str(allowlist),
            ]
        )
        assert status == 1

    def test_a_commented_row_is_skipped_not_reported_as_broken(
        self, pack: Path, page_list: Path, allowlist: Path
    ) -> None:
        touch(pack, "sa.pdf")
        write_extras(
            pack,
            "file,url,parent_page,title\n"
            "# saved 19 Dec from the service-fee page\n"
            f"sa.pdf,{EXTRA_URL},,\n",
        )
        result = build_manifest(pack, page_list, "PACK-01", allowlist_path=allowlist)
        assert len(result.extras) == 1
        assert result.blocked == []

    def test_no_extras_file_is_not_an_error(self, pack: Path, page_list: Path) -> None:
        touch(pack, "01-service-fee.pdf")
        result = build_manifest(pack, page_list, "PACK-01")
        assert result.extras == []
        assert result.blocked == []

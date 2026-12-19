"""Registering an extra PDF must not widen the allowlist to suit itself.

The script creates a source for a PDF that a fee page links to, so the citation
can point at the document holding the figures. The dangerous failure is not a
crash: it is a script that, finding a domain unapproved, registers it anyway.
Most of what follows checks that nothing is sent in that case.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest
import respx

_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import register_extras  # noqa: E402
from register_extras import Extra, approve, main, register, resolve_existing  # noqa: E402

BASE = "http://testserver"
HEADERS = {"X-Aura-Test-Secret": "s", "X-Aura-Test-Identity": "i", "X-Aura-Test-Issuer": "x"}

EXTRA_URL = "https://www.au.bank.in/documents/schedule-of-charges.pdf"
OFF_DOMAIN_URL = "https://cdn.example-assets.net/au/charges.pdf"

ALLOWLIST_BODY = """\
approved_sources:
  - domain: www.au.bank.in
    include_subdomains: false
"""


@pytest.fixture
def allowlist(tmp_path: Path) -> Path:
    path = tmp_path / "approved_sources.yaml"
    path.write_text(ALLOWLIST_BODY, encoding="utf-8")
    return path


@pytest.fixture
def pack(tmp_path: Path) -> Path:
    directory = tmp_path / "pack-01"
    directory.mkdir()
    return directory


def supply(pack: Path, name: str, url: str, *, title: str = "") -> None:
    (pack / name).write_bytes(b"%PDF-1.4 ")
    (pack / "extras.csv").write_text(
        f"file,url,parent_page,title\n{name},{url},https://www.au.bank.in/service-fee,{title}\n",
        encoding="utf-8",
    )


def an_extra(**overrides: str) -> Extra:
    fields = {
        "file": "sa-charges.pdf",
        "url": EXTRA_URL,
        "parent_page": "https://www.au.bank.in/service-fee",
        "title": "Savings Account schedule of charges",
    }
    fields.update(overrides)
    return Extra(**fields)  # type: ignore[arg-type]


class TestItRefusesAnUnapprovedDomain:
    def test_nothing_is_sent_at_all(
        self, pack: Path, allowlist: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # respx with no routes raises on any request, so an attempted call is
        # a failure rather than a silent pass.
        supply(pack, "off-domain.pdf", OFF_DOMAIN_URL)
        with respx.mock(base_url=BASE):
            status = main(["--pack", str(pack), "--allowlist", str(allowlist), "--base-url", BASE])
        assert status == 1
        assert "REFUSED" in capsys.readouterr().out

    def test_it_says_a_person_approves_a_domain(
        self, pack: Path, allowlist: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        supply(pack, "off-domain.pdf", OFF_DOMAIN_URL)
        main(["--pack", str(pack), "--allowlist", str(allowlist), "--base-url", BASE])
        assert "not by this script" in capsys.readouterr().out

    def test_one_bad_row_does_not_block_a_good_one(self, pack: Path, allowlist: Path) -> None:
        (pack / "good.pdf").write_bytes(b"%PDF-1.4 ")
        (pack / "off.pdf").write_bytes(b"%PDF-1.4 ")
        (pack / "extras.csv").write_text(
            "file,url,parent_page,title\n"
            f"good.pdf,{EXTRA_URL},,\n"
            f"off.pdf,{OFF_DOMAIN_URL},,\n",
            encoding="utf-8",
        )
        status = main(
            ["--pack", str(pack), "--allowlist", str(allowlist), "--base-url", BASE, "--dry-run"]
        )
        # Exit 1 because something was refused, but the good row was still
        # reported as importable rather than discarded with it.
        assert status == 1


class TestTheDryRun:
    def test_it_sends_nothing(self, pack: Path, allowlist: Path) -> None:
        supply(pack, "sa-charges.pdf", EXTRA_URL)
        with respx.mock(base_url=BASE):
            status = main(
                [
                    "--pack",
                    str(pack),
                    "--allowlist",
                    str(allowlist),
                    "--base-url",
                    BASE,
                    "--dry-run",
                ]
            )
        assert status == 0

    def test_it_names_the_url_each_file_will_be_cited_as(
        self, pack: Path, allowlist: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        supply(pack, "sa-charges.pdf", EXTRA_URL)
        main(["--pack", str(pack), "--allowlist", str(allowlist), "--base-url", BASE, "--dry-run"])
        assert EXTRA_URL in capsys.readouterr().out


class TestRegistering:
    def test_a_new_url_becomes_a_pdf_publication_source(self) -> None:
        with respx.mock(base_url=BASE) as mock:
            route = mock.post("/api/v1/sources").mock(
                return_value=httpx.Response(201, json={"id": "src-1"})
            )
            with httpx.Client(base_url=BASE) as client:
                extras = [an_extra()]
                register(client, HEADERS, extras)

        body = json.loads(route.calls.last.request.read())
        assert body["source_type"] == "pdf_publication"
        assert body["canonical_url"] == EXTRA_URL
        assert extras[0].source_id == "src-1"

    def test_the_operators_title_is_used(self) -> None:
        with respx.mock(base_url=BASE) as mock:
            route = mock.post("/api/v1/sources").mock(
                return_value=httpx.Response(201, json={"id": "src-1"})
            )
            with httpx.Client(base_url=BASE) as client:
                register(client, HEADERS, [an_extra()])
        assert "Savings Account schedule of charges" in route.calls.last.request.read().decode()

    def test_a_blank_title_falls_back_to_the_filename(self) -> None:
        # Not to an invented official-sounding name: the title is shown to
        # users beside the citation.
        with respx.mock(base_url=BASE) as mock:
            route = mock.post("/api/v1/sources").mock(
                return_value=httpx.Response(201, json={"id": "src-1"})
            )
            with httpx.Client(base_url=BASE) as client:
                register(client, HEADERS, [an_extra(title="")])
        assert "sa-charges.pdf" in route.calls.last.request.read().decode()

    def test_an_already_registered_url_is_resolved_not_duplicated(self) -> None:
        with respx.mock(base_url=BASE) as mock:
            create = mock.post("/api/v1/sources").mock(return_value=httpx.Response(409))
            mock.get("/api/v1/sources").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "items": [{"id": "src-9", "canonical_url": EXTRA_URL}],
                        "total": 1,
                        "limit": 100,
                    },
                )
            )
            with httpx.Client(base_url=BASE) as client:
                extras = [an_extra()]
                register(client, HEADERS, extras)
                resolve_existing(client, HEADERS, extras)

        assert create.call_count == 1
        assert extras[0].source_id == "src-9"

    def test_a_failure_is_recorded_rather_than_retried(self) -> None:
        with respx.mock(base_url=BASE) as mock:
            mock.post("/api/v1/sources").mock(return_value=httpx.Response(500, text="boom"))
            with httpx.Client(base_url=BASE) as client:
                extras = [an_extra()]
                register(client, HEADERS, extras)
        assert extras[0].outcome == "register_http_500"
        assert extras[0].source_id is None


class TestApproving:
    def test_crawling_stays_off(self) -> None:
        # The file arrives by hand through the import endpoint. Nothing should
        # go and fetch this URL on a schedule.
        with respx.mock(base_url=BASE) as mock:
            route = mock.post("/api/v1/admin/sources/src-1/approval").mock(
                return_value=httpx.Response(200, json={"id": "src-1"})
            )
            with httpx.Client(base_url=BASE) as client:
                approve(client, HEADERS, [an_extra(source_id="src-1")])
        body = json.loads(route.calls.last.request.read())
        assert body["crawl_enabled"] is False
        assert body["approval_status"] == "approved"

    def test_the_reason_records_which_page_linked_it(self) -> None:
        with respx.mock(base_url=BASE) as mock:
            route = mock.post("/api/v1/admin/sources/src-1/approval").mock(
                return_value=httpx.Response(200, json={"id": "src-1"})
            )
            with httpx.Client(base_url=BASE) as client:
                approve(client, HEADERS, [an_extra(source_id="src-1")])
        assert "Linked from https://www.au.bank.in/service-fee" in (
            route.calls.last.request.read().decode()
        )

    def test_a_server_side_allowlist_refusal_is_reported_not_worked_around(self) -> None:
        with respx.mock(base_url=BASE) as mock:
            mock.post("/api/v1/admin/sources/src-1/approval").mock(
                return_value=httpx.Response(
                    409, json={"error": {"message": "Domain is not on the allowlist."}}
                )
            )
            with httpx.Client(base_url=BASE) as client:
                extras = [an_extra(source_id="src-1")]
                approve(client, HEADERS, extras)
        assert extras[0].outcome == "refused_allowlist"
        assert "not on the allowlist" in extras[0].notes[0]

    def test_a_source_that_was_never_registered_is_not_approved(self) -> None:
        # No source_id, so there is nothing to approve. respx has no routes
        # here, so any request at all would fail this test.
        with respx.mock(base_url=BASE), httpx.Client(base_url=BASE) as client:
            approve(client, HEADERS, [an_extra()])


class TestTheWholeRun:
    def test_a_clean_run_registers_approves_and_exits_zero(
        self, pack: Path, allowlist: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(register_extras, "_headers", lambda: HEADERS)
        supply(pack, "sa-charges.pdf", EXTRA_URL, title="Savings charges")
        with respx.mock(base_url=BASE) as mock:
            mock.post("/api/v1/sources").mock(return_value=httpx.Response(201, json={"id": "s1"}))
            mock.post("/api/v1/admin/sources/s1/approval").mock(
                return_value=httpx.Response(200, json={"id": "s1"})
            )
            status = main(["--pack", str(pack), "--allowlist", str(allowlist), "--base-url", BASE])
        assert status == 0

    def test_an_unapproved_source_makes_the_run_fail(
        self, pack: Path, allowlist: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(register_extras, "_headers", lambda: HEADERS)
        supply(pack, "sa-charges.pdf", EXTRA_URL)
        with respx.mock(base_url=BASE) as mock:
            mock.post("/api/v1/sources").mock(return_value=httpx.Response(201, json={"id": "s1"}))
            mock.post("/api/v1/admin/sources/s1/approval").mock(
                return_value=httpx.Response(403, text="not an admin")
            )
            status = main(["--pack", str(pack), "--allowlist", str(allowlist), "--base-url", BASE])
        assert status == 1

    def test_no_extras_file_is_not_an_error(self, pack: Path, allowlist: Path) -> None:
        assert main(["--pack", str(pack), "--allowlist", str(allowlist), "--base-url", BASE]) == 0

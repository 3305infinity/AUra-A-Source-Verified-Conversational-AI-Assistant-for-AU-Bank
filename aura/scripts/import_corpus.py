"""Import a pack of officially supplied AU Bank documents.

This is the operator-side half of the supplied-corpus workflow. The bank hands
over a directory of PDFs, HTML exports or data files plus a manifest saying
which official page each one represents; this script walks the manifest and
calls `POST /api/v1/admin/sources/{id}/import` for each entry.

Everything goes through AUra's own HTTP API. Nothing writes to the database
directly, so the approval gate, the upload validation and the content-hash
deduplication all apply exactly as they would to any other caller. A file the
API would refuse in production is refused here, and the refusal is recorded.

Re-running is safe and expected. Content that matches the live version returns
`unchanged` and creates nothing, so a half-finished run can simply be repeated
rather than reconciled by hand.

Manifest format (CSV, header required)
--------------------------------------
    file,url,effective_date,supply_reference
    fees-and-charges.pdf,https://www.au.bank.in/fees-and-charges,2026-04-01,PACK-01
    savings-account.html,https://www.au.bank.in/savings-account,,PACK-01

* ``file``             path relative to the pack directory
* ``url``              canonical URL of the registered source it belongs to
* ``effective_date``   optional ISO date the content takes effect
* ``supply_reference`` optional operator reference, e.g. a ticket id

Usage
-----
    python scripts/import_corpus.py --pack var/supplied/2026-Q1 \\
        --manifest var/supplied/2026-Q1/manifest.csv \\
        --supplied-by "AU Bank digital team" --delivery-method pdf_package

    python scripts/import_corpus.py --pack ... --manifest ... --dry-run

A dry run resolves every manifest row against the registered sources and
reports what *would* happen, without uploading anything. Run it first: the
common failure is a URL in the manifest that was never registered or never
approved, and finding that out after half a pack is loaded is worse.
"""

from __future__ import annotations

import argparse
import csv
import mimetypes
import os
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import httpx

DEFAULT_BASE = "http://127.0.0.1:8000"

#: Extensions the import endpoint accepts, with the type to declare for each.
#: Declared explicitly rather than trusting `mimetypes`, whose answers vary by
#: machine — on Windows it reads the registry, so a developer with an odd file
#: association would send a type the server rejects.
CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".html": "text/html",
    ".htm": "text/html",
    ".csv": "text/csv",
    ".txt": "text/plain",
    ".md": "text/markdown",
}


@dataclass
class Entry:
    file: Path
    url: str
    effective_date: str
    supply_reference: str
    source_id: str | None = None
    outcome: str = ""
    notes: list[str] = field(default_factory=list)


def _headers() -> dict[str, str]:
    """Auth headers from the environment.

    Read from the environment rather than hard-coded so a secret never enters
    a tracked file or a shell history line in this repo. The identity must be
    listed in `AURA_ADMIN_SUBJECTS`; import is an administrator action.
    """
    secret = os.environ.get("AURA_TEST_SECRET")
    identity = os.environ.get("AURA_TEST_IDENTITY")
    issuer = os.environ.get("AURA_TEST_ISSUER")
    if not (secret and identity and issuer):
        raise SystemExit(
            "set AURA_TEST_SECRET, AURA_TEST_IDENTITY and AURA_TEST_ISSUER "
            "(these must match AURA_AUTH_TEST_OVERRIDE_SECRET and an entry in "
            "AURA_ADMIN_SUBJECTS)"
        )
    return {
        "X-Aura-Test-Secret": secret,
        "X-Aura-Test-Identity": identity,
        "X-Aura-Test-Issuer": issuer,
    }


def _load_manifest(manifest: Path, pack: Path) -> list[Entry]:
    entries: list[Entry] = []
    with manifest.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            name = (row.get("file") or "").strip()
            url = (row.get("url") or "").strip()
            # Blank rows and `#` comments are skipped so the shipped template
            # can be edited in place rather than stripped first.
            if not name or not url or name.startswith("#"):
                continue
            entries.append(
                Entry(
                    # `resolve` then containment-check: a manifest is a file
                    # from outside, and "../../etc/passwd" in it must not read
                    # a path outside the pack the operator pointed at.
                    file=(pack / name).resolve(),
                    url=url,
                    effective_date=(row.get("effective_date") or "").strip(),
                    supply_reference=(row.get("supply_reference") or "").strip(),
                )
            )
    return entries


def _check_entry(entry: Entry, pack: Path) -> bool:
    """Local checks, before anything is sent. True when the entry is usable."""
    try:
        entry.file.relative_to(pack.resolve())
    except ValueError:
        entry.notes.append("file path escapes the pack directory")
        return False
    if not entry.file.is_file():
        entry.notes.append("file not found in the pack")
        return False
    if entry.file.suffix.lower() not in CONTENT_TYPES:
        entry.notes.append(f"unsupported extension {entry.file.suffix!r}")
        return False
    if entry.file.stat().st_size == 0:
        entry.notes.append("file is empty")
        return False
    return True


def _index_sources(client: httpx.Client, headers: dict[str, str]) -> dict[str, dict]:
    """Map canonical URL -> approved source, from the admin review queue."""
    index: dict[str, dict] = {}
    offset = 0
    while True:
        response = client.get(
            "/api/v1/admin/sources",
            headers=headers,
            params={"approval_status": "approved", "limit": 100, "offset": offset},
        )
        response.raise_for_status()
        body = response.json()
        for item in body["items"]:
            if item.get("canonical_url"):
                index[item["canonical_url"]] = item
        offset += len(body["items"])
        if offset >= body["total"] or not body["items"]:
            break
    return index


def _import_one(
    client: httpx.Client,
    headers: dict[str, str],
    entry: Entry,
    *,
    supplied_by: str,
    delivery_method: str,
    retrieved_at: str | None,
) -> None:
    content_type = CONTENT_TYPES[entry.file.suffix.lower()]
    data = {"supplied_by": supplied_by, "delivery_method": delivery_method}
    if entry.effective_date:
        data["effective_date"] = entry.effective_date
    if entry.supply_reference:
        data["supply_reference"] = entry.supply_reference
    if retrieved_at:
        data["retrieved_at"] = retrieved_at

    with entry.file.open("rb") as handle:
        response = client.post(
            f"/api/v1/admin/sources/{entry.source_id}/import",
            headers=headers,
            files={"file": (entry.file.name, handle, content_type)},
            data=data,
            timeout=300.0,
        )

    if response.status_code == 200:
        body = response.json()
        entry.outcome = body["outcome"]
        if body.get("version_number"):
            entry.notes.append(f"version {body['version_number']}")
        if body["outcome"] == "versioned" and not body.get("queued"):
            # The row exists but no worker was told about it. Saying "imported"
            # here would be claiming success from a job that was never queued.
            entry.notes.append(f"NOT QUEUED: {body.get('queue_detail')}")
        return

    entry.outcome = f"http_{response.status_code}"
    try:
        entry.notes.append(response.json()["error"]["message"])
    except Exception:
        entry.notes.append(response.text[:200])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack", type=Path, required=True, help="directory of supplied files")
    parser.add_argument("--manifest", type=Path, required=True, help="manifest CSV")
    parser.add_argument("--supplied-by", required=True, help="who provided the pack")
    parser.add_argument(
        "--delivery-method",
        default="pdf_package",
        choices=["pdf_package", "html_export", "data_feed"],
    )
    parser.add_argument(
        "--retrieved-at",
        default=None,
        help="ISO timestamp the bank produced the pack (defaults to now, server-side)",
    )
    parser.add_argument("--base-url", default=DEFAULT_BASE)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true", help="resolve only; upload nothing")
    args = parser.parse_args()

    pack = args.pack.resolve()
    if not pack.is_dir():
        raise SystemExit(f"pack directory not found: {pack}")
    if not args.manifest.is_file():
        raise SystemExit(f"manifest not found: {args.manifest}")

    entries = _load_manifest(args.manifest, pack)
    if args.limit:
        entries = entries[: args.limit]
    if not entries:
        raise SystemExit("manifest contained no usable rows")

    headers = _headers()
    with httpx.Client(base_url=args.base_url, timeout=60.0) as client:
        sources = _index_sources(client, headers)
        print(f"{len(sources)} approved sources registered")

        for entry in entries:
            if not _check_entry(entry, pack):
                entry.outcome = "skipped"
                continue
            source = sources.get(entry.url)
            if source is None:
                entry.outcome = "skipped"
                entry.notes.append("no approved source with this canonical URL")
                continue
            entry.source_id = source["id"]

            if args.dry_run:
                entry.outcome = "would_import"
                continue

            _import_one(
                client,
                headers,
                entry,
                supplied_by=args.supplied_by,
                delivery_method=args.delivery_method,
                retrieved_at=args.retrieved_at,
            )
            print(f"  {entry.outcome:<14} {entry.file.name}")

    counts = Counter(entry.outcome for entry in entries)
    print("\n--- outcomes ---")
    for outcome, count in sorted(counts.items()):
        print(f"  {outcome:<16} {count}")

    problems = [e for e in entries if e.outcome in {"skipped", "unusable"} or e.notes]
    if problems:
        print("\n--- needs attention ---")
        for entry in problems:
            print(f"  {entry.file.name}: {'; '.join(entry.notes) or entry.outcome}")

    print(
        "\nA queued import is not an indexed document. Verify with:\n"
        "  python scripts/load_corpus.py --status"
    )
    # Non-zero when anything did not land, so a CI or cron caller notices.
    return 1 if counts["skipped"] or any(k.startswith("http_") for k in counts) else 0


if __name__ == "__main__":
    mimetypes.init()
    sys.exit(main())

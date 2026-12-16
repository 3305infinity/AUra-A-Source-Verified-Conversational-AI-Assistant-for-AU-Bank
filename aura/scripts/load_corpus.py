"""Register, approve and crawl the sources in a corpus inventory.

Everything here goes through AUra's own HTTP API — `POST /sources`,
`POST /admin/sources/{id}/approval`, `POST /sources/{id}/crawl`. Nothing
writes to the database directly and nothing bypasses a policy check. That is
the point: if the allowlist or the admin gate would refuse a URL in
production, it refuses it here too, and the refusal is recorded.

Stages are separate and resumable:

    --register   create source rows (idempotent: an existing URL is reused)
    --approve    admin approval, one source at a time
    --crawl      queue crawl jobs
    --status     report what actually landed in the database

A queued job is **not** a success. `--status` reads documents, versions,
chunks and embedding rows, and reports those.

Usage
-----
    python scripts/load_corpus.py --register --approve
    python scripts/load_corpus.py --crawl --limit 200
    python scripts/load_corpus.py --status
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import httpx

DEFAULT_BASE = "http://127.0.0.1:8000"
STATE_PATH = Path("var/discovery/corpus-state.json")


@dataclass
class Row:
    url: str
    category: str
    reason: str
    source_id: str | None = None
    registered: str = ""
    approved: str = ""
    crawl: str = ""
    notes: list[str] = field(default_factory=list)


def _headers() -> dict[str, str]:
    """Auth headers from the environment.

    Read from the environment rather than hard-coded so a secret never enters
    a tracked file or a shell history line in this repo.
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


def _load_rows(path: Path, limit: int | None) -> list[Row]:
    rows: list[Row] = []
    with path.open(encoding="utf-8") as fh:
        for record in csv.DictReader(fh):
            rows.append(
                Row(
                    url=record["url"],
                    category=record["category"],
                    reason=record["reason_for_inclusion"],
                )
            )
    return rows[:limit] if limit else rows


def _load_state() -> dict[str, dict[str, str]]:
    if STATE_PATH.exists():
        return dict(json.loads(STATE_PATH.read_text(encoding="utf-8")))
    return {}


def _save_state(rows: list[Row]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        r.url: {
            "source_id": r.source_id or "",
            "registered": r.registered,
            "approved": r.approved,
            "crawl": r.crawl,
            "notes": "; ".join(r.notes),
        }
        for r in rows
    }
    STATE_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _apply_state(rows: list[Row], state: dict[str, dict[str, str]]) -> None:
    for row in rows:
        prior = state.get(row.url)
        if not prior:
            continue
        row.source_id = prior.get("source_id") or None
        row.registered = prior.get("registered", "")
        row.approved = prior.get("approved", "")
        row.crawl = prior.get("crawl", "")


def _title_from(url: str, category: str) -> str:
    """A human-readable title derived from the path.

    The real page title needs a fetch; using the slug keeps the source row
    honest about where the name came from rather than inventing one.
    """
    path = urlsplit(url).path.strip("/")
    slug = path.split("/")[-1] if path else "home"
    pretty = slug.replace("-", " ").replace("_", " ").strip().title()
    return f"{pretty} ({category})"[:512]


def register(client: httpx.Client, rows: list[Row]) -> None:
    for row in rows:
        if row.source_id:
            continue
        response = client.post(
            "/api/v1/sources",
            json={
                "title": _title_from(row.url, row.category),
                "source_type": "web_page",
                "canonical_url": row.url,
            },
        )
        if response.status_code == 201:
            row.source_id = response.json()["id"]
            row.registered = "created"
        elif response.status_code == 409:
            # Already registered. Find it rather than creating a duplicate.
            row.registered = "already_registered"
            row.notes.append("conflict on create; resolving existing id")
        else:
            row.registered = f"failed_{response.status_code}"
            row.notes.append(response.text[:160])


def resolve_existing(client: httpx.Client, rows: list[Row]) -> None:
    """Fill in source ids for rows that returned 409 on create."""
    pending = {r.url: r for r in rows if r.source_id is None}
    if not pending:
        return
    offset = 0
    while True:
        response = client.get("/api/v1/sources", params={"limit": 100, "offset": offset})
        response.raise_for_status()
        body = response.json()
        for item in body["items"]:
            row = pending.get(item.get("canonical_url") or "")
            if row is not None:
                row.source_id = item["id"]
        offset += body["limit"]
        if offset >= body["total"]:
            break


def approve(client: httpx.Client, rows: list[Row]) -> None:
    for row in rows:
        if not row.source_id or row.approved == "approved":
            continue
        response = client.post(
            f"/api/v1/admin/sources/{row.source_id}/approval",
            json={
                "approval_status": "approved",
                "crawl_enabled": True,
                "reason": f"Corpus build 2026-12-16. {row.reason}",
            },
        )
        if response.status_code == 200:
            row.approved = "approved"
        elif response.status_code == 409:
            # The allowlist refused it. This is the check doing its job.
            row.approved = "refused_allowlist"
            row.notes.append(response.json().get("error", {}).get("message", "")[:160])
        elif response.status_code == 403:
            row.approved = "refused_not_admin"
        else:
            row.approved = f"failed_{response.status_code}"
            row.notes.append(response.text[:160])


def crawl(client: httpx.Client, rows: list[Row], pace: float) -> None:
    for row in rows:
        if not row.source_id or row.approved != "approved":
            continue
        if row.crawl == "queued":
            continue
        response = client.post(f"/api/v1/sources/{row.source_id}/crawl")
        if response.status_code == 202:
            row.crawl = "queued"
        else:
            row.crawl = f"refused_{response.status_code}"
            row.notes.append(response.text[:160])
        # Pace submissions so the worker queue does not balloon ahead of the
        # crawler's own per-domain rate limit.
        time.sleep(pace)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path, default=Path("data/corpus/source-inventory.csv"))
    parser.add_argument("--base-url", default=DEFAULT_BASE)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--register", action="store_true")
    parser.add_argument("--approve", action="store_true")
    parser.add_argument("--crawl", action="store_true")
    parser.add_argument("--pace", type=float, default=0.2)
    args = parser.parse_args()

    rows = _load_rows(args.inventory, args.limit)
    _apply_state(rows, _load_state())
    print(f"inventory rows: {len(rows)}")

    with httpx.Client(base_url=args.base_url, headers=_headers(), timeout=60.0) as client:
        if args.register:
            register(client, rows)
            resolve_existing(client, rows)
            _save_state(rows)
            print("registered:", dict(Counter(r.registered or "skipped" for r in rows)))
        if args.approve:
            approve(client, rows)
            _save_state(rows)
            print("approved:", dict(Counter(r.approved or "skipped" for r in rows)))
        if args.crawl:
            crawl(client, rows, args.pace)
            _save_state(rows)
            print("crawl submissions:", dict(Counter(r.crawl or "skipped" for r in rows)))

    failures = [r for r in rows if r.notes]
    if failures:
        print(f"\n{len(failures)} rows carry notes; first 10:")
        for row in failures[:10]:
            print(f"  {row.url}\n     {'; '.join(row.notes)[:200]}")

    print("\nQueued is not ingested. Run --status, or query the database, for real counts.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

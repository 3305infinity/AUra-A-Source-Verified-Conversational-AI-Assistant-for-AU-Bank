"""Register and approve the PDFs declared in a pack's `extras.csv`.

Several AU Bank fee pages carry no figures at all: the page is a wrapper and
the numbers live in a PDF it links to. Those PDF URLs are not in the crawl
inventory -- they are only discoverable by opening the page -- so they have no
registered source, and `import_corpus.py` skips any manifest row whose URL has
none ("no approved source with this canonical URL").

This script creates that source and approves it, through the same HTTP API an
operator would use:

    POST /api/v1/sources                      register the PDF's own URL
    POST /api/v1/admin/sources/{id}/approval  approve it

Then `import_corpus.py` can upload the file against it, and the citation AUra
shows is the PDF's URL rather than the page that happened to link to it.

Two things it deliberately will not do
--------------------------------------
**It will not approve a domain.** Every URL is checked against
`config/approved_sources.yaml` first, and a URL on a domain that is not already
listed there is refused and printed. Adding a domain is a person's decision; a
script that quietly widened the allowlist to make its own import succeed would
defeat the point of having one.

**It does not enable crawling.** These sources are approved for supplied
content only (`crawl_enabled: false`). The file arrives by hand through the
import endpoint; nothing should go and fetch the URL on a schedule.

Usage
-----
    python scripts/register_extras.py --pack var/supplied/pack-01 --dry-run
    python scripts/register_extras.py --pack var/supplied/pack-01

Needs the same credentials as import_corpus.py: AURA_TEST_SECRET,
AURA_TEST_IDENTITY and AURA_TEST_ISSUER, with the identity listed in
AURA_ADMIN_SUBJECTS. Re-running is safe: an already-registered URL is resolved
rather than duplicated, and approving an approved source is a no-op.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import httpx

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "scripts"))

from build_manifest import APPROVED_SOURCES, check_extra_domains, read_extras  # noqa: E402

DEFAULT_BASE = "http://127.0.0.1:8000"

#: An extra is always a published document, never a page to be crawled.
SOURCE_TYPE = "pdf_publication"


@dataclass
class Extra:
    file: str
    url: str
    parent_page: str
    title: str
    source_id: str | None = None
    outcome: str = ""
    notes: list[str] = field(default_factory=list)


def _headers() -> dict[str, str]:
    """Auth headers from the environment, never from a tracked file."""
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


def _title_for(extra: Extra) -> str:
    """The operator's title, or the filename if they left it blank.

    The real document title would need the file to be parsed. Falling back to
    the filename keeps the row honest about where the name came from instead of
    inventing something that reads like a official document name.
    """
    return (extra.title or extra.file).strip()[:512]


def register(client: httpx.Client, headers: dict[str, str], extras: list[Extra]) -> None:
    for extra in extras:
        response = client.post(
            "/api/v1/sources",
            headers=headers,
            json={
                "title": _title_for(extra),
                "source_type": SOURCE_TYPE,
                "canonical_url": extra.url,
            },
        )
        if response.status_code == 201:
            extra.source_id = response.json()["id"]
            extra.outcome = "registered"
        elif response.status_code == 409:
            # Already there. Resolve it rather than creating a duplicate.
            extra.outcome = "already_registered"
        else:
            extra.outcome = f"register_http_{response.status_code}"
            extra.notes.append(response.text[:200])


def resolve_existing(client: httpx.Client, headers: dict[str, str], extras: list[Extra]) -> None:
    """Fill in ids for URLs that were already registered."""
    pending = {
        e.url: e for e in extras if e.source_id is None and e.outcome == "already_registered"
    }
    if not pending:
        return
    offset = 0
    while True:
        response = client.get(
            "/api/v1/sources", headers=headers, params={"limit": 100, "offset": offset}
        )
        response.raise_for_status()
        body = response.json()
        for item in body["items"]:
            extra = pending.get(item.get("canonical_url") or "")
            if extra is not None:
                extra.source_id = item["id"]
        offset += len(body["items"])
        if offset >= body["total"] or not body["items"]:
            break

    for extra in pending.values():
        if extra.source_id is None:
            extra.notes.append(
                "the URL is already registered but did not come back from "
                "/api/v1/sources, so it could not be approved from here"
            )


def approve(client: httpx.Client, headers: dict[str, str], extras: list[Extra]) -> None:
    for extra in extras:
        if not extra.source_id:
            continue
        linked = f" Linked from {extra.parent_page}." if extra.parent_page else ""
        response = client.post(
            f"/api/v1/admin/sources/{extra.source_id}/approval",
            headers=headers,
            json={
                "approval_status": "approved",
                # Supplied by hand through the import endpoint. Nothing should
                # schedule a fetch of this URL.
                "crawl_enabled": False,
                "reason": f"Official PDF supplied with {extra.file}.{linked}",
            },
        )
        if response.status_code == 200:
            extra.outcome = "approved"
        elif response.status_code == 409:
            # The server allowlist refused it. That is the check working, and
            # it must not be argued with from here.
            extra.outcome = "refused_allowlist"
            extra.notes.append(response.json().get("error", {}).get("message", "")[:200])
        else:
            extra.outcome = f"approve_http_{response.status_code}"
            extra.notes.append(response.text[:200])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack", type=Path, default=_ROOT / "var" / "supplied" / "pack-01")
    parser.add_argument("--allowlist", type=Path, default=APPROVED_SOURCES)
    parser.add_argument("--base-url", default=DEFAULT_BASE)
    parser.add_argument("--dry-run", action="store_true", help="check only; change nothing")
    args = parser.parse_args(argv)

    pack = args.pack.resolve()
    if not pack.is_dir():
        raise SystemExit(f"pack directory not found: {pack}")

    rows, problems = read_extras(pack)
    if not rows and not problems:
        print(f"no extras.csv in {pack} -- nothing to register")
        return 0

    allowed, blocked = check_extra_domains(rows, args.allowlist)

    for problem in problems:
        print(f"  skipped   {problem}")
    for row, reason in blocked:
        print(f"  REFUSED   {row['file']}\n      {reason}")
    if blocked:
        print(
            "\nA domain is approved by a person editing "
            f"{args.allowlist},\nnot by this script. Nothing on an unlisted domain was touched."
        )

    extras = [Extra(**row) for row in allowed]
    if not extras:
        print("\nNothing on an approved domain to register.")
        return 1 if blocked or problems else 0

    if args.dry_run:
        print(f"\ndry run: would register and approve {len(extras)} source(s)")
        for extra in extras:
            print(f"  {extra.file}  ->  {extra.url}")
        return 1 if blocked or problems else 0

    headers = _headers()
    with httpx.Client(base_url=args.base_url, timeout=60.0) as client:
        register(client, headers, extras)
        resolve_existing(client, headers, extras)
        approve(client, headers, extras)

    print()
    for extra in extras:
        print(f"  {extra.outcome:<20} {extra.file}")

    counts = Counter(extra.outcome for extra in extras)
    print("\n--- outcomes ---")
    for outcome, count in sorted(counts.items()):
        print(f"  {outcome:<20} {count}")

    unresolved = [e for e in extras if e.notes]
    if unresolved:
        print("\n--- needs attention ---")
        for extra in unresolved:
            print(f"  {extra.file}: {'; '.join(extra.notes)}")

    print("\nNow import them:\n  python scripts/import_corpus.py --pack ... --manifest ...")
    failed = counts["approved"] != len(extras)
    return 1 if failed or blocked or problems else 0


if __name__ == "__main__":
    raise SystemExit(main())

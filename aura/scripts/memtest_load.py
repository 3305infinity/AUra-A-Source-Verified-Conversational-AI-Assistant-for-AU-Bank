"""Drive real grounded questions at the memtest stack and report latency.

Deliberately modest: the point is to find out whether a t3.medium stays
responsive under a plausible load, not to find its breaking point. Each request
is a full turn -- query embedding, hybrid retrieval, reranking, extractive
answer generation and a database write -- so concurrency here is concurrency in
the expensive path, not in a cache lookup.

Usage:
    python scripts/memtest_load.py --concurrency 4 --rounds 5
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from typing import Any

import httpx

BASE = "http://127.0.0.1:8100"
HEADERS = {
    "X-Aura-Test-Secret": "memtest-override-secret",
    "X-Aura-Test-Identity": "dev-user",
    "X-Aura-Test-Issuer": "https://dev.local",
    "content-type": "application/json",
}

# Mixed English and Hinglish, and one deliberately off-corpus question so the
# abstention path is exercised under load too.
QUESTIONS = [
    ("What is the annual debit card fee?", "en"),
    ("Iska annual fee kitna hai?", "hi-latn"),
    ("What are the charges in the schedule?", "en"),
    ("Debit card ka charge kya hai?", "hi-latn"),
    ("What is the interest rate on a home loan in Antarctica?", "en"),
]


async def one_turn(
    client: httpx.AsyncClient, conversation_id: str, question: str, language: str
) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        response = await client.post(
            f"{BASE}/api/v1/conversations/{conversation_id}/messages",
            headers=HEADERS,
            json={"question": question, "language": language},
            timeout=180.0,
        )
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__, "seconds": time.perf_counter() - started}

    elapsed = time.perf_counter() - started
    if response.status_code != 201:
        return {"ok": False, "status": response.status_code, "seconds": elapsed}

    body = response.json()
    answer = body["assistant_message"]["response"].get("answer") or {}
    claims = answer.get("claims") or []
    return {
        "ok": True,
        "seconds": elapsed,
        "status": body["assistant_message"]["status"],
        "state": answer.get("state"),
        "claims": len(claims),
        "citations": sum(len(c.get("citations") or []) for c in claims),
    }


async def worker(client: httpx.AsyncClient, index: int, rounds: int) -> list[dict[str, Any]]:
    created = await client.post(
        f"{BASE}/api/v1/conversations",
        headers=HEADERS,
        json={"title": f"loadtest-{index}"},
        timeout=60.0,
    )
    created.raise_for_status()
    conversation_id = created.json()["id"]

    results = []
    for r in range(rounds):
        question, language = QUESTIONS[(index + r) % len(QUESTIONS)]
        results.append(await one_turn(client, conversation_id, question, language))
    return results


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()

    async with httpx.AsyncClient() as client:
        wall_start = time.perf_counter()
        batches = await asyncio.gather(
            *(worker(client, i, args.rounds) for i in range(args.concurrency))
        )
        wall = time.perf_counter() - wall_start

    results = [r for batch in batches for r in batch]
    ok = [r for r in results if r["ok"]]
    failed = [r for r in results if not r["ok"]]
    latencies = sorted(r["seconds"] for r in ok)

    def pct(p: float) -> float:
        if not latencies:
            return float("nan")
        return latencies[min(len(latencies) - 1, int(len(latencies) * p))]

    summary = {
        "concurrency": args.concurrency,
        "rounds_per_client": args.rounds,
        "requests": len(results),
        "succeeded": len(ok),
        "failed": len(failed),
        "wall_seconds": round(wall, 2),
        "throughput_rps": round(len(ok) / wall, 3) if wall else None,
        "latency_seconds": {
            "min": round(latencies[0], 2) if latencies else None,
            "median": round(statistics.median(latencies), 2) if latencies else None,
            "p90": round(pct(0.90), 2) if latencies else None,
            "max": round(latencies[-1], 2) if latencies else None,
            "mean": round(statistics.fmean(latencies), 2) if latencies else None,
        },
        "answered": sum(1 for r in ok if r.get("state") == "answered"),
        "abstained": sum(1 for r in ok if r.get("state") == "insufficient_evidence"),
        "total_citations": sum(r.get("citations", 0) for r in ok),
        "failures": failed[:5],
    }
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    asyncio.run(main())

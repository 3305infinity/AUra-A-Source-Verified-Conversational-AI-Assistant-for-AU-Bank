"""Concurrent-load measurement against a locally running AUra stack.

These are **LOCAL MEASUREMENTS on a developer machine**, not a production
benchmark. The API, the worker, Vite, the containers and this script all share
one laptop's CPU and memory, there is no network between tiers, and nothing is
warmed or isolated. Numbers from here describe this machine under this load and
must never be presented as production capacity.

Related: `scripts/memtest_load.py` drives the containerised `memtest` stack on
port 8100 to answer a sizing question about a specific instance type. This
script targets whatever stack is running locally (default 8000) and additionally
records process memory, database, Redis and worker state, because "p95 was fine"
is not a useful result if it was achieved while the queue backed up.

Every request is a full grounded turn — query embedding, hybrid retrieval,
reranking, extractive answer generation and a database write — so concurrency
here is concurrency in the expensive path.

Usage:
    python scripts/local_load_test.py --concurrency 4 --rounds 5
    python scripts/local_load_test.py --concurrency 8 --rounds 5 --json out.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]

#: Questions are deliberately a mix. An abstention is as expensive as an answer
#: — it still embeds the query and runs hybrid retrieval — so a set that only
#: contained answerable questions would not be more honest, just slower.
QUESTIONS = [
    "What is the annual maintenance charge on the Example Classic debit card?",
    "What is the minimum quarterly balance?",
    "Who is eligible for a savings account?",
    "What is the replacement card charge?",
    "Explain the shortfall charge.",
    "What documents are required to open an account?",
]


def _env_value(name: str) -> str:
    """Read one key from .env without importing the application settings."""
    path = ROOT / ".env"
    if not path.exists():
        return ""
    # .env here has CRLF endings; the \r must not reach an HTTP header value.
    pattern = re.compile(rf"^{re.escape(name)}=(.*)$", re.MULTILINE)
    with open(path, encoding="utf-8") as handle:
        match = pattern.search(handle.read())
    return match.group(1).strip() if match else ""


def _run(cmd: list[str], timeout: float = 15.0) -> str:
    # Fixed argument lists built in this file only; nothing here comes from a
    # request or a user-supplied string.
    try:
        out = subprocess.run(  # noqa: S603
            cmd, capture_output=True, text=True, timeout=timeout, check=False
        )
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


# --- environment capture -----------------------------------------------------


def total_ram_gb() -> float | None:
    """Physical RAM, without adding a psutil dependency for one number."""
    if sys.platform == "win32":
        # Not `wmic`: it is deprecated and absent from Windows 11 installs,
        # where it fails silently and leaves this field null in the report.
        import ctypes

        class MemoryStatusEx(ctypes.Structure):
            # ctypes requires the literal name `_fields_`; it is structure
            # metadata, not shared mutable state, so ClassVar does not apply.
            _fields_ = [  # noqa: RUF012
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MemoryStatusEx()
        status.dwLength = ctypes.sizeof(MemoryStatusEx)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return round(status.ullTotalPhys / 1024**3, 1)
        return None
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        return round(pages * page_size / 1024**3, 1)
    except (ValueError, OSError, AttributeError):
        return None


def _listening_pid(port: int) -> str | None:
    """PID of whatever is listening on `port`.

    Preferred over `var/run/api.pid` on Windows: `dev_up.sh` runs under Git
    Bash, whose `$!` is an MSYS process id that `tasklist` has never heard of.
    The socket is the thing both worlds agree on.
    """
    if sys.platform == "win32":
        for line in _run(["netstat", "-ano"]).splitlines():
            parts = line.split()
            if (
                len(parts) >= 5
                and parts[0] == "TCP"
                and parts[-2] == "LISTENING"
                and parts[1].endswith(f":{port}")
            ):
                return parts[-1]
        return None

    out = _run(["lsof", "-ti", f"tcp:{port}", "-sTCP:LISTEN"])
    return out.splitlines()[0] if out else None


def api_memory_mb(port: int = 8000) -> float | None:
    """Resident memory of the API process, in MB."""
    pid = _listening_pid(port)
    if pid is None:
        pid_file = ROOT / "var" / "run" / "api.pid"
        pid = pid_file.read_text(encoding="utf-8").strip() if pid_file.exists() else ""
    if not pid.isdigit():
        return None

    if sys.platform == "win32":
        out = _run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"])
        # "name","pid","session","session#","1,234 K"
        fields = [f.strip('"') for f in out.split('","')]
        if len(fields) >= 5:
            kb = fields[4].replace(",", "").replace(" K", "").strip()
            if kb.isdigit():
                return round(int(kb) / 1024, 1)
        return None

    out = _run(["ps", "-o", "rss=", "-p", pid])
    return round(int(out) / 1024, 1) if out.isdigit() else None


def container_stats() -> dict[str, Any]:
    out = _run(
        [
            "docker",
            "stats",
            "--no-stream",
            "--format",
            "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}",
            "aura-postgres",
            "aura-redis",
        ],
        timeout=30.0,
    )
    stats: dict[str, Any] = {}
    for line in out.splitlines():
        parts = line.split("|")
        if len(parts) == 3:
            stats[parts[0]] = {"cpu": parts[1], "memory": parts[2]}
    return stats


def database_state() -> dict[str, Any]:
    def scalar(sql: str) -> str:
        return _run(
            ["docker", "exec", "aura-postgres", "psql", "-U", "aura", "-d", "aura", "-tAc", sql]
        )

    return {
        "active_connections": scalar("select count(*) from pg_stat_activity where datname='aura'"),
        "max_connections": scalar("show max_connections"),
        "shared_buffers": scalar("show shared_buffers"),
        "chunks": scalar("select count(*) from chunks"),
        "embeddings": scalar("select count(*) from embeddings"),
    }


def redis_state() -> dict[str, Any]:
    out = _run(["docker", "exec", "aura-redis", "redis-cli", "info", "memory"])
    used = next(
        (ln.split(":", 1)[1] for ln in out.splitlines() if ln.startswith("used_memory_human:")),
        "",
    )
    clients = _run(["docker", "exec", "aura-redis", "redis-cli", "info", "clients"])
    connected = next(
        (ln.split(":", 1)[1] for ln in clients.splitlines() if ln.startswith("connected_clients:")),
        "",
    )
    depth = _run(["docker", "exec", "aura-redis", "redis-cli", "llen", "aura-ingestion"])
    return {
        "used_memory": used.strip(),
        "connected_clients": connected.strip(),
        "ingestion_queue_depth": depth.strip(),
    }


# --- load --------------------------------------------------------------------


async def one_turn(
    client: httpx.AsyncClient, base: str, headers: dict[str, str], question: str
) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        response = await client.post(
            f"{base}/api/v1/answers",
            headers=headers,
            json={"question": question, "language": "en"},
        )
        elapsed = (time.perf_counter() - started) * 1000
        state = None
        if response.status_code == 200:
            body = response.json()
            answer = body.get("answer", body)
            state = answer.get("state")
        return {
            "ms": elapsed,
            "status": response.status_code,
            "state": state,
            "ok": response.status_code == 200,
        }
    except Exception as exc:  # every failure mode is a result here, not a crash
        return {
            "ms": (time.perf_counter() - started) * 1000,
            "status": None,
            "error": type(exc).__name__,
            "ok": False,
        }


async def simulated_user(
    client: httpx.AsyncClient, base: str, headers: dict[str, str], index: int, rounds: int
) -> list[dict[str, Any]]:
    results = []
    for round_number in range(rounds):
        question = QUESTIONS[(index + round_number) % len(QUESTIONS)]
        results.append(await one_turn(client, base, headers, question))
    return results


def percentile(values: list[float], fraction: float) -> float:
    """Nearest-rank percentile. Explicit because `statistics.quantiles`
    interpolates, and an interpolated p95 over 40 samples invents a number
    that no request actually took."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, min(len(ordered), int(round(fraction * len(ordered) + 0.5))))
    return ordered[rank - 1]


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--identity", default="dev-user")
    parser.add_argument("--json", dest="json_path", default=None)
    args = parser.parse_args()

    secret = _env_value("AURA_AUTH_TEST_OVERRIDE_SECRET")
    if not secret:
        print(
            "AURA_AUTH_TEST_OVERRIDE_SECRET is not set in .env.\n"
            "This script needs it to authenticate against a local stack.",
            file=sys.stderr,
        )
        raise SystemExit(2)

    headers = {
        "X-Aura-Test-Secret": secret,
        "X-Aura-Test-Identity": args.identity,
        "X-Aura-Test-Issuer": _env_value("AURA_CLERK_ISSUER") or "https://dev.local",
        "content-type": "application/json",
    }

    api_port = httpx.URL(args.base).port or 80

    # Captured before the load so the "before" numbers are not already elevated
    # by this script's own traffic.
    before = {
        "api_memory_mb": api_memory_mb(api_port),
        "database": database_state(),
        "redis": redis_state(),
    }

    total_requests = args.concurrency * args.rounds
    print(
        f"Driving {total_requests} grounded turns "
        f"({args.concurrency} concurrent users x {args.rounds} rounds)...",
        file=sys.stderr,
    )

    limits = httpx.Limits(
        max_connections=args.concurrency * 2, max_keepalive_connections=args.concurrency
    )
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=120.0, limits=limits) as client:
        batches = await asyncio.gather(
            *(
                simulated_user(client, args.base, headers, i, args.rounds)
                for i in range(args.concurrency)
            )
        )
    wall_seconds = time.perf_counter() - started

    results = [r for batch in batches for r in batch]
    latencies = [r["ms"] for r in results if r["ok"]]
    failures = [r for r in results if not r["ok"]]

    by_status: dict[str, int] = {}
    for r in results:
        key = str(r.get("status") or r.get("error") or "unknown")
        by_status[key] = by_status.get(key, 0) + 1

    by_state: dict[str, int] = {}
    for r in results:
        if r.get("state"):
            by_state[r["state"]] = by_state.get(r["state"], 0) + 1

    summary = {
        "disclaimer": (
            "LOCAL MEASUREMENTS on a developer machine. Not a production "
            "benchmark and not evidence of production capacity."
        ),
        "machine": {
            "platform": platform.platform(),
            "processor": platform.processor(),
            "logical_cpus": os.cpu_count(),
            "total_ram_gb": total_ram_gb(),
            "python": platform.python_version(),
        },
        "load": {
            "concurrency": args.concurrency,
            "rounds_per_user": args.rounds,
            "total_requests": total_requests,
            "duration_seconds": round(wall_seconds, 2),
            "throughput_rps": round(total_requests / wall_seconds, 2) if wall_seconds else None,
        },
        "latency_ms": {
            "p50": round(percentile(latencies, 0.50), 1),
            "p90": round(percentile(latencies, 0.90), 1),
            "p95": round(percentile(latencies, 0.95), 1),
            "max": round(max(latencies), 1) if latencies else None,
            "mean": round(statistics.fmean(latencies), 1) if latencies else None,
            "samples": len(latencies),
        },
        "errors": {
            "count": len(failures),
            "rate": round(len(failures) / total_requests, 4) if total_requests else 0.0,
            "by_status": by_status,
        },
        "answer_states": by_state,
        "resources_before": before,
        "resources_after": {
            "api_memory_mb": api_memory_mb(api_port),
            "database": database_state(),
            "redis": redis_state(),
            "containers": container_stats(),
        },
    }

    text = json.dumps(summary, indent=2)
    print(text)
    if args.json_path:
        Path(args.json_path).write_text(text + "\n", encoding="utf-8")
        print(f"\nwrote {args.json_path}", file=sys.stderr)


if __name__ == "__main__":
    asyncio.run(main())

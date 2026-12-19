"""The deployed worker must actually be able to run the tasks it consumes.

`deploy/entrypoint.sh` started Celery from
`app.services.ingestion.jobs.celery_app:celery_app`, which constructs the
Celery app but imports no task module. The worker then started cleanly, logged
itself ready, consumed the `aura-ingestion` queue — and rejected every message
with `KeyError: 'aura.ingest_document'`. Uploads kept returning 201 with
`"queued": true` and every document stayed in PENDING forever, with nothing in
the API logs to say so.

Found by uploading a document to the container stack, not by any test, because
nothing asserted the relationship between the module the entrypoint names and
the tasks the API dispatches.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

from app.services.ingestion.jobs.tasks import (
    TASK_CRAWL_SOURCE,
    TASK_INGEST_DOCUMENT,
)

ENTRYPOINT = Path(__file__).resolve().parents[2] / "deploy" / "entrypoint.sh"


def _celery_modules() -> list[str]:
    """Every `-A <module>` the entrypoint hands to Celery."""
    text = ENTRYPOINT.read_text(encoding="utf-8")
    # Only the live command lines, never the commentary around them.
    commands = [
        line for line in text.splitlines() if "celery" in line and re.search(r"-A\s+\S", line)
    ]
    return [m.group(1) for line in commands for m in [re.search(r"-A\s+(\S+)", line)] if m]


class TestTheDeployedWorkerRegistersItsTasks:
    def test_the_entrypoint_names_at_least_one_celery_module(self) -> None:
        assert _celery_modules(), "no `celery -A <module>` found in deploy/entrypoint.sh"

    def test_every_celery_module_registers_the_dispatched_tasks(self) -> None:
        """Import what the entrypoint names, in a *clean* interpreter.

        The import must happen in a subprocess. `celery_app` is a module-level
        singleton, so anything that has already imported `jobs.tasks` -- this
        test module did, to get the task-name constants -- has registered the
        tasks on it as a side effect. Checking in-process therefore passes
        whether or not the entrypoint's module imports them, which is exactly
        the bug being guarded against.
        """
        for spec in _celery_modules():
            module_path = spec.split(":", 1)[0]
            script = (
                "import importlib,sys;"
                f"m=importlib.import_module({module_path!r});"
                "a=getattr(m,'celery_app',None) or getattr(m,'app',None);"
                "sys.exit(99) if a is None else None;"
                "print('\\n'.join(sorted(a.tasks.keys())))"
            )
            completed = subprocess.run(  # noqa: S603
                [sys.executable, "-c", script],
                capture_output=True,
                text=True,
                cwd=ENTRYPOINT.parent.parent,
                env={**os.environ, "PYTHONPATH": str(ENTRYPOINT.parent.parent / "apps" / "api")},
                timeout=120,
            )
            assert (
                completed.returncode == 0
            ), f"importing `{spec}` failed:\n{completed.stderr[-1500:]}"
            registered = set(completed.stdout.split())
            missing = {TASK_INGEST_DOCUMENT, TASK_CRAWL_SOURCE} - registered
            assert not missing, (
                f"a worker started from `{spec}` registers no {sorted(missing)} and "
                f"would reject every such message with KeyError. Uploads would still "
                f"return 201 and documents would sit in PENDING forever."
            )

    def test_every_celery_module_installs_the_beat_schedule(self) -> None:
        """Beat with an empty schedule runs no crawl, retry or refresh."""
        import importlib

        for spec in _celery_modules():
            module = importlib.import_module(spec.split(":", 1)[0])
            app = getattr(module, "celery_app", None) or getattr(module, "app", None)
            assert app.conf.beat_schedule, (
                f"beat started from `{spec}` has an empty schedule: no scheduled "
                f"crawls, no retry dispatch, no corpus refresh, and no error."
            )

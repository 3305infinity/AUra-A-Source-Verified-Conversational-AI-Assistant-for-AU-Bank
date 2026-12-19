"""Switching LangSmith off, explicitly, before LangGraph is imported.

`langgraph` depends on `langchain-core`, which depends on `langsmith` — a
client for LangChain's **hosted** tracing service. When tracing is enabled it
posts run data to an external endpoint, and for AUra a "run" contains the
retrieved passages a workflow was reasoning over. That is approved AU Bank
document text leaving the host, which the project forbids.

LangSmith is off unless an environment variable turns it on, so nothing is
being fixed here. The point is that *relying on a default* is not a control.
The variable can be set in a shell profile, a CI job, a container image or a
`.env` that someone copied from a LangChain tutorial, and then tracing starts
with no code change and no review. So AUra sets the flags itself.

`langsmith` reads these variables when a run starts rather than caching them
at import, so what matters is that they are off before any workflow executes —
not that this module is imported before `langgraph`. Importing this module
applies the setting, and every path into the graph goes through it.

Two layers, because one is not enough:

1. **This module** forces the flags off in `os.environ` for the process.
2. **`Settings._validate_production_safety`** refuses to start in production
   when a tracing variable is set, so the deployment is rejected rather than
   silently corrected — an operator who set it meant something by it, and
   should find out rather than be overruled quietly.

The API key variables are deliberately *not* cleared. Removing credentials
from a process environment is a surprising side effect, and with tracing off
they are inert; a test asserts that leaving them set still produces no tracing.
"""

from __future__ import annotations

import os

__all__ = [
    "TRACING_ENV_VARS",
    "disable_langsmith_tracing",
    "overridden_tracing_vars",
    "tracing_env_enabled",
]

#: What `disable_langsmith_tracing` found switched on and forced off.
#:
# This exists because of an ordering trap. The production check below asks
# "is tracing on?", but by the time `Settings` is constructed the graph module
# may already have forced every flag to false — and then the check sees a
# clean environment and passes, which is exactly backwards. Recording the
# original state makes the check independent of which module imported first.
_OVERRIDDEN: tuple[str, ...] = ()

#: Every variable that can turn LangSmith tracing on. `LANGCHAIN_*` are the
#: historical names and are still honoured by `langsmith`, so both spellings
#: must be covered or the control has a hole.
TRACING_ENV_VARS: tuple[str, ...] = (
    "LANGSMITH_TRACING",
    "LANGSMITH_TRACING_V2",
    "LANGCHAIN_TRACING",
    "LANGCHAIN_TRACING_V2",
)

#: Values `langsmith` reads as true. Compared case-insensitively.
_TRUTHY = frozenset({"1", "true", "yes", "on", "t", "y"})


def tracing_env_enabled(environ: dict[str, str] | None = None) -> tuple[str, ...]:
    """Which tracing variables are currently switched on.

    Returns names only — never values, because an adjacent misconfiguration
    could put an API key in one and this result reaches logs.
    """
    env = os.environ if environ is None else environ
    return tuple(
        name for name in TRACING_ENV_VARS if str(env.get(name, "")).strip().lower() in _TRUTHY
    )


def overridden_tracing_vars() -> tuple[str, ...]:
    """Tracing variables that were on before AUra forced them off.

    Non-empty means the environment asked for hosted tracing. Safe to call at
    any point, which is the whole point: it does not depend on import order.
    """
    return _OVERRIDDEN


def disable_langsmith_tracing() -> tuple[str, ...]:
    """Force tracing off for this process. Returns the names overridden.

    Idempotent, and safe to call before or after `langgraph` is imported —
    `langsmith` re-reads the environment per run rather than caching it at
    import, but this module is imported first anyway so that the setting is in
    place no matter how that behaviour changes.

    Repeat calls accumulate rather than overwrite, so the record of "tracing
    was requested" survives a second call that now sees a clean environment.
    """
    global _OVERRIDDEN
    overridden = tracing_env_enabled()
    if overridden:
        _OVERRIDDEN = tuple(dict.fromkeys((*_OVERRIDDEN, *overridden)))
    for name in TRACING_ENV_VARS:
        os.environ[name] = "false"
    return overridden


# Applied on import, so that merely reaching this module switches tracing off.
# `graph.py`, `config.py` and the tests all import it, which covers every path
# that can reach a workflow run.
disable_langsmith_tracing()

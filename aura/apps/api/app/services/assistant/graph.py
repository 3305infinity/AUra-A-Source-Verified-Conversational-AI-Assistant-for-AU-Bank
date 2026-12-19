"""The workflow graph.

    START
      v
    classify ---------------------------------------------------+
      |  (conditional on intent)                                 |
      +--> emi ------------------------------------------> END   |
      +--> fd -------------------------------------------> END   |
      +--> handoff --------------------------------------> END   |
      +--> refusal --------------------------------------> END   |
      +--> evidence                                              |
             |  (conditional on the same intent)                 |
             +--> faq ------------------------------------> END  |
             +--> discovery ------------------------------> END  |
             +--> comparison -----------------------------> END  |
             +--> eligibility ----------------------------> END  |
             +--> official_link --------------------------> END  |
                                                                 |
    (no edge anywhere returns to an earlier node) ---------------+

**Bounded by construction.** The graph is a directed *acyclic* graph: no edge
returns to an earlier node, so execution cannot loop regardless of state. That
is a stronger guarantee than a step budget, which only bounds a loop that
already exists. The `recursion_limit` set in `service.py` is a second belt — if
someone later adds a cycle, it fails loudly instead of hanging a request.

**Why the second conditional repeats the first.** Both branch on `intent`,
which looks redundant. It is not: the calculator and refusal paths must skip
retrieval entirely, so they cannot sit downstream of `evidence`. Routing twice
on a value that nothing mutates is deterministic and keeps "no retrieval runs
for an account-specific question" visible in the graph shape rather than
buried in a node.

The graph is compiled once per process. It holds no database session and no
tenant: those arrive per invocation in `config["configurable"]`.
"""

from __future__ import annotations

import threading

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.core.logging import get_logger
from app.services.assistant.intent import Intent
from app.services.assistant.nodes import (
    classify_node,
    comparison_node,
    discovery_node,
    eligibility_node,
    emi_node,
    evidence_node,
    faq_node,
    fd_node,
    handoff_node,
    official_link_node,
    refusal_node,
)
from app.services.assistant.state import AssistantState

# Importing `telemetry` is what switches LangSmith off; calling it again here
# is explicit rather than relying on an import side effect being noticed.
from app.services.assistant.telemetry import (
    disable_langsmith_tracing,
)
from app.services.assistant.telemetry import (
    overridden_tracing_vars as _telemetry_overridden,
)

disable_langsmith_tracing()

logger = get_logger(__name__)

#: Shorthand for the compiled graph's four type parameters
#: (state, context, input, output). Named so the signatures below read as
#: what they are rather than wrapping across three lines.
AssistantGraph = CompiledStateGraph[AssistantState, None, AssistantState, AssistantState]
AssistantGraphBuilder = StateGraph[AssistantState, None, AssistantState, AssistantState]

__all__ = [
    "EVIDENCE_INTENTS",
    "AssistantGraph",
    "build_assistant_graph",
    "get_assistant_graph",
    "overridden_tracing_vars",
]

#: Intents that need documents. Everything else terminates without retrieval.
EVIDENCE_INTENTS: frozenset[Intent] = frozenset(
    {
        Intent.FAQ,
        Intent.PRODUCT_DISCOVERY,
        Intent.PRODUCT_COMPARISON,
        Intent.ELIGIBILITY_DOCUMENTS,
        Intent.OFFICIAL_LINK,
    }
)

#: Intent -> node, for the branch taken straight out of `classify`.
_DIRECT_ROUTES: dict[Intent, str] = {
    Intent.EMI_CALCULATION: "emi",
    Intent.FD_CALCULATION: "fd",
    Intent.ACCOUNT_HANDOFF: "handoff",
    Intent.OUT_OF_SCOPE: "refusal",
}

#: Intent -> node, for the branch taken after `evidence`.
_EVIDENCE_ROUTES: dict[Intent, str] = {
    Intent.FAQ: "faq",
    Intent.PRODUCT_DISCOVERY: "discovery",
    Intent.PRODUCT_COMPARISON: "comparison",
    Intent.ELIGIBILITY_DOCUMENTS: "eligibility",
    Intent.OFFICIAL_LINK: "official_link",
}


def overridden_tracing_vars() -> tuple[str, ...]:
    """LangSmith tracing variables that were on and were forced off.

    Non-empty means the environment asked for hosted tracing and AUra refused.
    Delegates to `telemetry` rather than returning this module's import-time
    snapshot, so there is one answer to this question and it cannot drift.
    """
    return _telemetry_overridden()


def _route_from_classify(state: AssistantState) -> str:
    intent = state["intent"]
    if intent in EVIDENCE_INTENTS:
        return "evidence"
    # `.get` with an explicit fallback rather than `[]`: an intent added later
    # without a route should reach the safe refusal path, not raise mid-graph.
    return _DIRECT_ROUTES.get(intent, "refusal")


def _route_from_evidence(state: AssistantState) -> str:
    return _EVIDENCE_ROUTES.get(state["intent"], "faq")


def build_assistant_graph() -> AssistantGraph:
    """Assemble and compile the graph."""
    builder: AssistantGraphBuilder = StateGraph(AssistantState)

    builder.add_node("classify", classify_node)
    builder.add_node("evidence", evidence_node)
    builder.add_node("faq", faq_node)
    builder.add_node("discovery", discovery_node)
    builder.add_node("comparison", comparison_node)
    builder.add_node("eligibility", eligibility_node)
    builder.add_node("official_link", official_link_node)
    builder.add_node("emi", emi_node)
    builder.add_node("fd", fd_node)
    builder.add_node("handoff", handoff_node)
    builder.add_node("refusal", refusal_node)

    builder.add_edge(START, "classify")
    builder.add_conditional_edges(
        "classify",
        _route_from_classify,
        {"evidence": "evidence", **{node: node for node in _DIRECT_ROUTES.values()}},
    )
    builder.add_conditional_edges(
        "evidence",
        _route_from_evidence,
        {node: node for node in _EVIDENCE_ROUTES.values()},
    )

    for terminal in (*_DIRECT_ROUTES.values(), *_EVIDENCE_ROUTES.values()):
        builder.add_edge(terminal, END)

    return builder.compile()


# --------------------------------------------------------------------------- #
# Process-level cache
# --------------------------------------------------------------------------- #
#
# Compiling walks every node and edge. It is cheap, but it is also pure: the
# result depends on nothing request-specific, so compiling per request would
# burn work to produce an identical object. The compiled graph holds no
# session and no tenant.

_GRAPH: AssistantGraph | None = None
_LOCK = threading.Lock()


def get_assistant_graph() -> AssistantGraph:
    """Return the process-wide compiled graph, building it on first use."""
    global _GRAPH
    if _GRAPH is None:
        with _LOCK:
            if _GRAPH is None:
                _GRAPH = build_assistant_graph()
                logger.info(
                    "assistant_graph_compiled",
                    nodes=len(_GRAPH.get_graph().nodes),
                    langsmith_tracing_overridden=list(_telemetry_overridden()),
                )
    return _GRAPH

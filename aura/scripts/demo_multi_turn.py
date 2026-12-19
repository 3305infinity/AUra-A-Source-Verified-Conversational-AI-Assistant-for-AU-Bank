"""Show a multi-turn conversation being answered, turn by turn.

    python scripts/demo_multi_turn.py
    python scripts/demo_multi_turn.py --show-bedrock-request

READ THIS BEFORE QUOTING ANYTHING FROM IT
-----------------------------------------
The corpus is a handful of invented sentences about a bank that does not
exist. Nothing printed here is an AU Bank answer, an AU Bank figure or a
measurement of AU Bank accuracy.

What it does show, because these are properties of the code:

* How a follow-up question is rewritten into a standalone one, and which
  earlier turn the referent came from.
* That the referent comes from the user's earlier questions and never from a
  previous assistant answer.
* That each turn retrieves its own evidence and that every claim carries a
  citation to a chunk the pipeline actually issued.

`--show-bedrock-request` prints the exact request body the Bedrock provider
would transmit, **without sending it**. That exists so an operator can read
what would leave the machine before deciding to enable a hosted provider, and
so the claim "no conversation history is sent" can be checked rather than
believed. It needs no AWS credentials and makes no network call.

The answers themselves come from the `extractive` provider, which quotes
evidence verbatim. That is a real, working, local configuration — unlike
Bedrock, which has no credentials or model id in this environment.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "apps" / "api"))
sys.path.insert(0, str(_ROOT))

from tests.fixtures.answer_corpus import MULTIPART_DOCUMENTS  # noqa: E402
from tests.fixtures.loader import load_synthetic_corpus  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.db.session import dispose_engine, get_sessionmaker, init_engine  # noqa: E402
from app.services.answers.providers.extractive import ExtractiveAnswerProvider  # noqa: E402
from app.services.answers.service import AnswerService  # noqa: E402
from app.services.assistant.history import (  # noqa: E402
    HistoryTurn,
    TurnRole,
    resolve_references,
    select_history,
)

#: A thread where turn 2 and turn 3 both depend on turn 1 to make sense.
SCRIPT: tuple[str, ...] = (
    "What is the annual fee for the debit card?",
    "What about its eligibility?",
    "Is it waived in the first year?",
)

RULE = "=" * 78


def _print_turn(index: int, question: str, resolution, answer) -> None:  # type: ignore[no-untyped-def]
    print(f"\n{RULE}\nTURN {index}\n{RULE}")
    print(f"  user typed      : {question}")
    if resolution.was_rewritten:
        print(f"  retrieved for   : {resolution.question}")
        print(f"  referents       : {', '.join(resolution.referents)}")
        print("                    (taken from EARLIER USER TURNS, never from")
        print("                     a previous assistant answer)")
    elif resolution.unresolved_reference:
        print("  retrieved for   : (unchanged — reference could not be resolved)")
        print("  referents       : none; reported rather than guessed")
    else:
        print("  retrieved for   : (unchanged — nothing to resolve)")

    print(f"  answer state    : {answer.state.value}")
    print(f"  provider        : {answer.provider}")
    if answer.claims:
        print(f"  claims          : {len(answer.claims)}")
        for claim in answer.claims:
            print(f"    - {claim.text}")
            for citation in claim.citations:
                url = citation.source_url or "(no stored url)"
                print(f"        cites chunk {citation.chunk_id} -> {url}")
    else:
        print("  claims          : none")
        print(f"  message         : {answer.text[:160]}")
    if answer.unanswered_aspects:
        print(f"  not established : {', '.join(answer.unanswered_aspects)}")
    if answer.rejected_claim_count:
        print(f"  claims rejected : {answer.rejected_claim_count} (unsupported by evidence)")


def _print_bedrock_request(question: str, evidence) -> None:  # type: ignore[no-untyped-def]
    """Print what would go to AWS. Nothing is sent."""
    from app.services.answers.base import Language
    from app.services.answers.providers.bedrock import (
        _SYSTEM_PROMPT,
        _build_user_message,
    )

    settings = get_settings()
    print(f"\n{RULE}\nBEDROCK REQUEST THAT WOULD BE SENT (NOT SENT)\n{RULE}")
    print(f"  configured model id : {settings.bedrock_model_id or '(none — provider unusable)'}")
    print(f"  configured region   : {settings.bedrock_region or '(none — boto3 default chain)'}")
    print("\n--- system parameter (rules; evidence can never reach this) ---")
    print(_SYSTEM_PROMPT[:600] + "\n  [...truncated...]")
    print("\n--- user message (question + delimited untrusted evidence) ---")
    body = _build_user_message(question, evidence, Language.ENGLISH)
    print(body[:1400] + ("\n  [...truncated...]" if len(body) > 1400 else ""))
    print(f"\n  user message length: {len(body)} characters")
    print("  NOT included anywhere above: owner id, conversation id, user")
    print("  identity, or any earlier conversation turn.")


async def main(show_bedrock_request: bool) -> int:
    settings = get_settings().model_copy(
        update={
            # The fake embedding provider's similarities are arbitrary, so the
            # retrieval floor would abstain on everything and the demo would
            # show nothing. Tenant, approval and version filtering untouched.
            "evidence_min_dense_similarity": -1.0,
            "evidence_weak_dense_similarity": -1.0,
        }
    )
    init_engine(settings)
    sessionmaker = get_sessionmaker()

    try:
        async with sessionmaker() as session:
            corpus = await load_synthetic_corpus(
                session,
                settings,
                subject=f"demo_multi_turn_{uuid.uuid4().hex[:8]}",
                documents=MULTIPART_DOCUMENTS,
            )
            service = AnswerService(session, settings, provider=ExtractiveAnswerProvider())

            history: list[HistoryTurn] = []
            last_evidence = ()
            last_question = ""

            for index, question in enumerate(SCRIPT, start=1):
                resolution = resolve_references(
                    question,
                    select_history(
                        tuple(history),
                        max_turns=settings.conversation_history_turns,
                        max_chars=settings.conversation_history_max_chars,
                    ),
                )

                from app.services.answers.service import AnswerRequest

                response = await service.answer(
                    AnswerRequest(question=resolution.question), corpus.owner.id
                )
                _print_turn(index, question, resolution, response.answer)

                if response.retrieval.evidence:
                    last_evidence = response.retrieval.evidence
                    # The RESOLVED question, because that is what a provider
                    # actually receives. Printing the raw one would understate
                    # what crosses the network on a follow-up.
                    last_question = resolution.question

                # The transcript records what the user typed and what the
                # assistant said — exactly what the API stores.
                history.append(HistoryTurn(role=TurnRole.USER, content=question))
                history.append(HistoryTurn(role=TurnRole.ASSISTANT, content=response.answer.text))

            if show_bedrock_request and last_evidence:
                _print_bedrock_request(last_question, last_evidence)

            # Nothing is committed: this is a demonstration, not a fixture
            # loader, and it should leave the database as it found it.
            await session.rollback()
    finally:
        await dispose_engine()

    print(f"\n{RULE}")
    print("Synthetic corpus only. No AU Bank content is indexed in this")
    print("environment, and no Bedrock call was made.")
    print(RULE)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--show-bedrock-request",
        action="store_true",
        help="print the request body Bedrock would receive, without sending it",
    )
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.show_bedrock_request)))

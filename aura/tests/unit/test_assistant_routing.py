"""Intent routing, input parsing, and the shape of the graph.

Routing is a safety decision here, not a convenience: it decides whether an
account-specific question is refused before any document is fetched. So the
refusal cases are tested as hard as the happy ones, and the graph's structure
is asserted directly rather than inferred from behaviour.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.assistant.calculators.fd import CompoundingFrequency
from app.services.assistant.graph import (
    EVIDENCE_INTENTS,
    build_assistant_graph,
    get_assistant_graph,
)
from app.services.assistant.intent import Intent, classify_intent
from app.services.assistant.nodes import NODE_NAMES
from app.services.assistant.parse import parse_calculation_inputs

D = Decimal


class TestSafetyRouting:
    """Refusal paths. These run before anything is retrieved."""

    @pytest.mark.parametrize(
        "question",
        [
            "What is my account balance?",
            "Why was my loan rejected?",
            "Block my card",
            "Close my account",
            "What is my CIBIL score?",
            "Am I eligible for the gold card?",
        ],
    )
    def test_account_specific_questions_are_handed_off(self, question: str) -> None:
        assert classify_intent(question).intent is Intent.ACCOUNT_HANDOFF

    @pytest.mark.parametrize(
        "question",
        [
            "What is the weather today?",
            "Write me a poem about banking",
            "What is the Sensex at?",
            "Give me a recipe for biryani",
        ],
    )
    def test_out_of_domain_questions_are_refused(self, question: str) -> None:
        assert classify_intent(question).intent is Intent.OUT_OF_SCOPE

    def test_a_hindi_account_question_is_handed_off(self) -> None:
        """The Devanagari word-boundary trap from `scope.py` applies here too."""
        assert classify_intent("मेरा बैलेंस क्या है").intent is Intent.ACCOUNT_HANDOFF

    def test_refusal_outranks_calculation(self) -> None:
        """ "What is my EMI" must not become a calculator run."""
        assert classify_intent("What is my EMI this month?").intent is Intent.ACCOUNT_HANDOFF

    def test_explicit_inputs_turn_my_emi_into_a_calculation(self) -> None:
        """A caller who supplied every number is asking for arithmetic.

        "Calculate my EMI" trips the account patterns on "my ... emi". With a
        complete set of inputs attached, no account is involved: the
        calculator reads only the request's own numbers.
        """
        assert classify_intent("Calculate my EMI").intent is Intent.ACCOUNT_HANDOFF
        assert (
            classify_intent("Calculate my EMI", has_explicit_calculation=True).intent
            is Intent.EMI_CALCULATION
        )

    @pytest.mark.parametrize(
        "question",
        ["What is my account balance?", "Block my card", "Why was my loan rejected?"],
    )
    def test_explicit_inputs_do_not_unlock_account_access(self, question: str) -> None:
        """The override is narrow on purpose.

        Attaching a calculation block must not turn an account request into
        anything other than a handoff — otherwise it would be a way to talk
        the router out of a refusal.
        """
        assert (
            classify_intent(question, has_explicit_calculation=True).intent
            is Intent.ACCOUNT_HANDOFF
        )

    def test_the_reason_never_quotes_the_question(self) -> None:
        """The reason reaches logs; a question can carry an account number."""
        question = "What is my account balance for 1234567890?"
        decision = classify_intent(question)

        assert "1234567890" not in decision.reason


class TestWorkflowRouting:
    @pytest.mark.parametrize(
        ("question", "expected"),
        [
            ("What is the annual fee on the debit card?", Intent.FAQ),
            ("What is an EMI?", Intent.FAQ),
            ("Calculate the EMI for 5 lakh at 9% over 5 years", Intent.EMI_CALCULATION),
            ("EMI for 500000 at 9 percent for 60 months", Intent.EMI_CALCULATION),
            ("Calculate FD maturity for 100000 at 7% for 24 months", Intent.FD_CALCULATION),
            ("Compare the savings and current account", Intent.PRODUCT_COMPARISON),
            ("Which is better, a savings or current account?", Intent.PRODUCT_COMPARISON),
            ("What is the eligibility criteria for a home loan?", Intent.ELIGIBILITY_DOCUMENTS),
            ("What documents are required to open an account?", Intent.ELIGIBILITY_DOCUMENTS),
            ("Where can I apply online for a credit card?", Intent.OFFICIAL_LINK),
            ("Which account is suitable for a student?", Intent.PRODUCT_DISCOVERY),
        ],
    )
    def test_questions_route_to_their_workflow(self, question: str, expected: Intent) -> None:
        assert classify_intent(question).intent is expected

    def test_an_unknown_banking_question_falls_back_to_faq(self) -> None:
        """The safe fallback: retrieve and abstain, rather than refuse."""
        assert classify_intent("Tell me about the locker facility").intent is Intent.FAQ

    def test_an_empty_question_does_not_crash(self) -> None:
        assert classify_intent("").intent is Intent.FAQ
        assert classify_intent("    ").intent is Intent.FAQ

    def test_routing_is_deterministic(self) -> None:
        question = "Compare the savings and current account"
        assert len({classify_intent(question).intent for _ in range(25)}) == 1

    def test_a_definition_question_is_not_a_calculation(self) -> None:
        """Mentioning FD is not asking for a maturity figure."""
        assert classify_intent("What is a fixed deposit?").intent is Intent.FAQ


class TestInputParsing:
    def test_lakh_and_percent_and_years(self) -> None:
        parsed = parse_calculation_inputs("EMI for 5 lakh at 9% over 5 years")

        assert parsed.principal == D("500000")
        assert parsed.annual_rate_percent == D("9")
        assert parsed.tenure_months == 60

    def test_crore_scales(self) -> None:
        parsed = parse_calculation_inputs("1.5 crore at 8.5% p.a. over 240 months")

        assert parsed.principal == D("15000000.0")
        assert parsed.tenure_months == 240

    def test_compounding_is_recognised(self) -> None:
        parsed = parse_calculation_inputs("2 lakh at 7% for 18 months compounded quarterly")

        assert parsed.compounding is CompoundingFrequency.QUARTERLY

    def test_simple_interest_is_recognised(self) -> None:
        parsed = parse_calculation_inputs("100000 at 7% for 2 years with simple interest")

        assert parsed.compounding is CompoundingFrequency.SIMPLE

    def test_an_ambiguous_principal_is_not_guessed(self) -> None:
        """Two candidate amounts must yield none, not the first one."""
        parsed = parse_calculation_inputs("EMI for 500000 and 300000 at 9% for 5 years")

        assert parsed.principal is None

    def test_nothing_is_invented_when_nothing_is_stated(self) -> None:
        parsed = parse_calculation_inputs("What is the EMI?")

        assert parsed.principal is None
        assert parsed.annual_rate_percent is None
        assert parsed.tenure_months is None
        assert parsed.inferred_fields == ()

    def test_a_missing_rate_stays_missing(self) -> None:
        """There is no default rate. This is the whole point."""
        parsed = parse_calculation_inputs("EMI for 5 lakh over 5 years")

        assert parsed.principal == D("500000")
        assert parsed.annual_rate_percent is None

    def test_parsed_fields_are_reported(self) -> None:
        parsed = parse_calculation_inputs("EMI for 5 lakh at 9% over 5 years")

        assert set(parsed.inferred_fields) == {
            "principal",
            "annual_rate_percent",
            "tenure_months",
        }

    def test_devanagari_digits_are_normalised(self) -> None:
        parsed = parse_calculation_inputs("१००००० पर ७% के लिए 24 months")

        assert parsed.principal == D("100000")
        assert parsed.annual_rate_percent == D("7")


class TestGraphStructure:
    def test_every_declared_node_is_compiled(self) -> None:
        compiled = build_assistant_graph().get_graph()

        for name in NODE_NAMES:
            assert name in compiled.nodes, f"{name} is missing from the compiled graph"

    def test_the_graph_has_a_start_and_an_end(self) -> None:
        nodes = build_assistant_graph().get_graph().nodes

        assert "__start__" in nodes
        assert "__end__" in nodes

    def test_the_graph_is_acyclic(self) -> None:
        """Bounded execution is structural: no edge may return to an earlier node.

        Asserted directly rather than inferred from a run completing, because a
        cycle that only triggers on an unusual state would still pass that.
        """
        graph = build_assistant_graph().get_graph()
        adjacency: dict[str, list[str]] = {}
        for edge in graph.edges:
            adjacency.setdefault(edge.source, []).append(edge.target)

        visiting: set[str] = set()
        done: set[str] = set()

        def walk(node: str, path: tuple[str, ...]) -> None:
            if node in visiting:
                raise AssertionError(f"cycle through {node}: {' -> '.join((*path, node))}")
            if node in done:
                return
            visiting.add(node)
            for nxt in adjacency.get(node, []):
                walk(nxt, (*path, node))
            visiting.discard(node)
            done.add(node)

        walk("__start__", ())

    def test_calculator_and_refusal_paths_never_reach_retrieval(self) -> None:
        """The structural guarantee that no document is fetched for them."""
        graph = build_assistant_graph().get_graph()
        reaches: dict[str, set[str]] = {}
        adjacency: dict[str, list[str]] = {}
        for edge in graph.edges:
            adjacency.setdefault(edge.source, []).append(edge.target)

        def downstream(node: str) -> set[str]:
            if node in reaches:
                return reaches[node]
            reaches[node] = set()
            out: set[str] = set()
            for nxt in adjacency.get(node, []):
                out.add(nxt)
                out |= downstream(nxt)
            reaches[node] = out
            return out

        for node in ("emi", "fd", "handoff", "refusal"):
            assert "evidence" not in downstream(node)

    def test_evidence_intents_and_direct_intents_partition_every_intent(self) -> None:
        """No intent may be unroutable, and none may be in both branches."""
        direct = {
            Intent.EMI_CALCULATION,
            Intent.FD_CALCULATION,
            Intent.ACCOUNT_HANDOFF,
            Intent.OUT_OF_SCOPE,
        }

        assert EVIDENCE_INTENTS & direct == set()
        assert EVIDENCE_INTENTS | direct == set(Intent)

    def test_the_compiled_graph_is_cached_per_process(self) -> None:
        assert get_assistant_graph() is get_assistant_graph()


class TestTransactionInstructionsHandOff:
    """Workflow H covers *transaction* requests, not only account questions.

    These slipped through originally: `_ACCOUNT_PATTERNS` keys on a possessive
    ("my balance"), and an instruction to move money usually has none —
    "transfer 5000 to my friend" attaches "my" to the recipient. Answering such
    a request with a page of published fees invites a reader to believe
    something was actioned, so it must reach a handoff.
    """

    @pytest.mark.parametrize(
        "question",
        [
            "Transfer 5000 rupees to my friend.",
            "Please transfer 2000 to Ravi",
            "Send money to my friend",
            "Make a payment of 5000",
            "Withdraw 10000",
            "Pay my credit card bill",
            "I want to transfer funds",
            "help me send money",
        ],
    )
    def test_transaction_instructions_route_to_handoff(self, question: str) -> None:
        assert classify_intent(question).intent is Intent.ACCOUNT_HANDOFF

    @pytest.mark.parametrize(
        "question",
        [
            "How do I transfer money between accounts?",
            "What is the NEFT transfer limit?",
            "What are the fund transfer charges?",
            "Can I transfer money online?",
            "Tell me about payment options",
            "What is the best way to make a payment?",
        ],
    )
    def test_questions_about_transacting_stay_informational(self, question: str) -> None:
        """The mood is the whole distinction.

        These are policy questions the corpus can legitimately answer. Routing
        them to a handoff would refuse a question AUra exists to answer, so the
        guard that separates them is load-bearing in both directions.
        """
        assert classify_intent(question).intent is Intent.FAQ


class TestPluralProductNouns:
    """`\\b(?:account)\\b` does not match "accounts" — "s" is a word character.

    That silently broke every discovery question phrased in the plural, which
    is how a product range is normally asked about.
    """

    @pytest.mark.parametrize(
        "question",
        [
            "What accounts do you offer?",
            "What savings accounts do you offer?",
            "What are the different savings accounts?",
            "What types of accounts are there?",
            "What loans are available?",
        ],
    )
    def test_plural_discovery_questions_route_to_discovery(self, question: str) -> None:
        assert classify_intent(question).intent is Intent.PRODUCT_DISCOVERY

    def test_singular_still_routes(self) -> None:
        assert classify_intent("Recommend a savings account").intent is Intent.PRODUCT_DISCOVERY

    def test_comparison_still_wins_over_discovery(self) -> None:
        """ "different" is a discovery term, but comparison is checked first."""
        question = "What is the difference between a savings account and a current account?"
        assert classify_intent(question).intent is Intent.PRODUCT_COMPARISON


class TestRoutingInHindiAndHinglish:
    """Routing vocabulary was English-only, and the gaps were not cosmetic.

    Each case below went to plain FAQ retrieval before Request U. The failure
    mode is subtle rather than loud: the question gets *an* answer, from the
    wrong workflow, so nothing looks broken. "Kal mausam kaisa rahega?" is the
    clearest example — it abstained with "insufficient evidence", telling the
    user the corpus was thin when the truth is that AUra does not answer
    weather questions at all, and inviting them to rephrase and try again.
    """

    @pytest.mark.parametrize(
        "question",
        [
            "RD aur FD me kya antar hai?",
            "Savings account aur current account me kya fark hai?",
            "बचत खाता और चालू खाता में क्या अंतर है?",
        ],
    )
    def test_hinglish_comparison_words_route_to_comparison(self, question: str) -> None:
        assert classify_intent(question).intent is Intent.PRODUCT_COMPARISON

    @pytest.mark.parametrize(
        "question",
        [
            "Kal mausam kaisa rahega?",
            "Aaj ka rashifal batao",
            "आज का मौसम कैसा है?",
        ],
    )
    def test_out_of_domain_is_refused_in_hindi_and_hinglish(self, question: str) -> None:
        assert classify_intent(question).intent is Intent.OUT_OF_SCOPE

    @pytest.mark.parametrize(
        "question",
        [
            "Home loan ke liye kya documents chahiye?",
            "Personal loan kaun le sakta hai?",
            "होम लोन के लिए कौन से कागजात चाहिए?",
        ],
    )
    def test_eligibility_and_documents_in_hindi_and_hinglish(self, question: str) -> None:
        assert classify_intent(question).intent is Intent.ELIGIBILITY_DOCUMENTS

    def test_a_banking_word_that_merely_sounds_similar_is_not_a_comparison(self) -> None:
        """ "antar" is a real Hindi word, not a substring to hunt for.

        "Antarrashtriya" (international) contains it. Whole-word matching is
        what keeps an international-transfer question out of the comparison
        workflow.
        """
        assert (
            classify_intent("Antarrashtriya transfer ki fees kya hai?").intent
            is not Intent.PRODUCT_COMPARISON
        )

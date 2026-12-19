"""Analytics over answers the product actually produced and stored.

Nothing here inserts a row. Every number this file asserts comes from driving
the real endpoints — open a conversation, ask a question, submit feedback —
and then reading the real analytics endpoint back. A test that hand-built
`conversation_messages` rows would prove the aggregate can render a shape, not
that the pipeline fills it. This is also the first execution of the analytics
SQL against PostgreSQL, including the lateral `jsonb_array_elements` join that
counts claims and the `percentile_disc` latency query.

Two tenants throughout, because tenant isolation in an aggregate is only
observable when there is something on the other side of the boundary that
should have been excluded. A count is still a leak if it counts the wrong
rows.

The corpus in this environment is empty, so most questions abstain. That is
the correct behaviour and these tests are written around it rather than
against it: `retrieval_failures` counting those abstentions is the metric
working, not failing. Nothing here asserts a particular answer state, because
an assertion that the answer was *good* would be an assertion about the
corpus, not about the analytics.
"""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio

from tests.conftest import TEST_ISSUER, requires_db
from tests.fixtures.assistant_corpus import COMPARISON_DOCUMENTS
from tests.fixtures.loader import load_synthetic_corpus

pytestmark = [requires_db]

CONVERSATIONS = "/api/v1/conversations"
MY_ANALYTICS = "/api/v1/analytics/answers"
ADMIN_ANALYTICS = "/api/v1/admin/analytics/answers"
MY_FEEDBACK_SUMMARY = "/api/v1/feedback/summary"

ALICE = "user_analytics_alice"
BOB = "user_analytics_bob"
ANALYST = "user_analytics_admin"


@pytest.fixture
def analytics_settings(test_settings):  # type: ignore[no-untyped-def]
    """Settings in which exactly one subject is an administrator."""
    return test_settings.model_copy(update={"admin_subjects": [f"{TEST_ISSUER}|{ANALYST}"]})


@pytest_asyncio.fixture
async def client(app_client_factory, analytics_settings):  # type: ignore[no-untyped-def]
    async with app_client_factory(settings=analytics_settings) as built:
        yield built


@pytest.fixture
def alice(auth_headers):  # type: ignore[no-untyped-def]
    return auth_headers(ALICE)


@pytest.fixture
def bob(auth_headers):  # type: ignore[no-untyped-def]
    return auth_headers(BOB)


@pytest.fixture
def analyst(auth_headers):  # type: ignore[no-untyped-def]
    return auth_headers(ANALYST)


async def _ask(client, headers, question: str):  # type: ignore[no-untyped-def]
    """One real submission through the real route. Returns the stored turn."""
    opened = await client.post(CONVERSATIONS, json={}, headers=headers)
    assert opened.status_code == 201, opened.text
    conversation_id = opened.json()["id"]

    turn = await client.post(
        f"{CONVERSATIONS}/{conversation_id}/messages",
        json={"question": question},
        headers=headers,
    )
    assert turn.status_code == 201, turn.text
    return turn.json()


async def _analytics(client, headers, **params):  # type: ignore[no-untyped-def]
    response = await client.get(MY_ANALYTICS, headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


class TestAnalyticsReflectRealActivity:
    async def test_asking_questions_moves_the_counter(  # type: ignore[no-untyped-def]
        self, client, alice
    ):
        start = (await _analytics(client, alice))["total_questions"]

        await _ask(client, alice, "What is the minimum balance for a savings account?")
        await _ask(client, alice, "What is the annual debit card fee?")

        assert (await _analytics(client, alice))["total_questions"] == start + 2

    async def test_only_assistant_turns_are_counted(  # type: ignore[no-untyped-def]
        self, client, alice
    ):
        """A submission stores two rows. Counting both would double everything."""
        start = (await _analytics(client, alice))["total_questions"]

        await _ask(client, alice, "What documents do I need for a fixed deposit?")

        assert (await _analytics(client, alice))["total_questions"] == start + 1

    async def test_the_state_distribution_matches_what_the_user_was_shown(  # type: ignore[no-untyped-def]
        self, client, alice
    ):
        """Read back out of the stored payload, so it is the user's own view.

        Whatever state the answer ended in — answered, partial, abstained —
        that is the bucket it must land in.
        """
        turn = await _ask(client, alice, "What is the interest rate on a fixed deposit?")
        shown = turn["assistant_message"]["response"]["answer"]
        if shown is None:
            pytest.skip("this question did not run an evidence-backed workflow")

        body = await _analytics(client, alice)

        assert body["by_state"], "answers were stored but no state was recorded"
        assert shown["state"] in body["by_state"]

    async def test_the_workflow_distribution_matches_the_routed_intent(  # type: ignore[no-untyped-def]
        self, client, alice
    ):
        turn = await _ask(client, alice, "What is the annual debit card fee?")
        intent = turn["assistant_message"]["response"]["intent"]

        assert intent in (await _analytics(client, alice))["by_intent"]

    async def test_abstentions_are_counted_as_retrieval_failures(  # type: ignore[no-untyped-def]
        self, client, alice
    ):
        """On an empty corpus this is the expected path.

        It is an operational signal — "nothing was retrievable" — and not a
        defect count. Abstaining was the right answer.
        """
        turn = await _ask(client, alice, "What is the penalty for premature FD closure?")
        answer = turn["assistant_message"]["response"]["answer"]
        if answer is None or answer["state"] != "insufficient_evidence":
            pytest.skip("this question did not abstain in this environment")

        assert (await _analytics(client, alice))["retrieval_failures"] >= 1

    async def test_a_hindi_question_records_an_answer_language(  # type: ignore[no-untyped-def]
        self, client, alice
    ):
        """Language is recorded from the answer, not guessed from the request."""
        await _ask(client, alice, "बचत खाते के लिए न्यूनतम शेष राशि क्या है?")

        body = await _analytics(client, alice)
        assert body["by_language"], "an answer was stored with no language recorded"

    async def test_every_answer_lands_in_exactly_one_bucket(  # type: ignore[no-untyped-def]
        self, client, alice
    ):
        """The distributions have to add up.

        A grouping that double-counts is the failure mode that makes a
        dashboard quietly wrong rather than visibly broken, so it is checked
        rather than eyeballed.
        """
        await _ask(client, alice, "What is the annual debit card fee?")

        body = await _analytics(client, alice)

        assert sum(body["by_intent"].values()) == body["total_questions"]
        assert sum(body["by_state"].values()) <= body["total_questions"]


class TestLatencyIsMeasuredNotInvented:
    async def test_a_new_answer_contributes_a_measured_latency(  # type: ignore[no-untyped-def]
        self, client, alice
    ):
        await _ask(client, alice, "What is the annual debit card fee?")

        latency = (await _analytics(client, alice))["latency"]

        assert latency["sample_size"] >= 1
        assert latency["p50_ms"] is not None
        assert latency["p50_ms"] >= 0
        assert latency["max_ms"] >= latency["p50_ms"]

    async def test_a_small_sample_is_flagged_rather_than_hidden(  # type: ignore[no-untyped-def]
        self, client, alice
    ):
        """A p95 over a handful of answers is not a service level.

        The number is still returned — hiding it would teach an operator that
        the panel is broken — but it carries the flag that says not to quote
        it.
        """
        await _ask(client, alice, "What is the minimum balance?")

        latency = (await _analytics(client, alice))["latency"]

        if latency["sample_size"] < 20:
            assert latency["is_meaningful"] is False


class TestTokensAndCostAreNeverInvented:
    async def test_usage_reports_unavailable_with_a_specific_reason(  # type: ignore[no-untyped-def]
        self, client, alice
    ):
        """The configured provider calls no model, and Bedrock has never run.

        A zero, or a guess multiplied by a public price list, would put
        something that looks like a measurement in front of an operator. The
        reason has to distinguish "nothing calls a model" from "the thing that
        would report this was never invoked".
        """
        await _ask(client, alice, "What is the annual debit card fee?")

        tokens = (await _analytics(client, alice))["tokens"]

        assert tokens["available"] is False
        assert tokens["reason"], "an unavailable measurement must say why"
        assert tokens["estimated_cost_usd"] is None
        assert tokens["total_input_tokens"] is None
        assert tokens["total_output_tokens"] is None


class TestCitationCoverage:
    async def test_coverage_is_null_rather_than_zero_when_nothing_was_claimed(  # type: ignore[no-untyped-def]
        self, client, alice
    ):
        """On an empty corpus every answer abstains and makes no claims.

        "0% of claims cited" reads as a catastrophe. "No claims were made" is
        what actually happened.
        """
        await _ask(client, alice, "What is the annual debit card fee?")

        body = await _analytics(client, alice)

        if body["claims_total"] == 0:
            assert body["citation_coverage"] is None

    async def test_the_claim_count_cannot_exceed_itself(  # type: ignore[no-untyped-def]
        self, client, alice
    ):
        """Guards the lateral unnest.

        A bad join multiplies rows, which would push cited claims above total
        claims and coverage above 1.0 — a failure that would otherwise render
        as an excellent score.
        """
        await _ask(client, alice, "What is the annual debit card fee?")

        body = await _analytics(client, alice)

        assert body["claims_with_citations"] <= body["claims_total"]
        if body["citation_coverage"] is not None:
            assert 0.0 <= body["citation_coverage"] <= 1.0


class TestClaimCountingAgainstRealClaims:
    """The claim metrics, measured over answers that actually made claims.

    The tests above run against the empty corpus this deployment really has,
    where every answer abstains and `claims_total` stays zero — which never
    reaches the interesting half of the counting SQL. This class loads the
    synthetic Testbank fixtures so the unnest has something to unnest.

    **Everything here describes a fictional bank called Testbank.** The
    coverage figures these tests assert are a demonstration that the metric is
    computed correctly. They are not AU Bank citation coverage and must never
    be reported as such.
    """

    @pytest.fixture
    def grounded_settings(self, analytics_settings):  # type: ignore[no-untyped-def]
        """Retrieval's similarity floor removed, for the usual fixture reason.

        The fake embedding provider is a deterministic hash whose cosine
        similarities are arbitrary, so with the real floor in place retrieval
        abstains on everything and this class would pass vacuously while
        measuring nothing. The tenant, approval and active-version filters are
        untouched — and the isolation tests above still run against them.
        """
        return analytics_settings.model_copy(
            update={
                "evidence_min_dense_similarity": -1.0,
                "evidence_weak_dense_similarity": -1.0,
                "answer_provider": "extractive",
            }
        )

    @pytest_asyncio.fixture
    async def grounded(  # type: ignore[no-untyped-def]
        self, app_client_factory, grounded_settings, db_session
    ):
        await load_synthetic_corpus(
            db_session,
            grounded_settings,
            subject=ALICE,
            issuer=TEST_ISSUER,
            documents=COMPARISON_DOCUMENTS,
        )
        await db_session.commit()
        async with app_client_factory(settings=grounded_settings) as built:
            yield built

    async def test_claims_and_their_citations_are_counted(  # type: ignore[no-untyped-def]
        self, grounded, alice
    ):
        turn = await _ask(grounded, alice, "What is the annual fee on the savings account?")
        answer = turn["assistant_message"]["response"]["answer"]
        if answer is None or not answer["claims"]:
            pytest.skip("retrieval produced no claims under the fake embedding provider")

        body = await _analytics(grounded, alice)

        assert body["claims_total"] >= len(answer["claims"])
        assert body["claims_with_citations"] >= 1
        assert body["citation_coverage"] is not None

    async def test_coverage_is_a_ratio_of_claims_not_of_answers(  # type: ignore[no-untyped-def]
        self, grounded, alice
    ):
        """One answer carrying three claims must count as three.

        An answer-level aggregate would report the same coverage whether a
        single claim or all three were cited, which is the failure the lateral
        unnest exists to prevent.
        """
        turn = await _ask(grounded, alice, "What is the annual fee on the savings account?")
        answer = turn["assistant_message"]["response"]["answer"]
        if answer is None or not answer["claims"]:
            pytest.skip("retrieval produced no claims under the fake embedding provider")

        body = await _analytics(grounded, alice)
        cited_in_this_answer = sum(1 for claim in answer["claims"] if claim["citations"])

        assert body["claims_with_citations"] >= cited_in_this_answer
        assert body["claims_with_citations"] <= body["claims_total"]
        assert 0.0 < body["citation_coverage"] <= 1.0

    async def test_claims_are_not_multiplied_across_the_other_aggregates(  # type: ignore[no-untyped-def]
        self, grounded, alice
    ):
        """The shape of the bug a join against the unnest would introduce.

        If claim counting multiplied the outer row, a three-claim answer would
        arrive as three questions. One submission is one question regardless
        of how much it claimed.
        """
        before = await _analytics(grounded, alice)

        turn = await _ask(grounded, alice, "What is the annual fee on the savings account?")
        answer = turn["assistant_message"]["response"]["answer"]
        if answer is None or len(answer["claims"]) < 2:
            pytest.skip("this answer did not carry enough claims to multiply")

        after = await _analytics(grounded, alice)

        assert after["total_questions"] == before["total_questions"] + 1
        assert after["latency"]["sample_size"] == before["latency"]["sample_size"] + 1

    async def test_a_malformed_stored_payload_does_not_break_the_dashboard(  # type: ignore[no-untyped-def]
        self, grounded, alice, db_session
    ):
        """Analytics must degrade to "nothing to count", never to a 500.

        `jsonb_array_elements` raises on a scalar and `jsonb_array_length`
        raises on a non-array, so a payload of a shape the answer layer no
        longer produces would otherwise take the whole page down — one old row
        making every metric unreadable.
        """
        from sqlalchemy import select as sa_select

        from app.db.models import ConversationMessage, MessageRole

        turn = await _ask(grounded, alice, "What is the annual fee on the savings account?")
        message_id = turn["assistant_message"]["id"]

        row = (
            await db_session.execute(
                sa_select(ConversationMessage).where(
                    ConversationMessage.id == uuid.UUID(message_id),
                    ConversationMessage.role == MessageRole.ASSISTANT,
                )
            )
        ).scalar_one()
        row.payload = {"answer": {"state": "answered", "claims": "not-an-array"}}
        await db_session.commit()

        body = await _analytics(grounded, alice)

        assert body["total_questions"] >= 1


class TestTenantIsolationInAggregates:
    async def test_one_tenants_questions_never_reach_anothers_totals(  # type: ignore[no-untyped-def]
        self, client, alice, bob
    ):
        before = await _analytics(client, alice)

        await _ask(client, bob, "What is the annual debit card fee?")
        await _ask(client, bob, "What is the minimum balance?")

        after = await _analytics(client, alice)

        assert after["total_questions"] == before["total_questions"]
        assert after["latency"]["sample_size"] == before["latency"]["sample_size"]
        assert after["by_state"] == before["by_state"]

    async def test_a_non_admin_cannot_read_the_cross_tenant_aggregate(  # type: ignore[no-untyped-def]
        self, client, alice
    ):
        """Authenticated is not authorised."""
        response = await client.get(ADMIN_ANALYTICS, headers=alice)
        assert response.status_code == 403

    async def test_an_unauthenticated_caller_cannot_read_either_aggregate(  # type: ignore[no-untyped-def]
        self, client
    ):
        assert (await client.get(MY_ANALYTICS)).status_code == 401
        assert (await client.get(ADMIN_ANALYTICS)).status_code == 401

    async def test_the_admin_aggregate_spans_tenants(  # type: ignore[no-untyped-def]
        self, client, alice, bob, analyst
    ):
        """What the per-tenant view must not do, the admin view must.

        Operational problems do not respect tenant lines, so this one counts
        everybody — which is only acceptable because of the test below.
        """
        before = await client.get(ADMIN_ANALYTICS, headers=analyst)
        assert before.status_code == 200, before.text
        start = before.json()["total_questions"]

        await _ask(client, alice, "What is the annual debit card fee?")
        await _ask(client, bob, "What is the minimum balance?")

        after = await client.get(ADMIN_ANALYTICS, headers=analyst)
        assert after.json()["total_questions"] >= start + 2

    async def test_neither_aggregate_carries_a_tenants_words(  # type: ignore[no-untyped-def]
        self, client, alice, bob, analyst
    ):
        """This is what makes the cross-tenant view safe to compute.

        There is no field in the response model that could carry one tenant's
        question, answer, conversation id or identity into another's view —
        counts and percentiles only. Asserted against the raw body, because a
        leak would most likely arrive as a field nobody thought to read.
        """
        marker = "distinctive-analytics-marker-5512"
        await _ask(client, bob, f"What is the fee for {marker}?")

        own = await client.get(MY_ANALYTICS, headers=alice)
        across = await client.get(ADMIN_ANALYTICS, headers=analyst)

        assert marker not in own.text
        assert marker not in across.text
        assert BOB not in across.text


class TestTheWindowIsBounded:
    async def test_an_unbounded_window_is_refused(  # type: ignore[no-untyped-def]
        self, client, alice
    ):
        """There is no "all time" option.

        An unbounded aggregate over a table that grows with every answer is
        the query that gets slower every week.
        """
        too_wide = await client.get(MY_ANALYTICS, headers=alice, params={"days": 99999})
        assert too_wide.status_code == 422

        nonsense = await client.get(MY_ANALYTICS, headers=alice, params={"days": 0})
        assert nonsense.status_code == 422

    async def test_a_narrower_window_cannot_report_more(  # type: ignore[no-untyped-def]
        self, client, alice
    ):
        await _ask(client, alice, "What is the annual debit card fee?")

        wide = await _analytics(client, alice, days=30)
        narrow = await _analytics(client, alice, days=1)

        # Everything this test created falls inside both windows, so the
        # narrow one can never exceed the wide one.
        assert narrow["total_questions"] <= wide["total_questions"]
        assert narrow["since"] > wide["since"]


class TestFeedbackFlowsThroughEndToEnd:
    async def test_judging_a_real_answer_shows_up_in_the_summary(  # type: ignore[no-untyped-def]
        self, client, alice
    ):
        """The whole chain: ask, receive an answer, judge it, see it counted."""
        turn = await _ask(client, alice, "What is the annual debit card fee?")
        message_id = turn["assistant_message"]["id"]

        before = await client.get(MY_FEEDBACK_SUMMARY, headers=alice)
        assert before.status_code == 200, before.text
        start = before.json()["not_helpful"]

        submitted = await client.put(
            f"/api/v1/messages/{message_id}/feedback",
            json={"rating": "not_helpful", "reason": "missing_information"},
            headers=alice,
        )
        assert submitted.status_code == 201, submitted.text

        summary = (await client.get(MY_FEEDBACK_SUMMARY, headers=alice)).json()

        assert summary["not_helpful"] == start + 1
        assert summary["by_reason"]["missing_information"] >= 1
        assert summary["helpful_rate"] is not None

    async def test_feedback_snapshots_the_answer_it_judged(  # type: ignore[no-untyped-def]
        self, client, alice
    ):
        """The link Request W asks for, taken as a snapshot rather than a join.

        A later re-crawl can change what the cited source says. It must not
        change the record of what the user was complaining about.
        """
        turn = await _ask(client, alice, "What is the annual debit card fee?")
        message = turn["assistant_message"]
        submitted = await client.put(
            f"/api/v1/messages/{message['id']}/feedback",
            json={"rating": "not_helpful"},
            headers=alice,
        )
        assert submitted.status_code == 201, submitted.text

        stored = submitted.json()
        assert stored["message_id"] == message["id"]
        assert stored["answer_status"] == message["status"]
        assert stored["answer_intent"] == message["intent"]
        assert stored["withdrawn_at"] is None

    async def test_withdrawn_feedback_leaves_the_summary(  # type: ignore[no-untyped-def]
        self, client, alice
    ):
        """Request W requires feedback be correctable or withdrawable.

        Withdrawal has to reach the aggregate too, or the admin view keeps
        counting a complaint the user took back.
        """
        turn = await _ask(client, alice, "What is the annual debit card fee?")
        message_id = turn["assistant_message"]["id"]
        url = f"/api/v1/messages/{message_id}/feedback"

        submitted = await client.put(url, json={"rating": "not_helpful"}, headers=alice)
        assert submitted.status_code == 201, submitted.text
        counted = (await client.get(MY_FEEDBACK_SUMMARY, headers=alice)).json()["total"]

        assert (await client.delete(url, headers=alice)).status_code == 204

        after = (await client.get(MY_FEEDBACK_SUMMARY, headers=alice)).json()["total"]
        assert after == counted - 1

    async def test_one_tenants_feedback_never_reaches_anothers_summary(  # type: ignore[no-untyped-def]
        self, client, alice, bob
    ):
        before = (await client.get(MY_FEEDBACK_SUMMARY, headers=alice)).json()

        turn = await _ask(client, bob, "What is the annual debit card fee?")
        submitted = await client.put(
            f"/api/v1/messages/{turn['assistant_message']['id']}/feedback",
            json={"rating": "helpful"},
            headers=bob,
        )
        assert submitted.status_code == 201, submitted.text

        after = (await client.get(MY_FEEDBACK_SUMMARY, headers=alice)).json()
        assert after["total"] == before["total"]
        assert after["helpful"] == before["helpful"]

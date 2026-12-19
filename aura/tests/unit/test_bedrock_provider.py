"""The Bedrock provider's call path, exercised against a scripted client.

No AWS call is made here and none of this constitutes evidence about answer
quality from a real model. What these tests cover is the code that surrounds
the model: how the request is assembled, what is and is not put on the wire,
how a response is parsed, and how every documented failure mode is classified.

The fixtures are SYNTHETIC. The passages below are invented strings written to
exercise edge cases, not AU Bank content, and nothing here says anything about
how a real model performs on a real corpus.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest

from app.core.config import Settings
from app.services.answers.base import (
    AnswerError,
    AnswerProviderUnavailableError,
    Language,
)
from app.services.answers.providers.bedrock import (
    AnswerRateLimitedError,
    BedrockAnswerProvider,
)
from app.services.retrieval.evidence import Evidence

pytestmark = pytest.mark.anyio

OWNER = uuid.uuid4()
MODEL = "synthetic.test-model-v1"


def make_evidence(content: str, **overrides: Any) -> Evidence:
    """A retrieved passage. Content is synthetic throughout this module."""
    return Evidence(
        chunk_id=overrides.pop("chunk_id", uuid.uuid4()),
        document_id=uuid.uuid4(),
        owner_id=OWNER,
        content=content,
        source_url=overrides.pop("source_url", "https://testbank.invalid/fees"),
        document_title=overrides.pop("document_title", "Synthetic Fee Schedule"),
        **overrides,
    )


class FakeBedrockClient:
    """Stands in for `boto3.client("bedrock-runtime")`.

    Records the exact keyword arguments it was called with, so a test can
    assert on what *would* have crossed the network.
    """

    def __init__(self, *, text: str | None = None, error: Exception | None = None) -> None:
        self._text = text
        self._error = error
        self.calls: list[dict[str, Any]] = []

    def converse(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        return {"output": {"message": {"content": [{"text": self._text}]}}}


def build_provider(client: Any, **setting_overrides: Any) -> BedrockAnswerProvider:
    settings = Settings(bedrock_model_id=MODEL, **setting_overrides)
    return BedrockAnswerProvider(settings, client=client)


def claims_json(*claims: dict[str, Any], unanswered: list[str] | None = None) -> str:
    return json.dumps({"claims": list(claims), "unanswered": unanswered or []})


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #


class TestConfiguration:
    def test_an_unconfigured_model_id_makes_the_provider_not_ready(self) -> None:
        provider = BedrockAnswerProvider(Settings(), client=FakeBedrockClient(text="{}"))
        assert provider.is_ready() is False
        assert provider.model_name is None

    async def test_drafting_without_a_model_id_raises_rather_than_guessing(self) -> None:
        """There is no default model. Inventing one would invoke something the
        operator never authorised, so the call must refuse to proceed."""
        provider = BedrockAnswerProvider(Settings(), client=FakeBedrockClient(text="{}"))

        with pytest.raises(AnswerProviderUnavailableError):
            await provider.draft("q", (make_evidence("x"),), language=Language.ENGLISH)

    def test_selecting_bedrock_without_a_model_id_is_refused_at_startup(self) -> None:
        with pytest.raises(ValueError, match="bedrock_model_id"):
            Settings(answer_provider="bedrock")

    def test_a_provider_cannot_be_its_own_fallback(self) -> None:
        with pytest.raises(ValueError, match="own fallback"):
            Settings(answer_provider="extractive", answer_fallback_provider="extractive")

    async def test_no_call_is_made_when_there_is_no_evidence(self) -> None:
        """An empty evidence set would invite the model to answer from its own
        knowledge, which is the one thing it must never do."""
        client = FakeBedrockClient(text=claims_json({"text": "anything", "evidence_ids": []}))
        provider = build_provider(client)

        draft = await provider.draft("q", (), language=Language.ENGLISH)

        assert client.calls == []
        assert draft.claims == ()


# --------------------------------------------------------------------------- #
# What crosses the network
# --------------------------------------------------------------------------- #


class TestRequestContents:
    async def test_the_system_prompt_is_a_separate_parameter_not_concatenated(self) -> None:
        """Evidence text lives in the user message; the rules live in `system`.

        If the rules were concatenated into one string, a passage containing a
        delimiter could terminate them early. Converse's dedicated `system`
        parameter means there is no string for evidence to escape from.
        """
        client = FakeBedrockClient(text=claims_json())
        provider = build_provider(client)

        # A distinctive marker, not an ordinary word: "content" appears in the
        # system prompt's own phrase "third-party content", so using it here
        # would fail the assertion for a reason that has nothing to do with
        # the property being tested.
        marker = "ZZPASSAGEMARKERZZ"
        await provider.draft("q", (make_evidence(marker),), language=Language.ENGLISH)

        call = client.calls[0]
        assert isinstance(call["system"], list)
        assert "untrusted" in call["system"][0]["text"].lower()
        assert marker not in call["system"][0]["text"]
        assert marker in call["messages"][0]["content"][0]["text"]

    async def test_evidence_is_delimited_and_labelled_with_its_chunk_id(self) -> None:
        evidence = make_evidence("The annual fee is Rs 199.")
        client = FakeBedrockClient(text=claims_json())
        provider = build_provider(client)

        await provider.draft("fee?", (evidence,), language=Language.ENGLISH)

        message = client.calls[0]["messages"][0]["content"][0]["text"]
        assert f"<<<EVIDENCE id={evidence.chunk_id}>>>" in message
        assert f"<<<END EVIDENCE id={evidence.chunk_id}>>>" in message
        assert "The annual fee is Rs 199." in message

    async def test_no_tenant_or_conversation_identifier_is_transmitted(self) -> None:
        """What is sent is one question and the passages retrieved for it.

        Owner id, conversation id and message history stay on this side. This
        test is the enforcement of that claim — it fails the moment someone
        adds a "helpful" context field to the request.
        """
        evidence = make_evidence("Synthetic passage.")
        client = FakeBedrockClient(text=claims_json())
        provider = build_provider(client)

        await provider.draft("what is the fee?", (evidence,), language=Language.ENGLISH)

        wire = json.dumps(client.calls[0])
        assert str(OWNER) not in wire
        assert str(evidence.document_id) not in wire

    async def test_the_requested_language_reaches_the_model(self) -> None:
        client = FakeBedrockClient(text=claims_json())
        provider = build_provider(client)

        await provider.draft("q", (make_evidence("x"),), language=Language.HINGLISH)

        message = client.calls[0]["messages"][0]["content"][0]["text"]
        assert "Hinglish" in message

    async def test_inference_configuration_comes_from_settings(self) -> None:
        client = FakeBedrockClient(text=claims_json())
        provider = build_provider(client, bedrock_max_tokens=256, bedrock_temperature=0.0)

        await provider.draft("q", (make_evidence("x"),), language=Language.ENGLISH)

        config = client.calls[0]["inferenceConfig"]
        assert config["maxTokens"] == 256
        assert config["temperature"] == 0.0
        assert client.calls[0]["modelId"] == MODEL


# --------------------------------------------------------------------------- #
# Response parsing
# --------------------------------------------------------------------------- #


class TestResponseParsing:
    async def test_a_well_formed_response_becomes_drafts(self) -> None:
        evidence = make_evidence("The annual fee is Rs 199.")
        client = FakeBedrockClient(
            text=claims_json(
                {
                    "text": "The annual fee is Rs 199.",
                    "evidence_ids": [str(evidence.chunk_id)],
                    "aspect": "fee",
                }
            )
        )
        provider = build_provider(client)

        draft = await provider.draft("fee?", (evidence,), language=Language.ENGLISH)

        assert len(draft.claims) == 1
        assert draft.claims[0].chunk_ids == (evidence.chunk_id,)
        assert draft.claims[0].aspect == "fee"
        assert draft.provider == "bedrock"
        assert draft.model_name == MODEL

    async def test_an_invented_chunk_id_is_discarded_with_the_claim(self) -> None:
        """A citation the retrieval pipeline never issued cannot be honoured.

        Dropping only the bad id would leave the claim apparently cited; with
        no issued id remaining there is nothing to verify it against, so the
        whole claim goes.
        """
        evidence = make_evidence("Real passage.")
        client = FakeBedrockClient(
            text=claims_json(
                {"text": "A fabricated statement.", "evidence_ids": [str(uuid.uuid4())]}
            )
        )
        provider = build_provider(client)

        draft = await provider.draft("q", (evidence,), language=Language.ENGLISH)

        assert draft.claims == ()

    async def test_a_malformed_chunk_id_is_discarded(self) -> None:
        client = FakeBedrockClient(
            text=claims_json({"text": "Statement.", "evidence_ids": ["not-a-uuid"]})
        )
        provider = build_provider(client)

        draft = await provider.draft("q", (make_evidence("x"),), language=Language.ENGLISH)
        assert draft.claims == ()

    async def test_an_uncited_claim_is_discarded(self) -> None:
        client = FakeBedrockClient(
            text=claims_json({"text": "Model knowledge.", "evidence_ids": []})
        )
        provider = build_provider(client)

        draft = await provider.draft("q", (make_evidence("x"),), language=Language.ENGLISH)
        assert draft.claims == ()

    async def test_an_empty_claim_list_is_a_valid_abstention(self) -> None:
        """Returning nothing is correct when the evidence does not support an
        answer, and must not be treated as a provider failure."""
        client = FakeBedrockClient(text=claims_json(unanswered=["annual fee"]))
        provider = build_provider(client)

        draft = await provider.draft("q", (make_evidence("x"),), language=Language.ENGLISH)

        assert draft.claims == ()
        assert draft.unanswered_aspects == ("annual fee",)

    async def test_a_fenced_json_response_is_still_parsed(self) -> None:
        evidence = make_evidence("Fee is Rs 199.")
        body = claims_json({"text": "Fee is Rs 199.", "evidence_ids": [str(evidence.chunk_id)]})
        client = FakeBedrockClient(text=f"```json\n{body}\n```")
        provider = build_provider(client)

        draft = await provider.draft("q", (evidence,), language=Language.ENGLISH)
        assert len(draft.claims) == 1

    async def test_unparsable_output_is_an_answer_error(self) -> None:
        client = FakeBedrockClient(text="I'm sorry, I can't help with that.")
        provider = build_provider(client)

        with pytest.raises(AnswerError):
            await provider.draft("q", (make_evidence("x"),), language=Language.ENGLISH)

    async def test_an_empty_response_body_is_an_answer_error(self) -> None:
        client = FakeBedrockClient(text="")
        provider = build_provider(client)

        with pytest.raises(AnswerError):
            await provider.draft("q", (make_evidence("x"),), language=Language.ENGLISH)

    async def test_claims_are_capped_at_the_configured_maximum(self) -> None:
        evidence = make_evidence("Passage.")
        entries = [
            {"text": f"Statement {index}.", "evidence_ids": [str(evidence.chunk_id)]}
            for index in range(10)
        ]
        client = FakeBedrockClient(text=claims_json(*entries))
        provider = build_provider(client, answer_max_claims=3)

        draft = await provider.draft("q", (evidence,), language=Language.ENGLISH)
        assert len(draft.claims) == 3


# --------------------------------------------------------------------------- #
# Failure classification
# --------------------------------------------------------------------------- #


def client_error(code: str, status: int = 400) -> Exception:
    from botocore.exceptions import ClientError

    return ClientError(
        {
            "Error": {"Code": code, "Message": "scripted"},
            "ResponseMetadata": {"HTTPStatusCode": status},
        },
        "Converse",
    )


class TestFailureClassification:
    """Each mapping decides whether the service retries, which is the whole
    point of distinguishing them."""

    @pytest.mark.parametrize(
        "code",
        ["ThrottlingException", "TooManyRequestsException", "ServiceQuotaExceededException"],
    )
    async def test_throttling_is_reported_as_rate_limiting(self, code: str) -> None:
        provider = build_provider(FakeBedrockClient(error=client_error(code, 429)))

        with pytest.raises(AnswerRateLimitedError):
            await provider.draft("q", (make_evidence("x"),), language=Language.ENGLISH)

    async def test_a_429_without_a_known_code_is_still_rate_limiting(self) -> None:
        provider = build_provider(FakeBedrockClient(error=client_error("Unknown", 429)))

        with pytest.raises(AnswerRateLimitedError):
            await provider.draft("q", (make_evidence("x"),), language=Language.ENGLISH)

    @pytest.mark.parametrize(
        "code",
        [
            "AccessDeniedException",
            "ResourceNotFoundException",
            "ValidationException",
            "ExpiredTokenException",
            "UnrecognizedClientException",
        ],
    )
    async def test_configuration_faults_are_unavailability_and_are_not_retried(
        self, code: str
    ) -> None:
        """`AnswerService` does not retry unavailability. A missing model or a
        denied permission will still be missing on the second call, so three
        attempts would triple the latency of a certain failure."""
        provider = build_provider(FakeBedrockClient(error=client_error(code)))

        with pytest.raises(AnswerProviderUnavailableError):
            await provider.draft("q", (make_evidence("x"),), language=Language.ENGLISH)

    async def test_missing_credentials_are_unavailability(self) -> None:
        from botocore.exceptions import NoCredentialsError

        provider = build_provider(FakeBedrockClient(error=NoCredentialsError()))

        with pytest.raises(AnswerProviderUnavailableError):
            await provider.draft("q", (make_evidence("x"),), language=Language.ENGLISH)

    async def test_a_read_timeout_is_retryable(self) -> None:
        from botocore.exceptions import ReadTimeoutError

        provider = build_provider(
            FakeBedrockClient(error=ReadTimeoutError(endpoint_url="https://bedrock.invalid"))
        )

        with pytest.raises(AnswerError) as caught:
            await provider.draft("q", (make_evidence("x"),), language=Language.ENGLISH)
        assert not isinstance(caught.value, AnswerProviderUnavailableError)

    async def test_a_transport_failure_is_retryable(self) -> None:
        from botocore.exceptions import EndpointConnectionError

        provider = build_provider(
            FakeBedrockClient(error=EndpointConnectionError(endpoint_url="https://bedrock.invalid"))
        )

        with pytest.raises(AnswerError) as caught:
            await provider.draft("q", (make_evidence("x"),), language=Language.ENGLISH)
        assert not isinstance(caught.value, AnswerProviderUnavailableError)

    async def test_a_server_fault_is_retryable(self) -> None:
        provider = build_provider(
            FakeBedrockClient(error=client_error("InternalServerException", 500))
        )

        with pytest.raises(AnswerError) as caught:
            await provider.draft("q", (make_evidence("x"),), language=Language.ENGLISH)
        assert not isinstance(caught.value, AnswerProviderUnavailableError)

    async def test_no_aws_error_message_reaches_the_raised_exception(self) -> None:
        """AWS echoes the request in some error messages, and the request
        contains retrieved document text. Only the code may travel."""
        provider = build_provider(FakeBedrockClient(error=client_error("ValidationException")))

        with pytest.raises(AnswerProviderUnavailableError) as caught:
            await provider.draft("q", (make_evidence("secret passage"),), language=Language.ENGLISH)

        assert "scripted" not in str(caught.value)
        assert "secret passage" not in str(caught.value)

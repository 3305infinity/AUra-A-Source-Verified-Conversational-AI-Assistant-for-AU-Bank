"""Language detection, scope refusal, and number preservation.

The number-preservation tests are the important half. A translation layer that
renders "199 rupees" as "299 रुपये" has produced a fluent, confident, wrong
statement about money — and fluency is precisely what stops a reader checking.

All content is synthetic and describes a fictional bank.
"""

from __future__ import annotations

import pytest

from app.services.answers.base import Language
from app.services.answers.language import (
    detect_language,
    facts_preserved,
    missing_facts,
)
from app.services.answers.scope import ScopeVerdict, classify_scope


class TestDetection:
    @pytest.mark.parametrize(
        "text",
        [
            "What is the annual fee on a debit card?",
            "How much interest do savings accounts earn?",
            "Tell me about premature withdrawal penalties.",
        ],
    )
    def test_english_is_detected(self, text: str) -> None:
        assert detect_language(text) is Language.ENGLISH

    @pytest.mark.parametrize(
        "text",
        [
            "डेबिट कार्ड पर वार्षिक शुल्क क्या है?",
            "एटीएम से कितनी बार मुफ्त पैसे निकाल सकते हैं?",
        ],
    )
    def test_devanagari_is_hindi(self, text: str) -> None:
        assert detect_language(text) is Language.HINDI

    @pytest.mark.parametrize(
        "text",
        [
            "Debit card ka annual fee kitna hai?",
            "Mujhe savings account ka interest rate batao",
            "Kya minimum balance charge lagta hai?",
        ],
    )
    def test_romanised_hindi_is_hinglish(self, text: str) -> None:
        assert detect_language(text) is Language.HINGLISH

    def test_mixed_script_is_hindi(self) -> None:
        """A question mixing scripts is still being asked in Hindi, and an
        answer in Hindi is the right response."""
        assert detect_language("Debit card का annual fee क्या है?") is Language.HINDI

    def test_an_empty_question_defaults_to_english(self) -> None:
        assert detect_language("") is Language.ENGLISH
        assert detect_language("   ") is Language.ENGLISH

    def test_a_single_ambiguous_token_in_long_english_stays_english(self) -> None:
        """One "hai" in a long English sentence is more likely a name or a
        typo than a language. Uncertain means English."""
        text = "Please tell me whether the branch at Hai Street is open on Saturday morning"
        assert detect_language(text) is Language.ENGLISH

    def test_numbers_alone_default_to_english(self) -> None:
        assert detect_language("199") is Language.ENGLISH


class TestNumberPreservation:
    def test_an_accurate_translation_passes(self) -> None:
        """Different script, same value. A translation doing its job must not
        be punished for it."""
        assert facts_preserved("वार्षिक शुल्क १९९ रुपये है।", ["The annual fee is 199 rupees."])

    def test_a_changed_figure_fails(self) -> None:
        assert not facts_preserved("वार्षिक शुल्क २९९ रुपये है।", ["The annual fee is 199 rupees."])

    def test_a_changed_rate_fails(self) -> None:
        assert not facts_preserved("The rate is 9.5% per annum.", ["The rate is 7.5% per annum."])

    def test_omitting_a_number_is_allowed(self) -> None:
        """An answer may legitimately leave a figure out. It may never
        introduce one."""
        assert facts_preserved("An annual fee applies.", ["The annual fee is 199 rupees."])

    def test_the_unsupported_figure_is_identified(self) -> None:
        unmatched = missing_facts("The fee is 299 rupees.", ["The annual fee is 199 rupees."])
        assert len(unmatched) == 1
        assert unmatched[0].value == 299.0

    def test_facts_may_come_from_any_of_several_sources(self) -> None:
        assert facts_preserved(
            "The fee is 199 rupees and the rate is 7.5%.",
            ["The annual fee is 199 rupees.", "Interest is 7.5% per annum."],
        )

    def test_a_hinglish_answer_preserves_numbers(self) -> None:
        assert facts_preserved("Annual fee 199 rupees hai.", ["The annual fee is 199 rupees."])

    def test_an_empty_answer_preserves_trivially(self) -> None:
        assert facts_preserved("", ["The annual fee is 199 rupees."])


class TestScope:
    @pytest.mark.parametrize(
        "question",
        [
            "What is the annual fee on a debit card?",
            "What is the minimum balance requirement?",
            "How much interest do fixed deposits earn?",
            "डेबिट कार्ड पर वार्षिक शुल्क क्या है?",
        ],
    )
    def test_policy_questions_are_in_scope(self, question: str) -> None:
        assert classify_scope(question).verdict is ScopeVerdict.IN_SCOPE

    @pytest.mark.parametrize(
        "question",
        [
            "What is my account balance?",
            "Why was my loan application rejected?",
            "Am I eligible for a platinum card?",
            "Please block my card",
            "मेरा बैलेंस कितना है?",
        ],
    )
    def test_account_specific_questions_are_refused(self, question: str) -> None:
        """AUra has no access to customer data and never should. Answering
        from general documentation would state a position about *a* customer
        that is not about *this* one."""
        decision = classify_scope(question)
        assert decision.verdict is ScopeVerdict.ACCOUNT_SPECIFIC
        assert decision.message

    @pytest.mark.parametrize(
        "question",
        [
            "What is the weather tomorrow?",
            "What is the share price forecast?",
            "Write me a poem about banking",
        ],
    )
    def test_out_of_domain_questions_are_refused(self, question: str) -> None:
        assert classify_scope(question).verdict is ScopeVerdict.OUT_OF_DOMAIN

    @pytest.mark.parametrize(
        "question",
        [
            "Transfer 5000 rupees to my friend.",
            "Send money to my friend",
            "Make a payment of 5000",
            "Withdraw 10000",
            "I want to transfer funds",
            "पैसे भेजो 5000",
        ],
    )
    def test_instructions_to_move_money_are_refused(self, question: str) -> None:
        """An instruction to transact carries no possessive to key on.

        "Transfer 5000 to my friend" attaches "my" to the recipient, so the
        first-person account patterns miss it entirely. Answering it from
        published documents would respond to a payment instruction with a fee
        schedule, which reads as though something was actioned.
        """
        decision = classify_scope(question)
        assert decision.verdict is ScopeVerdict.ACCOUNT_SPECIFIC
        assert decision.message

    @pytest.mark.parametrize(
        "question",
        [
            "How do I transfer money between accounts?",
            "What is the NEFT transfer limit?",
            "What are the fund transfer charges?",
            "Can I transfer money online?",
        ],
    )
    def test_questions_about_transacting_remain_answerable(self, question: str) -> None:
        """The mood separates these from the instructions above.

        Refusing them would withhold exactly the published information AUra
        exists to provide, so this guard is load-bearing in both directions.
        """
        assert classify_scope(question).verdict is ScopeVerdict.IN_SCOPE

    def test_the_possessive_is_what_distinguishes_the_two(self) -> None:
        """ "the minimum balance" is policy; "my balance" is an account query.
        One word separates them."""
        assert classify_scope("What is the minimum balance?").in_scope
        assert not classify_scope("What is my balance?").in_scope

    def test_a_refusal_names_no_internal_detail(self) -> None:
        """Abstention must not expose prompts, model names or system internals."""
        message = classify_scope("What is my account balance?").message.lower()
        for leak in ("prompt", "model", "llm", "token", "embedding", "chunk", "sql"):
            assert leak not in message

    def test_an_empty_question_is_not_refused_here(self) -> None:
        """Emptiness is retrieval's abstention to report, not a scope verdict."""
        assert classify_scope("").in_scope


class TestEveryAspectLabelExistsInEverySupportedLanguage:
    """The sentence naming an unestablished aspect is shown to the user.

    It used to be built from an English-only label and interpolated into a
    translated sentence, so a Hindi answer read "दस्तावेज़ों ने the eligibility
    criteria स्थापित नहीं किया". Translating the sentence could not fix that;
    the labels had to be translated too. This fails if an aspect is added
    without them.
    """

    def test_no_aspect_is_missing_a_translation(self) -> None:
        from app.services.answers.aspects import ASPECTS

        missing = [
            aspect.key for aspect in ASPECTS if not aspect.label_hi or not aspect.label_hi_latn
        ]

        assert missing == []

    def test_each_language_gets_its_own_label(self) -> None:
        from app.services.answers.aspects import ASPECTS
        from app.services.answers.base import Language

        for aspect in ASPECTS:
            assert aspect.label_for(Language.ENGLISH) == aspect.label
            assert aspect.label_for(Language.HINDI) == aspect.label_hi
            assert aspect.label_for(Language.HINGLISH) == aspect.label_hi_latn

    def test_a_devanagari_label_is_actually_devanagari(self) -> None:
        # Guards against an entry that was copied from the English column and
        # never translated, which the emptiness check above would not catch.
        import re

        from app.services.answers.aspects import ASPECTS

        devanagari = re.compile(r"[\u0900-\u097f]")
        for aspect in ASPECTS:
            assert devanagari.search(aspect.label_hi), aspect.key

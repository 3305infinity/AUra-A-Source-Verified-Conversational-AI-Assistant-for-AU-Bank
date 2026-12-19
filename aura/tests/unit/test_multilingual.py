"""Hindi/Hinglish query understanding: normalisation and phrase matching.

Scope note. Broad behaviour — detection accuracy, intent routing, reference
resolution across a language change, answering — is measured by
`scripts/evaluate_multilingual.py`, which runs by hand over a case table and
reports rates rather than passing or failing.

What is here instead are the invariants that must never regress silently, and
in particular the five defects that evaluation run actually found. Each had
already shipped past the existing suite, so each gets a test that fails if it
comes back:

* a short product abbreviation matching inside a longer word
* normalisation replacing rather than appending
* normalisation firing on an English question
* redundant generic terms piling up behind a specific one
* the `/answers` entry point getting no normalisation at all

The last is an integration concern and lives in
`tests/integration/test_answer_service.py`
(`TestNonEnglishQuestionsReachEnglishEvidence`); the rest are here.
"""

from __future__ import annotations

import pytest

from app.services.answers.base import Language
from app.services.assistant.multilingual import normalise_query
from app.services.assistant.topics import phrase_position, products_in_text


class TestShortFormsDoNotMatchInsideWords:
    """The defect that broke every question containing the word "card".

    `PRODUCT_LABELS` lists "rd" and "fd" because that is how people write
    them. Under the plain containment the table used before, "rd" matched
    inside "card", so `products_in_text` reported `recurring deposit` for the
    English question "What is the annual debit card fee?" — and reference
    resolution then carried a product the user had never mentioned into every
    following turn.
    """

    def test_rd_does_not_match_inside_card(self) -> None:
        assert products_in_text("What is the annual debit card fee?") == ("debit card",)

    def test_rd_does_not_match_inside_a_digit_ordinal(self) -> None:
        assert products_in_text("the 3rd instalment") == ()

    def test_rd_still_matches_when_written_alone(self) -> None:
        assert products_in_text("RD aur FD me kya antar hai?") == (
            "recurring deposit",
            "fixed deposit",
        )

    def test_a_dotted_abbreviation_matches_at_the_end_of_a_sentence(self) -> None:
        # `\b` cannot do this: "f.d." ends in a non-word character, so a
        # trailing word-boundary assertion can never match there.
        assert products_in_text("tell me about the f.d.") == ("fixed deposit",)

    def test_a_plural_still_matches(self) -> None:
        # Containment gave this for free; the bounded form has to keep it.
        assert products_in_text("what do lockers cost") == ("locker",)

    def test_a_multi_word_phrase_matches_its_plural(self) -> None:
        assert products_in_text("do savings accounts earn interest") == ("savings account",)


class TestPhrasePositionIsScriptAware:
    """Devanagari cannot use word boundaries at all.

    Python's `\\b` is defined against `\\w`, which excludes Devanagari
    combining marks, so an assertion around a word ending in a matra never
    matches. Hindi also attaches postpositions directly to the noun.
    """

    def test_a_devanagari_phrase_matches_in_an_oblique_form(self) -> None:
        assert phrase_position("बचत खाते में न्यूनतम बैलेंस", "बचत खाते") == 0

    def test_products_resolve_from_devanagari(self) -> None:
        assert products_in_text("बचत खाते में न्यूनतम बैलेंस कितना है?") == ("savings account",)

    def test_an_absent_phrase_reports_minus_one(self) -> None:
        assert phrase_position("savings account", "fixed deposit") == -1

    def test_products_are_ordered_by_position_not_by_the_table(self) -> None:
        # A caller resolving "the other one" needs mention order.
        assert products_in_text("compare a home loan with a personal loan") == (
            "home loan",
            "personal loan",
        )


class TestNormalisationAppends:
    """The core promise: the user's words are never replaced."""

    def test_the_original_is_preserved_exactly(self) -> None:
        question = "बचत खाते में न्यूनतम बैलेंस कितना होना चाहिए?"
        result = normalise_query(question)
        assert result.original == question
        assert result.normalised.startswith(question)

    def test_english_terms_are_appended_for_devanagari(self) -> None:
        result = normalise_query("बचत खाते में न्यूनतम बैलेंस कितना होना चाहिए?")
        assert "savings account" in result.normalised
        assert "minimum balance" in result.normalised
        assert result.was_augmented

    def test_every_appended_term_is_recorded_for_audit(self) -> None:
        result = normalise_query("सावधि जमा पर ब्याज दर क्या है?")
        assert result.mappings
        for mapping in result.mappings:
            assert mapping.source in result.original.lower() or mapping.source in result.original
            assert mapping.english in result.normalised
            assert mapping.script in {"devanagari", "latin"}

    def test_an_english_question_is_returned_byte_identical(self) -> None:
        question = "What is the annual debit card fee?"
        result = normalise_query(question)
        assert result.normalised == question
        assert result.mappings == ()
        assert not result.was_augmented

    def test_a_hinglish_question_written_with_english_nouns_is_untouched(self) -> None:
        # "Savings account ka minimum balance kitna hai?" is Hinglish grammar
        # around English banking nouns. There is nothing to add, and adding
        # something anyway would be the failure.
        question = "Savings account ka minimum balance kitna hai?"
        assert normalise_query(question).normalised == question

    def test_an_english_term_already_present_is_not_appended_twice(self) -> None:
        result = normalise_query("fixed deposit par byaj dar kya hai?")
        assert result.normalised.count("fixed deposit") == 1

    def test_a_generic_term_subsumed_by_a_specific_one_is_dropped(self) -> None:
        # Without this, "बचत खाते में न्यूनतम बैलेंस" produced
        # "savings account minimum balance balance account".
        result = normalise_query("बचत खाते में न्यूनतम बैलेंस कितना होना चाहिए?")
        appended = result.normalised[len(result.original) :].split()
        assert appended.count("account") == 1
        assert appended.count("balance") == 1

    def test_an_abbreviation_expands_to_its_product(self) -> None:
        result = normalise_query("Mujhe FD ke interest rates batao.")
        assert "fixed deposit" in result.normalised

    @pytest.mark.parametrize("language", [Language.ENGLISH, Language.HINDI, Language.HINGLISH])
    def test_an_empty_question_survives_every_language(self, language: Language) -> None:
        result = normalise_query("", language=language)
        assert result.original == ""
        assert result.normalised == ""
        assert not result.was_augmented

    def test_normalisation_is_idempotent(self) -> None:
        # `AssistantService` computes one for audit and `AnswerService`
        # computes the one it applies, so the function runs twice per request
        # on inputs that may already carry anchors. Running it on its own
        # output must not keep growing the query.
        once = normalise_query("बचत खाते में न्यूनतम बैलेंस कितना होना चाहिए?").normalised
        twice = normalise_query(once).normalised
        assert twice == once

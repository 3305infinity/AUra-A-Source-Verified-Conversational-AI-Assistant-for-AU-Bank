"""Regression tests built from the two real junk chunks.

Both strings below were read out of the database after the first real AU Bank
import. Neither is invented, and neither is synthetic fixture content: they
are what printing a live fee-schedule page to PDF actually produced.

Before the fix, the provider answered "What is the late payment charge on a
credit card?" with MENU_CHUNK and marked the turn `completed`.
"""

from __future__ import annotations

import pytest

from app.services.answers.providers.extractive import _relevance_tokens, _tokens
from app.services.answers.relevance import (
    UBIQUITY_RATIO,
    discriminating_terms,
    is_relevant,
)
from app.services.assistant.multilingual import normalise_query
from app.services.ingestion.chrome import (
    CHROME_MAX_CHARS,
    boilerplate_lines,
    strip_chrome,
)

# --- the real junk, verbatim from chunks of /service-fee -------------------
MASTHEAD = "Research Investor Abo us Search Login"
MASTHEAD_SHORT = "Research Investor Abo us"
MENU_CHUNK = (
    "Payment And Collection Services Savings Account Current Account NRI "
    "Accounts Debit Card Trade Finance and Services Loan"
)
FOOTER_CHUNK = (
    "AU Refer-A-Friend AU 0101 Business App Premium Banking AU Royale AU "
    "Platinum AU Royale World AU Royale Salary AU Royale Business Program"
)
# Real content from the same document, which must survive everything here.
REAL_CONTENT = "Service Fee applicable from 5th Apr 2026"
REAL_DISCLOSURE = "Terms and conditions as per respective product will apply."

QUESTION = "What is the late payment charge on a credit card?"


class TestStrippingSiteChrome:
    def test_the_masthead_repeated_on_every_page_is_removed(self) -> None:
        # It appeared as six separate chunks in one 17-chunk document.
        document = [MASTHEAD_SHORT] * 6 + [REAL_CONTENT]
        chrome = boilerplate_lines([document])
        assert MASTHEAD_SHORT.casefold() in chrome
        assert strip_chrome("\n".join(document), chrome) == REAL_CONTENT

    def test_a_footer_appearing_once_per_document_is_removed(self) -> None:
        # One occurrence each, but in every document: the cross-document
        # signal, which is the only one that can catch this.
        documents = [[FOOTER_CHUNK, f"body {i}"] for i in range(3)]
        chrome = boilerplate_lines(documents)
        assert FOOTER_CHUNK.casefold() in chrome
        assert "body 0" not in chrome

    def test_a_repeated_sentence_is_kept_however_often_it_recurs(self) -> None:
        # "Terms and conditions ... will apply." is on every page of the real
        # document and is a true disclosure. It ends in a full stop; nav runs
        # do not, and that is the whole distinction.
        documents = [[REAL_DISCLOSURE, f"body {i}"] for i in range(6)]
        assert REAL_DISCLOSURE.casefold() not in boilerplate_lines(documents)

    def test_real_content_is_never_removed(self) -> None:
        # Each document carries the same masthead but its own body, which is
        # what real documents look like. A corpus of four byte-identical
        # documents would be indistinguishable from chrome by frequency, and
        # no rule based on frequency could or should tell them apart.
        documents = [[MASTHEAD_SHORT] * 4 + [f"{REAL_CONTENT} for product {i}"] for i in range(4)]
        chrome = boilerplate_lines(documents)
        assert f"{REAL_CONTENT} for product 0".casefold() not in chrome
        assert REAL_CONTENT in strip_chrome("\n".join(documents[0]), chrome)

    def test_a_repeated_long_disclosure_survives(self) -> None:
        # Prose that recurs honestly is a disclosure, not furniture. The
        # length guard is what keeps this out of the chrome set.
        long_prose = REAL_DISCLOSURE + " " + "x" * CHROME_MAX_CHARS
        documents = [[long_prose] for _ in range(5)]
        assert long_prose.casefold() not in boilerplate_lines(documents)

    def test_twice_in_one_document_is_not_enough(self) -> None:
        # A heading may legitimately appear in a contents list and again as
        # the section itself.
        assert "a heading".casefold() not in boilerplate_lines([["A heading", "A heading"]])

    def test_no_bank_specific_string_is_required(self) -> None:
        # The same rule must work on a corpus that mentions no bank at all.
        documents = [["Cookie settings", f"unique body {i}"] for i in range(4)]
        assert "cookie settings" in boilerplate_lines(documents)

    def test_case_and_spacing_differences_still_match(self) -> None:
        chrome = boilerplate_lines([["Research  Investor"] * 3])
        assert strip_chrome("research investor\nkeep me", chrome) == "keep me"

    def test_stripping_leaves_surviving_lines_byte_identical(self) -> None:
        chrome = boilerplate_lines([[MASTHEAD] * 3])
        text = f"{MASTHEAD}\n  {REAL_CONTENT}  "
        # The kept line keeps its own spacing: this removes, never rewrites.
        assert strip_chrome(text, chrome) == f"  {REAL_CONTENT}  "

    def test_an_empty_chrome_set_changes_nothing(self) -> None:
        assert strip_chrome(MENU_CHUNK, frozenset()) == MENU_CHUNK

    def test_removal_does_not_leave_blank_line_runs(self) -> None:
        chrome = boilerplate_lines([[MASTHEAD] * 3])
        text = f"{MASTHEAD}\n{MASTHEAD}\n{REAL_CONTENT}"
        assert strip_chrome(text, chrome) == REAL_CONTENT


class TestTheRelevanceGuard:
    """The guard that stops a menu being quoted as a fee answer."""

    @staticmethod
    def _setup() -> tuple[set[str], list[set[str]]]:
        question = _tokens(QUESTION)
        # What retrieval actually returned: mostly nav, one real sentence.
        chunks = [
            _tokens(MENU_CHUNK),
            _tokens(FOOTER_CHUNK),
            _tokens(MASTHEAD),
            _tokens("Debit Card charges Savings Account Current Account Loan Card"),
            _tokens("A late payment charge of 100 rupees applies to the credit card."),
        ]
        return question, chunks

    def test_the_menu_is_rejected(self) -> None:
        # THE regression. Before the fix this sentence became a claim and the
        # turn was reported `completed`.
        question, chunks = self._setup()
        discriminating = discriminating_terms(question, chunks)
        assert not is_relevant(_tokens(MENU_CHUNK), question, discriminating)

    def test_the_masthead_is_rejected(self) -> None:
        question, chunks = self._setup()
        discriminating = discriminating_terms(question, chunks)
        assert not is_relevant(_tokens(MASTHEAD), question, discriminating)

    def test_the_real_fee_sentence_is_accepted(self) -> None:
        question, chunks = self._setup()
        discriminating = discriminating_terms(question, chunks)
        sentence = "A late payment charge of 100 rupees applies to the credit card."
        assert is_relevant(_tokens(sentence), question, discriminating)

    def test_counting_harder_would_not_have_worked(self) -> None:
        # Records why the fix is not "require two overlapping words": the menu
        # shares exactly two, so that rule would still have let it through.
        overlap = _tokens(QUESTION) & _tokens(MENU_CHUNK)
        assert overlap == {"card", "payment"}
        assert len(overlap) >= 2

    def test_one_discriminating_term_would_not_have_worked_either(self) -> None:
        # And why the fix is not "share one discriminating term": `payment`
        # is genuinely discriminating against this evidence set -- it is in
        # the menu and in the real sentence and nowhere else -- so a one-term
        # rule admitted the menu too. Coverage is what separates them.
        question, chunks = self._setup()
        discriminating = discriminating_terms(question, chunks)
        assert _tokens(MENU_CHUNK) & discriminating  # non-empty: one term matches
        assert not is_relevant(_tokens(MENU_CHUNK), question, discriminating)

    def test_the_generic_nouns_are_the_ones_discarded(self) -> None:
        question, chunks = self._setup()
        discriminating = discriminating_terms(question, chunks)
        assert "card" not in discriminating
        assert {"late", "charge", "credit"} <= discriminating

    def test_a_single_chunk_falls_back_to_plain_overlap(self) -> None:
        # One passage cannot be common relative to itself.
        question = _tokens(QUESTION)
        assert discriminating_terms(question, [_tokens(MENU_CHUNK)]) == question

    def test_it_never_rejects_everything_when_all_terms_are_common(self) -> None:
        # On a single-subject corpus every question word may be ubiquitous.
        # The guard must not become stricter than having no evidence at all.
        question = _tokens("savings account")
        chunks = [_tokens("savings account details") for _ in range(4)]
        assert discriminating_terms(question, chunks) == set()
        assert is_relevant(_tokens("savings account minimum is 5000"), question, set())

    def test_an_empty_question_matches_nothing(self) -> None:
        assert not is_relevant(_tokens(MENU_CHUNK), set(), set())

    def test_coverage_alone_would_not_have_worked_either(self) -> None:
        # Case 2's question. The menu literally reads "Savings Account Current
        # Account", so it covers two of the four terms -- half -- and a rule
        # made only of coverage would have quoted it as the minimum balance.
        question = _tokens("What is the minimum balance for a savings account?")
        chunks = [
            _tokens(MENU_CHUNK),
            _tokens(FOOTER_CHUNK),
            _tokens("Savings Account Current Account NRI Accounts"),
            _tokens("The savings account requires a minimum balance of 5000 rupees."),
        ]
        assert len(_tokens(MENU_CHUNK) & question) >= len(question) // 2
        discriminating = discriminating_terms(question, chunks)
        assert not is_relevant(_tokens(MENU_CHUNK), question, discriminating)
        assert is_relevant(
            _tokens("The savings account requires a minimum balance of 5000 rupees."),
            question,
            discriminating,
        )

    def test_a_comparison_answer_survives(self) -> None:
        # Measuring coverage against the *discriminating* terms alone rejected
        # every sentence here and produced an empty table: what makes each one
        # right is `annual`, `fee` and `account`, the common words. Found by
        # the comparison workflow test, not by inspection.
        question = _tokens(
            "Compare the annual fee and minimum balance of the savings account "
            "and current account"
        )
        sentences = [
            "The savings account requires a minimum balance of 5000 rupees.",
            "The annual fee on the current account is 750 rupees.",
        ]
        chunks = [_tokens(s) for s in sentences]
        discriminating = discriminating_terms(question, chunks)
        assert all(is_relevant(_tokens(s), question, discriminating) for s in sentences)

    def test_what_the_comparison_rule_still_costs(self) -> None:
        # Honest about the limit. In a three-sentence comparison the savings
        # account's *fee* sentence is made entirely of terms the other
        # passages also use, so it carries nothing that tells it apart and is
        # dropped. The table loses that cell rather than filling it from
        # another product, which is the safe direction but is still a loss.
        question = _tokens(
            "Compare the annual fee and minimum balance of the savings account "
            "and current account"
        )
        sentences = [
            "The annual fee on the savings account is 250 rupees.",
            "The savings account requires a minimum balance of 5000 rupees.",
            "The annual fee on the current account is 750 rupees.",
        ]
        chunks = [_tokens(s) for s in sentences]
        discriminating = discriminating_terms(question, chunks)
        assert not is_relevant(_tokens(sentences[0]), question, discriminating)

    def test_an_absent_term_still_counts(self) -> None:
        # `late` and `charge` are in none of the retrieved chunks, and that is
        # exactly why nothing retrieved answers the question. Dropping absent
        # terms was tried: it left `card` and `payment` as the whole question
        # and readmitted the menu.
        question = _tokens(QUESTION)
        chunks = [_tokens(c) for c in (MENU_CHUNK, FOOTER_CHUNK, REAL_CONTENT, REAL_DISCLOSURE)]
        discriminating = discriminating_terms(question, chunks)
        assert {"late", "charge", "credit"} <= discriminating
        assert not is_relevant(_tokens(MENU_CHUNK), question, discriminating)

    def test_the_ubiquity_ratio_is_a_definition_not_a_dial(self) -> None:
        # Pinned so a later change has to argue with this test rather than
        # quietly nudge a case into passing.
        assert UBIQUITY_RATIO == 0.5


ENGLISH_FD_CHUNK = _tokens("Fixed deposit interest rates for senior citizens are 7.75% p.a.")
HINDI_FEE_CHUNK = _tokens("वार्षिक शुल्क ₹४९९ है।")


def basis_for(question: str, chunks: list[set[str]]) -> set[str]:
    normalised = normalise_query(question)
    return _relevance_tokens(normalised, _tokens(normalised.normalised), chunks)


class TestWhatTheGuardMeasuresAgainst:
    """A question asked in another language has two spellings of its subject.

    The guard counts terms the evidence never uses, so measuring against the
    wrong spelling makes the rule unsatisfiable. Both directions were real
    failures found by the multilingual integration tests, not by inspection.
    """

    def test_a_hinglish_question_against_english_documents_uses_the_english(self) -> None:
        # Counting `mujhe` and `batao` demanded coverage of words no English
        # fee schedule contains, and the provider abstained on a question the
        # corpus answered.
        basis = basis_for("Mujhe FD ke interest rates batao.", [ENGLISH_FD_CHUNK])
        assert "mujhe" not in basis
        assert "batao" not in basis
        assert {"fixed", "deposit"} <= basis

    def test_a_hindi_question_against_hindi_documents_keeps_the_devanagari(self) -> None:
        # The opposite failure: `fee` and `annual` appear nowhere in a
        # Devanagari document, so narrowing to them abstained just as wrongly.
        basis = basis_for("वार्षिक शुल्क क्या है?", [HINDI_FEE_CHUNK])
        assert "शुल्क" in basis
        assert "fee" not in basis

    def test_the_corpus_language_is_read_off_the_evidence_not_assumed(self) -> None:
        # Same question, two corpora, two bases. Nothing here is configured.
        hindi = basis_for("वार्षिक शुल्क क्या है?", [HINDI_FEE_CHUNK])
        english = basis_for("वार्षिक शुल्क क्या है?", [_tokens("The annual fee is Rs 499.")])
        assert "शुल्क" in hindi
        assert {"annual", "fee"} <= english

    def test_evidence_sharing_nothing_leaves_the_question_as_it_was(self) -> None:
        # Neither spelling appears. The question's own words stand, and the
        # provider abstains -- which is the honest outcome.
        normalised = normalise_query("वार्षिक शुल्क क्या है?")
        unrelated = [_tokens("Branch timings are 9:30 am to 4:00 pm.")]
        assert _relevance_tokens(normalised, _tokens(normalised.normalised), unrelated) == _tokens(
            normalised.original
        )

    def test_an_english_question_keeps_every_word(self) -> None:
        # The narrowing must not reach English questions: it would discard the
        # terms whose absence is what makes the menu a non-answer.
        normalised = normalise_query(QUESTION)
        tokens = _tokens(normalised.normalised)
        assert _relevance_tokens(normalised, tokens, [_tokens(MENU_CHUNK)]) == tokens

    def test_an_expanded_abbreviation_does_not_narrow_an_english_question(self) -> None:
        # "FD" maps to "fixed deposit" here too. Narrowing on that would throw
        # away `interest` and `rates`, which are what the question is about.
        basis = basis_for("What are the FD interest rates?", [ENGLISH_FD_CHUNK])
        assert {"interest", "rates"} <= basis

    def test_a_question_with_no_recognised_terms_keeps_its_own_words(self) -> None:
        normalised = normalise_query("Yeh kya hai?")
        tokens = _tokens(normalised.normalised)
        assert _relevance_tokens(normalised, tokens, [ENGLISH_FD_CHUNK]) == tokens


class TestTheTwoFixesTogether:
    def test_chrome_removal_alone_already_drops_the_junk_chunks(self) -> None:
        document = [MASTHEAD_SHORT] * 6 + [MENU_CHUNK, FOOTER_CHUNK, REAL_CONTENT]
        other = [MENU_CHUNK, FOOTER_CHUNK, "a different page body"]
        chrome = boilerplate_lines([document, other, list(other)])
        remaining = strip_chrome("\n".join(document), chrome)
        assert MASTHEAD_SHORT not in remaining
        assert MENU_CHUNK not in remaining
        assert REAL_CONTENT in remaining

    @pytest.mark.parametrize("junk", [MENU_CHUNK, MASTHEAD, FOOTER_CHUNK])
    def test_neither_fix_lets_the_junk_answer_the_question(self, junk: str) -> None:
        question = _tokens(QUESTION)
        chunks = [
            _tokens(MENU_CHUNK),
            _tokens(FOOTER_CHUNK),
            _tokens(MASTHEAD),
            _tokens("A late payment charge of 100 rupees applies to the credit card."),
        ]
        discriminating = discriminating_terms(question, chunks)
        assert not is_relevant(_tokens(junk), question, discriminating)

    def test_half_of_an_odd_count_rounds_up(self) -> None:
        # Five discriminating terms require three, not two. `round(2.5)` is 2
        # in Python, and that off-by-one let the menu back in once already.
        five = {"late", "payment", "charge", "credit", "card"}
        assert not is_relevant({"card", "payment"}, five, five)
        assert is_relevant({"card", "payment", "late"}, five, five)

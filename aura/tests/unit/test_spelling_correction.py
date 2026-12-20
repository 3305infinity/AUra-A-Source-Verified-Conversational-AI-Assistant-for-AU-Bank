"""Correcting a misspelled question without guessing what it meant.

These tests pin the four refusals rather than the happy path, because the
happy path is not where the risk is. A spell corrector that fires too eagerly
rewrites a question the user asked correctly, and the resulting answer is
grounded, cited, confident and about something else — which is precisely the
failure this whole system exists to prevent.

The vocabulary is passed in, so nothing here touches a database. The rule that
the vocabulary may only ever contain words from documents the caller can
retrieve is a different claim, proven against real SQL in
`tests/integration/test_corpus_isolation.py`.

All vocabulary below is synthetic and describes no real institution.
"""

from __future__ import annotations

from app.services.retrieval.spelling import (
    _MAX_CORRECTIONS,
    _bounded_distance,
    correct_spelling,
)

#: Stands in for words gathered from an approved schedule of charges. "amount"
#: and "account" are both present on purpose: they are one edit apart from the
#: same common typo, which is what makes the tie test meaningful.
VOCABULARY = frozenset(
    {
        "account",
        "amount",
        "annual",
        "balance",
        "charge",
        "charges",
        "debit",
        "maintenance",
        "minimum",
        "payment",
        "savings",
        "variant",
    }
)


class TestItRescuesAMisspelledQuestion:
    def test_corrects_towards_the_corpus_spelling(self) -> None:
        result = correct_spelling("what is the anual chrge", VOCABULARY)

        assert result.was_corrected
        assert [(c.typed, c.corrected) for c in result.corrections] == [
            ("anual", "annual"),
            ("chrge", "charge"),
        ]

    def test_appends_rather_than_replacing_so_the_question_survives(self) -> None:
        # Retrieval ORs its terms, so the user's own words must stay in the
        # string: dense retrieval reads the real question, and keyword
        # retrieval additionally gets a term the index contains.
        result = correct_spelling("anual chrge", VOCABULARY)

        assert result.corrected.startswith("anual chrge")
        assert "annual" in result.corrected
        assert result.original == "anual chrge"

    def test_a_word_corrected_twice_is_appended_once(self) -> None:
        # Otherwise a doubled typo would weight a term the user never typed
        # twice in keyword ranking.
        result = correct_spelling("balence and balence", VOCABULARY)

        assert result.corrected.split().count("balance") == 1


class TestItRefusesToGuess:
    def test_leaves_a_correctly_spelled_question_untouched(self) -> None:
        question = "What is the annual charge on a debit card?"

        result = correct_spelling(question, VOCABULARY)

        assert not result.was_corrected
        assert result.corrected == question

    def test_refuses_when_two_corpus_words_are_equally_close(self) -> None:
        # "lockel" is one edit from both "locker" and "locked", and neither is
        # excluded by the opening-characters or inflection rules. The corpus
        # does not say which was meant, so neither is appended — the same
        # instinct as abstention, applied to a word.
        vocabulary = VOCABULARY | {"locker", "locked"}
        assert _bounded_distance("lockel", "locker", 1) == 1
        assert _bounded_distance("lockel", "locked", 1) == 1

        result = correct_spelling("lockel rent", vocabulary)

        assert not result.was_corrected

    def test_a_candidate_that_opens_differently_is_not_considered(self) -> None:
        # "acount" is one edit from both "account" and "amount", but only one
        # of them starts the way the typed word does. People mistype the
        # middle and end of a word far more often than its opening, so the
        # opening is evidence — and here it resolves what would otherwise be a
        # refusal into the correction the user plainly meant.
        assert _bounded_distance("acount", "amount", 1) == 1

        result = correct_spelling("acount", VOCABULARY)

        assert [(c.typed, c.corrected) for c in result.corrections] == [("acount", "account")]

    def test_does_not_correct_short_words(self) -> None:
        # The regression this encodes: asked for the "credit card late payment
        # charge", an earlier version corrected `late` to `date`, because this
        # corpus happens to contain one and not the other. `late` is a real
        # word the user meant, and rewriting it is wrong whether or not the
        # answer changes.
        result = correct_spelling("late payment charge", VOCABULARY | {"date"})

        assert not result.was_corrected

    def test_leaves_figures_and_references_alone(self) -> None:
        # A corrected digit would be a changed fact, which is the one thing
        # this system must never do.
        result = correct_spelling("is the charge 2000 or H1FY26", VOCABULARY)

        assert not result.was_corrected

    def test_does_not_correct_a_word_the_corpus_uses(self) -> None:
        # "variant" is unusual English but ordinary vocabulary in these
        # documents. Membership of the corpus is the definition of correct
        # here, not a dictionary's opinion.
        result = correct_spelling("which variant", VOCABULARY)

        assert not result.was_corrected

    def test_a_question_with_nothing_recognisable_is_left_alone(self) -> None:
        # Keyboard mashing must not be dragged towards banking vocabulary.
        result = correct_spelling("qwrtyp zxcvbn plmokn", VOCABULARY)

        assert not result.was_corrected

    def test_stops_after_the_correction_cap(self) -> None:
        # A question needing six corrections is not a typo — it is another
        # language or noise — and appending six guesses would make retrieval
        # worse, not better.
        query = "anual chrge balence savigns paymnt mimimum"

        result = correct_spelling(query, VOCABULARY)

        assert len(result.corrections) <= _MAX_CORRECTIONS

    def test_an_empty_vocabulary_corrects_nothing(self) -> None:
        # A tenant with no approved documents has no basis for any correction,
        # and must not fall back to a dictionary.
        result = correct_spelling("anual chrge", frozenset())

        assert not result.was_corrected


class TestTheGuardsTheBenchmarkForced:
    """Every case here is a false correction the live benchmark actually made.

    The first version of this module allowed two edits on longer words. Run
    over the real approved corpus, it rewrote ordinary English that a
    354-word corpus simply does not contain into unrelated banking vocabulary.
    No wrong answer resulted — grounding held and the run stayed at zero
    unsupported claims — but each of these is wrong on its own terms, and on a
    larger corpus the same rule would eventually produce a correctly cited
    answer about the wrong product.
    """

    #: Vocabulary chosen so each false correction's target is present, which
    #: is what made it reachable in the first place.
    CORPUS = frozenset(
        {
            "levied",
            "company",
            "lower",
            "level",
            "spare",
            "document",
            "documents",
            "citizen",
            "citizens",
            "offers",
            "other",
            "balance",
            "charge",
        }
    )

    def test_two_edits_apart_is_not_a_typo(self) -> None:
        # `revised` -> `levied`, and `compare` -> `company`, both observed.
        for question in ("are the revised fees applicable", "compare two products"):
            assert not correct_spelling(question, self.CORPUS).was_corrected

    def test_a_real_product_name_is_not_rewritten(self) -> None:
        # `locker` -> `lower`, observed. A safe deposit locker is a real AU
        # Bank product; the corpus just has no document about one yet.
        assert not correct_spelling("what is the locker rent", self.CORPUS).was_corrected

    def test_a_word_that_opens_differently_is_not_a_typo(self) -> None:
        # `saare` -> `spare`, observed. One edit apart, but Hinglish "saare"
        # is not a misspelling of "spare" and the opening says so.
        assert not correct_spelling("saare charges batao", self.CORPUS).was_corrected

    def test_a_plural_is_not_a_misspelling_of_its_singular(self) -> None:
        # `documents` -> `document` and `citizens` -> `citizen`, both observed.
        # Postgres full-text search stems both sides to the same lexeme, so
        # the keyword half already matches and the correction buys nothing.
        for question in ("what documents are required", "senior citizens offer"):
            assert not correct_spelling(question, self.CORPUS).was_corrected

    def test_a_transposition_still_counts_as_one_edit(self) -> None:
        # The budget had to tighten to one edit, so transposition has to be
        # worth one — it is the most common shape of typo, and plain
        # Levenshtein scores it the same as two unrelated substitutions.
        result = correct_spelling("minimum balnace", self.CORPUS)

        assert [(c.typed, c.corrected) for c in result.corrections] == [("balnace", "balance")]


class TestTheDistanceBound:
    def test_reports_the_distance_it_found(self) -> None:
        assert _bounded_distance("balence", "balance", 2) == 1

    def test_abandons_a_comparison_once_it_exceeds_the_budget(self) -> None:
        # The bound is what makes scanning a large vocabulary per token
        # affordable; without it this would be a full matrix every time.
        assert _bounded_distance("savings", "maintenance", 2) is None

    def test_a_length_gap_wider_than_the_budget_is_rejected_immediately(self) -> None:
        assert _bounded_distance("fee", "maintenance", 2) is None

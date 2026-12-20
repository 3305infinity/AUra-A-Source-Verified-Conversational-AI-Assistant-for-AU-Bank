"""A function word must be a function word in every language we accept.

The relevance guard measures how much of a question a sentence covers. That
only works if "the question" has been reduced to the words that carry topic,
so the stopword list is load-bearing: anything left in it that documents never
use makes the guard harder to satisfy, and a term absent from every passage is
*also* trivially rare, so it lands in the discriminating set as well. Both
effects push the same way, towards abstaining.

That is what happened to Hinglish. `how`, `much`, `do` and `will` were listed;
`kitna`, `karna` and `padega` were not. Measured against the live corpus,

    Minimum balance kitna maintain karna padega?

was read as a six-content-word question whose discriminating terms were
`karna`, `kitna`, `padega` and `maintain` -- three of which appear in **zero**
approved chunks, because documents do not ask questions. The English spelling
of the same question was unaffected, which is what makes this a defect in
Hinglish support rather than an opinion about thresholds.

These tests pin the rule that keeps the list honest rather than the specific
words: **a Hinglish or Devanagari term belongs in the list only if its English
counterpart is already there.** They would have failed before the fix.
"""

from __future__ import annotations

import pytest

from app.services.answers.providers.extractive import _STOPWORDS, _tokens

#: (english, hinglish, devanagari-or-None). Each English word is one that was
#: already in the list before this fix, so every row is a parity claim and not
#: a new opinion about what carries meaning.
PARITY = [
    ("what", "kya", "क्या"),
    ("is", "hai", "है"),
    ("are", "hain", "हैं"),
    ("of", "ka", "का"),
    ("to", "ko", "को"),
    ("from", "se", "से"),
    ("much", "kitna", "कितना"),
    ("do", "karna", "करना"),
    ("will", "padega", "पड़ेगा"),
    ("me", "mujhe", "मुझे"),
    ("my", "mera", "मेरा"),
    ("you", "aap", "आप"),
    ("who", "kaun", "कौन"),
    ("where", "kahan", "कहाँ"),
    ("when", "kab", "कब"),
    ("why", "kyun", "क्यों"),
    ("in", "mein", "में"),
    ("on", "par", "पर"),
    ("and", "aur", "और"),
    ("this", "ye", "यह"),
    ("that", "wo", "वह"),
]


class TestTheListCoversEveryLanguageWeAccept:
    @pytest.mark.parametrize(("english", "hinglish", "devanagari"), PARITY)
    def test_a_function_word_is_dropped_in_all_three_spellings(
        self, english: str, hinglish: str, devanagari: str | None
    ) -> None:
        assert english in _STOPWORDS, f"precondition: {english!r} should already be listed"
        assert hinglish in _STOPWORDS, f"{hinglish!r} is {english!r} in Hinglish"
        if devanagari:
            assert devanagari in _STOPWORDS, f"{devanagari!r} is {english!r} in Devanagari"


class TestTheHinglishQuestionThatFailed:
    QUESTION = "Minimum balance kitna maintain karna padega?"

    def test_the_question_reduces_to_its_subject(self) -> None:
        assert _tokens(self.QUESTION) == {"minimum", "balance", "maintain"}

    def test_none_of_the_interrogative_words_survive(self) -> None:
        for word in ("kitna", "karna", "padega"):
            assert word not in _tokens(self.QUESTION)

    def test_it_reduces_to_the_same_terms_as_its_english_spelling(self) -> None:
        """The point of the fix: the two spellings become one question."""
        english = _tokens("What minimum balance do I have to maintain?")
        hinglish = _tokens(self.QUESTION)
        assert hinglish <= english, f"hinglish kept extra words: {hinglish - english}"


class TestTheRuleForAddingAWord:
    def test_a_vocative_with_no_english_counterpart_stays_out(self) -> None:
        """`bhai` contributes nothing either, and is still not listed.

        Deliberate. The moment the list accepts words on the grounds that they
        feel unimportant, it becomes a dial for making cases pass. It accepts
        words only on the grounds that the same word is already in it.
        """
        assert "bhai" not in _STOPWORDS
        assert "please" not in _STOPWORDS

    def test_banking_nouns_are_never_stopwords(self) -> None:
        for word in ("balance", "charge", "fee", "account", "savings", "minimum", "khata"):
            assert word not in _STOPWORDS

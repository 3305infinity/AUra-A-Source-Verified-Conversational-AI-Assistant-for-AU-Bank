"""Claim text: no Markdown structure, no mid-word truncation.

Two defects, both visible in the shipped demo.

1. `"### Debit card charges (FICTIONAL)"` was quoted back as a *claim*, with a
   citation. A heading labels the statements under it; presenting one as a
   finding asserts something the document never asserted, and the rendered
   hashes made the answer look broken as well.

2. `"nk waives the annual maintenance charge for account holders aged 60"` —
   "Example Bank waives ..." with the first eight characters gone, because the
   chunk overlap was a raw character slice that landed inside a word.

The constraint that shapes both fixes: **nothing rewrites claim text.** The
backend marks a claim `verbatim` when it appears word for word in a cited
chunk, so editing the string here would leave that flag describing a sentence
that no longer exists. Structure is therefore *excluded from selection*, and
the overlap is cut at a word boundary — neither touches the text of a claim
that does get made.
"""

from __future__ import annotations

import pytest

from app.services.answers.providers.extractive import _is_structure, _sentences
from app.services.ingestion.chunking import ChunkingConfig, _apply_overlap, _overlap_tail


class TestStructuralMarkdownIsNotAClaim:
    @pytest.mark.parametrize(
        "line",
        [
            "### Debit card charges (FICTIONAL)",
            "# Schedule of Charges",
            "###### Deep heading that is quite long indeed",
            "|---|---|",
            "| :--- | ---: | :---: |",
            "-----------------------------",
            "=============================",
            "* * * * * * * * * * * * * * *",
        ],
    )
    def test_structure_is_excluded(self, line: str) -> None:
        assert _is_structure(line)

    def test_headings_do_not_reach_the_claim_candidates(self) -> None:
        passage = (
            "### Debit card charges (FICTIONAL)\n"
            "The annual maintenance charge is 123 sample-rupees per year."
        )
        sentences = _sentences(passage)
        assert not any(piece.startswith("#") for piece in sentences)
        assert any("123 sample-rupees" in piece for piece in sentences)


class TestContentIsNotMistakenForStructure:
    """The filter must not eat the answer while tidying the formatting."""

    @pytest.mark.parametrize(
        "line",
        [
            # A table *data* row carries the fee a user asked for.
            "| Annual maintenance, Example Classic debit card | 123 sample-rupees |",
            "| Replacement card | 77 sample-rupees | within 7 days |",
            "The annual debit card fee is Rs. 199.",
            # A hash that is not a heading.
            "#2 charges apply to this account from April.",
            "A sentence with - a dash - inside it stays a sentence.",
            "**Important:** the maintenance charge is 123 per year.",
            "शुल्क 199 रुपये प्रति वर्ष है और यह कर सहित है।",
            "Fees range from 100 to 500 — see the schedule for details.",
        ],
    )
    def test_content_survives(self, line: str) -> None:
        assert not _is_structure(line)

    def test_currency_and_numbers_are_preserved_through_selection(self) -> None:
        passage = "| Replacement card, Example Classic | 77 sample-rupees | 7 days |"
        assert any("77 sample-rupees" in piece for piece in _sentences(passage))

    def test_a_short_real_sentence_still_survives_the_length_floor(self) -> None:
        # The whole-passage fallback is what lets a chunk shorter than the
        # 25-character floor still be quoted. It must keep working.
        assert _sentences("The fee is 199.") == ["The fee is 199."]

    def test_a_passage_of_only_structure_yields_no_claim(self) -> None:
        # The fallback must not resurrect what the filter just rejected:
        # a chunk of pure structure has nothing quotable, and saying so is
        # correct. Zero claims routes to abstention, not to a bogus finding.
        assert _sentences("### Debit card charges\n|---|---|") == []


class TestOverlapStartsAtAWord:
    def test_a_word_is_never_cut_in_half(self) -> None:
        assert _overlap_tail("Example Bank waives the annual maintenance charge", 20) == (
            "maintenance charge"
        )

    def test_a_tail_that_already_starts_at_a_word_is_unchanged_in_meaning(self) -> None:
        assert _overlap_tail("alpha beta gamma", 11) == "beta gamma"

    def test_an_unbroken_token_keeps_its_slice(self) -> None:
        # A URL or a long identifier has no whitespace to advance to.
        # Dropping the overlap entirely would lose context for no gain.
        assert _overlap_tail("a" * 30, 10) == "a" * 10

    def test_the_tail_never_grows(self) -> None:
        previous = "the annual maintenance charge for account holders"
        assert len(_overlap_tail(previous, 20)) <= 20

    def test_applied_overlap_produces_no_mid_word_opening(self) -> None:
        config = ChunkingConfig(chunk_size=60, chunk_overlap=20)
        pieces = [
            "Example Bank waives the annual maintenance charge",
            "for account holders aged 60 and above.",
        ]
        joined = _apply_overlap(pieces, config)
        # The regression: the second piece used to open with "nk waives".
        assert not joined[1].startswith("nk ")
        first_word = joined[1].split(" ", 1)[0]
        assert first_word in {"maintenance", "charge", "annual", "the", "for"}

    @pytest.mark.parametrize(
        "previous",
        [
            "Example Bank waives the annual maintenance charge",
            "वार्षिक रखरखाव शुल्क एक सौ तेईस रुपये है और यह कर सहित है",
            "Fees of 123 sample-rupees apply from the first of April",
        ],
    )
    def test_the_tail_always_begins_a_whole_word(self, previous: str) -> None:
        # The invariant behind both scripts: whatever the slice cut through,
        # the text handed to the next chunk starts where a word starts.
        tail = _overlap_tail(previous, 20)
        assert previous.endswith(tail)
        assert previous[: -len(tail)].endswith(" ")

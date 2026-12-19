"""Layout and indicators, pinned against the transcript that prompted them.

The demo showed this, on one line:

    | Minimum quarterly balance, Example Everyday Savings | 4,321 … | ###
    Debit card charges Eligibility for an Example Everyday Savings account
    requires the applicant to | Replacement card, Example Classic | 77 … |

Nothing in the evidence was wrong. Claims were joined with a single space, so
Markdown table rows ran together into something that parsed as neither a
table nor a sentence; and one claim ended mid-sentence because the sentence
it was quoted from spanned a chunk boundary.

Every test here checks that the layer *does not touch the text*. That is the
property that keeps `verbatim` honest, and it is easier to break than the
layout rules themselves -- the tempting fix for every one of these cases is
to rewrite the claim.

All content is synthetic. Nothing here measures AU Bank.
"""

from __future__ import annotations

import pytest

from app.services.answers.presentation import (
    begins_mid_sentence,
    is_table_row,
    is_truncated,
    layout_claims,
)

ROW_A = "| Minimum quarterly balance, Everyday Savings | 4,321 rupees |"
ROW_B = "| Replacement card, Classic | 77 rupees |"
PROSE = "The annual maintenance fee is 199 rupees plus applicable taxes."


class TestRecognisingATableRow:
    @pytest.mark.parametrize("text", [ROW_A, ROW_B, "|a|b|", "  | a | b |  "])
    def test_a_row_is_recognised(self, text: str) -> None:
        assert is_table_row(text)

    @pytest.mark.parametrize(
        "text",
        [
            PROSE,
            "",
            "   ",
            "### Debit card charges",
            # A pipe inside prose is not a row. Treating it as one would put
            # an ordinary sentence on a line by itself for no reason.
            "Choose savings | current when opening the account.",
            "| unterminated",
            "unstarted |",
        ],
    )
    def test_prose_is_not(self, text: str) -> None:
        assert not is_table_row(text)

    @pytest.mark.parametrize("text", ["|---|---|", "| :-: | --- |", "|-|"])
    def test_a_delimiter_row_is_not_content(self, text: str) -> None:
        # It carries no information, so grouping it with real rows would give
        # a reader a line that says nothing.
        assert not is_table_row(text)

    def test_a_complete_multi_line_table_is_not_a_bare_row(self) -> None:
        # It already carries its own structure. Treating it as a fragment
        # would group it with a neighbour it has nothing to do with.
        assert not is_table_row("| a | b |\n|---|---|\n| 1 | 2 |")


class TestRecognisingATruncatedClaim:
    @pytest.mark.parametrize(
        "text",
        [
            "Eligibility for an Everyday Savings account requires the applicant to",
            "The fee is waived for customers aged 60 and",
            "वार्षिक शुल्क",
        ],
    )
    def test_a_severed_sentence_is_flagged(self, text: str) -> None:
        assert is_truncated(text)

    @pytest.mark.parametrize(
        "text",
        [
            PROSE,
            "Is the fee waived?",
            "The charges are as follows:",
            "Rates apply; terms vary.",
            # Devanagari danda and double danda end a Hindi sentence. Flagging
            # these would report every Hindi answer as cut off.
            "वार्षिक शुल्क 199 रुपये है।",
            "शर्तें लागू॥",
        ],
    )
    def test_a_complete_sentence_is_not(self, text: str) -> None:
        assert not is_truncated(text)

    @pytest.mark.parametrize("text", [ROW_A, "### Annual fees", "- A bullet", "> Quoted"])
    def test_structure_that_never_takes_a_full_stop_is_not_flagged(self, text: str) -> None:
        # A row ends with a pipe because that is how rows end, not because
        # anything was cut off.
        assert not is_truncated(text)

    @pytest.mark.parametrize(
        "text",
        ['He said "the fee applies."', "(Terms apply.)", "The rate is 9%…"],
    )
    def test_a_closing_mark_after_the_full_stop_is_seen_through(self, text: str) -> None:
        assert not is_truncated(text)

    def test_empty_text_is_not_reported_as_truncated(self) -> None:
        assert not is_truncated("")
        assert not is_truncated("   ")


class TestRecognisingAClaimThatStartsMidSentence:
    @pytest.mark.parametrize(
        "text",
        [
            # The exact string the demo screenshot showed: the tail of
            # "Example Bank waives…", with "Example Ba" left in the previous
            # chunk.
            "nk waives the annual maintenance charge for account holders aged 60.",
            "requires the applicant to hold a minimum quarterly balance.",
            "and the fee is waived thereafter.",
        ],
    )
    def test_a_severed_opening_is_flagged(self, text: str) -> None:
        assert begins_mid_sentence(text)

    @pytest.mark.parametrize(
        "text",
        [
            PROSE,
            "Is the fee waived?",
            "AU Bank publishes its schedule of charges quarterly.",
            "199 rupees plus applicable taxes.",
            "₹199 plus applicable taxes.",
            '"The fee applies," the schedule says.',
            "(Terms apply.)",
        ],
    )
    def test_a_whole_opening_is_not(self, text: str) -> None:
        assert not begins_mid_sentence(text)

    @pytest.mark.parametrize(
        "text",
        [
            "…the ellipsis here is already the elision marker.",
            "...so is this one.",
        ],
    )
    def test_text_that_already_marks_its_own_elision_is_left_alone(self, text: str) -> None:
        # Not because the sentence is whole -- it plainly is not -- but
        # because the marker is already there and saying it twice helps
        # nobody.
        assert not begins_mid_sentence(text)

    @pytest.mark.parametrize(
        "text",
        [
            "वार्षिक शुल्क 199 रुपये है।",
            "शुल्क माफ किया जाता है",
            "खाता खोलने के लिए",
        ],
    )
    def test_devanagari_is_never_flagged(self, text: str) -> None:
        # Devanagari has no case, so there is no signal to read. Guessing
        # would stamp "[…]" on every whole Hindi sentence, which is a worse
        # outcome than missing the occasional cut one.
        assert not begins_mid_sentence(text)

    @pytest.mark.parametrize(
        "text",
        [
            ROW_A,
            "| minimum balance | 4,321 rupees |",
            "### annual fees",
            "- waived for senior citizens",
            "* waived for senior citizens",
            "> quoted from the schedule",
        ],
    )
    def test_structure_is_not_prose_and_is_not_flagged(self, text: str) -> None:
        # A table cell or a bullet starts lowercase all the time. Flagging
        # them would put the marker on most rows of a fee schedule.
        assert not begins_mid_sentence(text)

    def test_empty_text_is_not_flagged(self) -> None:
        assert not begins_mid_sentence("")
        assert not begins_mid_sentence("   ")

    def test_both_ends_can_be_cut_at_once(self) -> None:
        # A chunk taken from the middle of a long sentence loses both halves.
        severed = "nk waives the annual maintenance charge for holders aged"
        assert begins_mid_sentence(severed)
        assert is_truncated(severed)

    def test_it_never_alters_the_text(self) -> None:
        text = "  nk waives the charge.  "
        begins_mid_sentence(text)
        assert text == "  nk waives the charge.  "


class TestLayout:
    def test_adjacent_table_rows_stay_in_one_block(self) -> None:
        # The defect itself: these two used to arrive joined by a space.
        assert layout_claims([ROW_A, ROW_B]) == f"{ROW_A}\n{ROW_B}"

    def test_prose_claims_become_separate_paragraphs(self) -> None:
        assert layout_claims([PROSE, "A second statement."]) == (f"{PROSE}\n\nA second statement.")

    def test_a_row_beside_prose_is_still_separated(self) -> None:
        assert layout_claims([PROSE, ROW_A]) == f"{PROSE}\n\n{ROW_A}"
        assert layout_claims([ROW_A, PROSE]) == f"{ROW_A}\n\n{PROSE}"

    def test_a_run_of_rows_broken_by_prose_regroups_after_it(self) -> None:
        assert layout_claims([ROW_A, ROW_B, PROSE, ROW_A, ROW_B]) == (
            f"{ROW_A}\n{ROW_B}\n\n{PROSE}\n\n{ROW_A}\n{ROW_B}"
        )

    def test_no_header_row_is_invented_for_a_group(self) -> None:
        # GFM needs a header and a delimiter to render a table. Supplying
        # them would label the bank's own figures with column names the bank
        # never wrote, so the rows are placed and left unrendered instead.
        assert "---" not in layout_claims([ROW_A, ROW_B])

    def test_not_one_character_of_any_claim_changes(self) -> None:
        # The property the whole module exists to preserve. Every claim is
        # marked `verbatim`, and reformatting one would make that a lie.
        claims = [
            ROW_A,
            PROSE,
            "Eligibility requires the applicant to",
            "वार्षिक शुल्क 199 रुपये है।",
        ]
        laid_out = layout_claims(claims)

        for claim in claims:
            assert claim in laid_out
        # And nothing was added beyond the separators.
        assert laid_out.replace("\n", "") == "".join(claims)

    def test_hindi_text_survives_unchanged(self) -> None:
        hindi = "अधिकतम शेष राशि 5,000 रुपये है।"
        assert layout_claims([hindi, PROSE]) == f"{hindi}\n\n{PROSE}"

    def test_surrounding_whitespace_is_trimmed_but_inner_text_is_not(self) -> None:
        assert layout_claims(["  spaced out  "]) == "spaced out"
        assert layout_claims(["two  inner   spaces."]) == "two  inner   spaces."

    @pytest.mark.parametrize("claims", [[], [""], ["", "   "]])
    def test_nothing_to_lay_out_is_the_empty_string(self, claims: list[str]) -> None:
        assert layout_claims(claims) == ""

    def test_a_single_claim_is_returned_as_is(self) -> None:
        assert layout_claims([PROSE]) == PROSE

    def test_blank_claims_do_not_leave_stray_separators(self) -> None:
        assert layout_claims([PROSE, "", "A second statement."]) == (
            f"{PROSE}\n\nA second statement."
        )

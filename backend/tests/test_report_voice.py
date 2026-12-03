"""What a writer is told about the voice of a finished report: no notes to itself, caveats beside the
statement they qualify, and a conclusion as wide as its evidence.

A shampoo report printed "the assessment was given in the previous paragraph and is not repeated here"
as a data-quality axis, "the reference years … are not recorded here" (the checks prompt's own example,
nearly word for word) and "not documented in the study data; the selection is described here as it
stands" (the methods prompt's own wording). Its conclusions opened on "the ranking of the phases is
robust" above evidence for one phase on one indicator, and the generic data, the excluded hot water and
the surfactant proxies stood in nearly every chapter. These tests hold the wording that reaches the
model; whether a model follows it was measured on one before it shipped.
"""
from __future__ import annotations

from prism_lca.engine import report_prompts
from prism_lca.engine.report_prompts import DEFAULT_PROMPTS


def _invariants() -> str:
    return report_prompts.build_brief({"id": "s", "kind": "lcia"}, {"lang": "en", "sections": []}, {})[
        "invariants"
    ]


def test_a_writer_is_told_not_to_print_notes_to_itself():
    invariants = _invariants()
    assert "the document's own bookkeeping" in invariants
    assert "\"according to the study\"" in invariants
    # A missing fact is still said — as a fact about the study, not about the writer's material. As a
    # shape: a concrete example ("no intended audience") is copied into studies that do name one.
    assert "the study gives no <the missing fact>" in invariants


def test_the_chapter_prompts_no_longer_hand_over_the_sentences_they_got_back():
    checks = DEFAULT_PROMPTS["interpretation_checks"]
    assert "are not recorded here" not in checks
    assert "as a fact about the study" in checks
    # An axis with nothing left after the paragraphs above is left out, not filled with a pointer.
    assert "leave its line out" in checks
    # A versioned name is a documented version ("CML v4.8 2016" is not a gap), and an unversioned one —
    # a method of the author's own, "Cumulative Energy Demand" — still is.
    assert "a name such as “CML v4.8 2016” carries one" in checks
    assert "neither the name nor anything else records a version, that is the gap" in checks

    methods = DEFAULT_PROMPTS["methods"]
    assert "as it stands" not in methods and "does not document" not in methods
    assert "the study gives no reason for choosing these indicators" in methods


def test_a_caveat_stays_with_the_statement_it_qualifies():
    invariants = _invariants()
    assert "standing caveats are shared out the same way" in invariants
    assert "not repeated as a general reminder" in invariants
    # The one short caveat sentence that must not fall away with the reminders.
    assert "The caution on a difference below the significance threshold is not such a caveat" in invariants


def test_a_conclusion_says_what_holds_as_far_as_it_was_shown():
    conclusions = DEFAULT_PROMPTS["conclusions"]
    assert "Say what holds, exactly as far as it was shown" in conclusions
    assert "what is robust" not in conclusions
    # Conditioning a conclusion stays the move it was; this sharpens it, it does not replace it.
    assert "Condition the conclusion" in conclusions


def test_the_writer_writes_as_the_one_who_carried_out_the_study():
    invariants = _invariants()
    # A writer outside the study cites it as a document ("according to the study's limitations"). The
    # author's stance comes with the voice of a technical report, so it does not turn into "we"/"I".
    assert "Write as the one who carried out the study, in the impersonal voice of a technical report" in invariants
    # Knowing the study is not knowing only what was recorded: the reading of the results stays the
    # writer's own expertise, so the stance must not cost the interpretation.
    assert "What the results mean is your own expertise as an LCA practitioner" in invariants
    # A figure quoted from the study's own records keeps what it is — an estimate stays an estimate —
    # without "per the study"; one the study took from a named source keeps that source.
    assert "an estimate stays an estimate, and a figure taken from a named source keeps that source" in invariants
    assert "attributing helps" not in invariants
    assert "the modeller wrote" not in invariants

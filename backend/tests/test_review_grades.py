"""The grade of a review's findings: read from the group headings the reviewer writes, kept with the review, and
handed on to the review priority — for a model published before the grade was kept, from the review log."""
import pytest

from prism_lca.engine import review_log
from prism_lca.engine.review_log import ReviewLogStore, gate_evidence, grades_at
from prism_lca.orchestration import review, setting_doubts


def grades(text):
    return {f["id"]: f["grade"] for f in review_log.review_findings(text)["findings"]}


@pytest.mark.parametrize("b, s, w", [
    ("## Blocking", "## Should fix", "## Worth a look"),
    ("**Blocking**", "**Should fix**", "**Worth a look**"),
    ("**Blocking:**", "**Should fix**:", "### 3. Worth a look (minor)"),
    ("Blocking", "Should fix:", "WORTH A LOOK"),
    ("### **1. Blocking**", "**2. Should fix**", "3. **Worth a look:**"),
    ("## \U0001f534 Blocking issues", "2. **Should fix**", "**Worth a look** \u2014 minor points"),
])
def test_a_finding_has_the_grade_of_the_heading_above_it(b, s, w):
    text = f"{b}\n\n[F1] One.\n- detail\n\n{s}\n- [F2] Two.\n**[F3]**\nThree.\n\n{w}\n[F4] Four."
    assert grades(text) == {"F1": "blocking", "F2": "should_fix", "F3": "should_fix", "F4": "worth_a_look"}


def test_a_sentence_that_starts_with_the_words_opens_no_group():
    text = ("Blocking is reserved for evidence quoted in full.\n[F1] One.\n## Should fix\n[F2] Two.\n"
            "- This becomes Blocking once published.\n- Blocking: only with the sum quoted.\nBlocking findings would need more.\n[F3] Three.")
    assert grades(text) == {"F1": None, "F2": "should_fix", "F3": "should_fix"}


REVIEW = "## Blocking\n[F1] Zinc is missing.\n## Should fix\n[F2] No scenario.\n## Worth a look\n[F3] Run settings: [S1] goal."


def test_the_gate_reads_the_grade_also_from_a_review_stored_without_it(project):
    store = ReviewLogStore()
    store.record_review("Shampoo", REVIEW, model_fingerprint="h1", fp_schema=1)
    want = ["blocking", "should_fix", "worth_a_look"]
    assert [f["grade"] for f in gate_evidence("Shampoo")["findings"]] == want
    old = store.list("Shampoo")
    for f in old[0]["findings"]:
        del f["grade"]
    store.restore_database("Shampoo", old)
    assert [f["grade"] for f in gate_evidence("Shampoo")["findings"]] == want
    zinc = [{"id": "F1", "finding": "Zinc is missing."}]
    assert grades_at(store.list("Shampoo"), "h1", zinc)["F1"] == "blocking"
    # A review of another state of the model says nothing about the one published.
    assert grades_at(store.list("Shampoo"), "h2", zinc) == {} == grades_at([], "h1", zinc) == grades_at(old, "", zinc)


def test_a_later_review_of_the_same_state_does_not_lend_its_grades_to_other_findings(project):
    store = ReviewLogStore()
    store.record_review("Shampoo", REVIEW, model_fingerprint="h1", fp_schema=1)
    store.record_review("Shampoo", "## Worth a look\n[F1] The name is long.", model_fingerprint="h1", fp_schema=1)
    zinc = [{"id": "F1", "finding": "Zinc is missing."}]
    assert grades_at(store.list("Shampoo"), "h1", zinc)["F1"] == "blocking"
    assert grades_at(store.list("Shampoo"), "h1", [{"id": "F1", "finding": "Something else."}]) == {}


def test_a_model_published_without_grades_gets_them_from_the_review_of_that_state(project):
    ReviewLogStore().record_review("Shampoo", REVIEW, model_fingerprint="h1", fp_schema=1)

    def entry():
        return {"model": "Shampoo", "fingerprint": "f1", "signals": {"review": {"findings": 3, "open": [
            {"id": "F1", "finding": "Zinc is missing."}, {"id": "F3", "finding": "Run settings: [S1] goal."}]}}}

    known, other = entry(), entry()
    review._with_grades([known], {("Shampoo", "f1"): "h1"})
    assert [f["grade"] for f in known["signals"]["review"]["open"]] == ["blocking", "run_settings"]
    review._with_grades([other], {("Shampoo", "f1"): "h2"})
    assert [f["grade"] for f in other["signals"]["review"]["open"]] == [None, "run_settings"]


def test_the_doubts_about_the_run_settings_are_a_grade_of_their_own_in_any_group():
    assert review._open_finding({"id": "F1", "finding": "Run settings: [S1] goal."}, "blocking")["grade"] == "run_settings"
    assert not setting_doubts.is_settings_line("Run settings are overridden: distribution is modelled.")
    assert review._open_finding({"id": "F1", "finding": "x"}, "grave")["grade"] is None


def test_the_programs_finding_about_the_literature_range_takes_no_group():
    # Appended after the last group, whichever that is.
    text = "## Blocking\n[F1] Zinc is missing.\n\n[F2] Reference range: compared with published studies \u2026"
    found = review_log.review_findings(text)["findings"]
    assert [review._open_finding(f, f["grade"])["grade"] for f in found] == ["blocking", "reference_range"]

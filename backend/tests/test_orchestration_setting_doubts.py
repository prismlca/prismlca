"""The reviewers' doubts about a run's settings, read from its pilots' reviews (orchestration/setting_doubts.py).

A reviewer inside a batch run puts its doubts about the settings themselves in one "Run settings:" finding, each
doubt starting with the tag of the setting it doubts; what each tag named is recorded with the review. The release
shows them per setting, counted once per pilot, and lists the pilots whose review it could not read apart.
"""
from __future__ import annotations

from prism_lca.engine.review_log import MAX_REVIEW_CHARS, ReviewLogStore
from prism_lca.orchestration.setting_doubts import collect, doubts_of

TAGS = {"S1": "Goal", "S3": "System boundary", "S6": "Impact methods", "S10": "Distribution"}


def _review(line: str) -> str:
    return (f"## Blocking\nNone.\n\n## Should fix\n\n[F1] **Distribution is modelled although [S10] excludes it.**\n"
            f"- The process ships 300 km.\n\n## Worth a look\n\n{line}\n")


def test_the_line_is_read_in_the_markup_reviewers_write_and_split_into_tagged_doubts():
    for line in ("[F9] Run settings: [S1] a public overview from estimates; [S3]/[S10] no use phase",
                 "**[F9] Run settings:** [S1] a public overview from estimates; [S3]/[S10] no use phase",
                 "[F9] **Run settings:** [S1] a public overview from estimates; [S3], [S10] no use phase",
                 "- [F9] Run settings: [S1] a public overview from estimates; [S3] and [S10] no use phase"):
        assert doubts_of(_review(line)) == [
            {"tags": ["S1"], "text": "a public overview from estimates"},
            {"tags": ["S3", "S10"], "text": "no use phase"},
        ], line


def test_only_the_leading_tag_places_a_doubt_and_a_doubt_without_one_keeps_its_words():
    doubts = doubts_of(_review("[F9] Run settings: [S1] public, although [S9] bans web research; per kg is odd"))
    # A tag inside the sentence is a reference, not the setting the doubt is about.
    assert doubts == [{"tags": ["S1"], "text": "public, although [S9] bans web research"},
                      {"tags": [], "text": "per kg is odd"}]


def test_bold_markup_and_a_list_after_a_blank_line_lose_no_doubt():
    for line in ("[F9] **Run settings**: [S1] a public overview", "### **[F9] Run settings:**\n\n- [S1] a public overview",
                 "*[F9] Run settings:* [S1] a public overview"):
        assert doubts_of(_review(line)) == [{"tags": ["S1"], "text": "a public overview"}], line
    # The list ends at the next finding.
    assert doubts_of("[F9] Run settings:\n- [S1] public\n- [F10] The lid.") == [{"tags": ["S1"], "text": "public"}]


def test_a_finding_about_the_model_is_not_the_line_and_a_review_without_it_has_no_doubts():
    # A departure from a setting is the model's finding, whatever its first words.
    assert doubts_of(_review("[F4] Run settings are overridden in the goal text.")) is None
    assert doubts_of("[F0] No findings.") is None
    # The doubts as a list under an empty line are read too.
    assert doubts_of("[F5] Run settings:\n- [S1] public overview\n- [S6] no biogenic CO2\n\n[F6] Other.") == [
        {"tags": ["S1"], "text": "public overview"}, {"tags": ["S6"], "text": "no biogenic CO2"}]


def _pilot(task_id: str, database: str | None, chat: str | None = "chat-1", product: str | None = None) -> dict:
    return {"task_id": task_id, "product": product or database, "family": "Shampoo", "database": database,
            "chat_id": chat}


def test_the_doubts_are_counted_once_per_pilot_and_setting_from_each_pilots_own_review(project):
    store = ReviewLogStore()
    store.record_review("m1", _review("[F9] Run settings: [S1] public overview; [S1] no review; [S3]/[S10] no use"),
                        chat="chat-1", frame_tags=TAGS)
    # The pilot's own chat counts, not a later review of the same model in another chat.
    store.record_review("m2", _review("[F9] Run settings: [S6] no biogenic CO2"), chat="chat-1", frame_tags=TAGS)
    store.record_review("m2", _review("[F9] Run settings: [S1] someone else's doubt"), chat="chat-9",
                        frame_tags=TAGS)
    # Read whole and without the line: a pilot without doubts.
    store.record_review("m3", "## Blocking\nNone.\n\n[F1] The cap is light.", chat="chat-1", frame_tags=TAGS)
    out = collect([_pilot("t1", "m1"), _pilot("t2", "m2"), _pilot("t3", "m3")])
    assert (out["pilots"], out["read"], out["untagged"], out["unread"]) == (3, 3, [], [])
    by_name = {s["name"]: s for s in out["settings"]}
    assert [s["name"] for s in out["settings"]] == ["Goal", "System boundary", "Impact methods", "Distribution"]
    assert [(p["task_id"], [d["text"] for d in p["doubts"]]) for p in by_name["Goal"]["pilots"]] == [
        ("t1", ["public overview", "no review"])]
    assert by_name["System boundary"]["pilots"][0]["doubts"] == [{"text": "no use", "also": ["Distribution"]}]
    assert [p["task_id"] for p in by_name["Impact methods"]["pilots"]] == ["t2"]


def test_a_review_that_was_not_read_is_never_a_pilot_without_doubts(project):
    store = ReviewLogStore()
    store.record_review("cut", "## Blocking\n[F1] The lid.", chat="chat-1", partial=True, frame_tags=TAGS)
    store.record_review("long", "[F1] The lid.\n" + "x" * MAX_REVIEW_CHARS, chat="chat-1", frame_tags=TAGS)
    store.record_review("prose", "Looks fine to me.", chat="chat-1", frame_tags=TAGS)
    store.record_review("other", "[F0] No findings.", chat="chat-2")
    # A cut-off review that still wrote the line is read.
    store.record_review("cut-but-said", "[F9] Run settings: [S1] public", chat="chat-1", partial=True,
                        frame_tags=TAGS)
    # A line with no doubt in it says nothing: cut off right after the label, or after a tag, or written so.
    store.record_review("cut-at-label", "[F1] The lid.\n[F9] Run settings:", chat="chat-1", partial=True,
                        frame_tags=TAGS)
    store.record_review("cut-at-tag", "[F1] The lid.\n[F9] Run settings: [S1]", chat="chat-1", partial=True,
                        frame_tags=TAGS)
    store.record_review("empty", "[F1] The lid.\n[F9] Run settings: [S1]", chat="chat-1", frame_tags=TAGS)
    # Cut by the log's cap inside the line: what it wrote before the cut still counts.
    long_cut = "[F1] The lid.\n" + "x" * (MAX_REVIEW_CHARS - 40) + "\n[F9] Run settings: [S1] the goal promises more"
    store.record_review("long-cut", long_cut, chat="chat-1", frame_tags=TAGS)
    out = collect([_pilot("t1", "cut"), _pilot("t2", "long"), _pilot("t3", "prose"), _pilot("t4", "other"),
                   _pilot("t5", None, None, "Never built"), _pilot("t6", "cut-but-said"),
                   _pilot("t7", "cut-at-label"), _pilot("t8", "cut-at-tag"), _pilot("t9", "empty"),
                   _pilot("t10", "long-cut")])
    assert [(u["task_id"], u["why"]) for u in out["unread"]] == [
        ("t1", "cut_off"), ("t2", "too_long"), ("t3", "unreadable"), ("t4", "no_review"), ("t5", "no_review"),
        ("t7", "cut_off"), ("t8", "cut_off"), ("t9", "empty_line")]
    assert out["read"] == 2
    said = {p["task_id"]: p["doubts"][0]["text"] for p in out["settings"][0]["pilots"]}
    assert said["t6"] == "public" and "the goal promises more".startswith(said["t10"]) and said["t10"]


def test_a_tag_the_reviews_record_does_not_name_stays_in_the_words(project):
    store = ReviewLogStore()
    # Older reviews have no record of their tags; a tag past the last setting means nothing either.
    store.record_review("old", _review("[F9] Run settings: the goal promises too much"), chat="chat-1")
    store.record_review("new", _review("[F9] Run settings: [S12] something; [S1] public"), chat="chat-1",
                        frame_tags=TAGS)
    out = collect([_pilot("t1", "old"), _pilot("t2", "new")])
    assert [(u["task_id"], u["doubts"]) for u in out["untagged"]] == [
        ("t1", ["the goal promises too much"]), ("t2", ["[S12] something"])]
    assert [(s["name"], len(s["pilots"])) for s in out["settings"]] == [("Goal", 1)]
    assert out["read"] == 2


def test_the_log_keeps_only_tags_it_can_read(project):
    store = ReviewLogStore()
    store.record_review("m", "[F0] No findings.", frame_tags={"S1": "Goal", "S2": "", "X": "Other", "S3": " Bo "})
    assert store.latest("m")["frame_tags"] == {"S1": "Goal", "S3": "Bo"}
    store.record_review("n", "[F0] No findings.")
    assert "frame_tags" not in store.latest("n")

"""Folders inside folders of the model list: how deep, under which names, moved, deleted — and what a file
says that an older version, or a mishap, left behind (engine/model_folders.py)."""
from __future__ import annotations

import pytest

from prism_lca.engine import model_folders as mf
from prism_lca.errors import PrismError


def _tree() -> dict[str, str | None]:
    """name → name of the folder around it, as the model list is told."""
    folders = mf.state()["folders"]
    names = {f["id"]: f["name"] for f in folders}
    return {f["name"]: names[f["parent"]] if "parent" in f else None for f in folders}


def _chain(*names: str) -> list[str]:
    """Folders one inside the other; their ids from the top down."""
    ids: list[str] = []
    for name in names:
        ids.append(mf.create(name, ids[-1] if ids else None)["id"])
    return ids


def _write(data: dict) -> str:
    mf._save(data)
    return mf._path().read_text(encoding="utf-8")


def _refused(code: str, fn, *args) -> str:
    with pytest.raises(PrismError) as e:
        fn(*args)
    assert e.value.code == code
    return str(e.value)


# --- what the file says ---------------------------------------------------------------------------------


def test_a_file_from_before_subfolders_reads_as_it_is(project):
    text = _write({"folders": [{"id": "b", "name": "Beta"}, {"id": "a", "name": "Alpha"}], "of": {"m": "b"}})
    assert mf.state() == {
        "folders": [{"id": "a", "name": "Alpha"}, {"id": "b", "name": "Beta"}],
        "of": {"m": "b"},
        "max_depth": 4,
    }
    assert mf._path().read_text(encoding="utf-8") == text  # reading writes nothing


def test_a_folder_whose_parent_is_gone_is_at_the_top_with_all_it_holds(project):
    """An older version deletes a folder without looking whether others name it as their parent."""
    text = _write({
        "folders": [{"id": "a", "name": "A", "parent": "gone"}, {"id": "b", "name": "B", "parent": "a"}],
        "of": {"m": "b", "lost": "gone"},
    })
    assert _tree() == {"A": None, "B": "A"}
    assert mf.state()["of"] == {"m": "b"}  # a model filed in a folder that is not there is in none
    assert mf._path().read_text(encoding="utf-8") == text


def test_folders_in_a_circle_are_at_the_top_and_stay_there(project):
    _write({
        "folders": [
            {"id": "a", "name": "A", "parent": "b"},
            {"id": "b", "name": "B", "parent": "a"},
            {"id": "c", "name": "C", "parent": "a"},
            {"id": "self", "name": "Self", "parent": "self"},
            {"id": "odd", "name": "Odd", "parent": ["a"]},
        ],
        "of": {"m": "a"},
    })
    assert _tree() == {"A": None, "B": None, "C": "A", "Self": None, "Odd": None}
    # Moving one of them must not let the old circle take the other along.
    mf.move("a", "self")
    assert _tree() == {"A": "Self", "B": None, "C": "A", "Self": None, "Odd": None}
    assert mf.state()["of"] == {"m": "a"}


# --- depth and names ------------------------------------------------------------------------------------


def test_four_levels_and_no_fifth(project):
    ids = _chain("One", "Two", "Three", "Four")
    assert _tree() == {"One": None, "Two": "One", "Three": "Two", "Four": "Three"}
    assert "4 levels" in _refused("folder_too_deep", mf.create, "Five", ids[-1])


def test_a_moved_folder_brings_its_levels(project):
    _, two = _chain("One", "Two")
    top, inner = _chain("Top", "Inner")
    mf.move(top, two)  # 2 + 2 levels: just fits
    assert _tree() == {"One": None, "Two": "One", "Top": "Two", "Inner": "Top"}
    mf.move(top, None)
    mf.create("Innermost", inner)
    _refused("folder_too_deep", mf.move, top, two)  # 2 + 3
    assert _tree()["Top"] is None


def test_a_folder_never_goes_into_itself_or_below(project):
    one, _, three = _chain("One", "Two", "Three")
    assert "into itself" in _refused("folder_into_itself", mf.move, one, one)
    assert "inside it" in _refused("folder_into_itself", mf.move, one, three)
    assert _tree() == {"One": None, "Two": "One", "Three": "Two"}


def test_a_name_is_taken_only_among_the_folders_beside_it(project):
    food = mf.create("Food")["id"]
    drinks = mf.create("Drinks")["id"]
    in_food = mf.create("Bottles", food)["id"]
    in_drinks = mf.create("bottles", drinks)["id"]
    mf.create("Bottles")
    assert "in 'Food'" in _refused("folder_exists", mf.create, "BOTTLES", food)
    _refused("folder_exists", mf.move, in_food, drinks)
    _refused("folder_exists", mf.move, in_food, None)
    jars = mf.create("Jars", drinks)["id"]
    _refused("folder_exists", mf.rename, jars, "Bottles")
    mf.rename(in_drinks, "Bottles")  # its own name in another case is not taken
    mf.move(in_food, food)  # where it is already: nothing to refuse


# --- deleting -------------------------------------------------------------------------------------------


def test_deleting_a_folder_in_the_middle_moves_what_it_held_one_level_up(project):
    one, two, three = _chain("One", "Two", "Three")
    for model, folder in (("in one", one), ("in two", two), ("in three", three)):
        mf.assign(model, folder)
    assert mf.delete(two)["released"] == ["in two"]
    assert _tree() == {"One": None, "Three": "One"}
    assert mf.state()["of"] == {"in one": one, "in two": one, "in three": three}


def test_deleting_a_top_folder_leaves_its_folders_at_the_top_and_its_models_unfiled(project):
    one, two = _chain("One", "Two")
    mf.assign("in one", one)
    mf.assign("in two", two)
    mf.delete(one)
    assert mf.state()["folders"] == [{"id": two, "name": "Two"}]  # as any top folder: no parent at all
    assert mf.state()["of"] == {"in two": two}


def test_a_folder_moving_up_beside_its_namesake_gets_a_free_number(project):
    top = mf.create("Top")["id"]
    mf.create("Jars")
    jars = mf.create("jars", top)["id"]
    second = mf.create("Jars (2)", top)["id"]
    mf.create("Top", top)  # the name of the folder that goes is free
    mf.delete(top)
    names = {f["id"]: f["name"] for f in mf.state()["folders"]}
    assert sorted(names.values()) == ["Jars", "Jars (2)", "Top", "jars (3)"]
    assert (names[jars], names[second]) == ("jars (3)", "Jars (2)")


# --- the routes -----------------------------------------------------------------------------------------


def test_the_routes_create_inside_a_folder_and_move_it(client, token, project):
    def post(path: str, body: dict):
        return client.post(f"/api/v1/databases/folders{path}", json=body, headers=token)

    top = post("", {"name": "Top"}).json()
    inner = post("", {"name": "Inner", "parent": top["id"]}).json()
    assert inner["parent"] == top["id"] and "parent" not in top
    assert "parent" not in post("/move", {"id": inner["id"], "parent": None}).json()
    assert post("/move", {"id": inner["id"], "parent": top["id"]}).json()["parent"] == top["id"]
    refused = post("/move", {"id": top["id"], "parent": inner["id"]})
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "folder_into_itself")
    assert post("/move", {"id": top["id"], "parent": "nope"}).status_code == 404
    assert post("", {"name": "Lost", "parent": "nope"}).status_code == 404

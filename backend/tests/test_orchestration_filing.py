"""A portfolio's models in folders of the model list by the portfolio's tree: what a run files, what the "Sort into
folders" button moves, and what both leave as a person has it."""
from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from test_orchestration_import import API, ROWS, H, portfolio, products, run_import, xlsx

from prism_lca.engine import model_folders
from prism_lca.orchestration import filing, store


class Shop:
    """A portfolio of three products and the models built for them, by the functions behind the routes."""

    def __init__(self, client) -> None:
        self.client = client
        self.id = portfolio(client, "Drugstore")
        run_import(client, self.id, xlsx(ROWS))
        self.products = {p["key"]: p["id"] for p in products(client, self.id)}
        self.models: dict[str, str] = {}
        self.client.post(f"{API}/portfolios/{self.id}/products/move",
                         json={"product_ids": list(self.products.values()), "node_id": None}, headers=H)

    def place(self, key: str, *path: str) -> str:
        """Put a product at a path of the tree, made where it is missing."""
        from prism_lca.orchestration import tree

        with store.writing() as conn:
            node = tree.path(conn, self.id, list(path))
            conn.execute("UPDATE product SET node_id = ? WHERE id = ?", (node, self.products[key]))
            tree.prune_empty(conn, self.id)
        return node

    def bind(self, key: str) -> str:
        """The product has a model, filed nowhere."""
        with store.writing() as conn:
            conn.execute("INSERT INTO binding (id, product_id, database, birth, state, product_revision_id, updated_at) "
                         "VALUES (?, ?, ?, ?, 'needs_review', 'r', '2026-12-05T18:00:00Z')",
                         (str(uuid.uuid4()), self.products[key], f"Model {key}", str(uuid.uuid4())))
        self.models[key] = f"Model {key}"
        return f"Model {key}"

    def build(self, key: str) -> str:
        """What a run does: file the new model, then bind it."""
        filing.file_model(self.id, self.products[key], f"Model {key}", {*self.models.values(), f"Model {key}"})
        self.bind(key)
        return self.where(key)

    def sort(self, save: bool = True) -> dict:
        return filing.sort(self.id, set(self.models.values()), save)

    def where(self, key: str) -> str | None:
        """The path of the folder the product's model is in."""
        return path_of(model_folders.state()["of"].get(f"Model {key}"))


def path_of(folder_id: str | None) -> str | None:
    folders = {f["id"]: f for f in model_folders.state()["folders"]}
    names = []
    while folder_id:
        names.append(folders[folder_id]["name"])
        folder_id = folders[folder_id].get("parent")
    return " / ".join(reversed(names)) or None


def paths() -> set[str]:
    return {path_of(f["id"]) for f in model_folders.state()["folders"]}


def at(path: str) -> str:
    return next(f["id"] for f in model_folders.state()["folders"] if path_of(f["id"]) == path)


@pytest.fixture
def shop(client, project) -> Shop:
    return Shop(client)


# -- a run files the model it created -------------------------------------------------------------------
def test_a_new_model_goes_down_the_tree_and_deeper_places_into_the_last_folder_that_fits(shop):
    shop.place("A-1", "Care", "Hair", "Shampoo")
    shop.place("A-2", "Care", "Hair", "Shampoo", "Dry shampoo")
    shop.place("A-3", "Home", "Cleaner")
    assert shop.build("A-1") == "Drugstore / Care / Hair / Shampoo"
    assert shop.build("A-2") == "Drugstore / Care / Hair / Shampoo"
    # "Home" holds a product but no model: no folder for it.
    assert paths() == {"Drugstore", "Drugstore / Care", "Drugstore / Care / Hair", "Drugstore / Care / Hair / Shampoo"}


def test_a_product_without_a_place_goes_into_the_portfolios_folder(shop):
    assert shop.build("A-1") == "Drugstore"


def test_inside_another_folder_fewer_levels_are_left(shop):
    shop.place("A-1", "Care", "Hair", "Shampoo")
    shop.place("A-2", "Home", "Kitchen", "Cleaner")
    shop.build("A-3")
    outer = model_folders.create("Clients")["id"]
    model_folders.move(at("Drugstore"), model_folders.create("North", outer)["id"])
    assert shop.build("A-1") == "Clients / North / Drugstore / Care"
    model_folders.move(at("Clients / North / Drugstore"), None)
    assert shop.build("A-2") == "Drugstore / Home / Kitchen / Cleaner"


def test_a_renamed_or_moved_folder_is_still_the_one(shop):
    shop.place("A-1", "Care", "Hair")
    shop.place("A-2", "Care", "Hair")
    shop.place("A-3", "Care", "Hair")
    shop.build("A-1")
    model_folders.rename(at("Drugstore"), "Client A")
    model_folders.rename(at("Client A / Care / Hair"), "All about hair")
    assert shop.build("A-2") == "Client A / Care / All about hair"
    model_folders.move(at("Client A / Care / All about hair"), None)
    assert shop.build("A-3") == "All about hair"


def test_a_deleted_folder_is_made_again_and_nothing_filed_is_moved(shop):
    for key in ("A-1", "A-2", "A-3"):
        shop.place(key, "Care", "Hair")
    shop.build("A-1")
    model_folders.delete(at("Drugstore / Care / Hair"))
    assert shop.build("A-2") == "Drugstore / Care / Hair"
    assert shop.where("A-1") == "Drugstore / Care"
    model_folders.assign("Model A-2", None)  # taken out by a person
    shop.build("A-3")
    assert shop.where("A-2") is None


def test_after_the_portfolios_folder_was_deleted_the_new_one_takes_back_what_it_held(shop):
    shop.place("A-1", "Care", "Hair")
    shop.place("A-3", "Care", "Hair")
    shop.build("A-1")
    shop.build("A-2")  # without a place: directly in the portfolio's folder, so unfiled once that is deleted
    model_folders.delete(at("Drugstore"))
    assert paths() == {"Care", "Care / Hair"} and shop.where("A-2") is None
    assert shop.build("A-3") == "Drugstore / Care / Hair"
    assert paths() == {"Drugstore", "Drugstore / Care", "Drugstore / Care / Hair"}
    assert shop.where("A-1") == "Drugstore / Care / Hair" and shop.where("A-2") == "Drugstore"


def test_the_first_model_takes_the_unfiled_earlier_ones_with_it(shop):
    shop.place("A-1", "Care")
    shop.bind("A-1")
    shop.bind("A-2")
    model_folders.assign("Model A-2", model_folders.create("Reviewed")["id"])
    shop.build("A-3")
    assert (shop.where("A-1"), shop.where("A-2"), shop.where("A-3")) == ("Drugstore / Care", "Reviewed", "Drugstore")


def test_folders_of_the_right_name_in_the_right_place_are_taken_and_no_other(shop):
    outer = model_folders.create("Clients")["id"]
    model_folders.create("Drugstore", outer)  # somebody's, inside a folder of theirs
    mine = model_folders.create("drugstore")["id"]
    care = model_folders.create("CARE", mine)["id"]
    shop.place("A-1", "Care")
    shop.build("A-1")
    assert model_folders.state()["of"] == {"Model A-1": care}
    assert len(model_folders.state()["folders"]) == 4


def test_a_folder_that_stands_for_another_node_is_not_shared(shop):
    shop.place("A-1", "Care")
    shop.place("A-2", "Beauty")
    shop.build("A-1")
    model_folders.rename(at("Drugstore / Care"), "Beauty")
    assert shop.build("A-2") == "Drugstore / Beauty (2)"


def test_workers_side_by_side_make_every_folder_once(shop):
    for key in ("A-1", "A-2", "A-3"):
        shop.place(key, "Care", "Hair")
    names = [f"Shampoo {n}" for n in range(12)]
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda n: filing.file_model(shop.id, shop.products["A-1"], n, set(names)), names))
    assert paths() == {"Drugstore", "Drugstore / Care", "Drugstore / Care / Hair"}
    assert {path_of(f) for f in model_folders.state()["of"].values()} == {"Drugstore / Care / Hair"}
    assert len(model_folders.state()["of"]) == 12


def test_a_run_that_ends_between_the_folders_and_their_notes_finds_them_again(shop, monkeypatch):
    shop.place("A-1", "Care", "Hair")
    shop.bind("A-2")
    with monkeypatch.context() as m:
        def lost(self, conn):
            raise OSError("disk full")
        m.setattr(filing._Filer, "write_notes", lost)
        with pytest.raises(OSError):
            filing.file_model(shop.id, shop.products["A-1"], "Model A-1", {"Model A-2"})
    before = model_folders.state()
    assert shop.build("A-1") == "Drugstore / Care / Hair"
    assert model_folders.state() == before


# -- a person sorts all of them -------------------------------------------------------------------------
def test_sorting_a_portfolio_that_never_had_a_folder(shop):
    shop.place("A-1", "Care", "Hair", "Shampoo", "Dry")
    shop.place("A-2", "Care")
    for key in ("A-1", "A-2", "A-3"):
        shop.bind(key)
    model_folders.assign("Model A-3", model_folders.create("Mine")["id"])
    before = model_folders.state()
    plan = shop.sort(save=False)
    assert plan == {"folder": "Drugstore", "models": 3, "moved": 2, "elsewhere": 1, "higher": 1, "made": 4,
                    "put_back": 0, "renamed": 0, "removed": 0}
    assert model_folders.state() == before
    assert shop.sort() == plan
    assert (shop.where("A-1"), shop.where("A-2"), shop.where("A-3")) == \
        ("Drugstore / Care / Hair / Shampoo", "Drugstore / Care", "Mine")
    again = shop.sort()
    assert not (again["moved"] or again["made"] or again["renamed"] or again["removed"])


def test_sorting_follows_the_tree_but_not_against_a_persons_names(shop):
    care = shop.place("A-1", "Care", "Hair")
    shop.place("A-2", "Care", "Soap")
    for key in ("A-1", "A-2"):
        shop.build(key)
    model_folders.rename(at("Drugstore / Care"), "My care")
    # The product moves on in the tree, its old node goes with it; the other family is renamed.
    shop.place("A-1", "Home", "Cleaner")
    with store.writing() as conn:
        assert conn.execute("SELECT 1 FROM tree_node WHERE id = ?", (care,)).fetchone() is None
        conn.execute("UPDATE tree_node SET name = 'Body wash' WHERE name = 'Soap'")
        conn.execute("UPDATE tree_node SET name = 'Personal care' WHERE name = 'Care'")
    done = shop.sort()
    assert (done["moved"], done["made"], done["renamed"], done["removed"]) == (1, 2, 1, 1)
    assert paths() == {"Drugstore", "Drugstore / My care", "Drugstore / My care / Body wash", "Drugstore / Home",
                       "Drugstore / Home / Cleaner"}
    assert shop.where("A-1") == "Drugstore / Home / Cleaner"


def test_sorting_keeps_empty_folders_a_person_made_or_named(shop):
    shop.place("A-1", "Care")
    shop.build("A-1")
    model_folders.create("Drafts", at("Drugstore"))
    model_folders.rename(at("Drugstore / Care"), "Keep me")
    shop.place("A-1", "Home")
    assert shop.sort()["removed"] == 0
    assert paths() == {"Drugstore", "Drugstore / Drafts", "Drugstore / Keep me", "Drugstore / Home"}


def test_a_node_that_went_and_came_back_finds_its_folder(shop):
    shop.place("A-1", "Care")
    shop.build("A-1")
    folder = at("Drugstore / Care")
    shop.place("A-1", "Home")
    shop.place("A-1", "Care")  # a new node of the same name
    assert shop.sort()["moved"] == 0
    assert at("Drugstore / Care") == folder and paths() == {"Drugstore", "Drugstore / Care"}


def test_sorting_after_the_portfolios_folder_was_deleted(shop):
    shop.place("A-1", "Care", "Hair")
    shop.build("A-1")
    model_folders.delete(at("Drugstore"))
    done = shop.sort()
    assert (done["made"], done["put_back"], done["moved"]) == (1, 1, 0)
    assert shop.where("A-1") == "Drugstore / Care / Hair" and len(paths()) == 3


def test_a_folder_a_person_moved_stays_there_when_the_portfolios_is_deleted(shop):
    shop.place("A-1", "Care")
    shop.build("A-1")
    model_folders.move(at("Drugstore / Care"), model_folders.create("Mine")["id"])
    model_folders.assign("Somebody's", at("Mine / Care"))
    model_folders.delete(at("Drugstore"))
    shop.build("A-2")
    assert paths() == {"Drugstore", "Mine", "Mine / Care"} and shop.where("A-1") == "Mine / Care"
    assert shop.sort()["elsewhere"] == 1
    shop.place("A-3", "Care")
    assert shop.build("A-3") == "Mine / Care"


@pytest.mark.parametrize("button", [False, True])
def test_a_deleted_folder_in_the_middle_gets_its_folders_back(shop, button):
    for key in ("A-1", "A-3"):
        shop.place(key, "Care", "Hair", "Shampoo")
    shop.place("A-2", "Home")
    shop.build("A-1")
    model_folders.delete(at("Drugstore / Care"))
    model_folders.delete(at("Drugstore / Hair"))
    shop.build("A-2")  # another branch's model in between does not forget where Shampoo was
    assert paths() == {"Drugstore", "Drugstore / Shampoo", "Drugstore / Home"}
    if button:
        shop.sort()
    else:
        shop.build("A-3")
    assert shop.where("A-1") == "Drugstore / Care / Hair / Shampoo" and len(paths()) == 5
    again = shop.sort()
    assert not (again["moved"] or again["made"] or again["put_back"] or again["removed"])


def test_a_folder_that_no_longer_fits_back_stays_where_the_deletion_left_it(shop):
    shop.place("A-1", "Care", "Hair", "Shampoo")
    shop.build("A-1")
    model_folders.delete(at("Drugstore / Care / Hair"))
    model_folders.create("Drafts", at("Drugstore / Care / Shampoo"))
    shop.sort()
    assert shop.where("A-1") == "Drugstore / Care / Shampoo"
    again = shop.sort()
    assert not (again["made"] or again["put_back"] or again["removed"])


def test_a_folder_a_person_moved_needs_no_folders_on_the_way_to_it(shop):
    for key in ("A-1", "A-3"):
        shop.place(key, "Care", "Hair")
    shop.build("A-1")
    model_folders.move(at("Drugstore / Care / Hair"), None)
    model_folders.delete(at("Drugstore / Care"))
    assert shop.build("A-3") == "Hair" and paths() == {"Drugstore", "Hair"}


def test_a_thousand_models_are_one_write(shop, monkeypatch):
    from prism_lca.engine import model_folders as core

    names = {f"M{n}" for n in range(1000)}
    monkeypatch.setattr(filing, "_built", lambda *_: [(n, None) for n in sorted(names)])
    writes = []
    save = core._save
    monkeypatch.setattr(core, "_save", lambda data: (writes.append(1), save(data)))
    assert filing.sort(shop.id, names)["moved"] == 1000
    assert len(writes) == 1


def test_the_routes(shop):
    """A model that is gone is not counted, and what is not there is said."""
    shop.bind("A-1")  # no such database in this workspace
    url = f"{API}/portfolios/{shop.id}/folder"
    assert shop.client.get(url, headers=H).json()["models"] == 0
    assert shop.client.post(f"{url}/sort", headers=H).json()["moved"] == 0
    assert model_folders.state()["folders"] == []
    r = shop.client.post(f"{url}/file", json={"product_id": shop.products["A-2"], "database": "New"}, headers=H)
    assert path_of(r.json()["folder_id"]) == "Drugstore"
    assert shop.client.post(f"{url}/file", json={"product_id": "x", "database": "New"}, headers=H).status_code == 404
    assert shop.client.get(f"{API}/portfolios/x/folder", headers=H).status_code == 404

"""Where a portfolio's models sit in the model list: in one folder of the portfolio's, and in it by the portfolio's
tree — ``Portfolio → category → … → family``. Without it a thousand products are a thousand loose models among the
person's own.

The folders are ordinary ones of the core (engine/model_folders.py), the person's as much as the run's. Noted here is
only which folder stands for which node, by id: names repeat in different places and may be changed. So a renamed or
moved folder is still the one, and a deleted one is made again when a model needs it, with the folders its deletion
left a level further up. A folder that already has the name where one is needed is taken instead of making a second.

- Only a node with a model at it or below it gets a folder. Folders go as deep as the core allows, counted from
  wherever the portfolio's folder sits; what lies deeper in the tree goes into the last folder that fits. A product
  without a place goes into the portfolio's folder itself.
- **A run files the model it just created** (:func:`file_model`) and moves none that is filed already. When it has to
  make the portfolio's folder, the models built before and filed nowhere go in with it.
- **A person sorts all of them** (:func:`sort`), which also follows what changed in the tree since: models of products
  that moved, folders of renamed nodes (unless a person named the folder), and folders left empty (only those made
  here and still called as they were made). Models a person moved outside the portfolio's folder stay there.

Each is one write of the folders inside one write of the notes. Should the second fail, the folders are there without a
note, and the next call takes them by their names.
"""
from __future__ import annotations

import sqlite3

from prism_lca.engine import model_folders
from prism_lca.engine.model_folders import Arrangement
from prism_lca.errors import PrismError
from prism_lca.orchestration import store
from prism_lca.orchestration.portfolios import check_portfolio


class _Filer:
    """One portfolio's nodes, their noted folders and the model list, while models are filed."""

    def __init__(self, conn: sqlite3.Connection, portfolio: sqlite3.Row, folders: Arrangement) -> None:
        self.portfolio, self.folders = portfolio, folders
        self.nodes = {r["id"]: r for r in conn.execute(
            "SELECT id, parent_id, name FROM tree_node WHERE portfolio_id = ?", (portfolio["id"],))}
        rows = conn.execute("SELECT * FROM tree_folder WHERE portfolio_id = ?", (portfolio["id"],)).fetchall()
        #: folder -> (its node, the folder it was in), also of folders that are gone.
        self.was: dict[str, tuple[str, str | None]] = {r["folder_id"]: (r["node_id"], r["parent_id"]) for r in rows}
        #: node -> (folder, the name it was made with), without the folders that are gone.
        self.notes: dict[str, tuple[str, str | None]] = {
            r["node_id"]: (r["folder_id"], r["given_name"]) for r in rows
            if r["node_id"] and folders.folder(r["folder_id"])}
        noted = folders.folder(portfolio["overview_folder_id"]) or folders.child(portfolio["name"], None)
        self.root: str | None = noted["id"] if noted else None
        #: The portfolio's folder is not the noted one: it is made or taken now.
        self.new_root = self.root is None or self.root != portfolio["overview_folder_id"]
        #: Folders a deletion left further up, until the folder they were in is there again.
        self.risen = {f for f, _ in self.notes.values() if self._rose(f)}
        self.made = self.put_back = 0

    def _rose(self, folder_id: str) -> bool:
        """Whether the folder is where deleting the ones around it left it: in the nearest of them that is still
        there. Anywhere else a person has put it."""
        around = self.was[folder_id][1]
        if around not in self.was or self.folders.folder(around):
            return False
        while around in self.was and not self.folders.folder(around):
            around = self.was[around][1]
        return self.folders.folder(folder_id).get("parent") == around

    def _take_back(self, node_id: str | None, folder_id: str) -> None:
        """The folder for this node (``None``: the portfolio's) is new: what a deletion took out of the old one goes
        into it. One that no longer fits (a person put folders into it) has its place where it is from now on."""
        for child_id, (child, _) in self.notes.items():
            if child in self.risen and child_id in self.nodes and self.nodes[child_id]["parent_id"] == node_id:
                self.risen.discard(child)
                self.put_back += self.folders.move(child, folder_id)

    def within(self) -> set[str]:
        """The portfolio's folder and everything in it, or left behind by one that was deleted."""
        return {f for top in (self.root, *self.risen) if top for f in self.folders.inside(top)}

    def portfolio_folder(self) -> str:
        if self.root is None:
            self.root = self.folders.make(self.portfolio["name"], None)["id"]
            self.made += 1
        if self.new_root:
            self._take_back(None, self.root)
        return self.root

    def _path(self, node_id: str | None) -> list[sqlite3.Row]:
        """The nodes from the top of the tree down to this one."""
        out: list[sqlite3.Row] = []
        while node_id in self.nodes and len(out) < len(self.nodes):
            out.append(self.nodes[node_id])
            node_id = out[-1]["parent_id"]
        return out[::-1]

    def folder_for(self, node_id: str | None) -> tuple[str, bool]:
        """The folder for a product placed at this node, made where it is missing, and whether it is the node's own
        (not one further up, because folders go no deeper)."""
        path = self._path(node_id)
        # From the last node on the path that has a folder where it belongs or where a person put it.
        adrift = {f for top in self.risen for f in self.folders.inside(top)}
        start = next((i for i in range(len(path) - 1, -1, -1)
                      if path[i]["id"] in self.notes and self.notes[path[i]["id"]][0] not in adrift), None)
        at = self.portfolio_folder() if start is None else self.notes[path[start]["id"]][0]
        for node in path[0 if start is None else start + 1:]:
            if node["id"] in self.notes:
                at = self.notes[node["id"]][0]
            elif self.folders.has_room(at):
                at = self._new_folder(node, at)
            else:
                return at, False
        return at, True

    def _new_folder(self, node: sqlite3.Row, parent: str) -> str:
        there = self.folders.child(node["name"], parent)
        owner = next((n for n, (f, _) in self.notes.items() if there and f == there["id"]), None)
        if there and owner not in self.nodes:
            # Nobody's, or that of a node that is gone: an import that places a product anew makes a new node.
            given = self.notes.pop(owner)[1] if owner else None
        else:
            there = self.folders.make(node["name"], parent)
            given = there["name"]
            self.made += 1
        self.notes[node["id"]] = (there["id"], given)
        self._take_back(node["id"], there["id"])
        return there["id"]

    def _unnamed_by_a_person(self, folder_id: str, given: str | None) -> bool:
        return given is not None and self.folders.folder(folder_id)["name"] == given

    def follow_names(self) -> int:
        """Folders of renamed nodes take the new name; how many."""
        renamed = 0
        for node_id, (folder_id, given) in list(self.notes.items()):
            if node_id in self.nodes and self._unnamed_by_a_person(folder_id, given) \
                    and self.folders.rename(folder_id, self.nodes[node_id]["name"]):
                self.notes[node_id] = (folder_id, self.folders.folder(folder_id)["name"])
                renamed += 1
        return renamed

    def drop_empty(self) -> int:
        """Remove the folders made here that have nothing in them, bottom up; how many."""
        removed = 0
        while True:
            gone = [n for n, (folder_id, given) in self.notes.items()
                    if self._unnamed_by_a_person(folder_id, given) and self.folders.remove_empty(folder_id)]
            if not gone:
                return removed
            for node_id in gone:
                del self.notes[node_id]
            removed += len(gone)

    def write_notes(self, conn: sqlite3.Connection) -> None:
        pid = self.portfolio["id"]
        conn.execute("UPDATE portfolio SET overview_folder_id = ? WHERE id = ?", (self.root, pid))
        conn.execute("DELETE FROM tree_folder WHERE portfolio_id = ?", (pid,))
        conn.executemany(
            # A folder noted for another portfolio's node (a person moved it here) is this node's from now on.
            "INSERT OR REPLACE INTO tree_folder (folder_id, portfolio_id, node_id, parent_id, given_name) "
            "VALUES (?, ?, ?, ?, ?)",
            self._rows())

    def _rows(self) -> list[tuple]:
        pid = self.portfolio["id"]
        rows = {}
        if self.root:
            rows[self.root] = (self.root, pid, "", self.folders.folder(self.root).get("parent"), None)
        for node_id, (folder_id, given) in self.notes.items():
            around = self.was[folder_id][1] if folder_id in self.risen else self.folders.folder(folder_id).get("parent")
            rows[folder_id] = (folder_id, pid, node_id, around, given)
            # The deleted folders it rose out of stay noted until it is back in one.
            while folder_id in self.risen and around in self.was and around not in rows:
                rows[around] = (around, pid, self.was[around][0], self.was[around][1], None)
                around = self.was[around][1]
        return list(rows.values())


def _built(conn: sqlite3.Connection, portfolio_id: str, existing: set[str]) -> list[tuple[str, str | None]]:
    """The portfolio's models that still exist, each with its product's node."""
    return [(r["database"], r["node_id"]) for r in conn.execute(
        "SELECT b.database, p.node_id FROM binding b JOIN product p ON p.id = b.product_id "
        "WHERE p.portfolio_id = ? AND b.state != 'deleted' ORDER BY b.database", (portfolio_id,))
        if r["database"] in existing]


def file_model(portfolio_id: str, product_id: str, database: str, existing: set[str]) -> dict:
    """File a model a run just created for a product. Safe to repeat."""
    with store.writing() as conn:
        portfolio = check_portfolio(conn, portfolio_id)
        product = conn.execute("SELECT node_id FROM product WHERE id = ? AND portfolio_id = ?",
                               (product_id, portfolio_id)).fetchone()
        if product is None:
            raise PrismError("That product is not in this portfolio.", code="product_missing", status_code=404)
        with model_folders.arranging() as folders:
            filer = _Filer(conn, portfolio, folders)
            if filer.new_root:
                filer.portfolio_folder()
                for model, node_id in _built(conn, portfolio_id, existing):
                    if folders.folder_of(model) is None:
                        folders.file(model, filer.folder_for(node_id)[0])
            folder_id = filer.folder_for(product["node_id"])[0]
            folders.file(database, folder_id)
        filer.write_notes(conn)
    return {"folder_id": folder_id}


def sort(portfolio_id: str, existing: set[str], save: bool = True) -> dict:
    """Bring the portfolio's models into the folders of its tree, and say what changed. ``save=False``: what would."""
    with (store.writing() if save else store.reading()) as conn:
        portfolio = check_portfolio(conn, portfolio_id)
        with model_folders.arranging(save) as folders:
            filer = _Filer(conn, portfolio, folders)
            models = _built(conn, portfolio_id, existing)
            mine = filer.within()
            here = [(m, n) for m, n in models if folders.folder_of(m) is None or folders.folder_of(m) in mine]
            renamed = filer.follow_names()
            moved = higher = 0
            for model, node_id in here:
                folder_id, own = filer.folder_for(node_id)
                higher += not own
                if folders.folder_of(model) != folder_id:
                    folders.file(model, folder_id)
                    moved += 1
            removed = filer.drop_empty()
            name = folders.folder(filer.root)["name"] if filer.root else portfolio["name"]
        if save:
            filer.write_notes(conn)
    return {
        "folder": name,
        "models": len(models),
        "moved": moved,
        "elsewhere": len(models) - len(here),  # in folders outside the portfolio's: left there
        "higher": higher,                      # their node lies deeper than folders go
        "made": filer.made,
        "put_back": filer.put_back,            # a deletion had left them a level further up
        "renamed": renamed,
        "removed": removed,
    }

"""Where the backend keeps its temporary files: inside the Brightway directory, on its file system.

bw2data writes its project files (``databases.json`` and the other registries) through ``bw2data.fatomic``:
a temporary file first, then ``os.replace`` onto the target. It creates that temporary file in the process's
temp directory rather than beside the target. Where the two are on different file systems — ``/tmp`` is a
tmpfs by default on Fedora, Arch and others — the replace fails, and the fallback copies over the target:
truncate, then write. A request reading the file in that moment gets half of it, two writers interleave
their bytes, and a process that ends mid-copy leaves a truncated registry behind, after which the
workspace no longer opens. With the temp directory on the target's file system the replace succeeds and is
atomic again, for every writer at once.

Brightway workaround: once bw2data creates the temporary file beside its target (``dir=`` in
``fatomic._tempfile``), the registry no longer depends on this module. It can stay for its side effect —
large unpacked archives (a workspace restore, an import) no longer fill a RAM-backed ``/tmp`` — or go.
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

#: Inside the Brightway directory, so it shares the file system of every project folder. A name bw2data
#: never uses for a project folder (those carry a hash suffix), and hidden like the folders a workspace
#: deletion sets aside.
FOLDER = ".prism-tmp"


def use_beside(brightway_dir: Path) -> Path:
    """Point Python's temp directory at :data:`FOLDER` in ``brightway_dir``, emptied first, and return it.

    Call once at process start, after the instance lock is held: only one backend works in a Brightway
    directory, so whatever lies in the folder is a leftover of an earlier run (one that was killed with a
    file open) and nobody's live file. ``tempfile.tempdir`` and not ``TMPDIR``: the registry is written by
    this process, and the external programs it starts keep the system's temp directory.
    """
    folder = Path(brightway_dir) / FOLDER
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(folder)
    return folder

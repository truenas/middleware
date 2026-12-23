"""Fail when the alembic revision graph has more than one head.

Two pull requests can each add a revision on top of the same parent. Each one
passes CI alone. The merge of both leaves two heads, and ``alembic upgrade head``
then refuses to run on every installed system. This check runs on the merge
commit, so it sees both revisions together.

Some revision files import middleware plugins, and those need a full system.
So this check reads the revision identifiers with ``ast`` and gives them to
alembic's ``RevisionMap``, which applies alembic's own graph rules.

Usage::

    python -m middlewared.test.linter.alembic_heads
"""

import ast
import configparser
import os
import pathlib
import sys

from alembic.script.revision import Revision, RevisionMap
from alembic.util.exc import CommandError

import middlewared

MIDDLEWARED_DIR = pathlib.Path(os.path.dirname(os.path.abspath(middlewared.__file__)))


def version_directories() -> list[pathlib.Path]:
    """Return the revision directories that alembic.ini lists, as absolute paths."""
    config = configparser.ConfigParser()
    config.read(MIDDLEWARED_DIR / "alembic.ini")
    return [MIDDLEWARED_DIR / location for location in config["alembic"]["version_locations"].split()]


def read_revision(path: pathlib.Path) -> Revision:
    """Return the alembic ``Revision`` that one revision file declares."""
    names = {}
    for node in ast.parse(path.read_text(), str(path)).body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id in ("revision", "down_revision", "depends_on"):
                names[target.id] = ast.literal_eval(node.value)
    if not isinstance(names.get("revision"), str):
        raise SystemExit(f"error: {path} has no string `revision`")
    return Revision(names["revision"], names.get("down_revision"), dependencies=names.get("depends_on"))


def main() -> int:
    files_by_revision: dict[str, pathlib.Path] = {}
    for directory in version_directories():
        for path in sorted(directory.glob("*.py")):
            files_by_revision[read_revision(path).revision] = path

    revision_map = RevisionMap(lambda: [read_revision(path) for path in files_by_revision.values()])
    try:
        heads = sorted(revision_map.heads)
    except CommandError as e:
        print(f"❌ alembic rejects the revision graph: {e}")
        return 1
    except KeyError as e:
        print(f"❌ a down_revision points to a revision that does not exist: {e}")
        return 1

    if len(heads) == 1:
        print(f"✅ one alembic head: {heads[0]}")
        return 0

    print(f"❌ {len(heads)} alembic heads. Add a merge revision that revises all of them:")
    for head in heads:
        print(f"  {head}  {files_by_revision[head].relative_to(MIDDLEWARED_DIR)}")
    return 1


if __name__ == "__main__":
    sys.exit(main())

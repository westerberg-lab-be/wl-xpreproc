# wl_xsavefile/schema/systems_enum.py
"""The database takes every system this code declares, before any code writes
one (design spec `2026-12-19-xeyes-reader-design.md` section 6).

DataJoint alters no enum on an existing table, and it reads a table's columns
once per process. A database declared before `xeyes` keeps `core.
AcquisitionSystem.system` as it was declared, and so does every table below it:
the column is in that table's primary key and is copied by foreign key into
every child. `ingest.LandedWithout.system` and `ingest.Quarantine.reason` are
enums too. An insert of a value a column lacks fails mid-landing, so
`behind` names each column whose live type is not what this code declares,
`statements` names the statements that widen it, and `require_widened`
refuses to run the pipeline on a database still behind.

**The COMMENT is rewritten with the type.** DataJoint keeps a core type's
declared type in the column's comment, as `:enum(...):<the attribute's own
comment>`. A comment left as it stands would go on naming the old members, so
each statement writes the declared members there, as
`detect._label_statement` does. A foreign-key child's copy of the column is
declared with no comment at all (DataJoint 2.3, read off a declared schema:
`core.Segment.system`'s comment is empty), and its statement keeps it so,
because that is what declaring it writes.

**Foreign-key checks are off while the columns change.** A parent's key
column and its children's copies change one statement at a time, and between
two statements they differ.

This code only widens. A live enum with a member the declared one lacks is a
database ahead of this code, or one changed by hand, and `behind` raises
rather than name a statement that would drop that member's rows' values.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import datajoint as dj

from wl_xsavefile.schema import DEFAULT_PREFIX
from wl_xsavefile.schema.core import _SYSTEM_ENUM
from wl_xsavefile.schema.ingest import _REASON_ENUM, _WAIVABLE_ENUM

_MEMBER = re.compile(r"'((?:[^']|'')*)'")
_ENUM_TYPE = re.compile(r"enum\((.*)\)\Z", re.IGNORECASE | re.DOTALL)
# DataJoint's `:enum(...):` prefix. Members hold no quote, so a member list
# ends at the first `):` after the opening parenthesis.
_ENUM_COMMENT = re.compile(r":(enum\('[^']*'(?:,'[^']*')*\)):(.*)\Z", re.DOTALL)


def activate(prefix: str = DEFAULT_PREFIX) -> None:
    """Nothing to bind: this module declares no table. It is here because
    every module in `wl_xsavefile/schema/` is activated and swept as a schema
    module (`daemon._PROJECT_SCHEMA_MODULES`)."""


class SchemaBehind(RuntimeError):
    """The database lacks an enum member this code writes."""


@dataclass(frozen=True)
class Widening:
    """One enum column whose live type is not what this code declares.

    `table` is `` `db`.`tbl` ``. `live` and `declared` are the column's type
    as the database holds it and as this code declares it. `nullable`,
    `default` and `comment` are the column's, as `information_schema`
    states them: the statement keeps the first two, and rewrites the third's
    `:enum(...):` where it has one."""

    table: str
    column: str
    live: str
    declared: str
    nullable: bool = False
    default: str | None = None
    comment: str = ""

    def statement(self) -> str:
        """The `ALTER TABLE` that gives this column its declared type, its
        nullability and default kept, and its comment's `:enum(...):`, where
        it has one, naming the declared members."""
        own = _ENUM_COMMENT.match(self.comment)
        comment = f":{self.declared}:{own.group(2)}" if own else self.comment
        if self.nullable:
            null = "NULL DEFAULT NULL" if self.default is None else f"NULL DEFAULT {_literal(self.default)}"
        else:
            null = "NOT NULL" if self.default is None else f"NOT NULL DEFAULT {_literal(self.default)}"
        return (f"ALTER TABLE {self.table} MODIFY COLUMN `{self.column}` {self.declared} {null} "
                f"COMMENT {_literal(comment)}")


def _literal(text: str) -> str:
    """`text` as a SQL string literal, each quote doubled."""
    return "'" + text.replace("\\", "\\\\").replace("'", "''") + "'"


def _members(enum_type: str) -> list[str]:
    body = _ENUM_TYPE.match(enum_type.strip())
    if body is None:
        raise ValueError(f"not an enum: {enum_type!r}")
    return [member.replace("''", "'") for member in _MEMBER.findall(body.group(1))]


def _comment_members(comment: str) -> list[str] | None:
    own = _ENUM_COMMENT.match(comment)
    return _members(own.group(1)) if own else None


# The databases this pipeline declares under its prefix, each as
# `{prefix}{name}`: every schema module's own (its `activate`), and the
# Elements' (`pipeline.activate`). Named, never matched by `prefix%`: a
# co-hosted deployment whose prefix extends this one's (`wlxsf_demo_` beside
# `wlxsf_`) is another pipeline's, and is never judged or altered here.
# `test_the_databases_are_the_ones_the_pipeline_declares` holds this list to
# what activating every schema binds.
DATABASES: tuple[str, ...] = (
    "archive", "behaviour", "consensus", "core", "coverage", "detect", "ephys", "events", "eye", "ingest",
    "main_sequence", "nwb", "paramset", "request", "tape", "timebase",
    "lab", "subject", "session", "event", "trial",
)


def _declared(prefix: str, db: str, table: str, column: str) -> str | None:
    """The type this code declares for one enum column, or None for a column
    this module does not keep."""
    if column == "system":
        return _WAIVABLE_ENUM if (db, table) == (f"{prefix}ingest", "landed_without") else _SYSTEM_ENUM
    if (db, table, column) == (f"{prefix}ingest", "quarantine", "reason"):
        return _REASON_ENUM
    return None


def behind(prefix: str) -> list[Widening]:
    """Every enum column in `prefix`'s `DATABASES` this module keeps whose
    live type, or whose comment's `:enum(...):` where it has one, is not what
    this code declares: each `system` (`ingest.LandedWithout`'s as
    `_WAIVABLE_ENUM`, every other as `_SYSTEM_ENUM`) and
    `ingest.Quarantine.reason`. Raises `ValueError` for a live enum with a
    member the declared one lacks: this code never narrows."""
    rows = dj.conn().query(
        "SELECT c.TABLE_SCHEMA, c.TABLE_NAME, c.COLUMN_NAME, c.COLUMN_TYPE, c.IS_NULLABLE, c.COLUMN_DEFAULT, "
        "c.COLUMN_COMMENT FROM information_schema.COLUMNS AS c JOIN information_schema.TABLES AS t "
        "ON t.TABLE_SCHEMA = c.TABLE_SCHEMA AND t.TABLE_NAME = c.TABLE_NAME "
        f"WHERE c.TABLE_SCHEMA IN ({', '.join(['%s'] * len(DATABASES))}) AND t.TABLE_TYPE = 'BASE TABLE' "
        "AND c.DATA_TYPE = 'enum' AND c.COLUMN_NAME IN ('system', 'reason')",
        args=tuple(f"{prefix}{name}" for name in DATABASES),
    ).fetchall()
    widenings = []
    for db, table, column, live, nullable, default, comment in rows:
        declared = _declared(prefix, db, table, column)
        if declared is None:
            continue
        live_members, declared_members = _members(live), _members(declared)
        extra = [member for member in live_members if member not in declared_members]
        if extra:
            raise ValueError(
                f"`{db}`.`{table}`.`{column}` holds {extra}, which this code does not declare ({declared}): "
                "this code only widens, so the database is ahead of it or was changed by hand")
        named = _comment_members(comment or "")
        if live_members != declared_members or named not in (None, declared_members):
            widenings.append(Widening(f"`{db}`.`{table}`", column, live, declared,
                                      nullable == "YES", default, comment or ""))
    return sorted(widenings, key=lambda w: (w.table, w.column))


def statements(prefix: str) -> list[str]:
    """The statements that widen every column `behind` names: foreign-key
    checks off, one `ALTER TABLE ... MODIFY COLUMN` each, checks on. Empty
    when nothing is behind."""
    widenings = behind(prefix)
    if not widenings:
        return []
    return ["SET FOREIGN_KEY_CHECKS=0", *(w.statement() for w in widenings), "SET FOREIGN_KEY_CHECKS=1"]


def widen(prefix: str) -> int:
    """Run `statements(prefix)` in order on one connection; return how many
    columns it widened. Foreign-key checks are turned back on even when a
    statement fails."""
    pending = statements(prefix)
    conn = dj.conn()
    try:
        for statement in pending:
            conn.query(statement)
    finally:
        conn.query("SET FOREIGN_KEY_CHECKS=1")
    return max(len(pending) - 2, 0)


def require_widened(prefix: str) -> None:
    """Raise `SchemaBehind` when `behind(prefix)` is not empty, naming every
    statement and the command that runs them."""
    if not behind(prefix):
        return
    listed = "\n".join(f"  {statement};" for statement in statements(prefix))
    raise SchemaBehind(
        f"the database under {prefix!r} lacks enum members this code writes; these statements widen it:\n"
        f"{listed}\n"
        f"Run `wlxsf schemas widen-systems --prefix {prefix} --apply`, "
        "then restart every process that holds the pipeline open: DataJoint reads a table's columns once per process.")

"""The database takes `xeyes` before any code writes it (design spec
`2026-12-19-xeyes-reader-design.md` section 6): DataJoint alters no enum on an
existing table and reads a table's columns once per process, so a database
declared before this code is widened by named statements, proven here on a
copy of main's schema, and the runner and the scan refuse a database still
behind."""

from __future__ import annotations

import datetime
import re

import datajoint as dj
import pytest

from wl_xpreproc.contracts.paths import OPENIRIS_SYSTEM, XCON_DIRNAME, XEYES_SYSTEM
from wl_xpreproc.schema import systems_enum
from wl_xpreproc.schema.systems_enum import Widening

# What main's DataJoint declared, written out: this code's own constants have
# moved past it, and the copy below must hold main's shape, not this code's.
MAIN_SYSTEMS = ("syncbox", "spikeglx", "rhs", OPENIRIS_SYSTEM, "bcam")
MAIN_WAIVABLE = (*MAIN_SYSTEMS, XCON_DIRNAME)
MAIN_REASONS = tuple(sorted((
    "checksum_mismatch",
    "manifest_invalid",
    "manifest_schema_version",
    "params_invalid",
    "session_dir_unrepresentable",
    "session_id_mismatch",
    "subject_unrepresentable",
    "unexpected_failure",
)))

COPY = "w0_"
_ENUM_COMMENT = re.compile(r"^:enum\([^)]*\):(.*)\Z", re.DOTALL)


def _enum(members) -> str:
    return "enum(" + ",".join(f"'{m}'" for m in members) + ")"


def _query(sql: str, args: tuple = ()):
    return dj.conn().query(sql, args=args).fetchall()


def databases_under(prefix: str) -> list[str]:
    return sorted(name for (name,) in _query("SHOW DATABASES") if name.startswith(prefix))


def tables_under(prefix: str) -> list[str]:
    """Every base table in every database under `prefix`, as `` `db`.`tbl` ``."""
    return [f"`{db}`.`{table}`"
            for db in databases_under(prefix)
            for table, kind in _query(f"SHOW FULL TABLES FROM `{db}`") if kind == "BASE TABLE"]


def create_statement(table: str, prefix: str) -> str:
    """`SHOW CREATE TABLE`, with the schema prefix its foreign keys name and
    its `AUTO_INCREMENT=` counter taken out."""
    (_, statement), = _query(f"SHOW CREATE TABLE {table}")
    statement = statement.replace(f"REFERENCES `{prefix}", "REFERENCES `<prefix>")
    return re.sub(r" AUTO_INCREMENT=\d+", "", statement)


def _renamed(table: str, prefix: str, to: str) -> str:
    assert table.startswith(f"`{prefix}")
    return f"`{to}" + table[len(prefix) + 1:]


def _copy_schema(prefix: str, to: str) -> None:
    """Every table under `prefix` copied under `to`, foreign keys and all."""
    conn = dj.conn()
    conn.query("SET FOREIGN_KEY_CHECKS=0")
    try:
        for db in databases_under(prefix):
            conn.query(f"CREATE DATABASE `{to}{db[len(prefix):]}`")
        for table in tables_under(prefix):
            statement = create_statement(table, prefix).replace("REFERENCES `<prefix>", f"REFERENCES `{to}")
            copy = _renamed(table, prefix, to)
            conn.query(statement.replace("CREATE TABLE ", f"CREATE TABLE `{copy.split('.')[0][1:-1]}`.", 1))
    finally:
        conn.query("SET FOREIGN_KEY_CHECKS=1")


def _drop_databases(prefix: str) -> None:
    conn = dj.conn()
    conn.query("SET FOREIGN_KEY_CHECKS=0")
    try:
        for db in databases_under(prefix):
            conn.query(f"DROP DATABASE `{db}`")
    finally:
        conn.query("SET FOREIGN_KEY_CHECKS=1")


def _narrow_to_main(prefix: str) -> int:
    """Each `system` enum and Quarantine's `reason` under `prefix` taken back
    to main's members, with main's COMMENT, as main's DataJoint declared it."""
    rows = _query(
        "SELECT TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, IS_NULLABLE, COLUMN_COMMENT "
        "FROM information_schema.COLUMNS WHERE DATA_TYPE = 'enum' AND COLUMN_NAME IN ('system', 'reason')")
    conn = dj.conn()
    narrowed = 0
    conn.query("SET FOREIGN_KEY_CHECKS=0")
    try:
        for db, table, column, nullable, comment in rows:
            if not db.startswith(prefix):
                continue
            if column == "reason" and (db, table) != (f"{prefix}ingest", "quarantine"):
                continue
            members = (MAIN_REASONS if column == "reason"
                       else MAIN_WAIVABLE if (db, table) == (f"{prefix}ingest", "landed_without")
                       else MAIN_SYSTEMS)
            # A foreign-key child's copy has no comment as DataJoint declares
            # it; the table that declares the column has `:enum(...):`.
            own = _ENUM_COMMENT.match(comment)
            assert own or comment == "", f"{db}.{table}.{column}'s comment is not DataJoint's: {comment!r}"
            main_comment = f":{_enum(members)}:{own.group(1)}".replace("'", "''") if own else ""
            conn.query(f"ALTER TABLE `{db}`.`{table}` MODIFY COLUMN `{column}` {_enum(members)} "
                       f"{'NULL' if nullable == 'YES' else 'NOT NULL'} COMMENT '{main_comment}'")
            narrowed += 1
    finally:
        conn.query("SET FOREIGN_KEY_CHECKS=1")
    return narrowed


def _session_parents(prefix: str) -> dict:
    """A Session, and its Subject, under the suite's `prefix`, as
    `tests/schema/test_core.py` inserts them."""
    from wl_xpreproc.schema import pipeline

    pipeline.subject.Subject.insert1(
        {"subject": "pico", "sex": "M", "subject_birth_date": datetime.date(2020, 1, 1),
         "subject_description": ""},
        skip_duplicates=True,
    )
    key = {"subject": "pico", "session_datetime": datetime.datetime(2027, 3, 14, 9, 0)}
    pipeline.Session.insert1(key, skip_duplicates=True)
    return key


def insert_acquisition_system(to: str, system: str, prefix: str) -> dict:
    """One AcquisitionSystem row under the copy `to`, its Session parents
    copied from `prefix`; returns the row as the copy reads it back."""
    from wl_xpreproc.schema import core, pipeline

    key = _session_parents(prefix)
    for parent in (pipeline.subject.Subject, pipeline.Session):
        _query(f"INSERT IGNORE INTO {_renamed(parent.full_table_name, prefix, to)} "
               f"SELECT * FROM {parent.full_table_name} WHERE subject = %s", (key["subject"],))
    table = _renamed(core.AcquisitionSystem.full_table_name, prefix, to)
    _query(f"INSERT INTO {table} (subject, session_datetime, `system`) VALUES (%s, %s, %s)",
           (key["subject"], key["session_datetime"], system))
    return _query(f"SELECT subject, session_datetime, `system` FROM {table} WHERE `system` = %s", (system,))


@pytest.fixture(scope="module")
def every_schema(dj_conn, prefix):
    from wl_xpreproc import daemon

    daemon.activate_all(prefix=prefix)


def test_a_fresh_database_is_not_behind(every_schema, prefix):
    assert systems_enum.behind(prefix) == []
    assert systems_enum.statements(prefix) == []


def test_a_copy_of_mains_schema_is_widened_to_what_datajoint_declares(every_schema, prefix):
    from wl_xpreproc.schema import core, ingest

    quarantine = _renamed(ingest.Quarantine.full_table_name, prefix, COPY)
    landed_without = _renamed(ingest.LandedWithout.full_table_name, prefix, COPY)
    acquisition = _renamed(core.AcquisitionSystem.full_table_name, prefix, COPY)
    assert not databases_under(COPY)
    try:
        _copy_schema(prefix, COPY)
        narrowed = _narrow_to_main(COPY)
        _query(f"INSERT INTO {quarantine} (session_dir, failed_at, reason, detail) VALUES (%s, %s, %s, %s)",
               ("/scratch/q", datetime.datetime(2027, 1, 1), "unexpected_failure", b"\x00"))
        _query(f"INSERT INTO {landed_without} (subject, session_datetime, `system`, actor, reason, recorded_at, "
               "session_dir) VALUES (%s, %s, %s, %s, %s, %s, %s)",
               ("pico", datetime.datetime(2027, 1, 1), XCON_DIRNAME, "someone", "never came",
                datetime.datetime(2027, 1, 2), "/scratch/l"))
        insert_acquisition_system(COPY, "spikeglx", prefix)
        rows_before = {name: _query(f"SELECT * FROM {name}") for name in (quarantine, landed_without, acquisition)}

        before = systems_enum.behind(COPY)
        assert len(before) == narrowed
        assert {w.column for w in before} == {"system", "reason"}
        assert any(w.table == landed_without for w in before)
        assert any(w.table == quarantine and w.column == "reason" for w in before)
        assert all(w.table.startswith(f"`{COPY}") for w in before)

        assert systems_enum.widen(COPY) == len(before)
        assert systems_enum.behind(COPY) == []

        for table in tables_under(prefix):
            assert create_statement(table, prefix) == create_statement(_renamed(table, prefix, COPY), COPY), table
        assert {name: _query(f"SELECT * FROM {name}") for name in rows_before} == rows_before

        assert insert_acquisition_system(COPY, XEYES_SYSTEM, prefix) == (
            ("pico", datetime.datetime(2027, 3, 14, 9, 0), XEYES_SYSTEM),)
        _query(f"INSERT INTO {quarantine} (session_dir, failed_at, reason, detail) VALUES (%s, %s, %s, %s)",
               ("/scratch/two", datetime.datetime(2027, 1, 1), "two_eye_trackers", b"\x00"))
        assert _query(f"SELECT reason FROM {quarantine} WHERE session_dir = '/scratch/two'") == (
            ("two_eye_trackers",),)
    finally:
        _drop_databases(COPY)


def test_each_statement_keeps_the_column_and_rewrites_its_comment():
    declaring = Widening("`w9_core`.`kind`", "system", "enum('a')", "enum('a','b')", comment=":enum('a'):it's")
    child = Widening("`w9_core`.`segment`", "system", "enum('a')", "enum('a','b')")
    defaulted = Widening("`w9_core`.`run`", "system", "enum('a')", "enum('a','b')", nullable=True, default="a")

    assert declaring.statement() == ("ALTER TABLE `w9_core`.`kind` MODIFY COLUMN `system` enum('a','b') NOT NULL "
                                     "COMMENT ':enum(''a'',''b''):it''s'")
    assert child.statement() == ("ALTER TABLE `w9_core`.`segment` MODIFY COLUMN `system` enum('a','b') NOT NULL "
                                 "COMMENT ''")
    assert defaulted.statement() == ("ALTER TABLE `w9_core`.`run` MODIFY COLUMN `system` enum('a','b') "
                                     "NULL DEFAULT 'a' COMMENT ''")


def test_a_database_with_a_member_this_code_lacks_is_refused(every_schema, prefix):
    from wl_xpreproc.schema import ingest

    copy = "w1_"
    table = _renamed(ingest.LandedWithout.full_table_name, prefix, copy)
    try:
        _query(f"CREATE DATABASE `{copy}ingest`")
        _query(f"CREATE TABLE {table} LIKE {ingest.LandedWithout.full_table_name}")
        _query(f"ALTER TABLE {table} MODIFY COLUMN `system` {_enum((*MAIN_WAIVABLE, 'retired'))} NOT NULL")

        with pytest.raises(ValueError, match="retired"):
            systems_enum.behind(copy)
    finally:
        _drop_databases(copy)


def _behind_by_one(monkeypatch):
    monkeypatch.setattr(systems_enum, "behind",
                        lambda p: [Widening("`x`.`y`", "system", "enum('a')", "enum('a','b')")])


def test_run_once_refuses_a_database_behind_and_names_the_command(monkeypatch, prefix):
    from wl_xpreproc import daemon

    _behind_by_one(monkeypatch)

    with pytest.raises(systems_enum.SchemaBehind, match="widen-systems --prefix") as raised:
        daemon.run_once(prefix=prefix)

    assert f"wlxpp schemas widen-systems --prefix {prefix} --apply" in str(raised.value)
    assert all(statement in str(raised.value) for statement in systems_enum.statements(prefix))
    assert "DataJoint reads a table's columns once per process" in str(raised.value)


def test_scan_once_refuses_a_database_behind(monkeypatch, prefix, tmp_path):
    from wl_xpreproc.ingest import watcher

    _behind_by_one(monkeypatch)

    with pytest.raises(systems_enum.SchemaBehind, match="widen-systems --prefix"):
        watcher.scan_once(tmp_path, prefix=prefix)


def test_the_cli_prints_and_applies(every_schema, prefix, capsys):
    from wl_xpreproc.cli.main import main
    from wl_xpreproc.schema import core

    assert main(["schemas", "widen-systems", "--prefix", prefix]) == 0
    assert "nothing to widen" in capsys.readouterr().out

    copy = "w2_"
    table = _renamed(core.AcquisitionSystem.full_table_name, prefix, copy)
    try:
        _query(f"CREATE DATABASE `{copy}core`")
        _query(f"CREATE TABLE {table} LIKE {core.AcquisitionSystem.full_table_name}")
        _narrow_to_main(copy)
        pending = systems_enum.statements(copy)
        assert len(pending) == 3

        assert main(["schemas", "widen-systems", "--prefix", copy]) == 0
        printed = capsys.readouterr().out
        assert all(statement in printed for statement in pending)
        assert systems_enum.behind(copy) != []

        assert main(["schemas", "widen-systems", "--prefix", copy, "--apply"]) == 0
        assert "widened 1 column" in capsys.readouterr().out

        assert main(["schemas", "widen-systems", "--prefix", copy]) == 0
        assert "nothing to widen" in capsys.readouterr().out
    finally:
        _drop_databases(copy)


def test_the_databases_are_the_ones_the_pipeline_declares(every_schema, prefix):
    """`DATABASES`, under the suite's prefix, is every database activating
    the whole pipeline binds: each schema module's and each Element's."""
    from wl_xpreproc import daemon
    from wl_xpreproc.schema import pipeline

    declared = {schema.database for _name, schema in daemon._project_schemas() if schema is not None}
    declared |= {module.schema.database
                 for module in (pipeline.lab, pipeline.subject, pipeline.session, pipeline.event, pipeline.trial)}

    assert {f"{prefix}{name}" for name in systems_enum.DATABASES} == declared


def test_a_deployment_whose_prefix_extends_this_one_is_left_alone(every_schema, prefix):
    """A co-hosted deployment under `{prefix}demo_` is another pipeline's:
    this prefix's `behind` does not judge it, and its `widen` does not alter
    it."""
    from wl_xpreproc.schema import core

    other = f"{prefix}demo_"
    table = _renamed(core.AcquisitionSystem.full_table_name, prefix, other)
    try:
        _query(f"CREATE DATABASE `{other}core`")
        _query(f"CREATE TABLE {table} LIKE {core.AcquisitionSystem.full_table_name}")
        _narrow_to_main(other)
        narrowed = create_statement(table, other)

        assert systems_enum.behind(prefix) == []
        assert systems_enum.widen(prefix) == 0
        assert create_statement(table, other) == narrowed
        assert [w.table for w in systems_enum.behind(other)] == [table]
    finally:
        _drop_databases(other)


def test_land_without_refuses_a_database_behind_and_writes_nothing(every_schema, prefix, tmp_path, capsys):
    from wl_xpreproc.cli.main import main
    from wl_xpreproc.schema import ingest

    copy = "w3_"
    table = _renamed(ingest.LandedWithout.full_table_name, prefix, copy)
    try:
        _query(f"CREATE DATABASE `{copy}ingest`")
        _query(f"CREATE TABLE {table} LIKE {ingest.LandedWithout.full_table_name}")
        _narrow_to_main(copy)

        code = main(["land-without", "--session", str(tmp_path), "--system", XCON_DIRNAME, "--actor", "someone",
                     "--reason", "never came", "--prefix", copy])

        printed = capsys.readouterr()
        assert code == 1
        assert printed.out.startswith("refusing to run: ")
        assert f"wlxpp schemas widen-systems --prefix {copy} --apply" in printed.out
        assert "Traceback" not in printed.out + printed.err
        assert _query(f"SELECT COUNT(*) FROM {table}") == ((0,),)
    finally:
        _drop_databases(copy)


def _writing_commands(tmp_path):
    """Every CLI command that writes to the pipeline's databases, given what
    it needs to reach its first read or write of them."""
    from wl_xpreproc.archive.stage import SHARE_MARKER

    session = tmp_path / "2027-03-14_01"
    session.mkdir()
    nas = tmp_path / "nas"
    nas.mkdir()
    (nas / SHARE_MARKER).write_text("")
    return {
        "archive": ["archive", "--session", str(session), "--nas-root", str(nas), "--host", "h", "--share", "s"],
        "reclaim": ["reclaim", "--session", str(session)],
        "reclaim-kiosk": ["reclaim-kiosk", "--kiosk", str(session)],
        "rehydrate": ["rehydrate", "--session", str(session), "--nas-root", str(nas)],
        "land-without": ["land-without", "--session", str(session), "--system", XCON_DIRNAME, "--actor", "a",
                         "--reason", "r"],
        "add-nidq": ["add-nidq", "--session", str(session), "--actor", "a", "--reason", "r"],
        "waive-eye": ["waive-eye", "--session", str(session), "--actor", "a", "--reason", "r"],
        "hold": ["hold", "--session", str(session), "--verdict", "hold", "--actor", "a", "--reason", "r"],
        "clocks backfill": ["clocks", "backfill"],
        "nwb build": ["nwb", "build", "--subject", "pico", "--session-datetime", "2027-03-14T09:00:00",
                      "--montage-id", "0", "--activation-id", "0", "--nwb-root", str(tmp_path / "nwb")],
        "behaviour rerun": ["behaviour", "rerun", "pico", "2027-03-14T09:00:00", "0", "0"],
        "daemon": ["daemon"],
        "ingest": ["ingest", "--root", str(tmp_path)],
    }


_WRITING = ("archive", "reclaim", "reclaim-kiosk", "rehydrate", "land-without", "add-nidq", "waive-eye",
            "hold",
            "clocks backfill", "nwb build", "behaviour rerun", "daemon", "ingest")


@pytest.mark.parametrize("command", _WRITING)
def test_every_writing_command_refuses_a_database_behind(command, monkeypatch, prefix, tmp_path, capsys):
    from wl_xpreproc.cli.main import main
    from wl_xpreproc.eye.detect import registry

    _behind_by_one(monkeypatch)
    monkeypatch.setattr(registry, "unavailable_detectors", lambda: {})

    code = main([*_writing_commands(tmp_path)[command], "--prefix", prefix])

    printed = capsys.readouterr()
    assert code == 1, printed.out + printed.err
    assert printed.out.startswith("refusing to run: "), printed.out
    assert f"wlxpp schemas widen-systems --prefix {prefix} --apply" in printed.out
    assert "Traceback" not in printed.out + printed.err

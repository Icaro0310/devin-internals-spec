"""Fixture-generator tests: the synthetic DBs must be valid and deterministic."""

from __future__ import annotations

import sqlite3

from devin_internals.fixtures import (
    DEFAULT_SEED,
    LATEST_KNOWN_SCHEMA,
    create_acp_messages_db,
    create_sessions_db,
    create_state_vscdb,
)

SESSIONS_TABLES = {
    "sessions",
    "message_nodes",
    "tool_call_state",
    "prompt_history",
    "rendered_commits",
    "subagent_heads",
    "app_state",
    "refinery_schema_history",
}


def _tables(db_path) -> set[str]:
    con = sqlite3.connect(db_path)
    try:
        return {
            r[0]
            for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    finally:
        con.close()


def _count(db_path, table: str) -> int:
    con = sqlite3.connect(db_path)
    try:
        return con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        con.close()


def test_sessions_db_fixture_opens_and_is_populated(tmp_path):
    db = create_sessions_db(tmp_path / "sessions.db")

    assert SESSIONS_TABLES <= _tables(db)
    for table in SESSIONS_TABLES:
        assert _count(db, table) > 0, f"{table} should have synthetic rows"

    con = sqlite3.connect(db)
    try:
        assert con.execute(
            "SELECT MAX(version) FROM refinery_schema_history"
        ).fetchone()[0] == LATEST_KNOWN_SCHEMA
        # foreign keys resolve: every message node belongs to a real session
        orphans = con.execute(
            "SELECT COUNT(*) FROM message_nodes m"
            " LEFT JOIN sessions s ON s.id = m.session_id WHERE s.id IS NULL"
        ).fetchone()[0]
        assert orphans == 0
    finally:
        con.close()


def _table_info(db_path, table: str) -> list[tuple]:
    con = sqlite3.connect(db_path)
    try:
        return list(con.execute(f"PRAGMA table_info({table})"))
    finally:
        con.close()


def _foreign_keys(db_path, table: str) -> list[tuple]:
    con = sqlite3.connect(db_path)
    try:
        return list(con.execute(f"PRAGMA foreign_key_list({table})"))
    finally:
        con.close()


def _tool_call_cols(db_path) -> set[str]:
    return {row[1] for row in _table_info(db_path, "tool_call_state")}


def test_sessions_db_version_deltas_match_inspected_layout(tmp_path):
    """Generated stores apply the additive v18-v21 deltas per version."""
    db17 = create_sessions_db(tmp_path / "v17.db", schema_version=17)
    db19 = create_sessions_db(tmp_path / "v19.db", schema_version=19)
    db20 = create_sessions_db(tmp_path / "v20.db", schema_version=20)
    db21 = create_sessions_db(tmp_path / "v21.db", schema_version=21)

    assert "source_node_ids" not in _tool_call_cols(db17)
    assert "message_search" not in _tables(db17)
    assert "live_row_times" not in _tables(db17)

    assert "source_node_ids" in _tool_call_cols(db19)
    assert "message_search" in _tables(db19)
    assert "live_row_times" not in _tables(db19)

    assert "source_node_ids" in _tool_call_cols(db20)
    assert "message_search" in _tables(db20)
    assert "live_row_times" in _tables(db20)
    assert "session_window_tools" not in _tables(db20)

    assert "source_node_ids" in _tool_call_cols(db21)
    assert "message_search" in _tables(db21)
    assert "live_row_times" in _tables(db21)
    assert "session_window_tools" in _tables(db21)
    assert [
        (row[1], row[2], row[3], row[5])
        for row in _table_info(db21, "session_window_tools")
    ] == [
        ("session_id", "TEXT", 0, 1),
        ("window_tools_json", "TEXT", 1, 0),
    ]
    assert [
        (row[2], row[3], row[4], row[6])
        for row in _foreign_keys(db21, "session_window_tools")
    ] == [("sessions", "session_id", "id", "CASCADE")]


def test_acp_messages_fixture_opens(tmp_path):
    db = create_acp_messages_db(tmp_path / "acp.db")

    assert {"meta", "messages"} <= _tables(db)
    assert _count(db, "meta") > 0
    assert _count(db, "messages") > 0


def test_state_vscdb_fixture_opens(tmp_path):
    db = create_state_vscdb(tmp_path / "state.vscdb")

    assert "ItemTable" in _tables(db)
    assert _count(db, "ItemTable") > 0

    con = sqlite3.connect(db)
    try:
        assert con.execute("PRAGMA user_version").fetchone()[0] == 1
        windsurf_keys = con.execute(
            "SELECT COUNT(*) FROM ItemTable WHERE key LIKE 'windsurfSpace.%'"
        ).fetchone()[0]
        assert windsurf_keys > 0
    finally:
        con.close()


def test_fixtures_are_deterministic(tmp_path):
    a = create_sessions_db(tmp_path / "a" / "sessions.db")
    b = create_sessions_db(tmp_path / "b" / "sessions.db")
    assert a.read_bytes() == b.read_bytes()

    a = create_acp_messages_db(tmp_path / "a" / "acp.db")
    b = create_acp_messages_db(tmp_path / "b" / "acp.db")
    assert a.read_bytes() == b.read_bytes()

    a = create_state_vscdb(tmp_path / "a" / "state.vscdb")
    b = create_state_vscdb(tmp_path / "b" / "state.vscdb")
    assert a.read_bytes() == b.read_bytes()


def test_regeneration_overwrites_cleanly(tmp_path):
    db = create_sessions_db(tmp_path / "sessions.db")
    first = db.read_bytes()
    db = create_sessions_db(tmp_path / "sessions.db", seed=DEFAULT_SEED)
    assert db.read_bytes() == first


def test_make_fixture_contract_clean(tmp_path):
    """make-fixture output must pass the unified contract — synthetic markers
    are declared, not drift."""
    from devin_internals.cli import main
    from devin_internals.contract import check_contract

    out = tmp_path / "data"
    assert main(["make-fixture", str(out)]) == 0
    report = check_contract(out)
    assert report["checks"]["acp_messages"]["status"] == "ok"
    assert report["checks"]["sessions_db"]["status"] == "ok"
    assert report["checks"]["usage_shape"]["status"] == "ok"
    assert report["status"] == "ok"


def test_contract_detects_unknown_acp_version(tmp_path):
    import sqlite3

    from devin_internals.cli import main
    from devin_internals.contract import check_contract

    out = tmp_path / "data"
    assert main(["make-fixture", str(out)]) == 0
    db = next((out / "User" / "acp-messages").glob("*.db"))
    con = sqlite3.connect(db)
    con.execute("UPDATE meta SET value='99' WHERE key='schema_version'")
    con.commit()
    con.close()
    report = check_contract(out)
    assert report["checks"]["acp_messages"]["status"] == "drift"
    assert report["status"] == "drift"

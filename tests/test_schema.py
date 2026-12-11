"""Version-detector tests: v18 detected, unknown versions fail loudly."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from devin_internals import (
    SchemaDetectionError,
    UnknownSchemaVersionError,
    detect_schema_version,
)
from devin_internals.fixtures import create_acp_messages_db, create_sessions_db

SCHEMA_VERSIONS_CORPUS = (
    Path(__file__).resolve().parents[1] / "fixtures" / "schema-versions"
)


def test_detects_v18(tmp_path):
    db = create_sessions_db(tmp_path / "sessions.db", schema_version=18)

    info = detect_schema_version(db)

    assert info["schema_version"] == 18
    assert info["schema_compat_version"] == 18
    assert info["known"] is True
    assert info["supported"] is True
    # v18 is known but no longer the newest inspected layout (v21 is),
    # so verified reports False for a v18 store.
    assert info["verified"] is False
    assert info["min_supported"] == 15
    assert info["max_supported"] == 21


def test_detects_committed_v18_fixture():
    """The real devin-dream D06 drift store gates as known+supported."""
    db = SCHEMA_VERSIONS_CORPUS / "sessions-v18.db"

    info = detect_schema_version(db)

    assert info["schema_version"] == 18
    assert info["schema_compat_version"] == 18
    assert info["known"] is True
    assert info["supported"] is True
    assert info["verified"] is False


def test_committed_v22_fixture_raises():
    """The committed first-unknown-version canary still fails loudly."""
    db = SCHEMA_VERSIONS_CORPUS / "sessions-v22.db"

    with pytest.raises(UnknownSchemaVersionError, match="version 22"):
        detect_schema_version(db)


def test_committed_v19_fixture_detects():
    """v19 was the canary before the bump — now inside the known range."""
    db = SCHEMA_VERSIONS_CORPUS / "sessions-v19.db"

    info = detect_schema_version(db)

    assert info["schema_version"] == 19
    assert info["known"] is True
    assert info["supported"] is True
    assert info["verified"] is False


def test_last_verified_layout_reports_verified(tmp_path):
    db = create_sessions_db(tmp_path / "sessions.db", schema_version=21)

    info = detect_schema_version(db)

    assert info["schema_version"] == 21
    assert info["known"] is True
    assert info["supported"] is True
    assert info["verified"] is True

    # The generated store must carry the inspected v21 layout, not v17 DDL
    # with a faked ledger marker (migrations 18-21 are all additive).
    con = sqlite3.connect(db)
    try:
        tables = {
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        tool_call_cols = {
            row[1] for row in con.execute("PRAGMA table_info(tool_call_state)")
        }
    finally:
        con.close()
    assert "source_node_ids" in tool_call_cols
    assert "message_search" in tables
    assert "live_row_times" in tables
    assert "session_window_tools" in tables


def test_accepts_str_path_and_tilde(tmp_path):
    db = create_sessions_db(tmp_path / "sessions.db")
    info = detect_schema_version(str(db))
    assert info["schema_version"] == 21


@pytest.mark.parametrize("version", [22, 99])
def test_unknown_version_fails_loudly(tmp_path, version):
    db = create_sessions_db(tmp_path / "sessions.db", schema_version=version)

    with pytest.raises(UnknownSchemaVersionError, match=f"version {version}"):
        detect_schema_version(db)


def test_old_but_known_version_reports_unsupported(tmp_path):
    db = create_sessions_db(tmp_path / "sessions.db", schema_version=10)

    info = detect_schema_version(db)
    assert info["schema_version"] == 10
    assert info["known"] is True
    assert info["supported"] is False


def test_missing_file_fails(tmp_path):
    with pytest.raises(SchemaDetectionError, match="no such file"):
        detect_schema_version(tmp_path / "nope.db")


def test_wrong_db_fails(tmp_path):
    """A valid SQLite DB without refinery_schema_history is not sessions.db."""
    db = create_acp_messages_db(tmp_path / "acp.db")

    with pytest.raises(SchemaDetectionError, match="refinery_schema_history"):
        detect_schema_version(db)


def test_empty_history_fails(tmp_path):
    db = create_sessions_db(tmp_path / "sessions.db")
    con = sqlite3.connect(db)
    with con:
        con.execute("DELETE FROM refinery_schema_history")
    con.close()

    with pytest.raises(SchemaDetectionError, match="empty"):
        detect_schema_version(db)


def test_detector_does_not_modify_db(tmp_path):
    db = create_sessions_db(tmp_path / "sessions.db")
    before = db.read_bytes()

    detect_schema_version(db)

    assert db.read_bytes() == before
    assert not (tmp_path / "sessions.db-wal").exists()

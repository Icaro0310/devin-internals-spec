"""Deterministic synthetic fixtures that mimic Devin's local stores.

Only the *DDL* is copied from the real stores (inspected read-only via
``sqlite_master``); every row inserted is synthetic. No real session content
is ever reproduced.

All generators are deterministic: given the same ``seed`` they produce
byte-identical databases, so tests can rely on stable output on Windows and
Linux alike.
"""

from __future__ import annotations

import hashlib
import json
import random
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from devin_internals import schema as _schema

LATEST_KNOWN_SCHEMA = _schema.LATEST_KNOWN_SCHEMA
MIN_SUPPORTED_SCHEMA = _schema.MIN_SUPPORTED_SCHEMA
DEFAULT_SEED = 0xD317

# Dates the real migrations landed (docs/SPEC.pt-BR.md §1 — public timeline,
# not row content; 18-20 observed in the live v20 store's ledger,
# field-inspected 2026-10-26, 21 observed in the live v21 store's ledger).
# Versions without an observed date get an obviously synthetic one.
_MIGRATION_APPLIED_ON = {
    **{v: "2026-05-06" for v in range(1, 16)},
    16: "2026-07-05",
    17: "2026-09-14",
    18: "2026-10-26",
    19: "2026-10-26",
    20: "2026-10-26",
    21: "2026-11-25",
}
_FUTURE_MIGRATION_DATE = "9999-12-31"

_BASE_TS_MS = 1_780_000_000_000

# ---------------------------------------------------------------------------
# DDL — copied verbatim from the real stores (schema only, verified 2026-09-29)
# ---------------------------------------------------------------------------

SESSIONS_DB_DDL_V17 = """
CREATE TABLE sessions (
  id TEXT PRIMARY KEY,
  working_directory TEXT NOT NULL,
  backend_type TEXT NOT NULL,
  model TEXT NOT NULL,
  agent_mode TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  last_activity_at INTEGER NOT NULL, title TEXT, main_chain_id INTEGER, shell_last_seen_index INTEGER DEFAULT 0, cogs_json TEXT, workspace_dirs TEXT, hidden INTEGER NOT NULL DEFAULT 0, metadata TEXT);
CREATE TABLE message_nodes (
  row_id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL,
  node_id INTEGER NOT NULL,
  parent_node_id INTEGER,
  chat_message TEXT NOT NULL,
  created_at INTEGER NOT NULL, metadata TEXT,
  FOREIGN KEY (session_id) REFERENCES sessions(id),
  UNIQUE(session_id, node_id)
);
CREATE TABLE tool_call_state (
    session_id    TEXT    NOT NULL,
    tool_call_id  TEXT    NOT NULL,
    tool_call_json     TEXT,
    tool_call_update_json TEXT,
    PRIMARY KEY (session_id, tool_call_id),
    FOREIGN KEY (session_id) REFERENCES sessions(id)
);
CREATE TABLE prompt_history (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  content TEXT NOT NULL,
  timestamp INTEGER NOT NULL,
  session_id TEXT NOT NULL
, is_shell INTEGER NOT NULL DEFAULT 0);
CREATE TABLE rendered_commits (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL,
  sequence_number INTEGER NOT NULL,
  rendered_html TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  FOREIGN KEY (session_id) REFERENCES sessions(id),
  UNIQUE(session_id, sequence_number)
);
CREATE TABLE subagent_heads (
    session_id    TEXT    NOT NULL,
    agent_id      TEXT    NOT NULL,
    chain_node_id INTEGER NOT NULL,
    updated_at    INTEGER NOT NULL,
    PRIMARY KEY (session_id, agent_id),
    FOREIGN KEY (session_id) REFERENCES sessions(id)
);
CREATE TABLE app_state (
    key TEXT PRIMARY KEY NOT NULL,
    value TEXT NOT NULL
);
CREATE TABLE refinery_schema_history(
             version int4 PRIMARY KEY,
             name VARCHAR(255),
             applied_on VARCHAR(255),
             checksum VARCHAR(255));
CREATE INDEX idx_message_nodes_session
  ON message_nodes(session_id);
CREATE INDEX idx_prompt_history_session
  ON prompt_history(session_id);
CREATE INDEX idx_prompt_history_timestamp
  ON prompt_history(timestamp DESC);
CREATE INDEX idx_rendered_commits_session
  ON rendered_commits(session_id, sequence_number);
CREATE INDEX idx_sessions_activity
  ON sessions(last_activity_at DESC);
CREATE INDEX idx_sessions_hidden ON sessions(hidden);
"""

ACP_MESSAGES_DDL = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE messages (position INTEGER PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL);
"""

STATE_VSCDB_DDL = """
CREATE TABLE ItemTable (key TEXT UNIQUE ON CONFLICT REPLACE, value BLOB);
PRAGMA user_version = 1;
"""

# Additive migration deltas copied from live stores' ``sqlite_master``
# (v18-v20 field-inspected 2026-10-26, v21 field-inspected 2026-12-09).
# ``create_sessions_db`` applies them in order for every target version >= the
# delta's version, so generated stores carry the real inspected layout instead
# of v17 DDL with a faked ledger marker.
_SESSIONS_DB_DELTAS = {
    18: "ALTER TABLE tool_call_state ADD COLUMN source_node_ids TEXT;",
    19: """CREATE VIRTUAL TABLE message_search USING fts5(
  content,
  content = '',
  contentless_delete = 1,
  tokenize = 'unicode61'
);""",
    20: """CREATE TABLE live_row_times (
    session_id  TEXT NOT NULL,
    row_key     TEXT NOT NULL,
    started_at  TEXT NOT NULL,
    PRIMARY KEY (session_id, row_key)
);""",
    21: """CREATE TABLE session_window_tools (
    session_id        TEXT PRIMARY KEY,
    window_tools_json TEXT NOT NULL,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);""",
}


def _checksum(seed: int, version: int) -> str:
    return hashlib.sha256(f"fixture:{seed}:{version}".encode()).hexdigest()


def _fake_uuid(seed: int, tag: str) -> str:
    h = hashlib.sha256(f"uuid:{seed}:{tag}".encode()).hexdigest()
    return f"{h[:8]}-{h[8:12]}-5{h[13:16]}-8{h[17:20]}-{h[20:32]}"


def create_sessions_db(
    path: str | Path,
    *,
    schema_version: int = LATEST_KNOWN_SCHEMA,
    seed: int = DEFAULT_SEED,
    n_sessions: int = 3,
) -> Path:
    """Create a synthetic ``sessions.db`` at ``path``.

    The layout is the real v17 DDL plus the additive deltas of
    ``_SESSIONS_DB_DELTAS`` for every version >= the delta's version, so a
    store at any inspected version through v21 carries that version's real
    layout. Values above :data:`LATEST_KNOWN_SCHEMA` only control the rows
    written to ``refinery_schema_history``/``app_state`` (use them to
    exercise the unknown-version path of the detector).
    """
    if schema_version < 1:
        raise ValueError("schema_version must be >= 1")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()

    rng = random.Random(seed)
    con = sqlite3.connect(path)
    with con:
        con.executescript(SESSIONS_DB_DDL_V17)
        for v in range(18, min(schema_version, LATEST_KNOWN_SCHEMA) + 1):
            con.executescript(_SESSIONS_DB_DELTAS[v])
        for v in range(1, schema_version + 1):
            con.execute(
                "INSERT INTO refinery_schema_history(version, name, applied_on, checksum)"
                " VALUES (?, ?, ?, ?)",
                (
                    v,
                    f"synthetic_migration_{v:02d}",
                    _MIGRATION_APPLIED_ON.get(v, _FUTURE_MIGRATION_DATE),
                    _checksum(seed, v),
                ),
            )
        con.execute(
            "INSERT INTO app_state(key, value) VALUES (?, ?)",
            ("schema_compat_version", str(schema_version)),
        )
        for i in range(n_sessions):
            _insert_session(con, rng, seed, i)
    con.close()
    return path


def _insert_session(con: sqlite3.Connection, rng: random.Random, seed: int, i: int) -> None:
    sid = _fake_uuid(seed, f"session-{i}")
    created = _BASE_TS_MS + i * 3_600_000
    con.execute(
        "INSERT INTO sessions(id, working_directory, backend_type, model, agent_mode,"
        " created_at, last_activity_at, title, main_chain_id, shell_last_seen_index,"
        " cogs_json, workspace_dirs, hidden, metadata)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            sid,
            f"/fixture/workspace/{i:02d}",
            "fixture-backend",
            "fixture-model",
            "fixture-mode",
            created,
            created + 120_000,
            f"Fixture session {i}",
            1,
            0,
            json.dumps({"synthetic": True}),
            json.dumps([f"/fixture/workspace/{i:02d}"]),
            0,
            json.dumps({"synthetic": True}),
        ),
    )

    n_nodes = rng.randint(4, 7)
    for node_id in range(1, n_nodes + 1):
        parent = None if node_id == 1 else rng.randrange(1, node_id)
        role = "user" if node_id % 2 else "agent"
        con.execute(
            "INSERT INTO message_nodes(session_id, node_id, parent_node_id,"
            " chat_message, created_at, metadata) VALUES (?, ?, ?, ?, ?, ?)",
            (
                sid,
                node_id,
                parent,
                json.dumps(
                    {"synthetic": True, "role": role, "text": f"fixture message {i}.{node_id}"}
                ),
                created + node_id * 10_000,
                json.dumps({"synthetic": True}),
            ),
        )

    for tc in range(2):
        con.execute(
            "INSERT INTO tool_call_state(session_id, tool_call_id, tool_call_json,"
            " tool_call_update_json) VALUES (?, ?, ?, ?)",
            (
                sid,
                f"fixture-tool-call-{i}-{tc}",
                json.dumps({"synthetic": True, "kind": "tool_call", "n": tc}),
                json.dumps({"synthetic": True, "kind": "tool_call_update", "n": tc}),
            ),
        )

    for p in range(2):
        con.execute(
            "INSERT INTO prompt_history(content, timestamp, session_id, is_shell)"
            " VALUES (?, ?, ?, ?)",
            (f"synthetic prompt {i}.{p}", created + p * 5_000, sid, 0),
        )

    con.execute(
        "INSERT INTO rendered_commits(session_id, sequence_number, rendered_html,"
        " created_at) VALUES (?, ?, ?, ?)",
        (sid, 0, "<div>fixture rendered commit</div>", created + 60_000),
    )
    con.execute(
        "INSERT INTO subagent_heads(session_id, agent_id, chain_node_id, updated_at)"
        " VALUES (?, ?, ?, ?)",
        (sid, f"fixture-agent-{i}", 1, created + 90_000),
    )


# Real kind vocabulary observed on live acp-messages DBs (v6):
# user_message / agent_message / agent_thought / tool_call / plan / subagent.
# The generator emits the four core kinds.
_ACP_KINDS = ("user_message", "agent_message", "agent_thought", "tool_call")


def _acp_payload(kind: str, pos: int) -> dict:
    """Minimal meta.schema_version=6 payload for ``kind``.

    Shape matches fixtures/message-schemas/<kind>.schema-v6.json verified
    requirements; values are synthetic placeholders only.
    """
    if kind == "tool_call":
        return {
            "kind": "tool_call",
            "id": f"synthetic-msg-{pos}",
            "sourceEventIsStart": True,
            "warnings": [],
            "content": {
                "toolCallId": f"synthetic-tc-{pos}",
                "_meta": {
                    "cognition.ai/inferenceToolName": "synthetic_tool",
                    "synthetic": True,
                },
            },
        }
    session_update = {
        "user_message": "user_message_chunk",
        "agent_message": "agent_message_chunk",
        "agent_thought": "agent_thought_chunk",
    }[kind]
    block: dict[str, object] = {
        "sessionUpdate": session_update,
        "content": {"type": "text", "text": "synthetic"},
        "_meta": {"synthetic": True},
    }
    if kind == "user_message":
        block["_meta"] = {  # type: ignore[index]
            "synthetic": True,
            "cognition.ai/clientMessageId": f"synthetic-client-{pos}",
            "cognition.ai/messageSubIndex": 0,
            "cognition.ai/timestamp": "2026-01-01T00:00:00Z",
        }
    return {"kind": kind, "id": f"synthetic-msg-{pos}", "content": [block]}


def create_acp_messages_db(path: str | Path, *, seed: int = DEFAULT_SEED) -> Path:
    """Create a synthetic per-session ``acp-messages/*.db`` at ``path``."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()

    rng = random.Random(seed)
    sid = _fake_uuid(seed, "acp-session")
    n_messages = rng.randint(4, 8)
    con = sqlite3.connect(path)
    with con:
        con.executescript(ACP_MESSAGES_DDL)
        con.executemany(
            "INSERT INTO meta(key, value) VALUES (?, ?)",
            [
                ("schema_version", "6"),
                ("info", json.dumps(
                    {"title": f"Fixture ACP session {sid[:8]}",
                     "configOptions": [], "availableCommands": [],
                     "synthetic": True})),
                ("message_count", str(n_messages)),
                ("truncated", "0"),
                ("fixture.session_id", sid),
                ("fixture.created_at", str(_BASE_TS_MS)),
            ],
        )
        # Payloads model the real meta.schema_version=6 shapes verified in
        # fixtures/message-schemas/ — synthetic values, real field names —
        # so generated stores pass `message_schemas.verify_db` clean.
        for pos in range(n_messages):
            kind = _ACP_KINDS[pos % len(_ACP_KINDS)]
            con.execute(
                "INSERT INTO messages(position, kind, payload) VALUES (?, ?, ?)",
                (pos, kind, json.dumps(_acp_payload(kind, pos))),
            )
    con.close()
    return path


def create_state_vscdb(path: str | Path, *, seed: int = DEFAULT_SEED) -> Path:
    """Create a synthetic ``state.vscdb`` at ``path``."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()

    con = sqlite3.connect(path)
    with con:
        con.executescript(STATE_VSCDB_DDL)
        con.executemany(
            "INSERT INTO ItemTable(key, value) VALUES (?, ?)",
            [
                (
                    "windsurfSpace.fixture.workspaceId",
                    json.dumps({"synthetic": True, "id": _fake_uuid(seed, "workspace")}),
                ),
                (
                    "windsurfSpace.fixture.lastSessionId",
                    json.dumps({"synthetic": True, "id": _fake_uuid(seed, "session")}),
                ),
                ("windsurfSpace.fixture.windowState", json.dumps({"synthetic": True})),
                ("fixture.unrelated.key", json.dumps({"synthetic": True})),
            ],
        )
    con.close()
    return path


def create_devin_data_dir(
    root: str | Path,
    *,
    seed: int = DEFAULT_SEED,
    n_acp_dbs: int = 2,
    schema_version: int = LATEST_KNOWN_SCHEMA,
    n_sessions: int = 3,
) -> dict[str, Path | list[Path] | None]:
    """Create a synthetic Devin data directory tree under ``root``.

    Mirrors the real layout::

        <root>/cli/sessions.db
        <root>/User/acp-messages/<uuid>.db        (n_acp_dbs files)
        <root>/User/globalStorage/state.vscdb

    Returns the created paths so callers/tests can locate stores the same way
    ``devin-inspect health`` does.
    """
    root = Path(root)
    sessions_db = create_sessions_db(
        root / "cli" / "sessions.db",
        schema_version=schema_version,
        seed=seed,
        n_sessions=n_sessions,
    )
    acp_dbs = [
        create_acp_messages_db(
            root / "User" / "acp-messages" / f"{_fake_uuid(seed, f'acp-{i}')}.db",
            seed=seed + i,
        )
        for i in range(n_acp_dbs)
    ]
    state_vscdb = create_state_vscdb(
        root / "User" / "globalStorage" / "state.vscdb", seed=seed
    )
    return {
        "root": root,
        "sessions_db": sessions_db,
        "acp_messages": acp_dbs,
        "state_vscdb": state_vscdb,
    }


# ---------------------------------------------------------------------------
# Non-Devin session surfaces (docs/SESSION-SURFACES.md §6.3–§6.5, §7)
#
# Unlike the Devin stores above there is no verbatim DDL to copy: the layouts
# below follow the *documented* file shapes (envelope, record kinds, column
# list) observed by the reference parsers. Every timestamp is a fixed epoch-ms
# offset from _BASE_TS_MS — no wall-clock reads — so generated stores are
# byte-stable and every "last activity" is comfortably stale for the §5
# ended_at inference chain.
# ---------------------------------------------------------------------------

_CORPUS_T0_MS = _BASE_TS_MS  # session-corpus anchor: ~2026-05, always "old"


def ms_to_iso(ms: int) -> str:
    """Epoch milliseconds → ISO 8601 with millisecond precision and ``Z``."""
    return (
        datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _reset_dir(path: Path) -> Path:
    """Delete ``path`` and recreate it empty; failure propagates loudly —
    no ``ignore_errors``, a stale session must never survive silently."""
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)
    return path


def _iso_to_ms(iso: str) -> int:
    """Inverse of :func:`ms_to_iso` — the ``Z``-suffixed form only."""
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000)


def _write_jsonl(path: Path, lines: list[str], *, trailing_newline: bool = True) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines) + ("\n" if trailing_newline else "")
    # Bytes, not write_text: text mode translates \n → os.linesep on Windows,
    # which would make regenerated corpora differ from the committed (LF)
    # fixtures the parity contract relies on.
    path.write_bytes(text.encode("utf-8"))
    return path


def _copilot_event(seq: int, parent: str | None, ts_ms: int, type_: str, data: dict) -> dict:
    """One events.jsonl record — envelope {id, parentId, timestamp, type, data}."""
    return {
        "id": f"evt-{seq:04d}",
        "parentId": parent,
        "timestamp": ms_to_iso(ts_ms),
        "type": type_,
        "data": data,
    }


def _copilot_workspace_yaml(seed_path: str) -> str:
    # workspace.yaml is a flat key: value file; git_root is the preferred
    # workspace seed per §6.3.
    return f"git_root: {seed_path}\ncwd: {seed_path}\n"


def create_copilot_session_state(root: str | Path, *, seed: int = DEFAULT_SEED) -> dict:
    """Create a synthetic copilot-cli root under ``root`` (``~/.copilot`` shape).

    Covers all three layouts in SESSION-SURFACES §6.3:

    - ``session-state/<uuid>/{events.jsonl, workspace.yaml}`` — two sessions:
      ``alpha`` with an explicit ``session.shutdown`` (§5.1 close, no warning)
      and ``beta`` with no close marker and stale timestamps (§5.3 inferred
      close → ``no-end-marker``).
    - ``session-state/<uuid>.jsonl`` — one flat session with a shutdown but no
      workspace.yaml (``unknown-workspace``, id stays null per §4).
    - ``history-session-state/<uuid>/`` — one legacy session, clean close.

    Returns ``{"root", "sessions": [...]}`` with per-session facts (native_id,
    workspace seed, event count, ms timestamps) for manifest generation.

    The builder owns the session-store dirs and clears their contents before
    writing (reseed correctness: a reader must never scan orphan sessions).
    Callers must pass a disposable fixture root — never a real
    ``$COPILOT_HOME``/``~/.copilot``.
    """
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    # session-state/ and history-session-state/ are pure session stores, so
    # clearing them is surgical scope: touch nothing else under root.
    for store in ("session-state", "history-session-state"):
        _reset_dir(root / store)
    sessions: list[dict] = []

    def emit(key: str, layout: str, events_dir: Path | None, events_file: Path,
             workspace_seed: str | None, events: list[dict]) -> None:
        _write_jsonl(events_file, [json.dumps(e) for e in events])
        if events_dir is not None and workspace_seed is not None:
            (events_dir / "workspace.yaml").write_bytes(
                _copilot_workspace_yaml(workspace_seed).encode("utf-8")
            )
        stamps = [e["timestamp"] for e in events]
        assert stamps == sorted(stamps), f"{key}: events must be time-ordered"
        sessions.append(
            {
                "key": key,
                "native_id": events_file.name.removesuffix(".jsonl")
                if events_dir is None
                else events_dir.name,
                "layout": layout,
                "workspace_seed": workspace_seed,
                "events_path": events_file,
                "started_ms": _iso_to_ms(events[0]["timestamp"]),
                "last_activity_ms": _iso_to_ms(events[-1]["timestamp"]),
                "closed_ms": next(
                    (
                        _iso_to_ms(e["timestamp"])
                        for e in reversed(events)
                        if e["type"] == "session.shutdown"
                    ),
                    None,
                ),
                "event_count": len(events),
            }
        )

    t = _CORPUS_T0_MS
    alpha_id = _fake_uuid(seed, "copilot-alpha")
    # alpha doubles as the evidence fixture (docs/SESSION-EVIDENCE.md):
    # tool.execution_start/complete are observed real event types; the
    # assistant reply carries a 'tests passed' claim corroborated by the
    # pytest call exiting 0 → verified.
    emit(
        "alpha",
        "session-state-dir",
        root / "session-state" / alpha_id,
        root / "session-state" / alpha_id / "events.jsonl",
        "/fixture/workspace/alpha",
        [
            _copilot_event(1, None, t, "session.start",
                           {"id": alpha_id, "version": "0.0.0-fixture"}),
            _copilot_event(2, "evt-0001", t + 5_000, "user.message",
                           {"text": "xyzzy copilot marker alpha"}),
            _copilot_event(3, "evt-0002", t + 8_000, "tool.execution_start",
                           {"toolCallId": "call-alpha-1", "toolName": "bash",
                            "input": {"command": "pytest -q"}}),
            _copilot_event(4, "evt-0003", t + 12_000, "tool.execution_complete",
                           {"toolCallId": "call-alpha-1", "status": "completed",
                            "exitCode": 0, "output": "xyzzy 5 passed in 0.42s"}),
            _copilot_event(5, "evt-0004", t + 15_000, "assistant.message",
                           {"text": "xyzzy copilot marker alpha reply: "
                                    "all tests passed"}),
            _copilot_event(6, "evt-0005", t + 20_000, "session.shutdown",
                           {"reason": "fixture-close"}),
        ],
    )
    beta_id = _fake_uuid(seed, "copilot-beta")
    emit(
        "beta",
        "session-state-dir",
        root / "session-state" / beta_id,
        root / "session-state" / beta_id / "events.jsonl",
        "/fixture/workspace/beta",
        [
            _copilot_event(1, None, t + 3_600_000, "session.start",
                           {"id": beta_id, "version": "0.0.0-fixture"}),
            _copilot_event(2, "evt-0001", t + 3_605_000, "user.message",
                           {"text": "xyzzy copilot marker beta"}),
            _copilot_event(3, "evt-0002", t + 3_610_000, "assistant.message",
                           {"text": "xyzzy copilot marker beta reply"}),
        ],
    )
    gamma_id = _fake_uuid(seed, "copilot-gamma")
    emit(
        "gamma",
        "session-state-flat",
        None,
        root / "session-state" / f"{gamma_id}.jsonl",
        None,
        [
            _copilot_event(1, None, t + 7_200_000, "session.start",
                           {"id": gamma_id, "version": "0.0.0-fixture"}),
            _copilot_event(2, "evt-0001", t + 7_205_000, "user.message",
                           {"text": "xyzzy copilot marker gamma"}),
            _copilot_event(3, "evt-0002", t + 7_215_000, "session.shutdown",
                           {"reason": "fixture-close"}),
        ],
    )
    delta_id = _fake_uuid(seed, "copilot-delta")
    emit(
        "delta",
        "history-session-state",
        root / "history-session-state" / delta_id,
        root / "history-session-state" / delta_id / "events.jsonl",
        "/fixture/workspace/legacy",
        [
            _copilot_event(1, None, t + 10_800_000, "session.start",
                           {"id": delta_id, "version": "0.0.0-fixture"}),
            _copilot_event(2, "evt-0001", t + 10_805_000, "user.message",
                           {"text": "xyzzy copilot marker delta"}),
            _copilot_event(3, "evt-0002", t + 10_808_000, "assistant.message",
                           {"text": "xyzzy copilot marker delta reply"}),
            _copilot_event(4, "evt-0003", t + 10_830_000, "session.shutdown",
                           {"reason": "fixture-close"}),
        ],
    )
    return {"root": root, "sessions": sessions}


def _ws_dir_name(seed: int, tag: str) -> str:
    """Deterministic 32-hex workspace dir name — VS Code's stable ws hash."""
    return hashlib.sha256(f"wsdir:{seed}:{tag}".encode()).hexdigest()[:32]


CODEX_THREADS_DDL = """
CREATE TABLE threads (
  id TEXT PRIMARY KEY,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  cwd TEXT NOT NULL,
  has_user_event INTEGER NOT NULL
);
"""


def _rollout_record(ts_ms: int, type_: str, payload: dict) -> str:
    return json.dumps({"timestamp": ms_to_iso(ts_ms), "type": type_, "payload": payload})


def _rollout_meta(native_id: str, cwd: str, ts_ms: int, **extra: str) -> str:
    return _rollout_record(
        ts_ms, "session_meta", {"id": native_id, "cwd": cwd, "timestamp": ms_to_iso(ts_ms), **extra}
    )


def _rollout_task(kind: str, ts_ms: int) -> str:
    return _rollout_record(ts_ms, "event_msg", {"type": kind})


def _rollout_message(ts_ms: int, role: str, text: str) -> str:
    """A ``response_item`` message record (spec v3.4.4 shape — Responses-API
    style ``content`` blocks; input_text for the user, output_text for the
    agent)."""
    block = "output_text" if role == "assistant" else "input_text"
    return _rollout_record(
        ts_ms, "response_item",
        {"type": "message", "role": role,
         "content": [{"type": block, "text": text}]},
    )


def _rollout_exec(ts_ms: int, call_id: str, command: list[str]) -> str:
    """A ``response_item`` exec record — invocation side carrying the
    ``command`` key SESSION-EVIDENCE §6.4 names. ``call_id`` pairs the
    invocation with its output record."""
    return _rollout_record(
        ts_ms, "response_item",
        {"type": "function_call", "call_id": call_id, "name": "shell",
         "arguments": {"command": command}},
    )


def _rollout_exec_output(ts_ms: int, call_id: str, output: str, exit_code: int) -> str:
    """A ``response_item`` exec record — result side carrying the
    ``output``/``exit_code`` keys."""
    return _rollout_record(
        ts_ms, "response_item",
        {"type": "function_call_output", "call_id": call_id,
         "output": {"output": output, "exit_code": exit_code}},
    )


def create_codex_store(root: str | Path, *, seed: int = DEFAULT_SEED) -> dict:
    """Create a synthetic codex-cli home under ``root`` (``~/.codex`` shape).

    SESSION-SURFACES §6.4: ``state_4.sqlite`` wins for its two ``threads``
    rows (``id``, ``created_at``, ``updated_at``, ``cwd``, ``has_user_event`` —
    the exact column list the reference parser selects). Neither thread has a
    close marker, so both are stale-activity inferred closes (§5.3,
    ``no-end-marker``). ``sessions/`` holds four rollout JSONL files:

    - ``rollout-closed``: ``session_meta`` + ``task_started`` + ``task_complete``
      (explicit close, §5.1).
    - ``rollout-open``: ``task_started`` with no matching ``task_complete``
      (``session-open`` per §6.4).
    - ``rollout-forked``: ``forked_from_id`` present — must be ignored.
    - ``rollout-duplicate``: same native id + cwd as thread A — ``duplicates``.

    Returns ``{"root", "state_db", "sessions", "ignored"}`` for manifest use.

    The builder owns the session stores (``state_*.sqlite``, ``sessions/``)
    and clears them before writing. Callers must pass a disposable fixture
    root — never a real ``$CODEX_HOME``/``~/.codex``.
    """
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    # Surgical scope: remove only session-store artifacts — every
    # state_*.sqlite (any N, catching orphans from other seeds) and the
    # contents of sessions/. No ignore_errors: failures propagate loudly.
    for stale_db in root.glob("state_*.sqlite"):
        stale_db.unlink()
    sessions_dir = root / "sessions"
    if sessions_dir.exists():
        shutil.rmtree(sessions_dir)
    state_db = root / "state_4.sqlite"

    t = _CORPUS_T0_MS
    thread_a = _fake_uuid(seed, "codex-thread-a")
    thread_b = _fake_uuid(seed, "codex-thread-b")
    rows = [
        (thread_a, t + 14_400_000, t + 14_520_000, "/fixture/workspace/codex-a", 1),
        (thread_b, t + 18_000_000, t + 18_060_000, "/fixture/workspace/codex-b", 0),
    ]
    con = sqlite3.connect(state_db)
    with con:
        con.executescript(CODEX_THREADS_DDL)
        con.executemany(
            "INSERT INTO threads(id, created_at, updated_at, cwd, has_user_event)"
            " VALUES (?, ?, ?, ?, ?)",
            rows,
        )
    con.close()

    sessions: list[dict] = [
        {
            "key": "thread-a",
            "native_id": thread_a,
            "workspace_seed": "/fixture/workspace/codex-a",
            "started_ms": t + 14_400_000,
            "last_activity_ms": t + 14_520_000,
            "closed_ms": None,
            "event_count": None,
            "source": "state-4",
        },
        {
            "key": "thread-b",
            "native_id": thread_b,
            "workspace_seed": "/fixture/workspace/codex-b",
            "started_ms": t + 18_000_000,
            "last_activity_ms": t + 18_060_000,
            "closed_ms": None,
            "event_count": None,
            "source": "state-4",
        },
    ]

    rollout_c = _fake_uuid(seed, "codex-rollout-c")
    rollout_d = _fake_uuid(seed, "codex-rollout-d")
    rollout_e = _fake_uuid(seed, "codex-rollout-e")  # forked — never a session
    rollout_f = _fake_uuid(seed, "codex-rollout-f")
    rollout_g = _fake_uuid(seed, "codex-rollout-g")
    files = {
        "rollout-closed.jsonl": [
            _rollout_meta(rollout_c, "/fixture/workspace/codex-c", t + 21_600_000),
            _rollout_task("task_started", t + 21_605_000),
            _rollout_task("task_complete", t + 21_645_000),
        ],
        "rollout-open.jsonl": [
            _rollout_meta(rollout_d, "/fixture/workspace/codex-d", t + 25_200_000),
            _rollout_task("task_started", t + 25_205_000),
        ],
        # Forks are ignored entirely (§6.4): parses fine, carries
        # forked_from_id, never becomes a session.
        "rollout-forked.jsonl": [
            _rollout_meta(
                rollout_e,
                "/fixture/workspace/codex-c",
                t + 28_800_000,
                forked_from_id=rollout_c,
            ),
            _rollout_task("task_started", t + 28_805_000),
            _rollout_task("task_complete", t + 28_815_000),
        ],
        # Same native id + same workspace as thread A → skipped, `duplicates`.
        "rollout-duplicate.jsonl": [
            _rollout_meta(thread_a, "/fixture/workspace/codex-a", t + 32_400_000),
            _rollout_task("task_started", t + 32_405_000),
            _rollout_task("task_complete", t + 32_430_000),
        ],
        # Evidence fixtures (docs/SESSION-EVIDENCE.md): exec-claim carries a
        # 'tests passed' claim plus a pytest exec record exiting 0 → verified;
        # bare-claim carries the claim text alone → no-evidence.
        "rollout-exec-claim.jsonl": [
            _rollout_meta(rollout_f, "/fixture/workspace/codex-e", t + 36_000_000),
            _rollout_task("task_started", t + 36_005_000),
            _rollout_message(t + 36_010_000, "user",
                             "xyzzy run the test suite"),
            _rollout_exec(t + 36_020_000, "call-exec-1", ["pytest", "-q"]),
            _rollout_exec_output(t + 36_030_000, "call-exec-1",
                                 "xyzzy 5 passed in 0.42s", 0),
            _rollout_message(t + 36_040_000, "assistant",
                             "xyzzy evidence claim: all tests passed"),
            _rollout_task("task_complete", t + 36_045_000),
        ],
        "rollout-bare-claim.jsonl": [
            _rollout_meta(rollout_g, "/fixture/workspace/codex-f", t + 39_600_000),
            _rollout_task("task_started", t + 39_605_000),
            _rollout_message(t + 39_610_000, "user",
                             "xyzzy run the test suite"),
            _rollout_message(t + 39_620_000, "assistant",
                             "xyzzy bare claim: all tests passed"),
            _rollout_task("task_complete", t + 39_625_000),
        ],
    }
    for name, lines in files.items():
        _write_jsonl(root / "sessions" / name, lines)

    sessions += [
        {
            "key": "rollout-closed",
            "native_id": rollout_c,
            "workspace_seed": "/fixture/workspace/codex-c",
            "started_ms": t + 21_600_000,
            "last_activity_ms": t + 21_645_000,
            "closed_ms": t + 21_645_000,
            "event_count": 3,
            "source": "rollout",
        },
        {
            "key": "rollout-open",
            "native_id": rollout_d,
            "workspace_seed": "/fixture/workspace/codex-d",
            "started_ms": t + 25_200_000,
            "last_activity_ms": t + 25_205_000,
            "closed_ms": None,
            "event_count": 2,
            "source": "rollout",
        },
        {
            "key": "rollout-exec-claim",
            "native_id": rollout_f,
            "workspace_seed": "/fixture/workspace/codex-e",
            "started_ms": t + 36_000_000,
            "last_activity_ms": t + 36_045_000,
            "closed_ms": t + 36_045_000,
            "event_count": 7,
            "source": "rollout",
        },
        {
            "key": "rollout-bare-claim",
            "native_id": rollout_g,
            "workspace_seed": "/fixture/workspace/codex-f",
            "started_ms": t + 39_600_000,
            "last_activity_ms": t + 39_625_000,
            "closed_ms": t + 39_625_000,
            "event_count": 5,
            "source": "rollout",
        },
    ]
    return {
        "root": root,
        "state_db": state_db,
        "sessions": sessions,
        "ignored": [
            {"key": "rollout-forked", "reason": "forked_from_id"},
            {"key": "rollout-duplicate", "reason": "duplicates"},
        ],
    }


def create_vscode_chat_storage(root: str | Path, *, seed: int = DEFAULT_SEED) -> dict:
    """Create a synthetic VS Code chat store under ``root`` (config-dir shape).

    SESSION-SURFACES §6.5: ``<root>/Code/User/workspaceStorage/<wsDir>/
    chatSessions/`` holds ``snap-a.json`` (final snapshot) and, under a second
    workspace dir, ``log-b.jsonl`` (mutation log replayed in order — kinds 0–3
    plus one malformed tail line → ``truncated-tail``).
    ``globalStorage/emptyWindowChatSessions/global-c.json`` is a global
    session: ``workspace_hash`` null is a legitimate identity per spec, **not**
    ``unknown-workspace``. All sessions end with a completed last request
    (task-complete-style close, §5.1).

    The builder owns only the chat-session stores —
    ``workspaceStorage/*/chatSessions`` and
    ``globalStorage/{emptyWindow,transferred}ChatSessions``. Callers must
    pass a disposable fixture root, never a real config dir.
    """
    root = Path(root)
    # Surgical cleanup: delete only session-store dirs, never the Code/User
    # tree (settings, state.vscdb, other per-workspace state may live there).
    # A workspace dir is removed only when empty after chatSessions is gone.
    # No ignore_errors — failures must propagate loudly.
    storage = root / "Code" / "User" / "workspaceStorage"
    if storage.is_dir():
        for ws_dir in storage.iterdir():
            chat_sessions = ws_dir / "chatSessions"
            if chat_sessions.is_dir():
                shutil.rmtree(chat_sessions)
            if ws_dir.is_dir() and not any(ws_dir.iterdir()):
                ws_dir.rmdir()
    for name in ("emptyWindowChatSessions", "transferredChatSessions"):
        d = root / "Code" / "User" / "globalStorage" / name
        if d.is_dir():
            shutil.rmtree(d)
    t = _CORPUS_T0_MS
    variant = root / "Code" / "User"

    snap_id = _fake_uuid(seed, "vscode-snap-a")
    ws_a = _ws_dir_name(seed, "vscode-alpha")
    # snap-a doubles as an evidence fixture (docs/SESSION-EVIDENCE.md):
    # req-2's response carries a markdown part with a 'tests passed' claim
    # and a toolInvocation part whose terminal command ran pytest and
    # exited 0 → verified.
    snap_doc = {
        "version": 3,
        "sessionId": snap_id,
        "requesterUsername": "fixture-user",
        "responderUsername": "fixture-agent",
        "creationDate": t + 36_000_000,
        "lastMessageDate": t + 36_090_000,
        "requests": [
            {"requestId": "req-1", "timestamp": t + 36_010_000,
             "message": {"text": "xyzzy first question"},
             "responseTimestamp": t + 36_030_000},
            {"requestId": "req-2", "timestamp": t + 36_060_000,
             "message": {"text": "xyzzy run the tests please"},
             "response": [
                 {"kind": "markdownContent",
                  "content": {"value": "xyzzy evidence claim: all tests passed."}},
                 {"kind": "toolInvocation", "toolCallId": "tc-snap-1",
                  "toolId": "run_in_terminal",
                  "toolSpecificData": {"kind": "terminal",
                                       "commandLine": {"original": "pytest -q"}},
                  "isComplete": True,
                  "resultDetails": {"exitCode": 0,
                                    "output": "xyzzy 5 passed in 0.42s"}},
             ],
             "responseTimestamp": t + 36_090_000,
             "result": {"timings": {"totalElapsed": 8000}}},
        ],
    }
    snap_path = variant / "workspaceStorage" / ws_a / "chatSessions" / f"{snap_id}.json"
    snap_path.parent.mkdir(parents=True, exist_ok=True)
    snap_path.write_bytes((json.dumps(snap_doc, indent=2) + "\n").encode("utf-8"))

    log_id = _fake_uuid(seed, "vscode-log-b")
    ws_b = _ws_dir_name(seed, "vscode-beta")
    base = t + 39_600_000
    log_lines = [
        # kind 0: replace document
        json.dumps({"kind": 0, "k": [], "v": {
            "version": 3,
            "sessionId": log_id,
            "creationDate": base,
            "requests": [],
            "draftState": {"editing": True},
        }}),
        # kind 1: set at path
        json.dumps({"kind": 1, "k": ["requesterUsername"], "v": "fixture-user"}),
        # kind 2: append to array at path
        json.dumps({"kind": 2, "k": ["requests"], "v": {
            "requestId": "req-1", "timestamp": base + 10_000,
            "responseTimestamp": base + 25_000,
        }}),
        json.dumps({"kind": 2, "k": ["requests"], "v": {
            "requestId": "req-2", "timestamp": base + 40_000,
            "result": {"timings": {"totalElapsed": 12000}},
        }}),
        json.dumps({"kind": 1, "k": ["lastMessageDate"], "v": base + 52_000}),
        # kind 3: delete path
        json.dumps({"kind": 3, "k": ["draftState"]}),
        # partially written tail → `truncated-tail` (§6.5)
        '{"kind": 2, "k": ["requests"], "v": {"requestId": "req-3", "timestamp":',
    ]
    log_path = variant / "workspaceStorage" / ws_b / "chatSessions" / f"{log_id}.jsonl"
    _write_jsonl(log_path, log_lines, trailing_newline=False)

    global_id = _fake_uuid(seed, "vscode-global-c")
    gbase = t + 43_200_000
    global_doc = {
        "version": 3,
        "sessionId": global_id,
        "creationDate": gbase,
        "lastMessageDate": gbase + 15_000,
        "requests": [
            {"requestId": "req-1", "timestamp": gbase + 5_000,
             "responseTimestamp": gbase + 15_000},
        ],
    }
    global_path = (
        variant / "globalStorage" / "emptyWindowChatSessions" / f"{global_id}.json"
    )
    global_path.parent.mkdir(parents=True, exist_ok=True)
    global_path.write_bytes((json.dumps(global_doc, indent=2) + "\n").encode("utf-8"))

    return {
        "root": root,
        "sessions": [
            {
                "key": "snap-a",
                "native_id": snap_id,
                "workspace_seed": ws_a,
                "started_ms": t + 36_000_000,
                "last_activity_ms": t + 36_090_000,
                "closed_ms": t + 36_090_000,
                "event_count": 2,
                "file": snap_path,
            },
            {
                "key": "log-b",
                "native_id": log_id,
                "workspace_seed": ws_b,
                "started_ms": base,
                "last_activity_ms": base + 52_000,
                "closed_ms": base + 52_000,
                "event_count": 2,
                "file": log_path,
            },
            {
                "key": "global-c",
                "native_id": global_id,
                "workspace_seed": None,
                "started_ms": gbase,
                "last_activity_ms": gbase + 15_000,
                "closed_ms": gbase + 15_000,
                "event_count": 1,
                "file": global_path,
            },
        ],
    }

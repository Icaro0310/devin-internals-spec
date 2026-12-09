<div align="center">

<img src="assets/banner.svg" alt="devin-internals-spec" width="100%"/>

<a href="https://github.com/Icaro0310/devin-internals-spec/actions/workflows/tests.yml"><img src="https://github.com/Icaro0310/devin-internals-spec/actions/workflows/tests.yml/badge.svg" alt="tests"/></a>
<a href="https://pypi.org/project/devin-internals-spec/"><img src="https://img.shields.io/pypi/v/devin-internals-spec" alt="PyPI"/></a>
<a href="https://scorecard.dev/viewer/?uri=github.com/Icaro0310/devin-internals-spec"><img src="https://api.scorecard.dev/projects/github.com/Icaro0310/devin-internals-spec/badge" alt="OpenSSF Scorecard"/></a>
<a href="https://www.bestpractices.dev/projects/15341"><img src="https://www.bestpractices.dev/projects/15341/badge" alt="OpenSSF Best Practices"/></a>
<a href="https://deepwiki.com/Icaro0310/devin-internals-spec"><img src="https://deepwiki.com/badge.svg" alt="DeepWiki"/></a>


<a href="https://github.com/Icaro0310/devin-internals-spec/actions/workflows/ci.yml"><img src="https://github.com/Icaro0310/devin-internals-spec/actions/workflows/ci.yml/badge.svg" alt="ci"/></a>
<a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="License: MIT"/></a>
<a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.10%2B-blue" alt="Python 3.10+"/></a>
<a href="https://github.com/Icaro0310/devin-internals-spec"><img src="https://img.shields.io/github/stars/Icaro0310/devin-internals-spec" alt="GitHub stars"/></a>
<a href="https://github.com/Icaro0310/devin-internals-spec/commits/main"><img src="https://img.shields.io/github/last-commit/Icaro0310/devin-internals-spec" alt="Last commit"/></a>
<a href="https://github.com/Icaro0310/awesome-devin"><img src="https://img.shields.io/badge/part%20of-devin--*-ecosystem-7c3aed" alt="devin-* ecosystem"/></a>
<a href="https://github.com/Icaro0310/devin-internals-spec/issues"><img src="https://img.shields.io/badge/PRs-welcome-brightgreen" alt="PRs welcome"/></a>
</div>

<!-- DEVIN-ECO:BEGIN -->
> **Part of the [DEVIN ecosystem](https://github.com/Icaro0310/awesome-devin)**  
> Track: Understand · Nature: infrastructure  
> For: Developers, Maintainers  
> Interface: CLI / Python library  
> Path: Developers · step 3/4 — after `devin-skill-catalog`, before `devin-powerups`
<!-- DEVIN-ECO:END -->


# devin-internals-spec

**[Linux](README.linux.md)** · **[Personal Windows](README.windows.md)** · **[Corporate Windows](README.corporate-windows.md)**

Part of the [awesome-devin](https://github.com/Icaro0310/awesome-devin) ecosystem: the curated hub for the devin-* tools.

> **Unofficial community project.** Not affiliated with, endorsed by, or
> sponsored by Cognition AI. "Devin" is a trademark of Cognition AI.

**[Windows](README.windows.md)** · **[Linux](README.linux.md)** · English

A documented map of Devin's local session stores — the CLI `sessions.db`, the
Desktop GUI `acp-messages/*.db` and `state.vscdb` — plus a schema-version
detector and deterministic synthetic fixtures, so tooling fails loudly instead
of silently misreading your data.

## The problem

Everything Devin stores on your disk is kept in undocumented SQLite databases
whose schema **changes without notice**: `sessions.db` has already gone through
**21 verified migrations** (v1–v15 on 2026-05-06, v16 on 2026-07-05, v17 on
2026-09-14, v18–v20 on 2026-10-26, v21 on 2026-12-09 — live v21 store
field-inspected; docs/SCHEMA.md §4).
Any tool that reads these stores has to reverse-engineer the format — and when
Cognition ships the next migration, those tools break *silently*: wrong counts,
missed rows, or corrupted interpretation, with no error raised.

The Devin Desktop app is worse off than the CLI: its stores
(`acp-messages/*.db`, `state.vscdb`, session locks, the
`refinery_schema_history` migration ledger) are not documented anywhere.

## Prior art

Session-log tooling exists for other agent CLIs — e.g. **tokmesh** and
**UniSessions** document and parse Devin's CLI `sessions.db`. This project does
not reinvent that: it borrows the same idea (SQLite schema → typed parsing) and
extends it to what those tools don't cover — the Desktop GUI stores — and adds
the piece they lack: an explicit **schema-version gate** so a parser refuses to
run against a schema it has never seen.

## What makes it Devin-native

The differentiator, in one sentence: *it's the map of what Devin keeps on your
disk — and it warns you when that changes.*

1. **Side-by-side:** it covers `acp-messages/*.db`, `state.vscdb`
   (`windsurfSpace.*` keys) and `refinery_schema_history`, which no existing
   tool documents.
2. **No-Devin:** remove Devin and there is no store to document — the extra
   disappears entirely.
3. **Loud failure:** `detect_schema_version()` returns a version contract and
   raises on anything unknown, instead of guessing at bytes.

## Install

Python ≥ 3.10 required; install with `uv` (recommended) or `pipx`.

```bash
uv tool install devin-internals-spec
```

or with `pipx` (install it via `pip install --user pipx` or your package manager, then `pipx ensurepath`):

```bash
pipx install devin-internals-spec
```

For development:

```bash
pip install -e ".[dev]"
pytest
```

## Usage

```bash
devin-inspect schema   <sessions.db>      # schema-detection contract (JSON)
devin-inspect sessions <sessions.db>      # list sessions (id, title, cwd, …)
devin-inspect health   <devin-data-dir>   # locate + check all three stores
devin-inspect contract <devin-data-dir>   # unified drift check: schema +
                                          # acp meta + usage shape, one report
devin-inspect make-fixture <out>          # deterministic synthetic stores
                                          # for tests/demos (--kind, --seed,
                                          # --schema-version, --n-sessions)
```

`contract` is the single drift boundary for the whole catalog: it reports
`sessions.db` schema version, `acp-messages` meta `schema_version` (observed:
6; 1 on legacy DBs) and unexpected meta keys, and the verified usage shape
(no cost persisted — `num_tokens_preceding` only). On Linux it resolves the
split layout automatically (`~/.local/share/devin` data root +
`~/.config/Devin` GUI root). Exit code is non-zero on any drift.

`AcpMessagesStore.typed_meta()` decodes the `meta` table into a typed
view (`schema_version` normalized to int, `message_count`, `truncated`,
`title` from the `info` JSON blob) with `raw` as fallback.
`devin_internals.projects` gives the canonical project key/path used to
join sessions across tools, and `devin_internals.commits.commit_references()`
extracts git commit SHAs (40-hex + `/commit/<sha>` URLs, with repo context)
from `tool_call_state` payloads — short SHAs are ignored on purpose
(precision over recall for graph joins).

Every subcommand is read-only and accepts `--json`. The Python library is the
supported interface — the CLI is a thin wrapper:

```python
import os
import sys
from pathlib import Path
from devin_internals import detect_schema_version
from devin_internals.parsers import SessionsStore

if os.name == "nt":
    root = Path(os.environ["APPDATA"]) / "devin"
elif sys.platform == "darwin":
    root = Path.home() / "Library" / "Application Support" / "devin"
else:
    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    root = data_home / "devin"
sessions_db = root / "cli" / "sessions.db"

detect_schema_version(sessions_db)
# {"schema_version": 20, "known": True, "min_supported": 15, ...}

with SessionsStore(sessions_db) as store:
    store.sessions()  # typed dataclasses
```

## Canonical store locations (`paths` + `identity`)

`devin_internals.paths` is the **canonical convention** for where Devin keeps
its on-disk state — the reference the ecosystem's vendored `paths.py` copies
(11+ packages) converge on (decision D-2026-10-08):

| platform | data root | UI config root |
|----------|-----------|----------------|
| Linux    | `$XDG_DATA_HOME/devin` → `~/.local/share/devin` | `$XDG_CONFIG_HOME/Devin` → `~/.config/Devin` |
| Windows  | `%APPDATA%\devin` | `%APPDATA%\Devin` |
| macOS    | `~/Library/Application Support/devin` | `~/Library/Application Support/Devin` |

`resolve()` returns a frozen `DevinPaths` with every store a consumer needs:
`sessions_db`, `session_locks_dir` and `credentials_toml` under the data root;
`acp_messages_dir` and `state_vscdb` under the config root's `User/` tree; and
`ecosystem_dir` — `<config>/.devin-ecosystem/` — anchoring ecosystem
bookkeeping (`machine-id`, `devin-profile.json`, `hooks.json`,
`scheduled.json`, `plans.jsonl`, `metrics/`). `DEVIN_DATA_DIR` /
`DEVIN_CONFIG_DIR` override the roots; candidate-order helpers cover files
that may live under data *or* config roots — including the legacy
lowercase `$XDG_CONFIG_HOME/devin` CLI root on Linux — and a unified
`User/`-under-data layout is detected per store. The ecosystem anchor is
resolved separately from UI-store probing (`ecosystem_anchor_dir`), so a
`User/` tree appearing later can never move an existing identity.
`environ`/`platform` are injectable for tests. Per-OS path details live
in the platform guides: [Linux](README.linux.md),
[Windows](README.windows.md), [Corporate
Windows](README.corporate-windows.md).

`devin_internals.identity` resolves the shared machine identity the same way
every devin-* tool does: `machine_id()` returns `DEVIN_MACHINE_ID` or a random
16-hex id published once at `<ecosystem>/machine-id` (mode `0600`, atomic
link-claim — on filesystems with hard-link support the file never exists
empty or partially written; concurrent losers adopt the winner, never
regenerated); `profile()`
resolves `DEVIN_ECOSYSTEM_PROFILE`, then `devin-profile.json` (canonical
ecosystem location first, then the legacy config-root copies, lowercase
sibling included), failing closed
to `"corporate"` whenever a resolved value is invalid.

```python
from devin_internals.paths import resolve
from devin_internals.identity import provenance

paths = resolve()          # frozen DevinPaths for this machine —
                           # the one API that picks platform conventions;
                           # pass environ=/platform= to resolve for another
paths.sessions_db          # <data>/cli/sessions.db
paths.ecosystem_dir        # <config>/.devin-ecosystem

provenance()               # {"machine_id": ..., "profile": "corporate"|"personal"}
```

## Incremental cursors (`devin_internals.cursor`)

`Cursor` is the shared incremental-watermark helper — one JSON object
per cursor at `<dir>/<name>-state.json`, for learning extract, sweeps,
digests and any "resume where I stopped" mechanism (spec:
`devin-powerups/docs/incrementality.md`).

- The anchor dir defaults to `<cwd>/.devin` and is overridable per
  cursor via the `DEVIN_CURSOR_DIR` env or an explicit `dir=` argument.
- `commit()` is the only write: atomic (tmp + `os.replace`), called
  *after* the work so a crash re-scans instead of skipping, and it
  merges with whatever is on disk so two cursors sharing a name do not
  erase each other's keys.
- Missing or corrupt state reads as empty (fail-open); non-finite
  values (`NaN`, `inf`) are rejected at commit time.

```python
from devin_internals import cursor

c = cursor.Cursor("learning-extract")
last = c.get("last_ts", 0)
# ...process everything newer than last...
c.set("last_ts", newest_ts)
c.commit()
```

## Heartbeat ledger (`devin_internals.heartbeat`)

Shared "am I alive" ledger: any tool, cron job or daemon appends one
JSONL beat (`ts`, `tool` sanitized to `[a-z0-9-]{1,64}`, `event`
success/failure, `detail`) to `DEVIN_HEARTBEAT_FILE` →
`$XDG_STATE_HOME/devin/heartbeats.jsonl`, and silence sensors such as
`ecosystem_sync --freshness` fold it into per-tool
`last_success_at`/`last_failure_at` to detect dead-but-alive components.
Emit is fail-open — a broken ledger never breaks the tool it observes —
and readers skip malformed lines.

```bash
python3 heartbeat.py emit <tool> [--fail] [--detail txt]   # exit 0 always
python3 heartbeat.py run  <tool> -- <cmd> [args...]        # exit = cmd rc
python3 heartbeat.py probe <tool> -- <cmd> [args...]       # daemon health checks
```

`hb run`/`hb probe` wrap a command without a shell, beat success iff
`rc == 0`, and pass the command's rc through — instrument crontabs, not
tool internals. `heartbeat.js` (shipped beside the module) is the
zero-dep node >=18 ESM mirror writing the same line contract. Both files
are single-file and vendored verbatim by other repos — they never import
from `devin_internals`. Spec: [docs/HEARTBEAT.md](docs/HEARTBEAT.md).

## Packaged synthetic corpora (`devin_internals.corpus_access`)

The session-corpus, install-states, schema-versions and message-schemas
fixtures ship inside the wheel — downstream repos consume them by
contract instead of vendoring copies.

```python
from devin_internals.corpus_access import corpus_root, materialize_corpus

corpus_root()                              # packaged Traversable root
materialize_corpus(tmp_path, "session-corpus")   # real files for tests
materialize_corpus(tmp_path, "install-states")
```

`materialize_corpus(dest, name)` copies the packaged tree into `dest`
(zip-import safe) and refuses a non-empty destination; unknown or
path-shaped names are rejected. The committed `fixtures/` trees remain
the source of truth — a drift-guard test keeps the packaged copy
byte-identical. The generator modules (`python -m
devin_internals.session_corpus` / `install_states`) can also rebuild
both corpora from scratch; `pip install "devin-internals-spec[corpus]"`
is the marker extra documenting the contract.

`message-schemas` is data rather than generated: versioned GUI/ACP
message-payload *shape* fixtures (docs/SCHEMA.md §2 — one fixture per
`messages.kind` × `meta.schema_version`, shape only, never contents),
consumed by `devin_internals.message_schemas`:

```bash
python -m devin_internals.message_schemas verify ~/.config/Devin/User/acp-messages
```

## Works with Devin alone (Devin-only mode)

The spec is documentation plus a small local validation library: it reads
Devin's stores to report the schema version and gates tools when the version
is newer than what is known — it stops loudly instead of misparsing. Purely
local; nothing external is needed.

## Platform support

Pure stdlib Python — identical behavior on Windows, Linux and macOS. CI runs
the suite on `windows-latest` + `ubuntu-latest`. Parsers and CLI
subcommands take the target file or directory as an explicit argument;
only `devin_internals.paths`/`identity` resolve platform conventions,
and both accept injectable `environ`/`platform` plus the
`DEVIN_DATA_DIR`/`DEVIN_CONFIG_DIR` overrides.


### `vscdb-scan` — shape-only audit (IS-1)

`devin-internals vscdb-scan <state.vscdb>` audits the GUI key/value store
and reports, per key: name, value *shape* (json-object/array/string/…),
length, top-level JSON keys and risk flags (`sensitive-key-name`,
`looks-like-jwt`, `large-blob`). **Values are never printed** — flags are
heuristic and recall-biased; a real audit confirmed `state.vscdb` can
hold auth tokens and PII. `--fail-on-flags` exits 1 for CI.

## Limitations

- **Private, volatile internals.** These stores are implementation details of
  Devin; the schema can change in any release. Only what is marked "verified"
  in `docs/SPEC.md` should be relied on.
- **Field-verified against schema v21** (the newest inspected layout — a live
  v21 store was field-inspected on 2026-12-09; migrations 18–21 are all
  additive, docs/SCHEMA.md §4). The
  detector *refuses* versions it doesn't know — that's a feature, but it means
  new Devin releases will break detection until the spec is updated.
- **Read-only.** This project never writes to Devin's databases.
- **Not a session exporter.** It documents and guards the format; it does not
  dump your conversations (that is `devin-history`'s job).
- Fixtures contain **synthetic data only** — no real session content is ever
  copied, by design.

## Development

```bash
pip install -e ".[dev]"
pytest
```

Ground rules in [CONTRIBUTING.md](CONTRIBUTING.md): fixtures before parsers,
small commits, a shared README and Windows/Linux platform guides.

## When to use this

- You are building a tool that reads Devin's local stores and need the documented schema, not reverse-engineering.
- You want a schema-version gate: `detect_schema_version()` refuses loudly on unknown versions instead of misparsing.
- You need deterministic synthetic fixtures to test parsers — no real session data required.
- You need typed, read-only access to `sessions.db` via `SessionsStore` in Python.

## When NOT to use this

- You want to export or dump sessions — this documents and guards the format; `devin-history` does the exporting.
- Your Devin release ships a schema newer than v18 — the detector refuses by design until the spec catches up.
- You need writes — every parser and subcommand is strictly read-only.

## FAQ

**What data does Devin store locally, and where?** Per this spec: a versioned `sessions.db` under `cli/` (sessions, tool-call state, transcripts), one `acp-messages/*.db` per GUI session, a `state.vscdb` KV store with `windsurfSpace.*` keys, `credentials.toml`, and a `refinery_schema_history` migration ledger. The verified details live in `docs/SPEC.md`; per-store version drift is tracked in `docs/SCHEMA-VERSIONS.md`, config/bookkeeping file formats in `docs/CONFIG-FILES.md`, `credentials.toml` specifically in `docs/CREDENTIALS-TOML.md`, and the consolidated store × tool read/write coverage matrix in `docs/STORE-MATRIX.md`.

**What happens when Devin ships a new schema version?** Tools using this library fail loudly, not silently. `detect_schema_version()` returns a contract (`known`, `min_supported`) and raises on versions it does not recognize — field-verified against schema v17, with v18 registered as observed-drift, at time of writing.

**How is this different from other sessions.db parsers?** It also documents the Desktop GUI stores (`acp-messages/*.db`, `state.vscdb`, session locks, the migration ledger) that other tools don't cover, and adds the explicit schema-version gate. The library is the supported interface; `devin-inspect` is a thin CLI wrapper.

## License

MIT — see [LICENSE](LICENSE).


---

If this saved you debugging time, a ⭐ on the repo helps others find it.

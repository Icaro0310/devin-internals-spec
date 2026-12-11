# SCHEMA-VERSIONS.md — store schema drift matrix across Devin releases

The contract boundary is the moat: every store below is undocumented upstream
and its schema **changes without notice**. This ledger tracks, per store, the
version marker, the latest version we have verified field-by-field, and the
release it first landed in — so a new Devin build that bumps a schema is
visible here (and to `detect_schema_version()`) instead of silently
corrupting reads.

Marks: **(verified)** = inspected live, field-level, on the date in the
evidence column · **(gated)** = no version marker exists, the parser gates on
table shape · **(unverified)** = observed, not yet inspected.

## 1. `cli/sessions.db` — `refinery_schema_history` ledger

The schema version is `MAX(version)` in `refinery_schema_history`.
`PRAGMA user_version` is **0** and is *not* the schema version.
`app_state.schema_compat_version` exists but was observed as `"0"` on a live
v17 install (2026-10-22, Linux) — it does **not** reliably mirror
`MAX(version)`; the ledger is the marker of record.

Supported range: `MIN_SUPPORTED_SCHEMA..LATEST_KNOWN_SCHEMA` = **15..21**
(`src/devin_internals/schema.py`). Anything outside `1..21` raises
`UnknownSchemaVersionError`; 1..14 open but report `supported: false`.
Known/supported ≠ verified: the detector reports `verified: true` only at
`VERIFIED_SCHEMA` = **21**, the newest field-inspected layout (v18 was first
registered as observed drift from the devin-dream D06 canary fixture below,
and field-inspected later with v20).

| version | first landed | contents (high level) | evidence |
|---|---|---|---|
| v1–v15 | 2026-05-06 | base schema through `add_hidden_column`-era migrations; field list not published (ledger rows are treated as row content) | release dates recorded in `docs/SPEC.md`; v15 supported, never field-verified |
| v16 | 2026-07-05 | `sessions.metadata` (session JSON metadata column) | inferred from v16→v17 delta; **unverified** at field level |
| v17 | 2026-09-14 | `subagent_heads` table + `prompt_history` indexes; full field-by-field spec in `docs/SCHEMA.md` | **(verified)** 2026-09-29 Windows, re-verified live 2026-10-22 Linux (17 ledger rows) |
| v18 | drift fixture | ledger row `18` observed in the devin-dream D06 *schema-drift canary* `sessions.db`; inner layout not field-inspected | **(observed drift, unverified)** — `fixtures/schema-versions/sessions-v18.db` vendored byte-verbatim from devin-assure's golden corpus, sha256-pinned in `manifest.json`; `LATEST_KNOWN_SCHEMA` accepts it; the v18 delta was field-inspected later with the live v20 store |
| v19–v20 | 2026-10-26 (ledger of a live store) | `message_search` FTS5 (19), `live_row_times` (20) | **(verified)** live v20 store field-inspected 2026-10-26 (`docs/SCHEMA.md` §4) |
| v21 | not known (`applied_on` 2026-11-26 on the one inspected install) | `session_window_tools` table (migration `window_tools`) | **(verified)** live v21 store (observed with Devin CLI 3000.17.16, Linux) field-inspected 2026-12-11 — only the new table; every other table's DDL matches the v20 fixture |

### Ledger-semantics caveats (verified live, 2026-10-22)

- `applied_on` records when **this install** applied the migration — a fresh
  install replays all 17 migrations in one batch (all rows share the install
  timestamp), so `applied_on` is an *install* timestamp, not a *release*
  timestamp. Release dates in the table above come from repo history, not
  from the ledger.
- The migration `name` column exists but row contents are not published
  (see `docs/SCHEMA.md` §4) — the version *numbers* and count are the
  contract surface.

## 2. `User/acp-messages/<session-uuid>.db` — table-shape gate; `meta.schema_version` marks payload shape

| store | marker | latest known | evidence |
|---|---|---|---|
| `acp-messages/*.db` | table shape (`meta` + `messages` present) gates the store itself; `meta.schema_version` (TEXT `'1'`/`'6'`) versions the `messages.payload` *shapes* — not a migration ledger | payload shapes versioned per `schema_version` in `fixtures/message-schemas/` (`docs/SCHEMA.md` §2) | **(gated, verified)** table shape 2026-09-29 across 2 DBs; **payload-shape census** 2026-10-27 across 36 DBs (2 v1, 34 v6) |

`meta.schema_version` is **not** a `refinery_schema_history`-style ledger
and says nothing about the table DDL — it selects which
`fixtures/message-schemas/<kind>.schema-v<N>.json` fixture set a payload
is verified against. `KNOWN_ACP_SCHEMA_VERSIONS = {1, 6}` in
`parsers/acp_messages.py` is the accepted set; a new value or a
`messages.kind`/field outside the fixtures fails loudly in
`devin_internals.message_schemas.verify_db` — the intended drift signal.
If Cognition adds a version key or a third table, the shape gate fails
loudly the next time a DB is opened, same posture.

## 3. `User/globalStorage/state.vscdb` — `PRAGMA user_version`

| store | marker | latest known | evidence |
|---|---|---|---|
| `state.vscdb` | `PRAGMA user_version` | **1** | **(verified)** 2026-10-22 Linux; single `ItemTable`, `windsurfSpace.*` keys |

No migration ledger; `ItemTable` shape is the gate. Key names are row content
and are not enumerated in the spec.

## 4. Drift protocol — what to do when a version moves

1. `detect_schema_version()` raises `UnknownSchemaVersionError` on the new
   version — that failure **is** the signal; do not silence it.
2. Inspect the new DDL (`sqlite_master` + `PRAGMA table_info`), diff against
   `docs/SCHEMA.md`, and mark each changed field with its version tag.
   This verification may complete after step 3 — canary registration does
   not wait for it; only `VERIFIED_SCHEMA` does.
3. Bump `LATEST_KNOWN_SCHEMA` in `src/devin_internals/schema.py` and add a
   `schema_version=N` fixture row in `fixtures.py`, regenerating corpus
   fixtures that stamp a version — this is *canary registration* (see
   below); it records the observation, it does not claim field
   verification.
4. Record the new row in the §1 matrix with its release date and evidence.
5. CHANGELOG entry; the version bump and the doc update land in the same PR.
6. **Downstream consumers.** A `LATEST_KNOWN_SCHEMA` bump or any
   `fixtures.py` change stales committed artifacts generated by the spec
   in *other* repos — no installed-version drift warns about it (the
   consumer's venv can sit exactly on pin while its committed artifact
   is stale). Consumers are declared in PAS `fleet.spec_consumers` and
   measured daily by `drift_spec.py` (check `spec/consumer_check`);
   forgetting this step surfaces as a violation within 24h — as it did
   for the evals corpus on the 0.3.4 bump, caught only downstream.
   Current consumers: `devin-assure` `packages/evals` golden corpus —
   `cd packages/evals && python tools/regen-corpus.py`, then commit +
   PR.

`LATEST_KNOWN_SCHEMA` and `VERIFIED_SCHEMA` split the ledger's two
meanings: `LATEST_KNOWN_SCHEMA` is the newest version **observed** in the
wild; `VERIFIED_SCHEMA` is the newest version **verified field-by-field**
(step 2). Canary registration — recording an observed-but-unverified
version into `LATEST_KNOWN_SCHEMA` — is a documented step of this
protocol, not an exception carved out of it. A gap such as
`LATEST_KNOWN_SCHEMA=18` with `VERIFIED_SCHEMA=17` therefore means the
canary is registered and the v18 field diff is still pending;
`VERIFIED_SCHEMA` bumps only when step 2 completes.

## 5. Known gaps (explicit)

- **v1–v15 field deltas**: the ledger rows were never read for content; the
  v16 row above is inferred from the v16→v17 diff, not verified. Fill in when
  old-DB evidence is available — same documented gap as `docs/SCHEMA.md` §4.
- **Release ↔ version mapping**: release dates (2026-05-06, 2026-07-05,
  2026-09-14) are the dates each schema was first observed on a real install,
  not vendor version numbers — Devin does not publish a CLI changelog with
  schema annotations.
- **Desktop-only surfaces** (`session_locks/`, `skill_events_spool.lock`,
  `sessions.db-wal`/`shm` siblings, `heartbeat/`): observed on disk, carry no
  version marker, not yet spec'd.

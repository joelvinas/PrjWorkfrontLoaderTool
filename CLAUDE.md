# CLAUDE.md: standing rules for this repo (PrjWorkfrontLoaderTool)

Read this file, then `BUILD_ORDER.md`, then the design documents. Where a request conflicts with a rule below, say so and ask before proceeding.

## What this is

A local, standard-library-only Python web app (`server.py`, plain HTML/CSS/JS, SQLite) that loads CSV or JSON data (including nested Airtable JSON) into Adobe Workfront Core as PRGM, PROJ, OPTASK and TASK objects through the Workfront API (v21.0, a setting). It attaches one or more custom forms (one PRIMARY, ordered) and fills custom fields from a user-managed field-to-field mapping. It runs only on `127.0.0.1`, with HTML pages served by `server.py`. It is a separate, standalone tool: no shared database, no shared imports with the migrator tool.

## The design documents (read before building anything)

The design lives in the claude.ai Project "WFLoaderTool" and is mirrored in this repo under `docs/`:

1. `docs/generic-loader-spec-addendum.md` (**wins over the other two wherever they differ**)
2. `docs/generic-loader-spec.md` (page-by-page behavior, data model, API notes)
3. `docs/generic-loader-architecture.md` (staging, crosswalk, upload, purge, run behavior, privacy rule)

If the documents disagree with each other or with a real API response, stop and tell the owner; do not pick silently. The API notes in the spec list what to verify in the dev workspace; verify them and report, do not assume.

## Reference code: the migrator tool

The migrator repo sits in the **same parent folder** as this one. The owner calls it `PrjMigratorTool`; it has also been named `PrjDataMigratorTool`. Look for whichever exists and tell the owner if neither is found. **Copy patterns, not imports.** Two modules are copied in as files:
- the **CSV converter** (the migrator's CSV normalizer);
- the **formula translator**: `calclex.py`, `calcparse.py`, `calcxlate.py` (Airtable formula to Workfront expression, with its fixed function table).

Also mirror the migrator's `server.py` structure, `api_call` logging and throttle/retry, `common.js` helpers, `start.bat`, `sql/apply_migrations.py` and `test/run_regression.py` conventions.

## Layout

Every Python module lives in `src/` (run with `python src/server.py`). Pages live in `web/pages/*.html`, `web/js/*.js`, `web/css/style.css`; URLs stay flat and `STATIC` in `server.py` maps them. At the project root: `config.json` (gitignored), `db/` (gitignored), `data_input/` (gitignored), `manifest/` (gitignored, holds `manifest.json` from the Airtable schema import; folder name to confirm), `exports/` (gitignored), `sql/`, `docs/`, `test/`. No loose `.py`, `.html`, `.js` or `.css` files in the root. Scratch files go in `tmp/` (gitignored) and are deleted when done. Never leave `*.db` files in the root.

## Standing rules

- **Standard library only.** No new dependencies, no build step. Playwright is allowed in the optional browser tests only. A test checks the imports of every module.
- **100% deterministic.** Same input, same output. No LLM, model call, fuzzy matching, similarity scoring or randomness at runtime. Sort anything iterated into output. Never read the machine's locale, clock or time zone inside a conversion (defaults: UTC, 1900 date system).
- **Values are never altered unless a named rule or a stored user mapping says so, and never discarded.** Anything a rule cannot handle is a reported problem, never a corrected, blanked or skipped value.
- **Record values never go into SQLite, logs, reports or the browser**, with one approved exception: the stored option mappings (`option_value_map`), call-outs only. Staged rows live only in a TEMP table (memory by default) and are dropped when the check or run ends. Field and table metadata and aggregate counts are fine.
- **Secrets.** The Workfront API key and the Airtable token live in `config.json` only. They never appear in the database, logs, error messages or any browser response. `config.json` and database files are never committed.
- **Schema changes are additive and approved first.** Never rename or drop a table or column. Flag any schema change, explain it, and wait for approval. Provide the DDL in the style of `sql/DatabaseSchemaLibrary.sql` plus a numbered, repeatable `sql/migration_NNN_*.sql`. The DDL embedded in `server.py` must equal `sql/DatabaseSchemaLibrary.sql` (a test checks it).
- **The tool never deletes in Workfront.** The API client has no delete method. Purge is database-only and sends no request at all. The tool never calls the unassign actions, never creates a parameter, never edits a custom form, a field, a field's calculation or a field's options.
- **Airtable is read for schema only.** One read-only Metadata API call from the `/source` import button. Never fetch records.
- **Human decisions are recorded, never automatic.** The tool proposes only by fixed, explainable rules and shows which rule fired. A person approves.
- **Every Workfront and Airtable call** goes through `api_call` and is logged to `api_call_log` without keys and without record values.
- **Public repository.** No secrets and no real client data anywhere: not in code, tests, fixtures, comments, docs or commit messages. Test data is fabricated.
- **`/load`, the push, the crosswalk pages and purge are built** (owner, unattended build run). They are exercised against the mock Workfront server only; a push to any host other than this machine is refused until `workfront.allow_push` is set to true in `config.json`. Real-instance verification comes later.

## Writing conventions

- Say **allowlist** and **blocklist**, never whitelist or blacklist.
- Custom field names are stored and shown with their `DE:` prefix; mappings are keyed on the parameter ID, never the name.
- Long grids sit in a scrolling window (`class="tablewin"`, sticky headings) that stays keyboard-focusable, as in the migrator.
- Apply buttons, not live saves, on the mapping and option pages; leaving with unapplied changes asks first.
- Plain-language messages. Match the style of nearby code; keep rules as small, separate, testable functions or data.

## Testing

- `python test/run_regression.py` runs every suite in a throwaway copy of the project, with a **mock Workfront server** and a **mock Airtable metadata server** (`test/mock_workfront.py`, `test/mock_airtable.py`). Nothing in the real project folder, `config.json` or databases is touched. All suites must pass before a change is called done.
- New behavior gets tests with fabricated data. Every converter and every page rule in the spec gets a test: option rule order (0 to 6), boolean pairs, date formats, required-field handling, form conflicts by parameter ID, field classes, formula outcomes 1 to 4, unsupported-field listing, mapping and option-mapping upload and overwrite, SHA-256 change detection.
- Report real failures plainly. Never describe a failing or skipped check as passing.

## Commits

Commit at the end of each stage, one logical change per commit, on a feature branch (never on `main`). One distinct branch per feature, each cut from the previous feature branch. Push each branch as soon as its tests pass (`git push -u origin <branch>`), then merge it with a normal merge into the branch `integration` (created from `main` at the first merge) and push `integration`. Never commit on, merge into or push to `main`. Never force-push, rewrite published history, delete a remote branch, or open or merge a pull request. Stage files by name (never `git add -A`); never commit `config.json`, `*.db`, `data_input/`, `manifest/`, `exports/`, `tmp/` or `out/`. Run the regression suite first; do not commit a red tree. Message: imperative subject of 72 characters or fewer, a body saying what and why (including anything provisional or deliberately left out), then the attribution line the session provides.

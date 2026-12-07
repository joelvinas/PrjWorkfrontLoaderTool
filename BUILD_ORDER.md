# BUILD_ORDER.md: how to build PrjWorkfrontLoaderTool

Build in this order. Each stage ends with passing tests and one commit. Stop at the marked points and wait for the owner. The design is in `docs/` (addendum first, then spec, then architecture). Rules are in `CLAUDE.md`.

## Stage 0: scaffold
- Repo files: `.gitignore` (`config.json`, `db/`, `data_input/`, `manifest/`, `exports/`, `tmp/`, `out/`, `*.db`), `config.example.json` (Workfront host, API version default `v21.0`, API key placeholder; Airtable token and base ID placeholders), `start.bat`, `README.md`.
- `src/server.py`: local server on 127.0.0.1, static page map, `api_call` with throttle, retry and the `api_call_log`, DDL embedded, database created on first start in `db/loader.db`. `sql/DatabaseSchemaLibrary.sql`, `sql/apply_migrations.py`, and the test that the two DDLs match.
- Setup page: shows config status (never the keys), creates or connects a database, clears the reference-data cache.
- Test harness: `test/run_regression.py`, `test/mock_workfront.py`, `test/mock_airtable.py`, and the standard-library-imports test.

## Stage 1: reference data
- `/portfolio` (refresh, stored list, last-refresh date).
- `/custom-forms`: CTGY and the `categoryParameters` collection (CTGYPA), with `customExpression` named explicitly in the GET; fields stored with parameter ID, `DE:` name, label, dataType, displayType, required, expression; refresh as a diff by ID; conflict check by parameter ID; once-a-day automatic refresh rule.
- Reference-data cache tables and the date shown beside each control.

## Stage 2: `/source`
- File chooser over `data_input/` with Rescan and path entry; SHA-256 fingerprint and change detection.
- Schema routes: inferred from the data, uploaded schema file, Airtable schema file or paste, and the **Import schema from Airtable** button (one read-only Metadata API call using `config.json`; saves `manifest/manifest.json`; no record data).
- Fixed type table and field classes (value, calculated, not supported); lookup, rollup and link details and formulas stored exactly as the schema gives them.
- The staging reader: CSV (copied converter) and JSON, nested values kept verbatim, into the TEMP table with four columns (`table_id`, `record_id`, `field_id`, `field_value`). Memory by default, warning near the generous row limit.

## Stage 3: `/definition`
- Object type, name, forms with PRIMARY and sequence, conflict panel, call-plan preview (nothing sent), parent setup (fixed value or relationship file, checked but not yet used), bypass-required setting.

## Stage 4: `/field-mapping`
- The grid (name first with `DE:` prefix, label beside), type-ahead, one target per source, Discard, Apply, Suggest mapping (fixed rules), derived CONCAT fields, the Not-supported section with what each lookup or rollup references, download and overwrite upload with preview and undo, the optional source-key field as the first option.

## Stage 5: `/calculated-fields`
- Copy in the migrator's formula translator. Four outcomes, stored-as-value statement, Abandon or Recreate intent, CSV and self-contained HTML report, plus the unsupported-fields CSV list.

## Stage 6: `/options-mapping`
- Stored option mappings (`option_value_map`, the one approved exception), the option rule order, Case-sensitive checkbox, flagged removal with confirmation, download and upload of call-outs only, empty upload purges after confirmation.

## Stage 7: `/field-validation`
- Converters (multi-select, single select, boolean pairs, number, boolean, date with ISO output, text), required-field rules (native must be provided, custom form fields bypassed), counts and percentages against the overall total, statuses, report download, stale-result rules.

**STOP after Stage 7.** Report to the owner: what was built, test results, and the dev-workspace verification list from the spec's API notes (CTGYPA properties, POPT request, `assignCategories` for OPTASK, value formats, date fractional digits, calculation syntax, Airtable type names and nested layout, required-bypass per object type). Wait for approval before Stage 8.

## Stage 8: the push (only after owner approval)
- `/load`: staged runs (1, next 10, all), row by row, green, amber and red rows, stop-policy checkbox plus the systemic-error stop, the full ordered `assignCategories` list, `DE:` value writes.
- `/crosswalk`, Upload and Purge (two gates), always-skip rule for rows already in the crosswalk, parent resolution from a fixed value or the five-column relationship file with its preflight checks, the reconciliation list (ID, name, entry or last update date), and deliverables packaging.
- Dev workspace only until the owner says otherwise.

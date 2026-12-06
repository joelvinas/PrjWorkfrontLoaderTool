# Generic Workfront Loader: spec addendum (2026-12-05, from Joel's voice session)

This addendum **overrides** `generic-loader-spec.md` wherever they differ. Fold it into the main spec at the next full rewrite. `generic-loader-architecture.md` was updated to match on 2026-12-05.

## 1. Airtable schema import comes back (reverses "file and paste only, no token")
- `/source` gets back an **Import schema from Airtable** button, next to the file and paste options (which stay as fallbacks).
- The Airtable **token and base ID live in `config.json`** (gitignored; `config.example.json` carries empty placeholders). The token never goes into the database, logs, errors or browser responses.
- One read-only call (Airtable Metadata API, tables of the base). The response is:
  1. saved to disk as **`manifest.json`** in a **gitignored folder next to `data_input/`** (confirmed by Joel), with its SHA-256 fingerprint, so the user always has the original schema on disk;
  2. loaded into the database (`source_fields` and related metadata) exactly as the file or paste route does, with the same field classes, formulas and lookup details.
- The schema is per base; the tool works one table at a time (the user picks the table).
- This is the only network call to Airtable. **No record data is fetched**; data still comes from the file on disk.
- Supersedes every "no direct fetch / no Airtable token" statement in the main spec and the architecture doc.

## 2. Calculated fields and lookups: report shape (confirmed)
- Calculated fields: per field, **name and ID, the Airtable calculation as the schema gives it, and the recommended Workfront calculation when one can be derived** (restating kept). Outcomes unchanged.
- Calculated field that uses another calculated field: just documented as "not all fields mapped". No link between a decision and a Workfront field. "Recreate in Workfront" is recorded intent only, never verified.
- Lookups and rollups: name and ID, and what the schema says they reference (table and field). **No recommendation column.** Not stated in the schema means "not mappable". Not loaded.
- Plain CSV/JSON: the user marks the field class by hand in the schema editor (assumption confirmed); a calculated field with no pasted formula reports "No calculation is provided in the schema". Airtable schemas need no hand-marking.
- **Known-conversions table: seeded from the migrator tool.** The migrator repo (`PrjDataMigratorTool`) already has a deterministic Airtable-to-Workfront formula translator: `src/calclex.py`, `src/calcparse.py` and `src/calcxlate.py` (standard library only, tree-based, same input gives same output). Its table is copied in as a module like the CSV converter (copy, not import):
  - **Translated:** `IF`, `SUM`, `AND`, `OR`, `TODAY`, `LEN`, `ROUND`, `UPPER`; `CONCATENATE` and `&` to `CONCAT`; `&&` and `||` to `AND` and `OR`; `+ - * /`, `=`, `!=`, `<>`, `<`, `>`, `<=`, `>=`; `X = BLANK()` to `ISBLANK(X)`; `BLANK()` as a value to `""`; `DATETIME_DIFF` in days to `DATEDIFF` (dates swapped); `WORKDAY_DIFF` with two dates to `WEEKDAYDIFF`.
  - **References** are written `{DE:<name>}`.
  - **Blocked with a reason, never guessed:** `DATETIME_FORMAT`, `WEEKNUM`, any other `DATETIME_DIFF` unit, any function not in the table.
  - **Provisional:** the migrator marks every Workfront function name and the `DE:` reference form as unverified until tested in a sandbox. The loader inherits that status; Claude Code confirms in dev.
  - **Not extended for now (Joel):** the table stays as the migrator has it. It is not extended with client formulas at this time.

## 3. Push step design (`/load`, placeholder replaced)
- **Staged push after validation.** Run the first record, then the next 10, then all (or any chosen count). Each run only takes records **not yet in the crosswalk**, so nothing is ever uploaded twice (test 1, then 10, and a third decision with 11 already loaded).
- **Row by row.** On a positive API response (object ID returned), the crosswalk stores: source table ID, source record ID, Workfront object type, Workfront object ID. Row status **green**.
- **Partial: amber.** Object created but one or more fields failed. The object is in the crosswalk, the failed fields are flagged for the user.
- **Failed: red.** No response, no ID, or a failed create: treated as **not added**.
- **Stop policy (user checkbox, set before or at run time):** stop on any failed record, stop on any failed field, or stop on any failure. Regardless of the setting, **stop immediately on a systemic error** (Workfront not responding, throttling, repeated timeouts), since the rest of the stream would fail too. Suggested default: stop on any failed record (not yet confirmed).
- **Crosswalk rows are always skipped.** No update mode, no automatic retry of a row that is in the crosswalk, even an amber one. The only way back in is the user saying the object is gone (purge of that row, or the relationship/crosswalk upload). Then the next run treats it as new.
- **Purge confirmation:** the existing two gates (confirmation popup and typed number) stay. No third gate for large purges (confirmed by Joel).
- **Reconciliation after a lost response.** A row with no response is retryable, but it may have been created. The tool can list the objects in Workfront (for programs, all programs by portfolio) with **object ID, name, and entry date (or last update date when the object has no entry date)**, and cross-check against the crosswalk. Anything unmatched is either entered by hand or a duplicate from a lost response. The tool lists them for review and never deletes.
- **Optional source key field.** The source key (the primary key of the record) is offered as the **first option in the mapping grid**, loadable into a custom field. It is never required and is not an Airtable column.
- **Source key storage:** the crosswalk stores the Airtable record ID as is. The hash option stays off by default for now (Airtable record IDs are opaque identifiers).
- **Staging memory:** the default limit is generous (a few million staged rows; Joel's largest source is about 10,000 records). The tool warns before reaching it and explains that going past means file-backed staging, which briefly puts values on disk. It stays in memory unless the user chooses otherwise.

## 4. Parent setup per definition (programs, projects, tasks)
- Order: PRGM, then PROJ, then OPTASK and TASK. One definition per object type, run in sequence. The tool supports both "all programs first" and "one program with its children" through the crosswalk.
- **Parent choice per definition:** (a) **fixed value**: every record in the filter gets the same parent (for example all programs get one portfolio ID, no mapping file); or (b) **mapping file**.
- **Mapping (relationship) file**, built by hand, never derived from the data, matched on the **primary key**, never a name. Columns: `child_table_id, child_record_id, parent_table_id, parent_record_id, parent_object_type` (PORT, PRGM, PROJ, TASK). **The fifth column, `parent_object_type`, is kept (confirmed by Joel)** so the tool can validate the parent type up front. The tool provides a **downloadable template** (`parent_mapping_template.csv`) and accepts upload.
- **Checks before loading:** every child and parent key exists in the source, every parent is in the crosswalk (or in the same run), and the parent type is valid for the child (PROJ under PRGM or PORT; OPTASK and TASK under PROJ; TASK also under TASK). A child pointing at a missing parent is reported, never guessed.
- **Single-table case** (programs and projects in one Airtable table): a filter on a field and value selects each object type; the mapping file's child and parent table IDs may be the same.
- Drop-down methodology, not a page per object type: the definition's object type and parent type drive it.

## 5. Still open
Nothing is open from the voice sessions except the default of the stop-policy checkbox (suggested: stop on any failed record) and the architecture-doc items it lists (batch API limits, JSON round-trip of definitions, verify-on-upload default, purging `loaded` rows).

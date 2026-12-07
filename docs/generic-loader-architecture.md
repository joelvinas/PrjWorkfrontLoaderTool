# Generic Workfront Loader: parent-child load architecture

2026-12-05 (revised again after Joel's voice session: **one unpivoted four-column staging shape for every source**; Airtable schema fetch back (schema only, no record data); **staged push (1, then 10, then all) with green, amber and red rows**; crosswalk rows are **always skipped** on a rerun, with no update mode; **reconciliation list** after a lost response; **optional source-key field**; parent set as a **fixed value or a hand-built five-column relationship file**; purge keeps two gates; generous staging limit with a warning). Earlier revisions: temp-table staging; persistent crosswalk with its own page; upload for manually entered relationships; purge as a second, separately gated, database-only process; the tool never deletes in Workfront; reference-data cache; approved exception for stored option mappings; mapping page built from the schema, not staged rows. Companion to `generic-loader-spec.md` and `generic-loader-spec-addendum.md`. API specifics are left to Claude Code to verify in dev. This document supersedes the spec's earlier open question about record values and its "source-key to Workfront-ID table". Where this document and the spec differ on the mapping pages or on the staging shape, the spec wins; where either differs from the addendum, the addendum wins.

## Problem
Load all PRGM first, then PROJ children that must point at their program's Workfront ID, which exists only after the program is created. The same holds for OPTASK and TASK under their project.

## Three kinds of storage
- **Row values: temporary.** Staged in a SQLite TEMP table, destroyed at the end of the run or check.
- **Relationships: persistent.** The **crosswalk** (below) is kept in the main database and is a first-class part of the product, with its own page.
- **Reference data and user decisions: persistent.** A cache of Workfront names and options (below) and, as one approved exception, the user's stored option mappings (see "Privacy rule kept").

## Hard rule: the tool never deletes anything in Workfront
No DELETE call is sent to Workfront by any part of this tool: not by Purge, not by a rerun, not by a "rollback". The API client has no delete method, so this is enforced in code and not left to the pages being careful. Cleaning up objects the tool created is done in Workfront, using a crosswalk download (filtered by run) as the list of IDs.

## Reference-data cache (names stored to keep the tool fast)
The tool stores the Workfront names it needs for its drop-downs and checks in the main database, so each page loads from disk and the Workfront API is called only when the user asks, or when something needed is missing:
- **What is cached:** portfolios (ID and name) for the Parent Portfolio type-ahead, and other objects offered in drop-downs (programs, projects and similar parents); custom forms (CategoryID, name, object code) and their fields (parameter ID, label, name with its `DE:` prefix, dataType, displayType, required flag, calculation); native field metadata; and each select field's options (POPT: option ID and name).
- **Why:** this prevents excessive data pulls from the system and keeps type-ahead lists, conflict checks and validation fast and responsive, since a user can type, filter and change selections without waiting on a request each time. It also keeps the load on Workfront low and repeatable.
- **How it stays honest:** every cached set has a **date of the last refresh**, shown beside the control that uses it, with a **Refresh** button (on `/portfolio`, `/custom-forms`, `/options-mapping` and `/field-validation`). Stale data is never hidden. Items that are missing are pulled on demand (read-only), once. A refresh replaces the cache and shows what changed, matched by ID, so a rename is a rename and not a new object. Automatic re-checks of forms refresh at most once per day; the user's own Refresh always runs.
- **What it is not:** row values from the source. The cache holds Workfront configuration names and IDs only, in the gitignored database. Cleared deliberately from the Setup page.

## Sources and staging (ingest, process, destroy)
- **Source adapters:** CSV and JSON files (CSV normalized by the copied CSV converter; JSON read as it is, nested or flat) and, possibly, Workfront Planning (records read through the Planning API). Not decided yet which is the real source for later phases, so the loader sees only one shape: the staging table. Each adapter's job is to fill it.
- **Schema is a separate input.** Besides the data, the tool needs the source schema (fields, types, formulas, lookup details). It comes from the schema loader on `/source`: an inferred schema, an uploaded schema file, an Airtable schema file or paste, or the **Airtable import button**, which makes **one read-only Metadata API call** using the token and base ID in `config.json`, saves the response as `manifest.json` in a gitignored folder next to `data_input/`, and loads it into the database. **That call fetches schema only, never records**; data still comes from a file on the user's disk. The token never reaches the database, logs, errors or browser.
- **Staging in a SQLite TEMP table, always the same four columns (unpivoted):** `table_id`, `record_id`, `field_id` (the `source_uid`), `field_value`. One row per field value of a record, for CSV, JSON and Planning alike. For Airtable the three IDs are the Airtable table, record and field IDs; for plain files the tool uses fixed stand-ins (file or table name, row position or key column, column name). **A nested value is stored verbatim as the text of the whole JSON value**, never flattened or reshaped; converters parse it when they need its parts. Records are pivoted back in memory by field ID when a whole record is needed (CONCAT, the push). The table is a TEMP table in the connection's private temp database, invisible to other connections, and disappears when the connection closes. Row values never land in the main database file.
- **Lifecycle:** ingest into the temp table, filter and map from it, push to Workfront, then drop it explicitly (`DROP TABLE`) and close the connection. A run owns one connection for its whole life; do not share that connection across threads.
- **Which pages read the staging table:** `/options-mapping`, `/field-validation` and the push read staged rows (ingest first, then check). **The field-mapping page does not:** it is built from the stored source schema, so the mapping stays responsive and needs no data. Sample rows shown in the browser are values: show a few, never log them.
- **Disk exposure and size:** the default is `PRAGMA temp_store = MEMORY`, which keeps staged values off disk. The staging limit is **generous (a few million staged rows; Joel's largest source is about 10,000 records)**. The tool counts rows as it reads, **warns before reaching the limit**, and explains that going past it means switching to file-backed staging, which briefly puts values on disk. It stays in memory unless the user chooses otherwise.
- **Planning as source:** the adapter reads a record type's records page by page into the staging table. Planning's record ID is a natural source key; its reference fields give the parent key for children.
- **Crash or close mid-run:** the staged rows are gone, by design. Resume works because the crosswalk is persistent: re-ingest the same source, and records already in the crosswalk are skipped. A file source must still exist; Planning is re-read.

## The crosswalk (persistent)

One row per source record per Workfront object it produced or was linked to:

`crosswalk(crosswalk_id, source_table, source_key, obj_code, obj_id, status, origin, environment, definition_id, run_id, created_at, updated_at, error_text)`

- **Source side:** `source_table` is the source table ID (for Airtable the table ID; for plain files the file or table label chosen on the definition; for Planning, the record type) and `source_key` is the key within it: **for Airtable, the record ID, stored as is** (Airtable record IDs are opaque identifiers).
- **Workfront side:** `obj_code` (PRGM, PROJ, OPTASK, TASK) and `obj_id` (the Workfront ID).
- **Origin:** `loaded` (written by a run) or `manual` (entered by a person and uploaded). A manual row is a relationship the user is asserting: "this source record already is that Workfront object."
- **Unique on** (`environment`, `source_table`, `source_key`, `obj_code`). One source row may produce more than one object (a program and a project), each its own crosswalk row. Definitions and runs are attributes, not part of the key, so a later load can resolve parents created by an earlier one, and the crosswalk outlives any single definition.
- **Status:** created (green), partial (amber: the object exists but one or more fields failed; the failed fields are flagged), failed (red: not added; not stored as a created object), pending (in flight), blocked (parent missing). Manual rows are stored as `created` with origin `manual`. A red row has **no crosswalk entry as an object**; it is treated as not added.
- **No row values.** Keys are identifiers. A setting can store a hash of the key instead of the key; **it is off by default** (Airtable record IDs are not sensitive), and the definition screen says so when a key is.
- **Rows are never retried or updated by a run.** A source record that has a crosswalk row, loaded or manual, **green or amber, is always skipped**. There is no update mode and no automatic retry. The only way to load it again is for the user to state the object is gone: purge that crosswalk row, or upload a corrected crosswalk file. The next run then treats the record as new.

### Crosswalk page (`/crosswalk`)
- Browse and search: filter by `source_table`, `obj_code`, status, origin, run, environment, and text in `source_key` or `obj_id`.
- Lookup both ways: enter a source key to see the Workfront objects, or a Workfront ID to see the source record.
- Per-run and per-definition summaries (counts by status), with links to the API call log for failures. Amber rows list the failed fields.
- Row actions, each behind a confirmation: mark blocked. (Database changes only.)
- Read-only by default; editing is a setting. Upload and Purge are their own processes and do not need editing turned on.
- Buttons: **Download**, **Download template**, **Upload** (insert), **Purge** (delete from the database). Two separate processes, deliberately not combined.

## Process 1: Upload (INSERT INTO)

**Purpose:** let a user add to the database relationships that were entered manually, typically records that already exist in Workfront (made by hand or by an earlier process) so a load can find them as parents or skip them rather than duplicating them.

**Download template**
- A CSV with the headers and one or two clearly marked example rows (ignored on upload if left in), plus a short instruction line.
- Required columns: `source_table`, `source_key`, `obj_code`, `obj_id`. Optional: `status` (default `created`), `environment` (default: the current host), `note`.
- `source_table` can be picked from the labels the tool already knows (shown in the instructions), or a new one typed in.

**Download current data (to revise)**
- CSV (UTF-8, optional BOM for Excel) or JSON; respects the current filters or takes the whole table.
- Same columns as the template plus `crosswalk_id`, `origin`, `definition_id`, `run_id`, `updated_at`.
- Numeric-looking keys are quoted; the page warns that re-saving in Excel can drop leading zeros, and the upload validator flags a key whose shape changed.

**Upload (never applies on first contact)**
1. **Mode:** default **Add new only** (rows whose natural key already exists are reported, not changed). Optional **Add and update** (matched rows are changed in the tool's database; this is the user's way to say an object is gone or has a new ID). Upload never deletes anything.
2. **Validate** the whole file; nothing is written yet. Check: required columns, allowed `obj_code` and `status`, `obj_id` shape for the object type, duplicate natural keys inside the file, empty keys, and that `environment` matches the current host (a dev file is refused against production unless overridden).
3. **Match** on `crosswalk_id` when present, otherwise on the natural key.
4. **Preview a diff:** new rows, changed rows (before and after), already present (skipped), and rejected rows with reasons. Counts at the top.
5. **Verify against Workfront (recommended, read-only GET calls):** for every new or changed `obj_id`, confirm it exists and is the stated `obj_code`; show failures and let the user drop those rows. Because these rows are entered by hand, typos in IDs are the main risk, and a wrong ID would later send a child to the wrong parent. Checkbox in dev, on by default for production.
6. **Conflicts:** a row also present with origin `loaded` is never silently overwritten; it is listed for a decision. A row whose `updated_at` is older than the database copy is skipped by default (setting: overwrite).
7. **Apply** in one transaction after an explicit confirm. New rows get origin `manual`. Editable on existing rows: `obj_id`, `status`, `source_key`, `source_table`; locked: `crosswalk_id`, `environment`, timestamps. Changing `obj_id` only changes the tool's record; it does not touch Workfront.
8. **Audit and undo:** every upload writes a `crosswalk_changes` record (file name, time, counts, per-row before and after of the key and ID columns only) and snapshots affected rows first, so the last import can be undone from the page.
9. **Reject report:** a downloadable CSV of the rejected rows with reasons, to fix and re-upload.

**How loads treat existing rows:** a source record with a crosswalk row (loaded or manual) is **not created again and not updated**; it is skipped. A child whose parent is a manual row resolves to its `obj_id` like any other.

## Process 2: Purge (DELETE FROM, database only)

The mirror of upload: **the same essential file** (same columns and the same template), but each matching row is deleted from the crosswalk table instead of inserted. It is a separate page and button (`/crosswalk/purge`), not a mode of Upload, so a delete can never be triggered by uploading to the wrong place. **Purge is how the user tells the tool that an object was deleted in Workfront**, so that the record is treated as new on the next run.

**Database-only, no API at all.** Purge sends **no request to Workfront**: no DELETE, no GET, nothing. It is a local SQL `DELETE FROM crosswalk` and nothing else. The purge code path does not load the token or create an API client, so it also works offline and on a machine with no credentials. Nothing in Workfront changes, ever. After a purge the next load treats those source records as new and would create them again; the dialogs say so.

**File**
- Same template as Upload. Required: `source_table`, `source_key`, `obj_code`. `obj_id` is optional but, if present, must match the stored value; a mismatch is reported and the row is skipped (a safety check that the file means what its author thinks; compared locally against the stored value, not looked up in Workfront). `environment` defaults to the current host and must match.
- A downloaded crosswalk file works as a purge file directly: download, delete the rows you want to keep, upload to Purge. (Or select by filter or run on `/crosswalk` and send the selection to Purge; it then follows the same two gates.)

**Flow (nothing is deleted until the second gate is passed)**
1. **Choose the file and options.** Option "include loaded rows" is off by default, so only origin `manual` rows are eligible.
2. **Dry run, no writes.** The tool matches every file row against the local crosswalk and shows a result table: will purge (N), not found, skipped for `obj_id` mismatch, skipped as `loaded` (when not included), rejected for validation. A downloadable report lists each row and its outcome.
3. **Popup 1: confirm the action.** A modal dialog (in the page, not a browser alert): "You are about to purge crosswalk rows using file X on host H. This removes records from the tool's database only; nothing in Workfront is changed. Continue?" Buttons: **Continue** and **Cancel**.
4. **Popup 2: second, gated confirmation with the exact number.** "**N** records will be purged (X manual, Y loaded) from <source_table list>, on <host>. M rows in the file will not be touched." The Purge button stays disabled until the user types the number N into a box. Buttons: **Purge N records** and **Cancel, keep everything**. This is the opt-out: Cancel on either popup, Escape, or closing the dialog all end the process with nothing deleted, and the page says "Nothing was changed."
5. **Re-check at the moment of delete.** Inside the transaction the tool recounts the matching rows. If the count is not N (the data changed while the dialog was open), it aborts, deletes nothing, and returns to popup 2 with the new number.
6. **Delete in one transaction**, after first copying the affected rows to a `crosswalk_purged` snapshot table (key and ID columns, run, time, file name). Either all N rows go or none.
7. **Result and undo.** A result message with the count actually deleted and a link to the audit record. **Undo last purge** restores from the snapshot; snapshots are kept until cleared deliberately (a setting, not automatic).

**Extra guards**
- **Two gates only (confirmed by Joel):** the confirmation popup and the typed number. There is no third gate for large purges.
- Production: popup 2 also shows the host in a visible warning style, and the second confirmation is required even for N = 1.
- A purged row that is the parent of other crosswalk rows warns in the dry run how many children point at it (the children keep their stored IDs, but a rerun could no longer re-resolve them).
- The purge process never runs from a scheduled or unattended job.

**Field mappings in a load definition (the mapping grid):** the grid keeps its own **Remove mapping** per row and **Clear all mappings** (each with a confirmation), since those are definition settings, not crosswalk rows. A destination that disappears after Refresh is flagged first, then removable. The Discard box is distinct: it keeps the row but skips ingestion.

**Same pattern for the rest of the configuration (assumed; confirm):** load definitions, filters and field mappings export and import as JSON, so a setup built in dev can be moved to another environment or reviewed in version control. Environment-specific IDs (CategoryIDs, portfolio IDs) are flagged on import and re-resolved against the target after a Refresh.

**Option mappings (stored source values, see "Privacy rule kept"):** they have their own download and upload on `/options-mapping`, and their own confirmed removal. An empty upload there purges the listing for the definition, in the tool's database only, with a confirmation showing the count. They are not part of the crosswalk and are never touched by Crosswalk Upload or Purge.

## Design: ordered load plan and parent setup

**Load plan.** An ordered list of load definitions, one per object type: PRGM, then PROJ, then OPTASK and TASK. Both patterns are supported through the crosswalk: all programs first and then all their projects, or one program followed immediately by its children. Valid parents: a PROJ sits under a PRGM or portfolio; an OPTASK or TASK sits under a PROJ; a TASK may also sit under another TASK.

**Source key.** Each definition names a key column (unique in the source). For Airtable it is the **record ID**, which is always present and unique; the user works with the primary key, never a name. If none is given for a plain file, the tool generates one: row ordinal plus a hash of the file, which is stable only for the same file; the UI says so. With Planning as the source, use the Planning record ID.

**Parent: fixed value or mapping file, chosen per definition.**
- **Fixed value:** every record in the definition's filter gets the same parent (for example, all programs get one portfolio ID). No file is needed.
- **Mapping (relationship) file:** each record has its own parent. The file is **built by hand and is never derived from or trusted against the data**, and it matches on the **primary key**, never a name. Columns: `child_table_id, child_record_id, parent_table_id, parent_record_id, parent_object_type` (PORT, PRGM, PROJ or TASK). A downloadable template (`parent_mapping_template.csv`) is provided. It works for two tables (projects table to programs table) and for one table holding both (the child and parent table IDs are then the same, and a filter on a field and value selects each object type).
- **Checks before loading, no API calls:** every child and parent key exists in the source, every parent is in the crosswalk (or in the same run), and the parent type is valid for the child. A child pointing at a missing parent is reported, never guessed.
- **Child resolution at run time:** the child's parent key is looked up in the crosswalk (`source_table`, `source_key`, `obj_code` of the parent, status created or partial) and the resulting `obj_id` is sent as the parent (`programID` or the object's parent field). The mapping grid gets a special right-hand entry, "Parent (resolved from key)".

**Optional source-key field.** The source key is offered as the **first option in the mapping grid**, loadable into a custom field in Workfront. It is not an Airtable column and is never required.

## Run behavior: the staged push
1. **Preflight, no API calls:** key column unique and non-empty in the staging table; every child parent key exists in the parent data or already in the crosswalk; relationship-file checks above; report orphans and duplicates before anything is created. If parent and child come from separate sources, both are staged in the same connection for the run.
2. **Staged runs after validation.** The user runs **one record** first, checks it in Workfront, then **the next 10**, checks again, then **the next 10 or all** (any chosen count is allowed). Each run takes only records **not yet in the crosswalk**, so nothing is ever created twice: at the third decision, the 11 earlier records are already in the set and are not uploaded again.
3. **Row by row.** For each record the tool creates the object, and on a positive response (an object ID comes back) writes the crosswalk row (source table ID, source record ID, object type, object ID) immediately. Commit per row so a crash loses at most the call in flight.
4. **Row status:** **green** (created, no API error), **amber** (the object was created but one or more fields failed: it is in the crosswalk and the failed fields are flagged for the user), **red** (no response, no ID, or a failed create: treated as not added).
5. **Stop policy.** A checkbox set before or during the run chooses whether the run stops on **any failed record**, **any failed field**, or **any failure**. Independently of that setting, the run **stops immediately on a systemic error** (Workfront not responding, throttling, repeated timeouts), since the rest of the stream would fail too. Default for the checkbox: stop on any failed record (suggested; to confirm).
6. **A complete failure is retryable.** A red row (no response, no ID) can be tried again on a later run, because it has no crosswalk entry. An amber row is not retried: it stays amber until the user fixes the field in Workfront or purges its crosswalk row.
7. **Child whose parent failed or is missing:** status blocked, never created. Blocked rows clear on a later run once the parent exists.
8. **Scale:** run PRGM in chunks (page size setting), throttled with retry and backoff as in the migrator's runner. Check whether the API's batch call is worth using for creates (Claude Code to verify the limits); otherwise sequential with a small worker count.
9. **Cleanup of created objects is not done by this tool.** To undo a run in Workfront, download the crosswalk filtered to that run (it lists every `obj_code` and `obj_id` the run created) and delete those objects in Workfront yourself, children before parents. Then use Purge to drop the matching crosswalk rows so a rerun creates them fresh.
10. **End of run:** drop the staging table and close the connection on success, failure and cancel (try/finally).

## Crash safety and reconciliation (the duplicate risk)
A create that succeeded but whose response was lost leaves a row with no `obj_id`. The rule is simple: **a positive response is stored in the crosswalk; a null or failed response is treated as not added.** Because the object may exist anyway, the tool offers a **reconciliation list**:
- It reads the objects of that type from Workfront (read-only; for programs, all programs by portfolio) and cross-checks them against the crosswalk.
- Each listed object carries its **object ID, its name and its entry date** (or its **last update date** when the object type has no entry date), so a stray created during the load window is easily told from one entered by hand earlier.
- Anything in Workfront that the crosswalk does not know is **either entered by hand or a duplicate from a lost response**. The tool lists these for the user to review. It never deletes, and it does not guess which source record a stray came from, unless the optional source-key field was loaded into a custom field, in which case that value gives an automatic match.

## Privacy rule kept
Row values exist only in the staging temp table (memory by default) and in the requests sent to Workfront. They are never written to the main database or to logs. The crosswalk, `crosswalk_changes`, `crosswalk_purged`, downloads, reject and purge reports, the reconciliation list and `api_call_log` hold source keys, Workfront IDs, names of Workfront objects, dates, status and errors only; error text must be scrubbed of values. The Airtable token lives only in `config.json`.

**One approved exception: stored option mappings.** The user's choice of destination option for a source value that the tool cannot resolve on its own is stored in the main database (`option_value_map`), and that record necessarily contains the source value.
- **Why the value has to be stored.** A select value arriving from a source (a CSV cell, a JSON string, a Planning field) is text, such as `Crimson` or `N/A`. It does **not always carry the Workfront option's uid** (and often cannot, since the source knows nothing about Workfront's option IDs). The only way to apply a decision the user made earlier, on every later run, is to remember what the source said (the value) next to the option they chose (the option ID). Without the stored value the tool could not recognize the value again, so the decision would be lost and the user would be asked again every run, and a deterministic, repeatable load would not be possible.
- **Scope kept narrow.** Only values the fixed rules cannot resolve (no match, ambiguous, or a case difference when a field is case-sensitive) are stored, and only for select fields. Values that resolve automatically are never stored, and nothing is stored that means "empty" or "ignore". A field with 150 options and 2 questionable values has 2 stored rows.
- **Nothing is kept that is not in use.** Rows that stop being used (value gone from the file, now resolves automatically, option removed in Workfront, field discarded or re-targeted, a displayType shift away from a select, definition deleted) are flagged and removed only after the user confirms. An empty upload purges the listing, also after a confirmation.
- **Containment.** The rows live only in the gitignored database. They are never written to logs, the API call log, error text, reject or purge reports, or the git repo. The option-mapping download is the user's own export and goes to the gitignored export folder.
- **Not an exception to anything else.** Source rows, converted values and validation results stay out of the database. The cache of Workfront names above is configuration, not source data.

## Open
- Batch API usage and limits (Claude Code to verify).
- Default of the stop-policy checkbox (suggested: stop on any failed record).
- Do definitions and mappings also round-trip as JSON (assumed yes)?
- Verify-against-Workfront on upload: default on for production only (assumed)?
- Purge: may `loaded` rows be purged at all (assumed yes behind a checkbox, default off)?
- Cache: how long before a cached list is treated as stale for a warning (assumed: shown by date only, with a refresh button; the spec's once-a-day rule applies to automatic form re-checks).

Settled in the 2026-12-05 voice session and no longer open: first real source (a file, with Airtable schema import; Planning stays a possible later adapter); update-on-rerun (never: skip always); hash of the key (off by default); staging size (generous limit, warn); purge extra gate (none); where the key-to-field recovery value is stored (an optional custom field, the source key is the first mapping option).

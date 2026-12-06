# Status after the unattended build

Every stage in `BUILD_ORDER.md` is built, including Stage 8. **Nothing has been run against a real Workfront or Airtable host.** All pushing, reading and reconciling was done against the mock servers in `test/`. Open decisions and unverified assumptions are numbered in `QUESTIONS.md`.

## Start it

**Demo (start here).** Run `start-demo.bat`, or `python src/server.py --demo`, and open http://127.0.0.1:8780. It starts the mock Workfront and mock Airtable servers with fabricated data in `tmp/demo`. The steps are printed in the console and saved in `tmp/demo/DEMO_WALKTHROUGH.txt`; the custom form IDs to paste are also under "Demo help" at the top of every page. Each start is a fresh demo.

**Your own setup.** Copy `config.example.json` to `config.json`, fill it in, then run `start.bat` or `python src/server.py` and open http://127.0.0.1:8770. A push to any host other than this machine is refused until `workfront.allow_push` is `true`. Please read questions 1 to 4 before setting it.

While checking that the real site starts, I ran it once in the project folder, which created an empty `db/loader.db` and `data_input/README.txt` (both gitignored).

## What works, per page

| Page | What works |
|---|---|
| Setup | Configuration facts (never the key or token), connect or create the database, staging setting, clear the reference-data cache. |
| Portfolios | Refresh portfolios, programs, projects and a project's tasks; changes since the last refresh. |
| Source | Choose a CSV or JSON file (flat or nested Airtable), infer a schema, read a schema file or an Airtable metadata response, import the schema with one read-only call, edit types and classes, detect a changed file by SHA-256. |
| Custom forms | Add and refresh forms, view fields, conflicts by parameter ID, at most one automatic refresh a day. |
| Definition | Object type, source, key column, filters, ordered forms with one primary, fixed parent or relationship file, call plan preview. |
| Field mapping | Grid, two fixed suggestion rules, CONCAT derived fields, not-supported list with download, mapping download, upload and undo, Apply with confirmation of removals. |
| Calculated fields | Outcomes 1 to 4, decisions, CSV and HTML report. |
| Option values | Unresolved values once each, mappings, case-sensitive setting, flagged rows, download and upload, empty upload purges after a confirmation. |
| Validation | Every converter, date format confirmation, field statuses, acknowledgement, staleness, report. |
| Load | Preflight with no call; preview; the next 1, 10, any number or all; stop settings; cancel; green, amber, red and blocked rows; parents from a fixed value or the relationship file, including tasks under tasks; deliverables zip. |
| Crosswalk | Filter and search, summaries, mark blocked (editing setting), download CSV or JSON, template, upload with preview, optional read-only check against Workfront, apply, undo, rejected-rows report. |
| Purge | Database only: dry run, report, two gates ending in the typed number, recount, snapshot, undo, clear snapshots. |
| Reconciliation | Objects in Workfront against the crosswalk, with ID, name and date; strays matched only by a loaded source key; download, and an upload file for matched strays. |
| API call log | Every call, without keys or values. |

## Incomplete or not built

- Definitions and filters do not export or import as JSON (question 33). Field mappings, option mappings and the crosswalk do.
- The stop settings are chosen before a run; they cannot be changed while it runs.
- Records are loaded one at a time. The Workfront batch call was not evaluated.
- No Planning source adapter, and no "Test" step that reads values back after a push (both described as later work).
- Purge finds a purged row's children only through relationship files and fixed parents (question 5).
- Real-instance verification of every item in questions 6 to 17.

## Test results

Last full run, `python test/run_regression.py` on this machine (Python 3.14.7, Playwright installed): **674 checks passed, 0 failed, in 17 suites.**

| Suite | Passed | Suite | Passed |
|---|---|---|---|
| airtable | 12 | options | 44 |
| calcfields | 31 | parents | 16 |
| crosswalk | 51 | push | 39 |
| definition | 35 | reconcile | 14 |
| deliverables | 6 | reference | 34 |
| demo | 6 | scaffold | 73 |
| fieldmap | 51 | source | 54 |
| imports_ddl | 99 | validation | 49 |
| walkthrough (browser) | 60 | | |

Without Playwright the browser suite reports SKIP. The real site and the demo were also started from the project folder and every page and its script requested over HTTP, with no error.

## Branches

All are pushed. Each is cut from the one above it and was merged into `integration` with a normal merge; there were no merge conflicts. `main` was not touched and no pull request was opened. The counts are the suite totals at each branch's tip: for 00 to 07 re-run at the end of the build, for the rest from the run before the push. All passed.

| Branch | Adds | Checks passed |
|---|---|---|
| feature/00-scaffold | Layout, server, database, API client, Setup and call log | 62 |
| feature/01-reference-data | Portfolios, parent lists, custom forms, conflicts | 108 |
| feature/02-source-and-staging | Data files, schema, four-column staging | 178 |
| feature/02b-airtable-import | The Airtable schema import button | 193 |
| feature/03-definition | Load definitions, relationship file template | 236 |
| feature/04-field-mapping | Field mapping page | 294 |
| feature/05-calculated-fields | Calculated fields and report | 335 |
| feature/05b-unsupported-list | Not-supported fields download | 338 |
| feature/06-options-mapping | Converters and option values | 392 |
| feature/07-field-validation | Validation page | 447 |
| feature/08a-push-and-crosswalk | Staged push and crosswalk page | 496 |
| feature/08b-crosswalk-upload-purge | Crosswalk upload, download, purge | 556 |
| feature/08c-relationship-file | Parents from the relationship file | 575 |
| feature/08d-reconciliation | Reconciliation list | 595 |
| feature/08e-deliverables | Deliverables zip | 604 |
| feature/09-demo-mode | Demo mode | 613 |
| feature/09b-browser-walkthrough | Browser walkthrough and the fixes it showed | 674 |
| feature/10-status | This file and `QUESTIONS.md` | 674 |

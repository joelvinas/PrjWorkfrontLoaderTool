# Questions for the owner

Answer one at a time, by number. Each says what was chosen so the tool could be built, and where it lives.

## Approval and safety

1. **The database schema was written without your approval.** There was no schema yet and you were away. Options: approve it; ask for changes before real use. Chosen: built as in `sql/DatabaseSchemaLibrary.sql` (also embedded in `src/server.py`); no change was made to it after the first stage, so there is no migration file yet.
2. **When may the tool push to a real host?** Chosen: refused for any host other than this machine until `workfront.allow_push` is `true` in `config.json` (`core.push_allowed`). Production also asks you to type the host name. Keep both?
3. **Error text of a failed write.** Workfront's message can repeat a submitted value. Options: store it; store only the HTTP status and error class. Chosen: the second (`src/apiclient.py`). Do you want the full text shown on screen only?
4. **Retrying a create.** Chosen: a POST is retried only on 429 and 503, never after a lost or unreadable answer; the row is red and you are sent to the reconciliation list. 401, 403, 429, 502, 503, 504, no answer or an unreadable success stop a run (`src/apiclient.py`, `src/push.py`).
5. **The crosswalk has no parent column**, so the purge dry run finds children through the definitions' relationship files and fixed parents (`purge.links`, `purge.children_of`). Options: keep; add a parent column (a schema change). Chosen: keep.

## Provisional: verify in a dev workspace

Each is implemented as an assumption and answered only by the mock (`test/mock_workfront.py`).

6. **Authentication** by an `apiKey` header, base path `/attask/api/v21.0` (`src/apiclient.py`).
7. **Reply shapes** of CTGY with categoryParameters, of parameter options (an option is sent by its name: the label, else the value), and of object metadata (`src/workfront.py`, `src/refdata.py`).
8. **Native fields and maximum lengths** per object type come from metadata, with a built-in fallback list (`refdata.BUILTIN_NATIVE`).
9. **Create, update and search forms**, including the search filters `portfolioID`, `programID`, `projectID` used by lists and reconciliation (`src/workfront.py`, `src/reconcile.py`).
10. **Parent fields**: `portfolioID`, `programID`, `projectID`, and `parentID` plus the parent task's `projectID` for a sub-task (`push.PARENT_FIELDS`, `parents.with_project`). Does setting `programID` on a project also need its `portfolioID`?
11. **assignCategories** for each object type, OPTASK included, as a PUT with the full ordered list (`workfront.assign_categories`).
12. **Writing values after the forms are attached** works, with `DE:` names (`push.finish_object`).
13. **Value formats**: booleans as JSON true/false, multi-select as a list, dates as ISO 8601 UTC text and the number of fraction digits kept (`src/converters.py`).
14. **Required custom fields can be left empty through the API** for every object type (the bypass).
15. **Calculation syntax** and the Workfront function names in the formula translator (`src/calcxlate.py`).
16. **Entry date and last update date** are available on every listed object type (`reconcile.when_of`).
17. **Airtable**: type names, the metadata layout and the nested data layouts read; the saved manifest folder name `manifest/` (`src/airtablemeta.py`, `src/datafiles.py`, `src/schema.py`).

## Gaps in what was given

18. `parent_mapping_template.csv` was not in the repository. Chosen: the template is generated from the addendum's five columns (`src/relationship.py`).
19. The migrator has no module called "CSV normalizer". Chosen: its `extractcsv.py` was copied as the CSV converter, and the loader reads the layout it writes (`src/extractcsv.py`, `src/datafiles.py`). Is that the module you meant?
20. `planning.yaml` and `workfront_planning_v2-simplified.yaml` are in the root. They were left untracked and unused. What are they for?

## Where the documents were silent or differed

21. **Example values and previews on screen.** `CLAUDE.md` says record values never reach the browser; the spec asks for examples and previews. Chosen: shown on screen only, never stored or logged (validation, derived preview, load preview).
22. **Values and keys in the validation report.** The spec lists the record's key per problem; `CLAUDE.md` says no values in reports. Chosen: keys always, values only when you tick "include values" (`src/validation.py`).
23. **"Parent (resolved from key)" mapping entry.** The addendum's relationship file supersedes it; it was not built.
24. **Parents**: required for PRGM, OPTASK and TASK, optional for PROJ. In a relationship file a portfolio parent is found in the crosswalk, else as a cached portfolio ID. A record with no row in the file is blocked, even a project (`src/parents.py`). A fixed parent task is supported.
25. **Blocked records and the stop setting.** Chosen: "stop on a failed record" does not stop on a blocked one; records whose parent cannot be found are loaded last (`push.run_records`, `parents.arrange`). The default is stop on a failed record.
26. **A refused values write** is repeated field by field to find which field Workfront refuses, giving an amber row (`push.finish_object`).
27. **Mapping and schema rules**: inference does not read yes/no as boolean; duplicate keys are refused; a file without record IDs gets row number plus file fingerprint; CONCAT counts whitespace as empty and gives no data when no field has data; derived expressions travel in the mapping file as JSON; native rows leave `target_parameter_id` blank; a stale target is yellow and left out; zero forms are allowed.
28. **Converter choices**: the currency symbols accepted, exponent notation, leading zeros kept, fixed-offset time zones only, a fixed list of date formats, and a date-time into a date field keeps the full instant (`src/converters.py`). Please check these against your data.
29. **Option mappings**: a mapping covers every spelling under its key; changing Case-sensitive re-keys stored mappings (`engine.set_case_sensitive`). Percentages are of all records; filters are stored settings, including their comparison text.
30. **Calculated formulas**: no reasoning about result types; field names are rewritten for the translator; native fields are written without `DE:` (`src/calcfields.py`). Validation keeps the last 20 summaries per definition.
31. **Hashed source keys.** Chosen: a record is recognised whether its crosswalk row stores the key plain or hashed, so switching the setting cannot create it twice (`crosswalk.find`).
32. **Crosswalk upload**: IDs must be 32 hexadecimal characters; a row for another host is refused unless you accept it as this host's; a failed Workfront check drops the row unless ticked; a key that looks re-saved by a spreadsheet is rejected; a loaded row changes only when ticked and keeps its origin; undo is all or nothing (`src/crosswalk_files.py`). The check is on by default only for production. Purging loaded rows needs a checkbox, off by default.
33. **Definitions export and import as JSON** is marked "assumed; confirm" in the architecture document. Chosen: not built. Do you want it?
34. **Reconciliation**: programs are listed across all cached portfolios; other types under the parents the definition uses; a project definition without parents lists all projects (`reconcile.scopes_of`).
35. **Local defaults**: port 8770 (demo 8780); in-memory staging holds up to 3,000,000 values and warns near it, beyond which file-backed staging must be turned on (`staging.DEFAULT_LIMIT`); the deliverables zip leaves out option mappings (`src/deliverables.py`).

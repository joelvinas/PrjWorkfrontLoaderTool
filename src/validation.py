"""The /field-validation page: convert every selected record of the file by the fixed rules and report every problem as a count of records and a share of all records.
Only summaries are stored (counts, statuses, converters, dates and fingerprints), never a value. A few example values go to the screen only. Standard library only."""
import json

import calcfields
import converters as cv
import core
import definitions
import engine
import fieldmap
import refdata
import sources
from core import AppError
from optionsmap import percent

KEY_REF = "__record_key__"
EXAMPLES = 5
CALC_NOTE = {"self": "Calculated (self-referential)", "other": "Calculated: a pushed value may be overwritten or ignored", "unknown": "Calculated: expression not read; refresh the form"}
SEVERITY = {"green": 0, "yellow": 1, "red": 2}


def raise_to(item, status):
    if SEVERITY[status] > SEVERITY[item["status"]]:
        item["status"] = status


class Tally(object):
    """The counts of one grid row. A record counts once per field and once per problem type."""

    def __init__(self, ref, source_name, target, field=None):
        self.ref, self.source_name, self.target, self.field = ref, source_name, target, field
        self.counts = dict.fromkeys(("rows_ok", "rows_converted", "rows_trim_changed", "rows_case_changed", "rows_user_mapped", "rows_unresolved", "rows_blank",
                                     "rows_blank_bypassed", "rows_warning", "rows_problem"), 0)
        self.issues, self.examples, self.unresolved, self.cases, self.repeats = {}, {}, {}, {}, 0

    def issue(self, code, value=None):
        self.issues[code] = self.issues.get(code, 0) + 1
        if value is not None:
            found = self.examples.setdefault(code, [])
            if value not in found and len(found) < EXAMPLES:
                found.append(value)


def required_kind(target):
    return "native" if target["required_native"] else "custom" if target["kind"] == "custom" and target["required"] else ""


def check_record(plan, tally, record):
    """One record against one row of the grid. Returns (level, bypassed, [issue codes], value)."""
    bypass = bool(plan.definition["bypass_required_custom"])
    target, field, counts = tally.target, tally.field, tally.counts
    required = required_kind(target)
    if field is None:                                           # a required field with no source
        value, out = None, engine.convert({"converter": "none", "settings": cv.DEFAULTS, "target": target, "type_changed": False}, None)
    else:
        value = record.value(field)
        out = engine.convert(field, value)
    if out["blank"]:
        counts["rows_blank"] += 1
        if required == "native" or (required == "custom" and not bypass):
            counts["rows_problem"] += 1
            tally.issue("required_missing")
            return "problem", False, ["required_missing"], value
        if required == "custom":
            counts["rows_blank_bypassed"] += 1
            return "warning", True, [], value
        counts["rows_ok"] += 1
        return "ok", False, [], value
    counts["rows_converted"] += 1 if out["changed"] else 0
    counts["rows_trim_changed"] += 1 if out["trim"] else 0
    counts["rows_user_mapped"] += 1 if out["mapped"] else 0
    tally.repeats += 1 if out["repeats"] else 0
    if out["case"]:
        counts["rows_case_changed"] += 1
        for pair in set(out["case"]):
            tally.cases[pair] = tally.cases.get(pair, 0) + 1
    if out["unresolved"]:
        counts["rows_unresolved"] += 1
        for key, piece, reason in {(cv.norm_key(p, field["case_sensitive"]), cv.trim(p), why) for p, why in out["unresolved"]}:
            entry = tally.unresolved.setdefault(key, {"value": piece, "reason": reason, "records": set()})
            entry["records"].add(record.record_id)
    if out["issues"]:
        counts["rows_problem"] += 1
        shown = value if isinstance(value, str) else cv.as_text(value) if value is not None else None
        for code in out["issues"]:
            tally.issue(code, shown)
        return "problem", False, out["issues"], value
    if out["warnings"]:
        counts["rows_warning"] += 1
        return "warning", False, [], value
    counts["rows_ok"] += 1
    return "ok", False, [], value


def rows_of(plan):
    """The grid: one row per mapped field, then one per required field that has no source."""
    out = [Tally(f["ref"], f["row"]["name"], f["target"], f) for f in plan.fields]
    used = {f["ref"] for f in plan.fields}
    out += [Tally(t["ref"], None, t) for t in plan.targets if t["ref"] not in used and required_kind(t)]
    return out


def evaluate(plan, records, total, occurrence=None):
    """Run every record. occurrence(tally, record, code, value) is called for every problem occurrence."""
    tallies = rows_of(plan)
    problem, warned, bypassed = set(), set(), set()
    keys = {}
    for n, record in enumerate(records):
        keys.setdefault(record.key, []).append((n, record))
    key_row = Tally(KEY_REF, "(record key)", None)
    for key, found in keys.items():
        if key is None or len(found) > 1:
            code = "no_source_key" if key is None else "duplicate_source_key"
            for n, record in found:
                problem.add(n)
                key_row.counts["rows_problem"] += 1
                key_row.issue(code)
                if occurrence:
                    occurrence(key_row, record, code, None)
    key_row.counts["rows_ok"] = len(records) - key_row.counts["rows_problem"]
    for tally in tallies:
        if tally.target is None:
            continue                                            # a target that no longer exists: the row is left out of the load
        for n, record in enumerate(records):
            level, was_bypassed, codes, value = check_record(plan, tally, record)
            if level == "problem":
                problem.add(n)
                if occurrence:
                    for code in codes:
                        occurrence(tally, record, code, value)
            elif level == "warning":
                warned.add(n)
            if was_bypassed:
                bypassed.add(n)
    if key_row.counts["rows_problem"]:
        tallies.insert(0, key_row)
    summary = {"rows_total": total, "rows_selected": len(records), "rows_with_problem": len(problem), "rows_with_warning_only": len(warned - problem),
               "rows_clean": len(records) - len(problem | warned), "rows_bypassed": len(bypassed)}
    return tallies, summary


def rule_words(f):
    kind, s = f["converter"], f["settings"]
    if kind == "text":
        limit = f["target"]["max_length"]
        return "passed through exactly as given" + ("; longer than %d characters is a problem, never cut" % limit if limit else "")
    if kind == "number":
        return "remove surrounding spaces, thousands separators and a currency symbol; the decimal separator is a %s; never rounded%s" % (
            "period" if s["decimal_separator"] == "." else "comma", "; a percent is sent as a fraction" if s["percent_as_fraction"] else "; a percent keeps the number as written")
    if kind == "boolean":
        return "true is one of: %s; false is one of: %s (case ignored)%s" % (", ".join(s["true_words"]), ", ".join(s["false_words"]), "; blank is false" if s["blank_as_false"] else "")
    if kind == "date":
        if not f["date_format"]:
            return "date: confirm the date format"
        return "date: source format %s, sent as YYYY-MM-DDTHH:MM:SS.000Z; a time with no zone is read at UTC%s" % (cv.FORMAT_WORDS[f["date_format"]], s["time_zone"])
    case = "matching case" if f["case_sensitive"] else "ignoring case"
    if kind == "single_select":
        return "remove surrounding spaces, then match to an option %s; stored option mappings come first" % case
    if kind == "multi_select":
        return 'split on "%s" (a list in the source is taken as it is), remove spaces around each piece, match each piece to an option %s' % (s["delimiter"], case)
    if kind == "boolean_dropdown":
        if not f["pair"]:
            return "boolean to drop-down: choose the options for true and false"
        return "boolean to drop-down: true is %s, false is %s (%s)" % (f["pair"][0]["name"], f["pair"][1]["name"], f["pair"][2])
    return "no converter yet: the raw value is passed through"


def describe(plan, tally, records, total):
    """One grid row for the screen (and the counts for the database)."""
    t, f = tally.target, tally.field
    item = {"target_ref": tally.ref, "source_name": tally.source_name, "name": t["name"] if t else tally.ref if f else "(record key)", "label": t["label"] if t else "",
            "data_type": t["data_type"] if t else "", "display_type": t["display_type"] if t else "", "converter": f["converter"] if f else "", "status": "green",
            "notes": [], "calc_class": t["calc"] if t else "", "expression": t["expression"] if t else None, "options_at": f["options_at"] if f else None,
            "rule": "", "required": required_kind(t) if t else ""}
    counts = tally.counts
    item.update(counts)
    if f and t:
        item["converter_words"] = engine.CONVERTER_WORDS[f["converter"]]
        item["rule"] = rule_words(f)
        item["settings"] = f["settings"]
        item["case_sensitive"], item["bool_true"], item["bool_false"] = f["case_sensitive"], f["bool_true"], f["bool_false"]
        item["options"] = f["options"]
        item["error"] = f.get("options_error")
        if f["converter"] == "date":
            values = []
            for r in records:
                v = r.value(f)
                if not cv.is_blank(v) and v not in values:
                    values.append(v)
                    if len(values) == EXAMPLES:
                        break
            item["date"] = {"iso": f["date_iso"], "format": f["date_format"], "choices": [{"format": x, "words": cv.FORMAT_WORDS[x]} for x in f["date_choices"]],
                            "preview": [{"value": v, "read": {x: cv.parse_date(v, x, f["settings"]) for x in f["date_choices"]}} for v in values]}
        if f["type_changed"]:
            raise_to(item, "red")
            item["notes"].append("The target's type changed since the mapping was applied. Approve it on Field mapping (Apply).")
        if f["converter"] == "boolean_dropdown" and f["options"] is not None and not f["pair"]:
            raise_to(item, "red")
            item["notes"].append("Choose the options for true and false.")
        names = {o["option_id"] for o in f["options"] or []}
        gone = sum(1 for r in f["stored_rows"] if f["options"] is not None and r["option_id"] not in names)
        if gone:
            raise_to(item, "red")
            item["notes"].append("%d stored option mapping(s) point to an option that no longer exists." % gone)
        if f["converter"] == "none":
            raise_to(item, "yellow")
            item["notes"].append("No converter yet for this target: the raw value is passed through. Discard the field to leave it out.")
    elif f:
        item["converter_words"] = ""
        raise_to(item, "yellow")
        item["notes"].append("The target no longer exists: the row is left out of the load until it is fixed on Field mapping.")
    elif t:
        item["converter_words"] = ""
        item["rule"] = "no source mapped"
    if t and t["calc"]:
        item["notes"].append(CALC_NOTE[t["calc"]])
        if t["calc"] != "self":
            raise_to(item, "yellow")
    if counts["rows_problem"]:
        raise_to(item, "red")
    if t and f is None:
        if required_kind(t) == "native":
            raise_to(item, "red")
            item["notes"].append("Required, and nothing is mapped to it. It is never bypassed.")
        elif plan.definition["bypass_required_custom"]:
            raise_to(item, "yellow")
        else:
            raise_to(item, "red")
    if counts["rows_blank_bypassed"]:
        raise_to(item, "yellow")
        item["notes"].append("Required on form: bypassed (the field is left out of the write).")
    if counts["rows_case_changed"] or counts["rows_warning"]:
        raise_to(item, "yellow")
    item["issues"] = [{"code": c, "words": cv.ISSUE_WORDS[c], "records": n, "pct": percent(n, total), "examples": tally.examples.get(c, [])} for c, n in sorted(tally.issues.items())]
    unresolved = [{"value": e["value"], "reason": cv.UNRESOLVED_WORDS[e["reason"]], "records": len(e["records"]), "pct": percent(len(e["records"]), total)} for e in tally.unresolved.values()]
    item["unresolved"] = sorted(unresolved, key=lambda u: (-u["records"], u["value"]))
    item["distinct_unresolved"] = len(unresolved)
    item["cases"] = [{"from": a, "to": b, "records": n, "pct": percent(n, total)} for (a, b), n in sorted(tally.cases.items(), key=lambda x: (-x[1], x[0]))]
    item["repeats"] = tally.repeats
    item["pct"] = {k: percent(v, total) for k, v in counts.items()}
    return item


# --------------------------------------------------------------------------
# Running, storing and judging a check
# --------------------------------------------------------------------------
def _information(conn, definition):
    calc = calcfields.report_rows(conn, definition)
    unsupported = conn.execute("SELECT COUNT(*) FROM source_fields WHERE source_id=? AND field_class='unsupported'", (definition["source_id"],)).fetchone()[0]
    return sum(1 for r in calc if not r["decision"]), unsupported


def _form_ids(definition_id):
    with core.db() as conn:
        definitions.get(conn, definition_id)
        return [f["category_id"] for f in definitions.forms_of(conn, definition_id)]


def prepare(definition_id):
    """Refresh forms (at most once a day), build the plan, read the file. Returns (plan, records, total, refreshed forms, refresh problems)."""
    refreshed, failed = refdata.auto_refresh(_form_ids(definition_id))
    plan = engine.build(definition_id)
    with sources.open_staging(plan.source, plan.source_fields) as stage:
        records, total = engine.read(plan, stage)
    engine.settle_dates(plan, records)
    return plan, records, total, refreshed, failed


def store(conn, plan, items, summary):
    did = plan.definition["definition_id"]
    calc, unsupported = _information(conn, plan.definition)
    colors = {c: sum(1 for i in items if i["status"] == c) for c in SEVERITY}
    for old in core.rows(conn, "SELECT validation_run_id FROM validation_runs WHERE definition_id=? ORDER BY validation_run_id DESC LIMIT -1 OFFSET 19", (did,)):
        conn.execute("DELETE FROM validation_runs WHERE validation_run_id=?", (old["validation_run_id"],))
    run_id = conn.execute(
        "INSERT INTO validation_runs(definition_id, run_at, source_sha256, mapping_version, settings_fingerprint, rows_total, rows_selected, rows_with_problem,"
        " rows_with_warning_only, rows_clean, rows_bypassed, fields_green, fields_yellow, fields_red, calc_fields_undecided, unsupported_fields, acknowledged_warnings)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)",
        (did, core.utc_now(), plan.source["sha256"], plan.definition["mapping_version"], engine.fingerprint(plan), summary["rows_total"], summary["rows_selected"],
         summary["rows_with_problem"], summary["rows_with_warning_only"], summary["rows_clean"], summary["rows_bypassed"], colors["green"], colors["yellow"], colors["red"],
         calc, unsupported)).lastrowid
    for i in items:
        conn.execute("INSERT INTO validation_field_results(validation_run_id, target_ref, rows_total, rows_ok, rows_converted, rows_trim_changed, rows_case_changed,"
                     " rows_user_mapped, rows_unresolved, distinct_unresolved, rows_blank, rows_blank_bypassed, rows_warning, rows_problem, status, converter,"
                     " options_extracted_at, calc_class) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (run_id, i["target_ref"], summary["rows_total"], i["rows_ok"], i["rows_converted"], i["rows_trim_changed"], i["rows_case_changed"], i["rows_user_mapped"],
                      i["rows_unresolved"], i["distinct_unresolved"], i["rows_blank"], i["rows_blank_bypassed"], i["rows_warning"], i["rows_problem"], i["status"],
                      i["converter"], i["options_at"], i["calc_class"]))
        conn.executemany("INSERT INTO validation_issue_counts(validation_run_id, target_ref, issue_code, row_count) VALUES (?,?,?,?)",
                         [(run_id, i["target_ref"], x["code"], x["records"]) for x in i["issues"]])
    return run_id


def state(conn, definition):
    """The latest stored check of a definition and whether it can still be relied on. Reads no data file."""
    did = definition["definition_id"]
    run = core.one(conn, "SELECT * FROM validation_runs WHERE definition_id=? ORDER BY validation_run_id DESC LIMIT 1", (did,))
    problems = definitions.blockers(conn, definition)
    out = {"definition": dict(definition, problems=problems), "run": run, "stale": [], "needs_acknowledgement": False, "ready": False}
    if definition["source_id"] and any(p["blocks"] for p in problems) is False:
        source = sources.get_source(conn, definition["source_id"])
        out["file"] = {"path": source["file_path"], "sha256": source["sha256"], "status": sources.file_status(source)["state"]}
    calc, unsupported = _information(conn, definition) if definition["source_id"] else (0, 0)
    out["calc_fields_undecided"], out["unsupported_fields"] = calc, unsupported
    if not run:
        return out
    if any(p["blocks"] for p in problems):
        out["stale"].append("the definition is incomplete")
    else:
        if out["file"]["status"] != "same" or run["source_sha256"] != out["file"]["sha256"]:
            out["stale"].append("the data file changed")
        if run["mapping_version"] != definition["mapping_version"]:
            out["stale"].append("the definition, the mapping or the schema changed")
        if run["settings_fingerprint"] != engine.fingerprint(engine.Plan(conn, definition)):
            out["stale"].append("converter settings, option mappings, options or form details changed")
    out["needs_acknowledgement"] = bool(run["fields_yellow"] or calc)
    out["ready"] = not out["stale"] and not run["fields_red"] and (not out["needs_acknowledgement"] or bool(run["acknowledged_warnings"]))
    out["results"] = core.rows(conn, "SELECT * FROM validation_field_results WHERE validation_run_id=? ORDER BY rowid", (run["validation_run_id"],))
    out["percent"] = {k: percent(run[k], run["rows_total"]) for k in ("rows_with_problem", "rows_with_warning_only", "rows_clean", "rows_bypassed", "rows_selected")}
    return out


def _definition(conn, source):
    return definitions.get(conn, core.need_int(source, "definition_id", "Definition"))


def api_state(q):
    with core.db() as conn:
        return state(conn, _definition(conn, q))


def api_run(body):
    did = core.need_int(body, "definition_id", "Definition")
    plan, records, total, refreshed, failed = prepare(did)
    tallies, summary = evaluate(plan, records, total)
    items = [describe(plan, t, records, total) for t in tallies]
    with core.write_lock(), core.db() as conn:
        store(conn, plan, items, summary)
        out = state(conn, definitions.get(conn, did))
        names = {r["category_id"]: r["name"] for r in conn.execute("SELECT category_id, name FROM custom_forms")}
    out.update(fields=items, pulled=plan.pulled, refreshed_forms=[names.get(c, c) for c in refreshed], refresh_problems={names.get(c, c): m for c, m in failed.items()})
    return out


def api_acknowledge(body):
    did = core.need_int(body, "definition_id", "Definition")
    run_id = core.need_int(body, "validation_run_id", "Check")
    with core.write_lock(), core.db() as conn:
        current = state(conn, definitions.get(conn, did))
        if not current["run"] or current["run"]["validation_run_id"] != run_id or current["stale"]:
            raise AppError("That check is no longer current. Run the check again.", 409)
        conn.execute("UPDATE validation_runs SET acknowledged_warnings=? WHERE validation_run_id=?", (1 if body.get("acknowledged") else 0, run_id))
        return state(conn, definitions.get(conn, did))


# --------------------------------------------------------------------------
# Converter settings
# --------------------------------------------------------------------------
def checked_settings(base, incoming):
    """The field's settings with the incoming ones applied, or AppError saying which is wrong."""
    out = dict(base)
    for key, value in incoming.items():
        if key not in cv.DEFAULTS:
            raise AppError("Unknown setting %s." % key)
        out[key] = value
    if not isinstance(out["delimiter"], str) or not 1 <= len(out["delimiter"]) <= 3:
        raise AppError("The delimiter is one to three characters.")
    if out["decimal_separator"] not in (".", ","):
        raise AppError("The decimal separator is a period or a comma.")
    for key in ("percent_as_fraction", "blank_as_false", "date_confirmed"):
        out[key] = bool(out[key])
    words = {}
    for key in ("true_words", "false_words"):
        if not isinstance(out[key], list):
            raise AppError("The accepted words are a list.")
        words[key] = [cv.trim(str(w)) for w in out[key] if cv.trim(str(w))]
        if not words[key]:
            raise AppError("Both the true words and the false words need at least one word.")
        out[key] = words[key]
    if {w.casefold() for w in words["true_words"]} & {w.casefold() for w in words["false_words"]}:
        raise AppError("A word cannot mean both true and false.")
    if out["date_format"] not in ("",) + cv.FORMAT_ORDER:
        raise AppError("Choose a date format from the list.")
    if str(out["date_system"]) not in ("1900", "1904"):
        raise AppError("The spreadsheet date system is 1900 or 1904.")
    out["date_system"] = str(out["date_system"])
    if not str(out["pivot_year"]).isdigit() or not 0 <= int(out["pivot_year"]) <= 99:
        raise AppError("The two-digit year pivot is a number from 0 to 99.")
    out["pivot_year"] = int(out["pivot_year"])
    if cv.zone_offset(out["time_zone"]) is None:
        raise AppError("The time zone is a fixed offset such as +00:00 or -05:00.")
    out["date_confirmed"] = out["date_confirmed"] and bool(out["date_format"])
    return out


def api_settings(body):
    did = core.need_int(body, "definition_id", "Definition")
    wanted = body.get("changes")
    if not isinstance(wanted, list) or not wanted:
        raise AppError("There is nothing to apply.")
    plan = engine.build(did)
    with core.write_lock(), core.db() as conn:
        for change in wanted:
            f = plan.by_ref(change.get("target_ref"))
            if not f or not f["target"]:
                raise AppError("A setting names a field that is not mapped. Reload the page.")
            ref = f["ref"]
            if "case_sensitive" in change:
                engine.set_case_sensitive(conn, did, ref, bool(change["case_sensitive"]))
            row = engine.saved_conversion(conn, did, ref)
            row["converter"] = f["converter"]
            if change.get("settings"):
                row["settings_json"] = core.canonical_json(checked_settings(engine.settings_of(row), change["settings"]))
            for key, column in (("bool_true", "bool_true_option_id"), ("bool_false", "bool_false_option_id")):
                if key in change:
                    chosen = change[key] or None
                    if chosen and chosen not in {o["option_id"] for o in f["options"] or []}:
                        raise AppError("The options for true and false must be options of %s." % f["target"]["name"])
                    row[column] = chosen
            if row["bool_true_option_id"] and row["bool_true_option_id"] == row["bool_false_option_id"]:
                raise AppError("True and false need two different options.")
            engine.save_conversion(conn, row)
    return api_run({"definition_id": did})


# --------------------------------------------------------------------------
# The report
# --------------------------------------------------------------------------
REPORT_COLUMNS = ["section", "source_field", "target_field", "source_key", "issue_code", "issue", "records", "percent_of_all_records"]


def api_report(body):
    """Counts first, then one row per problem occurrence with the record's key. Values are added only when asked; the file goes to the export folder."""
    did = core.need_int(body, "definition_id", "Definition")
    include = body.get("include_values") is True
    plan, records, total, _refreshed, _failed = prepare(did)
    found = []

    def occurrence(tally, record, code, value):
        name = tally.target["name"] if tally.target else "(record key)"
        line = ["problem", tally.source_name or "(no source)", name, record.key if record.key is not None else "(none) record " + record.record_id, code, cv.ISSUE_WORDS[code], "", ""]
        if include:
            line.append("" if value is None else cv.as_text(value))
        found.append(line)
    tallies, summary = evaluate(plan, records, total, occurrence)
    lines = []

    def count(words, n, source="", target="", code=""):
        line = ["summary", source, target, "", code, words, n, percent(n, total)]
        lines.append(line + [""] if include else line)
    count("records in the file", summary["rows_total"])
    count("records selected by the filters", summary["rows_selected"])
    count("records with at least one problem", summary["rows_with_problem"])
    count("records with warnings only", summary["rows_with_warning_only"])
    count("records fully clean", summary["rows_clean"])
    count("records that need a bypass", summary["rows_bypassed"])
    for t in tallies:
        item = describe(plan, t, records, total)
        source, target = t.source_name or "(no source)", item["name"]
        count("status: " + item["status"] + ("; " + item["rule"] if item["rule"] else ""), item["rows_problem"], source, target)
        for x in item["issues"]:
            count(x["words"], x["records"], source, target, x["code"])
        for x in item["cases"]:
            count("case changes", x["records"], source, target, "case_change")
        if item["rows_blank_bypassed"]:
            count("no data, bypassed", item["rows_blank_bypassed"], source, target, "bypassed")
    columns = REPORT_COLUMNS + (["value"] if include else [])
    data = core.csv_text(columns, lines + found, bom=bool(body.get("bom"))).encode("utf-8")
    return dict(core.write_export("validation_%s_%s.csv" % (core.safe_stem(plan.definition["name"]), core.stamp()), data), problems=len(found))


GET_ROUTES = {"/api/validation": api_state}
POST_ROUTES = {"/api/validation/run": api_run, "/api/validation/acknowledge": api_acknowledge, "/api/validation/settings": api_settings, "/api/validation/report": api_report}

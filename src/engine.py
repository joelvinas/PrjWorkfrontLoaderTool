"""One conversion path for the option values page, the validation page and the load, so that all three always agree: the plan of a definition (every mapped field with its
converter, settings, options and stored option mappings) and the conversion of one value. Values stay in memory. Standard library only."""
import json

import converters as cv
import core
import definitions
import fieldmap
import refdata
import sources
import targets
from core import AppError

CONVERTER_WORDS = {"text": "Text", "number": "Number", "boolean": "Boolean", "date": "Date", "single_select": "Single choice", "multi_select": "Multiple choice",
                   "boolean_dropdown": "Boolean to drop-down", "none": "No converter yet"}


def settings_of(row):
    """The field's converter settings: the fixed defaults, then what the user saved."""
    out = dict(cv.DEFAULTS)
    if row and row.get("settings_json"):
        out.update({k: v for k, v in json.loads(row["settings_json"]).items() if k in cv.DEFAULTS})
    return out


def converter_for(source_type, klass):
    if klass == "select":
        return "boolean_dropdown" if source_type == "boolean" else "single_select"
    if klass == "multi":
        return "multi_select"
    if klass == "boolean":
        return "boolean"
    if klass == "number":
        return "number"
    if klass in ("date", "datetime"):
        return "date"
    if klass in ("text", "long_text"):
        return "text"
    return "none"


def stored_mappings(conn, definition_id):
    """{target_ref: [rows of option_value_map]}"""
    out = {}
    for r in core.rows(conn, "SELECT * FROM option_value_map WHERE definition_id=? ORDER BY target_ref, source_value_key", (definition_id,)):
        out.setdefault(r["target_ref"], []).append(r)
    return out


def stored_index(rows, case_sensitive):
    """{current key of a stored value: set of option IDs}. The key follows the field's current Case-sensitive setting."""
    out = {}
    for r in rows:
        out.setdefault(cv.norm_key(r["source_value_display"], case_sensitive), set()).add(r["option_id"])
    return out


class Plan(object):
    """Everything a check or a load needs, read once from the database. `fields`: one per mapped row, in grid order."""

    def __init__(self, conn, definition):
        self.definition = definition
        self.source = sources.get_source(conn, definition["source_id"])
        self.source_fields = sources.get_fields(conn, definition["source_id"])
        self.filters = definitions.filters_of(conn, definition["definition_id"])
        self.targets = targets.of_definition(conn, definition)
        saved = {r["target_ref"]: r for r in core.rows(conn, "SELECT * FROM field_conversions WHERE definition_id=?", (definition["definition_id"],))}
        stored = stored_mappings(conn, definition["definition_id"])
        approved = {m["target_ref"]: m["target_display_type"] for m in fieldmap.stored(conn, definition["definition_id"]).values() if m["target_ref"]}
        self.fields = []
        for m in fieldmap.mapped(conn, definition):
            ref, target, row = m["target_ref"], m["target"], m["source"]
            conversion = saved.get(ref) or {}
            f = {"ref": ref, "target": target, "row": row, "settings": settings_of(conversion), "case_sensitive": bool(conversion.get("option_case_sensitive")),
                 "bool_true": conversion.get("bool_true_option_id"), "bool_false": conversion.get("bool_false_option_id"), "options": None, "options_at": None,
                 "options_error": None, "stored_rows": stored.get(ref, []), "pair": None, "date_format": None, "date_choices": [], "date_iso": False,
                 "converter": converter_for(row["type"], target["class"]) if target else "none",
                 "type_changed": bool(target and approved.get(ref) and approved[ref] != target["display_type"])}
            f["stored"] = stored_index(f["stored_rows"], f["case_sensitive"])
            if target and f["converter"] in ("single_select", "multi_select", "boolean_dropdown"):
                options, at = refdata.cached_options(conn, ref)
                f["options"], f["options_at"] = options, at
                if f["converter"] == "boolean_dropdown" and options is not None:
                    f["pair"] = cv.boolean_pair(options, f["bool_true"], f["bool_false"])
            self.fields.append(f)

    def by_ref(self, ref):
        return next((f for f in self.fields if f["ref"] == ref), None)

    def select_fields(self):
        """The fields whose values are resolved against options by the option rule (a boolean into a drop-down is paired instead)."""
        return [f for f in self.fields if f["target"] and f["converter"] in ("single_select", "multi_select")]


def pull_options(definition_id):
    """Pull, once, the options of every mapped select field that are not on disk. Returns ([names pulled], {parameter ID: problem})."""
    with core.db() as conn:
        plan = Plan(conn, definitions.get(conn, definition_id))
    pulled, problems = [], {}
    for f in plan.fields:
        if f["target"] and f["target"]["kind"] == "custom" and f["converter"] in ("single_select", "multi_select", "boolean_dropdown") and f["options"] is None:
            try:
                refdata.ensure_options([f["ref"]])
                pulled.append(f["target"]["name"])
            except AppError as e:
                problems[f["ref"]] = e.message
    return pulled, problems


def build(definition_id):
    """The plan of a definition that can be checked: not blocked, with missing options pulled."""
    with core.db() as conn:
        definition = definitions.get(conn, definition_id)
        stopping = [b for b in definitions.blockers(conn, definition) if b["blocks"]]
    if stopping:
        raise AppError(stopping[0]["message"] + " Fix it on the Definition page.", 409, {"blocked": True})
    pulled, problems = pull_options(definition_id)
    with core.db() as conn:
        plan = Plan(conn, definitions.get(conn, definition_id))
    plan.pulled, plan.option_problems = pulled, problems
    for f in plan.fields:
        f["options_error"] = problems.get(f["ref"])
    return plan


class Record(object):
    __slots__ = ("record_id", "key", "values")

    def __init__(self, record_id, key, values):
        self.record_id, self.key, self.values = record_id, key, values

    def value(self, field):
        return fieldmap.value_of(field["row"], self.values, self.key)


def read(plan, stage):
    """The selected records (those passing the filters), in file order, as a list; and the total number of records in the file."""
    out = []
    for record_id, values in stage.records():
        if definitions.passes(plan.filters, values):
            out.append(Record(record_id, definitions.source_key(plan.definition, plan.source, stage, record_id, values), values))
    return out, len(stage.record_ids)


def settle_dates(plan, records):
    """The source format of every date field: ISO 8601 by itself when every value is ISO; otherwise only what the user confirmed."""
    for f in plan.fields:
        if f["converter"] != "date":
            continue
        values = [r.value(f) for r in records]
        f["date_iso"], f["date_choices"] = cv.date_choices(values, f["settings"])
        confirmed = f["settings"]["date_format"] if f["settings"]["date_confirmed"] else ""
        f["date_format"] = confirmed or ("iso" if f["date_iso"] else None)


def convert(f, value):
    """One value for one planned field -> {blank, send, issues, warnings, changed, trim, case, mapped, unresolved, repeats}. send is None when nothing would be sent."""
    out = {"blank": False, "send": None, "issues": [], "warnings": [], "changed": False, "trim": False, "case": [], "mapped": False, "unresolved": [], "repeats": 0}
    kind, settings = f["converter"], f["settings"]
    if cv.is_blank(value):
        if kind == "boolean" and settings["blank_as_false"]:
            out.update(send=False, changed=True)
        else:
            out["blank"] = True
        return out
    if f["target"] is None:
        out["issues"].append("target_missing")
        return out
    if f["type_changed"]:
        out["issues"].append("target_type_changed")
    if kind == "text":
        text = cv.as_text(value)
        limit = f["target"]["max_length"]
        if limit and len(text) > limit:
            out["issues"].append("too_long")
        else:
            out["send"] = text
    elif kind == "number":
        number = cv.parse_number(value, settings)
        if number is None:
            out["issues"].append("not_number")
        else:
            out.update(send=number, changed=number != value)
    elif kind == "boolean":
        flag = cv.parse_boolean(value, settings)
        if flag is None:
            out["issues"].append("not_boolean")
        else:
            out.update(send=flag, changed=flag is not value)
    elif kind == "date":
        if not f["date_format"]:
            out["issues"].append("confirm_date_format")
        else:
            moment = cv.parse_date(value, f["date_format"], settings)
            if moment is None:
                out["issues"].append("not_date")
            else:
                out.update(send=moment, changed=moment != value)
    elif kind == "none":
        out["send"] = cv.as_text(value)
        out["warnings"].append("no_converter")
    elif f["options"] is None:
        out["issues"].append("options_missing")
    elif kind == "boolean_dropdown":
        flag = cv.parse_boolean(value, settings)
        if flag is None:
            out["issues"].append("not_boolean")
        elif not f["pair"]:
            out["issues"].append("choose_boolean_options")
        else:
            out.update(send=f["pair"][0 if flag else 1]["name"], changed=True)
    else:
        _convert_options(f, value, out)
    if out["issues"]:
        out["send"] = None
    return out


def pieces_of(f, value):
    """The values a select field's source value holds: (pieces, problem code or None)."""
    if f["converter"] == "multi_select":
        pieces, bad = cv.split_multi(value, f["settings"]["delimiter"])
        return pieces, "not_plain_value" if bad else None
    items = cv.json_list(value) if not isinstance(value, bool) else None
    if items is None:
        return [cv.as_text(value)], None
    pieces, bad = cv.split_multi(value, f["settings"]["delimiter"])
    if bad:
        return pieces, "not_plain_value"
    return pieces, "multiple_values" if len(pieces) > 1 else None


def _convert_options(f, value, out):
    pieces, problem = pieces_of(f, value)
    if problem:
        out["issues"].append(problem)
    if problem == "multiple_values":
        return
    if not pieces:
        if not problem:
            out["blank"] = True
        return
    names = []
    for piece in pieces:
        option, how = cv.match_option(piece, f["options"], f["case_sensitive"], f["stored"])
        if option is None:
            out["unresolved"].append((piece, how))
            code = {"ambiguous": "ambiguous_option", "missing_option": "stored_option_gone"}.get(how, "unresolved_option")
            if code not in out["issues"]:
                out["issues"].append(code)
            continue
        if how == "trim":
            out["trim"] = True
        elif how == "case":
            out["case"].append((cv.trim(piece), option["name"]))
            if "case_change" not in out["warnings"]:
                out["warnings"].append("case_change")
        elif how == "mapped":
            out["mapped"] = True
        if option["name"] in names:
            out["repeats"] += 1
        else:
            names.append(option["name"])
    out["changed"] = out["trim"] or bool(out["case"]) or out["mapped"]
    out["send"] = names if f["converter"] == "multi_select" else (names[0] if names else None)


def fingerprint(plan):
    """Everything besides the data file and the mapping version that a validation result depends on."""
    fields = [{"ref": f["ref"], "settings": f["settings"], "case": f["case_sensitive"], "true": f["bool_true"], "false": f["bool_false"],
               "options_at": f["options_at"], "options": [[o["option_id"], o["name"]] for o in f["options"] or []],
               "stored": sorted([r["source_value_key"], r["option_id"]] for r in f["stored_rows"]),
               "target": [f["target"]["display_type"], f["target"]["data_type"], f["target"]["required"], f["target"]["max_length"], f["target"]["calc"]] if f["target"] else None}
              for f in plan.fields]
    required = sorted([t["ref"], t["required"], t["required_native"]] for t in plan.targets if t["required"])
    return core.fingerprint({"fields": fields, "required": required, "bypass": plan.definition["bypass_required_custom"], "filters": plan.filters,
                             "key": plan.definition["key_uid"], "forms": sorted(t["ref"] for t in plan.targets)})


def saved_conversion(conn, definition_id, ref):
    """The stored settings row of one target, or a blank one."""
    return core.one(conn, "SELECT * FROM field_conversions WHERE definition_id=? AND target_ref=?", (definition_id, ref)) or {
        "definition_id": definition_id, "target_ref": ref, "converter": None, "settings_json": None, "option_case_sensitive": 0, "bool_true_option_id": None, "bool_false_option_id": None}


def save_conversion(conn, row):
    conn.execute("INSERT OR REPLACE INTO field_conversions(definition_id, target_ref, converter, settings_json, option_case_sensitive, bool_true_option_id, bool_false_option_id)"
                 " VALUES (?,?,?,?,?,?,?)", (row["definition_id"], row["target_ref"], row["converter"], row["settings_json"], 1 if row["option_case_sensitive"] else 0,
                                             row["bool_true_option_id"], row["bool_false_option_id"]))


def set_case_sensitive(conn, definition_id, ref, wanted):
    """Store the field's Case-sensitive checkbox and re-key its stored mappings to match, where that does not collide."""
    row = saved_conversion(conn, definition_id, ref)
    row["option_case_sensitive"] = 1 if wanted else 0
    save_conversion(conn, row)
    for r in core.rows(conn, "SELECT option_map_id, source_value_display FROM option_value_map WHERE definition_id=? AND target_ref=? ORDER BY option_map_id", (definition_id, ref)):
        conn.execute("UPDATE OR IGNORE option_value_map SET source_value_key=? WHERE option_map_id=?", (cv.norm_key(r["source_value_display"], wanted), r["option_map_id"]))

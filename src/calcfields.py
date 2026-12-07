"""The /calculated-fields page: each calculated source field, the calculation exactly as the schema gives it, and the Workfront calculation when the fixed table and the
current mapping can give one. Documentation only: no API call, nothing created or changed in Workfront, no record value. The outcome is recomputed from the current mapping
every time and never stored; only the user's decision and note are. Standard library only."""
import html

import calclex
import calcparse
import calcxlate
import core
import definitions
import fieldmap
import sources
import targets
from core import AppError

NO_CALCULATION = "No calculation is provided in the schema."
RESTATED = "Restated from the schema formula. Check it in Workfront before using it."
OUTCOMES = {1: "Converted: the Workfront calculation", 2: "Not all fields are mapped", 3: "No known conversion", 4: "No calculation in the schema"}
DECISIONS = {"abandon": "Abandon", "recreate": "Recreate in Workfront", "": "Undecided"}
STEPS = ("Recreating a calculation is optional and is your job. Create the custom field in Workfront if it does not exist, add it to the right custom form, enter the "
         "calculation in the field's definition, then refresh the Custom forms page. For a field that should receive its value from the source instead, map it as a plain "
         "value on Field mapping. The tool never does these steps.")
NOTE_LIMIT = 2000
REPORT_COLUMNS = ["source_uid", "source_field_name", "airtable_calculation", "outcome", "workfront_calculation", "fields_used", "mapped_to", "stored_as_value_in",
                  "reason", "decision", "note", "report_date"]
_NATIVE = "ZZNATIVE_%s_ZZ"


def known_conversions():
    """The fixed table as rows, built from the translator's own data so that the page cannot disagree with it."""
    out = []
    for name in sorted(calcxlate.FUNCTIONS):
        target, low, high = calcxlate.FUNCTIONS[name]
        count = str(low) if low == high else "%d or more" % low if high is None else "%d to %d" % (low, high)
        out.append({"source": name, "workfront": target, "arguments": count})
    out += [{"source": "&", "workfront": "CONCAT", "arguments": "text join"}, {"source": "&&", "workfront": "AND", "arguments": ""}, {"source": "||", "workfront": "OR", "arguments": ""}]
    out += [{"source": op, "workfront": calcxlate.OPERATORS[op], "arguments": "operator"} for op in sorted(calcxlate.OPERATORS)]
    out += [{"source": "X = BLANK()", "workfront": "ISBLANK(X)", "arguments": ""}, {"source": "BLANK()", "workfront": '""', "arguments": "as a value"},
            {"source": "DATETIME_DIFF(a, b, 'days')", "workfront": "DATEDIFF(b, a)", "arguments": "days only"},
            {"source": "WORKDAY_DIFF(a, b)", "workfront": "WEEKDAYDIFF(a, b)", "arguments": "two dates"}]
    return out


def where(target):
    """A target in the words of the report."""
    if target["kind"] == "native":
        return "native field %s (%s)" % (target["name"], target["label"])
    return "%s (label %s, form %s, parameter ID %s)" % (target["name"], target["label"], target["group"], target["ref"])


def _lookup(refs, fields):
    """For each distinct reference of the tree, in order of first appearance: (key as written, field dict or None). A {Name} matches only a name held by exactly one field."""
    by_uid = {f["source_uid"]: f for f in fields}
    by_name = {}
    for f in fields:
        by_name.setdefault(f["name"], []).append(f)
    out = []
    for node in refs:
        key = node[1]
        field = by_uid.get(key)
        if field is None and len(by_name.get(key, [])) == 1:
            field = by_name[key][0]
        if all(k != key for k, _f in out):
            out.append((key, field))
    return out


def _field_use(key, field, mapping):
    """What one referenced field is mapped to, or why it cannot be used."""
    use = {"source_uid": field["source_uid"] if field else key, "name": field["name"] if field else key, "target": None, "reason": None}
    if field is None:
        use["reason"] = "is not a field of the schema"
        return use
    m = mapping.get(field["source_uid"]) or {}
    if field["field_class"] == "calculated":
        use["reason"] = "is itself a calculated field, which has no Workfront target the tool knows about"
    elif field["field_class"] == "unsupported":
        use["reason"] = "is not supported for this migration"
    elif m.get("discard"):
        use["reason"] = "is discarded"
    elif not m.get("ref"):
        use["reason"] = "is not mapped"
    elif not m.get("target"):
        use["reason"] = "is mapped to a target that no longer exists"
    else:
        use["target"] = m["target"]
    return use


def _rules(tree, uses_by_key):
    out = []

    def add(line):
        if line not in out:
            out.append(line)
    for node in calcparse.walk(tree):
        if node[0] == "call":
            name = node[1]
            if name == "BLANK":
                add('BLANK() is written as "" or turns a comparison into ISBLANK')
            elif name == "DATETIME_DIFF":
                add("DATETIME_DIFF in days becomes DATEDIFF, with the two dates swapped")
            elif name == "WORKDAY_DIFF":
                add("WORKDAY_DIFF with two dates becomes WEEKDAYDIFF")
            elif name in calcxlate.FUNCTIONS:
                target = calcxlate.FUNCTIONS[name][0]
                add("%s carried over unchanged" % name if target == name else "%s becomes %s" % (name, target))
        elif node[0] == "bin":
            op = node[1]
            if op in ("&", "&&", "||"):
                add("%s becomes %s" % (op, {"&": "CONCAT", "&&": "AND", "||": "OR"}[op]))
            elif op in calcxlate.OPERATORS:
                new = calcxlate.OPERATORS[op]
                add("%s carried over unchanged" % op if new == op else "%s becomes %s" % (op, new))
        elif node[0] == "ref":
            use = uses_by_key[node[1]]
            if use["target"]:
                add("{%s} is mapped to the %s %s" % (use["name"], "custom field" if use["target"]["kind"] == "custom" else "Workfront field", where(use["target"])))
    return out


def evaluate(field, fields, mapping):
    """One calculated field -> its outcome and everything shown for it. mapping: {source_uid: {ref, target, discard}}."""
    expression = field.get("source_expression")
    out = {"source_uid": field["source_uid"], "name": field["name"], "airtable": expression or None, "reading_aid": None, "outcome": 4, "workfront": None,
           "fields_used": [], "reason": NO_CALCULATION, "rules": [], "warnings": []}
    if not (expression or "").strip():
        return out
    try:
        tree = calcparse.parse(expression)
    except calcparse.ParseError as e:
        return dict(out, outcome=3, reason="The formula could not be read: %s." % e)
    refs = [n for n in calcparse.walk(tree) if n[0] == "ref"]
    found = _lookup(refs, fields)
    uses = {key: _field_use(key, f, mapping) for key, f in found}
    out["fields_used"] = [uses[key] for key, _f in found]
    if any(key != uses[key]["name"] for key in uses):
        out["reading_aid"] = calcparse.unparse(tree, lambda n: "{%s}" % uses[n[1]]["name"])
    missing = [u for u in out["fields_used"] if not u["target"]]
    if missing:
        return dict(out, outcome=2, reason="The calculation cannot be provided for Workfront: %s." % "; ".join("{%s} %s" % (u["name"], u["reason"]) for u in missing))
    # The translator reads references by Airtable ID, so each is written under a stand-in ID for the translation only.
    stand_in = {key: "fldZZ%d" % i for i, (key, _f) in enumerate(found)}
    back = {v: uses[k]["target"] for k, v in stand_in.items()}
    natives = {}

    def resolve(uid):
        target = back[uid]
        if target["kind"] == "custom":
            return fieldmap.bare(target["name"])
        natives[_NATIVE % target["ref"]] = target["ref"]
        return _NATIVE % target["ref"]
    result = calcxlate.translate(calcparse.unparse(tree, lambda n: "{%s}" % stand_in[n[1]]), resolve)
    if result.status != "TRANSLATABLE":
        return dict(out, outcome=3, reason="No known conversion: %s" % result.reason)
    text = result.expression
    for mark, name in sorted(natives.items()):
        text = text.replace("{%s%s}" % (calcxlate.REF_PREFIX, mark), "{%s}" % name)
    warnings = [w for w in result.warnings if "ZZNATIVE_" not in w]
    return dict(out, outcome=1, workfront=text, reason="", rules=_rules(tree, uses), warnings=warnings)


def report_rows(conn, definition):
    """Every calculated source field of the definition, sorted by name."""
    if not definition["source_id"]:
        return []
    fields = sources.get_fields(conn, definition["source_id"])
    by_ref = {t["ref"]: t for t in targets.of_definition(conn, definition)}
    mapping = {uid: {"ref": m["target_ref"], "target": by_ref.get(m["target_ref"]), "discard": bool(m["discard"])}
               for uid, m in fieldmap.stored(conn, definition["definition_id"]).items()}
    decided = {r["source_uid"]: r for r in core.rows(conn, "SELECT * FROM calc_dispositions WHERE definition_id=?", (definition["definition_id"],))}
    out = []
    for f in fields:
        if f["field_class"] != "calculated":
            continue
        row = evaluate(f, fields, mapping)
        m = mapping.get(f["source_uid"]) or {}
        stored = m.get("target") if not m.get("discard") else None
        row["stored_as_value"] = stored
        row["stored_statement"] = "The user decided to store the computed value in %s and not to rerun the calculation." % where(stored) if stored else None
        d = decided.get(f["source_uid"]) or {}
        row["decision"], row["note"] = d.get("disposition") or "", d.get("note") or ""
        out.append(row)
    out.sort(key=lambda r: (r["name"], r["source_uid"]))
    return out


def counts_of(rows):
    return {"total": len(rows), "outcomes": {n: sum(1 for r in rows if r["outcome"] == n) for n in OUTCOMES},
            "decisions": {k or "undecided": sum(1 for r in rows if r["decision"] == k) for k in DECISIONS},
            "stored_as_value": sum(1 for r in rows if r["stored_as_value"])}


def state(conn, definition):
    rows = report_rows(conn, definition)
    return {"definition": dict(definition, problems=definitions.blockers(conn, definition)), "rows": rows, "counts": counts_of(rows), "outcomes": OUTCOMES,
            "decisions": DECISIONS, "steps": STEPS, "restated": RESTATED, "no_calculation": NO_CALCULATION, "conversions": known_conversions()}


def _definition(conn, source):
    return definitions.get(conn, core.need_int(source, "definition_id", "Definition"))


def api_state(q):
    with core.db() as conn:
        return state(conn, _definition(conn, q))


def api_apply(body):
    incoming = body.get("decisions")
    if not isinstance(incoming, list):
        raise AppError("There is nothing to apply.")
    with core.write_lock(), core.db() as conn:
        definition = _definition(conn, body)
        did = definition["definition_id"]
        known = {r["source_uid"] for r in report_rows(conn, definition)}
        for d in incoming:
            uid, choice, note = d.get("source_uid"), str(d.get("decision") or ""), str(d.get("note") or "").strip()
            if uid not in known:
                raise AppError("A decision names a field that is not a calculated field of this source. Reload the page.")
            if choice not in DECISIONS:
                raise AppError("A decision is Abandon, Recreate in Workfront or undecided.")
            if len(note) > NOTE_LIMIT:
                raise AppError("A note takes at most %d characters." % NOTE_LIMIT)
            conn.execute("DELETE FROM calc_dispositions WHERE definition_id=? AND source_uid=?", (did, uid))
            if choice or note:
                conn.execute("INSERT INTO calc_dispositions(definition_id, source_uid, disposition, note, updated_at) VALUES (?,?,?,?,?)", (did, uid, choice, note or None, core.utc_now()))
        return dict(state(conn, definition), applied=len(incoming))


# --------------------------------------------------------------------------
# The report: CSV and HTML from the same rows
# --------------------------------------------------------------------------
def not_mapped(reason):
    """The report's words for a field without a target: "not mapped", with the reason when it is another one."""
    return "not mapped" if reason == "is not mapped" else "not mapped (it %s)" % reason


def csv_rows(rows, date):
    out = []
    for r in rows:
        used = "; ".join("%s (%s)" % (u["name"], u["source_uid"]) for u in r["fields_used"])
        mapped_to = "; ".join("%s: %s" % (u["name"], where(u["target"]) if u["target"] else not_mapped(u["reason"])) for u in r["fields_used"])
        out.append([r["source_uid"], r["name"], r["airtable"] or NO_CALCULATION, OUTCOMES[r["outcome"]], r["workfront"] or "", used, mapped_to,
                    where(r["stored_as_value"]) if r["stored_as_value"] else "", r["reason"], DECISIONS[r["decision"]], r["note"], date])
    return out


STYLE = ("body{font-family:Segoe UI,Arial,sans-serif;color:#1d2330;max-width:960px;margin:24px auto;padding:0 16px;line-height:1.45}"
         "h1{font-size:22px}h2{font-size:17px;margin-top:28px;border-bottom:1px solid #ccd;padding-bottom:3px}h3{font-size:15px;margin:0 0 6px}"
         "table{border-collapse:collapse;width:100%;font-size:13px}th,td{border:1px solid #ccd;padding:4px 8px;text-align:left;vertical-align:top;overflow-wrap:anywhere}"
         "pre{background:#f4f5f8;border:1px solid #dde;padding:8px;white-space:pre-wrap;overflow-wrap:anywhere;font-size:13px}"
         ".block{border:1px solid #ccd;border-radius:6px;padding:12px 14px;margin:12px 0}.stored{background:#eaf1ff;padding:6px 8px}")


def _e(text):
    return html.escape(str(text), quote=True)


def _table(headings, rows):
    if not rows:
        return "<p>None.</p>"
    head = "".join("<th>%s</th>" % _e(h) for h in headings)
    body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % _e(c) for c in row) for row in rows)
    return "<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>" % (head, body)


def html_report(definition, source, rows, unsupported, date):
    """One self-contained file: inline styling, no script, nothing loaded from outside, nothing collapsed."""
    counts = counts_of(rows)
    out = ["<!DOCTYPE html>", '<html lang="en"><head><meta charset="utf-8"><title>Calculated fields: %s</title><style>%s</style></head><body>' % (_e(definition["name"]), STYLE),
           "<h1>Calculated fields: %s</h1>" % _e(definition["name"])]
    out.append(_table(["Item", "Value"], [["Object type", definition["obj_code"]], ["Source file", source["file_path"].replace("\\", "/").rsplit("/", 1)[-1] if source else "none"],
                                          ["File fingerprint (SHA-256)", source["sha256"] if source else ""], ["Mapping version", definition["mapping_version"]], ["Report date (UTC)", date]]))
    out.append("<h2>Counts</h2>")
    out.append(_table(["Count", "Fields"], [["Calculated source fields", counts["total"]]] + [[OUTCOMES[n], counts["outcomes"][n]] for n in sorted(OUTCOMES)]
                      + [["Decision: " + DECISIONS[k], counts["decisions"][k or "undecided"]] for k in DECISIONS] + [["Stored as a plain value", counts["stored_as_value"]]]))
    out.append("<p>%s</p><h2>Calculated source fields</h2>" % _e(STEPS))
    for r in rows:
        out.append('<div class="block"><h3>%s</h3><p>Field ID: %s</p><p>Airtable calculation, as the schema gives it:</p><pre>%s</pre>' % (_e(r["name"]), _e(r["source_uid"]), _e(r["airtable"] or NO_CALCULATION)))
        if r["reading_aid"]:
            out.append("<p>Reading aid (the same text with field names filled in):</p><pre>%s</pre>" % _e(r["reading_aid"]))
        out.append("<p><b>Outcome:</b> %s. %s</p>" % (_e(OUTCOMES[r["outcome"]]), _e(r["reason"])))
        if r["workfront"]:
            out.append("<p>Workfront calculation:</p><pre>%s</pre><p>%s</p><ul>%s</ul>" % (_e(r["workfront"]), _e(RESTATED), "".join("<li>%s</li>" % _e(x) for x in r["rules"] + r["warnings"])))
        out.append("<p>Fields used:</p>" + _table(["Source field", "Mapped to"], [[u["name"], where(u["target"]) if u["target"] else "it %s" % u["reason"]] for u in r["fields_used"]]))
        if r["stored_statement"]:
            out.append('<p class="stored">%s</p>' % _e(r["stored_statement"]))
        out.append("<p><b>Decision:</b> %s%s</p></div>" % (_e(DECISIONS[r["decision"]]), "<br><b>Note:</b> %s" % _e(r["note"]) if r["note"] else ""))
    if not rows:
        out.append("<p>The source has no calculated fields.</p>")
    out.append("<h2>Source fields that are not supported (not loaded)</h2>")
    out.append(_table(["Source field", "Field ID", "Type", "Looks up", "Reason"], [[f["name"], f["source_uid"], f["type_words"], f["looks_up"], f["unsupported_reason"]] for f in unsupported]))
    out.append("</body></html>")
    return "\n".join(out) + "\n"


def build_report(conn, definition, bom=False, date=None):
    """(csv bytes, html bytes) of the current state."""
    date = date or core.utc_today()
    rows = report_rows(conn, definition)
    source = sources.get_source(conn, definition["source_id"]) if definition["source_id"] else None
    fields = sources.get_fields(conn, definition["source_id"]) if definition["source_id"] else []
    unsupported = [f for f in fields if f["field_class"] == "unsupported"]
    text = core.csv_text(REPORT_COLUMNS, csv_rows(rows, date), bom=bom)
    return text.encode("utf-8"), html_report(definition, source, rows, unsupported, date).encode("utf-8")


def api_report(body):
    with core.db() as conn:
        definition = _definition(conn, body)
        sheet, page = build_report(conn, definition, bool(body.get("bom")))
    stem = "calculated_fields_%s_%s" % (core.safe_stem(definition["name"]), core.stamp())
    return {"csv": core.write_export(stem + ".csv", sheet), "html": core.write_export(stem + ".html", page)}


GET_ROUTES = {"/api/calc": api_state}
POST_ROUTES = {"/api/calc/apply": api_apply, "/api/calc/report": api_report}

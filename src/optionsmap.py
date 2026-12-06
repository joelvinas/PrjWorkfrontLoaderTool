"""The /options-mapping page: the source values the fixed rules could not resolve against a select field's options, each listed once, for the user to give a destination
option, on screen or by file. The stored mappings (option_value_map) are the one approved place where source values are kept: call-outs only, and removed only after the
user confirms. Nothing here is suggested, ranked or sent to Workfront. Standard library only."""
import json

import converters as cv
import core
import definitions
import engine
import sources
import targets
from core import AppError

COLUMNS = ["source_uid", "source_field_name", "target_parameter_id", "target_field_name", "target_field_label", "source_value", "spellings", "records", "records_pct",
           "status", "option_id", "option_name"]
STATUS_WORDS = {"unresolved": "unresolved", "mapped": "mapped", "unused": "unused", "automatic": "now resolves automatically", "gone": "option no longer exists"}
FLAGGED = ("unused", "automatic", "gone")


def percent(n, total):
    if not n:
        return "0.00%"
    p = n * 100.0 / total if total else 0.0
    return "<0.01%" if p < 0.01 else "%.2f%%" % p


class Group(object):
    """Every spelling of one value of one field."""

    def __init__(self, order):
        self.order, self.records, self.spellings = order, set(), {}

    def add(self, piece, record):
        s = self.spellings.get(piece)
        if s is None:
            s = self.spellings[piece] = {"records": set(), "order": len(self.spellings)}
        s["records"].add(record)
        self.records.add(record)

    def shown(self):
        """The most frequent trimmed spelling; ties by first appearance."""
        counts, first = {}, {}
        for piece, s in self.spellings.items():
            t = cv.trim(piece)
            counts.setdefault(t, set()).update(s["records"])
            first[t] = min(first.get(t, s["order"]), s["order"])
        return min(counts, key=lambda t: (-len(counts[t]), first[t]))

    def listing(self, total):
        out = [{"spelling": p, "records": len(s["records"]), "pct": percent(len(s["records"]), total), "order": s["order"]} for p, s in self.spellings.items()]
        out.sort(key=lambda x: (-x["records"], x["order"]))
        return out


def collect(field, records):
    """({key: Group} of every value, {key: Group} of the spellings the standard rule cannot resolve, {key: reason}, {(spelling, option name, how): set of records})."""
    cs = field["case_sensitive"]
    every, open_, reasons, automatic = {}, {}, {}, {}
    for n, record in enumerate(records):
        value = record.value(field)
        if cv.is_blank(value):
            continue
        pieces, problem = engine.pieces_of(field, value)
        if problem == "multiple_values":
            continue                          # several values for a single choice: a validation problem, not an option to map
        for piece in pieces:
            key = cv.norm_key(piece, cs)
            if key not in every:
                every[key] = Group(len(every))
            every[key].add(piece, n)
            option, how = cv.match_option(piece, field["options"], cs)
            if option is None:
                if key not in open_:
                    open_[key] = Group(every[key].order)
                    reasons[key] = how
                open_[key].add(piece, n)
            else:
                automatic.setdefault((key, piece, option["name"], how), set()).add(n)
    return every, open_, reasons, automatic


def analyze(field, records, total):
    """One section of the page."""
    t = field["target"]
    section = {"target_ref": field["ref"], "source_uid": field["row"]["source_uid"], "source_name": field["row"]["name"], "name": t["name"], "label": t["label"],
               "data_type": t["data_type"], "display_type": t["display_type"], "case_sensitive": field["case_sensitive"], "options": field["options"],
               "options_at": field["options_at"], "error": field.get("options_error"), "rows": [], "automatic": [], "counts": None}
    if field["options"] is None:
        section["error"] = section["error"] or "The field's options are not on disk."
        return section
    every, open_, reasons, automatic = collect(field, records)
    cs = field["case_sensitive"]
    names = {o["option_id"]: o["name"] for o in field["options"]}
    covered = set()
    for r in field["stored_rows"]:
        key = cv.norm_key(r["source_value_display"], cs)
        group = every.get(key)
        if r["option_id"] not in names:
            status = "gone"
        elif group is None:
            status = "unused"
        elif key not in open_:
            status = "automatic"
        else:
            status = "mapped"
        conflict = len(field["stored"].get(key, ())) > 1
        if conflict and status == "mapped":
            status = "unresolved"
        covered.add(key)
        section["rows"].append({"value": r["source_value_display"], "status": status, "reason": "conflict_stored" if conflict else None,
                                "records": len(group.records) if group else 0, "spellings": group.listing(total) if group else [], "option_id": r["option_id"],
                                "option_name": names.get(r["option_id"]), "stored": True, "_records": group.records if group else set()})
    for key, group in open_.items():
        if key in covered:
            continue
        section["rows"].append({"value": group.shown(), "status": "unresolved", "reason": reasons[key], "records": len(group.records), "spellings": group.listing(total),
                                "option_id": "", "option_name": None, "stored": False, "_records": group.records})
    section["rows"].sort(key=lambda r: (-r["records"], r["value"]))
    for (key, piece, name, how), found in automatic.items():
        if key not in covered:
            section["automatic"].append({"spelling": piece, "option": name, "how": how, "records": len(found), "pct": percent(len(found), total)})
    section["automatic"].sort(key=lambda a: (-a["records"], a["spelling"], a["option"]))
    unresolved, affected = 0, set()
    for r in section["rows"]:
        open_records = r.pop("_records")
        r["pct"] = percent(r["records"], total)
        r["reason_words"] = cv.UNRESOLVED_WORDS.get(r["reason"])
        r["status_words"] = STATUS_WORDS[r["status"]]
        r["flagged"] = r["stored"] and r["status"] in FLAGGED
        if r["status"] == "unresolved" or (r["status"] == "gone" and r["records"]):
            unresolved += 1
            affected |= open_records
    section["counts"] = {"distinct": len(every), "automatic": sum(1 for k in every if k not in open_ and k not in covered),
                         "mapped": sum(1 for r in section["rows"] if r["status"] == "mapped"), "unresolved": unresolved,
                         "flagged": sum(1 for r in section["rows"] if r["flagged"]), "records_affected": len(affected), "records_affected_pct": percent(len(affected), total)}
    return section


def check(definition_id):
    """The whole page's data: reads the file into staging, analyzes, and lets the staging table go."""
    plan = engine.build(definition_id)
    chosen = plan.select_fields()
    with sources.open_staging(plan.source, plan.source_fields) as stage:
        records, total = engine.read(plan, stage)
    sections = [analyze(f, records, total) for f in chosen]
    return plan, {"definition": dict(plan.definition, problems=[]), "total": total, "selected": len(records), "fields": sections, "pulled": plan.pulled,
                  "file": plan.source["file_path"], "sha256": plan.source["sha256"]}


def api_state(q):
    did = core.need_int(q, "definition_id", "Definition")
    _plan, out = check(did)
    with core.db() as conn:
        out["definition"] = dict(definitions.get(conn, did), problems=definitions.blockers(conn, definitions.get(conn, did)))
    return out


# --------------------------------------------------------------------------
# Apply and remove
# --------------------------------------------------------------------------
def _drop(conn, definition_id, ref, key, case_sensitive):
    for r in core.rows(conn, "SELECT option_map_id, source_value_key, source_value_display FROM option_value_map WHERE definition_id=? AND target_ref=?", (definition_id, ref)):
        if r["source_value_key"] == key or cv.norm_key(r["source_value_display"], case_sensitive) == key:
            conn.execute("DELETE FROM option_value_map WHERE option_map_id=?", (r["option_map_id"],))


def _store(conn, definition_id, ref, key, display, option_id, created=None):
    now = core.utc_now()
    conn.execute("INSERT INTO option_value_map(definition_id, target_ref, source_value_key, source_value_display, option_id, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                 (definition_id, ref, key, display, option_id, created or now, now))


def api_apply(body):
    did = core.need_int(body, "definition_id", "Definition")
    case = body.get("case_sensitive") or {}
    wanted = body.get("changes") or []
    if not case and not wanted:
        raise AppError("There is nothing to apply.")
    plan = engine.build(did)
    selectable = {f["ref"] for f in plan.select_fields()}
    if any(ref not in selectable for ref in case):
        raise AppError("A setting names a field that is not a mapped choice field. Reload the page.")
    with core.write_lock(), core.db() as conn:
        for ref, value in sorted(case.items()):
            engine.set_case_sensitive(conn, did, ref, bool(value))
    added = changed = cleared = 0
    if wanted:
        plan, page = check(did)
        sections = {s["target_ref"]: s for s in page["fields"]}
        with core.write_lock(), core.db() as conn:
            for c in wanted:
                section = sections.get(c.get("target_ref"))
                if not section or section["options"] is None:
                    raise AppError("A change names a field that is not a mapped choice field with options. Reload the page.")
                cs = section["case_sensitive"]
                key = cv.norm_key(str(c.get("source_value") or ""), cs)
                row = next((r for r in section["rows"] if cv.norm_key(r["value"], cs) == key), None)
                if row is None:
                    raise AppError("A value to map is not an unresolved value of %s any more. Reload the page." % section["name"])
                option_id = str(c.get("option_id") or "")
                if option_id and option_id not in {o["option_id"] for o in section["options"]}:
                    raise AppError("The chosen option is not an option of %s. Refresh its options." % section["name"])
                had = row["stored"]
                _drop(conn, did, section["target_ref"], key, cs)
                if option_id:
                    _store(conn, did, section["target_ref"], key, row["value"], option_id)
                    changed, added = changed + (1 if had else 0), added + (0 if had else 1)
                elif had:
                    cleared += 1
    return dict(api_state({"definition_id": did}), applied={"added": added, "changed": changed, "cleared": cleared, "settings": len(case)})


def api_remove(body):
    """Remove stored mappings: the flagged ones, one value, or all of one field. Counted first; removed only with confirm."""
    did = core.need_int(body, "definition_id", "Definition")
    mode = body.get("mode")
    if mode not in ("flagged", "one", "field"):
        raise AppError("Choose what to remove.")
    _plan, page = check(did)
    doomed = []
    for s in page["fields"]:
        if body.get("target_ref") and s["target_ref"] != body["target_ref"]:
            continue
        for r in s["rows"]:
            if not r["stored"]:
                continue
            if mode == "field" or (mode == "flagged" and r["flagged"]) or (mode == "one" and r["value"] == body.get("source_value")):
                doomed.append((s["target_ref"], r["value"]))
    if mode in ("one", "field") and not body.get("target_ref"):
        raise AppError("Name the field.")
    if body.get("confirm") is not True:
        return {"needs_confirm": True, "count": len(doomed)}
    with core.write_lock(), core.db() as conn:
        for ref, value in doomed:
            conn.execute("DELETE FROM option_value_map WHERE definition_id=? AND target_ref=? AND source_value_display=?", (did, ref, value))
    return dict(api_state({"definition_id": did}), removed=len(doomed))


# --------------------------------------------------------------------------
# Download and upload
# --------------------------------------------------------------------------
def download_rows(page):
    out = []
    for s in page["fields"]:
        for r in s["rows"]:
            mapped = r["option_id"] if r["stored"] else ""
            out.append([s["source_uid"], s["source_name"], s["target_ref"], s["name"], s["label"], r["value"],
                        "; ".join("%s (%d)" % (x["spelling"], x["records"]) for x in r["spellings"]), r["records"], r["pct"], r["status_words"], mapped, r["option_name"] or ""])
    return out


def api_download(body):
    did = core.need_int(body, "definition_id", "Definition")
    plan, page = check(did)
    lines = download_rows(page)
    stem = "option_mappings_%s_%s" % (core.safe_stem(plan.definition["name"]), core.stamp())
    if body.get("format") == "json":
        data = json.dumps({"definition": plan.definition["name"], "rows": [dict(zip(COLUMNS, r)) for r in lines]}, ensure_ascii=False, indent=1).encode("utf-8")
        return dict(core.write_export(stem + ".json", data), rows=len(lines))
    return dict(core.write_export(stem + ".csv", core.csv_text(COLUMNS, lines, bom=bool(body.get("bom"))).encode("utf-8")), rows=len(lines))


def parse_upload(text):
    """The rows of an option mapping file. An empty file, or only a header, is no rows."""
    body = (text or "").lstrip(core.BOM)
    if not body.strip():
        return []
    if body.lstrip().startswith(("{", "[")):
        try:
            doc = json.loads(body)
        except ValueError:
            raise AppError("The file is not valid JSON.")
        found = doc.get("rows") if isinstance(doc, dict) else doc
        if not isinstance(found, list) or not all(isinstance(r, dict) and "source_value" in r for r in found):
            raise AppError('A JSON option mapping is a list of rows with a source_value, or an object with such a "rows" list.')
        return [{k: "" if v is None else str(v) for k, v in r.items()} for r in found]
    header, rows = core.read_csv_dicts(body)
    if "source_value" not in header or not ({"target_parameter_id", "source_uid"} & set(header)) or not ({"option_id", "option_name"} & set(header)):
        raise AppError("That file is not an option mapping: it needs source_value, target_parameter_id or source_uid, and option_id or option_name (as in the download).")
    return rows


def read_upload(plan, records):
    """(accepted [(ref, key, display, option_id)], rejected [{row, value, reason}], rows skipped for a blank option)."""
    fields = {f["ref"]: f for f in plan.select_fields()}
    by_source = {f["row"]["source_uid"]: f for f in plan.select_fields()}
    accepted, rejected, skipped = [], [], 0
    for n, row in enumerate(records, 2):
        pid, uid = (row.get("target_parameter_id") or "").strip(), (row.get("source_uid") or "").strip()
        value = row.get("source_value") or ""
        option_id, option_name = (row.get("option_id") or "").strip(), row.get("option_name") or ""
        reject = lambda reason, n=n, value=value: rejected.append({"row": n, "value": value, "reason": reason})
        if not option_id and not option_name.strip():
            skipped += 1
            continue
        field = fields.get(pid) if pid else by_source.get(uid)
        if field is None:
            reject("the field is not a mapped choice field of this definition")
            continue
        if field["options"] is None:
            reject("the field's options are not on disk")
            continue
        if not cv.trim(value):
            reject("the source value is empty")
            continue
        if option_id:
            if option_id not in {o["option_id"] for o in field["options"]}:
                reject("the option is not an option of the field: add it in Workfront and refresh options, or correct the file")
                continue
        else:
            option, _how = cv.match_option(option_name, field["options"], field["case_sensitive"])
            if option is None:
                reject("the option name does not match exactly one option of the field: add it in Workfront and refresh options, or correct the file")
                continue
            option_id = option["option_id"]
        if cv.match_option(value, field["options"], field["case_sensitive"])[0] is not None:
            reject("not a conflict: this value resolves automatically, and only what cannot be resolved is stored")
            continue
        accepted.append({"row": n, "ref": field["ref"], "key": cv.norm_key(value, field["case_sensitive"]), "display": cv.trim(value), "option_id": option_id, "value": value})
    seen = {}
    for a in accepted:
        seen.setdefault((a["ref"], a["key"]), []).append(a)
    doubled = {a["row"] for items in seen.values() if len(items) > 1 for a in items}
    rejected += [{"row": a["row"], "value": a["value"], "reason": "two rows for the same value in one field"} for a in accepted if a["row"] in doubled]
    rejected.sort(key=lambda r: r["row"])
    return [a for a in accepted if a["row"] not in doubled], rejected, skipped


def api_upload(body):
    did = core.need_int(body, "definition_id", "Definition")
    records = parse_upload(body.get("text"))
    plan = engine.build(did)
    accepted, rejected, skipped = read_upload(plan, records)
    with core.write_lock(), core.db() as conn:
        have = {(r["target_ref"], r["source_value_key"]): r for r in core.rows(conn, "SELECT * FROM option_value_map WHERE definition_id=?", (did,))}
        new = {(a["ref"], a["key"]): a for a in accepted}
        summary = {"rows": len(records), "empty": not records, "skipped": skipped, "rejected": rejected, "stored": len(have),
                   "added": sum(1 for k in new if k not in have), "changed": sum(1 for k, a in new.items() if k in have and have[k]["option_id"] != a["option_id"]),
                   "removed": sum(1 for k in have if k not in new)}
        if body.get("confirm") is not True:
            return dict(summary, needs_confirm=True)
        conn.execute("DELETE FROM option_value_map WHERE definition_id=?", (did,))
        for k, a in sorted(new.items()):
            _store(conn, did, a["ref"], a["key"], a["display"], a["option_id"], have[k]["created_at"] if k in have else None)
    return dict(summary, applied=True)


GET_ROUTES = {"/api/options-map": api_state}
POST_ROUTES = {"/api/options-map/apply": api_apply, "/api/options-map/remove": api_remove, "/api/options-map/download": api_download, "/api/options-map/upload": api_upload}

"""The reconciliation list: the objects of a definition's type that Workfront holds, cross-checked against the crosswalk. It is how a create whose answer was lost is
found again. Read-only calls; nothing is created, changed or deleted. A stray is matched to a source record only by the source key the load itself wrote into a custom
field, never by its name. The list is held in memory, not in the database. Standard library only."""
import threading

import core
import crosswalk
import definitions
import fieldmap
import refdata
import relationship
import sources
import workfront as wf
from core import AppError

FIELDS = "ID,name,entryDate,lastUpdateDate"
SCOPE_FIELD = {"PORT": "portfolioID", "PRGM": "programID", "PROJ": "projectID"}
LIST_COLUMNS = ["obj_code", "obj_id", "name", "date", "date_kind", "within", "state", "source_key"]
STATE_WORDS = {"known": "In the crosswalk", "matched": "Not in the crosswalk; carries a source key of this source", "unknown": "Not in the crosswalk"}

_lock = threading.Lock()
_last = {}                                    # definition_id -> the last list; names and IDs, in memory only


def parent_ids(conn, definition, environment, source_table):
    """{(parent type, Workfront ID)} this definition puts records under, as far as the database knows."""
    mode = definition["parent_mode"] or ""
    if mode == "fixed" and definition["parent_obj_id"]:
        return {(definition["parent_obj_type"], definition["parent_obj_id"])}
    out = set()
    if mode == "file" and definition["relationship_file_path"]:
        try:
            rows = relationship.read_file(core.resolve_path(definition["relationship_file_path"]), definition["obj_code"])[0]
        except (AppError, OSError):
            raise AppError("The relationship file cannot be read, so the parents to look under are not known. Fix it on the Definition page.", 409)
        for r in rows:
            if r["child_table_id"] != source_table:
                continue
            found = crosswalk.find(conn, environment, r["parent_table_id"], r["parent_record_id"], r["parent_object_type"])
            if found and found["obj_id"]:
                out.add((r["parent_object_type"], found["obj_id"]))
            elif r["parent_object_type"] == "PORT":
                out.add(("PORT", r["parent_record_id"]))
    return out


def scopes_of(conn, definition, environment, source_table):
    """[(words, search filter)]: where to look. Programs are always listed portfolio by portfolio."""
    code = definition["obj_code"]
    if code == "PRGM":
        found = [("portfolio " + p["name"], {"portfolioID": p["obj_id"]}) for p in refdata.parent_list(conn, "PORT")["items"]]
        if not found:
            raise AppError("No portfolio is cached. Refresh the list on the Portfolios page.", 409)
        return found, set()
    parents = parent_ids(conn, definition, environment, source_table)
    scopes = [("%s %s" % (kind, obj_id), {SCOPE_FIELD[kind]: obj_id}) for kind, obj_id in sorted(parents) if kind in SCOPE_FIELD]
    tasks = {obj_id for kind, obj_id in parents if kind == "TASK"}
    if not scopes and not tasks:
        if code != "PROJ":
            raise AppError("No parent of this definition is known yet, so there is no project to look in.", 409)
        scopes = [("all projects", {})]
    return scopes, tasks


def key_field(conn, definition):
    """The DE name of the custom field the source key is mapped to, or None."""
    for m in fieldmap.mapped(conn, definition):
        if m["source"]["source_uid"] == fieldmap.KEY_UID and m["target"] and m["target"]["kind"] == "custom":
            return m["target"]["name"]
    return None


def source_keys(definition_id):
    with core.db() as conn:
        definition = definitions.get(conn, definition_id)
        source = sources.get_source(conn, definition["source_id"])
        fields = sources.get_fields(conn, source["source_id"])
    with sources.open_staging(source, fields) as stage:
        keys = {definitions.source_key(definition, source, stage, rid, values) for rid, values in stage.records()}
    return source, keys - {None}


def when_of(obj):
    if obj.get("entryDate"):
        return obj["entryDate"], "entry date"
    return obj.get("lastUpdateDate") or "", "last update date" if obj.get("lastUpdateDate") else ""


def build(definition_id):
    cfg, _problem = core.load_config()
    environment = core.workfront_host(cfg)
    if not (environment and cfg["workfront"]["api_key"]):
        raise AppError("Workfront is not configured: set workfront.base_url and workfront.api_key in config.json.", 409)
    notes, keys, source_table = [], set(), None
    with core.db() as conn:
        definition = definitions.get(conn, definition_id)
        if not definition["source_id"]:
            raise AppError("The definition has no source.", 409)
        source = sources.get_source(conn, definition["source_id"])
        source_table = crosswalk.source_table_of(source)
        scopes, parent_tasks = scopes_of(conn, definition, environment, source_table)
        field = key_field(conn, definition)
    if field:
        try:
            _source, keys = source_keys(definition_id)
        except AppError as e:
            notes.append("Strays cannot be matched by their source key: %s" % e.message)
    else:
        notes.append("The source key is not mapped to a custom field in this definition, so a stray cannot be matched to a source record.")
    code = definition["obj_code"]
    projects = set()
    for obj_id in sorted(parent_tasks):
        found = wf.get("TASK", obj_id, "reconcile", fields="ID,projectID")
        if found and found.get("projectID"):
            projects.add(found["projectID"])
    looked = {f.get("projectID") for _w, f in scopes}
    scopes += [("PROJ " + p, {"projectID": p}) for p in sorted(projects - looked)]
    fields = FIELDS + (",parameterValues" if field else "")
    seen = {}
    for words, query in scopes:
        for obj in wf.search(code, "reconcile", fields, query):
            seen.setdefault(str(obj.get("ID")), (obj, words))
    with core.db() as conn:
        rows_here = core.rows(conn, "SELECT * FROM crosswalk WHERE environment=? AND obj_code=? ORDER BY source_table, source_key", (environment, code))
    known = {r["obj_id"]: r for r in rows_here if r["obj_id"]}
    objects = []
    for obj_id, (obj, words) in seen.items():
        date, kind = when_of(obj)
        row = known.get(obj_id)
        carried = (obj.get("parameterValues") or {}).get(field) if field else None
        if row:
            state, key = "known", row["source_key"]
        elif isinstance(carried, str) and carried in keys:
            state, key = "matched", carried
        else:
            state, key = "unknown", ""
        objects.append({"obj_code": code, "obj_id": obj_id, "name": str(obj.get("name") or ""), "date": date, "date_kind": kind, "within": words, "state": state,
                        "source_key": key, "has_row": bool(key) and any(r["source_table"] == source_table and crosswalk.is_present({r["source_key"]}, key) for r in rows_here)})
    objects.sort(key=lambda o: (o["state"] == "known", o["date"], o["obj_id"]))
    unlisted = [{"source_table": r["source_table"], "source_key": r["source_key"], "obj_id": r["obj_id"], "status": r["status"]}
                for r in rows_here if r["source_table"] == source_table and r["obj_id"] not in seen]
    result = {"definition_id": definition_id, "name": definition["name"], "obj_code": code, "environment": environment, "source_table": source_table,
              "looked_in": [w for w, _f in scopes], "objects": objects, "unlisted": unlisted, "notes": notes, "key_field": field, "words": STATE_WORDS,
              "listed_at": core.utc_now(), "counts": {k: sum(1 for o in objects if o["state"] == k) for k in STATE_WORDS}}
    with _lock:
        _last[definition_id] = result
    return result


def api_list(body):
    return build(core.need_int(body, "definition_id", "Definition"))


def upload_rows(result):
    """Matched strays as crosswalk upload rows, for a person to look at and upload. A source record found on more than one stray is left out: someone must choose."""
    matched = [o for o in result["objects"] if o["state"] == "matched" and not o["has_row"]]
    counts = {}
    for o in matched:
        counts[o["source_key"]] = counts.get(o["source_key"], 0) + 1
    return [[result["source_table"], o["source_key"], o["obj_code"], o["obj_id"], "partial", result["environment"], "found by the reconciliation list"]
            for o in matched if counts[o["source_key"]] == 1]


def api_download(body):
    did = core.need_int(body, "definition_id", "Definition")
    with _lock:
        result = _last.get(did)
    cfg, _problem = core.load_config()
    if not result or result["environment"] != core.workfront_host(cfg):
        raise AppError("Make the list first.", 409)
    stem = "%s_%s" % (core.safe_stem(result["name"]), core.stamp())
    if body.get("which") == "upload":
        header, lines, stem = crosswalk.TEMPLATE_COLUMNS, upload_rows(result), "reconciliation_upload_" + stem
        if not lines:
            raise AppError("No stray is matched to exactly one source record, so there is nothing to put in an upload file.", 409)
    else:
        header, lines, stem = LIST_COLUMNS, [[o[c] for c in LIST_COLUMNS] for o in result["objects"]], "reconciliation_" + stem
    text = core.csv_text(header, lines, bom=bool(body.get("bom")), quote_all=True)
    return dict(core.write_export(stem + ".csv", text.encode("utf-8")), rows=len(lines))


POST_ROUTES = {"/api/reconcile": api_list, "/api/reconcile/download": api_download}

"""The /source page: choosing a data file, its SHA-256 fingerprint and change detection, loading and editing its schema. The data file is only ever read: never copied,
changed or deleted, and only its path and fingerprint are stored. Standard library only."""
import json
import os

import core
import datafiles
import schema
import staging
from core import AppError

CHANGED = "File changed since the schema was loaded"


def list_files():
    """The CSV and JSON files in data_input/, newest first (ties by name)."""
    folder = core.data_dir()
    out = []
    if os.path.isdir(folder):
        for name in os.listdir(folder):
            path = os.path.join(folder, name)
            if os.path.isfile(path) and os.path.splitext(name)[1].lower() in (".csv", ".json"):
                facts = core.file_facts(path)
                out.append(dict(facts, name=name, path=path))
    out.sort(key=lambda f: f["name"])
    out.sort(key=lambda f: f["modified_at"], reverse=True)
    return out


def get_source(conn, source_id):
    s = core.one(conn, "SELECT * FROM source_tables WHERE source_id=?", (source_id,))
    if not s:
        raise AppError("That source does not exist.", 404)
    return s


def get_fields(conn, source_id):
    found = core.rows(conn, "SELECT * FROM source_fields WHERE source_id=? ORDER BY position, source_uid", (source_id,))
    for f in found:
        f["referenced"] = json.loads(f.pop("referenced_uids_json") or "[]")
        f["looks_up"] = schema.lookup_words(f)
        f["type_words"] = schema.TYPE_WORDS.get(f["type"], f["type"])
    return found


def file_status(source):
    """{"state": "same" | "changed" | "missing", ...}. The hash is compared, not the date: a re-saved identical file is the same file."""
    path = source["file_path"]
    base = {"sha256": source["sha256"], "size": source["file_size"], "modified_at": source["modified_at"], "baseline_at": source["baseline_at"]}
    if not os.path.isfile(path):
        return {"state": "missing", "message": "The file is missing: %s" % path, "baseline": base}
    st = os.stat(path)
    now = core.file_facts(path)
    if now["sha256"] == source["sha256"]:
        return {"state": "same", "message": "", "baseline": base}
    return {"state": "changed", "message": CHANGED, "baseline": base, "current": {"sha256": now["sha256"], "size": st.st_size, "modified_at": now["modified_at"]}}


def require_current_file(source):
    """Checks and runs call this first: a changed or missing file blocks them."""
    status = file_status(source)
    if status["state"] == "changed":
        raise AppError(CHANGED + ". Open the Source page and accept the change or choose a different file.", 409, {"file_changed": True, "source_id": source["source_id"]})
    if status["state"] == "missing":
        raise AppError(status["message"] + ". Open the Source page and choose the file again.", 409, {"file_changed": True, "source_id": source["source_id"]})


def open_staging(source, fields):
    """The staging table for a source whose file matches its baseline. Use as a context manager; it drops the table on the way out."""
    require_current_file(source)
    file_backed, limit = staging.settings()
    return staging.Staging(source["file_path"], source["table_id"], fields, source["label"], file_backed, limit)


def _insert_fields(conn, source_id, fields):
    conn.executemany(
        "INSERT INTO source_fields(source_id, source_uid, name, type, position, discard, loadable, type_rule, field_class, source_type_raw, source_expression,"
        " referenced_uids_json, lookup_link_field, lookup_table, lookup_field, rollup_function, unsupported_reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [(source_id, f["source_uid"], f["name"], f["type"], i, f.get("discard", 0), 0 if f["field_class"] == "unsupported" else 1, f["type_rule"], f["field_class"],
          f["source_type_raw"], f["source_expression"], json.dumps(f["referenced"]), f["lookup_link_field"], f["lookup_table"], f["lookup_field"], f["rollup_function"],
          f["unsupported_reason"]) for i, f in enumerate(fields, 1)])


def _airtable_text(body):
    """(text, schema file path or None, sha256) from a pasted text or a chosen file."""
    pasted = body.get("schema_text")
    if isinstance(pasted, str) and pasted.strip():
        return pasted, None, core.sha256_text(pasted)
    path = core.resolve_path(core.need(body, "schema_path", "A schema file or pasted schema"))
    text, _note = datafiles.read_text(path)
    return text, path, core.sha256_file(path)


def api_files(_q):
    with core.db() as conn:
        found = core.rows(conn, "SELECT * FROM source_tables ORDER BY created_at DESC, source_id DESC")
    for s in found:
        s["status"] = file_status(s)
    manifest = os.path.join(core.manifest_dir(), "manifest.json")
    return {"folder": core.data_dir(), "files": list_files(), "sources": found, "types": list(schema.TYPES), "type_words": schema.TYPE_WORDS,
            "manifest": manifest if os.path.isfile(manifest) else None}


def api_inspect(body):
    """What a data file holds, before a schema is chosen: its fingerprint, its tables and their columns."""
    path = core.resolve_path(core.need(body, "path", "File path"))
    data = datafiles.read(path)
    return {"path": path, "kind": data.kind, "facts": core.file_facts(path), "notes": data.notes,
            "tables": [{"table_id": t.table_id, "name": t.name, "records": len(t.records), "columns": [c[1] for c in t.columns]} for t in data.tables]}


def api_schema_tables(body):
    text, _path, _sha = _airtable_text(body)
    return {"tables": schema.airtable_table_list(schema.parse_airtable(text))}


def build_schema(body, data):
    """(fields, data table, schema facts) for the route chosen."""
    origin = core.need(body, "origin", "Schema route")
    wanted = body.get("data_table_id")
    facts = {"origin": origin, "path": None, "sha256": None, "table_id": None, "table_name": None}
    if origin == "inferred":
        table = data.table(wanted)
        return schema.infer(table), table, facts
    if origin == "schema_file":
        table = data.table(wanted)
        path = core.resolve_path(core.need(body, "schema_path", "Schema file"))
        facts.update(path=path, sha256=core.sha256_file(path) if os.path.isfile(path) else None)
        return schema.parse_schema_file(path), table, facts
    if origin == "airtable":
        text, path, sha = _airtable_text(body)
        tables = schema.parse_airtable(text)
        schema_table = core.need(body, "schema_table_id", "Airtable table")
        fields = schema.airtable_fields(tables, schema_table)
        name = next(x.get("name") for x in tables if x["id"] == schema_table)
        if wanted:
            table = data.table(wanted)
        else:
            match = [t for t in data.tables if t.table_id == schema_table or t.name == name]
            table = match[0] if len(match) == 1 else data.table(None)
        facts.update(path=path, sha256=sha, table_id=schema_table, table_name=name)
        return fields, table, facts
    raise AppError("Unknown schema route.")


def api_create(body):
    path = core.resolve_path(core.need(body, "path", "File path"))
    data = datafiles.read(path)
    fields, table, facts = build_schema(body, data)
    mapped = staging.field_key_map(table.columns, fields)
    if table.columns and not mapped:
        raise AppError("None of the data file's columns matches a field of that schema. Check that the schema and the data table belong together.")
    stem = os.path.splitext(os.path.basename(path))[0]
    label = str(body.get("label") or "").strip() or facts["table_id"] or (table.table_id if table.table_id != stem else stem)
    file = core.file_facts(path)
    now = core.utc_now()
    with core.db() as conn:
        cur = conn.execute(
            "INSERT INTO source_tables(label, kind, file_path, file_size, modified_at, sha256, baseline_at, schema_origin, schema_file_path, schema_sha256, table_id,"
            " table_name, record_count, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (label, data.kind, path, file["size"], file["modified_at"], file["sha256"], now, facts["origin"], facts["path"], facts["sha256"], table.table_id,
             facts["table_name"] or table.name, len(table.records), now))
        source_id = cur.lastrowid
        _insert_fields(conn, source_id, fields)
    outside = [name for key, name, _h in table.columns if key not in mapped]
    return dict(detail(source_id), notes=data.notes, columns_not_in_schema=outside)


def detail(source_id):
    with core.db() as conn:
        s = get_source(conn, source_id)
        fields = get_fields(conn, source_id)
        used = core.rows(conn, "SELECT definition_id, name FROM definitions WHERE source_id=? ORDER BY name", (source_id,))
    counts = {c: sum(1 for f in fields if f["field_class"] == c) for c in schema.CLASSES}
    return {"source": s, "fields": fields, "status": file_status(s), "counts": counts, "used_by": used}


def api_detail(q):
    return detail(core.need_int(q, "source_id", "Source"))


def api_save_fields(body):
    """Apply the schema editor's changes: type, class, discard, a pasted formula and lookup details. Values are never touched."""
    source_id = core.need_int(body, "source_id", "Source")
    edits = body.get("fields")
    if not isinstance(edits, list) or not edits:
        raise AppError("There is nothing to apply.")
    with core.db() as conn:
        get_source(conn, source_id)
        current = {f["source_uid"]: f for f in get_fields(conn, source_id)}
        changed = 0
        for e in edits:
            f = current.get(e.get("source_uid"))
            if f is None:
                raise AppError("A field in the changes is not in this schema. Reload the page.")
            type_ = e.get("type", f["type"])
            if type_ not in schema.TYPES:
                raise AppError("Unknown type %s." % type_)
            klass = e.get("field_class") or (schema.class_for(type_) if type_ != f["type"] else f["field_class"])
            if klass not in schema.CLASSES:
                raise AppError("Unknown field class %s." % klass)
            if type_ in schema.UNSUPPORTED and klass == "value":
                type_ = "text"                          # the user says it is plain data: it cannot stay a lookup type
            if type_ == "calculated" and klass == "value":
                type_ = "text"
            pick = lambda key: (str(e[key]) if str(e[key] or "").strip() else None) if key in e else f[key]
            expression = pick("source_expression") if klass == "calculated" else None
            referenced = f["referenced"] if expression == f["source_expression"] else schema.referenced_uids(expression, list(current.values())) if expression else []
            reason = None
            if klass == "unsupported":
                reason = schema.UNSUPPORTED.get(type_) or "Marked as not supported by the user."
            conn.execute("UPDATE source_fields SET type=?, field_class=?, loadable=?, discard=?, source_expression=?, referenced_uids_json=?, lookup_table=?, lookup_field=?,"
                         " rollup_function=?, unsupported_reason=? WHERE source_id=? AND source_uid=?",
                         (type_, klass, 0 if klass == "unsupported" else 1, 1 if e.get("discard", f["discard"]) else 0, expression, json.dumps(referenced),
                          pick("lookup_table"), pick("lookup_field"), pick("rollup_function"), reason, source_id, f["source_uid"]))
            changed += 1
        conn.execute("UPDATE definitions SET mapping_version=mapping_version+1, updated_at=? WHERE source_id=?", (core.utc_now(), source_id))
    return dict(detail(source_id), applied=changed)


def rebaseline(source_id, new_path=None):
    """Re-read the header or keys, take a new baseline and report added, removed and retyped fields. The mapping is never edited here."""
    with core.db() as conn:
        s = get_source(conn, source_id)
        fields = get_fields(conn, source_id)
    path = new_path or s["file_path"]
    data = datafiles.read(path)
    try:
        table = data.table(s["table_id"])
    except AppError:
        table = data.table(None)
    mapped = staging.field_key_map(table.columns, fields)
    present = set(mapped.values())
    warnings = {"added": [], "removed": [], "retyped": []}
    new_columns = [(k, n, h) for k, n, h in table.columns if k not in mapped]
    inferred = s["schema_origin"] == "inferred"
    guesses = {f["source_uid"]: f for f in schema.infer(table)} if table.columns else {}
    for f in fields:
        if f["source_uid"] not in present:
            warnings["removed"].append(f["name"])
        elif inferred and f["field_class"] == "value":
            key = next(k for k, u in mapped.items() if u == f["source_uid"])
            guess = guesses.get(key)
            if guess and guess["type"] not in (f["type"], "unknown"):
                warnings["retyped"].append("%s: the values now look like %s; the schema keeps %s" % (f["name"], guess["type"], f["type"]))
    warnings["added"] = [n for _k, n, _h in new_columns]
    file = core.file_facts(path)
    with core.db() as conn:
        if inferred:
            removed = [f["source_uid"] for f in fields if f["source_uid"] not in present]
            for uid in removed:
                conn.execute("DELETE FROM source_fields WHERE source_id=? AND source_uid=?", (source_id, uid))
                conn.execute("DELETE FROM calc_dispositions WHERE source_uid=? AND definition_id IN (SELECT definition_id FROM definitions WHERE source_id=?)", (uid, source_id))
            last = conn.execute("SELECT COALESCE(MAX(position),0) FROM source_fields WHERE source_id=?", (source_id,)).fetchone()[0]
            fresh = [guesses[k] for k, _n, _h in new_columns]
            _insert_fields(conn, source_id, fresh)
            for i, f in enumerate(fresh, 1):
                conn.execute("UPDATE source_fields SET position=? WHERE source_id=? AND source_uid=?", (last + i, source_id, f["source_uid"]))
        conn.execute("UPDATE source_tables SET file_path=?, file_size=?, modified_at=?, sha256=?, baseline_at=?, table_id=?, record_count=?, kind=? WHERE source_id=?",
                     (path, file["size"], file["modified_at"], file["sha256"], core.utc_now(), table.table_id, len(table.records), data.kind, source_id))
        conn.execute("UPDATE definitions SET mapping_version=mapping_version+1 WHERE source_id=?", (source_id,))
    return dict(detail(source_id), warnings=warnings, notes=data.notes)


def api_accept(body):
    return rebaseline(core.need_int(body, "source_id", "Source"))


def api_reselect(body):
    return rebaseline(core.need_int(body, "source_id", "Source"), core.resolve_path(core.need(body, "path", "File path")))


def api_delete(body):
    source_id = core.need_int(body, "source_id", "Source")
    with core.db() as conn:
        s = get_source(conn, source_id)
        used = [r[0] for r in conn.execute("SELECT name FROM definitions WHERE source_id=? ORDER BY name", (source_id,))]
        if used:
            raise AppError("These definitions read this source: %s. Delete or change them first." % ", ".join(used))
        if body.get("confirm") is not True:
            return {"needs_confirm": True, "label": s["label"]}
        conn.execute("DELETE FROM source_tables WHERE source_id=?", (source_id,))
    return api_files(None)


GET_ROUTES = {"/api/source/files": api_files, "/api/source": api_detail}
POST_ROUTES = {"/api/source/inspect": api_inspect, "/api/source/schema-tables": api_schema_tables, "/api/source/create": api_create,
               "/api/source/fields": api_save_fields, "/api/source/accept": api_accept, "/api/source/reselect": api_reselect, "/api/source/delete": api_delete}

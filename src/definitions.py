"""Load definitions: one object type, its custom forms (one PRIMARY, ordered), its source and key column, its parent setup, filters and the required-field setting; the
form conflict panel, what makes a definition incomplete, and the call plan preview (nothing is sent). Standard library only."""
import core
import refdata
import relationship
import sources
from core import AppError

OBJECT_CODES = refdata.OBJECT_CODES
OBJECT_WORDS = {"PRGM": "Program", "PROJ": "Project", "OPTASK": "Issue", "TASK": "Task", "PORT": "Portfolio"}
PARENT_REQUIRED = ("PRGM", "OPTASK", "TASK")
FILTER_OPERATORS = ("equals", "not_equals", "blank", "not_blank")
RECORD_ID = ""                       # key_uid: use the source's own record ID


def get(conn, definition_id):
    d = core.one(conn, "SELECT * FROM definitions WHERE definition_id=?", (definition_id,))
    if not d:
        raise AppError("That load definition does not exist.", 404)
    return d


def forms_of(conn, definition_id):
    """The definition's forms in sequence order, each with its stored name and object code."""
    return core.rows(conn, "SELECT f.category_id, f.sequence, f.is_primary, c.name, c.obj_code, c.fields_extracted_at, c.last_error FROM definition_forms f "
                           "LEFT JOIN custom_forms c ON c.category_id=f.category_id WHERE f.definition_id=? ORDER BY f.sequence, f.category_id", (definition_id,))


def filters_of(conn, definition_id):
    return core.rows(conn, "SELECT source_uid, operator, value FROM filters WHERE definition_id=? ORDER BY position, filter_id", (definition_id,))


def custom_fields(conn, definition_id):
    """Every custom field of the definition's forms, in form sequence then form order, one entry per parameter ID (the first form wins)."""
    out, seen = [], set()
    for form in forms_of(conn, definition_id):
        for f in refdata.form_fields(conn, form["category_id"]):
            if f["parameter_id"] in seen:
                continue
            seen.add(f["parameter_id"])
            out.append(dict(f, form_name=form["name"] or form["category_id"], is_primary=form["is_primary"]))
    return out


def conflicts_of(conn, category_ids):
    return refdata.find_conflicts(refdata.load_forms(conn, category_ids))


# --------------------------------------------------------------------------
# Filters and source keys (used by validation and the load)
# --------------------------------------------------------------------------
def _comparable(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return value.strip().casefold()


def passes(filters, values):
    """Every filter must hold (AND). Text is compared trimmed and ignoring case; a JSON boolean compares as true or false; a nested value as its whole text."""
    for f in filters:
        have = _comparable(values.get(f["source_uid"]))
        want = _comparable(f.get("value") or "")
        op = f["operator"]
        if op == "equals" and have != want:
            return False
        if op == "not_equals" and have == want:
            return False
        if op == "blank" and have != "":
            return False
        if op == "not_blank" and have == "":
            return False
    return True


def source_key(definition, source, stage, record_id, values):
    """The crosswalk key of one record: the key column's value; else the source's record ID; else (a file with no record IDs) the row number plus a part of the file's
    fingerprint, which is stable only for the same file. None when a key column is named and the record has no value in it."""
    uid = definition.get("key_uid") or RECORD_ID
    if uid:
        v = values.get(uid)
        if v is None or isinstance(v, bool) or not str(v).strip():
            return None
        return str(v)
    if record_id in stage.generated:
        return "%s-%s" % (record_id, source["sha256"][:12])
    return record_id


# --------------------------------------------------------------------------
# What is missing, and the call plan
# --------------------------------------------------------------------------
def blockers(conn, definition):
    """Why a definition is incomplete: [{code, message, href, blocks}]. `blocks` True means the pages after the definition cannot work with it (form conflicts, no source)."""
    out = []

    def add(code, message, blocks=False, href="/definition"):
        out.append({"code": code, "message": message, "blocks": blocks, "href": "%s?definition=%d" % (href, definition["definition_id"])})
    did = definition["definition_id"]
    if not definition["source_id"] or not core.one(conn, "SELECT 1 AS x FROM source_tables WHERE source_id=?", (definition["source_id"],)):
        add("no_source", "Incomplete: no source is chosen.", True)
    forms = forms_of(conn, did)
    if forms:
        if sum(1 for f in forms if f["is_primary"]) != 1:
            add("no_primary", "Incomplete: choose exactly one primary form.", True)
        if any(f["name"] is None for f in forms):
            add("form_missing", "Incomplete: a form's fields are not on disk. Refresh it on the definition.", True)
        if conflicts_of(conn, [f["category_id"] for f in forms])["pairs"]:
            add("conflict", "Incomplete: form field conflict. Two of the forms hold the same custom field.", True)
    mode = definition["parent_mode"] or ""
    if mode == "fixed" and not definition["parent_obj_id"]:
        add("no_parent", "Incomplete: the fixed parent is not chosen.")
    if mode == "file" and not definition["relationship_file_path"]:
        add("no_parent", "Incomplete: the relationship file is not chosen.")
    if not mode and definition["obj_code"] in PARENT_REQUIRED:
        add("no_parent", "Incomplete: a %s needs a parent." % OBJECT_WORDS[definition["obj_code"]].lower())
    if not core.one(conn, "SELECT 1 AS x FROM field_map WHERE definition_id=? AND target_kind='native' AND target_ref='name' AND discard=0", (did,)):
        add("name", "Incomplete: Name not mapped.", href="/field-mapping")
    return out


def call_plan(obj_code, forms, parent_mode, parent_type):
    """The calls one record produces, in order. Nothing is sent. `forms`: [{category_id, name, is_primary}] in sequence."""
    primary = next((f for f in forms if f["is_primary"]), None)
    create = "POST /%s with name and the other mapped native fields" % obj_code
    if primary:
        create += ", categoryID = %s (%s, the primary form)" % (primary["category_id"], primary["name"])
    if parent_mode:
        what = {"PORT": "portfolioID", "PRGM": "programID", "PROJ": "projectID", "TASK": "parentID and projectID"}.get(parent_type, "the parent's field")
        create += ", %s (%s)" % (what if parent_mode == "fixed" else "the parent field", "the fixed parent" if parent_mode == "fixed" else "resolved from the relationship file")
    plan = [create]
    if len(forms) > 1:
        plan.append("PUT /%s/{new ID}/assignCategories with the FULL list, primary included, in sequence: %s" % (obj_code, ", ".join("%s (%s)" % (f["category_id"], f["name"]) for f in forms)))
    if forms:
        plan.append("PUT /%s/{new ID} with the custom field values, written as DE:<name>" % obj_code)
    return plan


# --------------------------------------------------------------------------
# Requests
# --------------------------------------------------------------------------
def summary(conn, d):
    problems = blockers(conn, d)
    return {"definition_id": d["definition_id"], "name": d["name"], "obj_code": d["obj_code"], "source_id": d["source_id"], "problems": problems, "complete": not problems}


def api_list(_q):
    with core.db() as conn:
        found = core.rows(conn, "SELECT * FROM definitions ORDER BY name, definition_id")
        return {"definitions": [summary(conn, d) for d in found]}


def api_detail(q):
    """The choices the page needs, and (with definition_id) one definition."""
    with core.db() as conn:
        out = {"object_words": OBJECT_WORDS, "valid_parents": relationship.VALID_PARENTS, "filter_operators": FILTER_OPERATORS,
               "sources": core.rows(conn, "SELECT source_id, label, table_name, file_path, kind FROM source_tables ORDER BY label, source_id"),
               "forms": refdata.form_overview(conn)["forms"], "parents": {c: refdata.parent_list(conn, c) for c in ("PORT", "PRGM", "PROJ", "TASK")}, "definition": None}
        out["source_fields"] = {}
        for s in out["sources"]:
            out["source_fields"][s["source_id"]] = core.rows(conn, "SELECT source_uid, name, field_class FROM source_fields WHERE source_id=? AND field_class<>'unsupported' ORDER BY position", (s["source_id"],))
        if q.get("definition_id"):
            d = get(conn, core.need_int(q, "definition_id", "Definition"))
            forms = forms_of(conn, d["definition_id"])
            out["definition"] = dict(d, forms=forms, filters=filters_of(conn, d["definition_id"]), problems=blockers(conn, d))
            out["option_mappings"] = conn.execute("SELECT COUNT(*) FROM option_value_map WHERE definition_id=?", (d["definition_id"],)).fetchone()[0]
    return out


def check_forms(category_ids, obj_code):
    """Fetch any chosen form not on disk (never assumed safe), then check every other stored form against the selection."""
    fetch_problems = {}
    for cid in category_ids:
        try:
            refdata.ensure_form(cid)
        except AppError as e:
            fetch_problems[cid] = e.message
    with core.db() as conn:
        chosen = refdata.load_forms(conn, category_ids)
        clash = refdata.find_conflicts(chosen)
        in_conflict = {x for p in clash["pairs"] for x in (p["a"], p["b"])}
        selected = {}
        for cid, name, fields in chosen:
            r = core.one(conn, "SELECT * FROM custom_forms WHERE category_id=?", (cid,))
            selected[cid] = {"name": name, "state": "red" if cid in in_conflict else "green", "checked_at": r["fields_extracted_at"], "obj_code": r["obj_code"],
                             "wrong_object": bool(obj_code and r["obj_code"] and r["obj_code"] != obj_code), "field_count": len(fields), "last_error": r["last_error"]}
        others = {}
        for cid, name, fields in refdata.load_forms(conn):
            if cid in selected:
                continue
            pairs = refdata.find_conflicts(chosen + [(cid, name, fields)])["pairs"]
            hit = next((p for p in pairs if cid in (p["a"], p["b"])), None)
            others[cid] = {"name": name, "conflict": hit is not None, "first_shared": hit["fields"][0]["name"] if hit else None}
    return {"selected": selected, "others": others, "conflicts": clash, "fetch_problems": fetch_problems}


def _ordered_forms(body):
    forms = body.get("forms") or []
    out, seen = [], set()
    for i, f in enumerate(forms, 1):
        cid = str((f or {}).get("category_id") or "").strip()
        if not cid:
            raise AppError("A form has no CategoryID.")
        if cid in seen:
            raise AppError("The form %s is in the list twice." % cid)
        seen.add(cid)
        out.append({"category_id": cid, "sequence": i, "is_primary": 1 if f.get("is_primary") else 0})
    if out and sum(f["is_primary"] for f in out) != 1:
        raise AppError("Choose exactly one primary form.")
    return out


def api_check_forms(body):
    ids = [str(x).strip() for x in (body.get("category_ids") or []) if str(x).strip()]
    return check_forms(ids, body.get("obj_code"))


def api_plan(body):
    code = body.get("obj_code")
    if code not in OBJECT_CODES:
        raise AppError("Choose the object type.")
    forms = _ordered_forms(body)
    with core.db() as conn:
        names = {r["category_id"]: r["name"] for r in conn.execute("SELECT category_id, name FROM custom_forms")}
        clash = conflicts_of(conn, [f["category_id"] for f in forms])
    for f in forms:
        f["name"] = names.get(f["category_id"], "fields not on disk")
    if clash["pairs"]:
        return {"plan": [], "conflicts": clash}
    return {"plan": call_plan(code, forms, body.get("parent_mode") or "", body.get("parent_obj_type")), "conflicts": clash}


def api_save(body):
    name = core.need(body, "name", "A name")
    code = body.get("obj_code")
    if code not in OBJECT_CODES:
        raise AppError("Choose the object type.")
    forms = _ordered_forms(body)
    for f in forms:
        refdata.ensure_form(f["category_id"])
    mode = body.get("parent_mode") or ""
    if mode not in ("", "fixed", "file"):
        raise AppError("Unknown parent choice.")
    parent_type = (body.get("parent_obj_type") or "") if mode == "fixed" else None
    parent_id = str(body.get("parent_obj_id") or "").strip() if mode == "fixed" else None
    if mode == "fixed":
        if parent_type not in relationship.VALID_PARENTS[code]:
            raise AppError("A %s can sit under: %s." % (code, ", ".join(relationship.VALID_PARENTS[code])))
        if parent_id and not all(c.isalnum() or c in "-_" for c in parent_id):
            raise AppError("The parent ID may hold only letters and digits.")
    path, sha = None, None
    if mode == "file" and str(body.get("relationship_file_path") or "").strip():
        path = core.resolve_path(body["relationship_file_path"])
        _rows, problems, sha = relationship.read_file(path, code)
        if problems:
            raise AppError("The relationship file has problems: " + " ".join(problems[:8]))
    source_id = body.get("source_id") or None
    key_uid = str(body.get("key_uid") or "")
    filters = body.get("filters") or []
    with core.write_lock(), core.db() as conn:
        fields = {}
        if source_id:
            source = sources.get_source(conn, source_id)
            fields = {f["source_uid"]: f for f in sources.get_fields(conn, source["source_id"])}
        if key_uid and (key_uid not in fields or fields[key_uid]["field_class"] == "unsupported"):
            raise AppError("The key column is not a loadable field of that source.")
        for f in filters:
            if f.get("source_uid") not in fields or f.get("operator") not in FILTER_OPERATORS:
                raise AppError("A filter needs a field of the source and a known operator.")
        now = core.utc_now()
        values = (name, code, source_id, key_uid or None, mode or None, parent_type, parent_id or None, path, sha,
                  1 if body.get("bypass_required_custom", True) else 0, 1 if body.get("hash_source_key") else 0)
        if body.get("definition_id"):
            d = get(conn, core.need_int(body, "definition_id", "Definition"))
            did = d["definition_id"]
            if d["source_id"] and d["source_id"] != source_id and conn.execute("SELECT 1 FROM field_map WHERE definition_id=?", (did,)).fetchone():
                if body.get("confirm_source_change") is not True:
                    raise AppError("Changing the source of a definition that has a mapping needs a confirmation: mapped fields that the new source lacks will be flagged.", 409, {"needs_confirm": "source"})
            conn.execute("UPDATE definitions SET name=?, obj_code=?, source_id=?, key_uid=?, parent_mode=?, parent_obj_type=?, parent_obj_id=?, relationship_file_path=?,"
                         " relationship_sha256=?, bypass_required_custom=?, hash_source_key=?, mapping_version=mapping_version+1, updated_at=? WHERE definition_id=?",
                         values + (now, did))
        else:
            did = conn.execute("INSERT INTO definitions(name, obj_code, source_id, key_uid, parent_mode, parent_obj_type, parent_obj_id, relationship_file_path,"
                               " relationship_sha256, bypass_required_custom, hash_source_key, mapping_version, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,1,?,?)",
                               values + (now, now)).lastrowid
        conn.execute("DELETE FROM definition_forms WHERE definition_id=?", (did,))
        conn.executemany("INSERT INTO definition_forms(definition_id, category_id, sequence, is_primary) VALUES (?,?,?,?)",
                         [(did, f["category_id"], f["sequence"], f["is_primary"]) for f in forms])
        conn.execute("DELETE FROM filters WHERE definition_id=?", (did,))
        conn.executemany("INSERT INTO filters(definition_id, source_uid, operator, value, position) VALUES (?,?,?,?,?)",
                         [(did, f["source_uid"], f["operator"], str(f.get("value") or "") if f["operator"] in ("equals", "not_equals") else None, i) for i, f in enumerate(filters, 1)])
    return api_detail({"definition_id": did})


def api_delete(body):
    did = core.need_int(body, "definition_id", "Definition")
    with core.db() as conn:
        d = get(conn, did)
        mappings = conn.execute("SELECT COUNT(*) FROM option_value_map WHERE definition_id=?", (did,)).fetchone()[0]
        if body.get("confirm") is not True:
            return {"needs_confirm": True, "name": d["name"], "option_mappings": mappings}
        conn.execute("DELETE FROM definitions WHERE definition_id=?", (did,))
    return {"deleted": did, "option_mappings_removed": mappings}


def api_template(_q):
    return core.Download(relationship.template_text().encode("utf-8"), "text/csv; charset=utf-8", relationship.TEMPLATE_NAME)


def api_relationship_check(body):
    code = body.get("obj_code")
    if code not in OBJECT_CODES:
        raise AppError("Choose the object type first.")
    rows, problems, sha = relationship.read_file(core.resolve_path(core.need(body, "path", "Relationship file")), code)
    types, tables = {}, {}
    for r in rows:
        types[r["parent_object_type"]] = types.get(r["parent_object_type"], 0) + 1
        tables[r["child_table_id"]] = tables.get(r["child_table_id"], 0) + 1
    return {"rows": len(rows), "problems": problems, "sha256": sha, "parent_types": types, "child_tables": tables}


GET_ROUTES = {"/api/definitions": api_list, "/api/definition": api_detail, "/api/definition/relationship-template.csv": api_template}
POST_ROUTES = {"/api/definition/save": api_save, "/api/definition/delete": api_delete, "/api/definition/check-forms": api_check_forms, "/api/definition/plan": api_plan,
               "/api/definition/relationship-check": api_relationship_check}

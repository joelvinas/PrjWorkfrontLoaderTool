"""Reference data: the cache of Workfront names the pages read (portfolios and other parents, custom forms and their fields, field options, native fields), the refresh
diffs, form field conflicts and the class of a calculated target field. Configuration only, never record values. Standard library only."""
import json
import re

import core
import workfront as wf
from core import AppError

PARENT_CODES = ("PRGM", "PROJ", "TASK")
OBJECT_CODES = ("PRGM", "PROJ", "OPTASK", "TASK")

# The native fields the tool will write, per object type: (name, label, dataType, displayType, required, maximum length). PROVISIONAL until checked against /metadata of a
# real instance; a metadata refresh replaces label, required and maximum length for these names.
BUILTIN_NATIVE = {
    "PRGM": [("name", "Name", "TEXT", "TEXT", 1, 255), ("description", "Description", "TEXT", "TXTA", 0, 4000)],
    "PROJ": [("name", "Name", "TEXT", "TEXT", 1, 255), ("description", "Description", "TEXT", "TXTA", 0, 4000),
             ("plannedStartDate", "Planned Start Date", "DTTM", "DTTM", 0, None), ("plannedCompletionDate", "Planned Completion Date", "DTTM", "DTTM", 0, None),
             ("priority", "Priority", "NMBR", "TEXT", 0, None)],
    "OPTASK": [("name", "Name", "TEXT", "TEXT", 1, 255), ("description", "Description", "TEXT", "TXTA", 0, 4000),
               ("plannedCompletionDate", "Planned Completion Date", "DTTM", "DTTM", 0, None), ("priority", "Priority", "NMBR", "TEXT", 0, None)],
    "TASK": [("name", "Name", "TEXT", "TEXT", 1, 255), ("description", "Description", "TEXT", "TXTA", 0, 4000),
             ("plannedStartDate", "Planned Start Date", "DTTM", "DTTM", 0, None), ("plannedCompletionDate", "Planned Completion Date", "DTTM", "DTTM", 0, None),
             ("priority", "Priority", "NMBR", "TEXT", 0, None), ("workRequired", "Planned Hours (minutes)", "NMBR", "TEXT", 0, None)],
}


def _record_refresh(conn, key, count, changes):
    conn.execute("INSERT INTO cache_refreshes(cache_key, refreshed_at, item_count, changes_json) VALUES (?,?,?,?) ON CONFLICT(cache_key) DO UPDATE SET "
                 "refreshed_at=excluded.refreshed_at, item_count=excluded.item_count, changes_json=excluded.changes_json", (key, core.utc_now(), count, json.dumps(changes)))


def refresh_info(conn, key):
    r = core.one(conn, "SELECT * FROM cache_refreshes WHERE cache_key=?", (key,))
    if not r:
        return {"refreshed_at": None, "count": 0, "changes": []}
    return {"refreshed_at": r["refreshed_at"], "count": r["item_count"], "changes": json.loads(r["changes_json"] or "[]")}


def diff_names(old, new):
    """{id: name} against {id: name}, matched by ID: a rename is a rename, not a new object."""
    changes = [{"change": "added", "id": i, "name": new[i]} for i in new if i not in old]
    changes += [{"change": "removed", "id": i, "name": old[i]} for i in old if i not in new]
    changes += [{"change": "renamed", "id": i, "old_name": old[i], "name": new[i]} for i in new if i in old and old[i] != new[i]]
    return sorted(changes, key=lambda c: (c["change"], c["name"], c["id"]))


# --------------------------------------------------------------------------
# Portfolios and other parent lists
# --------------------------------------------------------------------------
def refresh_portfolios():
    found = wf.search("PORT", "portfolio_refresh", "name")
    new = {o["ID"]: str(o.get("name") or "") for o in found if o.get("ID")}
    with core.db() as conn:
        old = {r["portfolio_id"]: r["name"] for r in conn.execute("SELECT * FROM portfolios")}
        changes = diff_names(old, new)
        now = core.utc_now()
        conn.execute("DELETE FROM portfolios")
        conn.executemany("INSERT INTO portfolios(portfolio_id, name, refreshed_at) VALUES (?,?,?)", [(i, new[i], now) for i in sorted(new)])
        _record_refresh(conn, "portfolios", len(new), changes)
    return changes


def refresh_parents(obj_code, project_id=None):
    if obj_code not in PARENT_CODES:
        raise AppError("There is no parent list for that object type.")
    filters = None
    if obj_code == "TASK":
        if not project_id:
            raise AppError("Choose the project whose tasks should be listed.")
        filters = {"projectID": project_id}
    found = wf.search(obj_code, "parent_refresh", "name", filters)
    new = {o["ID"]: str(o.get("name") or "") for o in found if o.get("ID")}
    with core.db() as conn:
        old = {r["obj_id"]: r["name"] for r in conn.execute("SELECT * FROM parent_objects WHERE obj_code=?", (obj_code,))}
        changes = diff_names(old, new)
        now = core.utc_now()
        conn.execute("DELETE FROM parent_objects WHERE obj_code=?", (obj_code,))
        conn.executemany("INSERT INTO parent_objects(obj_code, obj_id, name, refreshed_at) VALUES (?,?,?,?)", [(obj_code, i, new[i], now) for i in sorted(new)])
        _record_refresh(conn, "parents:" + obj_code, len(new), changes)
    return changes


def parent_list(conn, obj_code):
    if obj_code == "PORT":
        items = core.rows(conn, "SELECT portfolio_id AS obj_id, name FROM portfolios ORDER BY name, portfolio_id")
        info = refresh_info(conn, "portfolios")
    else:
        items = core.rows(conn, "SELECT obj_id, name FROM parent_objects WHERE obj_code=? ORDER BY name, obj_id", (obj_code,))
        info = refresh_info(conn, "parents:" + obj_code)
    return dict(info, obj_code=obj_code, items=items)


# --------------------------------------------------------------------------
# Custom forms and their fields
# --------------------------------------------------------------------------
def de_name(name):
    """A custom field's name as it is stored and shown: with its DE: prefix (added when the API returns the bare name)."""
    n = str(name or "")
    return n if n.startswith("DE:") else "DE:" + n


def parse_category(data):
    """The CTGY reply -> {name, obj_code, fields: [..]}. A property is taken from the categoryParameters entry or from the parameter it references."""
    if not isinstance(data, dict) or not isinstance(data.get("categoryParameters"), list):
        raise core.ApiError("Workfront's answer for that custom form held no categoryParameters list.")
    fields, seen = [], set()
    for position, entry in enumerate(data["categoryParameters"], 1):
        p = entry.get("parameter") or {}
        pid = str(entry.get("parameterID") or p.get("ID") or "")
        if not pid or pid in seen:
            continue
        seen.add(pid)
        pick = lambda key: entry.get(key) if entry.get(key) not in (None, "") else p.get(key)
        required = entry.get("isRequired", entry.get("required", p.get("isRequired")))
        order = entry.get("displayOrder")
        fields.append({"parameter_id": pid, "name": de_name(pick("name")), "label": str(pick("label") or pick("name") or ""),
                       "data_type": str(pick("dataType") or ""), "display_type": str(pick("displayType") or ""), "required": 1 if required in (True, 1, "true") else 0,
                       "custom_expression": str(entry.get("customExpression") or "") or None, "form_order": order if isinstance(order, int) else position})
    fields.sort(key=lambda f: (f["form_order"], f["parameter_id"]))
    return {"name": str(data.get("name") or ""), "obj_code": str(data.get("catObjCode") or ""), "fields": fields}


COMPARED = (("data_type", "type_changed"), ("display_type", "display_type_changed"), ("required", "required_changed"), ("custom_expression", "expression_changed"))


def diff_fields(old, new):
    """{parameter_id: field} against {parameter_id: field}. Matched by ID only."""
    out = []

    def change(kind, pid, before, after, old_value=None, new_value=None):
        out.append({"parameter_id": pid, "change_type": kind, "old_name": before and before["name"], "new_name": after and after["name"],
                    "old_label": before and before["label"], "new_label": after and after["label"],
                    "old_value": None if old_value is None else str(old_value), "new_value": None if new_value is None else str(new_value)})
    for pid in sorted(set(old) | set(new)):
        a, b = old.get(pid), new.get(pid)
        if a is None:
            change("added", pid, None, b)
        elif b is None:
            change("removed", pid, a, None)
        else:
            if a["name"] != b["name"] or a["label"] != b["label"]:
                change("renamed", pid, a, b)
            for key, kind in COMPARED:
                if (a[key] or "") != (b[key] or ""):
                    change(kind, pid, a, b, a[key], b[key])
    return out


def form_fields(conn, category_id):
    return core.rows(conn, "SELECT * FROM form_fields WHERE category_id=? ORDER BY form_order, parameter_id", (category_id,))


def store_form(conn, category_id, parsed):
    """Replace a form's stored details with a fresh extraction; returns the changes against the earlier one (none for a new form)."""
    known = core.one(conn, "SELECT * FROM custom_forms WHERE category_id=?", (category_id,))
    old = {f["parameter_id"]: f for f in form_fields(conn, category_id)}
    new = {f["parameter_id"]: f for f in parsed["fields"]}
    changes = diff_fields(old, new) if known else []
    now = core.utc_now()
    conn.execute("INSERT INTO custom_forms(category_id, name, obj_code, fields_extracted_at, last_error) VALUES (?,?,?,?,NULL) ON CONFLICT(category_id) DO UPDATE SET "
                 "name=excluded.name, obj_code=excluded.obj_code, fields_extracted_at=excluded.fields_extracted_at, last_error=NULL",
                 (category_id, parsed["name"], parsed["obj_code"], now))
    conn.execute("DELETE FROM form_fields WHERE category_id=?", (category_id,))
    conn.executemany("INSERT INTO form_fields(category_id, parameter_id, name, label, data_type, display_type, required, custom_expression, form_order) VALUES (?,?,?,?,?,?,?,?,?)",
                     [(category_id, f["parameter_id"], f["name"], f["label"], f["data_type"], f["display_type"], f["required"], f["custom_expression"], f["form_order"]) for f in parsed["fields"]])
    conn.executemany("INSERT INTO form_field_changes(category_id, parameter_id, change_type, old_name, new_name, old_label, new_label, old_value, new_value, extracted_at) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?)", [(category_id, c["parameter_id"], c["change_type"], c["old_name"], c["new_name"], c["old_label"], c["new_label"], c["old_value"], c["new_value"], now) for c in changes])
    return changes


def fetch_form(category_id):
    """Read one form from Workfront and store it. A failure is remembered on a stored form and raised."""
    category_id = str(category_id or "").strip()
    try:
        parsed = parse_category(wf.category(category_id))
    except core.ApiError as e:
        message = "This form no longer exists in Workfront, or the CategoryID is not valid." if e.http_status == 404 else e.message
        with core.db() as conn:
            conn.execute("UPDATE custom_forms SET last_error=? WHERE category_id=?", (message, category_id))
        raise core.ApiError(message, http_status=e.http_status, systemic=e.systemic)
    with core.db() as conn:
        return store_form(conn, category_id, parsed)


def ensure_form(category_id):
    """A form already on disk is not fetched again."""
    with core.db() as conn:
        known = core.one(conn, "SELECT 1 AS x FROM custom_forms WHERE category_id=?", (category_id,))
    if not known:
        fetch_form(category_id)


def refreshed_today(extracted_at, today=None):
    return bool(extracted_at) and extracted_at[:10] == (today or core.utc_today())


def auto_refresh(category_ids):
    """The tool's own re-check: refresh a form only if it has not been refreshed today (UTC). Returns (refreshed IDs, {id: problem})."""
    done, failed = [], {}
    for cid in category_ids:
        with core.db() as conn:
            r = core.one(conn, "SELECT fields_extracted_at FROM custom_forms WHERE category_id=?", (cid,))
        if r and refreshed_today(r["fields_extracted_at"]):
            continue
        try:
            fetch_form(cid)
            done.append(cid)
        except AppError as e:
            failed[cid] = e.message
    return done, failed


# --------------------------------------------------------------------------
# Conflicts (by parameter ID only) and calculated targets
# --------------------------------------------------------------------------
def find_conflicts(forms):
    """forms: [(category_id, form_name, [field dicts])]. Two forms conflict when the same PARAMETER ID is on both; names and labels never decide.
    Returns {"pairs": [{a, a_name, b, b_name, fields: [{parameter_id, name, label}]}], "shared": [{parameter_id, name, label, forms: [ids]}]}."""
    ordered = list(forms)
    by_param = {}
    for cid, _name, fields in ordered:
        for f in fields:
            by_param.setdefault(f["parameter_id"], []).append((cid, f))
    pairs = []
    for i, (a, a_name, a_fields) in enumerate(ordered):
        for b, b_name, b_fields in ordered[i + 1:]:
            ids = {f["parameter_id"] for f in a_fields} & {f["parameter_id"] for f in b_fields}
            if not ids:
                continue
            shared = sorted(({"parameter_id": f["parameter_id"], "name": f["name"], "label": f["label"]} for f in a_fields if f["parameter_id"] in ids),
                            key=lambda f: (f["name"], f["parameter_id"]))
            pairs.append({"a": a, "a_name": a_name, "b": b, "b_name": b_name, "fields": shared})
    shared = [{"parameter_id": p, "name": hits[0][1]["name"], "label": hits[0][1]["label"], "forms": [c for c, _f in hits]} for p, hits in sorted(by_param.items()) if len(hits) > 1]
    return {"pairs": pairs, "shared": shared}


def load_forms(conn, category_ids=None):
    """[(category_id, name, fields)] for the stored forms, in the order asked (or by name)."""
    if category_ids is None:
        category_ids = [r["category_id"] for r in conn.execute("SELECT category_id FROM custom_forms ORDER BY name, category_id")]
    out = []
    for cid in category_ids:
        r = core.one(conn, "SELECT * FROM custom_forms WHERE category_id=?", (cid,))
        if r:
            out.append((cid, r["name"], form_fields(conn, cid)))
    return out


SELF_REFERENTIAL = '=IF(ISBLANK({me}),"",{me})'


def normalize_expression(text):
    """Whitespace outside quotes removed; everything outside quotes compared ignoring case."""
    out = []
    for i, part in enumerate(re.split(r'("(?:[^"\\]|\\.)*")', text or "")):
        out.append(part if i % 2 else re.sub(r"\s+", "", part).casefold())
    return "".join(out)


def calc_class(field):
    """'' (not calculated), 'self' (the standard self-referential pattern: the only green one), 'other' or 'unknown'."""
    expression = (field.get("custom_expression") or "").strip()
    if expression:
        return "self" if normalize_expression(expression) == normalize_expression(SELF_REFERENTIAL) else "other"
    return "unknown" if "CALC" in (field.get("display_type") or "").upper() else ""


CALC_WORDS = {"self": "Calculated (self-referential): the field returns its own value, so a pushed value is kept.",
              "other": "This field is calculated. A value pushed here may be overwritten or ignored.",
              "unknown": "This field is calculated but its expression has not been read. Refresh the form on the Custom forms page."}


# --------------------------------------------------------------------------
# Options (POPT) and native fields
# --------------------------------------------------------------------------
def refresh_options(parameter_id):
    found = wf.parameter_options(parameter_id)
    options = []
    for i, o in enumerate(found, 1):
        name = o.get("label") if o.get("label") not in (None, "") else o.get("value")
        if not o.get("ID") or name in (None, ""):
            continue
        order = o.get("displayOrder")
        options.append({"option_id": str(o["ID"]), "name": str(name), "label": o.get("label"), "value": o.get("value"),
                        "is_default": 1 if o.get("isDefault") else 0, "sort_order": order if isinstance(order, int) else i})
    options.sort(key=lambda o: (o["sort_order"], o["option_id"]))
    with core.db() as conn:
        now = core.utc_now()
        conn.execute("DELETE FROM parameter_options WHERE parameter_id=?", (parameter_id,))
        conn.executemany("INSERT INTO parameter_options(parameter_id, option_id, name, label, value, is_default, sort_order, extracted_at) VALUES (?,?,?,?,?,?,?,?)",
                         [(parameter_id, o["option_id"], o["name"], o["label"], o["value"], o["is_default"], o["sort_order"], now) for o in options])
        conn.execute("INSERT INTO parameter_option_pulls(parameter_id, extracted_at, option_count) VALUES (?,?,?) ON CONFLICT(parameter_id) DO UPDATE SET "
                     "extracted_at=excluded.extracted_at, option_count=excluded.option_count", (parameter_id, now, len(options)))
    return options


def cached_options(conn, parameter_id):
    """(options, extracted_at) or (None, None) when they were never pulled."""
    pulled = core.one(conn, "SELECT * FROM parameter_option_pulls WHERE parameter_id=?", (parameter_id,))
    if not pulled:
        return None, None
    return core.rows(conn, "SELECT option_id, name, label, value, is_default, sort_order FROM parameter_options WHERE parameter_id=? ORDER BY sort_order, option_id", (parameter_id,)), pulled["extracted_at"]


def ensure_options(parameter_ids):
    """Pull, once, the options that are not on disk. Returns the parameter IDs just pulled."""
    pulled = []
    for pid in parameter_ids:
        with core.db() as conn:
            options, _at = cached_options(conn, pid)
        if options is None:
            refresh_options(pid)
            pulled.append(pid)
    return pulled


def native_fields(conn, obj_code):
    stored = {r["field_name"]: r for r in conn.execute("SELECT * FROM native_fields WHERE obj_code=?", (obj_code,))}
    out = []
    for name, label, data_type, display_type, required, max_length in BUILTIN_NATIVE.get(obj_code, []):
        s = stored.get(name)
        out.append({"field_name": name, "label": s["label"] if s else label, "data_type": data_type, "display_type": display_type,
                    "required": 1 if (name == "name" or (s and s["required"])) else (0 if s else required), "max_length": s["max_length"] if s else max_length})
    return out


def refresh_native(obj_code):
    if obj_code not in BUILTIN_NATIVE:
        raise AppError("Unknown object type.")
    data = wf.metadata(obj_code)
    fields = data.get("fields") if isinstance(data, dict) else None
    if not isinstance(fields, dict):
        raise core.ApiError("Workfront's metadata answer held no fields.")
    found = []
    for name, label, data_type, display_type, required, max_length in BUILTIN_NATIVE[obj_code]:
        m = fields.get(name)
        if not isinstance(m, dict):
            continue
        limit = m.get("maxLength")
        found.append((obj_code, name, str(m.get("label") or label), data_type, display_type, 1 if m.get("required") is True or name == "name" else 0,
                      limit if isinstance(limit, int) else max_length))
    with core.db() as conn:
        now = core.utc_now()
        conn.execute("DELETE FROM native_fields WHERE obj_code=?", (obj_code,))
        conn.executemany("INSERT INTO native_fields(obj_code, field_name, label, data_type, display_type, required, max_length, extracted_at) VALUES (?,?,?,?,?,?,?,?)",
                         [f + (now,) for f in found])
        _record_refresh(conn, "native:" + obj_code, len(found), [])


# --------------------------------------------------------------------------
# Requests
# --------------------------------------------------------------------------
def api_portfolio(_q):
    with core.db() as conn:
        return {"portfolios": parent_list(conn, "PORT"), "parents": {c: parent_list(conn, c) for c in PARENT_CODES}}


def api_portfolio_refresh(_body):
    changes = refresh_portfolios()
    return dict(api_portfolio(None), changes=changes)


def api_parents_refresh(body):
    changes = refresh_parents(core.need(body, "obj_code", "Object type"), body.get("project_id"))
    return dict(api_portfolio(None), changes=changes)


def form_overview(conn):
    forms = load_forms(conn)
    clash = find_conflicts(forms)
    shared_with = {}
    for s in clash["shared"]:
        for cid in s["forms"]:
            shared_with.setdefault(cid, set()).add(s["parameter_id"])
    out = []
    for cid, name, fields in forms:
        r = core.one(conn, "SELECT * FROM custom_forms WHERE category_id=?", (cid,))
        out.append({"category_id": cid, "name": name, "obj_code": r["obj_code"], "field_count": len(fields), "fields_extracted_at": r["fields_extracted_at"],
                    "last_error": r["last_error"], "shared_fields": len(shared_with.get(cid, ()))})
    return {"forms": out, "conflicts": clash}


def api_forms(_q):
    with core.db() as conn:
        return form_overview(conn)


def api_form_fields(q):
    cid = core.need(q, "category_id", "CategoryID")
    with core.db() as conn:
        form = core.one(conn, "SELECT * FROM custom_forms WHERE category_id=?", (cid,))
        if not form:
            raise AppError("That form is not stored.", 404)
        fields = form_fields(conn, cid)
        for f in fields:
            f["calc_class"] = calc_class(f)
            f["options"], f["options_at"] = cached_options(conn, f["parameter_id"])
        changes = core.rows(conn, "SELECT * FROM form_field_changes WHERE category_id=? ORDER BY change_id DESC LIMIT 200", (cid,))
    return {"form": form, "fields": fields, "changes": changes}


def api_form_add(body):
    cid = core.need(body, "category_id", "CategoryID")
    ensure_form(cid)
    return api_forms(None)


def api_form_refresh(body):
    """The user's own Refresh: always runs."""
    cid = body.get("category_id")
    with core.db() as conn:
        ids = [cid] if cid else [r["category_id"] for r in conn.execute("SELECT category_id FROM custom_forms ORDER BY name, category_id")]
    changes, failures = {}, {}
    for i in ids:
        try:
            changes[i] = fetch_form(i)
        except AppError as e:
            failures[i] = e.message
    return dict(api_forms(None), changes=changes, failures=failures)


def api_form_remove(body):
    """A local delete of stored form metadata. Never a call to Workfront."""
    cid = core.need(body, "category_id", "CategoryID")
    with core.db() as conn:
        used = [r[0] for r in conn.execute("SELECT d.name FROM definition_forms f JOIN definitions d ON d.definition_id=f.definition_id WHERE f.category_id=? ORDER BY d.name", (cid,))]
        if body.get("confirm") is not True:
            return {"needs_confirm": True, "used_by": used}
        conn.execute("DELETE FROM form_fields WHERE category_id=?", (cid,))
        conn.execute("DELETE FROM custom_forms WHERE category_id=?", (cid,))
    return dict(api_forms(None), removed=cid)


def api_options_refresh(body):
    pid = core.need(body, "parameter_id", "Parameter ID")
    refresh_options(pid)
    with core.db() as conn:
        options, at = cached_options(conn, pid)
    return {"parameter_id": pid, "options": options, "options_at": at}


def api_native_refresh(body):
    code = core.need(body, "obj_code", "Object type")
    refresh_native(code)
    with core.db() as conn:
        return {"obj_code": code, "fields": native_fields(conn, code), "refreshed_at": refresh_info(conn, "native:" + code)["refreshed_at"]}


GET_ROUTES = {"/api/portfolio": api_portfolio, "/api/forms": api_forms, "/api/forms/fields": api_form_fields}
POST_ROUTES = {"/api/portfolio/refresh": api_portfolio_refresh, "/api/parents/refresh": api_parents_refresh, "/api/forms/add": api_form_add,
               "/api/forms/refresh": api_form_refresh, "/api/forms/remove": api_form_remove, "/api/options/refresh": api_options_refresh,
               "/api/native/refresh": api_native_refresh}

"""The crosswalk: the persistent record of which source record became (or already is) which Workfront object, and its page. Keys, Workfront IDs, status and field names
only, never record values. Nothing here talks to Workfront. Standard library only."""
import json

import core
from core import AppError

STATUSES = ("created", "partial", "pending", "blocked", "failed")
STATUS_WORDS = {"created": "Created (green)", "partial": "Partial (amber)", "pending": "Pending", "blocked": "Blocked", "failed": "Failed"}
ORIGINS = ("loaded", "manual")
OBJECT_CODES = ("PRGM", "PROJ", "OPTASK", "TASK", "PORT")
EXISTS = ("created", "partial")          # the object is there: it can be a parent
PAGE = 200
HASH_PREFIX = "sha256:"


TEMPLATE_COLUMNS = ["source_table", "source_key", "obj_code", "obj_id", "status", "environment", "note"]
DOWNLOAD_COLUMNS = TEMPLATE_COLUMNS + ["crosswalk_id", "origin", "definition_id", "run_id", "updated_at"]
IGNORED = "#"                            # a row whose source table starts with this is an instruction or an example


def file_rows(text, required):
    """The rows of a crosswalk file (CSV, or a JSON list or {"rows": [...]}), each a dict of text with its "line". Shared by upload and purge."""
    body = (text or "").lstrip(core.BOM)
    if not body.strip():
        raise AppError("The file is empty.")
    if body.lstrip().startswith(("{", "[")):
        try:
            doc = json.loads(body)
        except ValueError:
            raise AppError("The file is not valid JSON.")
        found = doc.get("rows") if isinstance(doc, dict) else doc
        if not isinstance(found, list) or not all(isinstance(r, dict) for r in found):
            raise AppError('A JSON crosswalk file is a list of rows, or an object with such a "rows" list.')
        header = sorted({k for r in found for k in r})
        records, first = [{k: "" if v is None else str(v) for k, v in r.items()} for r in found], 1
    else:
        header, records = core.read_csv_dicts(body)
        first = 2
    missing = [c for c in required if c not in (header or [])]
    if missing and (records or not body.lstrip().startswith(("{", "["))):
        raise AppError("The file lacks the column(s): %s. Download the template." % ", ".join(missing))
    out = []
    for n, r in enumerate(records, first):
        if (r.get("source_table") or "").startswith(IGNORED):
            continue
        out.append(dict({c: r.get(c) or "" for c in DOWNLOAD_COLUMNS}, line=n))
    return out


def source_table_of(source):
    """The name a source's records are filed under: the Airtable table ID, or the label of a plain file's source."""
    return source["table_id"] if source["schema_origin"] == "airtable" else source["label"]


def stored_key(definition, key):
    """The key as the crosswalk stores it: as is, or its hash when the definition asks for that (off by default)."""
    return hashed(key) if definition.get("hash_source_key") else key


def hashed(key):
    return HASH_PREFIX + core.sha256_text(key)


def find(conn, environment, source_table, key, obj_code):
    """The row of a record, by its own key: whether that row was stored with the key as is or hashed, so that changing the setting never creates a record twice."""
    return core.one(conn, "SELECT * FROM crosswalk WHERE environment=? AND source_table=? AND source_key IN (?,?) AND obj_code=? ORDER BY crosswalk_id",
                    (environment, source_table, key, hashed(key), obj_code))


def is_present(present, key):
    """Whether a record's own key is among the stored keys, in either form."""
    return key in present or hashed(key) in present


def keys_present(conn, environment, source_table, obj_code):
    """Every key that has a crosswalk row of this kind, whatever its status: a run skips all of them."""
    return {r[0] for r in conn.execute("SELECT source_key FROM crosswalk WHERE environment=? AND source_table=? AND obj_code=?", (environment, source_table, obj_code))}


def add(conn, environment, source_table, key, obj_code, obj_id, status, origin, definition_id=None, run_id=None, note=None):
    now = core.utc_now()
    return conn.execute("INSERT INTO crosswalk(source_table, source_key, obj_code, obj_id, status, origin, environment, definition_id, run_id, created_at, updated_at, note)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (source_table, key, obj_code, obj_id, status, origin, environment, definition_id, run_id, now, now, note)).lastrowid


def settle(conn, crosswalk_id, status, error_text=None, failed_fields=None):
    conn.execute("UPDATE crosswalk SET status=?, error_text=?, failed_fields=?, updated_at=? WHERE crosswalk_id=?", (status, error_text, failed_fields, core.utc_now(), crosswalk_id))


# --------------------------------------------------------------------------
# The page
# --------------------------------------------------------------------------
def where_clause(q):
    """(SQL, parameters) for the page's filters."""
    parts, params = [], []
    for column in ("environment", "source_table", "obj_code", "status", "origin", "run_id", "definition_id"):
        if q.get(column):
            parts.append("%s=?" % column)
            params.append(q[column])
    if q.get("text"):
        like = "%" + q["text"].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        parts.append("(source_key LIKE ? ESCAPE '\\' OR obj_id LIKE ? ESCAPE '\\')")
        params += [like, like]
    return (" WHERE " + " AND ".join(parts) if parts else ""), params


ORDER = " ORDER BY environment, source_table, obj_code, source_key, crosswalk_id"


def select(conn, q):
    sql, params = where_clause(q)
    return core.rows(conn, "SELECT * FROM crosswalk" + sql + ORDER, params)


def editing_on(conn):
    return core.get_meta(conn, "crosswalk_editing") == "1"


def api_list(q):
    try:
        page = max(0, int(q.get("page") or 0))
    except ValueError:
        page = 0
    cfg, _problem = core.load_config()
    with core.db() as conn:
        sql, params = where_clause(q)
        total = conn.execute("SELECT COUNT(*) FROM crosswalk" + sql, params).fetchone()[0]
        rows = core.rows(conn, "SELECT * FROM crosswalk" + sql + ORDER + " LIMIT ? OFFSET ?", params + [PAGE, page * PAGE])
        choices = {c: [r[0] for r in conn.execute("SELECT DISTINCT %s FROM crosswalk WHERE %s IS NOT NULL ORDER BY %s" % (c, c, c))]
                   for c in ("environment", "source_table", "obj_code", "status", "origin", "run_id", "definition_id")}
        summary = core.rows(conn, "SELECT definition_id, run_id, status, COUNT(*) AS n FROM crosswalk" + sql + " GROUP BY definition_id, run_id, status ORDER BY run_id, definition_id, status", params)
        names = {r["definition_id"]: r["name"] for r in conn.execute("SELECT definition_id, name FROM definitions")}
        return {"rows": rows, "total": total, "page": page, "page_size": PAGE, "choices": choices, "summary": summary, "definitions": names, "status_words": STATUS_WORDS,
                "environment": core.workfront_host(cfg), "editing": editing_on(conn),
                "last_change": core.one(conn, "SELECT change_id, kind, file_name, applied_at FROM crosswalk_changes WHERE undone_at IS NULL ORDER BY change_id DESC LIMIT 1")}


def api_block(body):
    """Mark one row blocked: a database change only."""
    crosswalk_id = core.need_int(body, "crosswalk_id", "Row")
    with core.write_lock(), core.db() as conn:
        if not editing_on(conn):
            raise AppError("The crosswalk is read-only. Turn editing on first.", 409)
        row = core.one(conn, "SELECT * FROM crosswalk WHERE crosswalk_id=?", (crosswalk_id,))
        if not row:
            raise AppError("That crosswalk row does not exist.", 404)
        if body.get("confirm") is not True:
            return {"needs_confirm": True, "source_key": row["source_key"], "obj_id": row["obj_id"]}
        settle(conn, crosswalk_id, "blocked", row["error_text"], row["failed_fields"])
    return {"blocked": crosswalk_id}


def api_editing(body):
    on = body.get("on") is True
    with core.write_lock(), core.db() as conn:
        core.set_meta(conn, "crosswalk_editing", "1" if on else "0")
    return {"editing": on}


GET_ROUTES = {"/api/crosswalk": api_list}
POST_ROUTES = {"/api/crosswalk/block": api_block, "/api/crosswalk/editing": api_editing}

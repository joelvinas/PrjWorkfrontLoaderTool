#!/usr/bin/env python3
"""PrjWorkfrontLoaderTool: the local web app. Run with `python src/server.py` and open http://127.0.0.1:8770. Standard library only.

This file holds the database DDL (identical to sql/DatabaseSchemaLibrary.sql), database bootstrap, the Setup and call-log requests, the fixed page map and the HTTP
handler. Each page's logic lives in its own module in src/, which offers GET_ROUTES and POST_ROUTES."""
import json
import os
import re
import sqlite3
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import core
from core import AppError, Download
import demo
import deliverables
import reconcile
import purge
import crosswalk_files
import crosswalk
import push
import validation
import optionsmap
import calcfields
import fieldmap
import definitions
import airtablemeta
import sources
import refdata

HOST = "127.0.0.1"                       # never anything else
DEFAULT_PORT = 8770
APP_VERSION = "1.0"
MAX_BODY_BYTES = 25 * 1024 * 1024
DATA_NOTE = "Put the CSV and JSON files you want to load in this folder. The tool reads them; it never copies, changes or deletes them. Nothing here is committed to git.\n"

DDL = r'''-- PrjWorkfrontLoaderTool database. Identical to the DDL embedded in src/server.py (a test checks it).
-- No table here holds source record values, with one approved exception: option_value_map (the user's stored option mappings).

-- 1. Settings and the API call log
CREATE TABLE app_meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE api_call_log (
    call_id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    source_system TEXT NOT NULL,
    purpose TEXT NOT NULL,
    http_method TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    attempt INTEGER NOT NULL,
    http_status INTEGER,
    success INTEGER NOT NULL,
    duration_ms INTEGER,
    records_returned INTEGER,
    error_message TEXT,
    run_id INTEGER
);

CREATE INDEX idx_api_call_log_run ON api_call_log(run_id);

-- 2. Reference data from Workfront (the cache: configuration names and IDs only)
CREATE TABLE cache_refreshes (
    cache_key TEXT PRIMARY KEY,
    refreshed_at TEXT NOT NULL,
    item_count INTEGER NOT NULL,
    changes_json TEXT
);

CREATE TABLE portfolios (
    portfolio_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    refreshed_at TEXT NOT NULL
);

CREATE TABLE parent_objects (
    obj_code TEXT NOT NULL,
    obj_id TEXT NOT NULL,
    name TEXT NOT NULL,
    refreshed_at TEXT NOT NULL,
    PRIMARY KEY (obj_code, obj_id)
);

CREATE TABLE custom_forms (
    category_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    obj_code TEXT,
    fields_extracted_at TEXT NOT NULL,
    last_error TEXT
);

CREATE TABLE form_fields (
    category_id TEXT NOT NULL REFERENCES custom_forms(category_id) ON DELETE CASCADE,
    parameter_id TEXT NOT NULL,
    name TEXT NOT NULL,
    label TEXT,
    data_type TEXT,
    display_type TEXT,
    required INTEGER NOT NULL DEFAULT 0,
    custom_expression TEXT,
    form_order INTEGER,
    PRIMARY KEY (category_id, parameter_id)
);

CREATE INDEX idx_form_fields_parameter ON form_fields(parameter_id);

CREATE TABLE form_field_changes (
    change_id INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id TEXT NOT NULL,
    parameter_id TEXT NOT NULL,
    change_type TEXT NOT NULL,
    old_name TEXT,
    new_name TEXT,
    old_label TEXT,
    new_label TEXT,
    old_value TEXT,
    new_value TEXT,
    extracted_at TEXT NOT NULL
);

CREATE TABLE parameter_option_pulls (
    parameter_id TEXT PRIMARY KEY,
    extracted_at TEXT NOT NULL,
    option_count INTEGER NOT NULL
);

CREATE TABLE parameter_options (
    parameter_id TEXT NOT NULL,
    option_id TEXT NOT NULL,
    name TEXT NOT NULL,
    label TEXT,
    value TEXT,
    is_default INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER,
    extracted_at TEXT NOT NULL,
    PRIMARY KEY (parameter_id, option_id)
);

CREATE TABLE native_fields (
    obj_code TEXT NOT NULL,
    field_name TEXT NOT NULL,
    label TEXT NOT NULL,
    data_type TEXT NOT NULL,
    display_type TEXT NOT NULL,
    required INTEGER NOT NULL DEFAULT 0,
    max_length INTEGER,
    extracted_at TEXT NOT NULL,
    PRIMARY KEY (obj_code, field_name)
);

-- 3. Source metadata (never record values)
CREATE TABLE source_tables (
    source_id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT NOT NULL,
    kind TEXT NOT NULL,
    file_path TEXT NOT NULL,
    file_size INTEGER NOT NULL,
    modified_at TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    baseline_at TEXT NOT NULL,
    schema_origin TEXT NOT NULL,
    schema_file_path TEXT,
    schema_sha256 TEXT,
    table_id TEXT,
    table_name TEXT,
    record_count INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE source_fields (
    source_id INTEGER NOT NULL REFERENCES source_tables(source_id) ON DELETE CASCADE,
    source_uid TEXT NOT NULL,
    name TEXT NOT NULL,
    type TEXT NOT NULL,
    position INTEGER NOT NULL,
    discard INTEGER NOT NULL DEFAULT 0,
    loadable INTEGER NOT NULL DEFAULT 1,
    nullable INTEGER,
    type_rule TEXT,
    field_class TEXT NOT NULL,
    source_type_raw TEXT,
    source_expression TEXT,
    referenced_uids_json TEXT,
    lookup_link_field TEXT,
    lookup_table TEXT,
    lookup_field TEXT,
    rollup_function TEXT,
    unsupported_reason TEXT,
    PRIMARY KEY (source_id, source_uid)
);

-- 4. Load definitions and mapping
CREATE TABLE definitions (
    definition_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    obj_code TEXT NOT NULL,
    source_id INTEGER REFERENCES source_tables(source_id),
    key_uid TEXT,
    parent_mode TEXT,
    parent_obj_type TEXT,
    parent_obj_id TEXT,
    relationship_file_path TEXT,
    relationship_sha256 TEXT,
    bypass_required_custom INTEGER NOT NULL DEFAULT 1,
    hash_source_key INTEGER NOT NULL DEFAULT 0,
    mapping_version INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE definition_forms (
    definition_id INTEGER NOT NULL REFERENCES definitions(definition_id) ON DELETE CASCADE,
    category_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (definition_id, category_id)
);

CREATE UNIQUE INDEX idx_definition_one_primary ON definition_forms(definition_id) WHERE is_primary = 1;

CREATE TABLE filters (
    filter_id INTEGER PRIMARY KEY AUTOINCREMENT,
    definition_id INTEGER NOT NULL REFERENCES definitions(definition_id) ON DELETE CASCADE,
    source_uid TEXT NOT NULL,
    operator TEXT NOT NULL,
    value TEXT,
    position INTEGER NOT NULL
);

CREATE TABLE field_map (
    definition_id INTEGER NOT NULL REFERENCES definitions(definition_id) ON DELETE CASCADE,
    source_uid TEXT NOT NULL,
    target_kind TEXT,
    target_ref TEXT,
    target_form_category_id TEXT,
    target_display_type TEXT,
    discard INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (definition_id, source_uid)
);

CREATE UNIQUE INDEX idx_field_map_one_source ON field_map(definition_id, target_ref) WHERE target_ref IS NOT NULL;

CREATE TABLE derived_fields (
    definition_id INTEGER NOT NULL REFERENCES definitions(definition_id) ON DELETE CASCADE,
    source_uid TEXT NOT NULL,
    name TEXT NOT NULL,
    expression_json TEXT NOT NULL,
    PRIMARY KEY (definition_id, source_uid)
);

CREATE TABLE field_conversions (
    definition_id INTEGER NOT NULL REFERENCES definitions(definition_id) ON DELETE CASCADE,
    target_ref TEXT NOT NULL,
    converter TEXT,
    settings_json TEXT,
    option_case_sensitive INTEGER NOT NULL DEFAULT 0,
    bool_true_option_id TEXT,
    bool_false_option_id TEXT,
    PRIMARY KEY (definition_id, target_ref)
);

CREATE TABLE field_map_snapshots (
    snapshot_id INTEGER PRIMARY KEY AUTOINCREMENT,
    definition_id INTEGER NOT NULL REFERENCES definitions(definition_id) ON DELETE CASCADE,
    taken_at TEXT NOT NULL,
    reason TEXT NOT NULL,
    mapping_json TEXT NOT NULL
);

CREATE TABLE calc_dispositions (
    definition_id INTEGER NOT NULL REFERENCES definitions(definition_id) ON DELETE CASCADE,
    source_uid TEXT NOT NULL,
    disposition TEXT NOT NULL,
    note TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (definition_id, source_uid)
);

-- 5. The one approved exception: the user's stored option mappings (source values, call-outs only)
CREATE TABLE option_value_map (
    option_map_id INTEGER PRIMARY KEY AUTOINCREMENT,
    definition_id INTEGER NOT NULL REFERENCES definitions(definition_id) ON DELETE CASCADE,
    target_ref TEXT NOT NULL,
    source_value_key TEXT NOT NULL,
    source_value_display TEXT NOT NULL,
    option_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (definition_id, target_ref, source_value_key)
);

-- 6. Validation results: summaries and counts only
CREATE TABLE validation_runs (
    validation_run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    definition_id INTEGER NOT NULL REFERENCES definitions(definition_id) ON DELETE CASCADE,
    run_at TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    mapping_version INTEGER NOT NULL,
    settings_fingerprint TEXT NOT NULL,
    rows_total INTEGER NOT NULL,
    rows_selected INTEGER NOT NULL,
    rows_with_problem INTEGER NOT NULL,
    rows_with_warning_only INTEGER NOT NULL,
    rows_clean INTEGER NOT NULL,
    rows_bypassed INTEGER NOT NULL,
    fields_green INTEGER NOT NULL,
    fields_yellow INTEGER NOT NULL,
    fields_red INTEGER NOT NULL,
    calc_fields_undecided INTEGER NOT NULL,
    unsupported_fields INTEGER NOT NULL,
    acknowledged_warnings INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE validation_field_results (
    validation_run_id INTEGER NOT NULL REFERENCES validation_runs(validation_run_id) ON DELETE CASCADE,
    target_ref TEXT NOT NULL,
    source_uid TEXT,
    rows_total INTEGER NOT NULL,
    rows_ok INTEGER NOT NULL,
    rows_converted INTEGER NOT NULL,
    rows_trim_changed INTEGER NOT NULL,
    rows_case_changed INTEGER NOT NULL,
    rows_user_mapped INTEGER NOT NULL,
    rows_unresolved INTEGER NOT NULL,
    distinct_unresolved INTEGER NOT NULL,
    rows_blank INTEGER NOT NULL,
    rows_blank_bypassed INTEGER NOT NULL,
    rows_warning INTEGER NOT NULL,
    rows_problem INTEGER NOT NULL,
    status TEXT NOT NULL,
    converter TEXT,
    options_extracted_at TEXT,
    calc_class TEXT,
    PRIMARY KEY (validation_run_id, target_ref)
);

CREATE TABLE validation_issue_counts (
    validation_run_id INTEGER NOT NULL REFERENCES validation_runs(validation_run_id) ON DELETE CASCADE,
    target_ref TEXT NOT NULL,
    issue_code TEXT NOT NULL,
    row_count INTEGER NOT NULL,
    PRIMARY KEY (validation_run_id, target_ref, issue_code)
);

-- 7. Runs and relationships
CREATE TABLE load_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    definition_id INTEGER NOT NULL,
    environment TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    requested TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    validation_run_id INTEGER,
    stop_on_failed_record INTEGER NOT NULL,
    stop_on_failed_field INTEGER NOT NULL,
    rows_selected INTEGER NOT NULL DEFAULT 0,
    rows_created INTEGER NOT NULL DEFAULT 0,
    rows_amber INTEGER NOT NULL DEFAULT 0,
    rows_failed INTEGER NOT NULL DEFAULT 0,
    rows_blocked INTEGER NOT NULL DEFAULT 0,
    rows_skipped INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    stop_reason TEXT
);

CREATE TABLE load_run_rows (
    run_id INTEGER NOT NULL REFERENCES load_runs(run_id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    source_key TEXT NOT NULL,
    status TEXT NOT NULL,
    obj_id TEXT,
    error_text TEXT,
    failed_fields TEXT,
    PRIMARY KEY (run_id, position)
);

CREATE TABLE crosswalk (
    crosswalk_id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_table TEXT NOT NULL,
    source_key TEXT NOT NULL,
    obj_code TEXT NOT NULL,
    obj_id TEXT,
    status TEXT NOT NULL,
    origin TEXT NOT NULL,
    environment TEXT NOT NULL,
    definition_id INTEGER,
    run_id INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    error_text TEXT,
    failed_fields TEXT,
    note TEXT,
    UNIQUE (environment, source_table, source_key, obj_code)
);

CREATE INDEX idx_crosswalk_obj ON crosswalk(obj_id);

CREATE TABLE crosswalk_changes (
    change_id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    file_name TEXT NOT NULL,
    applied_at TEXT NOT NULL,
    environment TEXT NOT NULL,
    mode TEXT NOT NULL,
    rows_added INTEGER NOT NULL,
    rows_changed INTEGER NOT NULL,
    rows_skipped INTEGER NOT NULL,
    rows_rejected INTEGER NOT NULL,
    changes_json TEXT NOT NULL,
    undone_at TEXT
);

CREATE TABLE crosswalk_purged (
    purged_row_id INTEGER PRIMARY KEY AUTOINCREMENT,
    purge_id TEXT NOT NULL,
    purged_at TEXT NOT NULL,
    file_name TEXT NOT NULL,
    crosswalk_id INTEGER NOT NULL,
    source_table TEXT NOT NULL,
    source_key TEXT NOT NULL,
    obj_code TEXT NOT NULL,
    obj_id TEXT,
    status TEXT NOT NULL,
    origin TEXT NOT NULL,
    environment TEXT NOT NULL,
    definition_id INTEGER,
    run_id INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    error_text TEXT,
    failed_fields TEXT,
    note TEXT,
    restored_at TEXT
);
'''


def _split_statements(ddl):
    out, buf = [], ""
    for line in ddl.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            out.append(buf.strip())
            buf = ""
    return out


def _expected():
    mem = sqlite3.connect(":memory:")
    mem.executescript(DDL)
    tables = [r[0] for r in mem.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    columns = {t: [r[1] for r in mem.execute('PRAGMA table_info("%s")' % t)] for t in tables}
    mem.close()
    return tables, columns


EXPECTED_TABLES, EXPECTED_COLUMNS = _expected()


# --------------------------------------------------------------------------
# Database bootstrap
# --------------------------------------------------------------------------
def inspect_db(conn):
    """(problem or '', {table: row count})"""
    present = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    missing = [t for t in EXPECTED_TABLES if t not in present]
    for t in EXPECTED_TABLES:
        if t in present:
            have = {r[1] for r in conn.execute('PRAGMA table_info("%s")' % t)}
            missing += ["%s.%s" % (t, c) for c in EXPECTED_COLUMNS[t] if c not in have]
    if missing:
        return ("This database lacks: %s. If it is a loader database from an older version, run: python sql/apply_migrations.py <path>. "
                "Otherwise choose another file." % ", ".join(missing[:12])), {}
    return "", {t: conn.execute('SELECT COUNT(*) FROM "%s"' % t).fetchone()[0] for t in EXPECTED_TABLES}


def create_db(path):
    if os.path.exists(path) and os.path.getsize(path) > 0:
        raise AppError("That file already exists. Connect to it, or choose a new file name.")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = core.open_db(path)
    try:
        conn.executescript("BEGIN;\n" + DDL + "\nCOMMIT;")
    finally:
        conn.close()


def connect_db(path):
    if not os.path.isfile(path):
        raise AppError("There is no file at that path. Use Create to make a new database.", 404)
    try:
        conn = core.open_db(path)
        try:
            problem, _counts = inspect_db(conn)
        finally:
            conn.close()
    except sqlite3.Error as e:
        raise AppError("That file could not be opened as a database (%s)." % type(e).__name__)
    if problem:
        raise AppError(problem)
    core.STATE["db_path"] = path


def bootstrap():
    """On start: make data_input/ and the database if they are missing, then connect. Returns '' or a plain problem."""
    os.makedirs(core.data_dir(), exist_ok=True)
    note = os.path.join(core.data_dir(), "README.txt")
    if not os.path.exists(note):
        with open(note, "w", encoding="utf-8") as f:
            f.write(DATA_NOTE)
    cfg, _problem = core.load_config()
    path = core.resolve_path(cfg["db_path"])
    try:
        if not os.path.isfile(path):
            create_db(path)
        connect_db(path)
    except (AppError, OSError, sqlite3.Error) as e:
        return getattr(e, "message", str(e))
    return ""


# --------------------------------------------------------------------------
# Setup page and call log
# --------------------------------------------------------------------------
def api_status(_q):
    cfg, problem = core.load_config()
    wf, at = cfg["workfront"], cfg["airtable"]
    db_info = {"path": core.STATE["db_path"], "connected": bool(core.STATE["db_path"]), "problem": "", "counts": {}}
    file_backed = False
    if core.STATE["db_path"]:
        with core.db() as conn:
            db_info["problem"], db_info["counts"] = inspect_db(conn)
            file_backed = core.get_meta(conn, "staging_file_backed") == "1"
    return {"version": APP_VERSION, "pages": sorted(PAGES), "demo": bool(os.environ.get("LOADER_DEMO")), "demo_hint": os.environ.get("LOADER_DEMO_HINT", ""), "working_folder": core.home(), "data_folder": core.data_dir(),
            "export_folder": core.export_dir(), "manifest_folder": core.manifest_dir(),
            "config": {"problem": problem, "workfront_url": wf["base_url"], "host": core.workfront_host(cfg), "api_version": wf["api_version"],
                       "workfront_key": bool(wf["api_key"]), "production": bool(wf.get("production")),
                       "push_allowed": core.push_allowed(cfg), "airtable_token": bool(at["token"]), "airtable_base_id": at["base_id"]},
            "db": db_info, "staging": {"file_backed": file_backed}}


def api_db_connect(body):
    connect_db(core.resolve_path(core.need(body, "path", "Database path")))
    return api_status(None)


def api_db_create(body):
    path = core.resolve_path(core.need(body, "path", "Database path"))
    create_db(path)
    connect_db(path)
    return api_status(None)


CACHE_TABLES = ("form_field_changes", "form_fields", "custom_forms", "parameter_options", "parameter_option_pulls", "native_fields", "parent_objects",
                "portfolios", "cache_refreshes")


def api_cache_clear(body):
    if body.get("confirm") is not True:
        raise AppError("Confirm that the reference-data cache should be cleared.")
    with core.db() as conn:
        for t in CACHE_TABLES:
            conn.execute('DELETE FROM "%s"' % t)
    return {"cleared": True}


def api_staging_settings(body):
    with core.db() as conn:
        core.set_meta(conn, "staging_file_backed", "1" if body.get("file_backed") else "0")
    return api_status(None)


def api_calllog(q):
    where, args = [], []
    if q.get("failures") == "1":
        where.append("success=0")
    if q.get("run_id"):
        where.append("run_id=?")
        args.append(core.need_int(q, "run_id"))
    if q.get("system") in ("workfront", "airtable"):
        where.append("source_system=?")
        args.append(q["system"])
    w = (" WHERE " + " AND ".join(where)) if where else ""
    with core.db() as conn:
        found = core.rows(conn, "SELECT * FROM api_call_log%s ORDER BY call_id DESC LIMIT 500" % w, args)
        total = conn.execute("SELECT COUNT(*), COALESCE(SUM(success),0) FROM api_call_log%s" % w, args).fetchone()
    return {"calls": found, "total": total[0], "succeeded": total[1]}


def api_export_file(q):
    """Hand one file from the export folder to the browser. Only a plain file name is accepted: nothing from the request is joined as a path."""
    name = q.get("name") or ""
    if not core.SAFE_FILE_RE.match(name):
        raise AppError("That export file name is not allowed.", 404)
    path = os.path.join(core.export_dir(), name)
    if not os.path.isfile(path):
        raise AppError("That export file does not exist (it may have been moved).", 404)
    kinds = {".csv": "text/csv; charset=utf-8", ".json": "application/json; charset=utf-8", ".html": "text/html; charset=utf-8", ".zip": "application/zip"}
    with open(path, "rb") as f:
        return Download(f.read(), kinds.get(os.path.splitext(name)[1], "application/octet-stream"), name)


# --------------------------------------------------------------------------
# Pages and routes
# --------------------------------------------------------------------------
HTML = "text/html; charset=utf-8"
JS = "application/javascript; charset=utf-8"
CSS = "text/css; charset=utf-8"
# Fixed list: a request path maps to one named file under web/. Nothing from the request is ever joined into a file path.
PAGES = {"/": "setup", "/setup": "setup", "/log": "log", "/portfolio": "portfolio", "/custom-forms": "custom-forms", "/source": "source", "/definition": "definition", "/field-mapping": "field-mapping", "/calculated-fields": "calculated-fields", "/options-mapping": "options-mapping", "/field-validation": "field-validation", "/load": "load", "/crosswalk": "crosswalk", "/crosswalk/purge": "crosswalk-purge", "/reconciliation": "reconciliation"}
STATIC = {path: ("pages/%s.html" % name, HTML) for path, name in PAGES.items()}
STATIC.update({"/%s.js" % name: ("js/%s.js" % name, JS) for name in set(PAGES.values())})
STATIC.update({"/style.css": ("css/style.css", CSS), "/common.js": ("js/common.js", JS)})

GET_ROUTES = {"/api/status": api_status, "/api/calllog": api_calllog, "/api/export/file": api_export_file}
POST_ROUTES = {"/api/db/connect": api_db_connect, "/api/db/create": api_db_create, "/api/cache/clear": api_cache_clear, "/api/staging/settings": api_staging_settings}
PAGE_MODULES = [refdata, sources, airtablemeta, definitions, fieldmap, calcfields, optionsmap, validation, push, crosswalk, crosswalk_files, purge, reconcile, deliverables]
for _m in PAGE_MODULES:
    GET_ROUTES.update(getattr(_m, "GET_ROUTES", {}))
    POST_ROUTES.update(getattr(_m, "POST_ROUTES", {}))


class Handler(BaseHTTPRequestHandler):
    server_version = "WorkfrontLoader/1.0"

    def log_message(self, fmt, *args):       # keep the console quiet; never print headers or query strings
        pass

    def _send(self, status, data, ctype, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status, payload):
        text = json.dumps(payload, ensure_ascii=False)
        for secret in core.secrets_in_config():            # the last line of defence: a key or token never reaches the browser
            text = text.replace(secret, "[secret hidden]")
        self._send(status, text.encode("utf-8", "replace"), "application/json; charset=utf-8")

    def _guard(self, post):
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        if host not in ("127.0.0.1", "localhost"):
            self._json(403, {"error": "Requests must use http://127.0.0.1 or http://localhost."})
            return False
        if post:
            origin = self.headers.get("Origin")
            if origin:
                o = urlparse(origin)
                if (o.hostname or "").lower() not in ("127.0.0.1", "localhost") or (o.port or 80) != self.server.server_port:
                    self._json(403, {"error": "Cross-site requests are not allowed."})
                    return False
            if not (self.headers.get("Content-Type") or "").lower().startswith("application/json"):
                self._json(415, {"error": "Requests must be JSON."})
                return False
        return True

    def _run(self, fn, arg):
        try:
            result = fn(arg)
            if isinstance(result, Download):
                self._send(200, result.data, result.content_type, {"Content-Disposition": 'attachment; filename="%s"' % result.file_name})
            else:
                self._json(200, result)
        except AppError as e:
            self._json(e.status, dict({"error": core.scrub(e.message)}, **e.extra))
        except sqlite3.Error as e:
            self._json(500, {"error": "Database error: %s" % core.scrub(e)})
        except Exception as e:                              # an unexpected fault: the type and place only, since a message could repeat a value
            frames = traceback.extract_tb(e.__traceback__)
            where = "%s line %d" % (os.path.basename(frames[-1].filename), frames[-1].lineno) if frames else "?"
            print("Unexpected %s at %s" % (type(e).__name__, where), file=sys.stderr)
            if os.environ.get("LOADER_TRACE"):
                traceback.print_exc()
            self._json(500, {"error": "Unexpected error (%s at %s). Nothing else is shown, so no value is repeated." % (type(e).__name__, where)})

    def do_GET(self):
        if not self._guard(False):
            return
        u = urlparse(self.path)
        if u.path in STATIC:
            name, ctype = STATIC[u.path]
            try:
                with open(os.path.join(core.BASE_DIR, "web", name), "rb") as f:
                    self._send(200, f.read(), ctype)
            except OSError:
                self._json(404, {"error": "%s is missing from the web folder." % name})
            return
        fn = GET_ROUTES.get(u.path)
        if not fn:
            self._json(404, {"error": "Not found."})
            return
        self._run(fn, {k: v[0] for k, v in parse_qs(u.query).items()})

    def do_POST(self):
        if not self._guard(True):
            return
        fn = POST_ROUTES.get(urlparse(self.path).path)
        if not fn:
            self._json(404, {"error": "Not found."})
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n > MAX_BODY_BYTES:
            self._json(413, {"error": "That upload is too large (limit 25 MB)."})
            return
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            self._json(400, {"error": "The request was not valid JSON."})
            return
        self._run(fn, body)


def make_server(port):
    httpd = ThreadingHTTPServer((HOST, port), Handler)
    httpd.daemon_threads = True
    return httpd


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    mocks = demo.start() if "--demo" in argv else []
    try:
        serve(int(os.environ.get("PORT") or (demo.APP_PORT if mocks else DEFAULT_PORT)))
    finally:
        demo.stop(mocks)


def serve(port):
    problem = bootstrap()
    try:
        httpd = make_server(port)
    except OSError:
        print("Port %d is already in use. Close the other program, or set PORT to another number." % port)
        sys.exit(1)
    cfg, cfg_problem = core.load_config()
    print("Workfront loader")
    print("  Open:      http://127.0.0.1:%d" % port)
    print("  Workfront: %s" % (core.workfront_host(cfg) if cfg["workfront"]["api_key"] else "not configured. %s" % cfg_problem))
    print("  Database:  %s" % (core.STATE["db_path"] or "not connected. %s" % problem))
    print("  Press Ctrl+C to stop.", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()

"""The /load page and the staged push: preflight, then one record, the next ten, or any count of the records that have no crosswalk row yet. Each record is created,
given its forms and then its custom values; the crosswalk row is written as soon as Workfront returns an ID. The tool never deletes, never updates a record it already
loaded and never retries a create whose answer was lost. Values live in memory and in the requests only. Standard library only."""
import threading

import converters as cv
import core
import crosswalk
import definitions
import engine
import refdata
import sources
import validation
import workfront as wf
from core import AppError

PARENT_FIELDS = {"PORT": "portfolioID", "PRGM": "programID", "PROJ": "projectID", "TASK": "parentID"}
ROW_WORDS = {"created": "Created (green)", "partial": "Partial (amber)", "failed": "Failed (red): treated as not added", "blocked": "Blocked: not sent", "pending": "In flight"}
LOST = "No usable answer: the object may or may not exist. Check the reconciliation list before running this record again."

_lock = threading.Lock()
_active = {}                              # run_id -> {"cancel": Event, "thread": Thread}


def active_run():
    with _lock:
        for run_id, a in _active.items():
            if a["thread"].is_alive():
                return run_id
    return None


# --------------------------------------------------------------------------
# What one record sends
# --------------------------------------------------------------------------
class Prepared(object):
    """Everything one record would send: native values for the create, custom values for the write, and why it cannot be sent."""

    def __init__(self, record, key):
        self.record, self.key = record, key
        self.native, self.custom, self.problems = {}, [], []          # custom: [(DE name, value)]
        self.parent = None                                            # (obj_code, obj_id)


def prepare_record(plan, record, key):
    out = Prepared(record, key)
    if record.key is None:
        out.problems.append(cv.ISSUE_WORDS["no_source_key"])
    bypass = bool(plan.definition["bypass_required_custom"])
    used = set()
    for f in plan.fields:
        target = f["target"]
        if target is None:
            continue                                  # a target that no longer exists is left out
        used.add(f["ref"])
        result = engine.convert(f, record.value(f))
        if result["blank"]:
            if target["required_native"] or (target["kind"] == "custom" and target["required"] and not bypass):
                out.problems.append("%s: %s" % (target["name"], cv.ISSUE_WORDS["required_missing"]))
            continue
        if result["issues"]:
            out.problems.append("%s: %s" % (target["name"], ", ".join(cv.ISSUE_WORDS[c] for c in result["issues"])))
            continue
        if result["send"] is None:
            continue
        if target["kind"] == "native":
            out.native[target["name"]] = result["send"]
        else:
            out.custom.append((target["name"], result["send"]))
    for target in plan.targets:
        if target["ref"] not in used and (target["required_native"] or (target["kind"] == "custom" and target["required"] and not bypass)):
            out.problems.append("%s: %s" % (target["name"], cv.ISSUE_WORDS["required_missing"]))
    return out


def create_body(definition, forms, prepared):
    """The body of the create call: native values, the primary form and the parent."""
    body = dict(prepared.native)
    primary = next((f for f in forms if f["is_primary"]), None)
    if primary:
        body["categoryID"] = primary["category_id"]
    if prepared.parent:
        kind, obj_id = prepared.parent[0], prepared.parent[1]
        body[PARENT_FIELDS[kind]] = obj_id
        if kind == "TASK":
            body["projectID"] = prepared.parent[2]
    return body


def fixed_parent(definition):
    if (definition["parent_mode"] or "") == "fixed" and definition["parent_obj_id"]:
        return (definition["parent_obj_type"], definition["parent_obj_id"])
    return None


# --------------------------------------------------------------------------
# Preflight
# --------------------------------------------------------------------------
class Job(object):
    """A definition read and ready: the plan, the selected records and which of them still have no crosswalk row."""


def environment():
    cfg, _problem = core.load_config()
    return core.workfront_host(cfg), cfg


def inspect(definition_id):
    """The preflight, with no API call. Returns (checks, job or None). A check: {ok, message, href}."""
    checks = []

    def check(ok, good, bad, href=None):
        checks.append({"ok": bool(ok), "message": good if ok else bad, "href": None if ok or not href else "%s?definition=%d" % (href, definition_id)})
        return bool(ok)
    host, cfg = environment()
    with core.db() as conn:
        definition = definitions.get(conn, definition_id)
        blocked = definitions.blockers(conn, definition)
    check(not blocked, "The definition is complete.", " ".join(b["message"] for b in blocked), "/definition")
    configured = check(cfg["workfront"]["base_url"] and cfg["workfront"]["api_key"], "Workfront is configured: %s." % host,
                       "Workfront is not configured: set workfront.base_url and workfront.api_key in config.json.", "/setup")
    if configured:
        check(core.push_allowed(cfg), "A push to %s is allowed." % host,
              "A push to %s is refused: only this machine (the mock) is allowed until workfront.allow_push is set to true in config.json." % host, "/setup")
    if any(b["blocks"] for b in blocked):
        return checks, None
    with core.db() as conn:
        source = sources.get_source(conn, definition["source_id"])
        result = validation.state(conn, definition)
    if not check(sources.file_status(source)["state"] == "same", "The data file is unchanged.", "The data file changed or is missing: accept it on the Source page.", "/source"):
        return checks, None
    run = result["run"]
    if check(run, "The data has been validated.", "The data has not been validated yet.", "/field-validation"):
        check(not result["stale"], "The validation is current.", "The validation is stale: %s. Run it again." % "; ".join(result["stale"]), "/field-validation")
        check(not run["fields_red"], "No field is red.", "%d field(s) are red: fix them before a load." % run["fields_red"], "/field-validation")
        check(not result["needs_acknowledgement"] or run["acknowledged_warnings"], "Warnings are acknowledged (or there are none).",
              "The warnings are not acknowledged yet.", "/field-validation")
    job = Job()
    job.environment, job.production = host, bool(cfg["workfront"].get("production"))
    with core.db() as conn:
        job.definition = definition
        job.plan = engine.Plan(conn, definition)
        job.forms = definitions.forms_of(conn, definition["definition_id"])
    with sources.open_staging(job.plan.source, job.plan.source_fields) as stage:
        job.records, job.total = engine.read(job.plan, stage)
    engine.settle_dates(job.plan, job.records)
    job.source_table = crosswalk.source_table_of(job.plan.source)
    keys = [r.key for r in job.records]
    empty, doubled = sum(1 for k in keys if k is None), len(keys) - len(set(keys)) - max(0, sum(1 for k in keys if k is None) - 1)
    check(not empty and doubled <= 0, "Every selected record has its own key.", "%d record(s) have no key and %d share a key with another record." % (empty, max(0, doubled)), "/field-validation")
    resolve_parents(job, check)
    with core.db() as conn:
        present = crosswalk.keys_present(conn, host, job.source_table, definition["obj_code"])
    job.waiting = [r for r in job.records if r.key is not None and not crosswalk.is_present(present, r.key)]
    job.in_crosswalk = sum(1 for r in job.records if r.key is not None) - len(job.waiting)
    return checks, job


def resolve_parents(job, check):
    """Fill job.parents: {record_id: parent or None} and job.order (the records in the order they must be loaded)."""
    mode = job.definition["parent_mode"] or ""
    job.parents, job.parent_problems = {}, {}
    if mode == "file":
        check(False, "", "Loading with a relationship file is not available yet.", "/definition")
        return
    parent = fixed_parent(job.definition)
    if parent and parent[0] == "TASK":
        check(False, "", "A fixed parent task is not supported: use a relationship file, or a project as the parent.", "/definition")
    job.parents = {r.record_id: parent for r in job.records}


# --------------------------------------------------------------------------
# The run
# --------------------------------------------------------------------------
def _row(conn, run_id, position, key, status, obj_id=None, error=None, failed=None):
    conn.execute("INSERT OR REPLACE INTO load_run_rows(run_id, position, source_key, status, obj_id, error_text, failed_fields) VALUES (?,?,?,?,?,?,?)",
                 (run_id, position, key, status, obj_id, error, failed))


def _count(conn, run_id, column):
    conn.execute("UPDATE load_runs SET %s=%s+1 WHERE run_id=?" % (column, column), (run_id,))


def send_record(job, run_id, position, record):
    """Load one record. Returns (status, systemic reason or None)."""
    definition = job.definition
    key = crosswalk.stored_key(definition, record.key)
    code = definition["obj_code"]
    with core.db() as conn:
        if crosswalk.find(conn, job.environment, job.source_table, record.key, code):
            return "skipped", None
    prepared = prepare_record(job.plan, record, key)
    parent, why = parent_for(job, record, run_id)
    prepared.parent = parent
    if why:
        prepared.problems.append(why)
    if prepared.problems:
        with core.write_lock(), core.db() as conn:
            _row(conn, run_id, position, key, "blocked", error="Not sent. " + "; ".join(prepared.problems))
            _count(conn, run_id, "rows_blocked")
        return "blocked", None
    with core.write_lock(), core.db() as conn:
        _row(conn, run_id, position, key, "pending")
    try:
        obj_id = wf.create(code, create_body(definition, job.forms, prepared), run_id)
    except core.ApiError as e:
        message = e.message + (" " + LOST if e.systemic and (e.http_status is None or e.http_status < 400 or e.http_status in (502, 504)) else "")
        with core.write_lock(), core.db() as conn:
            _row(conn, run_id, position, key, "failed", error=message)
            _count(conn, run_id, "rows_failed")
        return "failed", e.message if e.systemic else None
    with core.write_lock(), core.db() as conn:
        # the object exists: record it before anything else can go wrong
        crosswalk_id = crosswalk.add(conn, job.environment, job.source_table, key, code, obj_id, "partial", "loaded", definition["definition_id"], run_id,
                                     note="forms and values not confirmed yet")
        _row(conn, run_id, position, key, "pending", obj_id)
    failed, errors, systemic = finish_object(job, code, obj_id, prepared, run_id)
    status = "partial" if failed else "created"
    error = "; ".join(errors) or None
    with core.write_lock(), core.db() as conn:
        crosswalk.settle(conn, crosswalk_id, status, error, ", ".join(failed) or None)
        conn.execute("UPDATE crosswalk SET note=NULL WHERE crosswalk_id=?", (crosswalk_id,))
        _row(conn, run_id, position, key, status, obj_id, error, ", ".join(failed) or None)
        _count(conn, run_id, "rows_amber" if failed else "rows_created")
    return status, systemic


def finish_object(job, code, obj_id, prepared, run_id):
    """Attach the forms (when more than one) and write the custom values. Returns (failed field names, error texts, systemic reason or None)."""
    failed, errors = [], []
    names = [n for n, _v in prepared.custom]
    if len(job.forms) > 1:
        try:
            wf.assign_categories(code, obj_id, [f["category_id"] for f in job.forms], run_id)
        except core.ApiError as e:
            failed.append("forms (assignCategories)")
            errors.append(e.message)
            if e.systemic:
                return failed + names, errors, e.message
    if not prepared.custom:
        return failed, errors, None
    try:
        wf.update(code, obj_id, dict(prepared.custom), run_id)
        return failed, errors, None
    except core.ApiError as e:
        if e.systemic:
            return failed + names, errors + [e.message], e.message
        errors.append(e.message)
    # Workfront refused the write as a whole: send the fields one at a time to find which it refuses.
    for i, (name, value) in enumerate(prepared.custom):
        try:
            wf.update(code, obj_id, {name: value}, run_id)
        except core.ApiError as e:
            failed.append(name)
            if e.systemic:
                return failed + names[i + 1:], errors + [e.message], e.message
    return failed, errors if failed else [], None


def parent_for(job, record, run_id):
    """(parent or None, why it cannot be sent or None)."""
    return job.parents.get(record.record_id), job.parent_problems.get(record.record_id)


def run_records(job, run_id, chosen, stop_record, stop_field, cancel):
    status, reason = "finished", None
    try:
        for position, record in enumerate(chosen, 1):
            if cancel.is_set():
                status, reason = "cancelled", "Cancelled by you."
                break
            outcome, systemic = send_record(job, run_id, position, record)
            if outcome == "skipped":
                with core.write_lock(), core.db() as conn:
                    _count(conn, run_id, "rows_skipped")
            if systemic:
                status, reason = "stopped", "Stopped on a systemic error: " + systemic
                break
            if outcome in ("failed", "blocked") and stop_record:
                status, reason = "stopped", "Stopped on a failed record, as set for this run."
                break
            if outcome == "partial" and stop_field:
                status, reason = "stopped", "Stopped on a failed field, as set for this run."
                break
    except Exception as e:                      # a run must always end with a status
        status, reason = "failed", "The run ended unexpectedly (%s)." % (e.message if isinstance(e, AppError) else type(e).__name__)
    finally:
        job.records = job.waiting = None        # the values are let go with the run
        with core.write_lock(), core.db() as conn:
            conn.execute("UPDATE load_runs SET status=?, stop_reason=?, finished_at=? WHERE run_id=?", (status, reason, core.utc_now(), run_id))


def parse_count(value, available):
    if value == "all":
        return available
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise AppError("Choose how many records to load: a number, or all.")
    if n < 1:
        raise AppError("Choose how many records to load: a number, or all.")
    return min(n, available)


def api_start(body):
    did = core.need_int(body, "definition_id", "Definition")
    with core.db() as conn:
        definitions.get(conn, did)
        form_ids = [f["category_id"] for f in definitions.forms_of(conn, did)]
    host, cfg = environment()
    if not core.push_allowed(cfg):
        raise AppError("A push to %s is refused: set workfront.allow_push to true in config.json to allow it." % (host or "(no host)"), 403)
    if active_run():
        raise AppError("A run is already in progress. Wait for it, or cancel it.", 409)
    _refreshed, problems = refdata.auto_refresh(form_ids)        # at most once a day
    if problems:
        raise AppError("A custom form could not be refreshed before the load: " + " ".join(problems.values()), 409)
    checks, job = inspect(did)
    wrong = [c["message"] for c in checks if not c["ok"]]
    if wrong or job is None:
        raise AppError("The load cannot start: " + " ".join(wrong), 409, {"checks": checks})
    if job.production and body.get("confirm_host") != job.environment:
        raise AppError("This is production. Confirm by typing the host name.", 409, {"needs_confirm": "production", "host": job.environment})
    count = parse_count(body.get("count"), len(job.waiting))
    if not count:
        raise AppError("Every selected record already has a crosswalk row: there is nothing to load.")
    chosen = job.waiting[:count]
    stop_record, stop_field = body.get("stop_on_failed_record", True) is True, body.get("stop_on_failed_field") is True
    with _lock:
        if any(a["thread"].is_alive() for a in _active.values()):
            raise AppError("A run is already in progress. Wait for it, or cancel it.", 409)
        with core.write_lock(), core.db() as conn:
            result = validation.state(conn, job.definition)
            run_id = conn.execute(
                "INSERT INTO load_runs(definition_id, environment, started_at, requested, source_sha256, validation_run_id, stop_on_failed_record, stop_on_failed_field,"
                " rows_selected, rows_skipped, status) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (did, job.environment, core.utc_now(), str(body.get("count")), job.plan.source["sha256"], result["run"]["validation_run_id"], int(stop_record), int(stop_field),
                 count, 0, "running")).lastrowid
        cancel = threading.Event()
        thread = threading.Thread(target=run_records, args=(job, run_id, chosen, stop_record, stop_field, cancel), daemon=True)
        _active.clear()
        _active[run_id] = {"cancel": cancel, "thread": thread}
        thread.start()
    return {"run_id": run_id, "count": count}


def run_view(conn, run_id):
    run = core.one(conn, "SELECT * FROM load_runs WHERE run_id=?", (run_id,))
    if not run:
        raise AppError("That run does not exist.", 404)
    if run["status"] == "running" and active_run() != run_id:
        run["status"], run["stop_reason"] = "interrupted", "The tool stopped during this run. A record shown in flight may exist in Workfront: check the reconciliation list."
    return run


def api_run(q):
    run_id = core.need_int(q, "run_id", "Run")
    with core.db() as conn:
        run = run_view(conn, run_id)
        rows = core.rows(conn, "SELECT * FROM load_run_rows WHERE run_id=? ORDER BY position", (run_id,))
    return {"run": run, "rows": rows, "words": ROW_WORDS}


def api_cancel(body):
    run_id = core.need_int(body, "run_id", "Run")
    with _lock:
        found = _active.get(run_id)
    if not found or not found["thread"].is_alive():
        raise AppError("That run is not in progress.", 409)
    found["cancel"].set()
    return {"cancelling": run_id}


def api_state(q):
    did = core.need_int(q, "definition_id", "Definition")
    checks, job = inspect(did)
    host, cfg = environment()
    with core.db() as conn:
        definition = definitions.get(conn, did)
        runs = [run_view(conn, r[0]) for r in conn.execute("SELECT run_id FROM load_runs WHERE definition_id=? ORDER BY run_id DESC LIMIT 20", (did,)).fetchall()]
        forms = definitions.forms_of(conn, did)
        problems = definitions.blockers(conn, definition)
    out = {"definition": dict(definition, problems=problems), "checks": checks, "ready": job is not None and all(c["ok"] for c in checks), "environment": host,
           "production": bool(cfg["workfront"].get("production")), "runs": runs, "active_run": active_run(), "words": ROW_WORDS,
           "plan": definitions.call_plan(definition["obj_code"], forms, definition["parent_mode"] or "", definition["parent_obj_type"])}
    if job:
        out.update(total=job.total, selected=len(job.records), in_crosswalk=job.in_crosswalk, waiting=len(job.waiting), source_table=job.source_table)
    return out


def api_preview(body):
    """What the next record would send, on screen only. No call is made."""
    did = core.need_int(body, "definition_id", "Definition")
    _checks, job = inspect(did)
    if job is None:
        raise AppError("The definition cannot be previewed yet: see the checks.", 409)
    if not job.waiting:
        return {"record": None}
    record = job.waiting[0]
    prepared = prepare_record(job.plan, record, record.key)
    prepared.parent, why = parent_for(job, record, None)
    if prepared.parent and prepared.parent[0] == "TASK" and len(prepared.parent) < 3:
        prepared.parent = prepared.parent + ("(the parent task's project)",)
    return {"record": record.key, "create": create_body(job.definition, job.forms, prepared) if not why else prepared.native,
            "forms": [f["category_id"] for f in job.forms] if len(job.forms) > 1 else None, "values": dict(prepared.custom),
            "problems": prepared.problems + ([why] if why else [])}


GET_ROUTES = {"/api/load/state": api_state, "/api/load/run": api_run}
POST_ROUTES = {"/api/load/start": api_start, "/api/load/cancel": api_cancel, "/api/load/preview": api_preview}

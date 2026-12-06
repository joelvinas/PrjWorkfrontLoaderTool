"""Crosswalk download, template and upload (INSERT INTO). An upload never applies on first contact: it is validated and shown as a difference first, optionally checked
against Workfront with read-only calls, and applied in one transaction only after a confirmation. It never deletes, never silently overwrites a row a load wrote, and the
last import can be undone. Keys, IDs and statuses only. Standard library only."""
import json
import re
import threading

import core
import crosswalk
import workfront as wf
from core import AppError

TEMPLATE_NAME = "crosswalk_template.csv"
REQUIRED = ["source_table", "source_key", "obj_code", "obj_id"]
UPLOAD_STATUSES = ("created", "partial", "blocked", "pending")
EDITABLE = ("obj_id", "status", "source_key", "source_table")
ID_RE = re.compile(r"\A[0-9a-fA-F]{32}\Z")
EXPONENT_RE = re.compile(r"\A\d(\.\d+)?[Ee]\+\d+\Z")
REJECT_COLUMNS = ["line", "source_table", "source_key", "obj_code", "obj_id", "reason"]
OUTCOMES = ("new", "change", "present", "conflict", "older", "rejected")

_lock = threading.Lock()
_checked = {}                              # preview token -> {line: why the Workfront check failed}; keys and IDs only


# --------------------------------------------------------------------------
# Download and template
# --------------------------------------------------------------------------
def api_download(body):
    filters = body.get("filters") if isinstance(body.get("filters"), dict) else {}
    with core.db() as conn:
        rows = crosswalk.select(conn, filters)
    lines = [[r[c] for c in crosswalk.DOWNLOAD_COLUMNS] for r in rows]
    stem = "crosswalk_%s" % core.stamp()
    if body.get("format") == "json":
        data = json.dumps({"rows": [dict(zip(crosswalk.DOWNLOAD_COLUMNS, line)) for line in lines]}, ensure_ascii=False, indent=1).encode("utf-8")
        return dict(core.write_export(stem + ".json", data), rows=len(lines))
    text = core.csv_text(crosswalk.DOWNLOAD_COLUMNS, lines, bom=bool(body.get("bom")), quote_all=True)
    return dict(core.write_export(stem + ".csv", text.encode("utf-8")), rows=len(lines))


def template_text(known_tables):
    known = ", ".join(known_tables) if known_tables else "(none yet)"
    blank = [""] * (len(crosswalk.TEMPLATE_COLUMNS) - 1)
    rows = [["# One row per source record that already is a Workfront object. Rows starting with # are ignored."] + blank,
            ["# Source tables the tool knows: " + known] + blank,
            ["#EXAMPLE_projects_table", "EXAMPLE_record_key_1", "PROJ", "0" * 32, "created", "", "an example row"],
            ["#EXAMPLE_programs_table", "EXAMPLE_record_key_2", "PRGM", "1" * 32, "", "", ""]]
    return core.csv_text(crosswalk.TEMPLATE_COLUMNS, rows, quote_all=True)


def known_tables(conn):
    found = {r[0] for r in conn.execute("SELECT DISTINCT source_table FROM crosswalk")}
    for r in conn.execute("SELECT * FROM source_tables"):
        found.add(crosswalk.source_table_of(dict(r)))
    return sorted(x for x in found if x)


def api_template(_q):
    with core.db() as conn:
        text = template_text(known_tables(conn))
    return core.Download(text.encode("utf-8"), "text/csv; charset=utf-8", TEMPLATE_NAME)


# --------------------------------------------------------------------------
# The difference an upload would make (no writes)
# --------------------------------------------------------------------------
def options_of(body):
    return {"mode": "update" if body.get("mode") == "update" else "add", "override_environment": body.get("override_environment") is True,
            "overwrite_older": body.get("overwrite_older") is True}


def reshaped(old, new):
    """Whether a key looks like it was re-saved by a spreadsheet: leading zeros dropped, or a long number written with an exponent."""
    if old.isdigit() and new != old and new == old.lstrip("0"):
        return True
    return bool(EXPONENT_RE.match(new)) and not EXPONENT_RE.match(old)


def check_row(row, host, options):
    """(the row's values with its environment settled, why it is rejected or None)."""
    out = {c: row[c] for c in ("source_table", "source_key", "obj_code", "obj_id", "status", "note", "updated_at", "crosswalk_id")}
    out["environment"] = row["environment"].strip().lower() or host
    if not out["source_table"].strip() or not out["source_key"].strip():
        return out, "source_table and source_key must not be empty"
    if out["obj_code"] not in crosswalk.OBJECT_CODES:
        return out, "obj_code must be one of %s" % ", ".join(crosswalk.OBJECT_CODES)
    if not ID_RE.match(out["obj_id"]):
        return out, "obj_id must be a Workfront ID: 32 characters, 0-9 and a-f"
    if out["status"] and out["status"] not in UPLOAD_STATUSES:
        return out, "status must be one of %s, or blank" % ", ".join(UPLOAD_STATUSES)
    if not out["environment"]:
        return out, "no Workfront host is configured, so the row must name its environment"
    if host and out["environment"] != host:
        if not options["override_environment"]:
            return out, "the row is for %s, not the current host %s" % (out["environment"], host)
        out["environment"], out["crosswalk_id"] = host, ""          # another host's row IDs mean nothing here
    return out, None


def same_key(stored, given):
    return stored == given or stored == crosswalk.hashed(given)


def match(conn, values):
    """(the existing row or None, why the file row is rejected or None)."""
    if values["crosswalk_id"].strip():
        try:
            number = int(values["crosswalk_id"])
        except ValueError:
            return None, "crosswalk_id is not a number"
        found = core.one(conn, "SELECT * FROM crosswalk WHERE crosswalk_id=?", (number,))
        if found:
            if found["obj_code"] != values["obj_code"]:
                return None, "crosswalk_id %d is a %s row; obj_code cannot be changed" % (number, found["obj_code"])
            if found["environment"] != values["environment"]:
                return None, "crosswalk_id %d belongs to %s; the environment cannot be changed" % (number, found["environment"])
            if not same_key(found["source_key"], values["source_key"]):
                if reshaped(found["source_key"], values["source_key"]):
                    return None, "the key looks re-saved by a spreadsheet (leading zeros dropped or exponent form)"
                other = crosswalk.find(conn, values["environment"], values["source_table"], values["source_key"], values["obj_code"])
                if other and other["crosswalk_id"] != number:
                    return None, "another row already has that source table, key and object type"
            return found, None
    return crosswalk.find(conn, values["environment"], values["source_table"], values["source_key"], values["obj_code"]), None


def differences(found, values):
    """(before, after) of the editable columns that would change."""
    after = {"obj_id": values["obj_id"], "status": values["status"] or found["status"], "source_table": values["source_table"],
             "source_key": found["source_key"] if same_key(found["source_key"], values["source_key"]) else values["source_key"]}
    changed = [c for c in EDITABLE if after[c] != found[c]]
    return {c: found[c] for c in changed}, {c: after[c] for c in changed}


def compare(conn, rows, host, options):
    """One entry per file row: what an apply would do with it."""
    checked = [(row["line"],) + check_row(row, host, options) for row in rows]
    naturals, numbers = {}, {}
    for _line, v, why in checked:
        if not why:
            natural = (v["environment"], v["source_table"], v["source_key"], v["obj_code"])
            naturals[natural] = naturals.get(natural, 0) + 1
            if v["crosswalk_id"].strip():
                numbers[v["crosswalk_id"].strip()] = numbers.get(v["crosswalk_id"].strip(), 0) + 1
    entries = []
    for line, v, why in checked:
        e = {"line": line, "source_table": v["source_table"], "source_key": v["source_key"], "obj_code": v["obj_code"], "obj_id": v["obj_id"], "environment": v["environment"],
             "status": v["status"] or "created", "note": v["note"], "crosswalk_id": None, "origin": None, "before": {}, "after": {}, "reason": why}
        entries.append(e)
        if not why and naturals[(v["environment"], v["source_table"], v["source_key"], v["obj_code"])] > 1:
            e["reason"] = "the same source table, key and object type appear more than once in the file"
        if not e["reason"] and v["crosswalk_id"].strip() and numbers[v["crosswalk_id"].strip()] > 1:
            e["reason"] = "the same crosswalk_id appears more than once in the file"
        found = None
        if not e["reason"]:
            found, e["reason"] = match(conn, v)
        if e["reason"]:
            e["outcome"] = "rejected"
            continue
        if not found:
            e["outcome"] = "new"
            continue
        e["crosswalk_id"], e["origin"] = found["crosswalk_id"], found["origin"]
        e["before"], e["after"] = differences(found, v)
        if not e["after"]:
            e["outcome"], e["reason"] = "present", "already present, the same"
        elif options["mode"] == "add":
            e["outcome"], e["reason"] = "present", "already present with different values; the mode is add new only"
        elif v["updated_at"] and v["updated_at"] < found["updated_at"] and not options["overwrite_older"]:
            e["outcome"], e["reason"] = "older", "the file's row is older than the database copy"
        elif found["origin"] == "loaded":
            e["outcome"], e["reason"] = "conflict", "a load wrote this row: it changes only if you tick it"
        else:
            e["outcome"] = "change"
    targets = {}
    for e in entries:
        if e["outcome"] in ("change", "conflict"):
            targets.setdefault(e["crosswalk_id"], []).append(e)
    for same in targets.values():
        if len(same) > 1:
            for e in same:
                e["outcome"], e["reason"] = "rejected", "more than one file row changes the same crosswalk row"
    return entries


def token_of(entries, options):
    facts = [[e["line"], e["outcome"], e["crosswalk_id"], e["source_table"], e["source_key"], e["obj_code"], e["obj_id"], e["environment"], e["status"], e["before"], e["after"]]
             for e in entries]
    return core.sha256_text(json.dumps([sorted(options.items()), facts], sort_keys=True))


def verify(entries):
    """{line: why} for each new or changed row whose obj_id Workfront does not confirm as the stated type. Read-only calls."""
    failed = {}
    for e in entries:
        if e["outcome"] not in ("new", "change", "conflict"):
            continue
        if e["outcome"] != "new" and "obj_id" not in e["after"]:
            continue
        try:
            if wf.get(e["obj_code"], e["obj_id"], "crosswalk_verify", fields="ID") is None:
                failed[e["line"]] = "Workfront has no %s with that ID" % e["obj_code"]
        except core.ApiError as err:
            if err.systemic:
                raise AppError("The check against Workfront could not be completed: %s Nothing was changed." % err.message, 502)
            failed[e["line"]] = "could not be checked: %s" % err.message
    return failed


def counts_of(entries):
    out = {k: 0 for k in OUTCOMES}
    for e in entries:
        out[e["outcome"]] += 1
    return out


def prepare(conn, body):
    cfg, _problem = core.load_config()
    rows = crosswalk.file_rows(body.get("text"), REQUIRED)
    options = options_of(body)
    return compare(conn, rows, core.workfront_host(cfg), options), options, cfg


def api_preview(body):
    with core.db() as conn:
        entries, options, cfg = prepare(conn, body)
    token = token_of(entries, options)
    production = bool(cfg["workfront"].get("production"))
    wanted = body.get("verify") if isinstance(body.get("verify"), bool) else production
    failed = {}
    if wanted:
        if not (cfg["workfront"]["base_url"] and cfg["workfront"]["api_key"]):
            raise AppError("Workfront is not configured, so the rows cannot be checked against it. Untick the check, or configure config.json.")
        failed = verify(entries)
        with _lock:
            _checked.clear()
            _checked[token] = failed
    for e in entries:
        e["check"] = failed.get(e["line"])
    return {"entries": entries, "counts": counts_of(entries), "token": token, "verified": wanted, "failed_checks": len(failed), "production": production,
            "environment": core.workfront_host(cfg), "mode": options["mode"]}


def lines_in(body, name):
    found = body.get(name) or []
    if not isinstance(found, list) or not all(isinstance(n, int) for n in found):
        raise AppError("%s must be a list of line numbers." % name)
    return set(found)


def chosen_entries(entries, failed, accept, keep):
    """The entries an apply writes: new and changed rows, the conflicts the person ticked, less the failed checks they did not choose to keep."""
    out = []
    for e in entries:
        if e["outcome"] in ("new", "change") or (e["outcome"] == "conflict" and e["line"] in accept):
            if e["line"] not in failed or e["line"] in keep:
                out.append(e)
    return out


def api_apply(body):
    if body.get("confirm") is not True:
        raise AppError("Confirm the import first.", 409)
    accept, keep = lines_in(body, "accept"), lines_in(body, "keep_failed")
    file_name = str(body.get("file_name") or "upload")[:200]
    with core.write_lock(), core.db() as conn:
        entries, options, cfg = prepare(conn, body)
        token = token_of(entries, options)
        if body.get("token") != token:
            raise AppError("The crosswalk or the file changed since the preview. Preview again. Nothing was changed.", 409)
        failed = {}
        if body.get("verify") is True:
            with _lock:
                if token not in _checked:
                    raise AppError("The check against Workfront for this preview is not on hand. Preview again. Nothing was changed.", 409)
                failed = _checked[token]
        elif bool(cfg["workfront"].get("production")) and not isinstance(body.get("verify"), bool):
            raise AppError("Say whether the rows were checked against Workfront. Preview again.", 409)
        chosen = chosen_entries(entries, failed, accept, keep)
        if not chosen:
            raise AppError("There is nothing to apply. Nothing was changed.")
        changes, added, changed, now = [], 0, 0, core.utc_now()
        for e in chosen:
            if e["outcome"] == "new":
                number = crosswalk.add(conn, e["environment"], e["source_table"], e["source_key"], e["obj_code"], e["obj_id"], e["status"], "manual", note=e["note"] or None)
                before, added = None, added + 1
            else:
                number = e["crosswalk_id"]
                before, changed = core.one(conn, "SELECT * FROM crosswalk WHERE crosswalk_id=?", (number,)), changed + 1
                columns = sorted(e["after"])
                conn.execute("UPDATE crosswalk SET %s, updated_at=? WHERE crosswalk_id=?" % ", ".join("%s=?" % c for c in columns),
                             [e["after"][c] for c in columns] + [now, number])
            changes.append({"action": "add" if before is None else "change", "before": before, "after": core.one(conn, "SELECT * FROM crosswalk WHERE crosswalk_id=?", (number,))})
        rejected = sum(1 for e in entries if e["outcome"] == "rejected") + len([n for n in failed if n not in keep])
        change_id = conn.execute(
            "INSERT INTO crosswalk_changes(kind, file_name, applied_at, environment, mode, rows_added, rows_changed, rows_skipped, rows_rejected, changes_json)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("upload", file_name, now, core.workfront_host(cfg), options["mode"], added, changed, len(entries) - len(chosen) - rejected, rejected,
             json.dumps(changes, ensure_ascii=False, sort_keys=True))).lastrowid
    return {"change_id": change_id, "added": added, "changed": changed, "not_applied": len(entries) - len(chosen)}


def api_rejects(body):
    """The rows an upload would not apply as they stand, with reasons, to fix and upload again."""
    with core.db() as conn:
        entries, options, _cfg = prepare(conn, body)
    with _lock:
        failed = dict(_checked.get(token_of(entries, options), {}))
    lines = []
    for e in entries:
        why = e["reason"] if e["outcome"] in ("rejected", "older", "conflict") else failed.get(e["line"])
        if why:
            lines.append([e[c] for c in REJECT_COLUMNS[:-1]] + [why])
    text = core.csv_text(REJECT_COLUMNS, lines, bom=bool(body.get("bom")), quote_all=True)
    return dict(core.write_export("crosswalk_rejected_%s.csv" % core.stamp(), text.encode("utf-8")), rows=len(lines))


def api_undo(body):
    """Take back the last import, whole or not at all: refused when a row it wrote has changed since."""
    if body.get("confirm") is not True:
        raise AppError("Confirm the undo first.", 409)
    with core.write_lock(), core.db() as conn:
        change = core.one(conn, "SELECT * FROM crosswalk_changes WHERE kind='upload' AND undone_at IS NULL ORDER BY change_id DESC LIMIT 1")
        if not change:
            raise AppError("There is no import to undo.", 409)
        items = json.loads(change["changes_json"])
        moved = [i["after"]["crosswalk_id"] for i in items
                 if core.one(conn, "SELECT * FROM crosswalk WHERE crosswalk_id=?", (i["after"]["crosswalk_id"],)) != i["after"]]
        if moved:
            raise AppError("%d row(s) of that import changed or were purged since, so it cannot be undone as a whole. Nothing was changed." % len(moved), 409)
        for i in items:
            conn.execute("DELETE FROM crosswalk WHERE crosswalk_id=?", (i["after"]["crosswalk_id"],))        # database rows only
        for i in items:
            if i["before"]:
                columns = sorted(i["before"])
                conn.execute("INSERT INTO crosswalk(%s) VALUES (%s)" % (", ".join(columns), ",".join("?" * len(columns))), [i["before"][c] for c in columns])
        conn.execute("UPDATE crosswalk_changes SET undone_at=? WHERE change_id=?", (core.utc_now(), change["change_id"]))
    return {"undone": change["change_id"], "rows": len(items)}


GET_ROUTES = {"/api/crosswalk/template.csv": api_template}
POST_ROUTES = {"/api/crosswalk/download": api_download, "/api/crosswalk/upload/preview": api_preview, "/api/crosswalk/upload/apply": api_apply,
               "/api/crosswalk/upload/rejects": api_rejects, "/api/crosswalk/upload/undo": api_undo}

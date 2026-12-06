"""Crosswalk purge (DELETE FROM), in the tool's database only. It is how a person tells the tool that an object was deleted in Workfront, so that the record counts as
new again. This module sends no request to anything: it imports no API client, takes only the host name and the production flag from the configuration, and works offline.

A dry run first; then a confirmation and a second one with the typed number; the rows are recounted inside the transaction, copied to crosswalk_purged and deleted all
together or not at all. The last purge can be undone. Standard library only."""
import json

import core
import crosswalk
import relationship
from core import AppError

REQUIRED = ["source_table", "source_key", "obj_code"]
OUTCOMES = ("purge", "not_found", "id_mismatch", "loaded_skipped", "rejected")
OUTCOME_WORDS = {"purge": "Will be purged", "not_found": "Not found", "id_mismatch": "Skipped: obj_id differs from the stored one",
                 "loaded_skipped": "Skipped: written by a load (not included)", "rejected": "Rejected"}
REPORT_COLUMNS = ["line", "source_table", "source_key", "obj_code", "obj_id", "outcome", "reason", "children"]
COPIED = ["crosswalk_id", "source_table", "source_key", "obj_code", "obj_id", "status", "origin", "environment", "definition_id", "run_id", "created_at", "updated_at",
          "error_text", "failed_fields", "note"]
SELECTION = "selection on the crosswalk page"
NOTHING = "Nothing was changed."


def place():
    """(host, production). Only these two facts of the configuration are taken."""
    cfg = core.load_config()[0]
    return core.workfront_host(cfg), bool(cfg["workfront"].get("production"))


def requested_rows(conn, body):
    """(rows asked for, file name): from a file, or from the crosswalk page's filters."""
    if isinstance(body.get("filters"), dict):
        found = crosswalk.select(conn, body["filters"])
        rows = [dict({c: "" if r.get(c) is None else str(r.get(c)) for c in crosswalk.DOWNLOAD_COLUMNS}, line=n) for n, r in enumerate(found, 1)]
        return rows, SELECTION
    return crosswalk.file_rows(body.get("text"), REQUIRED), str(body.get("file_name") or "purge file")[:200]


# --------------------------------------------------------------------------
# Children: rows that would lose the way to their parent
# --------------------------------------------------------------------------
def links(conn):
    """[(parent: (obj_code, source_table, source_key), child crosswalk_id)] from the relationship files the definitions name. Local files only."""
    out = []
    for d in core.rows(conn, "SELECT * FROM definitions WHERE parent_mode='file' AND relationship_file_path IS NOT NULL ORDER BY definition_id"):
        try:
            rows = relationship.read_file(core.resolve_path(d["relationship_file_path"]), d["obj_code"])[0]
        except (AppError, OSError):
            continue
        for r in rows:
            for child in conn.execute("SELECT crosswalk_id, environment FROM crosswalk WHERE source_table=? AND obj_code=? AND source_key IN (?,?)",
                                      (r["child_table_id"], d["obj_code"], r["child_record_id"], crosswalk.hashed(r["child_record_id"]))):
                out.append(((child["environment"], r["parent_object_type"], r["parent_table_id"], r["parent_record_id"]), child["crosswalk_id"]))
    return out


def children_of(conn, row, known_links):
    """The other crosswalk rows that name this one as their parent: by a relationship file, or as a definition's fixed parent."""
    found = {child for (env, code, table, key), child in known_links
             if env == row["environment"] and code == row["obj_code"] and table == row["source_table"] and row["source_key"] in (key, crosswalk.hashed(key))}
    if row["obj_id"]:
        found |= {r[0] for r in conn.execute("SELECT c.crosswalk_id FROM crosswalk c JOIN definitions d ON d.definition_id=c.definition_id"
                                             " WHERE d.parent_mode='fixed' AND d.parent_obj_id=? AND c.environment=?", (row["obj_id"], row["environment"]))}
    found.discard(row["crosswalk_id"])
    return found


# --------------------------------------------------------------------------
# The dry run
# --------------------------------------------------------------------------
def evaluate(conn, rows, host, include_loaded):
    entries, taken, known = [], set(), links(conn)
    for row in rows:
        env = row["environment"].strip().lower() or host
        e = {"line": row["line"], "source_table": row["source_table"], "source_key": row["source_key"], "obj_code": row["obj_code"], "obj_id": row["obj_id"],
             "environment": env, "outcome": "rejected", "reason": "", "crosswalk_id": None, "origin": None, "updated_at": None, "children": 0}
        entries.append(e)
        if not row["source_table"].strip() or not row["source_key"].strip():
            e["reason"] = "source_table and source_key must not be empty"
        elif row["obj_code"] not in crosswalk.OBJECT_CODES:
            e["reason"] = "obj_code must be one of %s" % ", ".join(crosswalk.OBJECT_CODES)
        elif not env:
            e["reason"] = "no Workfront host is configured, so the row must name its environment"
        elif host and env != host:
            e["reason"] = "the row is for %s, not the current host %s" % (env, host)
        if e["reason"]:
            continue
        found = crosswalk.find(conn, env, row["source_table"], row["source_key"], row["obj_code"])
        if not found:
            e["outcome"] = "not_found"
            continue
        e.update(crosswalk_id=found["crosswalk_id"], origin=found["origin"], updated_at=found["updated_at"])
        if found["crosswalk_id"] in taken:
            e["reason"] = "the same crosswalk row is listed twice"
        elif row["obj_id"] and row["obj_id"] != (found["obj_id"] or ""):
            e["outcome"] = "id_mismatch"
        elif found["origin"] == "loaded" and not include_loaded:
            e["outcome"] = "loaded_skipped"
        else:
            e["outcome"] = "purge"
            taken.add(found["crosswalk_id"])
            e["children"] = len(children_of(conn, found, known))
    for e in entries:
        if not e["reason"]:
            e["reason"] = OUTCOME_WORDS[e["outcome"]]
    return entries


def summary_of(entries):
    going = [e for e in entries if e["outcome"] == "purge"]
    counts = {k: sum(1 for e in entries if e["outcome"] == k) for k in OUTCOMES}
    return {"n": len(going), "manual": sum(1 for e in going if e["origin"] == "manual"), "loaded": sum(1 for e in going if e["origin"] == "loaded"),
            "tables": sorted({e["source_table"] for e in going}), "untouched": len(entries) - len(going), "parents": sum(1 for e in going if e["children"]),
            "children": sum(e["children"] for e in going), "counts": counts,
            "token": core.sha256_text(json.dumps(sorted([e["crosswalk_id"], e["updated_at"]] for e in going)))}


def dry_run(conn, body):
    host, production = place()
    rows, file_name = requested_rows(conn, body)
    entries = evaluate(conn, rows, host, body.get("include_loaded") is True)
    return entries, dict(summary_of(entries), environment=host, production=production, file_name=file_name)


def api_dry_run(body):
    with core.db() as conn:
        entries, summary = dry_run(conn, body)
    return {"entries": entries, "summary": summary, "words": OUTCOME_WORDS}


def api_report(body):
    with core.db() as conn:
        entries, _summary = dry_run(conn, body)
    text = core.csv_text(REPORT_COLUMNS, [[e[c] for c in REPORT_COLUMNS] for e in entries], bom=bool(body.get("bom")), quote_all=True)
    return dict(core.write_export("crosswalk_purge_report_%s.csv" % core.stamp(), text.encode("utf-8")), rows=len(entries))


# --------------------------------------------------------------------------
# The purge, and taking it back
# --------------------------------------------------------------------------
def api_run(body):
    expected = body.get("expected")
    if body.get("confirmed") is not True or not isinstance(expected, int) or expected < 1 or str(body.get("typed", "")).strip() != str(expected):
        raise AppError("Both confirmations are needed, the second with the exact number typed. %s" % NOTHING, 409)
    with core.write_lock(), core.db() as conn:
        conn.execute("BEGIN IMMEDIATE")                       # the recount and the delete see the same rows
        entries, summary = dry_run(conn, body)
        if summary["n"] != expected or body.get("token") != summary["token"]:
            raise AppError("The rows changed while the dialog was open: %d would now be purged, not %d. %s" % (summary["n"], expected, NOTHING), 409, {"summary": summary})
        purged_at = core.utc_now()
        purge_id = "purge-%d" % (conn.execute("SELECT COALESCE(MAX(purged_row_id), 0) + 1 FROM crosswalk_purged").fetchone()[0])
        for e in entries:
            if e["outcome"] != "purge":
                continue
            row = core.one(conn, "SELECT * FROM crosswalk WHERE crosswalk_id=?", (e["crosswalk_id"],))
            conn.execute("INSERT INTO crosswalk_purged(purge_id, purged_at, file_name, %s) VALUES (%s)" % (", ".join(COPIED), ",".join("?" * (3 + len(COPIED)))),
                         [purge_id, purged_at, summary["file_name"]] + [row[c] for c in COPIED])
            conn.execute("DELETE FROM crosswalk WHERE crosswalk_id=?", (e["crosswalk_id"],))       # the tool's database only
    return {"purged": expected, "purge_id": purge_id}


def purges(conn):
    return core.rows(conn, "SELECT purge_id, purged_at, file_name, COUNT(*) AS n, SUM(origin='manual') AS manual, SUM(origin='loaded') AS loaded,"
                           " MAX(restored_at) AS restored_at FROM crosswalk_purged GROUP BY purge_id, purged_at, file_name ORDER BY MIN(purged_row_id) DESC")


def api_state(_q):
    host, production = place()
    with core.db() as conn:
        return {"environment": host, "production": production, "purges": purges(conn)}


def api_undo(body):
    """Restore the last purge from its snapshot, whole or not at all."""
    if body.get("confirm") is not True:
        raise AppError("Confirm the undo first.", 409)
    with core.write_lock(), core.db() as conn:
        last = core.one(conn, "SELECT purge_id FROM crosswalk_purged WHERE restored_at IS NULL ORDER BY purged_row_id DESC LIMIT 1")
        if not last:
            raise AppError("There is no purge to undo.", 409)
        rows = core.rows(conn, "SELECT * FROM crosswalk_purged WHERE purge_id=? AND restored_at IS NULL ORDER BY purged_row_id", (last["purge_id"],))
        taken = sum(1 for r in rows if conn.execute(
            "SELECT 1 FROM crosswalk WHERE crosswalk_id=? OR (environment=? AND source_table=? AND source_key=? AND obj_code=?)",
            (r["crosswalk_id"], r["environment"], r["source_table"], r["source_key"], r["obj_code"])).fetchone())
        if taken:
            raise AppError("%d of those records have a crosswalk row again, so the purge cannot be undone as a whole. %s" % (taken, NOTHING), 409)
        for r in rows:
            conn.execute("INSERT INTO crosswalk(%s) VALUES (%s)" % (", ".join(COPIED), ",".join("?" * len(COPIED))), [r[c] for c in COPIED])
        conn.execute("UPDATE crosswalk_purged SET restored_at=? WHERE purge_id=?", (core.utc_now(), last["purge_id"]))
    return {"restored": len(rows), "purge_id": last["purge_id"]}


def api_clear_snapshots(body):
    """Snapshots are kept until a person clears them. Clearing ends the possibility of undoing those purges."""
    with core.write_lock(), core.db() as conn:
        n = conn.execute("SELECT COUNT(*) FROM crosswalk_purged").fetchone()[0]
        if body.get("confirm") is not True or str(body.get("typed", "")).strip() != str(n):
            return {"needs_confirm": True, "rows": n}
        conn.execute("DELETE FROM crosswalk_purged")
    return {"cleared": n}


GET_ROUTES = {"/api/purge/state": api_state}
POST_ROUTES = {"/api/purge/dry-run": api_dry_run, "/api/purge/report": api_report, "/api/purge/run": api_run, "/api/purge/undo": api_undo,
               "/api/purge/clear-snapshots": api_clear_snapshots}

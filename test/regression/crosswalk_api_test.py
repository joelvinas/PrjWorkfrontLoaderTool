"""Stage 8b: crosswalk download, template and upload (preview, check against the mock Workfront, apply, undo, rejects) and the database-only purge with its two gates."""
import ast
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import testkit as t

import flows

ports = flows.reference_data(("prg",))
HOST = t.ok_get("/api/status")["config"]["host"]
SRC = os.path.join(t.ROOT, "src")
DB = os.path.join(t.ROOT, "db", "loader.db")
hand = next(o for o in t.mock_state()["objects"]["PRGM"].values() if o["name"] == "Entered By Hand Program")
GOOD, ABSENT = hand["ID"], "ab" * 16
HEAD = "source_table,source_key,obj_code,obj_id,status,environment,note\r\n"


def sql(query, args=()):
    db = sqlite3.connect(DB)
    out = db.execute(query, args).fetchall()
    db.commit()
    db.close()
    return out


def rows():
    return t.ok_get("/api/crosswalk")["rows"]


def row(key):
    return next((r for r in rows() if r["source_key"] == key), None)


def preview(text, **extra):
    return t.ok_post("/api/crosswalk/upload/preview", dict({"text": text, "file_name": "x.csv", "verify": False}, **extra))


def apply(text, seen, **extra):
    return t.post("/api/crosswalk/upload/apply", dict({"text": text, "file_name": "x.csv", "token": seen["token"], "confirm": True, "verify": seen["verified"]}, **extra))


def outcomes(seen):
    return {e["source_key"]: e["outcome"] for e in seen["entries"]}


# ---------- template ----------
code, template = t.http("GET", t.APP + "/api/crosswalk/template.csv")[:2]
t.check("the template is offered", isinstance(template, bytes), template)
template = template.decode("utf-8") if isinstance(template, bytes) else ""
t.check("the template has the columns and marked example rows", code == 200 and template.startswith('"source_table","source_key","obj_code","obj_id","status","environment","note"') and "#EXAMPLE" in template, template)
t.check("uploading the template as it is does nothing", sum(preview(template)["counts"].values()) == 0)

# ---------- upload ----------
first = HEAD + "".join(line + "\r\n" for line in (
    "programs,00123,PRGM,%s,,,by hand" % GOOD,
    "programs,k-absent,PRGM,%s,partial,%s," % (ABSENT, HOST),
    "programs,k-badid,PRGM,12345,,,",
    "programs,k-badcode,DOCU,%s,,," % GOOD,
    "programs,k-badstatus,PRGM,%s,done,," % GOOD,
    "programs,k-other,PRGM,%s,,other.example:443," % GOOD,
    "programs,k-twice,PRGM,%s,,," % GOOD,
    "programs,k-twice,PRGM,%s,,," % GOOD,
    ",,PRGM,%s,,," % GOOD))
seen = preview(first)
got = outcomes(seen)
t.check("valid rows are new, the rest are rejected with a reason", got["00123"] == "new" and got["k-absent"] == "new" and seen["counts"]["rejected"] == 7 and all(e["reason"] for e in seen["entries"] if e["outcome"] == "rejected"), seen["entries"])
t.check("a preview writes nothing", rows() == [])
code, body = t.post("/api/crosswalk/upload/apply", {"text": first, "token": seen["token"]})
t.check("applying without a confirmation is refused", code == 409 and rows() == [], body)
code, body = apply(first, dict(seen, token="stale"))
t.check("applying against another preview is refused", code == 409 and "Preview again" in body["error"], body)
rejects = t.ok_post("/api/crosswalk/upload/rejects", {"text": first})
report = open(rejects["path"], encoding="utf-8").read()
t.check("the rejected rows are downloadable with reasons", rejects["rows"] == 7 and "k-badid" in report and "32 characters" in report, report)

before = len(t.mock_state()["requests"])
checked = preview(first, verify=True)
calls = t.mock_state()["requests"][before:]
t.check("the Workfront check only reads", calls and all(c["method"] == "GET" for c in calls), calls)
t.check("an ID Workfront does not know fails the check", checked["failed_checks"] == 1 and [e["source_key"] for e in checked["entries"] if e["check"]] == ["k-absent"], checked["entries"])
code, done = apply(first, checked)
t.check("a failed row is dropped unless kept", code == 200 and done["added"] == 1 and [r["source_key"] for r in rows()] == ["00123"], done)
one = row("00123")
t.check("a new row is manual, created, on the current host", one["origin"] == "manual" and one["status"] == "created" and one["environment"] == HOST and one["note"] == "by hand", one)
t.check("an override accepts another host's row as this host's", outcomes(preview(first, override_environment=True))["k-other"] == "new")

second = HEAD + "programs,00123,PRGM,%s,,,\r\nprograms,k-two,PRGM,%s,,,\r\n" % (ABSENT, GOOD)
seen = preview(second)
t.check("add new only never changes an existing row", outcomes(seen) == {"00123": "present", "k-two": "new"}, outcomes(seen))
seen = preview(second, mode="update")
t.check("add and update shows before and after", outcomes(seen)["00123"] == "change" and seen["entries"][0]["before"] == {"obj_id": GOOD} and seen["entries"][0]["after"] == {"obj_id": ABSENT}, seen["entries"])
code, done = apply(second, seen, mode="update")
t.check("then applies both", code == 200 and done["added"] == 1 and done["changed"] == 1 and row("00123")["obj_id"] == ABSENT, done)
t.check("the last import is shown", t.ok_get("/api/crosswalk")["last_change"]["change_id"] == done["change_id"])
code, body = t.post("/api/crosswalk/upload/undo", {})
t.check("undo asks to be confirmed", code == 409)
t.ok_post("/api/crosswalk/upload/undo", {"confirm": True})
t.check("undo removes what was added and puts back what changed", row("k-two") is None and row("00123")["obj_id"] == GOOD, rows())

# ---------- download and round trip ----------
made = t.ok_post("/api/crosswalk/download", {"bom": True})
text = open(made["path"], encoding="utf-8-sig", newline="").read()
t.check("the download quotes every cell and adds the tool's columns", '"00123"' in text and text.startswith('"source_table"') and '"crosswalk_id","origin","definition_id","run_id","updated_at"' in text.splitlines()[0], text)
t.check("a downloaded file uploads as unchanged", outcomes(preview(text, mode="update")) == {"00123": "present"})
as_json = t.ok_post("/api/crosswalk/download", {"format": "json"})
t.check("the JSON download uploads too", outcomes(preview(open(as_json["path"], encoding="utf-8").read())) == {"00123": "present"})
t.check("a key with its leading zeros dropped is flagged", preview(text.replace('"00123"', '"123"'), mode="update")["entries"][0]["reason"].startswith("the key looks re-saved"))
renamed = text.replace('"00123"', '"00124"')
t.check("a key changed on a known row is a change, matched on crosswalk_id", preview(renamed, mode="update")["entries"][0]["after"] == {"source_key": "00124"})

# ---------- conflicts and age ----------
sql("UPDATE crosswalk SET origin='loaded'")
third = HEAD + "programs,00123,PRGM,%s,blocked,,\r\n" % GOOD
seen = preview(third, mode="update")
t.check("a loaded row is never changed without a decision", outcomes(seen)["00123"] == "conflict", seen["entries"])
code, body = apply(third, seen, mode="update")
t.check("with nothing ticked there is nothing to apply", code == 400 and row("00123")["status"] == "created", body)
code, done = apply(third, seen, mode="update", accept=[2])
t.check("a ticked conflict is applied and keeps its origin", code == 200 and row("00123")["status"] == "blocked" and row("00123")["origin"] == "loaded", done)
old = text.replace('"created"', '"partial"').replace(row("00123")["updated_at"], "2000-01-01T00:00:00Z")
old = old.replace(one["updated_at"], "2000-01-01T00:00:00Z")
t.check("an older row is skipped by default", outcomes(preview(old, mode="update"))["00123"] == "older")
t.check("unless overwriting is asked for", outcomes(preview(old, mode="update", overwrite_older=True))["00123"] == "conflict")
sql("UPDATE crosswalk SET note='touched'")
code, body = t.post("/api/crosswalk/upload/undo", {"confirm": True})
t.check("an import whose rows changed since is not half undone", code == 409 and "Nothing was changed" in body["error"] and row("00123")["status"] == "blocked", body)

# ---------- purge ----------
extra = HEAD + "programs,k-manual,PRGM,%s,,,\r\nprograms,k-manual2,PRGM,%s,,,\r\n" % (GOOD, GOOD)
apply(extra, preview(extra))
child = flows.definition("PROJ", flows.airtable_source(flows.P_TABLE)["source"]["source_id"], (), name="Children", parent_mode="fixed", parent_obj_type="PRGM", parent_obj_id=GOOD)["definition_id"]
sql("INSERT INTO crosswalk(source_table, source_key, obj_code, obj_id, status, origin, environment, definition_id, created_at, updated_at) VALUES ('projects','child-1','PROJ',?,'created','loaded',?,?,'x','x')",
    ("cd" * 16, HOST, child))
asked = ("source_table,source_key,obj_code,obj_id\r\nprograms,k-manual,PRGM,\r\nprograms,k-manual2,PRGM,%s\r\nprograms,00123,PRGM,\r\nprograms,nobody,PRGM,\r\nprograms,k-manual,NOPE,\r\n" % ABSENT)
before = len(t.mock_state()["requests"])
d = t.ok_post("/api/purge/dry-run", {"text": asked, "file_name": "p.csv"})
by = [(e["source_key"], e["outcome"]) for e in d["entries"]]
t.check("the dry run says what happens to every row", by == [("k-manual", "purge"), ("k-manual2", "id_mismatch"), ("00123", "loaded_skipped"), ("nobody", "not_found"), ("k-manual", "rejected")], by)
s = d["summary"]
t.check("with the numbers for the second gate", s["n"] == 1 and s["manual"] == 1 and s["loaded"] == 0 and s["untouched"] == 4 and s["tables"] == ["programs"] and s["environment"] == HOST, s)
t.check("and warns about children", s["children"] == 1 and d["entries"][0]["children"] == 1, s)
t.check("a dry run deletes nothing", len(rows()) == 4)
made = t.ok_post("/api/purge/report", {"text": asked})
t.check("the report lists each row and its outcome", made["rows"] == 5 and "id_mismatch" in open(made["path"], encoding="utf-8").read())
run = {"text": asked, "file_name": "p.csv", "expected": 1, "typed": "1", "token": s["token"], "confirmed": True}
for label, bad in (("without the first confirmation", dict(run, confirmed=False)), ("with the wrong number typed", dict(run, typed="2")), ("without a number", dict(run, typed=""))):
    code, body = t.post("/api/purge/run", bad)
    t.check("a purge %s changes nothing" % label, code == 409 and "Nothing was changed" in body["error"] and len(rows()) == 4, body)
code, body = t.post("/api/purge/run", dict(run, include_loaded=True))
t.check("a count that changed while the dialog was open aborts with the new number", code == 409 and body["summary"]["n"] == 2 and len(rows()) == 4, body)
done = t.ok_post("/api/purge/run", run)
t.check("the confirmed purge removes exactly those rows", done["purged"] == 1 and row("k-manual") is None and len(rows()) == 3, done)
t.check("after copying them to the snapshot table", sql("SELECT source_key, file_name FROM crosswalk_purged") == [("k-manual", "p.csv")])
t.check("purge sends no request to Workfront", len(t.mock_state()["requests"]) == before)
t.ok_post("/api/purge/undo", {"confirm": True})
t.check("the last purge can be undone", row("k-manual") is not None and t.ok_get("/api/purge/state")["purges"][0]["restored_at"])
code, body = t.post("/api/purge/undo", {"confirm": True})
t.check("and only once", code == 409)

chosen = {"filters": {"source_table": "programs"}, "include_loaded": True}
d = t.ok_post("/api/purge/dry-run", chosen)
t.check("rows selected on the crosswalk page go through the same gates", d["summary"]["n"] == 3 and d["summary"]["loaded"] == 1 and d["summary"]["manual"] == 2, d["summary"])

cfg_path = os.path.join(t.ROOT, "config.json")
original = open(cfg_path, encoding="utf-8").read()
os.remove(cfg_path)
try:
    offline = "source_table,source_key,obj_code,environment\r\nprograms,k-manual,PRGM,%s\r\nprograms,k-manual2,PRGM,\r\n" % HOST
    d = t.ok_post("/api/purge/dry-run", {"text": offline})
    done = t.ok_post("/api/purge/run", {"text": offline, "expected": 1, "typed": "1", "token": d["summary"]["token"], "confirmed": True})
    t.check("purge works with no configuration at all, for rows that name their environment", done["purged"] == 1 and d["summary"]["counts"]["rejected"] == 1, d)
finally:
    open(cfg_path, "w", encoding="utf-8").write(original)

n = len(sql("SELECT 1 FROM crosswalk_purged"))
ask = t.ok_post("/api/purge/clear-snapshots", {"confirm": True})
t.check("clearing snapshots needs the number typed", ask["needs_confirm"] and ask["rows"] == n)
t.ok_post("/api/purge/clear-snapshots", {"confirm": True, "typed": str(n)})
t.check("and then removes them", sql("SELECT COUNT(*) FROM crosswalk_purged") == [(0,)])


def imported(name, found):
    """Every project module reachable by import from one module."""
    path = os.path.join(SRC, name + ".py")
    if name in found or not os.path.isfile(path):
        return found
    found.add(name)
    for node in ast.walk(ast.parse(open(path, encoding="utf-8").read())):
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module] if isinstance(node, ast.ImportFrom) and node.module else []
        for n in names:
            imported(n.split(".")[0], found)
    return found


reached = imported("purge", set())
t.check("the purge code cannot reach an API client", "purge" in reached and not reached & {"apiclient", "workfront", "airtablemeta", "refdata"}, sorted(reached))
t.check("no delete was ever sent", t.mock_state()["deletes"] == 0)
t.check("the pages are served", t.http("GET", t.APP + "/crosswalk")[0] == 200 and t.http("GET", t.APP + "/crosswalk/purge")[0] == 200 and t.http("GET", t.APP + "/crosswalk-purge.js")[0] == 200)
t.finish()

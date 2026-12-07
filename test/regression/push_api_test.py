"""Stage 8a, against the mock Workfront only: preflight, staged runs, the call order, green, amber and red rows, stop policy, systemic errors, lost answers, the
crosswalk page, and that nothing is ever created twice or deleted."""
import json
import os
import sqlite3
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import testkit as t

import flows

ports = flows.reference_data(("prg", "fund"))
P = flows.PARAM
sid = flows.airtable_source(flows.P_TABLE)["source"]["source_id"]
did = flows.definition("PRGM", sid, ("prg", "fund"), parent_mode="fixed", parent_obj_type="PORT", parent_obj_id=ports[0]["obj_id"])["definition_id"]
NAME, REGION, BUDGET, NOTES = "fldPrgName00000001", "fldPrgRegion000001", "fldPrgBudget000001", "fldPrgNotes0000001"


def mapping():
    t.ok_post("/api/fieldmap/apply", {"definition_id": did, "rows": [{"source_uid": NAME, "target_ref": "name"}, {"source_uid": REGION, "target_ref": P["region"]},
              {"source_uid": BUDGET, "target_ref": P["budget"]}, {"source_uid": NOTES, "target_ref": P["notes"]}, {"source_uid": "__source_key__", "target_ref": P["skey"]},
              {"source_uid": "fldPrgFunding00001", "target_ref": P["funding"]}], "approve_removals": True})


def validate():
    r = t.ok_post("/api/validation/run", {"definition_id": did})
    if not r["run"]["fields_red"]:
        r = t.ok_post("/api/validation/acknowledge", {"definition_id": did, "validation_run_id": r["run"]["validation_run_id"], "acknowledged": True})
    return r


def state():
    return t.ok_get("/api/load/state?definition_id=%d" % did)


def run(count, **extra):
    code, body = t.post("/api/load/start", dict({"definition_id": did, "count": count}, **extra))
    if code != 200:
        return code, body
    for _ in range(300):
        view = t.ok_get("/api/load/run?run_id=%d" % body["run_id"])
        if view["run"]["status"] != "running":
            return code, view
        time.sleep(0.1)
    raise RuntimeError("the run did not end")


def writes(since=0):
    return [r for r in t.mock_state()["requests"][since:] if r["method"] != "GET"]


def objects(code="PRGM"):
    return t.mock_state()["objects"][code]


mapping()
s = state()
t.check("without a validation the load cannot start", not s["ready"] and any("not been validated" in c["message"] for c in s["checks"]))
code, body = run(1)
t.check("and a start is refused", code == 409 and not writes())
r = validate()
t.check("the demo programs have one unresolved region", r["run"]["fields_red"] == 1, [f["name"] for f in r.get("fields", [])] if "fields" in r else r["run"])
code, body = run(1)
t.check("a red validation blocks the load", code == 409 and "red" in body["error"] and not writes(), body)
t.ok_post("/api/options-map/apply", {"definition_id": did, "changes": [{"target_ref": P["region"], "source_value": "Central", "option_id": flows.opt("region", "North")}]})
t.check("a change after validating makes it stale", any("stale" in c["message"] for c in state()["checks"] if not c["ok"]))
r = validate()
s = state()
t.check("then the preflight passes", s["ready"] and s["waiting"] == 5 and s["in_crosswalk"] == 0, s["checks"])
before = len(t.mock_state()["requests"])
state()
t.check("the preflight makes no call", len(t.mock_state()["requests"]) == before)
shown = t.ok_post("/api/load/preview", {"definition_id": did})
t.check("the preview shows what would be sent, without sending", shown["create"]["name"] == "Harbor Renewal" and shown["values"]["DE:Region"] == "North" and len(t.mock_state()["requests"]) == before, shown)

code, view = run(1)
made = [o for o in objects().values() if o["name"] != "Entered By Hand Program"]
sent = writes(before)
t.check("run one record", view["run"]["status"] == "finished" and view["run"]["rows_created"] == 1 and len(made) == 1, view)
t.check("the calls in order: create, assignCategories with the full list, values", [x["method"] for x in sent] == ["POST", "PUT", "PUT"] and sent[1]["path"].endswith("/assignCategories"), sent)
obj = made[0]
t.check("the object has the parent, primary form and both forms in order", obj["portfolioID"] == ports[0]["obj_id"] and obj["categoryID"] == flows.FORM["prg"] and obj["categoryIDs"] == [flows.FORM["prg"], flows.FORM["fund"]], obj)
t.check("values are written by DE: name, converted", obj["values"]["DE:Region"] == "North" and obj["values"]["DE:Approved Budget"] == "125000.5" and obj["values"]["DE:Source Key"] == "recDemoPrg0000001"
        and obj["values"]["DE:Funding Sources"] == ["Grant", "Internal"], obj["values"])
cross = t.ok_get("/api/crosswalk")["rows"]
t.check("the crosswalk row is written, green", len(cross) == 1 and cross[0]["obj_id"] == obj["ID"] and cross[0]["status"] == "created" and cross[0]["origin"] == "loaded" and cross[0]["source_table"] == flows.P_TABLE
        and cross[0]["source_key"] == "recDemoPrg0000001", cross)

code, view = run(2)
t.check("the next run takes the next records only", view["run"]["rows_created"] == 2 and [x["source_key"] for x in view["rows"]] == ["recDemoPrg0000002", "recDemoPrg0000003"] and len(objects()) == 4, view)
mapped_run = [o for o in objects().values() if o["values"].get("DE:Source Key") in ("recDemoPrg0000002", "recDemoPrg0000003")]
t.check("each created object carries its own source key and an option name as its region", len(mapped_run) == 2 and all(o["values"].get("DE:Region") for o in mapped_run), [o["values"] for o in mapped_run])

# a field Workfront refuses: amber
t.mock_fail({"method": "PUT", "path": "/PRGM/[0-9a-f]+$", "body_contains": "DE:Approved Budget", "status": 422, "times": 5})
code, view = run(1)
t.mock_fail()
row = view["rows"][0]
t.check("a refused field makes the row amber, naming the field", row["status"] == "partial" and row["failed_fields"] == "DE:Approved Budget" and view["run"]["rows_amber"] == 1, view)
amber = objects()[row["obj_id"]]
t.check("the other fields were written", amber["values"]["DE:Region"] == "North" and "DE:Approved Budget" not in amber["values"], amber["values"])
t.check("the stored error holds no value", "42000" not in row["error_text"] and "Cobalt" not in row["error_text"], row["error_text"])
s = state()
t.check("an amber record is in the crosswalk and never retried", s["in_crosswalk"] == 4 and s["waiting"] == 1)

# a refused create: red, retryable
t.mock_fail({"method": "POST", "path": "/PRGM$", "status": 422, "times": 1})
code, view = run("all")
t.check("a refused create is red and stops the run", view["rows"][0]["status"] == "failed" and view["run"]["status"] == "stopped" and view["run"]["rows_failed"] == 1, view)
t.check("a red record has no crosswalk row, so it can be tried again", state()["waiting"] == 1)

# systemic: throttling
t.mock_fail({"method": "POST", "path": "/PRGM$", "status": 503, "times": 20})
code, view = run("all", stop_on_failed_record=False)
t.mock_fail()
t.check("a systemic error stops the run whatever the setting", view["run"]["status"] == "stopped" and "systemic" in view["run"]["stop_reason"], view["run"])

# a lost answer: the object exists, the tool does not know
count_before = len(objects())
posts = len([r for r in t.mock_state()["requests"] if r["method"] == "POST"])
t.mock_fail({"method": "POST", "path": "/PRGM$", "lost": True, "times": 1})
code, view = run("all")
t.mock_fail()
t.check("a lost answer is red, with the reconciliation advice", view["rows"][0]["status"] == "failed" and "reconciliation" in view["rows"][0]["error_text"], view)
t.check("a create is never repeated after a lost answer", len([r for r in t.mock_state()["requests"] if r["method"] == "POST"]) == posts + 1 and len(objects()) == count_before + 1)
code, view = run("all")
t.check("the record loads on a later run", view["run"]["rows_created"] == 1 and state()["waiting"] == 0, view)
code, body = run("all")
t.check("nothing left: nothing is created", code == 400 and "nothing to load" in body["error"], body)

# cancel
t.ok_post("/api/load/preview", {"definition_id": did})
code, body = t.post("/api/load/cancel", {"run_id": 1})
t.check("cancelling a finished run is refused", code == 409)

# hashed keys and a second definition
d2 = flows.definition("PRGM", sid, (), name="Hashed", parent_mode="fixed", parent_obj_type="PORT", parent_obj_id=ports[1]["obj_id"], hash_source_key=True)["definition_id"]
hashed = [t.ok_get("/api/definition?definition_id=%d" % d)["definition"]["hash_source_key"] for d in (did, d2)]
t.check("the hash setting is off unless asked", hashed == [0, 1], hashed)
t.check("a definition that hashes its keys still skips records loaded with plain keys", t.ok_get("/api/load/state?definition_id=%d" % d2).get("waiting") == 0)
d3 = flows.definition("PROJ", sid, (), name="Hashed projects", hash_source_key=True)["definition_id"]
t.ok_post("/api/fieldmap/apply", {"definition_id": d3, "rows": [{"source_uid": NAME, "target_ref": "name"}]})
v = t.ok_post("/api/validation/run", {"definition_id": d3})
t.ok_post("/api/validation/acknowledge", {"definition_id": d3, "validation_run_id": v["run"]["validation_run_id"], "acknowledged": True})
code, body = t.post("/api/load/start", {"definition_id": d3, "count": 1})
for _ in range(300):
    view = t.ok_get("/api/load/run?run_id=%d" % body["run_id"])
    if view["run"]["status"] != "running":
        break
    time.sleep(0.1)
stored = t.ok_get("/api/crosswalk?obj_code=PROJ")["rows"]
t.check("a hashed load stores only the hash of the key", len(stored) == 1 and stored[0]["source_key"].startswith("sha256:") and "recDemoPrg" not in stored[0]["source_key"], (view, stored))
t.check("and the record is not loaded again", t.ok_get("/api/load/state?definition_id=%d" % d3)["in_crosswalk"] == 1)
code, body = t.post("/api/crosswalk/block", {"crosswalk_id": cross[0]["crosswalk_id"], "confirm": True})
t.check("the crosswalk is read-only until editing is turned on", code == 409 and "read-only" in body["error"], body)
t.ok_post("/api/crosswalk/editing", {"on": True})
code, body = t.post("/api/crosswalk/block", {"crosswalk_id": cross[0]["crosswalk_id"]})
t.check("marking blocked asks first", body.get("needs_confirm"))
t.ok_post("/api/crosswalk/block", {"crosswalk_id": cross[0]["crosswalk_id"], "confirm": True})
listing = t.ok_get("/api/crosswalk?status=blocked")
t.check("the crosswalk filters by status", listing["total"] == 1 and listing["rows"][0]["status"] == "blocked")
t.check("and looks up by key or ID", t.ok_get("/api/crosswalk?text=" + obj["ID"])["total"] == 1 and t.ok_get("/api/crosswalk?text=recDemoPrg0000002")["total"] == 1 and t.ok_get("/api/crosswalk?text=%25")["total"] == 0)

# the gate for a real host
cfg_path = os.path.join(t.ROOT, "config.json")
original = open(cfg_path, encoding="utf-8").read()
cfg = json.loads(original)
cfg["workfront"]["base_url"] = "https://example.invalid"
open(cfg_path, "w", encoding="utf-8").write(json.dumps(cfg))
try:
    code, body = t.post("/api/load/start", {"definition_id": did, "count": 1})
    t.check("a push to another host is refused until allow_push is set", code == 403 and "allow_push" in body["error"], body)
finally:
    open(cfg_path, "w", encoding="utf-8").write(original)

mock = t.mock_state()
t.check("no delete was ever sent", mock["deletes"] == 0 and not [r for r in mock["requests"] if r["method"] == "DELETE"])
db = sqlite3.connect(os.path.join(t.ROOT, "db", "loader.db"))
dump = json.dumps([db.execute("SELECT * FROM %s" % n).fetchall() for n in ("load_runs", "load_run_rows", "crosswalk", "api_call_log", "app_meta")])
t.check("runs, crosswalk and the call log hold no record value", all(x not in dump for x in ("Harbor Renewal", "125000.5", "Phase one", "Orchard", "mockkey-0000")))
db.close()
t.check("the pages are served", t.http("GET", t.APP + "/load")[0] == 200 and t.http("GET", t.APP + "/crosswalk")[0] == 200)
t.finish()

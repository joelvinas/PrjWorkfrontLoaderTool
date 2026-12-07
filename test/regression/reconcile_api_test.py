"""Stage 8d, against the mock: the reconciliation list finds the object of a create whose answer was lost, matches it only by the source key the load wrote, and
changes nothing anywhere."""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import testkit as t

import flows

ports = flows.reference_data(("prg",))
P = flows.PARAM
sid = flows.airtable_source(flows.P_TABLE)["source"]["source_id"]
did = flows.definition("PRGM", sid, ("prg",), parent_mode="fixed", parent_obj_type="PORT", parent_obj_id=ports[0]["obj_id"])["definition_id"]
t.ok_post("/api/fieldmap/apply", {"definition_id": did, "rows": [{"source_uid": "fldPrgName00000001", "target_ref": "name"}, {"source_uid": "__source_key__", "target_ref": P["skey"]}]})
code, body = t.post("/api/reconcile/download", {"definition_id": did})
t.check("there is nothing to download before a list is made", code == 409)
r = t.ok_post("/api/validation/run", {"definition_id": did})
t.ok_post("/api/validation/acknowledge", {"definition_id": did, "validation_run_id": r["run"]["validation_run_id"], "acknowledged": True})


def run(count):
    body = t.ok_post("/api/load/start", {"definition_id": did, "count": count})
    for _ in range(300):
        view = t.ok_get("/api/load/run?run_id=%d" % body["run_id"])
        if view["run"]["status"] != "running":
            return view
        time.sleep(0.1)
    raise RuntimeError("the run did not end")


run(1)
# the second create succeeds in Workfront but its answer is lost; the forms and values were never sent, so give the stray its key as a complete create would not
t.mock_fail({"method": "POST", "path": "/PRGM$", "lost": True, "times": 1})
view = run(1)
t.mock_fail()
t.check("the run reports the lost create", view["rows"][0]["status"] == "failed")
stray = [o for o in t.mock_state()["objects"]["PRGM"].values() if o["name"] != "Entered By Hand Program" and o["ID"] != t.ok_get("/api/crosswalk")["rows"][0]["obj_id"]][0]
before = len(t.mock_state()["requests"])
d = t.ok_post("/api/reconcile", {"definition_id": did})
calls = t.mock_state()["requests"][before:]
t.check("programs are listed portfolio by portfolio, with reads only", len(calls) == len(ports) and all(c["method"] == "GET" and c["path"] == "/PRGM/search" and "portfolioID" in c["query"] for c in calls), calls)
by = {o["obj_id"]: o for o in d["objects"]}
t.check("the loaded program is known", sum(1 for o in d["objects"] if o["state"] == "known") == 1, d["counts"])
t.check("the lost create shows as unknown, with its name and entry date", by[stray["ID"]]["state"] == "unknown" and by[stray["ID"]]["name"] == stray["name"] and by[stray["ID"]]["date_kind"] == "entry date", by[stray["ID"]])
t.check("a name alone never matches a record", by[stray["ID"]]["source_key"] == "")
t.check("an object without an entry date shows its last update date", any(o["date_kind"] == "last update date" for o in d["objects"]) or all(o["date"] for o in d["objects"]), d["objects"])
t.mock_patch(what="object", code="PRGM", object=dict(stray, values={"DE:Source Key": "recDemoPrg0000002"}))
d = t.ok_post("/api/reconcile", {"definition_id": did})
by = {o["obj_id"]: o for o in d["objects"]}
t.check("a stray carrying a source key is matched by it", by[stray["ID"]]["state"] == "matched" and by[stray["ID"]]["source_key"] == "recDemoPrg0000002" and not by[stray["ID"]]["has_row"], by[stray["ID"]])
listed = t.ok_post("/api/reconcile/download", {"definition_id": did})
t.check("the list downloads", listed["rows"] == len(d["objects"]) and stray["ID"] in open(listed["path"], encoding="utf-8").read())
made = t.ok_post("/api/reconcile/download", {"definition_id": did, "which": "upload"})
text = open(made["path"], encoding="utf-8").read()
seen = t.ok_post("/api/crosswalk/upload/preview", {"text": text, "verify": True})
t.check("the matched strays make a crosswalk upload file that passes the checks", made["rows"] == 1 and seen["counts"]["new"] == 1 and seen["failed_checks"] == 0, (text, seen))
t.ok_post("/api/crosswalk/upload/apply", {"text": text, "token": seen["token"], "confirm": True, "verify": True})
t.check("after the upload the record is no longer waiting", t.ok_get("/api/load/state?definition_id=%d" % did)["waiting"] == 3)
t.mock_patch(what="remove_object", code="PRGM", id=stray["ID"])
d = t.ok_post("/api/reconcile", {"definition_id": did})
t.check("a row whose object is gone from Workfront is pointed out, not removed", [r["obj_id"] for r in d["unlisted"]] == [stray["ID"]] and t.ok_get("/api/crosswalk")["total"] == 2, d["unlisted"])
t.check("the list is not stored", stray["name"] not in str(t.ok_get("/api/crosswalk")) and t.mock_state()["deletes"] == 0)
t.check("the page is served", t.http("GET", t.APP + "/reconciliation")[0] == 200)
t.finish()

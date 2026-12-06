"""The Import schema from Airtable button: one read-only Metadata call, manifest.json saved as received, the token kept secret."""
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import testkit as t

import flows
import mock_airtable

d = t.ok_post("/api/airtable/import")
seen = t.http("GET", t.MOCK_AT + "/_mock/state")[1]["requests"]
t.check("exactly one Metadata API call is made, for the tables of the base", seen == ["/v0/meta/bases/appDemoBase000001/tables"], seen)
t.check("the tables are offered", [x["name"] for x in d["tables"]] == ["Programs", "Projects"])
path = os.path.join(t.ROOT, "manifest", "manifest.json")
t.check("manifest.json is saved next to data_input/", os.path.isfile(path) and os.path.normpath(d["manifest"]) == os.path.normpath(path))
saved = open(path, "rb").read()
t.check("with its SHA-256 fingerprint", d["sha256"] == __import__("hashlib").sha256(saved).hexdigest())
src = t.ok_post("/api/source/create", {"path": flows.data_path("airtable_data.json"), "origin": "airtable", "schema_path": d["manifest"], "schema_table_id": flows.J_TABLE})
f = {x["source_uid"]: x for x in src["fields"]}
t.check("it loads exactly as the file route does", f["fldPrjBuffer000001"]["source_expression"] == "ROUND({fldPrjEstimate0001} * 1.1, 2)" and f["fldPrjRegion000001"]["field_class"] == "unsupported")
t.check("a second import of the same schema keeps one file", t.ok_post("/api/airtable/import")["previous_kept_as"] is None)
open(path, "w").write("{}")
t.check("a different earlier manifest is kept, not lost", t.ok_post("/api/airtable/import")["previous_kept_as"])
log = t.ok_get("/api/calllog?system=airtable")
t.check("the call is logged without the token", log["total"] == 3 and mock_airtable.TOKEN not in json.dumps(log))
conn = sqlite3.connect(os.path.join(t.ROOT, "db", "loader.db"))
dump = "\n".join(conn.iterdump())
conn.close()
t.check("the token is not in the database or the manifest", mock_airtable.TOKEN not in dump and mock_airtable.TOKEN not in saved.decode("utf-8"))

cfg_path = os.path.join(t.ROOT, "config.json")
cfg = json.load(open(cfg_path))
good = dict(cfg["airtable"])
cfg["airtable"]["token"] = "patWRONG000000.11111111111111111111111111"
json.dump(cfg, open(cfg_path, "w"))
code, body = t.post("/api/airtable/import")
t.check("a rejected token is explained and not repeated", code == 502 and "401" in body["error"] and "patWRONG" not in json.dumps(body), body)
t.check("a failed import leaves the manifest alone", open(path, "rb").read() == saved)
cfg["airtable"] = {"token": "", "base_id": ""}
json.dump(cfg, open(cfg_path, "w"))
code, body = t.post("/api/airtable/import")
t.check("without a token the button explains what to set", code == 400 and "config.json" in body["error"])
t.finish()

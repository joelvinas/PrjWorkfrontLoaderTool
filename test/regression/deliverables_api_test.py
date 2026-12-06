"""Stage 8e: the deliverables zip holds the reports, the mapping, the crosswalk and the summaries, and no record value or stored option mapping."""
import io
import os
import sys
import time
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import testkit as t

import flows

ports = flows.reference_data(("prg",))
P = flows.PARAM
sid = flows.airtable_source(flows.P_TABLE)["source"]["source_id"]
did = flows.definition("PRGM", sid, ("prg",), parent_mode="fixed", parent_obj_type="PORT", parent_obj_id=ports[0]["obj_id"])["definition_id"]
t.ok_post("/api/fieldmap/apply", {"definition_id": did, "rows": [{"source_uid": "fldPrgName00000001", "target_ref": "name"}, {"source_uid": "fldPrgRegion000001", "target_ref": P["region"]}]})
t.ok_post("/api/options-map/apply", {"definition_id": did, "changes": [{"target_ref": P["region"], "source_value": "Central", "option_id": flows.opt("region", "North")}]})
r = t.ok_post("/api/validation/run", {"definition_id": did})
t.ok_post("/api/validation/acknowledge", {"definition_id": did, "validation_run_id": r["run"]["validation_run_id"], "acknowledged": True})
body = t.ok_post("/api/load/start", {"definition_id": did, "count": 2})
for _ in range(300):
    if t.ok_get("/api/load/run?run_id=%d" % body["run_id"])["run"]["status"] != "running":
        break
    time.sleep(0.1)
made = t.ok_post("/api/deliverables", {"definition_id": did})
with zipfile.ZipFile(made["path"]) as z:
    names = z.namelist()
    text = {n: z.read(n).decode("utf-8") for n in names}
t.check("the package holds every deliverable", names == ["README.txt", "calculated_fields.csv", "calculated_fields.html", "unsupported_fields.csv", "field_mapping.csv", "crosswalk.csv",
                                                     "load_runs.csv", "load_run_rows.csv", "validation_summary.csv"], names)
t.check("the crosswalk and run rows carry the keys and IDs", "recDemoPrg0000002" in text["crosswalk.csv"] and "recDemoPrg0000002" in text["load_run_rows.csv"], text["crosswalk.csv"])
t.check("the calculated and unsupported fields are listed", "Remaining" in text["calculated_fields.csv"] and len(text["unsupported_fields.csv"].splitlines()) > 1)
t.check("the validation summary has a line per field", len(text["validation_summary.csv"].splitlines()) >= 3, text["validation_summary.csv"])
everything = "".join(text.values())
t.check("no record value and no stored option mapping is in it", all(v not in everything for v in ("Harbor Renewal", "Orchard", "Central", "mockkey-0000")), [v for v in ("Harbor Renewal", "Orchard", "Central") if v in everything])
code, data = t.get(made["url"])
t.check("it downloads from the export folder", code == 200 and zipfile.ZipFile(io.BytesIO(data)).namelist() == names)
t.finish()

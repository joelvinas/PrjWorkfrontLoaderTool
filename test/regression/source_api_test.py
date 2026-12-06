"""Stage 2: file listing, SHA-256 change detection, inferred, file and Airtable schemas, field classes, the reader (CSV and nested JSON) and the staging table."""
import hashlib
import json
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import testkit as t

import core
import datafiles
import extractcsv
import flows
import schema
import staging

listing = t.ok_get("/api/source/files")
names = {f["name"] for f in listing["files"]}
t.check("data_input files are listed with fingerprints", {"airtable_data.json", "tasks.csv"} <= names and "README.txt" not in names, names)
raw = open(flows.data_path("tasks.csv"), "rb").read()
t.check("the fingerprint is the file's SHA-256", [f for f in listing["files"] if f["name"] == "tasks.csv"][0]["sha256"] == hashlib.sha256(raw).hexdigest())

info = t.ok_post("/api/source/inspect", {"path": flows.data_path("airtable_data.json")})
t.check("a multi-table JSON file lists its tables", [x["table_id"] for x in info["tables"]] == [flows.P_TABLE, flows.J_TABLE] and info["tables"][1]["records"] == 12, info["tables"])

# inferred schema from a CSV
src = flows.csv_source()
types = {f["source_uid"]: f for f in src["fields"]}
t.check("inferred types follow the fixed rules", [types[k]["type"] for k in ("Task Key", "Task Name", "Due", "Hours", "Done", "Notes")] == ["text", "text", "text", "text", "text", "text"], [(k, v["type"]) for k, v in types.items()])
t.check("each inferred type shows its rule", all(f["type_rule"] for f in src["fields"]))
inf = lambda v: schema.infer_type(v)[0]
t.check("number, boolean, date, date-time, unknown", (inf(["1", "-2.5"]), inf(["true", True]), inf(["2026-01-02"]), inf(["2026-01-02", "2026-01-02T03:04:05.000Z"]), inf(["", "  "])) == ("number", "boolean", "date", "datetime", "unknown"))
t.check("a leading zero is not a number", inf(["007", "010"]) == "text")
t.check("a non-ISO date stays text", inf(["03/04/2026"]) == "text")
t.check("every inferred field is a value field", all(f["field_class"] == "value" for f in src["fields"]))
t.check("the label of a plain file is its name", src["source"]["label"] == "tasks")

# change detection
with open(flows.data_path("tasks.csv"), "ab") as fh:
    fh.write(b'T-4,Extra task,06/01/2026,1,no,added\r\n')
d = t.ok_get("/api/source?source_id=%d" % src["source"]["source_id"])
t.check("a changed byte is detected", d["status"]["state"] == "changed" and d["status"]["current"]["sha256"] != d["status"]["baseline"]["sha256"], d["status"])
open(flows.data_path("tasks.csv"), "wb").write(raw)
os.utime(flows.data_path("tasks.csv"))
t.check("a re-saved identical file is not a change", t.ok_get("/api/source?source_id=%d" % src["source"]["source_id"])["status"]["state"] == "same")
open(flows.data_path("tasks.csv"), "wb").write(raw.replace(b"Task Key,Task Name,Due,Hours,Done,Notes", b"Task Key,Task Name,Due,Hours,Done,Comments"))
accepted = t.ok_post("/api/source/accept", {"source_id": src["source"]["source_id"]})
t.check("accepting reports added and removed fields", accepted["warnings"]["added"] == ["Comments"] and accepted["warnings"]["removed"] == ["Notes"] and accepted["status"]["state"] == "same", accepted["warnings"])
open(flows.data_path("tasks.csv"), "wb").write(raw)
os.rename(flows.data_path("tasks.csv"), flows.data_path("tasks.moved"))
t.check("a missing file is reported apart from a changed one", t.ok_get("/api/source?source_id=%d" % src["source"]["source_id"])["status"]["state"] == "missing")
os.rename(flows.data_path("tasks.moved"), flows.data_path("tasks.csv"))

# schema editor
t.ok_post("/api/source/accept", {"source_id": src["source"]["source_id"]})
edited = t.ok_post("/api/source/fields", {"source_id": src["source"]["source_id"], "fields": [
    {"source_uid": "Hours", "type": "number"}, {"source_uid": "Done", "field_class": "calculated", "source_expression": "{Hours} * 2"},
    {"source_uid": "Task Key", "type": "lookup"}, {"source_uid": "Due", "discard": True}]})
types = {f["source_uid"]: f for f in edited["fields"]}
t.check("class follows the type", types["Task Key"]["field_class"] == "unsupported" and types["Hours"]["field_class"] == "value")
t.check("a hand-marked calculation keeps its pasted formula and references", types["Done"]["source_expression"] == "{Hours} * 2" and types["Done"]["referenced"] == ["Hours"], types["Done"])
t.check("a hand-marked lookup with no source says so", types["Task Key"]["looks_up"] == "Not stated in the schema; not mappable")
t.check("discard is stored", types["Due"]["discard"] == 1)

# schema file
path = flows.data_path("tasks_schema.csv")
open(path, "w", encoding="utf-8", newline="").write("source_uid,name,type,expression,lookup_table,lookup_field\r\nTask Key,Task Key,text,,,\r\nTask Name,Task Name,text,,,\r\nDone,Done,calculated,,,\r\nNotes,Notes,rollup,,Projects,Budget\r\n")
filed = t.ok_post("/api/source/create", {"path": flows.data_path("tasks.csv"), "origin": "schema_file", "schema_path": path})
types = {f["source_uid"]: f for f in filed["fields"]}
t.check("a schema file sets classes", types["Done"]["field_class"] == "calculated" and types["Notes"]["field_class"] == "unsupported")
t.check("a calculated field with no formula has none", types["Done"]["source_expression"] is None)
t.check("lookup details come from the file", types["Notes"]["looks_up"].startswith("table Projects, field Budget"), types["Notes"]["looks_up"])
open(path, "w", encoding="utf-8").write("source_uid,name,type\r\na,a,wibble\r\n")
code, body = t.post("/api/source/create", {"path": flows.data_path("tasks.csv"), "origin": "schema_file", "schema_path": path})
t.check("an unknown type in a schema file loads nothing", code == 400 and "wibble" in body["error"], body)

# airtable
text = open(flows.data_path("airtable_schema.json"), encoding="utf-8").read()
tables = t.ok_post("/api/source/schema-tables", {"schema_text": text})["tables"]
t.check("a pasted Airtable schema lists its tables", [x["name"] for x in tables] == ["Programs", "Projects"])
before = len(t.http("GET", t.MOCK_AT + "/_mock/state")[1]["requests"])
prg = flows.airtable_source(flows.P_TABLE)
f = {x["source_uid"]: x for x in prg["fields"]}
t.check("a schema file or paste makes no network call", len(t.http("GET", t.MOCK_AT + "/_mock/state")[1]["requests"]) == before)
t.check("source_uid is the Airtable field ID and the label the table ID", "fldPrgName00000001" in f and prg["source"]["label"] == flows.P_TABLE and prg["source"]["record_count"] == 5)
t.check("the formula is kept exactly", f["fldPrgRemain000001"]["source_expression"] == "{fldPrgBudget000001} - {fldPrgSpent0000001}" and f["fldPrgRemain000001"]["referenced"] == ["fldPrgBudget000001", "fldPrgSpent0000001"])
t.check("a formula the schema does not give stays empty", f["fldPrgScore0000001"]["source_expression"] is None)
t.check("linked and count fields are not supported", f["fldPrgProjects0001"]["field_class"] == "unsupported" and f["fldPrgCount0000001"]["field_class"] == "unsupported")
t.check("currency and checkbox translate by the fixed table", f["fldPrgBudget000001"]["type"] == "number" and f["fldPrgApproved0001"]["type"] == "boolean")
prj = flows.airtable_source(flows.J_TABLE)
f = {x["source_uid"]: x for x in prj["fields"]}
t.check("a lookup shows the table and field the schema states", f["fldPrjRegion000001"]["looks_up"] == "via Program (fldPrjProgram00001): table Programs (tblDemoPrograms0001), field Region (fldPrgRegion000001)", f["fldPrjRegion000001"]["looks_up"])
t.check("a rollup says when the schema gives no function", f["fldPrjBudgetSum001"]["looks_up"].endswith("function: not stated in the schema"), f["fldPrjBudgetSum001"]["looks_up"])
t.check("created time and collaborator are plain values", f["fldPrjCreated00001"]["field_class"] == "value" and f["fldPrjOwner0000001"]["field_class"] == "value")
t.check("attachments are not supported", f["fldPrjFiles0000001"]["field_class"] == "unsupported")
every = {k: schema.class_for(v) for k, v in schema.AIRTABLE_TYPES.items()}
t.check("the fixed class table", [every[k] for k in ("formula", "rollup", "multipleLookupValues", "multipleRecordLinks", "count", "button", "multipleAttachments", "createdTime", "autoNumber", "singleSelect")]
        == ["calculated", "unsupported", "unsupported", "unsupported", "unsupported", "unsupported", "unsupported", "value", "value", "value"])

# the reader: verbatim nested JSON, booleans, exact numbers
with tempfile.TemporaryDirectory() as folder:
    p = os.path.join(folder, "n.json")
    body = '[{"id":"x", "flag": true, "n": 1.50, "big": 12345678901234567890.123, "list": [ {"a":  1}, "b" ], "obj": {"k":null}, "gone": null, "s":"  keep  "}]'
    open(p, "w", encoding="utf-8").write(body)
    values = datafiles.read(p).tables[0].records[0][1]
    t.check("nested values are kept verbatim", values["list"] == '[ {"a":  1}, "b" ]' and isinstance(values["list"], datafiles.Nested) and values["obj"] == '{"k":null}', values)
    t.check("numbers keep their digits and booleans stay boolean", values["n"] == "1.50" and values["big"] == "12345678901234567890.123" and values["flag"] is True)
    t.check("null is absent and text is untouched", "gone" not in values and values["s"] == "  keep  " and values["id"] == "x")
    for bad, why in (('[{"a":1,"a":2}]', "twice"), ('[{"a":1}] x', "not valid"), ('{"x":1}', "layout"), ('[{"a":1}', "not valid")):
        open(p, "w", encoding="utf-8").write(bad)
        t.raises("bad JSON is refused: %s" % bad, core.AppError, lambda: datafiles.read(p), why)
    p = os.path.join(folder, "e.csv")
    doc = {"format": "x", "base_id": "appX", "table_id": "tblX", "table_name": "T", "record_count": 1, "fields": [{"field_id": "fldA", "field_name": "A", "data_type": "singleLineText"}, {"field_id": "fldB", "field_name": "B", "data_type": "multipleSelects"}],
           "records": [{"id": "rec1", "createdTime": "2026-01-01T00:00:00.000Z", "fields": {"fldA": "line1\nline2, \"q\"", "fldB": ["x", "y"]}}]}
    data, _summary = extractcsv.convert(doc)
    open(p, "wb").write(data)
    table = datafiles.read(p).tables[0]
    t.check("the converter's CSV layout is read back with IDs", table.table_id == "tblX" and table.records[0][0] == "rec1" and table.records[0][1]["fldA"] == 'line1\nline2, "q"' and table.records[0][1]["fldB"] == '["x", "y"]', table.records)
    open(p, "w", encoding="utf-8").write("a,a\r\n1,2\r\n")
    t.raises("duplicate CSV columns are refused", core.AppError, lambda: datafiles.read(p), "named a")
    open(p, "w", encoding="utf-8").write("a,b\r\n1,2,3\r\n")
    t.raises("extra cells are refused, never dropped", core.AppError, lambda: datafiles.read(p), "more cells")
    open(p, "wb").write("a,b\r\ncaf\u00e9,2\r\n".encode("cp1252"))
    got = datafiles.read(p)
    t.check("a Windows-1252 CSV is read and says so", got.tables[0].records[0][1]["a"] == "caf\u00e9" and got.notes)

    # staging
    p = os.path.join(folder, "s.json")
    open(p, "w", encoding="utf-8").write('[{"A":"1","B":true,"C":[1]},{},{"A":""}]')
    fields = [{"source_uid": "fA", "name": "A"}, {"source_uid": "B", "name": "B"}, {"source_uid": "C", "name": "C"}]
    with staging.Staging(p, None, fields, "lbl") as s:
        cols = [r[1] for r in s.conn.execute("PRAGMA temp.table_info(staging)")]
        t.check("staging has exactly four columns", cols == ["table_id", "record_id", "field_id", "field_value"], cols)
        t.check("it is a temp table held in memory", s.conn.execute("PRAGMA temp_store").fetchone()[0] == 2 and s.conn.execute("SELECT 1 FROM temp.sqlite_master WHERE name='staging'").fetchone())
        got = list(s.records())
        t.check("records pivot back by field ID, booleans and empty records kept", got == [("1", {"fA": "1", "B": True, "C": "[1]"}), ("2", {}), ("3", {"fA": ""})], got)
    t.check("the staging table is dropped at the end", s.conn is None)
    t.raises("the in-memory limit stops with an explanation", core.AppError, lambda: staging.Staging(p, None, fields, "lbl", False, 2).__enter__(), "file-backed")
    with staging.Staging(p, None, fields, "lbl", True, 2) as s:
        t.check("file-backed staging goes past the limit when chosen", len(s.record_ids) == 3)
    with staging.Staging(p, None, fields, "lbl", False, 5) as s:
        t.check("it warns when close to the limit", any("close to the limit" in w for w in s.warnings), s.warnings)

conn = sqlite3.connect(os.path.join(t.ROOT, "db", "loader.db"))
dump = "\n".join(conn.iterdump())
conn.close()
t.check("no record value is in the database", all(v not in dump for v in ("Dredge Survey", "Measure channel depth", "Harbor Renewal", "recDemoPrj", "owner@example.com")))
t.check("the page is served", t.http("GET", t.APP + "/source")[0] == 200)
t.finish()

"""Stage 4: the field mapping grid, targets, suggestions, derived fields, Apply, removal of orphaned option mappings, download, upload overwrite and undo."""
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import testkit as t

import derived
import fieldmap
import flows
import targets

flows.reference_data(("prg", "fund"))
sid = flows.airtable_source(flows.P_TABLE)["source"]["source_id"]
d = flows.definition("PRGM", sid, ("prg", "fund"))
did = d["definition_id"]
P = flows.PARAM
NAME, CODE, REGION, BUDGET = "fldPrgName00000001", "fldPrgCode00000001", "fldPrgRegion000001", "fldPrgBudget000001"


def state():
    return t.ok_get("/api/fieldmap?definition_id=%d" % did)


def row(s, uid):
    return next(r for r in s["rows"] if r["source_uid"] == uid)


def apply(pairs, **extra):
    rows = [{"source_uid": u, "target_ref": ref, "discard": ref == "DISCARD"} for u, ref in pairs.items()]
    return t.post("/api/fieldmap/apply", dict({"definition_id": did, "rows": rows}, **extra))


s = state()
t.check("the first row is the source key, never required", s["rows"][0]["source_uid"] == "__source_key__")
t.check("unsupported fields are apart, not in the grid", {u["name"] for u in s["unsupported"]} == {"Projects", "Project Count"} and not [r for r in s["rows"] if r["name"] == "Projects"], s["unsupported"])
t.check("natives first, then custom grouped by form in sequence", [x["group"] for x in s["targets"]][:3] == ["Native fields", "Native fields", "Program Details"] and s["targets"][-1]["group"] == "Program Funding")
by_name = {x["name"]: x for x in s["targets"]}
t.check("custom names carry DE:, natives none", "DE:Region" in by_name and "name" in by_name)
t.check("calculated targets are classed", by_name["DE:Remaining Budget"]["calc"] == "self" and by_name["DE:Budget With Reserve"]["calc"] == "other" and by_name["DE:Region"]["calc"] == "")
t.check("Name missing is a banner item", s["missing_native"] == ["Name"] and [b["name"] for b in s["bypassed"]] == ["DE:Sponsor Code"])

found = t.ok_post("/api/fieldmap/suggest", {"definition_id": did, "rows": []})["suggestions"]
t.check("rule 1 matches a name against a custom name without DE:", found[REGION]["target_ref"] == P["region"] and found[REGION]["rule"].startswith("Rule 1"), found)
t.check("no suggestion for calculated fields or the source key", "fldPrgRemain000001" not in found and "__source_key__" not in found)
t.check("an incompatible type is never suggested", all(targets.compatible("boolean", by_name_t["class"]) for by_name_t in s["targets"] if by_name_t["ref"] == found.get("fldPrgApproved0001", {}).get("target_ref")))
mine = t.ok_post("/api/fieldmap/suggest", {"definition_id": did, "rows": [{"source_uid": REGION, "target_ref": P["tnote"] if False else "description"}]})["suggestions"]
t.check("a row the user set is never overridden", REGION not in mine)


def tg(ref, name, label, klass="text"):
    return {"ref": ref, "name": name, "label": label, "class": klass}


def rw(uid, name, type_="text"):
    return {"source_uid": uid, "name": name, "type": type_, "field_class": "value"}


t.check("rule 2 ignores case, spaces, underscores and hyphens", fieldmap.suggest([rw("a", "program_code")], [tg("x", "DE:Program Code", "Code")], {})["a"]["rule"].startswith("Rule 2"))
t.check("two fitting targets give nothing", fieldmap.suggest([rw("a", "Code")], [tg("x", "DE:Code", "A"), tg("y", "DE:B", "Code")], {}) == {})
t.check("two sources wanting one target get nothing", fieldmap.suggest([rw("a", "my code"), rw("b", "My-Code")], [tg("x", "DE:MyCode", "MyCode")], {}) == {})
t.check("nothing close enough is suggested", fieldmap.suggest([rw("a", "Programme Code")], [tg("x", "DE:Program Code", "Code")], {}) == {})

code, body = apply({NAME: "name", CODE: "name"})
t.check("one target takes one source", code == 400 and "one source" in body["error"], body)
code, body = apply({"fldPrgProjects0001": P["notes"]})
t.check("an unsupported field cannot be mapped", code == 400 and "not supported" in body["error"])
code, body = apply({NAME: "f" * 32})
t.check("a target not on the definition is refused", code == 400)
before = t.ok_get("/api/definition?definition_id=%d" % did)["definition"]["mapping_version"]
code, body = apply({NAME: "name", REGION: P["region"], BUDGET: P["budget"], "fldPrgRemain000001": P["selfref"], "fldPrgNotes0000001": "DISCARD"})
t.check("Apply saves targets and discards and counts the changes", code == 200 and len(body["applied"]["added"]) == 4 and body["applied"]["discarded"] == ["Program Notes"], body.get("applied") or body)
t.check("counts: mapped, discarded, unmapped, calculated, not supported", body["counts"]["mapped"] == 4 and body["counts"]["discarded"] == 1 and body["counts"]["unsupported"] == 2 and body["counts"]["calculated"] == 4, body["counts"])
t.check("a calculated source field mapped is information, not a warning", [n["kind"] for n in row(body, "fldPrgRemain000001")["notes"]] == ["info"])
t.check("the mapping version moves", body["definition"]["mapping_version"] > before and body["missing_native"] == [])
t.check("the definition is complete once Name is mapped", "name" not in [p["code"] for p in body["definition"]["problems"]])
code, body = apply({NAME: "name", REGION: P["budget"], "fldPrgNotes0000001": P["region"]})
t.check("an odd pairing warns and does not block", code == 200 and row(body, REGION)["notes"][0]["kind"] == "warn", body)

# option mappings that an Apply would orphan
apply({NAME: "name", REGION: P["region"], BUDGET: P["budget"]})
db = sqlite3.connect(os.path.join(t.ROOT, "db", "loader.db"))


def seed_option():
    db.execute("INSERT OR REPLACE INTO option_value_map(definition_id, target_ref, source_value_key, source_value_display, option_id, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
               (did, P["region"], "central", "Central", flows.opt("region", "North"), "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"))
    db.commit()


def option_count():
    return db.execute("SELECT COUNT(*) FROM option_value_map WHERE definition_id=?", (did,)).fetchone()[0]


seed_option()
code, body = apply({NAME: "name", REGION: "DISCARD", BUDGET: P["budget"]})
t.check("orphaning option mappings needs approval, with the count", code == 409 and body["needs_confirm"] == "removals" and body["option_removals"][0]["count"] == 1 and option_count() == 1, body)
code, body = apply({NAME: "name", REGION: P["region"], CODE: P["notes"]})
t.check("an unrelated change keeps them", code == 200 and option_count() == 1)
code, body = apply({NAME: "name", REGION: P["notes"]}, approve_removals=True)
t.check("approved removal removes them", code == 200 and option_count() == 0)

# derived fields
expr = {"parts": [{"field": CODE}, {"field": "fldPrgSpent0000001"}, {"field": NAME}], "separator": " - ", "empty": "skip"}
shown = t.ok_post("/api/fieldmap/derived/preview", {"definition_id": did, "expression": expr, "target_ref": "name"})
t.check("the preview shows built values on screen", shown["preview"][0]["value"] == "PRG-001 - 4000 - Harbor Renewal" and shown["preview"][2]["value"] == "PRG-003 - Meridian Labs" and len(shown["preview"]) == 5, shown)
t.check("keep leaves the separators", derived.evaluate(dict(expr, empty="keep"), {CODE: "A", NAME: "B"}) == "A -  - B")
t.check("nothing from the record is no data", derived.evaluate(expr, {}) is None and derived.evaluate({"parts": [{"field": "a"}, {"text": "x"}], "separator": "", "empty": "skip"}, {"a": " "}) is None)
code, body = t.post("/api/fieldmap/derived/save", {"definition_id": did, "name": "Bad", "expression": {"parts": [{"field": "fldPrgProjects0001"}]}})
t.check("an unsupported field is not a part", code == 400)
s = t.ok_post("/api/fieldmap/derived/save", {"definition_id": did, "name": "Full name", "expression": expr})
t.check("a derived field is a row with uid derived:1", s["derived_uid"] == "derived:1" and row(s, "derived:1")["type"] == "derived")
code, body = apply({"derived:1": "name", REGION: P["region"], NAME: "DISCARD", "__source_key__": P["skey"]})
t.check("a discarded field can feed a derived field; the source key loads into a custom field", code == 200 and row(body, "derived:1")["status"] == "mapped" and row(body, "__source_key__")["status"] == "mapped", body)

# download, upload, undo
made = t.ok_post("/api/fieldmap/download", {"definition_id": did, "format": "csv", "bom": True})
raw = open(made["path"], "rb").read()
text = raw.decode("utf-8-sig")
lines = text.splitlines()
t.check("the CSV has the columns of the spec and a byte order mark", raw.startswith(b"\xef\xbb\xbf") and lines[0].replace('"', "") == ",".join(fieldmap.COLUMNS), lines[0])
records = fieldmap.parse_upload(text)
t.check("one row per source field and derived field, none unsupported", len(records) == len(state()["rows"]) and "fldPrgProjects0001" not in {r["source_uid"] for r in records})
region = next(r for r in records if r["source_uid"] == REGION)
t.check("a custom target keeps its DE: name and parameter ID", region["target_field_name"] == "DE:Region" and region["target_parameter_id"] == P["region"])
same = t.ok_post("/api/fieldmap/upload", {"definition_id": did, "text": text})
t.check("re-uploading the download changes nothing", same["rejected"] == [] and not any(same["changes"][k] for k in ("added", "changed", "removed", "discarded", "restored", "option_removals")), same)
as_json = t.ok_post("/api/fieldmap/download", {"definition_id": did, "format": "json"})
t.check("the JSON download reads back too", t.ok_post("/api/fieldmap/upload", {"definition_id": did, "text": open(as_json["path"], encoding="utf-8").read()})["rejected"] == [])

header = "source_uid,source_field_name,target_parameter_id,target_field_name,expression,discard\r\n"
upload = header + "".join([
    ",Program Name,,name,,\r\n",
    ",Program Code,,Program Notes,,false\r\n",
    "fldPrgProjects0001,Projects,,description,,\r\n",
    ",Nope,,description,,\r\n",
    "fldPrgSpent0000001,Spent," + "f" * 32 + ",,,\r\n",
    "fldPrgBudget000001,Approved Budget,,DE:Fiscal Year,,maybe\r\n",
    "fldPrgNotes0000001,Program Notes,,DE:Region,,\r\n",
    "fldPrgFunding00001,Funding Sources,,DE:Region,,\r\n",
    'derived:3,Broken,,description,"{""parts"":[{""field"":""gone""}]}",\r\n',
])
seed_option()
preview = t.ok_post("/api/fieldmap/upload", {"definition_id": did, "text": upload})
reasons = {r["row"]: r["reason"] for r in preview["rejected"]}
t.check("upload rejects unsupported, unknown, bad target, bad discard, doubled target and bad expression",
        reasons[4] == "not supported" and "no source field" in reasons[5] and "not on any form" in reasons[6] and "discard" in reasons[7] and "one target" in reasons[8] and "one target" in reasons[9] and "does not exist" in reasons[10], reasons)
t.check("the preview writes nothing", preview["needs_confirm"] and row(state(), "derived:1")["status"] == "mapped" and option_count() == 1)
t.check("the preview counts the option mappings it would remove", preview["changes"]["option_removals"][0]["count"] == 1)
done = t.ok_post("/api/fieldmap/upload", {"definition_id": did, "text": upload, "confirm": True})
s = done["state"]
t.check("confirming overwrites the whole mapping", row(s, NAME)["target_ref"] == "name" and row(s, CODE)["target_ref"] == P["notes"] and row(s, REGION)["status"] == "unmapped"
        and not [r for r in s["rows"] if r["type"] == "derived"] and option_count() == 0 and s["snapshot"], s["counts"])
s = t.ok_post("/api/fieldmap/undo", {"definition_id": did})
t.check("undo restores the mapping and derived fields, not option mappings", row(s, "derived:1")["target_ref"] == "name" and row(s, REGION)["target_ref"] == P["region"] and option_count() == 0 and not s["snapshot"], s["counts"])

# the not-supported list is a deliverable
listed = t.ok_post("/api/fieldmap/unsupported", {"definition_id": did, "bom": False})
sheet = open(listed["path"], encoding="utf-8", newline="").read().splitlines()
t.check("the not-supported list has the columns of the spec", sheet[0].replace('"', "") == ",".join(fieldmap.UNSUPPORTED_COLUMNS), sheet[0])
t.check("one row per not-supported field, with what the schema says", len(sheet) == 3 and "fldPrgProjects0001" in sheet[1] + sheet[2] and "Linked record" in sheet[1] + sheet[2] and "tblDemoProjects0001" in sheet[1] + sheet[2], sheet)
prj = flows.airtable_source(flows.J_TABLE)["source"]["source_id"]
other = flows.definition("PROJ", prj, (), name="Lookups")
listed = t.ok_post("/api/fieldmap/unsupported", {"definition_id": other["definition_id"]})
sheet = open(listed["path"], encoding="utf-8", newline="").read()
t.check("a lookup and a rollup name the table and field, or say it is not stated", "fldPrgRegion000001" in sheet and "fldPrgBudget000001" in sheet and "Program Budget Total" in sheet, sheet)

form = t.mock_state()["forms"][flows.FORM["prg"]]["entries"]
t.mock_patch(what="form_entries", id=flows.FORM["prg"], entries=[e for e in form if e["parameterID"] != P["region"]])
t.ok_post("/api/forms/refresh", {"category_id": flows.FORM["prg"]})
s = state()
t.check("a target gone from the form is flagged and kept", row(s, REGION)["stale"] and "no longer exists" in row(s, REGION)["notes"][0]["text"])
code, body = apply({"derived:1": "name", REGION: P["region"]})
t.check("Apply keeps the stale row as it is", code == 200 and row(body, REGION)["stale"], body)

# a form conflict blocks the page
flows.reference_data(("extra",))
t.mock_patch(what="form_entries", id=flows.FORM["prg"], entries=form)
t.ok_post("/api/forms/refresh", {"category_id": flows.FORM["prg"]})
d2 = flows.definition("PRGM", sid, ("prg", "extra"), name="Clash")
s = t.ok_get("/api/fieldmap?definition_id=%d" % d2["definition_id"])
t.check("a conflicting definition shows blocked", s["blocked"])
code, body = t.post("/api/fieldmap/apply", {"definition_id": d2["definition_id"], "rows": []})
t.check("and Apply is refused", code == 409 and "conflict" in body["error"])

rows = db.execute("SELECT * FROM field_map").fetchall() + db.execute("SELECT * FROM derived_fields").fetchall() + db.execute("SELECT * FROM field_map_snapshots").fetchall()
t.check("no record value is stored by mapping", "Harbor Renewal" not in json.dumps(rows) and "PRG-001" not in json.dumps(rows))
db.close()
t.check("the page is served", t.http("GET", t.APP + "/field-mapping")[0] == 200)
t.finish()

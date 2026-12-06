"""Stage 6: the option rule (steps 0 to 6), multi-select splitting, the option values page: unresolved listing, stored mappings, flags, removal, download and upload."""
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import testkit as t

import converters as cv
import flows
import optionsmap


def opts(*names):
    return [{"option_id": "id-" + n, "name": n} for n in names]


def how(value, options, cs=False, stored=None):
    option, rule = cv.match_option(value, options, cs, stored)
    return (option["name"] if option else None), rule


basic = opts("Red", "Blue", "Green")
t.check("rule 1: exact", how("Red", basic) == ("Red", "exact"))
t.check("rule 2: trim only, including the non-breaking space", how(" Red" + chr(0xA0), basic) == ("Red", "trim") and how("\tRed\r\n", basic) == ("Red", "trim"))
t.check("rule 3: ignoring case goes to the option's own spelling", how("RED", basic) == ("Red", "case") and how(" red ", basic) == ("Red", "case"))
t.check("rule 4: two options differ only by case and none is exact", how("RED", opts("Red", "red")) == (None, "ambiguous") and how("red", opts("Red", "red")) == ("red", "exact"))
t.check("rule 5: no match, and nothing close enough", how("Crimson", basic) == (None, "no_match") and how("Re d", basic) == (None, "no_match") and how("Dark  Red", opts("Dark Red")) == (None, "no_match"))
t.check("case folding, not lower-casing", how("STRASSE", opts("Stra" + chr(0xDF) + "e")) == ("Stra" + chr(0xDF) + "e", "case"))
t.check("rule 0: a stored mapping comes first, even over an exact match", how("Red", basic, stored={"red": {"id-Blue"}}) == ("Blue", "mapped"))
t.check("rule 0: a mapping to a missing option leaves the value unresolved", how("Crimson", basic, stored={"crimson": {"gone"}}) == (None, "missing_option"))
t.check("case-sensitive removes step 3", how("red", basic, cs=True) == (None, "case_only") and how(" Red ", basic, cs=True) == ("Red", "trim") and how("RED", opts("Red", "red"), cs=True) == (None, "ambiguous"))
t.check("case-sensitive keys keep the case", cv.norm_key(" Red ", True) == "Red" and cv.norm_key(" Red ", False) == "red")
t.check("multi-select splits on the delimiter, trims and drops empties", cv.split_multi("Red, Blue ,,Green ", ",") == (["Red", "Blue", "Green"], 0) and cv.split_multi("a;b", ";") == (["a", "b"], 0))
t.check("a JSON array is taken element by element, with no split", cv.split_multi('["Red, dark", " Blue", null, 4]', ",") == (["Red, dark", " Blue", "4"], 0))
t.check("an object in a list is not a plain value", cv.split_multi('[{"a":1}]', ",") == ([], 1))

flows.reference_data(("prj",))
sid = flows.airtable_source(flows.J_TABLE)["source"]["source_id"]
did = flows.definition("PROJ", sid, ("prj",))["definition_id"]
P = flows.PARAM
COLOR, TAGS = "fldPrjColor0000001", "fldPrjTags00000001"
t.ok_post("/api/fieldmap/apply", {"definition_id": did, "rows": [{"source_uid": "fldPrjName00000001", "target_ref": "name"}, {"source_uid": COLOR, "target_ref": P["color"]},
                                                                {"source_uid": TAGS, "target_ref": P["tags"]}]})


def state():
    return t.ok_get("/api/options-map?definition_id=%d" % did)


def section(s, ref):
    return next(x for x in s["fields"] if x["target_ref"] == ref)


def row(s, ref, value):
    return next((r for r in section(s, ref)["rows"] if r["value"] == value), None)


first = state()
color = section(first, P["color"])
t.check("options are pulled when missing and said so", set(first["pulled"]) == {"DE:Status Color", "DE:Delivery Tags"}, first["pulled"])
t.check("only unresolved values are listed", [r["value"] for r in color["rows"]] == ["Crimson"], color["rows"])
r = color["rows"][0]
t.check("with its records, share of all records and reason", r["records"] == 2 and r["pct"] == "16.67%" and r["reason"] == "no_match" and r["status"] == "unresolved", r)
t.check("automatic resolutions are listed apart with case changes", {(a["spelling"], a["option"], a["how"]) for a in color["automatic"]} >= {("RED", "Red", "case"), (" blue ", "Blue", "case"), ("Blue", "Blue", "exact")}, color["automatic"])
t.check("the tags field is validated", section(first, P["tags"])["counts"]["unresolved"] == 0 and section(first, P["tags"])["rows"] == [])
before = len(t.mock_state()["requests"])
state()
t.check("options already on disk are not pulled again", len(t.mock_state()["requests"]) == before)

db = sqlite3.connect(os.path.join(t.ROOT, "db", "loader.db"))
count = lambda: db.execute("SELECT COUNT(*) FROM option_value_map").fetchone()[0]
t.check("looking stores nothing", count() == 0)


def apply(changes=(), case=None):
    return t.post("/api/options-map/apply", {"definition_id": did, "changes": [{"target_ref": a, "source_value": b, "option_id": c} for a, b, c in changes], "case_sensitive": case or {}})


code, body = apply([(P["color"], "Crimson", "nope")])
t.check("the destination must be an option of the field", code == 400)
code, body = apply([(P["color"], "Blue", flows.opt("color", "Red"))])
t.check("only unresolved values take a mapping", code == 400 and count() == 0, body)
code, body = apply([(P["color"], "Crimson", flows.opt("color", "Red"))])
t.check("a choice is stored on Apply", code == 200 and body["applied"]["added"] == 1 and row(body, P["color"], "Crimson")["status"] == "mapped" and section(body, P["color"])["counts"]["unresolved"] == 0, body)
stored = db.execute("SELECT source_value_key, source_value_display, option_id FROM option_value_map").fetchall()
t.check("only the call-out is stored, with its key and spelling", stored == [("crimson", "Crimson", flows.opt("color", "Red"))], stored)

code, body = apply(case={P["color"]: True})
c = section(body, P["color"])
t.check("Case-sensitive turns case differences into conflicts", {r["value"] for r in c["rows"] if r["status"] == "unresolved"} == {"RED", "blue", "green"} and row(body, P["color"], "Crimson")["status"] == "mapped", c["rows"])
t.check("the reason says why", row(body, P["color"], "RED")["reason"] == "case_only")
code, body = apply([(P["color"], "RED", flows.opt("color", "Red"))])
t.check("a mapping is made under the case-sensitive key", code == 200 and count() == 2)
code, body = apply(case={P["color"]: False})
t.check("turning it off flags the mapping that is no longer needed", row(body, P["color"], "RED")["status"] == "automatic" and row(body, P["color"], "RED")["flagged"], section(body, P["color"])["rows"])
asked = t.ok_post("/api/options-map/remove", {"definition_id": did, "mode": "flagged"})
t.check("flagged mappings are removed only after confirming the count", asked["count"] == 1 and count() == 2)
done = t.ok_post("/api/options-map/remove", {"definition_id": did, "mode": "flagged", "confirm": True})
t.check("then they go", done["removed"] == 1 and count() == 1)

# the option disappears in Workfront
t.mock_patch(what="remove_option", id=P["color"], name="Red")
t.ok_post("/api/options/refresh", {"parameter_id": P["color"]})
s = state()
t.check("a mapping to a missing option is flagged, not applied", row(s, P["color"], "Crimson")["status"] == "gone" and section(s, P["color"])["counts"]["unresolved"] >= 1 and count() == 1, section(s, P["color"])["rows"])
t.mock_patch(what="add_option", id=P["color"], name="Red")
t.ok_post("/api/options/refresh", {"parameter_id": P["color"]})
s = state()
new_red = next(o["option_id"] for o in section(s, P["color"])["options"] if o["name"] == "Red")

# download and upload
apply([(P["color"], "Crimson", new_red)])
made = t.ok_post("/api/options-map/download", {"definition_id": did, "format": "csv", "bom": True})
text = open(made["path"], encoding="utf-8-sig", newline="").read()
lines = text.splitlines()
t.check("the download has the columns of the spec", lines[0].replace('"', "") == ",".join(optionsmap.COLUMNS), lines[0])
t.check("and only the call-outs", len(lines) == 2 and "Crimson" in lines[1] and "mapped" in lines[1], lines)
same = t.ok_post("/api/options-map/upload", {"definition_id": did, "text": text})
t.check("re-uploading it changes nothing", same["added"] == same["changed"] == same["removed"] == 0 and same["rejected"] == [], same)
head = "target_parameter_id,source_uid,source_value,option_id,option_name\r\n"
upload = head + "".join(["%s,,Scarlet,,blue\r\n" % P["color"], "%s,,Teal,,\r\n" % P["color"], "%s,,RED,%s,\r\n" % (P["color"], new_red), "%s,,Mauve,,Purple\r\n" % P["color"],
                         ",nofield,Mauve,,Blue\r\n", "%s,,Ochre,,Blue\r\n" % P["color"], "%s,,OCHRE ,,Green\r\n" % P["color"], ",%s,Beige,,Green\r\n" % COLOR])
preview = t.ok_post("/api/options-map/upload", {"definition_id": did, "text": upload})
reasons = {r["row"]: r["reason"] for r in preview["rejected"]}
t.check("upload rejects an automatic value, a missing option, an unmapped field and doubled rows",
        "not a conflict" in reasons[4] and "exactly one option" in reasons[5] and "not a mapped choice field" in reasons[6] and "two rows" in reasons[7] and "two rows" in reasons[8], reasons)
t.check("a blank option is skipped, not rejected", preview["skipped"] == 1 and 3 not in reasons)
t.check("the preview counts and writes nothing", (preview["added"], preview["removed"]) == (2, 1) and count() == 1, preview)
t.ok_post("/api/options-map/upload", {"definition_id": did, "text": upload, "confirm": True})
t.check("confirming overwrites the stored mappings", sorted(r[0] for r in db.execute("SELECT source_value_display FROM option_value_map")) == ["Beige", "Scarlet"])
s = state()
t.check("a stored value that is not in the file is flagged unused", row(s, P["color"], "Scarlet")["status"] == "unused")
empty = t.ok_post("/api/options-map/upload", {"definition_id": did, "text": ""})
t.check("an empty upload asks, with the count", empty["empty"] and empty["needs_confirm"] and empty["stored"] == 2 and count() == 2)
t.ok_post("/api/options-map/upload", {"definition_id": did, "text": head, "confirm": True})
t.check("a header only upload purges", count() == 0)
code, body = t.post("/api/options-map/upload", {"definition_id": did, "text": "a,b\r\n1,2\r\n"})
t.check("another kind of file is refused", code == 400)

log = json.dumps(db.execute("SELECT * FROM api_call_log").fetchall())
t.check("no source value reaches the call log", "Crimson" not in log and "Scarlet" not in log)
db.close()
t.check("the page is served", t.http("GET", t.APP + "/options-mapping")[0] == 200)
t.finish()

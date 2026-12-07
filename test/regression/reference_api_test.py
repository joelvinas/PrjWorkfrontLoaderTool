"""Stage 1: portfolios and parent lists, custom forms from categoryParameters, DE: names, diff by ID, conflicts by parameter ID, calculated classes, once-a-day rule."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import testkit as t

import core
import flows
import refdata

data = t.ok_get("/api/portfolio")
t.check("a fresh database has an empty portfolio list", data["portfolios"]["items"] == [] and data["portfolios"]["refreshed_at"] is None)
data = t.ok_post("/api/portfolio/refresh")
t.check("refresh stores every portfolio", len(data["portfolios"]["items"]) == 3 and data["portfolios"]["refreshed_at"], data["portfolios"])
first = sorted(data["portfolios"]["items"], key=lambda p: p["obj_id"])[0]
t.mock_patch(what="object", code="PORT", object={"ID": first["obj_id"], "name": "Renamed Sample Portfolio", "objCode": "PORT"})
data = t.ok_post("/api/portfolio/refresh")
t.check("a rename is shown as a rename, matched by ID", data["changes"] == [{"change": "renamed", "id": first["obj_id"], "name": "Renamed Sample Portfolio", "old_name": first["name"]}], data["changes"])
data = t.ok_post("/api/parents/refresh", {"obj_code": "PRGM"})
t.check("program parent list refreshes", [p["name"] for p in data["parents"]["PRGM"]["items"]] == ["Entered By Hand Program"])
t.check("task parents need a project", t.post("/api/parents/refresh", {"obj_code": "TASK"})[0] == 400)

forms = t.ok_post("/api/forms/add", {"category_id": flows.FORM["prg"]})
t.check("a form is added with its field count", forms["forms"][0]["field_count"] == 8 and forms["forms"][0]["obj_code"] == "PRGM", forms["forms"])
requests = t.mock_state()["requests"]
t.check("the GET names customExpression explicitly", any("categoryParameters%3AcustomExpression" in r["query"] for r in requests if r["path"].startswith("/CTGY/")))
before = len(requests)
t.ok_post("/api/forms/add", {"category_id": flows.FORM["prg"]})
t.check("a form already on disk is not fetched again", len(t.mock_state()["requests"]) == before)
view = t.ok_get("/api/forms/fields?category_id=" + flows.FORM["prg"])
by_id = {f["parameter_id"]: f for f in view["fields"]}
region = by_id[flows.PARAM["region"]]
t.check("custom field names carry the DE: prefix", region["name"] == "DE:Region", region["name"])
t.check("label, types and required are kept", by_id[flows.PARAM["sponsor"]]["required"] == 1 and region["display_type"] == "SLCT" and by_id[flows.PARAM["skey"]]["label"] == "Source record key")
t.check("fields keep the form order", [f["form_order"] for f in view["fields"]] == list(range(1, 9)))
t.check("the self-referential pattern is the green class", by_id[flows.PARAM["selfref"]]["calc_class"] == "self")
reserve = None
t.ok_post("/api/forms/add", {"category_id": flows.FORM["fund"]})
for f in t.ok_get("/api/forms/fields?category_id=" + flows.FORM["fund"])["fields"]:
    if f["parameter_id"] == flows.PARAM["reserve"]:
        reserve = f
t.check("any other calculation is yellow", reserve["calc_class"] == "other")
cc = lambda e, d="TEXT": refdata.calc_class({"custom_expression": e, "display_type": d})
t.check("self-referential ignores spacing and case of names", cc(' = if( isblank({ME}) , "" , {me} ) ') == "self")
t.check("text inside quotes still matters", cc('=IF(ISBLANK({me})," ",{me})') == "other")
t.check("a near variant is not green", cc('=IF(ISBLANK({me}),0,{me})') == "other" and cc("=SUM({me},1)") == "other")
t.check("calculated with no expression is unknown", cc(None, "CALC") == "unknown" and cc(None) == "")
t.check("DE: prefix is added once", refdata.de_name("Region") == "DE:Region" and refdata.de_name("DE:Region") == "DE:Region")

forms = t.ok_post("/api/forms/add", {"category_id": flows.FORM["extra"]})
pairs = forms["conflicts"]["pairs"]
t.check("a shared parameter ID is a conflict", len(pairs) == 1 and pairs[0]["fields"][0]["parameter_id"] == flows.PARAM["region"], pairs)
# rename-and-replace: same names, different IDs, no conflict; same ID with another name still conflicts
a = {"parameter_id": "p1", "name": "DE:Q1 Total Actuals", "label": "x"}
b = {"parameter_id": "p2", "name": "DE:Q1 Actuals", "label": "x"}
c = {"parameter_id": "p1", "name": "DE:Other", "label": "y"}
t.check("two different parameters with one name do not conflict", refdata.find_conflicts([("A", "A", [dict(a, name="DE:Q1 Actuals")]), ("B", "B", [b])])["pairs"] == [])
t.check("one parameter under two names does conflict", len(refdata.find_conflicts([("A", "A", [a]), ("B", "B", [c])])["pairs"]) == 1)
three = refdata.find_conflicts([(x, x, [a]) for x in "ABC"])
t.check("a field on three forms lists every form", three["shared"][0]["forms"] == ["A", "B", "C"] and len(three["pairs"]) == 3)

entries = t.mock_state()["forms"][flows.FORM["prg"]]["entries"]
t.mock_patch(what="param", id=flows.PARAM["region"], set={"name": "Sales Region"})
t.mock_patch(what="param", id=flows.PARAM["notes"], set={"displayType": "TEXT"})
t.mock_patch(what="form_entries", id=flows.FORM["prg"], entries=[e for e in entries if e["parameterID"] != flows.PARAM["spent"]])
result = t.ok_post("/api/forms/refresh", {"category_id": flows.FORM["prg"]})
kinds = {(c["change_type"], c["parameter_id"]) for c in result["changes"][flows.FORM["prg"]]}
t.check("refresh diff is by ID: rename, removal, type change", kinds == {("renamed", flows.PARAM["region"]), ("removed", flows.PARAM["spent"]), ("display_type_changed", flows.PARAM["notes"])}, kinds)

before = len(t.mock_state()["requests"])
core.STATE["db_path"] = os.path.join(t.ROOT, "db", "loader.db")
done, failed = refdata.auto_refresh([flows.FORM["prg"]])
t.check("an automatic refresh does nothing for a form refreshed today", done == [] and len(t.mock_state()["requests"]) == before)
with core.db() as conn:
    conn.execute("UPDATE custom_forms SET fields_extracted_at='2000-01-01T00:00:00Z' WHERE category_id=?", (flows.FORM["prg"],))
done, failed = refdata.auto_refresh([flows.FORM["prg"]])
again, _ = refdata.auto_refresh([flows.FORM["prg"]])
t.check("an automatic refresh runs once on a new day and only once", done == [flows.FORM["prg"]] and again == [], (done, again))

code, body = t.post("/api/forms/add", {"category_id": "0" * 32})
t.check("an unknown CategoryID is reported", code == 502 and "no longer exists" in body["error"], body)
code, body = t.post("/api/forms/add", {"category_id": "../PORT/search"})
t.check("a CategoryID that is not an ID is refused", code == 400, body)

options = t.ok_post("/api/options/refresh", {"parameter_id": flows.PARAM["color"]})
t.check("options are pulled by parameter and dated", [o["name"] for o in options["options"]] == ["Red", "Blue", "Green"] and options["options_at"])
native = t.ok_post("/api/native/refresh", {"obj_code": "PROJ"})
name = [f for f in native["fields"] if f["field_name"] == "name"][0]
t.check("native metadata marks Name required with its length", name["required"] == 1 and name["max_length"] == 255)
removal = t.ok_post("/api/forms/remove", {"category_id": flows.FORM["extra"]})
t.check("removing a form asks first", removal.get("needs_confirm") is True)
removed = t.ok_post("/api/forms/remove", {"category_id": flows.FORM["extra"], "confirm": True})
t.check("removing deletes only the local copy", len(removed["forms"]) == 2 and not removed["conflicts"]["pairs"])
t.check("nothing was ever deleted in Workfront", t.mock_state()["deletes"] == 0 and all(r["method"] == "GET" for r in t.mock_state()["requests"]))
for path in ("/portfolio", "/custom-forms"):
    t.check("page %s is served" % path, t.http("GET", t.APP + path)[0] == 200)
t.finish()

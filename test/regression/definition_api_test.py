"""Stage 3: definitions, forms with PRIMARY and sequence, the conflict panel data, call plan preview, parent setup, relationship file format, filters and keys."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import testkit as t

import definitions
import flows
import relationship

ports = flows.reference_data(("prg", "fund"))
src = flows.airtable_source(flows.P_TABLE)["source"]
sid = src["source_id"]

d = flows.definition("PRGM", sid, ("prg", "fund"), parent_mode="fixed", parent_obj_type="PORT", parent_obj_id=ports[0]["obj_id"])
t.check("a definition is saved with forms in sequence, one primary",
        [(f["category_id"], f["sequence"], f["is_primary"]) for f in d["forms"]] == [(flows.FORM["prg"], 1, 1), (flows.FORM["fund"], 2, 0)], d["forms"])
t.check("without a Name mapping it is incomplete", [p["code"] for p in d["problems"]] == ["name"] and "Name not mapped" in d["problems"][0]["message"], d["problems"])
base = {"definition_id": d["definition_id"], "name": "Load PRGM", "obj_code": "PRGM", "source_id": sid}
code, body = t.post("/api/definition/save", dict(base, forms=[{"category_id": flows.FORM["prg"]}, {"category_id": flows.FORM["fund"]}]))
t.check("exactly one primary is required", code == 400 and "primary" in body["error"])
code, body = t.post("/api/definition/save", dict(base, forms=[{"category_id": flows.FORM["prg"], "is_primary": True}, {"category_id": flows.FORM["prg"]}]))
t.check("a form cannot be listed twice", code == 400)


def form_list(*keys):
    return [{"category_id": flows.FORM[k], "is_primary": i == 0} for i, k in enumerate(keys)]


before = len(t.mock_state()["requests"])
plan = t.ok_post("/api/definition/plan", {"obj_code": "PRGM", "forms": form_list("prg", "fund"), "parent_mode": "fixed", "parent_obj_type": "PORT"})["plan"]
t.check("the call plan: create with categoryID, assignCategories with the full list in order, then values",
        len(plan) == 3 and flows.FORM["prg"] in plan[0] and "portfolioID" in plan[0] and plan[1].index(flows.FORM["prg"]) < plan[1].index(flows.FORM["fund"]) and "DE:" in plan[2], plan)
swapped = [{"category_id": flows.FORM["fund"]}, {"category_id": flows.FORM["prg"], "is_primary": True}]
reversed_plan = t.ok_post("/api/definition/plan", {"obj_code": "PRGM", "forms": swapped})["plan"]
t.check("the order shown follows the sequence, not the primary", reversed_plan[1].index(flows.FORM["fund"]) < reversed_plan[1].index(flows.FORM["prg"]))
one = t.ok_post("/api/definition/plan", {"obj_code": "PRGM", "forms": form_list("prg")})["plan"]
t.check("one form needs no assignCategories", len(one) == 2 and "assignCategories" not in " ".join(one))
t.check("the preview sends nothing", len(t.mock_state()["requests"]) == before)

result = t.ok_post("/api/definition/check-forms", {"category_ids": [flows.FORM["prg"]], "obj_code": "PRGM"})
t.check("the chosen form is green", result["selected"][flows.FORM["prg"]]["state"] == "green")
result = t.ok_post("/api/definition/check-forms", {"category_ids": [flows.FORM["prg"], flows.FORM["extra"]], "obj_code": "PRGM"})
t.check("an unknown form is fetched before it is checked", result["selected"][flows.FORM["extra"]]["field_count"] == 2)
t.check("both forms of a conflict are red, with the parameter",
        result["selected"][flows.FORM["extra"]]["state"] == "red" and result["conflicts"]["pairs"][0]["fields"][0]["parameter_id"] == flows.PARAM["region"])
result = t.ok_post("/api/definition/check-forms", {"category_ids": [flows.FORM["prg"]], "obj_code": "PRGM"})
t.check("other forms that would conflict are flagged in the picker", result["others"][flows.FORM["extra"]]["conflict"] and not result["others"][flows.FORM["fund"]]["conflict"], result["others"])
result = t.ok_post("/api/definition/check-forms", {"category_ids": [flows.FORM["prj"]], "obj_code": "PRGM"})
t.check("a form of another object type is warned about", result["selected"][flows.FORM["prj"]]["wrong_object"])
d2 = flows.definition("PRGM", sid, ("prg", "extra"), name="Clashing")
t.check("a red form can be chosen, and the definition is incomplete", "conflict" in [p["code"] for p in d2["problems"]], d2["problems"])
t.check("the plan shows the conflict instead", t.ok_post("/api/definition/plan", {"obj_code": "PRGM", "forms": form_list("prg", "extra")})["plan"] == [])
# fixed in Workfront, then refreshed to verify
extra = t.mock_state()["forms"][flows.FORM["extra"]]["entries"]
t.mock_patch(what="form_entries", id=flows.FORM["extra"], entries=[e for e in extra if e["parameterID"] != flows.PARAM["region"]])
t.ok_post("/api/forms/refresh", {"category_id": flows.FORM["extra"]})
d2 = t.ok_get("/api/definition?definition_id=%d" % d2["definition_id"])["definition"]
t.check("after a refresh the conflict clears", "conflict" not in [p["code"] for p in d2["problems"]])

code, body = t.post("/api/definition/save", dict(base, forms=[], parent_mode="fixed", parent_obj_type="PROJ", parent_obj_id="abc"))
t.check("a program cannot sit under a project", code == 400)
d3 = flows.definition("OPTASK", sid, (), name="Issues")
t.check("an issue needs a parent", "no_parent" in [p["code"] for p in d3["problems"]])
d4 = flows.definition("PROJ", sid, (), name="Projects without parent")
t.check("a project may have none", "no_parent" not in [p["code"] for p in d4["problems"]])

# relationship file
code, template, _ = t.http("GET", t.APP + "/api/definition/relationship-template.csv")
text = template.decode("utf-8") if isinstance(template, bytes) else template
t.check("the template has the five columns", code == 200 and text.lstrip(chr(0xFEFF)).splitlines()[0].replace('"', "") == ",".join(relationship.COLUMNS), text[:200])
t.check("the template's example rows are ignored", relationship.parse(text.lstrip(chr(0xFEFF)), "PROJ")[0] == [])
good = t.ok_post("/api/definition/relationship-check", {"obj_code": "PROJ", "path": flows.data_path("parent_mapping_projects.csv")})
t.check("the demo relationship file reads", good["rows"] == 12 and good["problems"] == [] and good["parent_types"] == {"PRGM": 12}, good)
head = ",".join(relationship.COLUMNS) + "\r\n"
problems = relationship.parse(head + "a,1,b,2,PORT\r\n", "OPTASK")[1]
t.check("the parent type must be valid for the child", "cannot sit under" in problems[0], problems)
t.check("TASK may sit under a TASK", relationship.parse(head + "a,1,a,2,TASK\r\n", "TASK")[1] == [])
t.check("a child with two parents is a problem", relationship.parse(head + "a,1,b,2,PRGM\r\na,1,b,3,PRGM\r\n", "PROJ")[1] != [])
t.check("empty keys and missing columns are problems", relationship.parse(head + "a,,b,2,PRGM\r\n", "PROJ")[1] != [] and relationship.parse("x\r\n1\r\n", "PROJ")[1] != [])
d5 = flows.definition("PROJ", sid, (), name="By file", parent_mode="file", relationship_file_path="data_input/parent_mapping_projects.csv")
t.check("a definition stores the file path and fingerprint", d5["relationship_file_path"].endswith("parent_mapping_projects.csv") and len(d5["relationship_sha256"]) == 64)

# filters and keys
wanted = [{"source_uid": src_uid, "operator": "equals", "value": "North"} for src_uid in
          [t.ok_get("/api/definition")["source_fields"][str(sid)][0]["source_uid"]]]
d6 = flows.definition("PRGM", sid, (), name="Filtered", filters=wanted)
t.check("filters are saved", t.ok_get("/api/definition?definition_id=%d" % d6["definition_id"])["definition"]["filters"] == wanted)
code, body = t.post("/api/definition/save", {"name": "Bad filter", "obj_code": "PRGM", "source_id": sid, "filters": [{"source_uid": "nope", "operator": "equals"}]})
t.check("a filter on an unknown field is refused", code == 400)
passes = definitions.passes
t.check("filter rules", passes([{"source_uid": "a", "operator": "equals", "value": "x"}], {"a": " X "}) and not passes([{"source_uid": "a", "operator": "blank"}], {"a": "x"})
        and passes([{"source_uid": "a", "operator": "equals", "value": "true"}], {"a": True}) and passes([{"source_uid": "a", "operator": "blank"}], {})
        and not passes([{"source_uid": "a", "operator": "not_blank"}], {"a": "  "}) and passes([{"source_uid": "a", "operator": "not_equals", "value": "y"}], {"a": "x"}))


class Stage:
    generated = {"3"}


key = definitions.source_key
t.check("the key is the key column, else the record ID, else row and file fingerprint",
        key({"key_uid": "k"}, {"sha256": "ab" * 32}, Stage, "recX", {"k": "P-1"}) == "P-1" and key({"key_uid": None}, {"sha256": "ab" * 32}, Stage, "recX", {}) == "recX"
        and key({"key_uid": None}, {"sha256": "ab" * 32}, Stage, "3", {}) == "3-abababababab" and key({"key_uid": "k"}, {"sha256": "ab" * 32}, Stage, "recX", {"k": " "}) is None)

asked = t.ok_post("/api/definition/delete", {"definition_id": d6["definition_id"]})
t.check("deleting asks first", asked["needs_confirm"])
t.ok_post("/api/definition/delete", {"definition_id": d6["definition_id"], "confirm": True})
t.check("and then removes it", all(x["definition_id"] != d6["definition_id"] for x in t.ok_get("/api/definitions")["definitions"]))
code, body = t.post("/api/source/delete", {"source_id": sid, "confirm": True})
t.check("a source in use cannot be removed", code == 400 and "read this source" in body["error"], body)
t.check("the page is served", t.http("GET", t.APP + "/definition")[0] == 200)
t.finish()

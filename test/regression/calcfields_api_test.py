"""Stage 5: calculated fields: the four outcomes, the fixed conversions, decisions, the stored-as-value statement and the CSV and HTML report."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import testkit as t

import calcfields
import flows

flows.reference_data(("prg", "fund"))
sid = flows.airtable_source(flows.P_TABLE)["source"]["source_id"]
did = flows.definition("PRGM", sid, ("prg", "fund"))["definition_id"]
P = flows.PARAM
NAME, CODE, BUDGET, SPENT = "fldPrgName00000001", "fldPrgCode00000001", "fldPrgBudget000001", "fldPrgSpent0000001"
REMAIN, LABEL, WEEK, SCORE = "fldPrgRemain000001", "fldPrgLabel0000001", "fldPrgWeek00000001", "fldPrgScore0000001"


def state():
    return t.ok_get("/api/calc?definition_id=%d" % did)


def by_uid(s):
    return {r["source_uid"]: r for r in s["rows"]}


def apply_map(pairs):
    t.ok_post("/api/fieldmap/apply", {"definition_id": did, "rows": [{"source_uid": u, "target_ref": r} for u, r in pairs.items()]})


s = state()
r = by_uid(s)
t.check("rows are sorted by source field name", [x["name"] for x in s["rows"]] == sorted(x["name"] for x in s["rows"]) and len(s["rows"]) == 4)
t.check("outcome 4: no formula in the schema", r[SCORE]["outcome"] == 4 and r[SCORE]["reason"] == calcfields.NO_CALCULATION and r[SCORE]["airtable"] is None)
t.check("outcome 2: fields not mapped, formula kept verbatim", r[REMAIN]["outcome"] == 2 and r[REMAIN]["airtable"] == "{%s} - {%s}" % (BUDGET, SPENT) and r[REMAIN]["workfront"] is None, r[REMAIN])
t.check("a reading aid fills in the names", r[REMAIN]["reading_aid"] == "{Approved Budget} - {Spent}")
t.check("every field used is listed with its reason", [u["reason"] for u in r[REMAIN]["fields_used"]] == ["is not mapped", "is not mapped"])

apply_map({NAME: "name", CODE: P["notes"], BUDGET: P["budget"], SPENT: P["spent"]})
before = len(t.mock_state()["requests"])
r = by_uid(state())
t.check("the page makes no call", len(t.mock_state()["requests"]) == before)
t.check("outcome 1 once every field is mapped", r[REMAIN]["outcome"] == 1 and r[REMAIN]["workfront"] == "{DE:Approved Budget}-{DE:Spent To Date}", r[REMAIN])
t.check("a converted formula shows the rules that fired", any(x.startswith("- carried over") for x in r[REMAIN]["rules"]) and any("parameter ID " + P["budget"] in x for x in r[REMAIN]["rules"]), r[REMAIN]["rules"])
t.check("CONCATENATE becomes CONCAT, a native field has no DE:", r[LABEL]["workfront"] == 'CONCAT({DE:Program Notes}," - ",{name})', r[LABEL])
t.check("outcome 3: a function with no comparable is named and the formula kept", r[WEEK]["outcome"] == 3 and "WEEKNUM" in r[WEEK]["reason"] and r[WEEK]["airtable"] == "WEEKNUM({%s})" % CODE, r[WEEK])

fields = [{"source_uid": "a", "name": "A", "field_class": "value"}, {"source_uid": "c", "name": "C", "field_class": "calculated"}, {"source_uid": "u", "name": "U", "field_class": "unsupported"}]
target = {"kind": "custom", "ref": "p1", "name": "DE:Alpha", "label": "Alpha", "group": "Form"}
mapping = {"a": {"ref": "p1", "target": target, "discard": False}, "c": {"ref": "p2", "target": target, "discard": False}}


def ev(expression, m=mapping):
    return calcfields.evaluate({"source_uid": "x", "name": "X", "source_expression": expression}, fields, m)


t.check("a formula using another calculated field is outcome 2, even when that field is mapped", ev("{c} + 1")["outcome"] == 2 and "itself a calculated field" in ev("{c} + 1")["reason"])
t.check("unsupported, unknown and discarded references are outcome 2", ev("{u}")["outcome"] == 2 and ev("{zzz}")["outcome"] == 2 and ev("{a}", {"a": {"ref": None, "target": None, "discard": True}})["outcome"] == 2)
t.check("a reference by name works for a plain file", ev("ROUND({A}, 2)")["workfront"] == "ROUND({DE:Alpha},2)", ev("ROUND({A}, 2)"))
t.check("an unreadable formula is outcome 3 with the position", ev("{a} + ")["outcome"] == 3 and "at character" in ev("{a} + ")["reason"])
t.check("literals and structure are kept", ev('IF({a} > 10, "big", "small")')["workfront"] == 'IF({DE:Alpha}>10,"big","small")')
t.check("the same input gives the same output", ev("{a} * 2") == ev("{a} * 2"))
t.check("the conversion table is the translator's own", {"IF", "CONCATENATE", "ROUND", "&"} <= {x["source"] for x in calcfields.known_conversions()})

# decisions and the stored-as-value statement
s = state()
t.check("every field starts undecided", s["counts"]["decisions"]["undecided"] == 4)
code, body = t.post("/api/calc/apply", {"definition_id": did, "decisions": [{"source_uid": NAME, "decision": "abandon"}]})
t.check("only calculated fields take a decision", code == 400)
code, body = t.post("/api/calc/apply", {"definition_id": did, "decisions": [{"source_uid": REMAIN, "decision": "maybe"}]})
t.check("only the two decisions exist", code == 400)
s = t.ok_post("/api/calc/apply", {"definition_id": did, "decisions": [{"source_uid": REMAIN, "decision": "recreate", "note": "Build <in> Workfront"}, {"source_uid": WEEK, "decision": "abandon"}]})
t.check("decisions and notes are saved", by_uid(s)[REMAIN]["decision"] == "recreate" and s["counts"]["decisions"] == {"abandon": 1, "recreate": 1, "undecided": 2}, s["counts"])
apply_map({NAME: "name", CODE: P["notes"], BUDGET: P["budget"], SPENT: P["spent"], REMAIN: P["selfref"]})
s = state()
row = by_uid(s)[REMAIN]
t.check("a calculated field mapped as a value is still documented, with the statement", row["outcome"] == 1 and "store the computed value in DE:Remaining Budget" in row["stored_statement"] and row["decision"] == "recreate", row)
t.check("counted as stored as a plain value", s["counts"]["stored_as_value"] == 1)

made = t.ok_post("/api/calc/report", {"definition_id": did, "bom": True})
sheet = open(made["csv"]["path"], encoding="utf-8-sig", newline="").read()
page = open(made["html"]["path"], encoding="utf-8").read()
lines = sheet.splitlines()
t.check("the CSV has the columns of the spec", lines[0].replace('"', "") == ",".join(calcfields.REPORT_COLUMNS), lines[0])
t.check("the CSV states a missing calculation in words", calcfields.NO_CALCULATION in sheet and "Recreate in Workfront" in sheet)
t.check("the HTML is self-contained", page.startswith("<!DOCTYPE html>") and "<script" not in page and "http://" not in page and "https://" not in page and "<link" not in page and "<details" not in page)
t.check("the HTML escapes the user's note", "Build &lt;in&gt; Workfront" in page and "<in>" not in page)
t.check("the HTML closes with the unsupported fields", page.index("not supported") > page.index("Display Label") and "Project Count" in page)
t.check("the HTML carries fingerprint, mapping version and statement", "SHA-256" in page and "Mapping version" in page and "store the computed value" in page)
t.check("no record value is in the report", "Harbor Renewal" not in page + sheet and "121000.5" not in page + sheet)
t.check("the page is served", t.http("GET", t.APP + "/calculated-fields")[0] == 200)
t.finish()

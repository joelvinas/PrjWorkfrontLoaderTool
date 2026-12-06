"""Stage 7: converters (numbers, booleans, boolean pairs, dates, text), required fields, field classes, counts and percentages, settings, staleness, the report."""
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import testkit as t

import converters as cv
import flows
import validation


def num(v, **s):
    return cv.parse_number(v, dict(cv.DEFAULTS, **s))


t.check("numbers: thousands, currency, minus and parentheses", [num("1,200"), num(" $1,200.50 "), num("-5"), num("(1,000.25)"), num("-$3"), num(cv.CURRENCY[1] + "7")] == ["1200", "1200.50", "-5", "-1000.25", "-3", "7"])
t.check("numbers are never rounded", num("0.123456789012345678901") == "0.123456789012345678901" and num("1.5e3") == "1500")
t.check("a percent keeps the number unless the setting says otherwise", num("12.5%") == "12.5" and num("12.5%", percent_as_fraction=True) == "0.125")
t.check("comma as the decimal separator", num("1.234,5", decimal_separator=",") == "1234.5" and num("1.234", decimal_separator=",") == "1234")
t.check("what is not a number is refused", all(num(x) is None for x in ("1,20", "12abc", "", "$5%", "1.2.3", "--4", "(-4)", "1 000")) and num(True) is None)
B = cv.parse_boolean
t.check("booleans by the accepted words", [B(x) for x in ("true", " TRUE ", "Yes", "y", "1", "t", "checked", "false", "No", "n", "0", "f", "unchecked", True, False, "maybe")]
        == [True] * 7 + [False] * 6 + [True, False, None])


def opts(*names):
    return [{"option_id": n, "name": n} for n in names]


def pair(options, *ids):
    p = cv.boolean_pair(options, *ids)
    return (p[0]["name"], p[1]["name"]) if p else None


t.check("boolean pairs in the fixed order", pair(opts("Yes", "No", "Maybe")) == ("Yes", "No") and pair(opts("TRUE", "false")) == ("TRUE", "false") and pair(opts("N", "Y")) == ("Y", "N"))
t.check("two pairs or none: the user chooses", pair(opts("Yes", "No", "True", "False")) is None and pair(opts("Approved", "Rejected")) is None)
t.check("an explicit choice overrides", pair(opts("Yes", "No", "True", "False"), "True", "False") == ("True", "False") and pair(opts("Yes", "No"), "Yes", None) is None)
D = cv.parse_date
t.check("ISO dates and date-times", D("2026-01-05", "iso") == "2026-01-05T00:00:00.000Z" and D("2026-01-05T10:30:00.000Z", "iso") == "2026-01-05T10:30:00.000Z"
        and D("2026-01-05T10:30:00-05:00", "iso") == "2026-01-05T15:30:00.000Z" and D("2026-01-05 10:30", "iso") == "2026-01-05T10:30:00.000Z")
zone = dict(cv.DEFAULTS, time_zone="+02:00")
t.check("a time with no zone is read in the setting; a date alone is not shifted", D("2026-01-05T10:00", "iso", zone) == "2026-01-05T08:00:00.000Z" and D("2026-01-05", "iso", zone) == "2026-01-05T00:00:00.000Z")
t.check("a date that does not exist, or finer than a millisecond, is refused", D("2026-02-31", "iso") is None and D("2026-01-05T10:00:00.0001Z", "iso") is None and D("2026-01-05T10:00:00.1000Z", "iso") == "2026-01-05T10:00:00.100Z")
t.check("written forms under their format", D("03/04/2026", "mdy_slash") == "2026-03-04T00:00:00.000Z" and D("03/04/2026", "dmy_slash") == "2026-04-03T00:00:00.000Z"
        and D("January 5, 2026", "month_d_y") == "2026-01-05T00:00:00.000Z" and D("5 Jan 2026", "d_month_y") == "2026-01-05T00:00:00.000Z" and D("04/15/2026 2:05 PM", "mdy_slash") == "2026-04-15T14:05:00.000Z")
t.check("two-digit years use the pivot", D("1/5/26", "mdy_slash2") == "2026-01-05T00:00:00.000Z" and D("1/5/85", "mdy_slash2") == "1985-01-05T00:00:00.000Z")
old = dict(cv.DEFAULTS, date_system="1904")
t.check("spreadsheet serials under both systems", D("46027", "excel") == "2026-01-05T00:00:00.000Z" and D("59", "excel") == "1900-02-28T00:00:00.000Z" and D("61", "excel") == "1900-03-01T00:00:00.000Z"
        and D("60", "excel") is None and D("46027.5", "excel") == "2026-01-05T12:00:00.000Z" and D("1", "excel", old) == "1904-01-02T00:00:00.000Z")
all_iso, fits = cv.date_choices(["03/04/2026", "05/06/2026"])
t.check("an ambiguous column offers both and picks neither", not all_iso and {"mdy_slash", "dmy_slash"} <= set(fits))
t.check("a format is offered only when every value parses", cv.date_choices(["03/04/2026", "04/15/2026"])[1] == ["mdy_slash"] and cv.date_choices(["2026-01-01"])[0])

# the page, on a plain CSV with a date to confirm, a thousands number and a missing required value
flows.reference_data(("prj",))
P = flows.PARAM
src = flows.csv_source("tasks.csv")["source"]
sid = src["source_id"]
fields = {f["name"]: f["source_uid"] for f in t.ok_get("/api/source?source_id=%d" % sid)["fields"]}
did = flows.definition("PROJ", sid, ("prj",))["definition_id"]
t.ok_post("/api/fieldmap/apply", {"definition_id": did, "rows": [
    {"source_uid": fields["Task Name"], "target_ref": "name"}, {"source_uid": fields["Due"], "target_ref": P["kickoff"]},
    {"source_uid": fields["Hours"], "target_ref": P["estimate"]}, {"source_uid": fields["Done"], "target_ref": P["active"]},
    {"source_uid": fields["Notes"], "target_ref": P["summary"]}]})


def run():
    return t.ok_post("/api/validation/run", {"definition_id": did})


def item(result, ref):
    return next(f for f in result["fields"] if f["target_ref"] == ref)


r = run()
t.check("a date not in ISO is red until confirmed", item(r, P["kickoff"])["status"] == "red" and item(r, P["kickoff"])["issues"][0]["code"] == "confirm_date_format", item(r, P["kickoff"]))
t.check("only formats that fit every value are offered", [c["format"] for c in item(r, P["kickoff"])["date"]["choices"]] == ["mdy_slash"], item(r, P["kickoff"])["date"])
t.check("a thousands number converts", item(r, P["estimate"])["status"] == "green" and item(r, P["estimate"])["rows_converted"] == 1, item(r, P["estimate"]))
active = item(r, P["active"])
t.check("a yes/no text column goes to Yes/No by the option rule, as case changes", active["converter"] == "single_select" and active["status"] == "yellow" and active["rows_case_changed"] == 3, active)
t.ok_post("/api/source/fields", {"source_id": sid, "fields": [{"source_uid": fields["Done"], "type": "boolean"}]})
r = run()
active = item(r, P["active"])
t.check("marked boolean in the schema, it is paired", active["converter"] == "boolean_dropdown" and active["status"] == "green" and "true is Yes" in active["rule"], active)
pcode = item(r, P["pcode"])
t.check("a required form field with no source is bypassed, yellow, 100%", pcode["status"] == "yellow" and pcode["rows_blank_bypassed"] == 3 and pcode["pct"]["rows_blank_bypassed"] == "100.00%", pcode)
t.check("the run is not ready while red", not r["ready"] and r["run"]["fields_red"] == 1 and r["run"]["rows_with_problem"] == 3)
r = t.ok_post("/api/validation/settings", {"definition_id": did, "changes": [{"target_ref": P["kickoff"], "settings": {"date_format": "mdy_slash", "date_confirmed": True}}]})
t.check("confirming the format clears it", item(r, P["kickoff"])["status"] == "green" and r["run"]["fields_red"] == 0, item(r, P["kickoff"]))
t.check("yellow does not block but must be acknowledged", r["needs_acknowledgement"] and not r["ready"])
ack = t.ok_post("/api/validation/acknowledge", {"definition_id": did, "validation_run_id": r["run"]["validation_run_id"], "acknowledged": True})
t.check("acknowledged, it is ready", ack["ready"] and ack["stale"] == [])
code, body = t.post("/api/validation/settings", {"definition_id": did, "changes": [{"target_ref": P["kickoff"], "settings": {"time_zone": "Europe/Paris"}}]})
t.check("a time zone is a fixed offset", code == 400)
code, body = t.post("/api/validation/settings", {"definition_id": did, "changes": [{"target_ref": P["active"], "settings": {"true_words": ["no"]}}]})
t.check("a word cannot mean both", code == 400)

t.ok_post("/api/definition/save", {"definition_id": did, "name": "Load PROJ", "obj_code": "PROJ", "source_id": sid, "bypass_required_custom": False,
                                   "forms": [{"category_id": flows.FORM["prj"], "is_primary": True}]})
s = t.ok_get("/api/validation?definition_id=%d" % did)
t.check("changing a setting of the definition makes the result stale", s["stale"] and not s["ready"], s["stale"])
r = run()
t.check("with the bypass off, missing required form data is red", item(r, P["pcode"])["status"] == "red" and item(r, P["pcode"])["issues"][0]["code"] == "required_missing")
t.ok_post("/api/definition/save", {"definition_id": did, "name": "Load PROJ", "obj_code": "PROJ", "source_id": sid, "forms": [{"category_id": flows.FORM["prj"], "is_primary": True}]})

t.ok_post("/api/fieldmap/apply", {"definition_id": did, "rows": [{"source_uid": fields["Notes"], "target_ref": "name"}, {"source_uid": fields["Done"], "target_ref": P["estimate"]}]})
r = run()
name = item(r, "name")
t.check("a missing required native value is red and counted against all records", name["status"] == "red" and name["rows_problem"] == 1 and name["pct"]["rows_problem"] == "33.33%", name)
t.check("text that is not a number is a problem with examples on screen", item(r, P["estimate"])["issues"][0]["code"] == "not_number" and "no" in item(r, P["estimate"])["issues"][0]["examples"])
t.ok_post("/api/fieldmap/apply", {"definition_id": did, "rows": []})
r = run()
t.check("an unmapped Name is red", item(r, "name")["status"] == "red" and item(r, "name")["rows_problem"] == 3)

# the Airtable projects: options, booleans, calculated targets, information lines
aid = flows.airtable_source(flows.J_TABLE)["source"]["source_id"]
d2 = flows.definition("PROJ", aid, ("prj",), name="Projects")["definition_id"]
t.ok_post("/api/fieldmap/apply", {"definition_id": d2, "rows": [
    {"source_uid": "fldPrjName00000001", "target_ref": "name"}, {"source_uid": "fldPrjColor0000001", "target_ref": P["color"]}, {"source_uid": "fldPrjTags00000001", "target_ref": P["tags"]},
    {"source_uid": "fldPrjKickoff00001", "target_ref": P["kickoff"]}, {"source_uid": "fldPrjActive000001", "target_ref": P["active"]}, {"source_uid": "fldPrjCode00000001", "target_ref": P["pcode"]}]})
r = t.ok_post("/api/validation/run", {"definition_id": d2})
color = item(r, P["color"])
t.check("an unresolved option is red with the value listed", color["status"] == "red" and color["unresolved"][0]["value"] == "Crimson" and color["distinct_unresolved"] == 1 and color["pct"]["rows_unresolved"] == "16.67%", color["unresolved"])
t.check("case changes are counted and listed by pair", color["rows_case_changed"] >= 2 and any(c["from"] == "RED" and c["to"] == "Red" for c in color["cases"]), color["cases"])
t.check("ISO dates need no question", item(r, P["kickoff"])["status"] == "green" and item(r, P["kickoff"])["date"]["format"] == "iso", item(r, P["kickoff"]))
t.check("a JSON checkbox goes to Yes/No", item(r, P["active"])["status"] == "green")
t.check("information lines: undecided calculated fields and unsupported fields", r["calc_fields_undecided"] == 1 and r["unsupported_fields"] == 4, (r["calc_fields_undecided"], r["unsupported_fields"]))
t.ok_post("/api/options-map/apply", {"definition_id": d2, "changes": [{"target_ref": P["color"], "source_value": "Crimson", "option_id": flows.opt("color", "Red")}]})
t.check("an option mapping makes the result stale", t.ok_get("/api/validation?definition_id=%d" % d2)["stale"])
r = t.ok_post("/api/validation/run", {"definition_id": d2})
t.check("then it resolves, counted as converted by your mapping", item(r, P["color"])["status"] == "yellow" and item(r, P["color"])["rows_user_mapped"] == 2, item(r, P["color"]))
again = t.ok_post("/api/validation/run", {"definition_id": d2})
same = lambda x: json.dumps([x["fields"], {k: v for k, v in x["run"].items() if k not in ("validation_run_id", "run_at", "acknowledged_warnings")}], sort_keys=True)
t.check("the same input gives the same result", same(r) == same(again))

# calculated targets
d3 = flows.definition("PRGM", flows.airtable_source(flows.P_TABLE)["source"]["source_id"], (), name="Placeholder")["definition_id"]
flows.reference_data(("prg", "fund"))
pid = t.ok_get("/api/definition?definition_id=%d" % d3)["definition"]["source_id"]
t.ok_post("/api/definition/save", {"definition_id": d3, "name": "Programs", "obj_code": "PRGM", "source_id": pid, "filters": [{"source_uid": "fldPrgRegion000001", "operator": "equals", "value": "north"}],
                                   "forms": [{"category_id": flows.FORM["prg"], "is_primary": True}, {"category_id": flows.FORM["fund"]}]})
t.ok_post("/api/fieldmap/apply", {"definition_id": d3, "rows": [{"source_uid": "fldPrgName00000001", "target_ref": "name"}, {"source_uid": "fldPrgBudget000001", "target_ref": P["selfref"]},
                                                                {"source_uid": "fldPrgSpent0000001", "target_ref": P["reserve"]}]})
r = t.ok_post("/api/validation/run", {"definition_id": d3})
t.check("a self-referential calculated target is green, any other yellow", item(r, P["selfref"])["status"] == "green" and item(r, P["reserve"])["status"] == "yellow" and item(r, P["reserve"])["calc_class"] == "other")
t.check("filters select records; shares stay of all records", r["run"]["rows_selected"] == 1 and r["run"]["rows_total"] == 5 and item(r, P["selfref"])["pct"]["rows_ok"] == "20.00%", r["run"])

# the report
made = t.ok_post("/api/validation/report", {"definition_id": d2, "include_values": False})
t.ok_post("/api/options-map/upload", {"definition_id": d2, "text": "", "confirm": True})
plain = t.ok_post("/api/validation/report", {"definition_id": d2})
sheet = open(plain["path"], encoding="utf-8", newline="").read()
t.check("the report lists each problem occurrence with its key and code", plain["problems"] == 2 and sheet.count("unresolved_option") >= 2 and "recDemoPrj" in sheet, plain)
t.check("without values unless asked", "Crimson" not in sheet and sheet.splitlines()[0].replace('"', "") == ",".join(validation.REPORT_COLUMNS))
with_values = t.ok_post("/api/validation/report", {"definition_id": d2, "include_values": True})
t.check("with values when ticked", "Crimson" in open(with_values["path"], encoding="utf-8").read())

db = sqlite3.connect(os.path.join(t.ROOT, "db", "loader.db"))
dump = json.dumps([db.execute("SELECT * FROM %s" % n).fetchall() for n in ("validation_runs", "validation_field_results", "validation_issue_counts", "field_conversions", "api_call_log")])
t.check("only summaries are stored: no value, no key", all(x not in dump for x in ("Crimson", "recDemoPrj", "Measure channel depth", "Harbor Renewal")))
db.close()
t.check("the page is served", t.http("GET", t.APP + "/field-validation")[0] == 200)
t.finish()

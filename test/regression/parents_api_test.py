"""Stage 8c, against the mock: parents from the hand-built relationship file. Programs first and then their projects, a child without a parent blocked and cleared on a
later run, tasks under tasks in the same run, and the checks that make no call."""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import testkit as t

import flows

ports = flows.reference_data(())
HEAD = "child_table_id,child_record_id,parent_table_id,parent_record_id,parent_object_type\r\n"


def ready(did, mapping):
    t.ok_post("/api/fieldmap/apply", {"definition_id": did, "rows": mapping})
    r = t.ok_post("/api/validation/run", {"definition_id": did})
    t.ok_post("/api/validation/acknowledge", {"definition_id": did, "validation_run_id": r["run"]["validation_run_id"], "acknowledged": True})


def state(did):
    return t.ok_get("/api/load/state?definition_id=%d" % did)


def run(did, count="all"):
    body = t.ok_post("/api/load/start", {"definition_id": did, "count": count})
    for _ in range(300):
        view = t.ok_get("/api/load/run?run_id=%d" % body["run_id"])
        if view["run"]["status"] != "running":
            return view
        time.sleep(0.1)
    raise RuntimeError("the run did not end")


def objects(code):
    return t.mock_state()["objects"][code]


def crosswalk(code):
    return {r["source_key"]: r["obj_id"] for r in t.ok_get("/api/crosswalk?obj_code=" + code)["rows"]}


def write(name, lines):
    path = flows.data_path(name)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(HEAD + "".join(x + "\r\n" for x in lines))
    return path


# ---------- programs, three of five ----------
prg_source = flows.airtable_source(flows.P_TABLE)["source"]["source_id"]
programs = flows.definition("PRGM", prg_source, (), parent_mode="fixed", parent_obj_type="PORT", parent_obj_id=ports[0]["obj_id"])["definition_id"]
ready(programs, [{"source_uid": "fldPrgName00000001", "target_ref": "name"}])
run(programs, 3)
made = crosswalk("PRGM")
t.check("three programs are loaded", len(made) == 3)

# ---------- their projects, parents from the file ----------
prj_source = flows.airtable_source(flows.J_TABLE)["source"]["source_id"]
projects = flows.definition("PROJ", prj_source, (), parent_mode="file", relationship_file_path=flows.data_path("parent_mapping_projects.csv"))["definition_id"]
ready(projects, [{"source_uid": "fldPrjName00000001", "target_ref": "name"}])
before = len(t.mock_state()["requests"])
s = state(projects)
t.check("the preflight passes and says which children will be blocked", s["ready"] and any(c.get("warn") and c["message"].startswith("4 waiting record(s)") for c in s["checks"]), s["checks"])
shown = t.ok_post("/api/load/preview", {"definition_id": projects})
t.check("the preview names the resolved parent without a call", shown["create"]["programID"] == made["recDemoPrg0000001"] and len(t.mock_state()["requests"]) == before, shown)
view = run(projects)
t.check("children of loaded programs are created, the others blocked, and the run goes on", view["run"]["rows_created"] == 8 and view["run"]["rows_blocked"] == 4 and view["run"]["status"] == "finished", view["run"])
t.check("a blocked row says why", all("no crosswalk row" in r["error_text"] for r in view["rows"] if r["status"] == "blocked"), view["rows"])
cross = crosswalk("PROJ")
first = objects("PROJ")[cross["recDemoPrj0000001"]]
fourth = objects("PROJ")[cross["recDemoPrj0000004"]]
t.check("each project sits under its own program", first["programID"] == made["recDemoPrg0000001"] and fourth["programID"] == made["recDemoPrg0000002"], (first, fourth))
t.check("a blocked record has no crosswalk row", "recDemoPrj0000009" not in cross and len(cross) == 8)
run(programs)
view = run(projects)
t.check("blocked records load on a later run once the parents exist", view["run"]["rows_created"] == 4 and state(projects)["waiting"] == 0, view["run"])

# ---------- tasks under a project and under each other ----------
task_source = flows.csv_source()["source"]
sid, table = task_source["source_id"], task_source["label"]
parent = crosswalk("PROJ")["recDemoPrj0000001"]
rows = ["%s,T-1,%s,recDemoPrj0000001,PROJ" % (table, flows.J_TABLE), "%s,T-2,%s,T-3,TASK" % (table, table), "%s,T-3,%s,recDemoPrj0000001,PROJ" % (table, flows.J_TABLE),
        "%s,T-9,%s,T-8,TASK" % (table, table)]
path = write("parents_tasks.csv", rows)
tasks = flows.definition("TASK", sid, (), parent_mode="file", relationship_file_path=path, key_uid="Task Key")["definition_id"]
ready(tasks, [{"source_uid": "Task Name", "target_ref": "name"}])
s = state(tasks)
notes = " ".join(c["message"] for c in s["checks"] if c.get("warn"))
t.check("rows naming a child or parent that is not in the source are reported", "child that is not in this source" in notes and "parent in this table that is not in this source" in notes, s["checks"])
view = run(tasks)
order = [r["source_key"] for r in view["rows"]]
t.check("a parent task is loaded before its child", view["run"]["rows_created"] == 3 and order.index("T-3") < order.index("T-2"), view)
cross = crosswalk("TASK")
child, mother = objects("TASK")[cross["T-2"]], objects("TASK")[cross["T-3"]]
t.check("the child task names its parent task and that task's project", child["parentID"] == mother["ID"] and child["projectID"] == parent and mother["projectID"] == parent, (child, mother))
t.check("the project was read once, with a GET", len([r for r in t.mock_state()["requests"] if r["method"] == "GET" and r["path"] == "/TASK/" + mother["ID"]]) == 1)

# ---------- a loop, a missing row, a changed file ----------
loop = write("parents_loop.csv", ["%s,T-1,%s,T-2,TASK" % (table, table), "%s,T-2,%s,T-1,TASK" % (table, table)])
t.ok_post("/api/purge/run", (lambda d: {"filters": {"obj_code": "TASK"}, "include_loaded": True, "confirmed": True, "expected": d["n"], "typed": str(d["n"]), "token": d["token"]})(
    t.ok_post("/api/purge/dry-run", {"filters": {"obj_code": "TASK"}, "include_loaded": True})["summary"]))
looped = flows.definition("TASK", sid, (), name="Looped", parent_mode="file", relationship_file_path=loop, key_uid="Task Key")["definition_id"]
ready(looped, [{"source_uid": "Task Name", "target_ref": "name"}])
count = len(objects("TASK"))
view = run(looped)
why = {r["source_key"]: r["error_text"] for r in view["rows"]}
t.check("a loop of parents and a record without a row are blocked, never guessed", view["run"]["rows_blocked"] == 3 and len(objects("TASK")) == count and "leads back" in why["T-1"] and "no parent row" in why["T-3"], why)
write("parents_loop.csv", ["%s,T-1,%s,recDemoPrj0000001,PROJ" % (table, flows.J_TABLE)])
s = state(looped)
t.check("a relationship file changed since the definition was saved stops the load", not s["ready"] and any("relationship file changed" in c["message"] for c in s["checks"]), s["checks"])

# ---------- a fixed parent task ----------
run(tasks)
mother = crosswalk("TASK")["T-3"]
fixed = flows.definition("TASK", flows.csv_source()["source"]["source_id"], (), name="Under one task", parent_mode="fixed", parent_obj_type="TASK", parent_obj_id=mother, key_uid="Task Name")
t.check("a fixed parent task is accepted", bool(fixed["definition_id"]))
t.check("no delete was ever sent", t.mock_state()["deletes"] == 0)
t.finish()

"""Each record's parent for a push. A parent is one fixed object, or comes from the hand-built relationship file, matched on primary keys and resolved through the
crosswalk. A parent that cannot be found is reported and the child is blocked, never guessed. The checks make no call; only a parent task needs one read at run time,
for the project it sits in. Standard library only."""
import core
import crosswalk
import refdata
import relationship
import workfront as wf
from core import AppError

NO_ROW = "no parent row in the relationship file"
LOOP = "its chain of parent tasks leads back to itself"
PENDING_PROJECT = "(the parent task's project)"


def fixed(definition):
    if (definition["parent_mode"] or "") == "fixed" and definition["parent_obj_id"]:
        return (definition["parent_obj_type"], definition["parent_obj_id"])
    return None


def read_links(job, check):
    """{child key: (parent type, parent table, parent key)} for this source's records, or None after a failed check."""
    path = job.definition["relationship_file_path"]
    try:
        rows, problems, sha = relationship.read_file(core.resolve_path(path), job.definition["obj_code"])
    except (AppError, OSError) as e:
        check(False, "", "The relationship file cannot be read: %s" % (e.message if isinstance(e, AppError) else type(e).__name__), "/definition")
        return None
    if not check(not problems, "The relationship file is well formed.", "The relationship file has problems: " + " ".join(problems[:5]), "/definition"):
        return None
    if not check(sha == job.definition["relationship_sha256"], "The relationship file is unchanged.",
                 "The relationship file changed since the definition was saved: save the definition again to accept it.", "/definition"):
        return None
    return {r["child_record_id"]: (r["parent_object_type"], r["parent_table_id"], r["parent_record_id"]) for r in rows if r["child_table_id"] == job.source_table}


def find_parent(conn, job, link):
    """(Workfront ID or None, why not). Looks in the crosswalk; a portfolio may also be named by its own cached ID."""
    kind, table, key = link
    row = crosswalk.find(conn, job.environment, table, key, kind)
    if row:
        if row["status"] in crosswalk.EXISTS and row["obj_id"]:
            return row["obj_id"], None
        return None, "the parent's crosswalk row is %s" % row["status"]
    if kind == "PORT" and any(item["obj_id"] == key for item in refdata.parent_list(conn, "PORT")["items"]):
        return key, None
    return None, "the parent %s has no crosswalk row yet: load it first, or add it by an upload" % kind


def same_run(job, link):
    """Whether the parent is a record of this very load: a task under a task of the same table."""
    return job.definition["obj_code"] == "TASK" and link[0] == "TASK" and link[1] == job.source_table


def arrange(job, conn):
    """Put job.waiting in loading order: a parent task before its children, and the records whose parent cannot be found after all the others.
    Fills job.parent_problems {record_id: why} for those that cannot be resolved as things stand."""
    waiting = {r.key: r for r in job.waiting}
    state, ordered, stuck = {}, [], []

    def visit(record):
        chain = []
        while record is not None and record.key not in state:
            state[record.key] = "open"
            chain.append(record)
            link = job.links.get(record.key)
            record = waiting.get(link[2]) if link and same_run(job, link) and find_parent(conn, job, link)[0] is None else None
        looped = record is not None and state.get(record.key) == "open"
        for r in reversed(chain):
            link, why = job.links.get(r.key), None
            if link is None:
                why = NO_ROW
            elif looped:
                why = LOOP
            elif find_parent(conn, job, link)[0] is None:
                if not (same_run(job, link) and state.get(link[2]) == "ok"):
                    why = find_parent(conn, job, link)[1]
            state[r.key] = "stuck" if why else "ok"
            if why:
                job.parent_problems[r.record_id] = why
                stuck.append(r)
            else:
                ordered.append(r)

    for record in job.waiting:
        visit(record)
    job.waiting = ordered + stuck


def prepare(job, check, note):
    """The preflight's part: fill job.links and job.parent_problems and put job.waiting in order. `note` reports what will not stop the run."""
    job.links, job.parent_problems = None, {}
    if (job.definition["parent_mode"] or "") != "file":
        return
    links = read_links(job, check)
    if links is None:
        return
    job.links = links
    with core.db() as conn:
        arrange(job, conn)
    unknown = sorted(k for k in links if k not in job.all_keys)
    if unknown:
        note("%d row(s) of the relationship file name a child that is not in this source." % len(unknown))
    lost = sorted(k for k, link in links.items() if link[1] == job.source_table and link[2] not in job.all_keys)
    if lost:
        note("%d row(s) of the relationship file name a parent in this table that is not in this source." % len(lost))
    if job.parent_problems:
        note("%d waiting record(s) have no parent that can be found now; they are loaded last and would be blocked." % len(job.parent_problems))


def with_project(job, obj_id, run_id):
    """A parent task also names the project: read once from Workfront during a run. (parent, why not)."""
    if run_id is None:
        return ("TASK", obj_id, PENDING_PROJECT), None
    if obj_id not in job.projects:
        found = wf.get("TASK", obj_id, "parent_project", fields="ID,projectID", run_id=run_id)
        if found is None:
            return None, "the parent task no longer exists in Workfront"
        if not found.get("projectID"):
            return None, "Workfront gave no project for the parent task"
        job.projects[obj_id] = found["projectID"]
    return ("TASK", obj_id, job.projects[obj_id]), None


def resolve(job, record, run_id):
    """(parent tuple or None, why the record cannot be sent or None). run_id None means a preview: no call is made."""
    if (job.definition["parent_mode"] or "") != "file":
        parent = fixed(job.definition)
        if parent and parent[0] == "TASK":
            return with_project(job, parent[1], run_id)
        return parent, None
    link = (job.links or {}).get(record.key)
    if link is None:
        return None, NO_ROW
    with core.db() as conn:
        obj_id, why = find_parent(conn, job, link)
    if obj_id is None:
        if run_id is None and same_run(job, link) and record.record_id not in job.parent_problems:
            return None, "its parent task is loaded first, in the same run"
        return None, LOOP if job.parent_problems.get(record.record_id) == LOOP else why
    if link[0] == "TASK":
        return with_project(job, obj_id, run_id)
    return (link[0], obj_id), None

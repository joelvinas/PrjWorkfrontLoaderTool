"""The parent relationship file: built by hand, never derived from the data, matched on primary keys, never names. Five columns. This module reads and checks the file
itself and offers the template; resolving parents for a run is in parents.py. Standard library only."""
import core
import datafiles
from core import AppError

COLUMNS = ["child_table_id", "child_record_id", "parent_table_id", "parent_record_id", "parent_object_type"]
TEMPLATE_NAME = "parent_mapping_template.csv"
PARENT_TYPES = ("PORT", "PRGM", "PROJ", "TASK")
# Which parent each object type may sit under (addendum, section 4).
VALID_PARENTS = {"PRGM": ("PORT",), "PROJ": ("PRGM", "PORT"), "OPTASK": ("PROJ",), "TASK": ("PROJ", "TASK")}
EXAMPLE = "EXAMPLE"


def template_text():
    rows = [["EXAMPLE_projects_table", "EXAMPLE_project_key_1", "EXAMPLE_programs_table", "EXAMPLE_program_key_1", "PRGM"],
            ["EXAMPLE_tasks_table", "EXAMPLE_task_key_1", "EXAMPLE_projects_table", "EXAMPLE_project_key_1", "PROJ"]]
    return core.csv_text(COLUMNS, rows)


def parse(text, obj_code):
    """(rows, problems). rows: dicts of the five columns plus "line". Example rows are ignored. A row with a problem is reported and not used."""
    header, raw = core.read_csv_dicts(text)
    missing = [c for c in COLUMNS if c not in header]
    if missing:
        return [], ["The file lacks the column(s): %s. Download the template for the five columns." % ", ".join(missing)]
    rows, problems, seen = [], [], {}
    for n, r in enumerate(raw, 2):
        row = {c: r.get(c, "") for c in COLUMNS}
        if row["child_record_id"].startswith(EXAMPLE) or row["child_table_id"].startswith(EXAMPLE):
            continue
        empty = [c for c in COLUMNS if not row[c].strip()]
        if empty:
            problems.append("Row %d: %s is empty." % (n, ", ".join(empty)))
            continue
        kind = row["parent_object_type"].strip().upper()
        if kind not in PARENT_TYPES:
            problems.append("Row %d: parent_object_type %s is not one of PORT, PRGM, PROJ, TASK." % (n, kind))
            continue
        if kind not in VALID_PARENTS.get(obj_code, ()):
            problems.append("Row %d: a %s cannot sit under a %s (allowed: %s)." % (n, obj_code, kind, ", ".join(VALID_PARENTS.get(obj_code, ()))))
            continue
        row["parent_object_type"] = kind
        key = (row["child_table_id"], row["child_record_id"])
        if key in seen:
            if seen[key] != (row["parent_table_id"], row["parent_record_id"], kind):
                problems.append("Row %d: the child %s already has a different parent in this file." % (n, row["child_record_id"]))
            continue
        seen[key] = (row["parent_table_id"], row["parent_record_id"], kind)
        rows.append(dict(row, line=n))
    if not rows and not problems:
        problems.append("The file has no rows.")
    return rows, problems


def read_file(path, obj_code):
    """(rows, problems, sha256) of a relationship file on disk."""
    if datafiles.kind_of(path) != "csv":
        raise AppError("The relationship file is a CSV file.")
    text, _note = datafiles.read_text(path)
    rows, problems = parse(text, obj_code)
    return rows, problems, core.sha256_file(path)

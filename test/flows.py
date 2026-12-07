"""Shared test setup steps, built up page by page. IDs are computed the way the mock computes them."""
import mock_workfront as mw
import testkit as t

FORM = {k: mw.oid("form:" + k) for k in ("prg", "fund", "extra", "prj", "task", "issue")}
PARAM = {k: mw.oid("param:" + k) for k in ("region", "budget", "approved", "notes", "skey", "spent", "selfref", "sponsor", "funding", "fiscal", "reserve", "pcode", "color", "tags", "kickoff", "active", "estimate", "summary", "tnote", "onote")}


def opt(param_key, name):
    return mw.oid("opt:%s:%s" % (param_key, name))


def reference_data(forms=("prg", "fund", "prj")):
    t.ok_post("/api/portfolio/refresh")
    for f in forms:
        t.ok_post("/api/forms/add", {"category_id": FORM[f]})
    return sorted(t.ok_get("/api/portfolio")["portfolios"]["items"], key=lambda p: p["obj_id"])


P_TABLE, J_TABLE = "tblDemoPrograms0001", "tblDemoProjects0001"


def data_path(name):
    import os
    return os.path.join(t.ROOT, "data_input", name)


def airtable_source(table_id):
    """A source from the demo Airtable data and a saved Airtable schema file."""
    return t.ok_post("/api/source/create", {"path": data_path("airtable_data.json"), "origin": "airtable", "schema_path": data_path("airtable_schema.json"), "schema_table_id": table_id})


def csv_source(name="tasks.csv"):
    return t.ok_post("/api/source/create", {"path": data_path(name), "origin": "inferred"})


def definition(obj_code, source_id, forms=(), name=None, **extra):
    """Save a definition; the first form listed is primary."""
    body = {"name": name or "Load " + obj_code, "obj_code": obj_code, "source_id": source_id,
            "forms": [{"category_id": FORM[f], "is_primary": i == 0} for i, f in enumerate(forms)]}
    body.update(extra)
    return t.ok_post("/api/definition/save", body)["definition"]

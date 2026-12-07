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

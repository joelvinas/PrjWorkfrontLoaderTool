#!/usr/bin/env python3
"""A mock Workfront server for tests and demo mode. Standard library only, fabricated data, everything in memory.

    python test/mock_workfront.py            # port from MOCK_WF_PORT (9171)

It answers the requests the tool is written to send. THE REQUEST AND REPLY SHAPES ARE THE TOOL'S DOCUMENTED ASSUMPTIONS, not a copy of a real instance; QUESTIONS.md lists
what must be checked in a dev workspace. Test controls live under /_mock/ (no key needed): state, fail, reset, patch."""
import hashlib
import json
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

API = "/attask/api/v21.0"
KEY = os.environ.get("MOCK_WF_KEY", "mockkey-0000-not-a-secret")
LOCK = threading.RLock()
CODES = ("PORT", "PRGM", "PROJ", "OPTASK", "TASK")


def oid(text):
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def param(key, name, data_type="TEXT", display="TEXT", options=None, label=None):
    pid = oid("param:" + key)
    return {"ID": pid, "name": name, "label": label or name, "dataType": data_type, "displayType": display,
            "options": [{"ID": oid("opt:%s:%s" % (key, o)), "label": o, "value": o, "isDefault": False, "displayOrder": i} for i, o in enumerate(options or [], 1)]}


def seed():
    params = {}

    def add(p):
        params[p["ID"]] = p
        return p
    region = add(param("region", "Region", display="SLCT", options=["North", "South", "East", "West"]))
    budget = add(param("budget", "Approved Budget", "CURC"))
    approved = add(param("approved", "Approved", display="SLCT", options=["Yes", "No"]))
    notes = add(param("notes", "Program Notes", display="TXTA"))
    skey = add(param("skey", "Source Key", label="Source record key"))
    spent = add(param("spent", "Spent To Date", "CURC"))
    selfref = add(param("selfref", "Remaining Budget", "CURC", "CALC"))
    sponsor = add(param("sponsor", "Sponsor Code"))
    funding = add(param("funding", "Funding Sources", display="MULT", options=["Grant", "Internal", "Partner"]))
    fiscal = add(param("fiscal", "Fiscal Year"))
    reserve = add(param("reserve", "Budget With Reserve", "CURC", "CALC"))
    pcode = add(param("pcode", "Project Code", label="Code"))
    color = add(param("color", "Status Color", display="SLCT", options=["Red", "Blue", "Green"]))
    tags = add(param("tags", "Delivery Tags", display="MULT", options=["Design", "Build", "Test"]))
    kickoff = add(param("kickoff", "Kickoff Date", "DATE", "CALN"))
    active = add(param("active", "Is Active", display="SLCT", options=["Yes", "No"]))
    estimate = add(param("estimate", "Estimate", "NMBR"))
    summary = add(param("summary", "Summary", display="TXTA"))
    tnote = add(param("tnote", "Task Note"))
    onote = add(param("onote", "Issue Note"))

    def form(key, name, code, entries):
        out = {"ID": oid("form:" + key), "name": name, "catObjCode": code, "entries": []}
        for e in entries:
            p, required, expression = e if isinstance(e, tuple) else (e, False, None)
            out["entries"].append({"parameterID": p["ID"], "isRequired": required, "customExpression": expression})
        return out
    forms = [
        form("prg", "Program Details", "PRGM", [region, budget, approved, notes, skey, (selfref, False, '=IF(ISBLANK({me}),"",{me})'), (sponsor, True, None), spent]),
        form("fund", "Program Funding", "PRGM", [funding, fiscal, (reserve, False, "=SUM({DE:Approved Budget},100)")]),
        form("extra", "Program Extra (overlaps Program Details)", "PRGM", [region, tnote]),
        form("prj", "Project Details", "PROJ", [(pcode, True, None), color, tags, kickoff, active, estimate, summary, skey]),
        form("task", "Task Details", "TASK", [tnote]),
        form("issue", "Issue Details", "OPTASK", [onote]),
    ]
    portfolios = {oid("port:" + n): {"name": n} for n in ("Sample Portfolio North", "Sample Portfolio South", "Demo Transformation Portfolio")}
    objects = {c: {} for c in CODES}
    for pid, p in portfolios.items():
        objects["PORT"][pid] = {"ID": pid, "name": p["name"], "objCode": "PORT", "entryDate": "2026-01-02T08:00:00:000-0000"}
    hand = oid("prgm:hand")
    first_port = sorted(objects["PORT"])[0]
    objects["PRGM"][hand] = {"ID": hand, "name": "Entered By Hand Program", "objCode": "PRGM", "portfolioID": first_port, "entryDate": "2026-01-03T08:00:00:000-0000",
                             "lastUpdateDate": "2026-01-03T08:00:00:000-0000", "values": {}, "categoryIDs": []}
    return {"params": params, "forms": {f["ID"]: f for f in forms}, "objects": objects, "requests": [], "faults": [], "counter": 0, "deletes": 0}


STATE = seed()

METADATA_COMMON = [("name", "Name", "string", True, 255), ("description", "Description", "string", False, 4000), ("referenceNumber", "Reference Number", "int", False, None)]
METADATA = {
    "PRGM": METADATA_COMMON[:2],
    "PROJ": METADATA_COMMON[:2] + [("plannedStartDate", "Planned Start Date", "dateTime", False, None), ("plannedCompletionDate", "Planned Completion Date", "dateTime", False, None), ("priority", "Priority", "int", False, None)],
    "OPTASK": METADATA_COMMON[:2] + [("plannedCompletionDate", "Planned Completion Date", "dateTime", False, None), ("priority", "Priority", "int", False, None)],
    "TASK": METADATA_COMMON[:2] + [("plannedStartDate", "Planned Start Date", "dateTime", False, None), ("plannedCompletionDate", "Planned Completion Date", "dateTime", False, None), ("priority", "Priority", "int", False, None), ("workRequired", "Planned Hours (minutes)", "int", False, None)],
}


def category_reply(form):
    entries = []
    for i, e in enumerate(form["entries"], 1):
        p = STATE["params"][e["parameterID"]]
        entries.append({"ID": oid("ctgypa:%s:%s" % (form["ID"], p["ID"])), "objCode": "CTGYPA", "parameterID": p["ID"], "displayOrder": i, "isRequired": e["isRequired"],
                        "customExpression": e["customExpression"],
                        "parameter": {"ID": p["ID"], "name": p["name"], "label": p["label"], "dataType": p["dataType"], "displayType": p["displayType"]}})
    return {"ID": form["ID"], "objCode": "CTGY", "name": form["name"], "catObjCode": form["catObjCode"], "categoryParameters": entries}


class Refuse(Exception):
    def __init__(self, status, message):
        Exception.__init__(self, message)
        self.status = status


def object_params(obj):
    """name -> parameter for every field on the object's forms."""
    out = {}
    for cid in obj.get("categoryIDs") or []:
        for e in STATE["forms"][cid]["entries"]:
            p = STATE["params"][e["parameterID"]]
            out["DE:" + p["name"]] = p
    return out


def check_value(p, value):
    names = [o["label"] for o in p["options"]]
    if p["displayType"] == "MULT":
        for v in (value if isinstance(value, list) else [value]):
            if v not in names:
                raise Refuse(422, "Value '%s' is not an option of %s" % (v, p["name"]))
    elif p["displayType"] in ("SLCT", "RDIO"):
        if value not in names:
            raise Refuse(422, "Value '%s' is not an option of %s" % (value, p["name"]))
    elif p["dataType"] in ("NMBR", "CURC"):
        if not re.match(r"^-?\d+(\.\d+)?$", str(value)):
            raise Refuse(422, "Value '%s' is not a number for %s" % (value, p["name"]))
    elif p["dataType"] in ("DATE", "DTTM"):
        if not re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$", str(value)):
            raise Refuse(422, "Value '%s' is not an ISO date for %s" % (value, p["name"]))


def apply_values(code, obj, body):
    allowed = object_params(obj)
    native = {m[0] for m in METADATA.get(code, [])}
    for k, v in body.items():
        if k.startswith("DE:"):
            if k not in allowed:
                raise Refuse(422, "The field %s is not on a form of this object" % k)
            check_value(allowed[k], v)
        elif k not in native:
            raise Refuse(422, "Unknown field %s" % k)
    for k, v in body.items():
        if k.startswith("DE:"):
            obj["values"][k] = v
        else:
            obj[k] = v


def create(code, body):
    if code not in ("PRGM", "PROJ", "OPTASK", "TASK"):
        raise Refuse(405, "This mock cannot create %s" % code)
    if not str(body.get("name") or "").strip():
        raise Refuse(422, "name is required")
    parents = {"portfolioID": "PORT", "programID": "PRGM", "projectID": "PROJ", "parentID": "TASK"}
    for key, kind in parents.items():
        if body.get(key) and body[key] not in STATE["objects"][kind]:
            raise Refuse(422, "%s %s does not exist" % (kind, body[key]))
    if code == "PRGM" and not body.get("portfolioID"):
        raise Refuse(422, "portfolioID is required for a program")
    if code in ("OPTASK", "TASK") and not body.get("projectID"):
        raise Refuse(422, "projectID is required")
    cid = body.get("categoryID")
    if cid and cid not in STATE["forms"]:
        raise Refuse(422, "categoryID %s does not exist" % cid)
    STATE["counter"] += 1
    new_id = oid("%s:%d" % (code, STATE["counter"]))
    stamp = "2026-12-05T%02d:%02d:00:000-0000" % (10 + STATE["counter"] // 60 % 10, STATE["counter"] % 60)
    obj = {"ID": new_id, "objCode": code, "name": body["name"], "entryDate": stamp, "lastUpdateDate": stamp, "values": {}, "categoryIDs": [cid] if cid else [], "categoryID": cid}
    rest = {k: v for k, v in body.items() if k not in parents and k not in ("categoryID", "name")}
    apply_values(code, obj, rest)
    for key in parents:
        if body.get(key):
            obj[key] = body[key]
    STATE["objects"][code][new_id] = obj
    return {"ID": new_id, "objCode": code, "name": obj["name"]}


def assign(code, obj, body):
    if body.get("objID") != obj["ID"] or body.get("objCode") != code:
        raise Refuse(422, "objID and objCode must match the object")
    ids = body.get("categoryIDs")
    if not isinstance(ids, list) or not ids:
        raise Refuse(422, "categoryIDs is required")
    seen = {}
    for cid in ids:
        if cid not in STATE["forms"]:
            raise Refuse(422, "category %s does not exist" % cid)
        for e in STATE["forms"][cid]["entries"]:
            if e["parameterID"] in seen:
                raise Refuse(422, "Custom field %s is on more than one of these forms" % STATE["params"][e["parameterID"]]["name"])
            seen[e["parameterID"]] = cid
    obj["categoryIDs"] = list(ids)          # a PUT that replaces
    obj["categoryID"] = ids[0] if obj.get("categoryID") not in ids else obj["categoryID"]
    return {"ID": obj["ID"]}


def view(obj, fields):
    out = {k: v for k, v in obj.items() if k not in ("values", "categoryIDs")}
    if "parameterValues" in fields:
        out["parameterValues"] = dict(obj.get("values") or {})
    return out


def handle(method, path, query, body):
    parts = [p for p in path.split("/") if p]
    if not parts:
        raise Refuse(404, "not found")
    code = parts[0].upper()
    fields = (query.get("fields") or [""])[0]
    if method == "GET":
        if code == "CTGY" and len(parts) == 2:
            if parts[1] not in STATE["forms"]:
                raise Refuse(404, "category not found")
            return category_reply(STATE["forms"][parts[1]])
        if code == "PARAM" and len(parts) == 2:
            p = STATE["params"].get(parts[1])
            if not p:
                raise Refuse(404, "parameter not found")
            return {"ID": p["ID"], "objCode": "PARAM", "name": p["name"], "parameterOptions": p["options"]}
        if code in CODES and len(parts) == 2 and parts[1] == "metadata":
            return {"fields": {n: {"name": n, "label": lb, "fieldType": t, "required": r, "maxLength": m} for n, lb, t, r, m in METADATA.get(code, METADATA_COMMON)}}
        if code in CODES and len(parts) == 2 and parts[1] == "search":
            found = sorted(STATE["objects"][code].values(), key=lambda o: o["ID"])
            for key in ("portfolioID", "programID", "projectID", "ID"):
                if key in query:
                    wanted = set(query[key][0].split(","))
                    found = [o for o in found if o.get(key) in wanted]
            first, limit = int((query.get("$$FIRST") or ["0"])[0]), int((query.get("$$LIMIT") or ["100"])[0])
            return [view(o, fields) for o in found[first:first + limit]]
        if code in CODES and len(parts) == 2:
            obj = STATE["objects"][code].get(parts[1])
            if not obj:
                raise Refuse(404, "object not found")
            return view(obj, fields)
    if method == "POST" and code in CODES and len(parts) == 1:
        return create(code, body)
    if method == "PUT" and code in CODES and len(parts) in (2, 3):
        obj = STATE["objects"][code].get(parts[1])
        if not obj:
            raise Refuse(404, "object not found")
        if len(parts) == 3:
            if parts[2] != "assignCategories":
                raise Refuse(404, "unknown action")
            return assign(code, obj, body)
        apply_values(code, obj, body)
        return view(obj, "")
    raise Refuse(404, "not found")


def take_fault(method, path, body):
    for f in STATE["faults"]:
        if f.get("method") and f["method"] != method:
            continue
        if f.get("path") and not re.search(f["path"], path):
            continue
        if f.get("body_contains") and f["body_contains"] not in json.dumps(body):
            continue
        if f.get("skip", 0) > 0:
            f["skip"] -= 1
            continue
        if f.get("times", 1) <= 0:
            continue
        f["times"] = f.get("times", 1) - 1
        return f
    return None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _reply(self, status, payload):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8")) if n else {}

    def _control(self, method, path, body):
        global STATE
        with LOCK:
            if path == "/_mock/state":
                return self._reply(200, {"objects": STATE["objects"], "requests": STATE["requests"], "deletes": STATE["deletes"],
                                         "forms": STATE["forms"], "params": STATE["params"]})
            if path == "/_mock/reset":
                STATE = seed()
            elif path == "/_mock/fail":
                faults = body.get("faults") or []
                if not all(isinstance(f, dict) for f in faults):
                    return self._reply(400, {"error": {"message": "each fault must be an object"}})
                STATE["faults"] = faults
            elif path == "/_mock/patch":
                what = body["what"]
                if what == "param":
                    STATE["params"][body["id"]].update(body["set"])
                elif what == "add_option":
                    p = STATE["params"][body["id"]]
                    p["options"].append({"ID": oid("opt:added:%s:%s" % (body["id"], body["name"])), "label": body["name"], "value": body["name"], "isDefault": False, "displayOrder": len(p["options"]) + 1})
                elif what == "remove_option":
                    p = STATE["params"][body["id"]]
                    p["options"] = [o for o in p["options"] if o["label"] != body["name"]]
                elif what == "form_entries":
                    STATE["forms"][body["id"]]["entries"] = body["entries"]
                elif what == "add_param":
                    p = body["param"]
                    STATE["params"][p["ID"]] = p
                elif what == "object":
                    STATE["objects"][body["code"]][body["object"]["ID"]] = body["object"]
                elif what == "remove_object":
                    STATE["objects"][body["code"]].pop(body["id"], None)      # as if a person removed it inside Workfront
            return self._reply(200, {"ok": True})

    def _serve(self, method):
        u = urlparse(self.path)
        try:
            body = self._body() if method in ("POST", "PUT") else {}
        except ValueError:
            return self._reply(400, {"error": {"class": "com.attask.common.AttaskException", "message": "bad JSON"}})
        if u.path.startswith("/_mock/"):
            return self._control(method, u.path, body)
        if method == "DELETE":
            with LOCK:
                STATE["deletes"] += 1
            return self._reply(405, {"error": {"message": "this mock never deletes"}})
        if not u.path.startswith(API + "/"):
            return self._reply(404, {"error": {"message": "not found"}})
        if self.headers.get("apiKey") != KEY:
            return self._reply(401, {"error": {"class": "com.attask.common.AuthenticationException", "message": "bad key"}})
        path, query = u.path[len(API):], parse_qs(u.query)
        with LOCK:
            STATE["requests"].append({"method": method, "path": path, "query": u.query, "body": body})
            fault = take_fault(method, path, body)
            if fault and not fault.get("lost"):
                if fault.get("drop"):
                    self.close_connection = True
                    return None
                return self._reply(fault.get("status", 500), {"error": {"class": "com.attask.common.AttaskException", "message": "injected fault " + json.dumps(body)[:200]}})
            try:
                data = handle(method, path, query, body)
            except Refuse as e:
                return self._reply(e.status, {"error": {"class": "com.attask.common.ValidationException", "message": str(e)}})
            if fault and fault.get("lost"):          # the work was done but the answer never arrives
                self.close_connection = True
                return None
        return self._reply(200, {"data": data})

    def do_GET(self):
        self._serve("GET")

    def do_POST(self):
        self._serve("POST")

    def do_PUT(self):
        self._serve("PUT")

    def do_DELETE(self):
        self._serve("DELETE")


def main():
    port = int(os.environ.get("MOCK_WF_PORT", "9171"))
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    print("mock Workfront on http://127.0.0.1:%d" % port, flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

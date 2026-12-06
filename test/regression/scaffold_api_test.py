"""Stage 0: server start, database bootstrap, Setup page, pages served, request guards, the API client's rules."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import testkit as t

import apiclient
import core
import server

status = t.ok_get("/api/status")
t.check("server created and connected the database on first start", status["db"]["connected"] and not status["db"]["problem"], status["db"])
t.check("database holds every expected table", sorted(status["db"]["counts"]) == server.EXPECTED_TABLES)
t.check("status reports the key as configured but never shows it", status["config"]["workfront_key"] is True and "mockkey" not in str(status))
t.check("status never shows the Airtable token", status["config"]["airtable_token"] is True and "patMOCK" not in str(status))
t.check("data_input is created", os.path.isdir(os.path.join(t.ROOT, "data_input")))

for path in status["pages"]:
    code, body, heads = t.http("GET", t.APP + path)
    t.check("page %s is served" % path, code == 200 and b"<main>" in body, code)
for path in server.STATIC:
    t.check("static %s is served" % path, t.http("GET", t.APP + path)[0] == 200)

t.check("an unknown path is 404", t.get("/nope")[0] == 404)
t.check("a path outside the map is 404", t.get("/../config.json")[0] == 404)
code, body, _ = t.http("GET", t.APP + "/api/status", headers={"Host": "evil.example"})
t.check("a foreign Host header is refused", code == 403, code)
code, body, _ = t.http("POST", t.APP + "/api/db/connect", {"path": "x"}, headers={"Origin": "http://evil.example"})
t.check("a cross-site POST is refused", code == 403, code)
code, body, _ = t.http("POST", t.APP + "/api/db/connect", {"path": "x"}, headers={"Content-Type": "text/plain"})
t.check("a POST that is not JSON is refused", code == 415, code)

code, body = t.post("/api/db/create", {"path": "db/loader.db"})
t.check("create refuses to overwrite a database", code == 400 and "already exists" in body["error"], body)
code, body = t.post("/api/db/create", {"path": "tmp/second.db"})
t.check("create makes a new database and connects", code == 200 and body["db"]["path"].endswith("second.db"), body)
code, body = t.post("/api/db/connect", {"path": "db/loader.db"})
t.check("connect switches back", code == 200, body)
code, body = t.post("/api/cache/clear", {})
t.check("clearing the cache needs a confirmation", code == 400)
t.check("clearing the cache works when confirmed", t.post("/api/cache/clear", {"confirm": True})[0] == 200)
code, body = t.get("/api/export/file?name=../config.json")
t.check("the export download accepts a plain file name only", code == 404, code)

t.check("the Workfront client allows no DELETE", "DELETE" not in apiclient.ALLOWED_METHODS["workfront"] and apiclient.ALLOWED_METHODS["airtable"] == ("GET",))
t.raises("a DELETE call is refused in code", core.AppError, lambda: apiclient.api_call("workfront", "x", "DELETE", "/PROJ/1"), "not allowed")
t.raises("a write to Airtable is refused in code", core.AppError, lambda: apiclient.api_call("airtable", "x", "POST", "/v0/x"), "not allowed")

# the API client against the mock, in this process
core.STATE["db_path"] = os.path.join(t.ROOT, "db", "loader.db")
os.environ.setdefault("LOADER_BACKOFF_BASE", "0.05")
reply = apiclient.api_call("workfront", "test_read", "GET", "/PORT/search", query={"fields": "name"}, records_key="data")
t.check("a read through api_call works", len(reply["data"]) == 3, reply)
t.mock_fail({"method": "GET", "path": "PORT", "status": 503, "times": 2})
reply = apiclient.api_call("workfront", "test_retry", "GET", "/PORT/search", records_key="data")
t.check("a throttled read is retried", len(reply["data"]) == 3)
log = t.ok_get("/api/calllog")
t.check("every attempt is logged", sum(1 for c in log["calls"] if c["purpose"] == "test_retry") == 3, [c["purpose"] for c in log["calls"]])
t.check("the log holds no key and no query", all("mockkey" not in str(c) and "?" not in c["endpoint"] for c in log["calls"]))
t.mock_fail({"method": "POST", "status": 502, "times": 5})
before = len(t.mock_state()["requests"])
try:
    apiclient.api_call("workfront", "test_create", "POST", "/PRGM", body={"name": "Fabricated Secret Value"})
    t.check("a failed create raises", False)
except core.ApiError as e:
    t.check("a failed create raises a systemic error", e.systemic and e.http_status == 502, e.message)
    t.check("the error text does not repeat what was sent", "Fabricated Secret Value" not in e.message, e.message)
t.check("a create is not repeated after a gateway error", len(t.mock_state()["requests"]) == before + 1)
log = t.ok_get("/api/calllog?failures=1")
t.check("the log of a failed create holds no value", "Fabricated Secret Value" not in str(log))
t.mock_fail()
t.finish()

"""Stage 9: demo mode starts the tool and both mocks from one command, in its own folder, and a first walk through the pages works there."""
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import testkit as t

PORT = 8872
APP = "http://127.0.0.1:%d" % PORT
own_config = open(os.path.join(t.ROOT, "config.json"), encoding="utf-8").read()


def start():
    p = subprocess.Popen([sys.executable, os.path.join("src", "server.py"), "--demo"], cwd=t.ROOT, env=dict(os.environ, PORT=str(PORT)), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    for _ in range(150):
        try:
            return p, t.http("GET", APP + "/api/status")[1]
        except OSError:
            time.sleep(0.1)
    p.kill()
    raise RuntimeError("the demo did not start")


def post(path, body=None):
    code, data, _ = t.http("POST", APP + path, body or {})
    return code, data


def stop(p):
    """End the demo and its mocks: the process tree, as closing the window does."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    else:
        p.send_signal(2)
    p.wait(10)


demo, status = start()
try:
    home = os.path.join(t.ROOT, "tmp", "demo")
    t.check("it runs as a demo in its own folder, against this machine", status["demo"] and status["working_folder"] == home and status["config"]["host"] == "127.0.0.1:9191", status)
    t.check("the demo hint names the forms to add", "Custom form IDs" in status["demo_hint"] and os.path.isfile(os.path.join(home, "DEMO_WALKTHROUGH.txt")))
    code, data = post("/api/portfolio/refresh")
    t.check("portfolios refresh from the mock", code == 200, data)
    code, data = post("/api/source/create", {"path": "data_input/airtable_data.json", "origin": "airtable", "schema_path": "data_input/airtable_schema.json", "schema_table_id": "tblDemoPrograms0001"})
    t.check("the sample source loads by the path the walkthrough gives", code == 200 and data["source"]["source_id"], data)
    t.check("the project's own config.json is untouched", open(os.path.join(t.ROOT, "config.json"), encoding="utf-8").read() == own_config)
finally:
    stop(demo)
demo, status = start()
try:
    code, data, _ = t.http("GET", APP + "/api/definitions")
    listed = t.http("GET", APP + "/api/status")[1]["db"]["counts"]
    t.check("every start is a fresh demo", code == 200 and not data["definitions"] and not any(v for k, v in listed.items() if "portfolio" in k or "source" in k), listed)
finally:
    stop(demo)
t.finish()

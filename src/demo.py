"""Demo mode (python src/server.py --demo): a throwaway working folder under tmp/demo with fabricated sample data, and the mock Workfront and mock Airtable servers
started beside the tool. Nothing leaves this machine, and the real config.json, database and data_input are not read or touched. Each start is a fresh demo, because
the mock Workfront forgets what it holds when it stops. Standard library only."""
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

import core

APP_PORT, WF_PORT, AT_PORT = 8780, 9191, 9192
MOCK_KEY = "mockkey-0000-not-a-secret"
MOCK_TOKEN = "patMOCK0000000.00000000000000000000000000"
MOCK_BASE = "appDemoBase000001"
MARKER = ".loader-demo"                     # only a folder holding this is ever emptied

WALKTHROUGH = """DEMO WALKTHROUGH (fabricated data; mock Workfront and mock Airtable on this machine)

1. Portfolios: press Refresh.
2. Source: add a source from data_input/airtable_data.json, with the Airtable schema file data_input/airtable_schema.json, table Programs.
   Add a second one the same way for table Projects.
3. Custom forms: add these category IDs:
%(forms)s
4. Definition: object Program, the program source, the program form as primary and the funding form, parent = one portfolio.
5. Field mapping: press Suggest, check what it proposes, set the rest (Program Name to name), then Apply.
   The fields that cannot be loaded are listed under "Not supported" at the bottom.
6. Calculated fields: look at the formula field and download the report.
7. Option values: some regions have no matching option. Pick one for each and Apply.
8. Validation: run it. Fix anything red, then acknowledge the warnings.
9. Load: load the next 1, look at the result, then all. Package the deliverables if you like.
10. Crosswalk: see the rows; try Download, the upload preview, and the purge dry run.
11. Projects: make a second definition (object Project, the project source, parent = relationship file data_input/parent_mapping_projects.csv),
    map the name, validate and load. Each project goes under its program.
12. Reconciliation: make the list for either definition.

data_input/tasks.csv is a plain CSV with no record IDs, for trying a source without a schema.
Every start of the demo is fresh. Close the window or press Ctrl+C to stop.
"""


def folder():
    return os.path.join(core.BASE_DIR, "tmp", "demo")


def listening(port):
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def fresh(home):
    if os.path.isdir(home):
        if os.listdir(home) and not os.path.isfile(os.path.join(home, MARKER)):
            raise SystemExit("%s exists and was not made by the demo, so it is left alone. Move it away and start the demo again." % home)
        shutil.rmtree(home)
    os.makedirs(home)
    with open(os.path.join(home, MARKER), "w", encoding="utf-8") as f:
        f.write("This folder belongs to demo mode and is emptied at each start.\n")
    shutil.copytree(os.path.join(core.BASE_DIR, "test", "fixtures", "demo"), os.path.join(home, "data_input"))
    config = {"workfront": {"base_url": "http://127.0.0.1:%d" % WF_PORT, "api_version": "v21.0", "api_key": MOCK_KEY, "requests_per_second": 50, "production": False,
                            "allow_push": False},
              "airtable": {"token": MOCK_TOKEN, "base_id": MOCK_BASE}, "db_path": "db/loader.db"}
    with open(os.path.join(home, "config.json"), "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)


def mock_forms():
    """[(category ID, name)] as the mock Workfront holds them."""
    with urllib.request.urlopen("http://127.0.0.1:%d/_mock/state" % WF_PORT, timeout=10) as r:
        forms = json.loads(r.read().decode("utf-8"))["forms"]
    return sorted(((cid, str(f.get("name") or "")) for cid, f in forms.items()), key=lambda x: (x[1], x[0]))


def start():
    """Make the demo folder, start the mocks and point this process at them. Returns the mock processes, which the caller stops."""
    busy = [p for p in (WF_PORT, AT_PORT) if listening(p)]
    if busy:
        raise SystemExit("Port(s) %s are in use, probably by another demo still running. Close it and start again." % ", ".join(map(str, busy)))
    home = folder()
    fresh(home)
    os.environ.update(LOADER_HOME=home, LOADER_DEMO="1", AIRTABLE_API_BASE="http://127.0.0.1:%d" % AT_PORT)
    env = dict(os.environ, MOCK_WF_PORT=str(WF_PORT), MOCK_AT_PORT=str(AT_PORT), MOCK_AT_TOKEN=MOCK_TOKEN, MOCK_AT_BASE=MOCK_BASE, PYTHONDONTWRITEBYTECODE="1")
    mocks = [subprocess.Popen([sys.executable, os.path.join(core.BASE_DIR, "test", name)], env=env, stdout=subprocess.DEVNULL) for name in ("mock_workfront.py", "mock_airtable.py")]
    for _ in range(100):
        if listening(WF_PORT) and listening(AT_PORT):
            break
        time.sleep(0.1)
    else:
        stop(mocks)
        raise SystemExit("The mock servers did not start.")
    forms = mock_forms()
    text = WALKTHROUGH % {"forms": "\n".join("     %s   %s" % f for f in forms)}
    with open(os.path.join(home, "DEMO_WALKTHROUGH.txt"), "w", encoding="utf-8") as f:
        f.write(text)
    os.environ["LOADER_DEMO_HINT"] = "Custom form IDs to add: " + "; ".join("%s = %s" % (name, cid) for cid, name in forms) + ". The walkthrough is in tmp/demo/DEMO_WALKTHROUGH.txt."
    print(text)
    return mocks


def stop(processes):
    for p in processes:
        p.terminate()
    for p in processes:
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()

#!/usr/bin/env python3
"""Run every regression suite, each in a throwaway copy of the project, against the mock Workfront and mock Airtable servers.

    python test/run_regression.py              # all suites
    python test/run_regression.py scaffold     # the suites whose name starts with "scaffold"

A suite is test/regression/<name>_test.py. Names ending in _ui_test use Playwright and are skipped without it. Needs only the standard library otherwise. Ports 8871
(app), 9171 and 9172 (mocks) must be free. Nothing in your own project folder, config.json or databases is touched. Exits 1 if any check failed."""
import glob
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_PORT, WF_PORT, AT_PORT = 8871, 9171, 9172


def listening(port, secs=0.4):
    end = time.time() + secs
    while True:
        with socket.socket() as s:
            s.settimeout(0.3)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        if time.time() >= end:
            return False
        time.sleep(0.1)


def make_copy():
    work = tempfile.mkdtemp(prefix="loader_regress_")
    proj = os.path.join(work, "p")
    shutil.copytree(ROOT, proj, ignore=shutil.ignore_patterns("__pycache__", "*.db", "config.json", ".git", "db", "tmp", "data_input", "manifest", "exports", "out", "*.yaml"))
    config = {"workfront": {"base_url": "http://127.0.0.1:%d" % WF_PORT, "api_version": "v21.0", "api_key": "mockkey-0000-not-a-secret", "requests_per_second": 500},
              "airtable": {"token": "patMOCK0000000.00000000000000000000000000", "base_id": "appDemoBase000001"}, "db_path": "db/loader.db"}
    with open(os.path.join(proj, "config.json"), "w", encoding="utf-8") as f:
        json.dump(config, f)
    shutil.copytree(os.path.join(proj, "test", "fixtures", "demo"), os.path.join(proj, "data_input"))
    return work, proj


def run_suite(name):
    work, proj = make_copy()
    env = dict(os.environ, APP_URL="http://127.0.0.1:%d" % APP_PORT, MOCK_WF_URL="http://127.0.0.1:%d" % WF_PORT, MOCK_AT_URL="http://127.0.0.1:%d" % AT_PORT,
               AIRTABLE_API_BASE="http://127.0.0.1:%d" % AT_PORT, PORT=str(APP_PORT), MOCK_WF_PORT=str(WF_PORT), MOCK_AT_PORT=str(AT_PORT), LOADER_BACKOFF_BASE="0.05",
               LOADER_HTTP_TIMEOUT="5", LOADER_TRACE="1", PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    env.pop("LOADER_HOME", None)
    log = open(os.path.join(work, "server.log"), "w", encoding="utf-8")
    procs = [subprocess.Popen([sys.executable, os.path.join("test", m)], cwd=proj, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for m in ("mock_workfront.py", "mock_airtable.py")]
    procs.append(subprocess.Popen([sys.executable, os.path.join("src", "server.py")], cwd=proj, env=env, stdout=log, stderr=subprocess.STDOUT))
    try:
        if not all(listening(p, 15) for p in (WF_PORT, AT_PORT, APP_PORT)):
            log.flush()
            return 0, 1, "server or mock did not start: " + open(os.path.join(work, "server.log"), encoding="utf-8").read()[-800:]
        p = subprocess.run([sys.executable, os.path.join("test", "regression", name + ".py")], cwd=proj, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
        lines = (p.stdout + p.stderr).splitlines()
        skipped = [l for l in lines if l.startswith("SKIP")]
        fails = [l for l in lines if l.startswith("FAIL")]
        passes = sum(1 for l in lines if l.startswith("PASS"))
        crashed = p.returncode != 0 and not fails
        detail = "\n".join(fails[:12])
        if crashed:
            detail = "\n".join([l for l in lines if l.strip()][-25:])
            log.flush()
            detail += "\n--- server log ---\n" + open(os.path.join(work, "server.log"), encoding="utf-8").read()[-1500:]
        if skipped and not fails and not crashed:
            detail = skipped[0]
        return passes, len(fails) + (1 if crashed else 0), detail
    finally:
        for pr in procs:
            pr.terminate()
        for pr in procs:
            try:
                pr.wait(5)
            except subprocess.TimeoutExpired:
                pr.kill()
        log.close()
        shutil.rmtree(work, ignore_errors=True)


def main():
    names = sorted(os.path.basename(p)[:-3] for p in glob.glob(os.path.join(ROOT, "test", "regression", "*_test.py")))
    if len(sys.argv) > 1:
        names = [n for n in names if any(n.startswith(a) for a in sys.argv[1:])]
    if not names:
        sys.exit("No suite matches.")
    busy = [p for p in (APP_PORT, WF_PORT, AT_PORT) if listening(p)]
    if busy:
        # Something already listens there: the suites would drive THAT server instead of a throwaway copy against the mocks. Refuse rather than risk it.
        sys.exit("REFUSED: port(s) %s already in use." % ", ".join(map(str, busy)))
    total_pass = total_fail = 0
    for name in names:
        passes, bad, detail = run_suite(name)
        total_pass += passes
        total_fail += bad
        label = "SKIP" if detail.startswith("SKIP") else ("ok" if not bad else "FAILED")
        print("%-28s %4d passed %3d failed  %s" % (name, passes, bad, label), flush=True)
        if detail:
            print("    " + detail.replace("\n", "\n    "))
    print("TOTAL: %d checks passed, %d failed, in %d suite(s)" % (total_pass, total_fail, len(names)))
    sys.exit(1 if total_fail else 0)


if __name__ == "__main__":
    main()

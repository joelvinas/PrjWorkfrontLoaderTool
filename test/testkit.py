"""Small helpers every suite shares. Standard library only. A suite prints one PASS or FAIL line per check and ends with finish()."""
import json
import os
import sys
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "test"))
APP = os.environ.get("APP_URL", "")
MOCK_WF = os.environ.get("MOCK_WF_URL", "")
MOCK_AT = os.environ.get("MOCK_AT_URL", "")
FIXTURES = os.path.join(ROOT, "test", "fixtures", "demo")
_failed = []


def check(name, condition, detail=""):
    if condition:
        print("PASS " + name)
    else:
        _failed.append(name)
        print("FAIL %s %s" % (name, ("(" + str(detail)[:600] + ")") if detail != "" else ""))
    return bool(condition)


def raises(name, kind, fn, contains=""):
    try:
        fn()
    except kind as e:
        return check(name, contains.lower() in str(getattr(e, "message", e)).lower(), getattr(e, "message", e))
    return check(name, False, "nothing was raised")


def finish():
    sys.stdout.flush()
    sys.exit(1 if _failed else 0)


def http(method, url, body=None, headers=None):
    """(status, parsed JSON or bytes, headers)"""
    data = None if body is None else json.dumps(body).encode("utf-8")
    h = dict(headers or {})
    if data is not None:
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw, status, heads = r.read(), r.status, r.headers
    except urllib.error.HTTPError as e:
        raw, status, heads = e.read(), e.code, e.headers
    if (heads.get("Content-Type") or "").startswith("application/json") and "attachment" not in (heads.get("Content-Disposition") or ""):
        return status, json.loads(raw.decode("utf-8")), heads
    return status, raw, heads


def get(path):
    status, data, _ = http("GET", APP + path)
    return status, data


def post(path, body=None):
    status, data, _ = http("POST", APP + path, body or {})
    return status, data


def ok_get(path):
    status, data = get(path)
    if status != 200:
        raise AssertionError("GET %s answered %s: %s" % (path, status, data))
    return data


def ok_post(path, body=None):
    status, data = post(path, body)
    if status != 200:
        raise AssertionError("POST %s answered %s: %s" % (path, status, data))
    return data


def mock_state():
    return http("GET", MOCK_WF + "/_mock/state")[1]


def mock_patch(**body):
    return http("POST", MOCK_WF + "/_mock/patch", body)


def mock_fail(*faults):
    answer = http("POST", MOCK_WF + "/_mock/fail", {"faults": list(faults)})
    if answer[0] != 200:
        raise ValueError("the mock refused the faults: %r" % (faults,))
    return answer

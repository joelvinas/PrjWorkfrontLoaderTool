"""The one place the tool talks HTTP. Every Workfront and Airtable call goes through api_call and every attempt is written to api_call_log. Standard library only.

Rules:
  * Only GET, POST and PUT exist here. There is no delete method, so nothing in this tool can delete anything in Workfront.
  * Airtable is read only (GET).
  * The key or token goes into a request header here and nowhere else: never into a URL, a message or the log.
  * A redirect is not followed (it could carry the key to another host).
  * Request bodies and query strings are never logged. The log keeps the path only.
  * A failed write keeps the HTTP status and Workfront's error class, never its message text, because that text can repeat a record value.
  * Retries: 429 and 503 always (the server did not take the request). 502, 504 and a dropped connection only for requests that are safe to repeat (GET and PUT);
    a create (POST) is never repeated after a lost answer, because the object may exist."""
import http.client
import json
import os
import re
import sqlite3
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import core

ALLOWED_METHODS = {"workfront": ("GET", "POST", "PUT"), "airtable": ("GET",)}
RETRY_ALWAYS = (429, 503)
RETRY_IF_SAFE = (502, 504)
SYSTEMIC_STATUS = (401, 403, 429, 502, 503, 504)
HTTP_TIMEOUT = float(os.environ.get("LOADER_HTTP_TIMEOUT", "30"))
MAX_ATTEMPTS = int(os.environ.get("LOADER_MAX_ATTEMPTS", "4"))
BACKOFF_BASE = float(os.environ.get("LOADER_BACKOFF_BASE", "1.0"))       # seconds, doubled on each retry
BACKOFF_CAP = 30.0
MAX_REPLY = 100 * 1024 * 1024        # a reply longer than this is refused rather than cut short
_CLASS_RE = re.compile(r"^[A-Za-z][A-Za-z0-9._$]{1,120}$")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_opener = urllib.request.build_opener(_NoRedirect)
_rate_lock = threading.Lock()
_next_slot = {}


def _throttle(system, per_second):
    with _rate_lock:
        now = time.monotonic()
        slot = max(now, _next_slot.get(system, 0.0))
        _next_slot[system] = slot + 1.0 / max(0.1, float(per_second))
    if slot > now:
        time.sleep(slot - now)


def log_attempt(row):
    """One attempt into api_call_log. With no database connected (or a database that cannot be written) the call still goes ahead."""
    if not core.STATE["db_path"]:
        return
    try:
        with core.db() as conn:
            conn.execute(
                "INSERT INTO api_call_log(timestamp, source_system, purpose, http_method, endpoint, attempt, http_status, success, duration_ms, records_returned,"
                " error_message, run_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (core.utc_now(), row["system"], row["purpose"], row["method"], row["endpoint"], row["attempt"], row["status"], row["success"], row["duration_ms"],
                 row["records"], row["error"], row["run_id"]))
    except (sqlite3.Error, core.AppError):
        pass


def _target(system):
    cfg, problem = core.load_config()
    if system == "workfront":
        wf = cfg["workfront"]
        if not wf["base_url"] or not wf["api_key"]:
            raise core.AppError("Workfront is not configured. %s" % (problem or "Set workfront.base_url and workfront.api_key in config.json."))
        return wf["base_url"] + "/attask/api/" + wf["api_version"], {"apiKey": wf["api_key"]}, wf.get("requests_per_second") or 5
    token = cfg["airtable"]["token"]
    if not token:
        raise core.AppError("Airtable is not configured. %s" % (problem or "Set airtable.token and airtable.base_id in config.json."))
    base = (os.environ.get("AIRTABLE_API_BASE") or "https://api.airtable.com").rstrip("/")
    return base, {"Authorization": "Bearer " + token}, 5


def _error_class(raw):
    """Workfront's own error class (an identifier such as com.attask.common.AttaskException), or None. Never its message."""
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
        err = data.get("error")
        value = (err.get("class") or err.get("type")) if isinstance(err, dict) else None
    except (ValueError, AttributeError):
        return None
    if isinstance(value, str) and _CLASS_RE.match(value):
        return value.rsplit(".", 1)[-1]
    return None


def _error_message(raw):
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
        err = data.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or "")[:300]
        return str(err or "")[:300]
    except (ValueError, AttributeError):
        return raw.decode("utf-8", "replace")[:200]


def explain(system, status):
    name = "Workfront" if system == "workfront" else "Airtable"
    if status is None:
        return "%s did not answer (network error or timeout). Check the address in config.json and your connection." % name
    if status == 401:
        return "%s rejected the key or token (401). It is wrong, expired or revoked." % name
    if status == 403:
        return "%s refused access (403). The key or token is not allowed to do this." % name
    if status == 404:
        return "%s could not find that item (404)." % name
    if status == 429:
        return "%s is throttling requests (429) and every retry was used." % name
    if status >= 500:
        return "%s had a server problem (%d)." % (name, status)
    return "%s refused the request (HTTP %d)." % (name, status)


def api_call(system, purpose, method, path, query=None, body=None, run_id=None, records_key=None, with_raw=False):
    """Send one call and return the parsed JSON reply (with_raw: the pair (reply, exact bytes)). `path` starts with '/' and holds object codes and IDs only. Raises core.ApiError."""
    if method not in ALLOWED_METHODS.get(system, ()):
        raise core.AppError("The method %s is not allowed for %s." % (method, system), 500)
    base, headers, per_second = _target(system)
    url = base + path
    if query:
        url += "?" + urllib.parse.urlencode(sorted(query.items()))
    data = None
    headers = dict(headers, Accept="application/json", **{"User-Agent": "workfront-loader/1.0", "Accept-Encoding": "identity"})
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    safe_to_repeat = method in ("GET", "PUT")
    sends_values = method != "GET"
    status, code, message, attempt = None, None, None, 0
    for attempt in range(1, MAX_ATTEMPTS + 1):
        _throttle(system, per_second)
        t0 = time.monotonic()
        status, code, message, parsed, ok, retry_after, retry = None, None, None, None, False, None, False
        try:
            req = urllib.request.Request(url, data=data, method=method, headers=headers)
            with _opener.open(req, timeout=HTTP_TIMEOUT) as resp:
                status = resp.status
                raw = resp.read(MAX_REPLY + 1)
            try:
                if len(raw) > MAX_REPLY:
                    raise ValueError("too long")
                parsed = json.loads(raw.decode("utf-8")) if raw.strip() else None
                ok = True
            except ValueError:
                message = "The answer (HTTP %d) was not JSON." % status
        except urllib.error.HTTPError as e:
            status = e.code
            retry_after = e.headers.get("Retry-After") if e.headers else None
            try:
                raw = e.read(4000)
            except OSError:
                raw = b""
            code = _error_class(raw)
            message = "HTTP %d" % status + (" (%s)" % code if code else "")
            if not sends_values:
                message += " " + core.scrub(_error_message(raw))
            retry = status in RETRY_ALWAYS or (safe_to_repeat and status in RETRY_IF_SAFE)
        except (urllib.error.URLError, socket.timeout, TimeoutError, http.client.HTTPException, OSError) as e:
            reason = getattr(e, "reason", e)
            message = "Network error (%s)." % type(reason).__name__
            retry = safe_to_repeat
        records = None
        if ok and records_key and isinstance(parsed, dict) and isinstance(parsed.get(records_key), list):
            records = len(parsed[records_key])
        log_attempt({"system": system, "purpose": purpose, "method": method, "endpoint": path, "attempt": attempt, "status": status, "success": 1 if ok else 0,
                     "duration_ms": int((time.monotonic() - t0) * 1000), "records": records, "error": core.scrub(message)[:400] if message else None, "run_id": run_id})
        if ok:
            return (parsed, raw) if with_raw else parsed
        if not retry or attempt == MAX_ATTEMPTS:
            break
        try:
            delay = max(0.0, min(float(retry_after), 60.0))
        except (TypeError, ValueError):
            delay = min(BACKOFF_BASE * (2 ** (attempt - 1)), BACKOFF_CAP)
        time.sleep(delay)
    text = explain(system, status)
    if message:
        text += " " + core.scrub(message)
    # An answer that never came, or came back unreadable, leaves a create in doubt: the rest of a run must stop too.
    systemic = status is None or status in SYSTEMIC_STATUS or (status is not None and status < 400)
    raise core.ApiError(text.strip(), http_status=status, systemic=systemic, code=code)

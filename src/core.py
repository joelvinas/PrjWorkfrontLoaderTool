"""Shared plumbing: where things live, errors, config, secret hygiene, the database connection and small helpers. Standard library only.

The program folder (BASE_DIR) holds the code and the pages. The working folder (home()) holds config.json, db/, data_input/, manifest/ and exports/. They are the same folder
unless LOADER_HOME names another one (demo mode and the tests use that)."""
import csv
import hashlib
import io
import json
import os
import re
import sqlite3
import threading
import urllib.parse
from contextlib import contextmanager
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))     # the project root: this file lives in src/
BOM = chr(0xFEFF)                 # the byte order mark Excel needs to read a UTF-8 CSV


def home():
    return os.path.abspath(os.environ.get("LOADER_HOME") or BASE_DIR)


def config_path():
    return os.path.join(home(), "config.json")


def data_dir():
    return os.path.join(home(), "data_input")


def manifest_dir():
    return os.path.join(home(), "manifest")


def export_dir():
    return os.path.join(home(), "exports")


class AppError(Exception):
    def __init__(self, message, status=400, extra=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.extra = extra or {}


class ApiError(AppError):
    """A failed call to Workfront or Airtable. `systemic` means the rest of a run would fail the same way."""

    def __init__(self, message, http_status=None, systemic=False, code=None):
        super().__init__(message, status=502, extra={"http_status": http_status})
        self.http_status = http_status
        self.systemic = systemic
        self.code = code


class Download(object):
    """A reply that is a file rather than JSON."""

    def __init__(self, data, content_type, file_name):
        self.data, self.content_type, self.file_name = data, content_type, file_name


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_today():
    return utc_now()[:10]


# --------------------------------------------------------------------------
# Configuration and secrets
# --------------------------------------------------------------------------
DEFAULT_CONFIG = {
    "workfront": {"base_url": "", "api_version": "v21.0", "api_key": "", "requests_per_second": 5, "production": False, "allow_push": False},
    "airtable": {"token": "", "base_id": ""},
    "db_path": "db/loader.db",
}
PLACEHOLDERS = ("PASTE_", "YOURCOMPANY", "REPLACE_")


def _real(value):
    """A configured text value, or '' when it is missing or still the example's placeholder."""
    v = value.strip() if isinstance(value, str) else ""
    return "" if any(p in v for p in PLACEHOLDERS) else v


def load_config():
    """(config, problem). The config always has every key; `problem` is a plain sentence when config.json is missing or unreadable."""
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    path = config_path()
    if not os.path.isfile(path):
        return cfg, "config.json was not found. Copy config.example.json to config.json and fill it in."
    try:
        with open(path, encoding="utf-8-sig") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            raise ValueError("the top level must be an object")
    except (OSError, ValueError) as e:
        return cfg, "config.json could not be read: %s" % (type(e).__name__ if isinstance(e, OSError) else "it is not valid JSON")
    for section in ("workfront", "airtable"):
        if isinstance(raw.get(section), dict):
            cfg[section].update(raw[section])
    if isinstance(raw.get("db_path"), str) and raw["db_path"].strip():
        cfg["db_path"] = raw["db_path"].strip()
    wf, at = cfg["workfront"], cfg["airtable"]
    wf["base_url"] = _real(wf.get("base_url")).rstrip("/")
    wf["api_key"] = _real(wf.get("api_key"))
    wf["api_version"] = _real(wf.get("api_version")) or "v21.0"
    at["token"] = _real(at.get("token"))
    at["base_id"] = _real(at.get("base_id"))
    return cfg, ""


def workfront_host(cfg=None):
    """The environment name used in the crosswalk: the host (and port) of the configured Workfront address, or '' when none is configured."""
    cfg = cfg or load_config()[0]
    return urllib.parse.urlparse(cfg["workfront"]["base_url"]).netloc.lower()


def is_local_url(url):
    return (urllib.parse.urlparse(url or "").hostname or "").lower() in ("127.0.0.1", "localhost", "::1")


def secrets_in_config():
    cfg = load_config()[0]
    return [s for s in (cfg["workfront"]["api_key"], cfg["airtable"]["token"]) if s]


_PAT_RE = re.compile(r"pat[A-Za-z0-9]{6,}\.[A-Za-z0-9]{20,}")
_BEARER_RE = re.compile(r"Bearer\s+[^\s'\"\\]+", re.I)
_KEY_PARAM_RE = re.compile(r"(apiKey|api_key|sessionID)=[^&\s'\"\\]+", re.I)


def scrub(text):
    """Remove the configured secrets, and anything shaped like one, from a text."""
    s = str(text)
    for secret in secrets_in_config():
        s = s.replace(secret, "[secret hidden]")
    s = _PAT_RE.sub("[secret hidden]", s)
    s = _BEARER_RE.sub("Bearer [hidden]", s)
    return _KEY_PARAM_RE.sub(r"\1=[hidden]", s)


def push_allowed(cfg):
    """A push may go to this machine (the mock) at any time; to any other host only when config.json says allow_push true."""
    wf = cfg["workfront"]
    return bool(wf["base_url"]) and (is_local_url(wf["base_url"]) or wf.get("allow_push") is True)


# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------
STATE = {"db_path": None}


def resolve_path(raw, base=None):
    """A path a person typed: quotes stripped, ~ expanded, relative paths taken from the working folder."""
    p = (raw or "").strip().strip('"').strip("'")
    if not p:
        raise AppError("Enter a file path first.")
    p = os.path.expanduser(p)
    if not os.path.isabs(p):
        p = os.path.join(base or home(), p)
    return os.path.abspath(p)


def open_db(path):
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def db(path=None):
    """One connection, committed on success and rolled back on an error."""
    path = path or STATE["db_path"]
    if not path:
        raise AppError("No database is connected yet. Open the Setup page first.")
    conn = open_db(path)
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def rows(conn, sql, args=()):
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def one(conn, sql, args=()):
    r = conn.execute(sql, args).fetchone()
    return dict(r) if r else None


def get_meta(conn, key, default=None):
    r = conn.execute("SELECT value FROM app_meta WHERE key=?", (key,)).fetchone()
    return r[0] if r else default


def set_meta(conn, key, value):
    conn.execute("INSERT INTO app_meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


_write_lock = threading.RLock()


@contextmanager
def write_lock():
    """Held around read-then-write sequences that two browser tabs could interleave."""
    with _write_lock:
        yield


# --------------------------------------------------------------------------
# Files, hashes, CSV, JSON
# --------------------------------------------------------------------------
def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def file_facts(path):
    """size, modified date (UTC) and SHA-256 of a file that exists."""
    st = os.stat(path)
    return {"size": st.st_size, "modified_at": datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "sha256": sha256_file(path)}


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def fingerprint(obj):
    return sha256_text(canonical_json(obj))


def csv_text(header, data_rows, bom=False, quote_all=False):
    """CSV text with CRLF line ends. Values are written exactly as given."""
    out = io.StringIO(newline="")
    w = csv.writer(out, lineterminator="\r\n", quoting=csv.QUOTE_ALL if quote_all else csv.QUOTE_MINIMAL)
    w.writerow(header)
    for r in data_rows:
        w.writerow(["" if v is None else v for v in r])
    return (BOM if bom else "") + out.getvalue()


def read_csv_dicts(text):
    """(header, [dict]) from CSV text, with or without a byte order mark. Blank lines are skipped."""
    if text.startswith(BOM):
        text = text[1:]
    reader = csv.reader(io.StringIO(text, newline=""))
    header, out = None, []
    try:
        for line in reader:
            if header is None:
                if not any(c.strip() for c in line):
                    continue
                header = [c.strip() for c in line]
                continue
            if not any(c.strip() for c in line):
                continue
            out.append({h: (line[i] if i < len(line) else "") for i, h in enumerate(header)})
    except csv.Error:
        raise AppError("The file could not be read as CSV (line %d)." % reader.line_num)
    return header or [], out


SAFE_FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,150}$")


def safe_stem(text, fallback="export"):
    s = re.sub(r"[^A-Za-z0-9]+", "_", text or "").strip("_")[:60]
    return s or fallback


def stamp():
    return re.sub(r"[^0-9]", "", utc_now())


def write_export(file_name, data):
    """Write one file into the gitignored export folder (never overwriting an earlier one) and return the facts the page needs to offer it."""
    if not SAFE_FILE_RE.match(file_name):
        raise AppError("That export file name is not allowed.")
    os.makedirs(export_dir(), exist_ok=True)
    stem, ext = os.path.splitext(file_name)
    name, n = file_name, 1
    while os.path.exists(os.path.join(export_dir(), name)):
        n += 1
        name = "%s_%d%s" % (stem, n, ext)
    path = os.path.join(export_dir(), name)
    with open(path, "wb") as f:
        f.write(data.encode("utf-8") if isinstance(data, str) else data)
    return {"file_name": name, "path": path, "url": "/api/export/file?name=" + urllib.parse.quote(name)}


def need(body, key, label=None):
    """A required, non-blank text from a request body."""
    v = body.get(key)
    if v is None or (isinstance(v, str) and not v.strip()):
        raise AppError("%s is required." % (label or key))
    return v.strip() if isinstance(v, str) else v


def need_int(body, key, label=None):
    try:
        return int(body.get(key))
    except (TypeError, ValueError):
        raise AppError("%s is required." % (label or key))

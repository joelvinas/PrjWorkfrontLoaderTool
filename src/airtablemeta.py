"""The Import schema from Airtable button: ONE read-only Metadata API call (the tables of the base named in config.json). The reply is saved exactly as received to
manifest/manifest.json, a gitignored folder next to data_input/, and its tables are offered to the same loader the file and paste routes use. No record is ever
fetched, and the token never leaves config.json except in the request header. Standard library only."""
import os
import re

import apiclient
import core
import schema
from core import AppError

BASE_ID_RE = re.compile(r"^app[A-Za-z0-9]{4,40}$")
MANIFEST = "manifest.json"


def save_manifest(raw):
    """Write manifest.json. An earlier manifest with different bytes is kept beside it under a dated name, so nothing the user had is lost."""
    folder = core.manifest_dir()
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, MANIFEST)
    kept = None
    if os.path.isfile(path):
        with open(path, "rb") as f:
            old = f.read()
        if old != raw:
            kept = os.path.join(folder, "manifest_before_%s.json" % core.stamp())
            os.replace(path, kept)
    tmp = path + ".part"
    with open(tmp, "wb") as f:
        f.write(raw)
    os.replace(tmp, path)
    return path, kept


def api_import(_body):
    cfg, problem = core.load_config()
    base = cfg["airtable"]["base_id"]
    if not cfg["airtable"]["token"] or not base:
        raise AppError("Set airtable.token and airtable.base_id in config.json to import a schema. %s" % problem)
    if not BASE_ID_RE.match(base):
        raise AppError("airtable.base_id in config.json does not look like a base ID (it starts with app).")
    _reply, raw = apiclient.api_call("airtable", "schema_import", "GET", "/v0/meta/bases/%s/tables" % base, records_key="tables", with_raw=True)
    tables = schema.parse_airtable(raw.decode("utf-8"))          # refuse an unexpected reply before replacing the file on disk
    path, kept = save_manifest(raw)
    return {"manifest": path, "sha256": core.sha256_file(path), "previous_kept_as": kept, "base_id": base, "tables": schema.airtable_table_list(tables)}


GET_ROUTES = {}
POST_ROUTES = {"/api/airtable/import": api_import}

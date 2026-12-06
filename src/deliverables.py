"""The end deliverables of one load definition, packaged as a zip in the export folder: the calculated-fields documentation (CSV and HTML), the list of source fields not
carried over, the field mapping, the crosswalk, and the validation and load summaries. Metadata, keys, IDs and counts only. Stored option mappings are left out, since
they are the one place source values are kept. Standard library only."""
import io
import zipfile

import calcfields
import core
import crosswalk
import definitions
import fieldmap
import sources
from core import AppError

FIXED_TIME = (1980, 1, 1, 0, 0, 0)            # the zip's own entry times say nothing, so the same content gives the same file
RUN_COLUMNS = ["run_id", "environment", "started_at", "finished_at", "requested", "status", "stop_reason", "rows_selected", "rows_created", "rows_amber", "rows_failed",
               "rows_blocked", "rows_skipped", "validation_run_id", "source_sha256"]
ROW_COLUMNS = ["run_id", "position", "source_key", "status", "obj_id", "failed_fields", "error_text"]
CHECK_COLUMNS = ["validation_run_id", "run_at", "target_ref", "status", "converter", "rows_total", "rows_ok", "rows_converted", "rows_trim_changed", "rows_case_changed",
                 "rows_user_mapped", "rows_unresolved", "distinct_unresolved", "rows_blank", "rows_blank_bypassed", "rows_warning", "rows_problem"]

ABOUT = """Deliverables of the load definition %(name)s (%(obj_code)s), made %(date)s.

calculated_fields.csv, calculated_fields.html   every calculated source field: its calculation and the decision taken
unsupported_fields.csv                          source fields that were not carried over, and what each looks up
field_mapping.csv                               the field mapping
crosswalk.csv                                   source record keys and the Workfront objects they are
load_runs.csv, load_run_rows.csv                the load runs and what happened to each record, by key
validation_summary.csv                          the field results of the latest validation, counts only

The stored option mappings hold source values and are not included; download them from the Option values page if needed.
"""


def sheet(columns, rows, bom):
    return core.csv_text(columns, [[r.get(c) for c in columns] for r in rows], bom=bom).encode("utf-8")


def collect(conn, definition, bom=False, date=None):
    """[(file name, bytes)] in a fixed order."""
    date = date or core.utc_today()
    did = definition["definition_id"]
    source = sources.get_source(conn, definition["source_id"])
    calc_csv, calc_html = calcfields.build_report(conn, definition, bom, date)
    mapping = fieldmap.download_rows(conn, definition)
    rows = crosswalk.select(conn, {"source_table": crosswalk.source_table_of(source), "obj_code": definition["obj_code"]})
    runs = core.rows(conn, "SELECT * FROM load_runs WHERE definition_id=? ORDER BY run_id", (did,))
    lines = core.rows(conn, "SELECT r.* FROM load_run_rows r JOIN load_runs l ON l.run_id=r.run_id WHERE l.definition_id=? ORDER BY r.run_id, r.position", (did,))
    checks = core.rows(conn, "SELECT v.run_at, f.* FROM validation_field_results f JOIN validation_runs v ON v.validation_run_id=f.validation_run_id WHERE v.validation_run_id="
                             "(SELECT MAX(validation_run_id) FROM validation_runs WHERE definition_id=?) ORDER BY f.target_ref", (did,))
    about = ABOUT % {"name": definition["name"], "obj_code": definition["obj_code"], "date": date}
    return [("README.txt", about.encode("utf-8")), ("calculated_fields.csv", calc_csv), ("calculated_fields.html", calc_html),
            ("unsupported_fields.csv", fieldmap.unsupported_csv(conn, definition, bom, date)), ("field_mapping.csv", sheet(fieldmap.COLUMNS, mapping, bom)),
            ("crosswalk.csv", sheet(crosswalk.DOWNLOAD_COLUMNS, rows, bom)), ("load_runs.csv", sheet(RUN_COLUMNS, runs, bom)),
            ("load_run_rows.csv", sheet(ROW_COLUMNS, lines, bom)), ("validation_summary.csv", sheet(CHECK_COLUMNS, checks, bom))]


def package(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files:
            info = zipfile.ZipInfo(name, FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)
    return out.getvalue()


def api_package(body):
    with core.db() as conn:
        definition = definitions.get(conn, core.need_int(body, "definition_id", "Definition"))
        if not definition["source_id"]:
            raise AppError("The definition has no source, so there is nothing to package.", 409)
        files = collect(conn, definition, bool(body.get("bom")))
    stem = "deliverables_%s_%s" % (core.safe_stem(definition["name"]), core.stamp())
    return dict(core.write_export(stem + ".zip", package(files)), files=[n for n, _d in files])


POST_ROUTES = {"/api/deliverables": api_package}

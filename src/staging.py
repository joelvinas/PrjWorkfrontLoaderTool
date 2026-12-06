"""The run-time staging table: every source, whatever its format, becomes the same four columns (table_id, record_id, field_id, field_value), one row per field value of a
record. It is a SQLite TEMP table on a private connection, held in memory unless the user chose file-backed staging, and it is dropped when the check or run ends. Row
values never reach the main database. Standard library only.

A text value is stored as it arrived (a nested value is the whole JSON text); a JSON true or false is stored as the integer 1 or 0, so it stays a boolean and not the text
"true". Records are pivoted back in memory, in file order."""
import sqlite3

import core
import datafiles
from core import AppError

DEFAULT_LIMIT = 3_000_000
WARN_AT = 0.8


def field_key_map(columns, fields):
    """Which schema field each data column feeds: {column key: source_uid}. By ID first; otherwise by the field's name, and only when exactly one field has it."""
    uids = {f["source_uid"] for f in fields}
    by_name = {}
    for f in fields:
        by_name.setdefault(f["name"], []).append(f["source_uid"])
    out, taken = {}, set()
    for key, name, _hint in columns:
        if key in uids:
            out[key] = key
            taken.add(key)
    for key, name, _hint in columns:
        if key in out:
            continue
        hits = [u for u in by_name.get(name, []) if u not in taken]
        if len(hits) == 1:
            out[key] = hits[0]
            taken.add(hits[0])
    return out


class Staging(object):
    """with Staging(path, table_id, fields) as s:  s.record_ids, s.records() -> (record_id, {field_id: value})"""

    def __init__(self, path, table_id, fields, label, file_backed=False, limit=DEFAULT_LIMIT):
        self.path, self.table_id, self.fields, self.label = path, table_id, fields, label
        self.file_backed, self.limit = file_backed, limit
        self.record_ids, self.rows, self.warnings, self.unknown_columns = [], 0, [], []
        self.generated = set()                 # record IDs that are only the row position (the file holds no ID)
        self.conn = None

    def __enter__(self):
        try:
            self._load()
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def _load(self):
        data = datafiles.read(self.path)
        self.warnings += data.notes
        table = data.table(self.table_id)
        mapping = field_key_map(table.columns, self.fields)
        self.unknown_columns = [name for key, name, _h in table.columns if key not in mapping]
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("PRAGMA temp_store = %s" % ("FILE" if self.file_backed else "MEMORY"))
        self.conn.execute("CREATE TEMP TABLE staging (table_id TEXT, record_id TEXT, field_id TEXT, field_value)")
        seen, batch = set(), []
        for position, (native, values) in enumerate(table.records, 1):
            record_id = native or str(position)
            if record_id in seen:
                raise AppError("Two records in the file have the same record ID (%s). Record IDs must be unique." % record_id)
            seen.add(record_id)
            if not native:
                self.generated.add(record_id)
            self.record_ids.append(record_id)
            for key, value in values.items():
                if isinstance(value, bool):
                    value = int(value)
                elif value is not None:
                    value = str(value)
                batch.append((self.label, record_id, mapping.get(key, key), value))
            if len(batch) >= 5000:
                self._insert(batch)
        self._insert(batch)
        self.conn.execute("CREATE INDEX temp.idx_staging_record ON staging(record_id, field_id)")
        self.conn.execute("CREATE INDEX temp.idx_staging_field ON staging(field_id)")
        if self.rows >= self.limit * WARN_AT:
            self.warnings.append("The file stages %s values, close to the limit of %s. Beyond it, staging must be file-backed, which briefly puts values on disk (Setup page)." % (f"{self.rows:,}", f"{self.limit:,}"))

    def _insert(self, batch):
        if not batch:
            return
        self.rows += len(batch)
        if self.rows > self.limit and not self.file_backed:
            raise AppError("The file needs more than %s staged values, the limit for staging in memory. To go past it, turn on file-backed staging on the Setup page; "
                           "that briefly puts values on disk." % f"{self.limit:,}")
        self.conn.executemany("INSERT INTO staging VALUES (?,?,?,?)", batch)
        del batch[:]

    def records(self):
        """(record_id, {field_id: value}) in file order, a boolean as bool."""
        cur = self.conn.execute("SELECT record_id, field_id, field_value FROM staging ORDER BY rowid")
        row = cur.fetchone()
        for record_id in self.record_ids:
            values = {}
            while row is not None and row[0] == record_id:
                values[row[1]] = bool(row[2]) if isinstance(row[2], int) else row[2]
                row = cur.fetchone()
            yield record_id, values

    def close(self):
        if self.conn is not None:
            try:
                self.conn.execute("DROP TABLE IF EXISTS temp.staging")
            finally:
                self.conn.close()
                self.conn = None


def settings():
    """(file_backed, limit) from the database."""
    with core.db() as conn:
        limit = core.get_meta(conn, "staging_row_limit")
        return core.get_meta(conn, "staging_file_backed") == "1", int(limit) if (limit or "").isdigit() else DEFAULT_LIMIT

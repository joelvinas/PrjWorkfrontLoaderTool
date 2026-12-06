"""Reading a source data file (CSV or JSON, flat or nested) exactly as it is. Nothing is converted, flattened or reshaped here. Standard library only.

    read(path) -> DataFile: tables [DataTable]. A DataTable has columns [(key, name, hint)] in file order and records [(native record ID or None, {key: value})].

A value is: str (a CSV cell or a JSON string; a JSON number keeps its exact digits as text), bool (a JSON true or false), or Nested (the text of a whole JSON object
or array, exactly as it arrived). A JSON null or a missing key is absent from the record.

CSV files include the layout the migrator tool's "Extract to CSV" converter writes (facts rows, a field_id row, a data_type row, then the header): it is recognised and the
field IDs and record IDs are taken from it."""
import csv
import io
import json
import os

from core import AppError

MAX_FILE_BYTES = 600 * 1024 * 1024
JSON_WS = " \t\r\n"


class Nested(str):
    """The verbatim text of a nested JSON value."""


class DataTable(object):
    def __init__(self, table_id, name):
        self.table_id, self.name = table_id, name
        self.columns, self.records = [], []
        self._seen = {}

    def column(self, key, name=None, hint=""):
        if key not in self._seen:
            self._seen[key] = True
            self.columns.append((key, name if name is not None else key, hint))


class DataFile(object):
    def __init__(self, kind, tables, notes=()):
        self.kind, self.tables, self.notes = kind, tables, list(notes)

    def table(self, table_id=None):
        """The table asked for (by ID or name), or the only one."""
        if table_id:
            for t in self.tables:
                if t.table_id == table_id:
                    return t
            for t in self.tables:
                if t.name == table_id:
                    return t
        if len(self.tables) == 1:
            return self.tables[0]
        if table_id:
            raise AppError("The data file holds no table %s." % table_id)
        raise AppError("The data file holds %d tables. Choose which one to read." % len(self.tables))


def kind_of(path):
    ext = os.path.splitext(path)[1].lower()
    if ext not in (".csv", ".json"):
        raise AppError("Choose a .csv or .json file.")
    return ext[1:]


def read_text(path):
    """(text, note). UTF-8 with or without a byte order mark. A CSV that is not UTF-8 is read as Windows-1252, and the note says so."""
    if not os.path.isfile(path):
        raise AppError("The file is missing: %s" % path, 404)
    if os.path.getsize(path) > MAX_FILE_BYTES:
        raise AppError("The file is larger than the tool reads (%d MB)." % (MAX_FILE_BYTES // 1048576))
    with open(path, "rb") as f:
        raw = f.read()
    try:
        return raw.decode("utf-8-sig"), ""
    except UnicodeDecodeError:
        if kind_of(path) != "csv":
            raise AppError("The file is not UTF-8 text.")
    try:
        return raw.decode("cp1252"), "The file is not UTF-8; it was read as Windows-1252. Check that non-English characters look right."
    except UnicodeDecodeError:
        raise AppError("The file is neither UTF-8 nor Windows-1252 text. Save it as UTF-8 and choose it again.")


# --------------------------------------------------------------------------
# CSV
# --------------------------------------------------------------------------
def _csv_lines(text):
    csv.field_size_limit(64 * 1024 * 1024)
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        for line in reader:
            yield reader.line_num, line
    except csv.Error:
        raise AppError("The CSV could not be read: a quoted value is broken near line %d." % reader.line_num)


def _extract_layout(lines):
    """Index of the field_id row when this is the migrator converter's layout, else None."""
    if not lines or not lines[0][1] or lines[0][1][0] != "format":
        return None
    for i, (_n, line) in enumerate(lines[:16]):
        if i + 2 < len(lines) and line[:2] == ["field_id", ""] and lines[i + 1][1][:1] == ["data_type"] and lines[i + 2][1][:2] == ["record_id", "createdTime"]:
            return i
    return None


def read_csv_file(path, text):
    lines = list(_csv_lines(text))
    stem = os.path.splitext(os.path.basename(path))[0]
    at = _extract_layout(lines)
    if at is not None:
        facts = {line[0]: (line[1] if len(line) > 1 else "") for _n, line in lines[:at] if line}
        ids, types, names = lines[at][1], lines[at + 1][1], lines[at + 2][1]
        t = DataTable(facts.get("table_id") or stem, facts.get("table_name") or stem)
        for i in range(2, len(ids)):
            t.column(ids[i], names[i] if i < len(names) else ids[i], types[i] if i < len(types) else "")
        for number, line in lines[at + 3:]:
            if not line:
                continue
            if len(line) > len(ids):
                raise AppError("Line %d has more cells than the file has columns." % number)
            t.records.append((line[0] or None, {ids[i]: line[i] for i in range(2, len(line))}))
        return DataFile("csv", [t])
    while lines and not any(c.strip() for c in lines[0][1]):
        lines.pop(0)
    if not lines:
        raise AppError("The CSV file is empty.")
    header = lines[0][1]
    blank = [i + 1 for i, h in enumerate(header) if not h.strip()]
    if blank:
        raise AppError("Column %d of the header row has no name. Every column needs a name." % blank[0])
    twice = sorted({h for h in header if header.count(h) > 1})
    if twice:
        raise AppError("Two columns are named %s. Column names must be different, because they identify the fields." % twice[0])
    t = DataTable(stem, stem)
    for h in header:
        t.column(h)
    for number, line in lines[1:]:
        if not line:                              # a completely empty line holds no record
            continue
        if len(line) > len(header):
            raise AppError("Line %d has more cells than the header has columns." % number)
        t.records.append((None, {header[i]: line[i] for i in range(len(line))}))
    return DataFile("csv", [t])


# --------------------------------------------------------------------------
# JSON, keeping the exact text of every nested value
# --------------------------------------------------------------------------
_decoder = json.JSONDecoder()


def _skip(s, i):
    while i < len(s) and s[i] in JSON_WS:
        i += 1
    return i


def _end(s, i):
    return _decoder.raw_decode(s, i)[1]


def items(s, i):
    """([(start, end)] of each element, end of the array) for the array starting at s[i]."""
    out, i = [], _skip(s, i + 1)
    if s[i:i + 1] == "]":
        return out, i + 1
    while True:
        j = _end(s, i)
        out.append((i, j))
        i = _skip(s, j)
        if s[i:i + 1] == "]":
            return out, i + 1
        if s[i:i + 1] != ",":
            raise ValueError("expected a comma at character %d" % i)
        i = _skip(s, i + 1)


def members(s, i):
    """([(key, start, end)] of each member, end of the object) for the object starting at s[i]. A key that appears twice is refused: one value would be lost."""
    out, seen, i = [], set(), _skip(s, i + 1)
    if s[i:i + 1] == "}":
        return out, i + 1
    while True:
        if s[i:i + 1] != '"':
            raise ValueError("expected a name at character %d" % i)
        key, j = _decoder.raw_decode(s, i)
        j = _skip(s, j)
        if s[j:j + 1] != ":":
            raise ValueError("expected a colon at character %d" % j)
        j = _skip(s, j + 1)
        k = _end(s, j)
        if key in seen:
            raise AppError("The JSON names %s twice in one object, so one of its values would be lost. Fix the file." % key)
        seen.add(key)
        out.append((key, j, k))
        i = _skip(s, k)
        if s[i:i + 1] == "}":
            return out, i + 1
        if s[i:i + 1] != ",":
            raise ValueError("expected a comma at character %d" % i)
        i = _skip(s, i + 1)


def value_at(s, i, j):
    c = s[i]
    if c == '"':
        return _decoder.raw_decode(s, i)[0]
    if c in "{[":
        return Nested(s[i:j])
    if c == "t":
        return True
    if c == "f":
        return False
    if c == "n":
        return None
    return s[i:j]                                  # a number: its exact digits


def _text_of(s, span):
    if span is None:
        return ""
    v = value_at(s, span[0], span[1])
    return v if isinstance(v, str) and not isinstance(v, Nested) else ""


def _record(s, i, table, number):
    if s[i] != "{":
        raise AppError("Record %d is not a JSON object." % number)
    parts = members(s, i)[0]
    names = {k for k, _a, _b in parts}
    by = {k: (a, b) for k, a, b in parts}
    airtable = "fields" in names and names <= {"id", "createdTime", "fields", "commentCount"} and s[by["fields"][0]] == "{"
    native = None
    if airtable:
        native = _text_of(s, by.get("id")) or None
        parts = members(s, by["fields"][0])[0]
    values = {}
    for key, a, b in parts:
        table.column(key)
        v = value_at(s, a, b)
        if v is not None:
            values[key] = v
    table.records.append((native, values))


def _records(s, i, table):
    if s[i] != "[":
        raise AppError("The records must be a JSON list.")
    for number, (a, _b) in enumerate(items(s, i)[0], 1):
        _record(s, a, table, number)


def _table(s, parts, stem):
    by = {k: (a, b) for k, a, b in parts}
    table_id = _text_of(s, by.get("table_id")) or _text_of(s, by.get("id"))
    name = _text_of(s, by.get("table_name")) or _text_of(s, by.get("name"))
    t = DataTable(table_id or name or stem, name or table_id or stem)
    if "fields" in by and s[by["fields"][0]] == "[":                         # the migrator's extract: a fields list names the columns
        for f in json.loads(s[by["fields"][0]:by["fields"][1]]):
            if isinstance(f, dict) and isinstance(f.get("field_id"), str):
                t.column(f["field_id"], str(f.get("field_name") or f["field_id"]), str(f.get("data_type") or ""))
    _records(s, by["records"][0], t)
    return t


LAYOUTS = ('a list of records, an object with a "records" list, or an object with a "tables" list whose tables each have "records"')


def read_json_file(path, text):
    stem = os.path.splitext(os.path.basename(path))[0]
    try:
        i = _skip(text, 0)
        if i >= len(text):
            raise AppError("The JSON file is empty.")
        if text[i] == "[":
            t = DataTable(stem, stem)
            end = i
            spans, end = items(text, i)
            for number, (a, _b) in enumerate(spans, 1):
                _record(text, a, t, number)
            tables = [t]
        elif text[i] == "{":
            parts, end = members(text, i)
            by = {k: (a, b) for k, a, b in parts}
            if "tables" in by and text[by["tables"][0]] == "[":
                tables = []
                for a, _b in items(text, by["tables"][0])[0]:
                    sub = members(text, a)[0]
                    if "records" not in {k for k, _x, _y in sub}:
                        raise AppError("A table in the file has no records list.")
                    tables.append(_table(text, sub, stem))
            elif "records" in by:
                tables = [_table(text, parts, stem)]
            else:
                raise AppError("The JSON is not a layout the tool reads. Expected %s." % LAYOUTS)
        else:
            raise AppError("The JSON is not a layout the tool reads. Expected %s." % LAYOUTS)
        if _skip(text, end) != len(text):
            raise ValueError("extra text after the end")
    except (ValueError, IndexError, RecursionError) as e:
        where = getattr(e, "pos", None)
        raise AppError("The file is not valid JSON%s." % (" (near character %d)" % where if where is not None else ""))
    return DataFile("json", tables)


def read(path):
    kind = kind_of(path)
    text, note = read_text(path)
    out = read_csv_file(path, text) if kind == "csv" else read_json_file(path, text)
    if note:
        out.notes.append(note)
    return out

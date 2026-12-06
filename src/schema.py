"""The source schema: the tool's generic types, the fixed field-class table, and the three ways to get a schema (inferred from the data, a schema file, an Airtable
Metadata API response). Metadata only, never record values. Standard library only.

A schema field is a dict with: source_uid, name, type, field_class, source_type_raw, source_expression, referenced (list of uids), lookup_link_field, lookup_table,
lookup_field, rollup_function, unsupported_reason, type_rule."""
import json
import re

import calclex
import core
import datafiles
from core import AppError

VALUE_TYPES = ("text", "long_text", "number", "boolean", "date", "datetime", "select", "multiselect", "created_time", "last_modified", "autonumber", "collaborator", "unknown")
UNSUPPORTED = {
    "lookup": "Value comes from another table (lookup).",
    "rollup": "Value is rolled up from another table.",
    "linked": "A link to records in another table.",
    "count": "Computed from linked records.",
    "button": "A button holds no value.",
    "attachment": "Files cannot be loaded as values.",
}
TYPES = VALUE_TYPES + ("calculated",) + tuple(UNSUPPORTED)
CLASSES = ("value", "calculated", "unsupported")
TYPE_WORDS = {"text": "Text", "long_text": "Long text", "number": "Number", "boolean": "Boolean", "date": "Date", "datetime": "Date and time", "select": "Single choice",
              "multiselect": "Multiple choice", "created_time": "Created time", "last_modified": "Last modified time", "autonumber": "Autonumber",
              "collaborator": "Collaborator", "unknown": "Unknown", "calculated": "Calculated", "lookup": "Lookup", "rollup": "Rollup", "linked": "Linked record",
              "count": "Count", "button": "Button", "attachment": "Attachment", "derived": "Derived (text)", "source_key": "Source key"}

# Airtable type name -> generic type. PROVISIONAL names until confirmed against a real Metadata API response. A name not listed becomes 'unknown' (a value field).
AIRTABLE_TYPES = {
    "singleLineText": "text", "email": "text", "url": "text", "phoneNumber": "text", "barcode": "text", "aiText": "text",
    "multilineText": "long_text", "richText": "long_text",
    "number": "number", "currency": "number", "percent": "number", "duration": "number", "rating": "number",
    "checkbox": "boolean", "date": "date", "dateTime": "datetime",
    "singleSelect": "select", "externalSyncSource": "select", "multipleSelects": "multiselect",
    "formula": "calculated", "rollup": "rollup", "multipleLookupValues": "lookup", "lookup": "lookup", "multipleRecordLinks": "linked", "count": "count",
    "button": "button", "multipleAttachments": "attachment",
    "createdTime": "created_time", "lastModifiedTime": "last_modified", "autoNumber": "autonumber",
    "singleCollaborator": "collaborator", "multipleCollaborators": "collaborator", "createdBy": "collaborator", "lastModifiedBy": "collaborator",
}


def class_for(type_):
    if type_ == "calculated":
        return "calculated"
    return "unsupported" if type_ in UNSUPPORTED else "value"


def field(uid, name, type_, **extra):
    out = {"source_uid": uid, "name": name, "type": type_, "field_class": class_for(type_), "source_type_raw": None, "source_expression": None, "referenced": [],
           "lookup_link_field": None, "lookup_table": None, "lookup_field": None, "rollup_function": None, "unsupported_reason": UNSUPPORTED.get(type_), "type_rule": None}
    out.update(extra)
    return out


def referenced_uids(expression, fields):
    """The source_uids a formula reads: {fldXXX} references, and {Name} references that match exactly one field's name. [] when the text cannot be read."""
    try:
        tokens = calclex.lex(expression or "")
    except calclex.LexError:
        return []
    by_name = {}
    for f in fields:
        by_name.setdefault(f["name"], []).append(f["source_uid"])
    uids = {f["source_uid"] for f in fields}
    out = set()
    for t in tokens:
        if t.kind != calclex.FIELD:
            continue
        if t.value in uids or t.ref_kind == "id":
            out.add(t.value)
        elif len(by_name.get(t.value, [])) == 1:
            out.add(by_name[t.value][0])
        else:
            out.add(t.value)
    return sorted(out)


def lookup_words(f):
    """What the schema states a lookup, rollup, link or count refers to. Nothing is inferred or searched for."""
    t = f.get("type")
    if t in ("lookup", "rollup"):
        if not (f.get("lookup_table") and f.get("lookup_field")):
            return "Not stated in the schema; not mappable"
        words = ""
        if f.get("lookup_link_field"):
            words = "via %s: " % f["lookup_link_field"]
        words += "table %s, field %s" % (f["lookup_table"], f["lookup_field"])
        if t == "rollup":
            words += "; function: %s" % (f.get("rollup_function") or "not stated in the schema")
        return words
    if t == "linked":
        return "links to table %s" % f["lookup_table"] if f.get("lookup_table") else "Not stated in the schema; not mappable"
    if t == "count":
        return "counts the records linked by %s" % f["lookup_link_field"] if f.get("lookup_link_field") else "Not stated in the schema; not mappable"
    return ""


# --------------------------------------------------------------------------
# Route 1: inferred from the data
# --------------------------------------------------------------------------
NUMBER_RE = re.compile(r"^-?(0|[1-9]\d*)(\.\d+)?([eE][+-]?\d+)?$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d\d-\d\d$")
ISO_TIME_RE = re.compile(r"^\d{4}-\d\d-\d\d[T ]\d\d:\d\d(:\d\d(\.\d+)?)?(Z|[+-]\d\d:?\d\d)?$")


def infer_type(values):
    """(type, rule) from the non-blank values of one column, by fixed rules in a fixed order."""
    present = [v for v in values if isinstance(v, bool) or (isinstance(v, str) and v.strip())]
    if not present:
        return "unknown", "The column has no non-blank value: set the type."
    if any(isinstance(v, datafiles.Nested) for v in present):
        return "unknown", "The column holds nested JSON: set the type."
    if all(isinstance(v, bool) or v.strip().casefold() in ("true", "false") for v in present):
        return "boolean", "Every non-blank value is true or false."
    if any(isinstance(v, bool) for v in present):
        return "text", "Mixed values: text."
    if all(NUMBER_RE.match(v) for v in present):
        return "number", "Every non-blank value is a number."
    if all(ISO_DATE_RE.match(v) for v in present):
        return "date", "Every non-blank value is an ISO 8601 date."
    if all(ISO_DATE_RE.match(v) or ISO_TIME_RE.match(v) for v in present):
        return "datetime", "Every non-blank value is an ISO 8601 date or date-time."
    return "text", "No narrower rule fits every value: text."


def infer(table):
    out = []
    for key, name, hint in table.columns:
        type_, rule = infer_type([values[key] for _id, values in table.records if key in values])
        out.append(field(key, name, type_, type_rule=rule, source_type_raw=hint or None))
    if not out:
        raise AppError("The data file has no fields to infer a schema from.")
    return out


# --------------------------------------------------------------------------
# Route 2: a schema file
# --------------------------------------------------------------------------
def parse_schema_file(path):
    text, _note = datafiles.read_text(path)
    if datafiles.kind_of(path) == "csv":
        _header, raw = core.read_csv_dicts(text)
    else:
        try:
            doc = json.loads(text)
        except ValueError:
            raise AppError("The schema file is not valid JSON.")
        raw = doc.get("fields") if isinstance(doc, dict) else doc
        if not isinstance(raw, list) or not all(isinstance(r, dict) for r in raw):
            raise AppError('A JSON schema file is a list of fields, or an object with a "fields" list.')
    out, seen, problems = [], set(), []
    for n, r in enumerate(raw, 1):
        text_of = lambda k: str(r.get(k) or "").strip()
        uid, name, type_ = text_of("source_uid"), str(r.get("name") or ""), text_of("type").lower().replace(" ", "_")
        uid = uid or name
        if not uid or not name.strip():
            problems.append("row %d: a source_uid and a name are needed" % n)
        elif uid in seen:
            problems.append("row %d: the source_uid %s appears twice" % (n, uid))
        elif type_ not in TYPES:
            problems.append("row %d: the type %r is not one of: %s" % (n, type_, ", ".join(TYPES)))
        else:
            seen.add(uid)
            expression = str(r.get("expression") or "")
            out.append(field(uid, name, type_, source_type_raw=type_, source_expression=expression if type_ == "calculated" and expression.strip() else None,
                             lookup_table=text_of("lookup_table") or None, lookup_field=text_of("lookup_field") or None,
                             lookup_link_field=text_of("lookup_link_field") or None, rollup_function=text_of("rollup_function") or None, type_rule="From the schema file."))
    if problems:
        raise AppError("The schema file has problems, so nothing was loaded: " + "; ".join(problems[:10]) + ("" if len(problems) <= 10 else "; and %d more" % (len(problems) - 10)))
    if not out:
        raise AppError("The schema file lists no fields.")
    for f in out:
        if f["source_expression"]:
            f["referenced"] = referenced_uids(f["source_expression"], out)
    return out


# --------------------------------------------------------------------------
# Route 3: an Airtable Metadata API response (the tables and fields of a base)
# --------------------------------------------------------------------------
def parse_airtable(text):
    try:
        doc = json.loads(text)
    except (ValueError, RecursionError):
        raise AppError("That is not valid JSON. Paste or choose the Airtable Metadata API response for the tables of a base.")
    tables = doc.get("tables") if isinstance(doc, dict) else None
    if not isinstance(tables, list) or not tables or not all(isinstance(x, dict) and isinstance(x.get("fields"), list) and x.get("id") for x in tables):
        raise AppError('That JSON is not an Airtable schema: it needs a "tables" list, and each table an id and a "fields" list.')
    return tables


def airtable_table_list(tables):
    return [{"table_id": x["id"], "name": str(x.get("name") or x["id"]), "field_count": len(x["fields"])} for x in tables]


def _named(name, id_):
    if not id_:
        return None
    return "%s (%s)" % (name, id_) if name else id_


def airtable_fields(tables, table_id):
    chosen = next((x for x in tables if x["id"] == table_id), None)
    if chosen is None:
        raise AppError("The schema holds no table %s." % table_id)
    table_names = {x["id"]: x.get("name") for x in tables}
    all_fields = {f.get("id"): f for x in tables for f in x["fields"] if isinstance(f, dict)}
    own = {f.get("id"): f for f in chosen["fields"] if isinstance(f, dict)}
    out = []
    for f in chosen["fields"]:
        if not isinstance(f, dict) or not f.get("id"):
            raise AppError("A field in the schema has no id.")
        raw = str(f.get("type") or "")
        type_ = AIRTABLE_TYPES.get(raw, "unknown")
        options = f.get("options") if isinstance(f.get("options"), dict) else {}
        item = field(f["id"], str(f.get("name") or f["id"]), type_, source_type_raw=raw, type_rule="Airtable type %s." % (raw or "(none)"))
        if type_ == "calculated":
            formula = options.get("formula")
            item["source_expression"] = formula if isinstance(formula, str) and formula.strip() else None
            refs = options.get("referencedFieldIds")
            item["referenced"] = sorted(set(refs)) if isinstance(refs, list) else []
        if type_ in ("lookup", "rollup", "count"):
            link_id = options.get("recordLinkFieldId")
            link = own.get(link_id) or {}
            item["lookup_link_field"] = _named(link.get("name"), link_id)
            target_table = (link.get("options") or {}).get("linkedTableId")
            item["lookup_table"] = _named(table_names.get(target_table), target_table)
            target = options.get("fieldIdInLinkedTable")
            item["lookup_field"] = _named((all_fields.get(target) or {}).get("name"), target)
            if type_ == "rollup":
                function = options.get("formula") or options.get("aggregation") or options.get("rollupFunction")
                item["rollup_function"] = function if isinstance(function, str) else None
        if type_ == "linked":
            target_table = options.get("linkedTableId")
            item["lookup_table"] = _named(table_names.get(target_table), target_table)
        out.append(item)
    return out

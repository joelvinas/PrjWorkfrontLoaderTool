"""The target fields of a load definition (native fields, then each form's custom fields in the definition's sequence) and the fixed table of which source types can
sensibly go into which kind of target. Metadata only. Standard library only."""
import definitions
import refdata

SELECT_CLASSES = ("select", "multi")
CLASS_WORDS = {"text": "text", "long_text": "long text", "number": "number", "boolean": "boolean", "date": "date", "datetime": "date and time",
               "select": "single choice", "multi": "multiple choice", "other": "unrecognized type"}

# Source type -> the target classes it goes into without a warning. An early hint from the types alone; the real check is validation against the data.
COMPATIBLE = {
    "text": ("text", "long_text", "select", "multi"),
    "long_text": ("text", "long_text"),
    "number": ("number", "text", "long_text"),
    "autonumber": ("number", "text", "long_text"),
    "boolean": ("boolean", "select", "text"),
    "date": ("date", "datetime", "text"),
    "datetime": ("date", "datetime", "text"),
    "created_time": ("date", "datetime", "text"),
    "last_modified": ("date", "datetime", "text"),
    "select": ("select", "multi", "text", "long_text"),
    "multiselect": ("multi", "text", "long_text"),
    "collaborator": ("text", "long_text"),
    "derived": ("text", "long_text"),
    "source_key": ("text", "long_text"),
}


def target_class(data_type, display_type):
    """The kind of value a target takes, from its Workfront display type first and its data type second."""
    data, display = (data_type or "").upper(), (display_type or "").upper()
    if display in ("SLCT", "RDIO"):
        return "select"
    if display in ("MULT", "CHCK"):
        return "multi"
    if "BOOL" in (data, display):
        return "boolean"
    if data == "DTTM" or display == "DTTM":
        return "datetime"
    if data == "DATE" or display in ("DATE", "CALN"):
        return "date"
    if data in ("NMBR", "CURC", "INT"):
        return "number"
    if display == "TXTA":
        return "long_text"
    if data == "TEXT" or display == "TEXT":
        return "text"
    return "other"


def compatible(source_type, klass):
    """True when the pairing needs no warning. A source type the table does not list (unknown, calculated) is never warned about."""
    allowed = COMPATIBLE.get(source_type)
    return allowed is None or klass in allowed


def native_target(f):
    return {"kind": "native", "ref": f["field_name"], "name": f["field_name"], "label": f["label"], "data_type": f["data_type"], "display_type": f["display_type"],
            "class": target_class(f["data_type"], f["display_type"]), "group": "Native fields", "category_id": None, "required": bool(f["required"]),
            "required_native": bool(f["required"]), "max_length": f["max_length"], "calc": "", "calc_words": None, "expression": None}


def custom_target(f):
    calc = refdata.calc_class(f)
    return {"kind": "custom", "ref": f["parameter_id"], "name": f["name"], "label": f["label"], "data_type": f["data_type"], "display_type": f["display_type"],
            "class": target_class(f["data_type"], f["display_type"]), "group": f["form_name"], "category_id": f["category_id"], "required": bool(f["required"]),
            "required_native": False, "max_length": None, "calc": calc, "calc_words": refdata.CALC_WORDS.get(calc), "expression": f["custom_expression"]}


def of_definition(conn, definition):
    """Every target of the definition, native first, then custom grouped by form in sequence. Each custom field appears once."""
    natives = [native_target(f) for f in refdata.native_fields(conn, definition["obj_code"])]
    return natives + [custom_target(f) for f in definitions.custom_fields(conn, definition["definition_id"])]

"""Derived source fields: CONCAT, the only helper. A derived field is an ordered list of parts (a source field or a fixed text), a separator and a choice for empty
values. It is evaluated per record in memory; the built value is never stored. Standard library only."""
import json

from core import AppError

PREFIX = "derived:"
EMPTY_CHOICES = ("skip", "keep")
MAX_PARTS = 50


def check(expression, loadable_uids):
    """The expression in its one stored shape, or AppError saying what is wrong with it."""
    if not isinstance(expression, dict):
        raise AppError("A derived field needs a list of parts.")
    parts = expression.get("parts")
    if not isinstance(parts, list) or not parts:
        raise AppError("A derived field needs at least one part.")
    if len(parts) > MAX_PARTS:
        raise AppError("A derived field takes at most %d parts." % MAX_PARTS)
    out = []
    for part in parts:
        if isinstance(part, dict) and set(part) == {"field"}:
            if part["field"] not in loadable_uids:
                raise AppError("A part names a source field that does not exist or is not supported: %s." % part["field"])
            out.append({"field": part["field"]})
        elif isinstance(part, dict) and set(part) == {"text"} and isinstance(part["text"], str) and part["text"] != "":
            out.append({"text": part["text"]})
        else:
            raise AppError("Each part is either a source field or a fixed text that is not empty.")
    separator = expression.get("separator", "")
    empty = expression.get("empty", "skip")
    if not isinstance(separator, str) or empty not in EMPTY_CHOICES:
        raise AppError("A derived field needs a separator (which may be empty) and a choice for empty values.")
    return {"parts": out, "separator": separator, "empty": empty}


def to_text(expression):
    """The one text form of an expression, used in the mapping download and read back by an upload."""
    return json.dumps(expression, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def from_text(text, loadable_uids):
    try:
        doc = json.loads(text or "")
    except ValueError:
        raise AppError("The expression of a derived field cannot be read. Use the text from a mapping download.")
    return check(doc, loadable_uids)


def words(expression, names):
    """A reading aid: {Client} - {Year}."""
    shown = ["{%s}" % names.get(p["field"], p["field"]) if "field" in p else p["text"] for p in expression["parts"]]
    return expression["separator"].join(shown)


def part_text(value):
    """A source value as text, unchanged: a JSON boolean reads true or false, a missing value is empty."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def evaluate(expression, values):
    """The built text for one record, or None when every part is empty or only fixed text and separators would remain from empty fields."""
    pieces, any_field, any_value = [], False, False
    for part in expression["parts"]:
        if "text" in part:
            pieces.append(part["text"])
            continue
        any_field = True
        text = part_text(values.get(part["field"]))
        blank = not text.strip()
        any_value = any_value or not blank
        if blank and expression["empty"] == "skip":
            continue
        pieces.append(text)
    if any_field and not any_value:
        return None                      # nothing from the record: no data, not a string of separators
    return expression["separator"].join(pieces)

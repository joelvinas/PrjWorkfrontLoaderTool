"""The converters: fixed, deterministic rules that turn one source value into the form a target takes, or say why it cannot be done. Nothing here rounds, truncates,
guesses, or reads the machine's locale, clock or time zone. Pure functions: no database, no network. Standard library only."""
import datetime
import decimal
import json
import re

# Whitespace removed from the start and end only: space, tab, line breaks, vertical tab, form feed and the non-breaking space.
TRIM_CHARS = " \t\r\n\x0b\x0c" + chr(0xA0)
BOOLEAN_PAIRS = (("Yes", "No"), ("True", "False"), ("Y", "N"))
CURRENCY = ("$", chr(0x20AC), chr(0xA3), chr(0xA5), chr(0x20B9))      # dollar, euro, pound, yen, rupee
DEFAULTS = {"delimiter": ",", "decimal_separator": ".", "percent_as_fraction": False, "true_words": ["true", "yes", "y", "1", "t", "checked"],
            "false_words": ["false", "no", "n", "0", "f", "unchecked"], "blank_as_false": False, "date_format": "", "date_confirmed": False,
            "date_system": "1900", "pivot_year": 70, "time_zone": "+00:00"}

ISSUE_WORDS = {
    "too_long": "text over the maximum length", "not_number": "not a number", "not_boolean": "not a boolean value", "not_date": "not a date in the chosen format",
    "confirm_date_format": "confirm the date format", "choose_boolean_options": "choose the options for true and false", "multiple_values": "several values for a single choice",
    "unresolved_option": "unresolved option value", "ambiguous_option": "ambiguous option", "stored_option_gone": "stored mapping points to an option that no longer exists",
    "not_plain_value": "a list item that is not a plain value", "options_missing": "the field's options are not on disk", "required_missing": "required value missing",
    "no_source_key": "the record has no value in the key column", "duplicate_source_key": "the same key is used by more than one record",
    "target_missing": "the target no longer exists", "target_type_changed": "the target's type changed and is not yet approved",
}
UNRESOLVED_WORDS = {"no_match": "no option matches", "ambiguous": "more than one option fits and none matches exactly", "case_only": "differs from an option only in case (Case-sensitive is ticked)",
                    "missing_option": "its stored mapping points to an option that no longer exists", "conflict_stored": "two stored mappings now cover this value with different options"}
WARNING_WORDS = {"case_change": "case changes", "no_converter": "no converter yet: the raw value is passed through", "bypassed": "required on form: bypassed"}


def trim(text):
    return text.strip(TRIM_CHARS)


def is_blank(value):
    """No data: nothing, or only whitespace, or an empty list."""
    if value is None:
        return True
    if isinstance(value, bool):
        return False
    return trim(value) == "" or trim(value) == "[]"


def as_text(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def norm_key(value, case_sensitive):
    """The key a value is grouped and stored under: trimmed, and case folded unless the field is case-sensitive."""
    text = trim(value)
    return text if case_sensitive else text.casefold()


def json_list(value):
    """The elements of a value that is a JSON array (numbers kept as written), or None when it is not one."""
    if not isinstance(value, str) or not trim(value).startswith("["):
        return None
    try:
        doc = json.loads(value, parse_float=str, parse_int=str)
    except (ValueError, RecursionError):
        return None
    return doc if isinstance(doc, list) else None


def split_multi(value, delimiter):
    """(pieces, bad): a JSON array is taken element by element; other text is split on the delimiter, each piece trimmed and empty pieces dropped."""
    items = json_list(value) if not isinstance(value, bool) else None
    if items is None:
        text = as_text(value)
        return [p for p in (trim(x) for x in text.split(delimiter or ",")) if p], 0
    out, bad = [], 0
    for item in items:
        if item is None:
            continue
        if isinstance(item, bool):
            out.append(as_text(item))
        elif isinstance(item, str):
            if trim(item):
                out.append(item)
        else:
            bad += 1
    return out, bad


# --------------------------------------------------------------------------
# Options
# --------------------------------------------------------------------------
def match_option(value, options, case_sensitive=False, stored=None):
    """(option or None, how). how: 'mapped', 'exact', 'trim', 'case' with an option; 'missing_option', 'conflict_stored', 'ambiguous', 'case_only', 'no_match' without.
    stored: {norm_key: set of option IDs} from the user's option mappings (rule 0, which comes first)."""
    chosen = (stored or {}).get(norm_key(value, case_sensitive))
    if chosen:
        if len(chosen) > 1:
            return None, "conflict_stored"
        option_id = next(iter(chosen))
        hit = next((o for o in options if o["option_id"] == option_id), None)
        return (hit, "mapped") if hit else (None, "missing_option")
    exact = [o for o in options if o["name"] == value]
    if len(exact) == 1:
        return exact[0], "exact"
    if len(exact) > 1:
        return None, "ambiguous"
    trimmed = [o for o in options if trim(o["name"]) == trim(value)]
    if len(trimmed) == 1:
        return trimmed[0], "trim"
    if len(trimmed) > 1:
        return None, "ambiguous"
    folded = [o for o in options if trim(o["name"]).casefold() == trim(value).casefold()]
    if len(folded) > 1:
        return None, "ambiguous"
    if folded:
        return (None, "case_only") if case_sensitive else (folded[0], "case")
    return None, "no_match"


def boolean_pair(options, true_id=None, false_id=None):
    """(true option, false option, how) for a boolean source going into a drop-down, or None when the user has to choose. An explicit choice overrides the pairs."""
    by_id = {o["option_id"]: o for o in options}
    if true_id or false_id:
        if true_id in by_id and false_id in by_id and true_id != false_id:
            return by_id[true_id], by_id[false_id], "chosen by you"
        return None
    found = []
    for yes, no in BOOLEAN_PAIRS:
        a = [o for o in options if trim(o["name"]).casefold() == yes.casefold()]
        b = [o for o in options if trim(o["name"]).casefold() == no.casefold()]
        if len(a) == 1 and len(b) == 1:
            found.append((a[0], b[0], "the %s / %s pair" % (yes, no)))
    return found[0] if len(found) == 1 else None


# --------------------------------------------------------------------------
# Booleans and numbers
# --------------------------------------------------------------------------
def parse_boolean(value, settings=DEFAULTS):
    """True, False, or None when it is neither."""
    if isinstance(value, bool):
        return value
    word = trim(value).casefold()
    if word in [w.casefold() for w in settings["true_words"]]:
        return True
    if word in [w.casefold() for w in settings["false_words"]]:
        return False
    return None


def parse_number(value, settings=DEFAULTS):
    """The number as a digit text with a period, never rounded, or None when the value is not a number."""
    if isinstance(value, bool):
        return None
    text = trim(value)
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, trim(text[1:-1])
    if text[:1] in ("-", "+"):
        if negative:
            return None
        negative, text = text[0] == "-", trim(text[1:])
    percent = text.endswith("%")
    if percent:
        text = trim(text[:-1])
    symbols = 0
    if text[:1] in CURRENCY:
        symbols, text = 1, trim(text[1:])
    elif text[-1:] in CURRENCY:
        symbols, text = 1, trim(text[:-1])
    if symbols and percent:
        return None
    if symbols and not negative and text[:1] == "-":
        negative, text = True, trim(text[1:])
    point = settings["decimal_separator"]
    group = "," if point == "." else "."
    exponent = ""
    m = re.match(r"^(.*?)([eE][+-]?\d{1,3})$", text)
    if m:
        text, exponent = m.group(1), m.group(2)
    pattern = r"^(\d{1,3}(?:%s\d{3})+|\d+)?(?:%s(\d+))?$" % (re.escape(group), re.escape(point))
    m = re.match(pattern, text)
    if not m or not (m.group(1) or m.group(2)):
        return None
    digits = (m.group(1) or "0").replace(group, "")
    out = digits + ("." + m.group(2) if m.group(2) else "")
    if exponent or (percent and settings["percent_as_fraction"]):
        context = decimal.Context(prec=1000, traps=[decimal.Inexact, decimal.InvalidOperation, decimal.Overflow])
        try:
            number = context.create_decimal(out + exponent)
            if percent and settings["percent_as_fraction"]:
                number = context.scaleb(number, -2)
        except decimal.DecimalException:
            return None
        if abs(number.adjusted()) > 400:
            return None
        out = format(number, "f")
    return "-" + out if negative and out.strip("0.") else out


# --------------------------------------------------------------------------
# Dates
# --------------------------------------------------------------------------
MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_TIME = r"(?:[ ,]+(?:at )?(\d{1,2}):(\d\d)(?::(\d\d))?\s*([AaPp][Mm])?)?"
ISO_RE = re.compile(r"^(\d{4})-(\d\d)-(\d\d)(?:[T ](\d\d):(\d\d)(?::(\d\d)(?:\.(\d+))?)?\s*(Z|z|[+-]\d\d:?\d\d)?)?$")
# name -> (words for the user, pattern of the date part, order of its three groups)
DATE_FORMATS = {
    "mdy_slash": ("month/day/year (04/15/2026)", r"(\d{1,2})/(\d{1,2})/(\d{4})", "mdy"),
    "dmy_slash": ("day/month/year (15/04/2026)", r"(\d{1,2})/(\d{1,2})/(\d{4})", "dmy"),
    "mdy_slash2": ("month/day/two-digit year (4/15/26)", r"(\d{1,2})/(\d{1,2})/(\d\d)", "mdy"),
    "dmy_slash2": ("day/month/two-digit year (15/4/26)", r"(\d{1,2})/(\d{1,2})/(\d\d)", "dmy"),
    "ymd_slash": ("year/month/day (2026/04/15)", r"(\d{4})/(\d{1,2})/(\d{1,2})", "ymd"),
    "mdy_dash": ("month-day-year (04-15-2026)", r"(\d{1,2})-(\d{1,2})-(\d{4})", "mdy"),
    "dmy_dash": ("day-month-year (15-04-2026)", r"(\d{1,2})-(\d{1,2})-(\d{4})", "dmy"),
    "dmy_dot": ("day.month.year (15.04.2026)", r"(\d{1,2})\.(\d{1,2})\.(\d{4})", "dmy"),
    "month_d_y": ("English month name, day, year (April 15, 2026)", r"([A-Za-z]{3,9})\.? (\d{1,2}),? (\d{4})", "mdy"),
    "d_month_y": ("day, English month name, year (15 Apr 2026)", r"(\d{1,2}) ([A-Za-z]{3,9})\.?,? (\d{4})", "dmy"),
    "d_mon_y_dash": ("day-month name-year (15-Apr-2026)", r"(\d{1,2})-([A-Za-z]{3,9})-(\d{4})", "dmy"),
}
FORMAT_WORDS = dict({"iso": "ISO 8601", "excel": "spreadsheet serial number"}, **{k: v[0] for k, v in DATE_FORMATS.items()})
FORMAT_ORDER = ("iso",) + tuple(DATE_FORMATS) + ("excel",)
ZONE_RE = re.compile(r"^([+-])(\d\d):?(\d\d)$")


def zone_offset(text):
    """A fixed offset such as +00:00 or -05:00 as a timedelta, or None."""
    if text in ("Z", "z"):
        return datetime.timedelta(0)
    m = ZONE_RE.match(text or "")
    if not m or int(m.group(2)) > 14 or int(m.group(3)) > 59:
        return None
    delta = datetime.timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))
    return -delta if m.group(1) == "-" else delta


def _month(text):
    if text.isdigit():
        return int(text)
    word = text.casefold()
    if word == "sept":
        return 9
    for i, name in enumerate(MONTHS, 1):
        if word in (name, name[:3]):
            return i
    return 0


def _wire(moment):
    return "%04d-%02d-%02dT%02d:%02d:%02d.%03dZ" % (moment.year, moment.month, moment.day, moment.hour, moment.minute, moment.second, moment.microsecond // 1000)


def _excel(text, system):
    if not re.match(r"^\d{1,7}(\.\d+)?$", text):
        return None
    number = decimal.Decimal(text)
    whole = int(number)
    milliseconds = decimal.Context(prec=60).multiply(number - whole, decimal.Decimal(86400000))
    if milliseconds != milliseconds.to_integral_value():
        return None                                   # finer than a millisecond: reported, never rounded
    if system == "1904":
        base = datetime.datetime(1904, 1, 1)
    elif whole == 60 or whole < 1:
        return None                                   # serial 60 is the 29 February 1900 that never existed
    else:
        base = datetime.datetime(1899, 12, 31) if whole < 60 else datetime.datetime(1899, 12, 30)
    return base + datetime.timedelta(days=whole, milliseconds=int(milliseconds))


def parse_date(value, date_format, settings=DEFAULTS):
    """The date as Workfront receives it (YYYY-MM-DDTHH:MM:SS.000Z, UTC), or None when it does not parse under that format or does not exist."""
    if isinstance(value, bool):
        return None
    text = trim(value)
    default_zone = zone_offset(settings["time_zone"]) or datetime.timedelta(0)
    try:
        if date_format == "iso":
            m = ISO_RE.match(text)
            if not m:
                return None
            y, mo, d, h, mi, s, fraction, zone = m.groups()
            if fraction and fraction[3:].strip("0"):
                return None
            moment = datetime.datetime(int(y), int(mo), int(d), int(h or 0), int(mi or 0), int(s or 0), int((fraction or "").ljust(3, "0")[:3] or 0) * 1000)
            if h is None:
                return _wire(moment)                  # a date with no time is that date at midnight, whatever the zone
            offset = zone_offset(zone) if zone else default_zone
            return None if offset is None else _wire(moment - offset)
        if date_format == "excel":
            moment = _excel(text, settings["date_system"])
            return None if moment is None else _wire(moment)
        spec = DATE_FORMATS.get(date_format)
        if not spec:
            return None
        m = re.match("^" + spec[1] + _TIME + "$", text)
        if not m:
            return None
        parts = dict(zip(spec[2], m.groups()[:3]))
        year = int(parts["y"])
        if len(parts["y"]) == 2:
            year += 2000 if year < int(settings["pivot_year"]) else 1900
        h, mi, s, half = m.groups()[3:]
        hour = int(h or 0)
        if half:
            if not 1 <= hour <= 12:
                return None
            hour = hour % 12 + (12 if half.lower() == "pm" else 0)
        moment = datetime.datetime(year, _month(parts["m"]), int(parts["d"]), hour, int(mi or 0), int(s or 0))
        return _wire(moment if h is None else moment - default_zone)
    except (ValueError, OverflowError):
        return None


def date_choices(values, settings=DEFAULTS):
    """For the non-blank values of a column: (all ISO 8601, [formats under which every value parses])."""
    present = [v for v in values if not is_blank(v)]
    if not present:
        return True, []
    fits = [f for f in FORMAT_ORDER if all(parse_date(v, f, settings) is not None for v in present)]
    return "iso" in fits, fits

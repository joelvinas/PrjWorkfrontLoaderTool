"""The Workfront requests the tool sends, one small function each, all through apiclient.api_call. Standard library only.

THE TOOL NEVER DELETES: there is no delete function here and api_call refuses the method. It never calls an unassign action, never creates a parameter and never edits a
custom form, a field, a calculation or an option. The only writes are: create an object, assignCategories on it, and set its values.

Request and reply shapes are provisional until checked against a dev workspace (see QUESTIONS.md). They are kept here and in refdata.parse_category so a correction is local."""
import urllib.parse

import apiclient
import core

PAGE = 500
MAX_PAGES = 400
CATEGORY_FIELDS = "name,catObjCode,categoryParameters:*,categoryParameters:customExpression,categoryParameters:parameter:*"


def _seg(value):
    """An ID as one path segment."""
    v = str(value or "").strip()
    if not v or not all(c.isalnum() or c in "-_" for c in v):
        raise core.AppError("That is not a Workfront ID: use the letters and digits of the ID only.")
    return urllib.parse.quote(v)


def _data(reply, what):
    if not isinstance(reply, dict) or "data" not in reply:
        raise core.ApiError("Workfront's answer for %s had no data. The reply shape is not what the tool expects." % what, systemic=True)
    return reply["data"]


def search(obj_code, purpose, fields, filters=None):
    """Every object of a type (paged), sorted by ID."""
    out, first = [], 0
    for _page in range(MAX_PAGES):
        query = dict(filters or {})
        query.update({"fields": fields, "$$FIRST": first, "$$LIMIT": PAGE})
        found = _data(apiclient.api_call("workfront", purpose, "GET", "/%s/search" % obj_code, query=query, records_key="data"), obj_code)
        if not isinstance(found, list):
            raise core.ApiError("Workfront's search answer was not a list.", systemic=True)
        out += found
        if len(found) < PAGE:
            return sorted(out, key=lambda o: str(o.get("ID")))
        first += PAGE
    raise core.ApiError("The search returned more pages than the tool will read.")


def get(obj_code, obj_id, purpose, fields="ID,name", run_id=None):
    """One object, or None when Workfront answers 404."""
    try:
        return _data(apiclient.api_call("workfront", purpose, "GET", "/%s/%s" % (obj_code, _seg(obj_id)), query={"fields": fields}, run_id=run_id), obj_code)
    except core.ApiError as e:
        if e.http_status == 404:
            return None
        raise


def category(category_id):
    """A custom form (CTGY) with its categoryParameters (CTGYPA). customExpression is named explicitly, or it is not returned."""
    return _data(apiclient.api_call("workfront", "form_refresh", "GET", "/CTGY/%s" % _seg(category_id), query={"fields": CATEGORY_FIELDS}), "the custom form")


def parameter_options(parameter_id):
    data = _data(apiclient.api_call("workfront", "options_pull", "GET", "/PARAM/%s" % _seg(parameter_id), query={"fields": "name,parameterOptions:*"}), "the field's options")
    options = data.get("parameterOptions") if isinstance(data, dict) else None
    if not isinstance(options, list):
        raise core.ApiError("Workfront's answer held no parameterOptions list for that field.")
    return options


def metadata(obj_code):
    return _data(apiclient.api_call("workfront", "native_metadata", "GET", "/%s/metadata" % obj_code), "the object metadata")


def create(obj_code, data, run_id):
    """Create one object. Returns its ID. A reply without an ID is a failure that leaves the create in doubt, so it is systemic."""
    reply = _data(apiclient.api_call("workfront", "create", "POST", "/%s" % obj_code, body=data, run_id=run_id), "the new object")
    new_id = reply.get("ID") if isinstance(reply, dict) else None
    if not isinstance(new_id, str) or not new_id:
        raise core.ApiError("Workfront answered the create without an object ID.", systemic=True)
    return new_id


def update(obj_code, obj_id, data, run_id):
    apiclient.api_call("workfront", "set_values", "PUT", "/%s/%s" % (obj_code, _seg(obj_id)), body=data, run_id=run_id)


def assign_categories(obj_code, obj_id, category_ids, run_id):
    """PUT assignCategories. It REPLACES the object's forms, so the caller always passes the definition's full list, primary included, in sequence order."""
    body = {"objID": obj_id, "objCode": obj_code, "categoryIDs": list(category_ids)}
    apiclient.api_call("workfront", "assign_categories", "PUT", "/%s/%s/assignCategories" % (obj_code, _seg(obj_id)), body=body, run_id=run_id)

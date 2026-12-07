"""The /field-mapping page: source field to target field, nothing else. Discards, derived (CONCAT) fields, suggestions by two fixed rules, Apply with change counts,
removal of option mappings an Apply would orphan, download, upload that overwrites after a preview, and undo of the last overwrite. Standard library only."""
import json

import core
import definitions
import derived
import schema
import sources
import targets
from core import AppError

KEY_UID = "__source_key__"
KEY_NAME = "Source key"
COLUMNS = ["source_uid", "source_field_name", "source_field_type", "expression", "target_form_category_id", "target_parameter_id", "target_field_name",
           "target_field_label", "target_field_dataType", "target_field_displayType", "discard"]
RULES = {1: "Rule 1: the name equals the target's name or label exactly", 2: "Rule 2: equal after trimming, folding case and removing spaces, underscores and hyphens"}
STORED_AS_VALUE = "Calculated in the source; the computed value is stored in this field."
TRUE_WORDS, FALSE_WORDS = ("1", "true", "yes", "y"), ("", "0", "false", "no", "n")


# --------------------------------------------------------------------------
# The stored mapping, as the later pages read it
# --------------------------------------------------------------------------
def derived_of(conn, definition_id):
    """[{source_uid, name, expression}] in the order they were created."""
    found = core.rows(conn, "SELECT source_uid, name, expression_json FROM derived_fields WHERE definition_id=?", (definition_id,))
    found.sort(key=lambda r: int(r["source_uid"].split(":", 1)[1]))
    return [{"source_uid": r["source_uid"], "name": r["name"], "expression": json.loads(r["expression_json"])} for r in found]


def source_rows(conn, definition):
    """The rows of the grid in order: the source key, the schema's loadable fields, then the derived fields. And the not-supported fields apart."""
    fields = sources.get_fields(conn, definition["source_id"]) if definition["source_id"] else []
    rows = [{"source_uid": KEY_UID, "name": KEY_NAME, "type": "source_key", "field_class": "value"}]
    rows += [f for f in fields if f["field_class"] != "unsupported"]
    names = {f["source_uid"]: f["name"] for f in fields}
    for d in derived_of(conn, definition["definition_id"]):
        rows.append({"source_uid": d["source_uid"], "name": d["name"], "type": "derived", "field_class": "value", "expression": d["expression"],
                     "expression_words": derived.words(d["expression"], names)})
    return rows, [f for f in fields if f["field_class"] == "unsupported"]


def stored(conn, definition_id):
    """{source_uid: row of field_map}"""
    return {r["source_uid"]: r for r in core.rows(conn, "SELECT * FROM field_map WHERE definition_id=?", (definition_id,))}


def mapped(conn, definition):
    """What a load reads: [{source (grid row), target (None when it no longer exists), target_ref}] for every row with a target that is not discarded, in grid order."""
    rows, _unsupported = source_rows(conn, definition)
    have = stored(conn, definition["definition_id"])
    by_ref = {t["ref"]: t for t in targets.of_definition(conn, definition)}
    out = []
    for row in rows:
        m = have.get(row["source_uid"])
        if m and m["target_ref"] and not m["discard"]:
            out.append({"source": row, "target_ref": m["target_ref"], "target": by_ref.get(m["target_ref"])})
    return out


def value_of(row, values, record_key):
    """The source value that feeds one mapped row, for one record."""
    if row["source_uid"] == KEY_UID:
        return record_key
    if row["type"] == "derived":
        return derived.evaluate(row["expression"], values)
    return values.get(row["source_uid"])


def source_type(row):
    return row["type"]


# --------------------------------------------------------------------------
# The page
# --------------------------------------------------------------------------
def _definition(conn, source):
    return definitions.get(conn, core.need_int(source, "definition_id", "Definition"))


def _usable(conn, definition):
    """AppError when the definition cannot be mapped yet."""
    stopping = [b for b in definitions.blockers(conn, definition) if b["blocks"]]
    if stopping:
        raise AppError(stopping[0]["message"] + " Fix it on the Definition page.", 409, {"blocked": True})


def state(conn, definition):
    did = definition["definition_id"]
    rows, unsupported = source_rows(conn, definition)
    target_list = targets.of_definition(conn, definition)
    by_ref = {t["ref"]: t for t in target_list}
    have = stored(conn, did)
    out, counts = [], {"mapped": 0, "discarded": 0, "unmapped": 0, "calculated": 0, "unsupported": len(unsupported)}
    for row in rows:
        m = have.get(row["source_uid"]) or {}
        ref, discard = m.get("target_ref"), bool(m.get("discard"))
        target = by_ref.get(ref)
        notes = []
        if ref and not target:
            notes.append({"kind": "err", "text": "Target no longer exists. The row is kept and left out of the load until it is fixed."})
        if target:
            if not targets.compatible(source_type(row), target["class"]):
                notes.append({"kind": "warn", "text": "%s into %s: check this on the validation page." % (schema.TYPE_WORDS.get(row["type"], row["type"]), targets.CLASS_WORDS[target["class"]])})
            if m.get("target_display_type") and m["target_display_type"] != target["display_type"]:
                notes.append({"kind": "warn", "text": "The target's display type changed from %s to %s since this row was applied. Apply again to accept it." % (m["target_display_type"], target["display_type"])})
            if row["field_class"] == "calculated":
                notes.append({"kind": "info", "text": STORED_AS_VALUE})
        status = "discarded" if discard else "mapped" if ref else "unmapped"
        if row["source_uid"] != KEY_UID or status != "unmapped":
            counts[status] += 1
        if row["field_class"] == "calculated":
            counts["calculated"] += 1
        out.append(dict({k: row.get(k) for k in ("source_uid", "name", "type", "field_class", "expression", "expression_words")},
                        type_words=schema.TYPE_WORDS.get(row["type"], row["type"]), target_ref=ref, discard=discard, status=status, notes=notes,
                        stale=bool(ref and not target), stored_display_type=m.get("target_display_type")))
    used = {r["target_ref"] for r in out if r["target_ref"] and not r["discard"]}
    missing_native = [t["label"] for t in target_list if t["required_native"] and t["ref"] not in used]
    bypassed = [{"name": t["name"], "label": t["label"], "form": t["group"]} for t in target_list if t["kind"] == "custom" and t["required"] and t["ref"] not in used]
    options = {r["target_ref"]: r["n"] for r in conn.execute("SELECT target_ref, COUNT(*) AS n FROM option_value_map WHERE definition_id=? GROUP BY target_ref", (did,))}
    snapshot = core.one(conn, "SELECT taken_at FROM field_map_snapshots WHERE definition_id=? ORDER BY snapshot_id DESC LIMIT 1", (did,))
    problems = definitions.blockers(conn, definition)
    return {"definition": dict(definition, problems=problems), "rows": out, "targets": target_list, "unsupported": unsupported, "counts": counts,
            "missing_native": missing_native, "bypassed": bypassed, "option_mappings": options, "snapshot": snapshot["taken_at"] if snapshot else None,
            "blocked": any(p["blocks"] for p in problems), "compatible": targets.COMPATIBLE, "rules": RULES}


def api_state(q):
    with core.db() as conn:
        return state(conn, _definition(conn, q))


# --------------------------------------------------------------------------
# Suggestions: two fixed rules, no similarity
# --------------------------------------------------------------------------
def bare(name):
    return name[3:] if name.startswith("DE:") else name


def squash(text):
    return "".join(c for c in text.strip().casefold() if c not in " _-")


def rule_matches(rule, source_name, target):
    names = (bare(target["name"]), target["label"] or "")
    if rule == 1:
        return source_name in names
    return squash(source_name) != "" and squash(source_name) in tuple(squash(n) for n in names)


def suggest(rows, target_list, page):
    """{source_uid: {target_ref, rule}} for rows the user left empty. page: {source_uid: (target_ref, discard)} as shown. Rule 1 for every row, then rule 2. A row
    with several fitting targets gets nothing; a target wanted by several rows under one rule goes to none of them."""
    taken = {ref for ref, discard in page.values() if ref and not discard}
    open_rows = [r for r in rows if r["source_uid"] != KEY_UID and r["field_class"] == "value" and not any(page.get(r["source_uid"], ("", False)))]
    out, settled = {}, set()
    for rule in (1, 2):
        claims = {}
        for row in open_rows:
            if row["source_uid"] in settled:
                continue
            hits = [t for t in target_list if targets.compatible(row["type"], t["class"]) and rule_matches(rule, row["name"], t)]
            if not hits:
                continue
            settled.add(row["source_uid"])          # the first rule that fires decides the row, even when it decides "nothing"
            if len(hits) == 1 and hits[0]["ref"] not in taken:
                claims.setdefault(hits[0]["ref"], []).append(row["source_uid"])
        for ref, uids in claims.items():
            if len(uids) == 1:
                out[uids[0]] = {"target_ref": ref, "rule": RULES[rule]}
                taken.add(ref)
    return out


def api_suggest(body):
    with core.db() as conn:
        definition = _definition(conn, body)
        _usable(conn, definition)
        rows, _unsupported = source_rows(conn, definition)
        page = {r.get("source_uid"): (r.get("target_ref") or "", bool(r.get("discard"))) for r in body.get("rows") or []}
        found = suggest(rows, targets.of_definition(conn, definition), page)
    return {"suggestions": found}


# --------------------------------------------------------------------------
# Writing a mapping
# --------------------------------------------------------------------------
def checked_rows(conn, definition, incoming):
    """{source_uid: (target_ref or None, discard)} from the page's rows, refused as a whole if any row cannot be stored."""
    rows, unsupported = source_rows(conn, definition)
    known = {r["source_uid"]: r for r in rows}
    refused = {f["source_uid"]: f["name"] for f in unsupported}
    have = stored(conn, definition["definition_id"])
    by_ref = {t["ref"]: t for t in targets.of_definition(conn, definition)}
    out, used = {}, {}
    for r in incoming:
        uid = r.get("source_uid")
        if uid in refused:
            raise AppError("%s is not supported for this migration and cannot be mapped." % refused[uid])
        if uid not in known:
            raise AppError("A row names a source field that is not in this definition. Reload the page.")
        discard = bool(r.get("discard"))
        ref = None if discard else (str(r.get("target_ref") or "") or None)
        if ref and ref not in by_ref and (have.get(uid) or {}).get("target_ref") != ref:
            raise AppError("The target chosen for %s is not on this definition. Add its form or refresh Custom forms." % known[uid]["name"])
        if ref:
            if ref in used:
                name = by_ref[ref]["name"] if ref in by_ref else ref
                raise AppError("Each target takes one source: %s is chosen for both %s and %s." % (name, used[ref], known[uid]["name"]))
            used[ref] = known[uid]["name"]
        if ref or discard:
            out[uid] = (ref, discard)
    return out


def changes(conn, definition, new):
    """What writing `new` would change, and the stored option mappings it would remove."""
    did = definition["definition_id"]
    have = stored(conn, did)
    rows, _unsupported = source_rows(conn, definition)
    names = {r["source_uid"]: r["name"] for r in rows}
    by_ref = {t["ref"]: t for t in targets.of_definition(conn, definition)}
    out = {"added": [], "changed": [], "removed": [], "discarded": [], "restored": [], "option_removals": []}
    for uid in [r["source_uid"] for r in rows] + sorted(set(have) - set(names)):
        before = have.get(uid) or {}
        old_ref, old_discard = before.get("target_ref"), bool(before.get("discard"))
        ref, discard = new.get(uid, (None, False))
        name = names.get(uid, uid)
        if ref and not old_ref:
            out["added"].append(name)
        elif old_ref and ref and ref != old_ref:
            out["changed"].append(name)
        elif old_ref and not ref:
            out["removed"].append(name)
        if discard and not old_discard:
            out["discarded"].append(name)
        elif old_discard and not discard:
            out["restored"].append(name)
    old_source = {m["target_ref"]: uid for uid, m in have.items() if m["target_ref"]}
    new_source = {ref: uid for uid, (ref, discard) in new.items() if ref and not discard}
    counted = core.rows(conn, "SELECT target_ref, COUNT(*) AS n FROM option_value_map WHERE definition_id=? GROUP BY target_ref ORDER BY target_ref", (did,))
    for c in counted:
        ref = c["target_ref"]
        source = new_source.get(ref)
        moved = ref in old_source and source != old_source[ref]
        no_longer_select = ref in by_ref and by_ref[ref]["class"] not in targets.SELECT_CLASSES
        if source is None or moved or no_longer_select:
            uid = old_source.get(ref)
            out["option_removals"].append({"target_ref": ref, "count": c["n"], "source_name": names.get(uid, uid or "(not mapped)"),
                                           "target_name": by_ref[ref]["name"] if ref in by_ref else ref})
    return out


def write(conn, definition, new, diff):
    did = definition["definition_id"]
    have = stored(conn, did)
    by_ref = {t["ref"]: t for t in targets.of_definition(conn, definition)}
    for gone in diff["option_removals"]:
        conn.execute("DELETE FROM option_value_map WHERE definition_id=? AND target_ref=?", (did, gone["target_ref"]))
    new_source = {ref: uid for uid, (ref, discard) in new.items() if ref and not discard}
    for m in have.values():
        if m["target_ref"] and new_source.get(m["target_ref"]) != m["source_uid"]:
            conn.execute("DELETE FROM field_conversions WHERE definition_id=? AND target_ref=?", (did, m["target_ref"]))
    conn.execute("DELETE FROM field_map WHERE definition_id=?", (did,))
    for uid, (ref, discard) in sorted(new.items()):
        t = by_ref.get(ref)
        if t:
            kind, form, display = t["kind"], t["category_id"], t["display_type"]
        else:                                          # a target that no longer exists is kept as it was
            old = have.get(uid) or {}
            kind, form, display = (old.get("target_kind"), old.get("target_form_category_id"), old.get("target_display_type")) if ref else (None, None, None)
        conn.execute("INSERT INTO field_map(definition_id, source_uid, target_kind, target_ref, target_form_category_id, target_display_type, discard) VALUES (?,?,?,?,?,?,?)",
                     (did, uid, kind, ref, form, display, 1 if discard else 0))
    touch(conn, did)


def touch(conn, definition_id):
    conn.execute("UPDATE definitions SET mapping_version=mapping_version+1, updated_at=? WHERE definition_id=?", (core.utc_now(), definition_id))


def api_apply(body):
    incoming = body.get("rows")
    if not isinstance(incoming, list):
        raise AppError("There is nothing to apply.")
    with core.write_lock(), core.db() as conn:
        definition = _definition(conn, body)
        _usable(conn, definition)
        new = checked_rows(conn, definition, incoming)
        diff = changes(conn, definition, new)
        if diff["option_removals"] and body.get("approve_removals") is not True:
            raise AppError("This change removes stored option mappings and needs approval.", 409, {"needs_confirm": "removals", "option_removals": diff["option_removals"]})
        write(conn, definition, new, diff)
        return dict(state(conn, definitions.get(conn, definition["definition_id"])), applied=diff)


# --------------------------------------------------------------------------
# Derived fields
# --------------------------------------------------------------------------
def _loadable(conn, definition):
    return {f["source_uid"] for f in sources.get_fields(conn, definition["source_id"]) if f["field_class"] != "unsupported"}


def api_derived_save(body):
    name = core.need(body, "name", "A name for the derived field")
    with core.write_lock(), core.db() as conn:
        definition = _definition(conn, body)
        _usable(conn, definition)
        did = definition["definition_id"]
        expression = derived.check(body.get("expression"), _loadable(conn, definition))
        existing = derived_of(conn, did)
        uid = str(body.get("source_uid") or "")
        if uid and uid not in {d["source_uid"] for d in existing}:
            raise AppError("That derived field does not exist.", 404)
        if any(d["name"] == name and d["source_uid"] != uid for d in existing):
            raise AppError("Another derived field has that name.")
        if uid:
            conn.execute("UPDATE derived_fields SET name=?, expression_json=? WHERE definition_id=? AND source_uid=?", (name, derived.to_text(expression), did, uid))
        else:
            number = max([int(d["source_uid"].split(":", 1)[1]) for d in existing] or [0]) + 1
            uid = "%s%d" % (derived.PREFIX, number)
            conn.execute("INSERT INTO derived_fields(definition_id, source_uid, name, expression_json) VALUES (?,?,?,?)", (did, uid, name, derived.to_text(expression)))
        touch(conn, did)
        return dict(state(conn, definitions.get(conn, did)), derived_uid=uid)


def api_derived_delete(body):
    uid = core.need(body, "source_uid", "Derived field")
    with core.write_lock(), core.db() as conn:
        definition = _definition(conn, body)
        did = definition["definition_id"]
        have = stored(conn, did)
        new = {u: (m["target_ref"], bool(m["discard"])) for u, m in have.items() if u != uid}
        diff = changes(conn, definition, new)
        if body.get("confirm") is not True:
            return {"needs_confirm": True, "option_removals": diff["option_removals"]}
        write(conn, definition, new, diff)
        conn.execute("DELETE FROM derived_fields WHERE definition_id=? AND source_uid=?", (did, uid))
        return state(conn, definitions.get(conn, did))


def api_preview(body):
    """The derived value for the first few selected records. On screen only: nothing is stored or logged."""
    with core.db() as conn:
        definition = _definition(conn, body)
        _usable(conn, definition)
        source = sources.get_source(conn, definition["source_id"])
        fields = sources.get_fields(conn, source["source_id"])
        expression = derived.check(body.get("expression"), {f["source_uid"] for f in fields if f["field_class"] != "unsupported"})
        filters = definitions.filters_of(conn, definition["definition_id"])
        by_ref = {t["ref"]: t for t in targets.of_definition(conn, definition)}
    limit = (by_ref.get(body.get("target_ref")) or {}).get("max_length")
    shown = []
    with sources.open_staging(source, fields) as stage:
        for _record_id, values in stage.records():
            if not definitions.passes(filters, values):
                continue
            built = derived.evaluate(expression, values)
            shown.append({"value": built, "length": len(built or ""), "too_long": bool(limit and built and len(built) > limit)})
            if len(shown) == 5:
                break
    return {"preview": shown, "max_length": limit, "words": derived.words(expression, {f["source_uid"]: f["name"] for f in fields})}


# --------------------------------------------------------------------------
# Download, upload, undo
# --------------------------------------------------------------------------
def download_rows(conn, definition):
    rows, _unsupported = source_rows(conn, definition)
    have = stored(conn, definition["definition_id"])
    by_ref = {t["ref"]: t for t in targets.of_definition(conn, definition)}
    out = []
    for row in rows:
        m = have.get(row["source_uid"]) or {}
        t = by_ref.get(m.get("target_ref"))
        record = dict.fromkeys(COLUMNS, "")
        record.update(source_uid=row["source_uid"], source_field_name=row["name"], source_field_type=row["type"], discard="true" if m.get("discard") else "false")
        if row["type"] == "derived":
            record["expression"] = derived.to_text(row["expression"])
        if t:
            record.update(target_form_category_id=t["category_id"] or "", target_parameter_id=t["ref"] if t["kind"] == "custom" else "", target_field_name=t["name"],
                          target_field_label=t["label"], target_field_dataType=t["data_type"], target_field_displayType=t["display_type"])
        elif m.get("target_ref"):
            record.update(target_form_category_id=m.get("target_form_category_id") or "", target_parameter_id=m["target_ref"])
        out.append(record)
    return out


def api_download(body):
    with core.db() as conn:
        definition = _definition(conn, body)
        records = download_rows(conn, definition)
    stem = "mapping_%s_%s" % (core.safe_stem(definition["name"]), core.stamp())
    if body.get("format") == "json":
        data = json.dumps({"definition": definition["name"], "object": definition["obj_code"], "rows": records}, ensure_ascii=False, indent=1).encode("utf-8")
        return core.write_export(stem + ".json", data)
    text = core.csv_text(COLUMNS, [[r[c] for c in COLUMNS] for r in records], bom=bool(body.get("bom")))
    return core.write_export(stem + ".csv", text.encode("utf-8"))


def parse_upload(text):
    """[dict] from a CSV or JSON mapping file."""
    body = (text or "").lstrip(core.BOM)
    if body.lstrip().startswith(("{", "[")):
        try:
            doc = json.loads(body)
        except ValueError:
            raise AppError("The file is not valid JSON.")
        found = doc.get("rows") if isinstance(doc, dict) else doc
        if not isinstance(found, list) or not all(isinstance(r, dict) for r in found):
            raise AppError('A JSON mapping is a list of rows, or an object with a "rows" list.')
        return [{k: ("true" if v is True else "false" if v is False else "" if v is None else str(v)) for k, v in r.items()} for r in found]
    header, rows = core.read_csv_dicts(body)
    if "discard" not in header or not ({"source_uid", "source_field_name"} & set(header)):
        raise AppError("That file is not a mapping: it needs the columns of the mapping download (at least source_uid or source_field_name, and discard).")
    return rows


def find_target(row, target_list):
    """(target, None) or (None, reason) or (None, None) when the row names no target."""
    pid = (row.get("target_parameter_id") or "").strip()
    name = (row.get("target_field_name") or "").strip()
    label = (row.get("target_field_label") or "").strip()
    if pid:
        hit = [t for t in target_list if t["ref"] == pid]
        return (hit[0], None) if hit else (None, "the target ID %s is not on any form of this definition: add the form or refresh Custom forms" % pid)
    if not name and not label:
        return None, None
    hits = [t for t in target_list if name and (t["name"] == name or (t["kind"] == "custom" and bare(t["name"]) == name))]
    if not hits:
        hits = [t for t in target_list if label and t["label"] == label]
    if len(hits) == 1:
        return hits[0], None
    return None, "the target %s %s" % (name or label, "matches more than one field" if hits else "matches no field of this definition")


def read_upload(conn, definition, records):
    """(new mapping, new derived fields, rejected [{row, reason}]). Nothing is written."""
    fields = sources.get_fields(conn, definition["source_id"])
    loadable = {f["source_uid"]: f for f in fields if f["field_class"] != "unsupported"}
    unsupported = [f for f in fields if f["field_class"] == "unsupported"]
    target_list = targets.of_definition(conn, definition)
    taken, rejected = [], []
    for n, row in enumerate(records, 2):
        uid = (row.get("source_uid") or "").strip()
        name = row.get("source_field_name") or ""
        expression_text = (row.get("expression") or "").strip()
        reject = lambda reason, n=n, name=name, uid=uid: rejected.append({"row": n, "source": name or uid, "reason": reason})
        item = {"row": n, "derived": None}
        if uid.startswith(derived.PREFIX):
            number = uid[len(derived.PREFIX):]
            if not number.isdigit() or int(number) < 1:
                reject("a derived field's source_uid is derived: and a number")
                continue
            try:
                item["derived"] = {"name": name.strip() or uid, "expression": derived.from_text(expression_text, loadable)}
            except AppError as e:
                reject(e.message)
                continue
        elif uid:
            if any(f["source_uid"] == uid for f in unsupported):
                reject("not supported")
                continue
            if uid != KEY_UID and uid not in loadable:
                reject("unknown source field")
                continue
        else:
            hits = [u for u, f in loadable.items() if f["name"] == name] + ([KEY_UID] if name == KEY_NAME else [])
            if len(hits) != 1:
                reject("not supported" if not hits and any(f["name"] == name for f in unsupported) else "the name matches %s source field" % ("more than one" if hits else "no"))
                continue
            uid = hits[0]
        flag = (row.get("discard") or "").strip().casefold()
        if flag not in TRUE_WORDS + FALSE_WORDS:
            reject("discard must be true or false")
            continue
        target, reason = find_target(row, target_list)
        if reason and flag not in TRUE_WORDS:
            reject(reason)
            continue
        item.update(uid=uid, discard=flag in TRUE_WORDS, ref=None if flag in TRUE_WORDS or not target else target["ref"], name=name or uid)
        taken.append(item)
    by_uid, by_ref = {}, {}
    for item in taken:
        by_uid.setdefault(item["uid"], []).append(item)
        if item["ref"]:
            by_ref.setdefault(item["ref"], []).append(item)
    bad = {}
    for items in by_uid.values():
        if len(items) > 1:
            bad.update({i["row"]: (i, "the source field appears in more than one row") for i in items})
    for items in by_ref.values():
        if len(items) > 1:
            bad.update({i["row"]: (i, "the same target is used by more than one row; one target takes one source") for i in items})
    rejected += [{"row": row, "source": item["name"], "reason": reason} for row, (item, reason) in bad.items()]
    rejected.sort(key=lambda r: r["row"])
    kept = [i for i in taken if i["row"] not in bad]
    new = {i["uid"]: (i["ref"], i["discard"]) for i in kept if i["ref"] or i["discard"]}
    new_derived = {i["uid"]: i["derived"] for i in kept if i["derived"]}
    return new, new_derived, rejected


def snapshot(conn, definition_id, reason):
    keep = {"map": core.rows(conn, "SELECT source_uid, target_kind, target_ref, target_form_category_id, target_display_type, discard FROM field_map WHERE definition_id=? ORDER BY source_uid", (definition_id,)),
            "derived": core.rows(conn, "SELECT source_uid, name, expression_json FROM derived_fields WHERE definition_id=? ORDER BY source_uid", (definition_id,))}
    conn.execute("INSERT INTO field_map_snapshots(definition_id, taken_at, reason, mapping_json) VALUES (?,?,?,?)", (definition_id, core.utc_now(), reason, core.canonical_json(keep)))


def api_upload(body):
    records = parse_upload(body.get("text"))
    with core.write_lock(), core.db() as conn:
        definition = _definition(conn, body)
        _usable(conn, definition)
        did = definition["definition_id"]
        new, new_derived, rejected = read_upload(conn, definition, records)
        old_derived = {d["source_uid"]: d for d in derived_of(conn, did)}
        diff = changes(conn, definition, new)
        diff["derived_added"] = sorted(d["name"] for u, d in new_derived.items() if u not in old_derived)
        diff["derived_removed"] = sorted(d["name"] for u, d in old_derived.items() if u not in new_derived)
        diff["added"] += [d["name"] for u, d in sorted(new_derived.items()) if u not in old_derived and new.get(u, (None,))[0]]
        summary = {"rows": len(records), "accepted": len(records) - len(rejected), "rejected": rejected, "changes": diff}
        if body.get("confirm") is not True:
            return dict(summary, needs_confirm=True)
        snapshot(conn, did, "upload")
        conn.execute("DELETE FROM derived_fields WHERE definition_id=?", (did,))
        conn.executemany("INSERT INTO derived_fields(definition_id, source_uid, name, expression_json) VALUES (?,?,?,?)",
                         [(did, u, d["name"], derived.to_text(d["expression"])) for u, d in sorted(new_derived.items())])
        write(conn, definition, new, diff)
        return dict(summary, applied=True, state=state(conn, definitions.get(conn, did)))


def api_undo(body):
    with core.write_lock(), core.db() as conn:
        definition = _definition(conn, body)
        _usable(conn, definition)
        did = definition["definition_id"]
        last = core.one(conn, "SELECT * FROM field_map_snapshots WHERE definition_id=? ORDER BY snapshot_id DESC LIMIT 1", (did,))
        if not last:
            raise AppError("There is no earlier mapping to restore.")
        keep = json.loads(last["mapping_json"])
        new = {m["source_uid"]: (m["target_ref"], bool(m["discard"])) for m in keep["map"]}
        conn.execute("DELETE FROM derived_fields WHERE definition_id=?", (did,))
        conn.executemany("INSERT INTO derived_fields(definition_id, source_uid, name, expression_json) VALUES (?,?,?,?)",
                         [(did, d["source_uid"], d["name"], d["expression_json"]) for d in keep["derived"]])
        diff = changes(conn, definition, new)
        write(conn, definition, new, diff)
        # restore the stored target details exactly as they were
        for m in keep["map"]:
            conn.execute("UPDATE field_map SET target_kind=?, target_form_category_id=?, target_display_type=? WHERE definition_id=? AND source_uid=?",
                         (m["target_kind"], m["target_form_category_id"], m["target_display_type"], did, m["source_uid"]))
        conn.execute("DELETE FROM field_map_snapshots WHERE snapshot_id=?", (last["snapshot_id"],))
        return dict(state(conn, definitions.get(conn, did)), restored=diff)


# --------------------------------------------------------------------------
# The list of not-supported fields: a deliverable
# --------------------------------------------------------------------------
UNSUPPORTED_COLUMNS = ["source_uid", "source_field_name", "source_field_type", "linked_record_field", "looks_up_table", "looks_up_field", "rollup_function", "reason", "report_date"]


def unsupported_csv(conn, definition, bom=False, date=None):
    """Field metadata only, never record values: every source field that is not carried over, with what the schema says it looks up."""
    date = date or core.utc_today()
    _rows, found = source_rows(conn, definition)
    lines = [[f["source_uid"], f["name"], f["type_words"], f["lookup_link_field"] or "", f["lookup_table"] or "", f["lookup_field"] or "", f["rollup_function"] or "",
              f["unsupported_reason"] or "", date] for f in sorted(found, key=lambda f: (f["name"], f["source_uid"]))]
    return core.csv_text(UNSUPPORTED_COLUMNS, lines, bom=bom).encode("utf-8")


def api_unsupported(body):
    with core.db() as conn:
        definition = _definition(conn, body)
        data = unsupported_csv(conn, definition, bool(body.get("bom")))
    return core.write_export("not_supported_%s_%s.csv" % (core.safe_stem(definition["name"]), core.stamp()), data)


GET_ROUTES = {"/api/fieldmap": api_state}
POST_ROUTES = {"/api/fieldmap/suggest": api_suggest, "/api/fieldmap/apply": api_apply, "/api/fieldmap/derived/save": api_derived_save,
               "/api/fieldmap/derived/delete": api_derived_delete, "/api/fieldmap/derived/preview": api_preview, "/api/fieldmap/download": api_download,
               "/api/fieldmap/upload": api_upload, "/api/fieldmap/undo": api_undo, "/api/fieldmap/unsupported": api_unsupported}

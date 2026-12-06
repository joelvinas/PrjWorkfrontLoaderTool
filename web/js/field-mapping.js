"use strict";
let state = null, definitionId = null, edits = new Map(), suggested = new Map(), parts = [], editingDerived = "";

const targetByRef = (ref) => state.targets.find((t) => t.ref === ref);
const rowOf = (uid) => state.rows.find((r) => r.source_uid === uid);
const current = (uid) => edits.get(uid) || { target_ref: rowOf(uid).target_ref || "", discard: rowOf(uid).discard };

function setEdit(uid, change) {
  const row = rowOf(uid), next = Object.assign({}, current(uid), change);
  if (next.target_ref === (row.target_ref || "") && next.discard === row.discard) edits.delete(uid); else edits.set(uid, next);
  suggested.delete(uid);
  count();
}
function count() {
  dirty.count = edits.size;
  const reaccept = state.rows.some((r) => r.notes.some((n) => n.text.includes("display type changed")));
  $("btnApply").disabled = state.blocked || (!edits.size && !reaccept);
  $("btnRevert").disabled = !edits.size;
  setMsg("applyMsg", edits.size ? edits.size + " unapplied change(s)" : "", edits.size ? "warn" : null);
}
const allRows = () => state.rows.map((r) => Object.assign({ source_uid: r.source_uid }, current(r.source_uid)));
const usedBy = (ref, uid) => state.rows.find((r) => r.source_uid !== uid && !current(r.source_uid).discard && current(r.source_uid).target_ref === ref);

function calcTag(t) {
  if (!t.calc) return null;
  return t.calc === "self" ? tag("Calculated (self-referential)", "green") : tag("Calculated: check", "yellow");
}
function targetItems(uid) {
  const own = current(uid).target_ref;
  const items = [{ value: "", text: "(not mapped)", group: "Choice" }];
  state.targets.forEach((t) => {
    const other = usedBy(t.ref, uid);
    const bits = [t.label !== t.name ? t.label : null, t.data_type + " / " + t.display_type, t.required_native ? "required" : t.required ? "required on form" : null,
      t.calc ? (t.calc === "self" ? "calculated (self-referential)" : "calculated") : null, other ? "used by " + other.name : null];
    items.push({ value: t.ref, text: t.name, sub: bits.filter(Boolean).join(" · "), group: t.group, search: [t.name, bare(t.name), t.label, t.group].join(" "), disabled: !!other });
  });
  if (own && !targetByRef(own)) items.push({ value: own, text: own, sub: "target no longer exists", group: "Choice" });
  return items;
}
const bare = (n) => (n.startsWith("DE:") ? n.slice(3) : n);

function rowNotes(row) {
  const c = current(row.source_uid), t = targetByRef(c.target_ref), out = [];
  if (!edits.has(row.source_uid)) row.notes.forEach((n) => out.push(note(n.kind, n.text)));
  else if (t && !c.discard) {
    const allowed = state.compatible[row.type];
    if (allowed && !allowed.includes(t.class)) out.push(note("warn", row.type_words + " into a " + t.class.replace("_", " ") + " target: check this on the validation page."));
    if (row.field_class === "calculated") out.push(note("info", "Calculated in the source; the computed value is stored in this field."));
  }
  if (t && !c.discard && t.calc) {
    out.push(t.calc === "self" ? note("ok", t.calc_words) : note("warn", "⚠ " + t.calc_words, t.expression ? el("details", {}, el("summary", { text: "Show the expression" }), el("code", { text: t.expression })) : null));
  }
  const s = suggested.get(row.source_uid);
  if (s) out.push(note("info", "Suggested, not applied. " + s, " ", button("Accept", () => { suggested.delete(row.source_uid); drawGrid(); }, "small"), " ",
    button("Reject", () => { setEdit(row.source_uid, { target_ref: "" }); drawGrid(); }, "small")));
  return out;
}

function sourceCell(row) {
  const kids = [el("span", { class: "primaryname", text: row.name })];
  if (row.source_uid === "__source_key__") kids.push(el("span", { class: "sub", text: "The record's primary key. Optional: load it into a custom field if you want it there." }));
  else if (row.type === "derived") {
    kids.push(el("span", { class: "sub", text: row.expression_words }));
    kids.push(button("Edit", () => openBuilder(row), "small"), " ", button("Remove", (ev) => act(ev.target, () => removeDerived(row)), "small"));
  } else kids.push(el("span", { class: "sub" }, el("code", { text: row.source_uid })));
  return td(kids);
}
function drawRow(row) {
  const uid = row.source_uid, c = current(uid), t = targetByRef(c.target_ref);
  const status = c.discard ? "discarded" : c.target_ref ? "mapped" : "unmapped";
  const typeCell = td(row.type_words, row.field_class === "calculated" ? [" ", tag("Calculated", "blue"), el("a", { class: "sub", href: "/calculated-fields?definition=" + definitionId, text: "see Calculated fields" })] : null);
  const pick = combo({ label: "Target field for " + row.name, placeholder: "(not mapped)", value: c.target_ref, disabled: c.discard || state.blocked, items: () => targetItems(uid),
    onPick: (v) => { setEdit(uid, { target_ref: v }); drawGrid(); } });
  const box = el("input", { type: "checkbox", "aria-label": "Discard " + row.name, checked: c.discard, disabled: state.blocked, onchange: (ev) => { setEdit(uid, { discard: ev.target.checked, target_ref: ev.target.checked ? "" : rowOf(uid).target_ref || "" }); drawGrid(); } });
  return el("tr", { class: edits.has(uid) ? "changed" : null, "data-uid": uid }, sourceCell(row), typeCell,
    td(pick, t ? el("span", { class: "sub" }, t.label, " ", calcTag(t)) : null, rowNotes(row)),
    td(t ? t.data_type : ""), td(t ? t.display_type : ""), td(box, " ", status === "unmapped" ? tag("unmapped") : null));
}
function drawGrid() {
  const win = $("grid").querySelector(".tablewin");
  const top = win ? win.scrollTop : 0;
  fill($("grid"), table(["Source Field Name", "Source Field Type", "Target Field Name", "Target Field dataType", "Target Field displayType", "Discard"], state.rows.map(drawRow), { label: "Field mapping" }));
  $("grid").querySelector(".tablewin").scrollTop = top;
}

function drawUnsupported() {
  const list = state.unsupported;
  if (!list.length) { clear($("unsupported")); return; }
  const callout = "These fields are not supported for the migration. They are not loaded and cannot be mapped. Workfront has no comparable object for this kind of relationship.";
  const types = Array.from(new Set(list.map((f) => f.type_words))).sort();
  const filter = el("select", { "aria-label": "Filter by type" }, el("option", { value: "", text: "All types" }), types.map((t) => el("option", { value: t, text: t })));
  const host = el("div", {});
  const saved = el("span", {});
  const draw = () => fill(host, table(["Source Field Name", "Source Field Type", "Looks up", "Reason"],
    list.filter((f) => !filter.value || f.type_words === filter.value).map((f) => el("tr", {}, td(el("span", { class: "primaryname", text: f.name }), el("span", { class: "sub" }, el("code", { text: f.source_uid }))), td(f.type_words), td(f.looks_up), td(f.unsupported_reason))), { label: "Not supported fields" }));
  filter.addEventListener("change", draw);
  draw();
  fill($("unsupported"), el("details", { class: "section" }, el("summary", {}, "⚠ ", el("b", { text: "Not supported for this migration (" + list.length + ")" }), el("span", { class: "sub", text: callout })),
    el("p", { class: "hint", text: "If a field is classed wrongly (for example it is really plain text in your file), change its class in the schema editor on the Source page." }),
    el("div", { class: "row" }, filter), host,
    el("div", { class: "row" }, button("Download the list (CSV)", (ev) => act(ev.target, async () => offerFile(saved, await post("/api/fieldmap/unsupported", { definition_id: definitionId, bom: $("bom").checked }))), "small"), saved)));
}

function draw() {
  blockers($("blockers"), state.definition.problems.filter((p) => p.code !== "name"));
  const banners = [];
  if (state.missing_native.length) banners.push(note("err", el("b", { text: state.missing_native.includes("Name") ? "Name is not mapped." : "Required fields are not mapped: " + state.missing_native.join(", ") }), " It is required and is never bypassed."));
  if (state.bypassed.length) banners.push(note("info", state.bypassed.length + " required form field(s) have no source and will be bypassed: " + state.bypassed.map((b) => b.name + " (" + b.form + ")").join(", ")));
  if (state.definition.obj_code !== "PRGM" || state.definition.parent_mode) banners.push(note("info", "The parent is a setting of the definition, not a mapping. ", el("a", { href: "/definition?definition=" + definitionId, text: "Check it there." })));
  fill($("banners"), banners);
  const c = state.counts;
  fill($("counts"), tag(c.mapped + " mapped", "green"), tag(c.discarded + " discarded"), tag(c.unmapped + " unmapped (not loaded)"), tag(c.calculated + " calculated", "blue"), tag(c.unsupported + " not supported"));
  drawGrid();
  drawUnsupported();
  count();
  $("btnUndo").disabled = state.blocked || !state.snapshot;
  ["btnSuggest", "btnDerived", "btnUpload"].forEach((id) => { $(id).disabled = state.blocked; });
  const on = (p) => !PAGES_AVAILABLE || PAGES_AVAILABLE.includes(p);
  const link = (path, text) => (on(path) ? el("a", { class: "btn", href: path + "?definition=" + definitionId, text }) : null);
  const select = state.rows.some((r) => { const t = r.target_ref && targetByRef(r.target_ref); return t && (t.class === "select" || t.class === "multi"); });
  fill($("next"), c.calculated ? link("/calculated-fields", "Review calculated fields") : null, select ? link("/options-mapping", "Map option values") : null, link("/field-validation", "Validate the data"));
}
function adopt(next) { state = next; edits = new Map(); suggested = new Map(); draw(); }
async function load(id) {
  definitionId = id;
  $("builder").hidden = true;
  clear($("downloaded"));
  setMsg("uploadMsg", "");
  adopt(await get("/api/fieldmap?" + qs({ definition_id: id })));
}

const removalList = (list) => el("ul", {}, list.map((r) => el("li", { text: "Removes " + r.count + " option mappings for " + r.target_name + " (from " + r.source_name + ")" })));
const changeWords = (d) => [["added", "mapped"], ["changed", "moved to another target"], ["removed", "unmapped"], ["discarded", "discarded"], ["restored", "no longer discarded"], ["derived_added", "derived fields added"], ["derived_removed", "derived fields removed"]]
  .filter(([k]) => d[k] && d[k].length).map(([k, w]) => d[k].length + " " + w);

async function apply() {
  const body = { definition_id: definitionId, rows: allRows() };
  let next;
  try { next = await post("/api/fieldmap/apply", body); }
  catch (e) {
    if (!(e.data && e.data.needs_confirm === "removals")) throw e;
    const ok = await dialog({ title: "Remove stored option mappings?", body: el("div", {}, removalList(e.data.option_removals), el("p", { text: "Undo does not bring them back. You can download them first on the Option values page." })), confirm: "Remove and apply", danger: true });
    if (!ok) return;
    next = await post("/api/fieldmap/apply", Object.assign({ approve_removals: true }, body));
  }
  adopt(next);
  setMsg("applyMsg", "Applied: " + (changeWords(next.applied).join(", ") || "no change") + ".", "ok");
}
async function suggestNow() {
  const d = await post("/api/fieldmap/suggest", { definition_id: definitionId, rows: allRows() });
  const found = Object.entries(d.suggestions);
  found.forEach(([uid, s]) => { setEdit(uid, { target_ref: s.target_ref }); suggested.set(uid, s.rule); });
  drawGrid();
  setMsg("applyMsg", found.length ? found.length + " suggestion(s), marked on their rows. Nothing is saved until Apply." : "No row had exactly one suggestion under the two rules.", found.length ? "warn" : null);
}

/* ---------- derived fields ---------- */
const partFields = () => state.rows.filter((r) => r.type !== "derived" && r.source_uid !== "__source_key__");
const expression = () => ({ parts, separator: $("dSep").value, empty: $("dEmpty").value });
function drawParts() {
  const names = new Map(partFields().map((r) => [r.source_uid, r.name]));
  fill($("parts"), table([{ text: "Order", num: true }, "Part", ""], parts.map((p, i) => el("tr", {}, tdn(i + 1), td(p.field ? ["Field: ", el("b", { text: names.get(p.field) || p.field })] : ["Text: ", el("code", { text: JSON.stringify(p.text) })]),
    td(button("Up", () => { if (i) { [parts[i - 1], parts[i]] = [parts[i], parts[i - 1]]; drawParts(); } }, "small"), " ", button("Remove", () => { parts.splice(i, 1); drawParts(); }, "small")))), { empty: "No part yet.", label: "Parts" }));
  clear($("preview"));
}
let partChoice = "";
function openBuilder(row) {
  editingDerived = row ? row.source_uid : "";
  parts = row ? row.expression.parts.map((p) => Object.assign({}, p)) : [];
  $("dName").value = row ? row.name : "";
  $("dSep").value = row ? row.expression.separator : " - ";
  $("dEmpty").value = row ? row.expression.empty : "skip";
  partChoice = "";
  fill($("partPick"), combo({ label: "Source field to add", placeholder: "Choose a source field", value: "", items: () => partFields().map((r) => ({ value: r.source_uid, text: r.name, sub: r.type_words })), onPick: (v) => { partChoice = v; } }));
  $("builder").hidden = false;
  drawParts();
  $("dName").focus();
}
async function previewDerived() {
  const t = editingDerived && current(editingDerived).target_ref;
  const d = await post("/api/fieldmap/derived/preview", { definition_id: definitionId, expression: expression(), target_ref: t || "name" });
  const long = d.preview.some((p) => p.too_long);
  fill($("preview"), el("p", {}, "Pattern: ", el("code", { text: d.words })), long ? note("warn", "A previewed value is longer than the target allows (" + d.max_length + "). The tool never shortens a value.") : null,
    table(["First selected records (on screen only)", { text: "Length", num: true }], d.preview.map((p) => el("tr", { class: p.too_long ? "yellow" : null }, td(p.value === null ? el("span", { class: "hint", text: "(no data)" }) : p.value), tdn(p.length))), { empty: "No record is selected.", label: "Preview" }));
}
async function keepEdits(fn) {
  const held = edits, marks = suggested;
  state = await fn();
  edits = new Map(Array.from(held).filter(([uid]) => rowOf(uid)));
  suggested = marks;
  draw();
}
async function saveDerived() {
  await keepEdits(() => post("/api/fieldmap/derived/save", { definition_id: definitionId, source_uid: editingDerived, name: $("dName").value, expression: expression() }));
  $("builder").hidden = true;
  setMsg("applyMsg", "Derived field saved. Choose its target and press Apply.", "ok");
}
async function removeDerived(row) {
  const asked = await post("/api/fieldmap/derived/delete", { definition_id: definitionId, source_uid: row.source_uid });
  if (!(await dialog({ title: "Remove " + row.name + "?", body: el("div", {}, el("p", { text: "The derived field and its target are removed." }), removalList(asked.option_removals)), confirm: "Remove", danger: true }))) return;
  edits.delete(row.source_uid);
  await keepEdits(() => post("/api/fieldmap/derived/delete", { definition_id: definitionId, source_uid: row.source_uid, confirm: true }));
}

/* ---------- download, upload, undo ---------- */
async function download(format) { offerFile("downloaded", await post("/api/fieldmap/download", { definition_id: definitionId, format, bom: $("bom").checked })); }
async function upload() {
  const file = await readFileInput($("upload"));
  const body = { definition_id: definitionId, text: file.text };
  const d = await post("/api/fieldmap/upload", body);
  const ok = await dialog({ title: "Overwrite the mapping with " + file.name + "?", confirm: "Overwrite the mapping", body: el("div", {},
    el("p", { text: d.accepted + " of " + d.rows + " row(s) accepted. The file replaces the whole mapping; a field that is not in it becomes unmapped." }),
    el("p", { text: "Changes: " + (changeWords(d.changes).join(", ") || "none") + "." }),
    d.changes.option_removals.length ? note("warn", removalList(d.changes.option_removals), "Undo does not bring option mappings back.") : null,
    d.rejected.length ? note("err", el("b", { text: "Rejected rows" }), el("ul", {}, d.rejected.slice(0, 50).map((r) => el("li", { text: "Row " + r.row + " (" + r.source + "): " + r.reason })))) : null,
    edits.size ? note("warn", "Your unapplied changes on this page will be lost.") : null) });
  if (!ok) return;
  const done = await post("/api/fieldmap/upload", Object.assign({ confirm: true }, body));
  adopt(done.state);
  $("upload").value = "";
  setMsg("uploadMsg", "Uploaded.", "ok");
}
async function undo() {
  if (!(await dialog({ title: "Undo the last overwrite?", body: el("p", { text: "The mapping as it was before the last upload is restored. Removed option mappings are not restored." }), confirm: "Restore" }))) return;
  adopt(await post("/api/fieldmap/undo", { definition_id: definitionId }));
  setMsg("uploadMsg", "Restored.", "ok");
}

initPage(async () => {
  const on = (id, fn) => $(id).addEventListener("click", (ev) => act(ev.target, async () => { await fn(); count(); }));
  $("btnApply").addEventListener("click", () => act(null, apply));
  $("btnSuggest").addEventListener("click", () => act(null, suggestNow));
  $("btnRevert").addEventListener("click", () => { edits = new Map(); suggested = new Map(); draw(); });
  $("btnDerived").addEventListener("click", () => openBuilder(null));
  $("btnCloseDerived").addEventListener("click", () => { $("builder").hidden = true; });
  $("btnAddField").addEventListener("click", () => { if (partChoice) { parts.push({ field: partChoice }); drawParts(); } });
  $("btnAddText").addEventListener("click", () => { if ($("partText").value) { parts.push({ text: $("partText").value }); $("partText").value = ""; drawParts(); } });
  $("btnPreview").addEventListener("click", (ev) => act(ev.target, previewDerived));
  $("btnSaveDerived").addEventListener("click", (ev) => act(ev.target, saveDerived));
  on("btnCsv", () => download("csv"));
  on("btnJson", () => download("json"));
  $("btnUpload").addEventListener("click", () => act(null, upload));
  $("btnUndo").addEventListener("click", () => act(null, undo));
  await definitionPicker($("picker"), load);
});

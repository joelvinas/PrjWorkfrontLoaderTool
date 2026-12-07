"use strict";
let state = null, definitionId = null, edits = new Map(), caseEdits = new Map();
const PAGE = 100;
const view = new Map();                        // target_ref -> {filter, page, selected:Set}
const editKey = (ref, value) => ref + "\u0001" + value;
const quoted = (v) => el("code", { class: "value", text: v });

function viewOf(ref) {
  if (!view.has(ref)) view.set(ref, { filter: "", page: 0, selected: new Set() });
  return view.get(ref);
}
function count() {
  dirty.count = edits.size + caseEdits.size;
  $("btnApply").disabled = !dirty.count;
  setMsg("applyMsg", dirty.count ? edits.size + " choice(s) and " + caseEdits.size + " setting(s) not applied" : "", dirty.count ? "warn" : null);
}
function choose(section, row, optionId) {
  const key = editKey(section.target_ref, row.value);
  if (optionId === (row.option_id || "")) edits.delete(key);
  else edits.set(key, { target_ref: section.target_ref, source_value: row.value, option_id: optionId });
  count();
}
const chosen = (section, row) => { const e = edits.get(editKey(section.target_ref, row.value)); return e ? e.option_id : row.option_id || ""; };
const optionItems = (section) => [{ value: "", text: "(not mapped)" }].concat(section.options.map((o) => ({ value: o.option_id, text: o.name })));

function spellings(row) {
  if (!row.spellings.length) return "0";
  return el("details", {}, el("summary", { text: String(row.spellings.length) }), el("ul", {}, row.spellings.map((s) => el("li", {}, quoted(s.spelling), " : " + num(s.records) + " (" + s.pct + ")"))));
}
function drawGrid(section, host) {
  const v = viewOf(section.target_ref);
  const all = section.rows.filter((r) => !v.filter || r.value.toLowerCase().includes(v.filter.toLowerCase()));
  const pages = Math.max(1, Math.ceil(all.length / PAGE));
  v.page = Math.min(v.page, pages - 1);
  const shown = all.slice(v.page * PAGE, (v.page + 1) * PAGE);
  const rows = shown.map((r) => {
    const mark = el("input", { type: "checkbox", "aria-label": "Select " + r.value, checked: v.selected.has(r.value), onchange: (ev) => { if (ev.target.checked) v.selected.add(r.value); else v.selected.delete(r.value); drawBulk(); } });
    const gone = r.stored && r.option_id && !section.options.some((o) => o.option_id === r.option_id);
    const pick = combo({ label: "Destination option for " + r.value, placeholder: gone ? "(the stored option no longer exists)" : "(not mapped)", value: gone && !edits.has(editKey(section.target_ref, r.value)) ? "" : chosen(section, r),
      items: () => optionItems(section), onPick: (id) => { choose(section, r, id); drawGrid(section, host); } });
    const color = r.status === "mapped" ? "green" : r.status === "unresolved" || r.status === "gone" ? "red" : "yellow";
    return el("tr", { class: edits.has(editKey(section.target_ref, r.value)) ? "changed" : null },
      td(mark), td(quoted(r.value)), td(spellings(r)), tdn(num(r.records) + " (" + r.pct + ")"),
      td(tag(r.status_words, color), r.reason_words ? el("span", { class: "sub", text: r.reason_words }) : null, r.flagged ? tag("flagged", "yellow") : null),
      td(pick), td(r.stored ? button("Remove", (ev) => act(ev.target, () => remove({ mode: "one", target_ref: section.target_ref, source_value: r.value })), "small") : null));
  });
  const bulk = el("div", { class: "row" });
  function drawBulk() {
    let option = "";
    fill(bulk, el("span", { text: v.selected.size + " selected" }),
      v.selected.size ? [combo({ label: "Option for the selected rows", placeholder: "One option for the selected rows", items: () => optionItems(section), onPick: (id) => { option = id; } }),
        button("Use for the selected rows", () => { section.rows.filter((r) => v.selected.has(r.value)).forEach((r) => choose(section, r, option)); v.selected.clear(); drawGrid(section, host); }, "small")] : null,
      button("Select all shown", () => { shown.forEach((r) => v.selected.add(r.value)); drawGrid(section, host); }, "small"),
      v.selected.size ? button("Clear the selection", () => { v.selected.clear(); drawGrid(section, host); }, "small") : null,
      pages > 1 ? [button("Previous", () => { v.page -= 1; drawGrid(section, host); }, "small", { disabled: v.page === 0 }), el("span", { text: "page " + (v.page + 1) + " of " + pages }),
        button("Next", () => { v.page += 1; drawGrid(section, host); }, "small", { disabled: v.page >= pages - 1 })] : null);
  }
  drawBulk();
  fill(host, section.rows.length ? [bulk, table(["Select", "Source value", "Spellings", { text: "Records (n, %)", num: true }, "Status", "Destination option", ""], rows, { label: "Values of " + section.name })]
    : note("ok", "No conflicts: every value of this field resolves by the fixed rules."));
}

const HOW = { exact: "exact", trim: "trim only", case: "case change" };
function drawSection(s) {
  const host = el("div", {});
  const box = el("input", { type: "checkbox", checked: caseEdits.has(s.target_ref) ? caseEdits.get(s.target_ref) : s.case_sensitive,
    onchange: (ev) => { if (ev.target.checked === s.case_sensitive) caseEdits.delete(s.target_ref); else caseEdits.set(s.target_ref, ev.target.checked); count(); } });
  const c = s.counts;
  const head = el("h3", {}, s.source_name + " → ", nameLabel(s.name, s.label), " ", el("span", { class: "hint", text: s.data_type + " / " + s.display_type }),
    c ? tag(c.unresolved ? c.unresolved + " unresolved" : "validated", c.unresolved ? "red" : s.automatic.some((a) => a.how === "case") ? "yellow" : "green") : null);
  const options = el("div", { class: "row" }, el("span", { text: "Options read: " + when(s.options_at) + (s.options ? " (" + s.options.length + ")" : "") }),
    button("Refresh options", (ev) => act(ev.target, async () => { await post("/api/options/refresh", { parameter_id: s.target_ref }); await reload(); }), "small"),
    el("label", {}, box, " Case-sensitive (applied with Apply)"));
  if (s.error) return el("section", { class: "card", "data-ref": s.target_ref }, head, options, note("err", s.error));
  const filter = el("input", { type: "text", "aria-label": "Filter values of " + s.name, placeholder: "Filter values", value: viewOf(s.target_ref).filter, oninput: (ev) => { viewOf(s.target_ref).filter = ev.target.value; viewOf(s.target_ref).page = 0; drawGrid(s, host); } });
  drawGrid(s, host);
  return el("section", { class: "card", "data-ref": s.target_ref }, head, options,
    el("div", { class: "row" }, tag(c.distinct + " distinct value(s)"), tag(c.automatic + " resolved automatically", "green"), tag(c.mapped + " mapped by you", "green"),
      tag(c.unresolved + " unresolved", c.unresolved ? "red" : null), tag(c.flagged + " flagged for removal", c.flagged ? "yellow" : null),
      tag("records affected: " + num(c.records_affected) + " (" + c.records_affected_pct + ")", c.records_affected ? "red" : null)),
    s.rows.length > 10 ? filter : null, host,
    el("details", {}, el("summary", { text: "Resolved automatically (" + s.automatic.length + " spelling(s), nothing stored)" }),
      table(["Source spelling", "Becomes", "How", { text: "Records (n, %)", num: true }], s.automatic.map((a) => el("tr", { class: a.how === "case" ? "yellow" : null }, td(quoted(a.spelling)), td(quoted(a.option)), td(HOW[a.how]), tdn(num(a.records) + " (" + a.pct + ")"))), { label: "Resolved automatically" })),
    s.rows.some((r) => r.stored) ? button("Remove all stored mappings of this field", (ev) => act(ev.target, () => remove({ mode: "field", target_ref: s.target_ref })), "danger small") : null);
}
function draw() {
  fill($("banners"), state.pulled.length ? note("info", "Options were just read from Workfront for: " + state.pulled.join(", ")) : null,
    note("info", "File: " + state.file + " (" + shortSha(state.sha256) + "). " + num(state.total) + " records in the file, " + num(state.selected) + " selected. Percentages are of all records in the file."));
  fill($("fields"), state.fields.length ? state.fields.map(drawSection) : el("section", { class: "card" }, el("p", { text: "No choice field is mapped. A boolean going into a drop-down is paired on the Validation page." })));
  $("btnFlagged").disabled = !state.fields.some((s) => s.rows.some((r) => r.flagged));
  count();
}
async function reload() { state = await get("/api/options-map?" + qs({ definition_id: definitionId })); draw(); }
async function load(id) {
  definitionId = id; edits = new Map(); caseEdits = new Map(); view.clear(); state = null;
  clear($("fields")); clear($("banners")); clear($("downloaded")); setMsg("uploadMsg", "");
  $("toValidation").href = "/field-validation?definition=" + id;
  $("toMapping").href = "/field-mapping?definition=" + id;
  const d = (await get("/api/definition?" + qs({ definition_id: id }))).definition;
  if (blockers($("blockers"), d.problems.filter((p) => p.blocks))) { count(); return; }
  fill($("fields"), note("info", "Reading the file..."));
  try { await reload(); } catch (e) { clear($("fields")); throw e; }
}
async function apply() {
  const body = { definition_id: definitionId, changes: Array.from(edits.values()), case_sensitive: Object.fromEntries(caseEdits) };
  const next = await post("/api/options-map/apply", body);
  state = next; edits = new Map(); caseEdits = new Map(); draw();
  const a = next.applied;
  setMsg("applyMsg", "Applied: " + a.added + " added, " + a.changed + " changed, " + a.cleared + " cleared" + (a.settings ? ", " + a.settings + " setting(s)" : "") + ".", "ok");
}
async function remove(what) {
  const asked = await post("/api/options-map/remove", Object.assign({ definition_id: definitionId }, what));
  if (!(await dialog({ title: "Remove " + asked.count + " stored mapping(s)?", body: el("p", { text: "They are deleted from the tool's database. Nothing changes in Workfront or in your file." }), confirm: "Remove", danger: true }))) return;
  state = await post("/api/options-map/remove", Object.assign({ definition_id: definitionId, confirm: true }, what));
  edits = new Map(); draw();
}
async function download(format) { offerFile("downloaded", await post("/api/options-map/download", { definition_id: definitionId, format, bom: $("bom").checked })); }
async function upload() {
  const file = await readFileInput($("upload"));
  const body = { definition_id: definitionId, text: file.text };
  const d = await post("/api/options-map/upload", body);
  const ok = await dialog({
    title: d.empty ? "Remove all stored option mappings?" : "Overwrite the stored option mappings?", confirm: d.empty ? "Remove them" : "Overwrite", danger: d.empty || d.removed > 0,
    body: el("div", {}, el("p", { text: d.empty ? "The file has no data rows. This removes " + d.stored + " stored option mappings." : d.added + " added, " + d.changed + " changed, " + d.removed + " removed (stored ones absent from the file), " + d.skipped + " row(s) with no option skipped." }),
      d.rejected.length ? note("err", el("b", { text: "Rejected rows" }), el("ul", {}, d.rejected.slice(0, 50).map((r) => el("li", {}, "Row " + r.row + " ", quoted(r.value), ": " + r.reason)))) : null,
      d.stored ? el("p", {}, button("Download the current set first", (ev) => act(ev.target, () => download("csv")), "small")) : null),
  });
  if (!ok) return;
  await post("/api/options-map/upload", Object.assign({ confirm: true }, body));
  $("upload").value = ""; edits = new Map(); await reload(); setMsg("uploadMsg", "Uploaded.", "ok");
}

initPage(async () => {
  $("btnApply").addEventListener("click", () => act(null, apply));
  $("btnAgain").addEventListener("click", (ev) => act(ev.target, async () => { await reload(); }));
  $("btnFlagged").addEventListener("click", () => act(null, () => remove({ mode: "flagged" })));
  $("btnCsv").addEventListener("click", (ev) => act(ev.target, () => download("csv")));
  $("btnJson").addEventListener("click", (ev) => act(ev.target, () => download("json")));
  $("btnUpload").addEventListener("click", () => act(null, upload));
  await definitionPicker($("picker"), load);
});

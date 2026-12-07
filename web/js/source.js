"use strict";
let overview = null, chosen = null, current = null;
const edits = new Map();

function drawFiles() {
  $("folder").textContent = overview.folder;
  fill($("files"), table(["File", { text: "Size", num: true }, "Modified", "SHA-256 fingerprint", ""],
    overview.files.map((f) => el("tr", {}, td(f.name), tdn(fmtBytes(f.size)), td(when(f.modified_at)), td(el("code", { text: shortSha(f.sha256) })), td(button("Choose", (ev) => act(ev.target, () => choose(f.path)), "small")))),
    { empty: "No CSV or JSON files yet. Put files in the folder above and press Rescan.", label: "Data files" }));
  fill($("sources"), table(["Label", "Table", "File", "Schema from", { text: "Records", num: true }, "File state", ""],
    overview.sources.map((s) => el("tr", { class: s.status.state === "same" ? "green" : "red" }, td(s.label), td(s.table_name || ""), td(el("code", { class: "path", text: s.file_path })), td(s.schema_origin.replace("_", " ")), tdn(num(s.record_count)),
      td(s.status.state === "same" ? tag("unchanged", "green") : tag(s.status.message, "red")), td(button("Open", (ev) => act(ev.target, () => open_(s.source_id)), "small")))),
    { empty: "No source loaded yet.", label: "Sources" }));
}
async function rescan() { overview = await get("/api/source/files"); drawFiles(); }

async function choose(path) {
  chosen = await post("/api/source/inspect", { path });
  $("schemaCard").hidden = false;
  fill($("chosen"), note("info", el("b", { text: chosen.path }), el("div", { text: chosen.kind.toUpperCase() + ", " + fmtBytes(chosen.facts.size) + ", modified " + when(chosen.facts.modified_at) + ", SHA-256 fingerprint " + chosen.facts.sha256 })),
    chosen.notes.map((n) => note("warn", n)));
  fill($("dataTable"), chosen.tables.map((t) => el("option", { value: t.table_id, text: t.name + " (" + num(t.records) + " records, " + t.columns.length + " fields)" })));
  $("schemaCard").scrollIntoView({ block: "nearest" });
}
const origin = () => document.querySelector("input[name=origin]:checked").value;
function routes() { $("routeSchemaFile").hidden = origin() !== "schema_file"; $("routeAirtable").hidden = origin() !== "airtable"; }
const airtableBody = () => ({ schema_path: $("airtablePath").value, schema_text: $("airtableText").value });
async function readTables() {
  const d = await post("/api/source/schema-tables", airtableBody());
  fill($("schemaTable"), d.tables.map((t) => el("option", { value: t.table_id, text: t.name + " (" + t.field_count + " fields)" })));
  matchTable();
}
function matchTable() {
  const id = $("schemaTable").value;
  if (chosen && chosen.tables.some((t) => t.table_id === id)) $("dataTable").value = id;
}
async function load() {
  if (origin() === "airtable" && !$("schemaTable").value) await readTables();
  const body = Object.assign({ path: chosen.path, origin: origin(), data_table_id: $("dataTable").value, label: $("label").value },
    origin() === "schema_file" ? { schema_path: $("schemaFile").value } : {}, origin() === "airtable" ? Object.assign(airtableBody(), { schema_table_id: $("schemaTable").value }) : {});
  const d = await post("/api/source/create", body);
  await rescan(); show(d);
}

async function open_(id) { show(await get("/api/source?" + qs({ source_id: id }))); }
function show(d) {
  current = d; edits.clear(); dirty.count = 0;
  $("detailCard").hidden = false;
  const s = d.source;
  $("detailTitle").textContent = "Schema of " + s.label;
  const st = d.status;
  if (st.state === "changed") {
    fill($("detailStatus"), note("err", el("b", { text: st.message }),
      table(["", "SHA-256 fingerprint", "Size", "Modified"], [
        el("tr", {}, td("Baseline (" + when(st.baseline.baseline_at) + ")"), td(el("code", { text: st.baseline.sha256 })), td(fmtBytes(st.baseline.size)), td(when(st.baseline.modified_at))),
        el("tr", {}, td("Now"), td(el("code", { text: st.current.sha256 })), td(fmtBytes(st.current.size)), td(when(st.current.modified_at)))], { plain: true }),
      el("div", { class: "row" }, button("Accept change", (ev) => act(ev.target, () => rebase("/api/source/accept", {})), "primary"), reselect())));
  } else if (st.state === "missing") fill($("detailStatus"), note("err", st.message, el("div", { class: "row" }, reselect())));
  else fill($("detailStatus"), note("ok", "The file matches the baseline taken " + when(st.baseline.baseline_at) + "."));
  fill($("detailInfo"), el("p", { class: "hint", text: s.file_path + " | table " + (s.table_name || s.table_id) + " | " + num(s.record_count) + " records | " + d.counts.value + " value, " + d.counts.calculated + " calculated, " + d.counts.unsupported + " not supported" }),
    d.used_by.length ? el("p", { class: "hint", text: "Read by: " + d.used_by.map((u) => u.name).join(", ") }) : null);
  grid();
}
function reselect() {
  const inp = el("input", { type: "text", class: "wide", "aria-label": "Path of another file", placeholder: "Path of another file" });
  return el("span", { class: "row grow" }, inp, button("Reselect", (ev) => act(ev.target, () => rebase("/api/source/reselect", { path: inp.value }))));
}
async function rebase(path, extra) {
  const d = await post(path, Object.assign({ source_id: current.source.source_id }, extra));
  await rescan(); show(d);
  const w = d.warnings, parts = [["Added fields", w.added], ["Removed fields", w.removed], ["Values that now look different", w.retyped]].filter((p) => p[1].length);
  $("detailStatus").appendChild(parts.length ? note("warn", el("b", { text: "Check the mapping." }), parts.map((p) => el("div", { text: p[0] + ": " + p[1].join("; ") }))) : note("info", "No field was added, removed or retyped."));
}
function change(uid, key, value) {
  const e = edits.get(uid) || { source_uid: uid };
  e[key] = value; edits.set(uid, e);
  dirty.count = edits.size; $("btnApply").disabled = false; setMsg("applyMsg", edits.size + " field(s) changed, not applied.", "warn");
}
function grid() {
  $("btnApply").disabled = true; setMsg("applyMsg", "");
  const words = overview.type_words;
  const rows = current.fields.map((f) => {
    const v = (k) => (edits.get(f.source_uid) && k in edits.get(f.source_uid) ? edits.get(f.source_uid)[k] : f[k]);
    const type = el("select", { "aria-label": "Type of " + f.name }, overview.types.map((t) => el("option", { value: t, text: words[t] || t })));
    type.value = v("type");
    const klass = el("select", { "aria-label": "Class of " + f.name }, [["value", "Value field"], ["calculated", "Calculated"], ["unsupported", "Not supported"]].map(([a, b]) => el("option", { value: a, text: b })));
    klass.value = v("field_class");
    const extra = el("div");
    const drawExtra = () => {
      if (klass.value === "calculated") fill(extra, el("textarea", { rows: 2, "aria-label": "Formula of " + f.name, placeholder: "Formula as the source states it (optional)", value: v("source_expression") || "", oninput: (ev) => change(f.source_uid, "source_expression", ev.target.value) }));
      else if (klass.value === "unsupported") fill(extra, el("div", { class: "hint", text: f.looks_up || f.unsupported_reason || "Not supported." }),
        ["lookup", "rollup"].includes(type.value) && current.source.schema_origin !== "airtable" ? el("div", { class: "row" },
          el("input", { type: "text", placeholder: "Table looked up", "aria-label": "Table looked up", value: v("lookup_table") || "", oninput: (ev) => change(f.source_uid, "lookup_table", ev.target.value) }),
          el("input", { type: "text", placeholder: "Field looked up", "aria-label": "Field looked up", value: v("lookup_field") || "", oninput: (ev) => change(f.source_uid, "lookup_field", ev.target.value) })) : null);
      else clear(extra);
    };
    type.addEventListener("change", () => { change(f.source_uid, "type", type.value); const c = ["calculated"].includes(type.value) ? "calculated" : ["lookup", "rollup", "linked", "count", "button", "attachment"].includes(type.value) ? "unsupported" : "value"; klass.value = c; change(f.source_uid, "field_class", c); drawExtra(); });
    klass.addEventListener("change", () => { change(f.source_uid, "field_class", klass.value); drawExtra(); });
    drawExtra();
    return el("tr", {}, td(el("span", { class: "primaryname", text: f.name }), el("span", { class: "sub" }, el("code", { text: f.source_uid }))), td(type, el("span", { class: "sub", text: f.source_type_raw && f.source_type_raw !== f.type ? "source type " + f.source_type_raw : "" })),
      td(klass), td(el("input", { type: "checkbox", "aria-label": "Discard " + f.name, checked: v("discard"), onchange: (ev) => change(f.source_uid, "discard", ev.target.checked) })), td(extra), td(el("span", { class: "hint", text: f.type_rule || "" })));
  });
  fill($("schemaGrid"), table(["Field", "Type", "Class", "Discard", "Formula or lookup", "Why this type"], rows, { label: "Schema editor" }));
}
async function importSchema() {
  const d = await post("/api/airtable/import", {});
  $("airtablePath").value = d.manifest;
  $("airtableText").value = "";
  fill($("schemaTable"), d.tables.map((t) => el("option", { value: t.table_id, text: t.name + " (" + t.field_count + " fields)" })));
  matchTable();
  fill($("importMsg"), note("ok", "Imported the schema of base " + d.base_id + ": " + d.tables.length + " table(s), saved to " + d.manifest + " (SHA-256 fingerprint " + shortSha(d.sha256) + "). Pick the table, then Load schema.",
    d.previous_kept_as ? el("div", { text: "The earlier manifest was kept as " + d.previous_kept_as }) : null));
}
initPage(async (status) => {
  fill($("importHost"), el("div", { class: "row" }, button("Import schema from Airtable", (ev) => act(ev.target, importSchema), "primary", { id: "btnImport", disabled: !status.config.airtable_token }),
    el("span", { class: "hint", text: status.config.airtable_token ? "One read-only call for the tables of base " + (status.config.airtable_base_id || "(not set)") + ". No records are fetched." : "To use this, put an Airtable token and base ID in config.json." })),
    el("div", { id: "importMsg" }));
  await rescan();
  document.querySelectorAll("input[name=origin]").forEach((r) => r.addEventListener("change", routes));
  $("btnRescan").addEventListener("click", (ev) => act(ev.target, rescan));
  $("btnUsePath").addEventListener("click", (ev) => act(ev.target, () => choose($("path").value)));
  $("btnTables").addEventListener("click", (ev) => act(ev.target, readTables));
  $("schemaTable").addEventListener("change", matchTable);
  $("btnLoad").addEventListener("click", (ev) => act(ev.target, load));
  $("btnApply").addEventListener("click", (ev) => act(ev.target, async () => { const d = await post("/api/source/fields", { source_id: current.source.source_id, fields: Array.from(edits.values()) }); dirty.count = 0; show(d); setMsg("applyMsg", "Applied " + d.applied + " change(s).", "ok"); }));
  $("btnDelete").addEventListener("click", (ev) => act(ev.target, async () => {
    const id = current.source.source_id;
    await post("/api/source/delete", { source_id: id });
    if (!(await dialog({ title: "Remove this source?", body: el("p", { text: "Its stored schema is removed from the tool. The file on disk is not touched." }), confirm: "Remove", danger: true }))) return;
    overview = await post("/api/source/delete", { source_id: id, confirm: true }); dirty.count = 0; $("detailCard").hidden = true; drawFiles();
  }));
  const wanted = new URLSearchParams(location.search).get("source");
  if (wanted) await open_(wanted);
});

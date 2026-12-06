"use strict";
let state = null, checked = null, definitionId = null, edits = new Map(), openRows = new Set();
const COLOR = { green: "green", yellow: "yellow", red: "red" };
const quoted = (v) => el("code", { class: "value", text: v });
const onPage = (p) => !PAGES_AVAILABLE || PAGES_AVAILABLE.includes(p);

function count() {
  dirty.count = edits.size;
  $("btnApply").disabled = !edits.size;
  setMsg("applyMsg", edits.size ? "Settings of " + edits.size + " field(s) not applied" : "", edits.size ? "warn" : null);
}
const editOf = (ref) => { if (!edits.has(ref)) edits.set(ref, { target_ref: ref }); return edits.get(ref); };
function setSetting(field, key, value) { const e = editOf(field.target_ref); e.settings = Object.assign({}, e.settings, { [key]: value }); count(); }
function setField(field, key, value) { editOf(field.target_ref)[key] = value; count(); }
function setting(field, key) { const e = edits.get(field.target_ref); return e && e.settings && key in e.settings ? e.settings[key] : field.settings[key]; }

function summaryBar() {
  const run = state.run;
  if (!run) { fill($("summary"), note("info", "This definition has not been checked yet. Press Run check.")); return; }
  const p = state.percent;
  const verdict = state.stale.length ? note("warn", el("b", { text: "This result is stale: " }), state.stale.join("; ") + ". Run the check again.")
    : run.fields_red ? note("err", el("b", { text: "Not ready: " + run.fields_red + " field(s) are red." }))
      : state.needs_acknowledgement ? note(run.acknowledged_warnings ? "ok" : "warn", el("b", { text: "Ready, with warnings to read." }),
        el("label", {}, el("input", { type: "checkbox", id: "ack", checked: !!run.acknowledged_warnings, onchange: (ev) => act(null, () => acknowledge(ev.target.checked)) }), " I have read the warnings"))
        : note("ok", el("b", { text: "Ready." }));
  const share_ = (k) => num(run[k]) + " (" + p[k] + ")";
  fill($("summary"), verdict,
    el("div", { class: "row" }, tag("records in the file: " + num(run.rows_total)), tag("selected: " + share_("rows_selected")), tag("with a problem: " + share_("rows_with_problem"), run.rows_with_problem ? "red" : null),
      tag("warnings only: " + share_("rows_with_warning_only"), run.rows_with_warning_only ? "yellow" : null), tag("fully clean: " + share_("rows_clean"), "green"), tag("need a bypass: " + share_("rows_bypassed"))),
    el("div", { class: "row" }, tag(run.fields_green + " green", "green"), tag(run.fields_yellow + " yellow", "yellow"), tag(run.fields_red + " red", "red")),
    state.file ? el("p", { class: "hint", text: "File " + state.file.path + " (" + shortSha(run.source_sha256) + "), checked " + when(run.run_at) }) : null,
    state.calc_fields_undecided ? note("warn", state.calc_fields_undecided + " calculated source field(s) have no decision. ", el("a", { href: "/calculated-fields?definition=" + definitionId, text: "Decide" })) : null,
    state.unsupported_fields ? note("info", state.unsupported_fields + " source field(s) are not supported and are not loaded.") : null,
    checked && checked.pulled.length ? note("info", "Options were just read from Workfront for: " + checked.pulled.join(", ")) : null,
    checked && checked.refreshed_forms.length ? note("info", "Forms refreshed by the once-a-day check: " + checked.refreshed_forms.join(", ")) : null,
    checked ? Object.entries(checked.refresh_problems).map(([name, m]) => note("warn", "Form " + name + " could not be refreshed: " + m)) : null);
}

function settingsBox(f) {
  if (!f.settings) return null;
  const out = [];
  const text = (key, label, size) => el("label", { class: "field" }, label, el("input", { type: "text", value: String(setting(f, key)), size: size || 6, oninput: (ev) => setSetting(f, key, ev.target.value) }));
  const tick = (key, label) => el("label", {}, el("input", { type: "checkbox", checked: !!setting(f, key), onchange: (ev) => setSetting(f, key, ev.target.checked) }), " " + label);
  const choose = (label, value, items, onchange) => { const s = el("select", {}, items.map(([v, w]) => el("option", { value: v, text: w }))); s.value = value; s.addEventListener("change", () => onchange(s.value)); return el("label", { class: "field" }, label, s); };
  const words = (key, label) => el("label", { class: "field" }, label, el("input", { type: "text", class: "wide", value: [].concat(setting(f, key)).join(", "), oninput: (ev) => setSetting(f, key, ev.target.value.split(",")) }));
  const caseBox = () => { const e = edits.get(f.target_ref); return el("label", {}, el("input", { type: "checkbox", checked: e && "case_sensitive" in e ? e.case_sensitive : f.case_sensitive, onchange: (ev) => setField(f, "case_sensitive", ev.target.checked) }), " Case-sensitive"); };
  if (f.converter === "multi_select") out.push(text("delimiter", "Delimiter", 3));
  if (f.converter === "single_select" || f.converter === "multi_select") out.push(caseBox());
  if (f.converter === "number") out.push(choose("Decimal separator", setting(f, "decimal_separator"), [[".", "period"], [",", "comma"]], (v) => setSetting(f, "decimal_separator", v)), tick("percent_as_fraction", "Send a percent as a fraction (12.5% as 0.125)"));
  if (f.converter === "boolean" || f.converter === "boolean_dropdown") out.push(words("true_words", "Words for true"), words("false_words", "Words for false"));
  if (f.converter === "boolean") out.push(tick("blank_as_false", "Treat blank as false"));
  if (f.converter === "boolean_dropdown" && f.options) {
    const items = [["", "(automatic pair)"]].concat(f.options.map((o) => [o.option_id, o.name]));
    const e = edits.get(f.target_ref) || {};
    out.push(choose("Option for true", "bool_true" in e ? e.bool_true : f.bool_true || "", items, (v) => setField(f, "bool_true", v)),
      choose("Option for false", "bool_false" in e ? e.bool_false : f.bool_false || "", items, (v) => setField(f, "bool_false", v)));
  }
  if (f.converter === "date") {
    const d = f.date;
    const items = [["", d.iso ? "(automatic: ISO 8601)" : "(not confirmed)"]].concat(d.choices.map((c) => [c.format, c.words]));
    if (setting(f, "date_format") && !d.choices.some((c) => c.format === setting(f, "date_format"))) items.push([setting(f, "date_format"), "(the saved format no longer fits every value)"]);
    out.push(choose("Source date format", setting(f, "date_confirmed") ? setting(f, "date_format") : "", items, (v) => { setSetting(f, "date_format", v); setSetting(f, "date_confirmed", !!v); }),
      text("time_zone", "Time zone for times with none", 7), text("pivot_year", "Two-digit year pivot", 3),
      choose("Spreadsheet date system", setting(f, "date_system"), [["1900", "1900"], ["1904", "1904"]], (v) => setSetting(f, "date_system", v)),
      !d.choices.length && !d.iso ? note("err", "No format in the list reads every value. Fix the values in the file, or change a setting and run the check again.") : null,
      d.preview.length && d.choices.length ? table(["Value (on screen only)"].concat(d.choices.map((c) => c.words)), d.preview.map((p) => el("tr", {}, td(quoted(p.value)), d.choices.map((c) => td(p.read[c.format] || "")))), { plain: true }) : null);
  }
  return out.length ? el("div", {}, el("h4", { text: "Converter settings (saved with Apply)" }), el("div", { class: "row" }, out)) : null;
}

function detail(f) {
  return el("div", { class: "detail" },
    f.rule ? el("p", {}, el("b", { text: "Rule: " }), f.rule) : null,
    f.notes.map((n) => note(f.status === "red" ? "err" : "warn", n)),
    f.error ? note("err", f.error) : null,
    f.issues.length ? table(["Problem", { text: "Records (n, %)", num: true }, "Examples (on screen only)"], f.issues.map((i) => el("tr", {}, td(i.words), tdn(num(i.records) + " (" + i.pct + ")"), td(i.examples.map((x) => [quoted(x), " "])))), { plain: true }) : null,
    el("p", { class: "hint", text: "Changed by a rule: " + f.rows_converted + " (" + f.pct.rows_converted + "). Trim only: " + f.rows_trim_changed + ". Case changes: " + f.rows_case_changed + " (" + f.pct.rows_case_changed + "). By your option mappings: " + f.rows_user_mapped + (f.repeats ? ". Records with a repeated option listed once: " + f.repeats : "") + "." }),
    f.cases.length ? el("div", {}, el("ul", {}, f.cases.map((c) => el("li", {}, quoted(c.from), " became ", quoted(c.to), ": " + c.records + " (" + c.pct + ")"))), el("p", { class: "hint", text: "This field has a Case-sensitive checkbox below." })) : null,
    f.unresolved.length ? el("details", {}, el("summary", { text: f.distinct_unresolved + " unresolved value(s), " + f.rows_unresolved + " record(s) (" + f.pct.rows_unresolved + ")" }),
      table(["Value", "Reason", { text: "Records (n, %)", num: true }], f.unresolved.map((u) => el("tr", {}, td(quoted(u.value)), td(u.reason), tdn(num(u.records) + " (" + u.pct + ")"))), { plain: true }),
      el("p", {}, el("a", { href: "/options-mapping?definition=" + definitionId, text: "Map these on Option values" }))) : null,
    f.options ? el("details", {}, el("summary", { text: "Valid options (" + f.options.length + "), read " + when(f.options_at) }), el("p", {}, f.options.map((o) => [tag(o.name), " "])),
      button("Refresh options", (ev) => act(ev.target, async () => { await post("/api/options/refresh", { parameter_id: f.target_ref }); await run(); }), "small")) : null,
    f.expression ? el("details", {}, el("summary", { text: "The target's calculation" }), el("pre", { text: f.expression })) : null,
    settingsBox(f));
}

function nc(n, p) { return tdn(num(n) + (n ? " (" + p + ")" : "")); }
function drawGrid() {
  if (!checked) {
    const rows = (state.results || []).map((r) => el("tr", { class: r.status }, td(r.target_ref), td(tag(r.status, COLOR[r.status])), tdn(r.rows_problem), tdn(r.rows_warning), tdn(r.rows_blank_bypassed), tdn(r.rows_ok)));
    fill($("grid"), state.run ? [el("p", { class: "hint", text: "The stored counts of the last check. Run the check to see fields by name, the detail of each and the settings." }),
      table(["Target (ID)", "Status", { text: "Problems", num: true }, { text: "Warnings", num: true }, { text: "Bypassed", num: true }, { text: "OK", num: true }], rows, { label: "Stored counts" })] : null);
    return;
  }
  const body = [];
  checked.fields.forEach((f) => {
    const open = openRows.has(f.target_ref);
    const toggle = button(open ? "Hide" : "Detail", () => { if (open) openRows.delete(f.target_ref); else openRows.add(f.target_ref); drawGrid(); }, "small", { "aria-expanded": String(open) });
    body.push(el("tr", { class: f.status === "green" ? null : f.status, "data-ref": f.target_ref }, td(f.source_name || el("span", { class: "hint", text: "(no source)" })), td(nameLabel(f.name, f.label)),
      td(f.data_type + (f.display_type ? " / " + f.display_type : "")), td(f.converter_words || "", f.required ? el("span", { class: "sub", text: f.required === "native" ? "required" : "required on form" }) : null),
      td(tag(f.status, COLOR[f.status]), f.calc_class ? tag(f.calc_class === "self" ? "calculated (self-referential)" : "calculated", f.calc_class === "self" ? "green" : "yellow") : null),
      nc(f.rows_problem, f.pct.rows_problem), nc(f.rows_warning, f.pct.rows_warning), nc(f.rows_blank_bypassed, f.pct.rows_blank_bypassed), nc(f.rows_ok, f.pct.rows_ok), td(toggle)));
    if (open) body.push(el("tr", {}, el("td", { colspan: 10 }, detail(f))));
  });
  const win = $("grid").querySelector(".tablewin");
  const top = win ? win.scrollTop : 0;
  fill($("grid"), table(["Source field", "Target field", "dataType / displayType", "Conversion", "Status", { text: "Records with a problem", num: true }, { text: "Warnings", num: true }, { text: "No data, bypassed", num: true }, { text: "OK", num: true }, ""], body, { empty: "No field is mapped.", label: "Validation by field" }));
  $("grid").querySelector(".tablewin").scrollTop = top;
}
function draw() {
  blockers($("blockers"), state.definition.problems);
  summaryBar();
  drawGrid();
  const links = [["/options-mapping", "Option values"], ["/field-mapping", "Field mapping"], ["/load", "Continue to Load"]].filter(([p]) => onPage(p));
  fill($("next"), links.map(([p, text]) => el("a", { class: "btn", href: p + "?definition=" + definitionId, text })));
  count();
}
async function run() {
  setMsg("runMsg", "Checking...");
  try {
    checked = await post("/api/validation/run", { definition_id: definitionId });
  } catch (e) { setMsg("runMsg", ""); throw e; }
  state = checked; edits = new Map(); checked.fields.filter((f) => f.status === "red").slice(0, 3).forEach((f) => openRows.add(f.target_ref));
  draw(); setMsg("runMsg", "Checked.", "ok");
}
async function acknowledge(yes) { state = await post("/api/validation/acknowledge", { definition_id: definitionId, validation_run_id: state.run.validation_run_id, acknowledged: yes }); draw(); }
async function load(id) {
  definitionId = id; edits = new Map(); openRows = new Set(); checked = null; clear($("reportFile")); setMsg("runMsg", "");
  state = await get("/api/validation?" + qs({ definition_id: id }));
  $("btnRun").disabled = state.definition.problems.some((p) => p.blocks);
  draw();
}

initPage(async () => {
  $("btnRun").addEventListener("click", (ev) => act(ev.target, async () => {
    if (edits.size && !(await dialog({ title: "Unapplied settings", body: el("p", { text: "Settings were changed and not applied. Run the check without them?" }), confirm: "Run without them" }))) return;
    await run();
  }));
  $("btnApply").addEventListener("click", () => act(null, async () => {
    checked = await post("/api/validation/settings", { definition_id: definitionId, changes: Array.from(edits.values()) });
    state = checked; edits = new Map(); draw(); setMsg("applyMsg", "Applied and checked again.", "ok");
  }));
  $("btnOptions").addEventListener("click", (ev) => act(ev.target, async () => {
    if (!checked) await run();
    for (const f of checked.fields.filter((x) => x.options)) await post("/api/options/refresh", { parameter_id: f.target_ref });
    await run();
  }));
  $("btnReport").addEventListener("click", (ev) => act(ev.target, async () => offerFile("reportFile", await post("/api/validation/report", { definition_id: definitionId, include_values: $("values").checked, bom: $("bom").checked }))));
  await definitionPicker($("picker"), load);
});

"use strict";
let meta = null, current = null, forms = [], filters = [], check = null, cleared = [], lastPairs = [];
const mode = () => document.querySelector("input[name=mode]:checked").value;
function touched() { dirty.count = 1; setMsg("saveMsg", "Not saved.", "warn"); }

const pairKey = (p, f) => [p.a, p.b].sort().join("|") + "|" + f.parameter_id;
function flatten(pairs) {
  const out = new Map();
  pairs.forEach((p) => p.fields.forEach((f) => out.set(pairKey(p, f), { pair: p, field: f })));
  return out;
}

function sourceChanged() {
  const list = meta.source_fields[$("source").value] || [];
  const keep = $("keyUid").value || (current && current.key_uid) || "";
  fill($("keyUid"), el("option", { value: "", text: "The source's record ID (generated for a file without one)" }), list.map((f) => el("option", { value: f.source_uid, text: f.name })));
  $("keyUid").value = list.some((f) => f.source_uid === keep) ? keep : "";
  const s = meta.sources.find((x) => String(x.source_id) === $("source").value);
  $("keyHint").textContent = s && s.kind === "csv" && !$("keyUid").value
    ? "Without a key column, a plain file's key is the row number plus part of the file's fingerprint: it is stable only for this exact file." : "";
  drawFilters();
}

function drawFilters() {
  const list = meta.source_fields[$("source").value] || [];
  fill($("filters"), filters.map((f, i) => {
    const field = el("select", { "aria-label": "Filter field" }, list.map((x) => el("option", { value: x.source_uid, text: x.name })));
    if (!list.some((x) => x.source_uid === f.source_uid)) f.source_uid = list.length ? list[0].source_uid : "";
    field.value = f.source_uid;
    const op = el("select", { "aria-label": "Filter operator" }, meta.filter_operators.map((o) => el("option", { value: o, text: o.replace("_", " ") })));
    op.value = f.operator;
    const value = el("input", { type: "text", "aria-label": "Filter value", value: f.value || "", disabled: ["blank", "not_blank"].includes(f.operator) });
    field.addEventListener("change", () => { f.source_uid = field.value; touched(); });
    op.addEventListener("change", () => { f.operator = op.value; touched(); drawFilters(); });
    value.addEventListener("input", () => { f.value = value.value; touched(); });
    return el("div", { class: "row" }, field, op, value, button("Remove", () => { filters.splice(i, 1); touched(); drawFilters(); }, "small"));
  }));
}

async function runCheck() {
  check = await post("/api/definition/check-forms", { category_ids: forms.map((f) => f.category_id), obj_code: $("objCode").value });
  const now = flatten(check.conflicts.pairs);
  const chosen = (id) => forms.some((f) => f.category_id === id);
  flatten(lastPairs).forEach((v, k) => {
    if (!now.has(k) && chosen(v.pair.a) && chosen(v.pair.b) && !cleared.includes(v.field.name)) cleared.push(v.field.name);
  });
  lastPairs = check.conflicts.pairs;
  drawForms();
  await drawPlan();
}

const formName = (id) => (check && check.selected[id] ? check.selected[id].name : (meta.forms.find((f) => f.category_id === id) || {}).name) || id;

function fixPrimary() { if (forms.length && !forms.some((x) => x.is_primary)) forms[0].is_primary = true; }
async function reloadChoices() {
  meta = Object.assign(await get("/api/definition"), { definition: current });
  drawPicker();
}
async function addForm(id) {
  id = id.trim();
  if (!id || forms.some((f) => f.category_id === id)) return;
  forms.push({ category_id: id, is_primary: forms.length === 0 });
  touched();
  await runCheck();
  await reloadChoices();
}
async function removeForms(ids) {
  forms = forms.filter((f) => !ids.includes(f.category_id));
  fixPrimary();
  touched();
  await runCheck();
  drawPicker();
}

function drawPicker() {
  fill($("formPick"), combo({
    label: "Add a known custom form", placeholder: "Add a known form: type to search", value: "",
    items: () => meta.forms.filter((f) => !forms.some((x) => x.category_id === f.category_id)).map((f) => {
      const other = check && check.others[f.category_id];
      return {
        value: f.category_id, text: f.name + " (" + f.obj_code + ")", search: f.name + " " + f.category_id,
        sub: other && other.conflict ? "Field conflict: " + other.first_shared : f.field_count + " fields",
      };
    }),
    onPick: (v) => { if (v) act(null, () => addForm(v)); },
  }));
}

function move(i, step) {
  const j = i + step;
  if (j < 0 || j >= forms.length) return;
  [forms[i], forms[j]] = [forms[j], forms[i]];
  touched();
  act(null, runCheck);
}

function drawForms() {
  const rows = forms.map((f, i) => {
    const s = check && check.selected[f.category_id];
    const problem = check && check.fetch_problems[f.category_id];
    const state = !s ? tag(problem ? "not fetched" : "fields being fetched") : s.state === "red" ? tag("Field conflict", "red") : tag("no conflict, checked " + when(s.checked_at), "green");
    return el("tr", { class: !s ? null : s.state === "red" ? "red" : "green" },
      tdn(i + 1),
      td(el("input", {
        type: "radio", name: "primary", "aria-label": "Primary: " + formName(f.category_id), checked: f.is_primary,
        onchange: () => { forms.forEach((x) => { x.is_primary = x === f; }); touched(); act(null, drawPlan); },
      })),
      td(el("span", { class: "primaryname", text: formName(f.category_id) }), el("span", { class: "sub" }, el("code", { text: f.category_id }))),
      td(state, s && s.wrong_object ? note("warn", "This form applies to " + s.obj_code + ", not " + $("objCode").value + ".") : null, problem ? note("err", problem) : null),
      td(button("Up", () => move(i, -1), "small", { disabled: i === 0 }), " ", button("Down", () => move(i, 1), "small", { disabled: i === forms.length - 1 }), " ",
        button("Remove", (ev) => act(ev.target, () => removeForms([f.category_id])), "small")));
  });
  fill($("selected"), table([{ text: "Sequence", num: true }, "PRIMARY", "Form", "State", ""], rows, { empty: "No form chosen. Without one, only native fields are loaded.", label: "Selected forms" }));
  drawConflicts();
}

function drawConflicts() {
  const host = $("conflictPanel");
  if (!check) { clear(host); return; }
  const pairs = check.conflicts.pairs;
  const clearedNote = cleared.length ? note("ok", cleared.map((n) => el("div", { text: "Cleared: " + n + " is no longer shared." }))) : null;
  if (!pairs.length) {
    const times = forms.map((f) => (check.selected[f.category_id] || {}).checked_at).filter(Boolean).sort();
    fill(host, clearedNote, times.length ? note("ok", "No field conflicts. Checked " + when(times[0])) : null);
    return;
  }
  const involved = Array.from(new Set(pairs.flatMap((p) => [p.a, p.b])));
  const refresh = button("Refresh", (ev) => act(ev.target, async () => {
    for (const id of involved) await post("/api/forms/refresh", { category_id: id });
    await runCheck();
    await reloadChoices();
  }), "primary");
  const detailRows = pairs.map((p) => el("tr", {},
    td(p.a_name + " (" + p.a + ")", el("br"), p.b_name + " (" + p.b + ")"),
    td(el("ul", {}, p.fields.map((f) => el("li", {}, el("code", { text: f.parameter_id }), " ", nameLabel(f.name, f.label))))),
    td(when((check.selected[p.a] || {}).checked_at), el("br"), when((check.selected[p.b] || {}).checked_at))));
  const details = el("details", {}, el("summary", { text: "Show conflict details" }),
    table(["Forms in conflict", "Shared fields (parameter ID, name, label)", "Based on the extraction of"], detailRows, { plain: true }),
    check.conflicts.shared.filter((s) => s.forms.length > 2).map((s) => el("p", { class: "hint", text: s.name + " is on every one of: " + s.forms.map(formName).join(", ") })));
  fill(host, clearedNote,
    note("err",
      pairs.map((p) => el("p", {}, el("b", { text: p.b_name + " shares custom fields with " + p.a_name + ". " }), "A custom form cannot be added to an object if it would re-add a field that is already on another form.")),
      el("p", { text: "What to do: in Workfront, remove each shared field from one of the two forms (you can create a replacement field if the form still needs one; renaming alone does not help, because the field keeps its ID), or remove one of the two forms from this definition. Then press Refresh to verify. The tool never changes a form." }),
      details,
      el("div", { class: "row" }, refresh, involved.map((id) => button("Remove " + formName(id) + " from the definition", (ev) => act(ev.target, () => removeForms([id])), "small")),
        button("Close", () => clear(host), "small"))));
}

async function drawPlan() {
  const d = await post("/api/definition/plan", { obj_code: $("objCode").value, forms, parent_mode: mode(), parent_obj_type: $("parentType").value });
  if (d.conflicts.pairs.length) {
    fill($("plan"), note("err", "No plan can be made while forms are in conflict: " + d.conflicts.pairs.map((p) => p.a_name + " and " + p.b_name).join("; ") + "."));
    return;
  }
  fill($("plan"), el("ol", {}, d.plan.map((s) => el("li", { text: s }))),
    d.plan.length > 1 ? el("p", { class: "hint", text: "That custom values can be written after the forms are attached is an assumption still to be verified in a dev workspace." }) : null);
}

function parentTypes() {
  const types = meta.valid_parents[$("objCode").value] || [];
  const keep = $("parentType").value || (current && current.parent_obj_type) || "";
  fill($("parentType"), types.map((t) => el("option", { value: t, text: meta.object_words[t] })));
  $("parentType").value = types.includes(keep) ? keep : types[0] || "";
  drawParentPick();
}
function drawParentPick() {
  const list = meta.parents[$("parentType").value] || { items: [], refreshed_at: null };
  fill($("parentPick"), combo({
    label: "Parent", placeholder: list.items.length ? "Type to search" : "Refresh this list on the Portfolios page", value: $("parentId").value,
    items: () => list.items.map((p) => ({ value: p.obj_id, text: p.name, search: p.name + " " + p.obj_id })),
    onPick: (v) => { $("parentId").value = v; touched(); },
  }));
  fill($("parentInfo"), "List refreshed: " + when(list.refreshed_at) + ". ", el("a", { href: "/portfolio", text: "Refresh lists" }));
}
function modeChanged() {
  $("fixedParent").hidden = mode() !== "fixed";
  $("fileParent").hidden = mode() !== "file";
}
async function checkRel() {
  const d = await post("/api/definition/relationship-check", { obj_code: $("objCode").value, path: $("relPath").value });
  fill($("relResult"), d.problems.length
    ? note("err", el("ul", {}, d.problems.slice(0, 30).map((p) => el("li", { text: p }))))
    : note("ok", num(d.rows) + " relationship(s) read. Parent types: " + Object.entries(d.parent_types).map(([k, v]) => k + " " + v).join(", ") + ". Keys are checked against the data before a load."));
}

function payload(extra) {
  return Object.assign({
    definition_id: current && current.definition_id, name: $("name").value, obj_code: $("objCode").value, source_id: Number($("source").value) || null,
    key_uid: $("keyUid").value, forms, filters, parent_mode: mode(), parent_obj_type: $("parentType").value, parent_obj_id: $("parentId").value,
    relationship_file_path: $("relPath").value, bypass_required_custom: $("bypass").checked,
  }, extra);
}
async function save() {
  let d;
  try { d = await post("/api/definition/save", payload()); }
  catch (e) {
    if (!(e.data && e.data.needs_confirm) || !(await dialog({ title: "Change the source?", body: el("p", { text: e.message }), confirm: "Change source" }))) throw e;
    d = await post("/api/definition/save", payload({ confirm_source_change: true }));
  }
  dirty.count = 0;
  rememberDefinition(d.definition.definition_id);
  await load(String(d.definition.definition_id));
  setMsg("saveMsg", "Saved.", "ok");
}

async function load(id) {
  meta = await get("/api/definition" + (id ? "?" + qs({ definition_id: id }) : ""));
  current = meta.definition;
  forms = current ? current.forms.map((f) => ({ category_id: f.category_id, is_primary: !!f.is_primary })) : [];
  filters = current ? current.filters.map((f) => Object.assign({}, f)) : [];
  check = null; cleared = []; lastPairs = []; dirty.count = 0;
  const list = (await get("/api/definitions")).definitions;
  fill($("pick"), el("option", { value: "", text: "(new definition)" }), list.map((d) => el("option", { value: d.definition_id, text: d.name + " (" + d.obj_code + ")" })));
  $("pick").value = id || "";
  fill($("objCode"), ["PRGM", "PROJ", "OPTASK", "TASK"].map((c) => el("option", { value: c, text: meta.object_words[c] + " (" + c + ")" })));
  fill($("source"), el("option", { value: "", text: meta.sources.length ? "(choose a source)" : "(load one on the Source page first)" }),
    meta.sources.map((s) => el("option", { value: s.source_id, text: s.label + " : " + (s.table_name || "") })));
  $("name").value = current ? current.name : "";
  $("objCode").value = current ? current.obj_code : "PRGM";
  $("source").value = current && current.source_id ? current.source_id : "";
  $("keyUid").value = "";
  $("bypass").checked = current ? !!current.bypass_required_custom : true;
  document.querySelector("input[name=mode][value='" + (current ? current.parent_mode || "" : "fixed") + "']").checked = true;
  $("parentType").value = "";
  $("parentId").value = current ? current.parent_obj_id || "" : "";
  $("relPath").value = current ? current.relationship_file_path || "" : "";
  clear($("relResult"));
  sourceChanged(); parentTypes(); modeChanged();
  $("btnDelete").hidden = !current;
  fill($("state"), !current ? note("info", "A new definition. Order of work: programs first, then projects, then issues and tasks, one definition each.")
    : current.problems.length ? note("warn", el("ul", {}, current.problems.map((p) => el("li", {}, p.message + " ", el("a", { href: p.href, text: "Go" })))))
      : note("ok", "This definition is complete."));
  await runCheck();
  drawPicker();
  setMsg("saveMsg", "");
}

initPage(async () => {
  const list = (await get("/api/definitions")).definitions;
  let id = chosenDefinition();
  if (!list.some((d) => String(d.definition_id) === String(id))) id = list.length ? String(list[0].definition_id) : "";
  await load(id);
  const leave = async () => !dirty.count || dialog({ title: "Unsaved changes", body: el("p", { text: "The changes to this definition are not saved. Leave them behind?" }), confirm: "Discard changes" });
  $("pick").addEventListener("change", () => act(null, async () => {
    const v = $("pick").value;
    if (!(await leave())) { $("pick").value = current ? current.definition_id : ""; return; }
    rememberDefinition(v);
    await load(v);
  }));
  $("btnNew").addEventListener("click", (ev) => act(ev.target, async () => { if (await leave()) await load(""); }));
  $("name").addEventListener("input", touched);
  $("objCode").addEventListener("change", () => act(null, async () => { touched(); parentTypes(); await runCheck(); }));
  $("source").addEventListener("change", () => { touched(); sourceChanged(); });
  $("keyUid").addEventListener("change", () => { touched(); sourceChanged(); });
  $("bypass").addEventListener("change", touched);
  $("btnFilter").addEventListener("click", () => { filters.push({ source_uid: "", operator: "equals", value: "" }); touched(); drawFilters(); });
  $("btnAddCategory").addEventListener("click", (ev) => act(ev.target, async () => { await addForm($("newCategory").value); $("newCategory").value = ""; }));
  document.querySelectorAll("input[name=mode]").forEach((r) => r.addEventListener("change", () => act(null, async () => { touched(); modeChanged(); await drawPlan(); })));
  $("parentType").addEventListener("change", () => act(null, async () => { touched(); $("parentId").value = ""; drawParentPick(); await drawPlan(); }));
  $("parentId").addEventListener("input", touched);
  $("relPath").addEventListener("input", touched);
  $("btnCheckRel").addEventListener("click", (ev) => act(ev.target, checkRel));
  $("btnSave").addEventListener("click", (ev) => act(ev.target, save));
  $("btnDelete").addEventListener("click", (ev) => act(ev.target, async () => {
    const info = await post("/api/definition/delete", { definition_id: current.definition_id });
    const extra = info.option_mappings ? ", including " + info.option_mappings + " stored option mapping(s)" : "";
    if (!(await dialog({ title: "Delete " + info.name + "?", body: el("p", { text: "The definition, its mapping and its decisions are removed from the tool" + extra + ". Crosswalk rows are kept. Nothing in Workfront changes." }), confirm: "Delete", danger: true }))) return;
    await post("/api/definition/delete", { definition_id: current.definition_id, confirm: true });
    dirty.count = 0; rememberDefinition("");
    await load("");
  }));
});

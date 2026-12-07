"use strict";
const CHANGE_WORDS = { added: "added", removed: "removed", renamed: "renamed", type_changed: "data type changed", display_type_changed: "display type changed", required_changed: "required flag changed", expression_changed: "calculation changed" };
function changeText(c) {
  if (c.change_type === "added") return c.new_name + " added (" + c.parameter_id + ")";
  if (c.change_type === "removed") return c.old_name + " removed (" + c.parameter_id + ")";
  if (c.change_type === "renamed") return c.old_name + " renamed to " + c.new_name + (c.old_label !== c.new_label ? " (label " + c.old_label + " to " + c.new_label + ")" : "");
  return c.new_name + ": " + CHANGE_WORDS[c.change_type] + " from " + (c.old_value || "(none)") + " to " + (c.new_value || "(none)");
}
function showChanges(d) {
  if (!d.changes) return;
  const names = Object.fromEntries(d.forms.map((f) => [f.category_id, f.name]));
  const parts = Object.entries(d.changes).map(([id, list]) => note(list.length ? "warn" : "info", el("b", { text: (names[id] || id) + ": " + (list.length ? list.length + " change(s)" : "no changes") }), list.length ? el("ul", {}, list.map((c) => el("li", { text: changeText(c) }))) : null));
  const failed = Object.entries(d.failures || {}).map(([id, m]) => note("err", (names[id] || id) + ": " + m));
  fill($("changes"), parts, failed);
}
function calcTag(f) {
  if (!f.calc_class) return null;
  if (f.calc_class === "self") return tag("Calculated (self-referential)", "green");
  return tag(f.calc_class === "other" ? "Calculated: a pushed value may be overwritten" : "Calculated: expression not read", "yellow");
}
async function view(id) {
  const d = await get("/api/forms/fields?" + qs({ category_id: id }));
  $("viewCard").hidden = false;
  $("viewTitle").textContent = "Fields of " + d.form.name + " (extracted " + when(d.form.fields_extracted_at) + ")";
  const rows = d.fields.map((f) => el("tr", {},
    td(el("span", { class: "primaryname", text: f.name })), td(f.label), td(el("code", { text: f.parameter_id })), td(f.data_type), td(f.display_type), td(f.required ? "required on form" : ""),
    td(calcTag(f), f.custom_expression ? el("pre", { text: f.custom_expression }) : null),
    td(f.options ? el("details", {}, el("summary", { text: f.options.length + " option(s), " + when(f.options_at) }), el("ul", {}, f.options.map((o) => el("li", { text: o.name })))) : "")));
  fill($("fields"), table(["Name", "Label", "Parameter ID", "dataType", "displayType", "Required", "Calculation", "Options"], rows),
    d.changes.length ? el("details", {}, el("summary", { text: "Change history (" + d.changes.length + ")" }), el("ul", {}, d.changes.map((c) => el("li", { text: when(c.extracted_at) + ": " + changeText(c) })))) : null);
  $("viewCard").scrollIntoView({ block: "nearest" });
}
async function remove(f) {
  const first = await post("/api/forms/remove", { category_id: f.category_id });
  const used = first.used_by.length ? note("warn", "These definitions use the form: " + first.used_by.join(", ") + ". They will be incomplete until it is added again.") : null;
  if (!(await dialog({ title: "Remove " + f.name + " from disk?", body: el("div", {}, el("p", { text: "Only the tool's stored copy of the form's fields is deleted. Nothing is sent to Workfront." }), used), confirm: "Remove", danger: true }))) return;
  draw(await post("/api/forms/remove", { category_id: f.category_id, confirm: true }));
  $("viewCard").hidden = true;
}
function draw(d) {
  const rows = d.forms.map((f) => el("tr", { class: f.shared_fields ? "red" : "green" },
    td(el("code", { text: f.category_id })), td(f.name, f.last_error ? note("err", f.last_error) : null), td(f.obj_code), tdn(f.field_count), td(when(f.fields_extracted_at)),
    td(f.shared_fields ? tag(f.shared_fields + " field(s) shared with other forms", "red") : tag("no shared fields", "green")),
    td(button("View fields", (ev) => act(ev.target, () => view(f.category_id)), "small"), " ",
      button("Refresh", (ev) => act(ev.target, async () => { const r = await post("/api/forms/refresh", { category_id: f.category_id }); draw(r); showChanges(r); }), "small"), " ",
      button("Remove from disk", (ev) => act(ev.target, () => remove(f)), "small danger"))));
  fill($("forms"), table(["CategoryID", "Form name", "Object code", { text: "Fields", num: true }, "Fields extracted", "Conflicts", ""], rows, { empty: "No forms stored yet. Add a CategoryID above, or add forms on the Definition page.", label: "Custom forms" }));
  const pairs = d.conflicts.pairs.map((p) => el("tr", { class: "red" }, td(p.a_name, el("span", { class: "sub", text: p.a })), td(p.b_name, el("span", { class: "sub", text: p.b })),
    td(el("ul", {}, p.fields.map((x) => el("li", {}, el("code", { text: x.parameter_id }), " ", nameLabel(x.name, x.label)))))));
  fill($("conflicts"), pairs.length ? table(["Form", "Conflicts with", "Shared fields (parameter ID, name, label)"], pairs) : note("ok", "No two stored forms share a field."));
}
initPage(async () => {
  draw(await get("/api/forms"));
  $("btnAdd").addEventListener("click", (ev) => act(ev.target, async () => { draw(await post("/api/forms/add", { category_id: $("categoryId").value })); $("categoryId").value = ""; setMsg("formMsg", "Form stored.", "ok"); }));
  $("btnRefreshAll").addEventListener("click", (ev) => act(ev.target, async () => { const r = await post("/api/forms/refresh", {}); draw(r); showChanges(r); }));
});

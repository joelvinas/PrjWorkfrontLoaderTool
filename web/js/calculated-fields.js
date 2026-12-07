"use strict";
let state = null, definitionId = null, edits = new Map();

const current = (r) => edits.get(r.source_uid) || { decision: r.decision, note: r.note };
function setEdit(r, change) {
  const next = Object.assign({}, current(r), change);
  if (next.decision === r.decision && next.note === r.note) edits.delete(r.source_uid); else edits.set(r.source_uid, next);
  count();
}
function count() {
  dirty.count = edits.size;
  $("btnApply").disabled = !edits.size;
  setMsg("applyMsg", edits.size ? edits.size + " unapplied decision(s)" : "", edits.size ? "warn" : null);
}
const place = (t) => (t.kind === "native" ? ["native field ", nameLabel(t.name, t.label)] : [nameLabel(t.name, t.label), el("span", { class: "sub" }, "form " + t.group + ", parameter ID ", el("code", { text: t.ref }))]);

function block(r) {
  const c = current(r);
  const color = r.outcome === 1 ? "green" : "yellow";
  const state_ = c.decision ? tag(state.decisions[c.decision], "green") : tag("Undecided", "yellow");
  const decision = el("select", { "aria-label": "Decision for " + r.name }, Object.entries(state.decisions).map(([k, v]) => el("option", { value: k, text: v })));
  decision.value = c.decision;
  const noteBox = el("input", { type: "text", class: "wide", "aria-label": "Note for " + r.name, placeholder: "Optional note", value: c.note, maxlength: "2000" });
  const badge = el("span", {}, state_);
  decision.addEventListener("change", () => { setEdit(r, { decision: decision.value }); fill(badge, decision.value ? tag(state.decisions[decision.value], "green") : tag("Undecided", "yellow")); });
  noteBox.addEventListener("input", () => setEdit(r, { note: noteBox.value }));
  return el("section", { class: "card", "data-uid": r.source_uid },
    el("h3", {}, r.name, " ", tag(state.outcomes[r.outcome], color), badge),
    el("p", { class: "hint" }, el("code", { text: r.source_uid }), " ", el("a", { href: "/field-mapping?definition=" + definitionId, text: "Field mapping" })),
    el("details", { open: true }, el("summary", { text: "Airtable calculation, as the schema gives it" }), el("pre", { text: r.airtable || state.no_calculation })),
    r.reading_aid ? el("details", {}, el("summary", { text: "Reading aid: the same text with field names filled in" }), el("pre", { text: r.reading_aid })) : null,
    r.reason ? note("warn", r.reason) : null,
    r.workfront ? el("div", {}, el("p", {}, el("b", { text: "Workfront calculation " }), button("Copy", (ev) => act(ev.target, async () => { await navigator.clipboard.writeText(r.workfront); ev.target.textContent = "Copied"; }), "small")),
      el("pre", { class: "result", text: r.workfront }), note("info", state.restated),
      el("details", {}, el("summary", { text: "Rules used (" + r.rules.length + ")" }), el("ul", {}, r.rules.map((x) => el("li", { text: x })))),
      r.warnings.length ? note("warn", el("ul", {}, r.warnings.map((x) => el("li", { text: x })))) : null) : null,
    r.fields_used.length ? table(["Field used", "Mapped to"], r.fields_used.map((u) => el("tr", {}, td(el("span", { class: "primaryname", text: u.name }), el("span", { class: "sub" }, el("code", { text: u.source_uid }))),
      td(u.target ? place(u.target) : el("span", { text: "not mapped: it " + u.reason })))), { plain: true }) : null,
    r.stored_statement ? note("info", r.stored_statement) : null,
    el("div", { class: "row" }, el("label", {}, "Decision: ", decision), el("span", { class: "grow" }, noteBox)));
}

function draw() {
  blockers($("blockers"), state.definition.problems.filter((p) => p.blocks));
  $("steps").textContent = state.steps;
  const c = state.counts;
  fill($("counts"), tag(c.total + " calculated source field(s)", "blue"), Object.entries(state.outcomes).map(([n, words]) => tag(words + ": " + c.outcomes[n])),
    Object.entries(state.decisions).map(([k, words]) => tag(words + ": " + c.decisions[k || "undecided"], k ? "green" : "yellow")), tag("Stored as a plain value: " + c.stored_as_value));
  fill($("rows"), state.rows.length ? state.rows.map(block) : el("section", { class: "card" }, el("p", { text: "This source has no calculated fields." })));
  fill($("conversions"), table(["In the source formula", "In Workfront", "Arguments"], state.conversions.map((x) => el("tr", {}, td(el("code", { text: x.source })), td(el("code", { text: x.workfront })), td(x.arguments))), { label: "Known conversions" }),
    el("p", { class: "hint", text: "Anything not in this table is reported as having no known conversion. Nothing is approximated." }));
  count();
}
async function load(id) {
  definitionId = id;
  edits = new Map();
  clear($("files"));
  state = await get("/api/calc?" + qs({ definition_id: id }));
  draw();
}

initPage(async () => {
  $("btnApply").addEventListener("click", () => act(null, async () => {
    const next = await post("/api/calc/apply", { definition_id: definitionId, decisions: Array.from(edits, ([source_uid, d]) => Object.assign({ source_uid }, d)) });
    state = next; edits = new Map(); draw(); setMsg("applyMsg", "Applied.", "ok");
  }));
  $("btnReport").addEventListener("click", (ev) => act(ev.target, async () => {
    const d = await post("/api/calc/report", { definition_id: definitionId, bom: $("bom").checked });
    fill($("files"), "Saved to the export folder: ", el("a", { href: d.csv.url, download: d.csv.file_name, text: d.csv.file_name }), " and ",
      el("a", { href: d.html.url, download: d.html.file_name, text: d.html.file_name }), edits.size ? note("warn", "The report holds the applied decisions only; some are not applied yet.") : null);
  }));
  await definitionPicker($("picker"), load);
});

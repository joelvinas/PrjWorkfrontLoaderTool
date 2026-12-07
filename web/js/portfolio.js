"use strict";
const info = (p) => (p.refreshed_at ? num(p.count) + " stored, last refreshed " + when(p.refreshed_at) : "never refreshed");
function changeList(changes) {
  if (!changes) return null;
  if (!changes.length) return note("info", "Nothing changed since the last refresh.");
  return note("info", el("b", { text: num(changes.length) + " change(s) since the last refresh:" }), el("ul", {}, changes.map((c) => el("li", { text: c.change + ": " + (c.change === "renamed" ? c.old_name + " is now " + c.name : c.name) + " (" + c.id + ")" }))));
}
function draw(d) {
  $("portfolioInfo").textContent = info(d.portfolios);
  fill($("portfolios"), table(["Name", "ID"], d.portfolios.items.map((p) => el("tr", {}, td(p.name), td(el("code", { text: p.obj_id })))), { empty: "No portfolios stored yet. Press Refresh portfolios.", label: "Portfolios" }));
  ["PRGM", "PROJ", "TASK"].forEach((c) => { $("info" + c).textContent = info(d.parents[c]); });
  const sel = $("taskProject"), keep = sel.value;
  fill(sel, el("option", { value: "", text: "(choose a project)" }), d.parents.PROJ.items.map((p) => el("option", { value: p.obj_id, text: p.name })));
  sel.value = keep;
  const rows = [];
  ["PRGM", "PROJ", "TASK"].forEach((c) => d.parents[c].items.forEach((p) => rows.push(el("tr", {}, td(c), td(p.name), td(el("code", { text: p.obj_id }))))));
  fill($("parents"), table(["Type", "Name", "ID"], rows, { empty: "No parent lists stored yet.", label: "Parent objects" }));
}
initPage(async () => {
  draw(await get("/api/portfolio"));
  $("btnPortfolios").addEventListener("click", (ev) => act(ev.target, async () => { const d = await post("/api/portfolio/refresh"); draw(d); fill($("portfolioChanges"), changeList(d.changes)); }));
  document.querySelectorAll("button[data-code]").forEach((b) => b.addEventListener("click", () => act(b, async () => {
    const d = await post("/api/parents/refresh", { obj_code: b.dataset.code, project_id: $("taskProject").value });
    draw(d); fill($("parentChanges"), changeList(d.changes));
  })));
});

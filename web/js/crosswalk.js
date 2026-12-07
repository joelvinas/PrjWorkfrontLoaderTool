"use strict";
let data = null, page = 0;
const filters = {};
const FILTERS = [["environment", "Environment"], ["source_table", "Source table"], ["obj_code", "Object"], ["status", "Status"], ["origin", "Origin"], ["run_id", "Run"], ["definition_id", "Definition"]];
const COLOR = { created: "green", partial: "yellow", pending: "blue", blocked: "red", failed: "red" };
const filterQuery = () => Object.assign({}, filters, { text: $("text").value });

const label = (key, v) => (key === "status" ? data.status_words[v] || v : key === "definition_id" ? data.definitions[v] || "definition " + v : String(v));
function drawFilters() {
  fill($("filters"), FILTERS.map(([key, title]) => {
    const values = data.choices[key] || [];
    const s = el("select", { "aria-label": title }, el("option", { value: "", text: "All" }), values.map((v) => el("option", { value: v, text: label(key, v) })));
    s.value = filters[key] || "";
    s.addEventListener("change", () => { filters[key] = s.value; page = 0; act(null, refresh); });
    return el("label", { class: "field" }, title, s);
  }));
}
async function block(row) {
  if (!(await dialog({ title: "Mark this row blocked?", body: el("p", {}, "Record ", el("code", { text: row.source_key }), ". A change in the tool's database only: nothing is sent to Workfront, and a load will still skip the record."), confirm: "Mark blocked" }))) return;
  await post("/api/crosswalk/block", { crosswalk_id: row.crosswalk_id, confirm: true });
  await refresh();
}
function draw() {
  drawFilters();
  const rows = data.rows.map((r) => el("tr", { class: r.status === "partial" ? "yellow" : null },
    td(r.source_table), td(el("code", { text: r.source_key })), td(r.obj_code), td(r.obj_id ? el("code", { text: r.obj_id }) : ""), td(tag(data.status_words[r.status] || r.status, COLOR[r.status])), td(r.origin),
    td(r.environment), tdn(r.run_id || ""), td(when(r.updated_at)),
    td(r.failed_fields ? el("div", {}, el("b", { text: "Failed fields: " }), r.failed_fields) : null, r.error_text ? el("div", { class: "sub" }, r.error_text, " ", el("a", { href: "/log", text: "call log" })) : null, r.note ? el("div", { class: "sub", text: r.note }) : null),
    td(r.status !== "blocked" ? button("Mark blocked", (ev) => act(ev.target, () => block(r)), "small") : null)));
  fill($("counts"), tag(num(data.total) + " row(s) match"), tag("current environment: " + (data.environment || "not configured")));
  fill($("grid"), table(["Source table", "Source key", "Object", "Workfront ID", "Status", "Origin", "Environment", { text: "Run", num: true }, "Updated", "Detail", ""], rows, { empty: "No crosswalk row matches.", label: "Crosswalk" }));
  const pages = Math.max(1, Math.ceil(data.total / data.page_size));
  fill($("pager"), pages > 1 ? [button("Previous", () => { page -= 1; act(null, refresh); }, "small", { disabled: page === 0 }), el("span", { text: "page " + (page + 1) + " of " + pages }), button("Next", () => { page += 1; act(null, refresh); }, "small", { disabled: page >= pages - 1 })] : null);
  fill($("summary"), table(["Definition", { text: "Run", num: true }, "Status", { text: "Rows", num: true }], data.summary.map((s) => el("tr", {}, td(s.definition_id ? data.definitions[s.definition_id] || "definition " + s.definition_id : "(entered by hand)"), tdn(s.run_id || ""), td(tag(data.status_words[s.status] || s.status, COLOR[s.status])), tdn(num(s.n)))), { empty: "Nothing yet.", label: "Summary" }));
  if (window.crosswalkExtra) window.crosswalkExtra($("extra"), data);
}
async function refresh() {
  data = await get("/api/crosswalk?" + qs(Object.assign({ page }, filterQuery())));
  draw();
}

initPage(async () => {
  const url = new URLSearchParams(location.search);
  FILTERS.forEach(([key]) => { if (url.get(key)) filters[key] = url.get(key); });
  $("btnSearch").addEventListener("click", (ev) => act(ev.target, async () => { page = 0; await refresh(); }));
  $("text").addEventListener("keydown", (ev) => { if (ev.key === "Enter") act(null, async () => { page = 0; await refresh(); }); });
  $("btnClear").addEventListener("click", () => act(null, async () => { Object.keys(filters).forEach((k) => delete filters[k]); $("text").value = ""; page = 0; await refresh(); }));
  await refresh();
});

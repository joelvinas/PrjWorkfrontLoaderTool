"use strict";
let definitionId = null;
const COLOR = { known: "green", matched: "yellow", unknown: "red" };

function forget() { clear($("result")); setMsg("msg", ""); $("btnDownload").disabled = true; $("btnUpload").disabled = true; }
function draw(d) {
  const rows = d.objects.map((o) => el("tr", { class: o.state === "known" ? null : o.state === "matched" ? "yellow" : "red" },
    td(el("code", { text: o.obj_id })), td(o.name), td(o.date, o.date_kind ? el("div", { class: "sub", text: o.date_kind }) : null), td(o.within), td(tag(d.words[o.state], COLOR[o.state])),
    td(o.source_key ? el("code", { text: o.source_key }) : "", o.state === "matched" && o.has_row ? el("div", { class: "sub", text: "that record already has a crosswalk row: this may be a duplicate" }) : null)));
  fill($("result"),
    el("div", { class: "row" }, Object.keys(d.words).map((k) => tag(d.words[k] + ": " + num(d.counts[k]), d.counts[k] ? COLOR[k] : null)), tag("listed " + when(d.listed_at) + " on " + d.environment)),
    d.notes.map((n) => note("info", n)),
    el("p", { class: "hint", text: "Looked in: " + d.looked_in.join(", ") }),
    table(["Workfront ID", "Name", "Date", "Within", "State", "Source key"], rows, { empty: "Workfront holds no such object there.", label: "Objects in Workfront" }),
    d.unlisted.length ? el("div", {}, el("h4", { text: "In the crosswalk for this source, but not in the list" }),
      el("p", { class: "hint", text: "Deleted in Workfront, or outside the places looked in. If an object is gone, purge its row so the record counts as new." }),
      table(["Source key", "Workfront ID", "Status"], d.unlisted.map((r) => el("tr", {}, td(el("code", { text: r.source_key })), td(el("code", { text: r.obj_id || "" })), td(r.status))), { label: "Rows not listed" })) : null);
  $("btnDownload").disabled = false;
  $("btnUpload").disabled = !d.objects.some((o) => o.state === "matched" && !o.has_row);
}
async function download(which) {
  offerFile("msg", await post("/api/reconcile/download", { definition_id: definitionId, which }));
}

initPage(async () => {
  $("btnList").addEventListener("click", (ev) => act(ev.target, async () => { forget(); setMsg("msg", "Reading Workfront..."); try { draw(await post("/api/reconcile", { definition_id: definitionId })); setMsg("msg", ""); } catch (e) { setMsg("msg", ""); throw e; } }));
  $("btnDownload").addEventListener("click", (ev) => act(ev.target, () => download("list")));
  $("btnUpload").addEventListener("click", (ev) => act(ev.target, () => download("upload")));
  await definitionPicker($("picker"), (id) => { definitionId = Number(id); forget(); });
});

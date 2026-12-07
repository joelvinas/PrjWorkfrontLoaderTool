"use strict";
/* Shared front-end code, loaded by every page. No frameworks. All data is inserted as text nodes (never innerHTML), so a name cannot inject markup. */

const $ = (id) => document.getElementById(id);

function el(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else if (k === "value") n.value = v;
    else if (k === "checked" || k === "disabled" || k === "open" || k === "selected") n[k] = !!v;
    else if (k.startsWith("on") && typeof v === "function") n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(3)) {
    if (kid === null || kid === undefined || kid === false) continue;
    n.appendChild(typeof kid === "string" || typeof kid === "number" ? document.createTextNode(String(kid)) : kid);
  }
  return n;
}
const clear = (n) => { while (n.firstChild) n.removeChild(n.firstChild); return n; };
const fill = (n, ...kids) => { clear(n); kids.flat(3).forEach((k) => { if (k !== null && k !== undefined && k !== false) n.appendChild(typeof k === "string" || typeof k === "number" ? document.createTextNode(String(k)) : k); }); return n; };
const num = (n) => (n === null || n === undefined ? "" : String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ","));
const when = (s) => (s ? s.replace("T", " ").replace("Z", " UTC") : "never");
const shortSha = (s) => (s ? s.slice(0, 12) : "");
const fmtBytes = (n) => (n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : n >= 1024 ? (n / 1024).toFixed(1) + " KB" : n + " B");

/* A share of all records, as the spec words it: "37 of 1,250 (2.96%)". Two decimals; a nonzero share under 0.01% shows as <0.01%; zero shows as "0 (0.00%)". */
function pct(n, total) {
  if (!n) return "0.00%";
  const p = total ? (n * 100) / total : 0;
  return p < 0.01 ? "<0.01%" : p.toFixed(2) + "%";
}
const share = (n, total) => num(n || 0) + " (" + pct(n, total) + ")";

const tag = (text, color) => el("span", { class: "tag" + (color ? " " + color : ""), text });
const note = (kind, ...kids) => el("div", { class: "note " + kind }, ...kids);
const td = (...kids) => el("td", {}, ...kids);
const tdn = (...kids) => el("td", { class: "num" }, ...kids);
const button = (text, onclick, cls, attrs) => el("button", Object.assign({ type: "button", class: cls || null, text, onclick }, attrs || {}));

/* A field's name first, its label beside it, smaller. */
function nameLabel(name, label) {
  return el("span", {}, el("span", { class: "primaryname", text: name || "" }), label && label !== name ? el("span", { class: "sub", text: label }) : null);
}

function table(headings, bodyRows, opts) {
  const head = el("tr", {}, headings.map((h) => (typeof h === "string" ? el("th", { text: h }) : el("th", { class: h.num ? "num" : null, text: h.text }))));
  const body = el("tbody", {}, bodyRows.length ? bodyRows : el("tr", {}, el("td", { colspan: headings.length, class: "hint", text: (opts && opts.empty) || "Nothing to show." })));
  const t = el("table", { class: "grid" }, el("thead", {}, head), body);
  if (opts && opts.plain) return t;
  const w = el("div", { class: "tablewin", tabindex: "0", role: "region", "aria-label": (opts && opts.label) || "Table" }, t);
  return w;
}

function setMsg(id, text, kind) {
  const n = typeof id === "string" ? $(id) : id;
  if (!n) return;
  n.textContent = text || "";
  n.className = "msg" + (kind ? " " + kind : "");
}
function showError(err) {
  const n = $("globalError");
  n.textContent = err ? (err.message || String(err)) : "";
  n.hidden = !err;
  if (err) window.scrollTo(0, 0);
}

async function api(method, path, body) {
  const opts = { method, headers: {} };
  if (method === "POST") {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body || {});
  }
  let res;
  try { res = await fetch(path, opts); } catch (e) { throw new Error("Could not reach the local server. Is python src/server.py still running?"); }
  let data = {};
  try { data = await res.json(); } catch (e) { /* a reply that is not JSON */ }
  if (!res.ok) {
    const err = new Error(data.error || ("Request failed (" + res.status + ")"));
    err.data = data;
    throw err;
  }
  return data;
}
const get = (path) => api("GET", path);
const post = (path, body) => api("POST", path, body);
const qs = (o) => Object.entries(o).filter(([, v]) => v !== null && v !== undefined && v !== "").map(([k, v]) => encodeURIComponent(k) + "=" + encodeURIComponent(v)).join("&");

/* Run an action from a button: errors are shown at the top, and the button cannot be pressed twice. */
async function act(btn, fn) {
  if (btn) btn.disabled = true;
  try { showError(null); await fn(); } catch (e) { showError(e); } finally { if (btn) btn.disabled = false; }
}

/* A link to a file the server just wrote into the export folder; it also starts the download. */
function offerFile(where, info) {
  const a = el("a", { href: info.url, download: info.file_name, text: info.file_name });
  fill(typeof where === "string" ? $(where) : where, "Saved to the export folder: ", a);
  a.click();
}

/* Read a file the user picked in the browser, as text. */
function readFileInput(input) {
  const f = input.files && input.files[0];
  if (!f) return Promise.reject(new Error("Choose a file first."));
  return f.text().then((text) => ({ name: f.name, text }));
}

/* An in-page dialog (never a browser alert). Resolves true for the confirm button; false for Cancel, Escape or a click outside. `typed` holds back the confirm button until
   the person types that exact text. */
function dialog({ title, body, confirm, cancel, typed, danger, prod }) {
  return new Promise((resolve) => {
    const ok = button(confirm || "Continue", () => done(true), danger ? "danger" : "primary");
    const box = typed !== undefined ? el("input", { type: "text", "aria-label": "Type " + typed + " to confirm", autocomplete: "off" }) : null;
    if (box) { ok.disabled = true; box.addEventListener("input", () => { ok.disabled = box.value.trim() !== String(typed); }); }
    const no = button(cancel || "Cancel", () => done(false));
    const panel = el("div", { class: "dialog" + (prod ? " prod" : ""), role: "dialog", "aria-modal": "true", "aria-label": title },
      el("h2", { text: title }), body,
      box ? el("div", { class: "row" }, el("label", { text: "Type " + typed + " to confirm: " }), box) : null,
      el("div", { class: "row" }, ok, cancel === null ? null : no));
    const over = el("div", { class: "overlay" }, panel);
    const key = (ev) => { if (ev.key === "Escape") done(false); };
    function done(v) { document.removeEventListener("keydown", key); over.remove(); resolve(v); }
    over.addEventListener("mousedown", (ev) => { if (ev.target === over) done(false); });
    document.addEventListener("keydown", key);
    document.body.appendChild(over);
    (box || (cancel === null ? ok : no)).focus();
  });
}

/* Unapplied changes: leaving the page asks first. */
const dirty = { count: 0 };
window.addEventListener("beforeunload", (ev) => { if (dirty.count) { ev.preventDefault(); ev.returnValue = ""; } });

/* A type-ahead drop-down. items: [{value, text, sub, search, group, disabled}]. onPick(value or "") */
function combo({ items, value, onPick, placeholder, disabled, label }) {
  const current = () => items().find((i) => i.value === input.dataset.value);
  const input = el("input", { type: "text", role: "combobox", "aria-expanded": "false", "aria-label": label || placeholder || "Choose", autocomplete: "off", placeholder: placeholder || "Type to search", disabled });
  const menu = el("ul", { class: "combo-menu", role: "listbox", hidden: true });
  const box = el("div", { class: "combo" }, input, menu);
  let active = -1, shown = [];
  const set = (v) => { input.dataset.value = v || ""; const it = current(); input.value = it ? it.text : ""; };
  function open(filter) {
    const f = (filter || "").trim().toLowerCase();
    shown = items().filter((i) => !f || (i.search || i.text).toLowerCase().includes(f));
    clear(menu); active = -1;
    let group = null;
    if (!shown.length) menu.appendChild(el("li", { class: "off", text: "No match." }));
    shown.slice(0, 300).forEach((i, n) => {
      if (i.group && i.group !== group) { group = i.group; menu.appendChild(el("li", { class: "head", text: group })); }
      const li = el("li", { role: "option", class: i.disabled ? "off" : null, "data-n": n }, el("span", { text: i.text }), i.sub ? el("span", { class: "sub", text: i.sub }) : null);
      li.addEventListener("mousedown", (ev) => { ev.preventDefault(); pick(i); });
      menu.appendChild(li);
    });
    menu.hidden = false; input.setAttribute("aria-expanded", "true");
  }
  function close() { menu.hidden = true; input.setAttribute("aria-expanded", "false"); }
  function pick(i) { if (i.disabled) return; set(i.value); close(); onPick(i.value); }
  input.addEventListener("focus", () => { input.select(); open(""); });
  input.addEventListener("input", () => open(input.value));
  input.addEventListener("blur", () => { close(); if (!input.value.trim() && input.dataset.value) { set(""); onPick(""); } else set(input.dataset.value); });
  input.addEventListener("keydown", (ev) => {
    const lis = Array.from(menu.querySelectorAll("li[data-n]"));
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
      ev.preventDefault(); if (menu.hidden) open("");
      if (!lis.length) return;
      active = (active + (ev.key === "ArrowDown" ? 1 : -1) + lis.length) % lis.length;
      lis.forEach((li, n) => li.classList.toggle("active", n === active));
      lis[active].scrollIntoView({ block: "nearest" });
    } else if (ev.key === "Enter" && !menu.hidden) { ev.preventDefault(); const li = lis[active < 0 ? 0 : active]; if (li) pick(shown[Number(li.dataset.n)]); }
    else if (ev.key === "Escape") close();
  });
  set(value);
  box.setValue = set;
  return box;
}

/* ---------- navigation, badges and the definition picker ---------- */
const NAV = [
  ["/portfolio", "1. Portfolios", "Cached parent lists"], ["/source", "2. Source", "Data file and schema"], ["/custom-forms", "3. Custom forms", "Forms and fields"],
  ["/definition", "4. Definition", "Object, forms, parent"], ["/field-mapping", "5. Field mapping", "Source to target"], ["/calculated-fields", "6. Calculated fields", "Documentation"],
  ["/options-mapping", "7. Option values", "Resolve call-outs"], ["/field-validation", "8. Validation", "Pre-check"], ["/load", "9. Load", "Staged push"],
  ["/crosswalk", "10. Crosswalk", "Relationships"], ["/crosswalk/purge", "Purge", "Database only"], ["/reconciliation", "Reconciliation", "Find lost creates"],
];
const NAV_BOTTOM = [["/setup", "Setup", "Config and database"], ["/log", "API call log", "Every call"]];
let PAGES_AVAILABLE = null;

function drawNav() {
  const here = location.pathname === "/" ? "/setup" : location.pathname;
  const link = ([href, label, sub]) => el("li", {}, el("a", { class: "nav-link" + (href === here ? " current" : ""), href }, el("span", { class: "nav-label", text: label }), el("span", { class: "nav-sub", text: sub })));
  const on = (p) => !PAGES_AVAILABLE || PAGES_AVAILABLE.includes(p[0]);
  fill($("sidenav"), el("ul", {}, NAV.filter(on).map(link)), el("ul", { class: "nav-bottom" }, NAV_BOTTOM.filter(on).map(link)));
}

/* The chosen definition is carried from page to page in this tab (its ID only). */
const DEF_KEY = "loader.definitionId";
function rememberDefinition(id) { try { sessionStorage.setItem(DEF_KEY, id || ""); } catch (e) { /* storage may be blocked */ } }
function chosenDefinition() {
  const fromUrl = new URLSearchParams(location.search).get("definition");
  if (fromUrl) { rememberDefinition(fromUrl); return fromUrl; }
  try { return sessionStorage.getItem(DEF_KEY) || ""; } catch (e) { return ""; }
}
/* A "which definition" row at the top of a page. Calls onChange(id) once at the start and whenever the choice changes. */
async function definitionPicker(host, onChange) {
  const data = await get("/api/definitions");
  const list = data.definitions;
  if (!list.length) { fill(host, note("info", "There is no load definition yet. ", el("a", { href: "/definition", text: "Create one on the Definition page." }))); return null; }
  let id = chosenDefinition();
  if (!list.some((d) => String(d.definition_id) === String(id))) id = String(list[0].definition_id);
  rememberDefinition(id);
  const sel = el("select", { "aria-label": "Load definition" }, list.map((d) => el("option", { value: d.definition_id, text: d.name + " (" + d.obj_code + ")" })));
  sel.value = id;
  let last = id;
  sel.addEventListener("change", async () => {
    if (dirty.count && !(await dialog({ title: "Unapplied changes", body: el("p", { text: "There are changes on this page that were not applied. Leave them behind?" }), confirm: "Discard changes" }))) { sel.value = last; return; }
    dirty.count = 0; last = sel.value; rememberDefinition(sel.value);
    act(null, () => onChange(sel.value));
  });
  fill(host, el("div", { class: "card" }, el("div", { class: "row" }, el("label", { text: "Load definition: " }), sel, el("a", { href: "/definition", text: "Edit definitions" }))));
  await onChange(id);
  return id;
}

/* Blocking reasons a definition carries (for example a form field conflict): shown as a banner on field mapping and everything after it. */
function blockers(host, list) {
  if (!list || !list.length) { clear(host); return false; }
  fill(host, note("err", el("b", { text: "This definition is incomplete." }), el("ul", {}, list.map((b) => el("li", {}, b.message + " ", b.href ? el("a", { href: b.href, text: "Fix it" }) : null)))));
  return true;
}

async function initPage(main) {
  drawNav();
  try {
    const s = await get("/api/status");
    PAGES_AVAILABLE = s.pages || null;
    drawNav();
    const wf = s.config.workfront_key && s.config.host;
    fill($("badges"),
      s.demo ? el("span", { class: "badge demo", text: "DEMO: mock servers, fabricated data" }) : null,
      el("span", { class: "badge " + (wf ? "ok" : "bad"), text: wf ? "Workfront: " + s.config.host : "Workfront: not configured" }),
      s.config.production ? el("span", { class: "badge bad", text: "PRODUCTION" }) : null,
      el("span", { class: "badge " + (s.db.connected ? "ok" : "bad"), text: s.db.connected ? "Database connected" : "No database" }));
    if (s.demo) { const b = $("demoBanner"); if (b) { b.hidden = false; if (s.demo_hint) b.appendChild(el("details", {}, el("summary", { text: "Demo help" }), el("p", { text: s.demo_hint }))); } }
    if (main) await main(s);
  } catch (e) { showError(e); }
}

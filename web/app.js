"use strict";
// Email text is untrusted: every value goes through esc() before it is put in the page.
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const $ = (q, root = document) => root.querySelector(q);
const money = v => "USD " + Number(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const price = v => Number(v).toFixed(Math.max(2, (String(v).split(".")[1] || "").length));
const sleep = ms => new Promise(r => setTimeout(r, ms));
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
const STATUSES = ["READY", "REVIEW", "IGNORE", "DUPLICATE"];
const MEANING = { READY: "All checks passed", REVIEW: "A person must check it", IGNORE: "Not an order", DUPLICATE: "Same email received again" };
const VIEWS = { dashboard: "Dashboard", emails: "Email Processing", review: "Review Centre", orders: "Sales Orders" };

let state, view = "dashboard", filter = "ALL", selected = 1, reviewing = null, busy = false;

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error);
  return data;
}
function toast(text, bad = false) {
  const t = $("#toast");
  t.textContent = text; t.className = "show" + (bad ? " bad" : "");
  clearTimeout(toast.timer); toast.timer = setTimeout(() => t.className = "", 4200);
}
const attempt = async work => { try { return await work(); } catch (e) { toast(e.message, true); } };

/* ---------- shared pieces ---------- */
const tag = s => `<span class="tag ${esc(s)}">${esc(s)}</span>`;
const inReview = () => state.processed ? state.messages.filter(m => m.status === "REVIEW") : [];
const ICON = { pass: "M4 12l5 5L20 6", fail: "M6 6l12 12M18 6L6 18", skip: "M6 12h12" };

function checklist(m) {
  if (!m.checks.length) return `<p>${esc(m.reasons.join("; "))}</p>`;
  return `<ul class="checks">${m.checks.map((c, i) => `<li class="${c.state}" style="--i:${i}">
    <svg viewBox="0 0 24 24" role="img" aria-label="${{ pass: "Passed", fail: "Failed", skip: "Not checked" }[c.state]}"><path d="${ICON[c.state]}"/></svg>
    <span>${esc(c.check)}</span><span>${esc(c.detail || (c.state === "pass" ? "Passed" : ""))}</span></li>`).join("")}</ul>`;
}
function marked(text, marks) {            // highlight without ever inserting raw email text
  const spots = [];
  for (const m of [...marks].sort((a, b) => (b.kind === "danger") - (a.kind === "danger"))) {
    const at = text.indexOf(m.text);
    if (m.text && at >= 0 && !spots.some(s => at < s.end && s.at < at + m.text.length)) spots.push({ at, end: at + m.text.length, kind: m.kind });
  }
  let out = "", pos = 0;
  for (const s of spots.sort((a, b) => a.at - b.at)) {
    out += esc(text.slice(pos, s.at)) + `<mark class="${s.kind}">${esc(text.slice(s.at, s.end))}</mark>`; pos = s.end;
  }
  return out + esc(text.slice(pos));
}
const mail = m => `<div class="mail"><div><b>${marked(m.subject, m.highlights || [])}</b></div><div class="muted">From ${esc(m.sender)}</div><pre>${marked(m.body, m.highlights || [])}</pre></div>`;

function extracted(m) {
  const ai = m.ai_output && Array.isArray(m.ai_output.lines) ? m.ai_output : null;
  const aiLine = l => ai?.lines.find(a => String(a?.item_code).toUpperCase() === l.item_code);
  const pcs = l => m.drafts.find(d => d.item_code === l.item_code);
  return `<div class="scroll"><table><tr><th>Field</th><th>${m.corrected ? "Reviewer" : "Rules"}</th>${ai ? "<th>AI</th>" : ""}<th>Result</th></tr>
    <tr><td>PO reference</td><td>${esc(m.extraction.po_reference ?? "Not found")}</td>${ai ? `<td>${esc(ai.po_reference ?? "Not found")}</td>` : ""}<td></td></tr>
    ${m.extraction.lines.map(l => { const a = aiLine(l), d = pcs(l);
      return `<tr><td>${esc(l.item_code)}</td><td>${esc(l.quantity ?? "No quantity")} ${esc(l.unit ?? "")}${l.requested_price ? ` at USD ${esc(l.requested_price)}` : ""}</td>
      ${ai ? `<td>${a ? `${esc(a.quantity ?? "No quantity")} ${esc(a.unit ?? "")}` : "Not found"}</td>` : ""}
      <td class="num">${d ? `${esc(d.quantity_pcs)} PCS x ${price(d.approved_unit_price_usd)} = <b>${money(d.line_total_usd)}</b>` : m.status === "DUPLICATE" ? "Not added again" : "On hold"}</td></tr>`; }).join("")}</table></div>`;
}
const alertBox = m => m.locked ? `<div class="alert" role="alert">Security alert: this email contains suspicious instructions. They were not followed.</div>` : "";
function detail(m) {
  return `${alertBox(m)}<div class="row" style="margin-bottom:14px"><h2 style="margin:0">${esc(m.message_id)}</h2>${tag(m.status)}${m.corrected ? "<span class='muted'>Corrected by reviewer</span>" : ""}</div>
    ${mail(m)}<h3>What was extracted</h3>${m.intent === "ORDER" ? extracted(m) : "<p>No order in this message.</p>"}
    ${m.ai_output ? `<details><summary>Raw AI extraction</summary><pre style="white-space:pre-wrap">${esc(JSON.stringify(m.ai_output,null,2))}</pre></details>` : ""}
    <h3>Why this status</h3>${checklist(m)}<p class="next ${m.status}"><b>Next step:</b> ${esc(m.next_step)}</p>`;
}
const noData = text => `<div class="card empty"><h2>No file uploaded</h2><p class="muted">${text}</p><button class="btn main" data-go="dashboard">Go to upload</button></div>`;
const needRun = text => !state.dataset ? noData(text) : `<div class="card empty"><h2>No results yet</h2><p class="muted">${text}</p><button class="btn main" data-go="dashboard">Go to Dashboard</button></div>`;
const title = (t, right = "") => `<header class="top"><h1>${t}</h1>${right}</header>`;

/* ---------- 1. dashboard ---------- */
const chip = m => `<button class="chip" data-open="${m.position}" data-chip="${m.position}" title="${esc(m.subject)}">${esc(m.message_id.replace("MSG-", "#") || "No ID")}</button>`;
function welcome() {
  const n = state.saved_drafts;
  return title("Dashboard") + `<section class="drop" id="drop"><div class="parcels" aria-hidden="true"><i></i><i></i><i></i></div>
      <h2>Upload your order inbox</h2><p class="muted">Drop a JSON file here, or choose one. It needs inbox, customers, items and approved_prices.</p>
      <input type="file" id="file" accept=".json,application/json" hidden>
      <div class="row"><button class="btn main" id="upload">Choose JSON file</button><button class="btn" id="sample">Use sample data</button></div></section>
    ${n ? `<section class="card saved"><div><b>${n} draft ${n === 1 ? "order is" : "orders are"} saved from earlier.</b><p class="muted">Keep them, and the same orders will not be added twice. Clear them to test from zero.</p></div><button class="btn" id="reset">Clear drafts and corrections</button></section>` : ""}`;
}
function dashboard() {
  if (!state.dataset) return welcome();
  const done = state.processed, s = state.summary;
  const right = `<div class="row toolbar">
    <button class="btn" id="new">New upload</button>
    <button class="btn main" id="process">${done ? "Process again" : "Process orders"}</button></div>`;
  const bins = STATUSES.map(x => { const ms = done ? state.messages.filter(m => m.status === x) : [];
    return `<div class="bin ${x}"><header><span>${x}</span><b class="num" data-bin="${x}">${ms.length}</b></header><p>${MEANING[x]}</p><div class="chips" data-chips="${x}">${ms.map(chip).join("")}</div></div>`; }).join("");
  return title("Dashboard", right) + `
    <section class="card"><h2>Inbox: ${esc(state.dataset)}</h2>
      <p class="muted" id="engine">${state.groq_enabled ? (done ? "Groq extraction · "+state.responses+" responses · "+state.failures+" failed or skipped after errors" : "Groq enabled. Process orders sends synthetic email subjects and bodies to Groq for extraction.") : "Local rules · Groq key not configured"}</p>
      ${state.failures ? '<p class="alert">Groq could not verify some messages. Check Email Processing for the affected orders before retrying.</p>' : ""}
      ${done ? "" : `<div class="belt" id="belt">${state.messages.map(chip).join("") || "<p>This file has no messages.</p>"}</div>`}
      <div id="progress"></div><div class="bins">${bins}</div></section>
    ${done ? `<section class="kpis">${[[s.messages_total, "messages received"], [s.ready_orders, "READY orders"], [s.ready_lines, "READY lines"], [s.ready_value_usd, "READY value (USD)", 2], [state.registered.new_orders, "new drafts in this run"]]
      .map(([v, l, d]) => `<div><b class="num" data-count="${esc(v)}" data-digits="${d || 0}">${esc(v)}</b><span>${l}</span></div>`).join("")}</section>
    <section class="grid2">${donut(s)}${bars("READY value by customer", state.by_customer, money, "var(--ready)", "No READY orders.")}${bars("Why messages are on hold", state.problems, v => v, "#d98a1f", "Nothing is on hold.")}</section>` : ""}
    <p class="row" style="margin-top:18px"><button class="btn plain" id="reset">Clear drafts and corrections</button></p>`;
}
function donut(s) {
  let start = 0; const total = s.messages_total || 1;
  const arcs = STATUSES.map(x => { const share = s.messages_by_status[x] / total * 100, at = start; start += share;
    return share ? `<circle class="${x}" cx="21" cy="21" r="15.915" stroke-dasharray="0 100" stroke-dashoffset="${-at}" data-share="${share}"><title>${x}: ${s.messages_by_status[x]}</title></circle>` : ""; }).join("");
  return `<div class="card"><h2>Messages by status</h2><div class="donut"><svg viewBox="0 0 42 42" role="img" aria-label="Messages by status">${arcs}</svg>
    <div class="legend">${STATUSES.map(x => `<span class="${x}">${x} <b>${s.messages_by_status[x]}</b></span>`).join("")}</div></div></div>`;
}
function bars(name, rows, show, colour, none) {
  const max = Math.max(...rows.map(r => Number(r[1])), 1);
  return `<div class="card"><h2>${name}</h2>${rows.map(([l, v]) => `<div class="bar" style="--f:${colour}"><div><span>${esc(l)}</span><b class="num">${esc(show(v))}</b></div><i style="width:${Number(v) / max * 100}%"></i></div>`).join("") || `<p class="muted">${none}</p>`}</div>`;
}

function animateNumbers() {
  document.querySelectorAll("[data-share]").forEach(c => requestAnimationFrame(() => requestAnimationFrame(() => c.setAttribute("stroke-dasharray", `${c.dataset.share} 100`))));
  if (calm) return;
  document.querySelectorAll("[data-count]").forEach(el => {
    const end = Number(el.dataset.count), digits = Number(el.dataset.digits), t0 = performance.now();
    const text = v => v.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
    (function step(t) { const p = Math.min(1, Math.max(0, (t - t0) / 800)); el.textContent = text(end * (1 - (1 - p) ** 3)); if (p < 1) requestAnimationFrame(step); })(t0);
  });
}
async function processOrders() {
  if (busy) return;
  busy = true;
  if (state.processed) { state = { ...state, processed: false }; render(); }
  $("#process").disabled = $("#new").disabled = true; $("#belt").classList.add("moving");
  try {
    const res = await fetch("/api/process", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({}) });
    const reader = res.body.getReader(), decoder = new TextDecoder(); let buffer = "", next = null;
    for (;;) {
      const { done, value } = await reader.read();
      buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
      const rows = buffer.split("\n"); buffer = rows.pop();
      for (const row of rows.filter(Boolean)) {
        const msg = JSON.parse(row);
        if (msg.error) throw new Error(msg.error);
        if (msg.total && $("#progress")) $("#progress").innerHTML = `<div class="progress"><i style="width:${msg.done / msg.total * 100}%"></i></div><p class="muted">Checked ${msg.done} of ${msg.total} emails</p>`;
        if (msg.state) next = msg.state;
      }
      if (done) break;
    }
    if (!next) throw new Error("Processing stopped before it finished.");
    if (view === "dashboard" && !calm) await sortChips(next);
    state = next;
    const n = state.registered.new_orders, old = state.registered.already_registered;
    toast(`${n} new drafts${old ? `, ${old} already existed and were not added again` : ""}.`);
  } catch (e) { toast(e.message, true); state = await api("/api/state"); }
  busy = false; reviewing = null; render();
}
async function sortChips(next) {          // shows the real result, one message at a time
  const pace = Math.min(110, 2600 / Math.max(1, next.messages.length));
  for (const m of next.messages) {
    const el = $(`[data-chip="${m.position}"]`), bin = $(`[data-chips="${m.status}"]`);
    if (!el || !bin) return;
    const a = el.getBoundingClientRect(), space = document.createElement("span");
    space.style.cssText = `width:${a.width}px;height:${a.height}px`; el.replaceWith(space); bin.append(el);
    const b = el.getBoundingClientRect();
    el.animate([{ transform: `translate(${a.left - b.left}px,${a.top - b.top}px)` }, { transform: `translate(${(a.left - b.left) / 2}px,${(a.top - b.top) / 2 - 26}px) rotate(5deg)`, offset: .5 }, { transform: "none" }], { duration: 520, easing: "cubic-bezier(.3,.7,.3,1)" });
    const count = $(`[data-bin="${m.status}"]`); count.textContent = Number(count.textContent) + 1;
    await sleep(pace);
  }
  await sleep(480);
}

/* ---------- 2. email processing ---------- */
const item = (m, current) => `<button class="item" data-pick="${m.position}" ${m.position === current ? 'aria-current="true"' : ""}><div><span>${esc(m.message_id)}</span>${tag(m.status)}</div><small>${esc(m.subject)}</small></button>`;
function emails() {
  if (!state.processed) return title(VIEWS.emails) + needRun("Process the orders to see each email, its extracted data and its checks.");
  const list = state.messages.filter(m => filter === "ALL" || m.status === filter);
  if (!list.some(m => m.position === selected)) selected = list[0]?.position;
  const m = state.messages.find(x => x.position === selected);
  return title(VIEWS.emails, '<a class="btn" href="/download/order_log.csv" download>Download log (CSV)</a>') +
    `<div class="pills">${["ALL", ...STATUSES].map(s => `<button data-filter="${s}" aria-pressed="${s === filter}">${s === "ALL" ? "All" : s}</button>`).join("")}</div>
    <div class="split"><div class="card list">${list.map(x => item(x, selected)).join("") || "<p class='muted'>No messages.</p>"}</div><section class="card" id="detail">${m ? detail(m) : ""}</section></div>`;
}

/* ---------- 3. review centre ---------- */
const UNITS = ["", "pcs", "cartons"];
const lineRow = (l = {}) => { const units = l.unit && !UNITS.includes(l.unit) ? [...UNITS, l.unit] : UNITS;
  return `<div class="line"><label>Item code<input name="item_code" list="items" value="${esc(l.item_code)}"></label><label>Quantity<input name="quantity" inputmode="numeric" value="${esc(l.quantity)}"></label>
  <label>Unit<select name="unit">${units.map(u => `<option value="${esc(u)}" ${u === (l.unit || "") ? "selected" : ""}>${esc(u || "Not stated")}</option>`).join("")}</select></label>
  <label>Requested USD<input name="requested_price" inputmode="decimal" placeholder="None" value="${esc(l.requested_price)}"></label><button type="button" class="btn plain" data-remove>Remove</button></div>`; };
function review() {
  if (!state.processed) return title(VIEWS.review) + needRun("Messages that need a person will appear here.");
  const list = inReview(); if (!list.some(m => m.position === reviewing)) reviewing = list[0]?.position;
  const m = list.find(x => x.position === reviewing);
  const form = !m ? "" : m.locked ? `<p class="next REVIEW">This order cannot be released here. Ask the customer for a clean order without these instructions.</p>` :
    `<form id="fix"><h3>Correct the extracted data</h3><p class="muted" style="margin-bottom:12px">The original email stays unchanged. Customer and approved prices come from master data and cannot be edited here.</p>
      <label style="max-width:260px;margin-bottom:12px">PO reference<input name="po" value="${esc(m.extraction.po_reference)}"></label>
      <div id="lines">${(m.extraction.lines.length ? m.extraction.lines : [{}]).map(lineRow).join("")}</div><button type="button" class="btn plain" id="addline">Add line</button>
      <div class="fields"><label>Your name<input name="reviewer" required maxlength="80"></label><label>Evidence<input name="evidence" required maxlength="500" placeholder="Customer confirmed by phone on 30 Dec"></label></div>
      <button class="btn main">Save and check again</button></form>`;
  const values = v => `${v.po_reference || "No PO"}: ` + v.lines.map(l => `${l.item_code} ${l.quantity || "no quantity"} ${l.unit || ""}${l.requested_price ? ` at USD ${l.requested_price}` : ""}`).join(", ");
  return title(VIEWS.review, `<span class="muted">${list.length} on hold</span>`) + (m ? `<div class="split"><div class="card list">${list.map(x => item(x, reviewing)).join("")}</div>
      <section class="card" id="detail">${alertBox(m)}${mail(m)}<h3>Checks</h3>${checklist(m)}<p class="next REVIEW"><b>Next step:</b> ${esc(m.next_step)}</p>${form}</section></div>` : '<div class="card empty"><h2>Nothing to review</h2></div>') +
    `<datalist id="items">${state.items.map(i => `<option value="${esc(i)}">`).join("")}</datalist><section class="card"><h2>Correction history</h2>${state.history.map(h => `<div class="history"><b>${esc(h.message_id)}</b> by ${esc(h.reviewer)}, ${esc(new Date(h.created_at).toLocaleString())}
      <div class="muted">Before: ${esc(values(h.original))}</div><div>After: ${esc(values(h.corrected))}</div><div>Evidence: ${esc(h.evidence)}</div><div>Result: ${esc(h.result)}</div></div>`).join("") || '<p class="muted">No corrections yet.</p>'}</section>`;
}

/* ---------- 4. sales orders ---------- */
function orders() {
  if (!state.processed) return title(VIEWS.orders) + needRun("READY orders will appear here as drafts.");
  const ready = state.messages.filter(m => m.status === "READY");
  return title(VIEWS.orders, `<div class="row"><a class="btn main" href="/download/orders.xlsx" download>Download Excel</a><a class="btn" href="/download/draft_orders.csv" download>Download CSV</a></div>`) +
    `<p style="margin-bottom:18px">${ready.length} draft orders, total <b>${money(state.summary.ready_value_usd)}</b>. Each one waits for human approval.</p><div class="orders">${ready.map(m => `<article class="card"><span class="stamp">DRAFT</span>
      <h2 style="margin-bottom:2px">${esc(m.extraction.po_reference)}</h2><p class="muted">${esc(m.customer.name)} (${esc(m.customer.customer_id)}), ${esc(m.message_id)}${m.corrected ? ", corrected by reviewer" : ""}</p>
      <div class="scroll" style="margin-top:14px"><table><tr><th>Item</th><th>Ordered</th><th class="n">PCS</th><th class="n">Price</th><th class="n">Total</th></tr>${m.drafts.map(d => `<tr><td>${esc(d.item_code)}</td><td>${esc(d.original_quantity)} ${esc(d.original_unit)}</td><td class="n">${esc(d.quantity_pcs)}</td><td class="n">${price(d.approved_unit_price_usd)}</td><td class="n">${esc(d.line_total_usd)}</td></tr>`).join("")}</table></div>
      <div class="total num"><span>Total</span><span>${money(m.drafts.reduce((a, d) => a + Math.round(Number(d.line_total_usd) * 100), 0) / 100)}</span></div></article>`).join("")}</div>`;
}

/* ---------- navigation and events ---------- */
const RENDER = { dashboard, emails, review, orders };
function render() {
  const names = Object.keys(VIEWS), n = inReview().length;
  $("#nav").innerHTML ||= `<span class="slider"></span>` + names.map(k => `<button data-go="${k}"></button>`).join("");
  names.forEach(k => { const b = $(`#nav [data-go=${k}]`); b.innerHTML = VIEWS[k] + (k === "review" && n ? `<b>${n}</b>` : ""); k === view ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current"); });
  $(".slider").style.transform = `translateY(${names.indexOf(view) * 47}px)`;
  $("#main").innerHTML = `<div class="view">${RENDER[view]()}</div>`;
  [...$(".view").children].forEach((el, i) => el.style.setProperty("--i", i));
  if (view === "dashboard" && state.dataset) { if (state.processed) animateNumbers(); }
}
function go(v) { if (busy) return toast("Please wait until processing has finished."); $("#toast").className = ""; view = v; render(); scrollTo(0, 0); $("#main").focus({ preventScroll: true }); }
function repick(position) {               // change only the detail so the list keeps its scroll position
  const top = $(".list").scrollTop;
  view === "review" ? reviewing = position : selected = position;
  render(); $(".list").scrollTop = top; $(`[data-pick="${position}"]`).focus({ preventScroll: true });
}

document.addEventListener("click", async e => {
  const b = e.target.closest("button"); if (!b) return; const d = b.dataset;
  if (d.go) go(d.go);
  else if (d.open) { if (!state.processed) return toast("Click Process orders first."); selected = Number(d.open); filter = "ALL"; go("emails"); }
  else if (d.pick) repick(Number(d.pick));
  else if (d.filter) { filter = d.filter; render(); }
  else if ("remove" in d) { if ($("#lines").children.length > 1) b.closest(".line").remove(); else toast("An order needs at least one line.", true); }
  else if (b.id === "addline") $("#lines").insertAdjacentHTML("beforeend", lineRow());
  else if (b.id === "upload") $("#file").click();
  else if (b.id === "process") processOrders();
  else if (b.id === "new") attempt(async () => { state = await api("/api/new", {}); render(); });
  else if (b.id === "sample") attempt(async () => { opened(await api("/api/sample", {})); });
  else if (b.id === "reset") {
    if (!d.sure) { d.sure = "1"; b.textContent = "Click again to clear everything"; setTimeout(() => { delete d.sure; b.textContent = "Clear drafts and corrections"; }, 4000); }
    else attempt(async () => { state = await api("/api/reset", {}); render(); toast("Drafts and corrections cleared."); });
  }
});
document.addEventListener("change", e => {

  if (e.target.id === "file" && e.target.files[0]) { upload(e.target.files[0]); e.target.value = ""; }
});
function opened(next) { state = next; selected = 1; reviewing = null; filter = "ALL"; render(); toast(`${state.messages.length} messages loaded. Click Process orders.`); }
const upload = f => attempt(async () => {
  if (f.size > 4.5e6) throw new Error("The file is larger than 4.5 MB.");
  opened(await api("/api/upload", { name: f.name, content: await f.text() }));
});
for (const type of ["dragover", "dragleave", "drop"]) document.addEventListener(type, e => {
  e.preventDefault();                     // a file dropped anywhere must not replace the page
  const box = $("#drop"); if (!box) return;
  box.classList.toggle("over", type === "dragover");
  if (type === "drop" && e.dataTransfer.files[0]) upload(e.dataTransfer.files[0]);
});
document.addEventListener("submit", async e => {
  e.preventDefault(); const f = e.target, button = $("button.main", f); if (button.disabled) return; button.disabled = true;
  if (f.id === "fix") await attempt(async () => {
    const lines = [...f.querySelectorAll(".line")].map(l => Object.fromEntries([...l.querySelectorAll("[name]")].map(i => [i.name, i.value.trim()])));
    const id = state.messages.find(m => m.position === reviewing).message_id;
    const r = await api("/api/correct", { position: reviewing, po_reference: f.po.value, lines, reviewer: f.reviewer.value, evidence: f.evidence.value });
    state = r.state; render(); scrollTo({ top: 0, behavior: "smooth" });
    toast(r.status === "READY" ? `${id} passed all checks and is now a draft.` : `${id} is still on hold. See the checks.`, r.status !== "READY");
  });
  button.disabled = false;
});
attempt(async () => { state = await api("/api/new", {}); render(); });      // every page load starts empty

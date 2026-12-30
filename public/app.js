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
const VIEWS = { dashboard: "Dashboard", emails: "Email Processing", review: "Review Centre", orders: "Sales Orders", playground: "AI Playground" };

let state, view = "dashboard", filter = "ALL", selected = 1, reviewing = null, busy = false;

let switchController;
let source={}, tickets={}, files={}, snapshot={};
const storageKey="orderdesk-v5";
try { snapshot=JSON.parse(sessionStorage.getItem(storageKey)||"{}") } catch {}
let runs=[], active=null, db, legacy=snapshot, storageError=false;
function transact(action){
  return new Promise((resolve,reject)=>{
    const tx=db.transaction("runs","readwrite");
    const req=action(tx.objectStore("runs"));
    tx.oncomplete=()=>resolve(req.result);
    tx.onabort=()=>reject(tx.error);
  });
}
async function loadRuns(){
  try{
    db=await new Promise((resolve,reject)=>{
      const req=indexedDB.open("orderdesk-results",1);
      req.onupgradeneeded=()=>req.result.createObjectStore("runs",{keyPath:"id"});
      req.onsuccess=()=>resolve(req.result);
      req.onerror=()=>reject(req.error);
    });
    runs=(await transact(store=>store.getAll())).sort((a,b)=>b.date-a.date);
  }catch{storageError=true}
}
async function remember(result,correction){
  snapshot=result.snapshot; files=result.files;
  result.state.unique=state.unique;
  if(!correction || !active) active=crypto.randomUUID();
  const record=structuredClone({id:active,date:Date.now(),source,tickets,files,snapshot,state:result.state});
  runs=[record,...runs.filter(x=>x.id!==active)];
  try{await transact(store=>store.put(record))}
  catch{storageError=true}
}
function savedResults(){
  const warn=storageError?'<p role="alert">Storage unavailable or full. Download your results before leaving.</p>':'';
  const old=legacy.drafts?.length||legacy.notes?.length;
  if(!runs.length&&!old)return warn;
  return warn+`<section class="card records"><header><h2>Saved results</h2>
    <details><summary aria-label="History options" title="History options">&bull;&bull;&bull;</summary>
    <button class="btn danger" id="clearRuns">Delete all history</button></details></header>
    ${runs.map((r,i)=>`<article><div class="runInfo"><b>${esc(r.state.dataset)}</b>
    <div class="muted">${esc(new Date(r.date).toLocaleString())} &middot; ${r.state.messages.length} messages &middot; ${modeLabel(r.state)}</div>
    <div class="counts">${STATUSES.map(k=>`<span>${r.state.messages.filter(m=>m.status===k).length} ${k.toLowerCase()}</span>`).join("")}</div></div>
    <div class="row"><button class="btn main" data-restore="${i}">Open</button>
    <button class="btn" data-excel="${i}">Download Excel</button><button class="btn danger" data-erase="${i}">Delete</button></div></article>`).join("")}
    ${old?'<article>Older draft records only. Upload the original inbox to rebuild the full report.<button class="btn danger" data-erase="old">Delete</button></article>':""}
    </section>`;
}
async function manageRuns(b){
  const d=b.dataset;
  if(d.restore!==undefined){
    const r=structuredClone(runs[d.restore]);
    ({source,snapshot,tickets,files,state}=r);active=r.id;
    selected=1;reviewing=null;filter="ALL";go("dashboard");return;
  }
  if(d.excel!==undefined){
    const r=runs[d.excel];
    const messages=r.state.messages.map(({position,message_id,sender,subject,body,status,reasons,customer,extraction,drafts,ai_check})=>
      ({position,message_id,sender,subject,body,status,reasons,customer,extraction,drafts,ai_check}));
    const res=await fetch("/api/excel",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({messages})}).catch(()=>null);
    const made=res?.ok?(await res.json()).file:null;
    if(!made)return toast("The Excel file could not be made. Check that the app is running.",true);
    downloadFile("orders.xlsx",{"orders.xlsx":made},r.state.dataset.replace(/\.json$/i,"")+"-results-"+r.date+".xlsx");return;
  }
  const all=b.id==="clearRuns", old=d.erase==="old", r=runs[d.erase];
  document.querySelector(".records details")?.removeAttribute("open");
  if(!confirm(all?"Delete all Order Desk history, including saved results, drafts and corrections in this browser?":old?"Delete older draft and correction records?":"Delete the saved result for "+r.state.dataset+" from "+new Date(r.date).toLocaleString()+"?"))return;
  if(db&&!old)await transact(store=>all?store.clear():store.delete(r.id));
  if(all||old){legacy={};try{sessionStorage.removeItem(storageKey)}catch{}}
  if(!old)runs=all?[]:runs.filter(x=>x.id!==r.id);
  if(all||active===r?.id){active=null;snapshot={};state=await api("/api/new")}
  render();
}
function empty(){
  return {dataset:null,processed:false,messages:[],saved_drafts:new Set((snapshot.drafts||[]).map(x=>JSON.stringify(x.slice(0,2)))).size}
}
async function api(path, body={}) {
  if(path==="/api/reset"){ snapshot={}; tickets={}; files={}; try{sessionStorage.removeItem(storageKey)}catch{} return empty() }
  if(path==="/api/new"){ source={}; tickets={}; files={}; return empty() }
  if(path==="/api/state") return state;
  const upload=path==="/api/upload" || path==="/api/sample";
  const incoming=path==="/api/sample"?{sample:true}:body;
  const payload=upload?{source:incoming}:path==="/api/extract"?body:{source,snapshot,tickets,method:path==="/api/process"?body.method:state.method,change:body};
  const res=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},signal:path==="/api/extract"?AbortSignal.any([switchController.signal,AbortSignal.timeout(20000)]):undefined,body:JSON.stringify(payload)});
  const data=await res.json().catch(()=>({error:"Server unavailable. Retry with a smaller dataset."}));
  if(!res.ok || data.error) throw new Error(data.error||"Processing failed.");
  if(upload){active=null;snapshot=runs.find(r=>r.source.content===incoming.content)?.snapshot||legacy;source=incoming;files={};tickets={}}
  if(data.files) await remember(data,path==="/api/correct");
  return data;
}
document.addEventListener("click",e=>{
 const link=e.target.closest('a[download]');
 if(!link || !link.getAttribute("href").startsWith("/download/"))return;
 e.preventDefault();
 const name=link.getAttribute("href").split("/").pop();
 downloadFile(name,files,name);
});
function downloadFile(name,archive,filename){
 if(!archive[name]) return toast("Process the inbox first.",true);
 const bytes=Uint8Array.from(atob(archive[name]),c=>c.charCodeAt(0));
 const url=URL.createObjectURL(new Blob([bytes],{type:name.endsWith(".csv")?"text/csv":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}));
 const a=document.createElement("a");a.href=url;a.download=filename;a.click();
 setTimeout(()=>URL.revokeObjectURL(url),30000);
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
function detail(m,mode=state.mode) {
  return `${alertBox(m)}<div class="row" style="margin-bottom:14px"><h2 style="margin:0">${esc(m.message_id)}</h2>${tag(m.status)}${m.corrected ? "<span class='muted'>Corrected by reviewer</span>" : ""}</div>
    ${mail(m)}<h3>What was extracted</h3>${m.intent === "ORDER" ? extracted(m) : "<p>No order in this message.</p>"}
    <p class="muted">Extraction &middot; ${esc(m.corrected?"Reviewer correction":m.status==="DUPLICATE"?"Duplicate skipped":m.ai_check?.startsWith("Python rules")?m.ai_check:mode==="groq"?"Groq + Python validation":mode==="replay"?"Recorded AI + Python validation":"Python rules")}</p>
    ${m.ai_output ? `<details><summary>Raw AI extraction</summary><pre style="white-space:pre-wrap">${esc(JSON.stringify(m.ai_output,null,2))}</pre></details>` : ""}
    <h3>Why this status</h3>${checklist(m)}<p class="next ${m.status}"><b>Next step:</b> ${esc(m.next_step)}</p>`;
}
const noData = text => `<div class="card empty"><h2>No file uploaded</h2><p class="muted">${text}</p><button class="btn main" data-go="dashboard">Go to upload</button></div>`;
const needRun = text => !state.dataset ? noData(text) : `<div class="card empty"><h2>No results yet</h2><p class="muted">${text}</p><button class="btn main" data-go="dashboard">Go to Dashboard</button></div>`;
const title = (t, right = "") => `<header class="top"><h1>${t}</h1>${right}</header>`;

/* ---------- 1. dashboard ---------- */
const chip = m => `<button class="chip" data-open="${m.position}" data-chip="${m.position}" title="${esc(m.subject)}">${esc(m.message_id.replace("MSG-", "#") || "No ID")}</button>`;
function welcome() {

  return title("Dashboard") + `<section class="drop" id="drop"><div class="parcels" aria-hidden="true"><i></i><i></i><i></i></div>
      <h2>Upload your order inbox</h2>
      <input type="file" id="file" accept=".json,application/json" hidden>
      <div class="row" style="justify-content:center;margin-top:20px"><button class="btn main" id="upload">Upload dataset</button></div></section>
    ${savedResults()}`;
}
function modeLabel(run) {
  if(run.mode==="replay")return "Recorded AI";
  if(run.mode!=="groq")return "Python rules";
  if(run.method==="switched")return "AI switched to rules";
  return run.failures?"AI with rules fallback":"Groq AI";
}
function dashboard() {
  if (!state.dataset) return welcome();
  const done = state.processed, s = state.summary;
  const right = `<div class="row toolbar">
    <button class="btn" id="new">New upload</button>
    </div>`;
  const bins = STATUSES.map(x => { const ms = done ? state.messages.filter(m => m.status === x) : [];
    return `<div class="bin ${x}"><header><span>${x}</span><b class="num" data-bin="${x}">${ms.length}</b></header><p>${MEANING[x]}</p><div class="chips" data-chips="${x}">${ms.map(chip).join("")}</div></div>`; }).join("");
  return title("Dashboard", right) + `
    ${state.groq_error ? `<div class="alert">${esc(state.groq_error)}</div>` : ""}
    <section class="card"><h2>Inbox: ${esc(state.dataset)}</h2>
      <p class="muted" id="engine">${done ? modeLabel(state)+(state.mode==="groq"?" &middot; "+state.responses+" responses &middot; "+state.failures+" using Python rules":"") : "Choose how to process "+state.messages.length+" messages."}</p>
      <div class="methods">
        <div><button class="btn main" id="process">Process with Rules</button>
        <small>Fast Python checks. No AI calls.</small></div>
        <div><button class="btn main" id="aiProcess" ${state.groq_enabled?"":"disabled"}>Process with AI</button>
        <small>${state.groq_enabled?"Send subjects and bodies to Groq, then validate with Python.":"Set GROQ_API_KEY or add a local key and restart to enable AI."}</small></div>
      </div>
      <div class="row"><div role="status" id="progress"></div><button class="btn" id="switchRules" hidden>Switch to Rules</button></div>
      ${state.failures ? '<p class="alert">Python rules processed messages without a Groq response. All validation checks still apply.</p>' : ""}
      ${done ? "" : `<div class="belt" id="belt">${state.messages.map(chip).join("") || "<p>This file has no messages.</p>"}</div>`}
      ${done ? `<div class="bins">${bins}</div>` : ""}</section>
    ${done ? `<section class="kpis">${[[s.messages_total, "messages received"], [s.ready_orders, "READY orders"], [s.ready_lines, "READY lines"], [s.ready_value_usd, "READY value (USD)", 2], [state.registered.new_orders, "new drafts in this run"]]
      .map(([v, l, d]) => `<div><b class="num" data-count="${esc(v)}" data-digits="${d || 0}">${esc(v)}</b><span>${l}</span></div>`).join("")}</section>
    <section class="grid2">${donut(s)}${bars("READY value by customer", state.by_customer, money, "var(--ready)", "No READY orders.")}${bars("Why messages are on hold", state.problems, v => v, "#d98a1f", "Nothing is on hold.")}</section>` : ""}
    ${savedResults()}`;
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
// Groq allows a limited number of requests per minute. When it says "wait", wait and ask again.
async function askGroq(message,show){
  for(let tries=0;;tries++){
    const check=await api("/api/extract",{message});
    if(check.ok || check.fatal || !check.retry_after || tries===3)return check;
    for(let left=Math.ceil(check.retry_after)+1;left>0;left--){
      if(switchController.signal.aborted)return check;
      show("Groq per-minute limit reached. Continuing in "+left+" s.");
      await sleep(1000);
    }
  }
}
async function processOrders(method="rules") {
  if(busy)return;
  busy=true;
  const previous=state, previousTickets=tickets;
  state={...state,processed:false,groq_error:null,failures:0};
  render();
  $("#process").disabled=$("#aiProcess").disabled=$("#new").disabled=true;
  $("#belt").classList.add("moving");
  tickets={};
  // Keep good AI replies from the last run of this inbox, so only missing emails use the Groq quota
  if(method==="ai" && previous.processed && previous.mode==="groq")
    for(const pos of state.unique) if(previous.messages[pos-1].ai_output && previousTickets[pos]) tickets[pos]=previousTickets[pos];
  try {
    if(method==="ai"){
      let failed=0;
      switchController=new AbortController();
      $("#switchRules").hidden=false;
      for(const [i,pos] of state.unique.entries()){
        const {message_id,sender,subject,body}=state.messages[pos-1];
        if(tickets[pos])continue;
        const step="Groq extraction "+(i+1)+" of "+state.unique.length+". ";
        $("#progress").textContent=step;
        try{
          const check=await askGroq({message_id,sender,subject,body},text=>$("#progress").textContent=step+text);
          if(switchController.signal.aborted && !check.ok)break;
          tickets[pos]=check.ticket;
          if(check.fatal || switchController.signal.aborted)break;
          failed=check.ok?0:failed+1;
        }catch{failed++}
        if(switchController.signal.aborted || failed===2)break;      // one bad reply is skipped, two in a row is an outage
      }
      if(switchController.signal.aborted)method="switched";
      $("#switchRules").hidden=true;
      switchController=null;
    }
    $("#progress").textContent="Validating orders...";
    state=(await api("/api/process",{method})).state;
    const {new_orders:n,already_registered:old}=state.registered;
    toast(n+" new drafts"+(old?", "+old+" already saved":"")+".");
  }catch(e){
    state=previous;tickets=previousTickets;toast(e.message,true);
  }finally{
    switchController=null;busy=false;reviewing=null;render();
  }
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
function playground(){
  const heading=title(VIEWS.playground);
  if(!source.content)return heading+noData("Upload an inbox to use its customers, items and prices.");
  return heading+`<section class="card"><h2>Test a customer email</h2>
    <p class="muted">Using master data from ${esc(state.dataset)}. Tests stay out of saved results and sales orders.</p>
    <form id="trial" style="display:grid;gap:16px;margin-top:18px">
    <label>Sender<input name="sender" required maxlength="5000" type="email"></label>
    <label>Subject<input name="subject" maxlength="5000"></label>
    <label>Email body<textarea name="body" required rows="5" maxlength="5000"></textarea></label>
    <div class="row"><button class="btn main" value="rules">Test with Rules</button>
    <button class="btn" value="ai" ${state.groq_enabled?"":"disabled"}>Test with AI</button>
    <small>${state.groq_enabled?"AI sends the subject and body to Groq.":"AI requires a configured Groq key."}</small></div></form>
    </section><div id="trialResult" aria-live="polite"></div>`;
}
async function testEmail(form,method){
  if(busy)return;
  busy=true;
  const box=$("#trialResult");
  box.textContent="Checking email...";
  form.querySelectorAll("button").forEach(b=>b.disabled=true);
  try{
    const message={message_id:"TEST-001",...Object.fromEntries(new FormData(form))};
    const input=JSON.parse(source.content.replace(/^\uFEFF/,""));
    input.inbox=[message];
    const trialTickets={};
    if(method==="ai"){
      switchController=new AbortController();
      try{trialTickets[1]=(await askGroq(message,text=>box.textContent=text)).ticket}
      catch{/* The server uses local checks for missing responses. */}
    }
    const res=await fetch("/api/process",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({method,source:{name:"Trial",content:JSON.stringify(input)},tickets:trialTickets})});
    const data=await res.json();
    if(!res.ok)throw new Error(data.error||"Unable to check this email.");
    box.innerHTML=`<section class="card" style="margin-top:16px">${detail(data.state.messages[0],data.state.mode)}</section>`;
  }catch(err){box.textContent=err.message}
  finally{
    busy=false;switchController=null;
    form.querySelectorAll("button").forEach(b=>b.disabled=b.value==="ai"&&!state.groq_enabled);
  }
}
const RENDER = { dashboard, emails, review, orders, playground };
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
  if(b.id==="switchRules")return switchController?.abort();
  if (busy) return; if (d.go) go(d.go);
  else if (d.open) { if (!state.processed) return toast("Choose a processing method first."); selected = Number(d.open); filter = "ALL"; go("emails"); }
  else if (d.pick) repick(Number(d.pick));
  else if (d.filter) { filter = d.filter; render(); }
  else if ("remove" in d) { if ($("#lines").children.length > 1) b.closest(".line").remove(); else toast("An order needs at least one line.", true); }
  else if (b.id === "addline") $("#lines").insertAdjacentHTML("beforeend", lineRow());
  else if (b.id === "upload") $("#file").click();
  else if (b.id === "aiProcess") processOrders("ai");
  else if (b.id === "process") processOrders();
  else if (b.id === "new") attempt(async () => { state = await api("/api/new", {}); render(); });
  
  else if(b.closest(".records")) await attempt(()=>manageRuns(b));
});
document.addEventListener("change", e => {

  if (e.target.id === "file" && e.target.files[0]) { upload(e.target.files[0]); e.target.value = ""; }
});
function opened(next) { state = next; selected = 1; reviewing = null; filter = "ALL"; render(); $("#process").focus(); }
const upload = f => attempt(async () => {
  if (f.size > 250000) throw new Error("The file is larger than 250 KB.");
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
  if(f.id==="trial")return testEmail(f,e.submitter?.value||"rules");
  if (f.id === "fix" && !busy) { busy=true; await attempt(async () => {
    const lines = [...f.querySelectorAll(".line")].map(l => Object.fromEntries([...l.querySelectorAll("[name]")].map(i => [i.name, i.value.trim()])));
    const id = state.messages.find(m => m.position === reviewing).message_id;
    const r = await api("/api/correct", { position: reviewing, po_reference: f.po.value, lines, reviewer: f.reviewer.value, evidence: f.evidence.value });
    state = r.state; render(); scrollTo({ top: 0, behavior: "smooth" });
    toast(r.status === "READY" ? `${id} passed all checks and is now a draft.` : `${id} is still on hold. See the checks.`, r.status !== "READY");
  });
  busy=false; }
  button.disabled = false;
});
attempt(async () => { await loadRuns(); state = await api("/api/new", {}); render(); });
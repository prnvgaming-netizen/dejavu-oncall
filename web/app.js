"use strict";

const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

let currentIncident = null;

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  let data = null;
  try { data = await res.json(); } catch { /* non-JSON error */ }
  if (!res.ok) {
    const detail = data?.detail;
    const msg = Array.isArray(detail) ? detail.map((d) => `${d.loc?.slice(-1)[0]}: ${d.msg}`).join("; ") : detail;
    throw new Error(msg || `${res.status} ${res.statusText}`);
  }
  return data;
}

function toast(msg, isError = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (isError ? " err" : "");
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => t.classList.add("hidden"), isError ? 8000 : 4000);
}

async function withBusy(button, fn) {
  button.disabled = true;
  try { return await fn(); } catch (e) { toast(e.message, true); } finally { button.disabled = false; }
}

// ---- status ----------------------------------------------------------
async function loadHealth() {
  try {
    const h = await api("/api/health");
    const pm = $("#pill-memory");
    pm.textContent = h.hindsight.ready ? `Hindsight: ${h.hindsight.bank_id}` : `Hindsight: ${h.hindsight.error || "not ready"}`;
    pm.className = "pill " + (h.hindsight.ready ? "ok" : "bad");
    const pl = $("#pill-llm");
    pl.textContent = h.llm.configured ? `LLM: ${h.llm.model}` : "LLM: no API key";
    pl.className = "pill " + (h.llm.configured ? "ok" : "bad");
  } catch (e) {
    $("#pill-memory").textContent = "Server unreachable";
  }
}

// ---- scenarios -------------------------------------------------------
async function loadScenarios() {
  const list = await api("/api/scenarios");
  const box = $("#scenarios");
  box.innerHTML = "";
  list.forEach((s) => {
    const b = document.createElement("button");
    b.textContent = s.label;
    b.onclick = () => {
      $("#service").value = s.service;
      $("#alert").value = s.alert;
      box.querySelectorAll("button").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
    };
    box.appendChild(b);
  });
}

// ---- triage ----------------------------------------------------------
function renderPanel(el, data, kind) {
  const title = kind === "memory" ? "With Hindsight memory" : "Without memory (stateless LLM)";
  if (!data) { el.classList.add("hidden"); return; }
  el.classList.remove("hidden");
  if (data.error) {
    el.innerHTML = `<div class="panel-head"><h2>${title}</h2></div><p class="error">${esc(data.error)}</p>`;
    return;
  }
  const incs = data.similar_past_incidents.length
    ? `<div class="incs">${data.similar_past_incidents.map((i) => `<div class="inc"><b>${esc(i.id)}</b> ${esc(i.why_similar)}</div>`).join("")}</div>`
    : `<p class="none">${kind === "memory" ? "No matching past incident: this looks novel." : "No history available."}</p>`;
  const steps = data.recommended_steps.map((s) => `<li>${esc(s.step)}${s.rationale ? `<span class="why">${esc(s.rationale)}</span>` : ""}</li>`).join("");
  const avoid = data.avoid.length ? `<ul class="avoid">${data.avoid.map((a) => `<li>${esc(a)}</li>`).join("")}</ul>` : `<p class="none">Nothing flagged.</p>`;
  const meta = [
    data.estimated_time_to_mitigate_minutes != null ? `ETA to mitigate: ~${data.estimated_time_to_mitigate_minutes} min` : null,
    data.escalate_to ? `Escalate: ${esc(data.escalate_to)}` : null,
    data.recall_ms != null ? `Recall: ${data.recall_ms} ms` : null,
    `Total: ${data.elapsed_ms} ms`,
  ].filter(Boolean).map((m) => `<span>${m}</span>`).join("");

  el.innerHTML = `
    <div class="panel-head"><h2>${title}</h2><span class="conf ${data.confidence}">${data.confidence} confidence</span></div>
    <p class="muted">${esc(data.summary)}</p>
    <h3>Likely root cause</h3><p class="cause">${esc(data.likely_root_cause)}</p>
    <h3>Seen this before?</h3>${incs}
    <h3>Do this</h3><ol class="steps">${steps}</ol>
    <h3>Don't do this</h3>${avoid}
    <div class="meta-row">${meta}</div>`;
}

function renderMemories(list) {
  $("#recall-count").textContent = list.length;
  $("#memory-list").innerHTML = list.length
    ? list.map((m) => `<li><span class="tag">${esc(m.type)}${m.document_id ? " · " + esc(m.document_id) : ""}${m.when ? " · " + esc(m.when.slice(0, 10)) : ""}</span>${esc(m.text)}</li>`).join("")
    : `<li class="muted">Nothing recalled. The memory bank is empty or nothing is relevant yet.</li>`;
}

async function triage() {
  const service = $("#service").value.trim();
  const alert = $("#alert").value.trim();
  if (!service || alert.length < 5) { toast("Enter a service and an alert first.", true); return; }

  $("#empty").classList.add("hidden");
  $("#memory-browser").classList.add("hidden");
  $("#result").classList.add("hidden");
  $("#loading").classList.remove("hidden");

  await withBusy($("#btn-triage"), async () => {
    try {
      const compare = $("#compare").checked;
      const r = await api("/api/triage", { method: "POST", body: { service, alert, compare } });
      currentIncident = r.incident_id;
      $("#result-title").textContent = `${r.incident_id} · ${service}`;
      $("#result-meta").textContent = alert.split("\n")[0].slice(0, 120);
      $("#compare-grid").classList.toggle("single", !compare);
      renderPanel($("#panel-baseline"), r.without_memory, "baseline");
      renderPanel($("#panel-memory"), r.with_memory, "memory");
      renderMemories(r.with_memory?.memories || []);
      $("#resolve-form").reset();
      $("#resolve-card").classList.remove("hidden");
      $("#result").classList.remove("hidden");
      loadIncidents();
    } finally {
      $("#loading").classList.add("hidden");
    }
  });
}

// ---- resolve ---------------------------------------------------------
async function resolve(ev) {
  ev.preventDefault();
  if (!currentIncident) return;
  const form = new FormData(ev.target);
  const body = Object.fromEntries(form.entries());
  body.duration_minutes = body.duration_minutes ? Number(body.duration_minutes) : null;
  await withBusy(ev.target.querySelector("button"), async () => {
    await api(`/api/incidents/${currentIncident}/resolve`, { method: "POST", body });
    toast(`${currentIncident} resolved and retained in Hindsight. The agent will remember this next time.`);
    $("#resolve-card").classList.add("hidden");
    loadIncidents();
  });
}

// ---- incident log ----------------------------------------------------
async function loadIncidents() {
  const list = await api("/api/incidents").catch(() => []);
  const ul = $("#incident-log");
  if (!list.length) { ul.innerHTML = `<li class="muted">No incidents yet.</li>`; return; }
  ul.innerHTML = list.slice(0, 12).map((i) =>
    `<li data-id="${esc(i.id)}"><span><span class="id">${esc(i.id)}</span> ${esc(i.service)}</span><span class="status-${esc(i.status)}">${esc(i.status)}</span></li>`).join("");
}

// ---- ask / reflect ---------------------------------------------------
async function ask(question) {
  const q = (question ?? $("#question").value).trim();
  if (q.length < 3) { toast("Type a question first.", true); return; }
  $("#question").value = q;
  const box = $("#answer");
  box.classList.remove("hidden");
  box.textContent = "Reflecting over the memory bank…";
  await withBusy($("#btn-ask"), async () => {
    try {
      const r = await api("/api/ask", { method: "POST", body: { question: q } });
      box.textContent = r.answer || "(no answer)";
    } catch (e) {
      box.textContent = "";
      throw e;
    }
  });
}

// ---- admin -----------------------------------------------------------
async function browseMemory() {
  await withBusy($("#btn-memories"), async () => {
    const list = await api("/api/memories?limit=80");
    $("#empty").classList.add("hidden");
    $("#memory-browser").classList.remove("hidden");
    $("#memory-browser-list").innerHTML = list.length
      ? list.map((m) => `<li><span class="tag">${esc(m.type)}${m.document_id ? " · " + esc(m.document_id) : ""}${m.when ? " · " + esc(m.when.slice(0, 10)) : ""}</span>${esc(m.text)}</li>`).join("")
      : `<li class="muted">Memory bank is empty. If you just seeded, give Hindsight a minute to extract facts.</li>`;
  });
}

function init() {
  $("#btn-triage").onclick = triage;
  $("#resolve-form").onsubmit = resolve;
  $("#btn-ask").onclick = () => ask();
  $("#ask-presets").querySelectorAll("button").forEach((b) => (b.onclick = () => ask(b.dataset.q)));
  $("#btn-seed").onclick = () => withBusy($("#btn-seed"), async () => {
    const r = await api("/api/admin/seed", { method: "POST" });
    toast(`Queued ${r.queued} postmortems. ${r.note}`);
  });
  $("#btn-reset").onclick = () => {
    if (!confirm("Delete the entire memory bank and incident log?")) return;
    withBusy($("#btn-reset"), async () => {
      await api("/api/admin/reset", { method: "POST" });
      toast("Memory wiped. The agent is back to day one.");
      loadIncidents();
    });
  };
  $("#btn-memories").onclick = browseMemory;
  $("#btn-close-mem").onclick = () => $("#memory-browser").classList.add("hidden");
  $("#incident-log").onclick = (e) => {
    const li = e.target.closest("li[data-id]");
    if (li) toast(`${li.dataset.id}: triage a similar alert to see the agent recall it.`);
  };

  loadHealth();
  loadScenarios().catch((e) => toast(e.message, true));
  loadIncidents();
}

init();

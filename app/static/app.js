"use strict";

const $ = (id) => document.getElementById(id);
const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const date = (value) => new Date(value).toLocaleString(undefined, {month:"short", day:"numeric", hour:"numeric", minute:"2-digit"});
let sources = [], runs = [], currentRun = null, currentTab = "findings", pollToken = 0, toastTimer;

async function api(path, options = {}) {
  const response = await fetch(path, options);
  let data;
  try { data = await response.json(); } catch { throw new Error("The server returned an unreadable response."); }
  if (!response.ok) {
    const message = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail;
    throw new Error(message || "The request could not be completed.");
  }
  return data;
}

function toast(message, error = false) {
  clearTimeout(toastTimer);
  $("toast").textContent = message;
  $("toast").className = "toast" + (error ? " error" : "");
  toastTimer = setTimeout(() => $("toast").classList.add("hidden"), error ? 9000 : 4500);
}

function showView(view) {
  document.querySelectorAll(".view").forEach((el) => el.classList.toggle("hidden", el.id !== view + "-view"));
  document.querySelectorAll(".nav-item").forEach((el) => el.classList.toggle("active", el.dataset.view === view));
  $("page-label").textContent = {research:"Research desk", library:"Source library", history:"Saved research"}[view];
  if (view === "history") refreshHistory().catch((e) => toast(e.message, true));
}

function sourceLabel(source) {
  return {upload:"Document", note:"Text source", web:"Web source", paper:"Paper abstract"}[source.kind] || "Source";
}

async function refreshSources() {
  const selected = new Set(Array.from($("source-select").selectedOptions, (o) => o.value));
  sources = await api("/api/documents");
  const local = sources.filter((s) => ["upload", "note"].includes(s.kind));
  $("nav-count").textContent = sources.length;
  $("library-total").textContent = `${sources.length} sources · ${local.length} in your library`;
  $("source-select").innerHTML = local.map((s) => `<option value="${escapeHtml(s.id)}" ${selected.has(s.id) ? "selected" : ""}>${escapeHtml(s.title)}</option>`).join("");
  $("desk-sources").innerHTML = local.slice(0, 3).map((s) => `<div class="source-mini"><span>▤</span><div>${escapeHtml(s.title)}<small>${s.chunks} passages · ${sourceLabel(s)}</small></div></div>`).join("");
  $("library-list").innerHTML = sources.length ? sources.map((s) => `<article class="library-card"><span class="badge">${sourceLabel(s)}</span><h2>${escapeHtml(s.title)}</h2><p>${s.chunks} passages · Added ${date(s.created_at)}${s.metadata.coverage ? `<br>Coverage: ${escapeHtml(s.metadata.coverage)}` : ""}</p><div class="card-actions">${sourceLink(s.url, "Open source ↗") || '<span class="muted">Local document</span>'}<button class="delete-button" data-delete="${escapeHtml(s.id)}">Remove</button></div></article>`).join("") : '<div class="empty-card">Your library is ready for its first source.<br>Upload a document or paste text to get started.</div>';
}

function sourceLink(url, label) {
  try {
    const parsed = new URL(url);
    if (!["http:", "https:"].includes(parsed.protocol)) return "";
    return `<a href="${escapeHtml(parsed.href)}" target="_blank" rel="noopener noreferrer">${escapeHtml(label)}</a>`;
  } catch { return ""; }
}

async function refreshHistory() {
  runs = await api("/api/research");
  $("recent-list").innerHTML = runs.length ? runs.slice(0, 6).map((r) => `<button class="recent-item" data-run="${r.id}" title="${escapeHtml(r.question)}">${escapeHtml(r.question)}</button>`).join("") : '<p class="muted">Your next discovery starts here.</p>';
  $("history-list").innerHTML = runs.length ? runs.map((r) => `<button class="history-row" data-run="${r.id}"><div><h2>${escapeHtml(r.question)}</h2><p>${date(r.created_at)} · ${escapeHtml(r.mode)} research</p></div><span class="badge">${escapeHtml(r.status)} ↗</span></button>`).join("") : '<div class="empty-card">No research saved yet.<br>Start with a question at your research desk.</div>';
}

async function uploadFiles(files) {
  const batch = Array.from(files);
  if (!batch.length) return;
  toast(`Adding ${batch.length} document${batch.length === 1 ? "" : "s"}…`);
  let added = 0, duplicates = 0, errors = [];
  for (const file of batch) {
    if (file.size > 10 * 1024 * 1024) { errors.push(`${file.name}: exceeds 10 MB.`); continue; }
    const body = new FormData(); body.append("file", file);
    try { const result = await api("/api/documents", {method:"POST", body}); result.duplicate ? duplicates++ : added++; }
    catch (e) { errors.push(`${file.name}: ${e.message}`); }
  }
  await refreshSources();
  toast(`${added} added${duplicates ? ` · ${duplicates} already in library` : ""}${errors.length ? ". " + errors.join(" ") : ". Ready to research."}`, errors.length > 0);
}

function renderRun(run) {
  currentRun = run;
  const pending = ["queued", "running"].includes(run.status);
  $("research-submit").disabled = pending;
  $("research-submit").innerHTML = pending ? 'Researching… <span>◌</span>' : 'Start research <span>↗</span>';
  $("desk-empty").classList.add("hidden");
  $("suggestions").classList.add("hidden");
  $("run-panel").classList.toggle("hidden", run.status === "completed");
  $("report-panel").classList.toggle("hidden", run.status !== "completed");
  if (pending) {
    const latest = run.events?.at(-1)?.message || "Your research is queued.";
    $("run-panel").innerHTML = `<div class="run-heading"><span class="spinner"></span> Following the evidence</div><p>${escapeHtml(latest)}</p><p>You can browse your library while this runs. Reports are saved automatically.</p>`;
    return;
  }
  if (run.status === "failed") {
    $("run-panel").innerHTML = `<div class="run-heading">Research paused by an error</div><p>${escapeHtml(run.error || "Please try again.")}</p>`;
    return;
  }
  const count = new Set(run.evidence.map((s) => s.source_id)).size;
  $("report-panel").innerHTML = `<div class="report-heading"><div class="eyebrow">RESEARCH REPORT</div><h2>${escapeHtml(run.question)}</h2><div class="report-meta"><span class="badge">${run.generation_mode === "synthesis" ? "AI synthesis" : "Evidence report"}</span><span>${count} sources · ${run.evidence.length} excerpts</span><span>${date(run.created_at)}</span></div></div><div class="report-tabs" role="tablist" aria-label="Report sections"><button role="tab" data-tab="findings" class="${currentTab === "findings" ? "active" : ""}" aria-selected="${currentTab === "findings"}">Findings</button><button role="tab" data-tab="sources" class="${currentTab === "sources" ? "active" : ""}" aria-selected="${currentTab === "sources"}">Sources & evidence</button><button role="tab" data-tab="activity" class="${currentTab === "activity" ? "active" : ""}" aria-selected="${currentTab === "activity"}">Research trail</button></div><div class="report-body" role="tabpanel">${renderReportBody(run)}</div>`;
}

function renderReportBody(run) {
  if (currentTab === "sources") {
    return run.evidence.length ? run.evidence.map((s) => `<article class="evidence-card" id="evidence-${s.citation_id}"><span class="badge">${s.citation_id} · ${sourceLabel(s)}</span><h3>${escapeHtml(s.title)}</h3><div class="evidence-meta">${s.kind === "upload" ? `Page ${s.page} · ` : ""}${escapeHtml(s.metadata?.coverage || "Indexed passage")}</div><blockquote>${escapeHtml(s.text)}</blockquote>${sourceLink(s.url, "Read original source ↗")}</article>`).join("") : '<div class="notice">No relevant evidence was found.</div>';
  }
  if (currentTab === "activity") {
    return `<ol class="timeline">${run.events.map((event, i) => `<li><span>${String(i + 1).padStart(2, "0")}</span><div>${escapeHtml(event.message)}<small>${date(event.at)}</small></div></li>`).join("")}</ol>`;
  }
  let body = run.generation_mode === "evidence" ? '<div class="notice">These are direct source excerpts. AI synthesis is off or unavailable; the excerpts may address only part of your question.</div>' : "";
  body += run.findings.length ? run.findings.map((f) => `<p class="finding">${escapeHtml(f.claim)} <button class="citation" data-citation="${escapeHtml(f.citation_id)}" aria-label="View citation ${escapeHtml(f.citation_id)}">${escapeHtml(f.citation_id)} ↗</button></p>`).join("") : '<p class="finding">There isn’t enough evidence to answer this question. Try adding documents or adjusting the question.</p>';
  body += `<div class="limitations"><h3>Limitations & open questions</h3><ul>${[...run.gaps, ...run.warnings].map((g) => `<li>${escapeHtml(g)}</li>`).join("")}</ul></div><div class="report-downloads"><a href="/api/research/${run.id}/report" download>↓ Download Markdown</a><a href="/api/research/${run.id}/report?format=json" download>↓ Export JSON</a></div>`;
  return body;
}

async function followRun(id) {
  const token = ++pollToken;
  let failures = 0;
  while (token === pollToken) {
    try {
      const run = await api(`/api/research/${id}`);
      if (token !== pollToken) return;
      renderRun(run); failures = 0;
      if (!["queued", "running"].includes(run.status)) {
        await Promise.all([refreshSources(), refreshHistory()]);
        return;
      }
    } catch (e) {
      failures++;
      if (failures >= 3) {
        toast("Lost connection. Your run may still be running. Reopen it from Saved research to reconnect.", true);
        $("research-submit").disabled = false;
        $("research-submit").innerHTML = 'Start research <span>↗</span>';
        return;
      }
    }
    await new Promise((resolve) => setTimeout(resolve, 1400));
  }
}

$("research-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const question = $("question").value.trim();
  if (question.length < 8) return toast("Please enter a question with at least 8 characters.", true);
  $("research-submit").disabled = true;
  const selected = Array.from($("source-select").selectedOptions, (option) => option.value);
  try {
    const run = await api("/api/research", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({question, mode:new FormData(event.target).get("mode"), source_ids:selected.length ? selected : null, include_papers:$("include-papers").checked})});
    currentTab = "findings";
    followRun(run.id);
    refreshHistory().catch(() => {});
  } catch (e) { toast(e.message, true); $("research-submit").disabled = false; }
});

document.addEventListener("click", async (event) => {
  const view = event.target.closest("[data-view]");
  if (view) showView(view.dataset.view);
  const question = event.target.closest("[data-question]");
  if (question) { $("question").value = question.dataset.question; $("question").focus(); }
  const run = event.target.closest("[data-run]");
  if (run) { showView("research"); currentTab = "findings"; followRun(run.dataset.run); }
  const tab = event.target.closest("[data-tab]");
  if (tab && currentRun) { currentTab = tab.dataset.tab; renderRun(currentRun); }
  const citation = event.target.closest("[data-citation]");
  if (citation && currentRun) {
    currentTab = "sources"; renderRun(currentRun);
    $("evidence-" + citation.dataset.citation)?.scrollIntoView({behavior:"smooth", block:"center"});
  }
  const removal = event.target.closest("[data-delete]");
  if (removal) {
    const source = sources.find((s) => s.id === removal.dataset.delete);
    if (!source || !confirm(`Remove “${source.title}” from the library? Saved reports keep their evidence snapshots.`)) return;
    try { await api(`/api/documents/${source.id}`, {method:"DELETE"}); await refreshSources(); toast("Source removed."); }
    catch (e) { toast(e.message, true); }
  }
});

for (const id of ["desk-upload", "library-upload"]) {
  $(id).addEventListener("change", (e) => { uploadFiles(e.target.files).catch((err) => toast(err.message, true)); e.target.value = ""; });
}
for (const name of ["dragenter", "dragover"]) $("desk-drop").addEventListener(name, (e) => {e.preventDefault(); $("desk-drop").classList.add("dragging");});
for (const name of ["dragleave", "drop"]) $("desk-drop").addEventListener(name, (e) => {e.preventDefault(); $("desk-drop").classList.remove("dragging");});
$("desk-drop").addEventListener("drop", (e) => uploadFiles(e.dataTransfer.files).catch((err) => toast(err.message, true)));
$("add-note").addEventListener("click", () => $("note-dialog").showModal());
$("close-note").addEventListener("click", () => $("note-dialog").close());
$("note-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.target.querySelector('[type="submit"]'); button.disabled = true;
  try {
    const result = await api("/api/documents/text", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({title:$("note-title").value, text:$("note-text").value})});
    $("note-dialog").close(); event.target.reset(); await refreshSources();
    toast(result.duplicate ? "This source is already in your library." : "Text source added.");
  } catch (e) { toast(e.message, true); }
  finally { button.disabled = false; }
});

async function initialize() {
  try {
    const status = await api("/api/status");
    $("connection").textContent = "Local workspace";
    $("connection").title = `${status.web_provider} search · ${status.retrieval_mode} retrieval`;
    $("web-coverage").textContent = status.web_provider === "Tavily" ? "Web discovery uses Tavily search excerpts." : "Web discovery searches Wikipedia introductions. Add a Tavily key for broader coverage.";
    $("mode-label").innerHTML = `<span class="dot"></span> ${status.llm_enabled ? "AI synthesis enabled" : "Evidence mode · no AI key needed"}`;
    await Promise.all([refreshSources(), refreshHistory()]);
  } catch (e) { $("connection").textContent = "Connection unavailable"; toast(e.message, true); }
}
initialize();

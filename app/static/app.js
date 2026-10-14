"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const state = {
  jobs: [],
  currentId: null,
  job: null,
  transcript: null,
  dirty: new Map(),          // id del segment -> {id, text?, speaker?}
  modes: {},
  mode: "paragrafs",
  structureContent: null,
  settings: null,
  asrModels: {},
  pollTimer: null,
  structurePoll: null,
};

const STATUS = { en_cua: "En cua", processant: "Processant", completat: "Completat", error: "Error", "cancel·lat": "Cancel·lat", pausat: "En pausa" };

// --- Utilitats -----------------------------------------------------------------

async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch { /* resposta no JSON */ }
    throw new Error(msg);
  }
  return res.json();
}
const jsonOpts = (method, body) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

function fmtTime(sec) {
  sec = Math.floor(sec || 0);
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  const mm = String(m).padStart(2, "0"), ss = String(s).padStart(2, "0");
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}
function fmtDate(ts) {
  return new Date(ts * 1000).toLocaleString("ca-ES", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
}
function esc(s) {
  return String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
let toastTimer;
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), 3200);
}

// Markdown bàsic → HTML (el text s'escapa abans de donar format)
function renderMarkdown(md) {
  const inline = s => esc(s)
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*]+)\*/g, "<em>$1</em>")
    .replace(/`([^`]+)`/g, "<code>$1</code>");
  const lines = md.split(/\r?\n/);
  let html = "", list = null, para = [];
  const flushPara = () => { if (para.length) { html += `<p>${para.map(inline).join("<br>")}</p>`; para = []; } };
  const flushList = () => { if (list) { html += `</${list}>`; list = null; } };
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trim();
    let m;
    if (!line) { flushPara(); flushList(); continue; }
    if (line.startsWith("|")) {
      flushPara(); flushList();
      const rows = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        const cells = lines[i].trim().replace(/^\||\|$/g, "").split("|").map(c => c.trim());
        if (!cells.every(c => /^:?-{2,}:?$/.test(c) || !c)) rows.push(cells);
        i++;
      }
      i--;
      html += "<table>" + rows.map((r, ri) => "<tr>" + r.map(c => ri === 0 ? `<th>${inline(c)}</th>` : `<td>${inline(c)}</td>`).join("") + "</tr>").join("") + "</table>";
    } else if ((m = line.match(/^(#{1,4})\s+(.*)/))) {
      flushPara(); flushList();
      const lvl = m[1].length;
      html += `<h${lvl}>${inline(m[2])}</h${lvl}>`;
    } else if ((m = line.match(/^[-*•]\s+(.*)/)) || (m = line.match(/^\d+[.)]\s+(.*)/))) {
      flushPara();
      const type = /^\d/.test(line) ? "ol" : "ul";
      if (list !== type) { flushList(); html += `<${type}>`; list = type; }
      html += `<li>${inline(m[1])}</li>`;
    } else {
      flushList();
      para.push(line);
    }
  }
  flushPara(); flushList();
  return html;
}

function download(url) {
  const a = document.createElement("a");
  a.href = url;
  a.click();
}

// --- Llista de treballs -------------------------------------------------------------

async function loadJobs() {
  state.jobs = await api("/api/jobs");
  renderJobList();
  const active = state.jobs.some(j => j.status === "en_cua" || j.status === "processant"
    || Object.values(j.notion || {}).some(n => n.status === "enviant"));
  clearTimeout(state.pollTimer);
  if (active) state.pollTimer = setTimeout(refreshLoop, 2000);
}

async function refreshLoop() {
  await loadJobs();
  if (state.currentId) {
    const j = state.jobs.find(x => x.id === state.currentId);
    const notionChanged = JSON.stringify(j?.notion || {}) !== JSON.stringify(state.job?.notion || {});
    if (j && (notionChanged || j.status !== state.job?.status || j.status === "processant" || j.status === "en_cua")) {
      await openJob(state.currentId, { keepTab: true });
    }
  }
}

function renderJobList() {
  const ul = $("#job-list");
  $("#job-list-empty").hidden = state.jobs.length > 0;
  ul.innerHTML = state.jobs.map(j => {
    const meta = j.status === "completat" && j.duration
      ? `${fmtTime(j.duration)} · ${fmtDate(j.created)}`
      : `${STATUS[j.status] || j.status}${(j.status === "processant" || j.status === "pausat") && j.progress ? " · " + Math.round(j.progress * 100) + "%" : ""}`;
    const bar = j.status === "processant" || j.status === "pausat" ? `<div class="mini-progress"><div style="width:${j.progress * 100}%"></div></div>` : "";
    return `<li data-id="${j.id}" class="${j.id === state.currentId ? "active" : ""}" title="${esc(j.filename)}">
      <div class="jl-title">${esc(j.title)}</div>
      <div class="jl-meta"><span class="dot ${j.status === "cancel·lat" ? "" : j.status}"></span>${meta}</div>${bar}</li>`;
  }).join("");
}

$("#job-list").addEventListener("click", e => {
  const li = e.target.closest("li[data-id]");
  if (li && confirmLeave()) openJob(li.dataset.id);
});

function confirmLeave() {
  return state.dirty.size === 0 || confirm("Hi ha canvis sense desar a la transcripció. Vols sortir igualment?");
}

// --- Nova transcripció -------------------------------------------------------------

function showNew() {
  if (!confirmLeave()) return;
  state.currentId = null;
  state.dirty.clear();
  $("#view-new").hidden = false;
  $("#view-job").hidden = true;
  $("#player").pause();
  renderJobList();
}
$("#btn-new").addEventListener("click", showNew);

const fileInput = $("#file-input");
const dropzone = $("#dropzone");
function setFile(file) {
  if (!file) return;
  const dt = new DataTransfer();
  dt.items.add(file);
  fileInput.files = dt.files;
  dropzone.classList.add("has-file");
  $("#drop-text").innerHTML = `<strong>${esc(file.name)}</strong> · ${(file.size / 1048576).toFixed(1)} MB<br><span class="muted small">Fes clic per canviar-lo</span>`;
  if (!$("#in-title").value) $("#in-title").value = file.name.replace(/\.[^.]+$/, "");
  $("#btn-submit").disabled = false;
}
fileInput.addEventListener("change", () => setFile(fileInput.files[0]));
["dragenter", "dragover"].forEach(ev => dropzone.addEventListener(ev, e => { e.preventDefault(); dropzone.classList.add("over"); }));
["dragleave", "drop"].forEach(ev => dropzone.addEventListener(ev, e => { e.preventDefault(); dropzone.classList.remove("over"); }));
dropzone.addEventListener("drop", e => setFile(e.dataTransfer.files[0]));

$("#form-new").addEventListener("submit", e => {
  e.preventDefault();
  const file = fileInput.files[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  fd.append("title", $("#in-title").value);
  fd.append("initial_prompt", $("#in-prompt").value);
  const btn = $("#btn-submit");
  btn.disabled = true;
  // XMLHttpRequest per poder mostrar el progrés de pujada
  const xhr = new XMLHttpRequest();
  xhr.open("POST", "/api/jobs");
  xhr.upload.onprogress = ev => { if (ev.lengthComputable) $("#upload-status").textContent = `Pujant... ${Math.round(ev.loaded / ev.total * 100)}%`; };
  xhr.onload = async () => {
    $("#upload-status").textContent = "";
    btn.disabled = false;
    if (xhr.status !== 200) { toast("No s'ha pogut pujar el fitxer"); return; }
    const job = JSON.parse(xhr.responseText);
    $("#form-new").reset();
    dropzone.classList.remove("has-file");
    $("#drop-text").innerHTML = "<strong>Arrossega el fitxer aquí</strong> o fes clic per triar-lo";
    btn.disabled = true;
    await loadJobs();
    openJob(job.id);
  };
  xhr.onerror = () => { btn.disabled = false; $("#upload-status").textContent = ""; toast("Error de connexió en pujar el fitxer"); };
  xhr.send(fd);
});

// --- Detall d'una transcripció --------------------------------------------------------

async function openJob(id, { keepTab = false } = {}) {
  const data = await api(`/api/jobs/${id}`);
  state.currentId = id;
  state.job = data.job;
  $("#view-new").hidden = true;
  $("#view-job").hidden = false;
  renderJobList();

  const job = data.job;
  if (document.activeElement !== $("#job-title")) $("#job-title").value = job.title;
  const meta = [esc(job.filename), fmtDate(job.created)];
  if (job.duration) meta.push(`durada ${fmtTime(job.duration)}`);
  if (job.elapsed) meta.push(`processat en ${fmtTime(job.elapsed)}`);
  $("#job-meta").innerHTML = meta.join(" · ");

  const done = job.status === "completat";
  renderNotion();
  $("#job-progress").hidden = done;
  $("#job-body").hidden = !done;
  if (!done) {
    $("#progress-msg").textContent = job.message || STATUS[job.status];
    const bar = $("#progress-bar");
    bar.style.width = `${(job.progress || 0) * 100}%`;
    bar.parentElement.classList.toggle("indeterminate", job.status === "en_cua" || (job.status === "processant" && !job.progress));
    const failed = job.status === "error" || job.status === "cancel·lat";
    const paused = job.status === "pausat";
    $("#btn-cancel").hidden = failed;
    $("#btn-retry").hidden = !failed;
    $("#btn-pause").hidden = failed || paused;
    $("#btn-resume").hidden = !paused;
    $("#progress-error").hidden = !job.error;
    $("#progress-error").textContent = job.error || "";
    if (failed) bar.parentElement.classList.remove("indeterminate");
    state.transcript = null;
    state.renderedId = null;
    return;
  }

  // Només es torna a pintar l'editor quan s'obre una altra transcripció (no en cada refresc)
  if (state.renderedId !== id) {
    state.renderedId = id;
    state.transcript = data.transcript;
    state.dirty.clear();
    updateSaveState();
    $("#player").src = `/api/jobs/${id}/audio`;
    renderSegments();
    if (!keepTab) selectTab("transcripcio");
    state.mode = "paragrafs";
    renderModes();
    loadStructure();
  }
}

$("#job-title").addEventListener("change", async e => {
  await api(`/api/jobs/${state.currentId}`, jsonOpts("PATCH", { title: e.target.value }));
  loadJobs();
});
$("#btn-delete").addEventListener("click", async () => {
  if (!confirm("Segur que vols eliminar aquesta transcripció i el seu àudio? No es pot desfer.")) return;
  await api(`/api/jobs/${state.currentId}`, { method: "DELETE" });
  state.dirty.clear();
  showNew();
  loadJobs();
});
$("#btn-cancel").addEventListener("click", async () => {
  await api(`/api/jobs/${state.currentId}/cancel`, { method: "POST" });
  toast("S'està cancel·lant...");
  loadJobs();
});
$("#btn-pause").addEventListener("click", async () => {
  await api(`/api/jobs/${state.currentId}/pause`, { method: "POST" });
  toast("S'està posant en pausa... La feina feta es conserva.");
  loadJobs();
});
$("#btn-resume").addEventListener("click", async () => {
  await api(`/api/jobs/${state.currentId}/resume`, { method: "POST" });
  await loadJobs();
  openJob(state.currentId, { keepTab: true });
});
$("#btn-retry").addEventListener("click", async () => {
  await api(`/api/jobs/${state.currentId}/retry`, { method: "POST" });
  await loadJobs();
  openJob(state.currentId, { keepTab: true });
});

// Pestanyes
function selectTab(name) {
  $$(".tab").forEach(t => t.classList.toggle("active", t.dataset.tab === name));
  $$(".tab-panel").forEach(p => (p.hidden = p.dataset.panel !== name));
}
$$(".tab").forEach(t => t.addEventListener("click", () => selectTab(t.dataset.tab)));

// --- Editor de segments -----------------------------------------------------------------

const LOWCONF = 0.55;

function renderSegments() {
  const segs = state.transcript.segments;
  const box = $("#segments");
  box.innerHTML = segs.map(s => `
    <div class="seg${s.confidence < LOWCONF ? " lowconf" : ""}${s.edited ? " edited" : ""}" data-id="${s.id}" data-start="${s.start}" data-end="${s.end}">
      <button class="ts" title="Reprodueix des d'aquí">${fmtTime(s.start)}</button>
      <input class="spk" list="speakers" placeholder="Parlant" value="${esc(s.speaker || "")}" aria-label="Parlant">
      <div class="txt" contenteditable="plaintext-only" spellcheck="true" lang="ca" ${s.confidence < LOWCONF ? 'title="Fragment amb poca confiança: revisa\'l"' : ""}>${esc(s.text)}</div>
    </div>`).join("");
  updateSpeakerList();
  applySearch();
}

function updateSpeakerList() {
  const names = new Set($$("#segments .spk").map(i => i.value.trim()).filter(Boolean));
  $("#speakers").innerHTML = [...names].map(n => `<option value="${esc(n)}">`).join("");
}

function markDirty(segEl, field, value) {
  const id = Number(segEl.dataset.id);
  const entry = state.dirty.get(id) || { id };
  entry[field] = value;
  state.dirty.set(id, entry);
  updateSaveState();
}

function updateSaveState() {
  $("#btn-save").disabled = state.dirty.size === 0;
  $("#save-state").textContent = state.dirty.size ? `${state.dirty.size} canvis sense desar` : "";
}

const segBox = $("#segments");
segBox.addEventListener("input", e => {
  const seg = e.target.closest(".seg");
  if (!seg) return;
  if (e.target.classList.contains("txt")) markDirty(seg, "text", e.target.innerText);
  if (e.target.classList.contains("spk")) markDirty(seg, "speaker", e.target.value);
});
segBox.addEventListener("change", e => {
  if (!e.target.classList.contains("spk")) return;
  const seg = e.target.closest(".seg");
  const name = e.target.value.trim();
  // Si el segment següent no té parlant, s'hi propaga el mateix fins al proper parlant assignat
  let next = seg.nextElementSibling;
  while (name && next && !next.querySelector(".spk").value.trim()) {
    next.querySelector(".spk").value = name;
    markDirty(next, "speaker", name);
    next = next.nextElementSibling;
  }
  updateSpeakerList();
});
segBox.addEventListener("click", e => {
  if (!e.target.classList.contains("ts")) return;
  const player = $("#player");
  player.currentTime = Number(e.target.closest(".seg").dataset.start);
  player.play();
});
// Evita que l'Enter creï salts de línia dins d'un segment
segBox.addEventListener("keydown", e => {
  if (e.key === "Enter" && e.target.classList.contains("txt")) e.preventDefault();
});

async function saveSegments() {
  if (!state.dirty.size) return;
  try {
    state.transcript = await api(`/api/jobs/${state.currentId}/transcript`, jsonOpts("PUT", { segments: [...state.dirty.values()] }));
    for (const s of state.transcript.segments) {
      if (state.dirty.has(s.id) && s.edited) $(`.seg[data-id="${s.id}"]`)?.classList.add("edited");
    }
    state.dirty.clear();
    updateSaveState();
    toast("Canvis desats");
  } catch (err) {
    toast("No s'han pogut desar: " + err.message);
  }
}
$("#btn-save").addEventListener("click", saveSegments);

// Seguiment de la reproducció
let currentSeg = null;
$("#player").addEventListener("timeupdate", () => {
  const t = $("#player").currentTime;
  const segs = $$("#segments .seg");
  const el = segs.find(s => t >= Number(s.dataset.start) && t < Number(s.dataset.end) + 0.3);
  if (el === currentSeg) return;
  currentSeg?.classList.remove("current");
  currentSeg = el || null;
  if (el) {
    el.classList.add("current");
    if ($("#chk-follow").checked && !el.contains(document.activeElement)) el.scrollIntoView({ block: "center", behavior: "smooth" });
  }
});

$("#chk-lowconf").addEventListener("change", e => segBox.classList.toggle("show-lowconf", e.target.checked));
segBox.classList.add("show-lowconf");

// Cerca
function applySearch() {
  const q = $("#search").value.trim().toLowerCase();
  $$("#segments .seg").forEach(seg => {
    const txt = seg.querySelector(".txt").innerText.toLowerCase();
    const spk = seg.querySelector(".spk").value.toLowerCase();
    seg.classList.toggle("hidden-by-search", !!q && !txt.includes(q) && !spk.includes(q));
  });
}
$("#search").addEventListener("input", applySearch);

document.addEventListener("keydown", e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s" && !$("#view-job").hidden) {
    e.preventDefault();
    if (!$("#structure-edit").hidden) saveStructure(); else saveSegments();
  }
  if (e.ctrlKey && e.code === "Space" && !$("#job-body").hidden) {
    e.preventDefault();
    const p = $("#player");
    p.paused ? p.play() : p.pause();
  }
});
window.addEventListener("beforeunload", e => { if (state.dirty.size) e.preventDefault(); });

// --- Text estructurat ---------------------------------------------------------------------

function renderModes() {
  const structures = state.job?.structures || {};
  $("#modes").innerHTML = Object.entries(state.modes).map(([key, m]) => {
    const st = structures[key]?.status;
    const tag = st === "completat" ? '<span class="tag done">Generat</span>'
      : st === "processant" ? '<span class="tag">Generant...</span>'
      : `<span class="tag">${m.llm ? "LLM" : "Local"}</span>`;
    return `<button class="mode${key === state.mode ? " active" : ""}" data-mode="${key}"><b>${esc(m.label)}</b><span>${esc(m.description)}</span><br>${tag}</button>`;
  }).join("");
  const input = state.modes[state.mode]?.input;
  $("#custom-box").hidden = !input;
  if (input) $("#in-instruction").placeholder = input;
}
$("#modes").addEventListener("click", e => {
  const btn = e.target.closest(".mode");
  if (!btn) return;
  if (!$("#structure-edit").hidden && !confirm("Hi ha una edició oberta. Vols descartar-la?")) return;
  state.mode = btn.dataset.mode;
  renderModes();
  loadStructure();
});

async function loadStructure() {
  clearTimeout(state.structurePoll);
  const { state: st, content } = await api(`/api/jobs/${state.currentId}/structure/${state.mode}`);
  $("#in-instruction").value = st?.instruction || "";
  state.structureContent = content;
  const running = st?.status === "processant";
  const hasContent = content != null && !running;

  $("#btn-generate").disabled = running;
  $("#btn-generate").textContent = hasContent ? "Torna a generar" : "Genera";
  const msg = running ? "Generant amb el model de llenguatge... pot trigar uns minuts."
    : hasContent && st?.model ? `Generat amb ${st.model}${st.edited ? " · editat" : ""}`
    : hasContent && st?.edited ? "Editat manualment" : "";
  $("#structure-msg").textContent = msg;

  const prog = $("#structure-progress");
  prog.hidden = !running;
  prog.firstElementChild.style.width = `${(st?.progress || 0) * 100}%`;
  prog.classList.toggle("indeterminate", running && !st?.progress);

  $("#structure-error").hidden = st?.status !== "error";
  $("#structure-error").textContent = st?.status === "error" ? st.error : "";

  $("#structure-edit").hidden = true;
  $("#structure-view").hidden = !hasContent;
  if (hasContent) $("#structure-view").innerHTML = renderMarkdown(content);
  $("#btn-edit-structure").hidden = !hasContent;
  $("#btn-save-structure").hidden = true;
  $("#btn-copy").hidden = !hasContent;
  $$("[data-sexport]").forEach(b => (b.hidden = !hasContent));
  $("#btn-snotion").hidden = !hasContent;
  renderNotion();

  if (running) {
    state.structurePoll = setTimeout(async () => {
      state.job = (await api(`/api/jobs/${state.currentId}`)).job;
      renderModes();
      loadStructure();
    }, 2500);
  }
}

$("#btn-generate").addEventListener("click", async () => {
  if (state.dirty.size && confirm("Hi ha correccions sense desar. Vols desar-les abans de generar?")) await saveSegments();
  const m = state.modes[state.mode];
  if (m.llm && state.structureContent != null && !confirm("Es substituirà el text actual (incloses les edicions). Vols continuar?")) return;
  try {
    await api(`/api/jobs/${state.currentId}/structure/${state.mode}`, jsonOpts("POST", { instruction: $("#in-instruction").value }));
    state.job = (await api(`/api/jobs/${state.currentId}`)).job;
    renderModes();
    loadStructure();
  } catch (err) {
    toast(err.message);
  }
});

$("#btn-edit-structure").addEventListener("click", () => {
  const ta = $("#structure-edit");
  ta.value = state.structureContent || "";
  ta.hidden = false;
  $("#structure-view").hidden = true;
  $("#btn-edit-structure").hidden = true;
  $("#btn-save-structure").hidden = false;
  ta.focus();
});
async function saveStructure() {
  await api(`/api/jobs/${state.currentId}/structure/${state.mode}`, jsonOpts("PUT", { content: $("#structure-edit").value }));
  toast("Text desat");
  state.job = (await api(`/api/jobs/${state.currentId}`)).job;
  renderModes();
  loadStructure();
}
$("#btn-save-structure").addEventListener("click", saveStructure);
$("#btn-copy").addEventListener("click", async () => {
  await navigator.clipboard.writeText(state.structureContent || "");
  toast("Text copiat al porta-retalls");
});
$$("[data-sexport]").forEach(b => b.addEventListener("click", () =>
  download(`/api/jobs/${state.currentId}/export?fmt=${b.dataset.sexport}&source=${state.mode}`)));

// --- Exportació --------------------------------------------------------------------------------

$$("[data-export]").forEach(b => b.addEventListener("click", async () => {
  if (state.dirty.size && confirm("Hi ha correccions sense desar. Vols desar-les abans d'exportar?")) await saveSegments();
  download(`/api/jobs/${state.currentId}/export?fmt=${b.dataset.export}&timestamps=${$("#chk-ts").checked}`);
}));

// --- Notion ------------------------------------------------------------------------------------

function notionHtml(n) {
  if (!n) return "";
  if (n.status === "enviant") return '<span class="muted">Enviant a Notion...</span>';
  if (n.status === "error") return `<span class="error">${esc(n.error || "Error")}</span>`;
  if (n.status === "enviat") return `<span style="color:var(--ok)">Desat a Notion ✓</span> <a href="${esc(n.url)}" target="_blank" rel="noopener">Obre la pàgina</a>`;
  return "";
}
function renderNotion() {
  const notion = state.job?.notion || {};
  const ready = !!(state.notionConnected && state.settings?.notion_parent);
  const t = notion.transcripcio;
  $("#notion-state").innerHTML = ready ? notionHtml(t) : '<span class="muted">Connecta primer el compte de Notion i tria la pàgina de destinació a Configuració › Notion.</span>';
  $("#btn-notion").disabled = !ready || t?.status === "enviant";
  $("#btn-notion").textContent = t?.status === "enviat" ? "Torna a enviar a Notion" : "Envia a Notion";
  const s = notion[state.mode];
  $("#btn-snotion").disabled = !ready || s?.status === "enviant";
  $("#btn-snotion").title = ready ? "Desa aquest text com a pàgina nova a Notion" : "Configura primer la connexió amb Notion";
  $("#snotion-state").hidden = !s || $("#btn-snotion").hidden;
  $("#snotion-state").innerHTML = notionHtml(s);
}
async function sendNotion(source) {
  if (source === "transcripcio" && state.dirty.size && confirm("Hi ha correccions sense desar. Vols desar-les abans d'enviar?")) await saveSegments();
  try {
    await api(`/api/jobs/${state.currentId}/notion?source=${encodeURIComponent(source)}`, { method: "POST" });
    state.job = (await api(`/api/jobs/${state.currentId}`)).job;
    renderNotion();
    loadJobs();
  } catch (err) {
    toast(err.message);
  }
}
$("#btn-notion").addEventListener("click", () => sendNotion("transcripcio"));
$("#btn-snotion").addEventListener("click", () => sendNotion(state.mode));

// --- Configuració ------------------------------------------------------------------------------

const SETTING_KEYS = ["asr_model", "device", "compute_type", "cpu_threads", "beam_size", "vad", "low_resources", "llm_base_url", "llm_model", "llm_api_key", "llm_chunk_chars", "notion_auto"];

function fillSettings() {
  $("#s-asr_model").innerHTML = Object.entries(state.asrModels).map(([k, v]) => `<option value="${esc(k)}">${esc(v)}</option>`).join("");
  for (const k of SETTING_KEYS) {
    const el = $(`#s-${k}`);
    if (el.type === "checkbox") el.checked = !!state.settings[k]; else el.value = state.settings[k];
  }
}
$("#btn-settings").addEventListener("click", () => {
  fillSettings();
  $("#llm-check").textContent = "";
  $("#notion-check").textContent = "";
  renderNotionSettings();
  $("#dlg-settings").showModal();
});
$("#btn-settings-save").addEventListener("click", async e => {
  e.preventDefault();
  const changes = {};
  for (const k of SETTING_KEYS) {
    const el = $(`#s-${k}`);
    changes[k] = el.type === "checkbox" ? el.checked : el.type === "number" ? Number(el.value) : el.value;
  }
  try {
    state.settings = (await api("/api/settings", jsonOpts("PUT", changes))).settings;
    $("#dlg-settings").close();
    toast("Configuració desada");
    renderNotion();
  } catch (err) {
    toast("Error: " + err.message);
  }
});
$("#btn-llm-check").addEventListener("click", async () => {
  const out = $("#llm-check");
  out.textContent = "Comprovant...";
  // Desa primer l'URL i la clau perquè la comprovació faci servir els valors del formulari
  await api("/api/settings", jsonOpts("PUT", { llm_base_url: $("#s-llm_base_url").value, llm_api_key: $("#s-llm_api_key").value }));
  const r = await api("/api/llm/check");
  if (!r.ok) { out.innerHTML = '<span class="error">No s\'ha pogut connectar amb el servidor.</span>'; return; }
  $("#llm-models").innerHTML = r.models.map(m => `<option value="${esc(m)}">`).join("");
  const model = $("#s-llm_model").value;
  out.innerHTML = r.models.includes(model) || !r.models.length
    ? `<span style="color:var(--ok)">Connectat ✓</span> ${r.models.length} models disponibles`
    : `<span style="color:var(--ok)">Connectat</span>, però el model «${esc(model)}» no hi és. Disponibles: ${r.models.map(esc).join(", ")}`;
});

function renderNotionDest() {
  const s = state.settings;
  $("#notion-dest").innerHTML = s.notion_parent
    ? `Es crearà una pàgina nova per a cada transcripció dins de: <b>${esc(s.notion_parent_title || s.notion_parent)}</b>`
    : '<span class="error">Encara no has triat on es desaran. Navega fins a la pàgina i prem «Desa-les aquí».</span>';
}
function renderNotionSettings() {
  $("#notion-off").hidden = state.notionConnected;
  $("#notion-on").hidden = !state.notionConnected;
  renderNotionDest();
  // En obrir, el navegador de pàgines comença a la destinació actual
  if (state.notionConnected) {
    if (state.settings.notion_parent) browseNotion(state.settings.notion_parent);
    else searchNotion();
  }
}
async function refreshNotionStatus() {
  const s = await api("/api/settings");
  state.settings = s.settings;
  state.notionConnected = s.notion_connected;
  renderNotionSettings();
  renderNotion();
}
$("#btn-notion-login").addEventListener("click", () => {
  window.open("/api/notion/login", "notion-login", "width=520,height=720");
});
// La pestanya d'inici de sessió avisa quan acaba
window.addEventListener("message", e => {
  if (e.origin === location.origin && e.data && "notion" in e.data) refreshNotionStatus();
});
// Per si el navegador no deixa comunicar les finestres
window.addEventListener("focus", () => { if ($("#dlg-settings").open && !state.notionConnected) refreshNotionStatus(); });
$("#btn-notion-logout").addEventListener("click", async () => {
  if (!confirm("Vols desconnectar el compte de Notion?")) return;
  await api("/api/notion/logout", { method: "POST" });
  refreshNotionStatus();
});
async function chooseNotionPage(id, title) {
  // Triar una destinació activa també el desat automàtic (es pot desmarcar)
  state.settings = (await api("/api/settings", jsonOpts("PUT", { notion_parent: id, notion_parent_title: title, notion_auto: true }))).settings;
  $("#s-notion_auto").checked = true;
  renderNotionDest();
  renderNotion();
  if (state.notionPage?.id === id) renderNotionPage(state.notionPage);
  toast(`Les transcripcions es desaran a «${title}»`);
}

// Navegador de pàgines: «Inici» mostra cerca o pàgines recents; dins d'una pàgina, les subpàgines
let notionReq = 0;
function notionLoading(msg) {
  $("#notion-results").innerHTML = `<li class="muted">${msg}</li>`;
}
function renderNotionCrumbs(page) {
  const parts = ['<a href="#" data-home>Inici</a>'];
  for (const a of page?.ancestors || []) parts.push(`<a href="#" data-id="${esc(a.id)}">${esc(a.title)}</a>`);
  if (page) parts.push(`<b>${esc(page.title)}</b>`);
  $("#notion-crumbs").innerHTML = parts.join(' <span class="muted">›</span> ');
}
function renderNotionPage(page) {
  renderNotionCrumbs(page);
  const chosen = state.settings.notion_parent === page.id;
  $("#notion-here").hidden = false;
  $("#btn-notion-here").disabled = chosen;
  $("#btn-notion-here").textContent = chosen ? "✓ Es desen aquí" : `Desa-les aquí («${page.title}»)`;
  $("#notion-results").innerHTML = page.children.length
    ? page.children.map(c => `<li data-id="${esc(c.id)}" data-title="${esc(c.title)}">📄 ${esc(c.title)} <span class="muted">›</span></li>`).join("")
    : '<li class="muted">Aquesta pàgina no té subpàgines.</li>';
}
async function browseNotion(id) {
  const req = ++notionReq;
  $("#notion-here").hidden = true;
  notionLoading("Obrint la pàgina...");
  try {
    const page = await api(`/api/notion/browse?id=${encodeURIComponent(id)}`);
    if (req !== notionReq) return;   // l'usuari ja ha anat a una altra pàgina
    state.notionPage = page;
    renderNotionPage(page);
  } catch (err) {
    if (req === notionReq) $("#notion-results").innerHTML = `<li class="error">${esc(err.message)}</li>`;
  }
}
async function searchNotion() {
  const q = $("#notion-q").value.trim();
  const m = q.replace(/[?#].*$/, "").match(/([0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12})$/i);
  if (m) {
    $("#notion-q").value = "";
    return browseNotion(m[1]);
  }
  const req = ++notionReq;
  state.notionPage = null;
  renderNotionCrumbs(null);
  $("#notion-here").hidden = true;
  notionLoading(q ? "Cercant..." : "Carregant les pàgines recents...");
  try {
    const pages = await api(`/api/notion/pages?q=${encodeURIComponent(q)}`);
    if (req !== notionReq) return;
    $("#notion-results").innerHTML = pages.length
      ? `<li class="muted small hint-li">${q ? "Resultats" : "Pàgines recents"} · fes clic per entrar-hi</li>` +
        pages.map(p => `<li data-id="${esc(p.id)}" data-title="${esc(p.title)}">📄 ${esc(p.title)}${p.path ? ` <span class="muted small">· ${esc(p.path)}</span>` : ""} <span class="muted">›</span></li>`).join("")
      : '<li class="muted">No s\'ha trobat cap pàgina. Comprova que hi has donat accés en connectar el compte.</li>';
  } catch (err) {
    if (req === notionReq) $("#notion-results").innerHTML = `<li class="error">${esc(err.message)}</li>`;
  }
}
$("#btn-notion-search").addEventListener("click", searchNotion);
$("#notion-q").addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); searchNotion(); } });
$("#notion-results").addEventListener("click", e => {
  const li = e.target.closest("li[data-id]");
  if (li) browseNotion(li.dataset.id);
});
$("#notion-crumbs").addEventListener("click", e => {
  const a = e.target.closest("a");
  if (!a) return;
  e.preventDefault();
  if (a.hasAttribute("data-home")) { $("#notion-q").value = ""; searchNotion(); } else browseNotion(a.dataset.id);
});
$("#btn-notion-here").addEventListener("click", () => {
  if (state.notionPage) chooseNotionPage(state.notionPage.id, state.notionPage.title);
});
$("#btn-notion-check").addEventListener("click", async () => {
  const out = $("#notion-check");
  out.textContent = "Comprovant...";
  const r = await api("/api/notion/check");
  out.innerHTML = r.ok ? `<span style="color:var(--ok)">${esc(r.message)}</span>` : `<span class="error">${esc(r.error)}</span>`;
});

// --- Inici --------------------------------------------------------------------------------------

(async function init() {
  const s = await api("/api/settings");
  state.settings = s.settings;
  state.asrModels = s.asr_models;
  state.modes = s.modes;
  state.notionConnected = s.notion_connected;
  await loadJobs();
})();

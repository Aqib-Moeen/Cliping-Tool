const el = (id) => document.getElementById(id);

const apiPanel = el("apiPanel");
const toggleApiPanelBtn = el("toggleApiPanelBtn");
const inlineApiBtn = el("inlineApiBtn");
const closeApiPanelBtn = el("closeApiPanelBtn");
const apiStatusPill = el("apiStatusPill");
const apiKeyInput = el("apiKeyInput");
const toggleKeyVisBtn = el("toggleKeyVisBtn");
const savedKeyHint = el("savedKeyHint");
const modelSelect = el("modelSelect");
const customModelInput = el("customModelInput");
const refreshModelsBtn = el("refreshModelsBtn");
const testKeyBtn = el("testKeyBtn");
const saveConfigBtn = el("saveConfigBtn");
const apiFeedback = el("apiFeedback");

const dropZone = el("dropZone");
const videoInput = el("videoInput");
const browseBtn = el("browseBtn");
const dropTitle = el("dropTitle");
const dropSub = el("dropSub");

const clipCountInput = el("clipCountInput");
const decClips = el("decClips");
const incClips = el("incClips");
const clipCountPresets = el("clipCountPresets");
const minDurInput = el("minDurInput");
const maxDurInput = el("maxDurInput");
const aspectSelect = el("aspectSelect");
const captionStyleSelect = el("captionStyleSelect");
const whisperSizeSelect = el("whisperSizeSelect");
const translateCheck = el("translateCheck");
const selectionModeSelect = el("selectionModeSelect");
const generateBtn = el("generateBtn");
const clipForm = el("clipForm");

const studioCard = el("studioCard");
const progressCard = el("progressCard");
const progressTitle = el("progressTitle");
const progressMessage = el("progressMessage");
const progressPct = el("progressPct");
const progressFill = el("progressFill");
const bannerAlert = el("bannerAlert");

const resultsSection = el("resultsSection");
const resultsSummary = el("resultsSummary");
const downloadAllBtn = el("downloadAllBtn");
const newVideoBtn = el("newVideoBtn");
const clipsGrid = el("clipsGrid");

let selectedFile = null;
let pollTimer = null;

function formatSec(sec) {
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function showAlert(msg, isError = false) {
  bannerAlert.textContent = msg;
  bannerAlert.classList.remove("hidden", "error");
  if (isError) bannerAlert.classList.add("error");
}

function hideAlert() {
  bannerAlert.classList.add("hidden");
  bannerAlert.classList.remove("error");
}

function populateModels(models, selectedId) {
  modelSelect.innerHTML = "";
  let found = false;
  for (const m of models) {
    const opt = document.createElement("option");
    opt.value = m.id;
    opt.textContent = m.note ? `${m.name} — ${m.note}` : m.name;
    if (m.id === selectedId) {
      opt.selected = true;
      found = true;
    }
    modelSelect.appendChild(opt);
  }
  if (!found && selectedId) {
    customModelInput.value = selectedId;
  }
}

async function loadConfig() {
  try {
    const res = await fetch("/api/config");
    const cfg = await res.json();
    populateModels(cfg.preset_models || [], cfg.model_id);
    if (cfg.has_api_key) {
      apiStatusPill.textContent = `OpenRouter Connected (${cfg.masked_api_key})`;
      apiStatusPill.className = "pill pill-ok";
      savedKeyHint.textContent = `Saved key: ${cfg.masked_api_key}`;
    } else {
      apiStatusPill.textContent = "Local Smart Mode (No API Key)";
      apiStatusPill.className = "pill pill-muted";
      savedKeyHint.textContent = "Optional: paste OpenRouter key for NVIDIA Nemotron AI viral scoring.";
    }
  } catch {
    apiStatusPill.textContent = "Server Offline";
  }
}

async function refreshNvidiaModels() {
  refreshModelsBtn.disabled = true;
  refreshModelsBtn.textContent = "...";
  try {
    const res = await fetch("/api/openrouter/models");
    const data = await res.json();
    const current = customModelInput.value.trim() || modelSelect.value;
    populateModels(data.models || [], current);
    apiFeedback.textContent = data.live_loaded
      ? `Loaded ${data.models.length} NVIDIA models from OpenRouter.`
      : "Using built-in NVIDIA model presets.";
  } catch {
    apiFeedback.textContent = "Could not reach OpenRouter model list.";
  } finally {
    refreshModelsBtn.disabled = false;
    refreshModelsBtn.textContent = "Refresh";
  }
}

toggleApiPanelBtn.addEventListener("click", () => apiPanel.classList.toggle("hidden"));
inlineApiBtn.addEventListener("click", () => apiPanel.classList.remove("hidden"));
closeApiPanelBtn.addEventListener("click", () => apiPanel.classList.add("hidden"));

toggleKeyVisBtn.addEventListener("click", () => {
  const isPass = apiKeyInput.type === "password";
  apiKeyInput.type = isPass ? "text" : "password";
  toggleKeyVisBtn.textContent = isPass ? "Hide" : "Show";
});

refreshModelsBtn.addEventListener("click", refreshNvidiaModels);

testKeyBtn.addEventListener("click", async () => {
  apiFeedback.textContent = "Testing OpenRouter key...";
  try {
    const res = await fetch("/api/openrouter/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        api_key: apiKeyInput.value.trim(),
        model_id: customModelInput.value.trim() || modelSelect.value,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Invalid key");
    apiFeedback.textContent = `Key valid! (${data.label})`;
  } catch (err) {
    apiFeedback.textContent = `Test failed: ${err.message}`;
  }
});

saveConfigBtn.addEventListener("click", async () => {
  const chosenModel = customModelInput.value.trim() || modelSelect.value;
  const payload = { model_id: chosenModel };
  if (apiKeyInput.value.trim()) {
    payload.api_key = apiKeyInput.value.trim();
  }
  const res = await fetch("/api/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (res.ok) {
    apiFeedback.textContent = "Saved to local .env!";
    apiKeyInput.value = "";
    await loadConfig();
  }
});

// File Selection & Drag-Drop
function setSelectedFile(file) {
  if (!file) return;
  selectedFile = file;
  const mb = (file.size / (1024 * 1024)).toFixed(1);
  dropZone.classList.add("selected");
  dropTitle.textContent = file.name;
  dropSub.textContent = `Ready (${mb} MB) — click to replace video`;
  generateBtn.disabled = false;
}

browseBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  videoInput.click();
});
dropZone.addEventListener("click", () => videoInput.click());
videoInput.addEventListener("change", () => {
  if (videoInput.files && videoInput.files[0]) setSelectedFile(videoInput.files[0]);
});
dropZone.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropZone.classList.add("dragover");
});
dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragover"));
dropZone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropZone.classList.remove("dragover");
  if (e.dataTransfer.files && e.dataTransfer.files[0]) {
    setSelectedFile(e.dataTransfer.files[0]);
  }
});

// Clip Count Controls
function syncClipChips(val) {
  const n = Math.max(1, Math.min(15, parseInt(val || "3", 10)));
  clipCountInput.value = n;
  for (const btn of clipCountPresets.querySelectorAll(".chip")) {
    btn.classList.toggle("active", Number(btn.dataset.val) === n);
  }
}

decClips.addEventListener("click", () => syncClipChips(Number(clipCountInput.value) - 1));
incClips.addEventListener("click", () => syncClipChips(Number(clipCountInput.value) + 1));
clipCountInput.addEventListener("input", () => syncClipChips(clipCountInput.value));
clipCountPresets.addEventListener("click", (e) => {
  if (e.target.classList.contains("chip")) {
    syncClipChips(e.target.dataset.val);
  }
});

// Enforce 10-30s bounds cleanly
minDurInput.addEventListener("change", () => {
  let mn = Math.max(10, Math.min(30, Number(minDurInput.value) || 10));
  let mx = Math.max(mn, Math.min(30, Number(maxDurInput.value) || 30));
  minDurInput.value = mn;
  maxDurInput.value = mx;
});
maxDurInput.addEventListener("change", () => {
  let mx = Math.max(10, Math.min(30, Number(maxDurInput.value) || 30));
  let mn = Math.max(10, Math.min(mx, Number(minDurInput.value) || 10));
  minDurInput.value = mn;
  maxDurInput.value = mx;
});

function updateStageBadges(stage) {
  const order = ["upload", "transcribe", "analyze", "render", "done"];
  const idx = order.indexOf(stage);
  document.querySelectorAll(".stage").forEach((node) => {
    const sIdx = order.indexOf(node.dataset.stage);
    node.classList.remove("active", "done");
    if (stage === "done" || sIdx < idx) node.classList.add("done");
    else if (sIdx === idx) node.classList.add("active");
  });
}

function renderResults(job) {
  resultsSection.classList.remove("hidden");
  clipsGrid.innerHTML = "";
  downloadAllBtn.href = `/api/jobs/${job.job_id}/download-all`;
  resultsSummary.textContent = `Generated ${job.clips.length} vertical 9:16 shorts (${job.min_duration}s–${job.max_duration}s) from "${job.filename}"`;

  for (const clip of job.clips) {
    const card = document.createElement("article");
    card.className = "clip-card";
    card.innerHTML = `
      <div class="video-wrap">
        <video controls playsinline preload="metadata" poster="${clip.thumb_url || ""}">
          <source src="${clip.video_url}" type="video/mp4" />
        </video>
        <span class="score-badge">🔥 ${clip.viral_score}/100 Viral</span>
        <span class="dur-badge">${clip.duration.toFixed(1)}s</span>
      </div>
      <div class="clip-body">
        <h3>#${clip.index} · ${escapeHtml(clip.title)}</h3>
        <div class="clip-meta">Source: ${formatSec(clip.start)} – ${formatSec(clip.end)} · ${escapeHtml(clip.source)}</div>
        ${clip.hook ? `<p class="clip-hook">“${escapeHtml(clip.hook)}”</p>` : ""}
        <p class="clip-reason">${escapeHtml(clip.reason)}</p>
        <div class="clip-actions">
          <a class="btn btn-primary btn-sm" href="${clip.video_url}" download="short_${clip.index}.mp4">Download MP4</a>
          <a class="btn btn-ghost btn-sm" href="${clip.srt_url}" download="short_${clip.index}.srt">SRT Captions</a>
        </div>
      </div>
    `;
    clipsGrid.appendChild(card);
  }
}

function escapeHtml(str) {
  return String(str || "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

async function pollJob(jobId) {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(async () => {
    try {
      const res = await fetch(`/api/jobs/${jobId}`);
      const job = await res.json();
      progressPct.textContent = `${job.percent || 0}%`;
      progressFill.style.width = `${job.percent || 0}%`;
      progressMessage.textContent = job.message || "Working...";
      updateStageBadges(job.stage || "upload");

      if (job.warning) {
        showAlert(job.warning, false);
      }

      if (job.status === "done") {
        clearInterval(pollTimer);
        progressTitle.textContent = "Shorts Ready!";
        generateBtn.disabled = false;
        renderResults(job);
      } else if (job.status === "error") {
        clearInterval(pollTimer);
        progressTitle.textContent = "Processing Failed";
        generateBtn.disabled = false;
        showAlert(job.error || "Unknown error occurred.", true);
      }
    } catch {
      // Transient fetch hiccup; keep polling
    }
  }, 1100);
}

clipForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!selectedFile) return;

  hideAlert();
  resultsSection.classList.add("hidden");
  progressCard.classList.remove("hidden");
  progressTitle.textContent = "Uploading & Processing...";
  progressPct.textContent = "2%";
  progressFill.style.width = "2%";
  progressMessage.textContent = "Uploading video to local server...";
  updateStageBadges("upload");
  generateBtn.disabled = true;

  const fd = new FormData();
  fd.append("file", selectedFile);
  fd.append("clip_count", clipCountInput.value);
  fd.append("min_duration", minDurInput.value);
  fd.append("max_duration", maxDurInput.value);
  fd.append("aspect_mode", aspectSelect.value);
  fd.append("caption_style", captionStyleSelect.value);
  fd.append("whisper_size", whisperSizeSelect.value);
  fd.append("translate_to_english", translateCheck.checked ? "true" : "false");
  fd.append("selection_mode", selectionModeSelect.value);
  fd.append("openrouter_api_key", apiKeyInput.value.trim());
  fd.append("model_id", customModelInput.value.trim() || modelSelect.value);

  try {
    const res = await fetch("/api/jobs", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Upload failed");
    pollJob(data.job_id);
  } catch (err) {
    generateBtn.disabled = false;
    showAlert(err.message, true);
  }
});

newVideoBtn.addEventListener("click", () => {
  resultsSection.classList.add("hidden");
  progressCard.classList.add("hidden");
  hideAlert();
  window.scrollTo({ top: 0, behavior: "smooth" });
});

loadConfig();

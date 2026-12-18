/* BoingBoing Downloader interface — plain JS, no build step. */
(function () {
  "use strict";

  // ── Constants ───────────────────────────────────────────────────────────

  const AUDIO_FORMATS = [
    { value: "mp3", label: "MP3" },
    { value: "m4a", label: "M4A (AAC)" },
    { value: "flac", label: "FLAC (lossless)" },
    { value: "wav", label: "WAV (uncompressed)" },
    { value: "opus", label: "Opus" },
    { value: "ogg", label: "OGG (Vorbis)" }
  ];

  const AUDIO_SHORT = { mp3: "MP3", m4a: "M4A", flac: "FLAC", wav: "WAV", opus: "Opus", ogg: "OGG" };

  const QUALITY_OPTIONS = [
    { value: "Best", label: "Best available" },
    { value: "2160p", label: "2160p (4K)" },
    { value: "1440p", label: "1440p (QHD)" },
    { value: "1080p", label: "1080p (Full HD)" },
    { value: "720p", label: "720p (HD)" },
    { value: "480p", label: "480p (SD)" },
    { value: "360p", label: "360p (small)" }
  ];

  const STAGE_STATES = {
    done: "done",
    active: "active",
    error: "error",
    canceled: "canceled",
    todo: "todo"
  };

  const LOG_LEVEL_LABELS = { info: "Info", success: "Done", warn: "Warn", error: "Error" };
  const ACTIVE_STATUSES = { queued: true, running: true };
  const PREFS_KEY = "boingboing.prefs.v1";
  const MAX_BATCH_SLOTS = 5;
  const BATCH_POLL_MS = 240;

  // ── State and cached elements ───────────────────────────────────────────

  const state = {
    info: null,
    inspecting: false,
    inspectSeq: 0,
    inspectController: null,
    prefMode: "video",
    prefFormat: "mp3",
    prefQuality: "Best",
    mode: "video",
    format: "mp3",
    quality: "Best",
    settings: { output_dir: "", destination_choice: "ask", active_job_ids: [], recent: [], version: "" },
    destinationDirty: false,
    destinationMode: "default",
    destinationPrompt: null,
    destinationSaving: false,
    settingsResetting: false,
    headerChanging: false,
    job: null,
    logs: [],
    logSeq: 0,
    activeJobId: null,
    pollToken: 0,
    pollTimer: null,
    pollFailures: 0,
    finishedNotified: null,
    downloadSubmitting: false,
    retrying: false,
    savingDestination: false,
    stageSig: "",
    tracksSig: "",
    logsJobId: null,
    thumbSeq: 0,
    srKey: "",
    batch: {
      active: false,
      slots: [],
      jobs: new Map(),
      submitting: false,
      browseBusy: false,
      outputDir: "",
      slotSeq: 0
    }
  };

  const el = {};
  const elIds = [
    "link-form", "url-input", "paste-btn", "inspect-btn", "inspect-btn-label",
    "link-alert", "link-alert-title", "link-alert-message", "link-alert-hint", "link-alert-detail", "link-alert-raw",
    "link-alert-close", "preview-card", "preview-empty", "preview-loading", "preview-loading-text", "preview-loaded",
    "preview-cover", "preview-cover-img", "preview-cover-fallback", "preview-monogram", "preview-source-badge",
    "preview-kind-badge", "preview-explicit-badge", "preview-title", "preview-creator", "preview-duration-wrap",
    "preview-duration", "preview-count-wrap", "preview-count", "preview-dest-text",
    "track-preview", "track-preview-summary", "track-preview-list", "mode-control", "mode-audio", "mode-video",
    "mode-note", "format-group", "format-select", "quality-group", "quality-select",
    "destination-input", "destination-error", "browse-btn", "download-btn", "download-btn-label",
    "download-error", "download-error-title", "download-error-message", "download-error-hint",
    "header-change-folder", "header-open-folder", "session-panel", "state-pill", "state-pill-text", "session-empty", "session-body",
    "job-source", "job-title", "job-detail", "job-stages", "progress-block", "job-percent",
    "job-message", "job-progress-detail", "progress-track", "progress-fill", "transfer-stats", "stat-bytes",
    "stat-speed", "stat-eta", "job-tracks", "tracks-count", "job-track-list", "job-error", "job-error-title",
    "job-error-message", "job-error-hint", "job-error-detail", "job-error-raw", "job-actions", "cancel-btn",
    "open-folder-btn", "retry-btn", "dismiss-btn", "log-details", "log-lines", "copy-log-btn", "save-log-btn", "history-empty",
    "history-list", "clear-history-btn", "toast-region", "sr-status", "output-folder-path", "sites-dropdown",
    "link-more", "link-plus-btn", "link-more-menu", "batch-start-btn", "batch-panel", "batch-count",
    "batch-browse-btn", "batch-exit-btn", "batch-resume-note", "batch-slots", "batch-add-btn",
    "batch-add-label", "batch-download-btn", "batch-download-btn-label", "batch-error", "batch-error-title",
    "batch-error-message", "batch-error-hint", "batch-jobs",
    "ask-destination-btn", "reset-settings-btn", "destination-prompt", "destination-prompt-title",
    "destination-once-btn", "destination-default-btn", "destination-remember", "destination-cancel-btn",
    "destination-tag", "batch-destination-path", "batch-destination-tag"
  ];

  function cacheElements() {
    for (const id of elIds) {
      const key = id.replace(/-([a-z])/g, (_, letter) => letter.toUpperCase());
      el[key] = document.getElementById(id);
    }
    el.urlField = document.querySelector(".url-field");
    el.destinationField = document.querySelector(".destination-field");
  }

  // ── Small helpers ───────────────────────────────────────────────────────

  function icon(name, extraClass) {
    const span = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    span.setAttribute("class", extraClass || "icon");
    span.setAttribute("aria-hidden", "true");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", "#i-" + name);
    span.appendChild(use);
    return span;
  }

  function isActiveStatus(status) {
    return !!ACTIVE_STATUSES[status];
  }

  function announce(text, key) {
    const signature = key || text;
    if (!text || signature === state.srKey) return;
    state.srKey = signature;
    el.srStatus.textContent = text;
  }

  function clamp(value, low, high) {
    return Math.max(low, Math.min(high, value));
  }

  function formatDuration(seconds) {
    const total = Math.round(Number(seconds));
    if (!Number.isFinite(total) || total <= 0) return "";
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const secs = total % 60;
    if (hours > 0) return `${hours}:${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
    return `${minutes}:${String(secs).padStart(2, "0")}`;
  }

  function formatCount(value) {
    const number = Number(value) || 0;
    return number.toLocaleString("en-US");
  }

  function formatBytes(value) {
    if (value === null || value === undefined || !Number.isFinite(Number(value))) return "—";
    let size = Math.max(0, Number(value));
    const units = ["B", "KB", "MB", "GB", "TB"];
    let index = 0;
    while (size >= 1024 && index < units.length - 1) {
      size /= 1024;
      index += 1;
    }
    if (index === 0) return `${Math.round(size)} B`;
    return `${size >= 100 ? size.toFixed(0) : size.toFixed(1)} ${units[index]}`;
  }

  function formatSpeed(value) {
    if (value === null || value === undefined || !Number.isFinite(Number(value))) return "—";
    return `${formatBytes(value)}/s`;
  }

  function formatEta(value) {
    if (value === null || value === undefined || !Number.isFinite(Number(value))) return "—";
    const total = Math.max(0, Math.round(Number(value)));
    if (total < 60) return `${total}s`;
    const minutes = Math.floor(total / 60);
    const secs = total % 60;
    if (minutes < 60) return `${minutes}m ${String(secs).padStart(2, "0")}s`;
    const hours = Math.floor(minutes / 60);
    return `${hours}h ${String(minutes % 60).padStart(2, "0")}m`;
  }

  function formatRelative(isoValue) {
    if (!isoValue) return "";
    const then = new Date(isoValue).getTime();
    if (!Number.isFinite(then)) return "";
    const delta = Math.max(0, Math.floor((Date.now() - then) / 1000));
    if (delta < 60) return "just now";
    if (delta < 3600) return `${Math.floor(delta / 60)}m ago`;
    if (delta < 86400) return `${Math.floor(delta / 3600)}h ago`;
    if (delta < 7 * 86400) return `${Math.floor(delta / 86400)}d ago`;
    return new Date(then).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }

  function formatClock(isoValue) {
    if (!isoValue) return "";
    const date = new Date(isoValue);
    if (!Number.isFinite(date.getTime())) return "";
    try {
      return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
    } catch (_err) {
      return date.toTimeString().slice(0, 8);
    }
  }

  function initialsFromTitle(title) {
    const cleaned = String(title || "").normalize("NFKC");
    const words = cleaned.replace(/[^\p{L}\p{N}\s]/gu, " ").split(/\s+/).filter(Boolean);
    const stop = new Set(["the", "a", "an", "of", "and", "to", "in", "on", "for", "my", "at"]);
    const meaningful = words.filter((word) => !stop.has(word.toLowerCase()));
    const picks = (meaningful.length ? meaningful : words).slice(0, 2);
    if (!picks.length) return "♪";
    return picks.map((word) => Array.from(word)[0]).join("").toUpperCase();
  }

  function qualityLabel(value) {
    if (!value || value === "Best") return "Best quality";
    const match = QUALITY_OPTIONS.find((item) => item.value === value);
    return match ? match.label : value;
  }

  function isSpotifyUrlLike(value) {
    return /(?:open\.spotify\.com|spotify:)/i.test(String(value || ""));
  }

  function sourceGuessForLoading(value) {
    if (isSpotifyUrlLike(value)) return "Reading Spotify link…";
    if (/youtu\.?be/i.test(String(value || ""))) return "Reading YouTube link…";
    return "Reading link…";
  }

  function kindLabel(kind) {
    const labels = {
      track: "Track",
      video: "Video",
      playlist: "Playlist",
      album: "Album",
      artist: "Artist",
      channel: "Channel",
      episode: "Episode",
      show: "Show"
    };
    return labels[String(kind || "").toLowerCase()] || "Media";
  }

  function shortTitle(title) {
    const text = String(title || "").trim();
    if (text.length <= 46) return text;
    return text.slice(0, 45).trim() + "…";
  }

  // ── Local preferences ───────────────────────────────────────────────────

  function loadPrefs() {
    try {
      const raw = JSON.parse(localStorage.getItem(PREFS_KEY) || "null");
      if (raw && typeof raw === "object") {
        if (raw.mode === "audio" || raw.mode === "video") state.prefMode = raw.mode;
        if (AUDIO_FORMATS.some((item) => item.value === raw.format)) state.prefFormat = raw.format;
        if (QUALITY_OPTIONS.some((item) => item.value === raw.quality)) state.prefQuality = raw.quality;
      }
    } catch (_err) {
      // Storage can be disabled in hardened browsers; defaults are fine.
    }
    state.format = state.prefFormat;
    state.quality = state.prefQuality;
  }

  function savePrefs() {
    try {
      localStorage.setItem(PREFS_KEY, JSON.stringify({ mode: state.prefMode, format: state.format, quality: state.quality }));
    } catch (_err) {
      // Ignore storage failures.
    }
  }

  // ── API ──────────────────────────────────────────────────────────────────

  function payloadFromError(err) {
    if (err && err.payload) return err.payload;
    return {
      code: "UNKNOWN",
      title: "Something went wrong",
      message: "BoingBoing Downloader hit an unexpected problem.",
      hint: "Restart the app and try again."
    };
  }

  function networkErrorPayload() {
    return {
      code: "LOCAL_SERVER_UNAVAILABLE",
      title: "BoingBoing Downloader isn't responding",
      message: "The local server didn't answer.",
      hint: "Restart BoingBoing Downloader and try again."
    };
  }

  async function api(path, options) {
    const opts = options || {};
    const init = { method: opts.method || "GET", headers: {} };
    if (opts.signal) init.signal = opts.signal;
    if (opts.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.body);
    }
    let response;
    try {
      response = await fetch(path, init);
    } catch (err) {
      if (err && err.name === "AbortError") throw err;
      const failure = new Error("local server unavailable");
      failure.payload = networkErrorPayload();
      throw failure;
    }
    let data = null;
    try {
      data = await response.json();
    } catch (_err) {
      data = null;
    }
    if (!response.ok || !data || data.ok === false) {
      const payload = data && data.error ? data.error : {
        code: "BAD_RESPONSE",
        title: "Something went wrong",
        message: "BoingBoing Downloader returned an unexpected response.",
        hint: "Restart the app and try again."
      };
      const failure = new Error(payload.message || "request failed");
      failure.payload = payload;
      failure.status = response.status;
      throw failure;
    }
    return data;
  }

  // ── Toasts ───────────────────────────────────────────────────────────────

  function showToast(message, type, timeout) {
    const kind = type || "info";
    const toast = document.createElement("div");
    toast.className = "toast";
    toast.dataset.type = kind;
    toast.setAttribute("role", kind === "error" ? "alert" : "status");
    const iconName = kind === "error" ? "alert" : kind === "success" ? "check" : "music";
    toast.appendChild(icon(iconName));
    const text = document.createElement("span");
    text.textContent = String(message || "");
    toast.appendChild(text);
    while (el.toastRegion.children.length >= 3) {
      el.toastRegion.removeChild(el.toastRegion.firstElementChild);
    }
    el.toastRegion.appendChild(toast);
    const ms = timeout || (kind === "error" ? 6500 : 4200);
    window.setTimeout(() => {
      if (toast.parentNode === el.toastRegion) el.toastRegion.removeChild(toast);
    }, ms);
  }

  // ── Alert / inline error helpers ────────────────────────────────────────

  function showLinkAlert(payload) {
    el.linkAlertTitle.textContent = payload.title || "Something went wrong";
    el.linkAlertMessage.textContent = payload.message || "";
    el.linkAlertHint.textContent = payload.hint || "";
    el.linkAlertHint.hidden = !payload.hint;
    el.linkAlertRaw.textContent = payload.detail || "";
    el.linkAlertDetail.hidden = !payload.detail;
    el.linkAlertDetail.open = false;
    el.linkAlert.hidden = false;
    el.urlField.classList.add("has-error");
  }

  function hideLinkAlert() {
    el.linkAlert.hidden = true;
    el.urlField.classList.remove("has-error");
  }

  function showDownloadError(payload) {
    el.downloadErrorTitle.textContent = payload.title || "The download couldn't start";
    el.downloadErrorMessage.textContent = payload.message || "";
    el.downloadErrorHint.textContent = payload.hint || "";
    el.downloadErrorHint.hidden = !payload.hint;
    el.downloadError.hidden = false;
  }

  function hideDownloadError() {
    el.downloadError.hidden = true;
  }

  function showDestError(payload) {
    const parts = [payload.title || "Can't use that folder", payload.message || ""].filter(Boolean);
    let text = parts.join(" — ");
    if (payload.hint) text += ` ${payload.hint}`;
    el.destinationError.textContent = text;
    el.destinationError.hidden = false;
    el.destinationField.classList.add("has-error");
  }

  function hideDestError() {
    el.destinationError.hidden = true;
    el.destinationField.classList.remove("has-error");
  }

  function updatePreviewDestText() {
    const value = (el.destinationInput.value || "").trim() || state.settings.output_dir || "Choose a folder…";
    el.previewDestText.textContent = value;
    el.previewDestText.title = value;
    const once = state.destinationMode === "once" && value && value !== state.settings.output_dir;
    el.destinationTag.hidden = !once;
  }

  function updateOutputFolderPath() {
    const folder = state.settings.output_dir || "";
    el.outputFolderPath.textContent = folder || "Not set";
    el.outputFolderPath.title = folder;
  }

  function updateDestinationChoiceUi() {
    const choice = state.settings.destination_choice || "ask";
    el.askDestinationBtn.hidden = choice === "ask";
    if (choice === "once") el.askDestinationBtn.title = "New folders are always used for this download only. Click to be asked each time.";
    else if (choice === "default") el.askDestinationBtn.title = "New folders are always made the default. Click to be asked each time.";
    else el.askDestinationBtn.title = "";
  }

  function updateBatchDestinationDisplay() {
    if (!state.batch.active) return;
    const folder = state.batch.outputDir || state.settings.output_dir || "";
    el.batchDestinationPath.textContent = folder || "Not set";
    el.batchDestinationPath.title = folder;
    el.batchDestinationTag.hidden = !(folder && folder !== state.settings.output_dir);
  }

  // ── Thumbnail loading ────────────────────────────────────────────────────

  function loadThumb(img, fallback, symbolEl, url, label) {
    const req = String(++state.thumbSeq);
    img.dataset.req = req;
    const symbol = label || "♪";
    if (symbolEl) {
      symbolEl.textContent = symbol;
      symbolEl.classList.toggle("is-symbol", symbol === "♪");
    } else {
      fallback.textContent = symbol;
    }
    img.hidden = true;
    fallback.hidden = false;
    img.onload = null;
    img.onerror = null;
    img.removeAttribute("src");
    if (!url) return;
    img.onload = () => {
      if (img.dataset.req !== req) return;
      img.hidden = false;
      fallback.hidden = true;
    };
    img.onerror = () => {
      if (img.dataset.req !== req) return;
      img.onload = null;
      img.onerror = null;
      img.removeAttribute("src");
      img.hidden = true;
      fallback.hidden = false;
    };
    img.src = "/api/thumbnail?url=" + encodeURIComponent(url);
  }

  // ── Preview rendering ────────────────────────────────────────────────────

  function populateSelects() {
    el.formatSelect.replaceChildren();
    for (const item of AUDIO_FORMATS) {
      const option = document.createElement("option");
      option.value = item.value;
      option.textContent = item.label;
      el.formatSelect.appendChild(option);
    }
    el.qualitySelect.replaceChildren();
    for (const item of QUALITY_OPTIONS) {
      const option = document.createElement("option");
      option.value = item.value;
      option.textContent = item.label;
      el.qualitySelect.appendChild(option);
    }
    el.formatSelect.value = state.format;
    el.qualitySelect.value = state.quality;
  }

  function renderPreview(mode) {
    el.previewCard.dataset.state = mode;
    el.previewEmpty.hidden = mode !== "empty";
    el.previewLoading.hidden = mode !== "loading";
    el.previewLoaded.hidden = mode !== "loaded";
  }

  function showPreviewLoading(url) {
    el.previewLoadingText.textContent = sourceGuessForLoading(url);
    renderPreview("loading");
  }

  function invalidatePreview() {
    state.info = null;
    hideDownloadError();
    renderPreview("empty");
    refreshDownloadAvailability();
  }

  function renderPreviewLoaded() {
    const info = state.info;
    if (!info) return;

    el.previewSourceBadge.textContent = info.source_label || "Web";
    el.previewKindBadge.textContent = info.kind_label || "Media";
    el.previewExplicitBadge.hidden = !info.explicit;

    const title = info.title || "Untitled";
    el.previewTitle.textContent = title;
    el.previewTitle.title = title;

    let creator = info.creator || "";
    if (!creator) creator = `${info.source_label || "Web"} ${String(info.kind || "media").toLowerCase()}`;
    el.previewCreator.textContent = creator;
    el.previewCreator.title = creator;

    const durationText = formatDuration(info.duration);
    el.previewDuration.textContent = durationText;
    el.previewDurationWrap.hidden = !durationText;

    const count = Number(info.item_count) || 1;
    if (count > 1 || info.source === "spotify") {
      const unit = info.source === "spotify" ? "track" : "item";
      el.previewCount.textContent = `${formatCount(count)} ${unit}${count === 1 ? "" : "s"}`;
      el.previewCountWrap.hidden = false;
    } else {
      el.previewCountWrap.hidden = true;
    }

    updatePreviewDestText();

    const monogram = initialsFromTitle(title);
    const coverUrl = info.thumbnail_url || "";
    loadThumb(el.previewCoverImg, el.previewCoverFallback, el.previewMonogram, coverUrl, monogram);

    renderPreviewTrackList(info);
    renderModeOptions();
    renderPreview("loaded");
    announce(`${title} loaded.`, `link:${info.url}:${title}`);
  }

  function renderPreviewTrackList(info) {
    const items = Array.isArray(info.items) ? info.items : [];
    const count = Math.max(Number(info.item_count) || 1, items.length);
    if (items.length <= 1) {
      el.trackPreview.hidden = true;
      el.trackPreview.open = false;
      el.trackPreviewList.replaceChildren();
      return;
    }
    if (count > items.length) {
      el.trackPreviewSummary.textContent = `Showing ${formatCount(items.length)} of ${formatCount(count)} tracks`;
    } else {
      el.trackPreviewSummary.textContent = `Tracks (${formatCount(count)})`;
    }
    el.trackPreviewList.replaceChildren();
    const limit = Math.min(items.length, 10);
    for (let index = 0; index < limit; index += 1) {
      const item = items[index];
      const li = document.createElement("li");
      const num = document.createElement("span");
      num.className = "track-preview-index";
      num.textContent = String(index + 1);
      const name = document.createElement("span");
      name.className = "track-preview-name";
      name.textContent = item.title || `Track ${index + 1}`;
      name.title = name.textContent;
      const artist = document.createElement("span");
      artist.className = "track-preview-artist";
      artist.textContent = item.subtitle || "";
      artist.title = artist.textContent;
      const dur = document.createElement("span");
      dur.className = "track-preview-duration";
      dur.textContent = formatDuration(item.duration);
      li.append(num, name, artist, dur);
      el.trackPreviewList.appendChild(li);
    }
    if (count > limit) {
      const more = document.createElement("li");
      more.className = "track-preview-more";
      more.textContent = `… and ${formatCount(count - limit)} more`;
      el.trackPreviewList.appendChild(more);
    }
    el.trackPreview.hidden = false;
  }

  function renderModeOptions() {
    const info = state.info;
    if (!info) return;
    const spotify = info.source === "spotify";

    if (spotify) {
      state.mode = "audio";
    } else {
      state.mode = state.prefMode === "audio" ? "audio" : "video";
    }
    if (!AUDIO_FORMATS.some((item) => item.value === state.format)) state.format = "mp3";
    if (!QUALITY_OPTIONS.some((item) => item.value === state.quality)) state.quality = "Best";

    const audioSelected = state.mode === "audio";
    el.modeAudio.setAttribute("aria-checked", String(audioSelected));
    el.modeVideo.setAttribute("aria-checked", String(!audioSelected));
    el.modeAudio.tabIndex = audioSelected ? 0 : -1;
    el.modeVideo.tabIndex = audioSelected ? -1 : 0;
    el.modeAudio.disabled = false;
    el.modeVideo.disabled = spotify;
    el.modeVideo.title = spotify ? "Spotify links are audio only." : "";

    el.modeNote.hidden = !spotify;
    el.modeNote.textContent = spotify ? "Spotify links are audio only." : "";

    el.formatGroup.hidden = !audioSelected;
    el.qualityGroup.hidden = audioSelected;
    el.formatSelect.value = state.format;
    el.qualitySelect.value = state.quality;
    updateActionCopy();
  }

  function downloadLabel() {
    if (!state.info) return "Download";
    if (state.mode === "video") return "Download video";
    return `Download ${AUDIO_SHORT[state.format] || "audio"}`;
  }

  function updateActionCopy() {
    const active = !!(state.job && isActiveStatus(state.job.status));
    const label = state.downloadSubmitting ? "Starting…" : active ? "Downloading…" : downloadLabel();
    el.downloadBtnLabel.textContent = label;
    el.downloadBtn.setAttribute("aria-label", label);
    refreshDownloadAvailability();
  }

  function refreshDownloadAvailability() {
    const active = !!(state.job && isActiveStatus(state.job.status));
    const disabled = !state.info || active || state.downloadSubmitting;
    el.downloadBtn.disabled = disabled;
    el.downloadBtn.classList.toggle("is-busy", !!state.downloadSubmitting);
    if (!state.downloadSubmitting) {
      el.downloadBtnLabel.textContent = active ? "Downloading…" : downloadLabel();
    }
  }

  // ── Inspect flow ─────────────────────────────────────────────────────────

  function setInspectBusy(busy) {
    el.inspectBtn.disabled = !!busy;
    el.inspectBtn.classList.toggle("is-busy", !!busy);
    el.inspectBtnLabel.textContent = busy ? "Reading…" : "Inspect";
    el.urlInput.setAttribute("aria-busy", busy ? "true" : "false");
  }

  function cancelInspect() {
    if (state.inspectController) {
      try { state.inspectController.abort(); } catch (_err) { /* noop */ }
      state.inspectController = null;
    }
    if (state.inspecting) {
      state.inspecting = false;
      state.inspectSeq += 1;
      setInspectBusy(false);
    }
  }

  async function handleInspect() {
    if (state.inspecting || state.batch.active) return;
    const raw = el.urlInput.value.trim();
    if (!raw) {
      showLinkAlert({
        title: "Paste a link first",
        message: "There's no link to read yet.",
        hint: "Copy a Spotify, YouTube or other media link and paste it here."
      });
      el.urlInput.focus();
      return;
    }

    hideLinkAlert();
    hideDownloadError();
    state.inspecting = true;
    const seq = ++state.inspectSeq;
    const controller = new AbortController();
    state.inspectController = controller;
    setInspectBusy(true);
    showPreviewLoading(raw);

    try {
      const res = await api("/api/inspect", { method: "POST", body: { url: raw }, signal: controller.signal });
      if (seq !== state.inspectSeq) return;
      state.info = res.info;
      el.urlInput.value = res.info.url || raw;
      renderPreviewLoaded();
    } catch (err) {
      if (err && err.name === "AbortError") return;
      if (seq !== state.inspectSeq) return;
      state.info = null;
      renderPreview("empty");
      refreshDownloadAvailability();
      showLinkAlert(payloadFromError(err));
    } finally {
      if (seq === state.inspectSeq) {
        state.inspecting = false;
        state.inspectController = null;
        setInspectBusy(false);
      }
    }
  }

  async function handlePaste() {
    if (!navigator.clipboard || typeof navigator.clipboard.readText !== "function") {
      showToast("Clipboard access isn't available here. Press Ctrl+V in the link box to paste.", "info", 5200);
      el.urlInput.focus();
      return;
    }
    try {
      const text = await navigator.clipboard.readText();
      if (state.batch.active) return;
      const cleaned = String(text || "").trim();
      if (!cleaned) {
        showToast("Your clipboard is empty. Copy a link first.", "info");
        el.urlInput.focus();
        return;
      }
      el.urlInput.value = cleaned;
      hideLinkAlert();
      hideDownloadError();
      invalidatePreview();
      await handleInspect();
    } catch (_err) {
      showToast("Clipboard access was blocked. Press Ctrl+V in the link box to paste.", "info", 5200);
      el.urlInput.focus();
    }
  }

  function onUrlInput() {
    hideLinkAlert();
    hideDownloadError();
    if (state.inspecting) cancelInspect();
    if (state.info) {
      // The text no longer matches the loaded preview, so don't let an old
      // preview appear to belong to a new link.
      invalidatePreview();
    }
  }

  // ── Mode and option controls ─────────────────────────────────────────────

  function setMode(nextMode) {
    if (!state.info) return;
    if (nextMode !== "audio" && nextMode !== "video") return;
    if (state.info.source === "spotify" && nextMode !== "audio") return;
    if (state.mode === nextMode) return;
    state.mode = nextMode;
    if (state.info.source !== "spotify") state.prefMode = nextMode;
    savePrefs();
    hideDownloadError();
    updateActionCopy();
    renderModeOptions();
  }

  function handleModeKeydown(event) {
    const keys = ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"];
    if (!keys.includes(event.key)) return;
    const available = [el.modeAudio, el.modeVideo].filter((button) => !button.disabled);
    if (!available.length) return;
    event.preventDefault();
    const currentIndex = available.indexOf(document.activeElement);
    let nextIndex = currentIndex;
    if (event.key === "Home") nextIndex = 0;
    else if (event.key === "End") nextIndex = available.length - 1;
    else if (event.key === "ArrowRight" || event.key === "ArrowDown") nextIndex = (Math.max(currentIndex, 0) + 1) % available.length;
    else if (event.key === "ArrowLeft" || event.key === "ArrowUp") nextIndex = (Math.max(currentIndex, 0) - 1 + available.length) % available.length;
    const target = available[nextIndex];
    setMode(target.dataset.mode);
    target.focus();
  }

  // ── Destination handling ─────────────────────────────────────────────────

  function applySingleDestination(value, mode) {
    el.destinationInput.value = value;
    state.destinationMode = mode;
    state.destinationDirty = value !== state.settings.output_dir;
    hideDestError();
    updatePreviewDestText();
  }

  function applyBatchDestination(value) {
    state.batch.outputDir = value;
    updateBatchDestinationDisplay();
  }

  function applyDefaultDestination(saved, scope, previousDefault) {
    if (scope === "batch") {
      const inputValue = el.destinationInput.value.trim();
      if (!state.destinationDirty || !inputValue || inputValue === previousDefault) {
        applySingleDestination(saved, "default");
      }
      applyBatchDestination(saved);
    } else {
      const followBatch = state.batch.active && (!state.batch.outputDir || state.batch.outputDir === previousDefault);
      const inputValue = el.destinationInput.value.trim();
      const keepOneTime = scope === "header" && state.destinationDirty && inputValue;
      if (keepOneTime) {
        state.destinationDirty = inputValue !== saved;
        hideDestError();
        updatePreviewDestText();
      } else {
        applySingleDestination(saved, "default");
      }
      if (followBatch) state.batch.outputDir = saved;
      updateBatchDestinationDisplay();
    }
    updateOutputFolderPath();
  }

  function settingsFromResponse(res, fallbackValue) {
    const settings = (res && res.settings) || {};
    const saved = (res && res.output_dir) || settings.output_dir || fallbackValue;
    state.settings.output_dir = saved;
    if (res && typeof res.destination_choice === "string") state.settings.destination_choice = res.destination_choice;
    else if (typeof settings.destination_choice === "string") state.settings.destination_choice = settings.destination_choice;
    updateDestinationChoiceUi();
    return saved;
  }

  function setDestinationPromptBusy(busy) {
    const disabled = !!busy;
    el.destinationOnceBtn.disabled = disabled;
    el.destinationDefaultBtn.disabled = disabled;
    el.destinationRemember.disabled = disabled;
    el.destinationCancelBtn.disabled = disabled;
  }

  function showDestinationPrompt(scope, value) {
    state.destinationPrompt = { scope, value };
    const scopeText = scope === "batch" ? "this batch only" : "this download only";
    el.destinationPromptTitle.textContent = `Use "${value}" for ${scopeText}, or make it the default folder?`;
    el.destinationOnceBtn.textContent = scope === "batch" ? "This batch only" : "This download only";
    el.destinationRemember.checked = false;
    setDestinationPromptBusy(false);
    el.destinationPrompt.hidden = false;
  }

  function closeDestinationPrompt() {
    state.destinationPrompt = null;
    el.destinationPrompt.hidden = true;
    el.destinationRemember.checked = false;
  }

  async function commitDefaultDestination(value, scope, notify) {
    if (state.savingDestination) return null;
    const previousDefault = state.settings.output_dir;
    state.savingDestination = true;
    try {
      const res = await api("/api/settings", { method: "POST", body: { output_dir: value } });
      const saved = settingsFromResponse(res, value);
      applyDefaultDestination(saved, scope, previousDefault);
      if (notify) showToast("Default folder updated.", "success", 2600);
      return saved;
    } catch (err) {
      const payload = payloadFromError(err);
      if (scope === "batch" || (scope === "header" && state.batch.active)) {
        showBatchError(payload);
        showToast(`${payload.title}: ${payload.hint || payload.message}`, "error", 6500);
      } else {
        showDestError(payload);
      }
      return null;
    } finally {
      state.savingDestination = false;
    }
  }

  async function saveDestinationChoice(choice) {
    try {
      const res = await api("/api/settings", {
        method: "POST",
        body: { output_dir: state.settings.output_dir, destination_choice: choice }
      });
      settingsFromResponse(res, state.settings.output_dir);
      return true;
    } catch (err) {
      const payload = payloadFromError(err);
      showDestError(payload);
      showToast(`${payload.title}: ${payload.message}`, "error", 6500);
      return false;
    }
  }

  async function handleDestinationSelection(value, scope) {
    const folder = String(value || "").trim();
    if (!folder) {
      showDestError({
        title: "Choose a destination folder",
        message: "The destination folder is empty.",
        hint: "Pick a folder such as Downloads or Music, or paste a path."
      });
      return false;
    }
    hideDestError();
    if (state.destinationPrompt) closeDestinationPrompt();
    if (folder === state.settings.output_dir) {
      if (scope === "batch") applyBatchDestination(folder);
      else applySingleDestination(folder, "default");
      return true;
    }
    const choice = state.settings.destination_choice || "ask";
    if (choice === "default") {
      const saved = await commitDefaultDestination(folder, scope, true);
      return saved !== null;
    }
    if (choice === "once") {
      if (scope === "batch") applyBatchDestination(folder);
      else applySingleDestination(folder, "once");
      return true;
    }
    showDestinationPrompt(scope, folder);
    return "prompt";
  }

  async function handleDestinationPromptOnce() {
    if (!state.destinationPrompt || state.destinationSaving) return;
    if (el.destinationRemember.checked) {
      state.destinationSaving = true;
      setDestinationPromptBusy(true);
      try {
        const ok = await saveDestinationChoice("once");
        if (!ok) return;
      } finally {
        state.destinationSaving = false;
        setDestinationPromptBusy(false);
      }
    }
    const prompt = state.destinationPrompt;
    if (!prompt) return;
    closeDestinationPrompt();
    if (prompt.scope === "batch") applyBatchDestination(prompt.value);
    else applySingleDestination(prompt.value, "once");
  }

  async function handleDestinationPromptDefault() {
    const prompt = state.destinationPrompt;
    if (!prompt || state.destinationSaving) return;
    const remember = !!el.destinationRemember.checked;
    const previousDefault = state.settings.output_dir;
    state.destinationSaving = true;
    setDestinationPromptBusy(true);
    try {
      const body = { output_dir: prompt.value };
      if (remember) body.destination_choice = "default";
      const res = await api("/api/settings", { method: "POST", body });
      const saved = settingsFromResponse(res, prompt.value);
      closeDestinationPrompt();
      applyDefaultDestination(saved, prompt.scope, previousDefault);
      showToast("Default folder updated.", "success", 2600);
    } catch (err) {
      const payload = payloadFromError(err);
      if (prompt.scope === "batch") showBatchError(payload);
      else showDestError(payload);
      showToast(`${payload.title}: ${payload.message}`, "error", 6500);
    } finally {
      state.destinationSaving = false;
      setDestinationPromptBusy(false);
    }
  }

  function handleDestinationPromptCancel() {
    if (!state.destinationPrompt || state.destinationSaving) return;
    const scope = state.destinationPrompt.scope;
    closeDestinationPrompt();
    if (scope === "batch") el.batchBrowseBtn.focus();
    else el.destinationInput.focus();
  }

  async function handleAskDestination() {
    if (state.destinationSaving || (state.settings.destination_choice || "ask") === "ask") return;
    state.destinationSaving = true;
    el.askDestinationBtn.disabled = true;
    try {
      const ok = await saveDestinationChoice("ask");
      if (ok) showToast("BoingBoing Downloader will ask each time a folder is chosen.", "info", 3200);
    } finally {
      state.destinationSaving = false;
      el.askDestinationBtn.disabled = false;
    }
  }

  async function handleResetSettings() {
    if (state.settingsResetting || (state.batch.active && batchIsLocked())) return;
    state.settingsResetting = true;
    el.resetSettingsBtn.disabled = true;
    try {
      const res = await api("/api/settings/reset", { method: "POST", body: {} });
      closeDestinationPrompt();
      const payload = res.settings || {};
      state.settings.output_dir = res.output_dir || payload.output_dir || "";
      state.settings.destination_choice = res.destination_choice || payload.destination_choice || "ask";
      if (Array.isArray(payload.recent)) {
        state.settings.recent = payload.recent;
        renderHistory(state.settings.recent);
      }
      if (Array.isArray(payload.active_job_ids)) state.settings.active_job_ids = payload.active_job_ids;
      applySingleDestination(state.settings.output_dir, "default");
      state.destinationDirty = false;
      hideDownloadError();
      updateDestinationChoiceUi();
      updateOutputFolderPath();
      if (state.batch.active) applyBatchDestination(state.settings.output_dir);
      showToast("Settings reset to defaults.", "success", 3200);
    } catch (err) {
      const payload = payloadFromError(err);
      if (state.batch.active) showBatchError(payload);
      else showDestError(payload);
      showToast(`${payload.title}: ${payload.message}`, "error", 6500);
    } finally {
      state.settingsResetting = false;
      el.resetSettingsBtn.disabled = !!(state.batch.active && batchIsLocked());
    }
  }

  async function handleBrowse() {
    if (el.browseBtn.disabled) return;
    hideDestError();
    hideDownloadError();
    const label = el.browseBtn.querySelector(".btn-label");
    el.browseBtn.disabled = true;
    el.browseBtn.classList.add("is-busy");
    if (label) label.textContent = "Choosing…";
    try {
      const res = await api("/api/pick-folder", {
        method: "POST",
        body: { initial: el.destinationInput.value.trim() || state.settings.output_dir }
      });
      if (res.path) {
        const outcome = await handleDestinationSelection(res.path, "single");
        if (outcome === "prompt") el.destinationOnceBtn.focus();
      }
    } catch (err) {
      const payload = payloadFromError(err);
      showDestError(payload);
      showToast(`${payload.title}: ${payload.hint || payload.message}`, "error", 6500);
    } finally {
      el.browseBtn.disabled = false;
      el.browseBtn.classList.remove("is-busy");
      if (label) label.textContent = "Browse…";
    }
  }

  // ── Download flow ────────────────────────────────────────────────────────

  function setDownloadSubmitting(busy) {
    state.downloadSubmitting = !!busy;
    updateActionCopy();
  }

  async function handleDownload() {
    if (!state.info || state.downloadSubmitting || state.batch.active) return;
    if ((state.job && isActiveStatus(state.job.status)) || hasActiveBatchJobs()) {
      showToast("A download is already running. Cancel it or wait for it to finish first.", "info");
      return;
    }
    hideDownloadError();
    hideDestError();
    setDownloadSubmitting(true);
    try {
      const prompt = state.destinationPrompt && state.destinationPrompt.scope === "single" ? state.destinationPrompt : null;
      if (prompt) {
        closeDestinationPrompt();
        applySingleDestination(prompt.value, "once");
      }
      const value = el.destinationInput.value.trim();
      if (!value) {
        showDestError({
          title: "Choose a destination folder",
          message: "The destination folder is empty.",
          hint: "Pick a folder such as Downloads or Music, or paste a path."
        });
        el.destinationInput.focus();
        return;
      }
      if (value !== state.settings.output_dir) {
        if (state.destinationMode !== "once") {
          state.destinationMode = "once";
          state.destinationDirty = true;
          updatePreviewDestText();
        }
      } else {
        state.destinationMode = "default";
        state.destinationDirty = false;
      }
      const body = {
        url: state.info.url,
        mode: state.mode,
        format: state.mode === "audio" ? state.format : "mp4",
        quality: state.mode === "video" ? state.quality : "Best",
        output_dir: el.destinationInput.value.trim() || state.settings.output_dir
      };
      const res = await api("/api/jobs", { method: "POST", body });
      beginJobSnapshot(res);
      if (window.matchMedia("(max-width: 960px)").matches) {
        try {
          el.sessionPanel.scrollIntoView({ behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
        } catch (_err) { /* noop */ }
      }
    } catch (err) {
      const payload = payloadFromError(err);
      if (payload.code === "JOB_ACTIVE" || payload.code === "BATCH_LIMIT") {
        showDownloadError(payload);
        showToast(payload.message || "A download is already running.", "info", 5000);
        refreshSettings();
      } else if (String(payload.code || "").indexOf("OUTPUT") === 0 || String(payload.code || "").indexOf("INVALID_OUTPUT") === 0) {
        showDestError(payload);
        el.destinationInput.focus();
      } else {
        showDownloadError(payload);
        if (payload.code === "INVALID_URL") {
          showLinkAlert(payload);
          el.urlInput.focus();
        }
      }
    } finally {
      setDownloadSubmitting(false);
    }
  }

  function beginJobSnapshot(snapshot) {
    stopPolling();
    state.finishedNotified = null;
    state.job = snapshot.job;
    state.logs = Array.isArray(snapshot.logs) ? snapshot.logs.slice() : [];
    state.logSeq = typeof snapshot.next_after === "number" ? snapshot.next_after : 0;
    state.activeJobId = snapshot.job.id;
    state.pollFailures = 0;
    state.stageSig = "";
    state.tracksSig = "";
    state.logsJobId = snapshot.job.id;
    renderLogs(state.logs, true);
    renderSession();
    updateActionCopy();
    if (isActiveStatus(snapshot.job.status)) {
      const token = ++state.pollToken;
      state.pollTimer = window.setTimeout(() => pollOnce(snapshot.job.id, token), 180);
    } else {
      handleJobFinished(snapshot.job);
    }
  }

  function resumeJob(jobId) {
    stopPolling();
    state.activeJobId = jobId;
    state.job = null;
    state.logs = [];
    state.logSeq = 0;
    state.pollFailures = 0;
    state.finishedNotified = null;
    state.stageSig = "";
    state.tracksSig = "";
    state.logsJobId = jobId;
    renderLogs([], true);
    renderSession();
    const token = ++state.pollToken;
    pollOnce(jobId, token);
  }

  function stopPolling() {
    if (state.pollTimer !== null) {
      window.clearTimeout(state.pollTimer);
      state.pollTimer = null;
    }
    state.pollToken += 1;
  }

  async function pollOnce(jobId, token) {
    if (token !== state.pollToken) return;
    let res;
    try {
      res = await api(`/api/jobs/${encodeURIComponent(jobId)}?after=${state.logSeq}`);
    } catch (err) {
      if (token !== state.pollToken) return;
      const payload = payloadFromError(err);
      if (payload.code === "JOB_NOT_FOUND") {
        stopPolling();
        state.job = null;
        state.activeJobId = null;
        state.logs = [];
        state.logSeq = 0;
        state.stageSig = "";
        state.tracksSig = "";
        renderLogs([], true);
        renderSession();
        updateActionCopy();
        refreshSettings();
        showToast("That download is no longer available.", "info", 5200);
        return;
      }
      state.pollFailures += 1;
      if (state.job && state.pollFailures >= 2) {
        el.jobMessage.textContent = "Can't reach BoingBoing Downloader. Retrying…";
        el.jobProgressDetail.textContent = payload.hint || payload.message;
      }
      const delay = Math.min(3000, Math.round(300 * Math.pow(1.7, Math.min(state.pollFailures, 6))));
      state.pollTimer = window.setTimeout(() => pollOnce(jobId, token), delay);
      return;
    }
    if (token !== state.pollToken) return;
    state.pollFailures = 0;
    applySnapshot(res);
    const job = res.job;
    if (isActiveStatus(job.status)) {
      state.pollTimer = window.setTimeout(() => pollOnce(jobId, token), 240);
    } else {
      state.pollTimer = null;
      handleJobFinished(job);
    }
  }

  function applySnapshot(res) {
    const job = res.job;
    const newLogs = Array.isArray(res.logs) ? res.logs : [];
    const jobChanged = !state.job || state.job.id !== job.id;
    if (jobChanged) {
      state.logs = [];
      state.logSeq = 0;
      state.stageSig = "";
      state.tracksSig = "";
    }
    // Append only entries we haven't seen yet (covers retries and reloads).
    const accepted = [];
    for (const entry of newLogs) {
      if (!entry || typeof entry.seq !== "number") continue;
      if (entry.seq > state.logSeq) {
        state.logs.push(entry);
        state.logSeq = entry.seq;
        accepted.push(entry);
      }
    }
    if (accepted.length === 0 && typeof res.next_after === "number" && res.next_after > state.logSeq) {
      state.logSeq = res.next_after;
    }
    state.job = job;
    renderSession();
    if (accepted.length > 0 || jobChanged) {
      renderLogs(jobChanged ? state.logs : accepted, jobChanged);
    }
    updateActionCopy();
  }

  function handleJobFinished(job) {
    const signature = `${job.id}:${job.status}`;
    if (state.finishedNotified === signature) return;
    state.finishedNotified = signature;
    state.activeJobId = null;
    refreshSettings();
    if (job.status === "completed") {
      showToast("Download complete.", "success", 4200);
    } else if (job.status === "failed") {
      const err = job.error || {};
      showToast(`${err.title || "Download failed"}: ${err.message || job.message || ""}`, "error", 6800);
    }
  }

  // ── Session panel rendering ──────────────────────────────────────────────

  function renderSession() {
    if (state.batch.active) {
      renderBatchSession();
      return;
    }
    const job = state.job;
    if (!job) {
      el.sessionPanel.dataset.state = "idle";
      el.statePill.dataset.state = "idle";
      el.statePillText.textContent = "Idle";
      el.sessionEmpty.hidden = false;
      el.sessionBody.hidden = true;
      el.jobStages.replaceChildren();
      state.stageSig = "";
      state.tracksSig = "";
      return;
    }

    el.sessionEmpty.hidden = true;
    el.sessionBody.hidden = false;
    el.sessionPanel.dataset.state = job.status;

    // State pill
    const pillState = job.status === "running" || job.status === "queued" ? job.status : job.status;
    el.statePill.dataset.state = pillState;
    let pillText = "Idle";
    if (job.status === "queued") pillText = "Starting";
    else if (job.status === "running") pillText = job.cancel_requested ? "Canceling" : "Downloading";
    else if (job.status === "completed") pillText = "Complete";
    else if (job.status === "failed") pillText = "Failed";
    else if (job.status === "canceled") pillText = "Canceled";
    el.statePillText.textContent = pillText;

    // Heading
    el.jobSource.textContent = jobSourceLine(job);
    el.jobTitle.textContent = job.title || "Preparing download";
    el.jobTitle.title = job.title || "";
    el.jobDetail.textContent = job.creator || "";
    el.jobDetail.hidden = !job.creator;

    renderStages(job);
    renderProgress(job);
    renderTracks(job);
    renderJobError(job);
    renderActions(job);

    // Screen-reader announcements: stage changes for single items, track
    // changes for collections, and terminal states. Never every percent tick.
    const many = Math.max(Number(job.total_items) || 1, Array.isArray(job.items) ? job.items.length : 1) > 1;
    const srKey = [job.id, job.status, job.stage, many ? job.current_item : "", job.error ? job.error.title : ""].join("|");
    let srText = `${job.title || "Download"}: ${job.message || ""}`;
    if (job.status === "completed") {
      srText = `Download complete. ${job.title || ""}`;
    } else if (job.status === "failed" && job.error) {
      srText = `Download failed. ${job.error.title}. ${job.error.message} ${job.error.hint || ""}`;
    } else if (job.status === "canceled") {
      srText = `Download canceled. ${job.detail || ""}`;
    }
    announce(srText, srKey);
  }

  function jobSourceLine(job) {
    const parts = [job.source_label || "Web"];
    const total = Math.max(Number(job.total_items) || 1, Array.isArray(job.items) ? job.items.length : 1);
    if (job.mode === "audio") {
      parts.push(AUDIO_SHORT[job.format] || String(job.format || "audio").toUpperCase());
      parts.push(total > 1 ? `${formatCount(total)} tracks` : "Audio");
    } else {
      parts.push("MP4");
      parts.push(qualityLabel(job.quality));
      parts.push(total > 1 ? "Playlist" : "Video");
    }
    return parts.join(" · ");
  }

  function effectiveStageIndex(job, stages) {
    const found = stages.findIndex((stage) => stage.key === job.stage);
    if (found >= 0) return found;
    return stages.length - 1;
  }

  function stageVisualState(job, index, stages, currentIndex) {
    if (job.status === "completed") return STAGE_STATES.done;
    if (index < currentIndex) return STAGE_STATES.done;
    if (index === currentIndex) {
      if (job.status === "failed") return STAGE_STATES.error;
      if (job.status === "canceled") return STAGE_STATES.canceled;
      return STAGE_STATES.active;
    }
    return STAGE_STATES.todo;
  }

  function renderStages(job) {
    const stages = Array.isArray(job.stages) ? job.stages : [];
    if (!stages.length) {
      el.jobStages.replaceChildren();
      state.stageSig = "";
      return;
    }
    const signature = JSON.stringify([stages.map((stage) => [stage.key, stage.label]), job.stage, job.status]);
    if (signature === state.stageSig) return;
    state.stageSig = signature;

    const currentIndex = effectiveStageIndex(job, stages);
    el.jobStages.replaceChildren();
    stages.forEach((stage, index) => {
      const visual = stageVisualState(job, index, stages, currentIndex);
      const li = document.createElement("li");
      li.className = "stage";
      li.dataset.state = visual;
      if (visual === STAGE_STATES.active || visual === STAGE_STATES.error) {
        li.setAttribute("aria-current", "step");
      }
      const dot = document.createElement("span");
      dot.className = "stage-dot";
      if (visual === STAGE_STATES.done) {
        dot.appendChild(icon("check"));
      } else if (visual === STAGE_STATES.active) {
        const spin = document.createElement("span");
        spin.className = "stage-spin";
        spin.setAttribute("aria-hidden", "true");
        dot.appendChild(spin);
      } else if (visual === STAGE_STATES.error) {
        dot.appendChild(icon("x"));
      } else {
        dot.textContent = String(index + 1);
      }
      const label = document.createElement("span");
      label.className = "stage-label";
      label.textContent = stage.label || stage.key;
      li.append(dot, label);
      el.jobStages.appendChild(li);
    });
  }

  function renderProgress(job) {
    const active = isActiveStatus(job.status);
    const percent = job.status === "completed" ? 100 : clamp(Math.round(Number(job.progress) || 0), 0, 100);
    const indeterminate = !!(job.indeterminate && active);

    el.jobPercent.textContent = `${percent}%`;
    el.jobMessage.textContent = job.message || (job.status === "queued" ? "Starting download" : "");
    el.jobProgressDetail.textContent = job.detail || "";
    el.jobProgressDetail.hidden = !job.detail;

    el.progressTrack.dataset.state = job.status;
    el.progressTrack.dataset.indeterminate = indeterminate ? "true" : "false";
    el.progressTrack.setAttribute("aria-valuenow", String(percent));
    el.progressTrack.setAttribute("aria-valuetext", `${percent}% — ${job.message || "Download progress"}`);
    el.progressFill.style.width = `${percent}%`;

    const hasStats = active && (job.bytes_downloaded !== null && job.bytes_downloaded !== undefined
      || job.bytes_total !== null && job.bytes_total !== undefined
      || job.speed !== null && job.speed !== undefined);
    el.transferStats.hidden = !hasStats;
    if (hasStats) {
      const downloaded = job.bytes_downloaded;
      const total = job.bytes_total;
      if (downloaded !== null && downloaded !== undefined && total !== null && total !== undefined) {
        el.statBytes.textContent = `${formatBytes(downloaded)} / ${formatBytes(total)}`;
      } else if (downloaded !== null && downloaded !== undefined) {
        el.statBytes.textContent = formatBytes(downloaded);
      } else if (total !== null && total !== undefined) {
        el.statBytes.textContent = `0 B / ${formatBytes(total)}`;
      } else {
        el.statBytes.textContent = "—";
      }
      el.statSpeed.textContent = formatSpeed(job.speed);
      el.statEta.textContent = formatEta(job.eta);
    }
  }

  function renderTracks(job) {
    const items = Array.isArray(job.items) ? job.items : [];
    const total = Math.max(Number(job.total_items) || 1, items.length);
    if (total <= 1) {
      el.jobTracks.hidden = true;
      el.jobTrackList.replaceChildren();
      state.tracksSig = "";
      return;
    }
    el.jobTracks.hidden = false;

    const doneCount = items.filter((item) => item.status === "done" || item.status === "skipped").length;
    if (job.status === "completed") {
      el.tracksCount.textContent = `${formatCount(total)} saved`;
    } else if (isActiveStatus(job.status)) {
      const current = clamp((Number(job.current_item) || 0) + 1, 1, total);
      el.tracksCount.textContent = `${formatCount(current)} of ${formatCount(total)}`;
    } else {
      el.tracksCount.textContent = `${formatCount(doneCount)} of ${formatCount(total)} saved`;
    }

    // For very long playlists, keep the DOM light and follow the active track.
    let start = 0;
    let end = items.length;
    if (items.length > 30) {
      const currentIndex = clamp(Number(job.current_item) || 0, 0, Math.max(0, items.length - 1));
      start = clamp(currentIndex - 4, 0, Math.max(0, items.length - 14));
      end = Math.min(items.length, start + 14);
    }

    const visible = items.slice(start, end);
    const signature = JSON.stringify([
      total, start, end, job.status, Math.round(Number(job.current_item) || 0),
      visible.map((item) => [
        item.index, item.title, item.subtitle, item.status, item.status_label,
        Math.round(Number(item.progress) || 0), Math.round(Number(item.duration) || 0)
      ])
    ]);
    if (signature === state.tracksSig) return;
    state.tracksSig = signature;

    const fragment = document.createDocumentFragment();

    if (start > 0) {
      const more = document.createElement("li");
      more.className = "job-track-more";
      more.textContent = `… ${formatCount(start)} earlier tracks — see the activity log for details.`;
      fragment.appendChild(more);
    }

    for (const item of visible) {
      const li = document.createElement("li");
      li.className = "job-track";
      li.dataset.status = item.status || "pending";

      const badge = document.createElement("span");
      badge.className = "track-state";
      badge.setAttribute("aria-hidden", "true");
      if (item.status === "done" || item.status === "skipped") {
        badge.appendChild(icon("check"));
      } else if (item.status === "error") {
        badge.appendChild(icon("x"));
      } else if (item.status === "canceled") {
        badge.appendChild(icon("x"));
      } else if (item.status === "downloading" || item.status === "decoding" || item.status === "finishing" || item.status === "matching") {
        const spin = document.createElement("span");
        spin.className = "track-state-spin";
        badge.appendChild(spin);
      } else {
        badge.textContent = String((Number(item.index) || 0) + 1);
      }

      const main = document.createElement("div");
      main.className = "job-track-main";
      const title = document.createElement("div");
      title.className = "track-title";
      title.textContent = item.title || `Track ${(Number(item.index) || 0) + 1}`;
      title.title = title.textContent;
      const sub = document.createElement("div");
      sub.className = "track-sub";
      const stateText = document.createElement("span");
      stateText.className = "track-state-text";
      stateText.textContent = item.subtitle ? `${item.subtitle} · ${item.status_label || "Waiting"}` : (item.status_label || "Waiting");
      sub.appendChild(stateText);

      const progressValue = clamp(Number(item.progress) || 0, 0, 100);
      const isItemActive = item.status === "downloading" || item.status === "decoding" || item.status === "finishing" || item.status === "matching";
      if (isItemActive) {
        const mini = document.createElement("span");
        mini.className = "track-mini";
        const fill = document.createElement("span");
        fill.className = "track-mini-fill";
        fill.style.width = `${progressValue}%`;
        mini.appendChild(fill);
        sub.appendChild(mini);
      }
      main.append(title, sub);

      const percent = document.createElement("span");
      percent.className = "track-percent";
      if (item.status === "done" || item.status === "skipped") percent.textContent = "100%";
      else if (item.status === "pending") percent.textContent = "—";
      else percent.textContent = `${Math.round(progressValue)}%`;

      li.append(badge, main, percent);
      fragment.appendChild(li);
    }

    if (end < items.length) {
      const more = document.createElement("li");
      more.className = "job-track-more";
      more.textContent = `… ${formatCount(items.length - end)} more tracks queued.`;
      fragment.appendChild(more);
    } else if (end < total) {
      const more = document.createElement("li");
      more.className = "job-track-more";
      more.textContent = `… ${formatCount(total - end)} more tracks to go.`;
      fragment.appendChild(more);
    }

    el.jobTrackList.replaceChildren(fragment);
  }

  function renderJobError(job) {
    if (!job.error || job.status !== "failed") {
      el.jobError.hidden = true;
      return;
    }
    el.jobErrorTitle.textContent = job.error.title || "The download didn't finish";
    el.jobErrorMessage.textContent = job.error.message || "";
    el.jobErrorHint.textContent = job.error.hint || "";
    el.jobErrorHint.hidden = !job.error.hint;
    el.jobErrorRaw.textContent = job.error.detail || "";
    el.jobErrorDetail.hidden = !job.error.detail;
    el.jobErrorDetail.open = false;
    el.jobError.hidden = false;
  }

  function renderActions(job) {
    const active = isActiveStatus(job.status);
    const failed = job.status === "failed";
    const canceled = job.status === "canceled";
    const completed = job.status === "completed";
    const hasFiles = Array.isArray(job.files) && job.files.length > 0;
    let anyVisible = false;

    // Cancel
    el.cancelBtn.hidden = !active;
    if (active) {
      anyVisible = true;
      const canceling = !!job.cancel_requested;
      el.cancelBtn.disabled = canceling;
      el.cancelBtn.classList.toggle("is-busy", canceling);
      const label = el.cancelBtn.querySelector(".btn-label");
      if (label) label.textContent = canceling ? "Canceling…" : "Cancel download";
    }

    // Open folder — keep it out of the way while the download is still running,
    // so Cancel remains the only primary action during active work.
    const showFolder = !active && (completed || hasFiles);
    el.openFolderBtn.hidden = !showFolder;
    if (showFolder) anyVisible = true;

    // Retry / dismiss
    const showRetry = failed || canceled;
    el.retryBtn.hidden = !showRetry;
    if (showRetry) {
      anyVisible = true;
      el.retryBtn.disabled = state.retrying;
      el.retryBtn.classList.toggle("is-busy", state.retrying);
      const label = el.retryBtn.querySelector("span");
      if (label) label.textContent = state.retrying ? "Starting…" : "Try again";
    }
    el.dismissBtn.hidden = !showRetry;
    if (showRetry) anyVisible = true;

    el.jobActions.hidden = !anyVisible;
  }

  // ── Activity log ─────────────────────────────────────────────────────────

  function buildLogText(job, logs) {
    const lines = [
      "BoingBoing Downloader log",
      `Job: ${job.title || "Untitled"}`,
      `URL: ${job.url || ""}`,
      `Status: ${job.status || ""}`,
      `Output folder: ${job.output_dir || ""}`,
    ];
    if (job.error) {
      lines.push(`Error: ${job.error.title || ""}`);
      if (job.error.message) lines.push(`Message: ${job.error.message}`);
      if (job.error.hint) lines.push(`Hint: ${job.error.hint}`);
      if (job.error.detail) lines.push(`Detail: ${job.error.detail}`);
    }
    const files = Array.isArray(job.files) ? job.files : [];
    if (files.length) {
      lines.push("Files:");
      for (const file of files) lines.push(`  ${file}`);
    }
    lines.push("", "Log:");
    for (const entry of logs || []) {
      lines.push(`[${formatClock(entry.time)}] ${String(entry.level || "info").toUpperCase()} ${entry.message || ""}`);
    }
    return lines.join("\n") + "\n";
  }

  async function copyText(text) {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch (_err) {
        // Fall back to the legacy selection copy below.
      }
    }
    try {
      const area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      const ok = document.execCommand("copy");
      area.remove();
      return ok;
    } catch (_err) {
      return false;
    }
  }

  async function copySingleLog() {
    if (!state.job) return;
    const ok = await copyText(buildLogText(state.job, state.logs));
    if (ok) showToast("Log copied.", "success", 2600);
    else showToast("Couldn't copy the log. Use Save to file instead.", "error", 5200);
  }

  async function saveLogFor(jobId, button) {
    if (!jobId) return;
    const original = button ? button.textContent : "";
    if (button) {
      button.disabled = true;
      button.textContent = "Saving…";
    }
    try {
      const res = await api(`/api/jobs/${encodeURIComponent(jobId)}/log`, { method: "POST", body: {} });
      showToast(`Log saved: ${res.path}`, "success", 7000);
    } catch (err) {
      const payload = payloadFromError(err);
      showToast(`${payload.title}: ${payload.message}`, "error", 6500);
    } finally {
      if (button) {
        button.disabled = false;
        button.textContent = original || "Save to file";
      }
    }
  }

  async function saveSingleLog() {
    if (!state.job) return;
    await saveLogFor(state.job.id, el.saveLogBtn);
  }

  async function copyBatchLog(entryId) {
    const entry = state.batch.jobs.get(entryId);
    if (!entry || !entry.job) return;
    const ok = await copyText(buildLogText(entry.job, entry.logs));
    if (ok) showToast("Log copied.", "success", 2600);
    else showToast("Couldn't copy the log. Use Save to file instead.", "error", 5200);
  }

  async function saveBatchLog(entryId, button) {
    await saveLogFor(entryId, button);
  }

  function appendLogEntry(entry) {
    const li = document.createElement("li");
    li.className = "log-line";
    li.dataset.level = entry.level || "info";
    const time = document.createElement("span");
    time.className = "log-time";
    time.textContent = formatClock(entry.time);
    const level = document.createElement("span");
    level.className = "log-level";
    level.textContent = LOG_LEVEL_LABELS[entry.level] || "Info";
    const message = document.createElement("span");
    message.className = "log-message";
    message.textContent = entry.message || "";
    li.append(time, level, message);
    return li;
  }

  function renderLogs(entries, reset) {
    const container = el.logLines;
    if (reset) container.replaceChildren();
    const nearBottom = container.scrollHeight - container.scrollTop - container.clientHeight < 30;
    let appended = false;
    for (const entry of entries) {
      container.appendChild(appendLogEntry(entry));
      appended = true;
    }
    if (appended && (reset || nearBottom) && el.logDetails.open) {
      container.scrollTop = container.scrollHeight;
    }
  }

  // ── Job actions ──────────────────────────────────────────────────────────

  async function revealFolder(payload) {
    try {
      await api("/api/reveal", { method: "POST", body: payload });
    } catch (err) {
      const p = payloadFromError(err);
      showToast(`${p.title}: ${p.message}${p.hint ? " " + p.hint : ""}`, "error", 6500);
    }
  }

  function revealCurrentJobFolder() {
    const job = state.job;
    if (!job) return;
    const filePath = Array.isArray(job.files) && job.files.length ? job.files[0] : null;
    revealFolder({ file_path: filePath, folder: job.output_dir });
  }

  function revealHeaderFolder() {
    const folder = state.settings.output_dir || el.destinationInput.value.trim();
    if (!folder) {
      showToast("No destination folder is set yet.", "info");
      return;
    }
    revealFolder({ folder });
  }

  async function handleHeaderChangeFolder() {
    if (state.headerChanging || el.headerChangeFolder.disabled) return;
    hideDownloadError();
    if (state.batch.active) hideBatchError();
    else hideDestError();
    state.headerChanging = true;
    el.headerChangeFolder.disabled = true;
    el.headerChangeFolder.classList.add("is-busy");
    const label = el.headerChangeFolder.querySelector(".btn-label");
    if (label) label.textContent = "Choosing…";
    try {
      const res = await api("/api/pick-folder", {
        method: "POST",
        body: { initial: state.batch.active ? (state.batch.outputDir || state.settings.output_dir) : state.settings.output_dir }
      });
      if (res.path) {
        if (state.destinationPrompt) closeDestinationPrompt();
        await commitDefaultDestination(res.path, "header", true);
      }
    } catch (err) {
      const payload = payloadFromError(err);
      if (state.batch.active) showBatchError(payload);
      else showDestError(payload);
      showToast(`${payload.title}: ${payload.hint || payload.message}`, "error", 6500);
    } finally {
      state.headerChanging = false;
      el.headerChangeFolder.disabled = !!(state.batch.active && batchIsLocked());
      el.headerChangeFolder.classList.remove("is-busy");
      if (label) label.textContent = "Change folder";
    }
  }

  async function handleCancel() {
    const job = state.job;
    if (!job || !isActiveStatus(job.status) || job.cancel_requested) return;
    el.cancelBtn.disabled = true;
    el.cancelBtn.classList.add("is-busy");
    const label = el.cancelBtn.querySelector(".btn-label");
    if (label) label.textContent = "Canceling…";
    try {
      const res = await api(`/api/jobs/${encodeURIComponent(job.id)}/cancel`, { method: "POST", body: {} });
      if (state.job && state.job.id === job.id) {
        state.job = Object.assign({}, state.job, res.job, { cancel_requested: true });
        // Polling will deliver the final canceled state; render the request now.
        renderSession();
        updateActionCopy();
      }
    } catch (err) {
      const p = payloadFromError(err);
      showToast(`${p.title}: ${p.message}`, "error", 6000);
      renderSession();
    }
  }

  async function handleRetry() {
    const job = state.job;
    if (!job || state.retrying || isActiveStatus(job.status)) return;
    state.retrying = true;
    hideDownloadError();
    renderActions(job);
    try {
      const body = {
        url: job.url,
        mode: job.mode === "audio" ? "audio" : "video",
        format: job.mode === "audio" ? job.format : "mp4",
        quality: job.mode === "video" ? (job.quality || "Best") : "Best",
        output_dir: job.output_dir
      };
      const res = await api("/api/jobs", { method: "POST", body });
      state.retrying = false;
      beginJobSnapshot(res);
    } catch (err) {
      state.retrying = false;
      const p = payloadFromError(err);
      if (state.info) showDownloadError(p);
      showToast(`${p.title}: ${p.message}`, "error", 6500);
      if (state.job) renderSession();
    } finally {
      state.retrying = false;
      if (state.job) renderActions(state.job);
    }
  }

  function handleDismiss() {
    if (!state.job || isActiveStatus(state.job.status)) return;
    stopPolling();
    state.job = null;
    state.logs = [];
    state.logSeq = 0;
    state.activeJobId = null;
    state.logsJobId = null;
    state.stageSig = "";
    state.tracksSig = "";
    renderLogs([], true);
    renderSession();
    updateActionCopy();
    announce("Download dismissed.", "dismissed:" + Date.now());
  }

  async function handleClearHistory() {
    if (el.clearHistoryBtn.disabled) return;
    el.clearHistoryBtn.disabled = true;
    try {
      await api("/api/clear-history", { method: "POST", body: {} });
      state.settings.recent = [];
      renderHistory([]);
      showToast("Recent downloads cleared.", "success", 2600);
    } catch (err) {
      const p = payloadFromError(err);
      showToast(`${p.title}: ${p.message}`, "error", 6000);
    } finally {
      el.clearHistoryBtn.disabled = false;
    }
  }

  // ── Batch mode: slots and controls ───────────────────────────────────────

  function setLinkMenuOpen(open) {
    el.linkMoreMenu.hidden = !open;
    el.linkPlusBtn.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) el.batchStartBtn.focus();
  }

  function nextBatchSlotId() {
    state.batch.slotSeq += 1;
    return `s${state.batch.slotSeq}`;
  }

  function validAudioFormat(value) {
    return AUDIO_FORMATS.some((item) => item.value === value) ? value : "mp3";
  }

  function validQuality(value) {
    return QUALITY_OPTIONS.some((item) => item.value === value) ? value : "Best";
  }

  function makeBatchSlot(overrides) {
    const opts = overrides || {};
    const info = opts.info || null;
    let mode = opts.mode === "audio" || opts.mode === "video" ? opts.mode : state.prefMode;
    if (info && info.source === "spotify") mode = "audio";
    let format = opts.format ? validAudioFormat(opts.format) : validAudioFormat(state.prefFormat);
    let quality = opts.quality ? validQuality(opts.quality) : validQuality(state.prefQuality);
    if (!AUDIO_FORMATS.some((item) => item.value === format)) format = "mp3";
    if (!QUALITY_OPTIONS.some((item) => item.value === quality)) quality = "Best";
    return {
      id: nextBatchSlotId(),
      inputValue: typeof opts.inputValue === "string" ? opts.inputValue : (info && info.url ? info.url : ""),
      info,
      mode,
      format,
      quality,
      inspecting: false,
      inspectSeq: 0,
      inspectController: null,
      error: null,
      jobId: opts.jobId || null,
      el: null,
      inputEl: null,
      pasteBtn: null,
      inspectBtn: null,
      inspectLabel: null,
      removeBtn: null,
      bodyEl: null,
      statusEl: null,
      wasLocked: null
    };
  }

  function slotIsNonEmpty(slot) {
    return !!(slot && (slot.info || String(slot.inputValue || "").trim()));
  }

  function hasActiveBatchJobs() {
    for (const entry of state.batch.jobs.values()) {
      if (!entry.job || isActiveStatus(entry.job.status)) return true;
    }
    return false;
  }

  function hasPendingBatchRetry() {
    for (const entry of state.batch.jobs.values()) {
      if (entry.retrying) return true;
    }
    return false;
  }

  function batchIsLocked() {
    return !!(state.batch.submitting || hasActiveBatchJobs() || hasPendingBatchRetry());
  }

  function applyBatchVisibility(inBatch) {
    if (inBatch) {
      el.linkForm.hidden = true;
      el.linkAlert.hidden = true;
      el.previewCard.hidden = true;
      el.batchPanel.hidden = false;
    } else {
      el.batchPanel.hidden = true;
      el.linkForm.hidden = false;
      el.previewCard.hidden = false;
    }
  }

  function showBatchError(payload) {
    el.batchErrorTitle.textContent = payload.title || "The batch couldn't start";
    el.batchErrorMessage.textContent = payload.message || "";
    el.batchErrorHint.textContent = payload.hint || "";
    el.batchErrorHint.hidden = !payload.hint;
    el.batchError.hidden = false;
  }

  function hideBatchError() {
    el.batchError.hidden = true;
  }

  function enterBatchMode() {
    if (state.batch.active) return;
    setLinkMenuOpen(false);
    const singleActive = !!(state.job && isActiveStatus(state.job.status));
    if (singleActive || state.downloadSubmitting || state.retrying) {
      showToast("A download is already running. Cancel it or wait for it to finish before starting a batch.", "info", 5200);
      return;
    }
    if (state.inspecting) cancelInspect();
    hideLinkAlert();

    stopAllBatchPolling();
    state.batch.jobs.clear();
    state.batch.slots = [];
    state.batch.submitting = false;
    state.batch.browseBusy = false;
    state.batch.active = true;
    if (state.destinationPrompt) closeDestinationPrompt();
    state.batch.outputDir = state.settings.output_dir;
    updateBatchDestinationDisplay();
    el.batchJobs.replaceChildren();
    el.batchJobs.hidden = true;
    hideBatchError();
    el.batchResumeNote.hidden = true;

    const firstInfo = state.info;
    const rawValue = el.urlInput.value.trim();
    const first = makeBatchSlot({
      inputValue: firstInfo ? (firstInfo.url || rawValue) : rawValue,
      info: firstInfo,
      mode: firstInfo && firstInfo.source === "spotify" ? "audio" : (firstInfo ? state.mode : state.prefMode),
      format: state.format,
      quality: state.quality
    });
    const second = makeBatchSlot({});
    state.batch.slots.push(first, second);

    applyBatchVisibility(true);
    renderBatchSlots();
    refreshBatchControls();
    renderSession();
    const focusSlot = slotIsNonEmpty(first) ? second : first;
    if (focusSlot.inputEl) focusSlot.inputEl.focus();
  }

  function exitBatchMode() {
    if (!state.batch.active || batchIsLocked()) return;
    for (const slot of state.batch.slots) cancelSlotInspect(slot);
    stopAllBatchPolling();
    state.batch.active = false;
    if (state.destinationPrompt) closeDestinationPrompt();
    state.batch.outputDir = "";
    state.batch.slots = [];
    state.batch.jobs.clear();
    state.batch.submitting = false;
    state.batch.browseBusy = false;
    el.batchSlots.replaceChildren();
    el.batchJobs.replaceChildren();
    el.batchJobs.hidden = true;
    hideBatchError();
    el.batchResumeNote.hidden = true;
    applyBatchVisibility(false);
    renderPreview(state.info ? "loaded" : "empty");
    updateActionCopy();
    renderSession();
    el.urlInput.focus();
  }

  function cancelSlotInspect(slot) {
    if (slot.inspectController) {
      try { slot.inspectController.abort(); } catch (_err) { /* noop */ }
      slot.inspectController = null;
    }
    slot.inspectSeq += 1;
    slot.inspecting = false;
  }

  function batchSlotStatus(slot) {
    if (state.batch.submitting && slotIsNonEmpty(slot)) {
      return { kind: "queued", text: "Starting…" };
    }
    if (!slot.jobId) return null;
    const entry = state.batch.jobs.get(slot.jobId);
    const job = entry && entry.job;
    if (!job) return { kind: "queued", text: "Queued" };
    if (job.status === "queued") return { kind: "queued", text: "Queued" };
    if (job.status === "running") {
      if (job.cancel_requested) return { kind: "running", text: "Canceling" };
      const percent = clamp(Math.round(Number(job.progress) || 0), 0, 100);
      return { kind: "running", text: `${percent}%` };
    }
    if (job.status === "completed") return { kind: "completed", text: "Complete" };
    if (job.status === "failed") return { kind: "failed", text: "Failed" };
    if (job.status === "canceled") return { kind: "canceled", text: "Canceled" };
    return null;
  }

  function syncSlotChrome(slot) {
    const article = slot.el;
    if (!article) return;
    const locked = batchIsLocked();
    if (slot.wasLocked !== locked) {
      slot.wasLocked = locked;
      if (slot.bodyEl) renderSlotBody(slot);
    }
    const inspecting = !!slot.inspecting;
    article.dataset.locked = locked ? "true" : "false";
    article.dataset.state = inspecting ? "loading" : (slot.error ? "error" : (slot.info ? "loaded" : "empty"));
    if (slot.inputEl) slot.inputEl.disabled = locked;
    if (slot.pasteBtn) slot.pasteBtn.disabled = locked || inspecting;
    if (slot.inspectBtn) {
      slot.inspectBtn.disabled = locked || inspecting;
      slot.inspectBtn.classList.toggle("is-busy", inspecting);
    }
    if (slot.inspectLabel) slot.inspectLabel.textContent = inspecting ? "Reading…" : "Inspect";
    if (slot.removeBtn) slot.removeBtn.disabled = locked;
    if (slot.statusEl) {
      const status = batchSlotStatus(slot);
      slot.statusEl.hidden = !status;
      slot.statusEl.textContent = status ? status.text : "";
      if (status) slot.statusEl.dataset.status = status.kind;
      else slot.statusEl.removeAttribute("data-status");
    }
  }

  function refreshBatchControls() {
    if (!state.batch.active) return;
    const slots = state.batch.slots;
    const locked = batchIsLocked();
    const submitting = !!state.batch.submitting;
    const activeJobs = hasActiveBatchJobs();
    const anyInspecting = slots.some((slot) => slot.inspecting);
    const nonEmpty = slots.filter(slotIsNonEmpty).length;

    el.batchCount.textContent = `${slots.length} of ${MAX_BATCH_SLOTS} links`;
    el.batchAddBtn.disabled = locked || slots.length >= MAX_BATCH_SLOTS;
    el.batchAddLabel.textContent = slots.length >= MAX_BATCH_SLOTS ? `${MAX_BATCH_SLOTS} of ${MAX_BATCH_SLOTS}` : "Add link";
    el.batchExitBtn.disabled = locked;
    el.batchExitBtn.title = locked ? "Wait for downloads to finish or cancel them before leaving batch mode." : "";
    el.batchBrowseBtn.disabled = locked || state.batch.browseBusy;
    el.resetSettingsBtn.disabled = locked || state.settingsResetting;
    el.headerChangeFolder.disabled = locked || state.headerChanging;

    el.batchDownloadBtn.disabled = locked || anyInspecting || nonEmpty === 0;
    el.batchDownloadBtn.classList.toggle("is-busy", submitting);
    let label = nonEmpty > 0 ? `Download all (${nonEmpty})` : "Download all";
    if (submitting) label = "Starting…";
    else if (activeJobs) label = "Downloading…";
    el.batchDownloadBtnLabel.textContent = label;
    el.batchDownloadBtn.setAttribute("aria-label", label);

    for (const slot of slots) syncSlotChrome(slot);
  }

  function buildBatchSlot(slot, index) {
    const locked = batchIsLocked();
    const article = document.createElement("article");
    article.className = "batch-slot";
    article.dataset.slotId = slot.id;

    const head = document.createElement("header");
    head.className = "batch-slot-head";
    const label = document.createElement("span");
    label.className = "slot-label";
    label.id = `slot-label-${slot.id}`;
    label.textContent = `Link ${index + 1}`;
    const headRight = document.createElement("div");
    headRight.className = "slot-head-right";
    const status = document.createElement("span");
    status.className = "slot-status";
    status.hidden = true;
    headRight.appendChild(status);
    if (index > 0) {
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "icon-btn slot-remove-btn";
      remove.title = `Remove link ${index + 1}`;
      remove.setAttribute("aria-label", `Remove link ${index + 1}`);
      remove.appendChild(icon("minus"));
      remove.addEventListener("click", () => removeBatchSlot(slot.id));
      slot.removeBtn = remove;
      headRight.appendChild(remove);
    } else {
      slot.removeBtn = null;
    }
    head.append(label, headRight);

    const row = document.createElement("div");
    row.className = "link-row slot-row";
    const field = document.createElement("div");
    field.className = "url-field";
    const urlIcon = icon("link", "icon url-icon");
    const input = document.createElement("input");
    input.type = "url";
    input.id = `slot-url-${slot.id}`;
    input.inputMode = "url";
    input.autocomplete = "off";
    input.autocapitalize = "off";
    input.spellcheck = false;
    input.placeholder = "Paste a link";
    input.value = slot.inputValue;
    input.setAttribute("aria-labelledby", label.id);
    input.addEventListener("input", () => onSlotInput(slot, input));
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        inspectBatchSlot(slot);
      }
    });
    const paste = document.createElement("button");
    paste.type = "button";
    paste.className = "icon-btn slot-paste-btn";
    paste.title = "Paste from clipboard";
    paste.setAttribute("aria-label", `Paste link ${index + 1}`);
    paste.appendChild(icon("clipboard"));
    paste.addEventListener("click", () => handleSlotPaste(slot));
    field.append(urlIcon, input, paste);

    const inspect = document.createElement("button");
    inspect.type = "button";
    inspect.className = "btn btn-primary btn-inspect slot-inspect-btn";
    inspect.setAttribute("aria-label", `Inspect link ${index + 1}`);
    const inspectLabel = document.createElement("span");
    inspectLabel.className = "btn-label";
    inspectLabel.textContent = "Inspect";
    inspect.append(inspectLabel, icon("arrow-right"));
    inspect.addEventListener("click", () => inspectBatchSlot(slot));
    row.append(field, inspect);

    const body = document.createElement("div");
    body.className = "slot-body";

    article.append(head, row, body);
    slot.el = article;
    slot.inputEl = input;
    slot.pasteBtn = paste;
    slot.inspectBtn = inspect;
    slot.inspectLabel = inspectLabel;
    slot.bodyEl = body;
    slot.statusEl = status;
    slot.wasLocked = locked;
    syncSlotChrome(slot);
    renderSlotBody(slot);
    return article;
  }

  function renderBatchSlots() {
    el.batchSlots.replaceChildren();
    state.batch.slots.forEach((slot, index) => {
      el.batchSlots.appendChild(buildBatchSlot(slot, index));
    });
  }

  function renderSlotBody(slot) {
    const body = slot.bodyEl;
    if (!body) return;
    body.replaceChildren();
    if (slot.inputEl) {
      if (slot.error) slot.inputEl.setAttribute("aria-invalid", "true");
      else slot.inputEl.removeAttribute("aria-invalid");
    }
    body.setAttribute("aria-busy", slot.inspecting ? "true" : "false");
    const index = state.batch.slots.indexOf(slot) + 1;

    if (slot.inspecting) {
      const loading = document.createElement("p");
      loading.className = "slot-loading";
      const spinner = document.createElement("span");
      spinner.className = "spinner";
      spinner.setAttribute("aria-hidden", "true");
      const text = document.createElement("span");
      text.textContent = sourceGuessForLoading(slot.inputValue);
      loading.append(spinner, text);
      body.appendChild(loading);
      return;
    }

    if (slot.error) {
      const alert = document.createElement("div");
      alert.className = "slot-alert";
      alert.setAttribute("role", "alert");
      alert.appendChild(icon("alert", "icon slot-alert-icon"));
      const textWrap = document.createElement("div");
      textWrap.className = "slot-alert-body";
      const title = document.createElement("p");
      title.className = "slot-alert-title";
      title.textContent = slot.error.title || "Something went wrong";
      const message = document.createElement("p");
      message.className = "slot-alert-message";
      message.textContent = slot.error.message || "";
      textWrap.append(title, message);
      if (slot.error.hint) {
        const hint = document.createElement("p");
        hint.className = "slot-alert-hint";
        hint.textContent = slot.error.hint;
        textWrap.appendChild(hint);
      }
      alert.appendChild(textWrap);
      body.appendChild(alert);
      return;
    }

    if (slot.info) {
      renderLoadedSlotBody(slot, slot.info, index, body);
      return;
    }

    const empty = document.createElement("p");
    empty.className = "slot-empty";
    empty.textContent = "No link loaded.";
    body.appendChild(empty);
  }

  function renderLoadedSlotBody(slot, info, index, body) {
    const spotify = info.source === "spotify";
    if (spotify) slot.mode = "audio";
    const locked = batchIsLocked();
    const audioSelected = slot.mode === "audio";

    const loaded = document.createElement("div");
    loaded.className = "slot-loaded";

    const media = document.createElement("div");
    media.className = "slot-media";
    const cover = document.createElement("div");
    cover.className = "cover slot-cover";
    const img = document.createElement("img");
    img.alt = "";
    img.referrerPolicy = "no-referrer";
    img.hidden = true;
    const fallback = document.createElement("div");
    fallback.className = "cover-fallback";
    fallback.setAttribute("aria-hidden", "true");
    const monogram = document.createElement("span");
    monogram.className = "cover-monogram";
    fallback.appendChild(monogram);
    cover.append(img, fallback);
    const titleText = info.title || "Untitled";
    loadThumb(img, fallback, monogram, info.thumbnail_url || "", initialsFromTitle(titleText));

    const infoWrap = document.createElement("div");
    infoWrap.className = "slot-info";
    const badges = document.createElement("div");
    badges.className = "media-badges slot-badges";
    const sourceBadge = document.createElement("span");
    sourceBadge.className = "badge badge-source";
    sourceBadge.textContent = info.source_label || "Web";
    const kindBadge = document.createElement("span");
    kindBadge.className = "badge badge-kind";
    kindBadge.textContent = info.kind_label || kindLabel(info.kind);
    badges.append(sourceBadge, kindBadge);
    if (info.explicit) {
      const explicitBadge = document.createElement("span");
      explicitBadge.className = "badge badge-explicit";
      explicitBadge.textContent = "Explicit";
      badges.appendChild(explicitBadge);
    }
    const title = document.createElement("h3");
    title.className = "slot-title";
    title.textContent = titleText;
    title.title = titleText;
    const creator = document.createElement("p");
    creator.className = "slot-creator";
    const creatorText = info.creator || `${info.source_label || "Web"} ${String(info.kind || "media").toLowerCase()}`;
    creator.textContent = creatorText;
    creator.title = creatorText;

    const meta = document.createElement("dl");
    meta.className = "slot-meta";
    const durationText = formatDuration(info.duration);
    if (durationText) {
      const item = document.createElement("div");
      item.className = "slot-meta-item";
      const dd = document.createElement("dd");
      dd.append(icon("clock"), document.createTextNode(durationText));
      item.appendChild(dd);
      meta.appendChild(item);
    }
    const count = Number(info.item_count) || 1;
    if (count > 1 || spotify) {
      const item = document.createElement("div");
      item.className = "slot-meta-item";
      const dd = document.createElement("dd");
      const unit = spotify ? "track" : "item";
      dd.append(icon("list"), document.createTextNode(`${formatCount(count)} ${unit}${count === 1 ? "" : "s"}`));
      item.appendChild(dd);
      meta.appendChild(item);
    }
    infoWrap.append(badges, title, creator, meta);
    media.append(cover, infoWrap);

    const options = document.createElement("div");
    options.className = "slot-options";
    options.setAttribute("aria-label", `Download options for link ${index}`);

    const modeGroup = document.createElement("div");
    modeGroup.className = "slot-option slot-option-mode";
    const modeLabel = document.createElement("span");
    modeLabel.className = "option-label";
    modeLabel.id = `slot-mode-label-${slot.id}`;
    modeLabel.textContent = "Download as";
    const segmented = document.createElement("div");
    segmented.className = "segmented slot-segmented";
    segmented.setAttribute("role", "radiogroup");
    segmented.setAttribute("aria-labelledby", modeLabel.id);

    const buildModeButton = (modeValue, iconName, text) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "segment";
      button.dataset.mode = modeValue;
      button.dataset.role = `mode-${modeValue}`;
      button.setAttribute("role", "radio");
      const selected = slot.mode === modeValue;
      button.setAttribute("aria-checked", String(selected));
      button.tabIndex = selected ? 0 : -1;
      const videoBlocked = modeValue === "video" && spotify;
      button.disabled = locked || videoBlocked;
      button.title = videoBlocked ? "Spotify links are audio only." : "";
      button.append(icon(iconName), document.createTextNode(text));
      button.addEventListener("click", () => {
        if (button.disabled) return;
        setBatchSlotMode(slot, modeValue, `mode-${modeValue}`);
      });
      return button;
    };
    const audioButton = buildModeButton("audio", "music", "Audio");
    const videoButton = buildModeButton("video", "video", "Video");
    segmented.append(audioButton, videoButton);
    segmented.addEventListener("keydown", (event) => handleSlotModeKeydown(event, slot, [audioButton, videoButton]));
    modeGroup.append(modeLabel, segmented);

    const formatGroup = document.createElement("div");
    formatGroup.className = "slot-option slot-format";
    formatGroup.hidden = !audioSelected;
    const formatLabel = document.createElement("label");
    formatLabel.className = "option-label";
    formatLabel.htmlFor = `slot-format-${slot.id}`;
    formatLabel.textContent = "Audio format";
    const formatWrap = document.createElement("div");
    formatWrap.className = "select-wrap";
    const formatSelect = document.createElement("select");
    formatSelect.id = `slot-format-${slot.id}`;
    formatSelect.dataset.role = "format";
    for (const item of AUDIO_FORMATS) {
      const option = document.createElement("option");
      option.value = item.value;
      option.textContent = item.label;
      formatSelect.appendChild(option);
    }
    formatSelect.value = validAudioFormat(slot.format);
    formatSelect.disabled = locked;
    formatSelect.addEventListener("change", () => {
      slot.format = validAudioFormat(formatSelect.value);
    });
    formatWrap.append(formatSelect, icon("chevron", "icon chevron"));
    formatGroup.append(formatLabel, formatWrap);

    const qualityGroup = document.createElement("div");
    qualityGroup.className = "slot-option slot-quality";
    qualityGroup.hidden = audioSelected;
    const qualityLabel = document.createElement("label");
    qualityLabel.className = "option-label";
    qualityLabel.htmlFor = `slot-quality-${slot.id}`;
    qualityLabel.textContent = "Video quality";
    const qualityWrap = document.createElement("div");
    qualityWrap.className = "select-wrap";
    const qualitySelect = document.createElement("select");
    qualitySelect.id = `slot-quality-${slot.id}`;
    qualitySelect.dataset.role = "quality";
    for (const item of QUALITY_OPTIONS) {
      const option = document.createElement("option");
      option.value = item.value;
      option.textContent = item.label;
      qualitySelect.appendChild(option);
    }
    qualitySelect.value = validQuality(slot.quality);
    qualitySelect.disabled = locked;
    qualitySelect.addEventListener("change", () => {
      slot.quality = validQuality(qualitySelect.value);
    });
    qualityWrap.append(qualitySelect, icon("chevron", "icon chevron"));
    qualityGroup.append(qualityLabel, qualityWrap);

    options.append(modeGroup, formatGroup, qualityGroup);
    loaded.append(media, options);
    if (spotify) {
      const note = document.createElement("p");
      note.className = "option-note slot-mode-note";
      note.textContent = "Spotify links are audio only.";
      loaded.appendChild(note);
    }
    body.appendChild(loaded);
  }

  function handleSlotModeKeydown(event, slot, buttons) {
    const keys = ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"];
    if (!keys.includes(event.key)) return;
    const available = buttons.filter((button) => !button.disabled);
    if (!available.length) return;
    event.preventDefault();
    const currentIndex = available.indexOf(document.activeElement);
    let nextIndex = currentIndex;
    if (event.key === "Home") nextIndex = 0;
    else if (event.key === "End") nextIndex = available.length - 1;
    else if (event.key === "ArrowRight" || event.key === "ArrowDown") nextIndex = (Math.max(currentIndex, 0) + 1) % available.length;
    else if (event.key === "ArrowLeft" || event.key === "ArrowUp") nextIndex = (Math.max(currentIndex, 0) - 1 + available.length) % available.length;
    const target = available[nextIndex];
    setBatchSlotMode(slot, target.dataset.mode, target.dataset.role);
  }

  function setBatchSlotMode(slot, nextMode, focusRole) {
    if (nextMode !== "audio" && nextMode !== "video") return;
    if (!slot.info || batchIsLocked()) return;
    if (slot.info.source === "spotify" && nextMode !== "audio") return;
    if (slot.mode === nextMode) return;
    slot.mode = nextMode;
    renderSlotBody(slot);
    if (focusRole) {
      const target = slot.bodyEl.querySelector(`[data-role="${focusRole}"]`);
      if (target) target.focus();
    }
  }

  function onSlotInput(slot, input) {
    if (batchIsLocked()) return;
    slot.inputValue = input.value;
    const hadState = !!(slot.info || slot.error || slot.inspecting || slot.jobId);
    if (hadState) {
      cancelSlotInspect(slot);
      slot.info = null;
      slot.error = null;
      slot.jobId = null;
      renderSlotBody(slot);
      syncSlotChrome(slot);
    }
    if (!el.batchError.hidden) hideBatchError();
    refreshBatchControls();
  }

  async function handleSlotPaste(slot) {
    if (batchIsLocked() || slot.inspecting) return;
    if (!navigator.clipboard || typeof navigator.clipboard.readText !== "function") {
      showToast("Clipboard access isn't available here. Press Ctrl+V in the link box to paste.", "info", 5200);
      if (slot.inputEl) slot.inputEl.focus();
      return;
    }
    try {
      const text = await navigator.clipboard.readText();
      const cleaned = String(text || "").trim();
      if (!cleaned) {
        showToast("Your clipboard is empty. Copy a link first.", "info");
        if (slot.inputEl) slot.inputEl.focus();
        return;
      }
      if (!state.batch.active || batchIsLocked() || !state.batch.slots.includes(slot)) return;
      cancelSlotInspect(slot);
      slot.info = null;
      slot.error = null;
      slot.jobId = null;
      slot.inputValue = cleaned;
      if (slot.inputEl) slot.inputEl.value = cleaned;
      renderSlotBody(slot);
      syncSlotChrome(slot);
      refreshBatchControls();
      await inspectBatchSlot(slot);
    } catch (_err) {
      showToast("Clipboard access was blocked. Press Ctrl+V in the link box to paste.", "info", 5200);
      if (slot.inputEl) slot.inputEl.focus();
    }
  }

  async function inspectBatchSlot(slot) {
    if (!state.batch.active || batchIsLocked() || !slot || slot.inspecting) return;
    const slotIndex = state.batch.slots.indexOf(slot);
    if (slotIndex < 0) return;
    const index = slotIndex + 1;
    const raw = String(slot.inputValue || "").trim();
    if (!raw) {
      slot.error = {
        title: "Paste a link first",
        message: `There's no link to read for link ${index} yet.`,
        hint: "Copy a Spotify, YouTube or other media link and paste it here."
      };
      renderSlotBody(slot);
      if (slot.inputEl) slot.inputEl.focus();
      return;
    }
    hideBatchError();
    slot.error = null;
    slot.inspecting = true;
    const seq = ++slot.inspectSeq;
    const controller = new AbortController();
    slot.inspectController = controller;
    renderSlotBody(slot);
    syncSlotChrome(slot);
    refreshBatchControls();

    try {
      const res = await api("/api/inspect", { method: "POST", body: { url: raw }, signal: controller.signal });
      if (seq !== slot.inspectSeq) return;
      slot.info = res.info;
      slot.inputValue = res.info.url || raw;
      if (slot.inputEl) slot.inputEl.value = slot.inputValue;
      slot.error = null;
      slot.jobId = null;
      if (slot.info.source === "spotify") slot.mode = "audio";
      slot.format = validAudioFormat(slot.format);
      slot.quality = validQuality(slot.quality);
      slot.inspecting = false;
      slot.inspectController = null;
      renderSlotBody(slot);
      syncSlotChrome(slot);
      announce(`Link ${index} loaded. ${slot.info.title || "Untitled"}`, `batch-link:${slot.id}:${slot.info.url}:${slot.info.title}`);
    } catch (err) {
      if (err && err.name === "AbortError") return;
      if (seq !== slot.inspectSeq) return;
      slot.info = null;
      slot.error = payloadFromError(err);
      slot.jobId = null;
      slot.inspecting = false;
      slot.inspectController = null;
      renderSlotBody(slot);
      syncSlotChrome(slot);
    } finally {
      if (seq === slot.inspectSeq) {
        if (slot.inspecting) {
          slot.inspecting = false;
          slot.inspectController = null;
          renderSlotBody(slot);
          syncSlotChrome(slot);
        }
        refreshBatchControls();
      }
    }
  }

  function addBatchSlot() {
    if (!state.batch.active || batchIsLocked()) return;
    if (state.batch.slots.length >= MAX_BATCH_SLOTS) return;
    hideBatchError();
    const slot = makeBatchSlot({});
    state.batch.slots.push(slot);
    renderBatchSlots();
    refreshBatchControls();
    if (slot.inputEl) slot.inputEl.focus();
    announce(`Link ${state.batch.slots.length} added.`, `batch-add:${slot.id}`);
  }

  function removeBatchSlot(slotId) {
    if (!state.batch.active || batchIsLocked()) return;
    const index = state.batch.slots.findIndex((slot) => slot.id === slotId);
    if (index <= 0) return;
    const [removed] = state.batch.slots.splice(index, 1);
    if (removed) cancelSlotInspect(removed);
    hideBatchError();
    renderBatchSlots();
    refreshBatchControls();
    const target = state.batch.slots[Math.min(index, state.batch.slots.length - 1)];
    if (target && target.inputEl) target.inputEl.focus();
    announce(`Link ${index + 1} removed.`, `batch-remove:${removed ? removed.id : slotId}:${Date.now()}`);
  }

  async function handleBatchBrowse() {
    if (!state.batch.active || state.batch.browseBusy || batchIsLocked()) return;
    hideBatchError();
    state.batch.browseBusy = true;
    const label = el.batchBrowseBtn.querySelector(".btn-label");
    el.batchBrowseBtn.disabled = true;
    el.batchBrowseBtn.classList.add("is-busy");
    if (label) label.textContent = "Choosing…";
    try {
      const res = await api("/api/pick-folder", {
        method: "POST",
        body: { initial: state.batch.outputDir || state.settings.output_dir }
      });
      if (res.path) {
        const outcome = await handleDestinationSelection(res.path, "batch");
        if (outcome === "prompt") el.destinationOnceBtn.focus();
      }
    } catch (err) {
      const payload = payloadFromError(err);
      showToast(`${payload.title}: ${payload.message}${payload.hint ? " " + payload.hint : ""}`, "error", 6500);
    } finally {
      state.batch.browseBusy = false;
      el.batchBrowseBtn.classList.remove("is-busy");
      if (label) label.textContent = "Change folder";
      refreshBatchControls();
    }
  }

  async function handleBatchDownload() {
    if (!state.batch.active || batchIsLocked()) return;
    hideBatchError();
    const prompt = state.destinationPrompt && state.destinationPrompt.scope === "batch" ? state.destinationPrompt : null;
    if (prompt) {
      closeDestinationPrompt();
      applyBatchDestination(prompt.value);
    }
    const slots = state.batch.slots;
    const selected = [];
    for (let index = 0; index < slots.length; index += 1) {
      const slot = slots[index];
      if (!slotIsNonEmpty(slot)) continue;
      if (!slot.info) {
        showBatchError({
          title: `Link ${index + 1} isn't loaded yet`,
          message: `Inspect link ${index + 1} before starting the batch.`,
          hint: "Paste the link, click Inspect on that slot, then try again."
        });
        if (slot.inputEl) slot.inputEl.focus();
        return;
      }
      selected.push({ slot, index });
    }
    if (!selected.length) {
      showBatchError({
        title: "Add a link first",
        message: "Every link slot is empty.",
        hint: "Paste a link into a slot and click Inspect."
      });
      const first = slots.find((slot) => slot.inputEl);
      if (first && first.inputEl) first.inputEl.focus();
      return;
    }
    if (slots.some((slot) => slot.inspecting)) return;

    const items = selected.map(({ slot }) => ({
      url: slot.info.url,
      mode: slot.info.source === "spotify" ? "audio" : (slot.mode === "audio" ? "audio" : "video"),
      format: slot.mode === "audio" ? validAudioFormat(slot.format) : "mp4",
      quality: slot.mode === "video" ? validQuality(slot.quality) : "Best"
    }));
    const outputDir = state.batch.outputDir || state.settings.output_dir || "";

    state.batch.submitting = true;
    refreshBatchControls();
    try {
      const res = await api("/api/jobs/batch", { method: "POST", body: { items, output_dir: outputDir } });
      stopAllBatchPolling();
      state.batch.jobs.clear();
      el.batchJobs.replaceChildren();
      for (const slot of state.batch.slots) slot.jobId = null;
      state.batch.submitting = false;
      const snapshots = Array.isArray(res.jobs) ? res.jobs : [];
      snapshots.forEach((snapshot, index) => {
        const target = selected[index];
        if (!snapshot || !snapshot.job) return;
        if (target) target.slot.jobId = snapshot.job.id;
        adoptBatchSnapshot(snapshot, {
          slotId: target ? target.slot.id : null,
          awaitingSlotInfo: false
        });
      });
      renderBatchSlots();
      refreshBatchControls();
      renderSession();
      if (window.matchMedia("(max-width: 960px)").matches) {
        try {
          el.sessionPanel.scrollIntoView({ behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
        } catch (_err) { /* noop */ }
      }
    } catch (err) {
      state.batch.submitting = false;
      const payload = payloadFromError(err);
      showBatchError(payload);
      refreshBatchControls();
      if (payload.code === "BATCH_LIMIT" || payload.code === "JOB_ACTIVE") refreshSettings();
    }
  }

  // ── Batch mode: job cards and polling ────────────────────────────────────

  function batchInfoFromJob(job) {
    const items = Array.isArray(job.items) ? job.items : [];
    const count = Math.max(Number(job.total_items) || 1, items.length);
    return {
      url: job.url || "",
      title: job.title || "Preparing download",
      creator: job.creator || "",
      source: job.source || "web",
      source_label: job.source_label || "Web",
      kind: job.kind || "video",
      kind_label: kindLabel(job.kind),
      explicit: false,
      duration: null,
      thumbnail_url: job.thumbnail_url || "",
      item_count: count,
      items
    };
  }

  function populateResumedSlot(entry, job) {
    const slot = state.batch.slots.find((item) => item.id === entry.slotId);
    if (!slot || slot.info) return;
    slot.inputValue = job.url || "";
    slot.info = batchInfoFromJob(job);
    slot.mode = job.mode === "video" ? "video" : "audio";
    if (slot.info.source === "spotify") slot.mode = "audio";
    slot.format = validAudioFormat(job.format);
    slot.quality = validQuality(job.quality);
  }

  function addBatchEntry(jobId) {
    const existing = state.batch.jobs.get(jobId);
    if (existing) return existing;
    const entry = {
      id: jobId,
      job: null,
      logs: [],
      logSeq: 0,
      pollToken: 0,
      pollTimer: null,
      pollFailures: 0,
      retrying: false,
      finishedNotified: null,
      stageSig: "",
      tracksSig: "",
      ui: null,
      slotId: null,
      awaitingSlotInfo: false
    };
    state.batch.jobs.set(jobId, entry);
    return entry;
  }

  function stopBatchEntryPoll(entry) {
    if (!entry) return;
    if (entry.pollTimer !== null) {
      window.clearTimeout(entry.pollTimer);
      entry.pollTimer = null;
    }
    entry.pollToken += 1;
  }

  function stopAllBatchPolling() {
    for (const entry of state.batch.jobs.values()) stopBatchEntryPoll(entry);
  }

  function adoptBatchSnapshot(snapshot, options) {
    const opts = options || {};
    const job = snapshot.job;
    const entry = addBatchEntry(job.id);
    if (opts.slotId !== undefined) entry.slotId = opts.slotId;
    if (opts.awaitingSlotInfo !== undefined) entry.awaitingSlotInfo = !!opts.awaitingSlotInfo;
    entry.job = job;
    entry.logs = Array.isArray(snapshot.logs) ? snapshot.logs.slice() : [];
    entry.logSeq = typeof snapshot.next_after === "number"
      ? snapshot.next_after
      : (entry.logs.length ? entry.logs[entry.logs.length - 1].seq : 0);
    entry.stageSig = "";
    entry.tracksSig = "";
    entry.finishedNotified = null;
    entry.pollFailures = 0;
    entry.retrying = false;
    syncBatchJobsDom();
    renderBatchJobCard(entry);
    resetBatchLogs(entry);
    if (isActiveStatus(job.status)) scheduleBatchPoll(entry, BATCH_POLL_MS);
    else handleBatchEntryFinished(entry, job);
    return entry;
  }

  function scheduleBatchPoll(entry, delay) {
    if (!entry) return;
    if (entry.pollTimer !== null) window.clearTimeout(entry.pollTimer);
    const token = ++entry.pollToken;
    entry.pollTimer = window.setTimeout(() => pollBatchEntry(entry, token), delay);
  }

  function applyBatchEntryPollSnapshot(entry, res) {
    const job = res.job;
    const newLogs = Array.isArray(res.logs) ? res.logs : [];
    const accepted = [];
    if (entry.job && entry.job.id !== job.id) {
      entry.logs = [];
      entry.logSeq = 0;
      entry.stageSig = "";
      entry.tracksSig = "";
    }
    for (const log of newLogs) {
      if (!log || typeof log.seq !== "number") continue;
      if (log.seq > entry.logSeq) {
        entry.logs.push(log);
        entry.logSeq = log.seq;
        accepted.push(log);
      }
    }
    if (accepted.length === 0 && typeof res.next_after === "number" && res.next_after > entry.logSeq) {
      entry.logSeq = res.next_after;
    }
    entry.job = job;
    if (!entry.ui) {
      syncBatchJobsDom();
      resetBatchLogs(entry);
    } else {
      renderBatchJobCard(entry);
      appendBatchLogs(entry, accepted);
    }
    return accepted;
  }

  async function pollBatchEntry(entry, token) {
    if (token !== entry.pollToken) return;
    let res;
    try {
      res = await api(`/api/jobs/${encodeURIComponent(entry.id)}?after=${entry.logSeq}`);
    } catch (err) {
      if (token !== entry.pollToken) return;
      const payload = payloadFromError(err);
      if (payload.code === "JOB_NOT_FOUND") {
        stopBatchEntryPoll(entry);
        const slot = state.batch.slots.find((item) => item.jobId === entry.id);
        state.batch.jobs.delete(entry.id);
        if (slot) {
          slot.jobId = null;
          if (!slot.info) {
            slot.error = {
              title: "That download is no longer available",
              message: "BoingBoing Downloader doesn't have a record of this job anymore.",
              hint: "Paste the link again and click Inspect to start a new download."
            };
          }
        }
        syncBatchJobsDom();
        if (state.batch.active) {
          renderBatchSlots();
          refreshBatchControls();
          renderBatchSession();
        }
        refreshSettings();
        showToast("One of the downloads is no longer available.", "info", 5200);
        return;
      }
      entry.pollFailures += 1;
      if (entry.job && entry.pollFailures >= 2 && entry.ui) {
        entry.ui.message.textContent = "Can't reach BoingBoing Downloader. Retrying…";
        entry.ui.progressDetail.textContent = payload.hint || payload.message;
        entry.ui.progressDetail.hidden = false;
      }
      const delay = Math.min(3000, Math.round(300 * Math.pow(1.7, Math.min(entry.pollFailures, 6))));
      entry.pollTimer = window.setTimeout(() => pollBatchEntry(entry, token), delay);
      return;
    }
    if (token !== entry.pollToken) return;
    entry.pollFailures = 0;
    const job = res.job;
    applyBatchEntryPollSnapshot(entry, res);
    if (entry.awaitingSlotInfo) {
      populateResumedSlot(entry, job);
      entry.awaitingSlotInfo = false;
      if (state.batch.active) renderBatchSlots();
    }
    if (state.batch.active) {
      refreshBatchControls();
      renderBatchSession();
    }
    if (isActiveStatus(job.status)) {
      scheduleBatchPoll(entry, BATCH_POLL_MS);
    } else {
      entry.pollTimer = null;
      handleBatchEntryFinished(entry, job);
    }
  }

  function handleBatchEntryFinished(entry, job) {
    const signature = `${job.id}:${job.status}`;
    if (entry.finishedNotified === signature) return;
    entry.finishedNotified = signature;
    refreshSettings();
    const label = shortTitle(job.title || "");
    if (job.status === "completed") {
      showToast(label ? `Download complete: ${label}.` : "Download complete.", "success", 4200);
      announce(`Download complete. ${job.title || ""}`, `batch-finish:${signature}`);
    } else if (job.status === "failed") {
      const err = job.error || {};
      showToast(`${err.title || "Download failed"}: ${err.message || job.message || ""}`, "error", 6800);
      announce(`Download failed. ${job.title || ""}. ${err.title || ""}. ${err.message || ""} ${err.hint || ""}`, `batch-finish:${signature}`);
    } else if (job.status === "canceled") {
      announce(`Download canceled. ${job.title || ""}`, `batch-finish:${signature}`);
    }
  }

  function syncBatchJobsDom() {
    const container = el.batchJobs;
    if (!container) return;
    const known = new Set();
    for (const [id, entry] of state.batch.jobs.entries()) {
      known.add(id);
      if (!entry.ui) {
        const built = buildBatchJobCard(entry);
        entry.ui = built.ui;
        container.appendChild(built.root);
        renderBatchJobCard(entry);
        resetBatchLogs(entry);
      }
    }
    for (const child of Array.from(container.children)) {
      if (!known.has(child.dataset.jobId)) child.remove();
    }
  }

  function renderBatchSession() {
    const entries = Array.from(state.batch.jobs.values());
    const hasJobs = entries.length > 0;
    el.sessionBody.hidden = true;
    el.sessionEmpty.hidden = hasJobs;
    el.batchJobs.hidden = !hasJobs;
    syncBatchJobsDom();
    if (!hasJobs) {
      el.sessionPanel.dataset.state = "idle";
      el.statePill.dataset.state = "idle";
      el.statePillText.textContent = "Idle";
      return;
    }

    const activeEntries = entries.filter((entry) => !entry.job || isActiveStatus(entry.job.status));
    const jobs = entries.map((entry) => entry.job).filter(Boolean);
    let stateName = "idle";
    let text = "Idle";
    if (activeEntries.length > 0) {
      stateName = "running";
      const allCanceling = activeEntries.every((entry) => entry.job && entry.job.cancel_requested);
      if (allCanceling) text = activeEntries.length > 1 ? `${activeEntries.length} canceling` : "Canceling";
      else text = activeEntries.length > 1 ? `${activeEntries.length} downloading` : "Downloading";
    } else {
      const total = jobs.length;
      const completedCount = jobs.filter((job) => job.status === "completed").length;
      const anyFailed = jobs.some((job) => job.status === "failed");
      if (anyFailed) {
        stateName = "failed";
        text = total > 1 ? "Some failed" : "Failed";
      } else if (completedCount === total) {
        stateName = "completed";
        text = "Complete";
      } else if (completedCount > 0) {
        stateName = "completed";
        text = `${completedCount} of ${total} complete`;
      } else {
        stateName = "canceled";
        text = "Canceled";
      }
    }
    el.sessionPanel.dataset.state = stateName;
    el.statePill.dataset.state = stateName;
    el.statePillText.textContent = text;
  }

  function buildBatchJobCard(entry) {
    const root = document.createElement("article");
    root.className = "batch-job";
    root.dataset.jobId = entry.id;
    root.dataset.status = "queued";

    const head = document.createElement("header");
    head.className = "batch-job-head";
    const titles = document.createElement("div");
    titles.className = "batch-job-titles";
    const source = document.createElement("p");
    source.className = "batch-job-source";
    const title = document.createElement("h3");
    title.className = "batch-job-title";
    const detail = document.createElement("p");
    detail.className = "batch-job-detail";
    titles.append(source, title, detail);
    const pill = document.createElement("span");
    pill.className = "batch-job-pill";
    pill.dataset.state = "queued";
    pill.textContent = "Starting";
    head.append(titles, pill);

    const stages = document.createElement("ol");
    stages.className = "stages batch-job-stages";
    stages.setAttribute("aria-label", "Download stages");

    const progress = document.createElement("div");
    progress.className = "batch-job-progress";
    const progressTop = document.createElement("div");
    progressTop.className = "progress-top";
    const percent = document.createElement("span");
    percent.className = "progress-percent batch-job-percent";
    percent.textContent = "0%";
    const words = document.createElement("div");
    words.className = "progress-words";
    const message = document.createElement("p");
    message.className = "progress-message";
    message.textContent = "Starting download";
    const progressDetail = document.createElement("p");
    progressDetail.className = "progress-detail";
    progressDetail.hidden = true;
    words.append(message, progressDetail);
    progressTop.append(percent, words);
    const track = document.createElement("div");
    track.className = "progress-track batch-job-track";
    track.setAttribute("role", "progressbar");
    track.setAttribute("aria-valuemin", "0");
    track.setAttribute("aria-valuemax", "100");
    track.setAttribute("aria-valuenow", "0");
    track.setAttribute("aria-valuetext", "0% — Starting download");
    track.setAttribute("aria-label", "Download progress");
    const fill = document.createElement("div");
    fill.className = "progress-fill";
    const tick = document.createElement("span");
    tick.className = "progress-tick";
    tick.setAttribute("aria-hidden", "true");
    fill.appendChild(tick);
    track.appendChild(fill);
    const stats = document.createElement("dl");
    stats.className = "transfer-stats batch-job-stats";
    stats.hidden = true;
    const makeStat = (labelText) => {
      const wrap = document.createElement("div");
      const dt = document.createElement("dt");
      dt.textContent = labelText;
      const dd = document.createElement("dd");
      dd.textContent = "—";
      wrap.append(dt, dd);
      stats.appendChild(wrap);
      return dd;
    };
    const statBytes = makeStat("Downloaded");
    const statSpeed = makeStat("Speed");
    const statEta = makeStat("Time left");
    progress.append(progressTop, track, stats);

    const tracksDetails = document.createElement("details");
    tracksDetails.className = "batch-job-tracks";
    tracksDetails.hidden = true;
    const tracksSummary = document.createElement("summary");
    const tracksSummaryLabel = document.createElement("span");
    tracksSummaryLabel.textContent = "Tracks";
    const tracksCount = document.createElement("span");
    tracksCount.className = "batch-tracks-count";
    const tracksChevron = icon("chevron", "icon chevron");
    tracksSummary.append(tracksSummaryLabel, tracksCount, tracksChevron);
    const tracksList = document.createElement("ol");
    tracksList.className = "job-track-list";
    tracksDetails.append(tracksSummary, tracksList);

    const errorBox = document.createElement("div");
    errorBox.className = "job-error batch-job-error";
    errorBox.setAttribute("role", "alert");
    errorBox.hidden = true;
    const errorHead = document.createElement("div");
    errorHead.className = "job-error-head";
    const errorTitle = document.createElement("p");
    errorHead.append(icon("alert"), errorTitle);
    const errorMessage = document.createElement("p");
    errorMessage.className = "job-error-message";
    const errorHint = document.createElement("p");
    errorHint.className = "job-error-hint";
    const errorDetail = document.createElement("details");
    errorDetail.className = "job-error-detail";
    const errorSummary = document.createElement("summary");
    errorSummary.textContent = "Technical detail";
    const errorRaw = document.createElement("pre");
    errorDetail.append(errorSummary, errorRaw);
    errorBox.append(errorHead, errorMessage, errorHint, errorDetail);

    const actions = document.createElement("div");
    actions.className = "job-actions batch-job-actions";
    const cancelBtn = document.createElement("button");
    cancelBtn.type = "button";
    cancelBtn.className = "btn btn-danger";
    cancelBtn.hidden = true;
    const cancelLabel = document.createElement("span");
    cancelLabel.className = "btn-label";
    cancelLabel.textContent = "Cancel download";
    cancelBtn.appendChild(cancelLabel);
    const openFolderBtn = document.createElement("button");
    openFolderBtn.type = "button";
    openFolderBtn.className = "btn btn-primary";
    openFolderBtn.hidden = true;
    const openFolderText = document.createElement("span");
    openFolderText.textContent = "Open folder";
    openFolderBtn.append(icon("folder"), openFolderText);
    const retryBtn = document.createElement("button");
    retryBtn.type = "button";
    retryBtn.className = "btn btn-secondary";
    retryBtn.hidden = true;
    const retryLabel = document.createElement("span");
    retryLabel.textContent = "Try again";
    retryBtn.append(icon("refresh"), retryLabel);
    const dismissBtn = document.createElement("button");
    dismissBtn.type = "button";
    dismissBtn.className = "btn btn-secondary";
    dismissBtn.hidden = true;
    const dismissText = document.createElement("span");
    dismissText.textContent = "Dismiss";
    dismissBtn.appendChild(dismissText);
    actions.append(cancelBtn, openFolderBtn, retryBtn, dismissBtn);

    const logDetails = document.createElement("details");
    logDetails.className = "log batch-job-log";
    const logSummary = document.createElement("summary");
    const logSummaryText = document.createElement("span");
    logSummaryText.textContent = "Log";
    logSummary.append(logSummaryText, icon("chevron", "icon chevron"));
    const logLines = document.createElement("ol");
    logLines.className = "log-lines";
    const logActions = document.createElement("div");
    logActions.className = "log-actions";
    const copyLogBtn = document.createElement("button");
    copyLogBtn.type = "button";
    copyLogBtn.className = "text-btn";
    copyLogBtn.textContent = "Copy log";
    const saveLogBtn = document.createElement("button");
    saveLogBtn.type = "button";
    saveLogBtn.className = "text-btn";
    saveLogBtn.textContent = "Save to file";
    logActions.append(copyLogBtn, saveLogBtn);
    logDetails.append(logSummary, logLines, logActions);

    root.append(head, stages, progress, tracksDetails, errorBox, actions, logDetails);

    cancelBtn.addEventListener("click", () => handleBatchCancel(entry.id));
    openFolderBtn.addEventListener("click", () => revealBatchEntryFolder(entry.id));
    retryBtn.addEventListener("click", () => handleBatchRetry(entry.id));
    dismissBtn.addEventListener("click", () => handleBatchDismiss(entry.id));
    copyLogBtn.addEventListener("click", () => copyBatchLog(entry.id));
    saveLogBtn.addEventListener("click", () => saveBatchLog(entry.id, saveLogBtn));
    logDetails.addEventListener("toggle", () => {
      if (logDetails.open) logLines.scrollTop = logLines.scrollHeight;
    });

    return {
      root,
      ui: {
        root, pill, source, title, detail, stages, percent, message, progressDetail, track, fill,
        stats, statBytes, statSpeed, statEta, tracksDetails, tracksCount, tracksList, errorBox,
        errorTitle, errorMessage, errorHint, errorDetail, errorRaw, actions, cancelBtn, cancelLabel,
        openFolderBtn, retryBtn, retryLabel, dismissBtn, logDetails, logLines
      }
    };
  }

  function renderBatchJobCard(entry) {
    const ui = entry.ui;
    if (!ui) return;
    const job = entry.job;
    if (!job) {
      ui.root.dataset.status = "queued";
      ui.pill.dataset.state = "queued";
      ui.pill.textContent = "Starting";
      ui.source.textContent = "";
      ui.title.textContent = "Preparing download";
      ui.detail.textContent = "";
      ui.detail.hidden = true;
      ui.stages.replaceChildren();
      entry.stageSig = "";
      ui.percent.textContent = "0%";
      ui.message.textContent = "Starting download";
      ui.progressDetail.textContent = "";
      ui.progressDetail.hidden = true;
      ui.track.dataset.state = "queued";
      ui.track.dataset.indeterminate = "true";
      ui.track.setAttribute("aria-valuenow", "0");
      ui.track.setAttribute("aria-valuetext", "0% — Starting download");
      ui.fill.style.width = "0%";
      ui.stats.hidden = true;
      ui.tracksDetails.hidden = true;
      ui.tracksList.replaceChildren();
      entry.tracksSig = "";
      ui.errorBox.hidden = true;
      ui.actions.hidden = false;
      ui.cancelBtn.hidden = false;
      ui.cancelBtn.disabled = true;
      ui.cancelBtn.classList.remove("is-busy");
      ui.cancelLabel.textContent = "Cancel download";
      ui.openFolderBtn.hidden = true;
      ui.retryBtn.hidden = true;
      ui.retryBtn.disabled = true;
      ui.retryBtn.classList.remove("is-busy");
      ui.retryLabel.textContent = "Try again";
      ui.dismissBtn.hidden = true;
      return;
    }

    ui.root.dataset.status = job.status;
    let pillText = "Starting";
    if (job.status === "queued") pillText = "Queued";
    else if (job.status === "running") pillText = job.cancel_requested ? "Canceling" : "Downloading";
    else if (job.status === "completed") pillText = "Complete";
    else if (job.status === "failed") pillText = "Failed";
    else if (job.status === "canceled") pillText = "Canceled";
    ui.pill.dataset.state = job.status;
    ui.pill.textContent = pillText;

    ui.source.textContent = jobSourceLine(job);
    ui.title.textContent = job.title || "Preparing download";
    ui.title.title = job.title || "";
    ui.detail.textContent = job.creator || "";
    ui.detail.hidden = !job.creator;

    const stages = Array.isArray(job.stages) ? job.stages : [];
    const stageSignature = JSON.stringify([stages.map((stage) => [stage.key, stage.label]), job.stage, job.status]);
    if (stageSignature !== entry.stageSig) {
      entry.stageSig = stageSignature;
      ui.stages.replaceChildren(buildBatchStagesFragment(job, stages));
    }

    const active = isActiveStatus(job.status);
    const percent = job.status === "completed" ? 100 : clamp(Math.round(Number(job.progress) || 0), 0, 100);
    const indeterminate = !!(job.indeterminate && active);
    ui.percent.textContent = `${percent}%`;
    ui.message.textContent = job.message || (job.status === "queued" ? "Starting download" : "");
    ui.progressDetail.textContent = job.detail || "";
    ui.progressDetail.hidden = !job.detail;
    ui.track.dataset.state = job.status;
    ui.track.dataset.indeterminate = indeterminate ? "true" : "false";
    ui.track.setAttribute("aria-valuenow", String(percent));
    ui.track.setAttribute("aria-valuetext", `${percent}% — ${job.message || "Download progress"}`);
    ui.fill.style.width = `${percent}%`;

    const hasStats = active && (
      (job.bytes_downloaded !== null && job.bytes_downloaded !== undefined)
      || (job.bytes_total !== null && job.bytes_total !== undefined)
      || (job.speed !== null && job.speed !== undefined)
    );
    ui.stats.hidden = !hasStats;
    if (hasStats) {
      const downloaded = job.bytes_downloaded;
      const total = job.bytes_total;
      if (downloaded !== null && downloaded !== undefined && total !== null && total !== undefined) {
        ui.statBytes.textContent = `${formatBytes(downloaded)} / ${formatBytes(total)}`;
      } else if (downloaded !== null && downloaded !== undefined) {
        ui.statBytes.textContent = formatBytes(downloaded);
      } else if (total !== null && total !== undefined) {
        ui.statBytes.textContent = `0 B / ${formatBytes(total)}`;
      } else {
        ui.statBytes.textContent = "—";
      }
      ui.statSpeed.textContent = formatSpeed(job.speed);
      ui.statEta.textContent = formatEta(job.eta);
    }

    updateBatchTracks(entry, job);

    const failed = job.status === "failed";
    const canceled = job.status === "canceled";
    const completed = job.status === "completed";
    const hasError = !!(job.error && failed);
    ui.errorBox.hidden = !hasError;
    if (hasError) {
      ui.errorTitle.textContent = job.error.title || "The download didn't finish";
      ui.errorMessage.textContent = job.error.message || "";
      ui.errorHint.textContent = job.error.hint || "";
      ui.errorHint.hidden = !job.error.hint;
      ui.errorRaw.textContent = job.error.detail || "";
      ui.errorDetail.hidden = !job.error.detail;
    }

    const files = Array.isArray(job.files) ? job.files : [];
    const showFolder = !active && (completed || files.length > 0);
    ui.actions.hidden = false;
    ui.cancelBtn.hidden = !active;
    if (active) {
      const canceling = !!job.cancel_requested;
      ui.cancelBtn.disabled = canceling;
      ui.cancelBtn.classList.toggle("is-busy", canceling);
      ui.cancelLabel.textContent = canceling ? "Canceling…" : "Cancel download";
    } else {
      ui.cancelBtn.disabled = false;
      ui.cancelBtn.classList.remove("is-busy");
      ui.cancelLabel.textContent = "Cancel download";
    }
    ui.openFolderBtn.hidden = !showFolder;
    const showRetry = failed || canceled;
    ui.retryBtn.hidden = !showRetry;
    if (showRetry) {
      ui.retryBtn.disabled = !!entry.retrying;
      ui.retryBtn.classList.toggle("is-busy", !!entry.retrying);
      ui.retryLabel.textContent = entry.retrying ? "Starting…" : "Try again";
    } else {
      ui.retryBtn.disabled = false;
      ui.retryBtn.classList.remove("is-busy");
      ui.retryLabel.textContent = "Try again";
    }
    ui.dismissBtn.hidden = active;
  }

  function buildBatchStagesFragment(job, stages) {
    const fragment = document.createDocumentFragment();
    if (!stages.length) return fragment;
    const currentIndex = effectiveStageIndex(job, stages);
    stages.forEach((stage, index) => {
      const visual = stageVisualState(job, index, stages, currentIndex);
      const li = document.createElement("li");
      li.className = "stage";
      li.dataset.state = visual;
      if (visual === STAGE_STATES.active || visual === STAGE_STATES.error) {
        li.setAttribute("aria-current", "step");
      }
      const dot = document.createElement("span");
      dot.className = "stage-dot";
      if (visual === STAGE_STATES.done) {
        dot.appendChild(icon("check"));
      } else if (visual === STAGE_STATES.active) {
        const spin = document.createElement("span");
        spin.className = "stage-spin";
        spin.setAttribute("aria-hidden", "true");
        dot.appendChild(spin);
      } else if (visual === STAGE_STATES.error) {
        dot.appendChild(icon("x"));
      } else {
        dot.textContent = String(index + 1);
      }
      const label = document.createElement("span");
      label.className = "stage-label";
      label.textContent = stage.label || stage.key;
      li.append(dot, label);
      fragment.appendChild(li);
    });
    return fragment;
  }

  function updateBatchTracks(entry, job) {
    const ui = entry.ui;
    const items = Array.isArray(job.items) ? job.items : [];
    const total = Math.max(Number(job.total_items) || 1, items.length);
    if (total <= 1) {
      ui.tracksDetails.hidden = true;
      ui.tracksList.replaceChildren();
      entry.tracksSig = "";
      return;
    }
    ui.tracksDetails.hidden = false;
    const doneCount = items.filter((item) => item.status === "done" || item.status === "skipped").length;
    if (job.status === "completed") {
      ui.tracksCount.textContent = `${formatCount(total)} saved`;
    } else if (isActiveStatus(job.status)) {
      const current = clamp((Number(job.current_item) || 0) + 1, 1, total);
      ui.tracksCount.textContent = `${formatCount(current)} of ${formatCount(total)}`;
    } else {
      ui.tracksCount.textContent = `${formatCount(doneCount)} of ${formatCount(total)} saved`;
    }

    let start = 0;
    let end = items.length;
    if (items.length > 30) {
      const currentIndex = clamp(Number(job.current_item) || 0, 0, Math.max(0, items.length - 1));
      start = clamp(currentIndex - 4, 0, Math.max(0, items.length - 14));
      end = Math.min(items.length, start + 14);
    }
    const visible = items.slice(start, end);
    const signature = JSON.stringify([
      total, start, end, job.status, Math.round(Number(job.current_item) || 0),
      visible.map((item) => [
        item.index, item.title, item.subtitle, item.status, item.status_label,
        Math.round(Number(item.progress) || 0), Math.round(Number(item.duration) || 0)
      ])
    ]);
    if (signature === entry.tracksSig) return;
    entry.tracksSig = signature;

    const fragment = document.createDocumentFragment();
    if (start > 0) {
      const more = document.createElement("li");
      more.className = "job-track-more";
      more.textContent = `… ${formatCount(start)} earlier tracks — see the activity log for details.`;
      fragment.appendChild(more);
    }
    for (const item of visible) {
      const li = document.createElement("li");
      li.className = "job-track";
      li.dataset.status = item.status || "pending";

      const badge = document.createElement("span");
      badge.className = "track-state";
      badge.setAttribute("aria-hidden", "true");
      if (item.status === "done" || item.status === "skipped") {
        badge.appendChild(icon("check"));
      } else if (item.status === "error" || item.status === "canceled") {
        badge.appendChild(icon("x"));
      } else if (item.status === "downloading" || item.status === "decoding" || item.status === "finishing" || item.status === "matching") {
        const spin = document.createElement("span");
        spin.className = "track-state-spin";
        badge.appendChild(spin);
      } else {
        badge.textContent = String((Number(item.index) || 0) + 1);
      }

      const main = document.createElement("div");
      main.className = "job-track-main";
      const title = document.createElement("div");
      title.className = "track-title";
      title.textContent = item.title || `Track ${(Number(item.index) || 0) + 1}`;
      title.title = title.textContent;
      const sub = document.createElement("div");
      sub.className = "track-sub";
      const stateText = document.createElement("span");
      stateText.className = "track-state-text";
      stateText.textContent = item.subtitle ? `${item.subtitle} · ${item.status_label || "Waiting"}` : (item.status_label || "Waiting");
      sub.appendChild(stateText);

      const progressValue = clamp(Number(item.progress) || 0, 0, 100);
      const isItemActive = item.status === "downloading" || item.status === "decoding" || item.status === "finishing" || item.status === "matching";
      if (isItemActive) {
        const mini = document.createElement("span");
        mini.className = "track-mini";
        const miniFill = document.createElement("span");
        miniFill.className = "track-mini-fill";
        miniFill.style.width = `${progressValue}%`;
        mini.appendChild(miniFill);
        sub.appendChild(mini);
      }
      main.append(title, sub);

      const percent = document.createElement("span");
      percent.className = "track-percent";
      if (item.status === "done" || item.status === "skipped") percent.textContent = "100%";
      else if (item.status === "pending") percent.textContent = "—";
      else percent.textContent = `${Math.round(progressValue)}%`;

      li.append(badge, main, percent);
      fragment.appendChild(li);
    }
    if (end < items.length) {
      const more = document.createElement("li");
      more.className = "job-track-more";
      more.textContent = `… ${formatCount(items.length - end)} more tracks queued.`;
      fragment.appendChild(more);
    } else if (end < total) {
      const more = document.createElement("li");
      more.className = "job-track-more";
      more.textContent = `… ${formatCount(total - end)} more tracks to go.`;
      fragment.appendChild(more);
    }
    ui.tracksList.replaceChildren(fragment);
  }

  function resetBatchLogs(entry) {
    const ui = entry.ui;
    if (!ui) return;
    ui.logLines.replaceChildren();
    for (const log of entry.logs) ui.logLines.appendChild(appendLogEntry(log));
    if (ui.logDetails.open) ui.logLines.scrollTop = ui.logLines.scrollHeight;
  }

  function appendBatchLogs(entry, entries) {
    const ui = entry.ui;
    if (!ui || !entries || !entries.length) return;
    const box = ui.logLines;
    const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 30;
    for (const log of entries) box.appendChild(appendLogEntry(log));
    if (ui.logDetails.open && nearBottom) box.scrollTop = box.scrollHeight;
  }

  async function handleBatchCancel(entryId) {
    const entry = state.batch.jobs.get(entryId);
    const job = entry && entry.job;
    if (!entry || !job || !isActiveStatus(job.status) || job.cancel_requested) return;
    if (entry.ui) {
      entry.ui.cancelBtn.disabled = true;
      entry.ui.cancelBtn.classList.add("is-busy");
      entry.ui.cancelLabel.textContent = "Canceling…";
    }
    try {
      const res = await api(`/api/jobs/${encodeURIComponent(job.id)}/cancel`, { method: "POST", body: {} });
      const current = state.batch.jobs.get(entryId);
      if (current && current.job && current.job.id === job.id) {
        current.job = Object.assign({}, current.job, res.job, { cancel_requested: true });
        renderBatchJobCard(current);
        if (state.batch.active) {
          refreshBatchControls();
          renderBatchSession();
        }
      }
    } catch (err) {
      const payload = payloadFromError(err);
      showToast(`${payload.title}: ${payload.message}`, "error", 6000);
      const current = state.batch.jobs.get(entryId);
      if (current) {
        renderBatchJobCard(current);
        if (state.batch.active) {
          refreshBatchControls();
          renderBatchSession();
        }
      }
    }
  }

  function revealBatchEntryFolder(entryId) {
    const entry = state.batch.jobs.get(entryId);
    const job = entry && entry.job;
    if (!job) return;
    const filePath = Array.isArray(job.files) && job.files.length ? job.files[0] : null;
    revealFolder({ file_path: filePath, folder: job.output_dir });
  }

  async function handleBatchRetry(entryId) {
    const old = state.batch.jobs.get(entryId);
    if (!old || !old.job || old.retrying || isActiveStatus(old.job.status)) return;
    const oldJob = old.job;
    old.retrying = true;
    renderBatchJobCard(old);
    if (state.batch.active) refreshBatchControls();
    try {
      const body = {
        url: oldJob.url,
        mode: oldJob.mode === "audio" ? "audio" : "video",
        format: oldJob.mode === "audio" ? oldJob.format : "mp4",
        quality: oldJob.mode === "video" ? (oldJob.quality || "Best") : "Best",
        output_dir: oldJob.output_dir
      };
      const res = await api("/api/jobs", { method: "POST", body });
      const snapshot = res;
      stopBatchEntryPoll(old);
      state.batch.jobs.delete(old.id);
      syncBatchJobsDom();
      const linkedSlot = state.batch.slots.find((slot) => slot.jobId === old.id);
      if (linkedSlot) linkedSlot.jobId = snapshot.job.id;
      const fresh = adoptBatchSnapshot(snapshot, {
        slotId: old.slotId || null,
        awaitingSlotInfo: false
      });
      if (state.batch.active) {
        refreshBatchControls();
        renderBatchSession();
        if (fresh.ui && isActiveStatus(snapshot.job.status)) fresh.ui.cancelBtn.focus();
      }
    } catch (err) {
      old.retrying = false;
      const payload = payloadFromError(err);
      showToast(`${payload.title}: ${payload.message}`, "error", 6500);
      if (state.batch.jobs.get(entryId) === old) {
        renderBatchJobCard(old);
        if (state.batch.active) {
          refreshBatchControls();
          renderBatchSession();
        }
      }
      if (payload.code === "BATCH_LIMIT" || payload.code === "JOB_ACTIVE") refreshSettings();
    }
  }

  function handleBatchDismiss(entryId) {
    const entry = state.batch.jobs.get(entryId);
    if (!entry || !entry.job || isActiveStatus(entry.job.status)) return;
    stopBatchEntryPoll(entry);
    state.batch.jobs.delete(entryId);
    for (const slot of state.batch.slots) {
      if (slot.jobId === entryId) slot.jobId = null;
    }
    syncBatchJobsDom();
    if (state.batch.active) {
      refreshBatchControls();
      renderBatchSession();
    }
    announce("Download dismissed.", `batch-dismiss:${entryId}:${Date.now()}`);
  }

  function resumeBatchJobs(ids) {
    setLinkMenuOpen(false);
    stopAllBatchPolling();
    state.batch.jobs.clear();
    state.batch.slots = [];
    state.batch.submitting = false;
    state.batch.browseBusy = false;
    state.batch.active = true;
    state.batch.outputDir = state.settings.output_dir;
    updateBatchDestinationDisplay();
    el.batchJobs.replaceChildren();
    hideBatchError();
    el.batchResumeNote.hidden = false;
    applyBatchVisibility(true);
    for (const jobId of ids) {
      const slot = makeBatchSlot({ jobId });
      state.batch.slots.push(slot);
      const entry = addBatchEntry(jobId);
      entry.slotId = slot.id;
      entry.awaitingSlotInfo = true;
    }
    renderBatchSlots();
    refreshBatchControls();
    renderSession();
    for (const jobId of ids) {
      const entry = state.batch.jobs.get(jobId);
      if (entry) scheduleBatchPoll(entry, 0);
    }
  }

  // ── Settings and history ─────────────────────────────────────────────────

  function applySettings(payload, options) {
    const opts = options || {};
    const previous = state.settings;
    state.settings = {
      output_dir: payload.output_dir || previous.output_dir || "",
      destination_choice: typeof payload.destination_choice === "string" ? payload.destination_choice : (previous.destination_choice || "ask"),
      active_job_ids: Array.isArray(payload.active_job_ids)
        ? payload.active_job_ids
        : (Array.isArray(previous.active_job_ids) ? previous.active_job_ids : []),
      recent: Array.isArray(payload.recent) ? payload.recent : previous.recent || [],
      version: payload.version || previous.version || ""
    };
    const inputFocused = document.activeElement === el.destinationInput;
    if (opts.forceDestination || (!state.destinationDirty && !inputFocused)) {
      el.destinationInput.value = state.settings.output_dir;
      state.destinationDirty = false;
      state.destinationMode = "default";
      hideDestError();
    }
    if (state.batch.active && (!state.batch.outputDir || state.batch.outputDir === previous.output_dir)) {
      state.batch.outputDir = state.settings.output_dir;
    }
    updateDestinationChoiceUi();
    updatePreviewDestText();
    updateOutputFolderPath();
    updateBatchDestinationDisplay();
    renderHistory(state.settings.recent);
  }

  async function refreshSettings() {
    try {
      const res = await api("/api/settings");
      applySettings(res, { forceDestination: false });
    } catch (_err) {
      // A transient settings refresh failure shouldn't interrupt the user.
    }
  }

  function renderHistory(recent) {
    const entries = Array.isArray(recent) ? recent : [];
    el.clearHistoryBtn.hidden = entries.length === 0;
    el.historyEmpty.hidden = entries.length > 0;
    el.historyList.hidden = entries.length === 0;
    el.historyList.replaceChildren();
    if (!entries.length) return;

    const fragment = document.createDocumentFragment();
    for (const entry of entries) {
      const li = document.createElement("li");
      li.className = "history-item";
      li.dataset.status = entry.status || "completed";

      const thumb = document.createElement("div");
      thumb.className = "history-thumb";
      const img = document.createElement("img");
      img.alt = "";
      img.loading = "lazy";
      img.referrerPolicy = "no-referrer";
      const fallback = document.createElement("span");
      fallback.className = "history-fallback";
      fallback.setAttribute("aria-hidden", "true");
      thumb.append(img, fallback);
      const title = entry.title || "Untitled download";
      loadThumb(img, fallback, null, entry.thumbnail_url || "", initialsFromTitle(title));

      const main = document.createElement("div");
      main.className = "history-main";
      const titleEl = document.createElement("p");
      titleEl.className = "history-title";
      titleEl.textContent = title;
      titleEl.title = title;
      const meta = document.createElement("p");
      meta.className = "history-meta";
      const modeText = entry.mode === "audio"
        ? (AUDIO_SHORT[entry.format] || String(entry.format || "audio").toUpperCase())
        : ["MP4", entry.quality && entry.quality !== "Best" ? entry.quality : "Best quality"].join(" ");
      const baseParts = [entry.source_label || "Web", modeText];
      meta.textContent = baseParts.join(" · ") + " · ";
      if (entry.status === "failed") {
        const fail = document.createElement("span");
        fail.className = "meta-fail";
        fail.textContent = "Failed";
        meta.appendChild(fail);
        const when = formatRelative(entry.finished_at || entry.created_at);
        if (when) meta.appendChild(document.createTextNode(` · ${when}`));
      } else if (entry.status === "canceled") {
        meta.appendChild(document.createTextNode("Canceled"));
        const when = formatRelative(entry.finished_at || entry.created_at);
        if (when) meta.appendChild(document.createTextNode(` · ${when}`));
      } else {
        const when = formatRelative(entry.finished_at || entry.created_at);
        meta.appendChild(document.createTextNode(when ? `Saved ${when}` : "Saved"));
      }
      meta.title = meta.textContent;
      main.append(titleEl, meta);

      const action = document.createElement("button");
      action.type = "button";
      action.className = "icon-btn history-action";
      action.title = "Open download folder";
      action.setAttribute("aria-label", `Open folder for ${title}`);
      action.appendChild(icon("folder"));
      action.addEventListener("click", () => {
        const filePath = Array.isArray(entry.files) && entry.files.length ? entry.files[0] : null;
        revealFolder({ file_path: filePath, folder: entry.output_dir });
      });

      li.append(thumb, main, action);
      fragment.appendChild(li);
    }
    el.historyList.appendChild(fragment);
  }

  // ── Event wiring ─────────────────────────────────────────────────────────

  function bindEvents() {
    el.linkForm.addEventListener("submit", (event) => {
      event.preventDefault();
      handleInspect();
    });
    el.pasteBtn.addEventListener("click", handlePaste);
    el.urlInput.addEventListener("input", onUrlInput);
    el.urlInput.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !el.linkAlert.hidden) hideLinkAlert();
    });
    el.linkAlertClose.addEventListener("click", hideLinkAlert);

    el.modeControl.addEventListener("click", (event) => {
      const button = event.target.closest(".segment");
      if (!button || button.disabled) return;
      setMode(button.dataset.mode);
    });
    el.modeControl.addEventListener("keydown", handleModeKeydown);

    el.formatSelect.addEventListener("change", () => {
      state.format = el.formatSelect.value;
      state.prefFormat = state.format;
      savePrefs();
      hideDownloadError();
      updateActionCopy();
    });
    el.qualitySelect.addEventListener("change", () => {
      state.quality = el.qualitySelect.value;
      state.prefQuality = state.quality;
      savePrefs();
      hideDownloadError();
      updateActionCopy();
    });

    el.destinationInput.addEventListener("input", () => {
      state.destinationDirty = el.destinationInput.value.trim() !== state.settings.output_dir;
      updatePreviewDestText();
      hideDestError();
      hideDownloadError();
    });
    el.destinationInput.addEventListener("keydown", async (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        const outcome = await handleDestinationSelection(el.destinationInput.value, "single");
        if (outcome === true) el.destinationInput.blur();
        else if (outcome === "prompt") el.destinationOnceBtn.focus();
      } else if (event.key === "Escape") {
        el.destinationInput.value = state.settings.output_dir;
        state.destinationMode = "default";
        state.destinationDirty = false;
        hideDestError();
        updatePreviewDestText();
        el.destinationInput.blur();
      }
    });
    el.browseBtn.addEventListener("click", handleBrowse);
    el.downloadBtn.addEventListener("click", handleDownload);
    el.destinationOnceBtn.addEventListener("click", handleDestinationPromptOnce);
    el.destinationDefaultBtn.addEventListener("click", handleDestinationPromptDefault);
    el.destinationCancelBtn.addEventListener("click", handleDestinationPromptCancel);
    el.askDestinationBtn.addEventListener("click", handleAskDestination);
    el.resetSettingsBtn.addEventListener("click", handleResetSettings);

    el.headerChangeFolder.addEventListener("click", handleHeaderChangeFolder);
    el.headerOpenFolder.addEventListener("click", revealHeaderFolder);
    el.openFolderBtn.addEventListener("click", revealCurrentJobFolder);
    el.cancelBtn.addEventListener("click", handleCancel);
    el.retryBtn.addEventListener("click", handleRetry);
    el.dismissBtn.addEventListener("click", handleDismiss);
    el.clearHistoryBtn.addEventListener("click", handleClearHistory);

    el.linkPlusBtn.addEventListener("click", () => {
      setLinkMenuOpen(el.linkMoreMenu.hidden);
    });
    el.batchStartBtn.addEventListener("click", enterBatchMode);
    el.batchAddBtn.addEventListener("click", addBatchSlot);
    el.batchExitBtn.addEventListener("click", exitBatchMode);
    el.batchDownloadBtn.addEventListener("click", handleBatchDownload);
    el.batchBrowseBtn.addEventListener("click", handleBatchBrowse);

    el.copyLogBtn.addEventListener("click", copySingleLog);
    el.saveLogBtn.addEventListener("click", saveSingleLog);
    el.logDetails.addEventListener("toggle", () => {
      if (el.logDetails.open) {
        el.logLines.scrollTop = el.logLines.scrollHeight;
      }
    });

    document.addEventListener("click", (event) => {
      if (el.sitesDropdown.open && !el.sitesDropdown.contains(event.target)) {
        el.sitesDropdown.removeAttribute("open");
      }
      if (!el.linkMoreMenu.hidden && !el.linkMore.contains(event.target)) {
        setLinkMenuOpen(false);
      }
    });

    document.addEventListener("keydown", (event) => {
      if (event.key !== "Escape") return;
      if (el.sitesDropdown.open) {
        el.sitesDropdown.removeAttribute("open");
        const summary = el.sitesDropdown.querySelector("summary");
        if (summary) summary.focus();
      }
      if (!el.linkMoreMenu.hidden) {
        setLinkMenuOpen(false);
        el.linkPlusBtn.focus();
      }
      if (!el.destinationPrompt.hidden) {
        handleDestinationPromptCancel();
        return;
      }
      if (!el.linkAlert.hidden && el.linkForm.hidden === false) hideLinkAlert();
    });
  }

  // ── Startup ──────────────────────────────────────────────────────────────

  async function loadInitial() {
    try {
      const settingsPayload = await api("/api/settings");
      applySettings(settingsPayload, { forceDestination: true });
      const activeIds = Array.isArray(settingsPayload.active_job_ids)
        ? settingsPayload.active_job_ids.filter((id) => typeof id === "string" && id)
        : [];
      if (activeIds.length > 1) {
        resumeBatchJobs(activeIds);
      } else if (activeIds.length === 1) {
        resumeJob(activeIds[0]);
      }
    } catch (err) {
      const payload = payloadFromError(err);
      showLinkAlert({
        title: payload.title || "BoingBoing Downloader isn't responding",
        message: payload.message || "The local server didn't answer.",
        hint: payload.hint || "Restart BoingBoing Downloader and try again."
      });
    }
  }

  function init() {
    cacheElements();
    loadPrefs();
    populateSelects();
    bindEvents();
    renderPreview("empty");
    renderSession();
    renderLogs([], true);
    loadInitial();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();

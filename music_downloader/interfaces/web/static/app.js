"use strict";

const $ = (sel) => document.querySelector(sel);

let sources = [];
let libraryTracks = [];
let currentLibraryId = null;
let vkAuthSession = null;
let vkAuthSource = null;

const SETTING_LABELS = {
  MUSIC_DIR: "Папка музыки",
  AUDIO_FORMAT: "Формат аудио",
  AUDIO_BITRATE: "Битрейт (kbps)",
  COVER_FORMAT: "Формат обложки",
  COVER_QUALITY: "Качество обложки (1–100)",
  OVERWRITE: "Перезаписывать существующие (true/false)",
  RETRIES: "Попыток скачивания",
  RETRY_DELAY: "Пауза между повторами (с)",
  PAUSE_MIN: "Пауза между треками мин (с)",
  PAUSE_MAX: "Пауза между треками макс (с)",
  LONG_EVERY: "Длинная пауза каждые N треков",
  LONG_PAUSE_MIN: "Длинная пауза мин (с)",
  LONG_PAUSE_MAX: "Длинная пауза макс (с)",
  WEB_HOST: "Адрес веб-сервера",
  WEB_PORT: "Порт веб-сервера",
};

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function fmtDuration(seconds) {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  return `${m}:${String(s).padStart(2, "0")}`;
}

async function api(url, options = {}) {
  const response = await fetch(url, options);
  const text = await response.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!response.ok) {
    const message = data && (data.detail || data.error || data.message);
    throw new Error(typeof message === "string" ? message : `HTTP ${response.status}`);
  }
  return data;
}

// ---------------------------------------------------------------- tabs
document.querySelectorAll(".tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    $(`#tab-${btn.dataset.tab}`).classList.add("active");
    if (btn.dataset.tab === "library") loadLibrary(false);
    if (btn.dataset.tab === "settings") {
      loadSettings();
      loadSystemSettings();
    }
  });
});

// ---------------------------------------------------------------- download tab
async function loadSources() {
  try {
    sources = await api("/api/sources");
  } catch (error) {
    sources = [];
    appendLog(`Не удалось загрузить источники: ${error.message}`);
  }
  const select = $("#source-select");
  select.innerHTML = sources
    .map((s) => `<option value="${escapeHtml(s.name)}">${escapeHtml(s.display_name)}</option>`)
    .join("");
  renderActions();
}

function currentSource() {
  return sources.find((s) => s.name === $("#source-select").value);
}

function currentAction() {
  const source = currentSource();
  if (!source) return null;
  return source.actions.find((a) => a.name === $("#action-select").value);
}

function renderActions() {
  const source = currentSource();
  const actionSelect = $("#action-select");
  if (!source) {
    actionSelect.innerHTML = "";
    $("#fields").innerHTML = "";
    return;
  }
  actionSelect.innerHTML = source.actions
    .map((a) => `<option value="${escapeHtml(a.name)}">${escapeHtml(a.label)}</option>`)
    .join("");
  const statusEl = $("#source-status");
  if (source.status && !source.status.configured) {
    statusEl.textContent = `⚠ ${source.status.message || "Источник не настроен"}`;
  } else {
    statusEl.textContent = source.status && source.status.message ? source.status.message : "";
  }
  renderFields();
}

function renderFields() {
  const action = currentAction();
  const container = $("#fields");
  container.innerHTML = "";
  if (!action) return;
  for (const field of action.fields) {
    const label = document.createElement("label");
    label.textContent = field.label;
    const input = document.createElement("input");
    input.type = field.type || "text";
    input.name = field.name;
    input.placeholder = field.placeholder || "";
    input.value = field.default || "";
    if (!field.required) input.required = false;
    input.id = `field-${field.name}`;
    label.appendChild(input);
    container.appendChild(label);
  }
  if (action.description) {
    const hint = document.createElement("div");
    hint.className = "hint";
    hint.textContent = action.description;
    container.appendChild(hint);
  }
  $("#filename-row").classList.toggle("hidden", action.name !== "track");
}

function collectValues() {
  const values = {};
  document.querySelectorAll("#fields input").forEach((input) => {
    values[input.name] = input.value;
  });
  return values;
}

function appendLog(message, pane = "#download-log") {
  const logEl = $(pane);
  logEl.textContent += (logEl.textContent ? "\n" : "") + message;
  logEl.scrollTop = logEl.scrollHeight;
}

$("#source-select").addEventListener("change", renderActions);
$("#action-select").addEventListener("change", renderFields);

$("#download-btn").addEventListener("click", async () => {
  const source = currentSource();
  const action = currentAction();
  if (!source || !action) return;
  const values = collectValues();
  const input = values.input || "";
  if (!input.trim()) {
    const optional = action.fields.every((f) => !f.required);
    if (!optional) {
      appendLog("Укажи ссылку/входные данные.");
      return;
    }
  }
  const btn = $("#download-btn");
  btn.disabled = true;
  $("#download-log").textContent = "";
  $("#download-progress").classList.remove("hidden");
  try {
    const job = await api("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        source: source.name,
        action: action.name,
        input,
        filename: action.name === "track" ? $("#filename-input").value : "",
        values,
      }),
    });
    const events = new EventSource(`/api/jobs/${job.id}/events`);
    events.onmessage = (event) => {
      let data;
      try {
        data = JSON.parse(event.data);
      } catch {
        return;
      }
      if (data.type === "log") {
        appendLog(data.message);
      } else if (data.type === "status") {
        if (data.status === "done") {
          appendLog("Готово.");
          loadLibrary(false);
        } else {
          appendLog(`Ошибка: ${data.error || "неизвестная"}`);
        }
        btn.disabled = false;
        $("#download-progress").classList.add("hidden");
        events.close();
      }
    };
    events.addEventListener("end", () => {
      btn.disabled = false;
      $("#download-progress").classList.add("hidden");
      events.close();
    });
    events.onerror = () => {
      btn.disabled = false;
      $("#download-progress").classList.add("hidden");
      events.close();
    };
  } catch (error) {
    appendLog(`Ошибка: ${error.message}`);
    btn.disabled = false;
    $("#download-progress").classList.add("hidden");
  }
});

$("#preview-btn").addEventListener("click", async () => {
  const source = currentSource();
  const action = currentAction();
  if (!source || !action) return;
  const values = collectValues();
  const input = values.input || "";
  const btn = $("#preview-btn");
  btn.disabled = true;
  $("#preview-meta").textContent = "Загружаю предпрослушивание...";
  try {
    const data = await api("/api/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source: source.name, action: action.name, input }),
    });
    const track = data.track || {};
    $("#preview-meta").textContent = `${track.artist || "—"} — ${track.title || "—"} (${fmtDuration(data.duration)})`;
    const audio = $("#preview-audio");
    audio.src = data.url;
    audio.play().catch(() => {});
  } catch (error) {
    $("#preview-meta").textContent = `Ошибка: ${error.message}`;
  } finally {
    btn.disabled = false;
  }
});

// ---------------------------------------------------------------- library
async function loadLibrary(refresh = false) {
  try {
    const data = await api(`/api/library${refresh ? "?refresh=1" : ""}`);
    libraryTracks = data.tracks || [];
    $("#music-dir").textContent = data.music_dir || "";
    $("#library-count").textContent = String(libraryTracks.length);
    renderLibrary();
    if (refresh) loadSources();
  } catch (error) {
    $("#library-body").innerHTML = `<tr><td colspan="6">Ошибка: ${escapeHtml(error.message)}</td></tr>`;
  }
}

function renderLibrary() {
  const filter = ($("#library-filter").value || "").trim().toLowerCase();
  const rows = libraryTracks.filter((t) => {
    if (!filter) return true;
    return [t.artist, t.title, t.file, t.source]
      .map((v) => String(v || "").toLowerCase())
      .some((v) => v.includes(filter));
  });
  const body = $("#library-body");
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="6" class="hint">Треков нет</td></tr>`;
    return;
  }
  body.innerHTML = rows
    .map(
      (t) => `
      <tr>
        <td>${escapeHtml(t.artist)}</td>
        <td>${escapeHtml(t.title)}</td>
        <td>${fmtDuration(t.duration)}</td>
        <td>${escapeHtml(t.source || "local")}</td>
        <td class="file">${escapeHtml(t.file)}</td>
        <td class="actions-cell">
          <button data-play="${escapeHtml(t.id)}" title="Воспроизвести">▶</button>
          <button class="danger" data-delete="${escapeHtml(t.id)}" title="Удалить в корзину">✕</button>
        </td>
      </tr>`
    )
    .join("");
}

$("#library-filter").addEventListener("input", renderLibrary);

$("#library-refresh-btn").addEventListener("click", () => loadLibrary(true));
$("#library-scan-btn").addEventListener("click", async () => {
  const btn = $("#library-scan-btn");
  btn.disabled = true;
  try {
    await api("/api/library/scan", { method: "POST" });
    await loadLibrary(false);
  } catch (error) {
    alert(`Не удалось перестроить манифест: ${error.message}`);
  } finally {
    btn.disabled = false;
  }
});

$("#library-body").addEventListener("click", async (event) => {
  const playBtn = event.target.closest("[data-play]");
  if (playBtn) {
    const id = playBtn.dataset.play;
    const track = libraryTracks.find((t) => t.id === id);
    if (!track) return;
    currentLibraryId = id;
    $("#now-playing").textContent = `${track.artist} — ${track.title}`;
    const audio = $("#library-audio");
    audio.src = `/api/library/${id}/stream`;
    audio.play().catch(() => {});
    return;
  }
  const deleteBtn = event.target.closest("[data-delete]");
  if (deleteBtn) {
    const id = deleteBtn.dataset.delete;
    const track = libraryTracks.find((t) => t.id === id);
    if (!track) return;
    if (!confirm(`Удалить «${track.artist} — ${track.title}»?\nФайл будет перемещён в корзину.`)) return;
    try {
      await api(`/api/library/${id}`, { method: "DELETE" });
      if (currentLibraryId === id) {
        $("#library-audio").pause();
        $("#library-audio").removeAttribute("src");
        $("#now-playing").textContent = "Ничего не играет";
        currentLibraryId = null;
      }
      await loadLibrary(false);
    } catch (error) {
      alert(`Не удалось удалить: ${error.message}`);
    }
  }
});

// ---------------------------------------------------------------- settings
async function loadSettings() {
  try {
    const data = await api("/api/settings");
    const form = $("#settings-form");
    const settings = data.settings || {};
    const keys = data.keys || Object.keys(settings);
    form.innerHTML = keys
      .map((key) => {
        const label = SETTING_LABELS[key] || key;
        const value = escapeHtml(settings[key] ?? "");
        return `<label>${escapeHtml(label)}
          <input type="text" data-setting="${escapeHtml(key)}" value="${value}">
        </label>`;
      })
      .join("");
  } catch (error) {
    $("#settings-status").textContent = `Ошибка: ${error.message}`;
  }
}

$("#settings-save-btn").addEventListener("click", async () => {
  const payload = {};
  document.querySelectorAll("#settings-form input[data-setting]").forEach((input) => {
    payload[input.dataset.setting] = input.value.trim();
  });
  const status = $("#settings-status");
  status.textContent = "Сохраняю...";
  try {
    await api("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    status.textContent = "Сохранено.";
    loadSources();
  } catch (error) {
    status.textContent = `Ошибка: ${error.message}`;
  }
});

async function loadSystemSettings() {
  try {
    const data = await api("/api/system");
    const fields = data.fields || {};
    const token = fields.VK_TOKEN || { configured: false, preview: "" };
    const ua = fields.VK_USER_AGENT || { configured: false, preview: "" };
    $("#sys-vk-token").placeholder = token.configured ? `сохранён (${token.preview})` : "не задан";
    $("#sys-vk-token-hint").textContent = token.configured
      ? "Токен уже сохранён. Оставь поле пустым, чтобы не менять."
      : "Токен не задан — войди в VK ниже или вставь токен вручную.";
    $("#sys-vk-ua").placeholder = ua.configured ? ua.preview : "не задан";
    $("#sys-vk-ua-hint").textContent = ua.configured ? "User-Agent сохранён." : "Заполняется автоматически при входе в VK.";
  } catch (error) {
    $("#system-status").textContent = `Ошибка: ${error.message}`;
  }
}

$("#system-save-btn").addEventListener("click", async () => {
  const payload = {};
  const token = $("#sys-vk-token").value.trim();
  const ua = $("#sys-vk-ua").value.trim();
  if (token) payload.VK_TOKEN = token;
  if (ua) payload.VK_USER_AGENT = ua;
  const status = $("#system-status");
  status.textContent = "Сохраняю...";
  try {
    await api("/api/system", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    $("#sys-vk-token").value = "";
    $("#sys-vk-ua").value = "";
    status.textContent = "Сохранено.";
    loadSystemSettings();
    loadSources();
  } catch (error) {
    status.textContent = `Ошибка: ${error.message}`;
  }
});

// ---------------------------------------------------------------- VK auth
$("#vk-auth-start").addEventListener("click", async () => {
  const login = $("#vk-login").value.trim();
  const password = $("#vk-password").value;
  if (!login) {
    appendLog("Укажи логин VK.", "#vk-auth-log");
    return;
  }
  $("#vk-auth-log").textContent = "";
  $("#vk-auth-prompt").classList.add("hidden");
  const btn = $("#vk-auth-start");
  btn.disabled = true;
  try {
    const session = await api("/api/auth/vk/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ login, password }),
    });
    vkAuthSession = session.id;
    vkAuthSource = new EventSource(`/api/auth/vk/${session.id}/events`);
    vkAuthSource.onmessage = (event) => {
      let data;
      try {
        data = JSON.parse(event.data);
      } catch {
        return;
      }
      if (data.type === "log") {
        appendLog(data.message, "#vk-auth-log");
      } else if (data.type === "input_required") {
        const prompt = $("#vk-auth-prompt");
        prompt.classList.remove("hidden");
        if (data.field === "code") {
          $("#vk-auth-prompt-text").textContent = "Введи код подтверждения из SMS:";
          $("#vk-auth-captcha").innerHTML = "";
        } else if (data.field === "captcha") {
          $("#vk-auth-prompt-text").textContent = "Введи текст с картинки:";
          $("#vk-auth-captcha").innerHTML = data.url
            ? `<a href="${escapeHtml(data.url)}" target="_blank" rel="noopener">Открыть капчу</a>`
            : "";
        }
        $("#vk-auth-input").value = "";
        $("#vk-auth-input").focus();
      } else if (data.type === "status") {
        btn.disabled = false;
        if (data.status === "done") {
          appendLog("Вход выполнен, токен сохранён.", "#vk-auth-log");
          loadSystemSettings();
          loadSources();
        } else {
          appendLog(`Ошибка входа: ${data.error || "неизвестная"}`, "#vk-auth-log");
        }
        $("#vk-auth-prompt").classList.add("hidden");
        if (vkAuthSource) vkAuthSource.close();
      }
    };
    vkAuthSource.addEventListener("end", () => {
      btn.disabled = false;
      if (vkAuthSource) vkAuthSource.close();
    });
    vkAuthSource.onerror = () => {
      btn.disabled = false;
      if (vkAuthSource) vkAuthSource.close();
    };
  } catch (error) {
    appendLog(`Ошибка: ${error.message}`, "#vk-auth-log");
    btn.disabled = false;
  }
});

$("#vk-auth-submit").addEventListener("click", async () => {
  if (!vkAuthSession) return;
  const value = $("#vk-auth-input").value.trim();
  if (!value) return;
  try {
    await api(`/api/auth/vk/${vkAuthSession}/input`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ value }),
    });
    $("#vk-auth-prompt").classList.add("hidden");
    $("#vk-auth-input").value = "";
  } catch (error) {
    appendLog(`Ошибка: ${error.message}`, "#vk-auth-log");
  }
});

// ---------------------------------------------------------------- init
loadSources();
loadLibrary(false).catch(() => {});

/* Общие утилиты прототипов проводника (ванильный JS, без зависимостей). */
(function () {
  "use strict";

  async function apiJson(url, opts) {
    const r = await fetch(url, opts);
    let data = {};
    try { data = await r.json(); } catch (_e) { /* ignore */ }
    if (!r.ok) throw new Error(data.detail || r.statusText || ("HTTP " + r.status));
    return data;
  }

  async function list(path, remember) {
    const qs = new URLSearchParams({ path: path || "", remember: remember ? "1" : "0" });
    return apiJson("/api/fs/list?" + qs.toString());
  }

  async function search(path, q, recursive) {
    const qs = new URLSearchParams({
      path: path || "", q: q || "", recursive: recursive ? "1" : "0",
    });
    return apiJson("/api/fs/search?" + qs.toString());
  }

  function fmtSize(bytes) {
    if (bytes === null || bytes === undefined) return "—";
    let n = Number(bytes);
    if (!isFinite(n)) return "—";
    const units = ["Б", "КБ", "МБ", "ГБ", "ТБ"];
    let u = 0;
    while (n >= 1024 && u < units.length - 1) { n /= 1024; u++; }
    return (u === 0 ? Math.round(n) : (n >= 10 ? n.toFixed(0) : n.toFixed(1))) + " " + units[u];
  }

  function fmtDate(mtime) {
    if (!mtime) return "—";
    const d = new Date(mtime * 1000);
    if (isNaN(d.getTime())) return "—";
    const p = (x) => String(x).padStart(2, "0");
    return `${p(d.getDate())}.${p(d.getMonth() + 1)}.${String(d.getFullYear()).slice(-2)} ${p(d.getHours())}:${p(d.getMinutes())}`;
  }

  function extOf(entry) {
    if (entry.is_dir) return "";
    return (entry.ext || "").toLowerCase().replace(/^\./, "");
  }

  function kindOf(entry) {
    if (entry.is_dir) return "folder";
    const e = extOf(entry);
    if (["png", "jpg", "jpeg", "gif", "bmp", "webp", "svg", "ico", "tif", "tiff", "heic"].includes(e)) return "image";
    if (["zip", "rar", "7z", "tar", "gz", "bz2", "xz", "iso"].includes(e)) return "archive";
    if (["mp3", "wav", "flac", "ogg", "m4a", "aac"].includes(e)) return "audio";
    if (["mp4", "mkv", "avi", "mov", "wmv", "webm", "mpg", "mpeg"].includes(e)) return "video";
    if (["pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "rtf", "odt", "ods"].includes(e)) return "doc";
    if (["txt", "md", "log", "csv", "ini", "cfg", "conf", "env"].includes(e)) return "text";
    if (["py", "js", "ts", "html", "htm", "css", "scss", "json", "yaml", "yml", "xml", "bat", "cmd", "ps1", "sh", "c", "cpp", "h", "hpp", "cs", "java", "go", "rs", "sql"].includes(e)) return "code";
    return "file";
  }

  function typeLabel(entry) {
    if (entry.is_dir) return "Папка";
    const e = extOf(entry);
    if (!e) return "Файл";
    const names = {
      png: "Изображение PNG", jpg: "Изображение JPEG", jpeg: "Изображение JPEG", gif: "Изображение GIF",
      bmp: "Изображение BMP", webp: "Изображение WebP", svg: "Изображение SVG",
      zip: "Архив ZIP", rar: "Архив RAR", "7z": "Архив 7-Zip", tar: "Архив TAR", gz: "Архив GZ",
      txt: "Текстовый документ", md: "Документ Markdown", pdf: "Документ PDF",
      doc: "Документ Word", docx: "Документ Word", xls: "Таблица Excel", xlsx: "Таблица Excel",
      py: "Скрипт Python", js: "Скрипт JavaScript", json: "JSON-файл", yaml: "YAML-файл", yml: "YAML-файл",
      bat: "Пакетный файл", exe: "Приложение", dll: "Библиотека DLL", mp4: "Видео MP4", mp3: "Аудио MP3",
    };
    return names[e] || (e.toUpperCase() + "-файл");
  }

  function iconSvg(kind, size) {
    const s = size || 24;
    const colors = {
      folder: "#e0a526", image: "#2f8f5b", archive: "#8a63d2", audio: "#d15c9a",
      video: "#2c74d6", doc: "#d9534f", text: "#64748b", code: "#0f766e", file: "#64748b",
    };
    const c = colors[kind] || colors.file;
    if (kind === "folder") {
      return `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path d="M3 7.5A2.5 2.5 0 0 1 5.5 5h4.2l1.6 2H18.5A2.5 2.5 0 0 1 21 9.5v7A2.5 2.5 0 0 1 18.5 19h-13A2.5 2.5 0 0 1 3 16.5v-9Z" fill="${c}"/>
        <path d="M3 10h18v6.5A2.5 2.5 0 0 1 18.5 19h-13A2.5 2.5 0 0 1 3 16.5V10Z" fill="#f0b949"/>
      </svg>`;
    }
    return `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M6 3.5h8l4 4V20a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4.5a1 1 0 0 1 1-1Z" fill="${c}" opacity="0.92"/>
      <path d="M14 3.5V8h4" fill="#ffffff" opacity="0.75"/>
    </svg>`;
  }

  function crumbs(path) {
    if (!path) return [];
    const isWin = /^[A-Za-z]:[\\/]/.test(path);
    if (isWin) {
      const root = path.slice(0, 3);
      const rest = path.slice(3).split(/[\\/]+/).filter(Boolean);
      const out = [{ name: root.replace(/\\$/, "") || root, path: root }];
      let cur = root;
      for (const seg of rest) {
        cur = cur.replace(/[\\/]$/, "") + "\\" + seg;
        out.push({ name: seg, path: cur });
      }
      return out;
    }
    const out = [{ name: "/", path: "/" }];
    let cur = "";
    for (const seg of path.split("/").filter(Boolean)) {
      cur += "/" + seg;
      out.push({ name: seg, path: cur });
    }
    return out;
  }

  function esc(s) {
    return String(s === null || s === undefined ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function basename(path) {
    if (!path) return "";
    const parts = String(path).split(/[\\/]+/).filter(Boolean);
    return parts.length ? parts[parts.length - 1] : path;
  }

  function debounce(fn, ms) {
    let t = null;
    return function () {
      const args = arguments;
      clearTimeout(t);
      t = setTimeout(() => fn.apply(null, args), ms);
    };
  }

  function sortEntries(entries, key, dir) {
    const mult = dir === "desc" ? -1 : 1;
    const arr = entries.slice();
    arr.sort((a, b) => {
      let av, bv;
      if (key === "name") { av = a.name; bv = b.name; }
      else if (key === "size") { av = a.is_dir ? -1 : (a.size || 0); bv = b.is_dir ? -1 : (b.size || 0); }
      else if (key === "mtime") { av = a.mtime || 0; bv = b.mtime || 0; }
      else if (key === "type") { av = a.is_dir ? "0" : (extOf(a) || "я"); bv = b.is_dir ? "0" : (extOf(b) || "я"); }
      else { av = a.name; bv = b.name; }
      if (key === "name" || key === "type") {
        av = String(av).toLocaleLowerCase("ru");
        bv = String(bv).toLocaleLowerCase("ru");
      }
      if (av < bv) return -1 * mult;
      if (av > bv) return 1 * mult;
      return a.name.localeCompare(b.name, "ru") * mult;
    });
    return arr;
  }

  window.FSProto = {
    list, search, fmtSize, fmtDate, kindOf, typeLabel, iconSvg, crumbs, esc, basename,
    debounce, sortEntries, extOf, apiJson,
  };
})();

/* Модальный серверный проводник (вариант A — таблица). Общий для tx/rx.
 *
 * FsPicker.open({
 *   mode: "files" | "folder",   // files: мультивыбор файлов/папок; folder: выбор одной папки
 *   initialPath: "",            // стартовая папка (пусто = last_path/default_folder/home)
 *   remember: true,             // запоминать last_path в settings.yaml (для передатчика)
 *   onSelect: function(paths) {} // массив выбранных путей
 * })
 */
(function () {
  "use strict";

  var active = null;

  function esc(s) {
    return String(s === null || s === undefined ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function fmtSize(bytes) {
    if (bytes === null || bytes === undefined) return "—";
    var n = Number(bytes);
    if (!isFinite(n)) return "—";
    var units = ["Б", "КБ", "МБ", "ГБ", "ТБ"];
    var u = 0;
    while (n >= 1024 && u < units.length - 1) { n /= 1024; u++; }
    return (u === 0 ? Math.round(n) : (n >= 10 ? n.toFixed(0) : n.toFixed(1))) + " " + units[u];
  }

  function fmtDate(mtime) {
    if (!mtime) return "—";
    var d = new Date(mtime * 1000);
    if (isNaN(d.getTime())) return "—";
    function p(x) { return String(x).padStart(2, "0"); }
    return p(d.getDate()) + "." + p(d.getMonth() + 1) + "." + String(d.getFullYear()).slice(-2) +
      " " + p(d.getHours()) + ":" + p(d.getMinutes());
  }

  function extOf(e) {
    if (e.is_dir) return "";
    return (e.ext || "").toLowerCase().replace(/^\./, "");
  }

  function kindOf(e) {
    if (e.is_dir) return "folder";
    var ex = extOf(e);
    if (["png", "jpg", "jpeg", "gif", "bmp", "webp", "svg", "ico", "tif", "tiff", "heic"].indexOf(ex) >= 0) return "image";
    if (["zip", "rar", "7z", "tar", "gz", "bz2", "xz", "iso"].indexOf(ex) >= 0) return "archive";
    if (["mp3", "wav", "flac", "ogg", "m4a", "aac"].indexOf(ex) >= 0) return "audio";
    if (["mp4", "mkv", "avi", "mov", "wmv", "webm", "mpg", "mpeg"].indexOf(ex) >= 0) return "video";
    if (["pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "rtf", "odt", "ods"].indexOf(ex) >= 0) return "doc";
    if (["txt", "md", "log", "csv", "ini", "cfg", "conf", "env"].indexOf(ex) >= 0) return "text";
    if (["py", "js", "ts", "html", "htm", "css", "scss", "json", "yaml", "yml", "xml", "bat", "cmd", "ps1", "sh", "c", "cpp", "h", "hpp", "cs", "java", "go", "rs", "sql"].indexOf(ex) >= 0) return "code";
    return "file";
  }

  function typeLabel(e) {
    if (e.is_dir) return "Папка";
    var ex = extOf(e);
    if (!ex) return "Файл";
    var names = {
      png: "Изображение PNG", jpg: "Изображение JPEG", jpeg: "Изображение JPEG", gif: "Изображение GIF",
      bmp: "Изображение BMP", webp: "Изображение WebP", svg: "Изображение SVG",
      zip: "Архив ZIP", rar: "Архив RAR", "7z": "Архив 7-Zip", tar: "Архив TAR", gz: "Архив GZ",
      txt: "Текстовый документ", md: "Документ Markdown", pdf: "Документ PDF",
      doc: "Документ Word", docx: "Документ Word", xls: "Таблица Excel", xlsx: "Таблица Excel",
      py: "Скрипт Python", js: "Скрипт JavaScript", json: "JSON-файл", yaml: "YAML-файл", yml: "YAML-файл",
      bat: "Пакетный файл", exe: "Приложение", dll: "Библиотека DLL", mp4: "Видео MP4", mp3: "Аудио MP3"
    };
    return names[ex] || (ex.toUpperCase() + "-файл");
  }

  function iconSvg(kind, size) {
    var s = size || 22;
    var colors = {
      folder: "#e0a526", image: "#2f8f5b", archive: "#8a63d2", audio: "#d15c9a",
      video: "#2c74d6", doc: "#d9534f", text: "#64748b", code: "#0f766e", file: "#64748b"
    };
    var c = colors[kind] || colors.file;
    if (kind === "folder") {
      return '<svg width="' + s + '" height="' + s + '" viewBox="0 0 24 24" fill="none" aria-hidden="true">' +
        '<path d="M3 7.5A2.5 2.5 0 0 1 5.5 5h4.2l1.6 2H18.5A2.5 2.5 0 0 1 21 9.5v7A2.5 2.5 0 0 1 18.5 19h-13A2.5 2.5 0 0 1 3 16.5v-9Z" fill="' + c + '"/>' +
        '<path d="M3 10h18v6.5A2.5 2.5 0 0 1 18.5 19h-13A2.5 2.5 0 0 1 3 16.5V10Z" fill="#f0b949"/></svg>';
    }
    return '<svg width="' + s + '" height="' + s + '" viewBox="0 0 24 24" fill="none" aria-hidden="true">' +
      '<path d="M6 3.5h8l4 4V20a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4.5a1 1 0 0 1 1-1Z" fill="' + c + '" opacity="0.92"/>' +
      '<path d="M14 3.5V8h4" fill="#ffffff" opacity="0.75"/></svg>';
  }

  function crumbs(path) {
    if (!path) return [];
    if (/^[A-Za-z]:[\\/]/.test(path)) {
      var root = path.slice(0, 3);
      var rest = path.slice(3).split(/[\\/]+/).filter(Boolean);
      var out = [{ name: root.replace(/\\$/, "") || root, path: root }];
      var cur = root;
      rest.forEach(function (seg) {
        cur = cur.replace(/[\\/]$/, "") + "\\" + seg;
        out.push({ name: seg, path: cur });
      });
      return out;
    }
    var out2 = [{ name: "/", path: "/" }];
    var cur2 = "";
    path.split("/").filter(Boolean).forEach(function (seg) {
      cur2 += "/" + seg;
      out2.push({ name: seg, path: cur2 });
    });
    return out2;
  }

  function basename(path) {
    if (!path) return "";
    var parts = String(path).split(/[\\/]+/).filter(Boolean);
    return parts.length ? parts[parts.length - 1] : path;
  }

  function sortEntries(entries, key, dir) {
    var mult = dir === "desc" ? -1 : 1;
    var arr = entries.slice();
    arr.sort(function (a, b) {
      var av, bv;
      if (key === "size") { av = a.is_dir ? -1 : (a.size || 0); bv = b.is_dir ? -1 : (b.size || 0); }
      else if (key === "mtime") { av = a.mtime || 0; bv = b.mtime || 0; }
      else if (key === "type") { av = a.is_dir ? "0" : (extOf(a) || "я"); bv = b.is_dir ? "0" : (extOf(b) || "я"); }
      else { av = a.name; bv = b.name; }
      if (key === "name" || key === "type") {
        av = String(av).toLocaleLowerCase("ru");
        bv = String(bv).toLocaleLowerCase("ru");
      }
      if (av < bv) return -1 * mult;
      if (av > bv) return 1 * mult;
      return String(a.name).localeCompare(String(b.name), "ru") * mult;
    });
    return arr;
  }

  function debounce(fn, ms) {
    var t = null;
    return function () {
      var args = arguments;
      clearTimeout(t);
      t = setTimeout(function () { fn.apply(null, args); }, ms);
    };
  }

  function fetchJson(url) {
    return fetch(url).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (data) {
        if (!r.ok) throw new Error(data.detail || r.statusText || ("HTTP " + r.status));
        return data;
      });
    });
  }

  function open(opts) {
    opts = opts || {};
    if (active) active.close();
    var mode = opts.mode === "folder" ? "folder" : "files";
    var remember = opts.remember !== false && mode === "files";
    var onSelect = typeof opts.onSelect === "function" ? opts.onSelect : function () {};

    var overlay = document.createElement("div");
    overlay.className = "fsp-overlay" + (mode === "folder" ? " fsp-folder-mode" : "");
    overlay.innerHTML =
      '<div class="fsp-window" role="dialog" aria-modal="true" aria-label="' + (mode === "folder" ? "Выбор папки" : "Выбор файлов и папок") + '">' +
      '  <div class="fsp-titlebar">' +
      '    <h1>' + (mode === "folder" ? "Выбор папки" : "Выбор файлов и папок") + '</h1>' +
      '    <span class="fsp-sub">' + (mode === "folder" ? "папка приёма" : "серверный проводник") + '</span>' +
      '    <div class="fsp-grow"></div>' +
      '    <label class="fsp-search-opts" title="Искать в подпапках текущей папки"><input type="checkbox" data-el="recursive"> в подпапках</label>' +
      '    <div class="fsp-search-box">' +
      '      <span class="fsp-mag">⌕</span>' +
      '      <input data-el="search" type="text" placeholder="Поиск по имени…" spellcheck="false" autocomplete="off">' +
      '      <button class="fsp-clear" data-el="searchClear" type="button" title="Очистить поиск">×</button>' +
      '    </div>' +
      '    <button class="fsp-close" data-el="close" type="button" title="Закрыть (Esc)">×</button>' +
      '  </div>' +
      '  <div class="fsp-toolbar">' +
      '    <button class="fsp-btn fsp-icon-btn" data-el="upBtn" type="button" title="Наверх">↑</button>' +
      '    <div class="fsp-crumbs" data-el="crumbs"></div>' +
      '    <input class="fsp-addr-input" data-el="addrInput" style="display:none" spellcheck="false" autocomplete="off">' +
      '    <button class="fsp-btn fsp-icon-btn" data-el="addrBtn" type="button" title="Ввести путь вручную">✎</button>' +
      '    <button class="fsp-btn fsp-icon-btn" data-el="refreshBtn" type="button" title="Обновить">⟳</button>' +
      '    <div class="fsp-drives" data-el="drives"></div>' +
      '  </div>' +
      '  <div class="fsp-banner" data-el="banner"></div>' +
      '  <div class="fsp-error" data-el="error"></div>' +
      '  <div class="fsp-table-wrap">' +
      '    <table>' +
      '      <colgroup><col class="fsp-c-check"><col class="fsp-c-name"><col class="fsp-c-size"><col class="fsp-c-date"><col class="fsp-c-type"></colgroup>' +
      '      <thead><tr>' +
      '        <th class="fsp-check"></th>' +
      '        <th data-key="name"><button class="fsp-th-btn" type="button">Имя <span class="fsp-arrow"></span></button></th>' +
      '        <th data-key="size"><button class="fsp-th-btn" type="button">Размер <span class="fsp-arrow"></span></button></th>' +
      '        <th data-key="mtime"><button class="fsp-th-btn" type="button">Изменён <span class="fsp-arrow"></span></button></th>' +
      '        <th data-key="type"><button class="fsp-th-btn" type="button">Тип <span class="fsp-arrow"></span></button></th>' +
      '      </tr></thead>' +
      '      <tbody data-el="tbody"></tbody>' +
      '    </table>' +
      '    <div class="fsp-empty" data-el="empty" style="display:none"></div>' +
      '  </div>' +
      '  <div class="fsp-footer">' +
      '    <span class="fsp-sel-info" data-el="selInfo"></span>' +
      '    <button class="fsp-btn fsp-ghost" data-el="clearSel" type="button" disabled>Очистить выбор</button>' +
      '    <div class="fsp-grow"></div>' +
      '    <button class="fsp-btn" data-el="addFolder" type="button">Добавить текущую папку</button>' +
      '    <button class="fsp-btn fsp-primary" data-el="addSel" type="button" disabled>Добавить выбранные</button>' +
      '  </div>' +
      '</div>';

    document.body.appendChild(overlay);

    function el(name) { return overlay.querySelector('[data-el="' + name + '"]'); }

    var ui = {
      recursive: el("recursive"), search: el("search"), searchClear: el("searchClear"),
      close: el("close"), upBtn: el("upBtn"), crumbs: el("crumbs"), addrInput: el("addrInput"),
      addrBtn: el("addrBtn"), refreshBtn: el("refreshBtn"), drives: el("drives"),
      banner: el("banner"), error: el("error"), tbody: el("tbody"), empty: el("empty"),
      selInfo: el("selInfo"), clearSel: el("clearSel"), addFolder: el("addFolder"), addSel: el("addSel")
    };

    if (mode === "folder") {
      ui.clearSel.style.display = "none";
      ui.addFolder.style.display = "none";
      ui.addSel.textContent = "Выбрать эту папку";
    }

    var curPath = "";
    var parentPath = null;
    var roots = [];
    var entries = [];
    var selected = new Map();
    var sortKey = "name", sortDir = "asc";
    var query = "", searchMode = false, recursive = false;
    var loading = false, error = "";
    var loadSeq = 0;
    var closed = false;

    function apiList(path, rememberFlag) {
      var qs = new URLSearchParams({ path: path || "", remember: rememberFlag ? "1" : "0" });
      return fetchJson("/api/fs/list?" + qs.toString());
    }
    function apiSearch(path, q, rec) {
      var qs = new URLSearchParams({ path: path || "", q: q || "", recursive: rec ? "1" : "0" });
      return fetchJson("/api/fs/search?" + qs.toString());
    }

    function load(path, rem) {
      if (closed) return;
      var seq = ++loadSeq;
      loading = true; error = "";
      render();
      // для начального пустого пути backend сам возьмёт last_path, remember не нужен
      var callRemember = remember && rem !== false && !!(path && String(path).trim());
      apiList(path, callRemember).then(function (d) {
        if (seq !== loadSeq || closed) return;
        curPath = d.path;
        parentPath = d.parent;
        roots = d.roots || [];
        entries = d.entries || [];
        searchMode = false; query = "";
        ui.search.value = "";
        ui.searchClear.style.display = "none";
        loading = false;
        render();
      }).catch(function (e) {
        if (seq !== loadSeq || closed) return;
        error = e.message || String(e);
        loading = false;
        render();
      });
    }

    var runSearch = debounce(function () {
      var q = ui.search.value.trim();
      ui.searchClear.style.display = q ? "block" : "none";
      if (!q) { searchMode = false; query = ""; render(); return; }
      var seq = ++loadSeq;
      loading = true; error = "";
      render();
      apiSearch(curPath, q, recursive).then(function (d) {
        if (seq !== loadSeq || closed) return;
        entries = d.entries || [];
        searchMode = true; query = q;
        loading = false;
        render();
      }).catch(function (e) {
        if (seq !== loadSeq || closed) return;
        error = e.message || String(e);
        loading = false;
        render();
      });
    }, 220);

    function selectedSize() {
      var total = 0;
      selected.forEach(function (e) { total += e.is_dir ? 0 : (e.size || 0); });
      return total;
    }

    function toggleSelected(e) {
      if (selected.has(e.path)) selected.delete(e.path);
      else selected.set(e.path, { path: e.path, name: e.name, is_dir: e.is_dir, size: e.size || 0 });
      render();
    }

    function renderDrives() {
      ui.drives.innerHTML = "";
      roots.forEach(function (r) {
        var b = document.createElement("button");
        b.type = "button";
        b.textContent = r.name;
        b.title = r.path;
        b.onclick = function () { load(r.path, remember); };
        ui.drives.appendChild(b);
      });
    }

    function renderCrumbs() {
      ui.crumbs.innerHTML = "";
      var parts = crumbs(curPath);
      parts.forEach(function (c, i) {
        if (i > 0) {
          var s = document.createElement("span");
          s.className = "fsp-sep"; s.textContent = "›";
          ui.crumbs.appendChild(s);
        }
        var b = document.createElement("button");
        b.type = "button";
        b.textContent = c.name;
        b.title = c.path;
        if (i === parts.length - 1) b.className = "fsp-current";
        b.onclick = function () { load(c.path, remember); };
        ui.crumbs.appendChild(b);
      });
      ui.upBtn.disabled = !parentPath;
    }

    function renderBanner() {
      if (searchMode && query) {
        ui.banner.innerHTML = "Поиск «" + esc(query) + "» " +
          (recursive ? "в подпапках" : "в текущей папке") + ": найдено " + entries.length +
          ' <button class="fsp-btn fsp-ghost" type="button" style="height:24px;margin-left:8px" data-act="resetSearch">сбросить</button>';
        ui.banner.classList.add("show");
        var rb = ui.banner.querySelector('[data-act="resetSearch"]');
        if (rb) rb.onclick = function () { ui.search.value = ""; runSearch(); };
      } else {
        ui.banner.classList.remove("show");
        ui.banner.innerHTML = "";
      }
    }

    function render() {
      if (closed) return;
      ui.error.classList.toggle("show", !!error);
      ui.error.textContent = error ? ("Ошибка: " + error) : "";
      renderDrives();
      renderCrumbs();
      renderBanner();

      var sorted = sortEntries(entries, sortKey, sortDir);
      overlay.querySelectorAll("thead th[data-key]").forEach(function (th) {
        var arrow = th.querySelector(".fsp-arrow");
        if (!arrow) return;
        arrow.textContent = th.dataset.key === sortKey ? (sortDir === "asc" ? "▲" : "▼") : "";
      });

      ui.tbody.innerHTML = "";
      if (loading) {
        ui.empty.style.display = "flex";
        ui.empty.innerHTML = '<div class="fsp-spinner"></div><div>Загрузка…</div>';
      } else if (error) {
        ui.empty.style.display = "flex";
        ui.empty.innerHTML = '<div class="fsp-big">⚠</div><div>Не удалось открыть папку</div>';
      } else if (!sorted.length) {
        ui.empty.style.display = "flex";
        ui.empty.innerHTML = searchMode
          ? '<div class="fsp-big">⌕</div><div>Ничего не найдено</div>'
          : '<div class="fsp-big">∅</div><div>Папка пуста</div>';
      } else {
        ui.empty.style.display = "none";
        sorted.forEach(function (e) {
          var tr = document.createElement("tr");
          var isSel = selected.has(e.path);
          if (isSel) tr.className = "fsp-selected";
          if (e.is_dir) tr.classList.add("fsp-dir-row");
          tr.dataset.path = e.path;

          var tdCheck = document.createElement("td");
          tdCheck.className = "fsp-check";
          if (mode === "files") {
            var cb = document.createElement("input");
            cb.type = "checkbox";
            cb.checked = isSel;
            cb.onclick = function (ev) { ev.stopPropagation(); toggleSelected(e); };
            tdCheck.appendChild(cb);
          }

          var tdName = document.createElement("td");
          var wrap = document.createElement("div");
          wrap.className = "fsp-name-cell";
          wrap.innerHTML = iconSvg(kindOf(e), 22);
          var main = document.createElement("span");
          main.className = "fsp-name-main";
          main.textContent = e.name;
          wrap.appendChild(main);
          if (searchMode && e.rel) {
            var sub = document.createElement("span");
            sub.className = "fsp-name-sub";
            sub.textContent = "· " + e.rel;
            wrap.appendChild(sub);
          }
          tdName.appendChild(wrap);

          var tdSize = document.createElement("td");
          tdSize.className = "fsp-dim";
          tdSize.textContent = e.is_dir ? "—" : fmtSize(e.size);
          var tdDate = document.createElement("td");
          tdDate.className = "fsp-dim";
          tdDate.textContent = fmtDate(e.mtime);
          var tdType = document.createElement("td");
          tdType.className = "fsp-dim";
          tdType.textContent = typeLabel(e);

          tr.append(tdCheck, tdName, tdSize, tdDate, tdType);
          if (mode === "folder") {
            if (e.is_dir) {
              tr.addEventListener("click", function () { load(e.path, remember); });
            }
          } else {
            tr.addEventListener("click", function (ev) {
              if (ev.target.closest("input")) return;
              toggleSelected(e);
            });
            tr.addEventListener("dblclick", function (ev) {
              if (ev.target.closest("input")) return;
              if (e.is_dir) load(e.path, remember);
            });
          }
          ui.tbody.appendChild(tr);
        });
      }

      if (mode === "folder") {
        ui.selInfo.innerHTML = "Текущая папка: <b>" + esc(curPath || "…") + "</b>";
        ui.addSel.disabled = !curPath;
      } else {
        var n = selected.size;
        ui.selInfo.innerHTML = "Выбрано: <b>" + n + "</b>" + (n ? " · " + fmtSize(selectedSize()) : "");
        ui.clearSel.disabled = n === 0;
        ui.addSel.disabled = n === 0;
        ui.addSel.textContent = n ? "Добавить выбранные (" + n + ")" : "Добавить выбранные";
      }
    }

    function close() {
      if (closed) return;
      closed = true;
      document.removeEventListener("keydown", onKey);
      try { overlay.remove(); } catch (_e) {}
      if (active === api) active = null;
    }

    function finish(paths) {
      if (closed) return;
      try { onSelect(paths); } finally { close(); }
    }

    function onKey(ev) {
      if (ev.key === "Escape") {
        if (ui.addrInput.style.display !== "none") {
          ui.addrInput.style.display = "none";
          ui.crumbs.style.display = "flex";
        } else {
          close();
        }
        ev.preventDefault();
      }
    }
    document.addEventListener("keydown", onKey);

    // --- события ---
    ui.close.onclick = close;
    overlay.addEventListener("mousedown", function (ev) {
      if (ev.target === overlay) close();
    });
    ui.upBtn.onclick = function () { if (parentPath) load(parentPath, remember); };
    ui.refreshBtn.onclick = function () { load(curPath, false); };
    ui.addrBtn.onclick = function () {
      if (ui.addrInput.style.display === "none") {
        ui.addrInput.value = curPath;
        ui.addrInput.style.display = "block";
        ui.crumbs.style.display = "none";
        ui.addrInput.focus();
        ui.addrInput.select();
      } else {
        ui.addrInput.style.display = "none";
        ui.crumbs.style.display = "flex";
      }
    };
    ui.addrInput.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter") {
        var v = ev.target.value.trim();
        ev.target.style.display = "none";
        ui.crumbs.style.display = "flex";
        if (v) load(v, remember);
      } else if (ev.key === "Escape") {
        ev.target.style.display = "none";
        ui.crumbs.style.display = "flex";
        ev.stopPropagation();
      }
    });
    ui.search.addEventListener("input", runSearch);
    ui.search.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") {
        if (ui.search.value) { ui.search.value = ""; ui.searchClear.style.display = "none"; searchMode = false; query = ""; render(); }
        else close();
        ev.stopPropagation();
      }
    });
    ui.searchClear.onclick = function () { ui.search.value = ""; runSearch(); };
    ui.recursive.addEventListener("change", function (ev) {
      recursive = ev.target.checked;
      if (ui.search.value.trim()) runSearch();
    });
    overlay.querySelectorAll("thead th[data-key] .fsp-th-btn").forEach(function (btn) {
      btn.onclick = function () {
        var key = btn.parentElement.dataset.key;
        if (sortKey === key) sortDir = sortDir === "asc" ? "desc" : "asc";
        else { sortKey = key; sortDir = "asc"; }
        render();
      };
    });
    ui.clearSel.onclick = function () { selected.clear(); render(); };
    ui.addFolder.onclick = function () {
      if (!curPath) return;
      selected.set(curPath, { path: curPath, name: basename(curPath) || curPath, is_dir: true, size: 0, mtime: null });
      render();
    };
    ui.addSel.onclick = function () {
      if (mode === "folder") {
        if (curPath) finish([curPath]);
      } else {
        if (selected.size) finish(Array.from(selected.keys()));
      }
    };

    var api = { close: close };
    active = api;

    var startPath = (opts.initialPath || "").trim();
    load(startPath, false);
    return api;
  }

  window.FsPicker = { open: open };
})();

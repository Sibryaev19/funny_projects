// DOM UI: join screen, HUD, right info panel, side menu, admin modal, overlays, toasts.
import {
  clsInfo, weaponInfo, itemInfo, abilityOf, superOf, superMax,
} from './content.js';
import { drawClassPreview } from './render.js';
import { isEditable } from './input.js';
import {
  ACTIONS, getBinding, setBinding, resetBindings, keyLabel, actionLabel, onChange,
} from './keybinds.js';

let meta = null;
let handlers = {};
let inGame = false;
let menuOpen = false;
let modalOpen = false;
let lastCs = null;
let wasDefeat = false;
let adminRows = new Map();
let adminOrderKey = '';
let menuClassKey = '';
let statsKey = '';
let gearKey = '';
let capturingAction = null;
let keybindsBuilt = false;

const $ = (id) => document.getElementById(id);

function fmtTime(sec) {
  sec = Math.max(0, Math.floor(sec || 0));
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${m}:${String(s).padStart(2, '0')}`;
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

function roomLabel(room) {
  if (!room) return { name: 'Комната', sub: '' };
  let name = 'Комната';
  if (room.type === 'start') name = 'Стартовая комната';
  else if (room.type === 'enemy') name = 'Комната с врагами';
  else if (room.type === 'boss') name = 'Логово босса';
  else if (room.type === 'safe') {
    if (room.subtype === 'shop') name = 'Магазин';
    else if (room.subtype === 'supplies') name = 'Припасы';
    else if (room.subtype === 'object') name = 'Комната-объект';
    else name = 'Безопасная комната';
  }
  const sub = `глубина ${room.depth}`;
  return { name, sub };
}

function renderKeybinds() {
  const box = $('keybinds-list');
  if (!box) return;
  box.innerHTML = '';
  for (const a of ACTIONS) {
    const row = document.createElement('div');
    row.className = 'keybind-row';
    const label = document.createElement('span');
    label.textContent = a.label;
    const btn = document.createElement('button');
    btn.className = 'btn small keybind-btn';
    btn.dataset.action = a.id;
    const isCap = capturingAction === a.id;
    btn.textContent = isCap ? 'Нажмите клавишу…' : keyLabel(getBinding(a.id));
    if (isCap) btn.classList.add('capturing');
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      capturingAction = a.id;
      const msg = $('keybinds-msg');
      if (msg) msg.textContent = 'Нажмите новую клавишу (Esc — отмена)';
      renderKeybinds();
      btn.blur?.();
    });
    row.appendChild(label);
    row.appendChild(btn);
    box.appendChild(row);
  }
}

function refreshHints() {
  const box = $('side-hints');
  if (!box) return;
  const K = (action) => `<span class="key">${escapeHtml(keyLabel(getBinding(action)))}</span>`;
  box.innerHTML = `
    <div>${K('moveUp')} ${K('moveLeft')} ${K('moveDown')} ${K('moveRight')} — движение</div>
    <div><span class="key">мышь</span> — прицел, <span class="key">ЛКМ</span> — атака</div>
    <div>${K('ability')} / <span class="key">ПКМ</span> — способность</div>
    <div>${K('super')} — супер-способность</div>
    <div>${K('use')} — подобрать / открыть / купить</div>
    <div>${K('swap')} — сменить оружие, ${K('item')} — предмет</div>
    <div><span class="key">Tab</span> — меню</div>
  `;
}

function updateKeyLabels() {
  document.querySelectorAll('[data-bind]').forEach((el) => {
    el.textContent = keyLabel(getBinding(el.dataset.bind));
  });
  refreshHints();
  if (menuOpen) renderKeybinds();
}

function handleCaptureKey(e) {
  if (!capturingAction) return false;
  e.preventDefault();
  e.stopPropagation();
  if (e.code === 'Escape') {
    capturingAction = null;
    const msg = $('keybinds-msg');
    if (msg) msg.textContent = 'Отменено';
    renderKeybinds();
    return true;
  }
  if (e.code === 'Tab') {
    const msg = $('keybinds-msg');
    if (msg) msg.textContent = 'Tab занят меню';
    return true;
  }
  const action = capturingAction;
  capturingAction = null;
  const conflict = setBinding(action, e.code);
  const msg = $('keybinds-msg');
  if (msg) {
    msg.textContent = conflict
      ? `Обмен с «${actionLabel(conflict)}»`
      : 'Сохранено';
  }
  updateKeyLabels();
  renderKeybinds();
  return true;
}

export function init(metaArg, h) {
  meta = metaArg;
  handlers = h || {};

  // ---- class cards ----
  const cards = $('class-cards');
  cards.innerHTML = '';
  const keys = Object.keys(meta.classes);
  if (!keys.includes(selectedCls)) selectedCls = keys[0] || 'knight';
  for (const key of keys) {
    const c = meta.classes[key];
    const ab = meta.abilities[c.ability] || {};
    const su = meta.supers[c.super] || {};
    const card = document.createElement('div');
    card.className = 'class-card' + (key === selectedCls ? ' selected' : '');
    card.dataset.cls = key;
    card.innerHTML = `
      <canvas width="72" height="72"></canvas>
      <div class="class-name">${escapeHtml(c.name)}</div>
      <div class="class-stats">HP ${c.hp} · БР ${c.armor} · ${c.speed}</div>
      <div class="class-txt"><b>${escapeHtml(ab.name || '')}:</b> ${escapeHtml(ab.desc || '')}</div>
      <div class="class-txt sup"><b>Супер «${escapeHtml(su.name || '')}»:</b> ${escapeHtml(su.desc || '')}</div>
    `;
    card.addEventListener('click', () => selectClass(key));
    cards.appendChild(card);
    const cv = card.querySelector('canvas');
    drawClassPreview(cv, key);
  }

  // ---- join ----
  $('join-btn').addEventListener('click', submitJoin);
  $('nick-input').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); submitJoin(); }
  });

  // ---- menu / buttons ----
  $('menu-btn').addEventListener('click', () => toggleMenu(!menuOpen));
  $('menu-close').addEventListener('click', () => toggleMenu(false));
  $('restart-btn').addEventListener('click', () => {
    if (handlers.onRestart) handlers.onRestart();
  });
  $('players-btn').addEventListener('click', openPlayersModal);
  $('players-close').addEventListener('click', closePlayersModal);
  $('defeat-restart-btn').addEventListener('click', () => {
    if (handlers.onRestart) handlers.onRestart();
  });
  $('reload-btn').addEventListener('click', () => window.location.reload());
  $('exit-btn').addEventListener('click', () => {
    if (handlers.onExit) handlers.onExit();
    else window.location.reload();
  });
  $('keybinds-reset').addEventListener('click', () => {
    capturingAction = null;
    resetBindings();
    const msg = $('keybinds-msg');
    if (msg) msg.textContent = 'Клавиши сброшены';
    updateKeyLabels();
    renderKeybinds();
  });

  window.addEventListener('keydown', (e) => {
    if (capturingAction) {
      handleCaptureKey(e);
      return;
    }
    if (!inGame) return;
    if (e.code === 'Tab') {
      if (isEditable(e.target)) return;
      e.preventDefault();
      if (modalOpen) return;
      toggleMenu(!menuOpen);
    } else if (e.code === 'Escape') {
      if (modalOpen) closePlayersModal();
      else if (menuOpen) toggleMenu(false);
    }
  }, true);

  onChange(() => updateKeyLabels());
  updateKeyLabels();
  refreshHints();
}

let selectedCls = 'knight';
let joinBusy = false;

function selectClass(key) {
  selectedCls = key;
  document.querySelectorAll('.class-card').forEach((el) => {
    el.classList.toggle('selected', el.dataset.cls === key);
  });
}

function submitJoin() {
  if (joinBusy) return;
  const input = $('nick-input');
  const name = input.value.trim();
  if (!name) {
    setJoinError('Введите ник');
    input.focus();
    return;
  }
  setJoinError('');
  joinBusy = true;
  $('join-btn').disabled = true;
  $('join-btn').textContent = 'Подключение…';
  if (handlers.onJoin) handlers.onJoin(name, selectedCls);
}

export function joinFailed(msg) {
  joinBusy = false;
  $('join-btn').disabled = false;
  $('join-btn').textContent = 'Войти в подземелье';
  setJoinError(msg || 'Не удалось подключиться');
}

export function setJoinError(msg) {
  $('join-error').textContent = msg || '';
}

export function enterGame(hello) {
  inGame = true;
  $('join-screen').classList.add('hidden');
  $('hud').classList.remove('hidden');
  $('side-panel').classList.remove('hidden');
  $('disconnect-overlay').classList.add('hidden');
  if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
  lastCs = null;
  wasDefeat = false;
  adminRows = new Map();
  adminOrderKey = '';
  menuClassKey = '';
  statsKey = '';
  gearKey = '';
  capturingAction = null;
  toggleMenu(false);
  closePlayersModal();
  updateCreatorSections(false);
  updateClassInfo(hello.cls);
  refreshHints();
  updateKeyLabels();
}

export function showDisconnect(msg) {
  $('disconnect-msg').textContent = msg || 'Соединение с сервером прервано.';
  $('disconnect-overlay').classList.remove('hidden');
  $('hud').classList.add('hidden');
  $('side-panel').classList.add('hidden');
  $('side-menu').classList.add('hidden');
  $('players-modal').classList.add('hidden');
  menuOpen = false;
  modalOpen = false;
}

export function toast(text) {
  if (!text) return;
  const box = $('toasts');
  while (box.children.length >= 6) box.removeChild(box.firstChild);
  const el = document.createElement('div');
  el.className = 'toast';
  el.textContent = text;
  box.appendChild(el);
  setTimeout(() => el.classList.add('fade'), 2200);
  setTimeout(() => { if (el.parentNode) el.parentNode.removeChild(el); }, 2700);
}

function setBar(id, frac) {
  $(id).style.width = `${Math.max(0, Math.min(1, frac)) * 100}%`;
}

function updateCreatorSections(isCreator) {
  document.querySelectorAll('.creator-only').forEach((el) => {
    el.classList.toggle('hidden', !isCreator);
  });
}

function updateClassInfo(clsKey) {
  if (menuClassKey === clsKey) return;
  menuClassKey = clsKey;
  const c = clsInfo(clsKey);
  if (!c) return;
  const ab = abilityOf(clsKey) || {};
  const su = superOf(clsKey) || {};
  $('side-class').innerHTML = `
    <b>${escapeHtml(c.name)}</b>
    <div class="muted" style="margin:3px 0 5px">HP ${c.hp} · Броня ${c.armor} · Скорость ${c.speed}</div>
    <div>${escapeHtml(c.desc)}</div>
  `;
  $('side-ability').innerHTML = `<b>${escapeHtml(ab.name || '')}:</b> ${escapeHtml(ab.desc || '')}`;
  $('side-super').innerHTML = `<b>Супер «${escapeHtml(su.name || '')}»:</b> ${escapeHtml(su.desc || '')}`;
}

function renderStats(stats) {
  const st = stats || {};
  const key = `${st.kills}|${st.deaths}|${st.rooms_cleared}|${st.bosses_killed}|${st.best_depth}|${Math.floor(st.play_seconds || 0)}`;
  if (key === statsKey) return;
  statsKey = key;
  $('st-kills').textContent = st.kills ?? 0;
  $('st-deaths').textContent = st.deaths ?? 0;
  $('st-rooms').textContent = st.rooms_cleared ?? 0;
  $('st-bosses').textContent = st.bosses_killed ?? 0;
  $('st-depth').textContent = st.best_depth ?? 0;
  $('st-time').textContent = fmtTime(st.play_seconds);
}

function renderGear(you) {
  const weapons = you.weapons || [null, null];
  const key = `${weapons[0]}|${weapons[1]}|${you.slot}|${you.item}`;
  if (key === gearKey) return;
  gearKey = key;
  const parts = [];
  for (let i = 0; i < 2; i++) {
    const wid = weapons[i];
    const w = weaponInfo(wid);
    const active = you.slot === i ? ' active' : '';
    if (w) {
      const metaLine = `${w.kind === 'melee' ? 'ближний бой' : 'стрельба'} · урон ${w.damage} · энергия ${w.energy_cost}`;
      parts.push(`<div class="gear-item${active}">
        <div class="gname">${i + 1}. ${escapeHtml(w.name)} ${you.slot === i ? '•' : ''}</div>
        <div class="gmeta">${escapeHtml(metaLine)}</div>
        <div class="gdesc">${escapeHtml(w.desc || '')}</div>
      </div>`);
    } else {
      parts.push(`<div class="gear-item${active}">
        <div class="gname">${i + 1}. Пусто</div>
        <div class="gdesc">Найдите оружие в сундуке, магазине или с босса</div>
      </div>`);
    }
  }
  const it = itemInfo(you.item);
  if (it) {
    parts.push(`<div class="gear-item">
      <div class="gname">Предмет: ${escapeHtml(it.name)}</div>
      <div class="gdesc">${escapeHtml(it.desc || '')}</div>
    </div>`);
  } else {
    parts.push(`<div class="gear-item">
      <div class="gname">Предмет: пусто</div>
      <div class="gdesc">Купите или найдите предмет (клавиша использования — в подсказках)</div>
    </div>`);
  }
  $('side-gear').innerHTML = parts.join('');
}

function toggleMenu(open) {
  menuOpen = !!open;
  $('side-menu').classList.toggle('hidden', !menuOpen);
  if (menuOpen) {
    const msg = $('keybinds-msg');
    if (msg) msg.textContent = '';
    renderKeybinds();
    if (lastCs) refreshMenu();
  } else {
    capturingAction = null;
  }
}

function refreshMenu() {
  if (!lastCs || !lastCs.latest) return;
  const you = lastCs.latest.you || {};
  renderStats(you.stats || {});
  updateClassInfo(lastCs.cls);
}

function openPlayersModal() {
  if (!lastCs || lastCs.creatorId !== lastCs.myId) return;
  modalOpen = true;
  $('players-modal').classList.remove('hidden');
  if (lastCs.adminPlayers) updateAdminPlayers(lastCs.adminPlayers);
}

function closePlayersModal() {
  modalOpen = false;
  $('players-modal').classList.add('hidden');
}

function updateAdminPlayers(list) {
  if (!modalOpen) return;
  list = list || [];
  const orderKey = list.map((p) => p.id).join(',');
  if (orderKey !== adminOrderKey) {
    adminOrderKey = orderKey;
    adminRows = new Map();
    const box = $('players-list');
    box.innerHTML = '';
    for (const p of list) {
      const cls = meta.classes[p.cl] || {};
      const row = document.createElement('div');
      row.className = 'ptable prow';
      row.dataset.id = p.id;
      row.innerHTML = `
        <span class="pname">${escapeHtml(p.n)} <small>${escapeHtml(cls.name || p.cl)}</small></span>
        <input type="number" data-field="hp" step="1" min="0">
        <input type="number" data-field="coins" step="1" min="0">
        <input type="number" data-field="energy" step="1" min="0">
        <button class="btn">Применить</button>
      `;
      const inputs = {
        hp: row.querySelector('input[data-field="hp"]'),
        coins: row.querySelector('input[data-field="coins"]'),
        energy: row.querySelector('input[data-field="energy"]'),
      };
      for (const k of ['hp', 'coins', 'energy']) {
        inputs[k].addEventListener('input', () => { inputs[k].dataset.dirty = '1'; });
      }
      const btn = row.querySelector('button');
      btn.addEventListener('click', () => {
        const vals = {};
        for (const k of ['hp', 'coins', 'energy']) {
          const v = Number(inputs[k].value);
          if (inputs[k].value !== '' && Number.isFinite(v)) vals[k] = v;
          delete inputs[k].dataset.dirty;
        }
        if (handlers.onApplyPlayer) handlers.onApplyPlayer(p.id, vals);
        if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
      });
      inputs.hp.addEventListener('keydown', (e) => { if (e.key === 'Enter') btn.click(); });
      inputs.coins.addEventListener('keydown', (e) => { if (e.key === 'Enter') btn.click(); });
      inputs.energy.addEventListener('keydown', (e) => { if (e.key === 'Enter') btn.click(); });
      box.appendChild(row);
      adminRows.set(p.id, { row, inputs, hpMax: p.mhp });
    }
  }
  for (const p of list) {
    const entry = adminRows.get(p.id);
    if (!entry) continue;
    const { inputs } = entry;
    if (document.activeElement !== inputs.hp && !inputs.hp.dataset.dirty) {
      inputs.hp.value = Math.round(p.hp);
      inputs.hp.max = Math.round(p.mhp);
      inputs.hp.title = `${Math.round(p.hp)} / ${Math.round(p.mhp)}${p.dn ? ' (лежит)' : ''}`;
    }
    if (document.activeElement !== inputs.coins && !inputs.coins.dataset.dirty) inputs.coins.value = p.coins;
    if (document.activeElement !== inputs.energy && !inputs.energy.dataset.dirty) inputs.energy.value = p.energy;
  }
}

function drawMinimap(cs) {
  const canvas = $('minimap');
  if (!canvas) return;
  const c = canvas.getContext('2d');
  const W = canvas.width;
  const H = canvas.height;
  c.clearRect(0, 0, W, H);
  const rooms = [...(cs.knownRooms ? cs.knownRooms.values() : [])];
  if (!rooms.length) return;
  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  for (const r of rooms) {
    minX = Math.min(minX, r.gx); maxX = Math.max(maxX, r.gx);
    minY = Math.min(minY, r.gy); maxY = Math.max(maxY, r.gy);
  }
  const cols = maxX - minX + 1;
  const rows = maxY - minY + 1;
  const pad = 10;
  const cell = Math.max(8, Math.min(24, Math.floor(Math.min((W - pad * 2) / cols, (H - pad * 2) / rows))));
  const totalW = cols * cell;
  const totalH = rows * cell;
  const offX = Math.floor((W - totalW) / 2);
  const offY = Math.floor((H - totalH) / 2);
  const pos = (r) => [offX + (r.gx - minX) * cell + cell / 2, offY + (r.gy - minY) * cell + cell / 2];
  const colors = {
    start: '#6d82a8', enemy: '#b0554f', safe: '#4d9c7c', boss: '#9b6bff',
  };
  const byCoord = new Map();
  for (const r of rooms) byCoord.set(`${r.gx},${r.gy}`, r);

  // links (only between known rooms)
  c.lineWidth = 2;
  for (const r of rooms) {
    const [x1, y1] = pos(r);
    for (const link of r.links || []) {
      const [dx, dy] = link.split(',').map(Number);
      const other = byCoord.get(`${r.gx + dx},${r.gy + dy}`);
      if (!other) continue;
      const [x2, y2] = pos(other);
      c.strokeStyle = (r.visited || other.visited)
        ? 'rgba(170, 190, 220, 0.5)' : 'rgba(120, 140, 170, 0.22)';
      c.beginPath();
      c.moveTo(x1, y1);
      c.lineTo(x2, y2);
      c.stroke();
    }
  }

  // rooms: visited bright/filled, unvisited dim outline
  const cur = cs.roomId;
  for (const r of rooms) {
    const [x, y] = pos(r);
    const s = Math.max(5, cell - 5);
    const col = colors[r.type] || '#7a8699';
    c.save();
    if (r.visited) {
      c.globalAlpha = 1;
      c.fillStyle = col;
      c.fillRect(x - s / 2, y - s / 2, s, s);
      c.strokeStyle = 'rgba(255,255,255,0.35)';
      c.lineWidth = 1;
      c.strokeRect(x - s / 2, y - s / 2, s, s);
    } else {
      c.globalAlpha = 0.45;
      c.fillStyle = 'rgba(10, 14, 22, 0.9)';
      c.fillRect(x - s / 2, y - s / 2, s, s);
      c.globalAlpha = 0.85;
      c.strokeStyle = col;
      c.lineWidth = 1.5;
      c.setLineDash([3, 2]);
      c.strokeRect(x - s / 2, y - s / 2, s, s);
      c.setLineDash([]);
    }
    // subtype mark for safe rooms
    if (r.type === 'safe' && r.subtype) {
      c.globalAlpha = r.visited ? 0.95 : 0.55;
      c.fillStyle = '#e8eef7';
      c.font = `700 ${Math.max(8, Math.floor(s * 0.62))}px "Segoe UI", sans-serif`;
      c.textAlign = 'center';
      c.textBaseline = 'middle';
      const glyph = r.subtype === 'shop' ? '$' : (r.subtype === 'supplies' ? '+' : '?');
      c.fillText(glyph, x, y + 0.5);
    }
    if (r.id === cur) {
      c.globalAlpha = 1;
      c.strokeStyle = '#ffd166';
      c.lineWidth = 2;
      c.strokeRect(x - s / 2 - 2, y - s / 2 - 2, s + 4, s + 4);
    }
    c.restore();
  }
}

export function update(cs) {
  if (!inGame) return;
  lastCs = cs;
  const s = cs.latest;
  if (!s) return;
  const you = s.you || {};
  const self = s.players.find((p) => p.id === cs.myId);
  const cls = clsInfo(cs.cls) || { hp: 100, armor: 0 };
  const isCreator = cs.creatorId === cs.myId;

  // side panel: room
  const info = roomLabel(cs.room);
  $('room-info').textContent = info.name;
  $('room-sub').textContent = `${info.sub}${s.locked ? ' · бой!' : (cs.room && cs.room.type === 'enemy' && cs.room.cleared ? ' · зачищено' : '')}`;

  // side panel: stats
  $('side-coins').textContent = you.coins ?? 0;
  $('side-energy').textContent = you.energy ?? 0;
  $('side-online').textContent = `${s.online ?? s.players.length} онлайн · в комнате ${s.players.length}`;
  renderStats(you.stats || {});
  renderGear(you);

  // bottom-left HUD
  $('hud-class').textContent = cls.name || cs.cls;
  const hp = self ? self.hp : 0;
  const ar = self ? self.ar : 0;
  setBar('hp-fill', cls.hp ? hp / cls.hp : 0);
  setBar('armor-fill', cls.armor ? ar / cls.armor : 0);
  $('hp-text').textContent = `${Math.max(0, Math.ceil(hp))}/${cls.hp}`;
  $('armor-text').textContent = cls.armor ? `${Math.max(0, Math.ceil(ar))}/${cls.armor}` : '—';

  // weapon/item slots
  for (let i = 0; i < 2; i++) {
    const wid = you.weapons ? you.weapons[i] : null;
    const w = weaponInfo(wid);
    const el = $(`slot-${i}`);
    el.querySelector('span:last-child').textContent = w ? w.name : '—';
    el.classList.toggle('active', you.slot === i);
    el.title = w ? `${w.desc || ''} · урон ${w.damage} · энергия ${w.energy_cost}` : 'Пусто — найдите оружие';
  }
  const item = itemInfo(you.item);
  $('item-slot-name').textContent = item ? item.name : '—';
  $('item-slot').title = item ? `${item.desc || ''}` : 'Пусто — купите или найдите предмет';

  // abilities
  const ab = abilityOf(cs.cls) || {};
  const su = superOf(cs.cls) || {};
  const cd = you.abil_cd || 0;
  const cdMax = you.abil_cd_max || 1;
  $('abil-name').textContent = ab.name || 'Способность';
  setBar('abil-fill', 1 - cd / cdMax);
  $('abil-box').title = ab.desc || '';
  $('abil-box').style.opacity = cd > 0.05 ? '0.75' : '1';

  const smax = superMax();
  const sc = you.super || 0;
  $('super-name').textContent = su.name || 'Супер';
  setBar('super-fill', sc / smax);
  $('super-box').classList.toggle('ready', sc >= smax - 0.01);
  $('super-box').title = su.desc || '';

  // downed hint
  const showDowned = !!(self && self.dn && s.phase === 'playing');
  $('downed-hint').classList.toggle('hidden', !showDowned);
  if (showDowned) {
    $('revive-text').textContent = self.rv > 0 ? `· подъём ${Math.round(self.rv * 100)}%` : '';
  }

  // boss bar
  const boss = s.enemies.find((e) => e.b === 1);
  const bossBar = $('boss-bar');
  if (boss) {
    const bmeta = (meta.bosses && meta.bosses[boss.k]) || {};
    bossBar.classList.remove('hidden');
    $('boss-name').textContent = `${bmeta.name || boss.k}${boss.ph === 2 ? ' — ярость' : ''}`;
    setBar('boss-hp-fill', boss.hp / Math.max(1, boss.mhp));
    $('boss-hp-fill').classList.toggle('phase2', boss.ph === 2);
  } else {
    bossBar.classList.add('hidden');
  }

  // defeat overlay
  if (s.phase === 'defeat') {
    if (!wasDefeat) {
      wasDefeat = true;
      $('defeat-restart-btn').classList.toggle('hidden', !isCreator);
      $('defeat-wait').classList.toggle('hidden', isCreator);
    }
    $('defeat-overlay').classList.remove('hidden');
  } else {
    wasDefeat = false;
    $('defeat-overlay').classList.add('hidden');
  }

  updateCreatorSections(isCreator);
  updateClassInfo(cs.cls);
  drawMinimap(cs);

  if (menuOpen) refreshMenu();
  if (modalOpen) updateAdminPlayers(s.admin_players);
}

export function hideHud() {
  $('hud').classList.add('hidden');
  $('side-panel').classList.add('hidden');
}

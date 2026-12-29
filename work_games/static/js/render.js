// Canvas rendering: room, entities, skins, effects.
import {
  clsInfo, weaponInfo, unarmedInfo, itemInfo, upgradeInfo, damageModsInfo,
  enemyInfo, enemyColor, tileSize, pickupRange, roomDims,
} from './content.js';
import { drawChibi } from './skins.js';
import { getBinding, keyLabel } from './keybinds.js';

// Key hint for interactions, taken from the current key bindings.
function useKey() {
  return keyLabel(getBinding('use'));
}

let canvasEl = null;
let ctx = null;
let timeSec = 0;

const TAU = Math.PI * 2;
const ROOM_THEME = {
  start: { floorA: '#1a2334', floorB: '#161e2c', wall: '#2b3a55', wallTop: '#41567a', accent: '#6bd5ff' },
  enemy: { floorA: '#221d1d', floorB: '#1c1717', wall: '#3b302d', wallTop: '#57453f', accent: '#ff9f6b' },
  safe: { floorA: '#16251f', floorB: '#13201b', wall: '#284238', wallTop: '#3a6154', accent: '#7ce0b0' },
  boss: { floorA: '#221627', floorB: '#1c121f', wall: '#3f2a4d', wallTop: '#5b3d6e', accent: '#d58cff' },
};

// ---------------------------------------------------------------------------
// Effects state
// ---------------------------------------------------------------------------
const fx = {
  particles: [],
  rings: [],
  arcs: [],
  slashes: [],
  texts: [],
  tele: [],
};

export function clearFx() {
  fx.particles.length = 0;
  fx.rings.length = 0;
  fx.arcs.length = 0;
  fx.slashes.length = 0;
  fx.texts.length = 0;
  fx.tele.length = 0;
}

export function addSlash(x, y, ang, rg, arcDeg, color, windup = 0, active = 0.14) {
  const wu = Math.max(0, Number(windup) || 0);
  const act = Math.max(0.01, Number(active) || 0.14);
  const fade = 0.14;
  const total = wu + act + fade;
  fx.slashes.push({
    x, y, ang, rg, arc: (arcDeg * Math.PI) / 180, color,
    windup: wu, active: act, fade, life: total, maxLife: total,
  });
}

function rnd(a, b) { return a + Math.random() * (b - a); }

export function addRing(x, y, r0, r1, color, life, width = 3) {
  fx.rings.push({ x, y, r0, r1, color, life, maxLife: life, width });
}
export function addParticles(x, y, color, count = 6, speed = 2.5, life = 0.45) {
  for (let i = 0; i < count; i++) {
    const a = Math.random() * TAU;
    const s = speed * (0.3 + Math.random() * 0.9);
    fx.particles.push({
      x, y, vx: Math.cos(a) * s, vy: Math.sin(a) * s,
      color, life: life * (0.6 + Math.random() * 0.7), maxLife: life, size: rnd(1.6, 3.6),
    });
  }
}
export function addText(x, y, text, color = '#fff', life = 0.75, size = 15) {
  fx.texts.push({ x, y, text: String(text), color, life, maxLife: life, size });
}
export function addArc(x, y, ang, rg, arcDeg, color, life = 0.16, width = 5) {
  fx.arcs.push({ x, y, ang, rg, arc: (arcDeg * Math.PI) / 180, color, life, maxLife: life, width });
}
export function addTelegraph(x, y, r, life = 0.5) {
  fx.tele.push({ x, y, r, life, maxLife: life });
}

export function addEventFx(ev, cs) {
  const latest = cs.latest;
  const posOf = (id) => {
    if (id === cs.myId) return { x: cs.pred.x + cs.corr.x, y: cs.pred.y + cs.corr.y };
    const pl = latest && latest.players ? latest.players.find((p) => p.id === id) : null;
    return pl ? { x: pl.x, y: pl.y } : { x: 0, y: 0 };
  };
  switch (ev.e) {
    case 'hit': {
      const col = ev.to === 'player' ? '#ff6b6b' : (ev.to === 'boss' ? '#ffd166' : '#fff2b0');
      addText(ev.x + rnd(-0.15, 0.15), ev.y - 0.35, String(Math.round(ev.d || 0)), col, 0.7, ev.to === 'player' ? 17 : 14);
      addParticles(ev.x, ev.y, col, 4, 2.2, 0.3);
      break;
    }
    case 'kill':
      addParticles(ev.x, ev.y, '#ff9a5c', 9, 3.0, 0.5);
      addRing(ev.x, ev.y, 0.15, 0.8, '#ffb35c', 0.25, 2);
      break;
    case 'explode':
      addRing(ev.x, ev.y, 0.15, ev.r, '#ff9f43', 0.34, 4);
      addRing(ev.x, ev.y, 0.1, ev.r * 0.65, '#ffe066', 0.24, 2);
      addParticles(ev.x, ev.y, '#ffb35c', 12, 3.6, 0.5);
      break;
    case 'shot': {
      const w = weaponInfo(ev.w);
      addParticles(ev.x, ev.y, (w && w.color) || '#ffd866', 2, 1.6, 0.18);
      if (ev.id === cs.myId) cs.attackPulse = 1;
      break;
    }
    case 'slash': {
      const w = ev.w === 'unarmed' ? unarmedInfo() : weaponInfo(ev.w);
      const col = (w && w.color) || '#e8f0ff';
      const p = (Number.isFinite(ev.x) && Number.isFinite(ev.y))
        ? { x: ev.x, y: ev.y } : posOf(ev.id);
      addSlash(p.x, p.y, ev.a, ev.rg, ev.arc, col, ev.wu || 0, ev.act || 0.14);
      addParticles(p.x + Math.cos(ev.a) * ev.rg * 0.7, p.y + Math.sin(ev.a) * ev.rg * 0.7,
        col, 3, 1.6, 0.16);
      if (ev.id === cs.myId) cs.attackPulse = 1;
      break;
    }
    case 'block':
      addParticles(ev.x, ev.y, '#bfe9ff', 5, 2.0, 0.24);
      addRing(ev.x, ev.y, 0.05, 0.35, '#bfe9ff', 0.18, 2);
      break;
    case 'ability': {
      const p = posOf(ev.id);
      if (ev.k === 'shield') addRing(p.x, p.y, 0.3, 1.1, '#7fd3ff', 0.35, 4);
      else if (ev.k === 'dodge') addParticles(p.x, p.y, '#cfe6ff', 8, 2.6, 0.35);
      else addRing(p.x, p.y, 0.3, 1.25, '#b6ffcf', 0.35, 4);
      break;
    }
    case 'super': {
      const p = posOf(ev.id);
      addRing(p.x, p.y, 0.2, 1.9, '#cdb3ff', 0.5, 5);
      addText(p.x, p.y - 0.9, 'СУПЕР!', '#e6d4ff', 0.9, 17);
      break;
    }
    case 'freeze':
      addRing(ev.x, ev.y, 0.2, ev.r, '#8fd3ff', 0.4, 4);
      addParticles(ev.x, ev.y, '#bfe9ff', 10, 3.0, 0.45);
      break;
    case 'heal':
      addRing(ev.x, ev.y, 0.2, ev.r, '#7dffa8', 0.45, 4);
      break;
    case 'item': {
      const p = posOf(ev.id);
      addRing(p.x, p.y, 0.2, 0.95, '#ffe066', 0.35, 3);
      break;
    }
    case 'whirl': {
      const p = posOf(ev.id);
      addRing(p.x, p.y, ev.r * 0.6, ev.r, '#ffd166', 0.16, 3);
      break;
    }
    case 'telegraph':
      addTelegraph(ev.x, ev.y, ev.r, ev.t || 0.5);
      break;
    case 'tp':
      addRing(ev.x, ev.y, 0.1, 1.0, '#9b6bff', 0.35, 3);
      addParticles(ev.x, ev.y, '#b48cff', 8, 2.4, 0.4);
      break;
    case 'upgrade_drop': {
      const up = upgradeInfo(ev.u);
      const col = (up && up.color) || '#ffe066';
      addRing(ev.x, ev.y, 0.1, 0.9, col, 0.4, 3);
      addParticles(ev.x, ev.y, col, 10, 2.4, 0.5);
      break;
    }
    case 'upgrade': {
      const up = upgradeInfo(ev.u);
      const col = (up && up.color) || '#ffe066';
      const p = posOf(ev.id);
      addRing(p.x, p.y, 0.2, 1.4, col, 0.5, 4);
      addParticles(p.x, p.y, col, 12, 2.8, 0.5);
      addText(p.x, p.y - 0.9, (up && up.name) || 'Улучшение', col, 0.9, 16);
      break;
    }
    case 'chest':
      addParticles(ev.x, ev.y, '#ffd166', 9, 2.2, 0.5);
      break;
    case 'revive': {
      const p = posOf(ev.id);
      addRing(p.x, p.y, 0.2, 1.0, '#7dffa8', 0.4, 3);
      break;
    }
    case 'down': {
      const p = posOf(ev.id);
      addParticles(p.x, p.y, '#ff6b6b', 8, 2.6, 0.45);
      break;
    }
    case 'boss':
      addRing(ev.x, ev.y, 0.3, 2.4, '#d58cff', 0.6, 5);
      break;
    case 'room_clear':
      addParticles(12, 7, '#ffe066', 16, 4.0, 0.8);
      break;
    case 'block_hit':
      addParticles(ev.x, ev.y, '#c98d4a', 3, 1.8, 0.22);
      addText(ev.x, ev.y - 0.3, String(Math.round(Number(ev.hp) || 0)), '#d9b07a', 0.5, 12);
      break;
    case 'block_break':
      addParticles(ev.x, ev.y, '#c98d4a', 10, 3.0, 0.5);
      addParticles(ev.x, ev.y, '#6b4526', 6, 2.2, 0.45);
      addRing(ev.x, ev.y, 0.1, 0.7, '#d9b07a', 0.25, 2);
      break;
    case 'mod_drop':
      addRing(ev.x, ev.y, 0.1, 0.8, '#ff8a5c', 0.4, 3);
      addParticles(ev.x, ev.y, '#ff8a5c', 8, 2.2, 0.45);
      break;
    case 'damage_mod': {
      const p = posOf(ev.id);
      const dm = damageModsInfo();
      const col = (dm && dm.color) || '#ff8a5c';
      addRing(p.x, p.y, 0.2, 1.3, col, 0.45, 4);
      addParticles(p.x, p.y, col, 10, 2.6, 0.45);
      addText(p.x, p.y - 0.9, `УРОН +${ev.b || 0}`, col, 0.9, 15);
      break;
    }
    default:
      break;
  }
}

export function updateFx(dt) {
  timeSec += dt;
  for (const p of fx.particles) {
    p.x += p.vx * dt;
    p.y += p.vy * dt;
    p.vx *= Math.pow(0.1, dt);
    p.vy *= Math.pow(0.1, dt);
    p.life -= dt;
  }
  fx.particles = fx.particles.filter((p) => p.life > 0);
  for (const r of fx.rings) r.life -= dt;
  fx.rings = fx.rings.filter((r) => r.life > 0);
  for (const a of fx.arcs) a.life -= dt;
  fx.arcs = fx.arcs.filter((a) => a.life > 0);
  for (const s of fx.slashes) s.life -= dt;
  fx.slashes = fx.slashes.filter((s) => s.life > 0);
  for (const t of fx.texts) {
    t.y -= dt * 0.9;
    t.life -= dt;
  }
  fx.texts = fx.texts.filter((t) => t.life > 0);
  for (const t of fx.tele) t.life -= dt;
  fx.tele = fx.tele.filter((t) => t.life > 0);
}

// ---------------------------------------------------------------------------
// Init / coordinates
// ---------------------------------------------------------------------------
export function init(canvas) {
  canvasEl = canvas;
  ctx = canvas.getContext('2d');
  const { w, h } = roomDims();
  const T = tileSize();
  canvas.width = w * T;
  canvas.height = h * T;
  resize();
  window.addEventListener('resize', resize);
}

export function resize() {
  if (!canvasEl) return;
  const W = canvasEl.width;
  const H = canvasEl.height;
  const area = canvasEl.closest('#game-area');
  const areaW = area ? area.clientWidth : window.innerWidth;
  const areaH = area ? area.clientHeight : window.innerHeight;
  const availW = Math.max(320, areaW - 24);
  const availH = Math.max(240, areaH - 62 - 116);
  const s = Math.min(availW / W, availH / H);
  canvasEl.style.width = `${Math.floor(W * s)}px`;
  canvasEl.style.height = `${Math.floor(H * s)}px`;
}

export function screenToWorld(clientX, clientY) {
  if (!canvasEl) return { x: 0, y: 0 };
  const rect = canvasEl.getBoundingClientRect();
  const T = tileSize();
  const px = (clientX - rect.left) * (canvasEl.width / Math.max(1, rect.width));
  const py = (clientY - rect.top) * (canvasEl.height / Math.max(1, rect.height));
  return { x: px / T, y: py / T };
}

// ---------------------------------------------------------------------------
// Small drawing helpers
// ---------------------------------------------------------------------------
function hash2(x, y) {
  let h = (x * 374761393 + y * 668265263) ^ 0x5bf03635;
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  return ((h ^ (h >>> 16)) >>> 0) / 4294967295;
}

function roundRect(c, x, y, w, h, r) {
  const rr = Math.min(r, w / 2, h / 2);
  c.beginPath();
  c.moveTo(x + rr, y);
  c.arcTo(x + w, y, x + w, y + h, rr);
  c.arcTo(x + w, y + h, x, y + h, rr);
  c.arcTo(x, y + h, x, y, rr);
  c.arcTo(x, y, x + w, y, rr);
  c.closePath();
}

function drawShadow(c, px, py, r) {
  c.save();
  c.globalAlpha = 0.35;
  c.fillStyle = '#000';
  c.beginPath();
  c.ellipse(px, py + r * 0.72, r * 0.9, r * 0.4, 0, 0, TAU);
  c.fill();
  c.restore();
}

// ---------------------------------------------------------------------------
// Floor / walls / doors
// ---------------------------------------------------------------------------
function doorTileOf(room, d) {
  const mx = Math.floor(room.w / 2);
  const my = Math.floor(room.h / 2);
  if (d === 'N') return [mx, 0];
  if (d === 'S') return [mx, room.h - 1];
  if (d === 'W') return [0, my];
  return [room.w - 1, my];
}

function drawNeighborFragments(c, room) {
  if (!room.neighbors || !room.neighbors.length) return;
  const T = tileSize();
  const mx = Math.floor(room.w / 2);
  const my = Math.floor(room.h / 2);
  for (const n of room.neighbors) {
    const theme = ROOM_THEME[n.type] || ROOM_THEME.enemy;
    let tx;
    let ty;
    if (n.dir === 'N') { tx = mx; ty = 1; }
    else if (n.dir === 'S') { tx = mx; ty = room.h - 2; }
    else if (n.dir === 'W') { tx = 1; ty = my; }
    else { tx = room.w - 2; ty = my; }
    if (tx < 0 || ty < 0 || tx >= room.w || ty >= room.h) continue;
    if (room.solid[ty][tx]) continue;
    const px = tx * T;
    const py = ty * T;
    c.save();
    // small floor patch previewing the neighbouring room's palette
    c.fillStyle = theme.floorA;
    c.fillRect(px + 3, py + 3, T - 6, T - 6);
    c.fillStyle = theme.floorB;
    c.fillRect(px + 3, py + 3, (T - 6) / 2, (T - 6) / 2);
    c.fillRect(px + 3 + (T - 6) / 2, py + 3 + (T - 6) / 2, (T - 6) / 2, (T - 6) / 2);
    c.strokeStyle = theme.accent;
    c.globalAlpha = 0.85;
    c.lineWidth = 2;
    c.strokeRect(px + 4, py + 4, T - 8, T - 8);
    // small marker pointing toward the door
    c.fillStyle = theme.accent;
    c.beginPath();
    const cx = px + T / 2;
    const cy = py + T / 2;
    const s = T * 0.12;
    if (n.dir === 'N') { c.moveTo(cx, cy - s); c.lineTo(cx - s, cy + s * 0.6); c.lineTo(cx + s, cy + s * 0.6); }
    else if (n.dir === 'S') { c.moveTo(cx, cy + s); c.lineTo(cx - s, cy - s * 0.6); c.lineTo(cx + s, cy - s * 0.6); }
    else if (n.dir === 'W') { c.moveTo(cx - s, cy); c.lineTo(cx + s * 0.6, cy - s); c.lineTo(cx + s * 0.6, cy + s); }
    else { c.moveTo(cx + s, cy); c.lineTo(cx - s * 0.6, cy - s); c.lineTo(cx - s * 0.6, cy + s); }
    c.closePath();
    c.fill();
    c.restore();
  }
}

function drawRoom(c, room, locked) {
  if (!room) return;
  const T = tileSize();
  const theme = ROOM_THEME[room.type] || ROOM_THEME.enemy;
  const W = room.w * T;
  const H = room.h * T;

  c.fillStyle = theme.floorA;
  c.fillRect(0, 0, W, H);

  // floor
  for (let y = 0; y < room.h; y++) {
    for (let x = 0; x < room.w; x++) {
      if (room.solid[y][x]) continue;
      const h = hash2(x, y);
      c.fillStyle = h > 0.5 ? theme.floorA : theme.floorB;
      c.fillRect(x * T, y * T, T, T);
      if (h > 0.86) {
        c.fillStyle = 'rgba(255,255,255,0.035)';
        c.fillRect(x * T + T * 0.2, y * T + T * 0.3, T * 0.18, T * 0.18);
      } else if (h < 0.08) {
        c.fillStyle = 'rgba(0,0,0,0.16)';
        c.fillRect(x * T + T * 0.55, y * T + T * 0.6, T * 0.22, T * 0.12);
      }
    }
  }

  // peek at neighbouring room types through floor patches near doors
  drawNeighborFragments(c, room);

  // subtle room inner vignette
  const grad = c.createRadialGradient(W / 2, H / 2, Math.min(W, H) * 0.25, W / 2, H / 2, Math.max(W, H) * 0.72);
  grad.addColorStop(0, 'rgba(0,0,0,0)');
  grad.addColorStop(1, 'rgba(0,0,0,0.35)');
  c.fillStyle = grad;
  c.fillRect(0, 0, W, H);

  // walls / obstacles / arena blocks
  for (let y = 0; y < room.h; y++) {
    for (let x = 0; x < room.w; x++) {
      if (!room.solid[y][x]) continue;
      const px = x * T;
      const py = y * T;
      const ch = room.tiles && room.tiles[y] ? room.tiles[y][x] : '1';
      if (ch === '2') {
        // destructible wooden crate: cracks grow as its HP drops
        c.fillStyle = '#6b4526';
        roundRect(c, px + 4, py + 4, T - 8, T - 8, 6);
        c.fill();
        c.strokeStyle = '#3b2412';
        c.lineWidth = 3;
        c.stroke();
        c.fillStyle = '#8a5c33';
        c.fillRect(px + 8, py + 8, T - 16, T * 0.2);
        c.strokeStyle = 'rgba(255,220,160,0.25)';
        c.lineWidth = 2;
        c.beginPath();
        c.moveTo(px + 8, py + T - 10);
        c.lineTo(px + T - 8, py + 10);
        c.moveTo(px + 8, py + 10);
        c.lineTo(px + T - 8, py + T - 10);
        c.stroke();
        const hp = room.blockHp && room.blockHp.get(`${x},${y}`);
        const frac = hp && hp.mhp > 0 ? Math.max(0, Math.min(1, hp.hp / hp.mhp)) : 1;
        if (frac < 0.99) {
          c.strokeStyle = 'rgba(20,10,5,0.75)';
          c.lineWidth = 2;
          c.beginPath();
          c.moveTo(px + T * 0.25, py + T * 0.3);
          c.lineTo(px + T * 0.45, py + T * 0.55);
          c.lineTo(px + T * 0.32, py + T * 0.72);
          if (frac < 0.6) {
            c.moveTo(px + T * 0.68, py + T * 0.25);
            c.lineTo(px + T * 0.55, py + T * 0.5);
            c.lineTo(px + T * 0.72, py + T * 0.78);
          }
          c.stroke();
        }
        continue;
      }
      if (ch === '3') {
        // indestructible arena block (stone pillar)
        c.fillStyle = '#2f2738';
        roundRect(c, px + 3, py + 3, T - 6, T - 6, 5);
        c.fill();
        c.strokeStyle = theme.accent || '#8b7a9c';
        c.lineWidth = 2.5;
        c.stroke();
        c.fillStyle = theme.wallTop;
        roundRect(c, px + 8, py + 8, T - 16, T - 16, 3);
        c.fill();
        c.fillStyle = 'rgba(0,0,0,0.35)';
        c.fillRect(px + 8, py + T - 14, T - 16, 6);
        c.fillStyle = 'rgba(255,255,255,0.12)';
        c.fillRect(px + 10, py + 10, T - 20, 3);
        continue;
      }
      c.fillStyle = theme.wall;
      c.fillRect(px, py, T, T);
      c.fillStyle = theme.wallTop;
      c.fillRect(px + 2, py + 2, T - 4, T * 0.22);
      c.fillStyle = 'rgba(0,0,0,0.25)';
      c.fillRect(px, py + T - 5, T, 5);
    }
  }

  // doors
  for (const d of room.doors) {
    const [tx, ty] = doorTileOf(room, d);
    const px = tx * T;
    const py = ty * T;
    c.save();
    c.fillStyle = 'rgba(255,255,255,0.04)';
    c.fillRect(px, py, T, T);
    c.strokeStyle = theme.accent;
    c.lineWidth = 3;
    c.globalAlpha = locked ? 0.35 : 0.75;
    c.strokeRect(px + 3, py + 3, T - 6, T - 6);
    if (locked) {
      c.globalAlpha = 0.95;
      c.strokeStyle = '#ff5c5c';
      c.lineWidth = 5;
      const n = 4;
      for (let i = 1; i <= n; i++) {
        c.beginPath();
        if (d === 'N' || d === 'S') {
          c.moveTo(px + (T * i) / (n + 1), py + 4);
          c.lineTo(px + (T * i) / (n + 1), py + T - 4);
        } else {
          c.moveTo(px + 4, py + (T * i) / (n + 1));
          c.lineTo(px + T - 4, py + (T * i) / (n + 1));
        }
        c.stroke();
      }
      c.fillStyle = 'rgba(255,60,60,0.16)';
      c.fillRect(px, py, T, T);
    } else {
      c.globalAlpha = 0.85;
      c.fillStyle = theme.accent;
      c.beginPath();
      const cx = px + T / 2;
      const cy = py + T / 2;
      const s = T * 0.16;
      if (d === 'N') { c.moveTo(cx, cy - s); c.lineTo(cx - s, cy + s * 0.6); c.lineTo(cx + s, cy + s * 0.6); }
      else if (d === 'S') { c.moveTo(cx, cy + s); c.lineTo(cx - s, cy - s * 0.6); c.lineTo(cx + s, cy - s * 0.6); }
      else if (d === 'W') { c.moveTo(cx - s, cy); c.lineTo(cx + s * 0.6, cy - s); c.lineTo(cx + s * 0.6, cy + s); }
      else { c.moveTo(cx + s, cy); c.lineTo(cx - s * 0.6, cy - s); c.lineTo(cx - s * 0.6, cy + s); }
      c.closePath();
      c.fill();
    }
    c.restore();
  }
}

// ---------------------------------------------------------------------------
// Character skin
// ---------------------------------------------------------------------------
function drawCharacter(c, px, py, r, clsMeta, opts = {}) {
  const skin = (clsMeta && clsMeta.skin) || { body: '#9aa7bd', accent: '#ffffff', shape: 'knight' };
  const w = opts.weapon ? weaponInfo(opts.weapon) : null;
  const weapon = w ? { kind: w.kind, color: w.color, name: w.name } : null;
  drawChibi(c, px, py, r, { ...(clsMeta || {}), skin }, {
    aim: opts.aim || 0,
    time: opts.time || 0,
    moving: !!opts.moving,
    dashing: !!opts.dashing,
    downed: !!opts.downed,
    invuln: !!opts.invuln,
    superActive: !!opts.superActive,
    attack: opts.attack || 0,
    weapon: opts.downed ? null : weapon,
  });
}

export function drawClassPreview(canvas, clsKey) {
  const meta = clsInfo(clsKey);
  const c = canvas.getContext('2d');
  const w = canvas.width;
  const h = canvas.height;
  c.clearRect(0, 0, w, h);
  const bg = c.createRadialGradient(w / 2, h / 2, 4, w / 2, h / 2, w / 2);
  bg.addColorStop(0, 'rgba(80,100,150,0.28)');
  bg.addColorStop(1, 'rgba(0,0,0,0)');
  c.fillStyle = bg;
  c.fillRect(0, 0, w, h);
  drawShadow(c, w / 2, h / 2 + 6, w * 0.3);
  drawCharacter(c, w / 2, h / 2 + 2, w * 0.3, meta, { aim: 0 });
}

// ---------------------------------------------------------------------------
// Enemies
// ---------------------------------------------------------------------------
function drawEnemy(c, e, now) {
  const T = tileSize();
  const px = e.x * T;
  const py = e.y * T;
  const r = Math.max(7, e.r * T);
  const info = enemyInfo(e.k);
  const color = enemyColor(e.k, e.el || 0);
  const isBoss = !!e.b;
  const behavior = info && info.behavior;

  drawShadow(c, px, py, r);

  if (isBoss || behavior === 'boss_slime_king' || behavior === 'boss_necromancer' || behavior === 'boss_golem') {
    drawBoss(c, e, px, py, r, color, behavior || e.k, now);
  } else if (behavior === 'slime') {
    const squash = 1 + Math.sin(now / 160 + e.id) * 0.05;
    c.fillStyle = color;
    c.beginPath();
    c.ellipse(px, py + r * 0.15, r * 1.02, r * 0.92 / squash, 0, 0, TAU);
    c.fill();
    c.strokeStyle = 'rgba(0,0,0,0.45)';
    c.lineWidth = 2;
    c.stroke();
    c.fillStyle = 'rgba(255,255,255,0.28)';
    c.beginPath();
    c.ellipse(px - r * 0.3, py - r * 0.3, r * 0.28, r * 0.18, -0.5, 0, TAU);
    c.fill();
    c.fillStyle = '#10151f';
    c.beginPath();
    c.arc(px - r * 0.28, py - r * 0.05, r * 0.12, 0, TAU);
    c.arc(px + r * 0.28, py - r * 0.05, r * 0.12, 0, TAU);
    c.fill();
  } else if (behavior === 'shooter') {
    // goblin archer
    c.fillStyle = color;
    c.beginPath();
    c.arc(px, py, r, 0, TAU);
    c.fill();
    c.strokeStyle = 'rgba(0,0,0,0.5)';
    c.lineWidth = 2;
    c.stroke();
    // ears
    c.fillStyle = color;
    c.beginPath();
    c.moveTo(px - r * 0.85, py - r * 0.25);
    c.lineTo(px - r * 1.45, py - r * 0.8);
    c.lineTo(px - r * 0.55, py - r * 0.7);
    c.closePath();
    c.moveTo(px + r * 0.85, py - r * 0.25);
    c.lineTo(px + r * 1.45, py - r * 0.8);
    c.lineTo(px + r * 0.55, py - r * 0.7);
    c.closePath();
    c.fill();
    c.fillStyle = '#141018';
    c.beginPath();
    c.arc(px - r * 0.28, py - r * 0.05, r * 0.11, 0, TAU);
    c.arc(px + r * 0.28, py - r * 0.05, r * 0.11, 0, TAU);
    c.fill();
    // bow arc
    c.strokeStyle = '#d9c07a';
    c.lineWidth = 2;
    c.beginPath();
    c.arc(px + r * 0.95, py + r * 0.1, r * 0.65, -1.1, 1.1);
    c.stroke();
  } else if (behavior === 'charger') {
    const windup = e.st === 1;
    if (e.st === 2) {
      c.save();
      c.globalAlpha = 0.25;
      c.strokeStyle = '#ffb38a';
      c.lineWidth = r * 0.9;
      c.beginPath();
      c.moveTo(px, py);
      c.lineTo(px - r * 1.4, py);
      c.stroke();
      c.restore();
    }
    c.fillStyle = windup ? '#ffd0b0' : color;
    c.beginPath();
    c.ellipse(px, py, r * 1.15, r * 0.88, 0, 0, TAU);
    c.fill();
    c.strokeStyle = 'rgba(0,0,0,0.5)';
    c.lineWidth = 2;
    c.stroke();
    // tusks
    c.fillStyle = '#f4ead2';
    c.beginPath();
    c.moveTo(px + r * 0.55, py + r * 0.35);
    c.lineTo(px + r * 1.05, py + r * 0.7);
    c.lineTo(px + r * 0.55, py + r * 0.7);
    c.closePath();
    c.fill();
    c.fillStyle = '#1a1116';
    c.beginPath();
    c.arc(px - r * 0.3, py - r * 0.25, r * 0.11, 0, TAU);
    c.arc(px + r * 0.25, py - r * 0.25, r * 0.11, 0, TAU);
    c.fill();
    if (windup) {
      c.strokeStyle = '#ff6b6b';
      c.lineWidth = 2.5;
      c.beginPath();
      c.arc(px, py, r * 1.35, 0, TAU);
      c.stroke();
    }
  } else if (behavior === 'fan') {
    // skeleton mage
    c.fillStyle = '#2e2742';
    c.beginPath();
    c.moveTo(px, py - r * 1.15);
    c.lineTo(px + r * 1.0, py + r * 0.95);
    c.lineTo(px - r * 1.0, py + r * 0.95);
    c.closePath();
    c.fill();
    c.fillStyle = color;
    c.beginPath();
    c.arc(px, py - r * 0.2, r * 0.62, 0, TAU);
    c.fill();
    c.fillStyle = '#17131f';
    c.beginPath();
    c.arc(px - r * 0.22, py - r * 0.28, r * 0.13, 0, TAU);
    c.arc(px + r * 0.22, py - r * 0.28, r * 0.13, 0, TAU);
    c.fill();
    c.strokeStyle = '#8b7aa8';
    c.lineWidth = 2;
    c.beginPath();
    c.moveTo(px + r * 0.9, py + r * 0.9);
    c.lineTo(px + r * 1.05, py - r * 0.7);
    c.stroke();
    c.fillStyle = '#c792ea';
    c.beginPath();
    c.arc(px + r * 1.05, py - r * 0.8, r * 0.28, 0, TAU);
    c.fill();
  } else if (behavior === 'bomber') {
    const fuse = e.st === 1;
    const pulse = fuse ? 0.5 + 0.5 * Math.sin(now / 50) : 0;
    c.fillStyle = fuse ? (pulse > 0.5 ? '#ffb0a0' : color) : color;
    c.beginPath();
    c.arc(px, py, r, 0, TAU);
    c.fill();
    c.strokeStyle = 'rgba(0,0,0,0.5)';
    c.lineWidth = 2;
    c.stroke();
    c.strokeStyle = '#f0d9a0';
    c.lineWidth = 2;
    c.beginPath();
    c.moveTo(px + r * 0.2, py - r * 0.95);
    c.quadraticCurveTo(px + r * 0.75, py - r * 1.5, px + r * 0.55, py - r * 1.75);
    c.stroke();
    c.fillStyle = '#ffe066';
    c.beginPath();
    c.arc(px + r * 0.55, py - r * 1.8, r * 0.18, 0, TAU);
    c.fill();
    c.fillStyle = '#130d12';
    c.beginPath();
    c.arc(px - r * 0.25, py - r * 0.1, r * 0.12, 0, TAU);
    c.arc(px + r * 0.25, py - r * 0.1, r * 0.12, 0, TAU);
    c.fill();
    if (fuse) {
      const rr = (info && info.explosion_radius ? info.explosion_radius : 2.0) * T;
      c.save();
      c.globalAlpha = 0.18 + 0.18 * pulse;
      c.fillStyle = '#ff6b4a';
      c.beginPath();
      c.arc(px, py, rr, 0, TAU);
      c.fill();
      c.restore();
    }
  } else {
    c.fillStyle = color;
    c.beginPath();
    c.arc(px, py, r, 0, TAU);
    c.fill();
    c.strokeStyle = 'rgba(0,0,0,0.5)';
    c.lineWidth = 2;
    c.stroke();
  }

  // slow tint
  if (e.sl < 0.99) {
    c.save();
    c.globalAlpha = 0.35;
    c.fillStyle = '#8fd3ff';
    c.beginPath();
    c.arc(px, py, r * 1.08, 0, TAU);
    c.fill();
    c.restore();
  }
  // elite ring
  if (e.el > 0 && !isBoss) {
    c.save();
    c.strokeStyle = color;
    c.globalAlpha = 0.75;
    c.lineWidth = 2;
    c.beginPath();
    c.arc(px, py, r + 4, 0, TAU);
    c.stroke();
    c.restore();
  }

  // hp bar (non-boss)
  if (!isBoss) {
    const bw = Math.max(26, r * 2.1);
    const bh = 4;
    const bx = px - bw / 2;
    const by = py - r - 12;
    c.fillStyle = 'rgba(6,9,15,0.8)';
    c.fillRect(bx, by, bw, bh);
    const frac = Math.max(0, Math.min(1, e.hp / (e.mhp || 1)));
    c.fillStyle = e.el > 0 ? '#ff8b5c' : '#e5484d';
    c.fillRect(bx + 1, by + 1, (bw - 2) * frac, bh - 2);
  }
}

function drawBoss(c, e, px, py, r, color, kind, now) {
  const pulse = 0.5 + 0.5 * Math.sin(now / 220);
  if (e.ph === 2) {
    c.save();
    c.globalAlpha = 0.25 + 0.15 * pulse;
    c.fillStyle = '#ff7b6b';
    c.beginPath();
    c.arc(px, py, r * 1.45, 0, TAU);
    c.fill();
    c.restore();
  }
  if (kind === 'slime_king') {
    c.fillStyle = color;
    c.beginPath();
    c.ellipse(px, py + r * 0.1, r * 1.1, r * 0.95, 0, 0, TAU);
    c.fill();
    c.strokeStyle = 'rgba(0,0,0,0.5)';
    c.lineWidth = 3;
    c.stroke();
    // crown
    c.fillStyle = '#ffd166';
    c.beginPath();
    c.moveTo(px - r * 0.65, py - r * 0.72);
    c.lineTo(px - r * 0.72, py - r * 1.28);
    c.lineTo(px - r * 0.3, py - r * 0.98);
    c.lineTo(px, py - r * 1.42);
    c.lineTo(px + r * 0.3, py - r * 0.98);
    c.lineTo(px + r * 0.72, py - r * 1.28);
    c.lineTo(px + r * 0.65, py - r * 0.72);
    c.closePath();
    c.fill();
    c.fillStyle = '#10151f';
    c.beginPath();
    c.arc(px - r * 0.35, py - r * 0.12, r * 0.15, 0, TAU);
    c.arc(px + r * 0.35, py - r * 0.12, r * 0.15, 0, TAU);
    c.fill();
    c.fillStyle = 'rgba(255,255,255,0.22)';
    c.beginPath();
    c.ellipse(px - r * 0.4, py - r * 0.45, r * 0.3, r * 0.16, -0.5, 0, TAU);
    c.fill();
  } else if (kind === 'necromancer') {
    c.fillStyle = '#2b1f45';
    c.beginPath();
    c.moveTo(px, py - r * 1.35);
    c.lineTo(px + r * 1.15, py + r * 1.15);
    c.lineTo(px - r * 1.15, py + r * 1.15);
    c.closePath();
    c.fill();
    c.strokeStyle = color;
    c.lineWidth = 3;
    c.stroke();
    c.fillStyle = '#0f0b18';
    c.beginPath();
    c.arc(px, py - r * 0.35, r * 0.62, 0, TAU);
    c.fill();
    c.fillStyle = color;
    c.beginPath();
    c.arc(px - r * 0.24, py - r * 0.38, r * 0.13, 0, TAU);
    c.arc(px + r * 0.24, py - r * 0.38, r * 0.13, 0, TAU);
    c.fill();
    c.strokeStyle = '#8b7aa8';
    c.lineWidth = 4;
    c.beginPath();
    c.moveTo(px + r * 1.05, py + r * 1.05);
    c.lineTo(px + r * 1.22, py - r * 0.7);
    c.stroke();
    c.fillStyle = '#d3a6ff';
    c.beginPath();
    c.arc(px + r * 1.22, py - r * 0.85, r * 0.34, 0, TAU);
    c.fill();
  } else { // golem
    c.fillStyle = color;
    roundRect(c, px - r * 0.95, py - r * 0.95, r * 1.9, r * 1.95, r * 0.35);
    c.fill();
    c.strokeStyle = 'rgba(0,0,0,0.5)';
    c.lineWidth = 3;
    c.stroke();
    // arms
    c.fillStyle = color;
    c.beginPath();
    c.arc(px - r * 1.18, py + r * 0.15, r * 0.42, 0, TAU);
    c.arc(px + r * 1.18, py + r * 0.15, r * 0.42, 0, TAU);
    c.fill();
    c.strokeStyle = 'rgba(0,0,0,0.5)';
    c.lineWidth = 2;
    c.stroke();
    c.fillStyle = e.ph === 2 ? '#ffb347' : '#ffd166';
    c.beginPath();
    c.arc(px - r * 0.36, py - r * 0.25, r * 0.16, 0, TAU);
    c.arc(px + r * 0.36, py - r * 0.25, r * 0.16, 0, TAU);
    c.fill();
    if (e.ph === 2) {
      c.strokeStyle = 'rgba(255,150,70,0.85)';
      c.lineWidth = 3;
      c.beginPath();
      c.moveTo(px - r * 0.5, py + r * 0.2);
      c.lineTo(px - r * 0.1, py + r * 0.55);
      c.lineTo(px + r * 0.15, py + r * 0.15);
      c.lineTo(px + r * 0.55, py + r * 0.5);
      c.stroke();
    }
  }
}

// ---------------------------------------------------------------------------
// Pickups / objects
// ---------------------------------------------------------------------------
function nearSelf(cs, x, y, radius) {
  const sx = cs.pred.x + cs.corr.x;
  const sy = cs.pred.y + cs.corr.y;
  return Math.hypot(sx - x, sy - y) <= radius;
}

function labelBox(c, x, y, lines, alpha = 1) {
  const T = tileSize();
  c.save();
  c.globalAlpha = alpha;
  c.font = `600 ${Math.max(10, T * 0.23)}px "Segoe UI", system-ui, sans-serif`;
  c.textAlign = 'center';
  c.textBaseline = 'middle';
  const pad = 6;
  let maxW = 0;
  for (const ln of lines) maxW = Math.max(maxW, c.measureText(ln.t).width);
  const lh = T * 0.3;
  const boxW = maxW + pad * 2;
  const boxH = lines.length * lh + pad * 1.2;
  const bx = x - boxW / 2;
  const by = y - boxH;
  c.fillStyle = 'rgba(8, 11, 18, 0.82)';
  roundRect(c, bx, by, boxW, boxH, 6);
  c.fill();
  c.strokeStyle = 'rgba(120, 140, 180, 0.4)';
  c.lineWidth = 1;
  c.stroke();
  let yy = by + pad * 0.6 + lh / 2;
  for (const ln of lines) {
    c.fillStyle = ln.c || '#e8eef7';
    c.fillText(ln.t, x, yy);
    yy += lh;
  }
  c.restore();
}

function drawPickups(c, cs, pickups) {
  const T = tileSize();
  const range = pickupRange() + 0.5;
  for (const pk of pickups) {
    const px = pk.x * T;
    const py = pk.y * T;
    const bob = Math.sin(timeSec * 3 + pk.id) * 2;
    c.save();
    if (pk.k === 'coin') {
      c.fillStyle = '#ffd166';
      c.beginPath();
      c.arc(px, py + bob, T * 0.13, 0, TAU);
      c.fill();
      c.strokeStyle = '#8f6a14';
      c.lineWidth = 2;
      c.stroke();
      c.fillStyle = '#fff3c4';
      c.beginPath();
      c.arc(px - T * 0.04, py + bob - T * 0.04, T * 0.045, 0, TAU);
      c.fill();
    } else if (pk.k === 'energy') {
      c.fillStyle = '#6bd5ff';
      c.beginPath();
      c.moveTo(px, py + bob - T * 0.16);
      c.lineTo(px + T * 0.11, py + bob);
      c.lineTo(px, py + bob + T * 0.16);
      c.lineTo(px - T * 0.11, py + bob);
      c.closePath();
      c.fill();
      c.strokeStyle = '#1f6a94';
      c.lineWidth = 2;
      c.stroke();
    } else if (pk.k === 'weapon') {
      const w = weaponInfo(pk.w);
      const col = (w && w.color) || '#d9e3f5';
      c.fillStyle = 'rgba(10,14,22,0.85)';
      roundRect(c, px - T * 0.32, py - T * 0.32 + bob, T * 0.64, T * 0.64, 8);
      c.fill();
      c.strokeStyle = col;
      c.lineWidth = 2.5;
      c.stroke();
      c.strokeStyle = col;
      c.lineWidth = 4;
      c.lineCap = 'round';
      c.beginPath();
      c.moveTo(px - T * 0.16, py + T * 0.12 + bob);
      c.lineTo(px + T * 0.16, py - T * 0.14 + bob);
      c.stroke();
      if (w && nearSelf(cs, pk.x, pk.y, range)) {
        labelBox(c, px, py - T * 0.42, [{ t: w.name, c: col }, { t: `${useKey()} — подобрать`, c: '#9fb3cf' }]);
      }
    } else if (pk.k === 'item') {
      const it = itemInfo(pk.it);
      const col = (it && it.color) || '#7ce0b0';
      c.fillStyle = 'rgba(10,14,22,0.85)';
      roundRect(c, px - T * 0.28, py - T * 0.28 + bob, T * 0.56, T * 0.56, 8);
      c.fill();
      c.strokeStyle = col;
      c.lineWidth = 2.5;
      c.stroke();
      c.fillStyle = col;
      c.beginPath();
      c.arc(px, py + bob, T * 0.12, 0, TAU);
      c.fill();
      if (it && nearSelf(cs, pk.x, pk.y, range)) {
        labelBox(c, px, py - T * 0.4, [{ t: it.name, c: col }, { t: `${useKey()} — подобрать`, c: '#9fb3cf' }]);
      }
    } else if (pk.k === 'upgrade') {
      const up = upgradeInfo(pk.u);
      const col = (up && up.color) || '#ffe066';
      const pulse = 0.75 + 0.25 * Math.sin(timeSec * 5 + pk.id);
      c.globalAlpha = 0.22 * pulse;
      c.fillStyle = col;
      c.beginPath();
      c.arc(px, py + bob, T * 0.46, 0, TAU);
      c.fill();
      c.globalAlpha = 1;
      c.fillStyle = 'rgba(10,14,22,0.9)';
      roundRect(c, px - T * 0.3, py - T * 0.3 + bob, T * 0.6, T * 0.6, 10);
      c.fill();
      c.strokeStyle = col;
      c.lineWidth = 2.5;
      c.stroke();
      // star / upgrade emblem
      c.fillStyle = col;
      c.beginPath();
      c.moveTo(px, py + bob - T * 0.18);
      c.lineTo(px + T * 0.07, py + bob - T * 0.04);
      c.lineTo(px + T * 0.18, py + bob - T * 0.02);
      c.lineTo(px + T * 0.1, py + bob + T * 0.08);
      c.lineTo(px + T * 0.13, py + bob + T * 0.2);
      c.lineTo(px, py + bob + T * 0.13);
      c.lineTo(px - T * 0.13, py + bob + T * 0.2);
      c.lineTo(px - T * 0.1, py + bob + T * 0.08);
      c.lineTo(px - T * 0.18, py + bob - T * 0.02);
      c.lineTo(px - T * 0.07, py + bob - T * 0.04);
      c.closePath();
      c.fill();
      if (up && nearSelf(cs, pk.x, pk.y, range)) {
        labelBox(c, px, py - T * 0.44, [
          { t: up.name, c: col },
          { t: up.desc || 'Улучшение команды', c: '#9fb3cf' },
          { t: `${useKey()} — забрать всей команде`, c: '#9fb3cf' },
        ]);
      }
    } else if (pk.k === 'damage') {
      const dm = damageModsInfo();
      const col = (dm && dm.color) || '#ff8a5c';
      const amt = Number(pk.amt) || Number(dm && dm.bonus) || 0;
      const pulse = 0.75 + 0.25 * Math.sin(timeSec * 5 + pk.id);
      c.globalAlpha = 0.2 * pulse;
      c.fillStyle = col;
      c.beginPath();
      c.arc(px, py + bob, T * 0.46, 0, TAU);
      c.fill();
      c.globalAlpha = 1;
      c.fillStyle = 'rgba(10,14,22,0.9)';
      roundRect(c, px - T * 0.3, py - T * 0.3 + bob, T * 0.6, T * 0.6, 9);
      c.fill();
      c.strokeStyle = col;
      c.lineWidth = 2.5;
      c.stroke();
      // blade emblem with the flat "+N" bonus
      c.fillStyle = col;
      c.beginPath();
      c.moveTo(px, py + bob - T * 0.19);
      c.lineTo(px + T * 0.12, py + bob);
      c.lineTo(px, py + bob + T * 0.19);
      c.lineTo(px - T * 0.12, py + bob);
      c.closePath();
      c.fill();
      c.fillStyle = '#140d12';
      c.font = `800 ${Math.max(9, T * 0.17)}px "Segoe UI", system-ui, sans-serif`;
      c.textAlign = 'center';
      c.textBaseline = 'middle';
      c.fillText(`+${amt}`, px, py + bob + 0.5);
      if (nearSelf(cs, pk.x, pk.y, range)) {
        labelBox(c, px, py - T * 0.44, [
          { t: (dm && dm.name) || 'Модификатор урона', c: col },
          { t: `+${amt} к урону оружия (только вам, складывается)`, c: '#9fb3cf' },
          { t: `${useKey()} — взять`, c: '#9fb3cf' },
        ]);
      }
    }
    c.restore();
  }
}

function drawObjects(c, cs, objects) {
  const T = tileSize();
  const range = pickupRange() + 0.5;
  for (const o of objects) {
    const px = o.x * T;
    const py = o.y * T;
    const near = nearSelf(cs, o.x, o.y, range);
    const used = o.st === 1;
    c.save();
    if (o.k === 'chest') {
      c.fillStyle = used ? '#3a2c22' : '#7a4e28';
      roundRect(c, px - T * 0.36, py - T * 0.22, T * 0.72, T * 0.48, 6);
      c.fill();
      c.strokeStyle = used ? '#4c3b2d' : '#ffd166';
      c.lineWidth = 2.5;
      c.stroke();
      c.fillStyle = used ? '#2c211a' : '#a86a34';
      roundRect(c, px - T * 0.38, py - T * 0.46, T * 0.76, T * 0.3, 8);
      c.fill();
      c.strokeStyle = used ? '#4c3b2d' : '#ffd166';
      c.stroke();
      c.fillStyle = used ? '#4c3b2d' : '#ffe9a8';
      c.beginPath();
      c.arc(px, py - T * 0.12, T * 0.08, 0, TAU);
      c.fill();
      if (near && !used) labelBox(c, px, py - T * 0.55, [{ t: 'Сундук с оружием', c: '#ffd166' }, { t: `${useKey()} — открыть`, c: '#9fb3cf' }]);
    } else if (o.k === 'altar') {
      c.fillStyle = '#3a2f52';
      c.fillRect(px - T * 0.24, py - T * 0.05, T * 0.48, T * 0.38);
      c.strokeStyle = '#6b4fa0';
      c.lineWidth = 2;
      c.strokeRect(px - T * 0.24, py - T * 0.05, T * 0.48, T * 0.38);
      c.fillStyle = used ? '#4a4458' : '#b48cff';
      c.beginPath();
      c.arc(px, py - T * 0.25, T * 0.17, 0, TAU);
      c.fill();
      if (!used) {
        c.globalAlpha = 0.35 + 0.25 * Math.sin(timeSec * 3);
        c.fillStyle = '#d3b4ff';
        c.beginPath();
        c.arc(px, py - T * 0.25, T * 0.28, 0, TAU);
        c.fill();
        c.globalAlpha = 1;
      }
      if (near && !used) labelBox(c, px, py - T * 0.58, [{ t: 'Алтарь', c: '#cdb3ff' }, { t: `${useKey()} — обменять монеты на супер-заряд`, c: '#9fb3cf' }]);
    } else if (o.k === 'fountain') {
      c.fillStyle = used ? '#2b3944' : '#1f5b78';
      c.beginPath();
      c.ellipse(px, py, T * 0.38, T * 0.26, 0, 0, TAU);
      c.fill();
      c.strokeStyle = used ? '#43505c' : '#6bd5ff';
      c.lineWidth = 2;
      c.stroke();
      if (!used) {
        c.strokeStyle = 'rgba(160,225,255,0.6)';
        c.beginPath();
        c.ellipse(px, py, T * (0.16 + 0.1 * ((timeSec * 0.6) % 1)), T * (0.1 + 0.06 * ((timeSec * 0.6) % 1)), 0, 0, TAU);
        c.stroke();
      }
      if (near && !used) labelBox(c, px, py - T * 0.42, [{ t: 'Фонтан', c: '#6bd5ff' }, { t: `${useKey()} — исцелить всех в комнате`, c: '#9fb3cf' }]);
    } else if (o.k === 'shop_offer') {
      const info = o.w ? weaponInfo(o.w) : itemInfo(o.it);
      const col = used ? '#4d5668' : ((info && info.color) || '#ffd166');
      c.fillStyle = used ? '#1a1f2a' : 'rgba(10,14,22,0.9)';
      roundRect(c, px - T * 0.36, py - T * 0.36, T * 0.72, T * 0.72, 8);
      c.fill();
      c.strokeStyle = col;
      c.lineWidth = 2.5;
      c.stroke();
      c.fillStyle = col;
      c.beginPath();
      c.arc(px, py - T * 0.05, T * 0.13, 0, TAU);
      c.fill();
      c.fillStyle = used ? '#6b768a' : '#ffd166';
      c.font = `700 ${Math.max(10, T * 0.24)}px "Segoe UI", sans-serif`;
      c.textAlign = 'center';
      c.fillText(used ? 'продано' : `${o.price}`, px, py + T * 0.24);
      if (near && !used && info) {
        labelBox(c, px, py - T * 0.46, [{ t: info.name, c: col }, { t: `${useKey()} — купить за ${o.price}`, c: '#9fb3cf' }]);
      }
    }
    c.restore();
  }
}

// ---------------------------------------------------------------------------
// Players / bullets
// ---------------------------------------------------------------------------
const playerLastPos = new Map();

function drawPlayers(c, cs, players) {
  const T = tileSize();
  const selfPos = { x: cs.pred.x + cs.corr.x, y: cs.pred.y + cs.corr.y };
  const meta = cs.meta;
  for (const pl of players) {
    const isOwn = pl.id === cs.myId;
    const x = isOwn ? selfPos.x : pl.x;
    const y = isOwn ? selfPos.y : pl.y;
    const aim = isOwn && typeof cs.aimVisual === 'number' ? cs.aimVisual : pl.a;
    const px = x * T;
    const py = y * T;
    const r = T * 0.36;
    const clsMeta = clsInfo(pl.cl);
    const col = (clsMeta && clsMeta.skin && clsMeta.skin.accent) || '#ffd166';
    const prev = playerLastPos.get(pl.id);
    const moved = prev ? Math.hypot(x - prev.x, y - prev.y) : 0;
    const moving = moved > 0.012;
    playerLastPos.set(pl.id, { x, y });

    // own highlight / super aura
    if (isOwn) {
      c.save();
      c.strokeStyle = 'rgba(255, 209, 102, 0.9)';
      c.lineWidth = 2.5;
      c.setLineDash([6, 5]);
      c.beginPath();
      c.arc(px, py, r + 7, 0, TAU);
      c.stroke();
      c.restore();
      if (cs.latest && cs.latest.you && cs.latest.you.super_active) {
        c.save();
        c.globalAlpha = 0.5 + 0.3 * Math.sin(timeSec * 10);
        c.strokeStyle = '#cdb3ff';
        c.lineWidth = 4;
        c.beginPath();
        c.arc(px, py, r + 11, 0, TAU);
        c.stroke();
        c.restore();
      }
    }

    drawShadow(c, px, py, r);
    const dashing = isOwn
      ? !!(cs.dash && cs.dash.left > 0) || !!pl.ds
      : !!pl.ds;
    drawCharacter(c, px, py, r, clsMeta, {
      aim,
      downed: !!pl.dn,
      weapon: pl.dn ? null : pl.w,
      time: timeSec,
      moving,
      dashing,
      attack: isOwn ? cs.attackPulse : 0,
      invuln: pl.iv > 0,
      superActive: isOwn && !!(cs.latest && cs.latest.you && cs.latest.you.super_active),
      clsKey: pl.cl,
    });

    if (pl.iv > 0) {
      c.save();
      c.globalAlpha = 0.55 + 0.25 * Math.sin(timeSec * 12);
      c.strokeStyle = '#7fd3ff';
      c.lineWidth = 3;
      c.beginPath();
      c.arc(px, py, r + 5, 0, TAU);
      c.stroke();
      c.restore();
    }

    // name
    c.save();
    c.font = `700 ${Math.max(10, T * 0.23)}px "Segoe UI", system-ui, sans-serif`;
    c.textAlign = 'center';
    c.textBaseline = 'alphabetic';
    c.lineWidth = 3;
    c.strokeStyle = 'rgba(5,8,14,0.85)';
    c.strokeText(pl.n, px, py - r - 12);
    c.fillStyle = isOwn ? '#ffe6a3' : '#e8eef7';
    c.fillText(pl.n, px, py - r - 12);
    c.restore();

    // hp / armor bars above
    const bw = 46;
    const bx = px - bw / 2;
    const by = py - r - 9;
    c.fillStyle = 'rgba(6,9,15,0.8)';
    c.fillRect(bx, by, bw, 5);
    const hpFrac = Math.max(0, Math.min(1, pl.hp / ((clsMeta && clsMeta.hp) || 100)));
    c.fillStyle = '#e5484d';
    c.fillRect(bx + 1, by + 1, (bw - 2) * hpFrac, 3);
    if (clsMeta && clsMeta.armor > 0) {
      const arFrac = Math.max(0, Math.min(1, pl.ar / clsMeta.armor));
      c.fillStyle = '#4b9dff';
      c.fillRect(bx, by + 6, bw * arFrac, 2);
    }

    if (pl.dn) {
      // revive progress ring
      c.save();
      c.strokeStyle = 'rgba(10,14,22,0.75)';
      c.lineWidth = 4;
      c.beginPath();
      c.arc(px, py, r + 8, 0, TAU);
      c.stroke();
      if (pl.rv > 0) {
        c.strokeStyle = '#7dffa8';
        c.lineWidth = 4;
        c.beginPath();
        c.arc(px, py, r + 8, -Math.PI / 2, -Math.PI / 2 + TAU * pl.rv);
        c.stroke();
      }
      c.fillStyle = '#ff8f94';
      c.font = `900 ${Math.max(12, T * 0.34)}px "Segoe UI", sans-serif`;
      c.textAlign = 'center';
      c.fillText('✚', px, py + T * 0.1);
      c.restore();
    }

    // nearby downed hint for own player
    if (!isOwn && pl.dn && !(cs.latest && cs.latest.players && false)) {
      const d = Math.hypot(selfPos.x - x, selfPos.y - y);
      if (d <= 1.7 && !(cs.latest && cs.latest.players && (cs.latest.players.find((p) => p.id === cs.myId) || {}).dn)) {
        c.save();
        c.font = `600 ${Math.max(10, T * 0.21)}px "Segoe UI", sans-serif`;
        c.textAlign = 'center';
        c.fillStyle = '#9ff0b5';
        c.fillText(pl.rv > 0 ? 'Поднимаем…' : 'Стойте рядом', px, py + r + 20);
        c.restore();
      }
    }
  }
}

function drawBullets(c, bullets) {
  const T = tileSize();
  for (const b of bullets) {
    const px = b.x * T;
    const py = b.y * T;
    const r = Math.max(3, b.r * T * 1.25);
    c.save();
    c.globalAlpha = 0.28;
    c.fillStyle = b.c;
    c.beginPath();
    c.arc(px, py, r * 2.1, 0, TAU);
    c.fill();
    c.globalAlpha = 1;
    c.fillStyle = b.c;
    c.beginPath();
    c.arc(px, py, r, 0, TAU);
    c.fill();
    c.fillStyle = 'rgba(255,255,255,0.75)';
    c.beginPath();
    c.arc(px - r * 0.25, py - r * 0.25, r * 0.35, 0, TAU);
    c.fill();
    if (b.k) {
      c.strokeStyle = 'rgba(255,200,120,0.7)';
      c.lineWidth = 2;
      c.beginPath();
      c.arc(px, py, r * 1.5, 0, TAU);
      c.stroke();
    }
    if (b.en) {
      c.strokeStyle = 'rgba(0,0,0,0.45)';
      c.lineWidth = 1.5;
      c.beginPath();
      c.arc(px, py, r, 0, TAU);
      c.stroke();
    }
    c.restore();
  }
}

// ---------------------------------------------------------------------------
// Aim reticle
// ---------------------------------------------------------------------------
function solidAt(room, tx, ty, locked) {
  if (tx < 0 || ty < 0 || tx >= room.w || ty >= room.h) return true;
  if (room.solid[ty][tx]) return true;
  if (locked && room.doorTiles.has(`${tx},${ty}`)) return true;
  return false;
}

function drawReticle(c, cs) {
  if (!cs.room || !cs.latest) return;
  const m = cs.mouseWorld;
  if (!m) return;
  const T = tileSize();
  const room = cs.room;
  // Keep aiming even when the cursor leaves the room: clamp the aim point to
  // the room bounds so the reticle/sector stay visible at the edge.
  const ax = Math.max(0, Math.min(room.w, m.x));
  const ay = Math.max(0, Math.min(room.h, m.y));
  const sx = cs.pred.x + cs.corr.x;
  const sy = cs.pred.y + cs.corr.y;
  const you = cs.latest.you || {};
  const wid = you.weapons ? you.weapons[you.slot] : null;
  let w = weaponInfo(wid);
  const weapons = you.weapons || [];
  const unarmed = wid === null && weapons.every((x) => x === null);
  if (!w && unarmed) w = unarmedInfo();
  const col = (w && w.color) || '#ffd166';
  const ang = Math.atan2(ay - sy, ax - sx);
  const mx = ax * T;
  const my = ay * T;
  const px = sx * T;
  const py = sy * T;
  c.save();
  // world-space crosshair
  c.globalAlpha = 0.95;
  c.strokeStyle = col;
  c.lineWidth = 2;
  c.beginPath();
  c.arc(mx, my, 7, 0, TAU);
  c.stroke();
  c.beginPath();
  c.moveTo(mx - 12, my); c.lineTo(mx - 4, my);
  c.moveTo(mx + 4, my); c.lineTo(mx + 12, my);
  c.moveTo(mx, my - 12); c.lineTo(mx, my - 4);
  c.moveTo(mx, my + 4); c.lineTo(mx, my + 12);
  c.stroke();
  c.fillStyle = col;
  c.beginPath();
  c.arc(mx, my, 1.6, 0, TAU);
  c.fill();

  if (w && w.kind === 'melee') {
    const rg = floatOr(w.range, 1.4) * T;
    const arc = (floatOr(w.arc_deg, 90) * Math.PI) / 180;
    c.globalAlpha = 0.08;
    c.fillStyle = col;
    c.beginPath();
    c.moveTo(px, py);
    c.arc(px, py, rg, ang - arc / 2, ang + arc / 2);
    c.closePath();
    c.fill();
    c.globalAlpha = 0.65;
    c.strokeStyle = col;
    c.lineWidth = 1.8;
    c.setLineDash([6, 5]);
    c.beginPath();
    c.arc(px, py, rg, ang - arc / 2, ang + arc / 2);
    c.stroke();
    c.beginPath();
    c.moveTo(px + Math.cos(ang - arc / 2) * rg, py + Math.sin(ang - arc / 2) * rg);
    c.lineTo(px, py);
    c.lineTo(px + Math.cos(ang + arc / 2) * rg, py + Math.sin(ang + arc / 2) * rg);
    c.stroke();
    c.setLineDash([]);
  } else if (w) {
    const maxDist = floatOr(w.speed, 20) * floatOr(w.lifetime, 0.9);
    let d = 0;
    const step = 0.12;
    const locked = !!cs.latest.locked;
    while (d < maxDist) {
      const nx = sx + Math.cos(ang) * (d + step);
      const ny = sy + Math.sin(ang) * (d + step);
      if (solidAt(cs.room, Math.floor(nx), Math.floor(ny), locked)) break;
      d += step;
    }
    const endX = px + Math.cos(ang) * d * T;
    const endY = py + Math.sin(ang) * d * T;
    c.globalAlpha = 0.45;
    c.strokeStyle = col;
    c.lineWidth = 1.5;
    c.setLineDash([5, 7]);
    c.beginPath();
    c.moveTo(px + Math.cos(ang) * T * 0.45, py + Math.sin(ang) * T * 0.45);
    c.lineTo(endX, endY);
    c.stroke();
    c.setLineDash([]);
    if (w.kind === 'rocket' && w.aoe_radius) {
      c.globalAlpha = 0.22;
      c.beginPath();
      c.arc(endX, endY, floatOr(w.aoe_radius, 1.8) * T, 0, TAU);
      c.stroke();
    }
    // spread indicator for multi-pellet weapons
    if (floatOr(w.spread_deg, 0) > 0.5 && floatOr(w.pellets, 1) > 1) {
      const sp = (floatOr(w.spread_deg, 0) * Math.PI) / 180;
      c.globalAlpha = 0.25;
      c.beginPath();
      c.moveTo(px, py);
      c.lineTo(px + Math.cos(ang - sp / 2) * d * T, py + Math.sin(ang - sp / 2) * d * T);
      c.moveTo(px, py);
      c.lineTo(px + Math.cos(ang + sp / 2) * d * T, py + Math.sin(ang + sp / 2) * d * T);
      c.stroke();
    }
  }
  c.restore();
}

function floatOr(v, fallback) {
  const n = Number(v);
  return Number.isFinite(n) ? n : fallback;
}

// ---------------------------------------------------------------------------
// Effects rendering
// ---------------------------------------------------------------------------
function drawTele(c) {
  const T = tileSize();
  for (const t of fx.tele) {
    const px = t.x * T;
    const py = t.y * T;
    const frac = Math.max(0, t.life / (t.maxLife || 1));
    const rr = t.r * T;
    c.save();
    c.globalAlpha = 0.12 + 0.18 * (1 - frac);
    c.fillStyle = '#ff5c4a';
    c.beginPath();
    c.arc(px, py, rr, 0, TAU);
    c.fill();
    c.globalAlpha = 0.85;
    c.strokeStyle = '#ff8a6b';
    c.lineWidth = 3;
    c.setLineDash([8, 6]);
    c.beginPath();
    c.arc(px, py, rr, 0, TAU);
    c.stroke();
    c.restore();
  }
}

function drawFx(c) {
  const T = tileSize();
  // melee swings: exact hitbox sector with windup -> active -> fade phases
  for (const s of fx.slashes) {
    const age = Math.max(0, (s.maxLife || 0) - s.life);
    const wu = s.windup || 0;
    const act = s.active || 0.14;
    const fadeT = s.fade || 0.14;
    const px = s.x * T;
    const py = s.y * T;
    const rg = s.rg * T;
    const outset = s.ang - s.arc / 2;
    const end = s.ang + s.arc / 2;
    const active = age >= wu && age < wu + act;
    const fading = age >= wu + act;
    const fade = fading ? Math.max(0, 1 - (age - wu - act) / fadeT) : 1;
    c.save();
    c.lineCap = 'round';

    if (age < wu) {
      // windup: show the exact upcoming hitbox (sector outline + fill)
      const p = wu > 1e-6 ? age / wu : 1;
      c.globalAlpha = 0.08 + 0.10 * p;
      c.fillStyle = s.color;
      c.beginPath();
      c.moveTo(px, py);
      c.arc(px, py, rg, outset, end);
      c.closePath();
      c.fill();
      c.globalAlpha = 0.35 + 0.35 * p;
      c.strokeStyle = s.color;
      c.lineWidth = 2;
      c.setLineDash([6, 5]);
      c.beginPath();
      c.arc(px, py, rg, outset, end);
      c.stroke();
      c.beginPath();
      c.moveTo(px, py);
      c.lineTo(px + Math.cos(outset) * rg, py + Math.sin(outset) * rg);
      c.moveTo(px, py);
      c.lineTo(px + Math.cos(end) * rg, py + Math.sin(end) * rg);
      c.stroke();
      c.setLineDash([]);
    } else {
      // active window: bright full hitbox + clear outline + sweep trail
      const p = Math.min(1, Math.max(0, (age - wu) / act));
      if (!fading) {
        c.globalAlpha = 0.20;
        c.fillStyle = s.color;
        c.beginPath();
        c.moveTo(px, py);
        c.arc(px, py, rg, outset, end);
        c.closePath();
        c.fill();
      }
      c.globalAlpha = fading ? fade : 0.95;
      c.strokeStyle = s.color;
      c.lineWidth = Math.max(2.5, T * 0.06);
      c.beginPath();
      c.arc(px, py, rg, outset, end);
      c.stroke();
      c.beginPath();
      c.moveTo(px, py);
      c.lineTo(px + Math.cos(outset) * rg, py + Math.sin(outset) * rg);
      c.moveTo(px, py);
      c.lineTo(px + Math.cos(end) * rg, py + Math.sin(end) * rg);
      c.stroke();

      if (!fading) {
        const head = outset + s.arc * p;
        const tail = Math.max(outset, head - s.arc * 0.7);
        c.globalAlpha = 0.9;
        c.strokeStyle = '#ffffff';
        c.lineWidth = Math.max(2, T * 0.075);
        c.beginPath();
        c.arc(px, py, rg * 0.97, tail, head);
        c.stroke();
        const steps = 8;
        for (let i = 0; i < steps; i++) {
          const u0 = i / steps;
          const u1 = (i + 1) / steps;
          const a0 = tail + (head - tail) * u0;
          const a1 = tail + (head - tail) * u1;
          const trail = 0.15 + 0.85 * u1;
          c.globalAlpha = 0.75 * trail;
          c.strokeStyle = s.color;
          c.lineWidth = Math.max(2, T * (0.03 + 0.13 * trail));
          c.beginPath();
          c.arc(px, py, rg * (0.82 + 0.14 * trail), a0, a1);
          c.stroke();
        }
        // active spark on the leading edge
        c.globalAlpha = 1;
        c.fillStyle = '#ffffff';
        c.beginPath();
        c.arc(px + Math.cos(head) * rg * 0.97, py + Math.sin(head) * rg * 0.97, Math.max(2, T * 0.055), 0, TAU);
        c.fill();
      }
    }
    c.restore();
  }
  // arcs
  for (const a of fx.arcs) {
    const px = a.x * T;
    const py = a.y * T;
    const alpha = Math.max(0, a.life / a.maxLife);
    c.save();
    c.globalAlpha = alpha * 0.85;
    c.fillStyle = a.color;
    c.beginPath();
    c.moveTo(px, py);
    c.arc(px, py, a.rg * T, a.ang - a.arc / 2, a.ang + a.arc / 2);
    c.closePath();
    c.fill();
    c.globalAlpha = alpha;
    c.strokeStyle = a.color;
    c.lineWidth = a.width;
    c.beginPath();
    c.arc(px, py, a.rg * T, a.ang - a.arc / 2, a.ang + a.arc / 2);
    c.stroke();
    c.restore();
  }
  // rings
  for (const r of fx.rings) {
    const frac = Math.max(0, r.life / r.maxLife);
    const rad = (r.r0 + (r.r1 - r.r0) * (1 - frac)) * T;
    const px = r.x * T;
    const py = r.y * T;
    c.save();
    c.globalAlpha = Math.min(1, frac * 1.2);
    c.strokeStyle = r.color;
    c.lineWidth = r.width;
    c.beginPath();
    c.arc(px, py, Math.max(1, rad), 0, TAU);
    c.stroke();
    c.restore();
  }
  // particles
  for (const p of fx.particles) {
    const frac = Math.max(0, p.life / (p.maxLife || 1));
    c.save();
    c.globalAlpha = Math.min(1, frac * 1.3);
    c.fillStyle = p.color;
    c.beginPath();
    c.arc(p.x * T, p.y * T, p.size, 0, TAU);
    c.fill();
    c.restore();
  }
  // floating texts
  for (const t of fx.texts) {
    const frac = Math.max(0, t.life / (t.maxLife || 1));
    c.save();
    c.globalAlpha = Math.min(1, frac * 1.5);
    c.font = `800 ${t.size}px "Segoe UI", system-ui, sans-serif`;
    c.textAlign = 'center';
    c.lineWidth = 3;
    c.strokeStyle = 'rgba(6,9,15,0.85)';
    const px = t.x * T;
    const py = t.y * T;
    c.strokeText(t.text, px, py);
    c.fillStyle = t.color;
    c.fillText(t.text, px, py);
    c.restore();
  }
}

// ---------------------------------------------------------------------------
// Main draw
// ---------------------------------------------------------------------------
function drawScene(c, cs, interp, now, room, locked, includeEntities) {
  drawRoom(c, room, locked);
  if (!includeEntities) return;
  drawTele(c);
  drawObjects(c, cs, interp.objects || []);
  drawPickups(c, cs, interp.pickups || []);
  drawPlayers(c, cs, interp.players || []);
  for (const e of interp.enemies || []) drawEnemy(c, e, now);
  drawBullets(c, interp.bullets || []);
  drawFx(c);
}

export function draw(cs, interp, now, dt) {
  if (!ctx) return;
  const W = canvasEl.width;
  const H = canvasEl.height;
  ctx.clearRect(0, 0, W, H);
  ctx.fillStyle = '#070a11';
  ctx.fillRect(0, 0, W, H);

  if (!cs.room || !cs.latest) {
    ctx.save();
    ctx.fillStyle = '#5d6b82';
    ctx.font = '600 22px "Segoe UI", system-ui, sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText('Ожидание сервера…', W / 2, H / 2);
    ctx.restore();
    return;
  }

  let tr = cs.transition;
  if (tr) {
    const elapsed = (now - tr.start) / tr.dur;
    if (elapsed >= 1) {
      cs.transition = null;
      tr = null;
    }
  }
  const latestForRoom = cs.latest && cs.latest.room === cs.roomId;
  const locked = latestForRoom && interp.locked !== undefined ? interp.locked : !!cs.room.locked;

  if (tr && tr.oldRoom) {
    const t = Math.max(0, Math.min(1, (now - tr.start) / tr.dur));
    const p = t * t * (3 - 2 * t);
    const dir = tr.dir;
    if (dir && ['N', 'E', 'S', 'W'].includes(dir)) {
      let ox = 0, oy = 0, nx = 0, ny = 0;
      if (dir === 'E') { ox = -W * p; nx = W * (1 - p); }
      else if (dir === 'W') { ox = W * p; nx = -W * (1 - p); }
      else if (dir === 'S') { oy = -H * p; ny = H * (1 - p); }
      else { oy = H * p; ny = -H * (1 - p); }
      ctx.save();
      ctx.translate(ox, oy);
      drawScene(ctx, cs, interp, now, tr.oldRoom, false, false);
      ctx.restore();
      ctx.save();
      ctx.translate(nx, ny);
      drawScene(ctx, cs, interp, now, cs.room, locked, latestForRoom);
      ctx.restore();
    } else {
      // fade for non-adjacent pulls (e.g. party gathered into combat room)
      ctx.save();
      drawScene(ctx, cs, interp, now, tr.oldRoom, false, false);
      ctx.restore();
      ctx.save();
      ctx.globalAlpha = p;
      drawScene(ctx, cs, interp, now, cs.room, locked, latestForRoom);
      ctx.restore();
    }
    drawReticle(ctx, cs);
    return;
  }

  drawScene(ctx, cs, interp, now, cs.room, locked, latestForRoom);
  drawReticle(ctx, cs);
}

// Client-side game state: room parsing, prediction, snapshot interpolation.
import { clsInfo, abilityOf, playerRadius, speedBuffMult } from './content.js';

const INTERP_DELAY_MS = 100;
const EPS = 1e-4;

export const cs = {
  meta: null,
  myId: null,
  cls: null,
  room: null,
  roomId: null,
  snaps: [],
  latest: null,
  phase: 'playing',
  creatorId: null,
  adminPlayers: null,
  pred: { x: 0, y: 0 },
  corr: { x: 0, y: 0 },
  history: [],
  hasSelf: false,
  seq: 0,
  lastStateRoom: null,
  knownRooms: new Map(), // id -> {id,gx,gy,type,subtype,depth,visited,cleared,links:Set("dx,dy")}
  transition: null, // {oldRoom, dir, start, dur, from}
  dash: null, // {left, vx, vy} local prediction mirror of server dash
  mouseWorld: { x: 12, y: 7 },
  attackPulse: 0,
};

export function initSession(meta, id, cls) {
  cs.meta = meta;
  cs.myId = id;
  cs.cls = cls;
  cs.room = null;
  cs.roomId = null;
  cs.snaps = [];
  cs.latest = null;
  cs.phase = 'playing';
  cs.creatorId = null;
  cs.adminPlayers = null;
  cs.pred = { x: 12, y: 7 };
  cs.corr = { x: 0, y: 0 };
  cs.history = [];
  cs.hasSelf = false;
  cs.seq = 0;
  cs.lastStateRoom = null;
  cs.knownRooms = new Map();
  cs.transition = null;
  cs.dash = null;
  cs.mouseWorld = { x: 12, y: 7 };
  cs.attackPulse = 0;
}

function ensureKnown(id, gx, gy, type, subtype, depth) {
  let entry = cs.knownRooms.get(id);
  if (!entry) {
    entry = {
      id, gx, gy, type, subtype, depth,
      visited: false, cleared: false, links: new Set(),
    };
    cs.knownRooms.set(id, entry);
  } else {
    entry.gx = gx;
    entry.gy = gy;
    entry.type = type;
    entry.subtype = subtype;
    entry.depth = depth;
  }
  return entry;
}

function rememberKnown(room, neighbors) {
  const entry = ensureKnown(room.id, room.gx, room.gy, room.type, room.subtype, room.depth);
  entry.visited = true;
  entry.cleared = !!room.cleared;
  for (const n of neighbors || []) {
    const ne = ensureKnown(n.id, n.gx, n.gy, n.type, n.subtype, n.depth);
    ne.visited = ne.visited || !!n.visited;
    ne.cleared = ne.cleared || !!n.cleared;
    const dx = n.gx - room.gx;
    const dy = n.gy - room.gy;
    if (Math.abs(dx) + Math.abs(dy) === 1) {
      entry.links.add(`${dx},${dy}`);
      ne.links.add(`${-dx},${-dy}`);
    }
  }
}

export function resetVisitedRooms() {
  cs.knownRooms = new Map();
  if (cs.room) rememberKnown(cs.room, cs.room.neighbors || []);
}

export function parseRoom(msg) {
  const tiles = msg.rows.map((row) => Array.from(row));
  const solid = tiles.map((row) => row.map((ch) => ch !== '0'));
  const blockHp = new Map();
  for (const b of msg.blocks || []) {
    blockHp.set(`${b.x},${b.y}`, { hp: Number(b.hp), mhp: Number(b.mhp) });
  }
  const doors = new Set(msg.doors || []);
  const doorTiles = new Set();
  const mx = Math.floor(msg.w / 2);
  const my = Math.floor(msg.h / 2);
  for (const d of doors) {
    if (d === 'N') doorTiles.add(`${mx},0`);
    else if (d === 'S') doorTiles.add(`${mx},${msg.h - 1}`);
    else if (d === 'W') doorTiles.add(`0,${my}`);
    else if (d === 'E') doorTiles.add(`${msg.w - 1},${my}`);
  }
  return {
    id: msg.id,
    gx: msg.gx,
    gy: msg.gy,
    type: msg.type,
    subtype: msg.subtype,
    depth: msg.depth,
    w: msg.w,
    h: msg.h,
    tiles,
    solid,
    blockHp,
    doors,
    doorTiles,
    locked: !!msg.locked,
    visited: !!msg.visited,
    cleared: !!msg.cleared,
    neighbors: msg.neighbors || [],
  };
}

export function hitBlock(ev) {
  if (!cs.room || !cs.room.blockHp) return;
  const key = `${ev.tx},${ev.ty}`;
  const cur = cs.room.blockHp.get(key);
  cs.room.blockHp.set(key, { hp: Number(ev.hp), mhp: cur ? cur.mhp : Number(ev.hp) });
}

export function breakBlock(ev) {
  if (!cs.room) return;
  const tx = Number(ev.tx);
  const ty = Number(ev.ty);
  if (tx >= 0 && ty >= 0 && tx < cs.room.w && ty < cs.room.h) {
    cs.room.tiles[ty][tx] = '0';
    cs.room.solid[ty][tx] = false;
  }
  if (cs.room.blockHp) cs.room.blockHp.delete(`${tx},${ty}`);
}

export function setRoom(msg) {
  const prevRoom = cs.room;
  const now = performance.now();
  if (msg.tr && prevRoom && prevRoom.id !== msg.id) {
    cs.transition = {
      oldRoom: prevRoom,
      dir: msg.tr.dir || null,
      from: msg.tr.from || prevRoom.id,
      start: now,
      dur: 260,
    };
  } else {
    cs.transition = null;
  }
  cs.room = parseRoom(msg);
  cs.roomId = msg.id;
  cs.snaps = [];
  cs.history = [];
  cs.corr.x = 0;
  cs.corr.y = 0;
  cs.dash = null;
  rememberKnown(cs.room, msg.neighbors);
}

function isSolid(room, tx, ty, locked) {
  if (tx < 0 || ty < 0 || tx >= room.w || ty >= room.h) return true;
  if (room.solid[ty][tx]) return true;
  if (locked && room.doorTiles.has(`${tx},${ty}`)) return true;
  return false;
}

export function moveBox(room, x, y, half, dx, dy, locked) {
  if (dx !== 0) {
    let nx = x + dx;
    if (dx > 0) {
      for (let tx = Math.floor(nx - half); tx <= Math.floor(nx + half); tx++) {
        if (tx < 0 || tx >= room.w) continue;
        for (let ty = Math.floor(y - half + EPS); ty <= Math.floor(y + half - EPS); ty++) {
          if (ty < 0 || ty >= room.h) continue;
          if (isSolid(room, tx, ty, locked)) nx = Math.min(nx, tx - half - EPS);
        }
      }
    } else {
      for (let tx = Math.floor(nx - half); tx <= Math.floor(nx + half); tx++) {
        if (tx < 0 || tx >= room.w) continue;
        for (let ty = Math.floor(y - half + EPS); ty <= Math.floor(y + half - EPS); ty++) {
          if (ty < 0 || ty >= room.h) continue;
          if (isSolid(room, tx, ty, locked)) nx = Math.max(nx, tx + 1 + half + EPS);
        }
      }
    }
    x = Math.max(half, Math.min(room.w - half, nx));
  }
  if (dy !== 0) {
    let ny = y + dy;
    if (dy > 0) {
      for (let ty = Math.floor(ny - half); ty <= Math.floor(ny + half); ty++) {
        if (ty < 0 || ty >= room.h) continue;
        for (let tx = Math.floor(x - half + EPS); tx <= Math.floor(x + half - EPS); tx++) {
          if (tx < 0 || tx >= room.w) continue;
          if (isSolid(room, tx, ty, locked)) ny = Math.min(ny, ty - half - EPS);
        }
      }
    } else {
      for (let ty = Math.floor(ny - half); ty <= Math.floor(ny + half); ty++) {
        if (ty < 0 || ty >= room.h) continue;
        for (let tx = Math.floor(x - half + EPS); tx <= Math.floor(x + half - EPS); tx++) {
          if (tx < 0 || tx >= room.w) continue;
          if (isSolid(room, tx, ty, locked)) ny = Math.max(ny, ty + 1 + half + EPS);
        }
      }
    }
    y = Math.max(half, Math.min(room.h - half, ny));
  }
  return [x, y];
}

export function selfEntry() {
  if (!cs.latest) return null;
  return cs.latest.players.find((p) => p.id === cs.myId) || null;
}

export function selfRenderPos() {
  return { x: cs.pred.x + cs.corr.x, y: cs.pred.y + cs.corr.y };
}

export function tryStartDash(mx, my, aim) {
  if (!cs.room || !cs.latest || cs.phase === 'defeat' || !cs.myId) return false;
  const self = selfEntry();
  if (!self || self.dn) return false;
  const cls = clsInfo(cs.cls);
  if (!cls || cls.ability !== 'dodge') return false;
  const you = cs.latest.you || {};
  if ((you.abil_cd || 0) > 0.05) return false;
  const ab = abilityOf(cs.cls) || {};
  const speed = Number(ab.dash_speed) || 16;
  const dist = Number(ab.distance) || 3;
  let len = Math.hypot(mx, my);
  let dx;
  let dy;
  if (len < 1e-3) {
    dx = Math.cos(aim);
    dy = Math.sin(aim);
  } else {
    dx = mx / len;
    dy = my / len;
  }
  cs.dash = { left: dist / Math.max(0.01, speed), vx: dx * speed, vy: dy * speed };
  return true;
}

export function applyPrediction(dt, move) {
  if (!cs.room || !cs.latest || cs.phase === 'defeat' || !cs.myId) return;
  const self = selfEntry();
  if (!self || self.dn) return;
  const half = playerRadius();
  const locked = !!cs.latest.locked;
  if (cs.dash && cs.dash.left > 0) {
    cs.dash.left -= dt;
    const [nx, ny] = moveBox(cs.room, cs.pred.x, cs.pred.y, half,
      cs.dash.vx * dt, cs.dash.vy * dt, locked);
    cs.pred.x = nx;
    cs.pred.y = ny;
    if (cs.dash.left <= 0) cs.dash = null;
    return;
  }
  let [mx, my] = move;
  const len = Math.hypot(mx, my);
  if (len < 1e-6) return;
  if (len > 1) { mx /= len; my /= len; }
  const cls = clsInfo(cs.cls);
  if (!cls) return;
  let speed = cls.speed;
  if (cs.latest.you && cs.latest.you.spd_left > 0) speed *= speedBuffMult();
  const [nx, ny] = moveBox(cs.room, cs.pred.x, cs.pred.y, half, mx * speed * dt, my * speed * dt, locked);
  cs.pred.x = nx;
  cs.pred.y = ny;
}

export function decayCorrection(dt) {
  const k = Math.exp(-6 * dt);
  cs.corr.x *= k;
  cs.corr.y *= k;
  if (Math.abs(cs.corr.x) < 1e-4) cs.corr.x = 0;
  if (Math.abs(cs.corr.y) < 1e-4) cs.corr.y = 0;
}

export function nextSeq() {
  cs.seq += 1;
  return cs.seq;
}

export function recordInput(seq, now) {
  cs.history.push({ seq, x: cs.pred.x, y: cs.pred.y, at: now });
  while (cs.history.length > 120 || (cs.history.length && now - cs.history[0].at > 2500)) {
    cs.history.shift();
  }
}

export function onState(msg, now) {
  cs.latest = msg;
  cs.phase = msg.phase;
  cs.creatorId = msg.creator;
  if (msg.admin_players) cs.adminPlayers = msg.admin_players;

  const roomChanged = cs.lastStateRoom !== null && cs.lastStateRoom !== msg.room;
  cs.lastStateRoom = msg.room;
  if (roomChanged) {
    cs.snaps = [];
  }
  const self = msg.players.find((p) => p.id === cs.myId);
  if (self) {
    // Mirror server-authoritative dash state when the client does not have a local one.
    const you = msg.you || null;
    if (you && you.dash_left > 0.005 && !(cs.dash && cs.dash.left > 0)) {
      cs.dash = { left: you.dash_left, vx: you.dash_vx || 0, vy: you.dash_vy || 0 };
    }
    const dashing = !!(cs.dash && cs.dash.left > 0) || !!(you && you.dash_left > 0.01);
    if (!cs.hasSelf || roomChanged) {
      cs.pred.x = self.x;
      cs.pred.y = self.y;
      cs.corr.x = 0;
      cs.corr.y = 0;
      cs.history = [];
      cs.hasSelf = true;
    } else if (dashing) {
      // While dashing, server and client move with the same dash vector; do not
      // fight it with soft correction (that caused the post-dodge model shaking).
      cs.corr.x = 0;
      cs.corr.y = 0;
    } else {
      const seq = msg.you ? msg.you.seq : -1;
      let best = null;
      for (const h of cs.history) {
        if (h.seq === seq) { best = h; break; }
        if (h.seq <= seq) best = h;
      }
      if (best) {
        const ex = self.x - best.x;
        const ey = self.y - best.y;
        const dist = Math.hypot(ex, ey);
        if (dist > 1.0) {
          cs.pred.x = self.x;
          cs.pred.y = self.y;
          cs.corr.x = 0;
          cs.corr.y = 0;
          cs.history = [];
        } else {
          cs.corr.x = ex;
          cs.corr.y = ey;
        }
      } else {
        const ex = self.x - cs.pred.x;
        const ey = self.y - cs.pred.y;
        const dist = Math.hypot(ex, ey);
        if (dist > 1.0) {
          cs.pred.x = self.x;
          cs.pred.y = self.y;
          cs.corr.x = 0;
          cs.corr.y = 0;
        } else if (dist > 0.01) {
          cs.corr.x = ex;
          cs.corr.y = ey;
        }
      }
    }
  }
  cs.snaps.push({ at: now, s: msg });
  while (cs.snaps.length > 90) cs.snaps.shift();
  while (cs.snaps.length && now - cs.snaps[0].at > 2000) cs.snaps.shift();
}

function lerpAngle(a0, a1, t) {
  const d = Math.atan2(Math.sin(a1 - a0), Math.cos(a1 - a0));
  return a0 + d * t;
}

function lerpEntityList(list0, list1, alpha, isPlayer) {
  const prev = new Map();
  for (const e of list0 || []) prev.set(e.id, e);
  const out = [];
  for (const e of list1 || []) {
    const p = prev.get(e.id);
    if (!p) {
      out.push({ ...e });
      continue;
    }
    const copy = { ...e };
    copy.x = p.x + (e.x - p.x) * alpha;
    copy.y = p.y + (e.y - p.y) * alpha;
    if (isPlayer && typeof p.a === 'number' && typeof e.a === 'number') {
      copy.a = lerpAngle(p.a, e.a, alpha);
    }
    out.push(copy);
  }
  return out;
}

export function interpolated(now) {
  const snaps = cs.snaps;
  if (!snaps.length) {
    return { players: [], enemies: [], bullets: [], pickups: [], objects: [], locked: false, state: null };
  }
  const target = now - INTERP_DELAY_MS;
  let i = -1;
  for (let k = 0; k < snaps.length; k++) {
    if (snaps[k].at <= target) i = k;
    else break;
  }
  let s0;
  let s1;
  let alpha;
  if (i < 0) {
    s0 = s1 = snaps[0];
    alpha = 0;
  } else if (i >= snaps.length - 1) {
    s0 = s1 = snaps[snaps.length - 1];
    alpha = 0;
  } else {
    s0 = snaps[i];
    s1 = snaps[i + 1];
    const span = s1.at - s0.at;
    alpha = span > 0 ? (target - s0.at) / span : 0;
    alpha = Math.max(0, Math.min(1, alpha));
  }
  const a = s0.s;
  const b = s1.s;
  return {
    players: lerpEntityList(a.players, b.players, alpha, true),
    enemies: lerpEntityList(a.enemies, b.enemies, alpha, false),
    bullets: lerpEntityList(a.bullets, b.bullets, alpha, false),
    pickups: b.pickups || [],
    objects: b.objects || [],
    locked: !!b.locked,
    state: b,
  };
}

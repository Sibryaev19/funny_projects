// Bootstrap: meta -> join -> websocket -> game loop.
import { setMeta, getMeta } from './content.js';
import { initBase, fetchMeta, connect, send } from './net.js';
import * as input from './input.js';
import * as state from './state.js';
import * as render from './render.js';
import * as ui from './ui.js';
import * as audio from './audio.js';

let meta = null;
let ws = null;
let joined = false;
let pendingJoin = null;
let joinErrorShown = false;
let joinAttempts = 0;
let retryScheduled = false;
let rafPrev = performance.now();

function handleMessage(msg) {
  if (!msg || typeof msg !== 'object') return;
  if (msg.t === 'error') {
    if (!joined) {
      joinErrorShown = true;
      // A page reload can race with the old socket closing; retry "nick busy" briefly.
      if (/занят/i.test(msg.msg || '') && pendingJoin && joinAttempts < 3) {
        joinAttempts += 1;
        retryScheduled = true;
        const pending = pendingJoin;
        setTimeout(() => {
          if (!joined && pendingJoin === pending) attemptJoin(pending);
        }, 400);
        return;
      }
      ui.joinFailed(msg.msg || 'Ошибка входа');
      pendingJoin = null;
    } else {
      ui.toast(msg.msg || 'Ошибка');
    }
    return;
  }
  if (msg.t === 'hello') {
    joined = true;
    pendingJoin = null;
    joinErrorShown = false;
    joinAttempts = 0;
    retryScheduled = false;
    state.initSession(meta, msg.id, msg.cls);
    audio.resetPersonalTracker();
    render.clearFx();
    ui.enterGame(msg);
    render.resize();
    return;
  }
  if (msg.t === 'room') {
    state.setRoom(msg);
    render.clearFx();
    return;
  }
  if (msg.t === 'state') {
    const now = performance.now();
    state.onState(msg, now);
    const evs = msg.ev || [];
    for (const ev of evs) {
      switch (ev.e) {
        case 'toast':
          ui.toast(ev.m);
          break;
        case 'defeat':
          break;
        case 'restart':
          ui.toast('Этаж перезапущен');
          render.clearFx();
          state.resetVisitedRooms();
          break;
        case 'room_clear':
          ui.toast('Комната зачищена!');
          break;
        case 'boss':
          ui.toast(`Босс: ${ev.n}`);
          break;
        case 'boss_phase':
          ui.toast(`${ev.name}: ярость!`);
          break;
        case 'join':
          ui.toast(`${ev.n} присоединился`);
          break;
        case 'leave':
          ui.toast(`${ev.n} покинул игру`);
          break;
        case 'block_hit':
          state.hitBlock(ev);
          break;
        case 'block_break':
          state.breakBlock(ev);
          break;
        default:
          break;
      }
      render.addEventFx(ev, state.cs);
      audio.playGameEvent(ev, state.cs);
    }
    ui.update(state.cs);
  }
}

function handleClose() {
  if (retryScheduled) {
    ws = null;
    return;
  }
  if (joined) {
    joined = false;
    ui.showDisconnect('Соединение с сервером прервано.');
    render.resize();
  } else if (pendingJoin && !joinErrorShown) {
    ui.joinFailed('Не удалось подключиться к серверу');
  }
  pendingJoin = null;
  ws = null;
}

function attemptJoin(pending) {
  pendingJoin = pending;
  joinErrorShown = false;
  retryScheduled = false;
  let sock = null;
  sock = connect(handleMessage, () => {
    if (sock) send(sock, { t: 'join', name: pending.name, cls: pending.cls });
  }, () => {
    if (ws === sock) handleClose();
  });
  ws = sock;
  if (!ws) {
    ui.joinFailed('Не удалось открыть соединение');
    pendingJoin = null;
  }
}

function startJoin(name, cls) {
  audio.unlockAudio();
  joinAttempts = 0;
  attemptJoin({ name, cls });
}

function sendInputTick() {
  if (!joined || !ws || ws.readyState !== 1) return;
  const cs = state.cs;
  let aim = cs.aimVisual || 0;
  if (cs.room) {
    const m = input.mouseClient();
    const w = render.screenToWorld(m.x, m.y);
    // Clamp the aim point to the room so the direction stays valid even when
    // the cursor leaves the room canvas.
    const wx = Math.max(0, Math.min(cs.room.w, w.x));
    const wy = Math.max(0, Math.min(cs.room.h, w.y));
    const sx = cs.pred.x + cs.corr.x;
    const sy = cs.pred.y + cs.corr.y;
    aim = Math.atan2(wy - sy, wx - sx);
    cs.aimVisual = aim;
  }
  const edges = input.consumeEdges();
  const [mx, my] = input.getMove();
  if (edges.ability) state.tryStartDash(mx, my, aim);
  const seq = state.nextSeq();
  state.recordInput(seq, performance.now());
  send(ws, {
    t: 'in', seq, mx, my, aim,
    fire: input.isFire(),
    ability: edges.ability,
    super: edges.super,
    use: edges.use,
    item: edges.item,
    slot: edges.slot,
    cycle: edges.cycle,
  });
}

function frame(now) {
  const dt = Math.min(0.05, Math.max(0, (now - rafPrev) / 1000));
  rafPrev = now;
  if (joined) {
    const cs = state.cs;
    const m = input.mouseClient();
    cs.mouseWorld = render.screenToWorld(m.x, m.y);
    if (cs.attackPulse > 0) cs.attackPulse = Math.max(0, cs.attackPulse - dt * 5.0);
    state.applyPrediction(dt, input.getMove());
    state.decayCorrection(dt);
    render.updateFx(dt);
    const interp = state.interpolated(now);
    audio.trackPersonalPickups(cs);
    render.draw(cs, interp, now, dt);
  }
  audio.updateMusic(joined ? state.cs : null, dt);
  requestAnimationFrame(frame);
}

async function boot() {
  audio.initAudio();
  initBase();
  const canvas = document.getElementById('game');
  try {
    meta = await fetchMeta();
  } catch (err) {
    const el = document.getElementById('join-error');
    if (el) el.textContent = `Не удалось загрузить данные сервера: ${err && err.message ? err.message : err}`;
    const btn = document.getElementById('join-btn');
    if (btn) {
      btn.textContent = 'Перезагрузить';
      btn.disabled = false;
      btn.addEventListener('click', () => window.location.reload());
    }
    return;
  }
  setMeta(meta);
  render.init(canvas);
  input.bind(canvas);
  window.__game = { cs: state.cs, state };
  ui.init(meta, {
    onJoin: startJoin,
    onRestart: () => {
      if (ws) send(ws, { t: 'admin', cmd: 'restart' });
    },
    onApplyPlayer: (id, vals) => {
      if (ws) send(ws, { t: 'admin', cmd: 'set_player', id, ...vals });
    },
    onSetDifficulty: (value) => {
      if (ws) send(ws, { t: 'admin', cmd: 'set_difficulty', value });
    },
    onDropWeapon: (slot) => {
      if (ws) send(ws, { t: 'drop', slot });
    },
    onExit: () => {
      try { if (ws) ws.close(); } catch (e) { /* ignore */ }
      window.location.reload();
    },
  });
  setInterval(sendInputTick, 33);
  requestAnimationFrame(frame);
}

boot();

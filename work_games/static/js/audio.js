// WebAudio SFX module for «Спуск».
//
// Ideas and mechanics are adapted from net-forge's FeelAudio (CueGate, per-cue
// gap/voices, global voice cap, pitch/gain variation, stereo pan, distance
// falloff, unlock on first user gesture), but this is a plain ES module that
// plays the local CC0 Kenney samples in static/audio/sfx/ (no music).
//
// Browser autoplay policy: the AudioContext is created and resumed only from a
// real user gesture (pointerdown / keydown / touchstart). Everything degrades
// silently when WebAudio or fetch is unavailable: no console errors, playCue
// simply returns false.

const MASTER_GAIN = 0.6;
const MAX_VOICES = 18;
const REF_DISTANCE = 4.5; // tiles; full volume within this radius
const MAX_DISTANCE = 28;  // tiles; silent past this radius
const ROLLOFF = 1.15;
const PAN_SPAN = 9;       // tiles to the side for a full -1..1 pan

// Cue table: name -> sample + mix/gate settings.
// `gain` is the cue's level before master gain and before PlayOptions.gain.
const CUES = {
  // Weapons
  shoot: {
    file: 'shoot.ogg', gain: 0.72, pitch: 1.0,
    pitchVar: 0.06, gainVar: 0.08, minGapMs: 40, voices: 6,
  },
  slash: {
    file: 'dash.ogg', gain: 0.55, pitch: 1.05,
    pitchVar: 0.1, gainVar: 0.1, minGapMs: 55, voices: 4,
    filter: { type: 'lowpass', freq: 2600, q: 0.7 },
  },
  // Damage and death
  hit: {
    file: 'hit.ogg', gain: 0.55, pitch: 1.0,
    pitchVar: 0.1, gainVar: 0.1, minGapMs: 35, voices: 5,
  },
  hit_heavy: {
    file: 'impact.ogg', gain: 0.78, pitch: 0.92,
    pitchVar: 0.08, gainVar: 0.08, minGapMs: 55, voices: 3,
  },
  kill: {
    file: 'kill.ogg', gain: 0.62, pitch: 1.0,
    pitchVar: 0.08, gainVar: 0.1, minGapMs: 40, voices: 4,
  },
  big_kill: {
    file: 'big_kill.ogg', gain: 1.0, pitch: 0.72,
    pitchVar: 0.03, gainVar: 0.05, minGapMs: 400, voices: 1,
  },
  hurt: {
    file: 'hurt.ogg', gain: 0.85, pitch: 1.0,
    pitchVar: 0.05, gainVar: 0.06, minGapMs: 110, voices: 2,
  },
  downed: {
    file: 'downed.ogg', gain: 0.9, pitch: 0.95,
    pitchVar: 0.04, gainVar: 0.05, minGapMs: 250, voices: 1,
  },
  revive: {
    file: 'revive.ogg', gain: 0.8, pitch: 1.0,
    pitchVar: 0.04, gainVar: 0.05, minGapMs: 180, voices: 2,
  },
  // Pickups / economy
  coin: {
    file: 'coin.ogg', gain: 0.55, pitch: 1.0,
    pitchVar: 0.07, gainVar: 0.1, minGapMs: 40, voices: 3,
  },
  gem: {
    file: 'gem.ogg', gain: 0.6, pitch: 1.0,
    pitchVar: 0.05, gainVar: 0.08, minGapMs: 45, voices: 3,
  },
  // Movement and abilities
  dash: {
    file: 'dash.ogg', gain: 0.55, pitch: 1.1,
    pitchVar: 0.06, gainVar: 0.08, minGapMs: 110, voices: 2,
  },
  ability: {
    file: 'confirm.ogg', gain: 0.65, pitch: 0.85,
    pitchVar: 0.03, gainVar: 0.05, minGapMs: 100, voices: 2,
    filter: { type: 'lowpass', freq: 3200, q: 0.7 },
  },
  super: {
    file: 'level_up.ogg', gain: 0.85, pitch: 0.92,
    pitchVar: 0.03, gainVar: 0.04, minGapMs: 220, voices: 1,
  },
  // World effects
  explode: {
    file: 'big_kill.ogg', gain: 0.85, pitch: 0.9,
    pitchVar: 0.08, gainVar: 0.08, minGapMs: 90, voices: 3,
    filter: { type: 'lowpass', freq: 4200, q: 0.7 },
  },
  freeze: {
    file: 'gem.ogg', gain: 0.75, pitch: 0.62,
    pitchVar: 0.04, gainVar: 0.06, minGapMs: 140, voices: 2,
    filter: { type: 'lowpass', freq: 5000, q: 0.7 },
  },
  heal: {
    file: 'revive.ogg', gain: 0.62, pitch: 1.08,
    pitchVar: 0.03, gainVar: 0.05, minGapMs: 140, voices: 2,
  },
  boss: {
    file: 'boss.ogg', gain: 0.95, pitch: 0.9,
    pitchVar: 0.02, gainVar: 0.04, minGapMs: 400, voices: 1,
  },
  boss_phase: {
    file: 'boss.ogg', gain: 1.0, pitch: 0.7,
    pitchVar: 0.02, gainVar: 0.03, minGapMs: 500, voices: 1,
  },
  room_clear: {
    file: 'level_up.ogg', gain: 0.8, pitch: 1.06,
    pitchVar: 0.02, gainVar: 0.04, minGapMs: 300, voices: 1,
  },
  // Interactables
  chest: {
    file: 'confirm.ogg', gain: 0.75, pitch: 0.95,
    pitchVar: 0.03, gainVar: 0.05, minGapMs: 120, voices: 2,
  },
  upgrade: {
    file: 'level_up.ogg', gain: 0.85, pitch: 1.0,
    pitchVar: 0.02, gainVar: 0.04, minGapMs: 180, voices: 2,
  },
  pickup: {
    file: 'confirm.ogg', gain: 0.55, pitch: 1.1,
    pitchVar: 0.04, gainVar: 0.06, minGapMs: 55, voices: 3,
  },
  // UI and misc
  ui: {
    file: 'ui.ogg', gain: 0.55, pitch: 1.0,
    pitchVar: 0.03, gainVar: 0.05, minGapMs: 35, voices: 3,
  },
  confirm: {
    file: 'confirm.ogg', gain: 0.7, pitch: 1.0,
    pitchVar: 0.02, gainVar: 0.04, minGapMs: 80, voices: 2,
  },
  telegraph: {
    file: 'confirm.ogg', gain: 0.45, pitch: 0.62,
    pitchVar: 0.03, gainVar: 0.05, minGapMs: 160, voices: 2,
    filter: { type: 'lowpass', freq: 1600, q: 0.7 },
  },
  land: {
    file: 'land.ogg', gain: 0.6, pitch: 1.0,
    pitchVar: 0.08, gainVar: 0.08, minGapMs: 110, voices: 2,
  },
  step: {
    file: 'step.ogg', gain: 0.28, pitch: 1.0,
    pitchVar: 0.12, gainVar: 0.1, minGapMs: 95, voices: 3,
  },
};

const SAMPLE_FILES = Array.from(new Set(Object.values(CUES).map((c) => c.file)));

// Per-weapon character for the single `shoot` sample: pitch/gain/filter.
const SHOT_VARIANTS = {
  pistol: { pitch: 1.0, gain: 1.0, filter: { type: 'lowpass', freq: 5200, q: 0.7 } },
  smg: { pitch: 1.24, gain: 0.68, filter: { type: 'lowpass', freq: 6200, q: 0.7 } },
  shotgun: { pitch: 0.72, gain: 1.2, filter: { type: 'lowpass', freq: 3000, q: 0.8 } },
  sniper: { pitch: 0.52, gain: 1.32, filter: { type: 'lowpass', freq: 2400, q: 0.8 } },
  staff: { pitch: 1.35, gain: 0.85, filter: { type: 'highpass', freq: 500, q: 0.7 } },
  rocket: { pitch: 0.62, gain: 1.28, filter: { type: 'lowpass', freq: 1800, q: 0.8 } },
  frost_staff: { pitch: 1.72, gain: 0.72, filter: { type: 'highpass', freq: 900, q: 0.7 } },
};

// Melee swings share dash.ogg with different weight.
const SLASH_VARIANTS = {
  unarmed: { pitch: 0.9, gain: 0.62, filter: { type: 'lowpass', freq: 1600, q: 0.7 } },
  knife: { pitch: 1.3, gain: 0.72, filter: { type: 'lowpass', freq: 4200, q: 0.7 } },
  sword: { pitch: 0.78, gain: 1.05, filter: { type: 'lowpass', freq: 2400, q: 0.8 } },
};

function clamp(v, lo, hi) {
  return v < lo ? lo : (v > hi ? hi : v);
}

function clockMs() {
  if (typeof performance !== 'undefined' && typeof performance.now === 'function') return performance.now();
  return Date.now();
}

/** Gain for a sound source `distance` tiles away (inverse falloff, 0 past maxDistance). */
export function distanceGain(distance, refDistance = REF_DISTANCE, maxDistance = MAX_DISTANCE, rolloff = ROLLOFF) {
  if (!(distance > refDistance)) return 1;
  if (distance >= maxDistance) return 0;
  return refDistance / (refDistance + rolloff * (distance - refDistance));
}

/**
 * DOM-free decision core: may a cue start now? Enforces a per-cue minimum gap,
 * a per-cue concurrent voice cap and a global voice cap.
 */
export class CueGate {
  constructor(maxVoices = MAX_VOICES) {
    this.maxVoices = maxVoices;
    this.last = new Map();
    this.playing = [];
  }

  allow(name, nowMs, durationMs, minGapMs, cueVoices) {
    const playing = this.playing;
    for (let i = playing.length - 1; i >= 0; i--) {
      if (playing[i].until <= nowMs) playing.splice(i, 1);
    }
    const last = this.last.get(name);
    if (last !== undefined && nowMs - last < minGapMs) return false;
    if (playing.length >= this.maxVoices) return false;
    let mine = 0;
    for (let i = 0; i < playing.length; i++) {
      if (playing[i].name === name) mine++;
    }
    if (mine >= cueVoices) return false;
    this.last.set(name, nowMs);
    playing.push({ name, until: nowMs + Math.max(0, durationMs) });
    return true;
  }

  get voices() {
    return this.playing.length;
  }

  clear() {
    this.last.clear();
    this.playing.length = 0;
  }
}

const gate = new CueGate(MAX_VOICES);

// WebAudio state. `ctx` stays null until unlockAudio() runs from a gesture.
let ctx = null;
let masterNode = null;
let masterGainValue = MASTER_GAIN;
let muted = false;
let initialized = false;
let loadingStarted = false;
let playedCount = 0;
const buffers = new Map();       // file -> AudioBuffer | null
const pendingLoads = new Map();  // file -> Promise<AudioBuffer | null>

let personalTrackId;
let lastCoins = null;
let lastEnergy = null;

function isBrowser() {
  return typeof window !== 'undefined' && typeof document !== 'undefined';
}

function sampleUrl(file) {
  // Relative to this module: static/js/audio.js -> static/audio/sfx/<file>.
  // Works behind a JupyterHub /proxy/<port>/ prefix because no absolute path is used.
  return new URL('../audio/sfx/' + file, import.meta.url).href;
}

function decodeBuffer(c, data) {
  return new Promise((resolve) => {
    let done = false;
    const finish = (buf) => {
      if (done) return;
      done = true;
      resolve(buf || null);
    };
    try {
      const maybe = c.decodeAudioData(data, finish, () => finish(null));
      if (maybe && typeof maybe.then === 'function') {
        maybe.then(finish, () => finish(null));
      }
    } catch (_) {
      finish(null);
    }
  });
}

function loadBuffer(file) {
  if (buffers.has(file)) return buffers.get(file);
  if (pendingLoads.has(file)) return pendingLoads.get(file);
  const c = ctx;
  if (!c || typeof fetch !== 'function') return null;
  const promise = (async () => {
    try {
      const res = await fetch(sampleUrl(file), { cache: 'force-cache' });
      if (!res.ok) return null;
      const data = await res.arrayBuffer();
      return await decodeBuffer(c, data);
    } catch (_) {
      return null;
    }
  })();
  pendingLoads.set(file, promise);
  promise.then((buf) => {
    pendingLoads.delete(file);
    buffers.set(file, buf || null);
  });
  return promise;
}

function startLoading() {
  if (!ctx || loadingStarted) return;
  loadingStarted = true;
  for (const file of SAMPLE_FILES) loadBuffer(file);
}

/**
 * Create/resume the AudioContext. Call from a user gesture (initAudio already
 * binds pointerdown/keydown/touchstart). Safe to call repeatedly; never throws.
 */
export function unlockAudio() {
  if (!isBrowser()) return false;
  music.unlocked = true;
  try {
    if (!ctx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (typeof AC !== 'function') return false;
      ctx = new AC();
      masterNode = ctx.createGain();
      masterNode.gain.value = muted ? 0 : masterGainValue;
      masterNode.connect(ctx.destination);
      startLoading();
    }
    if (ctx.state === 'suspended') {
      const p = ctx.resume();
      if (p && typeof p.catch === 'function') p.catch(() => {});
    }
    return true;
  } catch (_) {
    ctx = null;
    masterNode = null;
    return false;
  }
}

function onDocumentClick(e) {
  try {
    const target = e && e.target;
    if (!target || typeof target.closest !== 'function') return;
    const btn = target.closest('button');
    if (!btn) return;
    if (btn.disabled || btn.getAttribute('aria-disabled') === 'true') return;
    playUi('ui');
  } catch (_) {
    // ignore
  }
}

/**
 * Call once at startup (before any gesture): binds the one-time unlock to
 * pointerdown/keydown/touchstart and the ui.ogg click sound to <button>s.
 * Does NOT create the AudioContext — that happens only inside a gesture.
 */
export function initAudio(opts = {}) {
  if (opts && typeof opts.master === 'number') setMasterGain(opts.master);
  if (opts && typeof opts.muted === 'boolean') muted = !!opts.muted;
  if (!isBrowser() || initialized) return;
  loadMusicSettings();
  initialized = true;
  const gesture = () => { unlockAudio(); };
  try {
    window.addEventListener('pointerdown', gesture, { passive: true, capture: true });
    window.addEventListener('keydown', gesture, { passive: true, capture: true });
    window.addEventListener('touchstart', gesture, { passive: true, capture: true });
    document.addEventListener('click', onDocumentClick, true);
  } catch (_) {
    // ignore
  }
}

export function isAudioReady() {
  return !!(ctx && masterNode && ctx.state === 'running');
}

export function setMasterGain(v) {
  masterGainValue = clamp(Number(v) || 0, 0, 1);
  if (masterNode && ctx) {
    try {
      masterNode.gain.value = muted ? 0 : masterGainValue;
    } catch (_) {
      // ignore
    }
  }
  return masterGainValue;
}

export function getMasterGain() {
  return masterGainValue;
}

export function setMuted(v) {
  muted = !!v;
  if (masterNode && ctx) {
    try {
      masterNode.gain.value = muted ? 0 : masterGainValue;
    } catch (_) {
      // ignore
    }
  }
  return muted;
}

export function isMuted() {
  return muted;
}

export function toggleMuted() {
  return setMuted(!muted);
}

/**
 * Play a named cue. Returns false when muted, locked, unknown, throttled or
 * out of voices.
 * @param {string} name cue name
 * @param {{pitch?: number, gain?: number, pan?: number, distance?: number,
 *          filter?: {type?: string, freq?: number, q?: number} | null}} opts
 */
export function playCue(name, opts = {}) {
  if (muted) return false;
  const cue = CUES[name];
  if (!cue) return false;
  const c = ctx;
  const master = masterNode;
  if (!c || !master) return false;
  if (c.state !== 'running') {
    if (c.state === 'suspended') {
      try {
        const p = c.resume();
        if (p && typeof p.catch === 'function') p.catch(() => {});
      } catch (_) {
        // ignore
      }
    }
    return false;
  }
  if (!buffers.has(cue.file)) {
    loadBuffer(cue.file);
    return false;
  }
  const buf = buffers.get(cue.file);
  if (!buf) return false;

  const pitchVar = cue.pitchVar ?? 0.06;
  const gainVar = cue.gainVar ?? 0.1;
  const basePitch = opts.pitch ?? cue.pitch ?? 1;
  const pitch = clamp(basePitch * (1 + (Math.random() * 2 - 1) * pitchVar), 0.25, 4);
  let gain = (cue.gain ?? 1) * (opts.gain ?? 1) * (1 + (Math.random() * 2 - 1) * gainVar);
  if (opts.distance !== undefined && opts.distance > 0) {
    gain *= distanceGain(opts.distance);
  }
  if (!(gain > 0.002)) return false;

  const durationMs = (buf.duration * 1000) / Math.max(0.25, pitch);
  if (!gate.allow(name, clockMs(), durationMs, cue.minGapMs ?? 40, cue.voices ?? 4)) return false;

  const pan = clamp(opts.pan ?? 0, -1, 1);
  const filterSpec = opts.filter === null ? null : (opts.filter || cue.filter || null);
  try {
    const t = c.currentTime;
    const src = c.createBufferSource();
    src.buffer = buf;
    src.playbackRate.value = pitch;

    const g = c.createGain();
    const level = clamp(gain, 0, 1.5);
    g.gain.setValueAtTime(0, t);
    g.gain.linearRampToValueAtTime(level, t + 0.004);

    let node = src;
    if (filterSpec && filterSpec.freq && typeof c.createBiquadFilter === 'function') {
      const f = c.createBiquadFilter();
      f.type = filterSpec.type || 'lowpass';
      f.frequency.value = clamp(filterSpec.freq, 30, 18000);
      if (filterSpec.q !== undefined) f.Q.value = filterSpec.q;
      node.connect(f);
      node = f;
    }
    node.connect(g);

    let out = g;
    if (Math.abs(pan) > 0.005 && typeof c.createStereoPanner === 'function') {
      const p = c.createStereoPanner();
      p.pan.value = pan;
      g.connect(p);
      out = p;
    }
    out.connect(master);
    src.start(t);
    playedCount++;
    return true;
  } catch (_) {
    return false;
  }
}

/** UI helper: plays a UI cue by name (default 'ui'), centered and unattenuated. */
export function playUi(name = 'ui', opts = {}) {
  const cue = name || 'ui';
  return playCue(cue, { pan: 0, distance: 0, ...opts });
}

function selfPos(cs) {
  if (!cs || !cs.pred || !cs.corr) return null;
  const x = Number(cs.pred.x) + Number(cs.corr.x);
  const y = Number(cs.pred.y) + Number(cs.corr.y);
  if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
  return { x, y };
}

function playerPos(cs, id) {
  if (!cs) return null;
  if (id !== undefined && id !== null && id === cs.myId) return selfPos(cs);
  const list = cs.latest && cs.latest.players;
  if (Array.isArray(list)) {
    for (let i = 0; i < list.length; i++) {
      if (list[i] && list[i].id === id) {
        const x = Number(list[i].x);
        const y = Number(list[i].y);
        if (Number.isFinite(x) && Number.isFinite(y)) return { x, y };
      }
    }
  }
  return null;
}

function eventPos(ev, cs) {
  if (Number.isFinite(ev.x) && Number.isFinite(ev.y)) return { x: ev.x, y: ev.y };
  if (ev.id !== undefined && ev.id !== null) return playerPos(cs, ev.id);
  return null;
}

function spatialBetween(me, p) {
  if (!me || !p) return { pan: 0, distance: 0 };
  const dx = p.x - me.x;
  const dy = p.y - me.y;
  const distance = Math.hypot(dx, dy);
  const pan = distance > 0.05 ? clamp(dx / PAN_SPAN, -1, 1) : 0;
  return { pan, distance };
}

function spatialFor(ev, cs, isSelf) {
  if (isSelf) return { pan: 0, distance: 0 };
  const me = selfPos(cs);
  if (!me) return { pan: 0, distance: 0 };
  const p = eventPos(ev, cs);
  if (!p) return { pan: 0, distance: 0 };
  return spatialBetween(me, p);
}

/**
 * Map a server state event (see docs/protocol.md) to a cue, using the local
 * player position from `cs` for stereo pan and distance falloff. Own events
 * play centered and louder; other players' events are quieter, panned and
 * attenuated. Unknown events are ignored.
 */
export function playGameEvent(ev, cs) {
  if (!ev || typeof ev !== 'object' || muted) return false;
  const myId = cs ? cs.myId : null;
  const hasId = ev.id !== undefined && ev.id !== null;
  const isMine = hasId && myId !== null && myId !== undefined && ev.id === myId;

  switch (ev.e) {
    case 'shot': {
      const v = SHOT_VARIANTS[ev.w] || SHOT_VARIANTS.pistol;
      const sp = spatialFor(ev, cs, isMine);
      return playCue('shoot', {
        pitch: v.pitch,
        gain: v.gain * (isMine ? 1.0 : 0.55),
        pan: sp.pan,
        distance: sp.distance,
        filter: v.filter,
      });
    }
    case 'slash': {
      const v = SLASH_VARIANTS[ev.w] || SLASH_VARIANTS.sword;
      const sp = spatialFor(ev, cs, isMine);
      return playCue('slash', {
        pitch: v.pitch,
        gain: v.gain * (isMine ? 1.0 : 0.55),
        pan: sp.pan,
        distance: sp.distance,
        filter: v.filter,
      });
    }
    case 'hit': {
      const sp = spatialFor(ev, cs, false);
      const d = Number(ev.d) || 0;
      if (ev.to === 'player') {
        const nearSelf = sp.distance < 1.2;
        return playCue('hurt', {
          gain: (nearSelf ? 1.0 : 0.72) * (d >= 20 ? 1.1 : 1),
          pan: sp.pan,
          distance: sp.distance,
        });
      }
      if (d >= 20) {
        return playCue('hit_heavy', {
          gain: Math.min(1.25, 0.8 + d / 120),
          pitch: 1.05 - Math.min(0.25, d / 200),
          pan: sp.pan,
          distance: sp.distance,
        });
      }
      return playCue('hit', {
        gain: Math.min(1.15, 0.85 + d / 80),
        pan: sp.pan,
        distance: sp.distance,
      });
    }
    case 'kill': {
      const sp = spatialFor(ev, cs, false);
      return playCue('kill', { pan: sp.pan, distance: sp.distance });
    }
    case 'explode': {
      const sp = spatialFor(ev, cs, false);
      const r = Number(ev.r) || 1.5;
      return playCue('explode', {
        gain: Math.min(1.3, 0.85 + r * 0.1),
        pan: sp.pan,
        distance: sp.distance,
      });
    }
    case 'block': {
      const sp = spatialFor(ev, cs, false);
      return playCue('hit', {
        pitch: 1.65,
        gain: 0.75,
        filter: { type: 'highpass', freq: 700, q: 0.7 },
        pan: sp.pan,
        distance: sp.distance,
      });
    }
    case 'ability': {
      const k = ev.k;
      if (k === 'freeze' || k === 'heal') return false; // spatial freeze/heal events play these cues
      const sp = spatialFor(ev, cs, isMine);
      if (k === 'dodge') {
        return playCue('dash', {
          pitch: 1.15,
          gain: isMine ? 1.0 : 0.6,
          pan: sp.pan,
          distance: sp.distance,
        });
      }
      return playCue('ability', {
        gain: isMine ? 1.0 : 0.65,
        pan: sp.pan,
        distance: sp.distance,
      });
    }
    case 'super': {
      const sp = spatialFor(ev, cs, isMine);
      return playCue('super', {
        gain: isMine ? 1.0 : 0.65,
        pan: sp.pan,
        distance: sp.distance,
      });
    }
    case 'freeze': {
      const sp = spatialFor(ev, cs, false);
      return playCue('freeze', { pan: sp.pan, distance: sp.distance });
    }
    case 'heal': {
      const sp = spatialFor(ev, cs, false);
      return playCue('heal', { pan: sp.pan, distance: sp.distance });
    }
    case 'whirl': {
      const sp = spatialFor(ev, cs, isMine);
      return playCue('dash', {
        pitch: 1.5,
        gain: isMine ? 0.55 : 0.35,
        pan: sp.pan,
        distance: sp.distance,
      });
    }
    case 'tp': {
      const sp = spatialFor(ev, cs, false);
      return playCue('dash', {
        pitch: 0.72,
        gain: 0.65,
        filter: { type: 'lowpass', freq: 1600, q: 0.7 },
        pan: sp.pan,
        distance: sp.distance,
      });
    }
    case 'chest': {
      const sp = spatialFor(ev, cs, false);
      return playCue('chest', { pan: sp.pan, distance: sp.distance });
    }
    case 'take': {
      const sp = spatialFor(ev, cs, isMine);
      return playCue('pickup', {
        gain: isMine ? 1.0 : 0.55,
        pan: sp.pan,
        distance: sp.distance,
      });
    }
    case 'upgrade_drop': {
      const sp = spatialFor(ev, cs, false);
      return playCue('upgrade', {
        pitch: 1.12,
        gain: 0.6,
        pan: sp.pan,
        distance: sp.distance,
      });
    }
    case 'upgrade': {
      const sp = spatialFor(ev, cs, isMine);
      return playCue('upgrade', {
        gain: isMine ? 1.0 : 0.65,
        pan: sp.pan,
        distance: sp.distance,
      });
    }
    case 'revive': {
      const sp = spatialFor(ev, cs, isMine);
      return playCue('revive', {
        gain: isMine ? 1.0 : 0.7,
        pan: sp.pan,
        distance: sp.distance,
      });
    }
    case 'down': {
      const sp = spatialFor(ev, cs, isMine);
      return playCue('downed', {
        gain: isMine ? 1.0 : 0.75,
        pan: sp.pan,
        distance: sp.distance,
      });
    }
    case 'boss': {
      const sp = spatialFor(ev, cs, false);
      return playCue('boss', {
        pan: sp.pan * 0.7,
        distance: sp.distance * 0.5,
      });
    }
    case 'boss_phase':
      return playCue('boss_phase', { pan: 0, distance: 0 });
    case 'room_clear':
      return playCue('room_clear', { pan: 0, distance: 0 });
    case 'block_hit': {
      const sp = spatialFor(ev, cs, false);
      return playCue('hit', {
        pitch: 1.3,
        gain: 0.5,
        filter: { type: 'lowpass', freq: 2200, q: 0.7 },
        pan: sp.pan,
        distance: sp.distance,
      });
    }
    case 'block_break': {
      const sp = spatialFor(ev, cs, false);
      return playCue('hit_heavy', {
        pitch: 1.15,
        gain: 0.8,
        pan: sp.pan,
        distance: sp.distance,
      });
    }
    case 'mod_drop': {
      const sp = spatialFor(ev, cs, false);
      return playCue('upgrade', {
        pitch: 1.25,
        gain: 0.55,
        pan: sp.pan,
        distance: sp.distance,
      });
    }
    case 'damage_mod': {
      const sp = spatialFor(ev, cs, isMine);
      return playCue('upgrade', {
        pitch: 1.18,
        gain: isMine ? 1.0 : 0.65,
        pan: sp.pan,
        distance: sp.distance,
      });
    }
    case 'telegraph': {
      const sp = spatialFor(ev, cs, false);
      return playCue('telegraph', { pan: sp.pan, distance: sp.distance });
    }
    case 'item': {
      const sp = spatialFor(ev, cs, isMine);
      if (ev.it === 'potion') {
        return playCue('heal', {
          gain: isMine ? 1.0 : 0.65,
          pan: sp.pan,
          distance: sp.distance,
        });
      }
      if (ev.it === 'bomb') return false; // the explode event right after covers it
      return playCue('pickup', {
        pitch: 0.9,
        gain: isMine ? 0.9 : 0.55,
        pan: sp.pan,
        distance: sp.distance,
      });
    }
    case 'toast':
      if (/Босс повержен/i.test(ev.m || '')) {
        return playCue('big_kill', { pan: 0, distance: 0 });
      }
      return false;
    case 'join':
      return playCue('ui', { gain: 0.45, pitch: 1.08, pan: 0, distance: 0 });
    case 'leave':
      return playCue('ui', { gain: 0.4, pitch: 0.9, pan: 0, distance: 0 });
    case 'restart':
      return playCue('ui', { gain: 0.5, pitch: 0.95, pan: 0, distance: 0 });
    case 'defeat':
      return playCue('downed', { gain: 0.8, pitch: 0.7, pan: 0, distance: 0 });
    default:
      return false;
  }
}

/**
 * Forget the personal coin/energy baseline (call on a new session/hello).
 */
export function resetPersonalTracker() {
  personalTrackId = undefined;
  lastCoins = null;
  lastEnergy = null;
}

/**
 * Called from the main loop: watches the private `you.coins` / `you.energy`
 * (which the server sends only to the owner) and plays coin.ogg / gem.ogg
 * when they increase (personal pickups or auto-collect on room clear).
 * Spending (decrease) is silent; the first snapshot only sets the baseline.
 */
export function trackPersonalPickups(cs) {
  if (muted || !cs || !cs.latest) return;
  const you = cs.latest.you;
  if (!you) return;
  if (personalTrackId !== cs.myId) {
    personalTrackId = cs.myId;
    lastCoins = null;
    lastEnergy = null;
  }
  const coins = Number(you.coins);
  const energy = Number(you.energy);
  if (lastCoins === null || lastEnergy === null) {
    lastCoins = Number.isFinite(coins) ? coins : 0;
    lastEnergy = Number.isFinite(energy) ? energy : 0;
    return;
  }
  if (Number.isFinite(coins) && coins > lastCoins) {
    const diff = coins - lastCoins;
    playCue('coin', {
      gain: Math.min(1.25, 0.85 + Math.log10(1 + diff) * 0.15),
      pan: 0,
      distance: 0,
    });
  }
  if (Number.isFinite(energy) && energy > lastEnergy) {
    const diff = energy - lastEnergy;
    playCue('gem', {
      gain: Math.min(1.25, 0.85 + Math.log10(1 + diff) * 0.15),
      pan: 0,
      distance: 0,
    });
  }
  if (Number.isFinite(coins)) lastCoins = coins;
  if (Number.isFinite(energy)) lastEnergy = energy;
}

/** Lightweight diagnostics for debugging / smoke checks. */
export function audioDebug() {
  return {
    initialized,
    ready: isAudioReady(),
    state: ctx ? ctx.state : 'none',
    muted,
    master: masterGainValue,
    played: playedCount,
    voices: gate.voices,
    loaded: Array.from(buffers.values()).filter(Boolean).length,
    totalSamples: SAMPLE_FILES.length,
    cues: Object.keys(CUES),
    music: musicDebug(),
  };
}

// ---------------------------------------------------------------------------
// Background music
// ---------------------------------------------------------------------------
// Level music loops everywhere except a live boss fight; the boss track plays
// only while the current boss room still has a living boss enemy. Both tracks
// are local files in static/audio/music/ streamed through HTMLAudioElement and
// crossfaded. Volumes follow the master gain / mute state; playback starts
// after the first user gesture (same unlock as SFX).
const MUSIC_TRACKS = {
  menu: { file: 'menu.mp3', volume: 0.6 },
  level: { file: 'level.mp3', volume: 0.55 },
  boss: { file: 'boss.mp3', volume: 0.65 },
};
const MUSIC_FADE_SEC = 0.45;
const MUSIC_VOLUME_KEY = 'sg_music_volume';
const MUSIC_ENABLED_KEY = 'sg_music_enabled';
const music = {
  unlocked: false,
  mode: 'none',
  tracks: {},
  retryAt: 0,
  errors: {},
};
let musicVolume = 0.7;
let musicEnabled = true;
let musicSettingsLoaded = false;

function loadMusicSettings() {
  if (!isBrowser() || musicSettingsLoaded) return;
  musicSettingsLoaded = true;
  try {
    const v = window.localStorage.getItem(MUSIC_VOLUME_KEY);
    if (v !== null && Number.isFinite(Number(v))) musicVolume = clamp(Number(v), 0, 1);
    const e = window.localStorage.getItem(MUSIC_ENABLED_KEY);
    if (e !== null) musicEnabled = e !== '0';
  } catch (_) {
    // localStorage may be unavailable (private mode / sandbox)
  }
}

function saveMusicSettings() {
  if (!isBrowser()) return;
  try {
    window.localStorage.setItem(MUSIC_VOLUME_KEY, String(Math.round(musicVolume * 1000) / 1000));
    window.localStorage.setItem(MUSIC_ENABLED_KEY, musicEnabled ? '1' : '0');
  } catch (_) {
    // ignore
  }
}

/** Music volume multiplier 0..1 (persisted in localStorage). */
export function setMusicVolume(v) {
  musicVolume = clamp(Number(v) || 0, 0, 1);
  saveMusicSettings();
  return musicVolume;
}

export function getMusicVolume() {
  loadMusicSettings();
  return musicVolume;
}

/** Master switch for background music only (SFX stay on; persisted). */
export function setMusicEnabled(v) {
  musicEnabled = !!v;
  saveMusicSettings();
  return musicEnabled;
}

export function isMusicEnabled() {
  loadMusicSettings();
  return musicEnabled;
}

function musicUrl(file) {
  return new URL('../audio/music/' + file, import.meta.url).href;
}

function ensureMusicTrack(name) {
  if (!isBrowser() || typeof Audio !== 'function') return null;
  let track = music.tracks[name];
  if (track) return track;
  try {
    const el = new Audio();
    el.src = musicUrl(MUSIC_TRACKS[name].file);
    el.loop = true;
    el.preload = 'auto';
    el.volume = 0;
    el.addEventListener('error', () => { music.errors[name] = true; });
    track = { el, gain: 0, wanted: false };
    music.tracks[name] = track;
    return track;
  } catch (_) {
    return null;
  }
}

function desiredMusicMode(cs) {
  if (!cs) return 'menu';
  if (!cs.room || !cs.latest) return 'none';
  if (cs.phase === 'defeat') return 'none';
  if (cs.latest.room !== cs.roomId) return 'none';
  if (cs.room.type === 'boss') {
    const enemies = cs.latest.enemies || [];
    if (enemies.some((e) => e && e.b)) return 'boss';
  }
  return 'level';
}

/**
 * Called from the main loop every frame: picks the track for the current
 * screen/room/boss state and crossfades. `cs` null (join screen / not joined)
 * plays the menu track; defeat fades to silence.
 */
export function updateMusic(cs, dt = 0.016) {
  if (!isBrowser()) return;
  loadMusicSettings();
  const desired = desiredMusicMode(cs);
  music.mode = desired;
  const mode = musicEnabled ? desired : 'none';
  const step = Math.max(0, dt) / MUSIC_FADE_SEC;
  const now = clockMs();
  const master = masterGainValue * (muted ? 0 : 1) * musicVolume;
  for (const name of Object.keys(MUSIC_TRACKS)) {
    const track = ensureMusicTrack(name);
    if (!track) continue;
    const want = mode === name;
    if (want && !track.wanted) {
      track.wanted = true;
      if (name === 'boss' && track.gain <= 0.001) {
        try { track.el.currentTime = 0; } catch (_) { /* ignore */ }
      }
    } else if (!want) {
      track.wanted = false;
    }
    const target = want ? 1 : 0;
    if (track.gain < target) track.gain = Math.min(target, track.gain + step);
    else if (track.gain > target) track.gain = Math.max(target, track.gain - step);
    const vol = clamp(track.gain * MUSIC_TRACKS[name].volume * master, 0, 1);
    try { track.el.volume = vol; } catch (_) { /* ignore */ }
    if (track.gain > 0.001) {
      if (track.el.paused && music.unlocked && now >= music.retryAt) {
        try {
          const p = track.el.play();
          if (p && typeof p.catch === 'function') {
            p.catch(() => { music.retryAt = now + 500; });
          }
        } catch (_) {
          music.retryAt = now + 500;
        }
      }
    } else if (!track.el.paused) {
      try { track.el.pause(); } catch (_) { /* ignore */ }
    }
  }
}

function musicDebug() {
  const tracks = {};
  for (const name of Object.keys(music.tracks)) {
    const t = music.tracks[name];
    tracks[name] = {
      gain: Math.round((t.gain || 0) * 100) / 100,
      paused: !!t.el.paused,
      volume: Math.round((t.el.volume || 0) * 1000) / 1000,
      time: Math.round((t.el.currentTime || 0) * 10) / 10,
      loop: !!t.el.loop,
    };
  }
  return {
    mode: music.mode,
    enabled: musicEnabled,
    volume: Math.round(musicVolume * 100) / 100,
    unlocked: music.unlocked,
    tracks,
    errors: { ...music.errors },
  };
}

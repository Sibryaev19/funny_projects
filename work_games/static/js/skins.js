// Procedural chibi character skins with animation for «Спуск».
// Pure Canvas 2D, no external images/fonts. Everything scales from the base radius r.
//
// Public API:
//   drawChibi(c, px, py, r, clsMeta, opts = {})
//     c        – CanvasRenderingContext2D
//     px, py   – character centre in canvas pixels
//     r        – base radius in pixels (≈17 in game, 20–25 in previews; any size works)
//     clsMeta  – class meta from config: { name, desc, skin: { body, accent, shape } }
//     opts     – { aim, time, moving, dashing, downed, invuln, superActive, attack, weapon }
//
// The function is self-contained: it calls c.save()/restore(), translates to (px, py)
// and leaves no context state behind. Idle/run/blink/dash animations are deterministic
// functions of opts.time, so calling it every animation frame at 60 fps is safe.

const TAU = Math.PI * 2;
const OUTLINE = '#10141f';
const SKIN = '#ffd9b8';
const HAIR_BROWN = '#7c4a2e';
const HAIR_RANGER = '#54381f';
const HAIR_MAGE = '#e8edff';
const GOLD = '#f2c85c';
const GOLD_LIGHT = '#ffe27a';
const GOLD_DARK = '#5a3d12';

const DEFAULT_BODY = '#9aa7bd';
const DEFAULT_ACCENT = '#ffb454';
const KNOWN_SHAPES = new Set(['knight', 'ranger', 'mage', 'medic']);

// ---------------------------------------------------------------------------
// Small math / colour helpers
// ---------------------------------------------------------------------------
function clamp(v, a, b) { return v < a ? a : (v > b ? b : v); }

function parseHex(v) {
  if (typeof v !== 'string') return null;
  let s = v.trim();
  if (s[0] !== '#') return null;
  s = s.slice(1);
  if (s.length === 3) s = s[0] + s[0] + s[1] + s[1] + s[2] + s[2];
  if (s.length !== 6 || /[^0-9a-f]/i.test(s)) return null;
  return [parseInt(s.slice(0, 2), 16), parseInt(s.slice(2, 4), 16), parseInt(s.slice(4, 6), 16)];
}

function hexRgb(v, fallbackHex) {
  return parseHex(v) || parseHex(fallbackHex) || [154, 167, 189];
}

function css(rgb, a = 1) {
  const r = Math.round(clamp(rgb[0], 0, 255));
  const g = Math.round(clamp(rgb[1], 0, 255));
  const b = Math.round(clamp(rgb[2], 0, 255));
  if (a >= 0.999) return `rgb(${r},${g},${b})`;
  return `rgba(${r},${g},${b},${clamp(a, 0, 1).toFixed(3)})`;
}

function mixRgb(a, b, k) {
  return [a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k, a[2] + (b[2] - a[2]) * k];
}
function lightenRgb(rgb, k) { return mixRgb(rgb, [255, 255, 255], k); }
function darkenRgb(rgb, k) { return mixRgb(rgb, [0, 0, 0], k); }

function makePal(bodyHex, accentHex) {
  const bodyRgb = hexRgb(bodyHex, DEFAULT_BODY);
  const accentRgb = hexRgb(accentHex, DEFAULT_ACCENT);
  return {
    bodyRgb, accentRgb,
    body: css(bodyRgb),
    bodyLight: css(lightenRgb(bodyRgb, 0.18)),
    bodyLighter: css(lightenRgb(bodyRgb, 0.42)),
    bodyHighlight: css(lightenRgb(bodyRgb, 0.65)),
    bodyDark: css(darkenRgb(bodyRgb, 0.20)),
    bodyDarker: css(darkenRgb(bodyRgb, 0.38)),
    bodyDeep: css(darkenRgb(bodyRgb, 0.58)),
    accent: css(accentRgb),
    accentLight: css(lightenRgb(accentRgb, 0.28)),
    accentLighter: css(lightenRgb(accentRgb, 0.52)),
    accentDark: css(darkenRgb(accentRgb, 0.22)),
    accentDarker: css(darkenRgb(accentRgb, 0.42)),
  };
}

function resolveSkin(clsMeta) {
  const m = (clsMeta && typeof clsMeta === 'object') ? clsMeta : {};
  const sk = (m.skin && typeof m.skin === 'object') ? m.skin : {};
  let shape = typeof sk.shape === 'string' ? sk.shape.toLowerCase() : '';
  if (!KNOWN_SHAPES.has(shape)) {
    const nm = typeof m.name === 'string' ? m.name.toLowerCase() : '';
    if (/рыцар|knight|паладин/.test(nm)) shape = 'knight';
    else if (/стрел|лучник|ranger|охотник/.test(nm)) shape = 'ranger';
    else if (/маг|mage|волшеб|колдун/.test(nm)) shape = 'mage';
    else if (/медик|medic|врач|лекар/.test(nm)) shape = 'medic';
    else shape = 'generic';
  }
  const body = parseHex(sk.body) ? sk.body : DEFAULT_BODY;
  const accent = parseHex(sk.accent) ? sk.accent : DEFAULT_ACCENT;
  return { body, accent, shape };
}

function normalizeWeapon(w) {
  if (!w) return null;
  if (typeof w === 'string') {
    // Tolerate a bare weapon id/name if a caller passes one instead of the descriptor.
    const nm = w.toLowerCase();
    const kind = /нож|меч|клинок|sword|knife|dagger/.test(nm) ? 'melee'
      : /ракет|rocket|launcher/.test(nm) ? 'rocket' : 'gun';
    return {
      kind,
      color: kind === 'melee' ? '#d9e3f5' : (kind === 'rocket' ? '#ff6b6b' : '#ffd866'),
      name: w,
    };
  }
  if (typeof w !== 'object') return null;
  const kind = w.kind === 'melee' || w.kind === 'rocket' ? w.kind : 'gun';
  const fallbackColor = kind === 'melee' ? '#d9e3f5' : (kind === 'rocket' ? '#ff6b6b' : '#ffd866');
  return {
    kind,
    color: parseHex(w.color) ? w.color : fallbackColor,
    name: typeof w.name === 'string' ? w.name : '',
  };
}

// Deterministic blink curve (two blinks per 3.7 s cycle), 0..1.
function blinkAt(t) {
  const p = ((t % 3.7) + 3.7) % 3.7;
  if (p < 0.15) return Math.sin((p / 0.15) * Math.PI);
  if (p > 2.15 && p < 2.28) return Math.sin(((p - 2.15) / 0.13) * Math.PI);
  return 0;
}

// ---------------------------------------------------------------------------
// Path helpers
// ---------------------------------------------------------------------------
function rr(c, x, y, w, h, rad) {
  const r = Math.max(0, Math.min(rad, Math.abs(w) / 2, Math.abs(h) / 2));
  c.beginPath();
  c.moveTo(x + r, y);
  c.lineTo(x + w - r, y);
  c.arcTo(x + w, y, x + w, y + r, r);
  c.lineTo(x + w, y + h - r);
  c.arcTo(x + w, y + h, x + w - r, y + h, r);
  c.lineTo(x + r, y + h);
  c.arcTo(x, y + h, x, y + h - r, r);
  c.lineTo(x, y + r);
  c.arcTo(x, y, x + r, y, r);
  c.closePath();
}

function star4(c, x, y, rad, rot = 0) {
  c.beginPath();
  for (let i = 0; i < 8; i++) {
    const a = rot + i * Math.PI / 4;
    const rr2 = i % 2 === 0 ? rad : rad * 0.38;
    const px = x + Math.cos(a) * rr2;
    const py = y + Math.sin(a) * rr2;
    if (i === 0) c.moveTo(px, py); else c.lineTo(px, py);
  }
  c.closePath();
}

function torsoPath(c, sw, hw, topY, botY) {
  const rad = Math.min(sw, hw) * 0.32;
  c.beginPath();
  c.moveTo(-sw, topY + rad);
  c.quadraticCurveTo(-sw, topY, -sw + rad, topY);
  c.lineTo(sw - rad, topY);
  c.quadraticCurveTo(sw, topY, sw, topY + rad);
  c.lineTo(hw, botY - rad);
  c.quadraticCurveTo(hw, botY, hw - rad, botY);
  c.lineTo(-hw + rad, botY);
  c.quadraticCurveTo(-hw, botY, -hw, botY - rad);
  c.closePath();
}

function drawCross(c, x, y, half, th, fill) {
  c.fillStyle = fill;
  rr(c, x - th / 2, y - half, th, half * 2, th * 0.35); c.fill();
  rr(c, x - half, y - th / 2, half * 2, th, th * 0.35); c.fill();
}

// ---------------------------------------------------------------------------
// Draw helpers shared by all classes
// ---------------------------------------------------------------------------
function drawHand(c, x, y, env) {
  const { R } = env;
  const lw = Math.max(1.0, R * 0.065);
  c.beginPath();
  c.arc(x, y, 0.105 * R, 0, TAU);
  c.fillStyle = SKIN;
  c.fill();
  c.strokeStyle = OUTLINE;
  c.lineWidth = lw;
  c.stroke();
}

function drawArmSegment(c, env, shX, shY, hx, hy) {
  const { R, arm } = env;
  const lw = Math.max(1.0, R * 0.06);
  c.lineCap = 'round';
  c.strokeStyle = OUTLINE;
  c.lineWidth = arm.w + lw * 1.7;
  c.beginPath(); c.moveTo(shX, shY); c.lineTo(hx, hy); c.stroke();
  c.strokeStyle = arm.sleeve;
  c.lineWidth = arm.w;
  c.beginPath(); c.moveTo(shX, shY); c.lineTo(hx, hy); c.stroke();
  if (arm.cuffSize > 0) {
    const k = 0.72;
    const cx = shX + (hx - shX) * k;
    const cy = shY + (hy - shY) * k;
    c.beginPath();
    c.arc(cx, cy, arm.cuffSize, 0, TAU);
    c.fillStyle = arm.cuff;
    c.fill();
    c.strokeStyle = OUTLINE;
    c.lineWidth = Math.max(0.8, R * 0.045);
    c.stroke();
  }
}

function makeArm(env) {
  const { R, pal, shape } = env;
  if (shape === 'knight') return { w: 0.16 * R, sleeve: pal.body, cuff: pal.accent, cuffSize: 0.085 * R };
  if (shape === 'ranger') return { w: 0.155 * R, sleeve: pal.accent, cuff: pal.body, cuffSize: 0 };
  if (shape === 'mage') return { w: 0.19 * R, sleeve: pal.body, cuff: pal.accent, cuffSize: 0.115 * R };
  if (shape === 'medic') return { w: 0.16 * R, sleeve: pal.body, cuff: pal.accent, cuffSize: 0.085 * R };
  return { w: 0.155 * R, sleeve: pal.body, cuff: pal.accent, cuffSize: 0.08 * R };
}

function drawSideArm(c, env, side) {
  const { R, face, t, runActive, runPh, dashing, downed } = env;
  const shX = side * 0.31 * R;
  const shY = 0.17 * R;
  let hx = side * 0.44 * R;
  let hy = 0.50 * R;
  if (!downed) {
    const swing = runActive ? Math.sin(runPh + (side === face ? 0 : Math.PI)) : 0;
    hx += face * swing * 0.09 * R;
    hy -= Math.abs(swing) * 0.025 * R + Math.sin(t * 2.4 + (side === face ? 0.4 : 1.2)) * 0.012 * R;
    if (dashing) { hx -= face * 0.16 * R; hy += 0.02 * R; }
  }
  drawArmSegment(c, env, shX, shY, hx, hy);
  drawHand(c, hx, hy, env);
}

// ---------------------------------------------------------------------------
// Legs / shoes
// ---------------------------------------------------------------------------
function drawLegs(c, env) {
  const { R, pal, shape, runActive, runPh, face, dashing } = env;
  const lw = Math.max(1.0, R * 0.065);
  let legCol, shoeCol;
  if (shape === 'knight') {
    legCol = css(darkenRgb(pal.bodyRgb, 0.42));
    shoeCol = css(darkenRgb(pal.bodyRgb, 0.24));
  } else if (shape === 'ranger') {
    legCol = css(darkenRgb(pal.accentRgb, 0.28));
    shoeCol = css(darkenRgb(pal.accentRgb, 0.46));
  } else if (shape === 'medic') {
    legCol = '#4a546c';
    shoeCol = css(darkenRgb(pal.accentRgb, 0.28));
  } else if (shape === 'mage') {
    legCol = css(darkenRgb(pal.accentRgb, 0.25));
    shoeCol = css(darkenRgb(pal.accentRgb, 0.10));
  } else {
    legCol = css(darkenRgb(pal.bodyRgb, 0.45));
    shoeCol = css(darkenRgb(pal.bodyRgb, 0.55));
  }

  if (shape === 'mage') {
    // Robe hides the legs; only little shoes peek out.
    for (const side of [-1, 1]) {
      const ph = runActive ? Math.sin(runPh + (side < 0 ? 0 : Math.PI)) : 0;
      const fx = side * 0.19 * R + (runActive ? face * ph * 0.10 * R : 0);
      const fy = 0.885 * R - (runActive ? Math.max(0, ph) * 0.06 * R : 0);
      c.beginPath();
      c.ellipse(fx + face * 0.035 * R, fy, 0.125 * R, 0.07 * R, 0, 0, TAU);
      c.fillStyle = shoeCol; c.fill();
      c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();
    }
    return;
  }

  for (const side of [-1, 1]) {
    const ph = runActive ? Math.sin(runPh + (side < 0 ? 0 : Math.PI)) : 0;
    const lift = runActive ? Math.max(0, ph) * 0.10 * R : 0;
    const stride = runActive ? face * ph * 0.13 * R : 0;
    const trail = dashing ? -face * 0.08 * R : 0;
    const hipX = side * 0.19 * R + trail * 0.4;
    const footX = hipX + stride + trail;
    const hipY = 0.66 * R;
    const footY = 0.875 * R - lift;

    c.lineCap = 'round';
    c.strokeStyle = OUTLINE;
    c.lineWidth = 0.19 * R + lw * 1.7;
    c.beginPath(); c.moveTo(hipX, hipY); c.lineTo(footX, footY); c.stroke();
    c.strokeStyle = legCol;
    c.lineWidth = 0.19 * R;
    c.beginPath(); c.moveTo(hipX, hipY); c.lineTo(footX, footY); c.stroke();

    // shoe
    c.beginPath();
    c.ellipse(footX + face * 0.045 * R, footY + 0.015 * R, 0.145 * R, 0.078 * R, 0, 0, TAU);
    c.fillStyle = shoeCol; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();
    // tiny shoe highlight
    c.strokeStyle = 'rgba(255,255,255,0.22)';
    c.lineWidth = Math.max(0.6, R * 0.03);
    c.beginPath();
    c.ellipse(footX + face * 0.03 * R - 0.03 * R, footY - 0.005 * R, 0.06 * R, 0.025 * R, 0, 0, TAU);
    c.stroke();
  }
}

// ---------------------------------------------------------------------------
// Torsos / outfits
// ---------------------------------------------------------------------------
function drawKnightTorso(c, env) {
  const { R, pal } = env;
  const lw = Math.max(1.2, R * 0.085);
  const thin = Math.max(0.8, R * 0.045);

  // side tassets
  for (const s of [-1, 1]) {
    c.save();
    c.translate(s * 0.22 * R, 0.74 * R);
    c.rotate(s * 0.18);
    rr(c, -0.13 * R, -0.06 * R, 0.26 * R, 0.22 * R, 0.06 * R);
    c.fillStyle = pal.bodyDark; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();
    c.restore();
  }

  // breastplate
  torsoPath(c, 0.33 * R, 0.29 * R, 0.02 * R, 0.80 * R);
  c.fillStyle = pal.body; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();

  // plate shading clipped to torso
  c.save();
  torsoPath(c, 0.33 * R, 0.29 * R, 0.02 * R, 0.80 * R);
  c.clip();
  c.fillStyle = 'rgba(0,0,0,0.13)'; c.fillRect(0.12 * R, 0, 0.30 * R, 0.90 * R);
  c.fillStyle = 'rgba(255,255,255,0.36)';
  c.beginPath(); c.ellipse(-0.16 * R, 0.34 * R, 0.065 * R, 0.20 * R, 0.12, 0, TAU); c.fill();
  c.restore();

  // red tabard
  rr(c, -0.10 * R, 0.10 * R, 0.20 * R, 0.66 * R, 0.05 * R);
  c.fillStyle = pal.accent; c.fill();
  c.strokeStyle = css(darkenRgb(pal.accentRgb, 0.4)); c.lineWidth = thin; c.stroke();
  rr(c, -0.065 * R, 0.17 * R, 0.04 * R, 0.44 * R, 0.02 * R);
  c.fillStyle = 'rgba(255,255,255,0.26)'; c.fill();

  // emblem
  star4(c, 0, 0.40 * R, 0.065 * R, 0);
  c.fillStyle = GOLD_LIGHT; c.fill();
  c.strokeStyle = css(darkenRgb(pal.accentRgb, 0.5)); c.lineWidth = Math.max(0.6, R * 0.03); c.stroke();

  // belt + buckle
  rr(c, -0.31 * R, 0.62 * R, 0.62 * R, 0.075 * R, 0.03 * R);
  c.fillStyle = pal.bodyDeep; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = thin; c.stroke();
  rr(c, -0.075 * R, 0.60 * R, 0.15 * R, 0.115 * R, 0.03 * R);
  c.fillStyle = GOLD; c.fill();
  c.strokeStyle = GOLD_DARK; c.lineWidth = Math.max(0.7, R * 0.035); c.stroke();

  // shoulder pauldrons
  for (const s of [-1, 1]) {
    c.beginPath();
    c.arc(s * 0.345 * R, 0.165 * R, 0.145 * R, 0, TAU);
    c.fillStyle = pal.bodyLight; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();
    c.strokeStyle = 'rgba(255,255,255,0.5)';
    c.lineWidth = Math.max(0.7, R * 0.04);
    c.lineCap = 'round';
    c.beginPath();
    c.arc(s * 0.345 * R, 0.165 * R, 0.08 * R, Math.PI * 1.05, Math.PI * 1.65);
    c.stroke();
    c.beginPath();
    c.arc(s * 0.36 * R, 0.18 * R, 0.035 * R, 0, TAU);
    c.fillStyle = pal.accent; c.fill();
  }
}

function drawRangerTails(c, env) {
  const { R, pal, t, face, runActive, runPh, dashing } = env;
  const lw = Math.max(1.0, R * 0.075);
  const dir = -face;
  const baseX = face * 0.18 * R;
  const baseY = 0.27 * R;
  for (let k = 0; k < 2; k++) {
    const phase = k * 1.15;
    const sway = Math.sin(t * 3.0 + phase) * 0.085 * R
      + (runActive ? Math.sin(runPh + phase) * 0.07 * R : 0)
      + (dashing ? 0.20 * R : 0);
    const len = (0.94 + k * 0.17) * R;
    const tipX = baseX + dir * len + (dashing ? dir * 0.16 * R : 0);
    const tipY = baseY + (0.13 + k * 0.08) * R + sway + Math.sin(t * 2.3 + k) * 0.03 * R;
    const midX = baseX + dir * len * 0.5;
    const midY = baseY + (k === 0 ? -0.04 : 0.04) * R - sway * 0.55;
    c.beginPath();
    c.moveTo(baseX, baseY - 0.03 * R + k * 0.045 * R);
    c.quadraticCurveTo(midX, midY - 0.09 * R, tipX, tipY);
    c.quadraticCurveTo(midX, midY + 0.13 * R, baseX, baseY + 0.085 * R + k * 0.04 * R);
    c.closePath();
    c.fillStyle = k === 0 ? pal.body : pal.bodyDark;
    c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = lw; c.lineJoin = 'round'; c.stroke();
    c.strokeStyle = css(darkenRgb(pal.bodyRgb, 0.32), 0.55);
    c.lineWidth = Math.max(0.6, R * 0.032);
    c.beginPath();
    c.moveTo(baseX + dir * 0.10 * R, baseY + 0.025 * R + k * 0.03 * R);
    c.quadraticCurveTo(midX, midY + 0.01 * R, tipX - dir * 0.10 * R, tipY);
    c.stroke();
  }
}

function drawRangerTorso(c, env) {
  const { R, pal, face } = env;
  const lw = Math.max(1.2, R * 0.085);
  const thin = Math.max(0.8, R * 0.045);

  // brown jacket
  torsoPath(c, 0.32 * R, 0.335 * R, 0.02 * R, 0.80 * R);
  c.fillStyle = pal.accent; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();

  c.save();
  torsoPath(c, 0.32 * R, 0.335 * R, 0.02 * R, 0.80 * R);
  c.clip();
  c.fillStyle = 'rgba(0,0,0,0.16)'; c.fillRect(0.12 * R, 0, 0.32 * R, 0.90 * R);
  c.fillStyle = 'rgba(255,255,255,0.10)'; c.fillRect(-0.34 * R, 0.10 * R, 0.12 * R, 0.70 * R);
  c.restore();

  // seam
  c.strokeStyle = css(darkenRgb(pal.accentRgb, 0.42));
  c.lineWidth = thin; c.lineCap = 'round';
  c.beginPath(); c.moveTo(0, 0.28 * R); c.lineTo(0, 0.78 * R); c.stroke();

  // little pockets
  for (const s of [-1, 1]) {
    rr(c, s * 0.17 * R - 0.075 * R, 0.50 * R, 0.15 * R, 0.095 * R, 0.03 * R);
    c.strokeStyle = css(darkenRgb(pal.accentRgb, 0.45), 0.8);
    c.lineWidth = thin; c.stroke();
  }

  // belt + brass buckle
  rr(c, -0.33 * R, 0.63 * R, 0.66 * R, 0.08 * R, 0.03 * R);
  c.fillStyle = pal.bodyDeep; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = thin; c.stroke();
  rr(c, -0.07 * R, 0.612 * R, 0.14 * R, 0.105 * R, 0.03 * R);
  c.fillStyle = GOLD; c.fill();
  c.strokeStyle = GOLD_DARK; c.lineWidth = Math.max(0.7, R * 0.035); c.stroke();

  // green scarf wrap
  c.beginPath();
  c.ellipse(0, 0.22 * R, 0.36 * R, 0.115 * R, 0, 0, TAU);
  c.fillStyle = pal.body; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();
  c.strokeStyle = 'rgba(255,255,255,0.30)';
  c.lineWidth = Math.max(0.8, R * 0.045); c.lineCap = 'round';
  c.beginPath();
  c.ellipse(-0.04 * R, 0.21 * R, 0.24 * R, 0.06 * R, 0, Math.PI * 1.08, Math.PI * 1.75);
  c.stroke();

  // knot
  c.beginPath();
  c.arc(face * 0.25 * R, 0.29 * R, 0.10 * R, 0, TAU);
  c.fillStyle = pal.bodyLight; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = Math.max(1.0, R * 0.075); c.stroke();
  c.strokeStyle = css(darkenRgb(pal.bodyRgb, 0.35));
  c.lineWidth = thin;
  c.beginPath();
  c.arc(face * 0.25 * R, 0.29 * R, 0.055 * R, 0.2, 2.6);
  c.stroke();
}

function drawMageTorso(c, env) {
  const { R, pal, t } = env;
  const lw = Math.max(1.2, R * 0.085);
  const thin = Math.max(0.8, R * 0.045);

  // flare robe
  torsoPath(c, 0.27 * R, 0.43 * R, 0.02 * R, 0.86 * R);
  c.fillStyle = pal.body; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();

  c.save();
  torsoPath(c, 0.27 * R, 0.43 * R, 0.02 * R, 0.86 * R);
  c.clip();
  c.fillStyle = 'rgba(0,0,0,0.16)'; c.fillRect(0.14 * R, 0, 0.36 * R, 0.90 * R);
  c.fillStyle = 'rgba(255,255,255,0.24)';
  c.beginPath(); c.ellipse(-0.20 * R, 0.44 * R, 0.06 * R, 0.26 * R, 0.12, 0, TAU); c.fill();
  c.strokeStyle = 'rgba(0,0,0,0.18)'; c.lineWidth = thin; c.lineCap = 'round';
  for (const s of [-1, 1]) {
    c.beginPath();
    c.moveTo(s * 0.14 * R, 0.46 * R);
    c.lineTo(s * 0.19 * R, 0.74 * R);
    c.stroke();
  }
  // hem band
  c.fillStyle = pal.accent; c.fillRect(-0.5 * R, 0.77 * R, 1.0 * R, 0.12 * R);
  c.fillStyle = GOLD_LIGHT; c.fillRect(-0.5 * R, 0.755 * R, 1.0 * R, 0.025 * R);
  c.restore();

  // collar mantle
  c.beginPath();
  c.moveTo(-0.33 * R, 0.06 * R);
  c.lineTo(-0.33 * R, 0.14 * R);
  c.quadraticCurveTo(-0.28 * R, 0.29 * R, 0, 0.36 * R);
  c.quadraticCurveTo(0.28 * R, 0.29 * R, 0.33 * R, 0.14 * R);
  c.lineTo(0.33 * R, 0.06 * R);
  c.closePath();
  c.fillStyle = pal.accent; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = lw * 0.85; c.lineJoin = 'round'; c.stroke();
  // gold trim on mantle edge
  c.strokeStyle = css(lightenRgb(pal.accentRgb, 0.55), 0.8);
  c.lineWidth = Math.max(0.7, R * 0.03);
  c.beginPath();
  c.moveTo(-0.27 * R, 0.17 * R);
  c.quadraticCurveTo(-0.2 * R, 0.27 * R, 0, 0.325 * R);
  c.quadraticCurveTo(0.2 * R, 0.27 * R, 0.27 * R, 0.17 * R);
  c.stroke();

  // center placket
  rr(c, -0.058 * R, 0.30 * R, 0.116 * R, 0.45 * R, 0.045 * R);
  c.fillStyle = pal.accent; c.fill();
  c.strokeStyle = css(darkenRgb(pal.accentRgb, 0.45)); c.lineWidth = thin; c.stroke();

  // gold star on chest
  const sp = 0.82 + 0.18 * Math.sin(t * 3.0);
  star4(c, 0, 0.50 * R, 0.085 * R * sp, 0);
  c.fillStyle = GOLD_LIGHT; c.fill();
  c.strokeStyle = '#6a4b12'; c.lineWidth = Math.max(0.6, R * 0.03); c.stroke();
  c.beginPath();
  c.arc(0, 0.37 * R, 0.03 * R, 0, TAU);
  c.arc(0, 0.64 * R, 0.03 * R, 0, TAU);
  c.fillStyle = '#ffe9a8'; c.fill();
}

function drawMedicTorso(c, env) {
  const { R, pal } = env;
  const lw = Math.max(1.2, R * 0.085);
  const thin = Math.max(0.8, R * 0.045);

  // white coat
  torsoPath(c, 0.33 * R, 0.385 * R, 0.02 * R, 0.84 * R);
  c.fillStyle = pal.body; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();

  c.save();
  torsoPath(c, 0.33 * R, 0.385 * R, 0.02 * R, 0.84 * R);
  c.clip();
  c.fillStyle = 'rgba(0,0,0,0.10)'; c.fillRect(0.14 * R, 0, 0.34 * R, 0.90 * R);
  c.fillStyle = 'rgba(255,255,255,0.45)';
  c.beginPath(); c.ellipse(-0.18 * R, 0.40 * R, 0.05 * R, 0.24 * R, 0.10, 0, TAU); c.fill();
  // red hem trim
  c.fillStyle = pal.accent;
  c.fillRect(-0.5 * R, 0.805 * R, 1.0 * R, 0.05 * R);
  c.restore();

  // placket + buttons
  c.strokeStyle = 'rgba(70,82,104,0.5)';
  c.lineWidth = thin; c.lineCap = 'round';
  c.beginPath(); c.moveTo(0, 0.30 * R); c.lineTo(0, 0.80 * R); c.stroke();
  for (const by of [0.43, 0.555]) {
    c.beginPath();
    c.arc(0, by * R, 0.04 * R, 0, TAU);
    c.fillStyle = pal.accent; c.fill();
    c.strokeStyle = css(darkenRgb(pal.accentRgb, 0.35)); c.lineWidth = Math.max(0.6, R * 0.028); c.stroke();
  }

  // red belt + light buckle
  rr(c, -0.34 * R, 0.62 * R, 0.68 * R, 0.075 * R, 0.03 * R);
  c.fillStyle = pal.accent; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = thin; c.stroke();
  rr(c, -0.065 * R, 0.603 * R, 0.13 * R, 0.108 * R, 0.028 * R);
  c.fillStyle = '#f5f7fb'; c.fill();
  c.strokeStyle = '#5a6274'; c.lineWidth = Math.max(0.7, R * 0.035); c.stroke();

  // chest cross badge
  drawCross(c, -0.17 * R, 0.39 * R, 0.10 * R, 0.052 * R, pal.accent);

  // red V collar trim
  c.strokeStyle = pal.accent;
  c.lineWidth = Math.max(1.0, R * 0.06); c.lineCap = 'round'; c.lineJoin = 'round';
  c.beginPath();
  c.moveTo(-0.17 * R, 0.10 * R);
  c.lineTo(0, 0.27 * R);
  c.lineTo(0.17 * R, 0.10 * R);
  c.stroke();

  // coat pocket hints
  for (const s of [-1, 1]) {
    rr(c, s * 0.20 * R - 0.07 * R, 0.48 * R, 0.14 * R, 0.10 * R, 0.03 * R);
    c.strokeStyle = 'rgba(70,82,104,0.38)';
    c.lineWidth = thin;
    c.stroke();
  }
}

function drawGenericTorso(c, env) {
  const { R, pal } = env;
  const lw = Math.max(1.2, R * 0.085);
  const thin = Math.max(0.8, R * 0.045);
  torsoPath(c, 0.31 * R, 0.35 * R, 0.02 * R, 0.80 * R);
  c.fillStyle = pal.body; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();
  c.save();
  torsoPath(c, 0.31 * R, 0.35 * R, 0.02 * R, 0.80 * R);
  c.clip();
  c.fillStyle = 'rgba(0,0,0,0.12)'; c.fillRect(0.12 * R, 0, 0.32 * R, 0.90 * R);
  c.restore();
  // accent belt + scarf collar
  rr(c, -0.32 * R, 0.62 * R, 0.64 * R, 0.075 * R, 0.03 * R);
  c.fillStyle = pal.accent; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = thin; c.stroke();
  c.beginPath();
  c.ellipse(0, 0.20 * R, 0.34 * R, 0.10 * R, 0, 0, TAU);
  c.fillStyle = pal.accentLight; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = lw * 0.85; c.stroke();
}

function drawTorso(c, env) {
  switch (env.shape) {
    case 'knight': drawKnightTorso(c, env); break;
    case 'ranger': drawRangerTorso(c, env); break;
    case 'mage': drawMageTorso(c, env); break;
    case 'medic': drawMedicTorso(c, env); break;
    default: drawGenericTorso(c, env); break;
  }
}

// ---------------------------------------------------------------------------
// Head: base, hair, headwear, face
// ---------------------------------------------------------------------------
function drawHeadBack(c, env) {
  const { R, pal, shape, hr, hy } = env;
  const lw = Math.max(1.0, R * 0.075);
  if (shape === 'medic') {
    for (const s of [-1, 1]) {
      c.save();
      c.translate(s * 0.60 * R, hy + 0.24 * R);
      c.rotate(s * 0.12);
      c.beginPath();
      c.ellipse(0, 0, 0.135 * R, 0.33 * R, 0, 0, TAU);
      c.fillStyle = HAIR_BROWN; c.fill();
      c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();
      c.restore();
    }
  } else if (shape === 'mage') {
    for (const s of [-1, 1]) {
      c.beginPath();
      c.ellipse(s * 0.58 * R, hy + 0.20 * R, 0.10 * R, 0.20 * R, s * 0.2, 0, TAU);
      c.fillStyle = HAIR_MAGE; c.fill();
      c.strokeStyle = OUTLINE; c.lineWidth = lw * 0.85; c.stroke();
    }
  } else if (shape === 'ranger') {
    for (const s of [-1, 1]) {
      c.beginPath();
      c.ellipse(s * 0.58 * R, hy + 0.16 * R, 0.11 * R, 0.19 * R, s * 0.3, 0, TAU);
      c.fillStyle = css(darkenRgb(pal.accentRgb, 0.2)); c.fill();
      c.strokeStyle = OUTLINE; c.lineWidth = lw * 0.85; c.stroke();
    }
  } else if (shape === 'generic') {
    c.beginPath();
    c.arc(0, hy - 0.02 * R, hr * 1.03, Math.PI * 0.92, Math.PI * 2.08);
    c.lineTo(hr * 0.92, hy + 0.12 * R);
    c.lineTo(-hr * 0.92, hy + 0.12 * R);
    c.closePath();
    c.fillStyle = '#6b4a32'; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();
  }
}

function drawHeadBase(c, env) {
  const { R, hr, hy } = env;
  const lw = Math.max(1.2, R * 0.085);

  // ears (peek behind the head circle)
  for (const s of [-1, 1]) {
    c.beginPath();
    c.arc(s * hr * 0.98, hy + 0.08 * R, 0.12 * R, 0, TAU);
    c.fillStyle = SKIN; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();
  }

  // head
  c.beginPath();
  c.arc(0, hy, hr, 0, TAU);
  c.fillStyle = SKIN; c.fill();

  // soft shade / highlight clipped to head
  c.save();
  c.beginPath();
  c.arc(0, hy, hr, 0, TAU);
  c.clip();
  c.fillStyle = 'rgba(196, 120, 86, 0.20)';
  c.beginPath();
  c.ellipse(0, hy + hr * 0.92, hr * 0.95, hr * 0.55, 0, 0, TAU);
  c.fill();
  c.fillStyle = 'rgba(255,255,255,0.24)';
  c.beginPath();
  c.ellipse(-hr * 0.36, hy - hr * 0.44, hr * 0.40, hr * 0.26, -0.5, 0, TAU);
  c.fill();
  c.restore();

  // outline
  c.beginPath();
  c.arc(0, hy, hr, 0, TAU);
  c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();
}

function drawHairFront(c, env) {
  const { R, pal, shape, hr, hy } = env;
  const lw = Math.max(0.9, R * 0.065);

  if (shape === 'medic') {
    // bangs peeking under the cap
    c.beginPath();
    c.moveTo(-0.52 * R, -0.70 * R);
    c.quadraticCurveTo(-0.42 * R, -0.585 * R, -0.28 * R, -0.63 * R);
    c.quadraticCurveTo(-0.14 * R, -0.56 * R, 0.0 * R, -0.625 * R);
    c.quadraticCurveTo(0.16 * R, -0.56 * R, 0.30 * R, -0.63 * R);
    c.quadraticCurveTo(0.42 * R, -0.585 * R, 0.52 * R, -0.70 * R);
    c.lineTo(0.52 * R, -0.84 * R);
    c.lineTo(-0.52 * R, -0.84 * R);
    c.closePath();
    c.fillStyle = HAIR_BROWN; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = lw; c.lineJoin = 'round'; c.stroke();
    // side curls
    for (const s of [-1, 1]) {
      c.beginPath();
      c.arc(s * 0.65 * R, -0.14 * R, 0.09 * R, 0, TAU);
      c.fillStyle = HAIR_BROWN; c.fill();
      c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();
    }
  } else if (shape === 'ranger') {
    const hair = HAIR_RANGER;
    c.beginPath();
    c.moveTo(-0.48 * R, -0.71 * R);
    c.quadraticCurveTo(-0.36 * R, -0.60 * R, -0.22 * R, -0.64 * R);
    c.quadraticCurveTo(-0.08 * R, -0.565 * R, 0.06 * R, -0.635 * R);
    c.quadraticCurveTo(0.20 * R, -0.57 * R, 0.34 * R, -0.65 * R);
    c.quadraticCurveTo(0.42 * R, -0.62 * R, 0.48 * R, -0.71 * R);
    c.lineTo(0.48 * R, -0.84 * R);
    c.lineTo(-0.48 * R, -0.84 * R);
    c.closePath();
    c.fillStyle = hair; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = lw; c.lineJoin = 'round'; c.stroke();
    // sideburn tufts
    for (const s of [-1, 1]) {
      c.beginPath();
      c.moveTo(s * 0.54 * R, -0.55 * R);
      c.quadraticCurveTo(s * 0.72 * R, -0.42 * R, s * 0.66 * R, -0.22 * R);
      c.quadraticCurveTo(s * 0.56 * R, -0.34 * R, s * 0.50 * R, -0.44 * R);
      c.closePath();
      c.fillStyle = hair; c.fill();
      c.strokeStyle = OUTLINE; c.lineWidth = lw; c.lineJoin = 'round'; c.stroke();
    }
  } else if (shape === 'mage') {
    c.beginPath();
    c.moveTo(-0.45 * R, -0.73 * R);
    c.quadraticCurveTo(-0.30 * R, -0.62 * R, -0.16 * R, -0.65 * R);
    c.quadraticCurveTo(0.0 * R, -0.59 * R, 0.16 * R, -0.65 * R);
    c.quadraticCurveTo(0.30 * R, -0.62 * R, 0.45 * R, -0.73 * R);
    c.lineTo(0.45 * R, -0.84 * R);
    c.lineTo(-0.45 * R, -0.84 * R);
    c.closePath();
    c.fillStyle = HAIR_MAGE; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = lw; c.lineJoin = 'round'; c.stroke();
    for (const s of [-1, 1]) {
      c.beginPath();
      c.moveTo(s * 0.55 * R, -0.56 * R);
      c.quadraticCurveTo(s * 0.70 * R, -0.38 * R, s * 0.62 * R, -0.12 * R);
      c.quadraticCurveTo(s * 0.58 * R, -0.34 * R, s * 0.49 * R, -0.44 * R);
      c.closePath();
      c.fillStyle = HAIR_MAGE; c.fill();
      c.strokeStyle = OUTLINE; c.lineWidth = lw * 0.85; c.lineJoin = 'round'; c.stroke();
    }
  } else if (shape === 'generic') {
    const hair = '#6b4a32';
    c.beginPath();
    c.arc(0, hy, hr * 1.03, Math.PI * 1.00, Math.PI * 2.00);
    c.quadraticCurveTo(0.30 * R, -0.58 * R, 0.10 * R, -0.64 * R);
    c.quadraticCurveTo(-0.12 * R, -0.56 * R, -0.34 * R, -0.65 * R);
    c.closePath();
    c.fillStyle = hair; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = lw; c.lineJoin = 'round'; c.stroke();
  }
}

function drawKnightHelmet(c, env) {
  const { R, pal, t, face, hy, runActive, runPh, dashing } = env;
  const lw = Math.max(1.2, R * 0.085);
  const d = -face;
  const sway = Math.sin(t * 3.0) * 0.045 * R
    + (runActive ? Math.sin(runPh * 2) * 0.025 * R : 0)
    + (dashing ? d * 0.10 * R : 0);

  // --- red plume (behind the dome) ---
  c.save();
  // darker back feather
  c.beginPath();
  c.moveTo(-0.08 * R, -1.19 * R);
  c.bezierCurveTo(-0.04 * R, -1.36 * R, d * 0.20 * R + sway * 0.3, -1.52 * R, d * 0.52 * R + sway * 0.8, -1.46 * R);
  c.quadraticCurveTo(d * 0.68 * R + sway, -1.41 * R, d * 0.62 * R + sway, -1.28 * R);
  c.quadraticCurveTo(d * 0.38 * R + sway * 0.5, -1.33 * R, d * 0.12 * R, -1.21 * R);
  c.closePath();
  c.fillStyle = css(darkenRgb(pal.accentRgb, 0.24));
  c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = lw; c.lineJoin = 'round'; c.stroke();

  // main plume
  c.beginPath();
  c.moveTo(-0.12 * R, -1.20 * R);
  c.bezierCurveTo(-0.06 * R, -1.40 * R, d * 0.14 * R + sway * 0.3, -1.63 * R, d * 0.48 * R + sway, -1.59 * R);
  c.quadraticCurveTo(d * 0.74 * R + sway * 1.2, -1.56 * R, d * 0.82 * R + sway * 1.6, -1.35 * R);
  c.quadraticCurveTo(d * 0.58 * R + sway * 1.0, -1.42 * R, d * 0.34 * R + sway * 0.5, -1.33 * R);
  c.quadraticCurveTo(d * 0.10 * R, -1.25 * R, 0.12 * R, -1.19 * R);
  c.closePath();
  c.fillStyle = pal.accent; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();
  // plume highlight
  c.strokeStyle = css(lightenRgb(pal.accentRgb, 0.42), 0.75);
  c.lineWidth = Math.max(0.8, R * 0.045); c.lineCap = 'round';
  c.beginPath();
  c.moveTo(-0.02 * R, -1.25 * R);
  c.quadraticCurveTo(d * 0.16 * R + sway * 0.4, -1.49 * R, d * 0.47 * R + sway * 0.8, -1.54 * R);
  c.stroke();
  // strand
  c.strokeStyle = css(darkenRgb(pal.accentRgb, 0.35), 0.75);
  c.lineWidth = Math.max(0.6, R * 0.03);
  c.beginPath();
  c.moveTo(0.02 * R, -1.22 * R);
  c.quadraticCurveTo(d * 0.24 * R + sway * 0.4, -1.40 * R, d * 0.58 * R + sway * 1.0, -1.45 * R);
  c.stroke();
  c.restore();

  // --- steel dome ---
  const rh = 0.73 * R;
  const ang = 0.24;
  const ex = Math.cos(ang) * rh;
  const ey = hy - Math.sin(ang) * rh;
  const domePath = () => {
    c.beginPath();
    c.arc(0, hy, rh, Math.PI + ang, Math.PI * 2 - ang, false);
    c.quadraticCurveTo(0.40 * R, hy - 0.27 * R, 0, hy - 0.20 * R);
    c.quadraticCurveTo(-0.40 * R, hy - 0.27 * R, -ex, ey);
    c.closePath();
  };
  domePath();
  c.fillStyle = pal.body; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = lw; c.lineJoin = 'round'; c.stroke();

  // dome shading clipped
  c.save();
  domePath(); c.clip();
  c.fillStyle = 'rgba(255,255,255,0.42)';
  c.beginPath(); c.ellipse(-0.28 * R, hy - 0.36 * R, 0.28 * R, 0.14 * R, -0.45, 0, TAU); c.fill();
  c.fillStyle = 'rgba(0,0,0,0.16)';
  c.beginPath(); c.ellipse(0.42 * R, hy + 0.02 * R, 0.34 * R, 0.34 * R, 0, 0, TAU); c.fill();
  c.restore();

  // central crest ridge on the dome
  c.strokeStyle = 'rgba(255,255,255,0.55)';
  c.lineWidth = Math.max(0.8, R * 0.045); c.lineCap = 'round';
  c.beginPath();
  c.moveTo(0, hy - rh + 0.06 * R);
  c.lineTo(0, -0.74 * R);
  c.stroke();
  c.strokeStyle = 'rgba(0,0,0,0.15)';
  c.lineWidth = Math.max(0.6, R * 0.03);
  c.beginPath();
  c.moveTo(0.05 * R, hy - rh + 0.11 * R);
  c.lineTo(0.05 * R, -0.79 * R);
  c.stroke();

  // visor / brow trim
  c.strokeStyle = css(darkenRgb(pal.bodyRgb, 0.30));
  c.lineWidth = Math.max(1.0, R * 0.06); c.lineCap = 'round';
  c.beginPath();
  c.moveTo(-0.66 * R, -0.675 * R);
  c.quadraticCurveTo(0, -0.785 * R, 0.66 * R, -0.675 * R);
  c.stroke();
  c.strokeStyle = 'rgba(255,255,255,0.55)';
  c.lineWidth = Math.max(0.7, R * 0.035); c.lineCap = 'round';
  c.beginPath();
  c.moveTo(-0.56 * R, -0.705 * R);
  c.quadraticCurveTo(-0.22 * R, -0.762 * R, 0.06 * R, -0.752 * R);
  c.stroke();

  // cheek guards
  for (const s of [-1, 1]) {
    c.beginPath();
    c.moveTo(s * 0.695 * R, -0.66 * R);
    c.quadraticCurveTo(s * 0.79 * R, -0.42 * R, s * 0.73 * R, -0.16 * R);
    c.quadraticCurveTo(s * 0.69 * R, -0.06 * R, s * 0.58 * R, -0.09 * R);
    c.quadraticCurveTo(s * 0.565 * R, -0.32 * R, s * 0.59 * R, -0.62 * R);
    c.closePath();
    c.fillStyle = pal.bodyDark; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();
    c.strokeStyle = 'rgba(255,255,255,0.35)';
    c.lineWidth = Math.max(0.7, R * 0.035); c.lineCap = 'round';
    c.beginPath();
    c.moveTo(s * 0.66 * R, -0.50 * R);
    c.quadraticCurveTo(s * 0.70 * R, -0.34 * R, s * 0.67 * R, -0.18 * R);
    c.stroke();
    // rivet
    c.beginPath();
    c.arc(s * 0.645 * R, -0.58 * R, 0.038 * R, 0, TAU);
    c.fillStyle = pal.bodyLighter; c.fill();
    c.strokeStyle = css(darkenRgb(pal.bodyRgb, 0.45)); c.lineWidth = Math.max(0.5, R * 0.025); c.stroke();
  }

  // nose guard
  rr(c, -0.058 * R, -0.715 * R, 0.116 * R, 0.47 * R, 0.055 * R);
  c.fillStyle = pal.bodyLight; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = Math.max(1.0, R * 0.07); c.stroke();
  rr(c, -0.024 * R, -0.67 * R, 0.033 * R, 0.35 * R, 0.018 * R);
  c.fillStyle = 'rgba(255,255,255,0.45)'; c.fill();
}

function drawRangerHat(c, env) {
  const { R, pal, t, face, runActive, runPh, dashing } = env;
  const lw = Math.max(1.2, R * 0.085);
  const thin = Math.max(0.8, R * 0.045);
  const tilt = face * 0.045 + Math.sin(t * 2.2) * 0.018 + (runActive ? -face * 0.025 : 0);

  c.save();
  c.translate(0, -0.90 * R);
  c.rotate(tilt);

  // brim underside
  c.beginPath();
  c.ellipse(0, 0.03 * R, 1.01 * R, 0.195 * R, 0, 0, TAU);
  c.fillStyle = css(darkenRgb(pal.bodyRgb, 0.30)); c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();
  // brim top
  c.beginPath();
  c.ellipse(0, 0, 0.985 * R, 0.175 * R, 0, 0, TAU);
  c.fillStyle = pal.body; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();
  // brim highlight
  c.strokeStyle = 'rgba(255,255,255,0.34)';
  c.lineWidth = Math.max(0.8, R * 0.05); c.lineCap = 'round';
  c.beginPath();
  c.ellipse(0, 0.005 * R, 0.72 * R, 0.105 * R, 0, Math.PI * 1.08, Math.PI * 1.55);
  c.stroke();

  // crown
  const crownPath = () => {
    c.beginPath();
    c.moveTo(-0.50 * R, 0.06 * R);
    c.quadraticCurveTo(-0.56 * R, -0.14 * R, -0.36 * R, -0.30 * R);
    c.quadraticCurveTo(-0.16 * R, -0.45 * R, 0.05 * R, -0.57 * R);
    c.quadraticCurveTo(0.23 * R, -0.44 * R, 0.37 * R, -0.28 * R);
    c.quadraticCurveTo(0.55 * R, -0.12 * R, 0.50 * R, 0.06 * R);
    c.quadraticCurveTo(0, 0.17 * R, -0.50 * R, 0.06 * R);
    c.closePath();
  };
  crownPath();
  c.fillStyle = pal.bodyLight; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = lw; c.lineJoin = 'round'; c.stroke();

  // crown shading clipped
  c.save();
  crownPath(); c.clip();
  c.fillStyle = 'rgba(0,0,0,0.14)'; c.fillRect(0.14 * R, -0.7 * R, 0.5 * R, 0.9 * R);
  c.fillStyle = 'rgba(255,255,255,0.30)';
  c.beginPath(); c.ellipse(-0.26 * R, -0.16 * R, 0.07 * R, 0.22 * R, 0.42, 0, TAU); c.fill();
  c.strokeStyle = css(darkenRgb(pal.bodyRgb, 0.3), 0.6);
  c.lineWidth = thin;
  c.beginPath();
  c.moveTo(-0.30 * R, -0.12 * R);
  c.quadraticCurveTo(-0.05 * R, -0.26 * R, 0.22 * R, -0.22 * R);
  c.stroke();
  c.restore();

  // brown hat band
  c.beginPath();
  c.moveTo(-0.49 * R, -0.02 * R);
  c.quadraticCurveTo(0, 0.10 * R, 0.49 * R, -0.02 * R);
  c.lineTo(0.47 * R, 0.09 * R);
  c.quadraticCurveTo(0, 0.21 * R, -0.47 * R, 0.09 * R);
  c.closePath();
  c.fillStyle = pal.accent; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = thin; c.stroke();
  // gold buckle
  rr(c, -0.085 * R, -0.035 * R, 0.17 * R, 0.14 * R, 0.035 * R);
  c.fillStyle = GOLD; c.fill();
  c.strokeStyle = GOLD_DARK; c.lineWidth = thin; c.stroke();
  rr(c, -0.035 * R, 0.005 * R, 0.07 * R, 0.06 * R, 0.015 * R);
  c.fillStyle = '#7a5518'; c.fill();
  c.restore();

  // cream feather tucked into the band
  const sway = Math.sin(t * 3.4) * 0.05 * R
    + (runActive ? Math.sin(runPh) * 0.03 * R : 0)
    + (dashing ? face * 0.10 * R : 0);
  const bx = face * 0.26 * R, by = -0.85 * R;
  const tx = face * 0.61 * R + sway, ty = -1.46 * R;
  c.beginPath();
  c.moveTo(bx, by);
  c.quadraticCurveTo(face * 0.34 * R + sway * 0.2, -1.02 * R, tx, ty);
  c.quadraticCurveTo(face * 0.80 * R + sway * 0.85, -1.16 * R, bx, by);
  c.closePath();
  c.fillStyle = '#ffe8a8'; c.fill();
  c.strokeStyle = '#43301a'; c.lineWidth = Math.max(1.0, R * 0.06); c.lineJoin = 'round'; c.stroke();
  // quill
  c.strokeStyle = 'rgba(90,62,28,0.65)';
  c.lineWidth = Math.max(0.6, R * 0.03); c.lineCap = 'round';
  c.beginPath();
  c.moveTo(bx + face * 0.02 * R, by - 0.02 * R);
  c.quadraticCurveTo(face * 0.50 * R + sway * 0.5, -1.18 * R, tx - face * 0.04 * R, ty + 0.07 * R);
  c.stroke();
  // feather barb hints
  c.strokeStyle = 'rgba(90,62,28,0.45)';
  c.lineWidth = Math.max(0.5, R * 0.022);
  for (let k = 0; k < 2; k++) {
    const f = 0.42 + k * 0.24;
    const px = bx + (tx - bx) * f;
    const py = by + (ty - by) * f;
    c.beginPath();
    c.moveTo(px, py);
    c.lineTo(px - face * 0.07 * R, py + 0.04 * R);
    c.stroke();
  }
}

function drawMageHat(c, env) {
  const { R, pal, t, face, runActive, runPh, dashing } = env;
  const lw = Math.max(1.2, R * 0.085);
  const thin = Math.max(0.8, R * 0.045);
  const d = -face;
  const tilt = face * 0.028 + Math.sin(t * 2.3) * 0.018 + (runActive ? -face * 0.02 : 0);
  const sway = Math.sin(t * 2.6) * 0.055 * R
    + (runActive ? Math.sin(runPh) * 0.03 * R : 0)
    + (dashing ? d * 0.10 * R : 0);

  c.save();
  c.translate(0, -0.88 * R);
  c.rotate(tilt);

  // brim underside
  c.beginPath();
  c.ellipse(0, 0.03 * R, 0.97 * R, 0.185 * R, 0, 0, TAU);
  c.fillStyle = pal.accentDark; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();
  // brim top
  c.beginPath();
  c.ellipse(0, 0, 0.95 * R, 0.165 * R, 0, 0, TAU);
  c.fillStyle = pal.body; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();
  // brim highlight
  c.strokeStyle = 'rgba(255,255,255,0.35)';
  c.lineWidth = Math.max(0.8, R * 0.045); c.lineCap = 'round';
  c.beginPath();
  c.ellipse(0, 0.005 * R, 0.68 * R, 0.10 * R, 0, Math.PI * 1.08, Math.PI * 1.55);
  c.stroke();

  // bent cone
  const conePath = () => {
    c.beginPath();
    c.moveTo(-0.48 * R, 0.03 * R);
    c.bezierCurveTo(-0.42 * R, -0.24 * R, -0.20 * R + d * 0.03 * R, -0.48 * R, d * 0.14 * R + sway * 0.5, -0.64 * R);
    c.quadraticCurveTo(d * 0.28 * R + sway, -0.76 * R, d * 0.44 * R + sway * 1.25, -0.60 * R);
    c.bezierCurveTo(d * 0.26 * R + sway * 0.6, -0.50 * R, 0.22 * R, -0.44 * R, 0.38 * R, -0.20 * R);
    c.quadraticCurveTo(0.46 * R, -0.04 * R, 0.48 * R, 0.03 * R);
    c.quadraticCurveTo(0, 0.14 * R, -0.48 * R, 0.03 * R);
    c.closePath();
  };
  conePath();
  c.fillStyle = pal.body; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = lw; c.lineJoin = 'round'; c.stroke();

  // cone shading clipped
  c.save();
  conePath(); c.clip();
  c.fillStyle = 'rgba(0,0,0,0.16)'; c.fillRect(0.16 * R, -1.0 * R, 0.6 * R, 1.1 * R);
  c.strokeStyle = 'rgba(255,255,255,0.45)';
  c.lineWidth = Math.max(0.9, R * 0.06); c.lineCap = 'round';
  c.beginPath();
  c.moveTo(-0.32 * R, -0.06 * R);
  c.bezierCurveTo(-0.28 * R, -0.30 * R, -0.14 * R, -0.48 * R, 0.0 * R, -0.60 * R);
  c.stroke();
  c.restore();

  // little stars on the cone
  const starDefs = [
    [-0.20, -0.28, 0.075], [0.10, -0.45, 0.058], [-0.05, -0.14, 0.048], [0.24, -0.22, 0.045],
  ];
  for (let i = 0; i < starDefs.length; i++) {
    const sd = starDefs[i];
    const tw = 0.65 + 0.35 * Math.sin(t * 3.2 + i * 1.7);
    star4(c, sd[0] * R, sd[1] * R, sd[2] * R, 0.2 + i);
    c.fillStyle = css([255, 228, 130], tw);
    c.fill();
  }
  c.fillStyle = 'rgba(255,246,205,0.75)';
  for (const dd of [[-0.02, -0.34], [0.2, -0.36], [-0.28, -0.14], [0.06, -0.56]]) {
    c.beginPath();
    c.arc(dd[0] * R, dd[1] * R, 0.022 * R, 0, TAU);
    c.fill();
  }

  // indigo hat band with a gold star
  c.beginPath();
  c.moveTo(-0.49 * R, -0.055 * R);
  c.quadraticCurveTo(0, 0.085 * R, 0.49 * R, -0.055 * R);
  c.lineTo(0.465 * R, 0.065 * R);
  c.quadraticCurveTo(0, 0.20 * R, -0.465 * R, 0.065 * R);
  c.closePath();
  c.fillStyle = pal.accent; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = thin; c.stroke();
  star4(c, 0, 0.035 * R, 0.085 * R, 0);
  c.fillStyle = GOLD_LIGHT; c.fill();
  c.strokeStyle = '#6a4b12'; c.lineWidth = Math.max(0.5, R * 0.028); c.stroke();

  // sparkling tip
  const tipX = d * 0.47 * R + sway * 1.35;
  const tipY = -0.645 * R;
  const tw = 0.7 + 0.3 * Math.sin(t * 4.1);
  c.fillStyle = css([255, 234, 160], 0.26 * tw);
  c.beginPath(); c.arc(tipX, tipY, 0.20 * R, 0, TAU); c.fill();
  star4(c, tipX, tipY, 0.105 * R, t * 1.5);
  c.fillStyle = css([255, 234, 160], tw);
  c.fill();
  c.restore();
}

function drawMedicCap(c, env) {
  const { R, pal, t, face } = env;
  const lw = Math.max(1.2, R * 0.085);
  const tilt = face * 0.025 + Math.sin(t * 2.2) * 0.014;

  c.save();
  c.translate(0, -0.99 * R);
  c.rotate(tilt);
  c.translate(0, 0.99 * R);

  const capPath = () => {
    c.beginPath();
    c.moveTo(-0.60 * R, -0.70 * R);
    c.quadraticCurveTo(-0.69 * R, -0.82 * R, -0.60 * R, -0.99 * R);
    c.quadraticCurveTo(-0.52 * R, -1.22 * R, -0.26 * R, -1.275 * R);
    c.quadraticCurveTo(0, -1.315 * R, 0.26 * R, -1.275 * R);
    c.quadraticCurveTo(0.52 * R, -1.22 * R, 0.60 * R, -0.99 * R);
    c.quadraticCurveTo(0.69 * R, -0.82 * R, 0.60 * R, -0.70 * R);
    c.quadraticCurveTo(0, -0.655 * R, -0.60 * R, -0.70 * R);
    c.closePath();
  };
  capPath();
  c.fillStyle = pal.body; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = lw; c.lineJoin = 'round'; c.stroke();

  // white-cap shading clipped
  c.save();
  capPath(); c.clip();
  c.fillStyle = 'rgba(0,0,0,0.10)';
  c.fillRect(0.18 * R, -1.4 * R, 0.6 * R, 0.85 * R);
  c.fillStyle = 'rgba(255,255,255,0.55)';
  c.beginPath();
  c.ellipse(-0.28 * R, -1.02 * R, 0.20 * R, 0.10 * R, -0.35, 0, TAU);
  c.fill();
  c.restore();

  // red cross with a soft shadow
  const cy = -0.99 * R;
  const arm = 0.19 * R;
  const th = 0.105 * R;
  c.fillStyle = 'rgba(0,0,0,0.12)';
  rr(c, -th / 2 + 0.012 * R, cy - arm + 0.015 * R, th, arm * 2, th * 0.35); c.fill();
  rr(c, -arm + 0.012 * R, cy - th / 2 + 0.015 * R, arm * 2, th, th * 0.35); c.fill();
  drawCross(c, 0, cy, arm, th, pal.accent);
  // cross highlight
  c.fillStyle = 'rgba(255,255,255,0.22)';
  rr(c, -th / 2, cy - arm, th * 0.36, arm * 1.15, th * 0.18); c.fill();
  c.restore();
}

function drawHeadwear(c, env) {
  switch (env.shape) {
    case 'knight': drawKnightHelmet(c, env); break;
    case 'ranger': drawRangerHat(c, env); break;
    case 'mage': drawMageHat(c, env); break;
    case 'medic': drawMedicCap(c, env); break;
    default: break;
  }
}

function drawFace(c, env) {
  const { R, ax, ay, blink, downed, dashing, attack, superActive, shape } = env;

  // blush
  c.save();
  c.globalAlpha *= 0.55;
  c.fillStyle = '#ff8a9a';
  for (const s of [-1, 1]) {
    c.beginPath();
    c.ellipse(s * 0.42 * R, -0.21 * R, 0.125 * R, 0.07 * R, 0, 0, TAU);
    c.fill();
  }
  c.restore();

  const eyeY = env.hy + 0.07 * R; // -0.45R
  const eyeDX = 0.255 * R;
  const eyeRX = 0.135 * R;
  const eyeRY = 0.185 * R;
  const turnX = ax * 0.02 * R;

  if (downed) {
    // X_X eyes
    c.strokeStyle = OUTLINE;
    c.lineWidth = Math.max(1.3, R * 0.07);
    c.lineCap = 'round';
    for (const s of [-1, 1]) {
      const ex = s * eyeDX + turnX;
      const ey = eyeY;
      c.beginPath();
      c.moveTo(ex - 0.085 * R, ey - 0.085 * R);
      c.lineTo(ex + 0.085 * R, ey + 0.085 * R);
      c.moveTo(ex + 0.085 * R, ey - 0.085 * R);
      c.lineTo(ex - 0.085 * R, ey + 0.085 * R);
      c.stroke();
    }
  } else {
    const lookX = ax * 0.042 * R;
    const lookY = ay * 0.032 * R;
    for (const s of [-1, 1]) {
      const ex = s * eyeDX + turnX;
      const ey = eyeY;
      if (blink > 0.86) {
        // closed eyelid
        c.strokeStyle = OUTLINE;
        c.lineWidth = Math.max(1.2, R * 0.06);
        c.lineCap = 'round';
        c.beginPath();
        c.moveTo(ex - 0.115 * R, ey + 0.01 * R);
        c.quadraticCurveTo(ex, ey + 0.085 * R, ex + 0.115 * R, ey + 0.01 * R);
        c.stroke();
      } else {
        const sy = 1 - blink * 0.9;
        c.save();
        c.translate(ex, ey);
        c.scale(1, sy);

        // sclera
        c.beginPath();
        c.ellipse(0, 0, eyeRX, eyeRY, 0, 0, TAU);
        c.fillStyle = '#ffffff'; c.fill();
        c.strokeStyle = 'rgba(29,34,54,0.65)';
        c.lineWidth = Math.max(0.75, R * 0.038);
        c.stroke();

        // clip to sclera for iris / pupil / highlights
        c.save();
        c.beginPath();
        c.ellipse(0, 0, eyeRX - 0.012 * R, eyeRY - 0.012 * R, 0, 0, TAU);
        c.clip();

        const ix = lookX;
        const iy = lookY + 0.012 * R;
        // iris
        c.beginPath();
        c.ellipse(ix, iy, 0.094 * R, 0.142 * R, 0, 0, TAU);
        c.fillStyle = env.iris; c.fill();
        // accent glow in the lower iris
        c.beginPath();
        c.ellipse(ix, iy + 0.072 * R, 0.074 * R, 0.06 * R, 0, 0, TAU);
        c.fillStyle = env.irisGlow; c.fill();
        // pupil
        c.beginPath();
        c.ellipse(ix, iy + 0.005 * R, 0.052 * R, 0.085 * R, 0, 0, TAU);
        c.fillStyle = '#0d1320'; c.fill();
        // highlights
        c.fillStyle = 'rgba(255,255,255,0.96)';
        c.beginPath();
        c.arc(ix - 0.045 * R, iy - 0.06 * R, 0.052 * R, 0, TAU); c.fill();
        c.beginPath();
        c.arc(ix + 0.042 * R, iy + 0.06 * R, 0.025 * R, 0, TAU); c.fill();

        c.restore();
        c.restore();
      }
    }
  }

  // mouth
  if (downed) {
    c.beginPath();
    c.ellipse(0, -0.16 * R, 0.045 * R, 0.055 * R, 0, 0, TAU);
    c.fillStyle = '#7c3340'; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = Math.max(0.8, R * 0.045); c.stroke();
  } else if (dashing || attack > 0.55) {
    // determined little "o"
    c.beginPath();
    c.ellipse(0, -0.15 * R, 0.05 * R, 0.062 * R, 0, 0, TAU);
    c.fillStyle = '#7c3340'; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = Math.max(0.8, R * 0.045); c.stroke();
  } else {
    c.strokeStyle = OUTLINE;
    c.lineWidth = Math.max(1.0, R * 0.052);
    c.lineCap = 'round';
    const mw = (superActive ? 0.105 : 0.085) * R;
    c.beginPath();
    c.moveTo(-mw, -0.185 * R);
    c.quadraticCurveTo(0, -0.105 * R, mw, -0.185 * R);
    c.stroke();
  }

  // ranger freckles + mage sparkles
  if (shape === 'ranger' && !downed) {
    c.fillStyle = 'rgba(94, 58, 28, 0.55)';
    for (const s of [-1, 1]) {
      for (let k = 0; k < 3; k++) {
        c.beginPath();
        c.arc(s * (0.34 + k * 0.055) * R, (-0.21 + (k % 2) * 0.035) * R, 0.017 * R, 0, TAU);
        c.fill();
      }
    }
  } else if (shape === 'mage') {
    const tw1 = 0.45 + 0.35 * Math.sin(env.t * 3.1);
    const tw2 = 0.45 + 0.35 * Math.sin(env.t * 2.6 + 1.4);
    star4(c, -0.74 * R, -0.24 * R + Math.sin(env.t * 2.1) * 0.05 * R, 0.075 * R, 0.3 + env.t * 0.4);
    c.fillStyle = css([255, 230, 150], tw1); c.fill();
    star4(c, 0.68 * R, -0.54 * R + Math.sin(env.t * 2.0 + 1) * 0.05 * R, 0.055 * R, 0.8 - env.t * 0.3);
    c.fillStyle = css([255, 240, 190], tw2); c.fill();
  }
}

function drawHead(c, env) {
  const { R, t, downed } = env;
  const headBob = downed ? 0
    : Math.sin(t * 2.4 - 0.6) * 0.02 * R + (env.runActive ? Math.sin(env.runPh * 2) * 0.01 * R : 0);
  c.save();
  c.translate(0, headBob);
  drawHeadBack(c, env);
  drawHeadBase(c, env);
  drawHairFront(c, env);
  drawHeadwear(c, env);
  drawFace(c, env);
  c.restore();
}

// ---------------------------------------------------------------------------
// Weapon rendering (held in the front hand, aimed along opts.aim)
// ---------------------------------------------------------------------------
function drawWeapon(c, env, hx, hy) {
  const { R, weapon, aim, attack, face, t, pal } = env;
  if (!weapon) return;
  const wRgb = hexRgb(weapon.color, '#cfd6e2');
  const wCol = css(wRgb);
  const wLight = css(lightenRgb(wRgb, 0.35));
  const wDark = css(darkenRgb(wRgb, 0.25));
  const wDeep = css(darkenRgb(wRgb, 0.5));
  const lw = Math.max(1.1, R * 0.08);
  const thin = Math.max(0.8, R * 0.045);
  const name = weapon.name || '';

  if (weapon.kind === 'melee') {
    const isKnife = /нож|dagger|knife|кинжал/i.test(name);
    // Vertical swings are reduced so the blade sweeps beside the head instead of across the face.
    const swingOff = attack > 0 ? -0.95 * attack * face * (0.35 + 0.65 * Math.abs(env.ax)) : 0;

    // swoosh arc behind the blade
    if (attack > 0.02) {
      c.save();
      c.translate(hx, hy);
      c.rotate(aim);
      const a0 = Math.min(swingOff, 0) - 0.10;
      const a1 = Math.max(swingOff, 0) + 0.30;
      c.lineCap = 'round';
      c.strokeStyle = css(lightenRgb(wRgb, 0.45), 0.45 * attack);
      c.lineWidth = Math.max(1.8, R * 0.20);
      c.beginPath(); c.arc(0, 0, 0.95 * R, a0, a1); c.stroke();
      c.strokeStyle = `rgba(255,255,255,${clamp(0.65 * attack, 0, 1).toFixed(3)})`;
      c.lineWidth = Math.max(0.9, R * 0.06);
      c.beginPath(); c.arc(0, 0, 1.06 * R, a0 + 0.12, a1); c.stroke();
      c.restore();
    }

    c.save();
    c.translate(hx, hy);
    c.rotate(aim + swingOff);
    const bladeLen = (isKnife ? 0.80 : 1.20) * R;

    // grip
    rr(c, -0.17 * R, -0.065 * R, 0.27 * R, 0.13 * R, 0.05 * R);
    c.fillStyle = css(darkenRgb(pal.accentRgb, 0.28)); c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = thin; c.stroke();
    c.strokeStyle = 'rgba(255,255,255,0.30)';
    c.lineWidth = Math.max(0.6, R * 0.03); c.lineCap = 'round';
    c.beginPath(); c.moveTo(-0.12 * R, -0.02 * R); c.lineTo(0.04 * R, -0.02 * R); c.stroke();

    // guard
    rr(c, 0.065 * R, -0.21 * R, 0.095 * R, 0.42 * R, 0.04 * R);
    c.fillStyle = GOLD; c.fill();
    c.strokeStyle = GOLD_DARK; c.lineWidth = thin; c.stroke();

    // blade
    c.beginPath();
    c.moveTo(0.15 * R, -0.10 * R);
    c.lineTo(bladeLen - 0.24 * R, -0.10 * R);
    c.quadraticCurveTo(bladeLen - 0.06 * R, -0.08 * R, bladeLen, 0);
    c.quadraticCurveTo(bladeLen - 0.06 * R, 0.08 * R, bladeLen - 0.24 * R, 0.10 * R);
    c.lineTo(0.15 * R, 0.105 * R);
    c.closePath();
    c.fillStyle = wCol; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = lw; c.lineJoin = 'round'; c.stroke();
    // edge highlight + fuller shade
    c.strokeStyle = 'rgba(255,255,255,0.75)';
    c.lineWidth = Math.max(0.7, R * 0.04); c.lineCap = 'round';
    c.beginPath();
    c.moveTo(0.24 * R, -0.045 * R); c.lineTo(bladeLen - 0.30 * R, -0.04 * R);
    c.stroke();
    c.strokeStyle = 'rgba(0,0,0,0.15)';
    c.lineWidth = Math.max(0.7, R * 0.045);
    c.beginPath();
    c.moveTo(0.22 * R, 0.06 * R); c.lineTo(bladeLen - 0.28 * R, 0.055 * R);
    c.stroke();
    // tip glint while swinging
    if (attack > 0.45) {
      star4(c, bladeLen - 0.13 * R, -0.02 * R, 0.11 * R * attack, 0);
      c.fillStyle = 'rgba(255,255,255,0.85)'; c.fill();
    }
    c.restore();
    return;
  }

  if (weapon.kind === 'gun' && /посох|staff|жезл|wand|скипетр/i.test(name)) {
    // Magic staff (weapon.kind === 'gun' in config, but rendered as a staff with an orb).
    c.save();
    c.translate(hx, hy);
    c.rotate(aim);
    const shaftLen = 1.06 * R;
    c.lineCap = 'round';
    c.strokeStyle = OUTLINE; c.lineWidth = Math.max(1.6, R * 0.12);
    c.beginPath(); c.moveTo(-0.22 * R, 0); c.lineTo(shaftLen - 0.16 * R, 0); c.stroke();
    c.strokeStyle = '#9b7b57'; c.lineWidth = Math.max(1.0, R * 0.065);
    c.beginPath(); c.moveTo(-0.22 * R, 0); c.lineTo(shaftLen - 0.16 * R, 0); c.stroke();
    // gold wraps
    for (const wx of [-0.08, 0.20]) {
      c.beginPath();
      c.arc(wx * R, 0, 0.055 * R, 0, TAU);
      c.fillStyle = GOLD; c.fill();
      c.strokeStyle = GOLD_DARK; c.lineWidth = Math.max(0.6, R * 0.03); c.stroke();
    }
    // orb
    const ox = shaftLen - 0.08 * R;
    const pulse = 0.85 + 0.15 * Math.sin(t * 4.2);
    c.fillStyle = css(lightenRgb(wRgb, 0.35), 0.22);
    c.beginPath(); c.arc(ox, 0, 0.36 * R * pulse, 0, TAU); c.fill();
    c.beginPath(); c.arc(ox, 0, 0.185 * R, 0, TAU);
    c.fillStyle = wCol; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = lw * 0.8; c.stroke();
    c.beginPath(); c.arc(ox - 0.055 * R, -0.06 * R, 0.055 * R, 0, TAU);
    c.fillStyle = 'rgba(255,255,255,0.8)'; c.fill();
    c.strokeStyle = css(darkenRgb(wRgb, 0.25), 0.7);
    c.lineWidth = Math.max(0.7, R * 0.04);
    c.beginPath(); c.arc(ox + 0.05 * R, 0.06 * R, 0.07 * R, 0.2, 1.8); c.stroke();
    // gold prongs
    c.strokeStyle = GOLD; c.lineWidth = Math.max(0.8, R * 0.045); c.lineCap = 'round';
    c.beginPath(); c.arc(ox, 0, 0.22 * R, Math.PI * 0.65, Math.PI * 1.35); c.stroke();
    // magic spark on attack
    if (attack > 0.35) {
      const f = clamp((attack - 0.35) / 0.65, 0, 1);
      star4(c, ox + 0.28 * R, 0, 0.22 * R * (0.6 + 0.4 * f), t * 6);
      c.fillStyle = css(lightenRgb(wRgb, 0.55), 0.85 * f);
      c.fill();
    }
    c.restore();
    return;
  }

  if (weapon.kind === 'rocket') {
    c.save();
    c.translate(hx, hy);
    c.rotate(aim);
    c.translate(-attack * 0.05 * R, 0);
    const len = 0.86 * R;
    const rad = 0.155 * R;

    // rear flare
    c.beginPath();
    c.moveTo(-0.12 * R, -rad * 0.85);
    c.lineTo(-0.12 * R, rad * 0.85);
    c.lineTo(-0.01 * R, rad * 1.02);
    c.lineTo(-0.01 * R, -rad * 1.02);
    c.closePath();
    c.fillStyle = '#2a303c'; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = thin; c.stroke();

    // tube
    rr(c, -0.03 * R, -rad, len, rad * 2, rad * 0.42);
    c.fillStyle = '#3c4352'; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();
    // highlight strip
    rr(c, 0.08 * R, -rad * 0.68, len * 0.62, rad * 0.30, rad * 0.15);
    c.fillStyle = 'rgba(255,255,255,0.25)'; c.fill();
    // coloured bands
    rr(c, 0.30 * R, -rad * 0.98, 0.15 * R, rad * 1.96, rad * 0.2);
    c.fillStyle = wCol; c.fill();
    rr(c, len - 0.20 * R, -rad * 1.02, 0.18 * R, rad * 2.04, rad * 0.35);
    c.fillStyle = wCol; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = thin; c.stroke();
    // front opening + warhead tip
    c.beginPath();
    c.ellipse(len - 0.02 * R, 0, 0.055 * R, rad * 0.72, 0, 0, TAU);
    c.fillStyle = '#12161d'; c.fill();
    c.beginPath();
    c.moveTo(len - 0.08 * R, -rad * 0.28);
    c.lineTo(len + 0.16 * R, 0);
    c.lineTo(len - 0.08 * R, rad * 0.28);
    c.closePath();
    c.fillStyle = wCol; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = thin; c.stroke();
    // grip
    rr(c, 0.03 * R, rad * 0.55, 0.12 * R, 0.24 * R, 0.045 * R);
    c.fillStyle = '#222731'; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = thin; c.stroke();

    // backblast smoke + front flame
    if (attack > 0.20) {
      const f = clamp((attack - 0.20) / 0.80, 0, 1);
      c.save();
      c.globalAlpha *= 0.6 * f;
      const puffs = [[-0.22, -0.06, 0.14], [-0.34, 0.08, 0.18], [-0.46, -0.04, 0.13]];
      for (const pf of puffs) {
        c.beginPath();
        c.arc(pf[0] * R, pf[1] * R, pf[2] * R * (0.7 + 0.5 * f), 0, TAU);
        c.fillStyle = '#ffd9a8'; c.fill();
      }
      c.restore();
      const fx = len + 0.10 * R;
      star4(c, fx, 0, (0.18 + 0.14 * f) * R, 0);
      c.fillStyle = '#ffe9b0'; c.fill();
      c.beginPath();
      c.arc(fx, 0, 0.12 * R * f, 0, TAU);
      c.fillStyle = wLight; c.fill();
    }
    c.restore();
    return;
  }

  // --- regular gun ---
  c.save();
  c.translate(hx, hy);
  c.rotate(aim);
  c.translate(-attack * 0.06 * R, 0);
  const isSniper = /снайпер|винтов|sniper|rifle/i.test(name);
  const isShotgun = /дробов|shotgun/i.test(name);
  const isSmg = /автомат|smg|пулемёт|пулемет/i.test(name);
  const len = (isSniper ? 0.92 : isShotgun ? 0.80 : isSmg ? 0.74 : 0.64) * R;
  const bh = (isShotgun || isSmg ? 0.15 : 0.135) * R;
  const tipX = 0.03 * R + len;

  // grip
  c.save();
  c.translate(-0.02 * R, 0.05 * R);
  c.rotate(0.36);
  rr(c, -0.075 * R, 0, 0.15 * R, 0.27 * R, 0.05 * R);
  c.fillStyle = wDeep; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = thin; c.stroke();
  c.restore();

  // magazine / pump
  if (isSmg || isShotgun) {
    rr(c, 0.14 * R, bh * 0.7, 0.14 * R, 0.20 * R, 0.04 * R);
    c.fillStyle = wDark; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = thin; c.stroke();
  }

  // body
  rr(c, 0.03 * R, -bh, len, bh * 2, bh * 0.55);
  c.fillStyle = wCol; c.fill();
  c.strokeStyle = OUTLINE; c.lineWidth = lw; c.stroke();
  // top highlight
  rr(c, 0.10 * R, -bh * 0.68, len * 0.68, bh * 0.36, bh * 0.18);
  c.fillStyle = 'rgba(255,255,255,0.45)'; c.fill();
  // muzzle band
  rr(c, tipX - 0.13 * R, -bh * 0.92, 0.10 * R, bh * 1.84, bh * 0.35);
  c.fillStyle = wDark; c.fill();
  // sniper scope
  if (isSniper) {
    rr(c, 0.26 * R, -bh - 0.12 * R, 0.26 * R, 0.11 * R, 0.04 * R);
    c.fillStyle = wDark; c.fill();
    c.strokeStyle = OUTLINE; c.lineWidth = thin; c.stroke();
  }
  // muzzle opening
  c.beginPath();
  c.ellipse(tipX, 0, 0.045 * R, bh * 0.58, 0, 0, TAU);
  c.fillStyle = '#141922'; c.fill();

  // muzzle flash
  if (attack > 0.30) {
    const f = clamp((attack - 0.30) / 0.70, 0, 1);
    const fx = tipX + 0.09 * R;
    c.save();
    c.globalAlpha *= Math.min(1, 0.35 + f);
    c.fillStyle = css(lightenRgb(wRgb, 0.35), 0.35);
    c.beginPath(); c.arc(fx, 0, (0.20 + 0.14 * f) * R, 0, TAU); c.fill();
    c.fillStyle = '#fff4c2';
    star4(c, fx, 0, (0.20 + 0.16 * f) * R, 0); c.fill();
    c.fillStyle = wLight;
    star4(c, fx + 0.02 * R, 0, (0.13 + 0.12 * f) * R, Math.PI / 4); c.fill();
    c.restore();
  }
  c.restore();
}

function drawWeaponArm(c, env) {
  const { R, ax, ay, face, weapon, attack, t } = env;

  if (!weapon) {
    if (attack > 0.02) {
      // bare-fisted punch/thrust along the aim direction
      const shX = face * 0.30 * R;
      const shY = 0.19 * R;
      const fx = shX + ax * 0.58 * R - ay * 0.34 * R;
      const fy = shY + ay * 0.58 * R + ax * 0.34 * R;
      drawArmSegment(c, env, shX, shY, fx, fy);
      // impact swoosh
      c.save();
      c.lineCap = 'round';
      c.strokeStyle = `rgba(255,255,255,${clamp(0.6 * attack, 0, 1).toFixed(3)})`;
      c.lineWidth = Math.max(1.2, R * 0.075);
      c.beginPath();
      c.arc(fx, fy, 0.17 * R, env.aim - 0.9, env.aim + 0.9);
      c.stroke();
      // speed ticks behind the fist
      c.strokeStyle = css(lightenRgb(env.pal.accentRgb, 0.3), 0.55 * attack);
      c.lineWidth = Math.max(1.0, R * 0.055);
      for (const off of [-0.14, 0.1]) {
        const nx = -ay * off * R;
        const ny = ax * off * R;
        c.beginPath();
        c.moveTo(fx - ax * 0.24 * R + nx, fy - ay * 0.24 * R + ny);
        c.lineTo(fx - ax * 0.10 * R + nx, fy - ay * 0.10 * R + ny);
        c.stroke();
      }
      c.restore();
      // fist
      c.beginPath();
      c.arc(fx, fy, 0.125 * R, 0, TAU);
      c.fillStyle = SKIN; c.fill();
      c.strokeStyle = OUTLINE; c.lineWidth = Math.max(1.1, R * 0.075); c.stroke();
      // thumb line
      c.strokeStyle = 'rgba(150,85,55,0.5)';
      c.lineWidth = Math.max(0.6, R * 0.03);
      c.beginPath();
      c.arc(fx, fy, 0.065 * R, 0.4, 2.4);
      c.stroke();
    } else {
      drawSideArm(c, env, face);
    }
    return;
  }

  // Hand position: slightly in front of the body, shifted outwards for vertical aims
  // so the weapon stays beside the head instead of covering the face.
  let hx = face * (0.40 + 0.34 * Math.abs(ay)) * R + ax * 0.28 * R;
  let hy = (0.35 + ay * 0.18) * R;
  // gentle idle sway
  hx += Math.sin(t * 2.4) * 0.008 * R * face;
  hy += Math.sin(t * 2.4 + 0.5) * 0.011 * R;
  // attack: lunge for melee, recoil for firearms
  if (weapon.kind === 'melee') {
    hx += ax * attack * 0.06 * R;
    hy += ay * attack * 0.06 * R;
  } else {
    hx -= ax * attack * 0.10 * R;
    hy -= ay * attack * 0.10 * R;
  }

  const shX = face * 0.32 * R;
  const shY = 0.19 * R;
  drawArmSegment(c, env, shX, shY, hx, hy);
  drawWeapon(c, env, hx, hy);
  drawHand(c, hx, hy, env);
}

// ---------------------------------------------------------------------------
// Screen-space effects: dash trail, super aura, invulnerability bubble, KO stars
// ---------------------------------------------------------------------------
function drawDashTrail(c, env) {
  const { R, ax, ay, t, pal } = env;
  const backX = -ax;
  const backY = -ay;
  const sideX = -ay;
  const sideY = ax;

  // fading ghost silhouettes
  c.save();
  for (let i = 1; i <= 2; i++) {
    const off = i * 0.34 * R;
    const gx = backX * off;
    const gy = backY * off;
    c.globalAlpha *= 1;
    c.fillStyle = css(lightenRgb(pal.bodyRgb, 0.25), i === 1 ? 0.16 : 0.08);
    c.beginPath();
    c.arc(gx, gy + env.hy, env.hr, 0, TAU);
    c.fill();
    c.beginPath();
    c.ellipse(gx, gy + 0.46 * R, 0.31 * R, 0.34 * R, 0, 0, TAU);
    c.fill();
  }
  c.restore();

  // speed lines streaming backwards
  c.save();
  c.lineCap = 'round';
  for (let i = 0; i < 6; i++) {
    const lateral = (i - 2.5) * 0.22 * R;
    const frac = ((t * 7.5 + i * 0.37) % 1 + 1) % 1;
    const travel = (0.62 + frac * 0.55) * R;
    const sx = backX * travel + sideX * lateral;
    const sy = backY * travel + sideY * lateral;
    const ex = sx + backX * 0.52 * R;
    const ey = sy + backY * 0.52 * R;
    const alpha = Math.sin(Math.PI * frac) * 0.62;
    c.strokeStyle = i % 2 === 0
      ? css(lightenRgb(pal.accentRgb, 0.5), alpha)
      : `rgba(255,255,255,${(alpha * 0.8).toFixed(3)})`;
    c.lineWidth = Math.max(1.1, R * 0.07);
    c.beginPath(); c.moveTo(sx, sy); c.lineTo(ex, ey); c.stroke();
  }
  c.restore();
}

function drawAura(c, env) {
  const { R, t, pal } = env;
  const cy = -0.15 * R;
  const pulse = 0.5 + 0.5 * Math.sin(t * 6.2);
  const auraRgb = mixRgb(pal.accentRgb, [255, 232, 150], 0.55);

  // radial glow
  const g = c.createRadialGradient(0, cy, 0.25 * R, 0, cy, 1.95 * R);
  g.addColorStop(0, css(lightenRgb(auraRgb, 0.25), 0.42 + 0.12 * pulse));
  g.addColorStop(0.55, css(auraRgb, 0.20 + 0.08 * pulse));
  g.addColorStop(1, css(auraRgb, 0));
  c.fillStyle = g;
  c.beginPath();
  c.arc(0, cy, 1.95 * R, 0, TAU);
  c.fill();

  // expanding ring
  const ph = ((t * 0.8) % 1 + 1) % 1;
  c.save();
  c.strokeStyle = css(lightenRgb(auraRgb, 0.4), 0.55 * (1 - ph));
  c.lineWidth = Math.max(1.2, R * 0.07);
  c.beginPath();
  c.arc(0, cy, (0.85 + 0.95 * ph) * R, 0, TAU);
  c.stroke();

  // rotating arcs
  c.lineCap = 'round';
  for (let k = 0; k < 3; k++) {
    const a0 = t * 1.9 + k * TAU / 3;
    c.strokeStyle = css(lightenRgb(auraRgb, 0.3), 0.75);
    c.lineWidth = Math.max(1.4, R * 0.085);
    c.beginPath();
    c.arc(0, cy, (1.30 + 0.05 * Math.sin(t * 5 + k)) * R, a0, a0 + 0.85);
    c.stroke();
  }
  c.restore();

  // orbiting 4-point sparks
  for (let i = 0; i < 7; i++) {
    const a = -t * 1.7 + i * TAU / 7;
    const sx = Math.cos(a) * 1.22 * R;
    const sy = cy + Math.sin(a) * 0.92 * R;
    const tw = 0.55 + 0.45 * Math.sin(t * 5 + i * 1.3);
    star4(c, sx, sy, (0.07 + 0.035 * tw) * R, a);
    c.fillStyle = i % 2 ? 'rgba(255,246,200,0.95)' : css(lightenRgb(auraRgb, 0.5), 0.9);
    c.fill();
  }

  // rising embers
  for (let i = 0; i < 5; i++) {
    const p = ((t * 0.55 + i * 0.2) % 1 + 1) % 1;
    const ex = Math.sin(i * 2.3 + t * 1.3) * 0.95 * R;
    const ey = (0.78 - p * 2.15) * R;
    const a = Math.sin(Math.PI * p);
    c.fillStyle = css(lightenRgb(auraRgb, 0.55), 0.85 * a);
    c.beginPath();
    c.arc(ex, ey, (0.045 + 0.03 * (1 - p)) * R, 0, TAU);
    c.fill();
  }
}

function drawInvulnRing(c, env) {
  const { R, t } = env;
  const cy = -0.18 * R;
  const rx = 1.28 * R;
  const ry = 1.42 * R;
  c.save();
  c.lineCap = 'round';
  // soft bubble
  c.fillStyle = 'rgba(127,211,255,0.07)';
  c.beginPath(); c.ellipse(0, cy, rx, ry, 0, 0, TAU); c.fill();
  c.strokeStyle = 'rgba(127,211,255,0.45)';
  c.lineWidth = Math.max(1.5, R * 0.085);
  c.beginPath(); c.ellipse(0, cy, rx, ry, 0, 0, TAU); c.stroke();
  // rotating bright arcs
  for (let i = 0; i < 2; i++) {
    const a0 = t * 2.4 + i * Math.PI;
    c.strokeStyle = i === 0 ? 'rgba(200,240,255,0.9)' : 'rgba(160,225,255,0.7)';
    c.lineWidth = Math.max(1.8, R * 0.10);
    c.beginPath(); c.ellipse(0, cy, rx, ry, 0, a0, a0 + 0.9); c.stroke();
  }
  // glints
  const sp = 0.5 + 0.5 * Math.sin(t * 9);
  star4(c, -rx * 0.72, cy + ry * 0.62, 0.10 * R * (0.7 + 0.3 * sp), t * 2);
  c.fillStyle = 'rgba(220,246,255,0.85)'; c.fill();
  star4(c, rx * 0.66, cy - ry * 0.68, 0.08 * R * (0.7 + 0.3 * (1 - sp)), -t * 2);
  c.fillStyle = 'rgba(200,240,255,0.8)'; c.fill();
  c.restore();
}

function drawKOStars(c, env) {
  const { R, t, face } = env;
  c.save();
  c.lineJoin = 'round';
  for (let i = 0; i < 3; i++) {
    const a = t * 2.4 + i * TAU / 3;
    const sx = face * 0.22 * R + Math.cos(a) * 0.42 * R;
    const sy = -0.62 * R + Math.sin(a) * 0.13 * R;
    const tw = 0.75 + 0.25 * Math.sin(t * 5 + i * 2);
    star4(c, sx, sy, 0.105 * R * tw, a * 0.7);
    c.fillStyle = GOLD_LIGHT;
    c.fill();
    c.strokeStyle = GOLD_DARK;
    c.lineWidth = Math.max(0.7, R * 0.035);
    c.stroke();
  }
  c.restore();
}

// ---------------------------------------------------------------------------
// Public entry point
// ---------------------------------------------------------------------------
export function drawChibi(c, px, py, r, clsMeta, opts = {}) {
  if (!c) return;
  const R = Number.isFinite(r) && r > 0 ? r : 17;
  const o = (opts && typeof opts === 'object') ? opts : {};
  const t = Number.isFinite(o.time) ? o.time : 0;
  const aim = Number.isFinite(o.aim) ? o.aim : 0;
  const attackRaw = typeof o.attack === 'number' ? o.attack : (o.attack ? 1 : 0);
  const attack = clamp(Number.isFinite(attackRaw) ? attackRaw : 0, 0, 1);
  const moving = !!o.moving;
  const dashing = !!o.dashing;
  const downed = !!o.downed;
  const invuln = !!o.invuln;
  const superActive = !!o.superActive;
  const weapon = normalizeWeapon(o.weapon);
  const skin = resolveSkin(clsMeta);
  const pal = makePal(skin.body, skin.accent);
  const face = Math.cos(aim) >= 0 ? 1 : -1;
  const ax = Math.cos(aim);
  const ay = Math.sin(aim);
  const runActive = moving && !downed && !dashing;
  const runPh = t * 12;

  const irisMap = {
    knight: [61, 111, 174],
    ranger: [78, 139, 70],
    mage: [122, 91, 224],
    medic: [63, 134, 168],
    generic: [74, 98, 143],
  };
  const irisBase = irisMap[skin.shape] || irisMap.generic;
  const irisRgb = mixRgb(irisBase, pal.accentRgb, 0.16);
  const irisGlowRgb = lightenRgb(mixRgb(irisRgb, pal.accentRgb, 0.45), 0.28);

  const env = {
    R, t, aim, ax, ay, face, attack, moving, dashing, downed, invuln, superActive,
    runActive, runPh, weapon, shape: skin.shape, pal,
    hr: 0.66 * R, hy: -0.52 * R,
    blink: downed ? 0 : blinkAt(t),
    iris: css(irisRgb),
    irisGlow: css(irisGlowRgb),
  };
  env.arm = makeArm(env);

  const cx = Number.isFinite(px) ? px : 0;
  const cy = Number.isFinite(py) ? py : 0;

  c.save();
  c.translate(cx, cy);
  c.lineJoin = 'round';

  // 1) ground shadow
  c.save();
  c.fillStyle = '#000';
  c.globalAlpha *= downed ? 0.28 : 0.32;
  c.beginPath();
  if (downed) c.ellipse(0, 0.42 * R, 1.18 * R, 0.26 * R, 0, 0, TAU);
  else c.ellipse(0, 0.93 * R, 0.82 * R, 0.20 * R, 0, 0, TAU);
  c.fill();
  c.restore();

  // 2) super aura behind the character
  if (superActive) drawAura(c, env);

  // 3) dash ghosts + speed lines behind the character
  if (dashing && !downed) drawDashTrail(c, env);

  // 4) overall alpha (downed body is translucent; invuln flickers)
  const baseAlpha = c.globalAlpha;
  let alphaMul = 1;
  if (downed) alphaMul *= 0.66;
  if (invuln) alphaMul *= 0.62 + 0.30 * (0.5 + 0.5 * Math.sin(t * 24));
  if (alphaMul !== 1) c.globalAlpha = baseAlpha * alphaMul;

  // 5) body pose (bob / lean / dash stretch / lying)
  c.save();
  if (downed) {
    c.translate(-face * 0.32 * R, 0.14 * R);
    c.translate(0, 0.30 * R);
    c.rotate(face * 1.18);
    c.translate(0, -0.30 * R);
    c.scale(1.02, 0.96);
  } else {
    let bobY = Math.sin(t * 2.4) * 0.018 * R;
    if (runActive) bobY = -Math.abs(Math.sin(runPh)) * 0.062 * R + Math.sin(t * 2.4) * 0.004 * R;
    if (dashing) {
      bobY = -0.01 * R;
      c.translate(face * 0.04 * R, 0);
      c.scale(1.08, 0.92);
    }
    c.translate(0, bobY);
    let lean = Math.sin(t * 1.6) * 0.014;
    if (dashing) lean = face * 0.28;
    else if (runActive) lean = face * 0.10;
    c.translate(0, 0.88 * R);
    c.rotate(lean);
    c.translate(0, -0.88 * R);
    // attack lunge / recoil
    if (attack > 0 && weapon) {
      if (weapon.kind === 'melee') c.translate(ax * attack * 0.08 * R, ay * attack * 0.08 * R);
      else c.translate(-ax * attack * 0.035 * R, -ay * attack * 0.035 * R);
    }
  }

  // 6) character parts
  if (downed) {
    drawSideArm(c, env, -face);
    drawSideArm(c, env, face);
  } else {
    drawSideArm(c, env, -face);
  }
  if (skin.shape === 'ranger') drawRangerTails(c, env);
  drawLegs(c, env);
  drawTorso(c, env);
  drawHead(c, env);
  if (!downed) drawWeaponArm(c, env);
  c.restore(); // end pose

  // 7) post effects (full base alpha)
  c.globalAlpha = baseAlpha;
  if (downed) drawKOStars(c, env);
  if (invuln) drawInvulnRing(c, env);

  c.restore();
}

// Пример вызова (из рендера игры или превью):
//   import { drawChibi } from './skins.js';
//   drawChibi(ctx, px, py, 17, clsMeta, {
//     aim: Math.atan2(my - y, mx - x), time: performance.now() / 1000,
//     moving: isMoving, dashing: false, downed: false, invuln: pl.iv > 0,
//     superActive: true, attack: 0, weapon: { kind: 'gun', color: '#ffd866', name: 'Пистолет' },
//   });

// Smoke test for static/js/skins.js using a recording mock Canvas 2D context.
import { drawChibi } from '../../static/js/skins.js';

const badNumbers = [];
const calls = [];
let depth = 0;
let maxDepth = 0;

function checkArgs(fn, args) {
  for (let i = 0; i < args.length; i++) {
    const a = args[i];
    if (typeof a === 'number' && !Number.isFinite(a)) {
      badNumbers.push(`${fn} arg${i}=${a}`);
    }
  }
}

class MockCtx {
  constructor() {
    this.globalAlpha = 1;
    this.fillStyle = '#000';
    this.strokeStyle = '#000';
    this.lineWidth = 1;
    this.lineCap = 'butt';
    this.lineJoin = 'miter';
    this._stack = [];
  }
  save() {
    depth++; maxDepth = Math.max(maxDepth, depth); calls.push(['save']);
    this._stack.push({
      globalAlpha: this.globalAlpha, fillStyle: this.fillStyle, strokeStyle: this.strokeStyle,
      lineWidth: this.lineWidth, lineCap: this.lineCap, lineJoin: this.lineJoin,
    });
  }
  restore() {
    depth--;
    if (depth < 0) throw new Error('restore below zero');
    calls.push(['restore']);
    const st = this._stack.pop();
    if (!st) throw new Error('restore with empty stack');
    this.globalAlpha = st.globalAlpha;
    this.fillStyle = st.fillStyle;
    this.strokeStyle = st.strokeStyle;
    this.lineWidth = st.lineWidth;
    this.lineCap = st.lineCap;
    this.lineJoin = st.lineJoin;
  }
  translate(...a) { checkArgs('translate', a); }
  rotate(...a) { checkArgs('rotate', a); }
  scale(...a) { checkArgs('scale', a); }
  beginPath() {}
  closePath() {}
  moveTo(...a) { checkArgs('moveTo', a); }
  lineTo(...a) { checkArgs('lineTo', a); }
  quadraticCurveTo(...a) { checkArgs('quadraticCurveTo', a); }
  bezierCurveTo(...a) { checkArgs('bezierCurveTo', a); }
  arc(...a) { checkArgs('arc', a); }
  arcTo(...a) { checkArgs('arcTo', a); }
  ellipse(...a) { checkArgs('ellipse', a); }
  rect(...a) { checkArgs('rect', a); }
  fill() { if (this.globalAlpha < 0 || this.globalAlpha > 1 || !Number.isFinite(this.globalAlpha)) badNumbers.push('bad globalAlpha ' + this.globalAlpha); }
  stroke() {}
  clip() {}
  fillRect(...a) { checkArgs('fillRect', a); }
  strokeRect(...a) { checkArgs('strokeRect', a); }
  createRadialGradient(...a) {
    checkArgs('createRadialGradient', a);
    return { addColorStop(o, col) { if (!Number.isFinite(o)) badNumbers.push('grad stop ' + o); if (typeof col !== 'string' || /NaN|undefined/.test(col)) badNumbers.push('grad col ' + col); } };
  }
  createLinearGradient(...a) {
    checkArgs('createLinearGradient', a);
    return { addColorStop() {} };
  }
}

const shapes = [
  { name: 'Рыцарь', skin: { body: '#c9d1d9', accent: '#d64545', shape: 'knight' } },
  { name: 'Стрелок', skin: { body: '#79c267', accent: '#6b4f2a', shape: 'ranger' } },
  { name: 'Маг', skin: { body: '#6b8cff', accent: '#3b3f8f', shape: 'mage' } },
  { name: 'Медик', skin: { body: '#f2f2f2', accent: '#e04f4f', shape: 'medic' } },
  { name: 'NoSkin', name: 'Без скина' },
  { name: 'Generic', skin: { body: '#abcdef', accent: '#123456', shape: 'mystery' } },
  null,
  undefined,
];

const weapons = [
  null,
  { kind: 'melee', color: '#dfe6ee', name: 'Меч' },
  { kind: 'melee', color: '#cfd6e2', name: 'Нож' },
  { kind: 'gun', color: '#ffd866', name: 'Пистолет' },
  { kind: 'gun', color: '#7be0ff', name: 'Снайперка' },
  { kind: 'gun', color: '#c792ea', name: 'Посох' },
  { kind: 'gun', color: '#8fd3ff', name: 'Ледяной посох' },
  { kind: 'rocket', color: '#ff6b6b', name: 'Ракетница' },
  'pistol',
  { kind: 'bogus' },
];

const flagSets = [];
for (const moving of [false, true]) {
  for (const dashing of [false, true]) {
    for (const downed of [false, true]) {
      for (const invuln of [false, true]) {
        for (const superActive of [false, true]) {
          flagSets.push({ moving, dashing, downed, invuln, superActive });
        }
      }
    }
  }
}

const times = [0, 0.07, 0.35, 1.2, 2.21, 5.4];
const aims = [0, Math.PI / 2, Math.PI, -Math.PI / 2, 2.2, -0.7];
const radii = [17, 22, 60];
const attacks = [0, 0.25, 0.6, 1];

let total = 0;
const ctx = new MockCtx();
for (const cls of shapes) {
  for (const weapon of weapons) {
    for (const flags of flagSets) {
      // sample combinations rather than the full cartesian product of everything
      const same = (total * 7919) % 11;
      if (same > 1 && total > 300) { total++; continue; }
      const time = times[total % times.length];
      const aim = aims[(total * 3) % aims.length];
      const r = radii[(total * 5) % radii.length];
      const attack = attacks[(total * 7) % attacks.length];
      ctx.globalAlpha = 1;
      ctx.fillStyle = '#000';
      ctx.strokeStyle = '#000';
      ctx.lineWidth = 1;
      ctx.lineCap = 'butt';
      ctx.lineJoin = 'miter';
      depth = 0;
      drawChibi(ctx, 120.5, 80.25, r, cls, { aim, time, attack, weapon, ...flags });
      if (depth !== 0) throw new Error(`unbalanced save/restore: ${depth} for ${JSON.stringify({ flags, weapon })}`);
      if (ctx.globalAlpha !== 1) throw new Error('globalAlpha leaked: ' + ctx.globalAlpha);
      total++;
    }
  }
}

// Explicit full sweep of all 32 flag combos for one representative class + weapon
for (const cls of shapes.slice(0, 5)) {
  for (const flags of flagSets) {
    for (const weapon of [null, weapons[2], weapons[4], weapons[7]]) {
      ctx.globalAlpha = 1;
      depth = 0;
      drawChibi(ctx, 0, 0, 17.28, cls, { aim: 1.1, time: 3.33, attack: 0.4, weapon, ...flags });
      if (depth !== 0) throw new Error('unbalanced save/restore');
      if (ctx.globalAlpha !== 1) throw new Error('globalAlpha leaked');
    }
  }
}

// Invalid inputs should not throw
drawChibi(ctx, 0, 0, 17, null, null);
drawChibi(ctx, NaN, undefined, undefined, {}, {});
drawChibi(null, 0, 0, 17, shapes[0], {});

if (badNumbers.length) {
  console.error('NON-FINITE NUMBERS:', [...new Set(badNumbers)].slice(0, 20));
  process.exit(1);
}
if (depth !== 0) { console.error('depth leak', depth); process.exit(1); }
console.log(`OK: ${total}+ draws, no exceptions, save/restore balanced, maxDepth=${maxDepth}`);

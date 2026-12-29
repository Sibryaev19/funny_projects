// Keyboard/mouse input. Movement/fire are continuous; actions are latched edges.
// Keyboard bindings are resolved through keybinds.js (rebindable in the menu).
import { actionForCode } from './keybinds.js';

const held = new Set(); // actions: moveUp/moveDown/moveLeft/moveRight
let fireHeld = false;
let canvasEl = null;
const edges = { ability: false, super: false, use: false, swap: false, item: false };
const mouse = { x: 0, y: 0 };

const MOVE_ACTIONS = new Set(['moveUp', 'moveDown', 'moveLeft', 'moveRight']);
const EDGE_ACTIONS = new Set(['ability', 'super', 'use', 'swap', 'item']);

export function isEditable(el) {
  if (!el) return false;
  const tag = (el.tagName || '').toLowerCase();
  return tag === 'input' || tag === 'textarea' || tag === 'select' || el.isContentEditable;
}

function clearAll() {
  held.clear();
  fireHeld = false;
  for (const k of Object.keys(edges)) edges[k] = false;
}

export function resetInputs() {
  clearAll();
}

export function bind(canvas) {
  canvasEl = canvas;
  mouse.x = window.innerWidth / 2;
  mouse.y = window.innerHeight / 2;

  window.addEventListener('keydown', (e) => {
    if (isEditable(e.target)) return;
    const action = actionForCode(e.code);
    if (!action) return;
    e.preventDefault();
    if (e.repeat) return;
    if (MOVE_ACTIONS.has(action)) {
      held.add(action);
      return;
    }
    if (EDGE_ACTIONS.has(action)) edges[action] = true;
  });

  window.addEventListener('keyup', (e) => {
    const action = actionForCode(e.code);
    if (action && MOVE_ACTIONS.has(action)) held.delete(action);
  });

  window.addEventListener('pointermove', (e) => {
    mouse.x = e.clientX;
    mouse.y = e.clientY;
  });

  const isCanvasTarget = (e) => e.target === canvasEl;

  window.addEventListener('mousedown', (e) => {
    if (!isCanvasTarget(e)) return;
    if (e.button === 0) fireHeld = true;
    if (e.button === 2) edges.ability = true;
  });
  window.addEventListener('mouseup', (e) => {
    if (e.button === 0) fireHeld = false;
  });
  window.addEventListener('contextmenu', (e) => {
    if (isCanvasTarget(e)) e.preventDefault();
  });
  window.addEventListener('blur', clearAll);
  document.addEventListener('focusin', (e) => {
    if (isEditable(e.target)) clearAll();
  });
}

export function getMove() {
  let mx = 0;
  let my = 0;
  if (held.has('moveLeft')) mx -= 1;
  if (held.has('moveRight')) mx += 1;
  if (held.has('moveUp')) my -= 1;
  if (held.has('moveDown')) my += 1;
  return [mx, my];
}

export function isFire() {
  return fireHeld;
}

export function consumeEdges() {
  const out = { ...edges };
  for (const k of Object.keys(edges)) edges[k] = false;
  return out;
}

export function mouseClient() {
  return mouse;
}

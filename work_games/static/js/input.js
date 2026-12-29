// Keyboard/mouse input. Movement/fire are continuous; actions are latched edges.
// Keyboard bindings are resolved through keybinds.js (rebindable in the menu).
// Weapon switching is fixed: digits 1/2/3 select a slot, mouse wheel cycles.
import { actionForCode } from './keybinds.js';

const held = new Set(); // actions: moveUp/moveDown/moveLeft/moveRight
let fireHeld = false;
let canvasEl = null;
const edges = { ability: false, super: false, use: false, item: false, slot: null, cycle: 0 };
const mouse = { x: 0, y: 0 };

const MOVE_ACTIONS = new Set(['moveUp', 'moveDown', 'moveLeft', 'moveRight']);
const EDGE_ACTIONS = new Set(['ability', 'super', 'use', 'item']);

export function isEditable(el) {
  if (!el) return false;
  const tag = (el.tagName || '').toLowerCase();
  return tag === 'input' || tag === 'textarea' || tag === 'select' || el.isContentEditable;
}

function clearAll() {
  held.clear();
  fireHeld = false;
  edges.ability = false;
  edges.super = false;
  edges.use = false;
  edges.item = false;
  edges.slot = null;
  edges.cycle = 0;
}

export function resetInputs() {
  clearAll();
}

function digitSlot(code) {
  if (code.startsWith('Digit')) {
    const n = Number(code.slice(5));
    return n >= 1 && n <= 3 ? n - 1 : null;
  }
  if (code.startsWith('Numpad')) {
    const n = Number(code.slice(6));
    return n >= 1 && n <= 3 ? n - 1 : null;
  }
  return null;
}

function overScrollableUi(target) {
  if (!target || !target.closest) return false;
  return !!target.closest('#side-panel, #side-menu, #players-modal, #join-screen, #disconnect-overlay, #defeat-overlay');
}

function isUiClickTarget(target) {
  if (!target || !target.closest) return true;
  return !!target.closest('#side-panel, #side-menu, #players-modal, #join-screen, #disconnect-overlay, #defeat-overlay, button, input, textarea, select, a, .slot, .gear-item');
}

export function bind(canvas) {
  canvasEl = canvas;
  mouse.x = window.innerWidth / 2;
  mouse.y = window.innerHeight / 2;

  window.addEventListener('keydown', (e) => {
    if (isEditable(e.target)) return;
    const slot = digitSlot(e.code);
    if (slot !== null) {
      e.preventDefault();
      if (!e.repeat) edges.slot = slot;
      return;
    }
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

  window.addEventListener('wheel', (e) => {
    if (isEditable(e.target) || overScrollableUi(e.target)) return;
    if (!e.deltaY) return;
    e.preventDefault();
    edges.cycle = Math.max(-5, Math.min(5, edges.cycle + (e.deltaY > 0 ? 1 : -1)));
  }, { passive: false });

  window.addEventListener('mousedown', (e) => {
    if (e.button === 0) {
      // Allow attacking even when the cursor is outside the room canvas
      // (letterbox area of the game screen), but not when clicking UI panels.
      if (isUiClickTarget(e.target)) return;
      fireHeld = true;
    } else if (e.button === 2) {
      if (isUiClickTarget(e.target)) return;
      edges.ability = true;
    }
  });
  window.addEventListener('mouseup', (e) => {
    if (e.button === 0) fireHeld = false;
  });
  window.addEventListener('contextmenu', (e) => {
    if (e.target === canvasEl || (e.target.closest && e.target.closest('#game-area'))) e.preventDefault();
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
  const out = {
    ability: edges.ability,
    super: edges.super,
    use: edges.use,
    item: edges.item,
    slot: edges.slot,
    cycle: edges.cycle,
  };
  edges.ability = false;
  edges.super = false;
  edges.use = false;
  edges.item = false;
  edges.slot = null;
  edges.cycle = 0;
  return out;
}

export function mouseClient() {
  return mouse;
}

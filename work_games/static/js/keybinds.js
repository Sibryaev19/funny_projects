// Key bindings: defaults, capture/persistence in localStorage, conflict swap.
const STORAGE_KEY = 'spusk.keybinds.v1';

export const ACTIONS = [
  { id: 'moveUp', label: 'Движение вверх', def: 'KeyW' },
  { id: 'moveDown', label: 'Движение вниз', def: 'KeyS' },
  { id: 'moveLeft', label: 'Движение влево', def: 'KeyA' },
  { id: 'moveRight', label: 'Движение вправо', def: 'KeyD' },
  { id: 'ability', label: 'Способность', def: 'ShiftLeft' },
  { id: 'super', label: 'Супер-способность', def: 'Space' },
  { id: 'use', label: 'Действие (подобрать / открыть)', def: 'KeyE' },
  { id: 'swap', label: 'Смена оружия', def: 'KeyQ' },
  { id: 'item', label: 'Использовать предмет', def: 'KeyF' },
];

const DEFAULTS = Object.fromEntries(ACTIONS.map((a) => [a.id, a.def]));
let bindings = { ...DEFAULTS };
const listeners = [];

function load() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object') return;
    for (const a of ACTIONS) {
      if (typeof parsed[a.id] === 'string' && parsed[a.id]) bindings[a.id] = parsed[a.id];
    }
  } catch {
    // ignore broken storage / privacy mode
  }
}

function save() {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(bindings));
  } catch {
    // ignore storage errors
  }
}

load();

export function getBinding(action) {
  return bindings[action] || DEFAULTS[action] || '';
}

export function actionForCode(code) {
  for (const a of ACTIONS) {
    if (bindings[a.id] === code) return a.id;
  }
  if (code === 'ShiftRight' && bindings.ability === 'ShiftLeft') return 'ability';
  return null;
}

export function setBinding(action, code) {
  if (!(action in DEFAULTS) || !code) return null;
  const old = bindings[action];
  let conflict = null;
  for (const a of ACTIONS) {
    if (a.id !== action && bindings[a.id] === code) {
      conflict = a.id;
      bindings[a.id] = old;
      break;
    }
  }
  bindings[action] = code;
  save();
  for (const fn of listeners) fn();
  return conflict;
}

export function resetBindings() {
  bindings = { ...DEFAULTS };
  save();
  for (const fn of listeners) fn();
}

export function onChange(fn) {
  if (typeof fn === 'function') listeners.push(fn);
}

export function keyLabel(code) {
  if (!code) return '—';
  const map = {
    Space: 'Пробел', ShiftLeft: 'Shift', ShiftRight: 'Shift',
    ControlLeft: 'Ctrl', ControlRight: 'Ctrl', AltLeft: 'Alt', AltRight: 'Alt',
    ArrowUp: '↑', ArrowDown: '↓', ArrowLeft: '←', ArrowRight: '→',
    Enter: 'Enter', Backspace: 'Backspace', Tab: 'Tab', Escape: 'Esc',
    Backquote: '`', Minus: '-', Equal: '=', BracketLeft: '[', BracketRight: ']',
    Semicolon: ';', Quote: "'", Backslash: '\\', Comma: ',', Period: '.', Slash: '/',
  };
  if (map[code]) return map[code];
  if (code.startsWith('Key')) return code.slice(3);
  if (code.startsWith('Digit')) return code.slice(5);
  if (code.startsWith('Numpad')) return `Num ${code.slice(6)}`;
  return code;
}

export function actionLabel(action) {
  const a = ACTIONS.find((x) => x.id === action);
  return a ? a.label : action;
}

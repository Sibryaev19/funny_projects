// Base path detection (JupyterHub proxy) + HTTP/WS helpers.
export let BASE = './';

// base_path = everything up to and including /proxy/<port>/
export function computeBasePath(href = window.location.href) {
  const m = href.match(/^(.+?\/proxy\/\d+)(?:[/?#]|$)/);
  if (m) return m[1] + '/';
  try {
    return new URL('./', href).href;
  } catch (e) {
    return './';
  }
}

export function initBase() {
  BASE = computeBasePath();
  return BASE;
}

export function wsUrl() {
  return BASE.replace(/^https:/i, 'wss:').replace(/^http:/i, 'ws:') + 'ws';
}

export async function fetchMeta() {
  const res = await fetch(BASE + 'api/meta', { cache: 'no-store' });
  if (!res.ok) throw new Error('HTTP ' + res.status);
  return res.json();
}

export function connect(onMessage, onOpen, onClose) {
  let ws;
  try {
    ws = new WebSocket(wsUrl());
  } catch (e) {
    if (onClose) onClose({ code: -1, reason: 'WebSocket error' });
    return null;
  }
  ws.onopen = () => { if (onOpen) onOpen(); };
  ws.onmessage = (ev) => {
    let data;
    try { data = JSON.parse(ev.data); } catch (e) { return; }
    if (onMessage) onMessage(data);
  };
  ws.onclose = (ev) => { if (onClose) onClose(ev); };
  ws.onerror = () => { /* close follows */ };
  return ws;
}

export function send(ws, obj) {
  if (ws && ws.readyState === 1) {
    ws.send(JSON.stringify(obj));
    return true;
  }
  return false;
}

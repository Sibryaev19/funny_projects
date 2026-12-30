"""Сторона ПК моста: клавиатурный приёмник + экранный передатчик.

Один FastAPI и одна страница с двумя «лицами» (модель пользователя):
  - лицо отдачи (вид экранных кадров): в простое — дефолтная картинка
    «передач нет», после «Передать» — кадры по клику;
  - лицо приёма (вид клавиатурного приёмника): якорь, бар, чип — появляется,
    когда с АРМ приходит заголовок клавиатурной передачи, и держится после
    «Готово», пока АРМ не подтвердит результат кадром «финиш» (без таймеров).

Маршрутизация клавиш — на странице: при отдаче цифры идут на коррекцию
номера кадра, в остальном нажатия — данные приёма.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from protocol import auto_http, auto_proto, fsapi
from protocol import settings as S
from protocol.auto_hub import AutoHub
from protocol.encoder import PALETTES, PALETTE_ORDER, frame_capacity
from protocol.envconfig import load_env

from . import screen_tx
from .kbd_rx import ReceiverCore

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"
SHARED_DIR = ROOT / "shared_web"
PROTO_DIR = ROOT / "prototypes"

DEFAULT_PORT = 8800


def pc_port() -> int:
    try:
        p = int(load_env().get("VARM_PORT", ""))
        if 1 <= p <= 65535:
            return p
    except ValueError:
        pass
    return DEFAULT_PORT


def resolve_dir(path: str | None, default: str = "received_varm") -> Path:
    s = (path or "").strip() or default
    p = Path(str(s).strip().strip('"')).expanduser()
    if not p.is_absolute():
        p = ROOT / p
    return p


def kbd_rx_destination() -> Path:
    return resolve_dir(S.load_settings()["kbd_rx"].get("out_dir", ""))


app = FastAPI(title="FunnyPipe auto_bridge — ВАРМ")
kbd = ReceiverCore(kbd_rx_destination())

# ---------- авто-режим: ядро, контроллер хода, синхронизация режима с АРМ ----------

MODE = "manual"                 # мастер режима — АРМ; ВАРМ синхронизируется командой
_mode_lock = threading.RLock()


def _auto_cfg() -> dict:
    return S.load_settings()["auto"]


_auto_cfg0 = _auto_cfg()
auto_hub = AutoHub(
    "varm",
    http_timeout_s=float(_auto_cfg0["http_timeout_s"]),
    batch_max_bytes=int(_auto_cfg0["batch_max_bytes"]),
)


class VarmAutoController:
    """Ход «по очереди»: по разрешению АРМ (ctrl yield) ВАРМ отдаёт все готовые
    пачки экранным каналом, затем возвращает лицо приёма."""

    def __init__(self, hub, kbd_core):
        self.hub = hub
        self.kbd = kbd_core
        self.lock = threading.RLock()
        self.turn_active = False
        self.yield_granted = False
        self._sid = None
        self._meta = None
        self._event = threading.Event()
        self._thread = None

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def grant_yield(self):
        with self.lock:
            if not self.turn_active:
                self.yield_granted = True

    def on_finished(self, sid: str) -> bool:
        with self.lock:
            if self.turn_active and self._sid and sid == self._sid:
                self._event.set()
                return True
        return False

    def session_meta(self):
        with self.lock:
            return dict(self._meta) if self._meta else None

    def reset(self):
        with self.lock:
            sid = self._sid
            self.turn_active = False
            self.yield_granted = False
            self._sid = None
            self._meta = None
            self._event.set()
        if sid:
            screen_tx.drop_session(sid)

    def _loop(self):
        while True:
            time.sleep(0.03)
            try:
                self._tick()
            except Exception as e:
                auto_hub.stats["last_error"] = f"авто-контроллер ВАРМ: {e}"

    def _tick(self):
        with self.lock:
            if MODE != "auto":
                if self.turn_active or self._sid:
                    self.reset()
                self.yield_granted = False
                return
        if self.turn_active:
            with self.lock:
                sid = self._sid
            if sid is not None:
                if self._event.wait(0.05):
                    with self.lock:
                        if self._sid == sid:
                            self._sid = None
                            self._meta = None
                        self._event.clear()
                    screen_tx.drop_session(sid)
                else:
                    return
            if self.hub.has_outgoing() and self.kbd.get_state().get("status") == "idle":
                batch = self.hub.take_batch()
                if batch:
                    try:
                        meta = screen_tx.start_auto_transfer(auto_proto.serialize_batch(batch))
                    except Exception as e:
                        self.hub.requeue_front(batch)
                        self.hub.stats["errors"] += 1
                        self.hub.stats["last_error"] = str(e)
                        with self.lock:
                            self.turn_active = False
                        return
                    with self.lock:
                        self._sid = meta["sid"]
                        self._meta = dict(meta)
                        self._event.clear()
                    return
            with self.lock:
                self.turn_active = False
                self._meta = None
                self._sid = None
            return
        with self.lock:
            granted = self.yield_granted
            if granted and not self.hub.has_outgoing():
                self.yield_granted = False
                return
        if granted and self.kbd.get_state().get("status") == "idle":
            with self.lock:
                self.yield_granted = False
                self.turn_active = True


auto_ctrl = VarmAutoController(auto_hub, kbd)


def _auto_set_mode(new_mode: str) -> None:
    global MODE
    if new_mode not in ("manual", "auto"):
        return
    with _mode_lock:
        if MODE == new_mode:
            return
        MODE = new_mode
        if new_mode == "auto":
            auto_ctrl.reset()
            kbd.set_auto_mode(True)
        else:
            auto_ctrl.reset()
            auto_hub.abort_all("Режим переключён на ручной")
            kbd.set_auto_mode(False)


def _on_ctrl(ctrl: dict):
    op = ctrl.get("op")
    if op == "set_mode":
        _auto_set_mode(str(ctrl.get("mode") or ""))
    elif op == "yield":
        auto_ctrl.grant_yield()


kbd.on_auto_batch = auto_hub.handle_incoming_batch
kbd.on_ctrl = _on_ctrl
auto_ctrl.start()


# ---------- текущее «лицо» страницы ----------

def face_of(kbd_state: dict) -> str:
    """Ручной режим: rx — идёт приём (лицо приёма), tx — отдача.
    Авто-режим: tx — пока ВАРМ отдаёт экранную пачку, иначе rx (ждём клавиатуру)."""
    if MODE == "auto":
        return "tx" if auto_ctrl.session_meta() is not None else "rx"
    return "tx" if kbd_state.get("status", "idle") == "idle" else "rx"


def combined_state() -> dict:
    kbd_state = kbd.get_state()
    mode = MODE
    kbd_ui = dict(kbd_state)
    if mode == "auto" and kbd_ui.get("status") == "idle" and auto_hub.has_outgoing():
        kbd_ui["status"] = "turn"
        kbd_ui["message"] = "Есть исходящие авто-сообщения — жду ход АРМ"
    return {
        "side": "pc",
        "mode": mode,
        "face": face_of(kbd_state),
        "kbd": kbd_ui,
        "screen": screen_tx.active_session_meta(),
        "auto": {
            "hub": auto_hub.get_state(),
            "screen": auto_ctrl.session_meta(),
            "turn": auto_ctrl.turn_active,
        },
        "common": {"target_window_title": S.load_settings()["common"]["target_window_title"]},
    }


# ---------- страница и общие API ----------

@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/state")
def api_state() -> dict:
    return combined_state()


@app.get("/api/settings")
def api_settings_get() -> dict:
    return S.load_settings()


@app.put("/api/settings")
def api_settings_put(patch: dict) -> dict:
    try:
        saved = S.save_settings(patch)
    except ValueError as e:
        raise HTTPException(400, str(e))
    # новая папка приёма применяется сразу, если приём не идёт
    if "kbd_rx" in patch and kbd.get_state()["status"] != "receiving":
        try:
            kbd.destination = kbd_rx_destination()
            kbd.destination.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    return saved


@app.get("/api/screen/defaults")
def api_screen_defaults() -> dict:
    tx = S.load_settings()["screen_tx"]
    folder = fsapi.resolve_default_folder(tx.get("default_folder") or "")
    return {
        "grid_w": tx["grid_w"],
        "grid_h": tx["grid_h"],
        "cell_px": tx["cell_px"],
        "colors": tx["colors"],
        "default_folder": str(folder) if folder is not None else None,
        "last_path": tx.get("last_path") or None,
    }


# ---------- клавиатурный приёмник ----------

@app.post("/api/keys")
def api_keys(payload: dict) -> dict:
    text = payload.get("text", "") if isinstance(payload, dict) else ""
    if isinstance(text, str) and text:
        kbd.feed(text)
    return combined_state()


@app.post("/api/keys/cancel")
def api_keys_cancel() -> dict:
    """«✕ Отменить приём» на лице приёма: сбросить приёмник и частичный файл."""
    return kbd.abort()


# ---------- авто-режим: локальный API для программ ----------

@app.get("/api/auto/state")
def api_auto_state() -> dict:
    return {
        "side": "varm",
        "mode": MODE,
        "hub": auto_hub.get_state(),
        "screen": auto_ctrl.session_meta(),
        "turn": auto_ctrl.turn_active,
        "kbd": kbd.get_state(),
    }


@app.post("/api/auto/call")
async def api_auto_call(payload: dict) -> dict:
    """Программа на ВАРМ вызывает программу на АРМ: JSON-конверт запроса."""
    if MODE != "auto":
        return JSONResponse(
            {"error": "авторежим выключен (переключается на АРМ)"}, status_code=409)
    try:
        method, url, headers, body = auto_http.request_from_envelope(payload)
    except ValueError as e:
        raise HTTPException(400, str(e))
    fut = auto_hub.submit(method, url, headers, body)
    timeout = float(S.load_settings()["auto"]["client_timeout_s"])
    try:
        item = await asyncio.wait_for(asyncio.wrap_future(fut), timeout=timeout)
    except asyncio.TimeoutError:
        auto_hub.forget(getattr(fut, "rid", ""))
        return {"error": "таймаут ожидания ответа через мост"}
    except Exception as e:
        return {"error": str(e)}
    return auto_proto.item_to_envelope(item)


@app.post("/api/auto/screen/finished")
def api_auto_screen_finished(payload: dict) -> dict:
    """Страница показала последний кадр авто-пачки (АРМ кликнула «дальше»)."""
    sid = str((payload or {}).get("sid") or "")
    if MODE != "auto":
        return {"ok": False, "reason": "not_auto"}
    return {"ok": bool(sid) and auto_ctrl.on_finished(sid)}


@app.post("/api/destination")
def api_destination(payload: dict) -> dict:
    path = payload.get("path", "") if isinstance(payload, dict) else ""
    if not isinstance(path, str) or not path.strip():
        return JSONResponse({"error": "пустой путь", **kbd.get_state()}, status_code=400)
    try:
        return kbd.set_destination(path)
    except Exception as e:
        return JSONResponse(
            {"error": f"не удалось использовать папку: {e}", **kbd.get_state()},
            status_code=400,
        )


_BROWSE_CODE = r"""
import tkinter as tk
from tkinter import filedialog
root = tk.Tk()
root.withdraw()
root.attributes("-topmost", True)
p = filedialog.askdirectory(parent=root, title="Папка для приёма файлов")
print(p or "")
"""


@app.post("/api/destination/browse")
def api_destination_browse() -> dict:
    try:
        res = subprocess.run(
            [sys.executable, "-c", _BROWSE_CODE],
            capture_output=True, text=True, timeout=300,
        )
        lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
        if lines:
            return kbd.set_destination(lines[-1])
    except Exception as e:
        return JSONResponse({"error": f"диалог не открылся: {e}", **kbd.get_state()}, status_code=500)
    return kbd.get_state()


# ---------- экранный передатчик ----------

class TransmitRequest(BaseModel):
    paths: list[str]
    grid: list[int] | None = None
    palette: int | None = None


@app.post("/api/transmit")
def api_transmit(req: TransmitRequest) -> dict:
    if MODE == "auto":
        raise HTTPException(409, "авторежим: ручная передача недоступна")
    try:
        return screen_tx.start_transfer(req.paths, req.grid, req.palette)
    except (ValueError, FileNotFoundError) as e:
        raise HTTPException(400, str(e))


@app.get("/api/frame")
def api_frame(sid: str = Query(...), i: int = Query(...)) -> dict:
    try:
        return screen_tx.get_frame(sid, i)
    except screen_tx.SessionError as e:
        raise HTTPException(410, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/screen/cancel")
def api_screen_cancel(payload: dict) -> dict:
    """«✕ Отменить» на ВАРМ: убить сессию экранной передачи (и её zip в temp)."""
    if MODE == "auto":
        return JSONResponse({"error": "авторежим: отмена с этой стороны недоступна"},
                            status_code=409)
    sid = str(payload.get("sid") or "")
    return {"ok": True, "dropped": bool(sid) and screen_tx.drop_session(sid)}


@app.get("/api/capacity")
def api_capacity(w: int = Query(...), h: int = Query(...), palette: int = Query(16)) -> dict:
    try:
        return {"w": w, "h": h, "palette": palette, "bytes_per_frame": frame_capacity(w, h, palette)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/palettes")
def api_palettes() -> dict:
    return {str(n): PALETTES[n] for n in PALETTE_ORDER}


app.include_router(fsapi.router)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
if SHARED_DIR.is_dir():
    app.mount("/shared", StaticFiles(directory=SHARED_DIR), name="shared")
if PROTO_DIR.is_dir():
    app.mount("/prototypes", StaticFiles(directory=PROTO_DIR, html=True), name="prototypes")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=pc_port(), log_level="warning")

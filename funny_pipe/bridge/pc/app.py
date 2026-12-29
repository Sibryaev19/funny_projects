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

import subprocess
import sys
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from protocol import fsapi
from protocol import settings as S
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


app = FastAPI(title="FunnyPipe bridge — ВАРМ")
kbd = ReceiverCore(kbd_rx_destination())


# ---------- текущее «лицо» страницы ----------

def face_of(kbd_state: dict) -> str:
    """rx — идёт приём или ждёт закрытия («Готово» висит, пока АРМ не пришлёт
    кадр «финиш», таймеров нет); tx — лицо отдачи."""
    return "tx" if kbd_state.get("status", "idle") == "idle" else "rx"


def combined_state() -> dict:
    kbd_state = kbd.get_state()
    return {
        "side": "pc",
        "face": face_of(kbd_state),
        "kbd": kbd_state,
        "screen": screen_tx.active_session_meta(),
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

"""Локальный web-сервис приёмника визуального канала v2 (FastAPI + страница)."""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from protocol import fsapi
from protocol import settings as S
from protocol.envconfig import load_env

from .core import ReceiverCore, load_defaults

STATIC_DIR = Path(__file__).resolve().parent / "static"
SHARED_DIR = Path(__file__).resolve().parent.parent / "shared_web"
DEFAULT_PORT = 8801

app = FastAPI(title="img_translator_v2 receiver")
core = ReceiverCore()


def rx_port() -> int:
    try:
        p = int(load_env().get("RX_PORT", ""))
        if 1 <= p <= 65535:
            return p
    except ValueError:
        pass
    return DEFAULT_PORT


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/config")
def api_config():
    return load_defaults()


@app.get("/api/settings")
def api_settings_get():
    return S.load_settings()


@app.put("/api/settings")
def api_settings_put(patch: dict):
    try:
        saved = S.save_settings(patch)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not core.is_busy():
        core.defaults = load_defaults()
    return saved


@app.get("/api/state")
def api_state():
    return core.get_state()


@app.post("/api/start")
def api_start(payload: dict):
    if not core.is_busy():
        core.defaults = load_defaults()
    ok, msg = core.start(payload)
    if not ok:
        return JSONResponse({"ok": False, "message": msg, "state": core.get_state()}, status_code=409)
    return {"ok": True, "state": core.get_state()}


@app.post("/api/stop")
def api_stop():
    return core.stop()


@app.post("/api/pause")
def api_pause():
    return core.pause()


@app.post("/api/resume")
def api_resume():
    return core.resume()


app.include_router(fsapi.router)
if SHARED_DIR.is_dir():
    app.mount("/shared", StaticFiles(directory=SHARED_DIR), name="shared")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=rx_port(), log_level="warning")

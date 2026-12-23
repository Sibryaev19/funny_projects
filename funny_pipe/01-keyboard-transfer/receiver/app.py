"""Локальный web-сервис приёмника (FastAPI + страница)."""

import subprocess
import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse

from .core import ReceiverCore

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"
DEFAULT_DESTINATION = BASE_DIR / "received"

app = FastAPI(title="FunnyPipe Receiver")
core = ReceiverCore(DEFAULT_DESTINATION)

_BROWSE_CODE = r"""
import tkinter as tk
from tkinter import filedialog
root = tk.Tk()
root.withdraw()
root.attributes("-topmost", True)
p = filedialog.askdirectory(parent=root, title="Папка для приёма файлов")
print(p or "")
"""


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/state")
def api_state():
    return core.get_state()


@app.post("/api/keys")
def api_keys(payload: dict):
    text = payload.get("text", "") if isinstance(payload, dict) else ""
    if isinstance(text, str) and text:
        core.feed(text)
    return core.get_state()


@app.post("/api/destination")
def api_destination(payload: dict):
    path = payload.get("path", "") if isinstance(payload, dict) else ""
    if not isinstance(path, str) or not path.strip():
        return JSONResponse({"error": "пустой путь", **core.get_state()}, status_code=400)
    try:
        return core.set_destination(path)
    except Exception as e:
        return JSONResponse({"error": f"не удалось использовать папку: {e}", **core.get_state()}, status_code=400)


@app.post("/api/destination/browse")
def api_destination_browse():
    try:
        res = subprocess.run(
            [sys.executable, "-c", _BROWSE_CODE],
            capture_output=True, text=True, timeout=300,
        )
        lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
        if lines:
            return core.set_destination(lines[-1])
    except Exception as e:
        return JSONResponse({"error": f"диалог не открылся: {e}", **core.get_state()}, status_code=500)
    return core.get_state()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8790, log_level="warning")

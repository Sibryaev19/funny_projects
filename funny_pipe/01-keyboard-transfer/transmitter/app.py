"""Локальный web-сервис передатчика (FastAPI + страница)."""

import base64
import io
import json
from pathlib import Path

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from . import vision, window
from .sender import Sender

STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI(title="FunnyPipe Transmitter")
sender = Sender()


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/status")
def api_status():
    return sender.get_state()


@app.post("/api/send")
async def api_send(
    window_title: str = Form("FunnyPipe Receiver"),
    delay: float = Form(0.002),
    paths: str = Form("[]"),
    files: list[UploadFile] = File(...),
):
    try:
        rel_paths = json.loads(paths) if paths else []
    except Exception:
        rel_paths = []
    if not isinstance(rel_paths, list):
        rel_paths = []

    data_files = []
    for idx, up in enumerate(files):
        rel = rel_paths[idx] if idx < len(rel_paths) and isinstance(rel_paths[idx], str) else up.filename
        content = await up.read()
        data_files.append((rel or f"file_{idx + 1}", content))
    if not data_files:
        return JSONResponse({"ok": False, "message": "Не выбраны файлы"}, status_code=400)

    title = (window_title or "").strip() or "FunnyPipe Receiver"
    try:
        # снизу темп не ограничиваем (0 — без пауз): подбирается опытным путём под канал
        delay = max(0.0, min(0.05, float(delay)))
    except Exception:
        delay = 0.002

    ok, msg = sender.start(data_files, title, delay)
    if not ok:
        return JSONResponse({"ok": False, "message": msg}, status_code=409)
    return {"ok": True, "state": sender.get_state()}


@app.post("/api/pause")
def api_pause():
    return sender.pause()


@app.post("/api/resume")
def api_resume():
    return sender.resume()


@app.post("/api/stop")
def api_stop():
    return sender.stop()


@app.post("/api/check")
def api_check(payload: dict):
    title = ((payload or {}).get("window_title") or "FunnyPipe Receiver").strip()
    wins = window.find_window(title)
    if not wins:
        return {"ok": False, "message": f"Окно с заголовком «{title}» не найдено"}
    hwnd, wtitle, _ = wins[0]
    rect = window.client_rect_screen(hwnd)
    img = window.capture_client(hwnd, rect)
    if img is None:
        return {"ok": False, "message": "Не удалось получить кадр окна", "window": wtitle}
    info = vision.analyze(img)
    dbg = vision.draw_debug(img, info)
    buf = io.BytesIO()
    dbg.save(buf, format="PNG")
    preview = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    parts = []
    parts.append("якорь: " + ("найден" if info["anchor"] else "НЕТ"))
    parts.append("бар: " + ("найден" if info["bar_box"] else "НЕТ"))
    parts.append("чип: " + ("найден" if info["chip_box"] else "НЕТ"))
    if info["progress"] is not None:
        parts.append(f"прогресс: {info['progress'] * 100:.1f}%")
    if info["screen_status"]:
        parts.append(f"статус: {info['screen_status']}")
    return {
        "ok": bool(info["anchor"]),
        "window": wtitle,
        "size": [img.width, img.height],
        "anchor": info["anchor"],
        "bar_box": info["bar_box"],
        "chip_box": info["chip_box"],
        "progress": info["progress"],
        "screen_status": info["screen_status"],
        "preview": preview,
        "message": "; ".join(parts),
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8791, log_level="warning")

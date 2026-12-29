"""Локальное веб-приложение: FastAPI + SSE + статический фронтенд."""

from __future__ import annotations

import asyncio
import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

import send2trash
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from core import library
from core.config import DEFAULTS, SYSTEM_KEYS, load_config, load_task_file, DEFAULT_TASK_FILE
from core.engine import create_preview, run_task
from sources.registry import all_sources, get_source
from sources.vk import authenticate_vk

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Music Downloader", docs_url="/api/docs", redoc_url=None)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

_JOBS: dict[str, dict[str, Any]] = {}
_JOBS_LOCK = threading.RLock()
_AUTH: dict[str, dict[str, Any]] = {}
_AUTH_LOCK = threading.RLock()
_TOKEN_RE = re.compile(r"^[a-f0-9]{16}$")


class JobRequest(BaseModel):
    source: str
    action: str
    input: str = ""
    filename: str = ""
    values: dict[str, str] | None = None


class PreviewRequest(BaseModel):
    source: str
    action: str
    input: str = ""


class AuthStart(BaseModel):
    login: str
    password: str = ""


class AuthInput(BaseModel):
    value: str


# ---------------------------------------------------------------- utilities
def _mask(value: str, keep: int = 4) -> str:
    if not value:
        return ""
    if len(value) <= keep * 2:
        return "•" * min(len(value), 8)
    return f"{value[:2]}…{value[-keep:]}"


def _stream_file(path: Path, request: Request) -> StreamingResponse:
    size = path.stat().st_size
    start, end = 0, size - 1
    status_code = 200
    range_header = request.headers.get("range")
    if range_header:
        match = re.match(r"bytes=(\d*)-(\d*)", range_header.strip())
        if match:
            if match.group(1):
                start = int(match.group(1))
                end = int(match.group(2)) if match.group(2) else size - 1
            elif match.group(2):
                length = int(match.group(2))
                start = max(0, size - length)
                end = size - 1
            if start >= size or start > end or start < 0:
                return StreamingResponse(
                    iter([]),
                    status_code=416,
                    headers={"Content-Range": f"bytes */{size}"},
                )
            end = min(end, size - 1)
            status_code = 206
    length = end - start + 1

    def iterator():
        with open(path, "rb") as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fh.read(min(65536, remaining))
                if not chunk:
                    break
                yield chunk
                remaining -= len(chunk)

    headers = {
        "Content-Length": str(length),
        "Accept-Ranges": "bytes",
        "Content-Disposition": f"inline; filename*=UTF-8''{quote(path.name)}",
    }
    if status_code == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    return StreamingResponse(iterator(), status_code=status_code, media_type="audio/mpeg", headers=headers)


def _get_job(job_id: str) -> dict[str, Any]:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Задание не найдено")
    return job


def _append_job_event(job: dict[str, Any], event: dict[str, Any]) -> None:
    with _JOBS_LOCK:
        job["events"].append(event)


async def _sse_events(events: list[dict[str, Any]], lock, is_done) -> Any:
    index = 0
    while True:
        with lock:
            new_events = events[index:]
            done = is_done()
        for ev in new_events:
            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
        index += len(new_events)
        if done:
            with lock:
                tail = events[index:]
            for ev in tail:
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
            yield "event: end\ndata: {}\n\n"
            break
        await asyncio.sleep(0.15)


# ---------------------------------------------------------------- pages
@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


# ---------------------------------------------------------------- sources / jobs
@app.get("/api/sources")
def api_sources():
    config = load_config()
    return [source.schema(config) for source in all_sources()]


@app.post("/api/jobs")
def api_start_job(req: JobRequest):
    try:
        source = get_source(req.source)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if req.action not in source.actions:
        raise HTTPException(400, f"Неизвестное действие для источника: {req.action}")
    values: dict[str, str] = {
        "input": req.input or "",
        "filename": req.filename or "",
    }
    if req.values:
        for k, v in req.values.items():
            if v is not None:
                values[str(k)] = str(v)

    job_id = uuid.uuid4().hex[:12]
    job: dict[str, Any] = {
        "id": job_id,
        "events": [],
        "done": False,
        "status": "running",
        "summary": None,
        "error": None,
        "created_at": time.time(),
    }
    with _JOBS_LOCK:
        _JOBS[job_id] = job

    def worker() -> None:
        try:
            config = load_config()
            summary = run_task(
                req.source,
                req.action,
                values,
                config,
                log=lambda message: _append_job_event(
                    job, {"type": "log", "message": message}
                ),
            )
            job["summary"] = summary
            job["status"] = "done"
            _append_job_event(job, {"type": "status", "status": "done", "summary": summary})
        except Exception as exc:
            job["error"] = str(exc)
            job["status"] = "error"
            _append_job_event(job, {"type": "log", "message": f"Ошибка: {exc}"})
            _append_job_event(job, {"type": "status", "status": "error", "error": str(exc)})
        finally:
            job["done"] = True

    threading.Thread(target=worker, daemon=True).start()
    return {"id": job_id}


@app.get("/api/jobs/{job_id}/events")
async def api_job_events(job_id: str):
    job = _get_job(job_id)
    return StreamingResponse(
        _sse_events(job["events"], _JOBS_LOCK, lambda: job["done"]),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------- library
@app.get("/api/library")
def api_library(refresh: bool = False):
    config = load_config()
    try:
        tracks = library.get_library_public(config.music_dir, refresh=refresh)
    except Exception as exc:
        raise HTTPException(500, f"Не удалось прочитать библиотеку: {exc}")
    return {
        "music_dir": str(config.music_dir),
        "tracks": tracks,
        "count": len(tracks),
    }


@app.post("/api/library/scan")
def api_library_scan():
    config = load_config()
    try:
        tracks = library.get_library_public(config.music_dir, refresh=True)
    except Exception as exc:
        raise HTTPException(500, f"Не удалось перестроить манифест: {exc}")
    return {"count": len(tracks), "music_dir": str(config.music_dir)}


@app.get("/api/library/{item_id}/stream")
def api_library_stream(item_id: str, request: Request):
    config = load_config()
    entry = library.find_by_id(config.music_dir, item_id)
    if not entry:
        raise HTTPException(404, "Трек не найден в манифесте")
    try:
        path = library.safe_path(config.music_dir, str(entry.get("file", "")))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not path.exists():
        raise HTTPException(404, "Файл отсутствует на диске")
    return _stream_file(path, request)


@app.delete("/api/library/{item_id}")
def api_library_delete(item_id: str):
    config = load_config()
    entry = library.find_by_id(config.music_dir, item_id)
    if not entry:
        raise HTTPException(404, "Трек не найден в манифесте")
    filename = str(entry.get("file", ""))
    try:
        path = library.safe_path(config.music_dir, filename)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if path.exists():
        try:
            send2trash.send2trash(str(path))
        except Exception as exc:
            raise HTTPException(500, f"Не удалось переместить в корзину: {exc}")
    library.remove_entry(config.music_dir, filename)
    return {"ok": True, "file": filename}


# ---------------------------------------------------------------- settings
@app.get("/api/settings")
def api_get_settings():
    config = load_config()
    return {"settings": config.settings, "keys": list(DEFAULTS.keys())}


@app.put("/api/settings")
def api_put_settings(payload: dict[str, Any] = Body(...)):
    config = load_config()
    updates = {
        str(k): str(v).strip()
        for k, v in payload.items()
        if k in DEFAULTS and v is not None and str(v).strip() != ""
    }
    config.update_settings(updates)
    fresh = load_config()
    return {"settings": fresh.settings}


@app.get("/api/system")
def api_get_system():
    config = load_config()
    return {
        "fields": {
            key: {
                "configured": bool(config.secret(key)),
                "preview": _mask(config.secret(key), keep=4)
                if key == "VK_TOKEN"
                else (config.secret(key)[:60] if config.secret(key) else ""),
            }
            for key in SYSTEM_KEYS
        }
    }


@app.put("/api/system")
def api_put_system(payload: dict[str, Any] = Body(...)):
    config = load_config()
    updates = {}
    for key in SYSTEM_KEYS:
        if key in payload and payload[key] is not None:
            val = str(payload[key]).strip()
            if val:
                updates[key] = val
    if updates:
        config.update_system(updates)
    return api_get_system()


# ---------------------------------------------------------------- preview
@app.post("/api/preview")
def api_preview(req: PreviewRequest):
    try:
        source = get_source(req.source)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if req.action not in source.actions:
        raise HTTPException(400, f"Неизвестное действие для источника: {req.action}")
    config = load_config()
    logs: list[str] = []
    try:
        result = create_preview(
            req.source,
            req.action,
            {"input": req.input or ""},
            config,
            log=logs.append,
        )
    except Exception as exc:
        raise HTTPException(400, str(exc))
    result["logs"] = logs
    return result


@app.get("/api/preview/{token}/stream")
def api_preview_stream(token: str, request: Request):
    if not _TOKEN_RE.match(token):
        raise HTTPException(400, "Некорректный идентификатор")
    config = load_config()
    path = config.preview_dir / f"{token}.mp3"
    if not path.exists():
        raise HTTPException(404, "Предпрослушивание не найдено или устарело")
    return _stream_file(path, request)


# ---------------------------------------------------------------- VK auth
@app.post("/api/auth/vk/start")
def api_vk_auth_start(req: AuthStart):
    if not req.login.strip():
        raise HTTPException(400, "Укажите логин VK")
    sid = uuid.uuid4().hex[:12]
    session: dict[str, Any] = {
        "id": sid,
        "events": [],
        "responses": {},
        "waiting": None,
        "done": False,
        "ok": False,
        "error": None,
        "cond": threading.Condition(),
    }
    with _AUTH_LOCK:
        _AUTH[sid] = session

    def emit(event: dict[str, Any]) -> None:
        with session["cond"]:
            session["events"].append(event)
            session["cond"].notify_all()

    def wait_field(field: str, extra: dict[str, Any] | None = None) -> str:
        with session["cond"]:
            session["waiting"] = field
            event = {"type": "input_required", "field": field}
            if extra:
                event.update(extra)
            session["events"].append(event)
            session["cond"].notify_all()
            while field not in session["responses"]:
                session["cond"].wait(timeout=1.0)
            value = session["responses"].pop(field)
            session["waiting"] = None
            return value

    def on_2fa() -> str:
        return wait_field("code")

    def on_captcha(url: str) -> str:
        return wait_field("captcha", {"url": url})

    def worker() -> None:
        try:
            config = load_config()
            authenticate_vk(
                config,
                req.login.strip(),
                req.password,
                on_2fa=on_2fa,
                on_captcha=on_captcha,
                log=lambda m: emit({"type": "log", "message": m}),
            )
            session["ok"] = True
            emit({"type": "status", "status": "done"})
        except Exception as exc:
            session["error"] = str(exc)
            emit({"type": "log", "message": f"Ошибка: {exc}"})
            emit({"type": "status", "status": "error", "error": str(exc)})
        finally:
            session["done"] = True
            with session["cond"]:
                session["cond"].notify_all()

    threading.Thread(target=worker, daemon=True).start()
    return {"id": sid}


@app.get("/api/auth/vk/{sid}/events")
async def api_vk_auth_events(sid: str):
    with _AUTH_LOCK:
        session = _AUTH.get(sid)
    if not session:
        raise HTTPException(404, "Сессия авторизации не найдена")
    return StreamingResponse(
        _sse_events(session["events"], session["cond"], lambda: session["done"]),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/auth/vk/{sid}/input")
def api_vk_auth_input(sid: str, req: AuthInput):
    with _AUTH_LOCK:
        session = _AUTH.get(sid)
    if not session:
        raise HTTPException(404, "Сессия авторизации не найдена")
    with session["cond"]:
        field = session.get("waiting")
        if not field:
            raise HTTPException(400, "Сейчас ввод не требуется")
        session["responses"][field] = req.value
        session["cond"].notify_all()
    return {"ok": True}

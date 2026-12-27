"""Передатчик визуального канала v2: FastAPI + показ кадров по клику.

Кадры выдаются по одному из zip-файла сессии на диске. Страница показывает
дефолтную цветную картинку (preview), а после «Передать» — кадр 0 и ждёт
действий: клик по картинке → следующий кадр; цифры + Enter → кадр с номером.
После последнего кадра клик возвращает к дефолтной картинке.
"""

from __future__ import annotations

import io
import os
import secrets
import tempfile
import time
import zipfile
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from protocol import fsapi
from protocol import settings as S
from protocol.encoder import (
    PALETTES,
    PALETTE_ORDER,
    VERSION,
    build_frame,
    frame_capacity,
    frame_count,
    payload_chunk_size,
)
from protocol.envconfig import load_env

STATIC_DIR = Path(__file__).parent / "static"
PROTO_DIR = Path(__file__).resolve().parent.parent / "prototypes"
SHARED_DIR = Path(__file__).resolve().parent.parent / "shared_web"

DEFAULT_PORT = 8800
SESSION_TTL = 24 * 3600

def validate_grid_ok(w: int, h: int) -> None:
    from protocol.encoder import validate_grid
    validate_grid(w, h)


def load_ui_defaults() -> dict:
    """Эффективные дефолты интерфейса из settings.yaml (с fallback .env)."""
    tx = S.load_settings()["transmitter"]
    folder = fsapi.resolve_default_folder(tx.get("default_folder") or "")
    return {
        "grid_w": tx["grid_w"],
        "grid_h": tx["grid_h"],
        "cell_px": tx["cell_px"],
        "colors": tx["colors"],
        "default_folder": str(folder) if folder is not None else None,
        "last_path": tx.get("last_path") or None,
    }


def max_zip_bytes() -> int:
    tx = S.load_settings()["transmitter"]
    return int(tx["max_zip_mb"]) * 1024 * 1024


def tx_port() -> int:
    try:
        p = int(load_env().get("TX_PORT", ""))
        if 1 <= p <= 65535:
            return p
    except ValueError:
        pass
    return DEFAULT_PORT


app = FastAPI(title="img_translator_v2 transmitter")


class TransmitRequest(BaseModel):
    paths: list[str]
    grid: list[int] | None = None
    palette: int | None = None


# --- сессии передачи: zip на диске, кадры кодируются по запросу ---
_sessions: dict[str, dict] = {}
# sid -> {path, zip_size, total, cap, grid, palette, created}


def _cleanup_sessions() -> None:
    now = time.time()
    dead = [sid for sid, s in _sessions.items()
            if now - s["created"] > SESSION_TTL or not s["path"].exists()]
    for sid in dead:
        try:
            _sessions[sid]["path"].unlink(missing_ok=True)
        except OSError:
            pass
        del _sessions[sid]


def _session(sid: str) -> dict:
    s = _sessions.get(sid)
    if s is None or time.time() - s["created"] > SESSION_TTL or not s["path"].exists():
        raise HTTPException(410, "сессия передачи не найдена или протухла — нажми «Передать» заново")
    return s


def build_zip(paths: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in paths:
            path = Path(os.path.expanduser(p))
            if not path.exists():
                raise HTTPException(400, f"путь не найден: {p}")
            if path.is_file():
                zf.write(path, path.name)
            elif path.is_dir():
                for f in sorted(path.rglob("*")):
                    if f.is_file():
                        zf.write(f, path.name / f.relative_to(path))
            else:
                raise HTTPException(400, f"не файл и не папка: {p}")
    return buf.getvalue()


def resolve_grid(grid: list[int] | None) -> tuple[int, int]:
    if grid is None:
        d = load_ui_defaults()
        return d["grid_w"], d["grid_h"]
    if len(grid) != 2:
        raise HTTPException(400, "grid должен быть [ширина, высота]")
    w, h = grid
    if not (16 <= w <= 512 and 16 <= h <= 512):
        raise HTTPException(400, "сетка должна быть в пределах 16..512 по каждой стороне")
    try:
        validate_grid_ok(w, h)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return w, h


def resolve_palette(palette: int | None) -> int:
    if palette is None:
        return load_ui_defaults()["colors"]
    if palette not in PALETTE_ORDER:
        raise HTTPException(400, f"палитра должна быть одной из {PALETTE_ORDER}")
    return palette


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.post("/api/transmit")
def transmit(req: TransmitRequest) -> dict:
    if not req.paths:
        raise HTTPException(400, "список путей пуст")
    w, h = resolve_grid(req.grid)
    palette = resolve_palette(req.palette)
    data = build_zip(req.paths)
    limit = max_zip_bytes()
    if len(data) > limit:
        raise HTTPException(400, f"архив слишком большой: {len(data)} байт (лимит {limit // (1024 * 1024)} МБ)")
    total = frame_count(len(data), w, h, palette)
    if total > 0xFFFF:
        raise HTTPException(400, f"нужно {total} кадров (поле заголовка — 16 бит): увеличьте сетку")

    fd, tmp = tempfile.mkstemp(prefix="imgtrv2_session_", suffix=".zip")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    sid = secrets.token_hex(8)
    _cleanup_sessions()
    _sessions[sid] = {
        "path": Path(tmp),
        "zip_size": len(data),
        "total": total,
        "cap": payload_chunk_size(w, h, palette),
        "grid": (w, h),
        "palette": palette,
        "created": time.time(),
    }
    return {
        "version": VERSION,
        "grid": [w, h],
        "palette": palette,
        "zip_size": len(data),
        "total": total,
        "sid": sid,
    }


@app.get("/api/frame")
def frame(sid: str = Query(...), i: int = Query(...)) -> dict:
    """Один кадр передачи: кодируется на лету из zip-файла сессии."""
    s = _session(sid)
    if not 0 <= i < s["total"]:
        raise HTTPException(400, f"индекс кадра {i} вне диапазона 0..{s['total'] - 1}")
    with s["path"].open("rb") as f:
        f.seek(i * s["cap"])
        chunk = f.read(s["cap"])
    return build_frame(chunk, i, s["total"], *s["grid"], s["palette"]).as_dict()


@app.get("/api/capacity")
def capacity(
    w: int = Query(...),
    h: int = Query(...),
    palette: int = Query(16),
) -> dict:
    try:
        return {
            "w": w,
            "h": h,
            "palette": palette,
            "bytes_per_frame": frame_capacity(w, h, palette),
        }
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/palettes")
def palettes() -> dict:
    return {str(n): PALETTES[n] for n in PALETTE_ORDER}


@app.get("/api/config")
def ui_config() -> dict:
    return load_ui_defaults()


@app.get("/api/settings")
def api_settings_get() -> dict:
    return S.load_settings()


@app.put("/api/settings")
def api_settings_put(patch: dict) -> dict:
    try:
        return S.save_settings(patch)
    except ValueError as e:
        raise HTTPException(400, str(e))


app.include_router(fsapi.router)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
if SHARED_DIR.is_dir():
    app.mount("/shared", StaticFiles(directory=SHARED_DIR), name="shared")
if PROTO_DIR.is_dir():
    app.mount("/prototypes", StaticFiles(directory=PROTO_DIR, html=True), name="prototypes")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=tx_port(), log_level="warning")

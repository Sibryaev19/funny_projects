"""Экранный передатчик (сторона ПК): zip-сессии, кадры кодируются на лету.

Перенесено из img_translator_v2/transmitter/app.py (логика без FastAPI):
кадры выдаются по одному из zip-файла сессии на диске. После «Передать»
страница показывает кадр 0; клик по картинке — следующий кадр; цифры + Enter —
кадр с номером; после последнего кадра — возврат к дефолтной картинке.
"""

from __future__ import annotations

import io
import os
import secrets
import tempfile
import time
import zipfile
from pathlib import Path

from protocol import settings as S
from protocol.encoder import (
    VERSION,
    build_frame,
    frame_count,
    payload_chunk_size,
    validate_grid,
)

SESSION_TTL = 24 * 3600


class SessionError(Exception):
    """Сессия не найдена/протухла — нужна новая передача."""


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
        raise SessionError("сессия передачи не найдена или протухла — нажми «Передать» заново")
    return s


def drop_session(sid: str) -> bool:
    """Убить сессию передачи (кнопка «Отменить» на ВАРМ): снять с учёта и
    удалить временный zip. False — сессии уже нет."""
    s = _sessions.pop(sid, None)
    if s is None:
        return False
    try:
        s["path"].unlink(missing_ok=True)
    except OSError:
        pass
    return True


def build_zip(paths: list[str]) -> bytes:
    """Собирает zip из путей (файлы и папки целиком)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in paths:
            path = Path(os.path.expanduser(p))
            if not path.exists():
                raise FileNotFoundError(f"путь не найден: {p}")
            if path.is_file():
                zf.write(path, path.name)
            elif path.is_dir():
                for f in sorted(path.rglob("*")):
                    if f.is_file():
                        zf.write(f, path.name / f.relative_to(path))
            else:
                raise ValueError(f"не файл и не папка: {p}")
    return buf.getvalue()


def active_session_meta() -> dict | None:
    """Мета активной сессии (для страницы и /api/state); None — передач нет."""
    with_recent = [s for s in _sessions.values()
                   if time.time() - s["created"] <= SESSION_TTL and s["path"].exists()]
    if not with_recent:
        return None
    s = max(with_recent, key=lambda s: s["created"])
    return {
        "sid": None,  # наружу не отдаём: страницы хватает /api/frame по её собственному sid
        "total": s["total"],
        "zip_size": s["zip_size"],
        "grid": list(s["grid"]),
        "palette": s["palette"],
        "kind": s.get("kind", "zip"),
        "age_s": round(time.time() - s["created"], 1),
    }


def _grid_palette(grid, palette):
    if grid is None:
        tx = S.load_settings()["screen_tx"]
        w, h = int(tx["grid_w"]), int(tx["grid_h"])
    else:
        if len(grid) != 2:
            raise ValueError("grid должен быть [ширина, высота]")
        w, h = int(grid[0]), int(grid[1])
        if not (16 <= w <= 512 and 16 <= h <= 512):
            raise ValueError("сетка должна быть в пределах 16..512 по каждой стороне")
    if palette is None:
        palette = int(S.load_settings()["screen_tx"]["colors"])
    validate_grid(w, h)
    return w, h, int(palette)


def _create_session(data: bytes, grid=None, palette=None, kind: str = "zip") -> dict:
    """Создаёт сессию: байты на диске + мета. Возвращает мета для страницы."""
    w, h, palette = _grid_palette(grid, palette)
    total = frame_count(len(data), w, h, palette)
    if total > 0xFFFF:
        raise ValueError(f"нужно {total} кадров (поле заголовка — 16 бит): увеличьте сетку")

    fd, tmp = tempfile.mkstemp(prefix="fpipe_bridge_session_", suffix=".bin")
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
        "kind": kind,
        "created": time.time(),
    }
    return {
        "version": VERSION,
        "grid": [w, h],
        "palette": palette,
        "zip_size": len(data),
        "total": total,
        "sid": sid,
        "kind": kind,
    }


def start_transfer(paths: list[str], grid=None, palette=None) -> dict:
    """Создаёт сессию: zip на диске + мета. Возвращает мета для страницы."""
    if not paths:
        raise ValueError("список путей пуст")
    data = build_zip(paths)
    limit = int(S.load_settings()["screen_tx"]["max_zip_mb"]) * 1024 * 1024
    if len(data) > limit:
        raise ValueError(
            f"архив слишком большой: {len(data)} байт (лимит {limit // (1024 * 1024)} МБ)"
        )
    return _create_session(data, grid, palette, kind="zip")


def start_auto_transfer(data: bytes, grid=None, palette=None) -> dict:
    """Авто-режим: сессия экранной передачи произвольных байтов (пачки)."""
    if not data:
        raise ValueError("пустая авто-пачка")
    limit = int(S.load_settings()["screen_tx"]["max_zip_mb"]) * 1024 * 1024
    if len(data) > limit:
        raise ValueError(f"авто-пачка больше лимита {limit} байт")
    return _create_session(bytes(data), grid, palette, kind="auto")


def get_frame(sid: str, i: int) -> dict:
    """Один кадр передачи: кодируется на лету из zip-файла сессии."""
    s = _session(sid)
    if not 0 <= i < s["total"]:
        raise ValueError(f"индекс кадра {i} вне диапазона 0..{s['total'] - 1}")
    with s["path"].open("rb") as f:
        f.seek(i * s["cap"])
        chunk = f.read(s["cap"])
    return build_frame(chunk, i, s["total"], *s["grid"], s["palette"]).as_dict()

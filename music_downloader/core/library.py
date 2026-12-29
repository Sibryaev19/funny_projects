"""Общий манифест библиотеки в папке музыки и сканирование папки."""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .audio import get_duration, read_tags
from .models import Track

_LOCK = threading.RLock()
MANIFEST_NAME = "manifest.json"


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def manifest_path(music_dir: Path) -> Path:
    return music_dir / MANIFEST_NAME


def track_id(filename: str) -> str:
    return hashlib.sha1(filename.encode("utf-8")).hexdigest()[:16]


def _load_raw(music_dir: Path) -> dict[str, Any]:
    path = manifest_path(music_dir)
    if not path.exists():
        return {"version": 1, "tracks": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("tracks"), list):
            return {"version": 1, "tracks": []}
        return data
    except Exception:
        return {"version": 1, "tracks": []}


def _save_raw(music_dir: Path, data: dict[str, Any]) -> None:
    music_dir.mkdir(parents=True, exist_ok=True)
    path = manifest_path(music_dir)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def entry_from_track(track: Track, filename: str, duration: float | None = None) -> dict[str, Any]:
    return {
        "file": filename,
        "artist": track.artist or "unknown",
        "title": track.title or "unknown",
        "duration": int(duration if duration is not None else track.duration or 0),
        "source": track.source or "unknown",
        "source_id": track.source_id or "",
        "source_url": track.source_url or "",
        "added_at": now_iso(),
    }


def add_entry(music_dir: Path, entry: dict[str, Any]) -> None:
    with _LOCK:
        data = _load_raw(music_dir)
        tracks = [t for t in data["tracks"] if t.get("file") != entry["file"]]
        tracks.append(entry)
        tracks.sort(key=lambda t: (str(t.get("artist", "")).lower(), str(t.get("title", "")).lower()))
        data["tracks"] = tracks
        _save_raw(music_dir, data)


def remove_entry(music_dir: Path, filename: str) -> None:
    with _LOCK:
        data = _load_raw(music_dir)
        data["tracks"] = [t for t in data["tracks"] if t.get("file") != filename]
        _save_raw(music_dir, data)


def _infer_from_filename(stem: str) -> tuple[str, str]:
    if " - " in stem:
        artist, title = stem.split(" - ", 1)
        return artist.strip(), title.strip()
    return "", stem.strip()


def scan_library(music_dir: Path) -> list[dict[str, Any]]:
    """Строит манифест по фактическим mp3 в папке, сохраняя известные метаданные."""
    with _LOCK:
        old = {t.get("file"): t for t in _load_raw(music_dir)["tracks"]}
        tracks: list[dict[str, Any]] = []
        music_dir.mkdir(parents=True, exist_ok=True)
        for path in sorted(music_dir.glob("*.mp3")):
            if not path.is_file():
                continue
            artist, title = read_tags(path)
            if not artist and not title:
                artist, title = _infer_from_filename(path.stem)
            duration = int(round(get_duration(path)))
            prev = old.get(path.name, {})
            entry = {
                "file": path.name,
                "artist": artist or prev.get("artist") or "unknown",
                "title": title or prev.get("title") or path.stem,
                "duration": duration or int(prev.get("duration") or 0),
                "source": prev.get("source") or "local",
                "source_id": prev.get("source_id") or "",
                "source_url": prev.get("source_url") or "",
                "added_at": prev.get("added_at") or datetime.fromtimestamp(
                    path.stat().st_mtime, tz=timezone.utc
                ).astimezone().isoformat(timespec="seconds"),
            }
            tracks.append(entry)
        tracks.sort(key=lambda t: (str(t.get("artist", "")).lower(), str(t.get("title", "")).lower()))
        _save_raw(music_dir, {"version": 1, "tracks": tracks})
        return tracks


def ensure_library(music_dir: Path) -> list[dict[str, Any]]:
    if not manifest_path(music_dir).exists():
        return scan_library(music_dir)
    with _LOCK:
        data = _load_raw(music_dir)
    return data["tracks"]


def get_library_public(music_dir: Path, refresh: bool = False) -> list[dict[str, Any]]:
    tracks = scan_library(music_dir) if refresh else ensure_library(music_dir)
    result = []
    for t in tracks:
        item = dict(t)
        item["id"] = track_id(str(t.get("file", "")))
        result.append(item)
    result.sort(key=lambda t: (str(t.get("artist", "")).lower(), str(t.get("title", "")).lower()))
    return result


def find_by_id(music_dir: Path, item_id: str) -> dict[str, Any] | None:
    for t in ensure_library(music_dir):
        if track_id(str(t.get("file", ""))) == item_id:
            return t
    return None


def safe_path(music_dir: Path, filename: str) -> Path:
    base = music_dir.resolve()
    candidate = (base / filename).resolve()
    if candidate.parent != base and base not in candidate.parents:
        raise ValueError("Недопустимый путь")
    if candidate.suffix.lower() != ".mp3":
        raise ValueError("Ожидается mp3")
    return candidate

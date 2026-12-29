"""Служебные манифесты заданий (плейлисты/библиотеки) для докачки."""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_LOCK = threading.RLock()


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def job_key(source: str, action: str, input_value: str) -> str:
    raw = f"{source}|{action}|{input_value}".encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:16]


def job_path(state_dir: Path, source: str, action: str, input_value: str) -> Path:
    return state_dir / "jobs" / f"job-{job_key(source, action, input_value)}.json"


def load_job(path: Path) -> dict[str, Any] | None:
    with _LOCK:
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None


def save_job(path: Path, data: dict[str, Any]) -> None:
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)


def create_job(
    state_dir: Path,
    source: str,
    action: str,
    input_value: str,
    tracks: list[dict[str, Any]],
) -> tuple[Path, dict[str, Any]]:
    path = job_path(state_dir, source, action, input_value)
    data = {
        "source": source,
        "action": action,
        "input": input_value,
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "tracks": tracks,
    }
    save_job(path, data)
    return path, data


def update_track(path: Path, data: dict[str, Any], index: int, **changes: Any) -> None:
    with _LOCK:
        entry = data["tracks"][index]
        entry.update(changes)
        data["updated_at"] = now_iso()
        save_job(path, data)


def list_jobs(state_dir: Path) -> list[dict[str, Any]]:
    jobs_dir = state_dir / "jobs"
    result = []
    if jobs_dir.exists():
        for p in sorted(jobs_dir.glob("job-*.json")):
            data = load_job(p)
            if data:
                result.append({"file": p.name, **{k: data.get(k) for k in ("source", "action", "input", "updated_at")},
                               "total": len(data.get("tracks", []))})
    return result

"""Загрузка и сохранение настроек проекта.

Приоритет: дефолты → settings.env → task.env (разовые переопределения).
Секреты и подключения источников лежат отдельно в .env.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

BASE_DIR = Path(__file__).resolve().parent.parent
SYSTEM_ENV = BASE_DIR / ".env"
USER_ENV = BASE_DIR / "settings.env"
STATE_DIR = BASE_DIR / ".state"
DEFAULT_TASK_FILE = BASE_DIR / "task.env"

DEFAULTS: dict[str, str] = {
    "MUSIC_DIR": "/home/batsen/Music/test",
    "AUDIO_FORMAT": "mp3",
    "AUDIO_BITRATE": "320",
    "COVER_FORMAT": "jpeg",
    "COVER_QUALITY": "95",
    "OVERWRITE": "false",
    "RETRIES": "3",
    "RETRY_DELAY": "3",
    "PAUSE_MIN": "5",
    "PAUSE_MAX": "8",
    "LONG_EVERY": "20",
    "LONG_PAUSE_MIN": "20",
    "LONG_PAUSE_MAX": "40",
    "WEB_HOST": "127.0.0.1",
    "WEB_PORT": "8000",
}

SYSTEM_KEYS = ("VK_USER_AGENT", "VK_TOKEN")


def _read_env(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    return {
        str(k).strip(): ("" if v is None else str(v).strip())
        for k, v in dotenv_values(path).items()
        if k is not None
    }


def _write_env(path: Path, values: dict[str, str]) -> None:
    lines = [f"{k}={v}" for k, v in values.items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class Config:
    def __init__(
        self,
        settings: dict[str, str] | None = None,
        system: dict[str, str] | None = None,
        base_dir: Path = BASE_DIR,
    ) -> None:
        self.settings: dict[str, str] = {**DEFAULTS, **(settings or {})}
        self.system: dict[str, str] = dict(system or {})
        self.base_dir = base_dir

    # ---------------------------------------------------------------- paths
    @property
    def music_dir(self) -> Path:
        return Path(self.settings["MUSIC_DIR"]).expanduser()

    @property
    def state_dir(self) -> Path:
        return self.base_dir / ".state"

    @property
    def jobs_dir(self) -> Path:
        return self.state_dir / "jobs"

    @property
    def tmp_dir(self) -> Path:
        return self.state_dir / "tmp"

    @property
    def preview_dir(self) -> Path:
        return self.state_dir / "preview"

    # ---------------------------------------------------------------- access
    def get(self, key: str, default: Any = None) -> str:
        return self.settings.get(key, DEFAULTS.get(key, default))

    def get_int(self, key: str, default: int = 0) -> int:
        try:
            return int(float(self.get(key, default)))
        except (TypeError, ValueError):
            return default

    def get_float(self, key: str, default: float = 0.0) -> float:
        try:
            return float(self.get(key, default))
        except (TypeError, ValueError):
            return default

    def get_bool(self, key: str, default: bool = False) -> bool:
        val = str(self.get(key, default)).strip().lower()
        return val in ("1", "true", "yes", "on", "да")

    def secret(self, key: str) -> str:
        return self.system.get(key) or os.environ.get(key, "")

    def overrides(self, extra: dict[str, str] | None = None) -> "Config":
        if not extra:
            return Config(self.settings, self.system, self.base_dir)
        settings = dict(self.settings)
        for k, v in extra.items():
            if k in DEFAULTS and v is not None:
                settings[k] = str(v)
        return Config(settings, self.system, self.base_dir)

    # ---------------------------------------------------------------- saving
    def update_settings(self, updates: dict[str, str]) -> dict[str, str]:
        current = _read_env(USER_ENV)
        for k, v in updates.items():
            if k in DEFAULTS and v is not None:
                current[k] = str(v)
                self.settings[k] = str(v)
        _write_env(USER_ENV, current)
        return dict(current)

    def update_system(self, updates: dict[str, str]) -> None:
        current = _read_env(SYSTEM_ENV)
        for k, v in updates.items():
            if k not in SYSTEM_KEYS:
                continue
            if v is None:
                continue
            v = str(v).strip()
            if v == "":
                current.pop(k, None)
                self.system.pop(k, None)
            else:
                current[k] = v
                self.system[k] = v
        _write_env(SYSTEM_ENV, current)


def load_config(task_overrides: dict[str, str] | None = None) -> Config:
    system = _read_env(SYSTEM_ENV)
    settings_raw = _read_env(USER_ENV)
    settings = {k: v for k, v in settings_raw.items() if k in DEFAULTS}
    if task_overrides:
        for k, v in task_overrides.items():
            if k in DEFAULTS and v is not None:
                settings[k] = str(v)
    return Config(settings, system)


def load_task_file(path: Path | str | None = None) -> tuple[dict[str, str], dict[str, str]]:
    """Читает task.env → (поля задания, переопределения настроек)."""
    task_path = Path(path) if path else DEFAULT_TASK_FILE
    values = _read_env(task_path)
    task = {
        "SOURCE": values.pop("SOURCE", ""),
        "ACTION": values.pop("ACTION", ""),
        "INPUT": values.pop("INPUT", ""),
        "FILENAME": values.pop("FILENAME", ""),
    }
    overrides = {k: str(v) for k, v in values.items() if k in DEFAULTS}
    return task, overrides

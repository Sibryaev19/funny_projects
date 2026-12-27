"""Настройки img_translator_v2: settings.yaml (YAML), редактируются из UI.

.env хранит только параметры запуска/установки (порты, PyPI).
Параметры передачи — в settings.yaml; старые ключи .env читаются как
fallback, пока в settings.yaml нет значения.
"""

from __future__ import annotations

import copy
import math
import os
import tempfile
import threading
from pathlib import Path

import yaml

from protocol import envconfig
from protocol.encoder import PALETTE_ORDER, validate_grid

PROJECT_ROOT = Path(__file__).resolve().parent.parent
# Тесты могут подменять путь.
SETTINGS_PATH = PROJECT_ROOT / "settings.yaml"

_LOCK = threading.RLock()

YAML_HEADER = (
    "# Настройки img_translator_v2 (редактируются из web-интерфейса).\n"
    "# .env хранит только параметры запуска/установки (порты, PyPI).\n"
)

DEFAULTS: dict[str, dict] = {
    "transmitter": {
        "grid_w": 192,
        "grid_h": 128,
        "cell_px": 5,
        "colors": 16,
        "default_folder": "",
        "last_path": "",
        "max_zip_mb": 2048,
    },
    "receiver": {
        "target_window_title": "img_translator_v2",
        "scan_fps": 5.0,
        "action_timeout_ms": 2000,
        "out_dir": "received",
        # темп приёма: 0 — так быстро, как получается; на медленном
        # удалённом рабочем столе задержки увеличивают
        "click_gap_ms": 5,            # пауза между нажатием и отпусканием кнопки мыши
        "post_action_delay_ms": 0,    # пауза после клика/ввода до первой проверки кадра
        "poll_interval_ms": 0,        # пауза между проверками кадра
    },
}

TX_KEYS = tuple(DEFAULTS["transmitter"])
RX_KEYS = tuple(DEFAULTS["receiver"])

# числовые настройки приёмника (мс): ключ -> (мин, макс, подпись)
RX_RANGES = {
    "action_timeout_ms": (100, 60000, "таймаут действия"),
    "click_gap_ms": (0, 1000, "пауза внутри клика"),
    "post_action_delay_ms": (0, 5000, "пауза после клика до проверки"),
    "poll_interval_ms": (0, 1000, "пауза между проверками кадра"),
}

_LEGACY_TX = {
    "grid_w": "GRID_W",
    "grid_h": "GRID_H",
    "cell_px": "CELL_PX",
    "colors": "COLORS",
    "default_folder": "DEFAULT_FOLDER",
    "max_zip_mb": "MAX_ZIP_MB",
}
_LEGACY_RX = {
    "target_window_title": "TARGET_WINDOW_TITLE",
    "scan_fps": "SCAN_FPS",
    "action_timeout_ms": "ACTION_TIMEOUT_MS",
    "out_dir": "OUT_DIR",
}


def _parse_int(value, label: str) -> int:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{label}: ожидается целое число")
    try:
        f = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label}: ожидается целое число")
    if not math.isfinite(f) or not f.is_integer():
        raise ValueError(f"{label}: ожидается целое число")
    return int(f)


def _parse_float(value, label: str) -> float:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{label}: ожидается число")
    try:
        f = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label}: ожидается число")
    if not math.isfinite(f):
        raise ValueError(f"{label}: ожидается число")
    return f


def _validate_transmitter(raw: dict, base: dict, *, strict: bool) -> dict:
    out = dict(base)

    def take_int(key: str, label: str, lo: int, hi: int):
        if key not in raw:
            return
        try:
            v = _parse_int(raw[key], label)
            if not lo <= v <= hi:
                raise ValueError(f"{label}: от {lo} до {hi}")
            out[key] = v
        except ValueError:
            if strict:
                raise

    # Сетку проверяем парой (validate_grid).
    if "grid_w" in raw or "grid_h" in raw:
        try:
            w = _parse_int(raw["grid_w"], "ширина сетки") if "grid_w" in raw else out["grid_w"]
            h = _parse_int(raw["grid_h"], "высота сетки") if "grid_h" in raw else out["grid_h"]
            if not 16 <= w <= 512:
                raise ValueError("ширина сетки: от 16 до 512")
            if not 16 <= h <= 512:
                raise ValueError("высота сетки: от 16 до 512")
            validate_grid(w, h)
            out["grid_w"], out["grid_h"] = w, h
        except ValueError:
            if strict:
                raise

    take_int("cell_px", "размер ячейки", 2, 32)

    if "colors" in raw:
        try:
            n = _parse_int(raw["colors"], "число цветов")
            if n not in PALETTE_ORDER:
                raise ValueError(f"число цветов должно быть одним из {PALETTE_ORDER}")
            out["colors"] = n
        except ValueError:
            if strict:
                raise

    take_int("max_zip_mb", "лимит архива, МБ", 1, 65536)

    for key, label in (("default_folder", "папка по умолчанию"),
                       ("last_path", "последний путь")):
        if key not in raw:
            continue
        v = raw[key]
        if v is None:
            v = ""
        if not isinstance(v, str):
            if strict:
                raise ValueError(f"{label}: ожидается строка")
            continue
        out[key] = v.strip()

    return out


def _validate_receiver(raw: dict, base: dict, *, strict: bool) -> dict:
    out = dict(base)

    if "target_window_title" in raw:
        v = raw["target_window_title"]
        if v is None:
            v = ""
        if not isinstance(v, str):
            if strict:
                raise ValueError("окно-цель: ожидается строка")
        else:
            v = v.strip()
            if not v:
                if strict:
                    raise ValueError("укажите окно-цель (часть заголовка окна)")
            else:
                out["target_window_title"] = v

    if "scan_fps" in raw:
        try:
            v = _parse_float(raw["scan_fps"], "частота сканирований")
            if not 0.5 <= v <= 60:
                raise ValueError("частота сканирований: от 0.5 до 60 раз/с")
            out["scan_fps"] = v
        except ValueError:
            if strict:
                raise

    for key, (lo, hi, label) in RX_RANGES.items():
        if key not in raw:
            continue
        try:
            v = _parse_int(raw[key], label)
            if not lo <= v <= hi:
                raise ValueError(f"{label}: от {lo} до {hi} мс")
            out[key] = v
        except ValueError:
            if strict:
                raise

    if "out_dir" in raw:
        v = raw["out_dir"]
        if v is None:
            v = ""
        if not isinstance(v, str):
            if strict:
                raise ValueError("папка приёма: ожидается строка")
        else:
            v = v.strip()
            if not v:
                if strict:
                    raise ValueError("укажите папку приёма")
            else:
                out["out_dir"] = v

    return out


def _legacy_base(env: dict[str, str], mapping: dict[str, str]) -> dict[str, dict]:
    raw: dict[str, dict] = {}
    for key, env_key in mapping.items():
        val = (env.get(env_key) or "").strip()
        if val:
            raw[key] = val
    return raw


def _read_yaml(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def load_settings(path: Path | None = None) -> dict:
    """Эффективные настройки: дефолты ← legacy .env ← settings.yaml."""
    path = Path(path or SETTINGS_PATH)
    data = _read_yaml(path)
    env = envconfig.load_env()

    tx_env = _legacy_base(env, _LEGACY_TX)
    rx_env = _legacy_base(env, _LEGACY_RX)
    tx_base = _validate_transmitter(tx_env, DEFAULTS["transmitter"], strict=False)
    rx_base = _validate_receiver(rx_env, DEFAULTS["receiver"], strict=False)

    tx_raw = data.get("transmitter")
    rx_raw = data.get("receiver")
    tx = _validate_transmitter(tx_raw if isinstance(tx_raw, dict) else {},
                               tx_base, strict=False)
    rx = _validate_receiver(rx_raw if isinstance(rx_raw, dict) else {},
                            rx_base, strict=False)
    return {"transmitter": tx, "receiver": rx}


def _write_yaml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = YAML_HEADER + yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save_settings(patch: dict, path: Path | None = None) -> dict:
    """Проверить и сохранить частичные изменения в settings.yaml.

    patch = {"transmitter": {...}} и/или {"receiver": {...}}. Возвращает
    эффективные настройки после сохранения.
    """
    if not isinstance(patch, dict):
        raise ValueError("ожидается объект настроек")
    unknown_sections = set(patch) - {"transmitter", "receiver"}
    if unknown_sections:
        raise ValueError(f"неизвестный раздел настроек: {', '.join(sorted(unknown_sections))}")

    path = Path(path or SETTINGS_PATH)
    with _LOCK:
        current = load_settings(path)
        tx = current["transmitter"]
        rx = current["receiver"]
        if "transmitter" in patch:
            p = patch["transmitter"]
            if not isinstance(p, dict):
                raise ValueError("transmitter: ожидается объект")
            unknown = set(p) - set(TX_KEYS)
            if unknown:
                raise ValueError(f"неизвестная настройка: transmitter.{sorted(unknown)[0]}")
            tx = _validate_transmitter(p, tx, strict=True)
        if "receiver" in patch:
            p = patch["receiver"]
            if not isinstance(p, dict):
                raise ValueError("receiver: ожидается объект")
            unknown = set(p) - set(RX_KEYS)
            if unknown:
                raise ValueError(f"неизвестная настройка: receiver.{sorted(unknown)[0]}")
            rx = _validate_receiver(p, rx, strict=True)
        new = {"transmitter": tx, "receiver": rx}
        _write_yaml(path, new)
        return copy.deepcopy(new)


def defaults_copy() -> dict:
    return copy.deepcopy(DEFAULTS)

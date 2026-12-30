"""Настройки моста: settings.yaml (YAML), редактируются из web-интерфейса.

.env хранит только параметры запуска/установки (порты, PyPI).
Параметры передач — в settings.yaml. Секции:
  common   — окно-цель (одно на оба канала), АРМ (ноутбук);
  screen_tx— экранный передатчик (ВАРМ, удалённый комп);
  screen_rx— экранный приёмник (АРМ);
  kbd_tx   — клавиатурный передатчик (АРМ);
  kbd_rx   — клавиатурный приёмник (ВАРМ).
Лишние секции в файле не мешают: каждая сторона читает свои.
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
    "# Настройки моста funny_pipe (редактируются из web-интерфейса).\n"
    "# .env хранит только параметры запуска/установки (порты, PyPI).\n"
    "# ВАРМ (удалённый комп) использует screen_tx и kbd_rx, АРМ (ноутбук) —\n"
    "# common, screen_rx и kbd_tx. Лишние секции не мешают.\n"
)

SECTIONS = ("common", "screen_tx", "screen_rx", "kbd_tx", "kbd_rx", "auto")

DEFAULTS: dict[str, dict] = {
    "common": {
        "target_window_title": "",   # часть заголовка окна-цели (Termidesk и т.п.)
    },
    "screen_tx": {
        "grid_w": 192,
        "grid_h": 128,
        "cell_px": 5,
        "colors": 16,
        "default_folder": "",
        "last_path": "",
        "max_zip_mb": 2048,
    },
    "screen_rx": {
        "scan_fps": 5.0,
        "action_timeout_ms": 2000,
        "out_dir": "received_arm",    # приём на текущем компе (АРМ)
        # темп приёма: 0 — так быстро, как получается; на медленном
        # удалённом рабочем столе задержки увеличивают
        "click_gap_ms": 5,            # пауза между нажатием и отпусканием кнопки мыши
        "post_action_delay_ms": 0,    # пауза после клика/ввода до первой проверки кадра
        "poll_interval_ms": 0,        # пауза между проверками кадра
    },
    "kbd_tx": {
        "delay_s": 0.002,             # пауза между нажатиями, с (снизу не ограничена)
        "auto_send_after_receive": False,  # после приёма экраном передать очередь
    },
    "kbd_rx": {
        "out_dir": "received_varm",   # приём на удалённом компе (ВАРМ)
    },
    "auto": {
        "batch_max_bytes": 65536,     # лимит объединённой пачки (один элемент не дробится)
        "http_timeout_s": 30.0,       # таймаут HTTP-вызова локальной цели
        "client_timeout_s": 120.0,    # сколько ждём ответа локальному клиенту-программе
    },
}

SECTION_KEYS = {name: tuple(DEFAULTS[name]) for name in SECTIONS}

SCREEN_TX_KEYS = SECTION_KEYS["screen_tx"]
SCREEN_RX_KEYS = SECTION_KEYS["screen_rx"]

# числовые настройки экранного приёмника (мс): ключ -> (мин, макс, подпись)
RX_RANGES = {
    "action_timeout_ms": (100, 60000, "таймаут действия"),
    "click_gap_ms": (0, 1000, "пауза внутри клика"),
    "post_action_delay_ms": (0, 5000, "пауза после клика до проверки"),
    "poll_interval_ms": (0, 1000, "пауза между проверками кадра"),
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


def _take_int(out: dict, raw: dict, key: str, label: str, lo: int, hi: int, *, strict: bool):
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


def _take_float(out: dict, raw: dict, key: str, label: str, lo: float, hi: float, *, strict: bool):
    if key not in raw:
        return
    try:
        v = _parse_float(raw[key], label)
        if not lo <= v <= hi:
            raise ValueError(f"{label}: от {lo} до {hi}")
        out[key] = v
    except ValueError:
        if strict:
            raise


def _take_str(out: dict, raw: dict, key: str, label: str, *, strict: bool,
              required_msg: str | None = None):
    """Строковая настройка; required_msg — что сказать, если пусто (строгий режим)."""
    if key not in raw:
        return
    v = raw[key]
    if v is None:
        v = ""
    if not isinstance(v, str):
        if strict:
            raise ValueError(f"{label}: ожидается строка")
        return
    v = v.strip()
    if required_msg is not None and not v:
        if strict:
            raise ValueError(required_msg)
        return
    out[key] = v


def _take_bool(out: dict, raw: dict, key: str, label: str, *, strict: bool):
    if key not in raw:
        return
    v = raw[key]
    if isinstance(v, bool):
        out[key] = v
        return
    if isinstance(v, str) and v.strip().lower() in ("true", "false", "1", "0", "yes", "no", "да", "нет"):
        out[key] = v.strip().lower() in ("true", "1", "yes", "да")
        return
    if strict:
        raise ValueError(f"{label}: ожидается true/false")


def _validate_common(raw: dict, base: dict, *, strict: bool) -> dict:
    out = dict(base)
    _take_str(out, raw, "target_window_title", "окно-цель", strict=strict)
    return out


def _validate_screen_tx(raw: dict, base: dict, *, strict: bool) -> dict:
    out = dict(base)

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

    _take_int(out, raw, "cell_px", "размер ячейки", 2, 32, strict=strict)
    _take_int(out, raw, "max_zip_mb", "лимит архива, МБ", 1, 65536, strict=strict)

    if "colors" in raw:
        try:
            n = _parse_int(raw["colors"], "число цветов")
            if n not in PALETTE_ORDER:
                raise ValueError(f"число цветов должно быть одним из {PALETTE_ORDER}")
            out["colors"] = n
        except ValueError:
            if strict:
                raise

    for key, label in (("default_folder", "папка по умолчанию"),
                       ("last_path", "последний путь")):
        _take_str(out, raw, key, label, strict=strict)

    return out


def _validate_screen_rx(raw: dict, base: dict, *, strict: bool) -> dict:
    out = dict(base)

    _take_float(out, raw, "scan_fps", "частота сканирований", 0.5, 60, strict=strict)

    for key, (lo, hi, label) in RX_RANGES.items():
        _take_int(out, raw, key, label, lo, hi, strict=strict)

    _take_str(out, raw, "out_dir", "папка приёма", strict=strict,
              required_msg="укажите папку приёма")

    return out


def _validate_kbd_tx(raw: dict, base: dict, *, strict: bool) -> dict:
    out = dict(base)
    _take_float(out, raw, "delay_s", "темп набора, с", 0.0, 0.05, strict=strict)
    _take_bool(out, raw, "auto_send_after_receive", "автопередача очереди после приёма", strict=strict)
    return out


def _validate_kbd_rx(raw: dict, base: dict, *, strict: bool) -> dict:
    out = dict(base)
    _take_str(out, raw, "out_dir", "папка приёма", strict=strict,
              required_msg="укажите папку приёма")
    return out


def _validate_auto(raw: dict, base: dict, *, strict: bool) -> dict:
    out = dict(base)
    _take_int(out, raw, "batch_max_bytes", "лимит пачки, Б", 1024, 4 * 1024 * 1024, strict=strict)
    _take_float(out, raw, "http_timeout_s", "таймаут HTTP к цели, с", 0.5, 3600, strict=strict)
    _take_float(out, raw, "client_timeout_s", "таймаут ожидания клиентом, с", 1, 3600, strict=strict)
    return out


_VALIDATORS = {
    "common": _validate_common,
    "screen_tx": _validate_screen_tx,
    "screen_rx": _validate_screen_rx,
    "kbd_tx": _validate_kbd_tx,
    "kbd_rx": _validate_kbd_rx,
    "auto": _validate_auto,
}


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
    """Эффективные настройки: дефолты ← settings.yaml."""
    path = Path(path or SETTINGS_PATH)
    data = _read_yaml(path)
    out: dict[str, dict] = {}
    for name in SECTIONS:
        raw = data.get(name)
        out[name] = _VALIDATORS[name](
            raw if isinstance(raw, dict) else {}, DEFAULTS[name], strict=False
        )
    return out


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

    patch = {<секция>: {...}}, секции из SECTIONS. Возвращает эффективные
    настройки после сохранения.
    """
    if not isinstance(patch, dict):
        raise ValueError("ожидается объект настроек")
    unknown_sections = set(patch) - set(SECTIONS)
    if unknown_sections:
        raise ValueError(f"неизвестный раздел настроек: {', '.join(sorted(unknown_sections))}")

    path = Path(path or SETTINGS_PATH)
    with _LOCK:
        current = load_settings(path)
        new: dict[str, dict] = {}
        for name in SECTIONS:
            section = current[name]
            if name in patch:
                p = patch[name]
                if not isinstance(p, dict):
                    raise ValueError(f"{name}: ожидается объект")
                unknown = set(p) - set(SECTION_KEYS[name])
                if unknown:
                    raise ValueError(f"неизвестная настройка: {name}.{sorted(unknown)[0]}")
                section = _VALIDATORS[name](p, section, strict=True)
            new[name] = section
        _write_yaml(path, new)
        return copy.deepcopy(new)


def defaults_copy() -> dict:
    return copy.deepcopy(DEFAULTS)

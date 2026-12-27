"""Тесты settings.yaml: дефолты, legacy .env fallback, валидация, сохранение."""

import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import yaml

from protocol import envconfig
from protocol import settings as S
from receiver import core as rx_core


def _reset(tmp: Path) -> None:
    S.SETTINGS_PATH = tmp / "settings.yaml"
    envconfig.ENV_PATH = tmp / "missing.env"


def test_defaults(tmp: Path) -> None:
    _reset(tmp)
    got = S.load_settings()
    assert got["transmitter"]["grid_w"] == 192
    assert got["transmitter"]["grid_h"] == 128
    assert got["transmitter"]["cell_px"] == 5
    assert got["transmitter"]["colors"] == 16
    assert got["transmitter"]["max_zip_mb"] == 2048
    assert got["receiver"]["target_window_title"] == "img_translator_v2"
    assert got["receiver"]["scan_fps"] == 5.0
    assert got["receiver"]["action_timeout_ms"] == 2000
    assert got["receiver"]["out_dir"] == "received"
    assert got["receiver"]["click_gap_ms"] == 5
    assert got["receiver"]["post_action_delay_ms"] == 0
    assert got["receiver"]["poll_interval_ms"] == 0
    print("ok: встроенные дефолты")


def test_tempo_settings(tmp: Path) -> None:
    """Задержки приёма (паузы клика/опроса): дефолты, сохранение, валидация."""
    _reset(tmp)
    saved = S.save_settings({"receiver": {"click_gap_ms": 250, "post_action_delay_ms": 40,
                                          "poll_interval_ms": 15}})
    rx = saved["receiver"]
    assert (rx["click_gap_ms"], rx["post_action_delay_ms"], rx["poll_interval_ms"]) == (250, 40, 15)
    assert rx["action_timeout_ms"] == 2000
    data = yaml.safe_load(S.SETTINGS_PATH.read_text(encoding="utf-8"))["receiver"]
    assert (data["click_gap_ms"], data["post_action_delay_ms"], data["poll_interval_ms"]) == (250, 40, 15)
    d = rx_core.load_defaults()
    assert (d["click_gap_ms"], d["post_action_delay_ms"], d["poll_interval_ms"]) == (250, 40, 15)

    # кривые значения в YAML откатываются к дефолтам
    S.SETTINGS_PATH.write_text(
        "receiver:\n  click_gap_ms: 99999\n  post_action_delay_ms: -3\n  poll_interval_ms: abc\n",
        encoding="utf-8",
    )
    rx = S.load_settings()["receiver"]
    assert (rx["click_gap_ms"], rx["post_action_delay_ms"], rx["poll_interval_ms"]) == (5, 0, 0)

    # при сохранении кривые значения отклоняются, файл не меняется
    before = S.SETTINGS_PATH.read_text(encoding="utf-8")
    for patch in ({"receiver": {"click_gap_ms": 5000}}, {"receiver": {"click_gap_ms": -1}},
                  {"receiver": {"post_action_delay_ms": 99999}},
                  {"receiver": {"poll_interval_ms": 1001}}, {"receiver": {"poll_interval_ms": "abc"}}):
        try:
            S.save_settings(patch)
            raise AssertionError(f"ожидалась ошибка для {patch!r}")
        except ValueError:
            pass
    assert S.SETTINGS_PATH.read_text(encoding="utf-8") == before
    print("ok: задержки приёма — дефолты, сохранение, валидация")


def test_legacy_env_and_yaml_precedence(tmp: Path) -> None:
    _reset(tmp)
    env_path = tmp / "legacy.env"
    env_path.write_text(
        "GRID_W=96\nGRID_H=64\nCELL_PX=4\nCOLORS=8\nMAX_ZIP_MB=100\n"
        "DEFAULT_FOLDER=C:/temp\n"
        "TARGET_WINDOW_TITLE=Old Window\nSCAN_FPS=7\nACTION_TIMEOUT_MS=1500\n"
        "OUT_DIR=old_received\nTX_PORT=9900\nRX_PORT=9901\n",
        encoding="utf-8",
    )
    envconfig.ENV_PATH = env_path
    got = S.load_settings()
    tx = got["transmitter"]
    assert (tx["grid_w"], tx["grid_h"], tx["cell_px"], tx["colors"]) == (96, 64,4, 8), tx
    assert tx["max_zip_mb"] == 100 and tx["default_folder"] == "C:/temp"
    rx = got["receiver"]
    assert rx["target_window_title"] == "Old Window"
    assert rx["scan_fps"] == 7.0 and rx["action_timeout_ms"] == 1500
    assert rx["out_dir"] == "old_received"
    print("ok: legacy-ключи .env читаются как fallback")

    S.SETTINGS_PATH.write_text(
        "transmitter:\n  grid_w: 80\n  grid_h: 48\n  colors: 4\n"
        "receiver:\n  scan_fps: 12.5\n  out_dir: new_received\n",
        encoding="utf-8",
    )
    got = S.load_settings()
    tx = got["transmitter"]
    assert (tx["grid_w"], tx["grid_h"]) == (80, 48)
    assert tx["colors"] == 4
    assert tx["cell_px"] == 4  # из legacy .env, в YAML нет
    assert got["receiver"]["scan_fps"] == 12.5
    assert got["receiver"]["out_dir"] == "new_received"
    assert got["receiver"]["target_window_title"] == "Old Window"
    print("ok: settings.yaml приоритетнее legacy .env, отсутствующие ключи — fallback")


def test_invalid_yaml_falls_back(tmp: Path) -> None:
    _reset(tmp)
    S.SETTINGS_PATH.write_text(
        "transmitter:\n  grid_w: 99999\n  grid_h: abc\n  cell_px: 1\n"
        "  colors: 3\n  max_zip_mb: -5\n"
        "receiver:\n  target_window_title: ''\n  scan_fps: 100\n"
        "  action_timeout_ms: 5\n  out_dir: ''\n",
        encoding="utf-8",
    )
    got = S.load_settings()
    tx, rx = got["transmitter"], got["receiver"]
    assert tx["grid_w"] == 192 and tx["grid_h"] == 128
    assert tx["cell_px"] == 5 and tx["colors"] == 16 and tx["max_zip_mb"] == 2048
    assert rx["target_window_title"] == "img_translator_v2"
    assert rx["scan_fps"] == 5.0 and rx["action_timeout_ms"] == 2000
    assert rx["out_dir"] == "received"
    print("ok: кривые значения в settings.yaml откатываются к дефолтам")


def test_save_and_atomic(tmp: Path) -> None:
    _reset(tmp)
    saved = S.save_settings({"transmitter": {"grid_w": 100, "grid_h": 72,
                                             "last_path": r"C:\Users\User"}})
    assert saved["transmitter"]["grid_w"] == 100
    assert saved["transmitter"]["last_path"] == r"C:\Users\User"
    assert saved["receiver"]["scan_fps"] == 5.0  # не тронуто
    assert S.SETTINGS_PATH.exists()
    text = S.SETTINGS_PATH.read_text(encoding="utf-8")
    assert text.startswith("# Настройки img_translator_v2")
    data = yaml.safe_load(text)
    assert data["transmitter"]["grid_w"] == 100 and data["transmitter"]["grid_h"] == 72
    # сохраняет остальные поля
    assert data["transmitter"]["colors"] == 16
    assert data["receiver"]["out_dir"] == "received"
    # никаких временных файлов не осталось
    leftovers = [p.name for p in tmp.iterdir() if p.name.endswith(".tmp")]
    assert not leftovers, leftovers

    saved = S.save_settings({"receiver": {"target_window_title": "My Window",
                                          "scan_fps": 10, "action_timeout_ms": 3000}})
    assert saved["receiver"]["target_window_title"] == "My Window"
    assert saved["transmitter"]["grid_w"] == 100  # предыдущее сохранение на месте
    print("ok: сохранение в settings.yaml (атомарно, частичные изменения)")


def test_save_validation(tmp: Path) -> None:
    _reset(tmp)
    S.SETTINGS_PATH.unlink(missing_ok=True)
    bad = [
        {"transmitter": {"grid_w": 5}},
        {"transmitter": {"grid_w": 512, "grid_h": 16}},
        {"transmitter": {"cell_px": 1}},
        {"transmitter": {"colors": 3}},
        {"transmitter": {"max_zip_mb": 0}},
        {"transmitter": {"unknown": 1}},
        {"receiver": {"target_window_title": ""}},
        {"receiver": {"scan_fps": 100}},
        {"receiver": {"action_timeout_ms": 50}},
        {"receiver": {"out_dir": "  "}},
        {"receiver": {"unknown": 1}},
        {"other": {}},
        "bad",
    ]
    for patch in bad:
        try:
            S.save_settings(patch)
            raise AssertionError(f"ожидалась ошибка для {patch!r}")
        except ValueError:
            pass
    assert not S.SETTINGS_PATH.exists(), "при ошибках файл не должен создаваться"
    print("ok: валидация сохранения (ошибки ValueError, файл не создан)")


def test_receiver_load_defaults(tmp: Path) -> None:
    _reset(tmp)
    S.save_settings({"receiver": {"target_window_title": "Termidesk",
                                  "scan_fps": 12, "action_timeout_ms": 3500,
                                  "out_dir": "out_root"}})
    d = rx_core.load_defaults()
    assert d["window_title"] == "Termidesk"
    assert d["scan_fps"] == 12.0 and d["action_timeout_ms"] == 3500
    assert d["destination"].replace("\\", "/").endswith("/out_root"), d
    print("ok: receiver.load_defaults читает settings.yaml")


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="itv2_settings_"))
    old_settings, old_env = S.SETTINGS_PATH, envconfig.ENV_PATH
    try:
        test_defaults(tmp)
        test_tempo_settings(tmp)
        test_legacy_env_and_yaml_precedence(tmp)
        test_invalid_yaml_falls_back(tmp)
        test_save_and_atomic(tmp)
        test_save_validation(tmp)
        test_receiver_load_defaults(tmp)
        print("ВСЕ ТЕСТЫ НАСТРОЕК ПРОЙДЕНЫ")
    finally:
        S.SETTINGS_PATH, envconfig.ENV_PATH = old_settings, old_env
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()

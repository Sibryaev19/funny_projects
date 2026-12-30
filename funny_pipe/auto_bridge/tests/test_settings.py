"""Тесты settings.yaml моста: дефолты секций, валидация, сохранение, округление."""

import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from protocol import settings as S


def test_defaults(tmp: Path) -> None:
    S.SETTINGS_PATH = tmp / "settings.yaml"
    got = S.load_settings()
    assert set(got) == set(S.SECTIONS)
    assert got["common"]["target_window_title"] == ""
    assert got["screen_tx"]["grid_w"] == 192 and got["screen_tx"]["grid_h"] == 128
    assert got["screen_tx"]["cell_px"] == 5 and got["screen_tx"]["colors"] == 16
    assert got["screen_tx"]["max_zip_mb"] == 2048
    assert got["screen_rx"]["scan_fps"] == 5.0
    assert got["screen_rx"]["click_gap_ms"] == 5 and got["screen_rx"]["poll_interval_ms"] == 0
    assert got["screen_rx"]["out_dir"] == "received_arm"
    assert got["kbd_tx"]["delay_s"] == 0.002
    assert got["kbd_tx"]["auto_send_after_receive"] is False
    assert got["kbd_rx"]["out_dir"] == "received_varm"
    print("ok: дефолты всех секций")


def test_roundtrip(tmp: Path) -> None:
    S.SETTINGS_PATH = tmp / "settings.yaml"
    saved = S.save_settings({
        "common": {"target_window_title": "Termidesk"},
        "screen_tx": {"grid_w": 384, "grid_h": 192, "colors": 8, "last_path": "D:\\x"},
        "screen_rx": {"scan_fps": 12.5, "post_action_delay_ms": 40},
        "kbd_tx": {"delay_s": 0.0005, "auto_send_after_receive": True},
        "kbd_rx": {"out_dir": "D:\\incoming"},
    })
    assert saved["common"]["target_window_title"] == "Termidesk"
    assert saved["screen_tx"]["grid_w"] == 384 and saved["screen_tx"]["grid_h"] == 192
    assert saved["screen_tx"]["colors"] == 8
    assert saved["screen_rx"]["scan_fps"] == 12.5 and saved["screen_rx"]["post_action_delay_ms"] == 40
    assert saved["kbd_tx"]["delay_s"] == 0.0005 and saved["kbd_tx"]["auto_send_after_receive"] is True
    # файл перечитан тем же кодом
    again = S.load_settings()
    assert again == saved
    # частичный патч не теряет остальные ключи
    S.save_settings({"screen_tx": {"cell_px": 9}})
    final = S.load_settings()
    assert final["screen_tx"]["grid_w"] == 384 and final["screen_tx"]["cell_px"] == 9
    print("ok: сохранение и дозагрузка без потери значений")


def test_validation(tmp: Path) -> None:
    S.SETTINGS_PATH = tmp / "settings.yaml"
    good = S.load_settings()

    def bad(patch):
        try:
            S.save_settings(patch)
        except ValueError:
            return
        raise AssertionError(f"патч {patch} не отклонён")

    bad({"screen_tx": {"grid_w": 8}})                    # меньше минимума
    bad({"screen_tx": {"colors": 3}})                    # не степень двойки
    bad({"screen_tx": {"cell_px": 1}})
    bad({"screen_tx": {"unknown_key": 1}})
    bad({"screen_rx": {"scan_fps": 100}})
    bad({"screen_rx": {"click_gap_ms": -1}})
    bad({"screen_rx": {"out_dir": ""}})                  # обязательная
    bad({"kbd_tx": {"delay_s": -0.1}})
    bad({"kbd_tx": {"delay_s": 0.1}})                    # максимум 0.05
    bad({"kbd_tx": {"auto_send_after_receive": "maybe"}})
    bad({"kbd_rx": {"done_hold_s": 61}})   # ключ удалён из секции — неизвестное отклоняется
    bad({"unknown_section": {}})
    bad({"screen_rx": 5})                                # секция не объект
    # файл не создан битыми патчами? (создан дефолтами — это ок), но значения не изменились
    assert S.load_settings() == good
    print("ok: некорректные значения и секции отклоняются")


def test_bool_and_grid_pair(tmp: Path) -> None:
    S.SETTINGS_PATH = tmp / "settings.yaml"
    saved = S.save_settings({"kbd_tx": {"auto_send_after_receive": "true"}})
    assert saved["kbd_tx"]["auto_send_after_receive"] is True
    saved = S.save_settings({"kbd_tx": {"auto_send_after_receive": "нет"}})
    assert saved["kbd_tx"]["auto_send_after_receive"] is False
    # сетка меняется парой и проходит validate_grid (grid_w остаётся из прошлого теста)
    saved = S.save_settings({"screen_tx": {"grid_h": 112}})
    assert saved["screen_tx"]["grid_w"] == 384 and saved["screen_tx"]["grid_h"] == 112
    print("ok: bool-строки и пара ширина/высота сетки")


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="fpipe_settings_"))
    try:
        test_defaults(tmp)
        test_roundtrip(tmp)
        test_validation(tmp)
        test_bool_and_grid_pair(tmp)
        print("ВСЕ ТЕСТЫ НАСТРОЕК ПРОЙДЕНЫ")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()

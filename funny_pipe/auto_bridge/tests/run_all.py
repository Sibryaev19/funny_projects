"""Запуск всех неинтерактивных тестов моста.

    python tests/run_all.py

E2E с реальным Chrome/окном запускается отдельно: python tests/e2e_local.py
"""

import subprocess
import sys
import time
from pathlib import Path

TESTS = [
    "test_protocol_screen.py",   # экранные кадры v3: круговые тесты палитр
    "test_vision_screen.py",     # зрение экрана: синтетические скриншоты
    "test_protocol_kbd.py",      # клавиатурные кадры: кодирование/декодирование
    "test_vision_widgets.py",    # зрение виджетов: якорь/бар/чип
    "test_settings.py",          # settings.yaml: дефолты/валидация/сохранение
    "test_fsapi.py",             # проводник: листинг/поиск/last_path
    "test_screen_tx.py",         # экранный передатчик: сессии/кадры, TTL
    "test_kbd_rx_core.py",       # клавиатурный приёмник: сборка/докачка/распаковка
    "test_kbd_tx_sender.py",     # клавиатурный передатчик: ACK/Esc/докачка на стенде
    "test_screen_rx_core.py",    # экранный приёмник: состояния, клики, пропуск кадра
    "test_auto_core.py",         # авто-режим: протокол, очередь, приёмник
]


def main() -> int:
    here = Path(__file__).parent
    failed = []
    for name in TESTS:
        print(f"--- {name} ---", flush=True)
        t0 = time.time()
        r = subprocess.run([sys.executable, str(here / name)], cwd=str(here.parent))
        status = "OK" if r.returncode == 0 else f"ПРОВАЛ (код {r.returncode})"
        print(f"=== {name}: {status} за {time.time() - t0:.1f}с ===\n", flush=True)
        if r.returncode != 0:
            failed.append(name)
    if failed:
        print(f"ПРОВАЛЕНО: {', '.join(failed)}")
        return 1
    print("все тесты пройдены")
    return 0


if __name__ == "__main__":
    sys.exit(main())

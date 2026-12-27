"""Запуск всех неинтерактивных тестов img_translator_v2.

    python tests/run_all.py

E2E с реальным Chrome/окном запускается отдельно: python tests/e2e_local.py
"""

import subprocess
import sys
import time
from pathlib import Path

TESTS = [
    "test_encoder.py",        # протокол v3: круговые тесты палитр
    "test_vision.py",         # зрение: синтетические скриншоты
    "test_settings.py",       # settings.yaml: дефолты/legacy/валидация/сохранение
    "test_fsapi.py",          # проводник: листинг/поиск/last_path
    "test_transmitter.py",    # передатчик: сессии/кадры, дефолты настроек
    "test_receiver_core.py",  # приёмник: состояния, клики, пропуск кадра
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

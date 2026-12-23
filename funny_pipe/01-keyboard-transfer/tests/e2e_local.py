"""Локальный E2E-прогон мок-стенда (нужно окно Chrome/Edge с приёмником).

Запуск:
  1) открыть в отдельном окне браузера http://127.0.0.1:8790 (окно с заголовком
     «FunnyPipe Receiver» — оно и есть окно-цель);
  2) python tests/e2e_local.py

Скрипт сам поднимает сервисы receiver/transmitter на 8790/8791, проверяет:
  - обычную передачу (2 файла, вложенная папка, докачка манифеста);
  - докачку: обрыв (убиваем приёмник) → ошибка у передатчика → повторный
    запуск приёмника и повторная отправка тех же файлов → приёмник
    восстанавливает прогресс и докачивает остаток.
"""

import glob
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
REC = "http://127.0.0.1:8790"
TRX = "http://127.0.0.1:8791"
TITLE = "FunnyPipe Receiver"


def wait_http(url, timeout=12):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if requests.get(url, timeout=2).ok:
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def start(module):
    return subprocess.Popen(
        [sys.executable, "-m", module], cwd=str(ROOT),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def stop(proc):
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
            proc.wait(timeout=5)


def send_files(items, title=TITLE, delay="0.002"):
    files = [("files", (os.path.basename(rel), data)) for rel, data in items]
    paths = [rel for rel, _ in items]
    r = requests.post(
        TRX + "/api/send",
        data={"window_title": title, "delay": delay, "paths": json.dumps(paths, ensure_ascii=False)},
        files=files, timeout=30,
    )
    r.raise_for_status()
    return r.json()


def wait_tx(timeout=120, messages=None):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        st = requests.get(TRX + "/api/status", timeout=5).json()
        if messages is not None and st["message"] not in messages:
            messages.append(st["message"])
        if st["status"] in ("done", "error"):
            return st
        last = st
        time.sleep(0.25)
    return last


def latest_transfer_dir(dest):
    dirs = sorted(glob.glob(os.path.join(dest, "transfer_*")))
    return dirs[-1] if dirs else None


def main():
    rx = tx = None
    try:
        rx = start("receiver.app")
        tx = start("transmitter.app")
        assert wait_http(REC + "/api/state") and wait_http(TRX + "/api/status"), "сервисы не поднялись"
        dest = requests.get(REC + "/api/state", timeout=5).json()["destination"]

        chk = requests.post(TRX + "/api/check", json={"window_title": TITLE}, timeout=20).json()
        if not chk.get("ok"):
            print("НЕТ ОКНА-ЦЕЛИ:", chk.get("message"))
            print("Откройте http://127.0.0.1:8790 в отдельном окне Chrome/Edge и повторите.")
            return 2
        print("check:", chk["message"])

        # --- 1) обычная передача ---
        items = [("hello.txt", "Привет из funny_pipe!".encode("utf-8")),
                 ("sub/data.bin", bytes(range(256)) * 2)]
        send_files(items)
        st = wait_tx()
        assert st["status"] == "done", f"обычная передача: {st}"
        folder = latest_transfer_dir(dest)
        assert folder, "нет папки transfer_*"
        assert Path(folder, "hello.txt").read_bytes() == items[0][1]
        assert Path(folder, "sub/data.bin").read_bytes() == items[1][1]
        print(f"1) обычная передача OK: {st['total_bytes']} Б, {st['total_frames']} кадров")

        # --- 2) докачка после обрыва ---
        import random
        big = random.Random(42).randbytes(3000)  # несжимаемые данные
        items2 = [("big.bin", big)]
        send_files(items2, delay="0.001")
        interrupted = False
        rstate = None
        deadline = time.time() + 30
        while time.time() < deadline:
            rstate = requests.get(REC + "/api/state", timeout=5).json()
            tstate = requests.get(TRX + "/api/status", timeout=5).json()
            # ждём, пока приёмник реально принял новую передачу (total сменился)
            if rstate["total"] > 1000 and rstate["received"] >= 1000 and tstate["status"] == "running":
                stop(rx)
                rx = None
                interrupted = True
                break
            if tstate["status"] in ("done", "error"):
                break
            time.sleep(0.08)
        assert interrupted, f"не успели прервать передачу ({rstate}, {tstate})"
        print(f"2) приёмник убит на {rstate['received']} Б из {rstate['total']}")

        st = wait_tx(90)
        assert st["status"] == "error", f"ожидали ошибку после обрыва, получили: {st}"
        print("   передатчик сообщил обрыв:", st["message"])

        rx = start("receiver.app")
        assert wait_http(REC + "/api/state"), "приёмник не перезапустился"
        assert requests.get(REC + "/api/state", timeout=5).json()["status"] == "idle"

        # сохранённая на диске докачка должна быть на месте
        inc_state = Path(dest) / ".incoming" / "state.json"
        assert inc_state.exists(), "нет сохранённого частичного состояния"
        saved = json.loads(inc_state.read_text(encoding="utf-8"))
        assert saved["accepted_bytes"] >= 1000, saved
        print(f"   после рестарта на диске: {saved['accepted_bytes']} Б — будет докачка")

        send_files(items2, delay="0.001")
        msgs = []
        st = wait_tx(180, messages=msgs)
        assert st["status"] == "done", f"докачка не завершилась: {st}"
        resume_msg = next((m for m in msgs if "Докачка" in m), None)
        assert resume_msg, f"передатчик не сообщил о докачке: {msgs}"
        print("   передатчик:", resume_msg)
        rstate = requests.get(REC + "/api/state", timeout=5).json()
        folder = latest_transfer_dir(dest)
        assert Path(folder, "big.bin").read_bytes() == big, "файл после докачки не совпал"
        assert not (Path(dest) / ".incoming").exists(), ".incoming не очищен"
        print(f"   докачка OK: {st['message']}; приёмник: {rstate['received']}/{rstate['total']} Б")
        print("E2E PASS")
        return 0
    finally:
        stop(tx)
        stop(rx)


if __name__ == "__main__":
    sys.exit(main())

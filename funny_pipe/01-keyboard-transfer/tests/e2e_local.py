"""Локальный E2E-прогон мок-стенда.

Скрипт сам поднимает сервисы receiver/transmitter на 8790/8791 и открывает окно
Chrome/Edge (режим приложения) со страницей приёмника — это окно-цель.
Во время прогона забирает мышь и клавиатуру: не трогайте их до «E2E PASS».

Запуск: `.venv\\Scripts\\python.exe tests/e2e_local.py` (только стандартная
библиотека; порты 8790/8791/9333 должны быть свободны).

Сценарии:
  1) обычная передача (2 файла, вложенная папка);
  2) докачка: обрыв (убиваем приёмник) → ошибка у передатчика → повторный запуск
     приёмника и отправка тех же файлов → приёмник восстанавливает прогресс;
  3) пауза по Esc настоящим нажатием клавиши: на паузе — ни одного символа,
     «Продолжить» доносит файл байт-в-байт;
  4) «Остановить» прерывает передачу, повторная отправка тех же файлов докачивает.
"""

import base64
import glob
import json
import os
import random
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from protocol import frames as fr  # noqa: E402
from transmitter import window  # noqa: E402

REC = "http://127.0.0.1:8790"
TRX = "http://127.0.0.1:8791"
TITLE = "FP1 E2E stand"      # уникальный заголовок: окна пользователя с той же страницей не мешают
CDP_PORT = 9333
CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
DELAY = "0.001"


# ---------- HTTP стандартной библиотекой ----------

def get_json(url, timeout=10):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def post_json(url, payload=None, timeout=10):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def post_files(url, fields, files, timeout=30):
    """multipart/form-data вручную."""
    boundary = "----fp1e2e" + format(time.time_ns(), "x")
    body = bytearray()
    for name, value in fields.items():
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n").encode("utf-8")
    for name, (filename, content) in files:
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; "
                 f"filename=\"{filename}\"\r\nContent-Type: application/octet-stream\r\n\r\n").encode("utf-8")
        body += content + b"\r\n"
    body += f"--{boundary}--\r\n".encode("ascii")
    req = urllib.request.Request(
        url, data=bytes(body), method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def port_busy(port):
    s = socket.socket()
    s.settimeout(0.3)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


# ---------- стенд ----------

def wait_http(url, timeout=12):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if get_json(url, timeout=2):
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


def find_chrome():
    for p in CHROME_CANDIDATES:
        if os.path.exists(p):
            return p
    raise RuntimeError("Chrome/Edge не найден")


class CDP:
    """Мини-клиент DevTools (websocket) на стандартной библиотеке — одно соединение."""

    def __init__(self, ws_url):
        u = urlparse(ws_url)
        self.sock = socket.create_connection((u.hostname, u.port), timeout=10)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((
            f"GET {u.path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        ).encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("CDP: рукопожатие оборвалось")
            buf += chunk
        if b" 101 " not in buf.split(b"\r\n", 1)[0]:
            raise RuntimeError("CDP: рукопожатие не принято")
        self.rest = buf.split(b"\r\n\r\n", 1)[1]
        self.next_id = 0

    def _exact(self, n):
        while len(self.rest) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("CDP: соединение закрыто")
            self.rest += chunk
        out, self.rest = self.rest[:n], self.rest[n:]
        return out

    def eval(self, expression):
        self.next_id += 1
        msg_id = self.next_id
        payload = json.dumps({"id": msg_id, "method": "Runtime.evaluate",
                              "params": {"expression": expression, "returnByValue": True}}).encode()
        n = len(payload)
        head = bytes([0x81, 0x80 | n]) if n < 126 else bytes([0x81, 0x80 | 126]) + struct.pack(">H", n)
        mask = os.urandom(4)   # кадры клиента маскируются
        self.sock.sendall(head + mask + bytes(b ^ mask[i & 3] for i, b in enumerate(payload)))
        while True:
            h = self._exact(2)
            ln = h[1] & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._exact(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._exact(8))[0]
            frame = self._exact(ln)
            if h[0] & 0x0F == 0x1:   # текст
                data = json.loads(frame.decode("utf-8"))
                if data.get("id") == msg_id:
                    return data.get("result", {}).get("result", {}).get("value")

    def close(self):
        self.sock.close()


def launch_chrome(url):
    """Окно приёмника в режиме приложения; заголовок страницы = TITLE (через DevTools)."""
    profile = tempfile.mkdtemp(prefix="fp1_e2e_")
    proc = subprocess.Popen([
        find_chrome(), f"--remote-debugging-port={CDP_PORT}", f"--user-data-dir={profile}",
        "--no-first-run", "--no-default-browser-check",
        "--window-position=40,40", "--window-size=1100,900", f"--app={url}",
    ])
    cdp = None
    try:
        end = time.time() + 20
        ws_url = None
        while time.time() < end and not ws_url:
            try:
                for t in get_json(f"http://127.0.0.1:{CDP_PORT}/json", timeout=2):
                    if t.get("type") == "page" and t.get("url", "").startswith(url):
                        ws_url = t.get("webSocketDebuggerUrl")
            except Exception:
                pass
            if not ws_url:
                time.sleep(0.2)
        if not ws_url:
            raise RuntimeError("Chrome не открыл страницу приёмника")
        cdp = CDP(ws_url)
        # «complete» бывает и у пустого первого документа до навигации — ждём саму страницу
        ready = f"location.href === {json.dumps(url)} && document.readyState === 'complete'"
        end = time.time() + 15
        while time.time() < end and not cdp.eval(ready):
            time.sleep(0.2)
        cdp.eval(f"document.title = {json.dumps(TITLE)}; true")
        end = time.time() + 5
        while time.time() < end and not window.find_window(TITLE):
            time.sleep(0.2)
        if not window.find_window(TITLE):
            raise RuntimeError("окно стенда с уникальным заголовком не появилось")
        time.sleep(1.0)  # странице — отрисовать виджеты
        return proc, profile
    except Exception:
        kill_chrome(proc, profile)
        raise
    finally:
        if cdp is not None:
            cdp.close()


def kill_chrome(proc, profile):
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        stop(proc)
    shutil.rmtree(profile, ignore_errors=True)


def press_escape():
    """Настоящее нажатие Esc (SendInput, скан-код 0x01) — как клавиша пользователя."""
    scan = 0x01
    window._send(window._kbd(scan, window.KEYEVENTF_SCANCODE))
    time.sleep(0.05)
    window._send(window._kbd(scan, window.KEYEVENTF_SCANCODE | window.KEYEVENTF_KEYUP))


# ---------- действия ----------

def send_files(items, title=TITLE, delay=DELAY):
    fields = {"window_title": title, "delay": delay, "paths": json.dumps([rel for rel, _ in items])}
    files = [("files", (os.path.basename(rel), data)) for rel, data in items]
    return post_files(TRX + "/api/send", fields, files)


def tx_state():
    return get_json(TRX + "/api/status", timeout=5)


def rx_state():
    return get_json(REC + "/api/state", timeout=5)


def wait_tx(timeout=120):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        st = tx_state()
        if st["status"] in ("done", "error", "stopped"):
            return st
        last = st
        time.sleep(0.25)
    return last


def wait_until(pred, timeout, step=0.08):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(step)
    return False


def latest_transfer_dir(dest):
    dirs = sorted(glob.glob(os.path.join(dest, "transfer_*")))
    return dirs[-1] if dirs else None


def check_files(folder, items):
    assert folder, "нет папки transfer_*"
    for rel, data in items:
        assert Path(folder, rel).read_bytes() == data, f"файл {rel} не совпал"


# ---------- сценарии ----------

def main():
    if port_busy(8790) or port_busy(8791) or port_busy(CDP_PORT):
        print("ПОРТЫ 8790/8791/9333 ЗАНЯТЫ — остановите другие копии приёмника, передатчика "
              "и стенда и повторите")
        return 3
    rx = tx = chrome = None
    profile = None
    try:
        rx = start("receiver.app")
        tx = start("transmitter.app")
        assert wait_http(REC + "/api/state") and wait_http(TRX + "/api/status"), "сервисы не поднялись"
        chrome, profile = launch_chrome(REC + "/")
        chk = post_json(TRX + "/api/check", {"window_title": TITLE})
        assert chk.get("ok"), f"окно-цель не готово: {chk.get('message')}"
        print("check:", chk["message"])
        dest = rx_state()["destination"]

        # --- 0) темп не обрезается снизу: поле «0.0005» доходит до передатчика как есть ---
        r = send_files([("x.txt", b"x")], title="no such window title", delay="0.0005")
        st = wait_tx(30)
        assert r.get("ok") and st["status"] == "error" and "не найдено" in st["message"], f"темп 0.0005: {r} {st}"
        assert st["delay"] == 0.0005, f"темп обрезан: {st}"
        print(f"0) темп 0.0005 принят как есть (ошибка ожидаемая — окна нет): {st['message']}")

        # --- 1) обычная передача ---
        items = [("hello.txt", "Привет из funny_pipe!".encode("utf-8")),
                 ("sub/data.bin", bytes(range(256)) * 2)]
        t0 = time.time()
        send_files(items)
        st = wait_tx()
        assert st["status"] == "done", f"обычная передача: {st}"
        check_files(latest_transfer_dir(dest), items)
        print(f"1) обычная передача OK: {st['total_bytes']} Б, {st['total_frames']} кадров, "
              f"{time.time() - t0:.1f} с")

        # --- 2) докачка после обрыва ---
        big = random.Random(42).randbytes(12000)  # несжимаемые данные — 5 кадров
        items2 = [("big.bin", big)]
        send_files(items2)
        interrupted = False
        deadline = time.time() + 60
        while time.time() < deadline:
            rstate, tstate = rx_state(), tx_state()
            # ждём трёх принятых кадров, пока передача ещё идёт
            if rstate["total"] > 10000 and rstate["received"] >= 3 * fr.FRAME_PAYLOAD \
                    and tstate["status"] == "running":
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
        assert rx_state()["status"] == "idle"

        # сохранённая на диске докачка должна быть на месте
        inc_state = Path(dest) / ".incoming" / "state.json"
        assert inc_state.exists(), "нет сохранённого частичного состояния"
        saved = json.loads(inc_state.read_text(encoding="utf-8"))
        assert saved["accepted_bytes"] >= 3 * fr.FRAME_PAYLOAD, saved
        print(f"   после рестарта на диске: {saved['accepted_bytes']} Б — будет докачка")

        send_files(items2)
        st = wait_tx(180)
        assert st["status"] == "done", f"докачка не завершилась: {st}"
        assert "Докачка" in st.get("note", ""), f"передатчик не сообщил о докачке: {st}"
        print("   передатчик:", st["note"])
        check_files(latest_transfer_dir(dest), items2)
        assert not (Path(dest) / ".incoming").exists(), ".incoming не очищен"
        print(f"   докачка OK: приёмник: {rx_state()['received']}/{rx_state()['total']} Б")

        # --- 3) пауза по Esc настоящим нажатием ---
        items3 = [("esc.bin", random.Random(7).randbytes(9000))]  # 3 кадра
        send_files(items3)
        assert wait_until(lambda: tx_state()["status"] == "running" and tx_state()["sent_frames"] >= 1, 60), \
            "первый кадр не подтверждён"
        press_escape()
        assert wait_until(lambda: tx_state()["status"] == "paused", 3), \
            f"Esc не поставил на паузу: {tx_state()}"
        rx_before, tx_before = rx_state()["received"], tx_state()["sent_frames"]
        time.sleep(2.0)
        assert tx_state()["status"] == "paused", f"пауза сама снялась: {tx_state()}"
        assert (rx_state()["received"], tx_state()["sent_frames"]) == (rx_before, tx_before), \
            "на паузе продолжался набор"
        print(f"3) Esc: пауза на {tx_before}-м кадре, 2 с без единого символа (приёмник {rx_before} Б)")
        post_json(TRX + "/api/resume")
        st = wait_tx(120)
        assert st["status"] == "done", f"после «Продолжить»: {st}"
        check_files(latest_transfer_dir(dest), items3)
        print(f"   «Продолжить» доносит файл байт-в-байт: {st['message']}")

        # --- 4) «Остановить» и повторная отправка ---
        items4 = [("stop.bin", random.Random(8).randbytes(12000))]
        send_files(items4)
        assert wait_until(lambda: tx_state()["status"] == "running" and tx_state()["sent_frames"] >= 1, 60), \
            "первый кадр не подтверждён"
        post_json(TRX + "/api/stop")
        st = wait_tx(30)
        assert st["status"] == "stopped", f"«Остановить»: {st}"
        rx_before = rx_state()["received"]
        time.sleep(1.0)
        assert rx_state()["received"] == rx_before, "после «Остановить» приёмник продолжал принимать"
        print(f"4) «Остановить»: {st['message']}")

        send_files(items4)
        st = wait_tx(180)
        assert st["status"] == "done", f"повторная отправка после остановки: {st}"
        assert "Докачка" in st.get("note", ""), f"нет докачки: {st}"
        check_files(latest_transfer_dir(dest), items4)
        print(f"   повторная отправка тех же файлов докачивает: {st['message']}")
        print("E2E PASS")
        return 0
    finally:
        if chrome is not None:
            kill_chrome(chrome, profile)
        stop(tx)
        stop(rx)


if __name__ == "__main__":
    sys.exit(main())

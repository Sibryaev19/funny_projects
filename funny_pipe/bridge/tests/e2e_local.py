"""Локальный E2E-прогон моста (оба приложения на одном компе).

Скрипт сам поднимает ВАРМ (:8800) и АРМ (:8801) и открывает
окно Chrome/Edge (режим приложения) со страницей ВАРМ — это окно-цель. Во время
прогона забирает мышь и клавиатуру: не трогайте их до «E2E PASS».

Запуск: python tests/e2e_local.py (порты 8800/8801/9333 должны быть свободны;
рабочие слушатели на 8800/8801 скрипт завершает сам — как и договорились для
процесса разработки).

Сценарии:
  A) экранная передача ВАРМ → АРМ (кадры по клику, файлы бит-в-байт);
  B) клавиатурная передача АРМ → ВАРМ из простого: цель клика — центр
     картинки, заголовок переключает ПК в лицо приёма, файлы совпадают;
  C) пауза по Esc настоящим нажатием: на паузе тишина, «Продолжить» доносит;
  D) «Остановить» и повторная отправка тех же файлов — докачка;
  E) автопилот: экранный приём закончился → очередь ушла клавиатурой сама.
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

from win import window  # noqa: E402

PC = "http://127.0.0.1:8800"
LAP = "http://127.0.0.1:8801"
TITLE = "FPB E2E ВАРМ"     # уникальный заголовок: окна пользователя с той же страницей не мешают
CDP_PORT = 9333
CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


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


def put_json(url, payload, timeout=10):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="PUT",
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


def free_port(port):
    """Убить слушателя порта (правило разработки: занятые порты проекта — освободить)."""
    if not port_busy(port):
        return
    raw = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True).stdout
    out = raw.decode("utf-8", errors="ignore")
    pids = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0] == "TCP" and f":{port}" in parts[1] \
                and parts[3].upper() == "LISTENING":
            pids.add(parts[4])
    for pid in pids:
        subprocess.run(["taskkill", "/F", "/PID", pid], capture_output=True)
    end = time.time() + 5
    while time.time() < end and port_busy(port):
        time.sleep(0.2)
    if port_busy(port):
        raise RuntimeError(f"порт {port} занят и не освобождён")


# ---------- стенд ----------

def wait_http(url, timeout=12):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if get_json(url, timeout=2) is not None:
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


_log_files: list = []


def start(module, log_path):
    """Запустить сервис, вывод — в файл лога (пригодится при падении)."""
    fh = open(log_path, "w", encoding="utf-8", errors="replace")
    _log_files.append(fh)
    return subprocess.Popen(
        [sys.executable, "-m", module], cwd=str(ROOT),
        stdout=fh, stderr=subprocess.STDOUT,
    )


def dump_logs(*paths, lines=40):
    for p in paths:
        try:
            tail = Path(p).read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]
        except OSError:
            continue
        if tail:
            print(f"--- лог {Path(p).name}, последние {len(tail)} строк ---")
            print("\n".join(tail))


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
        self.sock.settimeout(60)   # awaitPromise может ждать кодирование кадра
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
                              "params": {"expression": expression, "returnByValue": True,
                         "awaitPromise": True}}).encode()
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
    """Окно страницы ПК в режиме приложения; заголовок = TITLE (через DevTools).
    Возвращает (proc, profile, cdp) — CDP-соединение остаётся открытым."""
    profile = tempfile.mkdtemp(prefix="fpb_e2e_")
    proc = subprocess.Popen([
        find_chrome(), f"--remote-debugging-port={CDP_PORT}", f"--user-data-dir={profile}",
        "--no-first-run", "--no-default-browser-check",
        "--window-position=40,40", "--window-size=1150,950", f"--app={url}",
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
            raise RuntimeError("Chrome не открыл страницу ВАРМ")
        cdp = CDP(ws_url)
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
        # картинка «передач нет» должна быть видна целиком
        cdp.eval("document.getElementById('canvas').scrollIntoView({block: 'center'}); true")
        time.sleep(1.0)  # странице — отрисовать виджеты
        return proc, profile, cdp
    except Exception:
        kill_chrome(proc, profile)
        raise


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


# ---------- помощники ----------

def pc_state():
    return get_json(PC + "/api/state", timeout=5)


def lap_state():
    return get_json(LAP + "/api/state", timeout=5)


def wait_until(pred, timeout, step=0.1):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        try:
            last = pred()
        except Exception as e:
            last = f"pred error: {e}"
        if last is True:
            return True
        time.sleep(step)
    return False


def wait_send(*statuses, timeout=240):
    end = time.time() + timeout
    st = {}
    while time.time() < end:
        st = lap_state()["send"]
        if st["status"] in statuses:
            return st
        time.sleep(0.25)
    return st


def wait_receive(*statuses, timeout=240):
    end = time.time() + timeout
    st = {}
    while time.time() < end:
        st = lap_state()["receive"]
        if st["status"] in statuses:
            return st
        time.sleep(0.25)
    return st


def latest_transfer_dir(dest):
    dirs = sorted(glob.glob(os.path.join(dest, "transfer_*")))
    return dirs[-1] if dirs else None


def wait_file(dest, name, timeout=30):
    """Ждёт появления name в последней папке transfer_* (для автопередачи)."""
    end = time.time() + timeout
    folder = None
    while time.time() < end:
        folder = latest_transfer_dir(dest)
        if folder and Path(folder, name).exists():
            return folder
        time.sleep(0.25)
    return folder


def check_files(folder, items):
    assert folder, "нет папки transfer_*"
    for rel, data in items:
        got = Path(folder, rel).read_bytes()
        assert got == data, f"файл {rel} не совпал ({len(got)} != {len(data)})"


def page_transmit(path):
    """Запустить экранную передачу со страницы ПК (как кнопкой «Передать»)."""
    paths_json = json.dumps([str(path)], ensure_ascii=False)
    expr = f"""
(async () => {{
  try {{
    selectedPaths = {paths_json};
    await transmit();
    return 'ok, кадров: ' + (session ? session.total : '?');
  }} catch (e) {{
    return 'err: ' + e.message + '; статус: ' + statusEl.textContent;
  }}
}})()"""
    res = cdp.eval(expr)
    assert isinstance(res, str) and res.startswith("ok"), \
        f"transmit() на странице не сработал: {res}"
    print(f"   страница ПК: transmit() → {res}")


# ---------- сценарии ----------

def scenario_screen_transfer(pc_file, laptop_dest):
    # в zip экранные сессии кладут файл под его исходным именем
    items = [(pc_file.name, pc_file.read_bytes())]
    page_transmit(pc_file)
    st = wait_receive("done", "error", timeout=120)
    if st["status"] != "done":
        page = cdp.eval("JSON.stringify({session: !!session, статус: statusEl.textContent})")
        print(f"   страница ПК в момент сбоя: {page}")
    assert st["status"] == "done", f"экранная передача: {st}"
    check_files(latest_transfer_dir(laptop_dest), items)
    assert pc_state()["face"] == "tx", "лицо ВАРМ во время отдачи должно быть tx"
    print(f"A) экранная передача OK: {st['received_bytes']} Б, кадров {st['received']}, "
          f"перезапросов номера {st['number_requests']}")


def scenario_kbd_transfer(laptop_file, pc_dest, expect_note=None, timeout=240):
    items = [(laptop_file.name, laptop_file.read_bytes())]   # в архиве — исходное имя
    post_json(LAP + "/api/queue", {"paths": [str(laptop_file)]})
    r = post_json(LAP + "/api/send")
    assert r.get("ok"), f"старт передачи: {r}"
    # во время набора ВАРМ показывает лицо приёма
    assert wait_until(lambda: pc_state()["face"] == "rx", 30), \
        f"ВАРМ не переключился в лицо приёма: {pc_state()['face']}"
    # экранный приёмник стоит на паузе, пока идёт набор
    assert wait_until(lambda: lap_state()["receive"].get("paused") is True, 10), \
        "экранный приёмник не поставлен на паузу во время набора"
    st = wait_send("done", "error", timeout=timeout)
    assert st["status"] == "done", f"клавиатурная передача: {st}"
    if expect_note is not None:
        assert expect_note in st.get("note", ""), f"нет ожидаемой пометки «{expect_note}»: {st.get('note')}"
    # файл появляется на ВАРМ до «финиша»; к моменту done приёмник уже закрыт
    folder = wait_file(pc_dest, laptop_file.name)
    assert folder, "ВАРМ не сохранил файл"
    check_files(folder, items)
    assert wait_until(lambda: pc_state()["face"] == "tx", 15), \
        f"ВАРМ не вернулся в лицо отдачи: {pc_state()['face']}"
    return st


def main():
    global cdp
    for p in (8800, 8801, CDP_PORT):
        free_port(p)
    pc = lap = None
    chrome = None
    profile = None
    cdp = None
    backup = None
    tmp = Path(tempfile.mkdtemp(prefix="fpb_e2e_"))
    try:
        pc = start("pc.app", tmp / "pc.log")
        lap = start("laptop.app", tmp / "laptop.log")
        assert wait_http(PC + "/api/state") and wait_http(LAP + "/api/state"), "сервисы не поднялись"

        # --- настройка стенда через API (с бэкапом настроек) ---
        backup = get_json(PC + "/api/settings")
        pc_dest = tmp / "pc_in"
        laptop_dest = tmp / "laptop_in"
        put_json(PC + "/api/settings", {"kbd_rx": {"out_dir": str(pc_dest)}})
        put_json(LAP + "/api/settings", {
            "common": {"target_window_title": TITLE},
            "kbd_tx": {"delay_s": 0.001, "auto_send_after_receive": False},
            "screen_rx": {"out_dir": str(laptop_dest)},
        })
        post_json(LAP + "/api/receive/stop")
        post_json(LAP + "/api/receive/start")

        chrome, profile, cdp = launch_chrome(PC + "/")
        chk = post_json(LAP + "/api/check", {})
        assert chk.get("ok"), f"окно-цель не готово: {chk.get('message')} (frame={chk.get('frame_bbox')})"
        print("check:", chk["message"])
        assert wait_until(lambda: lap_state()["receive"]["phase"] == "waiting", 20), \
            f"приёмник не увидел окно стенда: {lap_state()['receive']['message']}"

        # --- A) экранная передача ПК → ноутбук ---
        big_screen = random.Random(11).randbytes(30000)   # несколько кадров
        pc_file = tmp / "screen_src.bin"
        pc_file.write_bytes(big_screen)
        scenario_screen_transfer(pc_file, laptop_dest)

        # --- B) клавиатурная передача из простого (цель клика — картинка) ---
        laptop_file = tmp / "kbd_src.bin"
        laptop_file.write_bytes(random.Random(12).randbytes(10000))
        st = scenario_kbd_transfer(laptop_file, pc_dest)
        print(f"B) клавиатурная передача OK: {st['total_bytes']} Б, кадров {st['total_frames']}, "
              f"{st['message']}")

        # --- C) пауза по Esc настоящим нажатием ---
        esc_file = tmp / "esc_src.bin"
        esc_file.write_bytes(random.Random(13).randbytes(30000))   # ~10 кадров — время на паузу
        post_json(LAP + "/api/queue", {"paths": [str(esc_file)]})
        post_json(LAP + "/api/send")
        assert wait_until(lambda: lap_state()["send"]["status"] == "running"
                          and lap_state()["send"]["sent_frames"] >= 1, 60), "первый кадр не подтверждён"
        press_escape()
        assert wait_until(lambda: lap_state()["send"]["status"] == "paused", 3), \
            f"Esc не поставил на паузу: {lap_state()['send']}"
        sent_before = lap_state()["send"]["sent_bytes"]
        pc_before = pc_state()["kbd"]["received"]
        time.sleep(2.0)
        assert lap_state()["send"]["status"] == "paused", "пауза сама снялась"
        assert lap_state()["send"]["sent_bytes"] == sent_before, "на паузе продолжался набор"
        assert pc_state()["kbd"]["received"] == pc_before, "на паузе ПК продолжал принимать"
        print(f"C) Esc: пауза на {sent_before} Б, 2 с тишины с обеих сторон")
        post_json(LAP + "/api/resume")
        st = wait_send("done", "error", timeout=240)
        assert st["status"] == "done", f"после «Продолжить»: {st}"
        folder = wait_file(pc_dest, esc_file.name)
        assert folder, "ВАРМ не сохранил файл после «Продолжить»"
        check_files(folder, [(esc_file.name, esc_file.read_bytes())])
        print(f"   «Продолжить» доносит файл байт-в-байт: {st['message']}")

        # --- D) «Остановить» и повторная отправка (докачка) ---
        stop_file = tmp / "stop_src.bin"
        stop_file.write_bytes(random.Random(14).randbytes(30000))
        post_json(LAP + "/api/queue", {"paths": [str(stop_file)]})
        post_json(LAP + "/api/send")
        assert wait_until(lambda: lap_state()["send"]["status"] == "running"
                          and lap_state()["send"]["sent_frames"] >= 1, 60), "первый кадр не подтверждён"
        post_json(LAP + "/api/stop")
        st = wait_send("stopped", timeout=30)
        assert st["status"] == "stopped", f"«Остановить»: {st}"
        print(f"D) «Остановить» на {st['sent_bytes']} из {st['total_bytes']} Б")
        # повторная отправка тех же файлов докачивает
        st = scenario_kbd_transfer(stop_file, pc_dest, expect_note="Докачка")
        print(f"   повторная отправка докачивает: {st.get('note')}")

        # --- E) автопилот: приём экраном → очередь уходит клавиатурой сама ---
        put_json(LAP + "/api/settings", {"kbd_tx": {"auto_send_after_receive": True}})
        auto_file = tmp / "auto_src.bin"
        auto_file.write_bytes(random.Random(15).randbytes(8000))
        post_json(LAP + "/api/queue", {"paths": [str(auto_file)]})
        small_screen = tmp / "auto_screen.bin"
        small_screen.write_bytes(random.Random(16).randbytes(12000))
        page_transmit(small_screen)
        st = wait_receive("done", "error", timeout=120)
        assert st["status"] == "done", f"экранная передача (автопилот): {st}"
        # после D отправка уже «done» — сначала ждём именно СТАРТА автопередачи
        assert wait_until(lambda: lap_state()["send"]["status"] == "running", 30), \
            f"автопередача не началась: {lap_state()['send']}"
        st = wait_send("done", "error", timeout=240)
        assert st["status"] == "done", f"автопередача очереди не дошла: {st}"
        folder = wait_file(pc_dest, auto_file.name)
        assert folder, "ВАРМ не сохранил файл автопередачи"
        check_files(folder, [(auto_file.name, auto_file.read_bytes())])
        check_files(latest_transfer_dir(laptop_dest), [(small_screen.name, small_screen.read_bytes())])
        print("E) автопилот OK: экран принят → очередь ушла клавиатурой → ВАРМ принял; лицо вернулось:",
              pc_state()["face"])

        print("E2E PASS")
        return 0
    except BaseException:
        dump_logs(tmp / "pc.log", tmp / "laptop.log")
        raise
    finally:
        # вернуть настройки, убить стенд
        for fh in _log_files:
            try:
                fh.close()
            except Exception:
                pass
        try:
            if backup:
                put_json(PC + "/api/settings", backup, timeout=5)
        except Exception:
            pass
        if chrome is not None:
            kill_chrome(chrome, profile)
        if cdp is not None:
            try:
                cdp.close()
            except Exception:
                pass
        stop(pc)
        stop(lap)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())

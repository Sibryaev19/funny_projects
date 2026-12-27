"""Локальный E2E-прогон img_translator_v2 (реальный Chrome + агент приёмника).

Запуск:
    python tests/e2e_local.py

Скрипт сам:
  - поднимает передатчик (8800) и приёмник (8801);
  - открывает Chrome с окном-передатчиком;
  - сценарий 1: обычная передача (несколько кадров) — клики «дальше»,
    распаковка бит-в-байт, возврат страницы к дефолтной картинке;
  - сценарий 2: пропуск кадра (страница перескакивает через кадр) —
    приёмник вводит номер кадра + Enter и восстанавливает передачу;
  - сценарий 3: пауза по Esc (реальное нажатие) — приёмник замирает,
    «Продолжить» (API) доводит передачу до конца;
  - сценарий 4: окно-цель не найдено.

Требуется установленный Chrome (или Edge) и зависимости из requirements.txt.
"""

import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests
import websocket

ROOT = Path(__file__).resolve().parent.parent
TX = "http://127.0.0.1:8800"
RX = "http://127.0.0.1:8801"
# Уникальный заголовок окна стенда (страница переименовывается через CDP):
# приёмник ищет окно по подстроке и не должен попасть в окна пользователя
# с открытой страницей передатчика.
TITLE = "ITv2 E2E stand"
CDP_PORT = 9333

GRID_W, GRID_H, CELL, PALETTE = 128, 96, 4, 16

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def wait_http(url: str, timeout: float = 12.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        try:
            if requests.get(url, timeout=2).ok:
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def start_server(module: str):
    return subprocess.Popen(
        [sys.executable, "-m", module], cwd=str(ROOT),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def stop_proc(proc):
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
            proc.wait(timeout=5)


class CDP:
    """Минимальный клиент Chrome DevTools Protocol (Runtime.evaluate)."""

    def __init__(self, ws_url: str):
        self.ws = websocket.create_connection(ws_url, timeout=15, suppress_origin=True)
        self.next_id = 1

    def call(self, method: str, params: dict | None = None):
        i = self.next_id
        self.next_id += 1
        self.ws.send(json.dumps({"id": i, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == i:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method}: {msg['error']}")
                return msg.get("result", {})

    def eval(self, expr: str):
        r = self.call("Runtime.evaluate", {
            "expression": expr, "returnByValue": True, "awaitPromise": True,
        })
        if "exceptionDetails" in r:
            raise RuntimeError(f"JS error: {r['exceptionDetails']}")
        return r.get("result", {}).get("value")

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


def find_chrome() -> str:
    for p in CHROME_CANDIDATES:
        if os.path.exists(p):
            return p
    raise RuntimeError("Chrome/Edge не найден")


def launch_chrome(url: str) -> tuple[subprocess.Popen, str, CDP]:
    profile = tempfile.mkdtemp(prefix="itv2_chrome_")
    exe = find_chrome()
    proc = subprocess.Popen([
        exe,
        f"--remote-debugging-port={CDP_PORT}",
        f"--user-data-dir={profile}",
        "--no-first-run", "--no-default-browser-check",
        "--window-position=40,40", "--window-size=1200,900",
        f"--app={url}",
    ])
    end = time.time() + 20
    ws_url = None
    while time.time() < end:
        try:
            targets = requests.get(f"http://127.0.0.1:{CDP_PORT}/json", timeout=2).json()
            for t in targets:
                if t.get("type") == "page" and t.get("url", "").startswith(url):
                    ws_url = t.get("webSocketDebuggerUrl")
                    if ws_url:
                        break
            if ws_url:
                break
        except Exception:
            pass
        time.sleep(0.2)
    if not ws_url:
        stop_proc(proc)
        raise RuntimeError("Chrome не открыл страницу передатчика")
    cdp = CDP(ws_url)
    ready = False
    while time.time() < end:
        try:
            if cdp.eval("document.readyState") == "complete" and cdp.eval("typeof transmit === 'function'"):
                ready = True
                break
        except Exception:
            pass
        time.sleep(0.2)
    if not ready:
        raise RuntimeError("страница передатчика не загрузилась")
    cdp.eval(f"document.title = {json.dumps(TITLE)}; true")  # уникальный заголовок окна
    time.sleep(0.8)  # даём applyConfig() доехать с /api/config, заголовку окна — обновиться
    return proc, profile, cdp


def kill_chrome(proc, profile: str):
    if proc and proc.poll() is None:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True)
        else:
            proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
    shutil.rmtree(profile, ignore_errors=True)


def set_page_grid(cdp: CDP):
    """Параметры картинки стенда — до старта приёмника.

    В настройке страница показывает картинку 1:1 (task-04), и при сохранённых
    настройках пользователя она может выходить за окно — тогда приёмник не
    узнаёт дефолтную картинку. Сетка стенда помещается в окно целиком.
    """
    js = f"""
    (() => {{
      document.getElementById('gridW').value = '{GRID_W}';
      document.getElementById('gridH').value = '{GRID_H}';
      document.getElementById('cellPx').value = '{CELL}';
      document.getElementById('paletteN').value = '{PALETTE}';
      renderPreview();
      return true;
    }})()
    """
    return cdp.eval(js)


def set_page_transfer(cdp: CDP, path: str, extra_js: str = ""):
    """Выставить настройки кадра, путь и запустить передачу (страница = UI)."""
    js = f"""
    (async () => {{
      document.getElementById('gridW').value = '{GRID_W}';
      document.getElementById('gridH').value = '{GRID_H}';
      document.getElementById('cellPx').value = '{CELL}';
      document.getElementById('paletteN').value = '{PALETTE}';
      renderPreview();
      selectedPaths = [{json.dumps(path)}];
      renderPaths();
      {extra_js}
      await transmit();
      return true;
    }})()
    """
    return cdp.eval(js)


def wait_rx(core_started: bool, statuses=("done", "error"), timeout=90.0) -> dict:
    end = time.time() + timeout
    last = None
    while time.time() < end:
        st = requests.get(RX + "/api/state", timeout=5).json()
        last = st
        if st["status"] in statuses:
            return st
        time.sleep(0.15)
    return last


def start_receiver(dest: Path, title: str = TITLE, scan_fps: float = 20.0) -> dict:
    r = requests.post(RX + "/api/start", json={
        "window_title": title,
        "scan_fps": scan_fps,
        "action_timeout_ms": 2000,
        "destination": str(dest),
    }, timeout=10)
    j = r.json()
    if not j.get("ok"):
        raise RuntimeError(f"приёмник не стартовал: {j}")
    return j["state"]


def wait_phase(phase: str, timeout: float = 15.0) -> dict:
    end = time.time() + timeout
    last = None
    while time.time() < end:
        st = requests.get(RX + "/api/state", timeout=5).json()
        last = st
        if st["phase"] == phase:
            return st
        time.sleep(0.1)
    raise AssertionError(f"не дождались фазы {phase}: {last}")


def press_escape(hold: float = 0.08):
    """Реальное нажатие Esc (SendInput, scan-код) — как будто нажал пользователь."""
    sys.path.insert(0, str(ROOT))
    from win import window as w
    w._send(w._kbd(0x01, w.KEYEVENTF_SCANCODE))
    time.sleep(hold)
    w._send(w._kbd(0x01, w.KEYEVENTF_SCANCODE | w.KEYEVENTF_KEYUP))


def make_src(files: dict[str, bytes]) -> Path:
    src = Path(tempfile.mkdtemp(prefix="itv2_src_"))
    for rel, data in files.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return src


def check_result(dest: Path, st: dict, expected: dict[str, bytes], prefix: str):
    out = Path(st["result_dir"])
    assert out.exists(), f"нет папки результата: {out}"
    assert str(out).startswith(str(dest)), f"результат не в папке приёма: {out}"
    for rel, data in expected.items():
        got = (out / prefix / rel).read_bytes()
        assert got == data, f"{rel}: не совпал ({len(got)} != {len(data)})"
    return out


def main() -> int:
    rx = tx = None
    chrome = profile = cdp = None
    tmp_dirs: list[Path] = []
    try:
        tx = start_server("transmitter.app")
        rx = start_server("receiver.app")
        assert wait_http(TX + "/api/config") and wait_http(RX + "/api/state"), "сервисы не поднялись"

        chrome, profile, cdp = launch_chrome(TX + "/")
        set_page_grid(cdp)
        print("Chrome открыт, передатчик готов")

        dest = Path(tempfile.mkdtemp(prefix="itv2_dest_"))
        tmp_dirs.append(dest)

        # --- сценарий 1: обычная передача ---
        rng = random.Random(42)
        exp1 = {
            "hello.txt": "Привет из img_translator_v2!".encode("utf-8"),
            "sub/data.bin": rng.randbytes(15000),
        }
        src1 = make_src(exp1)
        tmp_dirs.append(src1)

        start_receiver(dest)
        st = wait_phase("waiting")
        print("1) приёмник ждёт:", st["message"])
        assert "дефолтная" in st["message"].lower() or "передачи нет" in st["message"].lower(), st

        set_page_transfer(cdp, str(src1))
        st = wait_rx(True, timeout=90)
        assert st["status"] == "done", f"передача 1 не завершилась: {st}"
        assert st["received"] == st["total"] >= 2, st
        assert st["number_requests"] == 0, st
        out1 = check_result(dest, st, exp1, src1.name)
        finished = False
        end = time.time() + 5
        while time.time() < end:
            try:
                if cdp.eval("finished === true"):
                    finished = True
                    break
            except Exception:
                pass
            time.sleep(0.1)
        assert finished, "после последнего кадра страница не вернулась к дефолтной картинке"
        print(f"1) обычная передача OK: {st['total']} кадров, {st['received_bytes']} Б → {out1.name}")

        # --- сценарий 2: пропуск кадра → ввод номера ---
        exp2 = {"big.bin": random.Random(43).randbytes(20000)}
        src2 = make_src(exp2)
        tmp_dirs.append(src2)

        start_receiver(dest)
        st = wait_phase("waiting")
        skip_hook = """
        const __origNext = nextFrame;
        let __skipArmed = true;
        nextFrame = function () {
          if (!__skipArmed) return __origNext();
          __skipArmed = false;
          if (session && !finished && current + 2 < session.total) {
            showFrame(current + 2);   // имитация двойного клика: кадр+1 пропущен
          } else {
            __origNext();
          }
        };
        """
        set_page_transfer(cdp, str(src2), extra_js=skip_hook)
        st = wait_rx(True, timeout=120)
        assert st["status"] == "done", f"передача 2 не завершилась: {st}"
        assert st["number_requests"] >= 1, f"пропуск не потребовал ввода номера: {st}"
        out2 = check_result(dest, st, exp2, src2.name)
        print(f"2) пропуск кадра восстановлен: {st['total']} кадров, "
              f"запросов номером: {st['number_requests']} → {out2.name}")

        # --- сценарий 3: пауза по Esc → «Продолжить» ---
        exp3 = {"pause.bin": random.Random(44).randbytes(20000)}
        src3 = make_src(exp3)
        tmp_dirs.append(src3)

        start_receiver(dest)
        st = wait_phase("waiting")
        # счётчик кликов по картинке — чтобы проверить, что в паузе их нет
        cdp.eval("window.__clicks = 0; canvas.addEventListener('click', () => { window.__clicks++; }); true")
        set_page_transfer(cdp, str(src3))
        end = time.time() + 30
        while time.time() < end:
            st = requests.get(RX + "/api/state", timeout=5).json()
            if st["status"] != "running" or st["received"] >= 1:
                break
            time.sleep(0.05)
        assert st["status"] == "running" and 1 <= st["received"] < st["total"], \
            f"не успели поставить паузу: {st}"
        press_escape()
        st = wait_phase("paused", timeout=5)
        assert st["paused"] is True, st
        time.sleep(0.3)  # клик «в полёте» после постановки на паузу
        c1 = cdp.eval("window.__clicks")
        time.sleep(0.8)
        c2 = cdp.eval("window.__clicks")
        assert c1 == c2, f"в паузе приёмник кликает: {c1} → {c2}"
        st = requests.post(RX + "/api/resume", timeout=5).json()
        assert st["paused"] is False, st
        st = wait_rx(True, timeout=120)
        assert st["status"] == "done", f"после паузы передача не завершилась: {st}"
        assert st["number_requests"] == 0, f"пауза не должна терять кадры: {st}"
        out3 = check_result(dest, st, exp3, src3.name)
        print(f"3) пауза по Esc → «Продолжить» OK: {st['total']} кадров, "
              f"кликов в паузе нет → {out3.name}")

        # --- сценарий 4: окно не найдено ---
        start_receiver(dest, title="__нет_такого_окна__")
        st = wait_phase("no_window", timeout=10)
        assert "не найдено" in st["message"], st
        requests.post(RX + "/api/stop", timeout=10)
        print("4) окно не найдено — состояние корректное")

        print("E2E PASS")
        return 0
    except Exception as e:
        print(f"E2E FAIL: {e}")
        try:
            print("состояние приёмника:", requests.get(RX + "/api/state", timeout=3).json())
        except Exception:
            pass
        return 1
    finally:
        if cdp is not None:
            cdp.close()
        kill_chrome(chrome, profile)
        stop_proc(rx)
        stop_proc(tx)
        for d in tmp_dirs:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())

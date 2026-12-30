"""Мини-E2E авто-режима auto_bridge (оба приложения на одном компе).

Поднимает ВАРМ/АРМ, окно Chrome (как в e2e_local), локальный HTTP-эхо-сервер
и проверяет: переключение в авто, запрос ARM→VARM, запрос VARM→ARM,
асинхронность (быстрый ответ раньше медленного), переключение с ожиданием/
прерыванием. Забирает мышь/клавиатуру на время прогона.

Запуск: .venv/Scripts/python.exe tests/e2e_auto.py
"""

import base64
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests import e2e_local as E  # noqa: E402

PC, LAP, TITLE = E.PC, E.LAP, E.TITLE


class _Handler(BaseHTTPRequestHandler):
    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        u = urlsplit(self.path)
        if u.path == "/slow":
            delay = float(parse_qs(u.query).get("delay", ["3"])[0])
            time.sleep(delay)
        out = json.dumps({
            "method": self.command,
            "path": self.path,
            "x_headers": {k: v for k, v in self.headers.items()
                          if k.lower().startswith("x-")},
            "body_b64": base64.b64encode(body).decode(),
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    do_GET = _handle
    do_POST = _handle

    def log_message(self, *a):
        pass


def start_target():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


def auto_call(base, payload, timeout=90):
    req = urllib.request.Request(
        base + "/api/auto/call", data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def call(base, url, method="POST", headers=None, body=b"", timeout=90):
    return auto_call(base, {
        "method": method, "url": url, "headers": headers or {},
        "body_b64": base64.b64encode(body).decode(),
    }, timeout=timeout)


def main():
    for p in (8800, 8801, E.CDP_PORT):
        E.free_port(p)
    pc = lap = None
    chrome = None
    profile = None
    backup = None
    tmp = Path(__import__("tempfile").mkdtemp(prefix="fpb_e2e_auto_"))
    srv, tport = start_target()
    url = f"http://127.0.0.1:{tport}"
    try:
        pc = E.start("pc.app", tmp / "pc.log")
        lap = E.start("laptop.app", tmp / "laptop.log")
        assert E.wait_http(PC + "/api/state") and E.wait_http(LAP + "/api/state"), "сервисы не поднялись"
        backup = E.get_json(PC + "/api/settings")
        E.put_json(LAP + "/api/settings", {
            "common": {"target_window_title": TITLE},
            "kbd_tx": {"delay_s": 0.001, "auto_send_after_receive": False},
            "screen_rx": {"out_dir": str(tmp / "arm_in")},
            "kbd_rx": {"out_dir": str(tmp / "varm_in")},
        })
        E.post_json(LAP + "/api/receive/stop")
        E.post_json(LAP + "/api/receive/start")
        chrome, profile, cdp = E.launch_chrome(PC + "/")
        E.cdp = cdp
        chk = E.post_json(LAP + "/api/check", {})
        assert chk.get("ok"), f"окно-цель не готово: {chk.get('message')}"
        assert E.wait_until(lambda: E.lap_state()["receive"]["phase"] == "waiting", 20), \
            f"приёмник не увидел окно: {E.lap_state()['receive']['message']}"
        print("стенд поднят")

        # --- переключение в авто ---
        r = E.post_json(LAP + "/api/mode", {"mode": "auto"})
        assert r.get("ok") and r.get("mode") == "auto", f"переключение в авто: {r}"
        assert E.wait_until(lambda: E.pc_state().get("mode") == "auto", 5), \
            f"ВАРМ не в авто: {E.pc_state().get('mode')}"
        assert E.wait_until(lambda: E.pc_state().get("face") == "rx", 5), \
            f"лицо ВАРМ в авто: {E.pc_state().get('face')}"
        print("1) режим авто синхронизирован, ВАРМ на лице приёма")

        arm0 = E.lap_state()["auto"]["hub"]
        varm0 = E.pc_state()["auto"]["hub"]

        # --- ARM → VARM ---
        t0 = time.time()
        st, resp = call(LAP, url + "/echo", headers={"X-Test": "arm-to-varm"},
                        body=b"hello-arm")
        assert st == 200 and resp.get("status") == 200, f"ARM→VARM: HTTP {st} {resp}"
        inner = json.loads(base64.b64decode(resp["body_b64"]))
        assert inner["method"] == "POST" and inner["path"] == "/echo", inner
        assert inner["x_headers"].get("X-Test") == "arm-to-varm", inner
        assert base64.b64decode(inner["body_b64"]) == b"hello-arm", inner
        varm1 = E.pc_state()["auto"]["hub"]
        arm1 = E.lap_state()["auto"]["hub"]
        assert varm1["executed"] == varm0["executed"] + 1, (varm0, varm1)
        assert arm1["executed"] == arm0["executed"], (arm0, arm1)
        print(f"2) ARM→VARM OK ({time.time() - t0:.2f}s)")

        # --- VARM → ARM ---
        t0 = time.time()
        st, resp = call(PC, url + "/echo", headers={"X-Test": "varm-to-arm"},
                        body=b"hello-varm")
        assert st == 200 and resp.get("status") == 200, f"VARM→ARM: HTTP {st} {resp}"
        inner = json.loads(base64.b64decode(resp["body_b64"]))
        assert inner["x_headers"].get("X-Test") == "varm-to-arm", inner
        assert base64.b64decode(inner["body_b64"]) == b"hello-varm", inner
        arm2 = E.lap_state()["auto"]["hub"]
        assert arm2["executed"] == arm1["executed"] + 1, (arm1, arm2)
        print(f"3) VARM→ARM OK ({time.time() - t0:.2f}s)")

        # --- асинхронность: медленный и быстрый запросы ARM→VARM ---
        results = {}

        def run_slow():
            t0 = time.time()
            results["slow"] = (call(LAP, url + "/slow?delay=3.0", body=b"slow", timeout=90),
                               time.time() - t0)

        def run_fast():
            time.sleep(0.15)
            t0 = time.time()
            results["fast"] = (call(LAP, url + "/echo", body=b"fast", timeout=90),
                               time.time() - t0)

        t_slow = threading.Thread(target=run_slow)
        t_fast = threading.Thread(target=run_fast)
        t_slow.start()
        t_fast.start()
        t_fast.join(80)
        assert "fast" in results, "быстрый запрос не завершился"
        st, resp = results["fast"][0]
        assert st == 200 and resp.get("status") == 200, resp
        fast_elapsed = results["fast"][1]
        t_slow.join(90)
        st, resp = results["slow"][0]
        assert st == 200 and resp.get("status") == 200, resp
        slow_elapsed = results["slow"][1]
        assert fast_elapsed < slow_elapsed - 0.5, \
            f"быстрый ответ не обогнал медленный: fast={fast_elapsed:.2f}s slow={slow_elapsed:.2f}s"
        print(f"4) асинхронность OK: fast {fast_elapsed:.2f}s < slow {slow_elapsed:.2f}s")

        # --- переключение в ручной при занятости: диалог → прервать всё ---
        slow_res = {}

        def run_abortable():
            t0 = time.time()
            slow_res["r"] = (call(LAP, url + "/slow?delay=6.0", body=b"abort-me", timeout=90),
                             time.time() - t0)

        th = threading.Thread(target=run_abortable)
        th.start()
        assert E.wait_until(
            lambda: E.pc_state()["auto"]["hub"]["in_flight"] >= 1, 15), \
            f"запрос не дошёл до ВАРМ: {E.pc_state()['auto']['hub']}"
        req = urllib.request.Request(
            LAP + "/api/mode", data=json.dumps({"mode": "manual"}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                code, body = r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            code, body = e.code, json.loads(e.read())
        assert code == 409 and body.get("need_choice"), f"нет вопроса о занятости: {code} {body}"
        r = E.post_json(LAP + "/api/mode", {"mode": "manual", "action": "abort"})
        assert r.get("ok") and r.get("mode") == "manual", f"прервать/переключить: {r}"
        assert E.wait_until(lambda: E.pc_state().get("mode") == "manual", 5), "ВАРМ не в ручном"
        th.join(15)
        assert "r" in slow_res, "прерванный запрос не вернулся"
        st, resp = slow_res["r"][0]
        assert resp.get("error") or st != 200, f"прерванный запрос вернул успех: {st} {resp}"
        assert E.wait_until(lambda: E.pc_state().get("face") == "tx", 5), "лицо ВАРМ не ручное tx"
        print("5) занятость → диалог → «Прервать всё» OK")

        # --- в ручном авто-API закрыт, ручная передача снова доступна ---
        st, resp = call(LAP, url + "/echo")
        assert st == 409 and resp.get("error"), f"авто-API в ручном режиме: {st} {resp}"
        st, resp = call(PC, url + "/echo")
        assert st == 409 and resp.get("error"), f"авто-API ВАРМ в ручном: {st} {resp}"
        print("6) ручной режим: авто-API закрыт (409) — OK")

        print("E2E AUTO PASS")
        return 0
    except BaseException:
        E.dump_logs(tmp / "pc.log", tmp / "laptop.log")
        raise
    finally:
        srv.shutdown()
        for fh in E._log_files:
            try:
                fh.close()
            except Exception:
                pass
        try:
            if backup:
                E.put_json(PC + "/api/settings", backup, timeout=5)
        except Exception:
            pass
        if chrome is not None:
            E.kill_chrome(chrome, profile)
        if E.cdp is not None:
            try:
                E.cdp.close()
            except Exception:
                pass
        E.stop(pc)
        E.stop(lap)
        __import__("shutil").rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())

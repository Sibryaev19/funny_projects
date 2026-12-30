"""Сторона ноутбука моста: клавиатурный передатчик + экранный приёмник.

Один FastAPI и одна страница. Передачи только последовательные (решение
пользователя): перед стартом клавиатурной передачи экранный приёмник
становится на паузу (его клики/ввод не мешают набору), после конца
передачи — продолжается. Приёмник экрана после запуска ждёт передачи
непрерывно (автостарт), чтобы мост работал сам после однократной настройки.

Координация (минимум): галочка kbd_tx.auto_send_after_receive — когда
экранный приём закончился и очередь отправки непуста, передача клавиатурой
начинается сама; её заголовок переключает страницу ПК в лицо приёма.
"""

from __future__ import annotations

import asyncio
import base64
import io
import os
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from protocol import auto_http, auto_proto, fsapi
from protocol import settings as S
from protocol import vision_widgets
from protocol.auto_hub import AutoHub
from protocol.envconfig import load_env
from win import window

from . import screen_rx
from .kbd_tx import Sender
from .screen_rx import ReceiverCore as ScreenReceiver

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"
SHARED_DIR = ROOT / "shared_web"

DEFAULT_PORT = 8801
DEFAULT_TITLE = "FunnyPipe"
ORCHESTRATOR_PERIOD_S = 0.5


def laptop_port() -> int:
    try:
        p = int(load_env().get("ARM_PORT", ""))
        if 1 <= p <= 65535:
            return p
    except ValueError:
        pass
    return DEFAULT_PORT


def resolve_dir(path: str | None, default: str = "received_arm") -> Path:
    s = (path or "").strip() or default
    p = Path(str(s).strip().strip('"')).expanduser()
    if not p.is_absolute():
        p = ROOT / p
    return p


def common_title() -> str:
    return (S.load_settings()["common"].get("target_window_title") or "").strip()


def screen_rx_defaults() -> dict:
    """Дефолты экранного приёмника из settings.yaml (окно-цель — общая)."""
    s = S.load_settings()
    rx = s["screen_rx"]
    title = common_title() or DEFAULT_TITLE
    return {
        "window_title": title,
        "scan_fps": float(rx.get("scan_fps", 5.0)),
        "action_timeout_ms": int(rx.get("action_timeout_ms", 2000)),
        "click_gap_ms": int(rx.get("click_gap_ms", 5)),
        "post_action_delay_ms": int(rx.get("post_action_delay_ms", 0)),
        "poll_interval_ms": int(rx.get("poll_interval_ms", 0)),
        "destination": str(resolve_dir(rx.get("out_dir", ""))),
    }


def collect_files(paths: list[str]) -> list[tuple[str, bytes]]:
    """Пути на диске -> [(относительный путь в архиве, байты)] для манифеста."""
    files: list[tuple[str, bytes]] = []
    for p in paths or []:
        path = Path(str(p)).expanduser()
        if not path.exists():
            raise FileNotFoundError(f"путь не найден: {p}")
        if path.is_file():
            files.append((path.name, path.read_bytes()))
        elif path.is_dir():
            for f in sorted(path.rglob("*")):
                if f.is_file():
                    rel = (path.name / f.relative_to(path)).as_posix()
                    files.append((rel, f.read_bytes()))
        else:
            raise ValueError(f"не файл и не папка: {p}")
    if not files:
        raise ValueError("нет файлов для передачи")
    return files


app = FastAPI(title="FunnyPipe bridge — АРМ")
rx = ScreenReceiver(defaults=screen_rx_defaults())
sender = Sender()

# --- очередь отправки и оркестратор последовательных передач ---
_queue: list[str] = []
_queue_lock = threading.Lock()
_orch_lock = threading.Lock()
_orch_note = ""
_rx_manual_stop = False          # пользователь остановил приём — автостарт молчит
_rx_prev_status = "idle"
_paused_rx_for_send = False


def _set_note(text: str) -> None:
    global _orch_note
    with _orch_lock:
        _orch_note = text


def get_queue() -> list[str]:
    with _queue_lock:
        return list(_queue)


def set_queue(paths) -> list[str]:
    global _queue
    with _queue_lock:
        _queue = [str(p) for p in (paths or []) if str(p).strip()]
        return list(_queue)


# ---------- авто-режим: ядро, мастер режима, координатор хода ----------

MODE = "manual"
_mode_lock = threading.RLock()
_pending_mode: str | None = None
_switching = False


def _auto_cfg() -> dict:
    return S.load_settings()["auto"]


_auto_cfg0 = _auto_cfg()
auto_hub = AutoHub(
    "arm",
    http_timeout_s=float(_auto_cfg0["http_timeout_s"]),
    batch_max_bytes=int(_auto_cfg0["batch_max_bytes"]),
)
rx.on_auto_batch = auto_hub.handle_incoming_batch


def _capture_face_info(title: str):
    """Снимок окна-цели + зрение виджетов; None — окно/снимок недоступны."""
    try:
        wins = window.find_window(title)
        if not wins:
            return None
        hwnd = wins[0][0]
        rect = window.client_rect_screen(hwnd)
        img = window.capture_client(hwnd, rect)
        if img is None:
            return None
        return vision_widgets.analyze(img)
    except Exception:
        return None


def _face_is_rx(title: str):
    info = _capture_face_info(title)
    if info is None:
        return None
    return info.get("bar_box") is not None and info.get("chip_box") is not None


class ArmAutoController:
    """Ход по очереди: АРМ шлёт клавиатурные пачки, пока ВАРМ показывает лицо
    приёма; по жёлтому чипу «turn» уступает ход (ctrl yield) и ждёт возврата лица."""

    def __init__(self, hub):
        self.hub = hub
        self.lock = threading.RLock()
        self.turn_state = "idle"        # idle | yielding | screen
        self.pending_items = None        # items, отданные sender.start_auto
        self.state_since = 0.0
        self._yield_sent_at = 0.0
        self._backoff_until = 0.0
        self._thread = None

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def reset(self):
        with self.lock:
            self.turn_state = "idle"
            self.pending_items = None
            self.state_since = 0.0
            self._backoff_until = 0.0

    def get_state(self) -> dict:
        with self.lock:
            return {
                "turn_state": self.turn_state,
                "pending_items": len(self.pending_items or []),
                "backoff": self._backoff_until > time.monotonic(),
            }

    def _loop(self):
        while True:
            time.sleep(0.08)
            try:
                self._tick()
            except Exception as e:
                auto_hub.stats["last_error"] = f"авто-координатор АРМ: {e}"

    def _tick(self):
        if MODE != "auto":
            with self.lock:
                if self.turn_state != "idle" or self.pending_items is not None:
                    self.reset()
            return
        if time.monotonic() < self._backoff_until:
            return
        with self.lock:
            items = self.pending_items
        if items is not None:
            if sender.is_busy():
                return
            with self.lock:
                self.pending_items = None
            if sender.get_state().get("status") != "done":
                auto_hub.fail_items(
                    items, sender.get_state().get("message") or "авто-передача не удалась")
                with self.lock:
                    self._backoff_until = time.monotonic() + 1.0
            return
        if sender.is_busy():
            return
        title = common_title()
        if not title:
            return
        rx_receiving = rx.get_state().get("phase") == screen_rx.PHASE_RECEIVING
        info = _capture_face_info(title)
        if info is None:
            return
        rx_face = info.get("bar_box") is not None and info.get("chip_box") is not None
        chip = info.get("screen_status")
        with self.lock:
            ts = self.turn_state
        if ts == "idle":
            if not rx_face:
                return
            if chip == "turn":
                ok, _msg = sender.send_control("yield", {}, title)
                if ok:
                    with self.lock:
                        self.turn_state = "yielding"
                        self.state_since = time.monotonic()
                        self._yield_sent_at = time.monotonic()
                return
            if self.hub.has_outgoing():
                batch = self.hub.take_batch()
                if not batch:
                    return
                try:
                    data = auto_proto.serialize_batch(batch)
                except Exception as e:
                    auto_hub.fail_items(batch, f"сериализация пачки: {e}")
                    return
                delay = float(S.load_settings()["kbd_tx"]["delay_s"])
                ok, _msg = sender.start_auto(data, title, delay)
                if not ok:
                    self.hub.requeue_front(batch)
                    with self.lock:
                        self._backoff_until = time.monotonic() + 0.5
                    return
                with self.lock:
                    self.pending_items = batch
            return
        if ts == "yielding":
            if not rx_face:
                with self.lock:
                    self.turn_state = "screen"
                    self.state_since = time.monotonic()
                return
            if chip != "turn":
                with self.lock:
                    self.turn_state = "idle"
                return
            now = time.monotonic()
            if now - self.state_since > 6.0:
                with self.lock:
                    self.turn_state = "idle"
                return
            if now - self._yield_sent_at >= 0.7:
                self._yield_sent_at = now
                sender.send_control("yield", {}, title)
            return
        if ts == "screen":
            if rx_face and not rx_receiving:
                with self.lock:
                    self.turn_state = "idle"
            return


auto_ctrl = ArmAutoController(auto_hub)
auto_ctrl.start()


def _busy_reasons() -> list[str]:
    reasons = []
    if sender.is_busy():
        reasons.append("идёт клавиатурная передача")
    try:
        if rx.get_state().get("phase") == screen_rx.PHASE_RECEIVING:
            reasons.append("идёт экранный приём")
    except Exception:
        pass
    if auto_hub.is_busy():
        reasons.append("есть незавершённые авто-запросы или очередь")
    if auto_ctrl.turn_state != "idle" or auto_ctrl.pending_items is not None:
        reasons.append("авто-ход в процессе")
    return reasons


def _abort_everything() -> None:
    """«Прервать всё» перед переключением режима."""
    global _paused_rx_for_send, _rx_manual_stop
    auto_hub.abort_all("Прервано переключением режима")
    auto_ctrl.reset()
    try:
        sender.stop()
    except Exception:
        pass
    deadline = time.monotonic() + 2.0
    while sender.is_busy() and time.monotonic() < deadline:
        time.sleep(0.02)
    try:
        if rx.is_busy():
            rx.stop()
    except Exception:
        pass
    _paused_rx_for_send = False
    _rx_manual_stop = False


def perform_switch(new_mode: str) -> tuple[bool, str]:
    """Переключить режим: команда ВАРМ по клавиатурному каналу + подтверждение
    сменой лица (виджеты приёма появились/исчезли)."""
    global MODE, _pending_mode, _switching
    with _mode_lock:
        if new_mode == MODE:
            _pending_mode = None
            return True, ""
        if _switching:
            return False, "Переключение уже идёт"
        title = common_title()
        if not title:
            return False, "Укажите окно-цель (часть заголовка окна моста на ПК)"
        _switching = True
        try:
            want_rx = new_mode == "auto"
            ok_face = False
            deadline = time.monotonic() + 7.0
            while time.monotonic() < deadline:
                sender.send_control("set_mode", {"mode": new_mode}, title, delay=0.001)
                t_end = time.monotonic() + 0.8
                while time.monotonic() < t_end:
                    face = _face_is_rx(title)
                    if face is not None and face == want_rx:
                        ok_face = True
                        break
                    time.sleep(0.05)
                if ok_face:
                    break
                time.sleep(0.05)
            if not ok_face:
                return False, "ВАРМ не подтвердил переключение режима (лицо не сменилось)"
            if new_mode == "auto":
                auto_ctrl.reset()
                if rx.get_state().get("paused"):
                    rx.resume()
            else:
                auto_ctrl.reset()
                auto_hub.abort_all("Режим переключён на ручной")
            MODE = new_mode
            _pending_mode = None
            return True, ""
        finally:
            _switching = False


def _wait_and_switch(mode: str) -> None:
    global _pending_mode
    while _pending_mode == mode:
        time.sleep(0.1)
        if _pending_mode != mode:
            return
        if not _busy_reasons():
            break
    with _mode_lock:
        if _pending_mode != mode:
            return
        ok, msg = perform_switch(mode)
        if not ok:
            _set_note(f"Переключение режима: {msg}")
            _pending_mode = None


def combined_state() -> dict:
    return {
        "side": "laptop",
        "mode": MODE,
        "pending_mode": _pending_mode,
        "switching": _switching,
        "send": sender.get_state(),
        "receive": receive_state(),
        "queue": get_queue(),
        "note": _orch_note,
        "title": common_title(),
        "auto_send_after_receive": bool(S.load_settings()["kbd_tx"]["auto_send_after_receive"]),
        "auto": {"hub": auto_hub.get_state(), "ctrl": auto_ctrl.get_state()},
    }


# ---------- клавиатурная передача ----------

def receive_state() -> dict:
    """Состояние приёмника; во время набора он «на паузе», даже если
    в момент старта передачи уже был остановлен (пауза нечего ставить)."""
    state = rx.get_state()
    if _paused_rx_for_send:
        state["paused"] = True
    return state

def start_send() -> tuple[bool, str]:
    global _paused_rx_for_send
    if sender.is_busy():
        return False, "Идёт другая передача"
    queue = get_queue()
    if not queue:
        return False, "Очередь пуста"
    title = common_title()
    if not title:
        return False, "Укажите окно-цель (часть заголовка окна моста на ПК)"
    delay = float(S.load_settings()["kbd_tx"]["delay_s"])
    try:
        files = collect_files(queue)
    except (ValueError, FileNotFoundError, OSError) as e:
        return False, str(e)
    # последовательность: экранный приёмник молчит, пока идёт набор
    # (ставим флаг всегда: если приёмник не запущен — просто не даём
    # оркестратору поднять его до конца набора)
    if rx.is_busy():
        rx.pause()
    _paused_rx_for_send = True
    ok, msg = sender.start(files, title, delay)
    if not ok:
        if _paused_rx_for_send:
            rx.resume()
            _paused_rx_for_send = False
        return False, msg
    _set_note("")
    return True, "ok"


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/state")
def api_state() -> dict:
    return combined_state()


@app.post("/api/queue")
def api_queue(payload: dict) -> dict:
    paths = payload.get("paths") if isinstance(payload, dict) else None
    if not isinstance(paths, list):
        raise HTTPException(400, "paths: список путей")
    set_queue(paths)
    return combined_state()


@app.post("/api/send")
def api_send() -> dict:
    if MODE == "auto":
        return JSONResponse(
            {"ok": False, "message": "авторежим: ручная передача недоступна", **combined_state()},
            status_code=409,
        )
    ok, msg = start_send()
    if not ok:
        return JSONResponse({"ok": False, "message": msg, **combined_state()}, status_code=409)
    return {"ok": True, **combined_state()}


@app.post("/api/pause")
def api_pause() -> dict:
    return sender.pause()


@app.post("/api/resume")
def api_resume() -> dict:
    return sender.resume()


@app.post("/api/stop")
def api_stop() -> dict:
    return sender.stop()


@app.post("/api/check")
def api_check(payload: dict) -> dict:
    title = ((payload or {}).get("window_title") or common_title() or DEFAULT_TITLE).strip()
    from win import window
    wins = window.find_window(title)
    if not wins:
        return {"ok": False, "message": f"Окно с заголовком «{title}» не найдено"}
    hwnd, wtitle, _ = wins[0]
    rect = window.client_rect_screen(hwnd)
    img = window.capture_client(hwnd, rect)
    if img is None:
        return {"ok": False, "message": "Не удалось получить кадр окна", "window": wtitle}
    info = vision_widgets.analyze(img)
    # лицо отдачи (простое): якоря ещё нет — цель клика ищем на картинке-кадре
    frame_fallback = None
    if not info["anchor"]:
        try:
            from protocol import vision_screen
            bbox = vision_screen.find_frame_bbox(vision_screen.magenta_mask(img))
            frame_fallback = list(bbox)
        except Exception:
            frame_fallback = None
    dbg = vision_widgets.draw_debug(img, info)
    buf = io.BytesIO()
    dbg.save(buf, format="PNG")
    preview = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    parts = []
    parts.append("якорь: " + ("найден" if info["anchor"] else "НЕТ (простое: цель клика — центр картинки)"))
    parts.append("бар: " + ("найден" if info["bar_box"] else "НЕТ"))
    parts.append("чип: " + ("найден" if info["chip_box"] else "НЕТ"))
    if info["progress"] is not None:
        parts.append(f"прогресс: {info['progress'] * 100:.1f}%")
    if info["screen_status"]:
        parts.append(f"статус: {info['screen_status']}")
    return {
        "ok": bool(info["anchor"]) or frame_fallback is not None,
        "window": wtitle,
        "size": [info["size"][0], info["size"][1]],
        "anchor": info["anchor"],
        "frame_bbox": frame_fallback,
        "bar_box": info["bar_box"],
        "chip_box": info["chip_box"],
        "progress": info["progress"],
        "screen_status": info["screen_status"],
        "preview": preview,
        "message": "; ".join(parts),
    }


# ---------- экранный приёмник ----------

@app.post("/api/receive/start")
def api_receive_start() -> dict:
    global _rx_manual_stop
    if MODE == "auto":
        return JSONResponse(
            {"ok": False, "message": "авторежим: ручной приём недоступен", **combined_state()},
            status_code=409,
        )
    if sender.is_busy():
        return JSONResponse(
            {"ok": False, "message": "Идёт передача клавиатурой — приём встанет в очередь сам",
             **combined_state()},
            status_code=409,
        )
    rx.defaults = screen_rx_defaults()
    ok, msg = rx.start(None)
    if not ok:
        return JSONResponse({"ok": False, "message": msg, **combined_state()}, status_code=409)
    _rx_manual_stop = False
    return {"ok": True, **combined_state()}


@app.post("/api/receive/stop")
def api_receive_stop() -> dict:
    global _rx_manual_stop
    res = rx.stop()
    _rx_manual_stop = True
    return {**combined_state(), "receive": res}


@app.post("/api/receive/resume")
def api_receive_resume() -> dict:
    if MODE == "auto":
        return JSONResponse(
            {"ok": False, "message": "авторежим: ручной приём недоступен", **combined_state()},
            status_code=409,
        )
    if sender.is_busy():
        return JSONResponse(
            {"ok": False, "message": "Сначала завершите передачу клавиатурой", **combined_state()},
            status_code=409,
        )
    return rx.resume()


@app.post("/api/receive/settings")
def api_receive_settings(payload: dict) -> dict:
    """Сохранить настройки приёма в settings.yaml (screen_rx + common)."""
    try:
        patch = {}
        if isinstance(payload, dict):
            if "receive" in payload:
                patch["screen_rx"] = payload["receive"]
            if "target_window_title" in payload:
                patch["common"] = {"target_window_title": payload["target_window_title"]}
        saved = S.save_settings(patch)
    except ValueError as e:
        return JSONResponse({"ok": False, "message": str(e)}, status_code=400)
    if not rx.is_busy():
        rx.defaults = screen_rx_defaults()
    return {"ok": True, "settings": saved}


# ---------- настройки ----------

@app.get("/api/settings")
def api_settings_get() -> dict:
    return S.load_settings()


@app.put("/api/settings")
def api_settings_put(patch: dict) -> dict:
    try:
        saved = S.save_settings(patch)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not rx.is_busy():
        rx.defaults = screen_rx_defaults()
    return saved


# ---------- режим (ручной/авто) и локальный API авто-режима ----------

@app.post("/api/mode")
def api_mode(payload: dict) -> dict:
    global _pending_mode
    mode = str((payload or {}).get("mode") or "").strip().lower()
    action = (payload or {}).get("action")
    action = str(action).strip().lower() if action else None
    if mode not in ("manual", "auto"):
        raise HTTPException(400, "mode: manual|auto")
    if mode == MODE:
        _pending_mode = None
        return {"ok": True, **combined_state()}
    reasons = _busy_reasons()
    if reasons and action is None:
        return JSONResponse(
            {"ok": False, "need_choice": True, "reasons": reasons, **combined_state()},
            status_code=409,
        )
    if action == "wait":
        if not reasons:
            ok, msg = perform_switch(mode)
            if not ok:
                return JSONResponse({"ok": False, "message": msg, **combined_state()},
                                    status_code=502)
            return {"ok": True, **combined_state()}
        _pending_mode = mode
        threading.Thread(target=_wait_and_switch, args=(mode,), daemon=True).start()
        return {"ok": True, "pending": True, **combined_state()}
    if action == "abort":
        _abort_everything()
        ok, msg = perform_switch(mode)
        if not ok:
            return JSONResponse({"ok": False, "message": msg, **combined_state()},
                                status_code=502)
        return {"ok": True, **combined_state()}
    if action is not None:
        raise HTTPException(400, "action: wait|abort")
    ok, msg = perform_switch(mode)
    if not ok:
        return JSONResponse({"ok": False, "message": msg, **combined_state()}, status_code=502)
    return {"ok": True, **combined_state()}


@app.get("/api/auto/state")
def api_auto_state() -> dict:
    return {
        "side": "laptop",
        "mode": MODE,
        "hub": auto_hub.get_state(),
        "ctrl": auto_ctrl.get_state(),
        "send": sender.get_state(),
        "receive": receive_state(),
    }


@app.post("/api/auto/call")
async def api_auto_call(payload: dict) -> dict:
    """Программа на АРМ вызывает программу на ВАРМ: JSON-конверт запроса."""
    if MODE != "auto":
        return JSONResponse({"error": "авторежим выключен"}, status_code=409)
    try:
        method, url, headers, body = auto_http.request_from_envelope(payload)
    except ValueError as e:
        raise HTTPException(400, str(e))
    fut = auto_hub.submit(method, url, headers, body)
    timeout = float(S.load_settings()["auto"]["client_timeout_s"])
    try:
        item = await asyncio.wait_for(asyncio.wrap_future(fut), timeout=timeout)
    except asyncio.TimeoutError:
        auto_hub.forget(getattr(fut, "rid", ""))
        return {"error": "таймаут ожидания ответа через мост"}
    except Exception as e:
        return {"error": str(e)}
    return auto_proto.item_to_envelope(item)


app.include_router(fsapi.router)
if SHARED_DIR.is_dir():
    app.mount("/shared", StaticFiles(directory=SHARED_DIR), name="shared")


# ---------- оркестратор: последовательность, автостарт, автопередача ----------

def _orchestrator():
    global _rx_prev_status, _paused_rx_for_send, _rx_manual_stop
    while True:
        try:
            time.sleep(ORCHESTRATOR_PERIOD_S)
            send_busy = sender.is_busy()
            rx_busy = rx.is_busy()

            # конец клавиатурной передачи: возвращаем приёмнику экран
            if _paused_rx_for_send and not send_busy:
                _paused_rx_for_send = False
                if rx.get_state().get("paused"):
                    rx.resume()

            state = rx.get_state()
            status = state.get("status", "idle")

            if MODE == "auto":
                # авто-режим: приём экрана работает постоянно (в т.ч. пока идёт
                # клавиатурная пачка — лицо просто без кадров), ручных автопередач нет
                if not rx_busy and not _rx_manual_stop:
                    rx.defaults = screen_rx_defaults()
                    ok, msg = rx.start(None)
                    if not ok:
                        _set_note(f"Автостарт приёма (авто): {msg}")
                _rx_prev_status = status
                continue

            # приём завершился: автопередача очереди (заголовок сам переключит ПК)
            if _rx_prev_status == "running" and status in ("done", "error") and not send_busy:
                if S.load_settings()["kbd_tx"]["auto_send_after_receive"] and get_queue():
                    ok, msg = start_send()
                    _set_note("Автопередача очереди после приёма" if ok else f"Автопередача не началась: {msg}")

            # автостарт ожидания приёма (после однократной настройки мост работает сам)
            if not rx_busy and not _rx_manual_stop and not sender.is_busy():
                rx.defaults = screen_rx_defaults()
                ok, msg = rx.start(None)
                if not ok:
                    _set_note(f"Автостарт приёма: {msg}")

            _rx_prev_status = status
        except Exception as e:  # оркестратор не должен падать
            try:
                _set_note(f"Оркестратор: {e}")
            except Exception:
                pass


threading.Thread(target=_orchestrator, daemon=True).start()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=laptop_port(), log_level="warning")

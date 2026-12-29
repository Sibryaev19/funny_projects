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

import base64
import io
import os
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from protocol import fsapi
from protocol import settings as S
from protocol import vision_widgets
from protocol.envconfig import load_env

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


def combined_state() -> dict:
    return {
        "side": "laptop",
        "send": sender.get_state(),
        "receive": receive_state(),
        "queue": get_queue(),
        "note": _orch_note,
        "title": common_title(),
        "auto_send_after_receive": bool(S.load_settings()["kbd_tx"]["auto_send_after_receive"]),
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

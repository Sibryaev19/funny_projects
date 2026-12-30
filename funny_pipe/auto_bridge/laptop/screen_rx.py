"""Экранный приёмник (сторона ноутбука): захват окна-цели, stop-and-wait.

Перенесён из img_translator_v2/receiver/core.py (лёгкий приёмник task-05).

Логика:
- ищем окно-цель по подстроке заголовка (как в 01-keyboard-transfer);
- захватываем клиентскую область окна (PrintWindow / ImageGrab);
- пустая/дефолтная картинка (preview) = «окно видно, передачи нет»;
- валидный кадр декодируем (протокол v3 + vision из img_translator);
- после кадра: клик по картинке = «дальше»; если пропущен более ранний
  кадр — вводим его номер (1-based) + Enter; передатчик показывает его;
- собрали все кадры → финальный клик (возврат к дефолтной картинке) →
  проверка zip → распаковка в папку приёма;
- Esc на ноутбуке (глобально) — пауза: без кликов, ввода и захватов, принятое
  сохраняется; продолжает кнопка «Продолжить» (resume()).
"""

from __future__ import annotations

import os
import threading
import time
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

from protocol import settings as S
from protocol import auto_proto
from protocol import vision_screen as vision
from protocol import vision_widgets

PROJECT_ROOT = Path(__file__).resolve().parent.parent

STATUS_IDLE = "idle"
STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_ERROR = "error"

PHASE_IDLE = "idle"
PHASE_NO_WINDOW = "no_window"
PHASE_WAITING = "waiting"
PHASE_RECEIVING = "receiving"
PHASE_DONE = "done"
PHASE_ERROR = "error"
PHASE_PAUSED = "paused"

DEFAULT_TITLE = "FunnyPipe"
DEFAULT_SCAN_FPS = 5.0
DEFAULT_TIMEOUT_MS = 2000
# темп приёма (0 — так быстро, как получается); границы — в settings.RX_RANGES
DEFAULT_CLICK_GAP_MS = 5       # пауза между нажатием и отпусканием кнопки мыши
DEFAULT_POST_DELAY_MS = 0      # пауза после клика/ввода до первой проверки кадра
DEFAULT_POLL_MS = 0            # пауза между проверками кадра

ESC_POLL_S = 0.02  # период опроса Esc сторожем паузы, с
PAUSE_MESSAGE = "Пауза (Esc): мышь и экран свободны — «Продолжить», чтобы идти дальше"
MAX_BAD_DECODES = 3  # подряд неудачных разборов одного кадра — дальше внешний цикл


# ---------- настройки из settings.yaml ----------

def resolve_dir(path: str | None, default: str = "received_arm") -> Path:
    s = (path or "").strip() or default
    p = Path(os.path.expanduser(s))
    if not p.is_absolute():
        p = PROJECT_ROOT / p
    return p


def load_defaults() -> dict:
    s = S.load_settings()
    rx = s["screen_rx"]
    title = (s["common"].get("target_window_title") or "").strip() or DEFAULT_TITLE
    return {
        "window_title": title,
        "scan_fps": float(rx.get("scan_fps", DEFAULT_SCAN_FPS)),
        "action_timeout_ms": int(rx.get("action_timeout_ms", DEFAULT_TIMEOUT_MS)),
        "click_gap_ms": int(rx.get("click_gap_ms", DEFAULT_CLICK_GAP_MS)),
        "post_action_delay_ms": int(rx.get("post_action_delay_ms", DEFAULT_POST_DELAY_MS)),
        "poll_interval_ms": int(rx.get("poll_interval_ms", DEFAULT_POLL_MS)),
        "destination": str(resolve_dir(rx.get("out_dir", ""))),
    }


def parse_settings(payload: dict | None, defaults: dict | None = None) -> dict:
    """Проверить настройки, пришедшие из UI; значения по умолчанию — settings.yaml."""
    base = {
        "action_timeout_ms": DEFAULT_TIMEOUT_MS,
        "click_gap_ms": DEFAULT_CLICK_GAP_MS,
        "post_action_delay_ms": DEFAULT_POST_DELAY_MS,
        "poll_interval_ms": DEFAULT_POLL_MS,
    }
    base.update(defaults or load_defaults())
    p = payload if isinstance(payload, dict) else {}
    title = str(p.get("window_title", base["window_title"]) or "").strip()
    if not title:
        raise ValueError("укажите окно-цель (часть заголовка окна)")
    try:
        scan_fps = float(p.get("scan_fps", base["scan_fps"]))
    except (TypeError, ValueError):
        raise ValueError("частота сканирований должна быть числом")
    if not 0.5 <= scan_fps <= 60:
        raise ValueError("частота сканирований: от 0.5 до 60 раз/с")
    out = {
        "window_title": title,
        "scan_fps": scan_fps,
        "destination": "",
    }
    for key, (lo, hi, label) in S.RX_RANGES.items():
        try:
            v = int(float(p.get(key, base[key])))
        except (TypeError, ValueError):
            raise ValueError(f"{label} должна быть числом (мс)")
        if not lo <= v <= hi:
            raise ValueError(f"{label}: от {lo} до {hi} мс")
        out[key] = v
    dest_raw = p.get("destination", base["destination"])
    if not isinstance(dest_raw, str) or not dest_raw.strip():
        raise ValueError("укажите папку приёма")
    out["destination"] = str(resolve_dir(dest_raw))
    return out


# ---------- лёгкая обёртка над Win32 (подменяется в тестах) ----------

class WinIO:
    def __init__(self):
        from win import window as w

        self._w = w

    def find_window(self, title: str):
        return self._w.find_window(title)

    def client_rect(self, hwnd):
        return self._w.client_rect_screen(hwnd)

    def capture(self, hwnd, rect):
        return self._w.capture_client(hwnd, rect)

    def click(self, x: int, y: int, gap: float = 0.0):
        self._w.click_at(x, y, gap)

    def type_line(self, text: str):
        self._w.type_line(text)

    def is_point_on_window(self, hwnd, x: int, y: int) -> bool:
        return self._w.is_point_on_window(hwnd, x, y)

    def activate(self, hwnd):
        self._w.activate_window(hwnd)

    def escape_down(self) -> bool:
        return self._w.escape_down()


# ---------- анализ снимка ----------

@dataclass
class Analysis:
    kind: str                 # frame | peek | idle | bad | none
    bbox: tuple | None = None
    meta: dict | None = None
    payload: bytes | None = None
    error: str = ""
    img: object = None        # снимок, из которого получен кадр


def _rgb_array(img) -> np.ndarray:
    if isinstance(img, np.ndarray):
        return img
    return np.asarray(img.convert("RGB"))


def looks_like_rx_face(img) -> bool:
    """Лицо приёма ВАРМ (авто/клавиатура): виджеты бар+чип и белый якорь.

    Дешёвая проверка до полного разбора кадра: на лице приёма большой
    магента-якорь иначе заставляет ScreenAnalyzer перебирать сетки (дорого).
    Белый интерьер рамки отличает якорь от настоящего кадра (там палитра).
    """
    arr = _rgb_array(img)
    info = vision_widgets.analyze(arr)
    if info.get("bar_box") is None or info.get("chip_box") is None:
        return False
    try:
        bbox = vision.find_frame_bbox(vision.magenta_mask(arr))
    except Exception:
        return False
    x0, y0, w, h = bbox
    if w < 40 or h < 30:
        return False
    m = max(2, int(min(w, h) * 0.1))
    sub = arr[y0 + m:y0 + h - m, x0 + m:x0 + w - m]
    if sub.size == 0:
        return False
    white = (sub[..., 0] >= 225) & (sub[..., 1] >= 225) & (sub[..., 2] >= 225)
    return float(white.mean()) >= 0.8


def is_idle_preview(arr: np.ndarray, bbox: tuple[int, int, int, int]) -> bool:
    """Дефолтная цветная картинка передатчика?

    Признак — ровная голубая зона заголовка `#cde` (204,221,238) внутри
    рамки: в настоящем кадре заголовок чёрно-белый, такой голубизны нет
    ни в одной палитре.
    """
    x0, y0, w, h = bbox
    sub = arr[y0:y0 + h, x0:x0 + w].astype(np.int16)
    if sub.size == 0:
        return False
    r, g, b = sub[..., 0], sub[..., 1], sub[..., 2]
    match = (
        (r >= 180) & (r <= 228)
        & (g >= 196) & (g <= 246)
        & (b >= 214) & (b <= 255)
        & ((b - r) >= 15) & ((g - r) >= 4)
    )
    count = int(match.sum())
    threshold = max(50, int(sub.shape[0] * sub.shape[1] * 0.001))
    return count >= threshold


class ScreenAnalyzer:
    """Снимок окна -> кадр / дефолтная картинка / не распознано.

    Три уровня цены: peek() — только заголовок по известной геометрии (номер
    кадра), decode() — полный разбор по известной геометрии, analyze() —
    полный поиск рамки и сетки.
    """

    def __init__(self):
        self.geom: vision.FrameGeom | None = None  # геометрия последнего прочитанного кадра
        self.palette_cache: list | None = None

    def peek(self, img) -> Analysis | None:
        """Дешёвый детектор: номер кадра по заголовку на известной геометрии.

        None — нужен полный поиск (геометрии ещё нет, дефолтная картинка,
        окно сдвинулось, кадр ещё не дорисовался). Кадр не разбирается.
        """
        if self.geom is None:
            return None
        header = self.geom.header(_rgb_array(img))
        if header is None:
            return None
        return Analysis(kind="peek", bbox=self.geom.bbox, meta=header)

    def decode(self, img) -> Analysis:
        """Полный разбор кадра по известной геометрии (после peek).

        Не вышло (кадр сдвинулся, исказился) — полный поиск, как в analyze().
        """
        arr = _rgb_array(img)
        if self.geom is not None:
            try:
                return self._read(arr, geom=self.geom)
            except (vision.VisionError, ValueError):
                self.geom = None
        return self.analyze(arr)

    def analyze(self, img) -> Analysis:
        arr = _rgb_array(img)
        mask = vision.magenta_mask(arr)
        try:
            bbox = vision.find_frame_bbox(mask)
        except vision.VisionError as e:
            return Analysis(kind="none", error=str(e))

        if is_idle_preview(arr, bbox):
            return Analysis(kind="idle", bbox=bbox)

        try:
            return self._read(arr, mask=mask, bbox=bbox)
        except (vision.VisionError, ValueError) as e:
            if self.geom is not None:
                self.geom = None  # конфиг сбился (масштаб/сдвиг) — ищем заново
                try:
                    return self._read(arr)
                except (vision.VisionError, ValueError) as e2:
                    e = e2
            # после неудачи с фиксированной сеткой пробуем превью ещё раз
            if is_idle_preview(arr, bbox):
                return Analysis(kind="idle", bbox=bbox)
            return Analysis(kind="bad", bbox=bbox, error=str(e))

    def _read(self, arr: np.ndarray, geom=None, mask=None, bbox=None) -> Analysis:
        meta = vision.read_frame(
            arr, None, None, None, palette_override=self.palette_cache,
            mask=mask, geom=geom, as_list=False,
        )
        if meta["payload"] is None:
            raise vision.VisionError("CRC payload не сошёлся")
        self.geom = meta["config"]["geom"]  # следующие кадры читаются по ней
        if meta.get("calibrated_palette"):
            self.palette_cache = meta["calibrated_palette"]
        return Analysis(kind="frame", bbox=self.geom.bbox, meta=meta,
                        payload=meta["payload"], img=arr)


# ---------- распаковка ----------

def unpack_zip(data: bytes, dest: Path) -> tuple[Path, list[str]]:
    """Проверяет zip и распаковывает в dest/transfer_<дата-время>/."""
    try:
        zf = zipfile.ZipFile(__import__("io").BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ValueError(f"собранные данные ({len(data)} байт) не являются валидным zip: {e}") from e
    bad = zf.testzip()
    if bad is not None:
        raise ValueError(f"архив повреждён (CRC не сошёлся в {bad})")
    dest.mkdir(parents=True, exist_ok=True)
    base = f"transfer_{datetime.now():%Y%m%d-%H%M%S}"
    out = dest / base
    n = 1
    while out.exists():
        out = dest / f"{base}_{n}"
        n += 1
    out.mkdir(parents=True)
    zf.extractall(out)
    files = sorted(
        p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()
    )
    return out, files


# ---------- ядро ----------

class ReceiverCore:
    def __init__(self, io=None, defaults: dict | None = None):
        self.lock = threading.RLock()
        self._io = io or WinIO()
        self.defaults = dict(defaults or load_defaults())
        self.settings = dict(self.defaults)
        self._thread: threading.Thread | None = None
        self._esc_thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._pause = threading.Event()
        self._timeout_s = DEFAULT_TIMEOUT_MS / 1000.0
        self._click_gap_s = DEFAULT_CLICK_GAP_MS / 1000.0
        self._post_delay_s = DEFAULT_POST_DELAY_MS / 1000.0
        self._poll_s = DEFAULT_POLL_MS / 1000.0
        self._phase_before_pause = PHASE_WAITING
        self.on_auto_batch = None      # callable(items: list[dict]) — авто-режим
        self.auto_batches = 0
        self._reset_idle()

    def _reset_idle(self):
        self.status = STATUS_IDLE
        self.phase = PHASE_IDLE
        self.message = "Готов к приёму"
        self.window = ""
        self.received = 0
        self.total = 0
        self.received_bytes = 0
        self.current_frame = 0
        self.result_dir = ""
        self.files = []
        self.number_requests = 0
        self.destination = self.settings.get("destination", self.defaults["destination"])

    def get_state(self) -> dict:
        with self.lock:
            return {
                "status": self.status,
                "phase": self.phase,
                "message": self.message,
                "window": self.window,
                "received": self.received,
                "total": self.total,
                "received_bytes": self.received_bytes,
                "current_frame": self.current_frame,
                "destination": self.settings.get("destination", self.destination),
                "result_dir": self.result_dir,
                "files": list(self.files),
                "number_requests": self.number_requests,
                "auto_batches": self.auto_batches,
                "paused": self._pause.is_set(),
                "settings": {
                    "window_title": self.settings.get("window_title", ""),
                    "scan_fps": self.settings.get("scan_fps", DEFAULT_SCAN_FPS),
                    "action_timeout_ms": self.settings.get("action_timeout_ms", DEFAULT_TIMEOUT_MS),
                    "click_gap_ms": self.settings.get("click_gap_ms", DEFAULT_CLICK_GAP_MS),
                    "post_action_delay_ms": self.settings.get("post_action_delay_ms", DEFAULT_POST_DELAY_MS),
                    "poll_interval_ms": self.settings.get("poll_interval_ms", DEFAULT_POLL_MS),
                    "destination": self.settings.get("destination", ""),
                },
            }

    def _set(self, **kw):
        with self.lock:
            for k, v in kw.items():
                setattr(self, k, v)

    def is_busy(self) -> bool:
        t = self._thread
        return t is not None and t.is_alive()

    def start(self, payload: dict | None = None) -> tuple[bool, str]:
        with self.lock:
            if self.is_busy():
                return False, "Приём уже идёт"
            try:
                settings = parse_settings(payload, self.defaults)
            except ValueError as e:
                return False, str(e)
            self._stop = threading.Event()
            self._pause = threading.Event()
            self.settings = settings
            self._reset_idle()
            self.status = STATUS_RUNNING
            self.phase = PHASE_NO_WINDOW
            self.message = "Запуск…"
            self._thread = threading.Thread(
                target=self._run, args=(settings,), daemon=True
            )
            self._esc_thread = threading.Thread(target=self._esc_watch, daemon=True)
            self._thread.start()
            self._esc_thread.start()
        return True, "ok"

    def stop(self) -> dict:
        self._stop.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=3.0)
        e = self._esc_thread
        if e is not None and e.is_alive():
            e.join(timeout=1.0)
        with self.lock:
            self._pause.clear()
            if self.status == STATUS_RUNNING:
                self.status = STATUS_IDLE
                self.phase = PHASE_IDLE
                self.message = "Остановлено"
        return self.get_state()

    # ---------- пауза (Esc) ----------

    def pause(self) -> dict:
        """Пауза: без кликов, ввода и захватов экрана; принятое сохраняется."""
        with self.lock:
            if self.status != STATUS_RUNNING or self._pause.is_set():
                return self.get_state()
            self._phase_before_pause = self.phase
            self._pause.set()
            self.phase = PHASE_PAUSED
            self.message = PAUSE_MESSAGE
        return self.get_state()

    def resume(self) -> dict:
        with self.lock:
            was_paused = self._pause.is_set()
            self._pause.clear()
            if was_paused and self.status == STATUS_RUNNING:
                self.phase = self._phase_before_pause
                self.message = "Продолжаю приём…"
        return self.get_state()

    def _gate(self) -> bool:
        """Ворота паузы: пока стоит пауза — ждём, ничего не трогая.

        Возвращает True, если пока ждали, запросили остановку. Ставится перед
        каждым кликом/вводом и во всех ожиданиях.
        """
        if not self._pause.is_set():
            return False
        self._set(status=STATUS_RUNNING, phase=PHASE_PAUSED, message=PAUSE_MESSAGE)
        while self._pause.is_set() and not self._stop.is_set():
            self._stop.wait(0.05)
        return self._stop.is_set()

    def _esc_watch(self):
        """Сторож: фронт нажатия Esc (не удержание) ставит приём на паузу."""
        escape_down = getattr(self._io, "escape_down", None)
        if escape_down is None:
            return
        was_down = False
        while not self._stop.wait(ESC_POLL_S):
            try:
                down = bool(escape_down())
            except Exception:
                down = False
            if down and not was_down:
                self.pause()
            was_down = down

    def _type_number(self, num: int) -> bool:
        """Ввод номера кадра (1-based) + Enter. False — запрошена остановка."""
        if self._gate():
            return False
        self._io.type_line(str(num))
        with self.lock:
            self.number_requests += 1
        return True

    # ---------- действия ----------

    def _click_picture(self, hwnd, rect, bbox) -> tuple[bool, str]:
        if self._gate():
            return False, "Остановлено"
        x0, y0, bw, bh = bbox
        sx = rect[0] + x0 + bw // 2
        sy = rect[1] + y0 + bh // 2
        if not self._io.is_point_on_window(hwnd, sx, sy):
            self._io.activate(hwnd)
            if not self._io.is_point_on_window(hwnd, sx, sy):
                return False, "Окно-цель перекрыто другим окном — откройте его поверх"
        self._io.click(sx, sy, self._click_gap_s)
        return True, ""

    def _wait_new(self, analyzer: ScreenAnalyzer, hwnd, rect, from_idx: int,
                  want_idx: int | None, timeout: float,
                  ignore_idle: bool = False) -> tuple[str, object, int]:
        """После действия (клик, ввод номера) ждёт кадр с новым номером.

        Опрос плотный: снимок + дешёвая проверка заголовка, полный разбор —
        только если заголовок не наш. Снимок с новым кадром возвращается и
        разбирается один раз, а не выбрасывается.
        Возвращает (changed | idle | timeout | stop, снимок, номер кадра).
        """
        if self._post_delay_s > 0:
            if self._gate():
                return "stop", None, from_idx
            if self._stop.wait(self._post_delay_s):
                return "stop", None, from_idx
        deadline = time.time() + timeout
        while time.time() < deadline and not self._stop.is_set():
            if self._pause.is_set():
                if self._gate():
                    return "stop", None, from_idx
                deadline = time.time() + timeout  # после паузы ждём смены заново
            img = self._io.capture(hwnd, rect)
            if img is not None:
                res = analyzer.peek(img)
                if res is None:  # не наш заголовок: превью, сдвиг или кадр ещё не готов
                    res = analyzer.analyze(img)
                if res.kind in ("peek", "frame"):
                    idx = int(res.meta["index"])
                    if want_idx is not None:
                        if idx == want_idx:
                            return "changed", img, idx
                    elif idx != from_idx:
                        return "changed", img, idx
                elif res.kind == "idle" and not ignore_idle:
                    return "idle", img, -1
            if self._poll_s > 0 and self._stop.wait(self._poll_s):
                break
        return "stop" if self._stop.is_set() else "timeout", None, from_idx

    def _request(self, analyzer: ScreenAnalyzer, hwnd, rect, idx: int, timeout: float):
        """Вернуть кадр номером (1-based) + Enter и дождаться его."""
        if not self._type_number(idx + 1):
            return "stop", None, idx
        self._set(message=f"Запрашиваю кадр {idx + 1} (ввод {idx + 1} + Enter)…")
        return self._wait_new(analyzer, hwnd, rect, idx, idx, timeout, ignore_idle=True)

    def _finish(self, hwnd, rect, bbox, parts: dict, total: int,
                destination: Path, clicked: bool) -> str:
        """Все кадры собраны: финальный клик (если ещё не сделан), проверка zip, распаковка."""
        if not clicked:
            ok, err = self._click_picture(hwnd, rect, bbox)
            if not ok:
                self._set(message=f"Готово, но финальный клик не отправлен: {err}")
        data = b"".join(parts[i] for i in range(total))
        if data.startswith(auto_proto.MAGIC):
            # авто-режим: не zip, а пачка запросов/ответов — отдаём ядру
            try:
                items = auto_proto.parse_batch(data)
            except Exception as e:
                self._set(status=STATUS_RUNNING, phase=PHASE_WAITING,
                          received=0, total=0, received_bytes=0, current_frame=0,
                          result_dir="", files=[],
                          message=f"Ошибка авто-пакета: {e}")
                return "auto_finished"
            self.auto_batches += 1
            self._set(status=STATUS_RUNNING, phase=PHASE_WAITING,
                      received=0, total=0, received_bytes=0, current_frame=0,
                      result_dir="", files=[],
                      message=f"Авто-пакет принят: {len(items)} элем.")
            cb = self.on_auto_batch
            if cb is not None:
                try:
                    cb(items)
                except Exception as e:
                    self._set(status=STATUS_RUNNING, phase=PHASE_WAITING,
                              message=f"Ошибка обработки авто-пакета: {e}")
            return "auto_finished"
        try:
            folder, files = unpack_zip(data, destination)
        except Exception as e:
            self._set(status=STATUS_ERROR, phase=PHASE_ERROR, message=f"Ошибка: {e}")
            return "finished"
        self._set(
            status=STATUS_DONE, phase=PHASE_DONE,
            received=len(parts), total=total,
            received_bytes=len(data),
            result_dir=str(folder), files=files,
            message=f"Готово: {len(files)} файл(ов) → {folder}",
        )
        return "finished"

    def _receive(self, analyzer: ScreenAnalyzer, hwnd, wtitle, rect,
                 res: Analysis, parts: dict, known_total: int | None,
                 destination: Path, focused: bool) -> tuple[str, int | None, bool]:
        """Ведёт приём от уже увиденного кадра до конца передачи.

        На каждый кадр — один снимок и один разбор; после клика «дальше»
        новый кадр проверяется дешёвым детектором (только номер).

        Возвращает (исход, всего кадров, окно в фокусе). Исходы:
        finished — собрано и распаковано (или ошибка распаковки);
        stop — остановка; idle — страница ушла на дефолтную картинку
        (передача прервана); retry — действие не сработало (нет смены кадра,
        окно перекрыто, кадр не разбирается) — внешний цикл повторит.
        """
        timeout = self._timeout_s
        total = int(res.meta["total"])
        if known_total is not None and total != known_total:
            parts.clear()  # другая передача — начинаем заново
        idx = int(res.meta["index"])
        parts.setdefault(idx, res.payload)
        decoded = set(parts)  # разобранные кадры (включая собранные раньше)
        img, bbox = res.img, res.bbox
        pipeline = True   # клик «дальше» до разбора (конвейер)
        clicked = False   # клик по кадру idx уже сделан — осталось дождаться смены
        bad = 0           # неудачных разборов подряд
        while True:
            if self._gate():
                return "stop", total, focused
            if idx not in decoded:
                # свежий снимок с новым номером (проверен дешёвым детектором) — полный разбор
                bbox_now = analyzer.geom.bbox if analyzer.geom is not None else bbox
                need_next = idx == min(i for i in range(total) if i not in parts) \
                    and (idx + 1) not in parts
                if pipeline and need_next:
                    # конвейер: следующий кадр тоже понадобится (или это последний —
                    # клик финальный), кликаем сразу; разбор идёт, пока страница
                    # меняет картинку
                    ok, err = self._click_picture(hwnd, rect, bbox_now)
                    if not ok:
                        self._set(message=err)
                        return "retry", total, focused
                    clicked = True
                res2 = analyzer.decode(img)
                if res2.kind == "frame" and int(res2.meta["index"]) == idx:
                    parts[idx] = res2.payload
                    decoded.add(idx)
                    bbox = res2.bbox
                    bad = 0
                    self._set(
                        status=STATUS_RUNNING, phase=PHASE_RECEIVING, window=wtitle,
                        received=len(parts), total=total,
                        received_bytes=sum(len(p) for p in parts.values()),
                        current_frame=idx + 1,
                        message=f"Кадр {idx + 1} / {total} получен",
                    )
                    continue
                # разбор не удался
                bad += 1
                if clicked:
                    # кадр уже перелистнули: вернуть его номером; до конца
                    # передачи — без конвейера (разбор до клика)
                    pipeline = False
                    clicked = False
                    self._set(message=f"Кадр {idx + 1} / {total} не разобрался — запрашиваю заново…")
                    wres, img, idx = self._request(analyzer, hwnd, rect, idx, timeout)
                elif bad < MAX_BAD_DECODES:
                    # кадр ещё на экране: снимаем его ещё раз
                    wres, img, idx = self._wait_new(analyzer, hwnd, rect, idx, idx, timeout)
                else:
                    return "retry", total, focused
                if wres == "stop":
                    return "stop", total, focused
                if wres != "changed":
                    return "retry", total, focused
                continue

            # кадр idx разобран и лежит в parts
            if total and len(parts) >= total:
                outcome = self._finish(hwnd, rect, bbox, parts, total, destination, clicked)
                return outcome, total, focused

            m = min(i for i in range(total) if i not in parts)
            if m == idx + 1:
                if not clicked:
                    ok, err = self._click_picture(hwnd, rect, bbox)
                    if not ok:
                        self._set(message=err)
                        return "retry", total, focused
                    self._set(message=f"Кадр {idx + 1} / {total} — клик «дальше»…")
                clicked = False
                wres, img, idx = self._wait_new(analyzer, hwnd, rect, idx, None, timeout)
            else:
                # пропущен более ранний кадр: сначала убедимся, что окно в фокусе
                if not focused:
                    ok, err = self._click_picture(hwnd, rect, bbox)
                    if not ok:
                        self._set(message=err)
                        return "retry", total, False
                    focused = True
                wres, img, idx = self._request(analyzer, hwnd, rect, m, timeout)
                if wres == "changed":
                    self._set(message=f"Пропуск кадров: запрошен кадр {m + 1}…")
            if wres == "timeout":
                cur_msg = self.get_state()["message"]
                self._set(message=f"{cur_msg} (нет смены кадра — повтор)")
                return "retry", total, focused
            if wres == "stop":
                return "stop", total, focused
            if wres == "idle":
                return "idle", total, focused
            # changed: свежий снимок с новым номером — на разбор

    # ---------- основной цикл ----------

    def _run(self, settings: dict):
        title = settings["window_title"]
        period = 1.0 / max(0.5, float(settings["scan_fps"]))
        self._timeout_s = max(0.1, settings["action_timeout_ms"] / 1000.0)
        self._click_gap_s = settings["click_gap_ms"] / 1000.0
        self._post_delay_s = settings["post_action_delay_ms"] / 1000.0
        self._poll_s = settings["poll_interval_ms"] / 1000.0
        destination = Path(settings["destination"])

        analyzer = ScreenAnalyzer()
        parts: dict[int, bytes] = {}
        total: int | None = None
        activated = False
        last_note = ""

        try:
            while not self._stop.is_set():
                if self._gate():
                    break
                wins = self._io.find_window(title)
                if not wins:
                    activated = False
                    self._set(
                        status=STATUS_RUNNING, phase=PHASE_NO_WINDOW,
                        message=f"Окно с заголовком «{title}» не найдено — жду…",
                        window="",
                        received=len(parts), total=total or 0,
                        received_bytes=sum(len(p) for p in parts.values()),
                    )
                    if self._stop.wait(period):
                        break
                    continue

                hwnd, wtitle, _area = wins[0]
                try:
                    rect = self._io.client_rect(hwnd)
                except Exception as e:
                    activated = False
                    self._set(phase=PHASE_NO_WINDOW, message=f"Окно найдено, но его область недоступна: {e}", window=wtitle)
                    if self._stop.wait(period):
                        break
                    continue

                img = self._io.capture(hwnd, rect)
                if img is None:
                    activated = False
                    self._set(
                        status=STATUS_RUNNING, phase=PHASE_WAITING,
                        message="Окно найдено, но снимок не получен (свёрнуто/скрыто?) — жду…",
                        window=wtitle,
                    )
                    if self._stop.wait(period):
                        break
                    continue

                # лицо приёма ВАРМ (большой якорь + бар/чип) — это не кадры:
                # дешёвая проверка, чтобы не гонять полный разбор «рамки-якоря»
                if looks_like_rx_face(img):
                    self._set(
                        status=STATUS_RUNNING, phase=PHASE_WAITING, window=wtitle,
                        current_frame=0,
                        message="Лицо приёма на ВАРМ — жду кадры…",
                    )
                    if self._stop.wait(min(period, 0.08)):
                        break
                    continue

                res = analyzer.analyze(img)

                # первый контакт с окном: дефолтную картинку кликаем для активации
                # (клик по кадру обрабатывается ниже — сначала декодируем сам кадр)
                if not activated and res.kind == "idle" and res.bbox is not None:
                    ok, err = self._click_picture(hwnd, rect, res.bbox)
                    if ok:
                        activated = True
                    else:
                        self._set(
                            status=STATUS_RUNNING, phase=PHASE_WAITING,
                            message=err, window=wtitle,
                        )
                    if self._stop.wait(0.12):
                        break
                    continue

                if res.kind == "frame":
                    # от увиденного кадра приём ведётся до конца без выхода
                    # наружу: на каждый кадр — один снимок и один разбор
                    outcome, total, activated = self._receive(
                        analyzer, hwnd, wtitle, rect, res, parts, total, destination, activated,
                    )
                    if outcome in ("finished", "stop"):
                        break
                    if outcome == "auto_finished":
                        parts.clear()
                        total = None
                    continue  # idle / retry / auto_finished: ещё раз посмотрим на экран

                if res.kind == "idle":
                    # дефолтная картинка: окно видно, передачи нет.
                    # Если кадры уже частично собраны — попробуем восстановить
                    # передачу номером (страница могла уйти в дефолт после
                    # последнего кадра, но сессия на передатчике жива).
                    if parts and total:
                        missing = [i for i in range(total) if i not in parts]
                        if missing:
                            num = missing[0] + 1
                            if not self._type_number(num):
                                break
                            self._set(message=f"Кадр пропал: пробую вернуть кадр {num} (ввод {num} + Enter)…")
                            wres, _img, _idx = self._wait_new(
                                analyzer, hwnd, rect, -1, missing[0],
                                min(self._timeout_s, 0.8), ignore_idle=True,
                            )
                            if wres == "changed":
                                continue
                            if wres == "stop":
                                break
                    if parts:
                        parts.clear()
                        total = None
                        last_note = "Передача прервана/сброшена — ждём новую"
                    self._set(
                        status=STATUS_RUNNING, phase=PHASE_WAITING,
                        window=wtitle, received=len(parts), total=total or 0,
                        received_bytes=sum(len(p) for p in parts.values()),
                        current_frame=0,
                        message=f"Окно видно, передачи нет (дефолтная картинка) — жду…" +
                                (f" [{last_note}]" if last_note else ""),
                    )
                    if self._stop.wait(period):
                        break
                    continue

                # картинка не распознана вовсе
                if res.kind == "none":
                    msg = "Окно видно, передачи нет (картинка не найдена: страница ещё в настройках?) — жду…"
                else:
                    msg = f"Кадр не распознан: {res.error}"
                if not activated:
                    if self._gate():
                        break
                    try:
                        self._io.activate(hwnd)
                        activated = True
                    except Exception:
                        pass
                self._set(
                    status=STATUS_RUNNING, phase=PHASE_WAITING,
                    window=wtitle, received=len(parts), total=total or 0,
                    received_bytes=sum(len(p) for p in parts.values()),
                    message=msg,
                )
                if self._stop.wait(period):
                    break

        except Exception as e:  # не роняем поток, показываем ошибку в UI
            if not self._stop.is_set():
                self._set(status=STATUS_ERROR, phase=PHASE_ERROR, message=f"Ошибка: {e}")
        finally:
            self._stop.set()  # в том числе останавливает сторожа Esc

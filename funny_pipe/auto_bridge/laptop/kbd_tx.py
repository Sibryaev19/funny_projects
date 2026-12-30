"""Клавиатурный передатчик (АРМ — ноутбук): кадры → окно-цель → ACK по бару.

Перенесён из 01-keyboard-transfer/transmitter/sender.py. Отличие моста:
цель клика ищется в двух лицах страницы ВАРМ — в простое якоря нет, и фокус
ставится кликом в центр картинки-кадра; после заголовка ВАРМ показывает лицо
приёма, и якорь/бар перепривязываются по новому положению.

ACK — доля заливки прогресс-бара на экране приёмника (обратного канала нет).
Отправка идёт по кадрам (stop-and-wait): после кадра ждём, пока прогресс-бар
покажет его байты; при таймауте кадр переотправляется (приёмник отбрасывает
дубли по seq). После заголовка читаем прогресс с экрана — это позиция докачки
после прерванной передачи.

Завершение — обмен подтверждениями без таймеров: кадр «конец» → чип «Готово»
на экране приёмника → кадр «финиш» с повторами → приёмник убрал лицо приёма
(исходный вид страницы) → передача завершена.

Esc (физическая клавиша, глобально) ставит передачу на паузу: пока пауза —
ни символа, ни клика, ни снимка, таймауты стоят. «Продолжить» возвращает
окно-цель вперёд (повторный клик по якорю) и доносит кадр с того же символа;
«Остановить» прерывает передачу.
"""

import hashlib
import json
import math
import threading
import time

from protocol import archive, auto_proto, frames as fr
from protocol import vision_screen
from protocol import vision_widgets as vision
from win import window

STATUS_RUNNING = "running"
STATUS_PAUSED = "paused"
STATUS_DONE = "done"
STATUS_ERROR = "error"
STATUS_STOPPED = "stopped"

PAUSE_MESSAGE = "Пауза (Esc). «Продолжить» — с того же места, «Остановить» — прервать"
COVERED_MESSAGE = "Пауза: окно-цель перекрыто другим окном — откройте его поверх и нажмите «Продолжить»"

_AFTER_CLICK_S = 0.35     # клик по якорю должен дойти до удалённой страницы до первого символа
END_TIMEOUT_S = 4.0       # сколько ждать «готово» после кадра «конец», прежде чем повторить его
END_RETRIES = 3
FINISH_TIMEOUT_S = 2.5    # сколько ждать возврата лица после одного кадра «финиш»
FINISH_MAX_S = 20.0       # предохранитель: файлы уже на месте, лицо подлечит следующий заголовок
FINISH_READS = 2          # подряд пустых чтений (нет бара/чипа) = лицо приёма убрано

# Единый закон доставки: строка → подтверждение с экрана; нет — слив очереди,
# свежие координаты + клик, повтор. Плюс пейсер (темп только медленнее delay).
POLL_S = 0.12             # период чтения экрана в ожидании подтверждения
SERVICE_DELAY_S = 0.001   # служебные кадры (заголовок/конец/финиш) не быстрее этого темпа
HEADER_ATTEMPTS = 3       # попыток заголовка (повтор закрывает гонку фокуса/потерю символов)
HEADER_TIMEOUT_S = 3.0    # ожидание статуса «приём» после одной попытки заголовка
FRAME_ATTEMPTS = 3        # попыток кадра данных (как было: первые две — повторы)
FRAME_TIMEOUT_S = 6.0     # ожидание подтверждения кадра данных
FRAME_PATIENCE = 4.0      # во сколько раз дольше ждать, если набор шёл медленнее заданного темпа
PACE_FACTOR = 1.5         # шаг замедления темпа при сбое/отставании
PACE_MIN_S = 0.001        # медленнее этого шаг замедления не делает
PACE_MAX_S = 0.01         # предел замедления
PACE_RECOVER = 1.25       # шаг возврата темпа к пользовательскому после чистых кадров
OVERHEAD_S = 0.0003       # оценка накладных SendInput на символ (без sleep)
LATENCY_LAG_S = 2.0       # подтверждение позже max(этого, времени набора) = очередь копится
DRAIN_QUIET_S = 0.5       # экран не меняется столько секунд — очередь набора слита
DRAIN_MAX_S = 8.0         # дольше слива очереди не ждём


class SendError(Exception):
    pass


class _Stopped(Exception):
    """Передача прервана кнопкой «Остановить»."""
    pass


def _idle_state():
    return {
        "status": "idle", "stage": "", "message": "Готов", "note": "", "delay": None,
        "sent_frames": 0, "total_frames": 0,
        "sent_bytes": 0, "total_bytes": 0,
        "screen_progress": 0.0, "screen_status": None, "window": "",
    }


class Sender:
    def __init__(self):
        self.lock = threading.RLock()
        self._thread = None
        self._pause = threading.Event()
        self._stop = threading.Event()
        self._paused_since = 0.0
        self._pause_total = 0.0      # сколько секунд передача простояла на паузах
        self._need_click = False     # после паузы — снова кликнуть по якорю
        self._anchor = None          # (hwnd, x, y)
        self._req_delay = None       # пользовательский темп из настроек
        self._pace = None            # применяемый темп (пейсер: только медленнее delay)
        self._learned_for = None     # delay, для которого пейсер уже подобрал темп
        self._learned_pace = None    # подобранный темп (помнится в пределах процесса)
        self.state = _idle_state()

    def get_state(self):
        with self.lock:
            return dict(self.state)

    def is_busy(self):
        t = self._thread
        return t is not None and t.is_alive()

    def _set(self, **kw):
        with self.lock:
            self.state.update(kw)

    def start(self, files, window_title="FunnyPipe Receiver", delay=0.002):
        with self.lock:
            if self.is_busy():
                return False, "Идёт другая передача"
            self.state = _idle_state()
            self.state.update({
                "status": STATUS_RUNNING, "message": "Подготовка…",
                "window": window_title, "delay": float(delay),   # темп — в состоянии: видно, какой применён
            })
            self._pause = threading.Event()
            self._stop = threading.Event()
            self._pause_total = 0.0
            self._need_click = False
            self._anchor = None
            self._req_delay = float(delay)
            self._pace = self._initial_pace(self._req_delay)
            self.state["delay"] = round(self._pace, 6)   # применяемый темп — в сведениях
            self._thread = threading.Thread(
                target=self._run, args=(list(files), window_title), daemon=True
            )
            self._thread.start()
            threading.Thread(target=self._esc_watch, args=(self._thread,), daemon=True).start()
        return True, "ok"

    def start_auto(self, data: bytes, window_title="FunnyPipe Receiver", delay=0.002):
        """Авто-режим: передать пачку байт (MAGIC+элементы) одним пакетом кадров."""
        with self.lock:
            if self.is_busy():
                return False, "Идёт другая передача"
            self.state = _idle_state()
            self.state.update({
                "status": STATUS_RUNNING, "message": "Подготовка…",
                "window": window_title, "delay": float(delay),
            })
            self._pause = threading.Event()
            self._stop = threading.Event()
            self._pause_total = 0.0
            self._need_click = False
            self._anchor = None
            self._req_delay = float(delay)
            self._pace = self._initial_pace(self._req_delay)
            self.state["delay"] = round(self._pace, 6)
            self._thread = threading.Thread(
                target=self._run_auto, args=(bytes(data), window_title), daemon=True
            )
            self._thread.start()
            threading.Thread(target=self._esc_watch, args=(self._thread,), daemon=True).start()
        return True, "ok"

    def send_control(self, op: str, fields: dict | None = None, window_title: str = "",
                     delay: float = 0.001):
        """Напечатать кадр KIND_CTRL в окно-цель (синхронно, когда передача не идёт).
        Подтверждение — на стороне вызывающего (по лицу/экрану). (ok, msg)."""
        if self.is_busy():
            return False, "Идёт передача"
        try:
            line = fr.encode_frame(0, fr.KIND_CTRL, auto_proto.encode_ctrl(op, **(fields or {})))
            wins = window.find_window(window_title)
            if not wins:
                return False, f"Окно с заголовком «{window_title}» не найдено"
            hwnd, _wtitle, _ = wins[0]
            rect = window.client_rect_screen(hwnd)
            img = window.capture_client(hwnd, rect)
            if img is None:
                return False, "Не удалось получить кадр окна-цели"
            with self.lock:
                self._pause = threading.Event()
                self._stop = threading.Event()
                self._pause_total = 0.0
                self._need_click = False
                self._anchor = (hwnd, *self._focus_point(img, rect))
            # уже в фокусе (например, сразу после клавиатурной пачки) — не
            # тратим 0.35 с на клик; иначе фокусируем кликом по якорю/картинке
            if not window.is_foreground(hwnd):
                if not self._show_anchor(wait=0.25):
                    return False, "Окно-цель перекрыто другим окном — откройте его поверх"
                self._click_anchor()
            self._send_line(line, max(float(delay), 0.001), blanks=1)
            return True, "ok"
        except Exception as e:
            return False, str(e)

    # ---------- пауза / продолжение / остановка ----------

    def pause(self):
        """Пауза (по Esc или из API): передача замрёт на ближайших воротах."""
        self._begin_pause(PAUSE_MESSAGE)
        return self.get_state()

    def resume(self):
        with self.lock:
            if self.state.get("status") != STATUS_PAUSED:
                return dict(self.state)
            self._pause_total += time.monotonic() - self._paused_since
            self._pause.clear()
            self._need_click = self._anchor is not None
            self.state.update({"status": STATUS_RUNNING, "message": "Продолжение…"})
            return dict(self.state)

    def stop(self):
        with self.lock:
            if self.is_busy():
                self._stop.set()
                self._pause.clear()
                self.state.update({"message": "Остановка…"})
            return dict(self.state)

    def _begin_pause(self, message):
        with self.lock:
            if self.state.get("status") != STATUS_RUNNING:
                return
            self._paused_since = time.monotonic()
            self._pause.set()
            self.state.update({"status": STATUS_PAUSED, "message": message})

    def _esc_watch(self, thread):
        """Esc — физическая клавиша ноутбука, глобально; реагируем на фронт нажатия."""
        was_down = False
        while thread.is_alive():
            down = window.escape_down()
            if down and not was_down and self._thread is thread:
                self.pause()
            was_down = down
            time.sleep(0.02)

    def _clock(self):
        """Монотонные секунды без времени пауз — от них считаются таймауты."""
        return time.monotonic() - self._pause_total

    def _gate(self):
        """Ворота паузы/останова: перед каждым символом, кликом и снимком."""
        while True:
            if self._stop.is_set():
                raise _Stopped()
            if not self._pause.is_set():
                if not self._need_click:
                    return
                self._need_click = False
                self._refocus()
                continue  # после клика Esc/стоп могли прийти снова — перепроверяем
            time.sleep(0.02)

    def _refocus(self):
        """После паузы: окно-цель вперёд и клик по якорю — фокус страницы приёмника."""
        if not self._show_anchor(wait=3.0):
            self._need_click = True   # не вышло — стоим на паузе, пользователь откроет окно сам
            self._begin_pause(COVERED_MESSAGE)
            return
        self._click_anchor()

    def _show_anchor(self, wait):
        """Окно-цель вперёд, пока точка якоря не окажется на нём."""
        hwnd, x, y = self._anchor
        if window.is_point_on_window(hwnd, x, y):
            return True
        window.activate_window(hwnd)
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline and not self._stop.is_set():
            if window.is_point_on_window(hwnd, x, y):
                return True
            time.sleep(0.1)
        return window.is_point_on_window(hwnd, x, y)

    def _click_anchor(self):
        window.click_at(self._anchor[1], self._anchor[2])
        time.sleep(_AFTER_CLICK_S)

    # ---------- единый закон доставки + пейсер ----------

    def _initial_pace(self, delay):
        """Стартовый темп: пользовательский; если для этого же delay пейсер уже
        подбирал медленный — продолжаем с него (смена delay сбрасывает подбор)."""
        if self._learned_for == delay and self._learned_pace:
            return max(delay, self._learned_pace)
        return delay

    def _set_pace(self, pace):
        """Запомнить применяемый темп (только медленнее пользовательского delay);
        подобранное помнится для этого delay в пределах процесса."""
        self._pace = min(PACE_MAX_S, max(pace, self._req_delay or 0.0))
        self._learned_for = self._req_delay
        self._learned_pace = self._pace
        self._set(delay=round(self._pace, 6))   # применяемый темп виден в сведениях

    def _slow_down(self):
        """Пейсер: шаг назад по темпу (только медленнее пользовательского delay)."""
        cur = self._pace if self._pace is not None else (self._req_delay or PACE_MIN_S)
        self._set_pace(max(cur * PACE_FACTOR, PACE_MIN_S))

    def _typing_throttled(self, chars, typing_s):
        """Набор шёл заметно медленнее, чем даёт выбранный темп + обычные
        накладные SendInput на символ: очередь ввода/канал не успевают
        (это не просто оверхед — иначе замедлялись бы зря)."""
        pace = self._pace or 0.0
        limit = max(0.5, chars * (pace * 1.4 + OVERHEAD_S))
        return typing_s > limit

    def _note_pacing(self, chars, typing_s, latency_s):
        """Обратная связь по факту набора:
        - набор тормозил (очередь/канал не успевают): принять фактическое время
          на символ (за вычетом накладных) как новый темп — не заливать очередь;
        - подтверждение пришло позже набора (latency > max(LATENCY_LAG_S,
          typing_s)) — тот же признак очереди, шаг вниз;
        - кадр прошёл чисто (без торможения и задержки) — шаг обратно к
          пользовательскому темпу (он остаётся потолком скорости)."""
        pace = self._pace or 0.0
        eff = typing_s / max(1, chars)
        if self._typing_throttled(chars, typing_s):
            self._set_pace(max(pace, eff - OVERHEAD_S))
        elif latency_s > max(LATENCY_LAG_S, typing_s):
            self._slow_down()
        elif self._req_delay is not None and pace > self._req_delay:
            self._set_pace(max(self._req_delay, pace / PACE_RECOVER))

    def _frame_timeout(self, chars, typing_s):
        """Терпение на подтверждение кадра: если набор шёл медленнее заданного
        темпа, очередь ввода ещё разбирается — ждём пропорционально дольше,
        а не перепечатываем кадр в непустую очередь."""
        if self._typing_throttled(chars, typing_s):
            return max(FRAME_TIMEOUT_S, typing_s * FRAME_PATIENCE)
        return FRAME_TIMEOUT_S

    def _drain(self, hwnd, rect):
        """Ждёт, пока состояние на экране перестанет меняться: очередь набора
        (символы, которые браузер ещё не обработал) слита — можно повторять."""
        deadline = self._clock() + DRAIN_MAX_S
        last = None
        since = self._clock()
        while self._clock() < deadline:
            st, prog = self._read(hwnd, rect)
            key = (st, None if prog is None else round(prog, 4))
            if key != last:
                last, since = key, self._clock()
            elif self._clock() - since >= DRAIN_QUIET_S:
                return
            time.sleep(POLL_S)

    def _send_line(self, line, delay, blanks=1):
        """Строка протокола с явной границей: пустая строка (Enter) перед ней
        закрывает любой недошедший хвост — потерянный Enter, остаток в очереди
        ввода. Заголовок — blanks=2 (Enter-Enter, как договорились)."""
        for _ in range(blanks):
            window.type_line("", delay, self._gate)
        window.type_line(line, delay, self._gate)

    def _refocus_click(self, hwnd, rect):
        """Перед повтором: заново найти точку фокуса на свежем снимке и
        кликнуть (координаты не остаются от прошлой попытки — гонка фокуса/
        смена лица)."""
        img = self._capture(hwnd, rect)
        if img is None:
            raise SendError("Не удалось получить кадр окна-цели")
        self._anchor = (hwnd, *self._focus_point(img, rect))
        if not self._show_anchor(wait=0.25):
            raise SendError("Окно-цель перекрыто другим окном — откройте его поверх и повторите")
        self._click_anchor()

    def _until_confirmed(self, hwnd, rect, line, delay, confirm, attempts=1,
                         blanks=1, on_retry=None, on_type=None):
        """Единый закон доставки для всех фаз: набрать строку → подтверждение с
        экрана; нет — слив очереди, проверка «вдруг доехало», свежие координаты
        + клик, повтор (до attempts раз).
        confirm(typing_s, timeout_s=None) -> (ok, status); timeout_s=0 — одна
        быстрая проверка; status == "error" — не повторяем.
        Возвращает (ok, status, typing_s, latency_s) последней попытки."""
        ok, status, typing_s, latency_s = False, None, 0.0, 0.0
        for attempt in range(1, attempts + 1):
            if attempt > 1:
                if on_retry:
                    on_retry(attempt)
                self._drain(hwnd, rect)
                ok, status = confirm(0.0, 0.0)      # прошлая попытка могла доехать
                if ok or status == "error":
                    break
                self._refocus_click(hwnd, rect)
            t0 = self._clock()
            self._send_line(line, delay, blanks)
            if on_type:
                on_type()
            t1 = self._clock()
            typing_s = t1 - t0
            ok, status = confirm(typing_s)
            latency_s = self._clock() - t1
            if ok or status == "error":
                break
        return ok, status, typing_s, latency_s

    @staticmethod
    def _point_to_screen(point, rect, img):
        """Координаты точки на снимке (px снимка) -> экранные координаты."""
        px, py = point
        h_img, w_img = img.shape[:2] if hasattr(img, "shape") else (img.height, img.width)
        sx = rect[0] + int(round(px * rect[2] / w_img))
        sy = rect[1] + int(round(py * rect[3] / h_img))
        return sx, sy

    def _focus_point(self, img, rect):
        """Точка клика на снимке: центр якоря (лицо приёма) или центр
        картинки-кадра (простое, лицо отдачи)."""
        info = vision.analyze(img)
        anchor = info.get("anchor")
        if anchor:
            return self._point_to_screen(((anchor[0] + anchor[2]) // 2,
                                          (anchor[1] + anchor[3]) // 2), rect, img)
        try:
            mask = vision_screen.magenta_mask(img)
            bbox = vision_screen.find_frame_bbox(mask)
        except vision_screen.VisionError:
            raise SendError(
                "В окне-цели нет ни якоря, ни картинки-кадра — "
                "прокрути страницу ВАРМ так, чтобы картинка была видна"
            )
        x0, y0, bw, bh = bbox
        return self._point_to_screen((x0 + bw // 2, y0 + bh // 2), rect, img)

    def _retarget_anchor(self, hwnd, rect):
        """После заголовка ПК показывает лицо приёма: перепривязываем якорь
        по новому положению (координаты цели клика для пауз/продолжений)."""
        self._gate()
        try:
            img = window.capture_client(hwnd, rect)
        except Exception:
            return
        if img is None:
            return
        info = vision.analyze(img)
        anchor = info.get("anchor")
        if anchor:
            self._anchor = (hwnd, *self._point_to_screen(
                ((anchor[0] + anchor[2]) // 2, (anchor[1] + anchor[3]) // 2), rect, img
            ))

    def _run(self, files, window_title):
        try:
            self._do_transfer(files, window_title)
        except _Stopped:
            self._set(
                status=STATUS_STOPPED, stage="stopped",
                message=f"Остановлено: {self.state.get('sent_bytes', 0)} из {self.state.get('total_bytes', 0)} Б",
            )
        except SendError as e:
            self._set(status=STATUS_ERROR, stage=STATUS_ERROR, message=str(e))
        except Exception as e:
            self._set(status=STATUS_ERROR, stage=STATUS_ERROR, message=f"Ошибка: {e}")

    # ---------- авто-режим: пачка байт по клавиатурному каналу ----------

    def _run_auto(self, data: bytes, window_title: str):
        try:
            self._do_auto(data, window_title)
        except _Stopped:
            self._set(status=STATUS_STOPPED, stage="stopped", message="Остановлено (авто)")
        except SendError as e:
            self._set(status=STATUS_ERROR, stage=STATUS_ERROR, message=str(e))
        except Exception as e:
            self._set(status=STATUS_ERROR, stage=STATUS_ERROR, message=f"Ошибка: {e}")

    def _do_auto(self, data: bytes, window_title: str):
        self._gate()
        total = len(data)
        sha = hashlib.sha256(data).hexdigest()
        self._set(message="Авто: подготовка…", total_bytes=total)

        wins = window.find_window(window_title)
        if not wins:
            raise SendError(f"Окно с заголовком «{window_title}» не найдено")
        hwnd, wtitle, _ = wins[0]
        self._set(window=wtitle)
        rect = window.client_rect_screen(hwnd)
        img = self._capture(hwnd, rect)
        if img is None:
            raise SendError("Не удалось получить кадр окна-цели")
        self._anchor = (hwnd, *self._focus_point(img, rect))
        if not self._show_anchor(wait=0.25):
            raise SendError("Окно-цель перекрыто другим окном — откройте его поверх и повторите")
        self._click_anchor()

        # заголовок авто-пачки: b — номер попытки (приёмник сбрасывает старый
        # частичный приём при новом b), s — байт, h — sha256
        attempt = 0
        while True:
            attempt += 1
            hdr_payload = json.dumps({"b": attempt, "s": total, "h": sha},
                                     separators=(",", ":")).encode("utf-8")
            header_line = fr.encode_frame(0, fr.KIND_AUTO_HEADER, hdr_payload)
            service_delay = max(self._pace, SERVICE_DELAY_S)
            hdr = {"st": None, "prog": None}

            def _confirm_header(typing_s=0.0, timeout_s=None):
                st, prog = self._wait_receiving(
                    hwnd, rect, timeout=HEADER_TIMEOUT_S if timeout_s is None else timeout_s)
                hdr["st"], hdr["prog"] = st, prog
                if st == "receiving":
                    self._set(screen_status=st, screen_progress=round(prog or 0.0, 4))
                return st == "receiving", st

            ok, st, _, _ = self._until_confirmed(
                hwnd, rect, header_line, service_delay, _confirm_header,
                attempts=HEADER_ATTEMPTS, blanks=2,
                on_retry=lambda n: self._set(
                    message=f"Авто: повтор заголовка ({n - 1}/{HEADER_ATTEMPTS - 1})…"),
                on_type=lambda: self._set(message="Авто: заголовок набран, жду приём…"))
            if ok:
                break
            if st == "error":
                raise SendError("Приёмник сообщил об ошибке")
            if attempt >= 3:
                raise SendError("Приёмник не ответил на заголовок авто-пакета")
        self._retarget_anchor(hwnd, rect)

        chunks = [data[i:i + fr.FRAME_PAYLOAD] for i in range(0, total, fr.FRAME_PAYLOAD)]
        total_frames = len(chunks) + 2
        self._set(total_bytes=total, total_frames=total_frames, sent_bytes=0, sent_frames=0)
        tol = max(1, int(math.ceil(total / 240.0 * 1.25)))
        sent_bytes = 0
        for idx, chunk in enumerate(chunks):
            sent_bytes += len(chunk)
            seq = idx + 1
            frame_line = fr.encode_frame(seq, fr.KIND_AUTO_DATA, chunk)
            frame_chars = len(frame_line) + 1
            self._set(message=f"Авто: кадр {idx + 1}/{len(chunks)}")

            def _confirm_frame(typing_s=0.0, timeout_s=None, _sent=sent_bytes, _chars=frame_chars):
                if timeout_s is None:
                    timeout_s = self._frame_timeout(_chars, typing_s)
                return self._wait_progress(hwnd, rect, total, _sent - tol, timeout=timeout_s)

            def _on_frame_retry(n, _idx=idx):
                self._slow_down()
                self._set(message=f"Авто: повтор кадра {_idx + 1}…")

            ok, st, typing_s, latency_s = self._until_confirmed(
                hwnd, rect, frame_line, self._pace, _confirm_frame,
                attempts=FRAME_ATTEMPTS, on_retry=_on_frame_retry,
                on_type=lambda: self._set(
                    sent_frames=idx + 1, sent_bytes=sent_bytes,
                    message=f"Авто: кадр {idx + 1}/{len(chunks)} набран, жду подтверждения…"))
            if not ok:
                if st == "error":
                    raise SendError("Приёмник сообщил об ошибке")
                raise SendError(f"Авто: кадр {idx + 1} не подтверждён: прогресс не растёт")
            self._note_pacing(frame_chars, typing_s, latency_s)

        self._set(message="Авто: завершение…")
        seq_end = len(chunks) + 1
        line_end = fr.encode_frame(seq_end, fr.KIND_AUTO_END, b"")
        line_finish = fr.encode_frame(seq_end + 1, fr.KIND_FINISH, b"")
        service_delay = max(self._pace, SERVICE_DELAY_S)

        def _confirm_end(typing_s=0.0, timeout_s=None):
            st = self._wait_status(
                hwnd, rect, ("done", "error"),
                timeout=END_TIMEOUT_S if timeout_s is None else timeout_s)
            return st == "done", st

        ok, st, _, _ = self._until_confirmed(
            hwnd, rect, line_end, service_delay, _confirm_end,
            attempts=END_RETRIES + 1,
            on_retry=lambda n: self._set(
                message=f"Авто: повтор конца ({n - 1}/{END_RETRIES})…"))
        if not ok:
            if st == "error":
                raise SendError("Приёмник сообщил об ошибке проверки авто-пакета")
            raise SendError("Приёмник не подтвердил конец авто-пакета")
        self._send_finish_auto(hwnd, rect, line_finish, service_delay)
        self._set(
            status=STATUS_DONE, stage="done", screen_progress=1.0, screen_status=st,
            sent_frames=total_frames, sent_bytes=total,
            message=f"Авто-пакет отправлен: {total} Б",
        )

    def _send_finish_auto(self, hwnd, rect, line_finish, delay):
        """«Финиш» в авто-режиме: лицо приёма остаётся, ждём чип idle/turn."""
        for _ in range(3):
            self._send_line(line_finish, delay)
            deadline = self._clock() + 1.0
            while self._clock() < deadline:
                st, prog = self._read(hwnd, rect)
                if st in ("idle", "turn", None) or st == "receiving":
                    return
                time.sleep(POLL_S)

    # ---------- чтение экрана ----------

    def _capture(self, hwnd, rect):
        self._gate()
        return window.capture_client(hwnd, rect)

    def _read(self, hwnd, rect):
        img = self._capture(hwnd, rect)
        if img is None:
            return None, None
        info = vision.analyze(img)
        return info.get("screen_status"), info.get("progress")

    def _wait_progress(self, hwnd, rect, total, threshold_bytes, timeout):
        deadline = self._clock() + timeout
        st = None
        while True:
            st, prog = self._read(hwnd, rect)
            if prog is not None:
                self._set(screen_progress=round(prog, 4), screen_status=st)
            if st == "error":
                return False, st
            if prog is not None and prog * total >= threshold_bytes - 0.5:
                return True, st
            if self._clock() >= deadline:
                return False, st
            time.sleep(POLL_S)

    def _wait_status(self, hwnd, rect, want, timeout):
        """Ждёт один из статусов чипа; возвращает последний увиденный статус."""
        deadline = self._clock() + timeout
        st = None
        while True:
            st, prog = self._read(hwnd, rect)
            if prog is not None:
                self._set(screen_progress=round(prog, 4), screen_status=st)
            if st in want or self._clock() >= deadline:
                return st
            time.sleep(POLL_S)

    def _wait_receiving(self, hwnd, rect, timeout=4.0):
        """Ждёт статус «приём»; ненулевой бар подтверждается вторым таким же чтением:
        приёмник мог ещё не обработать заголовок, а на экране — полоса прошлой передачи."""
        deadline = self._clock() + timeout
        st = prog = prev = None
        err_seen = 0
        while True:
            st, prog = self._read(hwnd, rect)
            if prog is not None:
                self._set(screen_progress=round(prog, 4), screen_status=st)
            if st == "error":
                err_seen += 1
                if err_seen >= 3:
                    break
            else:
                err_seen = 0
            if st == "receiving" and (not prog or (prev is not None and abs(prog - prev) < 1.0 / 240)):
                return st, prog
            prev = prog if st == "receiving" else None
            if self._clock() >= deadline:
                break
            time.sleep(POLL_S)
        return st, prog

    # ---------- основной сценарий ----------

    def _do_transfer(self, files, window_title):
        self._set(message="Упаковка zip…")
        self._gate()
        zip_bytes = archive.build_zip(files)
        sha = hashlib.sha256(zip_bytes).hexdigest()
        frames_list = fr.build_frames(zip_bytes, sha)
        num_data = len(frames_list) - 2
        total = len(zip_bytes)
        self._set(total_bytes=total, total_frames=len(frames_list))

        # окно-цель
        wins = window.find_window(window_title)
        if not wins:
            raise SendError(f"Окно с заголовком «{window_title}» не найдено")
        hwnd, wtitle, _ = wins[0]
        self._set(window=wtitle)
        rect = window.client_rect_screen(hwnd)

        # цель клика: в лице приёма — якорь (магента-рамка); в простое якоря нет,
        # фокус ставим кликом в центр картинки-кадра (маджента-рамка кадра)
        img = self._capture(hwnd, rect)
        if img is None:
            raise SendError("Не удалось получить кадр окна-цели")
        self._anchor = (hwnd, *self._focus_point(img, rect))

        # один клик: активирует окно и фокусирует страницу на удалённой стороне
        if not self._show_anchor(wait=0.25):
            raise SendError("Окно-цель перекрыто другим окном — откройте его поверх и повторите")
        self._click_anchor()

        # заголовок: попытка = Enter-Enter + строка; не увидели «приём» — слив
        # очереди, свежий клик по якорю/картинке и повтор (гонка фокуса,
        # потерянные символы и хвост прошлой передачи лечатся повтором)
        self._set(message="Отправка заголовка…")
        seq0, kind0, payload0 = frames_list[0]
        header_line = fr.encode_frame(seq0, kind0, payload0)
        service_delay = max(self._pace, SERVICE_DELAY_S)
        hdr = {"st": None, "prog": None}

        def _confirm_header(typing_s=0.0, timeout_s=None):
            st, prog = self._wait_receiving(
                hwnd, rect, timeout=HEADER_TIMEOUT_S if timeout_s is None else timeout_s)
            hdr["st"], hdr["prog"] = st, prog
            if st == "receiving":
                self._set(screen_status=st, screen_progress=round(prog or 0.0, 4))
            return st == "receiving", st

        ok, st, _, _ = self._until_confirmed(
            hwnd, rect, header_line, service_delay, _confirm_header,
            attempts=HEADER_ATTEMPTS, blanks=2,
            on_retry=lambda n: self._set(
                message=f"Повтор заголовка ({n - 1}/{HEADER_ATTEMPTS - 1})…"))
        if not ok:
            if st == "error":
                raise SendError("Приёмник сообщил об ошибке")
            raise SendError("Приёмник не ответил на заголовок (нет статуса «приём»)")
        prog = hdr["prog"]
        self._retarget_anchor(hwnd, rect)

        # докачка: оценка уже принятых байт по прогресс-бару (с запасом вниз).
        # Считаем от байтов, а не от целых кадров: бар квантован пикселями, и при
        # кадре в 3 КБ округление на полпикселя легко сдвигает число кадров на единицу.
        collected = int(round((prog or 0.0) * total))
        px_bytes = max(1.0, total / 240.0)
        start_frame = max(0, int((collected - 2.5 * px_bytes) // fr.FRAME_PAYLOAD) - 1)
        start_frame = min(start_frame, num_data)
        note = ""
        if collected > 0 and start_frame < num_data:
            note = f"Докачка: уже ~{collected} Б, старт с кадра {start_frame + 1}"
        self._set(note=note)
        tol = max(1, int(math.ceil(total / 240.0 * 1.25)))

        # кадр за кадром: подтверждение по бару; при таймауте — слив очереди,
        # замедление (пейсер), свежий клик и повтор
        i = start_frame
        while i < num_data:
            frame_end_bytes = min((i + 1) * fr.FRAME_PAYLOAD, total)
            seq, kind, payload = frames_list[i + 1]
            frame_line = fr.encode_frame(seq, kind, payload)
            frame_chars = len(frame_line) + 1       # + Enter-граница
            self._set(message=f"Отправка: кадр {i + 1}/{len(frames_list)}")

            def _confirm_frame(typing_s=0.0, timeout_s=None):
                if timeout_s is None:
                    timeout_s = self._frame_timeout(frame_chars, typing_s)
                return self._wait_progress(hwnd, rect, total, frame_end_bytes - tol,
                                           timeout=timeout_s)

            def _on_frame_retry(n):
                self._slow_down()
                self._set(message=f"Повтор кадра {i + 1}…")

            ok, st, typing_s, latency_s = self._until_confirmed(
                hwnd, rect, frame_line, self._pace, _confirm_frame,
                attempts=FRAME_ATTEMPTS, on_retry=_on_frame_retry,
                on_type=lambda: self._set(sent_frames=i + 1, sent_bytes=frame_end_bytes))
            if not ok:
                if st == "error":
                    raise SendError("Приёмник сообщил об ошибке")
                raise SendError(f"Кадр {i + 1} не подтверждён: прогресс не растёт")
            self._note_pacing(frame_chars, typing_s, latency_s)
            i += 1

        # конец передачи → проверка sha256 и распаковка на приёмнике. Кадр «конец» короткий
        # (12 символов): если данные приняты, а он потерялся — повторяем, а не сдаёмся
        self._set(message="Завершение…")
        seq_end, kind_end, payload_end = frames_list[-1]
        line_end = fr.encode_frame(seq_end, kind_end, payload_end)
        line_finish = fr.encode_frame(seq_end + 1, fr.KIND_FINISH, b"")
        service_delay = max(self._pace, SERVICE_DELAY_S)

        def _confirm_end(typing_s=0.0, timeout_s=None):
            st = self._wait_status(
                hwnd, rect, ("done", "error"),
                timeout=END_TIMEOUT_S if timeout_s is None else timeout_s)
            return st == "done", st

        ok, st, _, _ = self._until_confirmed(
            hwnd, rect, line_end, service_delay, _confirm_end,
            attempts=END_RETRIES + 1,
            on_retry=lambda n: self._set(
                message=f"Повтор кадра «конец» ({n - 1}/{END_RETRIES})…"))
        if ok:
            self._set(
                sent_frames=len(frames_list), sent_bytes=total,
                screen_progress=1.0, screen_status=st,
                message="Готово: жду, пока приёмник уберёт лицо приёма…",
            )
            self._close_receive_face(hwnd, rect, line_finish, service_delay)
            self._set(
                status=STATUS_DONE, stage="done",
                message=f"Готово: {len(files)} файл(ов), {total} Б",
            )
            return
        if st == "error":
            # приёмник завис с лицом приёма — закрываем, потом сообщаем об ошибке
            self._send_line(line_finish, service_delay)
            raise SendError("Приёмник сообщил об ошибке проверки/распаковки")
        raise SendError("Приёмник не подтвердил завершение (таймаут)")

    def _close_receive_face(self, hwnd, rect, line_finish, delay):
        """Кадр «финиш» с повторами, пока с экрана не исчезнут виджеты лица
        приёма (бар/чип); «idle» тоже означает «лица нет». Без таймеров на
        стороне приёмника: он вернёт лицо отдачи, получив «финиш».
        Предохранитель FINISH_MAX_S — завершаем и так: файлы уже на месте,
        зависшее лицо подлечит следующий заголовок."""
        deadline = self._clock() + FINISH_MAX_S
        while True:
            self._send_line(line_finish, delay)
            end = self._clock() + FINISH_TIMEOUT_S
            gone = 0
            while self._clock() < end:
                st, prog = self._read(hwnd, rect)
                if st is None and prog is None:
                    gone += 1
                    if gone >= FINISH_READS:
                        return
                elif st == "receiving":
                    return   # лицо приёма уже занято новой передачей
                elif st == "idle":
                    return   # «idle» бывает только вне лица приёма: серый чип — до заголовка
                else:
                    gone = 0
                time.sleep(POLL_S)
            if self._clock() >= deadline:
                return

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
import math
import threading
import time

from protocol import archive, frames as fr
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
            self._thread = threading.Thread(
                target=self._run, args=(list(files), window_title, float(delay)), daemon=True
            )
            self._thread.start()
            threading.Thread(target=self._esc_watch, args=(self._thread,), daemon=True).start()
        return True, "ok"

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

    def _run(self, files, window_title, delay):
        try:
            self._do_transfer(files, window_title, delay)
        except _Stopped:
            self._set(
                status=STATUS_STOPPED, stage="stopped",
                message=f"Остановлено: {self.state.get('sent_bytes', 0)} из {self.state.get('total_bytes', 0)} Б",
            )
        except SendError as e:
            self._set(status=STATUS_ERROR, stage=STATUS_ERROR, message=str(e))
        except Exception as e:
            self._set(status=STATUS_ERROR, stage=STATUS_ERROR, message=f"Ошибка: {e}")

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
            time.sleep(0.12)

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
            time.sleep(0.12)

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
            time.sleep(0.12)
        return st, prog

    # ---------- основной сценарий ----------

    def _do_transfer(self, files, window_title, delay):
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

        # заголовок
        self._set(message="Отправка заголовка…")
        seq0, kind0, payload0 = frames_list[0]
        window.type_line(fr.encode_frame(seq0, kind0, payload0), delay, self._gate)
        time.sleep(0.2)
        st, prog = self._wait_receiving(hwnd, rect)
        if st != "receiving":
            if st == "error":
                raise SendError("Приёмник сообщил об ошибке")
            raise SendError("Приёмник не ответил на заголовок (нет статуса «приём»)")
        self._set(screen_status=st, screen_progress=round(prog or 0.0, 4))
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

        # кадр за кадром: после каждого — подтверждение по бару, при таймауте — повтор
        i = start_frame
        while i < num_data:
            retries = 0
            frame_end_bytes = min((i + 1) * fr.FRAME_PAYLOAD, total)
            while True:
                self._set(message=f"Отправка: кадр {i + 1}/{len(frames_list)}")
                seq, kind, payload = frames_list[i + 1]
                window.type_line(fr.encode_frame(seq, kind, payload), delay, self._gate)
                self._set(sent_frames=i + 1, sent_bytes=frame_end_bytes)
                ok, st = self._wait_progress(hwnd, rect, total, frame_end_bytes - tol, timeout=6.0)
                if ok:
                    break
                if st == "error":
                    raise SendError("Приёмник сообщил об ошибке")
                retries += 1
                if retries >= 3:
                    raise SendError(f"Кадр {i + 1} не подтверждён: прогресс не растёт")
                self._set(message=f"Повтор кадра {i + 1}…")
            i += 1

        # конец передачи → проверка sha256 и распаковка на приёмнике. Кадр «конец» короткий
        # (12 символов): если данные приняты, а он потерялся — повторяем, а не сдаёмся
        self._set(message="Завершение…")
        seq_end, kind_end, payload_end = frames_list[-1]
        line_end = fr.encode_frame(seq_end, kind_end, payload_end)
        line_finish = fr.encode_frame(seq_end + 1, fr.KIND_FINISH, b"")
        for attempt in range(END_RETRIES + 1):
            window.type_line(line_end, delay, self._gate)
            st = self._wait_status(hwnd, rect, ("done", "error"), timeout=END_TIMEOUT_S)
            if st == "done":
                self._set(
                    sent_frames=len(frames_list), sent_bytes=total,
                    screen_progress=1.0, screen_status=st,
                    message="Готово: жду, пока приёмник уберёт лицо приёма…",
                )
                self._close_receive_face(hwnd, rect, line_finish, delay)
                self._set(
                    status=STATUS_DONE, stage="done",
                    message=f"Готово: {len(files)} файл(ов), {total} Б",
                )
                return
            if st == "error":
                # приёмник завис с лицом приёма — закрываем, потом сообщаем об ошибке
                window.type_line(line_finish, delay, self._gate)
                raise SendError("Приёмник сообщил об ошибке проверки/распаковки")
            if attempt < END_RETRIES:
                self._set(message=f"Повтор кадра «конец» ({attempt + 1}/{END_RETRIES})…")
        raise SendError("Приёмник не подтвердил завершение (таймаут)")

    def _close_receive_face(self, hwnd, rect, line_finish, delay):
        """Кадр «финиш» с повторами, пока с экрана не исчезнут виджеты лица
        приёма (бар/чип); «idle» тоже означает «лица нет». Без таймеров на
        стороне приёмника: он вернёт лицо отдачи, получив «финиш».
        Предохранитель FINISH_MAX_S — завершаем и так: файлы уже на месте,
        зависшее лицо подлечит следующий заголовок."""
        deadline = self._clock() + FINISH_MAX_S
        while True:
            window.type_line(line_finish, delay, self._gate)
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
                time.sleep(0.12)
            if self._clock() >= deadline:
                return

"""Цикл передачи: упаковка → окно-цель → клик по якорю → кадры с ACK по прогрессу.

ACK — доля заливки прогресс-бара на экране приёмника (обратного канала нет).
Отправка идёт пачками кадров (stop-and-wait по пачке): после пачки ждём, пока
прогресс-бар покажет её байты; при таймауте пачка переотправляется (приёмник
отбрасывает дубли по seq). После заголовка читаем прогресс с экрана — это
позиция докачки после прерванной передачи.
"""

import hashlib
import math
import threading
import time

from protocol import archive, frames as fr
from . import vision, window


class SendError(Exception):
    pass


def _idle_state():
    return {
        "status": "idle", "stage": "", "message": "Готов",
        "sent_frames": 0, "total_frames": 0,
        "sent_bytes": 0, "total_bytes": 0,
        "screen_progress": 0.0, "screen_status": None, "window": "",
    }


class Sender:
    def __init__(self):
        self.lock = threading.Lock()
        self._thread = None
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
            self.state.update({"status": "running", "message": "Подготовка…", "window": window_title})
            self._thread = threading.Thread(
                target=self._run, args=(list(files), window_title, float(delay)), daemon=True
            )
            self._thread.start()
        return True, "ok"

    def _run(self, files, window_title, delay):
        try:
            self._do_transfer(files, window_title, delay)
        except SendError as e:
            self._set(status="error", stage="error", message=str(e))
        except Exception as e:
            self._set(status="error", stage="error", message=f"Ошибка: {e}")

    # ---------- чтение экрана ----------

    @staticmethod
    def _read(hwnd, rect):
        img = window.capture_client(hwnd, rect)
        if img is None:
            return None, None
        info = vision.analyze(img)
        return info.get("screen_status"), info.get("progress")

    def _wait_progress(self, hwnd, rect, total, threshold_bytes, timeout):
        deadline = time.time() + timeout
        st = None
        while time.time() < deadline:
            st, prog = self._read(hwnd, rect)
            if prog is not None:
                self._set(screen_progress=round(prog, 4), screen_status=st)
            if st == "error":
                return False, st
            if prog is not None and prog * total >= threshold_bytes - 0.5:
                return True, st
            time.sleep(0.12)
        return False, st

    # ---------- основной сценарий ----------

    def _do_transfer(self, files, window_title, delay):
        self._set(message="Упаковка zip…")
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

        # якорь фокуса на кадре окна
        img = window.capture_client(hwnd, rect)
        if img is None:
            raise SendError("Не удалось получить кадр окна-цели")
        info = vision.analyze(img)
        anchor = info.get("anchor")
        if not anchor:
            raise SendError("Якорь фокуса (магента-рамка) не найден в окне-цели")
        ax = (anchor[0] + anchor[2]) // 2
        ay = (anchor[1] + anchor[3]) // 2
        sx = rect[0] + int(round(ax * rect[2] / img.width))
        sy = rect[1] + int(round(ay * rect[3] / img.height))

        # один клик: активирует окно и фокусирует поле/страницу на удалённой стороне
        if not window.is_point_on_window(hwnd, sx, sy):
            window.activate_window(hwnd)
            time.sleep(0.25)
            if not window.is_point_on_window(hwnd, sx, sy):
                raise SendError("Окно-цель перекрыто другим окном — откройте его поверх и повторите")
        window.click_at(sx, sy)
        time.sleep(0.35)

        # заголовок
        self._set(message="Отправка заголовка…")
        seq0, kind0, payload0 = frames_list[0]
        window.type_line(fr.encode_frame(seq0, kind0, payload0), delay)
        time.sleep(0.2)

        deadline = time.time() + 4.0
        st = prog = None
        err_seen = 0
        while time.time() < deadline:
            st, prog = self._read(hwnd, rect)
            if st == "receiving":
                break
            if st == "error":
                err_seen += 1
                if err_seen >= 3:
                    break
            else:
                err_seen = 0
            time.sleep(0.12)
        if st == "receiving":
            self._set(screen_status=st, screen_progress=round(prog or 0.0, 4))
        elif st == "error":
            raise SendError("Приёмник сообщил об ошибке")
        else:
            raise SendError("Приёмник не ответил на заголовок (нет статуса «приём»)")

        # докачка: оценка уже принятых байт по прогресс-бару (с запасом вниз)
        collected = int(round((prog or 0.0) * total))
        px_bytes = max(1.0, total / 240.0)
        margin_frames = int(math.ceil(2.5 * px_bytes / fr.FRAME_PAYLOAD)) + 1
        est_frames = collected // fr.FRAME_PAYLOAD
        start_frame = max(0, min(num_data, est_frames - margin_frames))
        if collected > 0 and start_frame < num_data:
            self._set(message=f"Докачка: уже ~{collected} Б, старт с кадра {start_frame + 1}")

        # пачка кадров: не меньше ~6 px полосы прогресса на пачку
        frames_per_chunk = max(1, int(math.ceil(total / 5040.0)))
        frames_per_chunk = min(frames_per_chunk, max(1, num_data))
        tol = max(1, int(math.ceil(total / 240.0 * 1.25)))

        i = start_frame
        while i < num_data:
            end = min(i + frames_per_chunk, num_data)
            chunk_end_bytes = min(end * fr.FRAME_PAYLOAD, total)
            retries = 0
            while True:
                for j in range(i, end):
                    seq, kind, payload = frames_list[j + 1]
                    window.type_line(fr.encode_frame(seq, kind, payload), delay)
                    self._set(
                        sent_frames=j + 1,
                        sent_bytes=min((j + 1) * fr.FRAME_PAYLOAD, total),
                        message=f"Отправка: кадр {j + 1}/{len(frames_list)}",
                    )
                ok, st = self._wait_progress(hwnd, rect, total, chunk_end_bytes - tol, timeout=6.0)
                if ok:
                    break
                if st == "error":
                    raise SendError("Приёмник сообщил об ошибке")
                retries += 1
                if retries >= 3:
                    raise SendError(f"Кадры {i + 1}–{end} не подтверждены: прогресс не растёт")
                self._set(message=f"Повтор кадров {i + 1}–{end}…")
            i = end

        # конец передачи → проверка sha256 и распаковка на приёмнике
        self._set(message="Завершение…")
        seq_end, kind_end, payload_end = frames_list[-1]
        window.type_line(fr.encode_frame(seq_end, kind_end, payload_end), delay)
        deadline = time.time() + 8.0
        st = None
        while time.time() < deadline:
            st, prog = self._read(hwnd, rect)
            if st == "done":
                self._set(
                    status="done", stage="done",
                    sent_frames=len(frames_list), sent_bytes=total,
                    screen_progress=1.0, screen_status=st,
                    message=f"Готово: {len(files)} файл(ов), {total} Б",
                )
                return
            if st == "error":
                raise SendError("Приёмник сообщил об ошибке проверки/распаковки")
            time.sleep(0.12)
        raise SendError("Приёмник не подтвердил завершение (таймаут)")

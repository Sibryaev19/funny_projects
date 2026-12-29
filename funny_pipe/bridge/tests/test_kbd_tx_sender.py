"""Передатчик на фейковом стенде: подтверждение на кадр, пауза по Esc, стоп, устойчивый бар.

FakeStand — окно-цель и приёмник в одном объекте: набранное сразу разбирается
как кадры, статус и прогресс выдаются как «снимок экрана». Аппаратура не нужна.
"""

import json
import random
import threading
import time
import unittest

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from protocol import archive, frames as fr
from laptop import kbd_tx as sd

_REAL_WINDOW, _REAL_VISION = sd.window, sd.vision


class FakeStand:
    """Окно-цель + приёмник: что набрано — разобрано, что у приёмника — «на экране»."""

    def __init__(self, resumed_frames=0, stale_reads=0):
        self.lock = threading.Lock()
        self.anchor = (10, 10, 60, 60)
        self.width, self.height = 400, 300   # «снимок» — сам стенд
        self.typed = []          # каждый символ и Enter в порядке набора
        self.events = []         # («набор», seq) / («снимок», 0) — в порядке событий
        self.clicks = 0
        self.covered = False
        self.activate_ok = True
        self.escape = False      # физическая Esc «нажата»
        self.char_delay = 0.0    # пауза на символ — «медленный канал», чтобы успеть вмешаться
        self.slow_seqs = set()   # ...только у этих кадров (пусто — ни у кого)
        # приёмник
        self.total = 0
        self.expected_seq = 1 + resumed_frames
        self.accepted = resumed_frames * fr.FRAME_PAYLOAD
        self.accepted_seqs = list(range(1, resumed_frames + 1))
        self.status = "receiving" if resumed_frames else "idle"
        self.progress = None
        self.pending = None      # заголовок доходит до приёмника не мгновенно
        self.stale_reads = stale_reads
        self.drop_end = 0        # столько кадров «конец» потерять по дороге
        self.fail_finalize = False   # «конец» дошёл, но проверка/распаковка упала

    # ---------- окно (transmitter.window) ----------
    def find_window(self, title):
        return [(1, "Fake", 100)]

    def client_rect_screen(self, hwnd):
        return (0, 0, 400, 300)

    def capture_client(self, hwnd, rect=None):
        self.events.append(("capture", 0))
        return self

    def is_point_on_window(self, hwnd, x, y):
        return not self.covered

    def activate_window(self, hwnd):
        self.covered = not self.activate_ok
        return self.activate_ok

    def click_at(self, x, y):
        self.clicks += 1

    def escape_down(self):
        return self.escape

    def type_line(self, line, delay=0.002, gate=None):
        seq = (fr.decode_line(line) or (-1,))[0]
        slow = self.char_delay if seq in self.slow_seqs else 0.0
        for ch in line:
            if gate:
                gate()
            if slow:
                time.sleep(slow)
            self.typed.append(ch)
        if gate:
            gate()
        self.typed.append("\n")
        self.events.append(("type", seq))
        self.feed(line)

    # ---------- vision.analyze: «снимок» экрана приёмника ----------
    def analyze(self, img):
        prog = self.progress
        if self.pending is not None:
            if self.stale_reads > 0:
                self.stale_reads -= 1     # приёмник ещё не разобрал заголовок — на экране старая полоса
            else:
                payload, self.pending = self.pending, None
                self._on_header(payload)
                prog = self.progress
        status = None if self.status == "idle" else self.status   # нет лица приёма — нет чипа
        return {"anchor": self.anchor, "screen_status": status, "progress": prog}

    # ---------- приёмник ----------
    def _on_header(self, payload):
        total = json.loads(payload)["s"]
        if self.status == "receiving" and self.total == total:
            return  # та же передача — докачка, прогресс не сбрасываем
        self.total = total
        self.expected_seq = 1
        self.accepted = 0
        self.accepted_seqs = []
        self.status = "receiving"
        self.progress = 0.0

    def feed(self, line):
        parsed = fr.decode_line(line)
        if parsed is None:
            return
        seq, kind, payload = parsed
        with self.lock:
            if kind == fr.KIND_HEADER:
                self.pending = payload
            elif kind == fr.KIND_FINISH:
                if self.status in ("done", "error"):   # АРМ закрыл передачу
                    self.status = "idle"
                    self.progress = None
            elif self.status != "receiving":
                return
            elif kind == fr.KIND_DATA and seq == self.expected_seq:
                self.accepted += len(payload)
                self.accepted_seqs.append(seq)
                self.expected_seq += 1
                self.progress = self.accepted / self.total
            elif kind == fr.KIND_END and seq == self.expected_seq:
                if self.drop_end > 0:
                    self.drop_end -= 1
                    return
                self.status = "error" if self.fail_finalize else "done"
                self.progress = 1.0 if not self.fail_finalize else None


def wait_until(pred, timeout=5.0, step=0.01):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(step)
    return False


def expected_text(files):
    """(набираемый текст без «финиша», архив, строка кадра «финиш»)."""
    zb = archive.build_zip(files)
    frames = fr.build_frames(zb, archive.sha256_bytes(zb))
    lines = [fr.encode_frame(s, k, p) for (s, k, p) in frames]
    finish = fr.encode_frame(frames[-1][0] + 1, fr.KIND_FINISH, b"")
    return "".join(line + "\n" for line in lines), zb, finish


def typed_data_seqs(stand):
    """seq кадров данных в том порядке, как их набирали (все прогоны)."""
    seqs = []
    for line in "".join(stand.typed).split("\n"):
        parsed = fr.decode_line(line)
        if parsed and parsed[1] == fr.KIND_DATA:
            seqs.append(parsed[0])
    return seqs


class TestSenderOnStand(unittest.TestCase):
    def setUp(self):
        self.files = [("a.bin", random.Random(1).randbytes(8600))]   # с манифестом ≈ 8,9 КБ — 3 кадра
        self.want, self.zb, self.finish_line = expected_text(self.files)
        self.want_closed = self.want + self.finish_line + "\n"   # передача с закрытием лица
        self.senders = []

    def tearDown(self):
        for s in self.senders:
            s.stop()
            s._thread.join(timeout=5)
        sd.window, sd.vision = _REAL_WINDOW, _REAL_VISION

    def _start(self, stand, files=None):
        sd.window = sd.vision = stand
        s = sd.Sender()
        self.senders.append(s)
        ok, msg = s.start(files or self.files, "Fake", delay=0.0)
        self.assertTrue(ok, msg)
        return s

    def _wait(self, s, *statuses, timeout=15):
        ok = wait_until(lambda: s.get_state()["status"] in statuses, timeout)
        st = s.get_state()
        self.assertTrue(ok, f"статус не дошёл до {statuses}: {st}")
        return st

    def _pause_mid_frame(self, s, stand):
        self.assertTrue(wait_until(lambda: len(stand.typed) > 500), "набор не начался")
        stand.escape = True                       # пользователь нажал Esc посреди кадра
        self._wait(s, "paused", timeout=3)
        stand.escape = False
        stand.char_delay = 0.0
        frozen = (len(stand.typed), list(stand.events))
        time.sleep(0.4)
        # на паузе — ни снимков; из «полёта» могло доехать не больше одного символа
        self.assertLessEqual(len(stand.typed) - frozen[0], 1, stand.events)
        self.assertEqual(stand.events, frozen[1])
        frozen2 = len(stand.typed)
        time.sleep(0.2)
        self.assertEqual(len(stand.typed), frozen2)                  # дальше — тишина

    def test_one_confirmation_per_frame(self):
        stand = FakeStand()
        s = self._start(stand)
        st = self._wait(s, "done")
        self.assertEqual(st["total_frames"], 5)
        self.assertEqual(st["note"], "")                     # свежая передача — без докачки
        self.assertEqual("".join(stand.typed), self.want_closed)
        # якорь (снимок) → заголовок → снимок (статус «приём») → снимок
        # (перепривязка якоря после заголовка — лицо ПК сменилось) → кадры ×3 →
        # конец → «финиш» + два пустых чтения (лицо приёма убрано)
        self.assertEqual([k for (k, _) in stand.events],
                         ["capture", "type", "capture", "capture"] + ["type", "capture"] * 3
                         + ["type", "capture"] + ["type", "capture", "capture"])
        self.assertEqual(stand.clicks, 1)
        self.assertEqual(stand.status, "idle")               # приёмник вернулся в ожидание

    def test_esc_pauses_and_resume_reclicks_anchor(self):
        stand = FakeStand()
        stand.slow_seqs, stand.char_delay = {1}, 0.0003
        s = self._start(stand)
        self._pause_mid_frame(s, stand)
        stand.covered = True                      # пользователь ушёл в другое окно (кнопка «Продолжить»)
        clicks = stand.clicks
        s.resume()
        self._wait(s, "done")
        self.assertEqual(stand.clicks, clicks + 1)          # после паузы — снова клик по якорю
        self.assertEqual("".join(stand.typed), self.want_closed)  # ни символ не потерян и не повторен

    def test_covered_window_keeps_pause(self):
        stand = FakeStand()
        stand.activate_ok = False                 # вывести окно вперёд не удалось
        stand.slow_seqs, stand.char_delay = {1}, 0.0003
        s = self._start(stand)
        self._pause_mid_frame(s, stand)
        stand.covered = True                      # пользователь ушёл в другое окно
        s.resume()
        st = self._wait(s, "paused", timeout=6)   # вывести окно не вышло — остались на паузе с подсказкой
        self.assertIn("перекрыто", st["message"])
        stand.covered = False                     # пользователь открыл окно-цель сам
        s.resume()
        self._wait(s, "done")
        self.assertEqual("".join(stand.typed), self.want_closed)

    def test_stop_aborts_and_resend_resumes(self):
        files = [("big.bin", random.Random(3).randbytes(15000))]   # 5 кадров данных
        stand = FakeStand()
        stand.slow_seqs, stand.char_delay = {4, 5}, 0.0003   # первые кадры мгновенно, дальше — медленно
        s = self._start(stand, files)
        self.assertTrue(wait_until(lambda: len(stand.accepted_seqs) >= 3), "первые кадры не приняты")
        s.stop()
        stand.char_delay = 0.0
        st = self._wait(s, "stopped", timeout=3)
        self.assertTrue(st["message"].startswith("Остановлено"), st)
        frozen = len(stand.typed)
        time.sleep(0.3)
        self.assertEqual(len(stand.typed), frozen)
        self.assertFalse(s.is_busy())

        # те же файлы снова — докачка: подтверждённые кадры не набираются
        stand.typed.clear()
        ok, msg = s.start(files, "Fake", delay=0.0)
        self.assertTrue(ok, msg)
        st_done = self._wait(s, "done")
        seqs = typed_data_seqs(stand)
        self.assertGreater(seqs[0], 1, seqs)
        self.assertEqual(stand.accepted_seqs, [1, 2, 3, 4, 5])
        self.assertEqual(seqs, stand.accepted_seqs[seqs[0] - 1:])
        self.assertIn("старт с кадра 2", st_done["note"])   # видно пользователю всю передачу

    def test_resume_rounds_pixels_safely(self):
        # бар квантован пикселями: 3 кадра из 5 прочитаны как 74,67 % вместо 74,69 % —
        # округление вниз не должно сбрасывать докачку на кадр назад
        files = [("big.bin", random.Random(42).randbytes(12000))]
        _, zb, _ = expected_text(files)
        stand = FakeStand(resumed_frames=3)
        stand.total = len(zb)
        stand.progress = 0.7467
        s = self._start(stand, files)
        self._wait(s, "done")
        self.assertEqual(typed_data_seqs(stand)[0], 2, typed_data_seqs(stand))

    def test_stale_bar_is_not_trusted(self):
        files = [("big.bin", random.Random(4).randbytes(60000))]   # 20 кадров данных
        stand = FakeStand(stale_reads=1)
        stand.status, stand.progress, stand.total = "receiving", 0.6, 1   # на экране — полоса прошлой передачи
        s = self._start(stand, files)
        self._wait(s, "done")
        self.assertEqual(typed_data_seqs(stand), list(range(1, 21)))     # начали с 1-го кадра

    def test_resume_from_partial_progress(self):
        files = [("big.bin", random.Random(4).randbytes(60000))]
        _, zb, _ = expected_text(files)
        stand = FakeStand(resumed_frames=12)      # у приёмника уже есть 12 кадров этой передачи
        stand.total = len(zb)
        stand.progress = stand.accepted / stand.total
        s = self._start(stand, files)
        self._wait(s, "done")
        seqs = typed_data_seqs(stand)
        self.assertEqual(seqs[0], 11, seqs)       # 12 подтверждённых минус запас в 1 кадр
        self.assertEqual(seqs, list(range(11, 21)))
        self.assertEqual(stand.accepted_seqs, list(range(1, 21)))

    def test_pause_freezes_clock(self):
        s = sd.Sender()
        s.state["status"] = sd.STATUS_RUNNING
        before = s._clock()
        s.pause()
        time.sleep(0.25)
        s.resume()
        self.assertLess(s._clock() - before, 0.05)   # таймауты на паузе не тикают

    def _run_with_end_drop(self, drop_end):
        stand = FakeStand()
        stand.drop_end = drop_end
        old = sd.END_TIMEOUT_S
        sd.END_TIMEOUT_S = 0.3
        try:
            s = self._start(stand)
            return stand, self._wait(s, "done", "error")
        finally:
            sd.END_TIMEOUT_S = old

    def _end_lines(self, stand):
        return [ln for ln in "".join(stand.typed).split("\n")
                if (fr.decode_line(ln) or (0, 0))[1] == fr.KIND_END]

    def test_end_frame_is_retried(self):
        stand, st = self._run_with_end_drop(drop_end=2)   # два первых «конца» потерялись
        self.assertEqual(st["status"], "done", st)
        self.assertEqual(len(self._end_lines(stand)), 3)
        # данные набраны один раз, повторялся только короткий кадр «конец»
        end_line = self._end_lines(stand)[0]
        self.assertEqual("".join(stand.typed), self.want + (end_line + "\n") * 2 + self.finish_line + "\n")

    def test_end_frame_gives_up_after_retries(self):
        stand, st = self._run_with_end_drop(drop_end=99)
        self.assertEqual(st["status"], "error", st)
        self.assertIn("не подтвердил завершение", st["message"])
        self.assertEqual(len(self._end_lines(stand)), 1 + sd.END_RETRIES)
        self.assertNotIn(self.finish_line, "".join(stand.typed))   # приёмник не финализировал — закрытия нет

    def test_error_chip_closes_receive_face(self):
        stand = FakeStand()
        stand.fail_finalize = True          # «конец» дошёл, но проверка/распаковка упала
        s = self._start(stand)
        st = self._wait(s, "error")
        self.assertIn("ошибке", st["message"], st)
        self.assertEqual("".join(stand.typed), self.want + self.finish_line + "\n")  # «финиш» отправлен
        self.assertEqual(stand.status, "idle")             # лицо приёма не зависло


if __name__ == "__main__":
    unittest.main()

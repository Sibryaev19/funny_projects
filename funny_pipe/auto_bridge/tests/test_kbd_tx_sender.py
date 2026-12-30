"""Передатчик на фейковом стенде: подтверждение на кадр, пауза по Esc, стоп, устойчивый бар.

FakeStand — окно-цель и приёмник в одном объекте: набранное сразу разбирается
как кадры, статус и прогресс выдаются как «снимок экрана». Аппаратура не нужна.
"""

import json
import random
import threading
import time
import unittest
from contextlib import contextmanager

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from protocol import archive, frames as fr
from laptop import kbd_tx as sd


@contextmanager
def patched(**kw):
    """Временно подменить константы модуля kbd_tx (тайминги в тестах)."""
    old = {k: getattr(sd, k) for k in kw}
    for k, v in kw.items():
        setattr(sd, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            setattr(sd, k, v)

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


class DropFirstHeaderStand(FakeStand):
    """Первый заголовок потерян (гонка фокуса): приёмник его не видит."""

    def __init__(self):
        super().__init__()
        self._dropped = False

    def feed(self, line):
        parsed = fr.decode_line(line)
        if parsed and parsed[1] == fr.KIND_HEADER and not self._dropped:
            self._dropped = True
            return
        super().feed(line)


class DropAllHeadersStand(FakeStand):
    """Заголовок не доходит никогда — проверяем предел попыток."""

    def feed(self, line):
        parsed = fr.decode_line(line)
        if parsed and parsed[1] == fr.KIND_HEADER:
            return
        super().feed(line)


class DropFirstDataStand(FakeStand):
    """Первый кадр данных потерян (потеря символов / переполнение)."""

    def __init__(self):
        super().__init__()
        self._dropped = False

    def feed(self, line):
        parsed = fr.decode_line(line)
        if parsed and parsed[1] == fr.KIND_DATA and not self._dropped:
            self._dropped = True
            return
        super().feed(line)


def wait_until(pred, timeout=5.0, step=0.01):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(step)
    return False


def expected_text(files):
    """(набираемый текст без «финиша», архив, строка кадра «финиш»).

    Каждая строка протокола идёт с явной границей — пустой строкой (Enter)
    перед ней; перед заголовком — две пустые строки (Enter-Enter)."""
    zb = archive.build_zip(files)
    frames = fr.build_frames(zb, archive.sha256_bytes(zb))
    lines = [fr.encode_frame(s, k, p) for (s, k, p) in frames]
    finish = fr.encode_frame(frames[-1][0] + 1, fr.KIND_FINISH, b"")
    text = "\n\n" + lines[0] + "\n" + "".join("\n" + ln + "\n" for ln in lines[1:])
    return text, zb, finish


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
        self.want_closed = self.want + "\n" + self.finish_line + "\n"   # передача с закрытием лица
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
        # якорь (снимок) → заголовок (2 пустые строки + строка) → снимок (статус
        # «приём») → снимок (перепривязка якоря после заголовка — лицо ПК
        # сменилось) → кадры ×3 (граница + строка + снимок) → конец → «финиш»
        # + два пустых чтения (лицо приёма убрано)
        self.assertEqual([k for (k, _) in stand.events],
                         ["capture", "type", "type", "type", "capture", "capture"]
                         + ["type", "type", "capture"] * 3
                         + ["type", "type", "capture"]
                         + ["type", "type", "capture", "capture"])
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
        self.assertEqual("".join(stand.typed),
                         self.want + ("\n" + end_line + "\n") * 2
                         + "\n" + self.finish_line + "\n")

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
        self.assertEqual("".join(stand.typed),
                         self.want + "\n" + self.finish_line + "\n")  # «финиш» отправлен
        self.assertEqual(stand.status, "idle")             # лицо приёма не зависло

    def test_header_is_retried_with_fresh_click(self):
        stand = DropFirstHeaderStand()      # первый заголовок потерян (фокус ещё не дошёл)
        with patched(HEADER_TIMEOUT_S=0.2, DRAIN_QUIET_S=0.02, DRAIN_MAX_S=0.5,
                     _AFTER_CLICK_S=0.01):
            s = self._start(stand)
            st = self._wait(s, "done")
        self.assertEqual(st["status"], "done", st)
        header_line = fr.encode_frame(*fr.build_frames(self.zb, archive.sha256_bytes(self.zb))[0])
        header_block = "\n\n" + header_line + "\n"
        body = self.want[len(header_block):] + "\n" + self.finish_line + "\n"
        # заголовок напечатан дважды (дубль приёмнику безвреден), дальше — как обычно
        self.assertEqual("".join(stand.typed), header_block + header_block + body)
        self.assertEqual(stand.clicks, 2)                  # повтор заново кликнул якорь

    def test_header_gives_up_after_attempts(self):
        stand = DropAllHeadersStand()
        with patched(HEADER_TIMEOUT_S=0.15, DRAIN_QUIET_S=0.02, DRAIN_MAX_S=0.3,
                     _AFTER_CLICK_S=0.01):
            s = self._start(stand)
            st = self._wait(s, "error")
        self.assertIn("не ответил на заголовок", st["message"], st)
        headers = [ln for ln in "".join(stand.typed).split("\n")
                   if (fr.decode_line(ln) or (0, -1))[1] == fr.KIND_HEADER]
        self.assertEqual(len(headers), sd.HEADER_ATTEMPTS)
        self.assertEqual(stand.clicks, sd.HEADER_ATTEMPTS)

    def test_frame_retry_drains_and_slows_pace(self):
        files = [("one.bin", random.Random(21).randbytes(1100))]   # один кадр данных
        stand = DropFirstDataStand()
        with patched(FRAME_TIMEOUT_S=0.2, DRAIN_QUIET_S=0.02, DRAIN_MAX_S=0.5,
                     _AFTER_CLICK_S=0.01, PACE_MIN_S=0.0002):
            s = self._start(stand, files)
            st = self._wait(s, "done")
        self.assertEqual(st["status"], "done", st)
        self.assertEqual(typed_data_seqs(stand), [1, 1])   # кадр напечатан повторно
        self.assertGreater(s._pace, 0.0)                   # пейсер замедлил темп
        self.assertEqual(st["delay"], round(s._pace, 6))   # применяемый темп виден в состоянии
        self.assertEqual(stand.clicks, 2)                  # повтор заново кликнул якорь

    def test_pacer_learns_and_resets(self):
        s = sd.Sender()
        s._req_delay, s._pace = 0.0005, 0.0005
        s._slow_down()
        self.assertEqual(s._pace, 0.001)                   # шаг вниз, не ниже PACE_MIN_S
        self.assertEqual(s._initial_pace(0.0005), 0.001)   # помнит подбор для того же delay
        self.assertEqual(s._initial_pace(0.002), 0.002)    # другой delay — сброс
        s._pace = 0.001
        s._note_pacing(chars=1000, typing_s=0.9, latency_s=2.5)   # очередь копится — тормозим
        self.assertGreater(s._pace, 0.001)
        # обычный оверхед SendInput (0.9 с на 1000 симв. при 0.001) — не повод тормозить
        s._req_delay = 0.001
        s._pace = 0.001
        s._note_pacing(chars=1000, typing_s=0.9, latency_s=0.3)
        self.assertEqual(s._pace, 0.001)
        # набор тормозил (2 с на 1000 симв. при 0.001): новый темп — фактическое
        # время на символ за вычетом накладных (2 − 0.3 = 1.7 мс)
        s._note_pacing(chars=1000, typing_s=2.0, latency_s=0.3)
        self.assertAlmostEqual(s._pace, 0.0017, places=4)
        # чистый кадр — шаг обратно к пользовательскому темпу (потолок)
        s._req_delay = 0.0005
        s._pace = 0.002
        s._note_pacing(chars=1000, typing_s=2.2, latency_s=0.2)
        self.assertAlmostEqual(s._pace, 0.0016, places=4)
        # терпение на подтверждение растёт, когда набор тормозил
        s._pace = 0.0005
        self.assertEqual(s._frame_timeout(chars=4000, typing_s=2.1), sd.FRAME_TIMEOUT_S)
        self.assertGreaterEqual(s._frame_timeout(chars=4000, typing_s=9.0),
                                sd.FRAME_TIMEOUT_S * 2)


if __name__ == "__main__":
    unittest.main()

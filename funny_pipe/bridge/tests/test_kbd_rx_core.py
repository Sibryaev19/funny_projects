"""Тесты логики приёмника: сборка, дубли/битые строки, докачка после рестарта."""

import random
import tempfile
import unittest
from pathlib import Path

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from protocol import archive, frames as fr
from pc.kbd_rx import (ReceiverCore, STATUS_DONE, STATUS_ERROR, STATUS_IDLE,
                       STATUS_RECEIVING)

# big.bin не сжимается — архив занимает несколько кадров по 3 КБ
FILES = [("a.txt", b"hello world" * 10), ("sub/dir/b.bin", bytes(range(256)) * 2),
         ("big.bin", random.Random(7).randbytes(12000))]
OTHER_FILES = [("other.bin", bytes(range(128)) * 3)]


def make_frames(files):
    zb = archive.build_zip(files)
    sha = archive.sha256_bytes(zb)
    return zb, [fr.encode_frame(s, k, p) for (s, k, p) in fr.build_frames(zb, sha)]


def feed_lines(core, lines):
    text = "\n".join(lines) + "\n"
    for i in range(0, len(text), 37):  # батчи режут строки как страница
        core.feed(text[i:i + 37])


def extracted_dirs(dest):
    return sorted(p for p in Path(dest).iterdir() if p.is_dir() and p.name.startswith("transfer_"))


class TestReceiverCore(unittest.TestCase):
    def test_full_transfer(self):
        with tempfile.TemporaryDirectory() as tmp:
            core = ReceiverCore(tmp)
            zb, lines = make_frames(FILES)
            feed_lines(core, lines)
            st = core.get_state()
            self.assertEqual(st["status"], STATUS_DONE, st)
            self.assertEqual(st["progress"], 1.0)
            self.assertEqual(st["received"], len(zb))
            dirs = extracted_dirs(tmp)
            self.assertEqual(len(dirs), 1)
            self.assertEqual((dirs[0] / "a.txt").read_bytes(), FILES[0][1])
            self.assertEqual((dirs[0] / "sub/dir/b.bin").read_bytes(), FILES[1][1])
            self.assertFalse((dirs[0] / archive.MANIFEST_NAME).exists())
            self.assertFalse((Path(tmp) / ".incoming").exists())

    def test_finish_resets_to_idle(self):
        with tempfile.TemporaryDirectory() as tmp:
            core = ReceiverCore(tmp)
            zb, lines = make_frames(FILES)
            feed_lines(core, lines)
            self.assertEqual(core.get_state()["status"], STATUS_DONE)
            # АРМ подтвердил результат: приёмник вернулся в ожидание (лицо отдачи)
            feed_lines(core, [fr.encode_frame(len(lines), fr.KIND_FINISH, b"")])
            self.assertEqual(core.get_state()["status"], STATUS_IDLE)
            # повтор «финиша» безвреден
            feed_lines(core, [fr.encode_frame(len(lines), fr.KIND_FINISH, b"")])
            self.assertEqual(core.get_state()["status"], STATUS_IDLE)
            # новая передача после финиша начинается с чистого листа
            _, other = make_frames(OTHER_FILES)
            feed_lines(core, other[:2])   # заголовок + первый кадр новой передачи
            self.assertEqual(core.get_state()["status"], STATUS_RECEIVING)

    def test_finish_during_receiving_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            core = ReceiverCore(tmp)
            _, lines = make_frames(FILES)
            feed_lines(core, lines[:2])   # заголовок + первый кадр
            feed_lines(core, [fr.encode_frame(len(lines), fr.KIND_FINISH, b"")])
            st = core.get_state()
            self.assertEqual(st["status"], STATUS_RECEIVING, st)
            self.assertGreater(st["received"], 0)
        with tempfile.TemporaryDirectory() as tmp:
            core = ReceiverCore(tmp)
            _, lines = make_frames(FILES)
            sequence = [lines[0], lines[1], lines[1]]  # заголовок, кадр 1, дубль кадра 1
            bad = lines[2][:50] + ("A" if lines[2][50] != "A" else "B") + lines[2][51:]
            sequence += [bad, lines[2], lines[2]]      # битая строка, затем верный кадр
            sequence += lines[3:-1] + [lines[-1], lines[-1]]  # хвост + дубль конца
            feed_lines(core, sequence)
            st = core.get_state()
            self.assertEqual(st["status"], STATUS_DONE, st)
            self.assertGreaterEqual(st["dropped_lines"], 1)
            self.assertEqual(len(extracted_dirs(tmp)), 1)

    def test_gap_ignored_until_retransmit(self):
        with tempfile.TemporaryDirectory() as tmp:
            core = ReceiverCore(tmp)
            zb, lines = make_frames(FILES)
            self.assertGreaterEqual(len(lines), 4)
            # кадр 2 приходит раньше кадра 1 -> игнорируется; потом норм. порядок
            feed_lines(core, [lines[0], lines[2], lines[1], lines[2]] + lines[3:])
            st = core.get_state()
            self.assertEqual(st["status"], STATUS_DONE, st)

    def test_resume_after_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            zb, lines = make_frames(FILES)
            num_data = len(lines) - 2
            self.assertGreaterEqual(num_data, 3)
            core1 = ReceiverCore(tmp)
            feed_lines(core1, lines[:3])  # заголовок + 2 кадра данных
            mid = core1.get_state()
            self.assertEqual(mid["status"], STATUS_RECEIVING)
            two_frames = sum(len(fr.decode_line(ln)[2]) for ln in lines[1:3])
            self.assertGreater(two_frames, 4096)  # строка длиннее старого лимита 512 — и доходит
            self.assertEqual(mid["received"], two_frames)

            # «рестарт» бэкенда
            core2 = ReceiverCore(tmp)
            feed_lines(core2, [lines[0]])  # тот же заголовок
            resumed = core2.get_state()
            self.assertEqual(resumed["status"], STATUS_RECEIVING)
            self.assertEqual(resumed["received"], two_frames)
            self.assertAlmostEqual(resumed["progress"], two_frames / len(zb), places=4)

            # повтор кадра 2 (дубль, отбрасывается) + остаток
            feed_lines(core2, lines[2:])
            st = core2.get_state()
            self.assertEqual(st["status"], STATUS_DONE, st)
            self.assertEqual(st["received"], len(zb))
            dirs = extracted_dirs(tmp)
            self.assertEqual(len(dirs), 1)
            self.assertEqual((dirs[0] / "sub/dir/b.bin").read_bytes(), FILES[1][1])

    def test_new_header_resets_progress(self):
        with tempfile.TemporaryDirectory() as tmp:
            core = ReceiverCore(tmp)
            _, lines_a = make_frames(FILES)
            feed_lines(core, lines_a[:2])  # частично приняли A
            self.assertGreater(core.get_state()["received"], 0)
            _, lines_b = make_frames(OTHER_FILES)
            feed_lines(core, lines_b)
            st = core.get_state()
            self.assertEqual(st["status"], STATUS_DONE, st)
            dirs = extracted_dirs(tmp)
            self.assertEqual(len(dirs), 1)
            self.assertEqual((dirs[0] / "other.bin").read_bytes(), OTHER_FILES[0][1])

    def test_incomplete_end_is_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            core = ReceiverCore(tmp)
            _, lines = make_frames(FILES)
            # конец приходит с ожидаемым seq, но данных не хватает -> ошибка проверки
            early_end = fr.encode_frame(2, fr.KIND_END, b"")
            feed_lines(core, [lines[0], lines[1], early_end])
            st = core.get_state()
            self.assertEqual(st["status"], STATUS_ERROR, st)
            self.assertEqual(extracted_dirs(tmp), [])
            self.assertFalse((Path(tmp) / ".incoming").exists())

    def test_abort_resets_line_buf(self):
        # «✕ Отменить приём» — граница передачи: недошедший хвост строки не
        # должен склеиться с заголовком следующей передачи
        with tempfile.TemporaryDirectory() as tmp:
            core = ReceiverCore(tmp)
            _, lines = make_frames(FILES)
            core.feed("eyJzIjo5")          # хвост прерванной строки
            core.abort()
            feed_lines(core, lines)
            self.assertEqual(core.get_state()["status"], STATUS_DONE)

    def test_leading_blank_line_flushes_tail(self):
        # правило передатчика: заголовок начинается с Enter-Enter — первая
        # пустая строка закрывает недошедший хвост как битую строку
        with tempfile.TemporaryDirectory() as tmp:
            core = ReceiverCore(tmp)
            _, lines = make_frames(FILES)
            core.feed("eyJzIjo5")          # хвост от прерванной строки
            core.feed("\n" + lines[0] + "\n")   # Enter-граница + заголовок
            st = core.get_state()
            self.assertEqual(st["status"], STATUS_RECEIVING, st)
            self.assertEqual(st["dropped_lines"], 1)   # хвост ушёл как битая строка


if __name__ == "__main__":
    unittest.main()

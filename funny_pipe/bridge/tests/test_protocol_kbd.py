"""Юнит-тесты протокола: алфавит, кадры, zip/манифест/безопасная распаковка."""

import base64
import io
import json
import struct
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from protocol import alphabet, archive, frames as fr


class TestAlphabet(unittest.TestCase):
    def test_roundtrip_every_symbol(self):
        self.assertEqual(len(alphabet.ALPHABET), 64)
        for ch in alphabet.ALPHABET:
            scan, shift = alphabet.char_to_key(ch)
            code = alphabet.SCAN_TO_CODE[scan]
            self.assertEqual(alphabet.event_to_char(code, shift), ch, f"символ {ch!r}")

    def test_enter_and_unknown(self):
        self.assertEqual(alphabet.event_to_char("Enter", False), "\n")
        self.assertEqual(alphabet.event_to_char("NumpadEnter", False), "\n")
        self.assertIsNone(alphabet.event_to_char("ShiftLeft", True))
        self.assertIsNone(alphabet.event_to_char("Digit1", True))
        self.assertIsNone(alphabet.event_to_char("Equal", False))
        self.assertIsNone(alphabet.event_to_char("Slash", True))
        self.assertIsNone(alphabet.event_to_char("Space", False))

    def test_rejects_foreign_symbol(self):
        with self.assertRaises(ValueError):
            alphabet.char_to_key("!")


class TestFrames(unittest.TestCase):
    def test_frame_roundtrip(self):
        for payload in (b"", b"A", b"x" * 126, b"y" * (fr.FRAME_PAYLOAD - 1), b"z" * fr.FRAME_PAYLOAD):
            line = fr.encode_frame(5, fr.KIND_DATA, payload)
            self.assertNotIn("=", line)                      # «=» не набрать
            self.assertEqual(len(line) % 4, 0)
            self.assertLessEqual(len(line), fr.MAX_LINE_LEN)
            seq, kind, got = fr.decode_line(line)
            self.assertEqual((seq, kind, got), (5, fr.KIND_DATA, payload))

    def test_small_data_short_line(self):
        full = fr.encode_frame(1, fr.KIND_DATA, b"z" * fr.FRAME_PAYLOAD)
        self.assertEqual(len(full), fr.MAX_LINE_LEN)
        self.assertLess(len(fr.encode_frame(1, fr.KIND_DATA, b"z" * 500)), len(full) // 4)

    def test_finish_frame_roundtrip(self):
        line = fr.encode_frame(9, fr.KIND_FINISH, b"")
        self.assertNotIn("=", line)
        self.assertEqual(fr.decode_line(line), (9, fr.KIND_FINISH, b""))

    def test_old_126_byte_frame_decodes(self):
        # кадры прежнего формата (ровно 180 символов) новый приёмник понимает
        head = struct.pack(">HBH", 7, fr.KIND_DATA, 126)
        body = bytes(range(126))
        raw = head + body + struct.pack(">I", zlib.crc32(head + body) & 0xFFFFFFFF)
        line = base64.b64encode(raw).decode("ascii")
        self.assertEqual(len(line), 180)
        self.assertEqual(fr.decode_line(line), (7, fr.KIND_DATA, body))

    def test_payload_too_large(self):
        with self.assertRaises(ValueError):
            fr.encode_frame(1, fr.KIND_DATA, b"x" * (fr.FRAME_PAYLOAD + 1))

    def test_bad_lines(self):
        line = fr.encode_frame(1, fr.KIND_DATA, b"hello")
        self.assertIsNone(fr.decode_line(line[:-1]))            # другая длина
        self.assertIsNone(fr.decode_line(line[:10]))            # обрезана
        full = fr.encode_frame(1, fr.KIND_DATA, b"x" * fr.FRAME_PAYLOAD)
        self.assertIsNone(fr.decode_line(full + full))          # длиннее любого кадра
        broken = line[:10] + ("A" if line[10] != "A" else "B") + line[11:]
        self.assertIsNone(fr.decode_line(broken))               # битые данные -> CRC
        self.assertIsNone(fr.decode_line("!" * 180))            # не алфавит

    def test_build_frames(self):
        data = bytes(range(256)) + b"\x00" * 44  # 300 байт — один кадр
        h = archive.sha256_bytes(data)
        frames = fr.build_frames(data, h)
        self.assertEqual(len(frames), 1 + 1 + 1)
        self.assertEqual(frames[0][0], 0)
        self.assertEqual(frames[0][1], fr.KIND_HEADER)
        self.assertEqual(frames[-1][1], fr.KIND_END)
        hdr = json.loads(frames[0][2].decode("utf-8"))
        self.assertEqual(hdr["s"], len(data))
        self.assertEqual(hdr["h"], h)
        collected = b"".join(p for (_, k, p) in frames if k == fr.KIND_DATA)
        self.assertEqual(collected, data)

    def test_build_frames_splits_by_3kb(self):
        data = bytes(range(256)) * 30  # 7680 байт — три кадра
        frames = fr.build_frames(data, archive.sha256_bytes(data))
        self.assertEqual([k for (_, k, _) in frames],
                         [fr.KIND_HEADER, fr.KIND_DATA, fr.KIND_DATA, fr.KIND_DATA, fr.KIND_END])
        self.assertEqual([len(p) for (_, k, p) in frames if k == fr.KIND_DATA],
                         [fr.FRAME_PAYLOAD, fr.FRAME_PAYLOAD, len(data) - 2 * fr.FRAME_PAYLOAD])
        collected = b"".join(p for (_, k, p) in frames if k == fr.KIND_DATA)
        self.assertEqual(collected, data)


class TestArchive(unittest.TestCase):
    def test_build_and_extract(self):
        files = [("hello.txt", b"hello world"), ("sub/dir/data.bin", bytes(range(256)))]
        zb = archive.build_zip(files)
        with tempfile.TemporaryDirectory() as tmp:
            folder = archive.extract_zip(zb, tmp)
            self.assertTrue(folder.parent == Path(tmp))
            self.assertTrue(folder.name.startswith("transfer_"))
            self.assertEqual((folder / "hello.txt").read_bytes(), b"hello world")
            self.assertEqual((folder / "sub/dir/data.bin").read_bytes(), bytes(range(256)))
            self.assertFalse((folder / archive.MANIFEST_NAME).exists())

    def test_build_rejects_unsafe(self):
        for bad in ("../evil.txt", "C:\\evil.txt", "/abs.txt", "a/../../b", "", "c:stream"):
            with self.assertRaises(ValueError, msg=bad):
                archive.build_zip([(bad, b"x")])

    def test_build_is_deterministic(self):
        files = [("a.txt", b"hello"), ("sub/b.bin", bytes(range(256)))]
        self.assertEqual(archive.build_zip(files), archive.build_zip(files))

    def _make_zip(self, files, manifest):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for rel, data in files.items():
                zf.writestr(rel, data)
            zf.writestr(archive.MANIFEST_NAME, json.dumps(manifest))
        return buf.getvalue()

    def test_extract_rejects_zip_slip(self):
        evil_manifest = {"v": 1, "files": [{"p": "../evil.txt", "s": 1, "h": archive.sha256_bytes(b"x")}]}
        zb = self._make_zip({"../evil.txt": b"x"}, evil_manifest)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                archive.extract_zip(zb, tmp)
            self.assertFalse((Path(tmp) / "evil.txt").exists())
            self.assertFalse(any(Path(tmp).iterdir()))

    def test_extract_verifies_hashes(self):
        good = {"a.txt": b"hello"}
        manifest = {"v": 1, "files": [{"p": "a.txt", "s": 5, "h": archive.sha256_bytes(b"hello")}]}
        zb = self._make_zip({"a.txt": b"HELLO"}, manifest)  # подмена содержимого
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                archive.extract_zip(zb, tmp)
            self.assertFalse(any(Path(tmp).iterdir()), "папка должна быть удалена при ошибке")

    def test_extract_requires_manifest(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("a.txt", b"x")
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                archive.extract_zip(buf.getvalue(), tmp)


if __name__ == "__main__":
    unittest.main()

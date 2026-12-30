"""Состояние и логика приёмника: сборка кадров, прогресс, докачка, распаковка."""

import hashlib
import json
import os
import shutil
import threading
from pathlib import Path

from protocol import archive, auto_proto, frames as fr

STATUS_IDLE = "idle"
STATUS_RECEIVING = "receiving"
STATUS_DONE = "done"
STATUS_ERROR = "error"


class ReceiverCore:
    def __init__(self, default_destination):
        self.lock = threading.RLock()
        self.destination = Path(default_destination)
        self.destination.mkdir(parents=True, exist_ok=True)
        self._line_buf = ""
        self.dropped_lines = 0
        self.auto_mode = False
        self.on_auto_batch = None    # callable(items: list[dict])
        self.on_ctrl = None          # callable(ctrl: dict)
        self.frame_jump = 0          # авто-режим: номер кадра из цифр-строки
        self.frame_jump_n = 0
        self._clear_memory()

    # ---------- внутреннее состояние ----------

    def _clear_memory(self):
        self.status = STATUS_IDLE
        self.message = "Ожидание передачи"
        self.progress = 0.0
        self.header = None
        self.accepted_frames = 0
        self.accepted_bytes = 0
        self.expected_seq = 1
        self._data = bytearray()
        self._line_buf = ""      # недошедший хвост строки не переживает границу передачи
        self._auto_header = None
        self._auto_data = bytearray()
        self._auto_accepted = 0
        self._auto_expected_seq = 1

    def _clear_auto_partial(self):
        self._auto_header = None
        self._auto_data = bytearray()
        self._auto_accepted = 0
        self._auto_expected_seq = 1

    def set_auto_mode(self, on: bool):
        """Переключение ручной/авто приёмки: сброс состояния без потери счётчиков."""
        with self.lock:
            self.auto_mode = bool(on)
            self._clear_memory()

    def _incoming(self) -> Path:
        return self.destination / ".incoming"

    def _state_path(self) -> Path:
        return self._incoming() / "state.json"

    def _data_path(self) -> Path:
        return self._incoming() / "data.bin"

    def _save_state(self):
        inc = self._incoming()
        inc.mkdir(parents=True, exist_ok=True)
        st = {
            "header": self.header,
            "accepted_frames": self.accepted_frames,
            "accepted_bytes": self.accepted_bytes,
        }
        tmp = self._state_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._state_path())

    def _clear_incoming(self):
        shutil.rmtree(self._incoming(), ignore_errors=True)

    def abort(self) -> dict:
        """«✕ Отменить приём» (кнопка на лице приёма ВАРМ): сброс приёмника
        и удаление частичного файла. Дальнейшие данные АРМ без нового
        заголовка отбрасываются — передатчик увидит пропажу подтверждений."""
        self._clear_memory()
        self._clear_incoming()
        return self.get_state()

    def _init_new_partial(self):
        self._clear_incoming()
        inc = self._incoming()
        inc.mkdir(parents=True, exist_ok=True)
        self._data_path().write_bytes(b"")
        self.accepted_frames = 0
        self.accepted_bytes = 0
        self.expected_seq = 1
        self._data = bytearray()
        self._save_state()

    def _try_load_partial(self, hdr) -> bool:
        sp, dp = self._state_path(), self._data_path()
        if not sp.exists() or not dp.exists():
            return False
        try:
            st = json.loads(sp.read_text(encoding="utf-8"))
            saved_hdr = st.get("header") or {}
            if saved_hdr.get("h") != hdr["h"] or saved_hdr.get("s") != hdr["s"]:
                return False
            data = dp.read_bytes()
            af = int(st.get("accepted_frames", 0))
            if len(data) != int(st.get("accepted_bytes", -1)):
                return False
            if len(data) > hdr["s"] or af < 0:
                return False
            self._data = bytearray(data)
            self.accepted_frames = af
            self.accepted_bytes = len(data)
            self.expected_seq = 1 + af
            return True
        except Exception:
            return False

    # ---------- обработка входа ----------

    def feed(self, text: str):
        """Текст символов от страницы (строки разделены '\\n')."""
        with self.lock:
            if not isinstance(text, str) or not text:
                return
            self._line_buf += text
            while "\n" in self._line_buf:
                line, self._line_buf = self._line_buf.split("\n", 1)
                line = line.strip()
                if line:
                    self._process_line(line)
            if len(self._line_buf) > fr.MAX_LINE_LEN:  # потеряли разделитель — сбрасываем хвост
                self.dropped_lines += 1
                self._line_buf = ""

    def _process_line(self, line: str):
        # авто-режим: короткая строка из цифр — просьба показать кадр N (fallback)
        if self.auto_mode and line.isdigit() and 1 <= len(line) <= 6:
            self.frame_jump = int(line)
            self.frame_jump_n += 1
            return
        parsed = fr.decode_line(line)
        if parsed is None:
            self.dropped_lines += 1
            return
        seq, kind, payload = parsed
        if kind == fr.KIND_CTRL:
            self._on_ctrl_frame(payload)
            return
        if self.auto_mode:
            if kind == fr.KIND_AUTO_HEADER:
                self._on_auto_header(payload)
            elif kind == fr.KIND_AUTO_DATA:
                self._on_auto_data(seq, payload)
            elif kind == fr.KIND_AUTO_END:
                self._on_auto_end(seq)
            elif kind == fr.KIND_FINISH:
                self._on_finish()
            return
        if kind == fr.KIND_HEADER:
            if seq == 0:
                self._on_header(payload)
        elif kind == fr.KIND_DATA:
            self._on_data(seq, payload)
        elif kind == fr.KIND_END:
            self._on_end(seq)
        elif kind == fr.KIND_FINISH:
            self._on_finish()

    # ---------- авто-режим: кадры управления и пачки ----------

    def _on_ctrl_frame(self, payload: bytes):
        try:
            ctrl = auto_proto.decode_ctrl(payload)
        except Exception:
            return
        cb = self.on_ctrl
        if cb is not None:
            try:
                cb(ctrl)
            except Exception:
                pass

    def _on_auto_header(self, payload: bytes):
        try:
            hdr = json.loads(payload.decode("utf-8"))
            if not (isinstance(hdr, dict) and isinstance(hdr.get("s"), int)
                    and 0 <= hdr["s"] <= auto_proto.MAX_BATCH_BYTES
                    and isinstance(hdr.get("h"), str) and len(hdr["h"]) == 64):
                return
            cur = {"s": int(hdr["s"]), "h": str(hdr["h"]), "b": hdr.get("b")}
        except Exception:
            return
        if (self.status == STATUS_RECEIVING and self._auto_header
                and self._auto_header.get("b") == cur.get("b")
                and self._auto_header.get("h") == cur["h"]
                and self._auto_header.get("s") == cur["s"]):
            return  # повтор заголовка той же попытки — продолжаем
        self.header = None
        self._data = bytearray()
        self.accepted_frames = 0
        self.accepted_bytes = 0
        self.expected_seq = 1
        self._auto_header = cur
        self._auto_data = bytearray()
        self._auto_accepted = 0
        self._auto_expected_seq = 1
        self.status = STATUS_RECEIVING
        self.progress = 0.0
        self.message = f"Авто-приём: 0 / {cur['s']} Б"

    def _on_auto_data(self, seq: int, payload: bytes):
        hdr = self._auto_header
        if hdr is None or seq != self._auto_expected_seq:
            return
        self._auto_data.extend(payload)
        self._auto_accepted += len(payload)
        self._auto_expected_seq += 1
        total = max(1, hdr["s"])
        self.status = STATUS_RECEIVING
        self.progress = min(1.0, self._auto_accepted / total)
        self.message = f"Авто-приём: {self._auto_accepted} / {hdr['s']} Б"

    def _on_auto_end(self, seq: int):
        hdr = self._auto_header
        if hdr is None or seq != self._auto_expected_seq:
            return
        self._auto_expected_seq += 1
        data = bytes(self._auto_data)
        try:
            if len(data) != hdr["s"]:
                raise ValueError(f"размер {len(data)} != {hdr['s']}")
            if hashlib.sha256(data).hexdigest() != hdr["h"]:
                raise ValueError("sha256 не совпал")
            items = auto_proto.parse_batch(data)
        except Exception as e:
            self._clear_auto_partial()
            self.status = STATUS_ERROR
            self.progress = 0.0
            self.message = f"Ошибка авто-пакета: {e}"
            return
        self._clear_auto_partial()
        self.status = STATUS_DONE
        self.progress = 1.0
        self.message = f"Авто-пакет принят: {len(items)} элем."
        cb = self.on_auto_batch
        if cb is not None:
            try:
                cb(items)
            except Exception as e:
                self.status = STATUS_ERROR
                self.message = f"Ошибка обработки авто-пакета: {e}"

    def _on_header(self, payload: bytes):
        try:
            hdr = json.loads(payload.decode("utf-8"))
        except Exception:
            return
        if not (isinstance(hdr, dict) and isinstance(hdr.get("s"), int) and hdr["s"] >= 0
                and isinstance(hdr.get("h"), str) and len(hdr["h"]) == 64):
            return
        hdr = {"n": str(hdr.get("n") or "transfer.zip"), "s": int(hdr["s"]), "h": str(hdr["h"])}

        # повтор заголовка во время приёма той же передачи — не сбрасываем прогресс
        if self.status == STATUS_RECEIVING and self.header and self.header.get("h") == hdr["h"] \
                and self.header.get("s") == hdr["s"]:
            return

        if self._try_load_partial(hdr):
            self.header = hdr
            self.status = STATUS_RECEIVING
            total = max(1, hdr["s"])
            self.progress = min(1.0, self.accepted_bytes / total)
            self.message = f"Докачка: {self.accepted_bytes} / {hdr['s']} Б"
            return

        self.header = hdr
        self.progress = 0.0
        self.status = STATUS_RECEIVING
        self.message = f"Приём: 0 / {hdr['s']} Б"
        self._init_new_partial()

    def _on_data(self, seq: int, payload: bytes):
        if self.header is None:
            return
        if seq != self.expected_seq:
            return  # дубль (seq < expected) или пропуск (seq > expected) — игнорируем
        self._data.extend(payload)
        self.accepted_bytes += len(payload)
        self.accepted_frames += 1
        self.expected_seq += 1
        total = max(1, self.header["s"])
        self.status = STATUS_RECEIVING
        self.progress = min(1.0, self.accepted_bytes / total)
        self.message = f"Приём: {self.accepted_bytes} / {self.header['s']} Б"
        # докачка: сохраняем каждый принятый кадр на диск
        inc = self._incoming()
        inc.mkdir(parents=True, exist_ok=True)
        with open(self._data_path(), "ab") as f:
            f.write(payload)
        self._save_state()

    def _on_end(self, seq: int):
        if self.header is None:
            return
        if seq != self.expected_seq:
            return
        self.expected_seq += 1
        self._finalize()

    def _on_finish(self):
        """АРМ увидел результат и разрешил закрыть приём: возвращаемся в ожидание
        (лицо страницы сразу сменится на лицо отдачи). Повторы «финиша» безвредны.
        Во время приёма «финиш» игнорируется — закрывать нечего."""
        if self.status in (STATUS_DONE, STATUS_ERROR):
            self._clear_memory()

    def _finalize(self):
        hdr = self.header
        try:
            data = bytes(self._data)
            if len(data) != hdr["s"]:
                raise ValueError(f"размер архива {len(data)} != {hdr['s']}")
            got = hashlib.sha256(data).hexdigest()
            if got != hdr["h"]:
                raise ValueError("sha256 архива не совпал")
            folder = archive.extract_zip(data, self.destination)
            self.status = STATUS_DONE
            self.progress = 1.0
            self.message = f"Готово: {folder}"
        except Exception as e:
            self.status = STATUS_ERROR
            self.message = f"Ошибка: {e}"
        finally:
            self._data = bytearray()
            self._clear_incoming()

    # ---------- настройки/состояние ----------

    def set_destination(self, path_str: str):
        with self.lock:
            p = Path(str(path_str).strip().strip('"')).expanduser()
            p.mkdir(parents=True, exist_ok=True)
            if self.status == STATUS_RECEIVING:
                self._clear_memory()
                self.message = "Передача прервана сменой папки приёма"
            self.destination = p
            self.message = f"Папка приёма: {p}"
            return self.get_state()

    def get_state(self) -> dict:
        with self.lock:
            hdr = self.header or {}
            return {
                "status": self.status,
                "progress": round(float(self.progress), 4),
                "message": self.message,
                "destination": str(self.destination),
                "received": self.accepted_bytes,
                "total": hdr.get("s", 0),
                "name": hdr.get("n", ""),
                "dropped_lines": self.dropped_lines,
                "frame_jump": self.frame_jump,
                "frame_jump_n": self.frame_jump_n,
            }

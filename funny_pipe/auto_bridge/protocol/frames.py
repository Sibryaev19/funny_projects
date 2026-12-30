"""Кадры протокола: base64-строки переменной длины, CRC32, Enter-разделитель.

Кадр (сырой): seq(2, big-endian) + kind(1) + len(2, big-endian) + payload
(добит нулями до кратного 3, максимум 3072 Б) + crc32(4, big-endian) над всем
предыдущим. Строка — base64 сырого кадра без паддинга (длина сырого кадра
кратна 3, иначе base64 даст «=», который не набрать): от 12 до 4108 символов.
Меньше данных — короче строка.

kind: 0 — заголовок (компактный JSON {n, s, h}), 1 — данные zip, 2 — конец,
3 — финиш (АРМ подтверждает «Готово» и разрешает приёмнику убрать лицо приёма).
Строка набирается символами base64-алфавита и завершается Enter.
Битая/потерянная строка отбрасывается на приёмнике; следующий Enter
восстанавливает выравнивание. Повторы отбрасываются по seq.
"""

import base64
import json
import struct
import zlib

FRAME_PAYLOAD = 3072          # кратно 3 — иначе base64 даст «=», который не набрать
MAX_LINE_LEN = 4108           # base64(5 + 3072 + 4)

KIND_HEADER = 0
KIND_DATA = 1
KIND_END = 2
KIND_FINISH = 3
# auto_bridge: авто-передачи (пачки запросов/ответов) и управление режимом
KIND_AUTO_HEADER = 4
KIND_AUTO_DATA = 5
KIND_AUTO_END = 6
KIND_CTRL = 7
ALLOWED_KINDS = (
    KIND_HEADER, KIND_DATA, KIND_END, KIND_FINISH,
    KIND_AUTO_HEADER, KIND_AUTO_DATA, KIND_AUTO_END, KIND_CTRL,
)

_HEADER_FMT = ">HBH"          # seq, kind, len
_HEADER_LEN = struct.calcsize(_HEADER_FMT)   # 5
_CRC_LEN = 4
assert (_HEADER_LEN + FRAME_PAYLOAD + _CRC_LEN) // 3 * 4 == MAX_LINE_LEN


def encode_frame(seq: int, kind: int, payload: bytes = b"") -> str:
    """Кадр -> строка base64-алфавита без «=» и без Enter."""
    if len(payload) > FRAME_PAYLOAD:
        raise ValueError(f"payload {len(payload)} > {FRAME_PAYLOAD}")
    body = payload + b"\x00" * (-len(payload) % 3)
    head = struct.pack(_HEADER_FMT, seq & 0xFFFF, kind & 0xFF, len(payload))
    crc = zlib.crc32(head + body) & 0xFFFFFFFF
    return base64.b64encode(head + body + struct.pack(">I", crc)).decode("ascii")


def decode_line(line: str):
    """Строка кадра -> (seq, kind, payload) или None (не кадр / битый)."""
    if not line or len(line) % 4 or len(line) > MAX_LINE_LEN:
        return None
    try:
        raw = base64.b64decode(line, validate=True)
    except Exception:
        return None
    body_len = len(raw) - _HEADER_LEN - _CRC_LEN
    if body_len < 0 or body_len % 3 or body_len > FRAME_PAYLOAD:
        return None
    if zlib.crc32(raw[:-_CRC_LEN]) & 0xFFFFFFFF != struct.unpack(">I", raw[-_CRC_LEN:])[0]:
        return None
    seq, kind, length = struct.unpack(_HEADER_FMT, raw[:_HEADER_LEN])
    if length > body_len or kind not in ALLOWED_KINDS:
        return None
    return seq, kind, raw[_HEADER_LEN:_HEADER_LEN + length]


def make_header_payload(sha256_hex: str, total_size: int, name: str = "transfer.zip") -> bytes:
    """Компактный заголовок передачи (помещается в один кадр)."""
    payload = json.dumps(
        {"n": name, "s": int(total_size), "h": sha256_hex},
        separators=(",", ":"),
    ).encode("utf-8")
    if len(payload) > FRAME_PAYLOAD:
        raise ValueError(f"заголовок не помещается в кадр ({len(payload)} Б)")
    return payload


def build_frames(zip_bytes: bytes, sha256_hex: str):
    """Все кадры передачи: [(seq, kind, payload), ...] — заголовок, данные, конец."""
    items = [(KIND_HEADER, make_header_payload(sha256_hex, len(zip_bytes)))]
    for i in range(0, len(zip_bytes), FRAME_PAYLOAD):
        items.append((KIND_DATA, zip_bytes[i:i + FRAME_PAYLOAD]))
    items.append((KIND_END, b""))
    return [(seq, kind, payload) for seq, (kind, payload) in enumerate(items)]

"""Кадры протокола: base64-строки фиксированной длины, CRC32, Enter-разделитель.

Кадр (135 байт → ровно 180 base64-символов без паддинга):
  seq(2, big-endian) + kind(1) + len(2, big-endian) + payload(126, добит нулями)
  + crc32(4, big-endian) над первыми 131 байтом.

kind: 0 — заголовок (компактный JSON {n, s, h}), 1 — данные zip, 2 — конец.
Строка набирается символами base64-алфавита и завершается Enter.
Битая/потерянная строка отбрасывается на приёмнике; следующий Enter
восстанавливает выравнивание. Повторы отбрасываются по seq.
"""

import base64
import json
import struct
import zlib

FRAME_PAYLOAD = 126
FRAME_BYTES = 135
LINE_LEN = 180

KIND_HEADER = 0
KIND_DATA = 1
KIND_END = 2

_HEADER_FMT = ">HBH"          # seq, kind, len
_HEADER_LEN = struct.calcsize(_HEADER_FMT)   # 5
_CRC_LEN = 4
assert _HEADER_LEN + FRAME_PAYLOAD + _CRC_LEN == FRAME_BYTES


def encode_frame(seq: int, kind: int, payload: bytes = b"") -> str:
    """Кадр -> строка из 180 символов base64-алфавита (без Enter)."""
    if len(payload) > FRAME_PAYLOAD:
        raise ValueError(f"payload {len(payload)} > {FRAME_PAYLOAD}")
    body = payload + b"\x00" * (FRAME_PAYLOAD - len(payload))
    head = struct.pack(_HEADER_FMT, seq & 0xFFFF, kind & 0xFF, len(payload))
    crc = zlib.crc32(head + body) & 0xFFFFFFFF
    raw = head + body + struct.pack(">I", crc)
    assert len(raw) == FRAME_BYTES
    return base64.b64encode(raw).decode("ascii")


def decode_line(line: str):
    """Строка из 180 base64-символов -> (seq, kind, payload) или None."""
    if len(line) != LINE_LEN:
        return None
    try:
        raw = base64.b64decode(line, validate=True)
    except Exception:
        return None
    if len(raw) != FRAME_BYTES:
        return None
    if zlib.crc32(raw[:FRAME_BYTES - _CRC_LEN]) & 0xFFFFFFFF != struct.unpack(">I", raw[FRAME_BYTES - _CRC_LEN:])[0]:
        return None
    seq, kind, length = struct.unpack(_HEADER_FMT, raw[:_HEADER_LEN])
    if length > FRAME_PAYLOAD or kind not in (KIND_HEADER, KIND_DATA, KIND_END):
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

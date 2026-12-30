"""Протокол визуального канала (v3): байты -> сетка ячеек (кадры) -> обратно.

Кадр — сетка W x H ячеек. Значения ячейки:
  0..N-1 — индекс цвета палитры (данные/заголовок), MAGENTA (-1) — рамка.

Палитры (PALETTES, выбираются при кодировании): 2/4/8/16 цветов,
k = log2(N) бит на ячейку payload. Каждая палитра начинается с белого и
чёрного (индексы 0 и 1 — ими же печатаются служебные зоны), все — из
максимально различимых цветов и НЕ содержат мадженту: она зарезервирована
под рамку и данных не переносит. Добавление «игровой» палитры позже =
новый ID в PALETTE_ORDER, формат не меняется.

Служебные зоны (от края к центру):
  - маджента-рамка BORDER ячеек: дешифратор ищет её, чтобы найти кадр
    на экране при произвольном положении и размере окна игры;
  - тихая рамка MARGIN ячеек (белая): отбивает цвет рамки от данных;
  - маркеры-уголки FINDER x FINDER (ч/б кольца, QR-подобные) в трёх углах
    внутренней области: по ним измеряется размер ячейки (pitch = размер
    маркера в экранных пикселях / FINDER) и определяется ориентация;
  - заголовок: строки сразу под верхними маркерами, растровая укладка,
    всегда ч/б (1 бит/ячейка):
      версия протокола       4 бита
      ширина сетки W        12 бит
      высота сетки H        12 бит
      ID палитры             4 бита (индекс в PALETTE_ORDER)
      номер кадра           16 бит
      всего кадров          16 бит
      длина payload в байт. 16 бит
      CRC32 payload         32 бита
  - полоса калибровки: 2 строки сразу под заголовком, по ним перебираются
    индексы палитры (0, 1, ..., N-1, 0, 1, ...). Приёмник снимает с них
    реально отображаемые цвета (авто-калибровка под экран);
  - полезная нагрузка: все оставшиеся ячейки, растровый порядок,
    k бит на ячейку (MSBfirst); хвост добивается нулями (белые ячейки).

Внешнее представление строк кадра (as_dict): символ 'M' — рамка,
иначе hex-цифра — индекс палитры (0-15).
"""

from __future__ import annotations

import functools
import math
import zlib
from dataclasses import dataclass

import numpy as np

VERSION = 3

BORDER = 2   # толщина маджента-рамки в ячейках
MARGIN = 1   # тихая (белая) рамка внутри мадженты
FINDER = 7   # размер ч/б маркера-уголка в ячейках

MAGENTA = -1     # sentinel рамки в grid
WHITE, BLACK = 0, 1  # индексы палитры для служебных зон

# Палитры данных: максимально различимые цвета, без мадженты (255,0,255).
# palette[0] — всегда белый, palette[1] — всегда чёрный.
PALETTE_ORDER = [2, 4, 8, 16]
PALETTES: dict[int, list[tuple[int, int, int]]] = {
    2: [
        (255, 255, 255), (0, 0, 0),
    ],
    4: [
        (255, 255, 255), (0, 0, 0), (228, 16, 24), (0, 70, 228),
    ],
    8: [
        (255, 255, 255), (0, 0, 0), (228, 16, 24), (0, 70, 228),
        (0, 154, 68), (255, 214, 0), (0, 188, 212), (255, 120, 0),
    ],
    16: [
        (255, 255, 255), (0, 0, 0), (228, 16, 24), (0, 70, 228),
        (0, 154, 68), (255, 214, 0), (0, 188, 212), (255, 120, 0),
        (128, 128, 128), (204, 204, 204), (0, 32, 128), (122, 0, 190),
        (130, 78, 0), (255, 145, 180), (170, 226, 135), (135, 195, 255),
    ],
}

# размеры полей заголовка в битах
F_VERSION, F_W, F_H, F_PALETTE, F_INDEX, F_TOTAL, F_LENGTH, F_CRC = (
    4, 12, 12, 4, 16, 16, 16, 32
)
HEADER_BITS = (
    F_VERSION + F_W + F_H + F_PALETTE + F_INDEX + F_TOTAL + F_LENGTH + F_CRC
)  # 112


# внешнее представление строки: 'M' для рамки, иначе hex-цифра (0-15)
_HEX_LUT = np.frombuffer(b"M0123456789abcdef", dtype=np.uint8)


class Frame:
    """Один закодированный кадр.

    Внутри — массив; `grid` (списки списков) строится лениво, чтобы кодирование
    не тратило время на перекладку.
    """

    __slots__ = ("index", "total", "payload_len", "crc", "palette", "_np", "_rows")

    def __init__(self, index: int, total: int, payload_len: int, crc: int,
                 palette: int, grid_np: np.ndarray):
        self.index = index
        self.total = total
        self.payload_len = payload_len
        self.crc = crc
        self.palette = palette
        self._np = grid_np
        self._rows: list[list[int]] | None = None

    @property
    def grid(self) -> list[list[int]]:
        """grid[y][x]: 0..N-1 (индекс палитры) или MAGENTA."""
        if self._rows is None:
            self._rows = self._np.tolist()
        return self._rows

    def as_dict(self) -> dict:
        # 0 -> 'M' (рамка), v+1 -> hex-цифра
        idx = np.where(self._np == MAGENTA, 0, self._np + 1)
        return {
            "index": self.index,
            "total": self.total,
            "rows": [row.tobytes().decode("ascii") for row in _HEX_LUT[idx]],
        }


def _finder_pattern() -> list[list[int]]:
    p = [[WHITE] * FINDER for _ in range(FINDER)]
    for y in range(FINDER):
        for x in range(FINDER):
            on_ring = x in (0, FINDER - 1) or y in (0, FINDER - 1)
            in_core = 2 <= x <= FINDER - 3 and 2 <= y <= FINDER - 3
            p[y][x] = BLACK if (on_ring or in_core) else WHITE
    return p


_FINDER_PATTERN = _finder_pattern()
_FINDER_NP = np.array(_FINDER_PATTERN, dtype=np.int64)


def _inner(w: int, h: int) -> tuple[int, int, int, int]:
    """Координаты внутренней области: x0, y0, x1, y1 (x1/y1 — исключительно)."""
    off = BORDER + MARGIN
    return off, off, w - off, h - off


def header_rows(w: int) -> int:
    x0, _, x1, _ = _inner(w, 0)
    return math.ceil(HEADER_BITS / (x1 - x0))


def validate_palette(palette: int) -> None:
    if palette not in PALETTE_ORDER:
        raise ValueError(
            f"палитра должна быть одной из {PALETTE_ORDER}, получено {palette}"
        )


def validate_grid(w: int, h: int) -> None:
    if w <= 0 or h <= 0 or w > 0xFFF or h > 0xFFF:
        raise ValueError(f"некорректный размер сетки: {w}x{h}")
    x0, y0, x1, y1 = _inner(w, h)
    inner_w, inner_h = x1 - x0, y1 - y0
    if inner_w < 2 * (MARGIN + FINDER) + 2:
        raise ValueError(f"сетка слишком узкая: ширина {w} недостаточна")
    top_used = MARGIN + FINDER + header_rows(w)
    bottom_used = MARGIN + FINDER
    if inner_h < top_used + bottom_used + 1:
        raise ValueError(f"сетка слишком низкая: высота {h} недостаточна")


def _reserved_cells(w: int, h: int) -> set[tuple[int, int]]:
    """Ячейки, не занятые полезной нагрузкой (рамки, маркеры, заголовок)."""
    reserved = set()
    x0, y0, x1, y1 = _inner(w, h)
    for cx, cy in ((x0, y0), (x1 - FINDER, y0), (x0, y1 - FINDER)):
        for dy in range(FINDER):
            for dx in range(FINDER):
                reserved.add((cx + dx, cy + dy))
    for y in range(y0 + MARGIN + FINDER, y0 + MARGIN + FINDER + header_rows(w)):
        for x in range(x0, x1):
            reserved.add((x, y))
    for x, y in _strip_cells(w, h):
        reserved.add((x, y))
    return reserved


def _strip_cells(w: int, h: int) -> list[tuple[int, int]]:
    """Полоса калибровки: 2 строки сразу под заголовком, полная ширина
    внутренней области. Ячейка с порядковым номером p несёт палитру[p % N].
    Работает при любой ширине: нужно лишь 2*(w-6) >= N (при w >= 16 верно)."""
    x0, y0, x1, _ = _inner(w, h)
    y_start = y0 + MARGIN + FINDER + header_rows(w)
    return [
        (x, y)
        for y in range(y_start, min(y_start + 2, h - BORDER - MARGIN))
        for x in range(x0, x1)
    ]


def _bits(value: int, width: int) -> list[int]:
    return [(value >> (width - 1 - i)) & 1 for i in range(width)]


def _to_int(bits: list[int]) -> int:
    v = 0
    for b in bits:
        v = (v << 1) | b
    return v


def frame_capacity(w: int, h: int, palette: int = 2) -> int:
    """Сколько байт полезной нагрузки влезает в один кадр."""
    validate_palette(palette)
    validate_grid(w, h)
    payload_cells, _, _, _ = _layout(w, h)
    k = palette.bit_length() - 1
    return len(payload_cells) * k // 8


@dataclass(frozen=True, eq=False)
class Layout:
    """Раскладка кадра W x H: служебные ячейки и их индексы (одинаковы для всех кадров)."""

    payload_cells: list  # [(x, y)] ячейки полезной нагрузки, растровый порядок
    header_cells: list   # [(x, y)] ячейки заголовка
    finders: tuple       # позиции трёх маркеров-уголков
    strip: list          # [(x, y)] полоса калибровки
    px: np.ndarray       # индексы столбцов/строк payload
    py: np.ndarray
    hx: np.ndarray       # первые HEADER_BITS ячеек заголовка
    hy: np.ndarray
    sx: np.ndarray       # полоса калибровки
    sy: np.ndarray
    ring: np.ndarray     # bool (h, w): True — ячейка рамки

    def as_tuple(self) -> tuple:
        return self.payload_cells, self.header_cells, self.finders, self.strip


@functools.lru_cache(maxsize=256)
def layout(w: int, h: int) -> Layout:
    """Раскладка кадра (кэшируется: построение — питоновские циклы по всем ячейкам)."""
    strip = _strip_cells(w, h)
    reserved = _reserved_cells(w, h)
    x0, y0, x1, y1 = _inner(w, h)
    header_cells = [
        (x, y)
        for y in range(y0 + MARGIN + FINDER, y0 + MARGIN + FINDER + header_rows(w))
        for x in range(x0, x1)
    ]
    payload = [
        (x, y)
        for y in range(y0, y1)
        for x in range(x0, x1)
        if (x, y) not in reserved
    ]
    finders = ((x0, y0), (x1 - FINDER, y0), (x0, y1 - FINDER))
    ring = np.zeros((h, w), dtype=bool)
    ring[:BORDER, :] = ring[-BORDER:, :] = True
    ring[:, :BORDER] = ring[:, -BORDER:] = True

    def cols(cells, n=None):
        return np.fromiter((c[0] for c in cells[:n]), dtype=np.intp, count=len(cells[:n]))

    def rows(cells, n=None):
        return np.fromiter((c[1] for c in cells[:n]), dtype=np.intp, count=len(cells[:n]))

    return Layout(
        payload, header_cells, finders, strip,
        cols(payload), rows(payload),
        cols(header_cells, HEADER_BITS), rows(header_cells, HEADER_BITS),
        cols(strip), rows(strip), ring,
    )


def _layout(w: int, h: int) -> tuple[set, list, list, list]:
    """(payload-ячейки, header-ячейки, позиции трёх маркеров, полоса калибровки)."""
    return layout(w, h).as_tuple()


def payload_chunk_size(w: int, h: int, palette: int) -> int:
    """Сколько байт payload максимум кладём в один кадр.

    Не больше ёмкости кадра и не больше 0xFFFF (16-битное поле длины
    в заголовке): для больших сеток данные режутся более мелкими
    кусками, а не обрезаются полем длины."""
    validate_palette(palette)
    validate_grid(w, h)
    return min(frame_capacity(w, h, palette), 0xFFFF)


def frame_count(data_len: int, w: int, h: int, palette: int) -> int:
    """Число кадров для данных такой длины (пустые данные — один кадр)."""
    cap = payload_chunk_size(w, h, palette)
    return max(1, -(-data_len // cap))


def _bits_np(value: int, width: int) -> np.ndarray:
    """Биты числа, старший первым (то же, что _bits)."""
    return ((value >> np.arange(width - 1, -1, -1)) & 1).astype(np.int64)


def build_frame(
    chunk: bytes,
    index: int,
    total: int,
    w: int = 128,
    h: int = 96,
    palette: int = 2,
) -> Frame:
    """Кодирует ОДИН кадр из готового куска payload.

    Чанкование — по payload_chunk_size(); для потоковой отдачи кадров
    сервер режет данные сам и вызывает эту функцию, не держа все
    кадры в памяти. index/total — для полей заголовка."""
    validate_palette(palette)
    validate_grid(w, h)
    lay = layout(w, h)
    k = palette.bit_length() - 1
    palette_id = PALETTE_ORDER.index(palette)

    grid = np.zeros((h, w), dtype=np.int64)  # WHITE = 0
    grid[lay.ring] = MAGENTA                # маджента-рамка
    for cx, cy in lay.finders:              # маркеры
        grid[cy:cy + FINDER, cx:cx + FINDER] = _FINDER_NP

    crc = zlib.crc32(chunk) & 0xFFFFFFFF
    header = np.concatenate([
        _bits_np(VERSION, F_VERSION),
        _bits_np(w, F_W),
        _bits_np(h, F_H),
        _bits_np(palette_id, F_PALETTE),
        _bits_np(index, F_INDEX),
        _bits_np(total, F_TOTAL),
        _bits_np(len(chunk), F_LENGTH),
        _bits_np(crc, F_CRC),
    ])
    grid[lay.hy, lay.hx] = header

    # payload: биты -> группы по k -> индексы палитры; хвост добивается нулями (белые)
    bits = np.unpackbits(np.frombuffer(chunk, dtype=np.uint8))
    n_values = -(-len(bits) // k)
    padded = np.zeros(n_values * k, dtype=np.int64)
    padded[: len(bits)] = bits
    values = padded.reshape(-1, k) @ (1 << np.arange(k - 1, -1, -1))
    grid[lay.py[: len(values)], lay.px[: len(values)]] = values
    # полоса калибровки: перебор индексов палитры по модулю
    grid[lay.sy, lay.sx] = np.arange(len(lay.sx)) % palette

    return Frame(index, total, len(chunk), crc, palette, grid)


def encode_at(
    data: bytes,
    index: int,
    w: int = 128,
    h: int = 96,
    palette: int = 2,
) -> Frame:
    """Кодирует кадр с номером index из данных (потоковый аналог
    encode_frames: кадры получаются те же, но по одному)."""
    total = frame_count(len(data), w, h, palette)
    if not 0 <= index < total:
        raise ValueError(f"индекс кадра {index} вне диапазона 0..{total - 1}")
    cap = payload_chunk_size(w, h, palette)
    chunk = data[index * cap : (index + 1) * cap] if data else b""
    return build_frame(chunk, index, total, w, h, palette)


def encode_frames(
    data: bytes,
    w: int = 128,
    h: int = 96,
    palette: int = 2,
) -> list[Frame]:
    """Режет данные на кадры заданной сетки и палитры (все разом)."""
    cap = payload_chunk_size(w, h, palette)
    chunks = [data[i : i + cap] for i in range(0, len(data), cap)] or [b""]
    total = len(chunks)
    if total > 0xFFFF:
        raise ValueError("слишком много кадров: уменьшите данные или увеличьте сетку")
    return [build_frame(chunk, idx, total, w, h, palette)
            for idx, chunk in enumerate(chunks)]


# --- приёмная сторона (круговые тесты и режим приёма) ---

def _extract_by_border(grid) -> np.ndarray:
    """Проверяет маджента-рамку и возвращает кадр массивом
    (рамка по самому краю: bbox рамки = весь кадр)."""
    g = np.asarray(grid)
    h, w = g.shape
    is_mag = g == MAGENTA
    if not is_mag.any():
        raise ValueError("маджента-рамка не найдена")
    cols = np.flatnonzero(is_mag.any(axis=0))
    rows = np.flatnonzero(is_mag.any(axis=1))
    if (int(cols[0]), int(rows[0])) != (0, 0) or (int(cols[-1]), int(rows[-1])) != (w - 1, h - 1):
        raise ValueError("рамка не по краю кадра: неверные границы")
    if bool((layout(w, h).ring != is_mag).any()):
        raise ValueError("нарушена целостность маджента-рамки")
    return g


def _read_header(grid) -> dict:
    """Читает заголовок, проверяет W/H, палитру и маркеры."""
    g = np.asarray(grid)
    h, w = g.shape
    lay = layout(w, h)
    for cx, cy in lay.finders:
        if not np.array_equal(g[cy:cy + FINDER, cx:cx + FINDER], _FINDER_NP):
            raise ValueError("маркер-уголок не найден/искажён")

    hb = g[lay.hy, lay.hx].astype(np.uint8)  # HEADER_BITS ячеек, 1 = тёмная (чёрная)
    packed = np.packbits(hb)
    v = int.from_bytes(packed.tobytes(), "big") >> (packed.size * 8 - HEADER_BITS)

    # поля идут старшими битами вперёд: читаем по очереди со старшего
    fields = {}
    rem = HEADER_BITS
    for name, width in (("version", F_VERSION), ("hw", F_W), ("hh", F_H),
                        ("palette_id", F_PALETTE), ("idx", F_INDEX), ("total", F_TOTAL),
                        ("length", F_LENGTH), ("crc", F_CRC)):
        rem -= width
        fields[name] = (v >> rem) & ((1 << width) - 1)

    version = fields["version"]
    if version != VERSION:
        raise ValueError(f"неизвестная версия протокола: {version}")
    hw, hh = fields["hw"], fields["hh"]
    if (hw, hh) != (w, h):
        raise ValueError(f"размер в заголовке ({hw}x{hh}) не совпал с фактическим ({w}x{h})")
    palette_id = fields["palette_id"]
    if palette_id >= len(PALETTE_ORDER):
        raise ValueError(f"неизвестный ID палитры: {palette_id}")
    palette = PALETTE_ORDER[palette_id]
    idx, total = fields["idx"], fields["total"]
    length, crc = fields["length"], fields["crc"]
    if not 0 <= length <= frame_capacity(w, h, palette):
        raise ValueError("некорректная длина payload")
    return {
        "index": idx,
        "total": total,
        "length": length,
        "crc": crc,
        "palette": palette,
        "payload_cells": lay.payload_cells,
    }


def decode_frame(grid) -> bytes:
    """Восстанавливает payload одного кадра (с проверками рамки и CRC)."""
    g = _extract_by_border(grid)
    meta = _read_header(g)
    k = meta["palette"].bit_length() - 1
    n_cells = -(-meta["length"] * 8 // k)  # ceil
    lay = layout(g.shape[1], g.shape[0])
    vals = g[lay.py[:n_cells], lay.px[:n_cells]].astype(np.int64)
    bits = ((vals[:, None] >> np.arange(k - 1, -1, -1)) & 1).astype(np.uint8).reshape(-1)
    out = np.packbits(bits)[: meta["length"]].tobytes()
    if zlib.crc32(out) & 0xFFFFFFFF != meta["crc"]:
        raise ValueError("CRC не сошёлся")
    return out


def decode_frames(grids: list[list[list[int]]]) -> bytes:
    """Собирает данные из кадров (в любом порядке)."""
    parts: dict[int, bytes] = {}
    total = None
    for g in grids:
        meta = _read_header(_extract_by_border(g))
        total = meta["total"]
        parts[meta["index"]] = decode_frame(g)
    if total is None or len(parts) != total:
        raise ValueError(f"не все кадры получены: {len(parts)}/{total}")
    return b"".join(parts[i] for i in range(total))

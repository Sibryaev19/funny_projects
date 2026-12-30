"""Тесты protocol.vision: синтетические «скриншоты» -> decode -> исходные байты."""

import random
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from protocol import encoder as E
from protocol import vision_screen as vision
from protocol.vision_screen import VisionError, read_frame

def render(frame, palette: int, cell: float, off: tuple[int, int], noise: int, rng,
           shift=None) -> np.ndarray:
    """Кадр -> «скриншот»: шумный пёстрый фон, кадр в off, ячейка cell px.

    shift: функция RGB->RGB — имитация искажения цветопередачи экрана
    (применяется к палитре; маджента-рамка не трогается).
    """
    h, w = len(frame.grid), len(frame.grid[0])
    shape = (off[0] + int(h * cell) + 60, off[1] + int(w * cell) + 60)
    img = rng.integers(0, 255, shape + (3,), dtype=np.uint8)
    # фон из крупных пёстрых блоков — «чужой интерфейс»
    img = img.repeat(24, 0).repeat(24, 1)[: shape[0], : shape[1]]
    pal = [tuple(shift(c)) if shift else c for c in E.PALETTES[palette]]
    colors = np.array(list(pal) + [(255, 0, 255)], dtype=np.uint8)
    g = np.array(frame.grid, dtype=np.int64)
    g = np.where(g == E.MAGENTA, len(pal), g)  # рамка -> последний цвет
    block = colors[g]  # (h, w, 3), MAGENTA индексируем последним
    block = np.repeat(np.repeat(block, max(1, round(cell)), 0), max(1, round(cell)), 1)
    y0, x0 = off
    hh, ww = min(block.shape[0], shape[0] - y0), min(block.shape[1], shape[1] - x0)
    img[y0 : y0 + hh, x0 : x0 + ww] = block[:hh, :ww]
    if noise:
        img = img.astype(np.int16) + rng.integers(-noise, noise + 1, img.shape)
        img = np.clip(img, 0, 255).astype(np.uint8)
    return img


def try_stream(data: bytes, w, h, palette, cell, noise, seed=1):
    frames = E.encode_frames(data, w, h, palette)
    rng = np.random.default_rng(seed)
    grids = []
    for i, f in enumerate(frames):
        off = (30 + i * 17, 40 + i * 23)
        img = render(f, palette, cell, off, noise, rng)
        # явная конфигурация (override-сверка)
        meta = read_frame(img, w, h, palette)
        assert meta["index"] == f.index and meta["total"] == f.total
        # автоопределение: сетка и палитра из самого кадра
        meta_auto = read_frame(img)
        assert meta_auto["config"]["w"] == w, meta_auto["config"]
        assert meta_auto["config"]["h"] == h, meta_auto["config"]
        assert meta_auto["config"]["palette"] == palette, meta_auto["config"]
        assert meta_auto["index"] == f.index
        E.decode_frame(meta_auto["grid"])  # авто-сетка проходит CRC
        grids.append(meta["grid"])
    restored = E.decode_frames(grids)
    assert restored == data, f"{w}x{h} {palette}цв cell={cell} noise={noise}: байты не совпали"
    print(f"ok {w}x{h} {palette}цв cell={cell} noise={noise}: {len(data)} байт, {len(frames)} кадров")


def main() -> None:
    random.seed(7)
    rng = np.random.default_rng(7)

    # основные палитры/масштабы
    try_stream(b"hello receiver", 64, 48, 2, 9.0, 12)
    try_stream(bytes(random.randrange(256) for _ in range(3000)), 128, 96, 4, 7.3, 15)
    try_stream(bytes(random.randrange(256) for _ in range(9000)), 128, 96, 16, 5.5, 10)
    try_stream(bytes(random.randrange(256) for _ in range(1200)), 256, 192, 8, 3.2, 6)

    # нецелый pitch (масштаб окна «как попало»)
    try_stream(b"fractional pitch", 64, 48, 4, 6.7, 10)

    # искажённая цветопередача (экран глу́шит синий) — калибровка спасает CRC
    random.seed(11)
    data = bytes(random.randrange(256) for _ in range(3000))
    f = E.encode_frames(data, 128, 96, 16)[0]
    img = render(f, 16, 7.0, (30, 40), 6, np.random.default_rng(11),
                 shift=lambda c: (c[0], c[1], int(c[2] * 0.55)))
    meta_bad = read_frame(img, 128, 96, 16, allow_calibrate=False)
    try:
        E.decode_frame(meta_bad["grid"])
        raise AssertionError("сдвинутые цвета не сломали CRC без калибровки")
    except ValueError:
        pass
    meta_cal = read_frame(img, 128, 96, 16)
    assert meta_cal.get("calibrated_palette"), "калибровка не сработала"
    assert E.decode_frame(meta_cal["grid"]) == data, "калибровка не восстановила данные"
    print("ok: авто-калибровка спасла сдвинутую цветопередачу")

    # пустая картинка -> внятная ошибка
    blank = np.full((400, 500, 3), 128, dtype=np.uint8)
    try:
        read_frame(blank, 64, 48, 2)
        raise AssertionError("пустой экран не отклонён")
    except VisionError as e:
        assert "рамка не найдена" in str(e), e

    # чужая сетка -> ошибка аспекта/заголовка
    f = E.encode_frames(b"x", 64, 48, 4)[0]
    img = render(f, 4, 8.0, (30, 40), 0, rng)
    for bad_grid in [(65, 48), (64, 49), (32, 24)]:
        try:
            read_frame(img, *bad_grid, 4)
            raise AssertionError(f"сетка {bad_grid} не отклонена")
        except VisionError:
            pass

    # чужая палитра -> ошибка с указанием фактической палитры
    img16 = render(E.encode_frames(b"y", 64, 48, 16)[0], 16, 8.0, (30, 40), 0, rng)
    try:
        read_frame(img16, 64, 48, 8)
        raise AssertionError("несовпадение палитры не поймано")
    except VisionError as e:
        assert "палитра" in str(e), e

    # известная геометрия: тот же результат без поиска рамки; дешёвый детектор номера
    data = bytes(random.randrange(256) for _ in range(9000))
    f0, f1 = E.encode_frames(data, 128, 96, 16)[:2]
    img0 = render(f0, 16, 7.0, (30, 40), 6, np.random.default_rng(21))
    img1 = render(f1, 16, 7.0, (30, 40), 6, np.random.default_rng(22))
    meta0 = read_frame(img0)
    geom = meta0["config"]["geom"]
    meta_g = read_frame(img0, geom=geom, as_list=False)
    assert meta_g["grid"].tolist() == meta0["grid"]
    assert meta_g["payload"] == E.decode_frame(meta0["grid"])
    meta1 = read_frame(img1, geom=geom)
    assert meta1["index"] == 1 and meta1["payload"] == E.decode_frame(f1.grid)
    meta_m = read_frame(img0, mask=vision.magenta_mask(img0))  # маска снаружи
    assert meta_m["grid"] == meta0["grid"]
    assert geom.in_place(img0) and not geom.in_place(np.roll(img0, 8, axis=1))
    assert geom.header(img0)["index"] == 0 and geom.header(img1)["index"] == 1
    assert geom.header(np.full_like(img0, 128)) is None  # не наш кадр
    shifted = np.roll(img0, 8, axis=1)
    try:
        read_frame(shifted, geom=geom)
        raise AssertionError("сдвинутый кадр прочитан по старой геометрии")
    except VisionError:
        pass
    assert read_frame(shifted)["index"] == 0  # полный поиск находит кадр на новом месте
    print("ok: чтение по известной геометрии и дешёвый детектор номера кадра")

    print("все тесты пройдены")


if __name__ == "__main__":
    main()

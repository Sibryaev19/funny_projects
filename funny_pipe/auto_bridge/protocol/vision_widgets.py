"""Зрение передатчика: поиск магента-якоря и циановых виджетов (бар/чип).

Геометрия виджетов (CSS на странице приёмника):
  бар:  рамка циан 4px, контент 240x24 -> снаружи 248x32; заливка зелёная слева;
  чип:  рамка циан 4px, контент 24x24 -> снаружи 32x32; заливка = цвет статуса;
  якорь: рамка магента 4px, контент 420x110.
Толщина рамки = 12.5% от меньшей стороны (масштабируется вместе с DPI/зумом).
"""

import numpy as np
from PIL import Image, ImageDraw

STEP = 4
BORDER_FRAC = 0.125


def _components(mask, step=STEP, min_points=2):
    """Связные компоненты бинарной маски (на уменьшенной копии)."""
    small = mask[::step, ::step]
    ys, xs = np.nonzero(small)
    pts = set(zip(ys.tolist(), xs.tolist()))
    comps = []
    while pts:
        start = pts.pop()
        stack = [start]
        comp = [start]
        while stack:
            y, x = stack.pop()
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if dy == 0 and dx == 0:
                        continue
                    nb = (y + dy, x + dx)
                    if nb in pts:
                        pts.remove(nb)
                        stack.append(nb)
                        comp.append(nb)
        if len(comp) >= min_points:
            comps.append(comp)
    return comps


def _comp_box(comp, step=STEP):
    ys = [p[0] for p in comp]
    xs = [p[1] for p in comp]
    return (min(xs) * step, min(ys) * step, (max(xs) + 1) * step, (max(ys) + 1) * step)


def _refine_box(mask, box, margin=6):
    """Уточняет bbox компоненты по маске полного разрешения."""
    H, W = mask.shape
    x0, y0, x1, y1 = box
    rx0, ry0 = max(0, x0 - margin), max(0, y0 - margin)
    rx1, ry1 = min(W, x1 + margin), min(H, y1 + margin)
    sub = mask[ry0:ry1, rx0:rx1]
    ys, xs = np.nonzero(sub)
    if xs.size == 0:
        return box
    return (rx0 + int(xs.min()), ry0 + int(ys.min()),
            rx0 + int(xs.max()) + 1, ry0 + int(ys.max()) + 1)


def _classify_color(r, g, b):
    if max(r, g, b) < 60:
        return None
    if r > 150 and g > 150 and b < 120:
        return "turn"       # auto_bridge: ВАРМ просит ход (есть исходящие)
    if g > r + 40 and g > b + 40:
        return "receiving"
    if b > r + 40 and b > g + 40:
        return "done"
    if r > g + 40 and r > b + 40:
        return "error"
    if abs(r - g) <= 40 and abs(g - b) <= 40 and abs(r - b) <= 40:
        return "idle" if (r + g + b) / 3.0 >= 70 else None
    return None


def _inner_box(box):
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    inset = max(1, int(round(min(w, h) * BORDER_FRAC)))
    return x0 + inset, y0 + inset, x1 - inset, y1 - inset


def _to_rgb(img):
    """PIL-картинка или ndarray (RGB/BGRA) -> ndarray RGB (h, w, 3)."""
    if isinstance(img, np.ndarray):
        return np.ascontiguousarray(img[..., :3])
    return np.asarray(img.convert("RGB"))


def analyze(img) -> dict:
    """Находит якорь, бар и чип; читает прогресс и статус из пикселей.

    img — PIL-картинка или ndarray RGB (снимок из win.window.capture_client).
    """
    out = {
        "anchor": None, "bar_box": None, "chip_box": None,
        "progress": None, "screen_status": None, "size": (0, 0),
    }
    if img is None:
        return out
    arr = _to_rgb(img).astype(np.int16)
    H, W = arr.shape[:2]
    out["size"] = (W, H)
    r, g, b = arr[..., 0], arr[..., 1], arr[..., 2]

    magenta = (r > 170) & (b > 170) & (g < 120)
    cyan = (r < 120) & (g > 160) & (b > 160)

    # якорь фокуса (крупнейший магента-прямоугольник)
    mag_boxes = []
    for c in _components(magenta):
        bx = _refine_box(magenta, _comp_box(c))
        if (bx[2] - bx[0]) >= 40 and (bx[3] - bx[1]) >= 30:
            mag_boxes.append(bx)
    if mag_boxes:
        out["anchor"] = max(mag_boxes, key=lambda bx: (bx[2] - bx[0]) * (bx[3] - bx[1]))

    # циановые виджеты: широкий прямоугольник = бар, почти квадрат = чип
    cyan_boxes = []
    for c in _components(cyan):
        bx = _refine_box(cyan, _comp_box(c))
        w, h = bx[2] - bx[0], bx[3] - bx[1]
        if w >= 16 and h >= 16:
            cyan_boxes.append(bx)
    cyan_boxes.sort(key=lambda bx: -((bx[2] - bx[0]) * (bx[3] - bx[1])))
    bar_box = chip_box = None
    for bx in cyan_boxes:
        w, h = bx[2] - bx[0], bx[3] - bx[1]
        aspect = w / float(h)
        if bar_box is None and aspect >= 2.2:
            bar_box = bx
        elif chip_box is None and 0.6 <= aspect <= 1.8:
            chip_box = bx
    out["bar_box"] = bar_box
    out["chip_box"] = chip_box

    if bar_box is not None:
        ix0, iy0, ix1, iy1 = _inner_box(bar_box)
        if ix1 > ix0 and iy1 > iy0:
            inner = arr[iy0:iy1, ix0:ix1]
            ir, ig, ib = inner[..., 0], inner[..., 1], inner[..., 2]
            green = (ig > 110) & ((ig - np.maximum(ir, ib)) > 50)
            if green.size:
                frac = float(green.sum()) / float(green.size)
                out["progress"] = max(0.0, min(1.0, frac))

    if chip_box is not None:
        ix0, iy0, ix1, iy1 = _inner_box(chip_box)
        cw, chh = ix1 - ix0, iy1 - iy0
        if cw > 0 and chh > 0:
            sx0, sx1 = ix0 + cw // 4, ix1 - cw // 4
            sy0, sy1 = iy0 + chh // 4, iy1 - chh // 4
            reg = arr[sy0:sy1, sx0:sx1]
            if reg.size:
                mr = float(reg[..., 0].mean())
                mg = float(reg[..., 1].mean())
                mb = float(reg[..., 2].mean())
                out["screen_status"] = _classify_color(mr, mg, mb)
    return out


def draw_debug(img, info: dict) -> Image.Image:
    """Копия кадра с обведёнными найденными областями (для «Проверить кадр»)."""
    base = img if isinstance(img, Image.Image) else Image.fromarray(_to_rgb(img))
    dbg = base.convert("RGB").copy()
    d = ImageDraw.Draw(dbg)
    if info.get("anchor"):
        d.rectangle(info["anchor"], outline=(255, 0, 255), width=2)
    if info.get("bar_box"):
        d.rectangle(info["bar_box"], outline=(0, 255, 0), width=2)
    if info.get("chip_box"):
        d.rectangle(info["chip_box"], outline=(255, 255, 0), width=2)
    return dbg

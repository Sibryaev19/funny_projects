"""Тесты зрения передатчика на синтетических кадрах виджетов."""

import unittest

from PIL import Image, ImageDraw

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from protocol import vision_widgets as vision

STATUS_RGB = {
    "idle": (128, 128, 128),
    "receiving": (0, 255, 0),
    "done": (0, 0, 255),
    "error": (255, 0, 0),
}


def render(progress, status, scale=1.0, offset=(30, 30)):
    """Рисует макет страницы приёмника: якорь, бар, чип."""
    img = Image.new("RGB", (int(900 * scale), int(520 * scale)), (245, 245, 245))
    d = ImageDraw.Draw(img)
    ox, oy = offset

    def rect(x, y, w, h, color):
        x0 = int(round(ox + x * scale))
        y0 = int(round(oy + y * scale))
        x1 = x0 + int(round(w * scale)) - 1
        y1 = y0 + int(round(h * scale)) - 1
        d.rectangle([x0, y0, x1, y1], fill=color)

    # якорь: 428x118 (рамка 4, контент 420x110)
    rect(0, 0, 428, 118, (255, 0, 255))
    rect(4, 4, 420, 110, (255, 255, 255))
    # бар: 248x32 (рамка 4, контент 240x24)
    bx, by = 0, 160
    rect(bx, by, 248, 32, (0, 255, 255))
    rect(bx + 4, by + 4, 240, 24, (0, 0, 0))
    fill_px = int(round(max(0.0, min(1.0, progress)) * 240 * scale))
    if fill_px > 0:
        x0 = int(round(ox + (bx + 4) * scale))
        y0 = int(round(oy + (by + 4) * scale))
        y1 = y0 + int(round(24 * scale)) - 1
        d.rectangle([x0, y0, x0 + fill_px - 1, y1], fill=(0, 255, 0))
    # чип: 32x32 (рамка 4, контент 24x24), зазор 24px от бара
    cx, cy = 248 + 24, 160
    rect(cx, cy, 32, 32, (0, 255, 255))
    rect(cx + 4, cy + 4, 24, 24, STATUS_RGB[status])
    return img


class TestVision(unittest.TestCase):
    def test_scales_progress_status(self):
        for scale in (1.0, 1.25, 1.5):
            for status in STATUS_RGB:
                for progress in (0.0, 0.25, 0.5, 1.0):
                    img = render(progress, status, scale=scale)
                    info = vision.analyze(img)
                    msg = f"scale={scale} status={status} progress={progress}"
                    self.assertIsNotNone(info["anchor"], msg)
                    self.assertIsNotNone(info["bar_box"], msg)
                    self.assertIsNotNone(info["chip_box"], msg)
                    self.assertEqual(info["screen_status"], status, msg)
                    self.assertAlmostEqual(info["progress"], progress, delta=0.01, msg=msg)

    def test_no_widgets(self):
        img = Image.new("RGB", (800, 600), (255, 255, 255))
        info = vision.analyze(img)
        self.assertIsNone(info["anchor"])
        self.assertIsNone(info["bar_box"])
        self.assertIsNone(info["chip_box"])
        self.assertIsNone(info["progress"])
        self.assertIsNone(info["screen_status"])

    def test_anchor_center_reasonable(self):
        img = render(0.5, "receiving")
        info = vision.analyze(img)
        ax0, ay0, ax1, ay1 = info["anchor"]
        cx, cy = (ax0 + ax1) // 2, (ay0 + ay1) // 2
        self.assertTrue(abs(cx - (30 + 214)) <= 3, cx)
        self.assertTrue(abs(cy - (30 + 59)) <= 3, cy)


if __name__ == "__main__":
    unittest.main()

"""Тесты приёмника v2: состояния, stop-and-wait, пропуск кадра, пауза (Esc),
распаковка.

Экран имитируется FakeDisplay: «окно браузера с передатчиком». Клик по
картинке листает кадр, ввод номера + Enter переходит к кадру. Кадры
кодируются протоколом v3 и рисуются в картинку — проверяется и vision.
"""

import random
import shutil
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from protocol import encoder as E
from laptop.screen_rx import (
    ReceiverCore,
    ScreenAnalyzer,
    is_idle_preview,
    parse_settings,
)

W, H, PALETTE, CELL = 64, 48, 16, 4
MARGIN = 12
TITLE = "img_translator_v2 — передатчик"


# ---------- рисование синтетических «снимков окна» ----------

def _color_grid(grid: list[list[int]], palette: int, cell: int = CELL) -> np.ndarray:
    pal = np.array(E.PALETTES[palette], dtype=np.uint8)
    colors = np.vstack([pal, np.array([[255, 0, 255]], dtype=np.uint8)])
    g = np.array(grid, dtype=np.int64)
    g = np.where(g == E.MAGENTA, len(pal), g)
    block = colors[g]
    return np.repeat(np.repeat(block, cell, 0), cell, 1)


def _with_margin(block: np.ndarray, margin: int = MARGIN) -> Image.Image:
    h, w = block.shape[:2]
    img = np.full((h + 2 * margin, w + 2 * margin, 3), 235, dtype=np.uint8)
    img[margin:margin + h, margin:margin + w] = block
    return Image.fromarray(img, "RGB")


def render_frame(grid: list[list[int]], palette: int, cell: int = CELL) -> Image.Image:
    return _with_margin(_color_grid(grid, palette, cell))


def render_preview(w: int, h: int, n: int, cell: int = CELL) -> Image.Image:
    """Тот же preview, что рисует страница передатчика (рамка, маркеры, #cde)."""
    BORDER, MARGIN_C, FINDER, HEADER_BITS = 2, 1, 7, 112
    innerW = w - 2 * (BORDER + MARGIN_C)
    innerH = h - 2 * (BORDER + MARGIN_C)
    headerRows = -(-HEADER_BITS // innerW)
    headerY0 = BORDER + MARGIN_C + FINDER
    pal = E.PALETTES[n]

    def color_at(x, y):
        if x < BORDER or y < BORDER or x >= w - BORDER or y >= h - BORDER:
            return (255, 0, 255)
        ix, iy = x - BORDER - MARGIN_C, y - BORDER - MARGIN_C
        fx = fy = -1
        if ix < FINDER and iy < FINDER:
            fx, fy = ix, iy
        elif ix >= innerW - FINDER and iy < FINDER:
            fx, fy = ix - (innerW - FINDER), iy
        elif ix < FINDER and iy >= innerH - FINDER:
            fx, fy = ix, iy - (innerH - FINDER)
        if fx >= 0:
            black = (fx in (0, FINDER - 1) or fy in (0, FINDER - 1)
                     or (2 <= fx <= 4 and 2 <= fy <= 4))
            return (0, 0, 0) if black else (255, 255, 255)
        if headerY0 <= y < headerY0 + headerRows:
            return (204, 221, 238)  # #cde
        return pal[(ix + iy) % n]

    arr = np.zeros((h * cell, w * cell, 3), dtype=np.uint8)
    for y in range(h):
        for x in range(w):
            arr[y * cell:(y + 1) * cell, x * cell:(x + 1) * cell] = color_at(x, y)
    return _with_margin(arr)


def make_zip(items) -> bytes:
    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in items:
            if isinstance(data, str):
                data = data.encode("utf-8")
            zf.writestr(name, data)
    return buf.getvalue()


# ---------- имитация окна с передатчиком ----------

class FakeDisplay:
    def __init__(self):
        self.lock = threading.RLock()
        self.window_visible = True
        self.title = TITLE
        self.preview = render_preview(W, H, PALETTE, CELL)
        self.frames: list[Image.Image] = []
        self.total = 0
        self.current: int | None = None   # None = дефолтная картинка
        self.finished = False
        self.advance_step = 1             # >1 — имитация «пропустили кадр»
        self.clicks: list[tuple[int, int]] = []
        self.gaps: list[float] = []       # паузы внутри клика, которые просил приёмник
        self.typed: list[str] = []
        self.captures = 0
        self.bad_once: dict[int, int] = {}  # кадр -> сколько раз снять его «битым»
        self.escape = False               # «нажата» клавиша Esc (пауза)

    def _current_locked(self):
        return self.preview if self.current is None else self.frames[self.current]

    def _shot_locked(self) -> Image.Image:
        """Снимок текущей картинки; кадр из bad_once возвращается битым."""
        img = self._current_locked()
        left = self.bad_once.get(self.current, 0) if self.current is not None else 0
        if not left:
            return img
        self.bad_once[self.current] = left - 1
        # битый кадр: полезная нагрузка искажена (цвета перевёрнуты), заголовок цел
        arr = np.array(img)
        h, w = arr.shape[:2]
        arr[h // 2 : h // 2 + 3 * CELL, w // 3 : w // 3 + 5 * CELL] ^= 0xFF
        return Image.fromarray(arr, "RGB")

    # интерфейс WinIO
    def find_window(self, title):
        with self.lock:
            if self.window_visible and (title or "").lower() in self.title.lower():
                return [(1, self.title, 10000)]
            return []

    def client_rect(self, hwnd):
        img = self._current_locked()
        return (10, 20, img.width, img.height)

    def capture(self, hwnd, rect):
        with self.lock:
            self.captures += 1
            return self._shot_locked().copy()

    def click(self, x, y, gap=0.0):
        with self.lock:
            self.clicks.append((x, y))
            self.gaps.append(gap)
            if self.current is not None and not self.finished:
                nxt = self.current + self.advance_step
                if nxt >= self.total:
                    self.current = None
                    self.finished = True
                else:
                    self.current = nxt

    def type_line(self, text):
        with self.lock:
            self.typed.append(text)
            try:
                num = int(text)
            except ValueError:
                return
            if 1 <= num <= self.total:
                self.current = num - 1
                self.finished = False

    def is_point_on_window(self, hwnd, x, y):
        return True

    def activate(self, hwnd):
        pass

    def escape_down(self):
        return self.escape

    def start_transfer(self, zip_bytes: bytes, step: int = 1, start_at: int = 0):
        frames = E.encode_frames(zip_bytes, W, H, PALETTE)
        rendered = [render_frame(f.grid, PALETTE, CELL) for f in frames]
        with self.lock:
            self.frames = rendered
            self.total = len(frames)
            self.current = start_at
            self.finished = False
            self.advance_step = step


# ---------- прогон сценария ----------

def wait_state(core: ReceiverCore, pred, timeout: float = 10.0) -> dict:
    end = time.time() + timeout
    st = core.get_state()
    while time.time() < end:
        st = core.get_state()
        if pred(st):
            return st
        time.sleep(0.02)
    raise AssertionError(f"время ожидания истекло: {st}")


def settings_for(dest: Path) -> dict:
    return {
        "window_title": TITLE,
        "scan_fps": 50,
        "action_timeout_ms": 500,
        "destination": str(dest),
    }


def run_case(items, *, step=1, start_at=None) -> tuple[FakeDisplay, dict, Path]:
    zip_bytes = make_zip(items)
    frames = E.encode_frames(zip_bytes, W, H, PALETTE)
    assert len(frames) >= 3, f"мало кадров для сценария: {len(frames)}"
    disp = FakeDisplay()
    dest = Path(tempfile.mkdtemp(prefix="itv2_"))
    defaults = settings_for(dest)
    core = ReceiverCore(io=disp, defaults=defaults)
    try:
        if start_at is not None:
            disp.start_transfer(zip_bytes, step=step, start_at=start_at)
            ok, msg = core.start(defaults)
            assert ok, msg
        else:
            ok, msg = core.start(defaults)
            assert ok, msg
            wait_state(core, lambda s: s["phase"] == "waiting" and disp.captures > 0)
            disp.start_transfer(zip_bytes, step=step)
        st = wait_state(core, lambda s: s["status"] in ("done", "error"))
        assert st["status"] == "done", f"приём не завершился: {st}"
        return disp, st, dest
    finally:
        core.stop()


def check_files(st: dict, items) -> None:
    out = Path(st["result_dir"])
    assert out.exists(), f"нет папки результата: {out}"
    for name, data in items:
        if isinstance(data, str):
            data = data.encode("utf-8")
        got = (out / name).read_bytes()
        assert got == data, f"файл {name} не совпал ({len(got)} != {len(data)})"


# ---------- тесты ----------

def test_preview_vs_frame() -> None:
    rng = random.Random(1)
    data = rng.randbytes(4000)
    f = E.encode_frames(data, W, H, PALETTE)[0]
    frame_img = np.asarray(render_frame(f.grid, PALETTE, CELL))
    preview_img = np.asarray(render_preview(W, H, PALETTE, CELL))
    an = ScreenAnalyzer()
    res_p = an.analyze(Image.fromarray(preview_img))
    assert res_p.kind == "idle", res_p
    res_f = an.analyze(Image.fromarray(frame_img))
    assert res_f.kind == "frame", (res_f.kind, res_f.error)
    assert res_f.meta["index"] == 0
    cap = E.payload_chunk_size(W, H, PALETTE)
    assert E.decode_frame(res_f.meta["grid"]) == data[:cap]
    print("ok: preview распознан как дефолтная картинка, кадр — как кадр")


def test_normal() -> None:
    rng = random.Random(2)
    items = [
        ("hello.txt", "Привет из img_translator_v2!"),
        ("sub/data.bin", rng.randbytes(4000)),
    ]
    disp, st, dest = run_case(items)
    check_files(st, items)
    assert st["total"] == st["received"] >= 3
    assert disp.typed == [], f"номер не должен был понадобиться: {disp.typed}"
    assert len(disp.clicks) >= st["total"], "кликов меньше, чем кадров"
    shutil.rmtree(dest, ignore_errors=True)
    print(f"ok: обычный приём {st['total']} кадров, кликов {len(disp.clicks)}, файлы совпали")


def test_skipped_frame() -> None:
    rng = random.Random(3)
    items = [("big.bin", rng.randbytes(4000))]
    disp, st, dest = run_case(items, step=2)
    check_files(st, items)
    assert disp.typed, "пропуск кадра должен был запросить номер"
    print(f"ok: пропуск кадра восстановлен вводом номеров {disp.typed}")
    shutil.rmtree(dest, ignore_errors=True)


def test_start_mid_transfer() -> None:
    rng = random.Random(4)
    items = [("mid.bin", rng.randbytes(4000))]
    disp, st, dest = run_case(items, start_at=2)
    check_files(st, items)
    assert disp.typed, "старт не с первого кадра должен запросить номер"
    print(f"ok: старт посреди передачи восстановлен вводом номеров {disp.typed}")
    shutil.rmtree(dest, ignore_errors=True)


def test_no_window_then_waiting_then_stop() -> None:
    dest = Path(tempfile.mkdtemp(prefix="itv2_nw_"))
    disp = FakeDisplay()
    disp.window_visible = False
    core = ReceiverCore(io=disp, defaults=settings_for(dest))
    ok, msg = core.start(settings_for(dest))
    assert ok, msg
    st = wait_state(core, lambda s: s["phase"] == "no_window")
    assert "не найдено" in st["message"]
    disp.window_visible = True
    st = wait_state(core, lambda s: s["phase"] == "waiting")
    assert "дефолтная" in st["message"].lower() or "передачи нет" in st["message"].lower()
    st = core.stop()
    assert st["status"] == "idle" and st["phase"] == "idle" and st["message"] == "Остановлено"
    shutil.rmtree(dest, ignore_errors=True)
    print("ok: окно не найдено → окно видно, передачи нет → остановка")


def start_big_transfer(size: int, prefix: str):
    """Приём большого файла (много кадров) — успеть поставить паузу посреди."""
    items = [("big.bin", random.Random(5).randbytes(size))]
    disp = FakeDisplay()
    dest = Path(tempfile.mkdtemp(prefix=prefix))
    core = ReceiverCore(io=disp, defaults=settings_for(dest))
    ok, msg = core.start(settings_for(dest))
    assert ok, msg
    wait_state(core, lambda s: s["phase"] == "waiting" and disp.captures > 0)
    disp.start_transfer(make_zip(items))
    wait_state(core, lambda s: s["received"] >= 1)
    return core, disp, items, dest


def test_pause_resume() -> None:
    """Esc посреди приёма: приёмник замирает, «Продолжить» доводит без потерь."""
    core, disp, items, dest = start_big_transfer(60000, "itv2_p_")
    try:
        disp.escape = True  # пользователь нажал Esc
        st = wait_state(core, lambda s: s["phase"] == "paused")
        assert st["paused"] is True and st["status"] == "running", st
        assert st["received"] < st["total"], st
        time.sleep(0.3)  # захват «в полёте» после постановки на паузу
        clicks, captures = len(disp.clicks), disp.captures
        time.sleep(0.4)
        assert len(disp.clicks) == clicks, "в паузе приёмник кликает"
        assert disp.captures == captures, "в паузе приёмник захватывает экран"

        disp.escape = False
        st = core.resume()
        assert st["paused"] is False, st
        st = wait_state(core, lambda s: s["status"] in ("done", "error"))
        assert st["status"] == "done", f"после паузы приём не завершился: {st}"
        check_files(st, items)
        assert st["received"] == st["total"]
        assert disp.typed == [], f"пауза не должна терять кадры: {disp.typed}"
    finally:
        core.stop()
        shutil.rmtree(dest, ignore_errors=True)
    print(f"ok: Esc → пауза без кликов и захватов → «Продолжить» → {st['total']} кадров, файлы совпали")


def test_pause_hold_escape() -> None:
    """Удержание Esc — одна пауза: после «Продолжить» приём не замирает снова."""
    core, disp, items, dest = start_big_transfer(60000, "itv2_ph_")
    try:
        disp.escape = True
        wait_state(core, lambda s: s["phase"] == "paused")
        st = core.resume()  # Esc всё ещё «нажата»
        assert st["paused"] is False, st
        st = wait_state(core, lambda s: s["status"] in ("done", "error"))
        assert st["status"] == "done", f"удерживаемый Esc снова поставил паузу: {st}"
        check_files(st, items)
    finally:
        core.stop()
        shutil.rmtree(dest, ignore_errors=True)
    print("ok: удержание Esc даёт одну паузу, приём доведён до конца")


def test_pause_then_stop() -> None:
    """Пауза без передачи + «Остановить» из паузы; вне приёма пауза ничего не делает."""
    dest = Path(tempfile.mkdtemp(prefix="itv2_ps_"))
    disp = FakeDisplay()
    core = ReceiverCore(io=disp, defaults=settings_for(dest))
    try:
        st = core.pause()  # приём не идёт
        assert st["status"] == "idle" and st["paused"] is False, st
        ok, msg = core.start(settings_for(dest))
        assert ok, msg
        wait_state(core, lambda s: s["phase"] == "waiting" and disp.captures > 0)
        st = core.pause()
        assert st["paused"] is True and st["phase"] == "paused", st
        time.sleep(0.3)  # захват «в полёте»
        captures = disp.captures
        time.sleep(0.3)
        assert disp.captures == captures, "в паузе продолжаются захваты экрана"
        st = core.stop()
        assert st["status"] == "idle" and st["phase"] == "idle" and st["message"] == "Остановлено", st
        assert st["paused"] is False and not core.is_busy()
    finally:
        core.stop()
        shutil.rmtree(dest, ignore_errors=True)
    print("ok: пауза без захватов экрана → «Остановить» из паузы → idle")


def test_one_capture_per_frame() -> None:
    """Лёгкий цикл: на каждый кадр — один клик «дальше» (последний — финальный)
    и около одного снимка, без повторных разборов одного кадра."""
    rng = random.Random(6)
    items = [("flow.bin", rng.randbytes(9000))]
    zip_bytes = make_zip(items)
    disp = FakeDisplay()
    dest = Path(tempfile.mkdtemp(prefix="itv2_light_"))
    core = ReceiverCore(io=disp, defaults=settings_for(dest))
    try:
        ok, msg = core.start(settings_for(dest))
        assert ok, msg
        wait_state(core, lambda s: s["phase"] == "waiting" and disp.captures > 0)
        c0, k0 = disp.captures, len(disp.clicks)
        disp.start_transfer(zip_bytes)
        st = wait_state(core, lambda s: s["status"] in ("done", "error"))
        assert st["status"] == "done", st
        check_files(st, items)
        total = st["total"]
        assert len(disp.clicks) - k0 == total, \
            f"кликов {len(disp.clicks) - k0}, а кадров {total}: «дальше» — по одному на кадр"
        assert st["number_requests"] == 0
        shots = disp.captures - c0  # снимки с начала передачи
        assert shots <= 2 * total, f"снимков на кадр больше двух: {shots / total:.2f}"
    finally:
        core.stop()
        shutil.rmtree(dest, ignore_errors=True)
    print(f"ok: {total} кадров, кликов «дальше» {total}, снимков в приёме {shots} "
          f"({shots / total:.2f} на кадр)")


def test_bad_frame_in_pipeline() -> None:
    """Кадр не разобрался после клика «дальше»: приёмник возвращает его номером
    и до конца передачи идёт без конвейера (разбор до клика)."""
    rng = random.Random(7)
    items = [("glitch.bin", rng.randbytes(9000))]
    zip_bytes = make_zip(items)
    frames = E.encode_frames(zip_bytes, W, H, PALETTE)
    disp = FakeDisplay()
    dest = Path(tempfile.mkdtemp(prefix="itv2_bad_"))
    core = ReceiverCore(io=disp, defaults=settings_for(dest))
    try:
        ok, msg = core.start(settings_for(dest))
        assert ok, msg
        wait_state(core, lambda s: s["phase"] == "waiting" and disp.captures > 0)
        # до старта передачи: приёмник очень быстрый и кадр 2 может уйти раньше,
        # чем мы успеем «испортить» его
        disp.bad_once[1] = 1  # первый снимок кадра 2 — битый
        disp.bad_once[len(frames) - 1] = 1  # и первый снимок последнего кадра
        disp.start_transfer(zip_bytes)
        st = wait_state(core, lambda s: s["status"] in ("done", "error"), timeout=20.0)
        assert st["status"] == "done", f"битый кадр сломал приём: {st}"
        check_files(st, items)
        assert disp.typed == ["2"], f"ожидался один перезапрос кадра 2: {disp.typed}"
    finally:
        core.stop()
        shutil.rmtree(dest, ignore_errors=True)
    print(f"ok: битый кадр в конвейере перезапрошен номером {disp.typed}, файлы совпали")


def test_tempo_settings() -> None:
    """Задержки из настроек доходят до клика; недопустимые — отклоняются."""
    dest = Path(tempfile.mkdtemp(prefix="itv2_tempo_"))
    disp = FakeDisplay()
    base = settings_for(dest)
    core = ReceiverCore(io=disp, defaults=base)
    try:
        ok, msg = core.start({**base, "click_gap_ms": 120, "post_action_delay_ms": 20,
                              "poll_interval_ms": 10})
        assert ok, msg
        wait_state(core, lambda s: s["phase"] == "waiting" and disp.clicks, timeout=10.0)
        st = core.get_state()["settings"]
        assert st["click_gap_ms"] == 120 and st["post_action_delay_ms"] == 20
        assert st["poll_interval_ms"] == 10 and st["action_timeout_ms"] == 500
    finally:
        core.stop()
    assert disp.gaps and all(abs(g - 0.12) < 1e-6 for g in disp.gaps), disp.gaps
    for bad in ({"click_gap_ms": 5000}, {"post_action_delay_ms": -1},
                {"poll_interval_ms": "abc"}, {"action_timeout_ms": 10}):
        try:
            parse_settings({**base, **bad}, base)
            raise AssertionError(f"настройка {bad} не отклонена")
        except ValueError:
            pass
    shutil.rmtree(dest, ignore_errors=True)
    print("ok: паузы из настроек применяются к клику, недопустимые значения отклонены")


def main() -> None:
    test_preview_vs_frame()
    test_normal()
    test_skipped_frame()
    test_start_mid_transfer()
    test_pause_resume()
    test_pause_hold_escape()
    test_pause_then_stop()
    test_no_window_then_waiting_then_stop()
    test_one_capture_per_frame()
    test_bad_frame_in_pipeline()
    test_tempo_settings()
    print("ВСЕ ТЕСТЫ ПРИЁМНИКА ПРОЙДЕНЫ")


if __name__ == "__main__":
    main()

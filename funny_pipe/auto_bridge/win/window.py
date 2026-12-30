"""Win32: поиск/захват окна-цели, клик мышью, ввод scan-кодами (SendInput).

Окно-цель — любое окно с удалённым рабочим столом (Termidesk, RDP и т.п.);
на мок-стенде — окно браузера со страницей моста.
Объединяет обвязку img_translator_v2 (быстрый захват ndarray, клик с паузой)
и 01-keyboard-transfer (ворота паузы при наборе, запасная активация окна).

Esc (глобально) — клавиша паузы: escape_down().
"""

import ctypes
import time
from ctypes import wintypes

from protocol import alphabet

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

try:
    user32.SetProcessDPIAware()
except Exception:
    pass


# ---------- структуры Win32 ----------

class RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.c_void_p)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_void_p)]


class _U(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", _U)]


INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
VK_ESCAPE = 0x1B
VK_RETURN = 0x0D
_SCAN_LALT = 0x38

user32.SendInput.argtypes = [wintypes.UINT, ctypes.c_void_p, ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = wintypes.BOOL
user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
user32.PrintWindow.restype = wintypes.BOOL
user32.WindowFromPoint.argtypes = [POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL
gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                            ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
gdi32.GetDIBits.restype = ctypes.c_int


def _send(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    n = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    if n != len(inputs):
        raise OSError(f"SendInput: отправлено {n}/{len(inputs)}, ошибка {ctypes.get_last_error()}")


# ---------- окно ----------

def client_rect_screen(hwnd):
    """Клиентская область окна в экранных координатах: (left, top, width, height)."""
    rc = RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rc)):
        raise OSError("GetClientRect не удался")
    pt = POINT(0, 0)
    if not user32.ClientToScreen(hwnd, ctypes.byref(pt)):
        raise OSError("ClientToScreen не удался")
    return pt.x, pt.y, rc.right - rc.left, rc.bottom - rc.top


def find_window(title_substr):
    """Ищет видимые окна, в заголовке которых есть подстрока.

    Возвращает список [(hwnd, title, area)] от большего к меньшему.
    """
    needle = (title_substr or "").lower()
    if not needle:
        return []
    found = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value
            if needle in title.lower():
                l, t, w, h = client_rect_screen(hwnd)
                if w > 0 and h > 0:
                    found.append((hwnd, title, w * h))
        except Exception:
            pass
        return True

    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    found.sort(key=lambda x: -x[2])
    return found


def _printwindow(hwnd, w, h):
    """Снимок окна целиком (PrintWindow) как массив RGB (h, w, 3); None — не вышло."""
    import numpy as np

    hdc_screen = user32.GetDC(None)
    hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
    hbmp = gdi32.CreateCompatibleBitmap(hdc_screen, w, h)
    old = gdi32.SelectObject(hdc_mem, hbmp)
    try:
        ok = user32.PrintWindow(hwnd, hdc_mem, 2)  # PW_RENDERFULLCONTENT
        if not ok:
            ok = user32.PrintWindow(hwnd, hdc_mem, 0)
        if not ok:
            return None
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h  # top-down
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB
        buf = (ctypes.c_ubyte * (w * h * 4))()
        got = gdi32.GetDIBits(hdc_mem, hbmp, 0, h, buf, ctypes.byref(bmi), 0)
        if got == 0:
            return None
        # BGRA-буфер -> RGB одним видом (без копий): перевёрнутый порядок каналов
        return np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 4)[..., 2::-1]
    finally:
        if old:
            gdi32.SelectObject(hdc_mem, old)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(None, hdc_screen)


def _is_blank(img):
    """Пустой/однотонный ли снимок — по подвыборке (каждый 16-й пиксель)."""
    import numpy as np
    arr = np.asarray(img)
    if arr.size == 0:
        return True
    sub = arr[::16, ::16]
    return float(sub.mean()) < 1.0 or float(sub.std()) < 0.5


def capture_client(hwnd, rect=None):
    """Снимок клиентской области окна: массив RGB (h, w, 3).

    Основной путь — снимок экрана: визуальный канал живёт в видимых пикселях,
    а PrintWindow у Chrome после смены лица страницы может вернуть устаревшее
    содержимое (проверено зондом 2026-12-28). PrintWindow — запасной путь для
    перекрытого/внеэкранного окна. None — снимка нет.
    """
    import numpy as np
    from PIL import ImageGrab
    l, t, w, h = rect if rect else client_rect_screen(hwnd)
    if w <= 0 or h <= 0:
        return None
    try:
        shot = ImageGrab.grab(bbox=(l, t, l + w, t + h), all_screens=True)
        grab = np.asarray(shot.convert("RGB"))
        if not _is_blank(grab):
            return grab
    except Exception:
        pass
    img = _printwindow(hwnd, w, h)
    if img is None or _is_blank(img):
        return None
    return img


def is_point_on_window(hwnd, x, y):
    h = user32.WindowFromPoint(POINT(int(x), int(y)))
    if not h:
        return False
    root = user32.GetAncestor(h, 2) or h  # GA_ROOT
    return root == hwnd


def is_foreground(hwnd) -> bool:
    """Окно-цель уже активно (фокус ввода на нём) — клик для фокуса не нужен."""
    try:
        return user32.GetForegroundWindow() == hwnd
    except Exception:
        return False


def activate_window(hwnd):
    """Выводит окно вперёд (обычно клик сам активирует; это запасной путь)."""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.1)
    if user32.GetForegroundWindow() == hwnd:
        return True
    # Windows разрешает вывод окна процессу, подавшему последнюю клавишу: короткое нажатие Alt
    _send(_kbd(_SCAN_LALT, KEYEVENTF_SCANCODE))
    _send(_kbd(_SCAN_LALT, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP))
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.1)
    return user32.GetForegroundWindow() == hwnd


# ---------- состояние клавиатуры (пауза) ----------

def escape_down() -> bool:
    """Нажата ли Esc прямо сейчас — глобально, физическое состояние клавиши."""
    return bool(user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000)


# ---------- ввод ----------

def click_at(x, y, gap: float = 0.05):
    """Один клик левой кнопкой в экранных координатах (двигает курсор).

    gap — время между нажатием и отпусканием кнопки. Приёмник экрана передаёт
    свой темп из настроек (0 — без паузы), передатчик клавиатуры использует
    дефолт, проверенный на реальной связке.
    """
    user32.SetCursorPos(int(x), int(y))
    down = INPUT(type=INPUT_MOUSE, u=_U(mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTDOWN, 0, None)))
    up = INPUT(type=INPUT_MOUSE, u=_U(mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, None)))
    _send(down)
    if gap > 0:
        time.sleep(gap)
    _send(up)


def _kbd(scan, flags, vk=0):
    return INPUT(type=INPUT_KEYBOARD, u=_U(ki=KEYBDINPUT(vk, scan, flags, 0, None)))


def send_char(ch, delay=0.002):
    """Один символ алфавита scan-кодами (US): точно доходит через Termidesk/TERA."""
    scan, shift = alphabet.char_to_key(ch)
    if shift:
        _send(_kbd(alphabet.SCAN_LSHIFT, KEYEVENTF_SCANCODE))
    _send(_kbd(scan, KEYEVENTF_SCANCODE))
    _send(_kbd(scan, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP))
    if shift:
        _send(_kbd(alphabet.SCAN_LSHIFT, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP))
    if delay:
        time.sleep(delay)


def send_enter():
    # как в rate_probe: VK_RETURN + скан-код, флаги 0
    _send(_kbd(alphabet.SCAN_ENTER, 0, vk=VK_RETURN))
    _send(_kbd(alphabet.SCAN_ENTER, KEYEVENTF_KEYUP, vk=VK_RETURN))


def type_line(line, delay=0.002, gate=None):
    """Набирает строку символов алфавита и завершает Enter.

    gate() вызывается перед каждым символом — ворота паузы/останова передатчика.
    """
    for ch in line:
        if gate:
            gate()
        send_char(ch, delay)
    if gate:
        gate()
    send_enter()
    time.sleep(0.015)

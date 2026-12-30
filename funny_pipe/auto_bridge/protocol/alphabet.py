"""Алфавит base64: отправка US scan-кодами, приём по event.code + shiftKey.

Проверено через Termidesk/TERA: SendInput с KEYEVENTF_SCANCODE доходит точно,
раскладка удалённой машины не важна, если приёмник декодирует по
`event.code` (+ shiftKey), а не по символу.
"""

ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"

# US QWERTY set-1 scan codes (аппаратные коды)
_LETTER_SCAN = {
    "q": 0x10, "w": 0x11, "e": 0x12, "r": 0x13, "t": 0x14,
    "y": 0x15, "u": 0x16, "i": 0x17, "o": 0x18, "p": 0x19,
    "a": 0x1E, "s": 0x1F, "d": 0x20, "f": 0x21, "g": 0x22,
    "h": 0x23, "j": 0x24, "k": 0x25, "l": 0x26,
    "z": 0x2C, "x": 0x2D, "c": 0x2E, "v": 0x2F, "b": 0x30,
    "n": 0x31, "m": 0x32,
}
_DIGIT_SCAN = {
    "1": 0x02, "2": 0x03, "3": 0x04, "4": 0x05, "5": 0x06,
    "6": 0x07, "7": 0x08, "8": 0x09, "9": 0x0A, "0": 0x0B,
}
SCAN_EQUAL = 0x0D      # '+': Shift + '=' (US)
SCAN_SLASH = 0x35      # '/'
SCAN_LSHIFT = 0x2A
SCAN_ENTER = 0x1C
VK_RETURN = 0x0D

# сканы используемых символов -> event.code (для сверки/тестов)
SCAN_TO_CODE = {v: "Key" + k.upper() for k, v in _LETTER_SCAN.items()}
SCAN_TO_CODE.update({v: "Digit" + k for k, v in _DIGIT_SCAN.items()})
SCAN_TO_CODE[SCAN_EQUAL] = "Equal"
SCAN_TO_CODE[SCAN_SLASH] = "Slash"


def char_to_key(ch: str):
    """Символ алфавита -> (scan, shift) для SendInput."""
    if len(ch) != 1:
        raise ValueError(f"ожидался один символ, получено {ch!r}")
    if ch == "+":
        return SCAN_EQUAL, True
    if ch == "/":
        return SCAN_SLASH, False
    low = ch.lower()
    if low in _LETTER_SCAN:
        return _LETTER_SCAN[low], ch.isupper()
    if ch in _DIGIT_SCAN:
        return _DIGIT_SCAN[ch], False
    raise ValueError(f"символ {ch!r} не из алфавита base64")


def event_to_char(code: str, shift_key: bool):
    """event.code + shiftKey -> символ алфавита, '\\n' для Enter, None для прочих.

    Не зависит от раскладки удалённой машины: используются только физические коды.
    """
    code = code or ""
    if code in ("Enter", "NumpadEnter"):
        return "\n"
    if len(code) == 4 and code.startswith("Key") and "A" <= code[3] <= "Z":
        letter = code[3]
        return letter if shift_key else letter.lower()
    if code.startswith("Digit") and len(code) == 6 and code[5].isdigit():
        if shift_key:
            return None
        return code[5]
    if code == "Equal" and shift_key:
        return "+"
    if code == "Slash" and not shift_key:
        return "/"
    return None

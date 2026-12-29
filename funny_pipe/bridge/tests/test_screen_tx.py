"""Тесты экранного передатчика ПК: сессии/кадры на диске, кадры ≡ encode_frames, TTL."""

import random
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from protocol.encoder import MAGENTA, decode_frame, encode_frames
from pc import screen_tx as stx

W, H, PALETTE = 64, 48, 16


def rows_to_grid(rows: list[str]) -> list[list[int]]:
    return [[MAGENTA if ch == "M" else int(ch, 16) for ch in row] for row in rows]


def test_stream() -> None:
    rng = random.Random(5)
    src = Path(tempfile.mkdtemp(prefix="fpipe_tx_"))
    payload = rng.randbytes(4000)
    (src / "data.bin").write_bytes(payload)

    meta = stx.start_transfer([str(src / "data.bin")], grid=[W, H], palette=PALETTE)
    assert meta["grid"] == [W, H] and meta["palette"] == PALETTE
    assert meta["total"] >= 3, "мало кадров для проверки"
    sid = meta["sid"]
    session = stx._sessions[sid]
    zip_bytes = session["path"].read_bytes()
    assert zipfile.ZipFile(session["path"]).testzip() is None
    with zipfile.ZipFile(session["path"]) as zf:
        assert zf.read("data.bin") == payload

    frames = encode_frames(zip_bytes, W, H, PALETTE)
    assert len(frames) == meta["total"]
    parts = []
    for i in range(meta["total"]):
        got = stx.get_frame(sid, i)
        assert got["rows"] == frames[i].as_dict()["rows"], f"кадр {i} не совпал с encode_frames"
        parts.append(decode_frame(rows_to_grid(got["rows"])))
    assert b"".join(parts) == zip_bytes, "сборка кадров != zip сессии"
    print(f"ok: {meta['total']} кадров по запросу, {meta['zip_size']} байт, бит-в-байт")

    try:
        stx.get_frame(sid, meta["total"])
        raise AssertionError("ожидались границы кадра")
    except ValueError:
        pass
    try:
        stx.get_frame("0" * 16, 0)
        raise AssertionError("ожидалась ошибка сессии")
    except stx.SessionError:
        pass
    session["created"] -= stx.SESSION_TTL + 1
    try:
        stx.get_frame(sid, 0)
        raise AssertionError("ожидался TTL")
    except stx.SessionError:
        pass
    stx._cleanup_sessions()
    assert sid not in stx._sessions and not session["path"].exists(), "протухший файл не стёрт"
    print("ok: границы и TTL сессий")
    shutil.rmtree(src, ignore_errors=True)


def test_defaults_and_active_meta() -> None:
    from protocol import settings as S

    tmp = Path(tempfile.mkdtemp(prefix="fpipe_tx_def_"))
    old_settings_path = S.SETTINGS_PATH
    S.SETTINGS_PATH = tmp / "settings.yaml"
    try:
        meta = stx.start_transfer([], grid=None, palette=None)  # пустые пути — ошибка
        raise AssertionError("пустые пути должны отклоняться")
    except ValueError:
        pass
    try:
        src = Path(tempfile.mkdtemp(prefix="fpipe_tx_meta_"))
        (src / "a.txt").write_bytes(b"123")
        meta = stx.start_transfer([str(src / "a.txt")])  # сетка/палитра из settings.yaml
        assert meta["grid"] == [192, 128] and meta["palette"] == 16, meta
        active = stx.active_session_meta()
        assert active is not None and active["total"] == meta["total"]
        assert active["sid"] is None  # наружу sid не отдаётся
        print("ok: дефолты сетки/палитры из settings.yaml, мета активной сессии")
        shutil.rmtree(src, ignore_errors=True)
    finally:
        S.SETTINGS_PATH = old_settings_path
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    test_stream()
    test_defaults_and_active_meta()
    print("ВСЕ ТЕСТЫ ЭКРАННОГО ПЕРЕДАТЧИКА ПРОЙДЕНЫ")


if __name__ == "__main__":
    main()

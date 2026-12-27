"""Тесты передатчика v2: сессии/кадры на диске, /api/frame ≡ encode_frames,
дефолты интерфейса из .env."""

import random
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import HTTPException

from protocol import envconfig
from protocol.encoder import MAGENTA, decode_frame, encode_frames
import transmitter.app as app

W, H, PALETTE = 64, 48, 16


def rows_to_grid(rows: list[str]) -> list[list[int]]:
    return [[MAGENTA if ch == "M" else int(ch, 16) for ch in row] for row in rows]


def expect_http(fn, status: int):
    try:
        fn()
        raise AssertionError(f"ожидалась HTTPException {status}")
    except HTTPException as e:
        assert e.status_code == status, e.status_code


def test_stream() -> None:
    rng = random.Random(5)
    src = Path(tempfile.mkdtemp(prefix="itv2_tx_"))
    payload = rng.randbytes(4000)
    (src / "data.bin").write_bytes(payload)

    meta = app.transmit(app.TransmitRequest(paths=[str(src / "data.bin")], grid=[W, H], palette=PALETTE))
    assert meta["grid"] == [W, H] and meta["palette"] == PALETTE
    assert meta["total"] >= 3, "мало кадров для проверки"
    sid = meta["sid"]
    session = app._sessions[sid]
    zip_bytes = session["path"].read_bytes()
    assert zipfile.ZipFile(session["path"]).testzip() is None
    with zipfile.ZipFile(session["path"]) as zf:
        assert zf.read("data.bin") == payload

    frames = encode_frames(zip_bytes, W, H, PALETTE)
    assert len(frames) == meta["total"]
    parts = []
    for i in range(meta["total"]):
        got = app.frame(sid=sid, i=i)
        assert got["rows"] == frames[i].as_dict()["rows"], f"кадр {i} не совпал с encode_frames"
        parts.append(decode_frame(rows_to_grid(got["rows"])))
    assert b"".join(parts) == zip_bytes, "сборка кадров != zip сессии"
    print(f"ok: {meta['total']} кадров по запросу, {meta['zip_size']} байт, бит-в-байт")

    expect_http(lambda: app.frame(sid=sid, i=meta["total"]), 400)
    expect_http(lambda: app.frame(sid="0" * 16, i=0), 410)
    session["created"] -= app.SESSION_TTL + 1
    expect_http(lambda: app.frame(sid=sid, i=0), 410)
    app._cleanup_sessions()
    assert sid not in app._sessions and not session["path"].exists(), "протухший файл не стёрт"
    print("ok: границы и TTL сессий")
    shutil.rmtree(src, ignore_errors=True)


def test_config_defaults() -> None:
    from protocol import settings as S

    tmp = Path(tempfile.mkdtemp(prefix="itv2_cfg_"))
    old_settings_path, old_env = S.SETTINGS_PATH, envconfig.ENV_PATH
    try:
        S.SETTINGS_PATH = tmp / "settings.yaml"
        envconfig.ENV_PATH = tmp / "missing.env"
        cfg = app.load_ui_defaults()
        assert cfg["grid_w"] == 192 and cfg["grid_h"] == 128, cfg
        assert cfg["cell_px"] == 5 and cfg["colors"] == 16, cfg
        assert cfg["default_folder"] is None and cfg["last_path"] is None
        print("ok: без settings.yaml/.env — встроенные дефолты")

        tmp_env = tmp / ".env_test"
        tmp_env.write_text(
            "GRID_W=96\nGRID_H=64\nCELL_PX=4\nCOLORS=8\n"
            "TARGET_WINDOW_TITLE=My Window\nSCAN_FPS=7\nACTION_TIMEOUT_MS=1500\n"
            "OUT_DIR=received\nTX_PORT=9900\nRX_PORT=9901\n",
            encoding="utf-8",
        )
        envconfig.ENV_PATH = tmp_env
        cfg = app.load_ui_defaults()
        assert cfg["grid_w"] == 96 and cfg["grid_h"] == 64, cfg
        assert cfg["cell_px"] == 4 and cfg["colors"] == 8, cfg
        assert app.tx_port() == 9900
        # кривые значения legacy .env откатываются
        tmp_env.write_text("GRID_W=abc\nGRID_H=99999\nCELL_PX=1\nCOLORS=3\nTX_PORT=xxx\n", encoding="utf-8")
        cfg = app.load_ui_defaults()
        assert cfg["grid_w"] == 192 and cfg["grid_h"] == 128, cfg
        assert cfg["cell_px"] == 5 and cfg["colors"] == 16, cfg
        assert app.tx_port() == 8800
        print("ok: legacy .env-дефолты и откат кривых значений; TX_PORT из .env")

        folder = tmp / "transfer"
        folder.mkdir()
        ok = app.api_settings_put({
            "transmitter": {"grid_w": 80, "grid_h": 48, "cell_px": 3,
                            "colors": 8, "default_folder": str(folder),
                            "max_zip_mb": 10},
        })
        assert ok["transmitter"]["grid_w"] == 80
        cfg = app.load_ui_defaults()
        assert cfg["grid_w"] == 80 and cfg["grid_h"] == 48, cfg
        assert cfg["cell_px"] == 3 and cfg["colors"] == 8, cfg
        assert cfg["default_folder"] == str(folder.resolve()), cfg
        assert app.max_zip_bytes() == 10 * 1024 * 1024
        expect_http(lambda: app.api_settings_put({"transmitter": {"cell_px": 1}}), 400)
        print("ok: /api/settings переключает дефолты и max_zip_bytes, валидирует")
    finally:
        S.SETTINGS_PATH, envconfig.ENV_PATH = old_settings_path, old_env
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    test_stream()
    test_config_defaults()
    print("ВСЕ ТЕСТЫ ПЕРЕДАТЧИКА ПРОЙДЕНЫ")


if __name__ == "__main__":
    main()

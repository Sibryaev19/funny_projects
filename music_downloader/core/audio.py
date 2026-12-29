"""Аудио: конвертация в MP3, ID3-теги, обложка, утилиты чтения метаданных."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import imageio_ffmpeg
from mutagen.id3 import APIC, ID3, ID3NoHeaderError, TIT2, TPE1, TRCK
from mutagen.mp3 import MP3

_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


def ffmpeg_exe() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


def download_bytes(url: str, timeout: int = 30) -> bytes:
    from curl_cffi import requests as curl_requests

    response = curl_requests.get(url, timeout=timeout, headers={"User-Agent": _UA})
    if response.status_code != 200:
        raise RuntimeError(f"HTTP {response.status_code} при загрузке {url}")
    return response.content


def convert_to_mp3(
    src: Path,
    dst: Path,
    bitrate: int = 320,
    log=None,
) -> Path:
    """Конвертирует аудио в MP3 CBR. Уже 320-kbps mp3 просто копируется."""
    if str(src).lower().endswith(".mp3"):
        try:
            if MP3(str(src)).info.bitrate >= bitrate * 1000 - 1000:
                shutil.copyfile(src, dst)
                return dst
        except Exception:
            pass

    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(src),
        "-vn",
        "-map_metadata",
        "-1",
        "-acodec",
        "libmp3lame",
        "-b:a",
        f"{bitrate}k",
        "-id3v2_version",
        "3",
        str(dst),
    ]
    if log:
        log(f"    конвертация в mp3 {bitrate} kbps...")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not dst.exists() or dst.stat().st_size == 0:
        msg = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise RuntimeError("ffmpeg: " + (msg[-1] if msg else f"код {proc.returncode}"))
    return dst


def ensure_jpeg(data: bytes, quality: int = 95) -> bytes | None:
    """Возвращает JPEG-байты (конвертирует из png/webp при необходимости)."""
    if not data:
        return None
    if data[:2] == b"\xff\xd8":
        return data
    q = max(2, min(31, round(31 - (max(1, min(100, quality)) / 100) * 29)))
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "cover.img"
        dst = Path(td) / "cover.jpg"
        src.write_bytes(data)
        cmd = [
            ffmpeg_exe(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(src),
            "-frames:v",
            "1",
            "-q:v",
            str(q),
            str(dst),
        ]
        proc = subprocess.run(cmd, capture_output=True)
        if proc.returncode != 0 or not dst.exists():
            return None
        out = dst.read_bytes()
        return out or None


def write_tags(
    path: Path,
    artist: str,
    title: str,
    track_num: int | None = None,
    total: int | None = None,
    cover_jpeg: bytes | None = None,
) -> None:
    try:
        tags = ID3(str(path))
    except ID3NoHeaderError:
        tags = ID3()
    tags.delall("TIT2")
    tags.delall("TPE1")
    tags.delall("TRCK")
    tags.add(TIT2(encoding=3, text=[title or "unknown"]))
    tags.add(TPE1(encoding=3, text=[artist or "unknown"]))
    if track_num is not None:
        text = f"{track_num}/{total}" if total else str(track_num)
        tags.add(TRCK(encoding=3, text=[text]))
    if cover_jpeg:
        tags.delall("APIC")
        tags.add(
            APIC(
                encoding=3,
                mime="image/jpeg",
                type=3,
                desc="Cover",
                data=cover_jpeg,
            )
        )
    tags.save(str(path), v2_version=3)


def get_duration(path: Path) -> float:
    try:
        return float(MP3(str(path)).info.length)
    except Exception:
        return 0.0


def read_tags(path: Path) -> tuple[str, str]:
    """Возвращает (artist, title) из ID3 или пустые строки."""
    artist = title = ""
    try:
        tags = ID3(str(path))
        tpe1 = tags.get("TPE1")
        tit2 = tags.get("TIT2")
        if tpe1 and getattr(tpe1, "text", None):
            artist = str(tpe1.text[0])
        if tit2 and getattr(tit2, "text", None):
            title = str(tit2.text[0])
    except Exception:
        pass
    return artist, title

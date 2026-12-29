"""Общая база источников на yt-dlp (YouTube, SoundCloud)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Callable

import yt_dlp

from core.audio import download_bytes
from core.config import Config
from core.models import Track

from .base import BaseSource

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _clean_error(exc: Exception) -> str:
    msg = _ANSI.sub("", str(exc))
    msg = msg.replace("ERROR: ", "")
    return msg.strip()


class YtDlpSource(BaseSource):
    extractor_prefix = ""

    def _check_input(self, value: str) -> str:
        value = (value or "").strip()
        if not value:
            raise RuntimeError("Не указана ссылка")
        return value

    def _base_opts(self) -> dict:
        return {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "socket_timeout": 30,
            "retries": 3,
            "extractor_retries": 3,
        }

    def resolve(
        self,
        action: str,
        values: dict[str, str],
        config: Config,
        log: Callable[[str], None] | None = None,
    ) -> list[Track]:
        url = self._check_input(values.get("input", ""))
        opts = {**self._base_opts(), "skip_download": True}
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
        except yt_dlp.utils.DownloadError as exc:
            raise RuntimeError(_clean_error(exc)) from exc
        if not info:
            raise RuntimeError("Не удалось получить информацию о треке")
        if info.get("entries"):
            entries = [e for e in info["entries"] if e]
            if len(entries) != 1:
                raise RuntimeError(
                    "Ожидается ссылка на один трек/видео, а не плейлист или список"
                )
            info = entries[0]

        title = str(info.get("track") or info.get("title") or "unknown").strip()
        artist = str(
            info.get("artist")
            or info.get("creator")
            or info.get("uploader")
            or ""
        ).strip()
        duration = int(info.get("duration") or 0)
        thumbnail = str(info.get("thumbnail") or "")
        if not thumbnail:
            thumbs = info.get("thumbnails") or []
            if thumbs:
                thumbnail = str(thumbs[-1].get("url") or "")
        webpage = str(info.get("webpage_url") or url)
        return [
            Track(
                source=self.name,
                artist=artist,
                title=title,
                duration=duration,
                source_id=str(info.get("id") or ""),
                source_url=webpage,
                thumbnail_url=thumbnail,
                extra={"extractor": str(info.get("extractor") or "")},
            )
        ]

    def download_audio(
        self,
        track: Track,
        work_dir: Path,
        config: Config,
        log: Callable[[str], None] | None = None,
    ) -> Path:
        url = track.source_url
        if not url:
            raise RuntimeError("Нет ссылки на источник трека")
        work_dir.mkdir(parents=True, exist_ok=True)
        opts = {
            **self._base_opts(),
            "format": "bestaudio/best",
            "outtmpl": str(work_dir / "audio.%(ext)s"),
            "overwrites": True,
            "noprogress": True,
        }
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
        except yt_dlp.utils.DownloadError as exc:
            raise RuntimeError(_clean_error(exc)) from exc

        candidates: list[Path] = []
        if info and info.get("requested_downloads"):
            for item in info["requested_downloads"]:
                fp = item.get("filepath")
                if fp:
                    candidates.append(Path(fp))
        for p in candidates:
            if p.exists():
                return p
        for p in sorted(work_dir.glob("audio.*")):
            if p.is_file() and p.stat().st_size > 0:
                return p
        raise RuntimeError("Файл аудио не найден после загрузки")

    def fetch_cover(self, track: Track, config: Config) -> bytes | None:
        if not track.thumbnail_url:
            return None
        try:
            return download_bytes(track.thumbnail_url)
        except Exception:
            return None

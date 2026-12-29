"""Имена файлов и санитизация."""

from __future__ import annotations

import re

from .models import Track

_INVALID = re.compile(r'[/\\:*?"<>|\x00-\x1f]')
_SPACES = re.compile(r"\s+")


def sanitize(text: str, limit: int = 120) -> str:
    text = str(text or "")
    text = _INVALID.sub("", text)
    text = _SPACES.sub(" ", text).strip().rstrip(".")
    return text[:limit].rstrip() or "unknown"


def default_filename(track: Track) -> str:
    if track.source == "youtube":
        base = sanitize(track.title or track.artist or "unknown")
    else:
        artist = sanitize(track.artist)
        title = sanitize(track.title)
        if track.artist and track.title:
            base = sanitize(f"{artist} - {title}")
        else:
            base = artist if track.artist else title
    return f"{base}.mp3"


def filename_for(track: Track, manual: str | None = None) -> str:
    if manual and str(manual).strip():
        base = str(manual).strip()
        if base.lower().endswith(".mp3"):
            base = base[:-4]
        return f"{sanitize(base)}.mp3"
    return default_filename(track)

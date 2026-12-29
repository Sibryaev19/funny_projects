"""Регистрация и получение источников."""

from __future__ import annotations

from .base import BaseSource
from .soundcloud import SoundCloudSource
from .youtube import YouTubeSource
from .vk import VkSource

_SOURCES: dict[str, BaseSource] = {
    s.name: s for s in (VkSource(), YouTubeSource(), SoundCloudSource())
}


def get_source(name: str) -> BaseSource:
    key = (name or "").strip().lower()
    if key not in _SOURCES:
        names = ", ".join(_SOURCES)
        raise ValueError(f"Неизвестный источник: {name!r}. Доступны: {names}")
    return _SOURCES[key]


def all_sources() -> list[BaseSource]:
    return list(_SOURCES.values())

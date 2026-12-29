"""Источник YouTube: ссылка на видео → аудио."""

from __future__ import annotations

from core.models import ActionField, ActionSpec

from .ytdlp_source import YtDlpSource


class YouTubeSource(YtDlpSource):
    name = "youtube"
    display_name = "YouTube"
    actions = {
        "track": ActionSpec(
            name="track",
            label="Видео по ссылке",
            description="Скачать звук из одного видео YouTube",
            fields=[
                ActionField(
                    name="input",
                    label="Ссылка на видео",
                    placeholder="https://www.youtube.com/watch?v=...",
                )
            ],
        ),
    }

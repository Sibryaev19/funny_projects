"""Источник SoundCloud: ссылка на трек → аудио."""

from __future__ import annotations

from core.models import ActionField, ActionSpec

from .ytdlp_source import YtDlpSource


class SoundCloudSource(YtDlpSource):
    name = "soundcloud"
    display_name = "SoundCloud"
    actions = {
        "track": ActionSpec(
            name="track",
            label="Трек по ссылке",
            description="Скачать один трек SoundCloud",
            fields=[
                ActionField(
                    name="input",
                    label="Ссылка на трек",
                    placeholder="https://soundcloud.com/artist/track",
                )
            ],
        ),
    }

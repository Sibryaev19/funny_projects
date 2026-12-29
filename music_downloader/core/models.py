"""Общие модели данных."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ActionField:
    name: str
    label: str
    placeholder: str = ""
    required: bool = True
    default: str = ""
    type: str = "text"

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "placeholder": self.placeholder,
            "required": self.required,
            "default": self.default,
            "type": self.type,
        }


@dataclass
class ActionSpec:
    name: str
    label: str
    fields: list[ActionField]
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "description": self.description,
            "fields": [f.to_dict() for f in self.fields],
        }


@dataclass
class Track:
    source: str
    artist: str = ""
    title: str = ""
    duration: int = 0
    source_id: str = ""
    source_url: str = ""
    thumbnail_url: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "artist": self.artist,
            "title": self.title,
            "duration": self.duration,
            "source_id": self.source_id,
            "source_url": self.source_url,
            "thumbnail_url": self.thumbnail_url,
        }

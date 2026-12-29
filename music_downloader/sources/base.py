"""Контракт источника музыки."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Callable

from core.config import Config
from core.models import ActionSpec, Track


class BaseSource(ABC):
    name: str = ""
    display_name: str = ""
    actions: dict[str, ActionSpec] = {}

    def status(self, config: Config) -> dict:
        return {"configured": True, "message": ""}

    def schema(self, config: Config) -> dict:
        return {
            "name": self.name,
            "display_name": self.display_name,
            "status": self.status(config),
            "actions": [a.to_dict() for a in self.actions.values()],
        }

    @abstractmethod
    def resolve(
        self,
        action: str,
        values: dict[str, str],
        config: Config,
        log: Callable[[str], None] | None = None,
    ) -> list[Track]:
        ...

    @abstractmethod
    def download_audio(
        self,
        track: Track,
        work_dir: Path,
        config: Config,
        log: Callable[[str], None] | None = None,
    ) -> Path:
        ...

    def fetch_cover(self, track: Track, config: Config) -> bytes | None:
        return None

    def auth_interactive(self, config: Config, log=print) -> None:
        raise NotImplementedError(f"Источник {self.name} не поддерживает авторизацию")

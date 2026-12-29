"""Persistent player profiles keyed by nickname.

Stored in a JSON file (data/players.json by default). Coins and energy are
carried between sessions; stats are cumulative. Writes are atomic.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

STATS_DEFAULTS = {
    "kills": 0,
    "deaths": 0,
    "rooms_cleared": 0,
    "bosses_killed": 0,
    "best_depth": 0,
    "play_seconds": 0.0,
}


def _normalize(profile: dict, start_coins: int, start_energy: int) -> dict:
    profile = profile if isinstance(profile, dict) else {}
    coins = profile.get("coins", start_coins)
    energy = profile.get("energy", start_energy)
    stats_in = profile.get("stats") if isinstance(profile.get("stats"), dict) else {}
    stats = {}
    for key, default in STATS_DEFAULTS.items():
        value = stats_in.get(key, default)
        stats[key] = float(value) if key == "play_seconds" else int(value)
    return {"coins": int(coins), "energy": int(energy), "stats": stats}


class ProfileStore:
    def __init__(self, path: str | os.PathLike, start_coins: int, start_energy: int):
        self.path = Path(path)
        self.start_coins = int(start_coins)
        self.start_energy = int(start_energy)
        self.data: dict[str, dict] = {}
        self.dirty: set[str] = set()
        self.load()

    def load(self) -> None:
        if not self.path.is_file():
            self.data = {}
            return
        try:
            with self.path.open("r", encoding="utf-8") as fh:
                raw = json.load(fh)
            if not isinstance(raw, dict):
                raw = {}
        except (OSError, json.JSONDecodeError):
            # A corrupted file should not prevent the game from starting.
            backup = self.path.with_suffix(self.path.suffix + ".broken")
            try:
                self.path.replace(backup)
            except OSError:
                pass
            raw = {}
        self.data = {}
        for name, profile in raw.items():
            if isinstance(name, str):
                self.data[name] = _normalize(profile, self.start_coins, self.start_energy)

    def get(self, name: str) -> dict:
        if name not in self.data:
            self.data[name] = _normalize({}, self.start_coins, self.start_energy)
            self.dirty.add(name)
        return self.data[name]

    def mark_dirty(self, name: str) -> None:
        self.dirty.add(name)

    def save(self) -> None:
        if not self.dirty:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            with tmp.open("w", encoding="utf-8") as fh:
                json.dump(self.data, fh, ensure_ascii=False, indent=2, sort_keys=True)
            os.replace(tmp, self.path)
            self.dirty.clear()
        except OSError as exc:  # pragma: no cover - disk issues are environment-specific
            print(f"[profiles] не удалось сохранить {self.path}: {exc}")

    def snapshot(self, name: str) -> dict:
        """Return a deep-ish copy safe to serialize."""
        profile = self.data.get(name)
        if profile is None:
            profile = _normalize({}, self.start_coins, self.start_energy)
        return {
            "coins": int(profile["coins"]),
            "energy": int(profile["energy"]),
            "stats": dict(profile["stats"]),
        }

"""Economy helpers: per-class energy caps."""
from __future__ import annotations


def class_energy_cap(cfg: dict, cls_key: str) -> int:
    cls_cfg = cfg.get("classes", {}).get(cls_key) or {}
    if "energy_cap" in cls_cfg:
        return max(1, int(cls_cfg["energy_cap"]))
    return max(1, int(cfg["economy"]["energy_cap"]))


def energy_cap_for(cfg: dict, player) -> int:
    return class_energy_cap(cfg, player.cls)

"""Loading and validation of config.json.

All balance numbers, chances and content tables live in config.json.
This module only validates structure and gives clear error messages.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = ROOT_DIR / "config.json"


class ConfigError(ValueError):
    """Raised when config.json is missing or malformed."""


def _require(mapping: dict, key: str, typ, where: str) -> Any:
    if not isinstance(mapping, dict) or key not in mapping:
        raise ConfigError(f"{where}: отсутствует обязательное поле '{key}'")
    value = mapping[key]
    if typ is not None and not isinstance(value, typ):
        raise ConfigError(
            f"{where}.{key}: ожидался тип {typ}, получено {type(value).__name__}"
        )
    return value


def _require_num(mapping: dict, key: str, where: str, minimum: float | None = None) -> float:
    value = _require(mapping, key, (int, float), where)
    if minimum is not None and value < minimum:
        raise ConfigError(f"{where}.{key}: значение {value} меньше {minimum}")
    return value


def _check_weights(mapping: dict, where: str) -> None:
    if not isinstance(mapping, dict) or not mapping:
        raise ConfigError(f"{where}: нужен непустой объект весов")
    total = 0.0
    for k, v in mapping.items():
        if not isinstance(v, (int, float)) or v < 0:
            raise ConfigError(f"{where}.{k}: вес должен быть числом >= 0")
        total += v
    if total <= 0:
        raise ConfigError(f"{where}: сумма весов должна быть > 0")


def _validate(cfg: dict) -> None:
    if not isinstance(cfg, dict):
        raise ConfigError("config.json: корень должен быть объектом")

    server = _require(cfg, "server", dict, "config")
    for key in ("host", "profile_file"):
        _require(server, key, str, "server")
    _require_num(server, "port", "server", 1)
    _require_num(server, "tick_rate", "server", 1)
    _require_num(server, "snapshot_rate", "server", 1)
    _require_num(server, "max_players", "server", 1)
    _require_num(server, "autosave_seconds", "server", 0)

    world = _require(cfg, "world", dict, "config")
    for key in ("room_width", "room_height", "tile_size"):
        _require_num(world, key, "world", 1)
    _check_weights(_require(world, "room_probs", dict, "world"), "world.room_probs")
    for key in ("enemy", "safe", "boss"):
        _require_num(world["room_probs"], key, "world.room_probs", 0)
    _check_weights(_require(world, "safe_subtypes", dict, "world"), "world.safe_subtypes")
    for key in ("shop", "supplies", "object"):
        _require_num(world["safe_subtypes"], key, "world.safe_subtypes", 0)
    for key in (
        "start_doors_min", "start_doors_max", "room_doors_min", "room_doors_max",
        "obstacle_clusters_min", "obstacle_clusters_max",
        "obstacle_size_min", "obstacle_size_max",
        "player_radius", "enemy_hitbox_factor", "enemy_contact_cooldown",
        "personal_pickup_radius", "pickup_range", "pickup_ttl",
        "pickup_scatter", "revive_time", "revive_range", "revive_hp_fraction",
        "clear_revive_hp_fraction", "room_clear_chest_chance", "chest_weapon_chance",
        "room_clear_potion_chance", "room_load_radius",
        "bounds_check_interval", "teleport_edge_margin",
    ):
        _require_num(world, key, "world", 0)
    waves = _require(world, "waves", dict, "world")
    for key in (
        "max_waves", "depth_divisor", "interval", "base_enemies",
        "enemies_per_depth", "max_wave_size", "spawn_min_distance",
    ):
        _require_num(waves, key, "world.waves", 0)
    limits = _require(world, "limits", dict, "world")
    for key in ("max_active_enemies", "max_room_alive", "max_bullets"):
        _require_num(limits, key, "world.limits", 1)
    arena = _require(world, "arena_blocks", dict, "world")
    for key in (
        "destructible_groups_min", "destructible_groups_max",
        "indestructible_groups_min", "indestructible_groups_max",
        "destructible_hp",
    ):
        _require_num(arena, key, "world.arena_blocks", 0)
    if arena["destructible_groups_min"] < 1 or arena["indestructible_groups_min"] < 1:
        raise ConfigError("world.arena_blocks: на арене нужны и разрушаемые, и неразрушаемые блоки")
    if arena["destructible_hp"] < 1:
        raise ConfigError("world.arena_blocks.destructible_hp: должен быть >= 1")

    economy = _require(cfg, "economy", dict, "config")
    for key in ("start_coins", "start_energy", "energy_cap"):
        _require_num(economy, key, "economy", 0)
    armor = _require(cfg, "armor", dict, "config")
    for key in ("regen_delay", "regen_rate"):
        _require_num(armor, key, "armor", 0)
    super_cfg = _require(cfg, "super", dict, "config")
    for key in ("max", "per_kill", "per_boss_kill"):
        _require_num(super_cfg, key, "super", 0)
    scaling = _require(cfg, "scaling", dict, "config")
    for key in (
        "hp_per_depth", "dmg_per_depth", "hp_per_extra_player",
        "dmg_per_extra_player", "count_per_extra_player",
        "difficulty_max", "difficulty_hp", "difficulty_dmg", "difficulty_count",
        "max_hit_fraction",
        "elite_depth_divisor", "elite_hp", "elite_dmg", "elite_speed",
    ):
        _require_num(scaling, key, "scaling", 0)
    _require(scaling, "elite_colors", list, "scaling")
    shops = _require(cfg, "shops", dict, "config")
    for key in ("offers", "min_weapons"):
        _require_num(shops, key, "shops", 0)
    safe_objects = _require(cfg, "safe_objects", dict, "config")
    for key in (
        "chest", "altar", "fountain", "altar_cost", "altar_super_gain",
        "fountain_heal_fraction", "supplies_min", "supplies_max",
    ):
        _require_num(safe_objects, key, "safe_objects", 0)
    boss_common = _require(cfg, "boss_common", dict, "config")
    for key in ("phase2_hp_fraction", "phase2_speed_mult", "phase2_cooldown_mult",
                "initial_cd_min", "initial_cd_max", "max_minions"):
        _require_num(boss_common, key, "boss_common", 0)

    abilities = _require(cfg, "abilities", dict, "config")
    supers = _require(cfg, "supers", dict, "config")
    weapons = _require(cfg, "weapons", dict, "config")
    enemies = _require(cfg, "enemies", dict, "config")
    bosses = _require(cfg, "bosses", dict, "config")
    items = _require(cfg, "items", dict, "config")
    classes = _require(cfg, "classes", dict, "config")
    if not all((abilities, supers, weapons, enemies, bosses, items, classes)):
        raise ConfigError("config: таблицы abilities/supers/weapons/enemies/bosses/items/classes не должны быть пустыми")

    for cid, c in classes.items():
        where = f"classes.{cid}"
        for key in ("name", "desc"):
            _require(c, key, str, where)
        for key in ("hp", "armor", "speed", "energy_cap"):
            _require_num(c, key, where, 1 if key == "energy_cap" else 0)
        skin = _require(c, "skin", dict, where)
        _require(skin, "body", str, where + ".skin")
        _require(skin, "accent", str, where + ".skin")
        _require(skin, "shape", str, where + ".skin")
        if _require(c, "ability", str, where) not in abilities:
            raise ConfigError(f"{where}.ability: неизвестная способность")
        if _require(c, "super", str, where) not in supers:
            raise ConfigError(f"{where}.super: неизвестна супер-способность")

    for aid, a in abilities.items():
        where = f"abilities.{aid}"
        _require(a, "name", str, where)
        _require(a, "desc", str, where)
        _require_num(a, "cooldown", where, 0)
    for sid, s in supers.items():
        where = f"supers.{sid}"
        _require(s, "name", str, where)
        _require(s, "desc", str, where)
        if "duration" in s:
            _require_num(s, "duration", where, 0)

    for wid, w in weapons.items():
        where = f"weapons.{wid}"
        _require(w, "name", str, where)
        _require(w, "desc", str, where)
        kind = _require(w, "kind", str, where)
        if kind not in ("gun", "melee", "rocket"):
            raise ConfigError(f"{where}.kind: допустимо gun/melee/rocket")
        for key in ("damage", "cooldown", "energy_cost", "price"):
            _require_num(w, key, where, 0)
        _require(w, "color", str, where)
        if kind in ("gun", "rocket"):
            for key in ("speed", "lifetime", "radius"):
                _require_num(w, key, where, 0)
        else:
            for key in ("range", "arc_deg"):
                _require_num(w, key, where, 0)
            if float(w["energy_cost"]) != 0:
                raise ConfigError(f"{where}.energy_cost: холодное оружие не должно тратить энергию")
            for key in ("windup", "active"):
                if key in w:
                    _require_num(w, key, where, 0)
            wu = float(w.get("windup", 0.0))
            act = float(w.get("active", 0.0))
            if wu + act > float(w["cooldown"]) + 1e-6:
                raise ConfigError(f"{where}: windup + active больше cooldown")
        if "knockback" in w:
            _require_num(w, "knockback", where, 0)
        if "starter_only" in w and not isinstance(w["starter_only"], bool):
            raise ConfigError(f"{where}.starter_only: ожидался bool")

    starter = _require(cfg["world"], "starter_weapon", str, "world")
    if starter not in weapons:
        raise ConfigError(f"world.starter_weapon: неизвестное оружие '{starter}'")

    unarmed = _require(cfg, "unarmed", dict, "config")
    for key in ("name", "desc", "color"):
        _require(unarmed, key, str, "unarmed")
    if _require(unarmed, "kind", str, "unarmed") != "melee":
        raise ConfigError("unarmed.kind: рука должна быть melee")
    for key in ("damage", "cooldown", "energy_cost", "range", "arc_deg"):
        _require_num(unarmed, key, "unarmed", 0)
    if float(unarmed["energy_cost"]) != 0:
        raise ConfigError("unarmed.energy_cost: рука не должна тратить энергию")
    for key in ("windup", "active"):
        _require_num(unarmed, key, "unarmed", 0)
    if float(unarmed["windup"]) + float(unarmed["active"]) > float(unarmed["cooldown"]) + 1e-6:
        raise ConfigError("unarmed: windup + active больше cooldown")
    if "knockback" in unarmed:
        _require_num(unarmed, "knockback", "unarmed", 0)

    for eid, e in enemies.items():
        where = f"enemies.{eid}"
        for key in ("name", "behavior", "color"):
            _require(e, key, str, where)
        for key in ("hp", "speed", "radius", "damage", "min_depth", "weight"):
            _require_num(e, key, where, 0)
        loot = _require(e, "loot", dict, where)
        for lk in ("coins", "energy"):
            l = _require(loot, lk, dict, where + ".loot")
            _require_num(l, "chance", f"{where}.loot.{lk}", 0)
            _require_num(l, "min", f"{where}.loot.{lk}", 0)
            _require_num(l, "max", f"{where}.loot.{lk}", 0)

    for bid, b in bosses.items():
        where = f"bosses.{bid}"
        for key in ("name", "behavior", "color"):
            _require(b, key, str, where)
        for key in ("hp", "speed", "radius", "damage"):
            _require_num(b, key, where, 0)
        loot = _require(b, "loot", dict, where)
        for lk in ("coins", "energy"):
            l = _require(loot, lk, dict, where + ".loot")
            _require_num(l, "min", f"{where}.loot.{lk}", 0)
            _require_num(l, "max", f"{where}.loot.{lk}", 0)
        summon = _require(b, "summon", dict, where)
        eid = summon.get("enemy")
        if eid not in enemies:
            raise ConfigError(f"{where}.summon.enemy: неизвестный враг '{eid}'")
        _require_num(summon, "cooldown", f"{where}.summon", 0)
        _require_num(summon, "count", f"{where}.summon", 1)
        for ring_key in ("phase2_ring", "rock"):
            if ring_key not in b:
                continue
            ring = _require(b, ring_key, dict, where)
            for key in ("cooldown", "count", "speed", "damage", "radius"):
                _require_num(ring, key, f"{where}.{ring_key}", 0)
            _require(ring, "color", str, f"{where}.{ring_key}")

    damage_mods = _require(cfg, "damage_mods", dict, "config")
    for key in ("name", "desc", "color"):
        _require(damage_mods, key, str, "damage_mods")
    _require_num(damage_mods, "chest_chance", "damage_mods", 0)
    _require_num(damage_mods, "bonus", "damage_mods", 0)
    if float(damage_mods["chest_chance"]) > 1.0:
        raise ConfigError("damage_mods.chest_chance: должен быть в диапазоне 0..1")

    upgrades = _require(cfg, "upgrades", dict, "config")
    for key in ("max_stacks", "boss_drops"):
        _require_num(upgrades, key, "upgrades", 0)
    for uid, up in upgrades.items():
        if uid in ("max_stacks", "boss_drops"):
            continue
        where = f"upgrades.{uid}"
        if not isinstance(up, dict):
            raise ConfigError(f"{where}: ожидался объект")
        for key in ("name", "desc", "color"):
            _require(up, key, str, where)
        _require_num(up, "value", where, 0)

    for iid, it in items.items():
        where = f"items.{iid}"
        for key in ("name", "desc", "effect", "color"):
            _require(it, key, str, where)
        _require_num(it, "price", where, 0)
        if it["effect"] not in ("heal", "bomb", "shield", "speed", "super"):
            raise ConfigError(f"{where}.effect: неизвестный эффект '{it['effect']}'")


def load_config(path: str | os.PathLike | None = None) -> dict:
    """Load config.json, validate it and return as a dict."""
    cfg_path = Path(path or os.environ.get("CONFIG_PATH") or DEFAULT_CONFIG_PATH)
    if not cfg_path.is_file():
        raise ConfigError(f"Файл конфигурации не найден: {cfg_path}")
    try:
        with cfg_path.open("r", encoding="utf-8") as fh:
            cfg = json.load(fh)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"config.json: ошибка JSON: {exc}") from exc
    _validate(cfg)
    return cfg


def resolve_path(cfg_path: str | os.PathLike | None = None) -> Path:
    return Path(cfg_path or os.environ.get("CONFIG_PATH") or DEFAULT_CONFIG_PATH).resolve()

"""Serialization of server -> client messages."""
from __future__ import annotations

from .entities import Room


def meta_payload(cfg: dict) -> dict:
    world_cfg = cfg["world"]
    return {
        "classes": cfg["classes"],
        "abilities": cfg["abilities"],
        "supers": cfg["supers"],
        "weapons": cfg["weapons"],
        "items": cfg["items"],
        "enemies": cfg["enemies"],
        "bosses": cfg["bosses"],
        "elite_colors": cfg["scaling"].get("elite_colors", []),
        "super": {"max": cfg["super"]["max"]},
        "world": {
            "room_width": world_cfg["room_width"],
            "room_height": world_cfg["room_height"],
            "tile_size": world_cfg["tile_size"],
            "player_radius": world_cfg["player_radius"],
            "pickup_range": world_cfg["pickup_range"],
            "revive_time": world_cfg["revive_time"],
            "starter_weapon": world_cfg.get("starter_weapon"),
        },
    }


def room_message(world, room: Room, transition: dict | None = None) -> dict:
    return {
        "t": "room",
        "id": room.id,
        "gx": room.gx,
        "gy": room.gy,
        "type": room.type,
        "subtype": room.subtype,
        "depth": room.depth,
        "w": room.w,
        "h": room.h,
        "rows": list(room.rows),
        "doors": list(room.doors.keys()),
        "locked": room.locked,
        "visited": room.visited,
        "cleared": room.cleared,
        "neighbors": world.floor.neighbor_info(room),
        "tr": transition,
    }


def _player_entry(p, world) -> dict:
    return {
        "id": p.id,
        "n": p.name,
        "cl": p.cls,
        "x": round(p.x, 3),
        "y": round(p.y, 3),
        "a": round(p.aim, 3),
        "hp": round(p.hp, 1),
        "ar": round(p.armor, 1),
        "dn": 1 if p.downed else 0,
        "rv": round(min(1.0, max(0.0, p.revive_progress)), 2),
        "iv": round(max(0.0, p.invuln_until - world.time), 2),
        "ds": 1 if world.time < p.dash_until else 0,
        "w": p.weapons[p.slot],
    }


def _enemy_entry(e) -> dict:
    return {
        "id": e.id,
        "k": e.kind,
        "x": round(e.x, 3),
        "y": round(e.y, 3),
        "hp": round(e.hp, 1),
        "mhp": round(e.max_hp, 1),
        "r": round(e.radius, 2),
        "st": e.ai_state,
        "el": e.tier,
        "sl": round(e.slow_factor, 2),
        "b": 1 if e.is_boss else 0,
        "ph": e.phase,
    }


def state_message(world, p) -> dict:
    room = world.floor.rooms[p.room_id]
    cfg = world.cfg
    players = [
        _player_entry(q, world)
        for q in world.players.values()
        if q.room_id == room.id
    ]
    enemies = [_enemy_entry(e) for e in room.enemies]
    bullets = [
        {
            "id": b.id,
            "x": round(b.x, 2),
            "y": round(b.y, 2),
            "r": round(b.radius, 2),
            "c": b.color,
            "en": 0 if b.friendly else 1,
            "k": 1 if b.kind == "rocket" else 0,
        }
        for b in room.bullets
    ]
    pickups = [
        {
            "id": pk.id,
            "k": pk.kind,
            "x": round(pk.x, 2),
            "y": round(pk.y, 2),
            "amt": pk.amount,
            "w": pk.weapon,
            "it": pk.item,
        }
        for pk in room.pickups
        if pk.owner is None or pk.owner == p.id
    ]
    objects = [
        {
            "id": o.id,
            "k": o.kind,
            "x": round(o.x, 2),
            "y": round(o.y, 2),
            "price": o.price,
            "w": o.weapon,
            "it": o.item,
            "st": o.state,
        }
        for o in room.objects
    ]
    events = [
        ev for rid, ev in world.events
        if rid is None or rid == p.room_id
    ]
    cls = cfg["classes"][p.cls]
    abil = cfg["abilities"][cls["ability"]]
    you = {
        "coins": p.coins,
        "energy": p.energy,
        "super": round(p.super_charge, 1),
        "abil_cd": round(max(0.0, p.ability_cd), 2),
        "abil_cd_max": float(abil["cooldown"]),
        "weapons": [p.weapons[0], p.weapons[1]],
        "slot": p.slot,
        "item": p.item,
        "spd_left": round(max(0.0, p.speed_buff_until - world.time), 2),
        "super_active": p.super_kind,
        "super_left": round(max(0.0, p.super_until - world.time), 2),
        "dash_left": round(max(0.0, p.dash_until - world.time), 3),
        "dash_vx": round(p.dash_vx, 2),
        "dash_vy": round(p.dash_vy, 2),
        "seq": p.last_seq,
        "stats": dict(p.profile.get("stats", {})),
    }
    msg = {
        "t": "state",
        "tick": world.tick_no,
        "phase": world.phase,
        "creator": world.creator_id,
        "online": len(world.players),
        "room": p.room_id,
        "locked": room.locked,
        "players": players,
        "enemies": enemies,
        "bullets": bullets,
        "pickups": pickups,
        "objects": objects,
        "you": you,
        "ev": events,
    }
    if p.id == world.creator_id:
        msg["admin_players"] = [
            {
                "id": q.id, "n": q.name, "cl": q.cls,
                "hp": round(q.hp, 1), "mhp": round(q.max_hp, 1),
                "coins": q.coins, "energy": q.energy, "room": q.room_id,
                "dn": 1 if q.downed else 0,
            }
            for q in sorted(world.players.values(), key=lambda x: x.id)
        ]
    return msg

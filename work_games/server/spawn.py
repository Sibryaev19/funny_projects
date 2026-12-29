"""Enemy/object spawning, waves, loot and room-clear rules."""
from __future__ import annotations

import math
import random

from . import rooms as room_utils
from .economy import energy_cap_for
from .entities import Enemy, Pickup, Room, RoomObject
from .floor import weighted_choice


# ---------------------------------------------------------------------------
# Scaling helpers
# ---------------------------------------------------------------------------

def elite_tier(cfg: dict, depth: int) -> int:
    div = max(1, int(cfg["scaling"]["elite_depth_divisor"]))
    return depth // div


def elite_color(cfg: dict, tier: int, base_color: str) -> str:
    colors = cfg["scaling"].get("elite_colors") or []
    if tier <= 0 or not colors:
        return base_color
    return colors[(tier - 1) % len(colors)]


def wave_count(cfg: dict, depth: int) -> int:
    w = cfg["world"]["waves"]
    div = max(1, int(w["depth_divisor"]))
    return 1 + min(int(w["max_waves"]) - 1, (depth + 1) // div)


def spawn_difficulty(world) -> int:
    scaling = world.cfg["scaling"]
    raw = int(getattr(world, "difficulty", 0))
    return max(0, min(raw, int(scaling["difficulty_max"])))


def wave_size(cfg: dict, depth: int, n_players: int, difficulty: int = 0) -> int:
    w = cfg["world"]["waves"]
    scaling = cfg["scaling"]
    base = float(w["base_enemies"]) + float(w["enemies_per_depth"]) * depth
    count_mult = 1.0 + float(scaling["count_per_extra_player"]) * max(0, n_players - 1)
    count_mult *= 1.0 + float(scaling["difficulty_count"]) * max(0, int(difficulty))
    size = int(round(base * count_mult))
    return max(1, min(int(w["max_wave_size"]), size))


def enemy_pool(cfg: dict, depth: int) -> dict[str, float]:
    pool = {}
    for kind, e in cfg["enemies"].items():
        if depth >= int(e["min_depth"]) and float(e["weight"]) > 0:
            pool[kind] = float(e["weight"])
    if not pool:
        pool = {next(iter(cfg["enemies"].keys())): 1.0}
    return pool


def spawn_enemy(world, room: Room, kind: str, x: float, y: float, *,
                tier: int | None = None, is_boss: bool = False, mini: bool = False) -> Enemy | None:
    cfg = world.cfg
    limits = cfg["world"]["limits"]
    if len(room.enemies) >= int(limits["max_room_alive"]):
        return None
    active = sum(len(r.enemies) for r in world.floor.rooms.values())
    if active >= int(limits["max_active_enemies"]):
        return None
    table = cfg["bosses"] if is_boss else cfg["enemies"]
    if kind not in table:
        return None
    entry = table[kind]
    if tier is None:
        tier = 0 if is_boss else elite_tier(cfg, room.depth)
    if is_boss:
        tier = 0

    scaling = cfg["scaling"]
    depth = room.depth
    n_players = max(1, len(world.players))
    diff = spawn_difficulty(world)
    hp_mult = (1.0 + float(scaling["hp_per_depth"]) * depth) * (
        1.0 + float(scaling["hp_per_extra_player"]) * (n_players - 1)
    ) * (1.0 + float(scaling["difficulty_hp"]) * diff)
    dmg_scale = (1.0 + float(scaling["dmg_per_depth"]) * depth) * (
        1.0 + float(scaling["dmg_per_extra_player"]) * (n_players - 1)
    ) * (1.0 + float(scaling["difficulty_dmg"]) * diff)
    speed_mult = 1.0
    if mini:
        split = entry.get("split", {})
        base_hp = float(split.get("hp", entry["hp"] * 0.4))
        base_damage = float(split.get("damage", entry["damage"] * 0.5))
        base_speed = float(split.get("speed", entry["speed"]))
        radius = float(split.get("radius", entry["radius"] * 0.7))
    else:
        base_hp = float(entry["hp"])
        base_damage = float(entry["damage"])
        base_speed = float(entry["speed"])
        radius = float(entry["radius"])

    hp_mult *= 1.0 + float(scaling["elite_hp"]) * tier
    dmg_scale *= 1.0 + float(scaling["elite_dmg"]) * tier
    speed_mult *= 1.0 + float(scaling["elite_speed"]) * tier

    enemy = Enemy(
        id=world.new_id(),
        kind=kind,
        name=entry["name"],
        room_id=room.id,
        x=x,
        y=y,
        hp=base_hp * hp_mult,
        max_hp=base_hp * hp_mult,
        radius=radius,
        speed=base_speed * speed_mult,
        damage=base_damage * dmg_scale,
        color=elite_color(cfg, tier, entry["color"]),
        behavior=entry["behavior"],
        tier=tier,
        dmg_scale=dmg_scale,
        is_boss=is_boss,
        is_mini=mini,
    )
    room.enemies.append(enemy)
    return enemy


def spawn_wave(world, room: Room, wave_no: int) -> None:
    """Spawn one full batch directly (kept for tests / debug tools)."""
    cfg = world.cfg
    waves = cfg["world"]["waves"]
    pool = enemy_pool(cfg, room.depth)
    n_players = max(1, len(world.players))
    size = wave_size(cfg, room.depth, n_players, spawn_difficulty(world))
    avoid = [(p.x, p.y) for p in world.players.values() if p.room_id == room.id and not p.downed]
    min_dist = float(waves["spawn_min_distance"])
    for _ in range(size):
        kind = weighted_choice(world.rng, pool)
        x, y = room_utils.random_floor_pos(world.rng, room, avoid=avoid, min_dist=min_dist)
        e = spawn_enemy(world, room, kind, x, y)
        if e is not None:
            e.wave = wave_no


def _spawn_from_queue(world, room: Room) -> int:
    """Spawn queued enemies of triggered batches while room/global caps allow."""
    cfg = world.cfg
    if room.spawn_queue <= 0:
        return 0
    limits = cfg["world"]["limits"]
    cap_room = int(limits["max_room_alive"])
    cap_global = int(limits["max_active_enemies"])
    waves = cfg["world"]["waves"]
    pool = enemy_pool(cfg, room.depth)
    min_dist = float(waves["spawn_min_distance"])
    spawned = 0
    while room.spawn_queue > 0 and len(room.enemies) < cap_room:
        active = sum(len(r.enemies) for r in world.floor.rooms.values())
        if active >= cap_global:
            break
        avoid = [(p.x, p.y) for p in world.players.values()
                 if p.room_id == room.id and not p.downed]
        kind = weighted_choice(world.rng, pool)
        x, y = room_utils.random_floor_pos(world.rng, room, avoid=avoid, min_dist=min_dist)
        e = spawn_enemy(world, room, kind, x, y)
        if e is None:
            break
        e.wave = room.wave_index
        room.spawn_queue -= 1
        spawned += 1
    return spawned


def start_combat(world, room: Room) -> None:
    """Called the first time players enter an uncleared enemy/boss room."""
    cfg = world.cfg
    room.spawned = True
    room.visited = True
    room.locked = True
    room.combat_started = True
    room.cleared = False
    room.spawn_queue = 0
    if room.type == "boss":
        kind = world.rng.choice(list(cfg["bosses"].keys()))
        x, y = room_utils.spawn_positions(room, 1)[0]
        boss = spawn_enemy(world, room, kind, x, y, is_boss=True, tier=0)
        if boss is not None:
            room.boss_id = boss.id
            world.add_event(room.id, {"e": "boss", "k": kind, "n": boss.name, "x": x, "y": y})
        room.waves_total = 0
        room.wave_index = 0
        room.wave_pending = 0.0
    else:
        n_players = max(1, len(world.players))
        room.waves_total = wave_count(cfg, room.depth)
        room.wave_index = 1
        room.wave_pending = float(cfg["world"]["waves"]["interval"])
        room.spawn_queue = wave_size(cfg, room.depth, n_players, spawn_difficulty(world))
        _spawn_from_queue(world, room)


def update_waves(world, room: Room, dt: float) -> None:
    """Enemy rooms: timed batches from a finite pool, cleared when pool is empty."""
    if room.type != "enemy" or not room.combat_started or room.cleared:
        return
    cfg = world.cfg
    waves_cfg = cfg["world"]["waves"]
    _spawn_from_queue(world, room)
    if room.wave_index < room.waves_total:
        room.wave_pending -= dt
        if room.wave_pending <= 0:
            room.wave_index += 1
            room.wave_pending = float(waves_cfg["interval"])
            n_players = max(1, len(world.players))
            room.spawn_queue += wave_size(cfg, room.depth, n_players, spawn_difficulty(world))
            _spawn_from_queue(world, room)
    if not room.enemies and room.spawn_queue <= 0 and room.wave_index >= room.waves_total:
        on_room_cleared(world, room)


# ---------------------------------------------------------------------------
# Safe rooms
# ---------------------------------------------------------------------------

def _scatter_point(world, room: Room, x: float, y: float, radius: float) -> tuple[float, float]:
    rng = world.rng
    for _ in range(12):
        ang = rng.random() * math.tau
        r = rng.random() * radius
        nx, ny = x + math.cos(ang) * r, y + math.sin(ang) * r
        tx, ty = int(math.floor(nx)), int(math.floor(ny))
        if 0 <= tx < room.w and 0 <= ty < room.h and room.rows[ty][tx] == "0":
            return nx, ny
    return x, y


def _spawn_pickup(world, room: Room, kind: str, x: float, y: float, *,
                  amount: int = 0, weapon: str | None = None, item: str | None = None,
                  upgrade: str | None = None,
                  owner: int | None = None, ttl: float = 0.0) -> Pickup:
    pk = Pickup(
        id=world.new_id(), room_id=room.id, kind=kind, x=x, y=y,
        amount=amount, weapon=weapon, item=item, upgrade=upgrade, owner=owner, ttl=ttl,
    )
    room.pickups.append(pk)
    return pk


def spawn_personal_drop(world, room: Room, owner: int, kind: str, amount: int,
                        x: float, y: float) -> None:
    if amount <= 0:
        return
    scatter = float(world.cfg["world"]["pickup_scatter"])
    px, py = _scatter_point(world, room, x, y, scatter)
    ttl = float(world.cfg["world"]["pickup_ttl"])
    _spawn_pickup(world, room, kind, px, py, amount=int(amount), owner=owner, ttl=ttl)


def spawn_shared_weapon(world, room: Room, weapon_id: str, x: float, y: float) -> None:
    px, py = _scatter_point(world, room, x, y, 0.8)
    _spawn_pickup(world, room, "weapon", px, py, weapon=weapon_id, owner=None, ttl=0.0)
    world.add_event(room.id, {"e": "chest", "x": px, "y": py, "w": weapon_id})


def spawn_shared_item(world, room: Room, item_id: str, x: float, y: float) -> None:
    px, py = _scatter_point(world, room, x, y, 0.8)
    _spawn_pickup(world, room, "item", px, py, item=item_id, owner=None, ttl=0.0)


def spawn_shared_damage_mod(world, room: Room, x: float, y: float, bonus: int) -> None:
    """Second, independent chest drop: a personal weapon-damage modifier pickup."""
    px, py = _scatter_point(world, room, x, y, 0.8)
    _spawn_pickup(world, room, "damage", px, py, amount=int(bonus), owner=None, ttl=0.0)
    world.add_event(room.id, {"e": "mod_drop", "x": px, "y": py})


def spawn_shared_upgrade(world, room: Room, upgrade_id: str, x: float, y: float) -> None:
    px, py = _scatter_point(world, room, x, y, 1.2)
    _spawn_pickup(world, room, "upgrade", px, py, upgrade=upgrade_id, owner=None, ttl=0.0)
    world.add_event(room.id, {"e": "upgrade_drop", "x": px, "y": py, "u": upgrade_id})


def loot_weapons(cfg: dict) -> list[str]:
    return [wid for wid, w in cfg["weapons"].items() if not w.get("starter_only")]


def random_weapon(cfg: dict, rng: random.Random) -> str:
    pool = loot_weapons(cfg)
    if not pool:
        pool = list(cfg["weapons"].keys())
    return rng.choice(pool)


def random_item(cfg: dict, rng: random.Random) -> str:
    return rng.choice(list(cfg["items"].keys()))


def spawn_safe_room(world, room: Room) -> None:
    """Populate a safe room on first visit."""
    cfg = world.cfg
    rng = world.rng
    room.spawned = True
    room.visited = True
    room.cleared = True
    positions = room_utils.spawn_positions(room, 12)
    if room.subtype == "shop":
        offers = int(cfg["shops"]["offers"])
        min_weapons = int(cfg["shops"]["min_weapons"])
        weapons = loot_weapons(cfg)
        items = list(cfg["items"].keys())
        chosen: list[tuple[str, str]] = []  # (kind, id)
        rng.shuffle(weapons)
        for _ in range(min(offers, min_weapons)):
            if weapons:
                chosen.append(("weapon", weapons.pop()))
        while len(chosen) < offers:
            if weapons and (not items or rng.random() < 0.5):
                chosen.append(("weapon", weapons.pop()))
            elif items:
                it = rng.choice(items)
                chosen.append(("item", it))
            elif weapons:
                chosen.append(("weapon", weapons.pop()))
            else:
                break
        for i, (kind, cid) in enumerate(chosen):
            pos = positions[i % len(positions)]
            if kind == "weapon":
                price = int(cfg["weapons"][cid]["price"])
                obj = RoomObject(id=world.new_id(), room_id=room.id, kind="shop_offer",
                                 x=pos[0], y=pos[1], price=price, weapon=cid, item=None)
            else:
                price = int(cfg["items"][cid]["price"])
                obj = RoomObject(id=world.new_id(), room_id=room.id, kind="shop_offer",
                                 x=pos[0], y=pos[1], price=price, weapon=None, item=cid)
            room.objects.append(obj)
    elif room.subtype == "supplies":
        so = cfg["safe_objects"]
        count = rng.randint(int(so["supplies_min"]), int(so["supplies_max"]))
        for i in range(count):
            pos = positions[i % len(positions)]
            spawn_shared_item(world, room, random_item(cfg, rng), pos[0], pos[1])
    else:  # object
        so = cfg["safe_objects"]
        rolled = weighted_choice(rng, {"chest": so["chest"], "altar": so["altar"], "fountain": so["fountain"]})
        pos = positions[0]
        obj = RoomObject(id=world.new_id(), room_id=room.id, kind=rolled, x=pos[0], y=pos[1])
        room.objects.append(obj)


# ---------------------------------------------------------------------------
# Loot, kills, room clear
# ---------------------------------------------------------------------------

def _drop_loot_for_player(world, room: Room, player_id: int, loot: dict, x: float, y: float) -> None:
    rng = world.rng
    for kind in ("coins", "energy"):
        entry = loot.get(kind)
        if not entry:
            continue
        if rng.random() < float(entry["chance"]):
            lo, hi = int(entry["min"]), int(entry["max"])
            if hi < lo:
                lo, hi = hi, lo
            amount = rng.randint(lo, hi)
            if amount > 0:
                spawn_personal_drop(world, room, player_id, "coin" if kind == "coins" else "energy",
                                    amount, x, y)


def _drop_boss_loot(world, room: Room, loot: dict, x: float, y: float, boss_name: str) -> None:
    rng = world.rng
    players_in_room = [p for p in world.players.values() if p.room_id == room.id]
    for p in players_in_room:
        for kind in ("coins", "energy"):
            entry = loot.get(kind)
            if not entry:
                continue
            lo, hi = int(entry["min"]), int(entry["max"])
            if hi < lo:
                lo, hi = hi, lo
            amount = rng.randint(lo, hi)
            spawn_personal_drop(world, room, p.id, "coin" if kind == "coins" else "energy", amount, x, y)
    if loot.get("weapon"):
        spawn_shared_weapon(world, room, random_weapon(world.cfg, rng), x, y)
    if rng.random() < float(loot.get("potion_chance", 0.0)):
        spawn_shared_item(world, room, "potion", x, y)
    up_cfg = world.cfg.get("upgrades") or {}
    drops = int(up_cfg.get("boss_drops", 0))
    pool = [uid for uid, entry in up_cfg.items() if isinstance(entry, dict)]
    if drops > 0 and pool:
        rng.shuffle(pool)
        for uid in pool[:min(drops, len(pool))]:
            spawn_shared_upgrade(world, room, uid, x, y)
        world.add_event(room.id, {"e": "toast", "m": "Босс оставил командные улучшения!"})


def on_enemy_killed(world, room: Room, enemy: Enemy, killer_id: int | None,
                    charge_super: bool = True) -> None:
    """Called by combat.kill_enemy after the enemy was removed from room.enemies."""
    cfg = world.cfg
    rng = world.rng
    x, y = enemy.x, enemy.y
    killer = world.players.get(killer_id) if killer_id is not None else None

    if enemy.is_boss:
        entry = cfg["bosses"].get(enemy.kind, {})
        # remove remaining minions and bullets
        room.enemies.clear()
        room.bullets.clear()
        _drop_boss_loot(world, room, entry.get("loot", {}), x, y, enemy.name)
        if killer is not None and charge_super:
            killer.super_charge = min(float(cfg["super"]["max"]),
                                      killer.super_charge + float(cfg["super"]["per_boss_kill"]))
        for p in world.players.values():
            if p.room_id == room.id:
                p.stats["bosses_killed"] = int(p.stats["bosses_killed"]) + 1
        world.add_event(room.id, {"e": "toast", "m": f"Босс повержен: {enemy.name}!"})
        on_room_cleared(world, room, boss_room=True)
        return

    entry = cfg["enemies"].get(enemy.kind, {})
    loot = entry.get("loot", {})
    for p in list(world.players.values()):
        if p.room_id == room.id:
            _drop_loot_for_player(world, room, p.id, loot, x, y)

    # slime-like split into smaller enemies
    split = entry.get("split")
    if split and not enemy.is_mini:
        count = int(split.get("count", 2))
        for i in range(count):
            ang = math.tau * i / max(1, count) + rng.random() * 0.5
            nx = x + math.cos(ang) * 0.5
            ny = y + math.sin(ang) * 0.5
            tx, ty = int(math.floor(nx)), int(math.floor(ny))
            if not (0 <= tx < room.w and 0 <= ty < room.h and room.rows[ty][tx] == "0"):
                nx, ny = x, y
            mini = spawn_enemy(world, room, enemy.kind, nx, ny, tier=enemy.tier, mini=True)
            if mini is not None:
                mini.wave = enemy.wave

    if killer is not None:
        if charge_super:
            factor = 1.5 if enemy.is_mini else 1.0
            gain = float(cfg["super"]["per_kill"]) * factor
            killer.super_charge = min(float(cfg["super"]["max"]), killer.super_charge + gain)
        killer.stats["kills"] = int(killer.stats["kills"]) + 1


def on_room_cleared(world, room: Room, boss_room: bool = False) -> None:
    if room.cleared and not room.locked:
        return
    cfg = world.cfg
    rng = world.rng
    room.cleared = True
    room.locked = False
    room.combat_started = False
    room.wave_pending = 0.0
    room.spawn_queue = 0
    room.bullets.clear()

    players_in_room = [p for p in world.players.values() if p.room_id == room.id]
    # auto-collect remaining personal pickups
    remaining = []
    for pk in room.pickups:
        if pk.owner is not None and pk.kind in ("coin", "energy"):
            owner = world.players.get(pk.owner)
            if owner is not None:
                if pk.kind == "coin":
                    owner.coins += int(pk.amount)
                else:
                    owner.energy = min(energy_cap_for(cfg, owner), owner.energy + int(pk.amount))
                continue
        remaining.append(pk)
    room.pickups = remaining

    for p in players_in_room:
        if p.downed:
            p.downed = False
            p.hp = p.max_hp * float(cfg["world"]["clear_revive_hp_fraction"])
            p.revive_progress = 0.0
            world.add_event(room.id, {"e": "revive", "id": p.id})
        p.stats["rooms_cleared"] = int(p.stats["rooms_cleared"]) + 1

    world.add_event(room.id, {"e": "room_clear", "room": room.id})

    if not boss_room and room.type == "enemy":
        if rng.random() < float(cfg["world"]["room_clear_chest_chance"]):
            px, py = room_utils.random_floor_pos(rng, room)
            room.objects.append(RoomObject(
                id=world.new_id(), room_id=room.id, kind="chest", x=px, y=py,
            ))
            world.add_event(room.id, {"e": "toast", "m": "В комнате появился сундук!"})
        if rng.random() < float(cfg["world"]["room_clear_potion_chance"]):
            px, py = room_utils.random_floor_pos(rng, room)
            spawn_shared_item(world, room, "potion", px, py)

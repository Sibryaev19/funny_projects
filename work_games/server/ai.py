"""Enemy and boss AI."""
from __future__ import annotations

import math

from . import combat
from . import rooms as room_utils
from . import spawn as spawn_mod
from .entities import Enemy, Player, Room


def _nearest_player(world, room: Room) -> Player | None:
    best = None
    best_d = 1e18
    for p in world.players.values():
        if p.room_id != room.id or p.downed:
            continue
        if best is None:
            best = p
            best_d = 0.0
            continue
    # actual nearest by distance to first alive is computed per enemy; this helper
    # is replaced below by _nearest_player_to.
    return best


def _nearest_player_to(world, room: Room, x: float, y: float) -> Player | None:
    best = None
    best_d = 1e18
    for p in world.players.values():
        if p.room_id != room.id or p.downed:
            continue
        d = (p.x - x) ** 2 + (p.y - y) ** 2
        if d < best_d:
            best_d = d
            best = p
    return best


def _move(world, room: Room, e: Enemy, dx: float, dy: float, dt: float) -> None:
    if dx == 0.0 and dy == 0.0:
        return
    half = e.radius * float(world.cfg["world"]["enemy_hitbox_factor"])
    e.x, e.y = room_utils.move_box(room, e.x, e.y, half, dx * dt, dy * dt, room.locked)


def _move_towards(world, room: Room, e: Enemy, tx: float, ty: float, speed: float, dt: float,
                  stop_dist: float = 0.0) -> float:
    dx, dy = tx - e.x, ty - e.y
    d = math.hypot(dx, dy)
    if d <= stop_dist or d < 1e-6:
        return d
    _move(world, room, e, dx / d * speed, dy / d * speed, dt)
    return d


def _move_angle(world, room: Room, e: Enemy, angle: float, speed: float, dt: float) -> None:
    _move(world, room, e, math.cos(angle) * speed, math.sin(angle) * speed, dt)


def _contact(world, room: Room, e: Enemy, target: Player, cfg: dict) -> None:
    if e.touch_cd > 0:
        return
    player_half = float(cfg["world"]["player_radius"])
    if math.hypot(target.x - e.x, target.y - e.y) <= e.radius + player_half + 0.05:
        combat.damage_player(world, target, e.damage)
        e.touch_cd = float(cfg["world"]["enemy_contact_cooldown"])


def _enemy_bullet(world, room: Room, e: Enemy, angle: float, proj: dict) -> None:
    speed = float(proj["speed"])
    ox = e.x + math.cos(angle) * e.radius * 0.7
    oy = e.y + math.sin(angle) * e.radius * 0.7
    combat.spawn_bullet(
        world, room, ox, oy, math.cos(angle) * speed, math.sin(angle) * speed,
        radius=float(proj["radius"]),
        damage=float(proj["damage"]) * e.dmg_scale,
        friendly=False,
        color=proj["color"],
        ttl=float(proj.get("lifetime", 2.5)),
    )


def update_room(world, room: Room, dt: float) -> None:
    cfg = world.cfg
    now = world.time
    for e in list(room.enemies):
        if e not in room.enemies:
            continue
        if e.slow_until <= now:
            e.slow_factor = 1.0
        if e.touch_cd > 0:
            e.touch_cd -= dt
        target = _nearest_player_to(world, room, e.x, e.y)
        behavior = e.behavior
        if behavior == "slime":
            _behavior_slime(world, room, e, target, dt, cfg)
        elif behavior == "shooter":
            _behavior_shooter(world, room, e, target, dt, cfg)
        elif behavior == "fan":
            _behavior_fan(world, room, e, target, dt, cfg)
        elif behavior == "charger":
            _behavior_charger(world, room, e, target, dt, cfg)
        elif behavior == "bomber":
            _behavior_bomber(world, room, e, target, dt, cfg)
        elif behavior == "boss_slime_king":
            _boss_slime_king(world, room, e, target, dt, cfg)
        elif behavior == "boss_necromancer":
            _boss_necromancer(world, room, e, target, dt, cfg)
        elif behavior == "boss_golem":
            _boss_golem(world, room, e, target, dt, cfg)
        else:
            # Unknown behavior: just chase and touch.
            if target is not None:
                _move_towards(world, room, e, target.x, target.y,
                              e.speed * e.slow_factor, dt, e.radius + 0.2)
                _contact(world, room, e, target, cfg)


# ---------------------------------------------------------------------------
# Regular enemies
# ---------------------------------------------------------------------------

def _behavior_slime(world, room, e, target, dt, cfg):
    if target is None:
        return
    _move_towards(world, room, e, target.x, target.y, e.speed * e.slow_factor, dt,
                  e.radius + 0.2)
    _contact(world, room, e, target, cfg)


def _behavior_shooter(world, room, e, target, dt, cfg):
    if target is None:
        return
    entry = cfg["enemies"][e.kind]
    pref = float(entry.get("preferred_range", 6.0))
    dx, dy = target.x - e.x, target.y - e.y
    d = math.hypot(dx, dy)
    ang = math.atan2(dy, dx)
    speed = e.speed * e.slow_factor
    if d < pref - 1.0:
        _move_angle(world, room, e, ang + math.pi, speed, dt)
    elif d > pref + 1.0:
        _move_angle(world, room, e, ang, speed, dt)
    else:
        side = ang + math.pi / 2 * (1 if e.id % 2 == 0 else -1)
        _move_angle(world, room, e, side, speed * 0.7, dt)
    e.ai_cd -= dt
    if e.ai_cd <= 0:
        e.ai_cd = float(entry["shoot_cooldown"])
        proj = entry["projectile"]
        spread = math.radians(float(entry.get("spread_deg", 0.0)))
        _enemy_bullet(world, room, e, ang + (world.rng.random() - 0.5) * spread, proj)


def _behavior_fan(world, room, e, target, dt, cfg):
    if target is None:
        return
    entry = cfg["enemies"][e.kind]
    pref = float(entry.get("preferred_range", 6.5))
    dx, dy = target.x - e.x, target.y - e.y
    d = math.hypot(dx, dy)
    ang = math.atan2(dy, dx)
    speed = e.speed * e.slow_factor
    if d < pref - 1.0:
        _move_angle(world, room, e, ang + math.pi, speed, dt)
    elif d > pref + 1.0:
        _move_angle(world, room, e, ang, speed, dt)
    e.ai_cd -= dt
    if e.ai_cd <= 0:
        e.ai_cd = float(entry["shoot_cooldown"])
        count = int(entry.get("fan_count", 3))
        spread = math.radians(float(entry.get("fan_spread_deg", 30.0)))
        proj = entry["projectile"]
        if count <= 1:
            _enemy_bullet(world, room, e, ang, proj)
        else:
            for i in range(count):
                off = -spread / 2 + spread * i / (count - 1)
                _enemy_bullet(world, room, e, ang + off, proj)


def _behavior_charger(world, room, e, target, dt, cfg):
    entry = cfg["enemies"][e.kind]
    speed = e.speed * e.slow_factor
    if e.ai_state == 0:
        if e.ai_cd > 0:
            e.ai_cd -= dt
        if target is None:
            return
        dx, dy = target.x - e.x, target.y - e.y
        d = math.hypot(dx, dy)
        _move_towards(world, room, e, target.x, target.y, speed, dt, e.radius + 0.2)
        _contact(world, room, e, target, cfg)
        if e.ai_cd <= 0 and d <= float(entry.get("trigger_range", 6.0)):
            e.ai_state = 1
            e.ai_timer = float(entry.get("windup", 0.7))
            e.ai_aux["dir"] = math.atan2(dy, dx)
    elif e.ai_state == 1:
        e.ai_timer -= dt
        if e.ai_timer <= 0:
            e.ai_state = 2
            e.ai_timer = float(entry.get("charge_time", 0.55))
    elif e.ai_state == 2:
        ang = float(e.ai_aux.get("dir", 0.0))
        _move_angle(world, room, e, ang, float(entry.get("charge_speed", 12.0)) * e.slow_factor, dt)
        if target is not None:
            _contact(world, room, e, target, cfg)
        e.ai_timer -= dt
        if e.ai_timer <= 0:
            e.ai_state = 0
            e.ai_cd = float(entry.get("charge_cooldown", 2.0))


def _behavior_bomber(world, room, e, target, dt, cfg):
    entry = cfg["enemies"][e.kind]
    if e.ai_state == 0:
        if target is None:
            return
        dx, dy = target.x - e.x, target.y - e.y
        d = math.hypot(dx, dy)
        if d <= float(entry.get("fuse_range", 1.4)):
            e.ai_state = 1
            e.ai_timer = float(entry.get("fuse_time", 1.0))
        else:
            _move_towards(world, room, e, target.x, target.y, e.speed * e.slow_factor, dt,
                          e.radius + 0.2)
    elif e.ai_state == 1:
        e.ai_timer -= dt
        if e.ai_timer <= 0:
            radius = float(entry.get("explosion_radius", 2.0))
            combat.explode_players(world, room, e.x, e.y, radius, e.damage)
            if e in room.enemies:
                room.enemies.remove(e)


# ---------------------------------------------------------------------------
# Bosses
# ---------------------------------------------------------------------------

def _boss_common_phase(world, room: Room, e: Enemy, cfg: dict, dt: float) -> dict:
    bc = cfg["boss_common"]
    if e.phase == 1 and e.hp <= e.max_hp * float(bc["phase2_hp_fraction"]):
        e.phase = 2
        world.add_event(room.id, {"e": "boss_phase", "name": e.name, "id": e.id})
    entry = cfg["bosses"][e.kind]
    cds = e.ai_aux.get("cd")
    if cds is None:
        cds = {}
        for key, val in entry.items():
            if isinstance(val, dict) and "cooldown" in val:
                cds[key] = float(val["cooldown"]) * world.rng.uniform(
                    float(bc["initial_cd_min"]), float(bc["initial_cd_max"])
                )
        e.ai_aux["cd"] = cds
    for key in list(cds.keys()):
        cds[key] = max(0.0, cds[key] - dt)
    return cds


def _boss_speed(e: Enemy, cfg: dict) -> float:
    mult = float(cfg["boss_common"]["phase2_speed_mult"]) if e.phase == 2 else 1.0
    return e.speed * mult * e.slow_factor


def _boss_cd(e: Enemy, cfg: dict, ability: dict) -> float:
    mult = float(cfg["boss_common"]["phase2_cooldown_mult"]) if e.phase == 2 else 1.0
    return float(ability["cooldown"]) * mult


def _summon_count(world, room, e, summon, cfg) -> int:
    """How many minions this summon may spawn.

    There is no total cap: minions keep coming in batches, but at most
    `boss_common.max_minions` of them may be alive at once.
    """
    wanted = int(summon.get("count", 0))
    if wanted <= 0:
        return 0
    alive_minions = sum(1 for x in room.enemies if not x.is_boss)
    max_minions = int(cfg["boss_common"].get("max_minions", 5))
    wanted = min(wanted, max(0, max_minions - alive_minions))
    room_cap = int(cfg["world"]["limits"]["max_room_alive"])
    wanted = min(wanted, max(0, room_cap - len(room.enemies)))
    global_cap = int(cfg["world"]["limits"]["max_active_enemies"])
    active = sum(len(r.enemies) for r in world.floor.rooms.values())
    wanted = min(wanted, max(0, global_cap - active))
    return wanted


def _boss_try_summon(world, room, e, entry, cds, cfg) -> None:
    """Shared boss summon: spawns minions on floor positions clear of walls/players."""
    if cds.get("summon", 1e9) > 0:
        return
    summon = entry.get("summon")
    if not isinstance(summon, dict):
        return
    cds["summon"] = _boss_cd(e, cfg, summon)
    count = _summon_count(world, room, e, summon, cfg)
    if count <= 0:
        return
    enemy_entry = cfg["enemies"].get(summon["enemy"], {})
    minion_half = float(enemy_entry.get("radius", 0.4)) * float(cfg["world"]["enemy_hitbox_factor"])
    margin = float(cfg["world"].get("teleport_edge_margin", 0.0))
    placed = [(e.x, e.y)]
    placed += [(q.x, q.y) for q in world.players.values()
               if q.room_id == room.id and not q.downed]
    for _ in range(count):
        x, y = room_utils.random_floor_pos(
            world.rng, room, avoid=placed, min_dist=1.2,
            half=minion_half, margin=margin,
        )
        if spawn_mod.spawn_enemy(world, room, summon["enemy"], x, y) is not None:
            placed.append((x, y))


def _boss_try_phase2_ring(world, room, e, entry, cds, cfg) -> None:
    """Radial bullet burst that every boss gains in phase 2."""
    if e.phase != 2:
        return
    ring = entry.get("phase2_ring")
    if not isinstance(ring, dict):
        return
    if cds.get("phase2_ring", 1e9) > 0:
        return
    cds["phase2_ring"] = _boss_cd(e, cfg, ring)
    count = max(1, int(ring["count"]))
    for i in range(count):
        ang = math.tau * i / count
        proj = {"speed": ring["speed"], "damage": ring["damage"],
                "radius": ring["radius"], "color": ring["color"],
                "lifetime": ring.get("lifetime", 3.0)}
        _enemy_bullet(world, room, e, ang, proj)


def _boss_slime_king(world, room, e, target, dt, cfg):
    entry = cfg["bosses"][e.kind]
    cds = _boss_common_phase(world, room, e, cfg, dt)
    speed = _boss_speed(e, cfg)
    if e.ai_state == 1:  # jump windup
        e.ai_timer -= dt
        if e.ai_timer <= 0:
            tx, ty = e.ai_aux.get("jump_target", (e.x, e.y))
            half = e.radius * float(cfg["world"]["enemy_hitbox_factor"])
            e.x, e.y = room_utils.safe_position(room, tx, ty, half, room.locked)
            jump = entry["jump"]
            combat.explode_players(world, room, e.x, e.y, float(jump["radius"]),
                                   float(jump["damage"]) * e.dmg_scale)
            e.ai_state = 0
        return
    if target is not None:
        _move_towards(world, room, e, target.x, target.y, speed, dt, e.radius + 0.4)
        _contact(world, room, e, target, cfg)
        dx, dy = target.x - e.x, target.y - e.y
        d = math.hypot(dx, dy)
        jump = entry["jump"]
        if cds.get("jump", 1e9) <= 0 and d <= float(jump["range"]):
            cds["jump"] = _boss_cd(e, cfg, jump)
            e.ai_state = 1
            e.ai_timer = float(jump["windup"])
            e.ai_aux["jump_target"] = (target.x, target.y)
            world.add_event(room.id, {"e": "telegraph", "x": target.x, "y": target.y,
                                      "r": float(jump["radius"]), "t": float(jump["windup"])})
    if cds.get("ring", 1e9) <= 0:
        ring = entry["ring"]
        cds["ring"] = _boss_cd(e, cfg, ring)
        count = max(1, int(ring["count"]))
        for i in range(count):
            ang = math.tau * i / count
            proj = {"speed": ring["speed"], "damage": ring["damage"],
                    "radius": ring["radius"], "color": ring["color"], "lifetime": ring.get("lifetime", 3.0)}
            _enemy_bullet(world, room, e, ang, proj)
    _boss_try_phase2_ring(world, room, e, entry, cds, cfg)
    _boss_try_summon(world, room, e, entry, cds, cfg)


def _boss_necromancer(world, room, e, target, dt, cfg):
    entry = cfg["bosses"][e.kind]
    cds = _boss_common_phase(world, room, e, cfg, dt)
    speed = _boss_speed(e, cfg)
    if target is not None:
        dx, dy = target.x - e.x, target.y - e.y
        d = math.hypot(dx, dy)
        ang = math.atan2(dy, dx)
        if d < 4.0:
            _move_angle(world, room, e, ang + math.pi, speed, dt)
        elif d > 7.0:
            _move_angle(world, room, e, ang, speed, dt)
        else:
            _move_angle(world, room, e, ang + math.pi / 2, speed * 0.7, dt)
    if cds.get("fan", 1e9) <= 0 and target is not None:
        fan = entry["fan"]
        cds["fan"] = _boss_cd(e, cfg, fan)
        base = math.atan2(target.y - e.y, target.x - e.x)
        count = int(fan["count"])
        spread = math.radians(float(fan["spread_deg"]))
        proj = {"speed": fan["speed"], "damage": fan["damage"], "radius": fan["radius"],
                "color": fan["color"], "lifetime": fan.get("lifetime", 2.5)}
        if count <= 1:
            _enemy_bullet(world, room, e, base, proj)
        else:
            for i in range(count):
                off = -spread / 2 + spread * i / (count - 1)
                _enemy_bullet(world, room, e, base + off, proj)
    _boss_try_phase2_ring(world, room, e, entry, cds, cfg)
    _boss_try_summon(world, room, e, entry, cds, cfg)
    if cds.get("teleport", 1e9) <= 0:
        tp = entry["teleport"]
        cds["teleport"] = _boss_cd(e, cfg, tp)
        avoid = [(p.x, p.y) for p in world.players.values() if p.room_id == room.id and not p.downed]
        half = e.radius * float(cfg["world"]["enemy_hitbox_factor"])
        margin = float(cfg["world"].get("teleport_edge_margin", 0.0))
        x, y = room_utils.random_floor_pos(world.rng, room, avoid=avoid,
                                           min_dist=float(tp.get("min_dist", 2.5)),
                                           half=half, margin=margin)
        e.x, e.y = x, y
        world.add_event(room.id, {"e": "tp", "x": x, "y": y})


def _boss_golem(world, room, e, target, dt, cfg):
    entry = cfg["bosses"][e.kind]
    cds = _boss_common_phase(world, room, e, cfg, dt)
    speed = _boss_speed(e, cfg)
    if e.ai_state == 1:  # charge windup
        e.ai_timer -= dt
        if e.ai_timer <= 0:
            e.ai_state = 2
            e.ai_timer = float(entry["charge"]["time"])
        return
    if e.ai_state == 2:  # charging
        ang = float(e.ai_aux.get("dir", 0.0))
        _move_angle(world, room, e, ang, float(entry["charge"]["speed"]) * e.slow_factor, dt)
        if target is not None:
            _contact(world, room, e, target, cfg)
        e.ai_timer -= dt
        if e.ai_timer <= 0:
            e.ai_state = 0
        return
    if e.ai_state == 3:  # slam windup
        e.ai_timer -= dt
        if e.ai_timer <= 0:
            slam = entry["slam"]
            combat.explode_players(world, room, e.x, e.y, float(slam["radius"]),
                                   float(slam["damage"]) * e.dmg_scale)
            e.ai_state = 0
        return
    if target is not None:
        _move_towards(world, room, e, target.x, target.y, speed, dt, e.radius + 0.4)
        _contact(world, room, e, target, cfg)
        dx, dy = target.x - e.x, target.y - e.y
        d = math.hypot(dx, dy)
        if cds.get("charge", 1e9) <= 0:
            charge = entry["charge"]
            cds["charge"] = _boss_cd(e, cfg, charge)
            e.ai_state = 1
            e.ai_timer = float(charge["windup"])
            e.ai_aux["dir"] = math.atan2(dy, dx)
        elif cds.get("slam", 1e9) <= 0 and d <= float(entry["slam"]["radius"]) * 0.8:
            slam = entry["slam"]
            cds["slam"] = _boss_cd(e, cfg, slam)
            e.ai_state = 3
            e.ai_timer = float(slam["windup"])
            world.add_event(room.id, {"e": "telegraph", "x": e.x, "y": e.y,
                                      "r": float(slam["radius"]), "t": float(slam["windup"])})
        if cds.get("rock", 1e9) <= 0:
            rock = entry["rock"]
            cds["rock"] = _boss_cd(e, cfg, rock)
            base = math.atan2(dy, dx)
            count = max(1, int(rock.get("count", 1)))
            spread = math.radians(float(rock.get("spread_deg", 0.0)))
            proj = {"speed": rock["speed"], "damage": rock["damage"],
                    "radius": rock["radius"], "color": rock["color"],
                    "lifetime": rock.get("lifetime", 2.5)}
            if count <= 1:
                _enemy_bullet(world, room, e, base, proj)
            else:
                for i in range(count):
                    off = -spread / 2 + spread * i / (count - 1)
                    _enemy_bullet(world, room, e, base + off, proj)
    _boss_try_phase2_ring(world, room, e, entry, cds, cfg)
    _boss_try_summon(world, room, e, entry, cds, cfg)

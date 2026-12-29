"""Combat: weapons, bullets, damage, abilities, supers, items, interactions."""
from __future__ import annotations

import math

from . import rooms as room_utils
from . import spawn as spawn_mod
from .entities import Bullet, Enemy, Player, Room, RoomObject


def angle_diff(a: float, b: float) -> float:
    return (a - b + math.pi) % math.tau - math.pi


def dist(ax: float, ay: float, bx: float, by: float) -> float:
    return math.hypot(ax - bx, ay - by)


# ---------------------------------------------------------------------------
# Damage / death
# ---------------------------------------------------------------------------

def damage_player(world, p: Player, amount: float) -> None:
    if p.downed or world.phase != "playing":
        return
    if world.time < p.invuln_until:
        return
    amount = float(amount)
    if amount <= 0:
        return
    total = amount
    absorbed = min(p.armor, amount)
    p.armor -= absorbed
    amount -= absorbed
    if amount > 0:
        p.hp -= amount
    p.last_damage_time = world.time
    world.add_event(p.room_id, {"e": "hit", "x": p.x, "y": p.y, "d": round(total), "to": "player"})
    if p.hp <= 0:
        p.hp = 0.0
        p.armor = 0.0
        p.downed = True
        p.revive_progress = 0.0
        p.super_kind = None
        p.super_until = 0.0
        p.dash_until = 0.0
        p.profile["stats"]["deaths"] = int(p.profile["stats"]["deaths"]) + 1
        world.add_event(p.room_id, {"e": "down", "id": p.id})


def heal_player(world, p: Player, amount: float) -> None:
    if p.downed or amount <= 0:
        return
    p.hp = min(p.max_hp, p.hp + amount)


def damage_enemy(world, room: Room, enemy: Enemy, amount: float,
                 killer_id: int | None = None, kb: tuple[float, float] = (0.0, 0.0)) -> None:
    if enemy.hp <= 0 or enemy not in room.enemies:
        return
    amount = float(amount)
    if amount <= 0:
        return
    enemy.hp -= amount
    world.add_event(room.id, {
        "e": "hit", "x": enemy.x, "y": enemy.y, "d": round(amount),
        "to": "boss" if enemy.is_boss else "enemy",
    })
    kx, ky = kb
    if (kx or ky) and not enemy.is_boss:
        half = enemy.radius * float(world.cfg["world"]["enemy_hitbox_factor"])
        enemy.x, enemy.y = room_utils.move_box(room, enemy.x, enemy.y, half, kx, ky, room.locked)
    if enemy.hp <= 0:
        enemy.hp = 0.0
        kill_enemy(world, room, enemy, killer_id)


def kill_enemy(world, room: Room, enemy: Enemy, killer_id: int | None) -> None:
    if enemy in room.enemies:
        room.enemies.remove(enemy)
    world.add_event(room.id, {"e": "kill", "x": enemy.x, "y": enemy.y})
    spawn_mod.on_enemy_killed(world, room, enemy, killer_id)


def explode(world, room: Room, x: float, y: float, radius: float, damage: float,
            killer_id: int | None = None, exclude_ids: set[int] | None = None) -> None:
    world.add_event(room.id, {"e": "explode", "x": x, "y": y, "r": radius})
    for e in list(room.enemies):
        if exclude_ids and e.id in exclude_ids:
            continue
        if e not in room.enemies:
            continue
        if dist(e.x, e.y, x, y) <= radius + e.radius:
            damage_enemy(world, room, e, damage, killer_id=killer_id)


def explode_players(world, room: Room, x: float, y: float, radius: float, damage: float) -> None:
    world.add_event(room.id, {"e": "explode", "x": x, "y": y, "r": radius})
    player_half = float(world.cfg["world"]["player_radius"])
    for p in list(world.players.values()):
        if p.room_id != room.id or p.downed:
            continue
        if dist(p.x, p.y, x, y) <= radius + player_half:
            damage_player(world, p, damage)


# ---------------------------------------------------------------------------
# Bullets
# ---------------------------------------------------------------------------

def spawn_bullet(world, room: Room, x: float, y: float, vx: float, vy: float, *,
                 radius: float, damage: float, friendly: bool, color: str, ttl: float,
                 owner: int = 0, pierce: int = 0, homing: float = 0.0,
                 slow_factor: float = 0.0, slow_duration: float = 0.0,
                 kind: str = "bullet", aoe_radius: float = 0.0, aoe_damage: float = 0.0) -> Bullet | None:
    limit = int(world.cfg["world"]["limits"]["max_bullets"])
    if len(room.bullets) >= limit:
        return None
    b = Bullet(
        id=world.new_id(), room_id=room.id, x=x, y=y, vx=vx, vy=vy,
        radius=radius, damage=damage, friendly=friendly, color=color, ttl=ttl,
        owner=owner, pierce=pierce, homing=homing, slow_factor=slow_factor,
        slow_duration=slow_duration, kind=kind, aoe_radius=aoe_radius, aoe_damage=aoe_damage,
    )
    room.bullets.append(b)
    return b


def _nearest_enemy(room: Room, x: float, y: float) -> Enemy | None:
    best = None
    best_d = 1e18
    for e in room.enemies:
        d = (e.x - x) ** 2 + (e.y - y) ** 2
        if d < best_d:
            best_d = d
            best = e
    return best


def update_bullets(world, room: Room, dt: float) -> None:
    cfg = world.cfg
    now = world.time
    player_half = float(cfg["world"]["player_radius"])
    for b in list(room.bullets):
        if b not in room.bullets:
            continue
        if b.homing > 0 and b.friendly:
            target = _nearest_enemy(room, b.x, b.y)
            if target is not None:
                speed = math.hypot(b.vx, b.vy)
                cur = math.atan2(b.vy, b.vx)
                want = math.atan2(target.y - b.y, target.x - b.x)
                diff = angle_diff(want, cur)
                max_turn = b.homing * dt
                cur += max(-max_turn, min(max_turn, diff))
                b.vx = math.cos(cur) * speed
                b.vy = math.sin(cur) * speed
        speed = math.hypot(b.vx, b.vy)
        steps = max(1, min(10, int(math.ceil(speed * dt / 0.18))))
        sub = dt / steps
        dead = False
        for _ in range(steps):
            nx = b.x + b.vx * sub
            ny = b.y + b.vy * sub
            if room_utils.is_solid(room, int(math.floor(nx)), int(math.floor(ny)), room.locked):
                if b.kind == "rocket":
                    explode(world, room, b.x, b.y, b.aoe_radius, b.aoe_damage, killer_id=b.owner or None)
                dead = True
                break
            b.x, b.y = nx, ny
            if b.friendly:
                for e in list(room.enemies):
                    if e.id in b.hit_ids or e not in room.enemies:
                        continue
                    if dist(e.x, e.y, b.x, b.y) < b.radius + e.radius:
                        if b.kind == "rocket":
                            damage_enemy(world, room, e, b.damage, killer_id=b.owner or None)
                            explode(world, room, b.x, b.y, b.aoe_radius, b.aoe_damage,
                                    killer_id=b.owner or None, exclude_ids={e.id})
                            dead = True
                            break
                        damage_enemy(world, room, e, b.damage, killer_id=b.owner or None)
                        if b.slow_factor > 0 and e in room.enemies:
                            e.slow_factor = min(e.slow_factor, b.slow_factor)
                            e.slow_until = max(e.slow_until, now + b.slow_duration)
                        b.hit_ids.add(e.id)
                        if b.pierce > 0:
                            b.pierce -= 1
                        else:
                            dead = True
                            break
                if dead:
                    break
            else:
                for p in list(world.players.values()):
                    if p.room_id != room.id or p.downed:
                        continue
                    if dist(p.x, p.y, b.x, b.y) < b.radius + player_half:
                        damage_player(world, p, b.damage)
                        dead = True
                        break
                if dead:
                    break
        if dead:
            if b in room.bullets:
                room.bullets.remove(b)
            continue
        b.ttl -= dt
        if b.ttl <= 0:
            if b.kind == "rocket":
                explode(world, room, b.x, b.y, b.aoe_radius, b.aoe_damage, killer_id=b.owner or None)
            if b in room.bullets:
                room.bullets.remove(b)


# ---------------------------------------------------------------------------
# Player attacks
# ---------------------------------------------------------------------------

def melee_attack(world, room: Room, p: Player, reach: float, arc_deg: float,
                 damage: float, knockback: float = 0.0) -> None:
    half_arc = math.radians(arc_deg) / 2.0
    for e in list(room.enemies):
        if e not in room.enemies:
            continue
        dx, dy = e.x - p.x, e.y - p.y
        d = math.hypot(dx, dy)
        if d > reach + e.radius:
            continue
        if arc_deg < 359.0 and abs(angle_diff(math.atan2(dy, dx), p.aim)) > half_arc:
            continue
        kb = (0.0, 0.0)
        if knockback > 0 and d > 1e-6:
            kb = (dx / d * knockback, dy / d * knockback)
        damage_enemy(world, room, e, damage, killer_id=p.id, kb=kb)
    # melee swings destroy incoming enemy bullets inside the swing area
    for b in list(room.bullets):
        if b.friendly or b not in room.bullets:
            continue
        dx, dy = b.x - p.x, b.y - p.y
        d = math.hypot(dx, dy)
        if d > reach + b.radius:
            continue
        if d > 0.05 and arc_deg < 359.0 and abs(angle_diff(math.atan2(dy, dx), p.aim)) > half_arc:
            continue
        room.bullets.remove(b)
        world.add_event(room.id, {"e": "block", "x": round(b.x, 2), "y": round(b.y, 2)})


def try_fire(world, p: Player) -> None:
    if p.downed or world.phase != "playing":
        return
    cfg = world.cfg
    wid = p.weapons[p.slot]
    if wid is None:
        return
    w = cfg["weapons"][wid]
    kind = w["kind"]
    now = world.time
    if now < p.next_shot_time:
        return
    cost = 0 if kind == "melee" else int(w["energy_cost"])
    if cost > 0 and p.energy < cost:
        return
    cooldown = float(w["cooldown"])
    damage_mult = 1.0
    if p.super_kind == "barrage" and now < p.super_until:
        s = cfg["supers"]["barrage"]
        cooldown = cooldown / max(0.01, float(s["fire_rate_mult"]))
        damage_mult = float(s["damage_mult"])
    p.next_shot_time = now + cooldown
    if cost > 0:
        p.energy -= cost
    room = world.floor.rooms[p.room_id]
    damage = float(w["damage"]) * damage_mult
    rng = world.rng
    if kind == "melee":
        melee_attack(world, room, p, float(w["range"]), float(w["arc_deg"]), damage,
                     float(w.get("knockback", 0.0)))
        world.add_event(room.id, {"e": "slash", "id": p.id, "a": p.aim, "w": wid,
                                  "rg": float(w["range"]), "arc": float(w["arc_deg"])})
        return
    ox = p.x + math.cos(p.aim) * 0.55
    oy = p.y + math.sin(p.aim) * 0.55
    if kind == "rocket":
        speed = float(w["speed"])
        aoe_d = float(w["aoe_damage"]) * damage_mult
        spawn_bullet(
            world, room, ox, oy, math.cos(p.aim) * speed, math.sin(p.aim) * speed,
            radius=float(w["radius"]), damage=damage, friendly=True, color=w["color"],
            ttl=float(w["lifetime"]), owner=p.id, kind="rocket",
            aoe_radius=float(w["aoe_radius"]), aoe_damage=aoe_d,
        )
    else:
        pellets = int(w.get("pellets", 1))
        spread = math.radians(float(w.get("spread_deg", 0.0)))
        speed = float(w["speed"])
        for _ in range(pellets):
            ang = p.aim + (rng.random() - 0.5) * spread
            spawn_bullet(
                world, room, ox, oy, math.cos(ang) * speed, math.sin(ang) * speed,
                radius=float(w["radius"]), damage=damage, friendly=True, color=w["color"],
                ttl=float(w["lifetime"]), owner=p.id,
                pierce=int(w.get("pierce", 0)), homing=float(w.get("homing", 0.0)),
                slow_factor=float(w.get("slow_factor", 0.0)),
                slow_duration=float(w.get("slow_duration", 0.0)),
            )
    world.add_event(room.id, {"e": "shot", "id": p.id, "x": ox, "y": oy, "a": p.aim, "w": wid})


# ---------------------------------------------------------------------------
# Abilities and supers
# ---------------------------------------------------------------------------

def use_ability(world, p: Player) -> None:
    if p.downed or p.ability_cd > 0:
        return
    cfg = world.cfg
    cls = cfg["classes"][p.cls]
    aid = cls["ability"]
    a = cfg["abilities"][aid]
    now = world.time
    room = world.floor.rooms[p.room_id]
    if aid == "shield":
        p.invuln_until = max(p.invuln_until, now + float(a["duration"]))
    elif aid == "dodge":
        dx, dy = p.in_mx, p.in_my
        length = math.hypot(dx, dy)
        if length < 1e-3:
            dx, dy = math.cos(p.aim), math.sin(p.aim)
        else:
            dx, dy = dx / length, dy / length
        speed = float(a["dash_speed"])
        duration = float(a["distance"]) / max(0.01, speed)
        p.dash_until = now + duration
        p.dash_vx = dx * speed
        p.dash_vy = dy * speed
        p.invuln_until = max(p.invuln_until, now + float(a["invuln"]))
    elif aid == "freeze":
        radius = float(a["radius"])
        for e in list(room.enemies):
            if e not in room.enemies:
                continue
            if dist(e.x, e.y, p.x, p.y) <= radius + e.radius:
                damage_enemy(world, room, e, float(a["damage"]), killer_id=p.id)
                if e in room.enemies:
                    e.slow_factor = min(e.slow_factor, float(a["slow_factor"]))
                    e.slow_until = max(e.slow_until, now + float(a["duration"]))
        world.add_event(room.id, {"e": "freeze", "x": p.x, "y": p.y, "r": radius})
    elif aid == "heal":
        radius = float(a["radius"])
        heal = float(a["heal"])
        for q in world.players.values():
            if q.room_id == room.id and not q.downed and dist(q.x, q.y, p.x, p.y) <= radius + 0.5:
                heal_player(world, q, heal)
        world.add_event(room.id, {"e": "heal", "x": p.x, "y": p.y, "r": radius})
    p.ability_cd = float(a["cooldown"])
    world.add_event(room.id, {"e": "ability", "id": p.id, "k": aid})


def use_super(world, p: Player) -> None:
    cfg = world.cfg
    if p.downed or world.phase != "playing":
        return
    if p.super_charge < float(cfg["super"]["max"]):
        return
    cls = cfg["classes"][p.cls]
    sid = cls["super"]
    s = cfg["supers"][sid]
    now = world.time
    room = world.floor.rooms[p.room_id]
    p.super_charge = 0.0
    if sid == "second_wind":
        for q in world.players.values():
            if q.downed:
                q.downed = False
                q.hp = q.max_hp * float(s["heal_fraction"])
                q.revive_progress = 0.0
                world.add_event(q.room_id, {"e": "revive", "id": q.id})
            elif q.hp < q.max_hp:
                q.hp = min(q.max_hp, q.hp + q.max_hp * float(s["heal_fraction"]))
            q.invuln_until = max(q.invuln_until, now + float(s["shield_duration"]))
        p.super_kind = None
        p.super_until = 0.0
    else:
        p.super_kind = sid
        p.super_until = now + float(s["duration"])
        if sid == "meteor":
            count = int(s["count"])
            p.super_data = {"left": count, "interval": float(s["duration"]) / max(1, count)}
            p.super_next = now
        elif sid == "whirlwind":
            p.super_next = now + float(s["tick"])
        else:
            p.super_next = 0.0
            p.super_data = {}
    world.add_event(room.id, {"e": "super", "id": p.id, "k": sid})


def tick_supers(world, p: Player) -> None:
    if p.super_kind is None:
        return
    if p.downed or world.phase != "playing":
        p.super_kind = None
        p.super_until = 0.0
        return
    cfg = world.cfg
    now = world.time
    sid = p.super_kind
    s = cfg["supers"].get(sid)
    if s is None:
        p.super_kind = None
        return
    room = world.floor.rooms[p.room_id]
    if sid == "meteor":
        left = int(p.super_data.get("left", 0))
        guard = 0
        while left > 0 and now >= p.super_next and guard < 8:
            guard += 1
            target = None
            if room.enemies:
                target = world.rng.choice(room.enemies)
                tx, ty = target.x, target.y
            else:
                tx, ty = room_utils.random_floor_pos(world.rng, room)
            explode(world, room, tx, ty, float(s["radius"]), float(s["damage"]), killer_id=p.id)
            left -= 1
            p.super_next += max(0.01, float(p.super_data.get("interval", 0.25)))
        p.super_data["left"] = left
        if left <= 0:
            p.super_kind = None
            p.super_until = 0.0
            return
    if now >= p.super_until:
        p.super_kind = None
        p.super_until = 0.0
        return
    if sid == "whirlwind":
        interval = max(0.05, float(s["tick"]))
        guard = 0
        while now >= p.super_next and guard < 4:
            guard += 1
            p.super_next += interval
            radius = float(s["radius"])
            for e in list(room.enemies):
                if e not in room.enemies:
                    continue
                dx, dy = e.x - p.x, e.y - p.y
                d = math.hypot(dx, dy)
                if d <= radius + e.radius:
                    kb = (0.0, 0.0)
                    if d > 1e-6:
                        kb = (dx / d * float(s["knockback"]), dy / d * float(s["knockback"]))
                    damage_enemy(world, room, e, float(s["damage"]), killer_id=p.id, kb=kb)
            world.add_event(room.id, {"e": "whirl", "id": p.id, "r": radius})


# ---------------------------------------------------------------------------
# Items and interactions
# ---------------------------------------------------------------------------

def use_item(world, p: Player) -> None:
    if p.downed or p.item is None:
        return
    cfg = world.cfg
    item_id = p.item
    it = cfg["items"][item_id]
    room = world.floor.rooms[p.room_id]
    effect = it["effect"]
    now = world.time
    if effect == "heal":
        if p.hp >= p.max_hp:
            world.add_event(room.id, {"e": "toast", "m": "Здоровье уже полное"})
            return
        heal_player(world, p, float(it["amount"]))
    elif effect == "bomb":
        explode(world, room, p.x, p.y, float(it["radius"]), float(it["damage"]), killer_id=p.id)
    elif effect == "shield":
        p.invuln_until = max(p.invuln_until, now + float(it["duration"]))
    elif effect == "speed":
        p.speed_buff_until = now + float(it["duration"])
        p.speed_buff_mult = float(it["mult"])
    elif effect == "super":
        p.super_charge = min(float(cfg["super"]["max"]), p.super_charge + float(it["amount"]))
    p.item = None
    world.add_event(room.id, {"e": "item", "id": p.id, "it": item_id})


def grant_weapon(world, p: Player, wid: str) -> None:
    if p.weapons[0] is None:
        p.weapons[0] = wid
        if p.weapons[p.slot] is None:
            p.slot = 0
    elif p.weapons[1] is None:
        p.weapons[1] = wid
    else:
        p.weapons[p.slot] = wid


def pickup_nearest(world, room: Room, p: Player):
    cfg = world.cfg
    pick_range = float(cfg["world"]["pickup_range"])
    best = None
    best_d = pick_range * pick_range
    for pk in room.pickups:
        if pk.owner is not None:
            continue
        if pk.kind not in ("weapon", "item"):
            continue
        d2 = (pk.x - p.x) ** 2 + (pk.y - p.y) ** 2
        if d2 <= best_d:
            best_d = d2
            best = pk
    if best is not None:
        return ("pickup", best)
    best_obj = None
    best_d = pick_range * pick_range
    for obj in room.objects:
        if obj.state != 0:
            continue
        d2 = (obj.x - p.x) ** 2 + (obj.y - p.y) ** 2
        if d2 <= best_d:
            best_d = d2
            best_obj = obj
    if best_obj is not None:
        return ("object", best_obj)
    return None


def interact(world, p: Player) -> None:
    if p.downed or world.phase != "playing":
        return
    cfg = world.cfg
    room = world.floor.rooms[p.room_id]
    found = pickup_nearest(world, room, p)
    if found is None:
        return
    kind, target = found
    if kind == "pickup":
        pk = target
        if pk in room.pickups:
            room.pickups.remove(pk)
        if pk.kind == "weapon" and pk.weapon:
            grant_weapon(world, p, pk.weapon)
            wname = cfg["weapons"][pk.weapon]["name"]
            world.add_event(room.id, {"e": "toast", "m": f"Оружие: {wname}"})
        elif pk.kind == "item" and pk.item:
            p.item = pk.item
            iname = cfg["items"][pk.item]["name"]
            world.add_event(room.id, {"e": "toast", "m": f"Предмет: {iname}"})
        world.add_event(room.id, {"e": "take", "id": p.id})
    else:
        _interact_object(world, room, p, target)


def _interact_object(world, room: Room, p: Player, obj: RoomObject) -> None:
    if obj.state != 0:
        return
    cfg = world.cfg
    if obj.kind == "chest":
        obj.state = 1
        chance = float(cfg["world"].get("chest_weapon_chance", 0.5))
        if world.rng.random() < chance:
            wid = spawn_mod.random_weapon(cfg, world.rng)
            spawn_mod.spawn_shared_weapon(world, room, wid, obj.x, obj.y)
            world.add_event(room.id, {"e": "toast", "m": "Сундук: оружие!"})
        else:
            iid = spawn_mod.random_item(cfg, world.rng)
            spawn_mod.spawn_shared_item(world, room, iid, obj.x, obj.y)
            world.add_event(room.id, {"e": "toast", "m": "Сундук: предмет!"})
    elif obj.kind == "shop_offer":
        if p.coins < obj.price:
            world.add_event(room.id, {"e": "toast", "m": "Не хватает монет"})
            return
        p.coins -= obj.price
        obj.state = 1
        if obj.weapon:
            grant_weapon(world, p, obj.weapon)
            wname = cfg["weapons"][obj.weapon]["name"]
            world.add_event(room.id, {"e": "toast", "m": f"Куплено: {wname}"})
        elif obj.item:
            p.item = obj.item
            iname = cfg["items"][obj.item]["name"]
            world.add_event(room.id, {"e": "toast", "m": f"Куплено: {iname}"})
        world.add_event(room.id, {"e": "take", "id": p.id})
    elif obj.kind == "altar":
        so = cfg["safe_objects"]
        cost = int(so["altar_cost"])
        if p.coins < cost:
            world.add_event(room.id, {"e": "toast", "m": f"Нужно монет: {cost}"})
            return
        p.coins -= cost
        p.super_charge = min(float(cfg["super"]["max"]), p.super_charge + float(so["altar_super_gain"]))
        obj.state = 1
        world.add_event(room.id, {"e": "toast", "m": "Алтарь дарует супер-заряд"})
    elif obj.kind == "fountain":
        obj.state = 1
        frac = float(cfg["safe_objects"]["fountain_heal_fraction"])
        for q in world.players.values():
            if q.room_id == room.id and not q.downed:
                q.hp = min(q.max_hp, q.hp + q.max_hp * frac)
        world.add_event(room.id, {"e": "heal", "x": obj.x, "y": obj.y, "r": 2.0})
        world.add_event(room.id, {"e": "toast", "m": "Фонтан исцеляет"})


def update_pickups(world, room: Room, dt: float) -> None:
    cfg = world.cfg
    cap = int(cfg["economy"]["energy_cap"])
    radius = float(cfg["world"]["personal_pickup_radius"])
    players_in_room = [p for p in world.players.values() if p.room_id == room.id and not p.downed]
    for pk in list(room.pickups):
        if pk.owner is not None and pk.kind in ("coin", "energy"):
            owner = world.players.get(pk.owner)
            if owner is not None and not owner.downed and owner.room_id == room.id:
                if (pk.x - owner.x) ** 2 + (pk.y - owner.y) ** 2 <= radius * radius:
                    if pk.kind == "coin":
                        owner.coins += int(pk.amount)
                    else:
                        owner.energy = min(cap, owner.energy + int(pk.amount))
                    room.pickups.remove(pk)
                    continue
        if pk.ttl > 0:
            pk.ttl -= dt
            if pk.ttl <= 0:
                if pk in room.pickups:
                    room.pickups.remove(pk)

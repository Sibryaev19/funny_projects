"""The authoritative game world: players, rooms, tick, admin actions."""
from __future__ import annotations

import math
import random

from . import ai, combat, spawn
from . import rooms as room_utils
from .economy import class_energy_cap
from .entities import Player, WEAPON_SLOTS, new_stats
from .floor import Floor
from .protocol import meta_payload, room_message, state_message


class JoinError(Exception):
    pass


class World:
    def __init__(self, cfg: dict, profiles):
        self.cfg = cfg
        self.profiles = profiles
        self.rng = random.Random()
        self.time = 0.0
        self.tick_no = 0
        self.players: dict[int, Player] = {}
        self.next_pid = 1
        self.next_eid = 1
        self.creator_id: int | None = None
        self.creator_name: str | None = None
        self.phase = "playing"
        self.difficulty = 0
        self.team_upgrades: dict[str, int] = {}
        self.events: list[tuple[str | None, dict]] = []
        self.pending: dict[int, list[dict]] = {}
        self.floor: Floor | None = None
        self._join_seq = 0
        self._bounds_timer = 0.0
        self.reset_floor(announce=False)

    # ------------------------------------------------------------------
    # ids / events / queue
    # ------------------------------------------------------------------
    def new_id(self) -> int:
        eid = self.next_eid
        self.next_eid += 1
        return eid

    def add_event(self, room_id: str | None, ev: dict) -> None:
        self.events.append((room_id, ev))

    def clear_events(self) -> None:
        self.events = []

    def queue(self, pid: int, msg: dict) -> None:
        self.pending.setdefault(pid, []).append(msg)

    def take_pending(self, pid: int) -> list[dict]:
        return self.pending.pop(pid, [])

    def queue_room(self, p: Player, transition: dict | None = None) -> None:
        room = self.floor.rooms[p.room_id]
        self.queue(p.id, room_message(self, room, transition))

    def room_for(self, pid: int, transition: dict | None = None) -> dict:
        p = self.players[pid]
        return room_message(self, self.floor.rooms[p.room_id], transition)

    def hello_for(self, pid: int) -> dict:
        p = self.players[pid]
        return {
            "t": "hello",
            "id": p.id,
            "creator": p.id == self.creator_id,
            "cls": p.cls,
            "profile": self._profile_snapshot(p),
        }

    def _profile_snapshot(self, p: Player) -> dict:
        return {
            "coins": int(p.coins),
            "energy": int(p.energy),
        }

    # ------------------------------------------------------------------
    # team upgrades / difficulty
    # ------------------------------------------------------------------
    def _upgrade_table(self) -> dict:
        return self.cfg.get("upgrades") or {}

    def _team_upgrade_hp_bonus(self) -> float:
        up = self._upgrade_table().get("max_hp") or {}
        return int(self.team_upgrades.get("max_hp", 0)) * float(up.get("value", 0.0))

    def apply_team_upgrade(self, uid: str) -> str:
        up_cfg = self._upgrade_table()
        entry = up_cfg.get(uid)
        if not isinstance(entry, dict):
            return "Неизвестное улучшение"
        max_stacks = int(up_cfg.get("max_stacks", 0))
        cur = int(self.team_upgrades.get(uid, 0))
        name = entry.get("name", uid)
        if max_stacks > 0 and cur >= max_stacks:
            return f"{name}: уже максимум"
        self.team_upgrades[uid] = cur + 1
        if uid == "max_hp":
            val = float(entry.get("value", 0.0))
            for q in self.players.values():
                q.max_hp += val
                if not q.downed:
                    q.hp = min(q.max_hp, q.hp + val)
        suffix = f" ({cur + 1}/{max_stacks})" if max_stacks > 0 else ""
        return f"Улучшение команды: {name}{suffix}"

    def state_for(self, pid: int) -> dict:
        return state_message(self, self.players[pid])

    def meta(self) -> dict:
        return meta_payload(self.cfg)

    # ------------------------------------------------------------------
    # floor / players lifecycle
    # ------------------------------------------------------------------
    def reset_floor(self, announce: bool = False) -> None:
        self.floor = Floor(self)
        start_room = self.floor.rooms[self.floor.start_id]
        start_room.spawned = True
        start_room.visited = True
        start_room.cleared = True
        self.phase = "playing"
        self.team_upgrades = {}
        self._bounds_timer = 0.0
        self.events = []
        self.pending = {}
        n = max(1, len(self.players))
        positions = room_utils.spawn_positions(start_room, n)
        for i, p in enumerate(sorted(self.players.values(), key=lambda x: x.id)):
            sx, sy = positions[i % len(positions)]
            self._reset_player_for_new_floor(p, start_room, sx, sy)
            self.queue_room(p)
        if announce:
            self.add_event(None, {"e": "restart"})

    def _reset_player_for_new_floor(self, p: Player, room, x: float, y: float) -> None:
        cls_cfg = self.cfg["classes"][p.cls]
        p.max_hp = float(cls_cfg["hp"]) + self._team_upgrade_hp_bonus()
        p.room_id = room.id
        p.x, p.y = x, y
        p.hp = p.max_hp
        p.armor = p.max_armor
        p.downed = False
        p.revive_progress = 0.0
        starter = self.cfg["world"].get("starter_weapon")
        p.weapons = [starter] + [None] * (WEAPON_SLOTS - 1)
        p.slot = 0
        p.swing = None
        p.item = None
        p.super_charge = 0.0
        p.super_kind = None
        p.super_until = 0.0
        p.super_next = 0.0
        p.super_data = {}
        p.ability_cd = 0.0
        p.invuln_until = -1.0
        p.dash_until = 0.0
        p.dash_vx = 0.0
        p.dash_vy = 0.0
        p.speed_buff_until = 0.0
        p.speed_buff_mult = 1.0
        p.damage_mods = 0
        p.next_shot_time = 0.0
        p.last_damage_time = -1e9
        p.in_mx = 0.0
        p.in_my = 0.0
        p.in_fire = False
        p.in_aim = p.aim
        p.press_ability = False
        p.press_super = False
        p.press_use = False
        p.press_item = False
        p.press_slot = -1
        p.press_cycle = 0
        p.stats["best_depth"] = max(int(p.stats.get("best_depth", 0)), room.depth)

    def join(self, name: str, cls: str) -> Player:
        if not isinstance(name, str) or not isinstance(cls, str):
            raise JoinError("Некорректные данные входа")
        name = name.strip()
        if not (1 <= len(name) <= 20):
            raise JoinError("Ник должен быть от 1 до 20 символов")
        if any(ord(ch) < 32 for ch in name):
            raise JoinError("Некорректный ник")
        if cls not in self.cfg["classes"]:
            raise JoinError("Неизвестный класс")
        if len(self.players) >= int(self.cfg["server"]["max_players"]):
            raise JoinError("Сервер заполнен")
        low = name.casefold()
        if any(p.name.casefold() == low for p in self.players.values()):
            raise JoinError("Ник уже занят")
        profile = self.profiles.get(name)
        cls_cfg = self.cfg["classes"][cls]
        pid = self.next_pid
        self.next_pid += 1
        self._join_seq += 1

        room = self._spawn_room_for_new_player()
        idx = sum(1 for q in self.players.values() if q.room_id == room.id)
        positions = room_utils.spawn_positions(room, idx + 1)
        x, y = positions[min(idx, len(positions) - 1)]
        max_hp = float(cls_cfg["hp"]) + self._team_upgrade_hp_bonus()
        energy_cap = class_energy_cap(self.cfg, cls)
        p = Player(
            id=pid, name=name, cls=cls, room_id=room.id, x=x, y=y,
            max_hp=max_hp, max_armor=float(cls_cfg["armor"]),
            speed=float(cls_cfg["speed"]),
            hp=max_hp, armor=float(cls_cfg["armor"]),
            coins=int(profile["coins"]),
            energy=max(0, min(energy_cap, int(profile["energy"]))),
            profile=profile, stats=new_stats(), joined_seq=self._join_seq,
        )
        starter = self.cfg["world"].get("starter_weapon")
        p.weapons = [starter] + [None] * (WEAPON_SLOTS - 1)
        self.players[pid] = p
        if self.creator_name is None:
            self.creator_name = name
        # First player gets admin; if the original creator reconnects, they get it back.
        if self.creator_id is None or self.creator_id not in self.players:
            self.creator_id = pid
        if self.creator_name is not None and name.casefold() == self.creator_name.casefold():
            if self.creator_id != pid:
                self.add_event(None, {"e": "toast", "m": f"Создатель вернулся: {name}"})
            self.creator_id = pid
        self.add_event(None, {"e": "join", "n": name})
        p.stats["best_depth"] = max(int(p.stats.get("best_depth", 0)), room.depth)
        self.profiles.mark_dirty(name)
        return p

    def _spawn_room_for_new_player(self):
        if self.phase == "playing":
            for room in self.floor.rooms.values():
                if room.locked and room.combat_started:
                    return room
        return self.floor.rooms[self.floor.start_id]

    def remove(self, pid: int) -> None:
        p = self.players.pop(pid, None)
        self.pending.pop(pid, None)
        if p is None:
            return
        if p.id == self.creator_id:
            self.creator_id = None
        p.profile["coins"] = int(p.coins)
        p.profile["energy"] = int(p.energy)
        self.profiles.mark_dirty(p.name)
        self.profiles.save()
        self.add_event(None, {"e": "leave", "n": p.name})
        if not self.players:
            self.creator_id = None
            self.reset_floor(announce=False)
            return
        if self.creator_id is None:
            new_creator = min(self.players.values(), key=lambda x: x.joined_seq)
            self.creator_id = new_creator.id
            self.add_event(None, {"e": "toast", "m": f"Временный создатель: {new_creator.name}"})
        self._reconcile_downed()
        self._check_defeat()
        self.floor.unload_distant(self.players.values())

    def _sync_profiles(self, dt: float) -> None:
        for p in self.players.values():
            p.profile["coins"] = int(p.coins)
            p.profile["energy"] = int(p.energy)
            p.stats["play_seconds"] = float(p.stats.get("play_seconds", 0.0)) + dt
            self.profiles.mark_dirty(p.name)

    # ------------------------------------------------------------------
    # input / admin messages
    # ------------------------------------------------------------------
    def handle_message(self, pid: int, data: dict) -> None:
        p = self.players.get(pid)
        if p is None or not isinstance(data, dict):
            return
        mtype = data.get("t")
        if mtype == "in":
            self._handle_input(p, data)
        elif mtype == "drop":
            try:
                slot = int(data.get("slot", -1))
            except (TypeError, ValueError):
                slot = -1
            combat.drop_weapon(self, p, slot)
        elif mtype == "admin":
            self._handle_admin(p, data)

    def _handle_input(self, p: Player, data: dict) -> None:
        try:
            p.in_mx = max(-1.0, min(1.0, float(data.get("mx", 0.0))))
            p.in_my = max(-1.0, min(1.0, float(data.get("my", 0.0))))
            p.in_aim = float(data.get("aim", p.in_aim))
        except (TypeError, ValueError):
            pass
        try:
            p.last_seq = int(data.get("seq", p.last_seq))
        except (TypeError, ValueError):
            pass
        p.in_fire = bool(data.get("fire", False))
        if data.get("ability"):
            p.press_ability = True
        if data.get("super"):
            p.press_super = True
        if data.get("use"):
            p.press_use = True
        if data.get("item"):
            p.press_item = True
        if data.get("slot") is not None:
            try:
                slot = int(data.get("slot"))
            except (TypeError, ValueError):
                slot = -1
            if 0 <= slot < WEAPON_SLOTS:
                p.press_slot = slot
        if data.get("cycle") is not None:
            try:
                cyc = int(data.get("cycle"))
            except (TypeError, ValueError):
                cyc = 0
            if cyc:
                p.press_cycle += max(-3, min(3, cyc))

    def _handle_admin(self, p: Player, data: dict) -> None:
        if p.id != self.creator_id:
            self.add_event(p.room_id, {"e": "toast", "m": "Только создатель может это делать"})
            return
        cmd = data.get("cmd")
        if cmd == "restart":
            self.reset_floor(announce=True)
        elif cmd == "set_player":
            self._admin_set_player(p, data)
        elif cmd == "set_difficulty":
            self._admin_set_difficulty(p, data)

    def _admin_set_difficulty(self, admin: Player, data: dict) -> None:
        try:
            value = int(data.get("value"))
        except (TypeError, ValueError):
            return
        max_d = int(self.cfg["scaling"]["difficulty_max"])
        value = max(0, min(max_d, value))
        if value == self.difficulty:
            return
        self.difficulty = value
        self.add_event(None, {"e": "toast", "m": f"Сложность: {value}"})

    def _admin_set_player(self, admin: Player, data: dict) -> None:
        try:
            target_id = int(data.get("id"))
        except (TypeError, ValueError):
            return
        target = self.players.get(target_id)
        if target is None:
            self.add_event(admin.room_id, {"e": "toast", "m": "Игрок не найден"})
            return
        changed = False
        if "hp" in data and data["hp"] is not None:
            try:
                hp = float(data["hp"])
            except (TypeError, ValueError):
                hp = target.hp
            hp = max(0.0, min(target.max_hp, hp))
            if hp <= 0:
                if not target.downed:
                    target.hp = 0.0
                    target.armor = 0.0
                    target.downed = True
                    target.revive_progress = 0.0
                    target.super_kind = None
                    self.add_event(target.room_id, {"e": "down", "id": target.id})
            else:
                was_downed = target.downed
                target.hp = hp
                if was_downed:
                    target.downed = False
                    target.revive_progress = 0.0
                    self.add_event(target.room_id, {"e": "revive", "id": target.id})
            changed = True
        if "coins" in data and data["coins"] is not None:
            try:
                target.coins = max(0, int(round(float(data["coins"]))))
                changed = True
            except (TypeError, ValueError):
                pass
        if "energy" in data and data["energy"] is not None:
            try:
                cap = class_energy_cap(self.cfg, target.cls)
                target.energy = max(0, min(cap, int(round(float(data["energy"])))))
                changed = True
            except (TypeError, ValueError):
                pass
        if changed:
            self.profiles.mark_dirty(target.name)
            self.add_event(target.room_id, {"e": "toast", "m": "Создатель изменил ваши параметры"})
            if self.phase == "defeat" and any(not q.downed for q in self.players.values()):
                self.phase = "playing"
            self._check_defeat()

    # ------------------------------------------------------------------
    # tick
    # ------------------------------------------------------------------
    def tick(self, dt: float) -> None:
        self.tick_no += 1
        if self.phase == "defeat":
            return
        self.time += dt
        cfg = self.cfg
        world_cfg = cfg["world"]
        player_half = float(world_cfg["player_radius"])
        armor_cfg = cfg["armor"]

        # 1. timers, movement, actions
        for p in list(self.players.values()):
            if p.ability_cd > 0:
                p.ability_cd = max(0.0, p.ability_cd - dt)
            if p.downed:
                p.press_ability = p.press_super = False
                p.press_use = p.press_item = False
                p.press_slot = -1
                p.press_cycle = 0
                p.in_fire = False
                p.swing = None
                continue
            # armor regeneration
            if (self.time - p.last_damage_time >= float(armor_cfg["regen_delay"])
                    and p.armor < p.max_armor):
                p.armor = min(p.max_armor, p.armor + float(armor_cfg["regen_rate"]) * dt)
            room = self.floor.rooms[p.room_id]
            # movement
            if self.time < p.dash_until:
                p.x, p.y = room_utils.move_box(
                    room, p.x, p.y, player_half, p.dash_vx * dt, p.dash_vy * dt, room.locked
                )
            else:
                mx, my = p.in_mx, p.in_my
                length = math.hypot(mx, my)
                if length > 1.0:
                    mx, my = mx / length, my / length
                if length > 1e-6:
                    speed = p.speed
                    if self.time < p.speed_buff_until:
                        speed *= p.speed_buff_mult
                    p.x, p.y = room_utils.move_box(
                        room, p.x, p.y, player_half, mx * speed * dt, my * speed * dt, room.locked
                    )
            p.aim = p.in_aim
            # actions
            if p.press_ability:
                p.press_ability = False
                combat.use_ability(self, p)
            if p.press_super:
                p.press_super = False
                combat.use_super(self, p)
            if p.press_cycle:
                cyc = p.press_cycle
                p.press_cycle = 0
                combat.cycle_slot(self, p, cyc)
            if p.press_slot >= 0:
                slot = p.press_slot
                p.press_slot = -1
                combat.select_slot(self, p, slot)
            if p.press_item:
                p.press_item = False
                combat.use_item(self, p)
            if p.press_use:
                p.press_use = False
                combat.interact(self, p)
            if p.in_fire:
                combat.try_fire(self, p)
            combat.tick_swings(self, p)
            combat.tick_supers(self, p)

        if self.phase != "playing":
            self._sync_profiles(dt)
            return

        # 2. door transitions
        transitions = []
        for p in list(self.players.values()):
            if p.downed:
                continue
            room = self.floor.rooms[p.room_id]
            d = room_utils.inside_door(room, p.x, p.y)
            if d is not None:
                transitions.append((p, room, d))
        for p, room, d in transitions:
            if self.phase != "playing":
                break
            if p.room_id != room.id or p.downed:
                continue
            self._use_door(p, room, d)

        # 3. rooms simulation
        for room in list(self.floor.rooms.values()):
            if room.enemies:
                ai.update_room(self, room, dt)
            if room not in self.floor.rooms.values():
                continue
            if room.bullets:
                combat.update_bullets(self, room, dt)
            if room.pickups:
                combat.update_pickups(self, room, dt)
            if room.type == "enemy" and room.combat_started and not room.cleared:
                spawn.update_waves(self, room, dt)

        # bounds safety: periodically rescue entities that escaped the arena
        check_interval = float(world_cfg.get("bounds_check_interval", 0.0))
        if check_interval > 0.0:
            self._bounds_timer += dt
            if self._bounds_timer >= check_interval:
                self._bounds_timer = 0.0
                self._rescue_out_of_bounds()

        # 4. revives
        revive_range = float(world_cfg["revive_range"])
        revive_time = float(world_cfg["revive_time"])
        for p in list(self.players.values()):
            if not p.downed:
                continue
            room = self.floor.rooms[p.room_id]
            helper = None
            for q in self.players.values():
                if q.id == p.id or q.downed or q.room_id != room.id:
                    continue
                if math.hypot(q.x - p.x, q.y - p.y) <= revive_range:
                    helper = q
                    break
            if helper is not None:
                p.revive_progress += dt / max(0.01, revive_time)
                if p.revive_progress >= 1.0:
                    p.downed = False
                    p.hp = p.max_hp * float(world_cfg["revive_hp_fraction"])
                    p.revive_progress = 0.0
                    self.add_event(room.id, {"e": "revive", "id": p.id})
            else:
                p.revive_progress = 0.0

        # 5. downed players follow the group, defeat check, memory cleanup, profiles
        self._reconcile_downed()
        self._check_defeat()
        self.floor.unload_distant(self.players.values())
        self._sync_profiles(dt)

    def _rescue_out_of_bounds(self) -> None:
        """Move players/enemies whose hitbox left the arena or entered solid walls."""
        world_cfg = self.cfg["world"]
        player_half = float(world_cfg["player_radius"])
        hitbox = float(world_cfg["enemy_hitbox_factor"])
        margin = float(world_cfg.get("teleport_edge_margin", 0.0))
        for room in list(self.floor.rooms.values()):
            for p in list(self.players.values()):
                if p.room_id != room.id:
                    continue
                if room_utils.fits_circle_box(room, p.x, p.y, player_half, room.locked):
                    continue
                nx, ny = room_utils.safe_position(room, p.x, p.y, player_half, room.locked)
                if not room_utils.fits_circle_box(room, nx, ny, player_half, room.locked):
                    nx, ny = room_utils.random_floor_pos(
                        self.rng, room, half=player_half, margin=margin
                    )
                p.x, p.y = nx, ny
                self.add_event(room.id, {"e": "tp", "x": round(nx, 2), "y": round(ny, 2)})
            for e in list(room.enemies):
                half = e.radius * hitbox
                if room_utils.fits_circle_box(room, e.x, e.y, half, room.locked):
                    continue
                nx, ny = room_utils.safe_position(room, e.x, e.y, half, room.locked)
                if not room_utils.fits_circle_box(room, nx, ny, half, room.locked):
                    nx, ny = room_utils.random_floor_pos(
                        self.rng, room, half=half, margin=margin
                    )
                e.x, e.y = nx, ny
                self.add_event(room.id, {"e": "tp", "x": round(nx, 2), "y": round(ny, 2)})

    # ------------------------------------------------------------------
    # room transitions
    # ------------------------------------------------------------------
    def _transition_dir(self, old_room, target) -> str | None:
        if old_room is None or old_room.id == target.id:
            return None
        dx = target.gx - old_room.gx
        dy = target.gy - old_room.gy
        for d, (ddx, ddy) in room_utils.DELTA.items():
            if (ddx, ddy) == (dx, dy):
                return d
        return None

    def _use_door(self, p: Player, room, direction: str) -> None:
        target = self.floor.create_neighbor(room, direction)
        if target.type in ("enemy", "boss") and not target.cleared:
            self._pull_all_into_combat(target, trigger=p, direction=direction)
            return
        # ordinary transition
        entered_through = room_utils.OPPOSITE[direction]
        x, y = room_utils.entry_position(target, entered_through)
        old_id = room.id
        p.room_id = target.id
        p.x, p.y = x, y
        p.stats["best_depth"] = max(int(p.stats.get("best_depth", 0)), target.depth)
        target.visited = True
        if not target.spawned:
            if target.type == "safe":
                spawn.spawn_safe_room(self, target)
            else:
                target.spawned = True
        self.queue_room(p, transition={"from": old_id, "dir": direction})

    def _pull_all_into_combat(self, target, trigger: Player | None = None,
                              direction: str | None = None) -> None:
        players_sorted = sorted(self.players.values(), key=lambda x: x.id)
        positions = room_utils.spawn_positions(target, len(players_sorted))
        pending = []
        for i, q in enumerate(players_sorted):
            old_id = q.room_id
            old_room = self.floor.rooms.get(old_id)
            transition = None
            if old_id != target.id:
                tr_dir = direction if (trigger is not None and q.id == trigger.id) else self._transition_dir(old_room, target)
                transition = {"from": old_id, "dir": tr_dir}
            q.room_id = target.id
            q.x, q.y = positions[i % len(positions)]
            q.stats["best_depth"] = max(
                int(q.stats.get("best_depth", 0)), target.depth
            )
            pending.append((q, transition))
        target.visited = True
        if not target.spawned:
            spawn.start_combat(self, target)
        for q, transition in pending:
            self.queue_room(q, transition)

    def _reconcile_downed(self) -> None:
        """A downed player is never left alone: follow any living player."""
        alive = [q for q in self.players.values() if not q.downed]
        if not alive:
            return
        for p in list(self.players.values()):
            if not p.downed:
                continue
            room = self.floor.rooms[p.room_id]
            has_living = any(q.room_id == room.id for q in alive)
            if has_living:
                continue
            dest_player = min(alive, key=lambda q: (q.id != self.creator_id, q.id))
            dest = self.floor.rooms[dest_player.room_id]
            positions = room_utils.spawn_positions(dest, 6)
            p.room_id = dest.id
            p.x, p.y = positions[p.id % len(positions)]
            p.revive_progress = 0.0
            p.stats["best_depth"] = max(int(p.stats.get("best_depth", 0)), dest.depth)
            self.queue_room(p)

    def _check_defeat(self) -> None:
        if self.phase != "playing" or not self.players:
            return
        if all(p.downed for p in self.players.values()):
            self.phase = "defeat"
            self.add_event(None, {"e": "defeat"})

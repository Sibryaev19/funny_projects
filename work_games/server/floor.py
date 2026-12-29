"""Infinite floor generation: deterministic rooms on a square grid with doors.

Room type, doors, layout and depth are derived from the floor seed and the grid
coordinates, so a room can be unloaded from memory and restored identically on
a later visit. Loaded rooms live in `self.rooms`; compact state of unloaded
visited rooms lives in `self.states`.
"""
from __future__ import annotations

import random
from collections import deque
from typing import Any

from . import rooms as room_utils
from .entities import Pickup, Room, RoomObject


def weighted_choice(rng: random.Random, weights: dict[str, float]) -> str:
    total = sum(max(0.0, float(v)) for v in weights.values())
    if total <= 0:
        return next(iter(weights))
    roll = rng.random() * total
    acc = 0.0
    last = next(iter(weights))
    for key, value in weights.items():
        if value <= 0:
            continue
        acc += value
        last = key
        if roll <= acc:
            return key
    return last


class Floor:
    def __init__(self, world):
        self.world = world
        self.cfg = world.cfg
        self.rng: random.Random = world.rng
        self.seed = self.rng.randrange(1, 2**31 - 1)
        self.rooms: dict[str, Room] = {}
        self.states: dict[str, dict] = {}
        self.start_id = "0,0"
        self._own_cache: dict[tuple[int, int], frozenset[str]] = {}
        self._door_cache: dict[tuple[int, int], tuple[str, ...]] = {}
        self._spec_cache: dict[tuple[int, int], dict] = {}
        self._base_type_cache: dict[tuple[int, int], str] = {}
        self._boss_prio_cache: dict[tuple[int, int], float] = {}
        self._near2_cache: dict[tuple[int, int], frozenset[tuple[int, int]]] = {}
        self._depth_cache: dict[tuple[int, int], int] = {(0, 0): 0}
        self._make_room(0, 0, forced_type="start")

    # ------------------------------------------------------------------
    # deterministic lattice
    # ------------------------------------------------------------------
    def _cell_rng(self, gx: int, gy: int, tag: str) -> random.Random:
        return random.Random(f"{self.seed}:{gx}:{gy}:{tag}")

    def _room_id(self, gx: int, gy: int) -> str:
        return f"{gx},{gy}"

    def _own_doors(self, gx: int, gy: int) -> frozenset[str]:
        key = (gx, gy)
        cached = self._own_cache.get(key)
        if cached is not None:
            return cached
        world_cfg = self.cfg["world"]
        if gx == 0 and gy == 0:
            dmin = int(world_cfg["start_doors_min"])
            dmax = int(world_cfg["start_doors_max"])
        else:
            dmin = int(world_cfg["room_doors_min"])
            dmax = int(world_cfg["room_doors_max"])
        low = max(0, min(4, dmin))
        high = max(low, min(4, dmax))
        rng = self._cell_rng(gx, gy, "doors")
        k = rng.randint(low, high)
        own = frozenset(rng.sample(list(room_utils.DIRS), k))
        self._own_cache[key] = own
        return own

    def _cell_door_dirs(self, gx: int, gy: int) -> tuple[str, ...]:
        key = (gx, gy)
        cached = self._door_cache.get(key)
        if cached is not None:
            return cached
        dirs: set[str] = set(self._own_doors(gx, gy))
        for d in room_utils.DIRS:
            if d in dirs:
                continue
            dx, dy = room_utils.DELTA[d]
            if room_utils.OPPOSITE[d] in self._own_doors(gx + dx, gy + dy):
                dirs.add(d)
        ordered = tuple(d for d in room_utils.DIRS if d in dirs)
        self._door_cache[key] = ordered
        return ordered

    def _doors_for(self, gx: int, gy: int) -> dict[str, str]:
        doors: dict[str, str] = {}
        for d in self._cell_door_dirs(gx, gy):
            dx, dy = room_utils.DELTA[d]
            doors[d] = self._room_id(gx + dx, gy + dy)
        return doors

    def depth_at(self, gx: int, gy: int) -> int:
        key = (gx, gy)
        if key in self._depth_cache:
            return self._depth_cache[key]
        start = (0, 0)
        queue = deque([start])
        seen = {start}
        max_nodes = 250000
        while queue and len(seen) < max_nodes:
            cx, cy = queue.popleft()
            cd = self._depth_cache.get((cx, cy), 0)
            for d in self._cell_door_dirs(cx, cy):
                dx, dy = room_utils.DELTA[d]
                nxt = (cx + dx, cy + dy)
                if nxt in seen:
                    continue
                seen.add(nxt)
                self._depth_cache[nxt] = cd + 1
                if nxt == key:
                    return cd + 1
                queue.append(nxt)
        # Unreachable/disconnected lattice point fallback (normally not hit for
        # rooms reached through open doors).
        return abs(gx) + abs(gy)

    def _base_type(self, gx: int, gy: int) -> str:
        """Raw room-type roll of a cell (before the boss-adjacency rule)."""
        key = (gx, gy)
        cached = self._base_type_cache.get(key)
        if cached is not None:
            return cached
        if gx == 0 and gy == 0:
            rtype = "start"
        else:
            rtype = weighted_choice(self._cell_rng(gx, gy, "type"),
                                    self.cfg["world"]["room_probs"])
        self._base_type_cache[key] = rtype
        return rtype

    def _boss_priority(self, gx: int, gy: int) -> float:
        key = (gx, gy)
        cached = self._boss_prio_cache.get(key)
        if cached is not None:
            return cached
        val = self._cell_rng(gx, gy, "boss_priority").random()
        self._boss_prio_cache[key] = val
        return val

    def _within_two_doors(self, gx: int, gy: int) -> frozenset[tuple[int, int]]:
        """Cells reachable within 2 door steps (<=2 rooms away through doors)."""
        key = (gx, gy)
        cached = self._near2_cache.get(key)
        if cached is not None:
            return cached
        start = (gx, gy)
        seen: set[tuple[int, int]] = {start}
        frontier: set[tuple[int, int]] = {start}
        for _ in range(2):
            nxt: set[tuple[int, int]] = set()
            for cx, cy in frontier:
                for d in self._cell_door_dirs(cx, cy):
                    dx, dy = room_utils.DELTA[d]
                    cell = (cx + dx, cy + dy)
                    if cell not in seen:
                        seen.add(cell)
                        nxt.add(cell)
            frontier = nxt
            if not frontier:
                break
        seen.discard(start)
        result = frozenset(seen)
        self._near2_cache[key] = result
        return result

    def _final_type(self, gx: int, gy: int) -> str:
        """Room type with the rule: a room connects to at most one boss room.

        A base boss cell stays a boss only when it has the smallest deterministic
        priority among base boss cells within 2 door steps; otherwise it is
        demoted to a non-boss type (enemy/safe by their relative weights).
        """
        base = self._base_type(gx, gy)
        if base != "boss":
            return base
        my_prio = self._boss_priority(gx, gy)
        for cx, cy in self._within_two_doors(gx, gy):
            if self._base_type(cx, cy) == "boss" and self._boss_priority(cx, cy) < my_prio:
                probs = self.cfg["world"]["room_probs"]
                weights = {
                    "enemy": max(0.0, float(probs.get("enemy", 0.0))),
                    "safe": max(0.0, float(probs.get("safe", 0.0))),
                }
                if sum(weights.values()) <= 0:
                    return "enemy"
                return weighted_choice(self._cell_rng(gx, gy, "demote"), weights)
        return "boss"

    def _room_spec(self, gx: int, gy: int, forced_type: str | None = None,
                   forced_subtype: str | None = None) -> dict:
        key = (gx, gy)
        if forced_type is None and forced_subtype is None:
            cached = self._spec_cache.get(key)
            if cached is not None:
                return cached
        cfg_world = self.cfg["world"]
        rtype = forced_type
        subtype = forced_subtype
        if rtype is None:
            if gx == 0 and gy == 0:
                rtype = "start"
            else:
                rtype = self._final_type(gx, gy)
        if rtype == "safe" and subtype is None:
            subtype = weighted_choice(self._cell_rng(gx, gy, "subtype"),
                                      cfg_world["safe_subtypes"])
        spec = {
            "type": rtype,
            "subtype": subtype,
            "doors": self._doors_for(gx, gy),
            "depth": self.depth_at(gx, gy),
        }
        if forced_type is None and forced_subtype is None:
            self._spec_cache[key] = spec
        return spec

    # ------------------------------------------------------------------
    def _make_room(self, gx: int, gy: int, forced_type: str | None = None,
                   forced_subtype: str | None = None) -> Room:
        rid = self._room_id(gx, gy)
        if rid in self.rooms:
            return self.rooms[rid]
        cfg_world = self.cfg["world"]
        w = int(cfg_world["room_width"])
        h = int(cfg_world["room_height"])
        spec = self._room_spec(gx, gy, forced_type, forced_subtype)
        rows = room_utils.generate_rows(
            self._cell_rng(gx, gy, "layout"), w, h, list(spec["doors"].keys()), self.cfg,
            room_type=spec["type"],
        )
        room = Room(
            id=rid, gx=gx, gy=gy, depth=int(spec["depth"]), type=spec["type"],
            subtype=spec["subtype"], w=w, h=h, doors=dict(spec["doors"]), rows=rows,
        )
        if spec["type"] == "boss":
            hp = float(cfg_world["arena_blocks"]["destructible_hp"])
            for ty, row in enumerate(rows):
                for tx, ch in enumerate(row):
                    if ch == "2":
                        room.block_hp[f"{tx},{ty}"] = hp
        if room.type in ("start", "safe"):
            room.cleared = True
        saved = self.states.pop(rid, None)
        if saved is not None:
            self._restore_room_state(room, saved)
        self.rooms[rid] = room
        return room

    def _room_state_flags(self, rid: str, gx: int, gy: int) -> tuple[bool, bool]:
        room = self.rooms.get(rid)
        if room is not None:
            return room.visited, room.cleared
        saved = self.states.get(rid)
        if saved is not None:
            return bool(saved.get("visited")), bool(saved.get("cleared"))
        spec = self._room_spec(gx, gy)
        return False, spec["type"] in ("start", "safe")

    def neighbor_info(self, room: Room) -> list[dict]:
        out: list[dict] = []
        for d in room_utils.DIRS:
            nid = room.doors.get(d)
            if nid is None:
                continue
            dx, dy = room_utils.DELTA[d]
            ngx, ngy = room.gx + dx, room.gy + dy
            neighbor = self.rooms.get(nid)
            if neighbor is not None:
                info = {
                    "dir": d, "id": nid, "gx": neighbor.gx, "gy": neighbor.gy,
                    "type": neighbor.type, "subtype": neighbor.subtype,
                    "depth": neighbor.depth, "visited": neighbor.visited,
                    "cleared": neighbor.cleared,
                }
            else:
                spec = self._room_spec(ngx, ngy)
                visited, cleared = self._room_state_flags(nid, ngx, ngy)
                info = {
                    "dir": d, "id": nid, "gx": ngx, "gy": ngy,
                    "type": spec["type"], "subtype": spec["subtype"],
                    "depth": self.depth_at(ngx, ngy), "visited": visited,
                    "cleared": cleared,
                }
            out.append(info)
        return out

    # ------------------------------------------------------------------
    def create_neighbor(self, room: Room, direction: str) -> Room:
        """Get or load the room through `room.doors[direction]`."""
        dx, dy = room_utils.DELTA[direction]
        gx, gy = room.gx + dx, room.gy + dy
        nid = self._room_id(gx, gy)
        room.doors[direction] = nid
        neighbor = self.rooms.get(nid)
        if neighbor is None:
            neighbor = self._make_room(gx, gy)
        back = room_utils.OPPOSITE[direction]
        neighbor.doors[back] = room.id
        room.doors[direction] = neighbor.id
        return neighbor

    def recompute_depths(self) -> None:
        for room in self.rooms.values():
            room.depth = self.depth_at(room.gx, room.gy)

    # ------------------------------------------------------------------
    # unloading / restoring
    # ------------------------------------------------------------------
    def _snapshot_room_state(self, room: Room) -> dict:
        return {
            "visited": bool(room.visited),
            "cleared": bool(room.cleared),
            "spawned": bool(room.spawned),
            "waves_total": int(room.waves_total),
            "wave_index": int(room.wave_index),
            "wave_pending": float(room.wave_pending),
            "spawn_queue": int(room.spawn_queue),
            "rows": list(room.rows),
            "block_hp": dict(room.block_hp),
            "objects": [dict(vars(o)) for o in room.objects],
            "pickups": [dict(vars(pk)) for pk in room.pickups],
        }

    def _restore_room_state(self, room: Room, state: dict) -> None:
        room.visited = bool(state.get("visited", room.visited))
        room.cleared = bool(state.get("cleared", room.cleared))
        room.spawned = bool(state.get("spawned", room.spawned))
        room.waves_total = int(state.get("waves_total", room.waves_total))
        room.wave_index = int(state.get("wave_index", room.wave_index))
        room.wave_pending = float(state.get("wave_pending", room.wave_pending))
        room.spawn_queue = int(state.get("spawn_queue", room.spawn_queue))
        if state.get("rows"):
            room.rows = list(state["rows"])
        if "block_hp" in state:
            room.block_hp = {str(k): float(v) for k, v in state["block_hp"].items()}
        room.combat_started = False
        room.locked = False
        room.enemies = []
        room.bullets = []
        room.objects = [RoomObject(**o) for o in state.get("objects", [])]
        room.pickups = [Pickup(**pk) for pk in state.get("pickups", [])]

    def unload_room(self, rid: str) -> None:
        room = self.rooms.pop(rid, None)
        if room is None:
            return
        if room.locked or room.combat_started:
            self.rooms[rid] = room
            return
        if room.visited or room.cleared or room.objects or room.pickups:
            self.states[rid] = self._snapshot_room_state(room)

    def unload_distant(self, players) -> None:
        if not self.rooms:
            return
        radius = max(0, int(self.cfg["world"].get("room_load_radius", 2)))
        coords: list[tuple[int, int]] = []
        occupied: set[str] = set()
        for p in players:
            occupied.add(p.room_id)
            room = self.rooms.get(p.room_id)
            if room is not None:
                coords.append((room.gx, room.gy))
        if not coords:
            return
        keep: set[str] = {self.start_id}
        for gx, gy in coords:
            for dx in range(-radius, radius + 1):
                for dy in range(-radius, radius + 1):
                    if abs(dx) + abs(dy) <= radius:
                        keep.add(self._room_id(gx + dx, gy + dy))
        for rid in list(self.rooms.keys()):
            if rid in keep or rid in occupied:
                continue
            self.unload_room(rid)

    # ------------------------------------------------------------------
    def room_at(self, gx: int, gy: int) -> Room | None:
        return self.rooms.get(self._room_id(gx, gy))

    def stats(self) -> dict[str, Any]:
        return {"rooms": len(self.rooms), "states": len(self.states), "start": self.start_id}

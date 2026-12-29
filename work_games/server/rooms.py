"""Room helpers: door geometry, collision, procedural layout and spawn points."""
from __future__ import annotations

import math
import random

from .entities import Room

DIRS = ("N", "E", "S", "W")
DELTA = {"N": (0, -1), "E": (1, 0), "S": (0, 1), "W": (-1, 0)}
OPPOSITE = {"N": "S", "S": "N", "E": "W", "W": "E"}
EPS = 1e-4


def door_tile(room: Room, direction: str) -> tuple[int, int]:
    if direction in ("N", "S"):
        x = room.w // 2
        y = 0 if direction == "N" else room.h - 1
    else:
        x = 0 if direction == "W" else room.w - 1
        y = room.h // 2
    return x, y


def door_tiles_set(room: Room) -> set[tuple[int, int]]:
    return {door_tile(room, d) for d in room.doors}


def is_solid(room: Room, tx: int, ty: int, locked: bool | None = None) -> bool:
    if tx < 0 or ty < 0 or tx >= room.w or ty >= room.h:
        return True
    if room.rows[ty][tx] == "1":
        return True
    if locked is None:
        locked = room.locked
    if locked:
        for d in room.doors:
            if door_tile(room, d) == (tx, ty):
                return True
    return False


def _tile_range(lo: float, hi: float) -> range:
    return range(math.floor(lo), math.floor(hi) + 1)


def move_box(room: Room, x: float, y: float, half: float, dx: float, dy: float,
             locked: bool | None = None) -> tuple[float, float]:
    """Axis-separated AABB movement against the room's solid tiles.

    Mirrored exactly by the client's prediction in static/js/state.js.
    """
    if dx != 0.0:
        nx = x + dx
        if dx > 0:
            for tx in _tile_range(nx - half, nx + half):
                if tx < 0 or tx >= room.w:
                    continue
                for ty in _tile_range(y - half + EPS, y + half - EPS):
                    if ty < 0 or ty >= room.h:
                        continue
                    if is_solid(room, tx, ty, locked):
                        nx = min(nx, tx - half - EPS)
        else:
            for tx in _tile_range(nx - half, nx + half):
                if tx < 0 or tx >= room.w:
                    continue
                for ty in _tile_range(y - half + EPS, y + half - EPS):
                    if ty < 0 or ty >= room.h:
                        continue
                    if is_solid(room, tx, ty, locked):
                        nx = max(nx, tx + 1 + half + EPS)
        x = max(half, min(room.w - half, nx))
    if dy != 0.0:
        ny = y + dy
        if dy > 0:
            for ty in _tile_range(ny - half, ny + half):
                if ty < 0 or ty >= room.h:
                    continue
                for tx in _tile_range(x - half + EPS, x + half - EPS):
                    if tx < 0 or tx >= room.w:
                        continue
                    if is_solid(room, tx, ty, locked):
                        ny = min(ny, ty - half - EPS)
        else:
            for ty in _tile_range(ny - half, ny + half):
                if ty < 0 or ty >= room.h:
                    continue
                for tx in _tile_range(x - half + EPS, x + half - EPS):
                    if tx < 0 or tx >= room.w:
                        continue
                    if is_solid(room, tx, ty, locked):
                        ny = max(ny, ty + 1 + half + EPS)
        y = max(half, min(room.h - half, ny))
    return x, y


def fits_circle_box(room: Room, cx: float, cy: float, half: float,
                    locked: bool | None = None) -> bool:
    """True if the square hitbox centred at (cx, cy) does not overlap solid tiles."""
    if locked is None:
        locked = room.locked
    if cx < half - 1e-6 or cx > room.w - half + 1e-6:
        return False
    if cy < half - 1e-6 or cy > room.h - half + 1e-6:
        return False
    for tx in _tile_range(cx - half, cx + half):
        for ty in _tile_range(cy - half, cy + half):
            if is_solid(room, tx, ty, locked):
                return False
    return True


def safe_position(room: Room, x: float, y: float, half: float,
                  locked: bool | None = None) -> tuple[float, float]:
    """Nearest valid centre to (x, y) that fits a hitbox with the given half-size."""
    if locked is None:
        locked = room.locked
    if fits_circle_box(room, x, y, half, locked):
        return x, y
    best = None
    best_d = 1e18
    for ty in range(1, room.h - 1):
        for tx in range(1, room.w - 1):
            cx, cy = tx + 0.5, ty + 0.5
            if not fits_circle_box(room, cx, cy, half, locked):
                continue
            d = (cx - x) ** 2 + (cy - y) ** 2
            if d < best_d:
                best_d = d
                best = (cx, cy)
    if best is not None:
        return best
    cx, cy = room.w / 2 + 0.5, room.h / 2 + 0.5
    if fits_circle_box(room, cx, cy, half, locked):
        return cx, cy
    return x, y


def inside_door(room: Room, x: float, y: float) -> str | None:
    """Return the door direction if the point is inside a door tile."""
    if room.locked:
        return None
    cx, cy = int(math.floor(x)), int(math.floor(y))
    for d in room.doors:
        if door_tile(room, d) == (cx, cy):
            return d
    return None


# ---------------------------------------------------------------------------
# Procedural layout
# ---------------------------------------------------------------------------

def _protected_cells(room_w: int, room_h: int, door_dirs) -> set[tuple[int, int]]:
    prot: set[tuple[int, int]] = set()
    mid_x, mid_y = room_w // 2, room_h // 2
    # free area around the centre for spawning
    for ox in range(-1, 2):
        for oy in range(-1, 2):
            prot.add((mid_x + ox, mid_y + oy))
    for d in door_dirs:
        if d == "N":
            prot.update({(mid_x, 1), (mid_x, 2)})
        elif d == "S":
            prot.update({(mid_x, room_h - 2), (mid_x, room_h - 3)})
        elif d == "W":
            prot.update({(1, mid_y), (2, mid_y)})
        elif d == "E":
            prot.update({(room_w - 2, mid_y), (room_w - 3, mid_y)})
    return prot


def _reachable_count(grid: list[list[str]], start: tuple[int, int]) -> int:
    w, h = len(grid[0]), len(grid)
    seen = {start}
    stack = [start]
    while stack:
        x, y = stack.pop()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = x + dx, y + dy
            if 0 <= nx < w and 0 <= ny < h and grid[ny][nx] == "0" and (nx, ny) not in seen:
                seen.add((nx, ny))
                stack.append((nx, ny))
    return len(seen)


def generate_rows(rng: random.Random, w: int, h: int, door_dirs, cfg: dict) -> list[str]:
    world_cfg = cfg["world"]
    mid = (w // 2, h // 2)
    protected = _protected_cells(w, h, door_dirs)
    door_cells = set()
    for d in door_dirs:
        if d in ("N", "S"):
            door_cells.add((w // 2, 0 if d == "N" else h - 1))
        else:
            door_cells.add((0 if d == "W" else w - 1, h // 2))

    clusters_min = int(world_cfg["obstacle_clusters_min"])
    clusters_max = int(world_cfg["obstacle_clusters_max"])
    size_min = int(world_cfg["obstacle_size_min"])
    size_max = int(world_cfg["obstacle_size_max"])

    for _attempt in range(80):
        grid = [["1"] * w for _ in range(h)]
        for y in range(1, h - 1):
            for x in range(1, w - 1):
                grid[y][x] = "0"
        for tx, ty in door_cells:
            grid[ty][tx] = "0"
        clusters = rng.randint(clusters_min, clusters_max)
        for _ in range(clusters):
            cw = rng.randint(size_min, size_max)
            ch = rng.randint(size_min, size_max)
            if cw > w - 4 or ch > h - 4:
                continue
            x0 = rng.randint(2, w - 2 - cw)
            y0 = rng.randint(2, h - 2 - ch)
            cells = [(x0 + i, y0 + j) for i in range(cw) for j in range(ch)]
            blocked = False
            for cx, cy in cells:
                if (cx, cy) in protected or (cx, cy) in door_cells:
                    blocked = True
                    break
                if not (1 <= cx < w - 1 and 1 <= cy < h - 1):
                    blocked = True
                    break
            if blocked:
                continue
            for cx, cy in cells:
                grid[cy][cx] = "1"
        # connectivity: every floor tile must be reachable from centre
        if grid[mid[1]][mid[0]] != "0":
            continue
        total_floor = sum(row.count("0") for row in grid)
        if _reachable_count(grid, mid) == total_floor:
            return ["".join(row) for row in grid]

    # Fallback: empty room (guaranteed valid)
    grid = [["1"] * w for _ in range(h)]
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            grid[y][x] = "0"
    for tx, ty in door_cells:
        grid[ty][tx] = "0"
    return ["".join(row) for row in grid]


# ---------------------------------------------------------------------------
# Spawn positions
# ---------------------------------------------------------------------------

def _is_free_cell(room: Room, tx: int, ty: int) -> bool:
    if tx < 0 or ty < 0 or tx >= room.w or ty >= room.h:
        return False
    if room.rows[ty][tx] != "0":
        return False
    # keep a small margin from walls so entities don't spawn stuck
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        nx, ny = tx + dx, ty + dy
        if nx < 0 or ny < 0 or nx >= room.w or ny >= room.h or room.rows[ny][nx] != "0":
            return False
    return True


def spawn_positions(room: Room, count: int) -> list[tuple[float, float]]:
    """Return `count` floor positions ordered by distance from the room centre."""
    cx, cy = room.w // 2, room.h // 2
    candidates: list[tuple[int, int, int]] = []
    door_cells = door_tiles_set(room)
    for ty in range(1, room.h - 1):
        for tx in range(1, room.w - 1):
            if not _is_free_cell(room, tx, ty) or (tx, ty) in door_cells:
                continue
            dist2 = (tx - cx) ** 2 + (ty - cy) ** 2
            candidates.append((dist2, tx, ty))
    candidates.sort()
    out: list[tuple[float, float]] = []
    for _d, tx, ty in candidates:
        out.append((tx + 0.5, ty + 0.5))
        if len(out) >= count:
            break
    if not out:
        out = [(cx + 0.5, cy + 0.5)]
    while len(out) < count:
        out.append(out[len(out) % len(out)])
    return out[:count]


def entry_position(room: Room, entered_through: str) -> tuple[float, float]:
    """Position just inside `room` when entering through its door `entered_through`."""
    tx, ty = door_tile(room, entered_through)
    cx, cy = tx + 0.5, ty + 0.5
    d = entered_through
    if d == "W":
        return min(room.w - 1.2, 1.8), cy
    if d == "E":
        return max(1.2, room.w - 1.8), cy
    if d == "N":
        return cx, min(room.h - 1.2, 1.8)
    return cx, max(1.2, room.h - 1.8)


def random_floor_pos(rng: random.Random, room: Room, avoid: list[tuple[float, float]] | None = None,
                     min_dist: float = 0.0) -> tuple[float, float]:
    """Random walkable point, optionally away from a list of points."""
    best: tuple[float, float] | None = None
    best_score = -1.0
    door_cells = door_tiles_set(room)
    for _ in range(80):
        _d, tx, ty = 0, rng.randrange(1, room.w - 1), rng.randrange(1, room.h - 1)
        if room.rows[ty][tx] != "0" or (tx, ty) in door_cells:
            continue
        x, y = tx + 0.5, ty + 0.5
        if avoid:
            dmin = min(math.hypot(x - ax, y - ay) for ax, ay in avoid)
            if dmin >= min_dist:
                return x, y
            if dmin > best_score:
                best_score = dmin
                best = (x, y)
        else:
            return x, y
    if best is not None:
        return best
    return room.w / 2 + 0.5, room.h / 2 + 0.5

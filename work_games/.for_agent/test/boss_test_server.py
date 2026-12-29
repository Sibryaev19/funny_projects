"""Local harness: server with a boss arena adjacent to the start room (browser checks)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402
from fastapi import Request  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from fastapi.routing import APIRoute  # noqa: E402

from server import combat, spawn  # noqa: E402
from server import rooms as room_utils  # noqa: E402
from server.app import create_app  # noqa: E402
from server.config import load_config  # noqa: E402


def main():
    cfg = json.loads(json.dumps(load_config(ROOT / "config.json")))
    app = create_app(cfg, profile_path="/tmp/work_games_boss_profiles.json")
    world = app.state.world
    floor = world.floor
    start = floor.rooms[floor.start_id]
    direction = sorted(start.doors.keys())[0]
    dx, dy = room_utils.DELTA[direction]
    gx, gy = start.gx + dx, start.gy + dy
    room = floor._make_room(gx, gy, forced_type="boss")
    start.doors[direction] = room.id
    room.doors[room_utils.OPPOSITE[direction]] = start.id
    # clear the start room so the browser can walk straight to the arena door
    grid = [["1"] * start.w for _ in range(start.h)]
    for y in range(1, start.h - 1):
        for x in range(1, start.w - 1):
            grid[y][x] = "0"
    for d in start.doors:
        tx, ty = room_utils.door_tile(start, d)
        grid[ty][tx] = "0"
    start.rows = ["".join(row) for row in grid]
    counts = {ch: sum(row.count(ch) for row in room.rows) for ch in ("2", "3")}
    print(f"HARNESS boss={room.id} dir={direction} blocks={counts}", flush=True)

    async def kill_boss(request: Request):
        w = app.state.world
        killed = []
        for r in list(w.floor.rooms.values()):
            for e in list(r.enemies):
                if e.is_boss:
                    combat.damage_enemy(w, r, e, 10 ** 6, killer_id=None)
                    killed.append(e.kind)
        return JSONResponse({"killed": killed})

    async def damage_block(request: Request):
        w = app.state.world
        tx = int(request.query_params.get("tx", -1))
        ty = int(request.query_params.get("ty", -1))
        amount = float(request.query_params.get("amount", 1))
        for r in list(w.floor.rooms.values()):
            if 0 <= ty < len(r.rows) and 0 <= tx < len(r.rows[0]) and r.rows[ty][tx] == "2":
                broke = combat.damage_block(w, r, tx, ty, amount)
                return JSONResponse({"ok": True, "broke": broke, "room": r.id})
        return JSONResponse({"ok": False})

    async def add_mod(request: Request):
        w = app.state.world
        for p in list(w.players.values()):
            r = w.floor.rooms.get(p.room_id)
            if r is not None:
                spawn.spawn_shared_damage_mod(w, r, p.x, p.y, int(w.cfg["damage_mods"]["bonus"]))
                return JSONResponse({"ok": True, "room": r.id})
        return JSONResponse({"ok": False})

    async def god(request: Request):
        w = app.state.world
        for p in list(w.players.values()):
            p.invuln_until = w.time + 3600.0
        return JSONResponse({"ok": True})

    app.router.routes.insert(0, APIRoute("/__harness/kill_boss", kill_boss, methods=["GET"]))
    app.router.routes.insert(0, APIRoute("/__harness/damage_block", damage_block, methods=["GET"]))
    app.router.routes.insert(0, APIRoute("/__harness/add_mod", add_mod, methods=["GET"]))
    app.router.routes.insert(0, APIRoute("/__harness/god", god, methods=["GET"]))
    uvicorn.run(app, host="127.0.0.1", port=9001, log_level="warning")


if __name__ == "__main__":
    main()

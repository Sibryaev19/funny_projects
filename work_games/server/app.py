"""FastAPI application: static files, /api/meta, WebSocket /ws and the tick loop."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import ROOT_DIR, load_config
from .profiles import ProfileStore
from .world import JoinError, World


def _dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def create_app(cfg: dict | None = None,
               profile_path: str | Path | None = None) -> FastAPI:
    cfg = cfg or load_config()
    if profile_path is None:
        profile_path = Path(cfg["server"]["profile_file"])
        if not profile_path.is_absolute():
            profile_path = ROOT_DIR / profile_path
    profiles = ProfileStore(
        profile_path,
        int(cfg["economy"]["start_coins"]),
        int(cfg["economy"]["start_energy"]),
    )
    world = World(cfg, profiles)
    conns: dict[int, WebSocket] = {}
    static_dir = ROOT_DIR / "static"

    async def _drop(pid: int, ws: WebSocket) -> None:
        if conns.get(pid) is ws:
            conns.pop(pid, None)
            world.remove(pid)

    async def ticker_loop() -> None:
        tick_rate = max(1, int(cfg["server"]["tick_rate"]))
        dt = 1.0 / tick_rate
        snap_rate = max(1, int(cfg["server"]["snapshot_rate"]))
        snap_every = max(1, int(round(tick_rate / snap_rate)))
        autosave_every = float(cfg["server"]["autosave_seconds"])
        next_time = time.monotonic()
        save_acc = 0.0
        ticks = 0
        while True:
            try:
                world.tick(dt)
            except Exception:
                logging.exception("world.tick failed")
            ticks += 1
            if ticks % snap_every == 0:
                outgoing: list[tuple[int, WebSocket, dict]] = []
                for pid, ws in list(conns.items()):
                    for msg in world.take_pending(pid):
                        outgoing.append((pid, ws, msg))
                    if pid in world.players:
                        try:
                            outgoing.append((pid, ws, world.state_for(pid)))
                        except Exception:
                            logging.exception("state_for failed")
                world.clear_events()
                for pid, ws, msg in outgoing:
                    if conns.get(pid) is not ws:
                        continue
                    try:
                        await asyncio.wait_for(ws.send_text(_dumps(msg)), timeout=1.0)
                    except Exception:
                        await _drop(pid, ws)
            save_acc += dt
            if autosave_every > 0 and save_acc >= autosave_every:
                save_acc = 0.0
                profiles.save()
            next_time += dt
            delay = next_time - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            elif delay < -0.25:
                next_time = time.monotonic()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        task = asyncio.create_task(ticker_loop())
        try:
            yield
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                logging.exception("ticker stopped")
            profiles.save()

    app = FastAPI(lifespan=lifespan)

    @app.middleware("http")
    async def _no_store(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    app.state.cfg = cfg
    app.state.world = world
    app.state.profiles = profiles
    app.state.conns = conns

    @app.get("/api/meta")
    async def api_meta():
        return JSONResponse(world.meta())

    @app.websocket("/ws")
    async def ws_endpoint(websocket: WebSocket):
        await websocket.accept()
        pid: int | None = None
        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    data = json.loads(raw)
                except (ValueError, TypeError):
                    continue
                if pid is None:
                    if not isinstance(data, dict) or data.get("t") != "join":
                        await websocket.send_text(_dumps({"t": "error", "msg": "Сначала отправьте join"}))
                        await websocket.close(code=1008)
                        return
                    try:
                        player = world.join(data.get("name", ""), data.get("cls", ""))
                    except JoinError as exc:
                        await websocket.send_text(_dumps({"t": "error", "msg": str(exc)}))
                        await websocket.close(code=1008)
                        return
                    pid = player.id
                    conns[pid] = websocket
                    await websocket.send_text(_dumps(world.hello_for(pid)))
                    await websocket.send_text(_dumps(world.room_for(pid)))
                else:
                    world.handle_message(pid, data)
        except WebSocketDisconnect:
            pass
        except Exception:
            logging.exception("websocket error")
        finally:
            if pid is not None:
                await _drop(pid, websocket)

    if static_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="static")

    return app

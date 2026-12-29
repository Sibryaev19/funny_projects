"""Unit tests for the game world (run: python -m unittest discover -s tests)."""
from __future__ import annotations

import json
import math
import os
import tempfile
import unittest

from server import combat, spawn
from server import rooms as room_utils
from server.config import load_config
from server.profiles import ProfileStore
from server.world import JoinError, World


class WorldTestCase(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()
        self.tmp = tempfile.TemporaryDirectory()
        self.profile_path = os.path.join(self.tmp.name, "players.json")
        self.profiles = ProfileStore(self.profile_path, 0, 50)
        self.world = World(self.cfg, self.profiles)
        self.dt = 1.0 / self.cfg["server"]["tick_rate"]

    def tearDown(self):
        self.tmp.cleanup()

    # ------------------------------------------------------------------
    def tick(self, n=1, dt=None):
        dt = self.dt if dt is None else dt
        for _ in range(n):
            self.world.tick(dt)

    def force_room(self, world, player, direction="E", kind="enemy", subtype=None, depth=None):
        floor = world.floor
        start = floor.rooms[player.room_id]
        dx, dy = room_utils.DELTA[direction]
        gx, gy = start.gx + dx, start.gy + dy
        room = floor._make_room(gx, gy, forced_type=kind, forced_subtype=subtype)
        start.doors[direction] = room.id
        back = room_utils.OPPOSITE[direction]
        room.doors[back] = start.id
        if depth is not None:
            room.depth = depth
        else:
            floor.recompute_depths()
        tx, ty = room_utils.door_tile(start, direction)
        player.x, player.y = tx + 0.5, ty + 0.5
        world.tick(self.dt)
        return room

    def open_room(self, room):
        """Make the room obstacle-free (deterministic line-of-sight tests)."""
        room.rows = (
            ["1" * room.w]
            + ["1" + "0" * (room.w - 2) + "1" for _ in range(room.h - 2)]
            + ["1" * room.w]
        )

    def kill_all_enemies(self, room, killer_id=None):
        guard = 0
        while room.enemies and guard < 1000:
            guard += 1
            e = room.enemies[0]
            combat.damage_enemy(self.world, room, e, 99999, killer_id=killer_id)
            if e in room.enemies:  # e.g. slime split/spawn during death
                room.enemies.remove(e)

    def clear_enemy_room(self, room, killer_id=None):
        guard = 0
        while not room.cleared and guard < 100:
            guard += 1
            self.kill_all_enemies(room, killer_id)
            self.tick(40)

    # ------------------------------------------------------------------
    def test_join_and_profiles(self):
        p = self.world.join("Alice", "knight")
        self.assertEqual(self.world.creator_id, p.id)
        self.assertEqual(p.coins, 0)
        self.assertEqual(p.energy, 50)
        with self.assertRaises(JoinError):
            self.world.join("alice", "mage")
        with self.assertRaises(JoinError):
            self.world.join("   ", "mage")
        with self.assertRaises(JoinError):
            self.world.join("Bob", "nope")
        p2 = self.world.join("Bob", "mage")
        self.assertEqual(self.world.creator_id, p.id)
        self.assertNotEqual(p2.id, p.id)
        p.coins = 13
        p.energy = 77
        self.world.tick(0.1)
        self.world.remove(p.id)
        self.assertEqual(self.world.creator_id, p2.id)
        saved = ProfileStore(self.profile_path, 0, 50)
        prof = saved.get("Alice")
        self.assertEqual(prof["coins"], 13)
        self.assertEqual(prof["energy"], 77)

    def test_movement_and_wall_collision(self):
        p = self.world.join("Mover", "ranger")
        room = self.world.floor.rooms[p.room_id]
        cx, cy = int(p.x), int(p.y)
        # pick a cardinal direction with at least 4 free tiles from the spawn
        chosen = None
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            if all(room.rows[cy + dy * k][cx + dx * k] == "0" for k in range(1, 5)):
                chosen = (dx, dy)
                break
        self.assertIsNotNone(chosen)
        dx, dy = chosen
        x0, y0 = p.x, p.y
        self.world.handle_message(p.id, {"t": "in", "mx": dx, "my": dy, "aim": 0})
        self.tick(30)
        self.assertGreater((p.x - x0) * dx + (p.y - y0) * dy, 3)
        # keep pushing into the outer wall: must stay inside the room
        self.tick(300)
        room = self.world.floor.rooms[p.room_id]
        self.assertGreaterEqual(p.x, 0.3)
        self.assertLessEqual(p.x, room.w - 0.3)
        self.assertGreaterEqual(p.y, 0.3)
        self.assertLessEqual(p.y, room.h - 0.3)

    def test_door_enemy_lock_and_pull_all(self):
        p1 = self.world.join("One", "knight")
        p2 = self.world.join("Two", "mage")
        room = self.force_room(self.world, p1, "E", "enemy")
        self.assertEqual(room.type, "enemy")
        self.assertTrue(room.locked)
        self.assertTrue(room.spawned)
        self.assertGreater(len(room.enemies), 0)
        self.assertEqual(p1.room_id, room.id)
        self.assertEqual(p2.room_id, room.id)  # pulled into combat
        self.assertEqual(len([m for m in self.world.take_pending(p2.id) if m["t"] == "room"]), 1)
        # cannot leave while locked: door tile is treated as solid
        d = list(room.doors.keys())[0]
        tx, ty = room_utils.door_tile(room, d)
        p1.x, p1.y = tx + 0.5, ty + 0.5
        self.tick(1)
        self.assertEqual(p1.room_id, room.id)

    def test_enemy_room_waves_and_clear(self):
        p = self.world.join("Fighter", "knight")
        room = self.force_room(self.world, p, "E", "enemy")
        self.assertEqual(room.waves_total, spawn.wave_count(self.cfg, room.depth))
        first_wave_ids = {e.id for e in room.enemies}
        self.assertGreaterEqual(len(first_wave_ids), 1)
        self.clear_enemy_room(room, killer_id=p.id)
        self.assertTrue(room.cleared)
        self.assertFalse(room.locked)
        self.assertEqual(room.wave_index, room.waves_total)
        self.assertGreaterEqual(p.profile["stats"]["rooms_cleared"], 1)
        self.assertGreater(p.profile["stats"]["kills"], 0)
        self.assertEqual(p.super_charge, 100.0)
        # personal loot was spawned and auto-collected on clear; no left personal pickups remain
        self.assertFalse(any(pk.owner is not None for pk in room.pickups))

    def test_personal_loot_visibility(self):
        p1 = self.world.join("P1", "knight")
        p2 = self.world.join("P2", "mage")
        room = self.force_room(self.world, p1, "E", "enemy")
        spawn.spawn_personal_drop(self.world, room, p1.id, "coin", 5, p1.x, p1.y)
        spawn.spawn_personal_drop(self.world, room, p2.id, "energy", 7, p2.x, p2.y)
        s1 = self.world.state_for(p1.id)
        s2 = self.world.state_for(p2.id)
        k1 = [(pk["k"], pk["amt"]) for pk in s1["pickups"] if pk["k"] in ("coin", "energy")]
        k2 = [(pk["k"], pk["amt"]) for pk in s2["pickups"] if pk["k"] in ("coin", "energy")]
        self.assertIn(("coin", 5), k1)
        self.assertNotIn(("energy", 7), k1)
        self.assertIn(("energy", 7), k2)
        self.assertNotIn(("coin", 5), k2)

    def test_safe_room_shop_and_purchase(self):
        p = self.world.join("Buyer", "ranger")
        room = self.force_room(self.world, p, "E", "safe", subtype="shop")
        self.assertEqual(room.subtype, "shop")
        self.assertTrue(room.cleared)
        offers = [o for o in room.objects if o.kind == "shop_offer"]
        self.assertEqual(len(offers), int(self.cfg["shops"]["offers"]))
        offer = offers[0]
        # not enough coins
        p.coins = 0
        p.x, p.y = offer.x, offer.y
        self.world.handle_message(p.id, {"t": "in", "use": True})
        self.tick(1)
        self.assertEqual(offer.state, 0)
        # enough coins -> buy
        p.coins = offer.price + 5
        p.x, p.y = offer.x, offer.y
        self.world.handle_message(p.id, {"t": "in", "use": True})
        self.tick(1)
        self.assertEqual(offer.state, 1)
        self.assertEqual(p.coins, 5)
        if offer.weapon:
            self.assertIn(offer.weapon, p.weapons)
        if offer.item:
            self.assertEqual(p.item, offer.item)

    def test_safe_supplies_and_items(self):
        p = self.world.join("ItemGuy", "medic")
        room = self.force_room(self.world, p, "E", "safe", subtype="supplies")
        items = [pk for pk in room.pickups if pk.kind == "item"]
        self.assertGreaterEqual(len(items), int(self.cfg["safe_objects"]["supplies_min"]))
        pk = items[0]
        p.x, p.y = pk.x, pk.y
        p.item = None
        self.world.handle_message(p.id, {"t": "in", "use": True})
        self.tick(1)
        self.assertEqual(p.item, pk.item)
        # use item with F
        p.hp = 10
        p.item = "potion"
        self.world.handle_message(p.id, {"t": "in", "item": True})
        self.tick(1)
        self.assertEqual(p.item, None)
        self.assertEqual(p.hp, 10 + self.cfg["items"]["potion"]["amount"])

    def test_object_room_chest_weapon_or_item(self):
        from unittest import mock
        from server.entities import RoomObject
        p = self.world.join("Opener", "knight")
        room = self.force_room(self.world, p, "E", "safe", subtype="object")
        room.objects = [RoomObject(id=self.world.new_id(), room_id=room.id, kind="chest", x=p.x, y=p.y)]
        with mock.patch.object(self.world.rng, "random", return_value=0.0):
            self.world.handle_message(p.id, {"t": "in", "use": True})
            self.tick(1)
        self.assertEqual(room.objects[0].state, 1)
        weapons = [pk for pk in room.pickups if pk.kind == "weapon"]
        self.assertEqual(len(weapons), 1)
        p.x, p.y = weapons[0].x, weapons[0].y
        self.world.handle_message(p.id, {"t": "in", "use": True})
        self.tick(1)
        self.assertIn(weapons[0].weapon, p.weapons)
        self.assertEqual([pk for pk in room.pickups if pk.kind == "weapon"], [])
        # 50% the other way: chest gives a random item
        p2 = self.world.join("Opener2", "knight")
        room2 = self.force_room(self.world, p2, "E", "safe", subtype="object")
        room2.objects = [RoomObject(id=self.world.new_id(), room_id=room2.id, kind="chest", x=p2.x, y=p2.y)]
        with mock.patch.object(self.world.rng, "random", return_value=0.99):
            self.world.handle_message(p2.id, {"t": "in", "use": True})
            self.tick(1)
        self.assertEqual([pk for pk in room2.pickups if pk.kind == "weapon"], [])
        self.assertEqual(len([pk for pk in room2.pickups if pk.kind == "item"]), 1)

    def test_weapon_energy_and_swap(self):
        p = self.world.join("Shooter", "ranger")
        room = self.world.floor.rooms[p.room_id]
        self.assertEqual(p.weapons, ["knife", None])
        combat.grant_weapon(self.world, p, "pistol")
        self.assertEqual(p.weapons, ["knife", "pistol"])
        self.world.handle_message(p.id, {"t": "in", "swap": True})
        self.tick(1)
        self.assertEqual(p.slot, 1)
        p.energy = 10
        p.aim = 0.0
        self.world.handle_message(p.id, {"t": "in", "fire": True, "aim": 0})
        self.tick(1)
        self.assertEqual(p.energy, 9)
        self.assertEqual(len(room.bullets), 1)
        self.assertTrue(room.bullets[0].friendly)
        self.world.handle_message(p.id, {"t": "in", "fire": False, "aim": 0})
        # bullets disappear after enough time
        self.tick(60)
        self.assertEqual(len(room.bullets), 0)
        # no energy -> no shot, no fallback punch
        p.energy = 0
        p.next_shot_time = 0
        self.world.handle_message(p.id, {"t": "in", "fire": True, "aim": 0})
        self.tick(1)
        self.assertEqual(len(room.bullets), 0)
        self.assertEqual(p.energy, 0)
        self.world.handle_message(p.id, {"t": "in", "fire": False})
        # melee in the other slot works without energy
        self.world.handle_message(p.id, {"t": "in", "swap": True})
        self.tick(1)
        self.assertEqual(p.slot, 0)
        self.assertEqual(p.weapons[0], "knife")
        p.next_shot_time = 0
        self.world.handle_message(p.id, {"t": "in", "fire": True, "aim": 0})
        self.tick(1)
        self.assertEqual(p.energy, 0)
        self.world.handle_message(p.id, {"t": "in", "fire": False})

    def test_bullet_damages_enemy(self):
        p = self.world.join("Hitman", "ranger")
        room = self.force_room(self.world, p, "E", "enemy")
        self.open_room(room)
        # place a lone dummy enemy in front
        room.enemies.clear()
        e = spawn.spawn_enemy(self.world, room, "slime", p.x + 2.0, p.y, tier=0)
        hp0 = e.hp
        p.aim = 0.0
        combat.spawn_bullet(self.world, room, p.x + 0.5, p.y, 20, 0, radius=0.1, damage=10,
                            friendly=True, color="#fff", ttl=1.0, owner=p.id)
        self.tick(10)
        self.assertGreater(e.hp, 0)
        self.assertLess(e.hp, hp0)

    def test_melee_default_knife_and_blocks_bullets(self):
        p = self.world.join("Brawler", "knight")
        room = self.force_room(self.world, p, "E", "enemy")
        self.open_room(room)
        room.enemies.clear()
        e = spawn.spawn_enemy(self.world, room, "slime", p.x + 1.0, p.y, tier=0)
        p.aim = 0.0
        p.energy = 0
        hp0 = e.hp
        self.world.handle_message(p.id, {"t": "in", "fire": True})
        self.tick(1)
        self.assertLess(e.hp, hp0)
        self.assertEqual(p.energy, 0)
        # enemy bullets in the swing area are destroyed
        b_front = combat.spawn_bullet(self.world, room, p.x + 0.8, p.y, 0, 0, radius=0.12,
                                      damage=5, friendly=False, color="#fff", ttl=5.0)
        b_back = combat.spawn_bullet(self.world, room, p.x - 1.0, p.y, 0, 0, radius=0.12,
                                     damage=5, friendly=False, color="#fff", ttl=5.0)
        self.assertIsNotNone(b_front)
        self.assertIsNotNone(b_back)
        p.next_shot_time = 0
        self.world.handle_message(p.id, {"t": "in", "fire": True})
        self.tick(1)
        self.assertNotIn(b_front, room.bullets)
        self.assertIn(b_back, room.bullets)
        # old punch input is ignored
        self.world.handle_message(p.id, {"t": "in", "fire": False, "punch": True})
        self.tick(1)

    def test_abilities(self):
        # knight shield
        p = self.world.join("AbilKnight", "knight")
        self.world.handle_message(p.id, {"t": "in", "ability": True})
        self.tick(1)
        self.assertGreater(p.invuln_until, self.world.time)
        self.assertGreater(p.ability_cd, 0)
        # ranger dodge moves the player
        p2 = self.world.join("AbilRanger", "ranger")
        self.open_room(self.world.floor.rooms[p2.room_id])
        p2.x, p2.y = self.world.floor.rooms[p2.room_id].w / 2 + 0.5, 7.5
        x0 = p2.x
        self.world.handle_message(p2.id, {"t": "in", "ability": True, "mx": 1, "my": 0})
        for _ in range(10):
            self.world.handle_message(p2.id, {"t": "in", "mx": 1, "my": 0, "aim": 0})
            self.tick(1)
        self.assertGreater(p2.x, x0 + 1.5)
        # mage freeze
        p3 = self.world.join("AbilMage", "mage")
        room = self.force_room(self.world, p3, "E", "enemy")
        self.open_room(room)
        room.enemies.clear()
        e = spawn.spawn_enemy(self.world, room, "slime", p3.x + 1.0, p3.y, tier=0)
        self.world.handle_message(p3.id, {"t": "in", "ability": True})
        self.tick(1)
        self.assertLess(e.slow_factor, 1.0)
        self.assertLess(e.hp, e.max_hp)

    def test_supers(self):
        p = self.world.join("SuperKnight", "knight")
        room = self.force_room(self.world, p, "E", "enemy")
        self.open_room(room)
        room.enemies.clear()
        e = spawn.spawn_enemy(self.world, room, "slime", p.x + 1.0, p.y, tier=0)
        e.hp = e.max_hp = 500
        p.super_charge = 100
        self.world.handle_message(p.id, {"t": "in", "super": True})
        self.tick(12)
        self.assertLess(e.hp, 500)
        self.assertEqual(p.super_charge, 0)
        # second wind revives downed
        p2 = self.world.join("SuperMedic", "medic")
        p.downed = True
        p.hp = 0
        p2.super_charge = 100
        self.world.handle_message(p2.id, {"t": "in", "super": True})
        self.tick(1)
        self.assertFalse(p.downed)
        self.assertGreater(p.hp, 0)

    def test_player_death_revive_and_defeat(self):
        p1 = self.world.join("Down1", "knight")
        p2 = self.world.join("Down2", "mage")
        room = self.force_room(self.world, p1, "E", "enemy")
        room.enemies.clear()  # keep the test deterministic
        room.locked = False
        room.cleared = True
        room.spawned = True
        combat.damage_player(self.world, p1, 9999)
        self.assertTrue(p1.downed)
        self.assertEqual(self.world.phase, "playing")
        # p2 stands near p1 for revive_time
        p2.x, p2.y = p1.x + 0.5, p1.y
        self.tick(int(math.ceil(self.cfg["world"]["revive_time"] / self.dt)) + 2)
        self.assertFalse(p1.downed)
        self.assertGreater(p1.hp, 0)
        # both down -> defeat
        combat.damage_player(self.world, p1, 9999)
        combat.damage_player(self.world, p2, 9999)
        self.tick(1)
        self.assertEqual(self.world.phase, "defeat")
        # restart resets
        self.world.handle_message(p1.id, {"t": "admin", "cmd": "restart"})
        self.assertEqual(self.world.phase, "playing")
        self.assertFalse(p1.downed or p2.downed)
        self.assertEqual(p1.room_id, self.world.floor.start_id)

    def test_downed_player_follows_group(self):
        p1 = self.world.join("Follow1", "knight")
        p2 = self.world.join("Follow2", "mage")
        p1.downed = True
        p1.hp = 0
        room = self.force_room(self.world, p2, "E", "safe", subtype="supplies")
        self.tick(1)
        self.assertEqual(p1.room_id, room.id)

    def test_admin_permissions_restart_and_set_player(self):
        p1 = self.world.join("Admin", "knight")
        p2 = self.world.join("Pleb", "mage")
        # p2 cannot restart
        self.world.handle_message(p2.id, {"t": "admin", "cmd": "restart"})
        self.assertEqual(self.world.floor.rooms[self.world.floor.start_id].visited, True)
        self.world.tick(1)
        self.world.clear_events()
        # set_player by non-admin has no effect
        old_hp = p1.hp
        self.world.handle_message(p2.id, {"t": "admin", "cmd": "set_player", "id": p1.id, "hp": 1})
        self.assertEqual(p1.hp, old_hp)
        self.world.tick(1)
        evs = [ev for _, ev in self.world.events]
        self.assertTrue(any(ev.get("e") == "toast" and "создатель" in ev.get("m", "").lower() for ev in evs))
        self.world.clear_events()
        # admin sets values (clamped)
        self.world.handle_message(p1.id, {"t": "admin", "cmd": "set_player", "id": p2.id,
                                          "hp": 5, "coins": 123, "energy": 10 ** 6})
        self.assertEqual(p2.hp, 5)
        self.assertEqual(p2.coins, 123)
        self.assertEqual(p2.energy, self.cfg["economy"]["energy_cap"])
        # hp=0 downs the player, hp>0 revives
        self.world.handle_message(p1.id, {"t": "admin", "cmd": "set_player", "id": p2.id, "hp": 0})
        self.assertTrue(p2.downed)
        self.world.handle_message(p1.id, {"t": "admin", "cmd": "set_player", "id": p2.id, "hp": 50})
        self.assertFalse(p2.downed)
        self.assertEqual(p2.hp, 50)
        # restart: floor regenerated, room messages queued, inventories reset, coins kept
        p1.coins = 42
        combat.grant_weapon(self.world, p1, "pistol")
        p1.super_charge = 50
        self.world.handle_message(p1.id, {"t": "admin", "cmd": "restart"})
        self.assertEqual(p1.weapons, ["knife", None])
        self.assertEqual(p1.super_charge, 0)
        self.assertEqual(p1.coins, 42)
        rooms_msgs = [m for m in self.world.take_pending(p1.id) if m["t"] == "room"]
        self.assertEqual(len(rooms_msgs), 1)
        self.assertTrue(any(ev.get("e") == "restart" for _, ev in self.world.events))

    def test_boss_room(self):
        p1 = self.world.join("Boss1", "knight")
        p2 = self.world.join("Boss2", "ranger")
        room = self.force_room(self.world, p1, "E", "boss")
        self.assertEqual(room.type, "boss")
        self.assertTrue(room.locked)
        bosses = [e for e in room.enemies if e.is_boss]
        self.assertEqual(len(bosses), 1)
        boss = bosses[0]
        self.assertIn(boss.kind, self.cfg["bosses"])
        self.assertGreater(boss.hp, 100)
        # tick a while: boss AI should act without errors and possibly spawn minions/bullets
        p1.armor = p1.max_armor = 9999
        p2.armor = p2.max_armor = 9999
        p1.hp = p1.max_hp = 9999
        p2.hp = p2.max_hp = 9999
        for _ in range(180):
            self.tick(1)
            p1.hp, p2.hp = p1.max_hp, p2.max_hp
        # kill boss
        combat.damage_enemy(self.world, room, boss, 10 ** 6, killer_id=p1.id)
        self.assertTrue(room.cleared)
        self.assertFalse(room.locked)
        self.assertEqual(p1.profile["stats"]["bosses_killed"], 1)
        self.assertEqual(p2.profile["stats"]["bosses_killed"], 1)
        self.assertTrue(any(pk.kind == "weapon" for pk in room.pickups))

    def test_depth_scaling_and_elite(self):
        p = self.world.join("Diver", "ranger")
        room = self.force_room(self.world, p, "E", "enemy", depth=4)
        self.assertEqual(room.depth, 4)
        self.assertEqual(spawn.wave_count(self.cfg, 4), 1 + min(4, 5 // 2))
        self.assertGreater(spawn.wave_size(self.cfg, 4, 1), spawn.wave_size(self.cfg, 0, 1))
        tiers = {e.tier for e in room.enemies}
        self.assertIn(1, tiers)
        elites = [e for e in room.enemies if e.tier > 0]
        self.assertTrue(all(e.color in self.cfg["scaling"]["elite_colors"] for e in elites))

    def test_floor_generation_invariants(self):
        floor = self.world.floor
        start = floor.rooms[floor.start_id]
        # explore 40 rooms
        frontier = [(start, d) for d in start.doors]
        visited = {start.id}
        count = 0
        while frontier and count < 40:
            room, d = frontier.pop(0)
            if room.id not in visited:
                continue
            nxt = floor.create_neighbor(room, d)
            self.assertIsNotNone(room.doors[d])
            back = room_utils.OPPOSITE[d]
            self.assertEqual(nxt.doors[back], room.id)
            if nxt.id not in visited:
                visited.add(nxt.id)
                count += 1
                self.assertIn(nxt.type, ("enemy", "safe", "boss"))
                if nxt.type == "safe":
                    self.assertIn(nxt.subtype, ("shop", "supplies", "object"))
                self.assertGreaterEqual(len(nxt.doors), int(self.cfg["world"]["room_doors_min"]))
                self.assertEqual(len(nxt.rows), nxt.h)
                self.assertTrue(all(len(r) == nxt.w for r in nxt.rows))
                for dd in nxt.doors:
                    frontier.append((nxt, dd))
        self.assertGreater(count, 10)
        # loaded neighbours never have depth greater than current + 1
        for rid, r in floor.rooms.items():
            if r.doors:
                for nid in r.doors.values():
                    if nid and nid in floor.rooms:
                        self.assertLessEqual(floor.rooms[nid].depth, r.depth + 1)

    def test_join_mid_combat(self):
        p1 = self.world.join("First", "knight")
        room = self.force_room(self.world, p1, "E", "enemy")
        p2 = self.world.join("Late", "medic")
        self.assertEqual(p2.room_id, room.id)
        self.assertFalse(p2.downed)

    def test_creator_reclaims_role_on_reconnect(self):
        host = self.world.join("Host", "knight")
        guest = self.world.join("Guest", "mage")
        self.assertEqual(self.world.creator_id, host.id)
        self.world.remove(host.id)
        self.assertEqual(self.world.creator_id, guest.id)
        host2 = self.world.join("Host", "knight")
        self.assertEqual(self.world.creator_id, host2.id)
        self.world.remove(host2.id)
        self.assertEqual(self.world.creator_id, guest.id)

    def test_admin_revive_during_defeat(self):
        p1 = self.world.join("Ada", "knight")
        p2 = self.world.join("Bob", "mage")
        combat.damage_player(self.world, p1, 9999)
        combat.damage_player(self.world, p2, 9999)
        self.tick(1)
        self.assertEqual(self.world.phase, "defeat")
        self.world.handle_message(p1.id, {"t": "admin", "cmd": "set_player", "id": p2.id, "hp": 30})
        self.assertEqual(self.world.phase, "playing")
        self.assertFalse(p2.downed)
        self.assertEqual(p2.hp, 30)

    def test_profile_persistence_stats(self):
        p = self.world.join("Persist", "ranger")
        room = self.force_room(self.world, p, "E", "enemy")
        self.clear_enemy_room(room, killer_id=p.id)
        stats = dict(p.profile["stats"])
        self.world.remove(p.id)
        prof = ProfileStore(self.profile_path, 0, 50).get("Persist")
        self.assertGreater(prof["stats"]["kills"], 0)
        self.assertEqual(prof["stats"]["rooms_cleared"], stats["rooms_cleared"])
        self.assertGreaterEqual(prof["stats"]["best_depth"], 1)
        # new world: coins/energy loaded
        saved_coins = p.coins
        w2 = World(self.cfg, ProfileStore(self.profile_path, 0, 50))
        p_new = w2.join("Persist", "ranger")
        self.assertEqual(p_new.coins, saved_coins)
        self.assertEqual(p_new.profile["stats"]["rooms_cleared"], stats["rooms_cleared"])

    # ------------------------------------------------------------------
    def test_deterministic_floor_unload_reload(self):
        p = self.world.join("Reloader", "knight")
        floor = self.world.floor
        start = floor.rooms[floor.start_id]
        direction = next(iter(start.doors))
        neighbor = floor.create_neighbor(start, direction)
        self.assertIsNotNone(neighbor)
        sig = (neighbor.gx, neighbor.gy, neighbor.type, neighbor.subtype,
               list(neighbor.doors.items()), list(neighbor.rows))
        neighbor.visited = True
        neighbor.cleared = True
        rid = neighbor.id
        floor.unload_room(rid)
        self.assertNotIn(rid, floor.rooms)
        self.assertIn(rid, floor.states)
        restored = floor.create_neighbor(start, direction)
        self.assertEqual(
            (restored.gx, restored.gy, restored.type, restored.subtype,
             list(restored.doors.items()), list(restored.rows)), sig
        )
        self.assertTrue(restored.visited)
        self.assertTrue(restored.cleared)

    def test_distant_rooms_unloaded(self):
        p = self.world.join("Explorer", "knight")
        floor = self.world.floor
        for gx in range(1, 7):
            room = floor._make_room(gx, 0, forced_type="safe", forced_subtype="supplies")
            room.visited = True
            room.cleared = True
        p.room_id = "6,0"
        p.x, p.y = 12.0, 7.0
        floor.unload_distant([p])
        self.assertIn("0,0", floor.rooms)  # start room stays loaded
        self.assertIn("6,0", floor.rooms)
        self.assertIn("5,0", floor.rooms)
        self.assertIn("4,0", floor.rooms)
        self.assertNotIn("1,0", floor.rooms)
        self.assertIn("1,0", floor.states)
        self.assertTrue(floor.states["1,0"]["visited"])

    def test_room_neighbors_and_slide_transition(self):
        p = self.world.join("Slider", "knight")
        floor = self.world.floor
        msg = self.world.room_for(p.id)
        self.assertIn("neighbors", msg)
        self.assertEqual({n["dir"] for n in msg["neighbors"]}, set(msg["doors"]))
        for n in msg["neighbors"]:
            self.assertIn(n["type"], ("start", "enemy", "safe", "boss"))
            self.assertIn("visited", n)
        self.world.take_pending(p.id)
        room = self.force_room(self.world, p, "E", "safe", subtype="supplies")
        self.assertEqual(p.room_id, room.id)
        msgs = [m for m in self.world.take_pending(p.id) if m["t"] == "room"]
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]["tr"]["dir"], "E")
        self.assertEqual(msgs[0]["tr"]["from"], "0,0")
        self.assertTrue(msgs[0]["visited"])

    def test_room_clear_always_chest(self):
        p = self.world.join("ChestHunter", "knight")
        room = self.force_room(self.world, p, "E", "enemy")
        self.clear_enemy_room(room, killer_id=p.id)
        self.assertTrue(any(o.kind == "chest" for o in room.objects))

    def test_dash_snapshot_fields(self):
        p = self.world.join("Dasher", "ranger")
        room = self.world.floor.rooms[p.room_id]
        self.open_room(room)
        p.x, p.y = room.w / 2 + 0.5, room.h / 2 + 0.5
        self.world.handle_message(p.id, {"t": "in", "ability": True, "mx": 1, "my": 0, "aim": 0})
        self.tick(1)
        you = self.world.state_for(p.id)["you"]
        self.assertGreater(you["dash_left"], 0)
        self.assertGreater(you["dash_vx"], 0)
        self.tick(20)
        you2 = self.world.state_for(p.id)["you"]
        self.assertEqual(you2["dash_left"], 0)

    def test_boss_jump_stays_inside_room(self):
        p = self.world.join("BossWatcher", "knight")
        room = self.force_room(self.world, p, "E", "boss")
        self.open_room(room)
        room.enemies.clear()
        room.locked = True
        room.combat_started = True
        room.cleared = False
        boss = spawn.spawn_enemy(self.world, room, "slime_king",
                                 room.w / 2 + 0.5, room.h / 2 + 0.5,
                                 is_boss=True, tier=0)
        self.assertIsNotNone(boss)
        boss.ai_state = 1
        boss.ai_timer = 0.01
        boss.ai_aux["jump_target"] = (0.5, room.h / 2 + 0.5)
        self.tick(1)
        self.assertGreaterEqual(boss.x, 0.0)
        self.assertLessEqual(boss.x, room.w)
        self.assertGreaterEqual(boss.y, 0.0)
        self.assertLessEqual(boss.y, room.h)
        half = boss.radius * float(self.cfg["world"]["enemy_hitbox_factor"])
        self.assertTrue(room_utils.fits_circle_box(room, boss.x, boss.y, half, room.locked))

    def test_move_box_never_ejects_out_of_bounds(self):
        p = self.world.join("BoxTester", "knight")
        room = self.world.floor.rooms[p.room_id]
        self.open_room(room)
        half = 0.85
        x, y = room_utils.move_box(room, 0.5, 7.5, half, 0.2, 0.0, True)
        self.assertGreaterEqual(x, half)
        self.assertLessEqual(x, room.w - half)
        x, y = room_utils.move_box(room, 0.5, 7.5, half, -0.2, 0.0, True)
        self.assertGreaterEqual(x, half)
        self.assertLessEqual(x, room.w - half)
        x, y = room_utils.move_box(room, room.w - 0.5, 7.5, half, 0.2, 0.0, True)
        self.assertGreaterEqual(x, half)
        self.assertLessEqual(x, room.w - half)


if __name__ == "__main__":
    unittest.main()

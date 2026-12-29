"""Unit tests for the game world (run: python -m unittest discover -s tests)."""
from __future__ import annotations

import json
import math
import os
import tempfile
import unittest

from server import ai, combat, spawn
from server import rooms as room_utils
from server.config import ConfigError, load_config
from server.entities import Pickup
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

    def down_player(self, player):
        """Bring a player down with a single (capped) hit from 1 HP."""
        player.armor = 0.0
        player.hp = 1.0
        combat.damage_player(self.world, player, 10 ** 6)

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
        self.assertGreaterEqual(p.stats["rooms_cleared"], 1)
        self.assertGreater(p.stats["kills"], 0)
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
        # random()=0.0 also triggers the 20% second drop: a personal damage modifier
        dmg_drops = [pk for pk in room.pickups if pk.kind == "damage"]
        self.assertEqual(len(dmg_drops), 1)
        # Keep only the weapon to test taking it (both scatter to the same mocked point).
        for pk in dmg_drops:
            room.pickups.remove(pk)
        p.x, p.y = weapons[0].x, weapons[0].y
        self.world.handle_message(p.id, {"t": "in", "use": True})
        self.tick(1)
        self.assertIn(weapons[0].weapon, p.weapons)
        self.assertEqual([pk for pk in room.pickups if pk.kind == "weapon"], [])
        # 50% the other way: chest gives a random item (and no modifier at 0.99)
        p2 = self.world.join("Opener2", "knight")
        room2 = self.force_room(self.world, p2, "E", "safe", subtype="object")
        room2.objects = [RoomObject(id=self.world.new_id(), room_id=room2.id, kind="chest", x=p2.x, y=p2.y)]
        with mock.patch.object(self.world.rng, "random", return_value=0.99):
            self.world.handle_message(p2.id, {"t": "in", "use": True})
            self.tick(1)
        self.assertEqual([pk for pk in room2.pickups if pk.kind == "weapon"], [])
        self.assertEqual(len([pk for pk in room2.pickups if pk.kind == "item"]), 1)
        self.assertEqual([pk for pk in room2.pickups if pk.kind == "damage"], [])

    def test_weapon_energy_and_switching(self):
        p = self.world.join("Shooter", "ranger")
        room = self.world.floor.rooms[p.room_id]
        self.open_room(room)
        self.assertEqual(p.weapons, ["knife", None, None])
        combat.grant_weapon(self.world, p, "pistol")
        self.assertEqual(p.weapons, ["knife", "pistol", None])
        # digit key selects a filled slot; an empty slot is ignored
        self.world.handle_message(p.id, {"t": "in", "slot": 1})
        self.tick(1)
        self.assertEqual(p.slot, 1)
        self.world.handle_message(p.id, {"t": "in", "slot": 2})
        self.tick(1)
        self.assertEqual(p.slot, 1)
        # wheel cycles only through occupied slots (skips empty slot 2)
        self.world.handle_message(p.id, {"t": "in", "cycle": 1})
        self.tick(1)
        self.assertEqual(p.slot, 0)
        self.world.handle_message(p.id, {"t": "in", "cycle": 1})
        self.tick(1)
        self.assertEqual(p.slot, 1)
        self.world.handle_message(p.id, {"t": "in", "cycle": -1})
        self.tick(1)
        self.assertEqual(p.slot, 0)
        self.world.handle_message(p.id, {"t": "in", "slot": 1})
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
        self.tick(60)
        self.assertEqual(len(room.bullets), 0)
        # no energy -> no shot while a weapon is selected
        p.energy = 0
        p.next_shot_time = 0
        self.world.handle_message(p.id, {"t": "in", "fire": True, "aim": 0})
        self.tick(1)
        self.assertEqual(len(room.bullets), 0)
        self.assertEqual(p.energy, 0)
        self.world.handle_message(p.id, {"t": "in", "fire": False})
        # melee works without energy
        self.world.handle_message(p.id, {"t": "in", "slot": 0})
        self.tick(1)
        p.next_shot_time = 0
        self.world.handle_message(p.id, {"t": "in", "fire": True, "aim": 0})
        self.tick(1)
        self.assertIsNotNone(p.swing)
        self.assertEqual(p.swing["wid"], "knife")
        self.world.handle_message(p.id, {"t": "in", "fire": False})
        self.tick(10)

    def test_drop_weapon_and_unarmed_attack(self):
        p = self.world.join("Dropper", "knight")
        room = self.force_room(self.world, p, "E", "enemy")
        self.open_room(room)
        room.enemies.clear()
        combat.grant_weapon(self.world, p, "pistol")
        self.assertEqual(p.weapons, ["knife", "pistol", None])
        # drop the active knife (slot 0): active slot moves to the next occupied one
        self.world.handle_message(p.id, {"t": "drop", "slot": 0})
        self.assertEqual(p.weapons, [None, "pistol", None])
        self.assertEqual(p.slot, 1)
        self.assertTrue(any(pk.kind == "weapon" and pk.weapon == "knife" for pk in room.pickups))
        # drop the last weapon: no weapons left, empty slot 0 is active
        self.world.handle_message(p.id, {"t": "drop", "slot": 1})
        self.assertEqual(p.weapons, [None, None, None])
        self.assertEqual(p.slot, 0)
        self.assertTrue(any(pk.kind == "weapon" and pk.weapon == "pistol" for pk in room.pickups))
        # with no weapons at all LMB attacks with the hand
        e = spawn.spawn_enemy(self.world, room, "slime", p.x + 1.0, p.y, tier=0)
        e.hp = e.max_hp = 500
        p.aim = 0.0
        p.next_shot_time = 0.0
        self.world.handle_message(p.id, {"t": "in", "fire": True, "aim": 0})
        self.tick(1)
        self.assertIsNotNone(p.swing)
        self.assertEqual(p.swing["wid"], "unarmed")
        self.tick(3)
        self.assertLess(e.hp, 500)
        self.world.handle_message(p.id, {"t": "in", "fire": False})
        self.tick(10)
        # with a weapon present an empty active slot does not punch
        p.weapons = [None, "pistol", None]
        p.slot = 0
        p.swing = None
        p.next_shot_time = 0.0
        self.world.handle_message(p.id, {"t": "in", "fire": True, "aim": 0})
        self.tick(1)
        self.assertIsNone(p.swing)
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
        self.world.handle_message(p.id, {"t": "in", "fire": True, "aim": 0})
        self.tick(1)  # windup: no damage yet
        self.assertEqual(e.hp, hp0)
        self.tick(3)  # active window: hit lands
        self.assertLess(e.hp, hp0)
        self.assertEqual(p.energy, 0)
        self.world.handle_message(p.id, {"t": "in", "fire": False})
        self.tick(8)  # finish the first swing
        # enemy bullets in the hitbox are destroyed only during the active window
        b_front = combat.spawn_bullet(self.world, room, p.x + 0.8, p.y, 0, 0, radius=0.12,
                                      damage=5, friendly=False, color="#fff", ttl=5.0)
        b_back = combat.spawn_bullet(self.world, room, p.x - 1.0, p.y, 0, 0, radius=0.12,
                                     damage=5, friendly=False, color="#fff", ttl=5.0)
        self.assertIsNotNone(b_front)
        self.assertIsNotNone(b_back)
        p.next_shot_time = 0
        self.world.handle_message(p.id, {"t": "in", "fire": True, "aim": 0})
        self.tick(1)
        self.assertIn(b_front, room.bullets)  # still windup
        self.tick(3)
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

    def test_meteor_hits_biggest_cluster_and_super_damage_no_charge(self):
        p = self.world.join("Meteor", "mage")
        p2 = self.world.join("WhirlNoCharge", "knight")
        # whirlwind kills do not charge the super either
        p2.invuln_until = self.world.time + 1000.0
        room2 = self.force_room(self.world, p2, "E", "enemy")
        self.open_room(room2)
        room2.combat_started = False
        room2.wave_index = room2.waves_total
        room2.spawn_queue = 0
        room2.enemies.clear()
        for dx in (0.0, 0.5):
            e = spawn.spawn_enemy(self.world, room2, "slime", p2.x + 0.8 + dx, p2.y, tier=0)
            e.hp = 1
        p2.super_charge = 100
        self.world.handle_message(p2.id, {"t": "in", "super": True})
        self.tick(120)
        self.assertFalse(room2.enemies)
        self.assertEqual(p2.super_charge, 0)
        # meteor: one meteor on the densest cluster, super kills give no charge
        self.world.reset_floor()
        room = self.force_room(self.world, p, "E", "enemy")
        self.open_room(room)
        room.combat_started = False
        room.wave_index = room.waves_total
        room.spawn_queue = 0
        room.enemies.clear()
        cluster = []
        for dx, dy in ((0.0, 0.0), (0.7, 0.0), (0.3, 0.7)):
            e = spawn.spawn_enemy(self.world, room, "slime", 6.5 + dx, 4.5 + dy, tier=0)
            e.hp = e.max_hp = 500
            cluster.append(e)
        lone = spawn.spawn_enemy(self.world, room, "slime", 18.5, 10.5, tier=0)
        lone.hp = lone.max_hp = 500
        p.super_charge = 100
        self.world.handle_message(p.id, {"t": "in", "super": True})
        self.tick(2)
        self.assertEqual(p.super_charge, 0)
        for e in cluster:
            self.assertLess(e.hp, 500)
        self.assertEqual(lone.hp, 500)
        # killing enemies with the meteor does not recharge the super
        self.tick(20)
        for e in cluster:
            e.hp = 1
        p.super_charge = 100
        self.world.handle_message(p.id, {"t": "in", "super": True})
        self.tick(2)
        for e in cluster:
            self.assertNotIn(e, room.enemies)
        self.assertEqual(p.super_charge, 0)

    def test_player_death_revive_and_defeat(self):
        p1 = self.world.join("Down1", "knight")
        p2 = self.world.join("Down2", "mage")
        room = self.force_room(self.world, p1, "E", "enemy")
        room.enemies.clear()  # keep the test deterministic
        room.locked = False
        room.cleared = True
        room.spawned = True
        self.down_player(p1)
        self.assertTrue(p1.downed)
        self.assertEqual(self.world.phase, "playing")
        # p2 stands near p1 for revive_time
        p2.x, p2.y = p1.x + 0.5, p1.y
        self.tick(int(math.ceil(self.cfg["world"]["revive_time"] / self.dt)) + 2)
        self.assertFalse(p1.downed)
        self.assertGreater(p1.hp, 0)
        # both down -> defeat
        self.down_player(p1)
        self.down_player(p2)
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
        self.assertEqual(p2.energy, self.cfg["classes"]["mage"]["energy_cap"])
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
        self.assertEqual(p1.weapons, ["knife", None, None])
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
        self.assertEqual(p1.stats["bosses_killed"], 1)
        self.assertEqual(p2.stats["bosses_killed"], 1)
        self.assertTrue(any(pk.kind == "weapon" for pk in room.pickups))
        upgrade_ids = [pk.upgrade for pk in room.pickups if pk.kind == "upgrade"]
        self.assertEqual(len(upgrade_ids), int(self.cfg["upgrades"]["boss_drops"]))
        self.assertEqual(len(set(upgrade_ids)), len(upgrade_ids))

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
        self.down_player(p1)
        self.down_player(p2)
        self.tick(1)
        self.assertEqual(self.world.phase, "defeat")
        self.world.handle_message(p1.id, {"t": "admin", "cmd": "set_player", "id": p2.id, "hp": 30})
        self.assertEqual(self.world.phase, "playing")
        self.assertFalse(p2.downed)
        self.assertEqual(p2.hp, 30)

    def test_profile_persists_only_coins_and_energy(self):
        p = self.world.join("Persist", "ranger")
        room = self.force_room(self.world, p, "E", "enemy")
        self.clear_enemy_room(room, killer_id=p.id)
        self.assertGreater(p.stats["kills"], 0)
        p.coins = 77
        p.energy = 33
        self.world.remove(p.id)
        prof = ProfileStore(self.profile_path, 0, 50).get("Persist")
        self.assertEqual(prof["coins"], 77)
        self.assertEqual(prof["energy"], 33)
        self.assertNotIn("stats", prof)
        # new session: coins/energy loaded, session stats start fresh
        w2 = World(self.cfg, ProfileStore(self.profile_path, 0, 50))
        p_new = w2.join("Persist", "ranger")
        self.assertEqual(p_new.coins, 77)
        self.assertEqual(p_new.energy, 33)
        self.assertEqual(p_new.stats["kills"], 0)
        self.assertEqual(p_new.stats["rooms_cleared"], 0)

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

    # ------------------------------------------------------------------
    # Iteration 3: timed batches, scaling, energy, upgrades, bounds safety
    # ------------------------------------------------------------------
    def test_timed_batches_from_finite_pool(self):
        p = self.world.join("Batches", "knight")
        room = self.force_room(self.world, p, "E", "enemy", depth=4)
        self.open_room(room)
        self.assertGreaterEqual(room.waves_total, 2)
        self.assertGreaterEqual(len(room.enemies), 1)
        first_ids = {e.id for e in room.enemies}
        p.invuln_until = self.world.time + 1000.0
        interval = float(self.cfg["world"]["waves"]["interval"])
        # next batch arrives by timer even though the previous batch is alive
        self.tick(int(math.ceil(interval / self.dt)) + 2)
        self.assertEqual(room.wave_index, 2)
        # new batch spawned new enemies even though some of the first batch are still alive
        self.assertTrue(any(e.id not in first_ids for e in room.enemies))
        # the pool is finite: after clearing all batches the room stays clear
        self.clear_enemy_room(room, killer_id=p.id)
        self.assertTrue(room.cleared)
        self.tick(int(math.ceil(interval / self.dt)) + 5)
        self.assertTrue(room.cleared)
        self.assertEqual(len(room.enemies), 0)

    def test_room_alive_cap_and_difficulty_count(self):
        self.world.difficulty = int(self.cfg["scaling"]["difficulty_max"])
        p1 = self.world.join("Cap1", "knight")
        p2 = self.world.join("Cap2", "mage")
        p3 = self.world.join("Cap3", "ranger")
        room = self.force_room(self.world, p1, "E", "enemy", depth=10)
        self.open_room(room)
        cap = int(self.cfg["world"]["limits"]["max_room_alive"])
        self.assertEqual(len(room.enemies), cap)
        self.assertGreater(room.spawn_queue, 0)

    def test_player_and_difficulty_scaling(self):
        p1 = self.world.join("Scale1", "knight")
        room = self.force_room(self.world, p1, "E", "enemy")
        self.open_room(room)
        room.enemies.clear()
        room.combat_started = False
        e0 = spawn.spawn_enemy(self.world, room, "slime", 5.5, 7.5, tier=0)
        self.assertIsNotNone(e0)
        hp0, dmg0 = e0.hp, e0.damage
        # difficulty multiplies HP and damage
        self.world.difficulty = 3
        e1 = spawn.spawn_enemy(self.world, room, "slime", 5.5, 7.5, tier=0)
        self.assertAlmostEqual(e1.hp, hp0 * (1 + 0.20 * 3), places=4)
        self.assertAlmostEqual(e1.damage, dmg0 * (1 + 0.10 * 3), places=4)
        # extra player multiplies HP and damage
        self.world.join("Scale2", "mage")
        e2 = spawn.spawn_enemy(self.world, room, "slime", 5.5, 7.5, tier=0)
        self.assertAlmostEqual(e2.hp, e1.hp * (1 + 0.20), places=4)
        self.assertAlmostEqual(e2.damage, e1.damage * (1 + 0.10), places=4)
        # batch size grows with players and difficulty
        self.assertGreater(
            spawn.wave_size(self.cfg, 3, 2, 3),
            spawn.wave_size(self.cfg, 3, 1, 0),
        )

    def test_difficulty_admin_clamp_and_persist(self):
        p1 = self.world.join("DiffAdmin", "knight")
        p2 = self.world.join("DiffGuest", "mage")
        max_d = int(self.cfg["scaling"]["difficulty_max"])
        self.world.handle_message(p2.id, {"t": "admin", "cmd": "set_difficulty", "value": 3})
        self.assertEqual(self.world.difficulty, 0)
        self.world.handle_message(p1.id, {"t": "admin", "cmd": "set_difficulty", "value": 99})
        self.assertEqual(self.world.difficulty, max_d)
        self.world.handle_message(p1.id, {"t": "admin", "cmd": "set_difficulty", "value": -5})
        self.assertEqual(self.world.difficulty, 0)
        self.world.handle_message(p1.id, {"t": "admin", "cmd": "set_difficulty", "value": 2})
        self.assertEqual(self.world.state_for(p1.id)["difficulty"], 2)
        self.assertEqual(self.world.meta()["world"]["difficulty_max"], max_d)
        # persists across floor restart
        self.world.handle_message(p1.id, {"t": "admin", "cmd": "restart"})
        self.assertEqual(self.world.difficulty, 2)

    def test_single_hit_never_oneshots_full_player(self):
        p = self.world.join("Tank", "knight")
        pool = p.max_hp + p.max_armor
        frac = float(self.cfg["scaling"]["max_hit_fraction"])
        combat.damage_player(self.world, p, 10 ** 6)
        self.assertFalse(p.downed)
        self.assertGreater(p.hp, 0)
        lost = pool - (p.hp + p.armor)
        self.assertAlmostEqual(lost, pool * frac, places=4)
        # bosses respect the same cap
        self.world.phase = "playing"
        p.armor = p.max_armor
        p.hp = p.max_hp
        frac_cap = (p.max_hp + p.max_armor) * frac
        combat.damage_player(self.world, p, 10 ** 6)
        self.assertGreaterEqual(p.hp + p.armor, p.max_hp + p.max_armor - frac_cap - 1e-6)

    def test_energy_costs_and_drops(self):
        weapons = self.cfg["weapons"]
        self.assertEqual(weapons["pistol"]["energy_cost"], 1)
        self.assertEqual(weapons["smg"]["energy_cost"], 1)
        self.assertEqual(weapons["shotgun"]["energy_cost"], 2)
        self.assertEqual(weapons["sniper"]["energy_cost"], 3)
        self.assertEqual(weapons["staff"]["energy_cost"], 2)
        self.assertEqual(weapons["rocket"]["energy_cost"], 4)
        self.assertEqual(weapons["frost_staff"]["energy_cost"], 2)
        for enemy in self.cfg["enemies"].values():
            entry = enemy["loot"]["energy"]
            self.assertGreaterEqual(entry["min"], 1)
            self.assertLessEqual(entry["max"], 7)
        for boss in self.cfg["bosses"].values():
            entry = boss["loot"]["energy"]
            self.assertGreaterEqual(entry["min"], 30)
            self.assertLessEqual(entry["max"], 60)
        caps = {cid: c["energy_cap"] for cid, c in self.cfg["classes"].items()}
        self.assertEqual(len(set(caps.values())), len(caps))
        # class-dependent cap clamps saved profile energy on join
        for cls, cap in caps.items():
            prof = self.profiles.get(f"Capped{cls}")
            prof["energy"] = 10 ** 6
            p = self.world.join(f"Capped{cls}", cls)
            self.assertEqual(p.energy, cap)
            self.world.remove(p.id)
        p = self.world.join("Energetic", "ranger")
        room = self.world.floor.rooms[p.room_id]
        self.open_room(room)
        combat.grant_weapon(self.world, p, "sniper")
        p.slot = 1
        p.next_shot_time = 0.0
        p.energy = 2
        self.world.handle_message(p.id, {"t": "in", "fire": True, "aim": 0})
        self.tick(1)
        self.assertEqual(p.energy, 2)
        self.assertEqual(len(room.bullets), 0)
        p.energy = 3
        self.world.handle_message(p.id, {"t": "in", "fire": True, "aim": 0})
        self.tick(1)
        self.assertEqual(p.energy, 0)
        self.assertEqual(len(room.bullets), 1)
        self.world.handle_message(p.id, {"t": "in", "fire": False})
        # personal energy pickup is capped by the class limit
        p.energy = caps["ranger"]
        pk = Pickup(id=self.world.new_id(), room_id=room.id, kind="energy",
                    x=p.x, y=p.y, amount=50, owner=p.id, ttl=10.0)
        room.pickups.append(pk)
        self.tick(1)
        self.assertEqual(p.energy, caps["ranger"])

    def test_weapon_replacement_drops_old_weapon(self):
        p = self.world.join("Swapper", "knight")
        room = self.world.floor.rooms[p.room_id]
        combat.grant_weapon(self.world, p, "pistol")
        combat.grant_weapon(self.world, p, "smg")
        self.assertEqual(p.weapons, ["knife", "pistol", "smg"])
        p.slot = 1
        combat.grant_weapon(self.world, p, "sniper")
        self.assertEqual(p.weapons, ["knife", "sniper", "smg"])
        dropped = [pk for pk in room.pickups if pk.kind == "weapon"]
        self.assertEqual(len(dropped), 1)
        self.assertEqual(dropped[0].weapon, "pistol")
        # picking up a weapon with full slots swaps and drops the old one too
        pk = dropped[0]
        p.x, p.y = pk.x, pk.y
        self.world.handle_message(p.id, {"t": "in", "use": True})
        self.tick(1)
        self.assertEqual(p.weapons[1], "pistol")
        self.assertTrue(any(x.kind == "weapon" and x.weapon == "sniper" for x in room.pickups))

    def test_boss_summon_limits(self):
        p = self.world.join("SummonWatch", "knight")
        p.invuln_until = self.world.time + 1000.0
        room = self.force_room(self.world, p, "E", "boss")
        self.open_room(room)
        room.enemies.clear()
        room.locked = True
        room.combat_started = True
        room.cleared = False
        boss = spawn.spawn_enemy(self.world, room, "necromancer",
                                 room.w / 2 + 0.5, room.h / 2 + 0.5,
                                 is_boss=True, tier=0)
        self.assertIsNotNone(boss)
        summon = self.cfg["bosses"]["necromancer"]["summon"]
        max_minions = int(self.cfg["boss_common"]["max_minions"])
        self.assertEqual(max_minions, 5)
        # Repeated summons never exceed the 5-alive cap.
        for _ in range(8):
            boss.ai_aux.setdefault("cd", {})["summon"] = 0.0
            ai._boss_necromancer(self.world, room, boss, p, 0.05, self.cfg)
            minions = [e for e in room.enemies if not e.is_boss]
            self.assertLessEqual(len(minions), max_minions)
        self.assertEqual(len([e for e in room.enemies if not e.is_boss]), max_minions)
        # There is no total cap: clearing minions lets new batches keep spawning.
        spawned_total = 0
        for _ in range(6):
            for e in list(room.enemies):
                if not e.is_boss:
                    room.enemies.remove(e)
            before = len([e for e in room.enemies if not e.is_boss])
            boss.ai_aux["cd"]["summon"] = 0.0
            ai._boss_necromancer(self.world, room, boss, p, 0.05, self.cfg)
            after = len([e for e in room.enemies if not e.is_boss])
            self.assertEqual(after - before, int(summon["count"]))
            spawned_total += after - before
        self.assertEqual(spawned_total, 6 * int(summon["count"]))
        self.assertGreater(spawned_total, max_minions)

    def test_team_upgrades_apply_and_reset(self):
        p1 = self.world.join("UpKnight", "knight")
        p2 = self.world.join("UpMage", "mage")
        base1, base2 = p1.max_hp, p2.max_hp
        self.world.apply_team_upgrade("max_hp")
        self.assertEqual(self.world.team_upgrades["max_hp"], 1)
        self.assertAlmostEqual(p1.max_hp, base1 + 20)
        self.assertAlmostEqual(p2.max_hp, base2 + 20)
        self.assertGreater(p1.hp, base1)  # healed by the bonus amount
        # damage upgrade affects all player-dealt damage
        self.world.apply_team_upgrade("damage")
        room = self.force_room(self.world, p1, "E", "enemy")
        self.open_room(room)
        room.enemies.clear()
        room.combat_started = False
        e = spawn.spawn_enemy(self.world, room, "slime", p1.x + 2.0, p1.y, tier=0)
        hp0 = e.hp
        combat.damage_enemy(self.world, room, e, 10.0, killer_id=p1.id)
        self.assertAlmostEqual(hp0 - e.hp, 11.0, places=4)
        # energy upgrade lowers the shot cost (minimum 1)
        self.world.apply_team_upgrade("energy")
        combat.grant_weapon(self.world, p1, "shotgun")
        p1.weapons = ["knife", "shotgun", None]
        p1.slot = 1
        p1.energy = 1
        p1.next_shot_time = 0.0
        self.world.handle_message(p1.id, {"t": "in", "fire": True, "aim": 0})
        self.tick(1)
        self.assertEqual(p1.energy, 0)
        self.assertGreater(len(room.bullets), 0)
        self.world.handle_message(p1.id, {"t": "in", "fire": False})
        # stack cap
        max_stacks = int(self.cfg["upgrades"]["max_stacks"])
        for _ in range(max_stacks + 4):
            self.world.apply_team_upgrade("max_hp")
        self.assertEqual(self.world.team_upgrades["max_hp"], max_stacks)
        self.assertAlmostEqual(p1.max_hp, base1 + 20 * max_stacks)
        # a player joining later receives the current bonuses
        p3 = self.world.join("UpLate", "ranger")
        self.assertAlmostEqual(p3.max_hp, float(self.cfg["classes"]["ranger"]["hp"]) + 20 * max_stacks)
        # upgrade pickup via E works
        room3 = self.world.floor.rooms[p3.room_id]
        self.open_room(room3)
        pk = Pickup(id=self.world.new_id(), room_id=room3.id, kind="upgrade",
                    x=p3.x, y=p3.y, upgrade="damage", ttl=0.0)
        room3.pickups.append(pk)
        before = self.world.team_upgrades.get("damage", 0)
        self.world.handle_message(p3.id, {"t": "in", "use": True})
        self.tick(1)
        self.assertEqual(self.world.team_upgrades.get("damage", 0), before + 1)
        self.assertNotIn(pk, room3.pickups)
        # floor restart clears upgrades and restores class HP
        self.world.handle_message(p1.id, {"t": "admin", "cmd": "restart"})
        self.assertEqual(self.world.team_upgrades, {})
        self.assertAlmostEqual(p1.max_hp, float(self.cfg["classes"]["knight"]["hp"]))
        self.assertAlmostEqual(p2.max_hp, float(self.cfg["classes"]["mage"]["hp"]))

    def test_teleport_margin_and_out_of_bounds_rescue(self):
        p = self.world.join("SafePos", "knight")
        room = self.force_room(self.world, p, "E", "enemy")
        self.open_room(room)
        room.enemies.clear()
        room.combat_started = False
        half = 0.6
        margin = float(self.cfg["world"]["teleport_edge_margin"])
        for _ in range(30):
            x, y = room_utils.random_floor_pos(self.world.rng, room, half=half, margin=margin)
            self.assertTrue(room_utils.fits_circle_box(room, x, y, half + margin, room.locked))
        # periodic rescue moves a player that escaped the arena
        p.x, p.y = -2.0, room.h / 2
        self.world.clear_events()
        interval = float(self.cfg["world"]["bounds_check_interval"])
        self.tick(int(math.ceil(interval / self.dt)) + 2)
        player_half = float(self.cfg["world"]["player_radius"])
        self.assertTrue(room_utils.fits_circle_box(room, p.x, p.y, player_half, room.locked))
        self.assertTrue(any(ev.get("e") == "tp" for _, ev in self.world.events))
        # stuck in a wall (enemy) is moved back too
        e = spawn.spawn_enemy(self.world, room, "slime", room.w / 2 + 0.5, room.h / 2 + 0.5, tier=0)
        e.y, e.x = 0.2, 0.2  # hitbox overlaps outer wall
        self.world.clear_events()
        self.world._rescue_out_of_bounds()
        eh = e.radius * float(self.cfg["world"]["enemy_hitbox_factor"])
        self.assertTrue(room_utils.fits_circle_box(room, e.x, e.y, eh, room.locked))

    def test_room_has_at_most_one_boss_neighbor(self):
        # Stress the generator with a high boss probability.
        self.world.cfg["world"]["room_probs"] = {"enemy": 0.4, "safe": 0.1, "boss": 0.5}
        self.world.reset_floor()
        floor = self.world.floor
        cells = [(gx, gy) for gx in range(-12, 13) for gy in range(-12, 13)]
        specs = {cell: floor._room_spec(*cell) for cell in cells}
        boss_cells = [c for c, spec in specs.items() if spec["type"] == "boss"]
        self.assertGreater(len(boss_cells), 0)
        for gx, gy in cells:
            count = 0
            for d in floor._cell_door_dirs(gx, gy):
                dx, dy = room_utils.DELTA[d]
                nb = (gx + dx, gy + dy)
                spec = specs.get(nb) or floor._room_spec(*nb)
                if spec["type"] == "boss":
                    count += 1
            self.assertLessEqual(count, 1, f"room {gx},{gy} borders {count} boss rooms")
        # boss rooms are never adjacent to each other either
        for gx, gy in boss_cells:
            for d in floor._cell_door_dirs(gx, gy):
                dx, dy = room_utils.DELTA[d]
                nb = (gx + dx, gy + dy)
                spec = specs.get(nb) or floor._room_spec(*nb)
                self.assertNotEqual(spec["type"], "boss")

    def test_every_boss_has_summon_and_golem_spawns_minions(self):
        max_minions = int(self.cfg["boss_common"]["max_minions"])
        for bid, boss in self.cfg["bosses"].items():
            summon = boss.get("summon")
            self.assertIsInstance(summon, dict, f"{bid} has no summon")
            self.assertIn(summon["enemy"], self.cfg["enemies"])
            self.assertGreaterEqual(int(summon["count"]), 1)
            self.assertGreater(float(summon["cooldown"]), 0.0)
            self.assertNotIn("max_total", summon)
        p = self.world.join("GolemWatch", "knight")
        p.invuln_until = self.world.time + 1000.0
        room = self.force_room(self.world, p, "E", "boss")
        self.open_room(room)
        room.enemies.clear()
        room.locked = True
        room.combat_started = True
        room.cleared = False
        boss = spawn.spawn_enemy(self.world, room, "golem",
                                 room.w / 2 + 0.5, room.h / 2 + 0.5,
                                 is_boss=True, tier=0)
        self.assertIsNotNone(boss)
        summon = self.cfg["bosses"]["golem"]["summon"]
        for _ in range(4):
            boss.ai_aux.setdefault("cd", {})["summon"] = 0.0
            ai._boss_golem(self.world, room, boss, p, 0.05, self.cfg)
            minions = [e for e in room.enemies if not e.is_boss]
            self.assertLessEqual(len(minions), max_minions)
            self.assertTrue(all(e.kind == summon["enemy"] for e in minions))
        self.assertGreater(len([e for e in room.enemies if not e.is_boss]), 0)

    def test_boss_phases_ranged_attacks_and_hp(self):
        for bid, boss in self.cfg["bosses"].items():
            self.assertGreaterEqual(boss["hp"], 150, bid)
            self.assertLessEqual(boss["hp"], 320, f"{bid}: HP не должен быть губкой")
            self.assertIn("phase2_ring", boss, f"{bid}: нужна дальнобойная атака 2 фазы")
        self.assertIn("ring", self.cfg["bosses"]["slime_king"])
        self.assertIn("fan", self.cfg["bosses"]["necromancer"])
        self.assertIn("rock", self.cfg["bosses"]["golem"])
        p = self.world.join("PhaseWatch", "knight")
        p.invuln_until = self.world.time + 1000.0
        room = self.force_room(self.world, p, "E", "boss")
        self.open_room(room)
        room.enemies.clear()
        room.locked = True
        room.combat_started = True
        room.cleared = False
        for kind in self.cfg["bosses"]:
            room.enemies.clear()
            room.bullets.clear()
            boss = spawn.spawn_enemy(self.world, room, kind,
                                     room.w / 2 + 0.5, room.h / 2 + 0.5,
                                     is_boss=True, tier=0)
            self.assertIsNotNone(boss)
            # initialize cooldowns, then force phase-1 ranged attack
            boss.ai_aux["cd"] = {}
            entry = self.cfg["bosses"][kind]
            for key, val in entry.items():
                if isinstance(val, dict) and "cooldown" in val:
                    boss.ai_aux["cd"][key] = 999.0
            if kind == "golem":
                boss.ai_aux["cd"]["rock"] = 0.0
                ai._boss_golem(self.world, room, boss, p, 0.05, self.cfg)
            elif kind == "slime_king":
                boss.ai_aux["cd"]["ring"] = 0.0
                ai._boss_slime_king(self.world, room, boss, p, 0.05, self.cfg)
            else:
                boss.ai_aux["cd"]["fan"] = 0.0
                ai._boss_necromancer(self.world, room, boss, p, 0.05, self.cfg)
            self.assertGreater(len(room.bullets), 0, f"{kind}: нет дальнобойной атаки в 1 фазе")
            # drop to half HP -> phase 2 and radial burst
            boss.hp = boss.max_hp * 0.5
            room.bullets.clear()
            boss.ai_aux["cd"]["phase2_ring"] = 0.0
            if kind == "golem":
                ai._boss_golem(self.world, room, boss, p, 0.02, self.cfg)
            elif kind == "slime_king":
                ai._boss_slime_king(self.world, room, boss, p, 0.02, self.cfg)
            else:
                ai._boss_necromancer(self.world, room, boss, p, 0.02, self.cfg)
            self.assertEqual(boss.phase, 2, f"{kind}: не перешёл во 2 фазу")
            self.assertGreaterEqual(len(room.bullets), int(entry["phase2_ring"]["count"]),
                                    f"{kind}: нет кольца 2 фазы")

    def _find_block_with_floor_neighbor(self, room, ch):
        for ty in range(1, room.h - 1):
            for tx in range(1, room.w - 1):
                if room.rows[ty][tx] != ch:
                    continue
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = tx + dx, ty + dy
                    if 0 <= nx < room.w and 0 <= ny < room.h and room.rows[ny][nx] == "0":
                        return tx, ty, nx, ny
        return None

    def test_waves_capped_at_three_and_more_room_enemies(self):
        self.assertEqual(int(self.cfg["world"]["waves"]["max_waves"]), 3)
        self.assertEqual(spawn.wave_count(self.cfg, 100), 3)
        self.assertGreaterEqual(int(self.cfg["world"]["limits"]["max_room_alive"]), 18)
        p = self.world.join("WaveCap", "knight")
        room = self.force_room(self.world, p, "E", "enemy", depth=50)
        self.open_room(room)
        self.assertEqual(room.waves_total, 3)
        self.assertGreaterEqual(len(room.enemies), int(self.cfg["world"]["waves"]["base_enemies"]))
        p.invuln_until = self.world.time + 1000.0
        self.clear_enemy_room(room, killer_id=p.id)
        self.assertTrue(room.cleared)
        interval = float(self.cfg["world"]["waves"]["interval"])
        self.tick(int(math.ceil(interval / self.dt)) * 2 + 5)
        self.assertEqual(len(room.enemies), 0)
        self.assertTrue(room.cleared)

    def test_chest_damage_modifier_stacking_personal_and_reset(self):
        from unittest import mock
        from server.entities import RoomObject
        dm = self.cfg["damage_mods"]
        self.assertAlmostEqual(float(dm["chest_chance"]), 0.20)
        self.assertEqual(int(dm["bonus"]), 2)
        p1 = self.world.join("ModOne", "knight")
        p2 = self.world.join("ModTwo", "ranger")
        room = self.force_room(self.world, p1, "E", "safe", subtype="object")
        self.open_room(room)
        p2.room_id = room.id
        p2.x, p2.y = p1.x + 1.0, p1.y
        self.cfg["damage_mods"]["chest_chance"] = 1.0
        for i in range(2):
            room.objects.append(RoomObject(
                id=self.world.new_id(), room_id=room.id, kind="chest", x=p1.x, y=p1.y,
            ))
            with mock.patch.object(self.world.rng, "random", return_value=0.0):
                self.world.handle_message(p1.id, {"t": "in", "use": True})
                self.tick(1)
            # chest keeps its normal weapon/item reward AND drops a second modifier
            self.assertTrue(any(pk.kind in ("weapon", "item") for pk in room.pickups))
            mods = [pk for pk in room.pickups if pk.kind == "damage"]
            self.assertEqual(len(mods), 1)
            self.assertEqual(mods[0].amount, 2)
            keep = mods[0]
            room.pickups = [pk for pk in room.pickups if pk is keep]
            p1.x, p1.y = keep.x, keep.y
            self.world.handle_message(p1.id, {"t": "in", "use": True})
            self.tick(1)
            self.assertEqual(p1.damage_mods, i + 1)
            self.assertEqual(p2.damage_mods, 0)
        # personal weapon damage: p1 12 + 2*2 = 16, p2 stays 12
        room.objects.clear()
        room.enemies.clear()
        room.bullets.clear()
        self.world.phase = "playing"
        p1.weapons = ["pistol", None, None]
        p1.slot = 0
        p1.aim = 0.0
        p1.next_shot_time = 0.0
        p1.energy = 100
        p2.weapons = ["pistol", None, None]
        p2.slot = 0
        p2.aim = 0.0
        p2.next_shot_time = 0.0
        p2.energy = 100
        combat.try_fire(self.world, p1)
        b1 = [b for b in room.bullets if b.owner == p1.id][-1]
        self.assertAlmostEqual(b1.damage, 12 + 2 * 2)
        combat.try_fire(self.world, p2)
        b2 = [b for b in room.bullets if b.owner == p2.id][-1]
        self.assertAlmostEqual(b2.damage, 12)
        you = self.world.state_for(p1.id)["you"]
        self.assertEqual(you["dmg_mods"], 2)
        self.assertAlmostEqual(you["dmg_bonus"], 4)
        self.world.reset_floor()
        self.assertEqual(p1.damage_mods, 0)
        self.assertEqual(p2.damage_mods, 0)

    def test_arena_blocks_generation_and_projectile_destruction(self):
        p = self.world.join("Blocks", "knight")
        room = self.force_room(self.world, p, "E", "boss")
        chars = {ch for row in room.rows for ch in row}
        self.assertIn("2", chars)
        self.assertIn("3", chars)
        hp = float(self.cfg["world"]["arena_blocks"]["destructible_hp"])
        self.assertGreater(len(room.block_hp), 0)
        self.assertTrue(all(v == hp for v in room.block_hp.values()))
        room.enemies.clear()
        room.bullets.clear()
        spot = self._find_block_with_floor_neighbor(room, "2")
        self.assertIsNotNone(spot)
        tx, ty, nx, ny = spot
        self.assertTrue(room_utils.is_solid(room, tx, ty))
        key = f"{tx},{ty}"
        dx, dy = tx - nx, ty - ny
        # partial projectile damage keeps the block and emits block_hit
        combat.spawn_bullet(self.world, room, nx + 0.5, ny + 0.5, dx * 20.0, dy * 20.0,
                            radius=0.1, damage=hp - 5, friendly=True, color="#fff", ttl=1.0)
        self.world.clear_events()
        for _ in range(4):
            combat.update_bullets(self.world, room, 0.05)
        self.assertEqual(room.rows[ty][tx], "2")
        self.assertAlmostEqual(room.block_hp[key], 5.0)
        self.assertTrue(any(ev.get("e") == "block_hit" for _, ev in self.world.events))
        self.assertFalse(any(ev.get("e") == "block_break" for _, ev in self.world.events))
        # next projectile breaks it; tile becomes passable floor
        combat.spawn_bullet(self.world, room, nx + 0.5, ny + 0.5, dx * 20.0, dy * 20.0,
                            radius=0.1, damage=5.0, friendly=True, color="#fff", ttl=1.0)
        self.world.clear_events()
        for _ in range(4):
            combat.update_bullets(self.world, room, 0.05)
        self.assertEqual(room.rows[ty][tx], "0")
        self.assertNotIn(key, room.block_hp)
        self.assertFalse(room_utils.is_solid(room, tx, ty))
        self.assertTrue(any(ev.get("e") == "block_break" for _, ev in self.world.events))
        # indestructible block '3' stops projectiles and never breaks
        spot3 = self._find_block_with_floor_neighbor(room, "3")
        self.assertIsNotNone(spot3)
        tx3, ty3, nx3, ny3 = spot3
        dx3, dy3 = tx3 - nx3, ty3 - ny3
        combat.spawn_bullet(self.world, room, nx3 + 0.5, ny3 + 0.5, dx3 * 20.0, dy3 * 20.0,
                            radius=0.1, damage=9999.0, friendly=True, color="#fff", ttl=1.0)
        self.world.clear_events()
        for _ in range(4):
            combat.update_bullets(self.world, room, 0.05)
        self.assertEqual(room.rows[ty3][tx3], "3")
        self.assertFalse(any(ev.get("e") == "block_break" for _, ev in self.world.events))

    def test_arena_blocks_melee_indestructible_and_snapshot(self):
        p = self.world.join("Breaker", "knight")
        room = self.force_room(self.world, p, "E", "boss")
        room.enemies.clear()
        room.bullets.clear()
        p.invuln_until = self.world.time + 1000.0
        hp = float(self.cfg["world"]["arena_blocks"]["destructible_hp"])
        # sword (30 dmg) one-shots a destructible block
        spot = self._find_block_with_floor_neighbor(room, "2")
        self.assertIsNotNone(spot)
        tx, ty, nx, ny = spot
        p.x, p.y = nx + 0.5, ny + 0.5
        p.aim = math.atan2(ty + 0.5 - p.y, tx + 0.5 - p.x)
        p.weapons = ["sword", None, None]
        p.slot = 0
        p.energy = 100
        p.next_shot_time = 0.0
        p.swing = None
        combat.try_fire(self.world, p)
        sw = p.swing
        self.assertIsNotNone(sw)
        self.world.time = sw["active_at"] + 0.01
        combat.tick_swings(self.world, p)
        self.assertEqual(room.rows[ty][tx], "0")
        self.assertFalse(room_utils.is_solid(room, tx, ty))
        # melee cannot break an indestructible block
        spot3 = self._find_block_with_floor_neighbor(room, "3")
        self.assertIsNotNone(spot3)
        tx3, ty3, nx3, ny3 = spot3
        p.x, p.y = nx3 + 0.5, ny3 + 0.5
        p.aim = math.atan2(ty3 + 0.5 - p.y, tx3 + 0.5 - p.x)
        p.next_shot_time = 0.0
        p.swing = None
        combat.try_fire(self.world, p)
        sw = p.swing
        self.assertIsNotNone(sw)
        self.world.time = sw["active_at"] + 0.01
        combat.tick_swings(self.world, p)
        self.assertEqual(room.rows[ty3][tx3], "3")
        # partial block damage + snapshot/restore persists rows and block HP
        spot2 = self._find_block_with_floor_neighbor(room, "2")
        self.assertIsNotNone(spot2)
        tx2, ty2, _, _ = spot2
        key2 = f"{tx2},{ty2}"
        combat.damage_block(self.world, room, tx2, ty2, 7.0)
        self.assertAlmostEqual(room.block_hp[key2], hp - 7.0)
        state = self.world.floor._snapshot_room_state(room)
        self.assertEqual(state["rows"][ty][tx], "0")
        room.rows[ty] = room.rows[ty][:tx] + "2" + room.rows[ty][tx + 1:]
        room.block_hp.clear()
        self.world.floor._restore_room_state(room, state)
        self.assertEqual(room.rows[ty][tx], "0")
        self.assertEqual(room.rows[ty3][tx3], "3")
        self.assertAlmostEqual(room.block_hp[key2], hp - 7.0)

    def test_config_requires_boss_summon_and_valid_unarmed(self):
        cfg = json.loads(json.dumps(self.cfg))
        del cfg["bosses"]["golem"]["summon"]
        path = os.path.join(self.tmp.name, "bad_config.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, ensure_ascii=False)
        with self.assertRaises(ConfigError):
            load_config(path)
        cfg = json.loads(json.dumps(self.cfg))
        cfg["unarmed"]["energy_cost"] = 1
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, ensure_ascii=False)
        with self.assertRaises(ConfigError):
            load_config(path)

    def test_profile_file_ignores_legacy_stats(self):
        with open(self.profile_path, "w", encoding="utf-8") as fh:
            json.dump({"Old": {"coins": 5, "energy": 7,
                               "stats": {"kills": 100, "deaths": 4}}}, fh)
        store = ProfileStore(self.profile_path, 0, 50)
        prof = store.get("Old")
        self.assertEqual(prof["coins"], 5)
        self.assertEqual(prof["energy"], 7)
        self.assertNotIn("stats", prof)
        store.mark_dirty("Old")
        store.save()
        with open(self.profile_path, "r", encoding="utf-8") as fh:
            saved = json.load(fh)
        self.assertEqual(set(saved["Old"]), {"coins", "energy"})


if __name__ == "__main__":
    unittest.main()

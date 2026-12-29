"""Data structures used by the game world (players, enemies, rooms, etc.)."""
from __future__ import annotations

from dataclasses import dataclass, field

WEAPON_SLOTS = 3

SESSION_STATS_DEFAULTS = {
    "kills": 0,
    "deaths": 0,
    "rooms_cleared": 0,
    "bosses_killed": 0,
    "best_depth": 0,
    "play_seconds": 0.0,
}


def new_stats() -> dict:
    """Fresh per-session statistics (not persisted between sessions)."""
    return dict(SESSION_STATS_DEFAULTS)


@dataclass
class Player:
    id: int
    name: str
    cls: str
    room_id: str
    x: float
    y: float
    max_hp: float
    max_armor: float
    speed: float
    hp: float = 0.0
    armor: float = 0.0
    aim: float = 0.0
    downed: bool = False

    # --- profile / resources ---
    coins: int = 0
    energy: int = 0
    profile: dict = field(default_factory=dict)  # reference to persistent profile dict

    # --- input (latest received) ---
    in_mx: float = 0.0
    in_my: float = 0.0
    in_aim: float = 0.0
    in_fire: bool = False
    in_ability: bool = False
    in_super: bool = False
    in_use: bool = False
    in_item: bool = False
    # latched button presses (consumed on the next tick)
    press_ability: bool = False
    press_super: bool = False
    press_use: bool = False
    press_item: bool = False
    press_slot: int = -1  # direct slot selection (0..2), -1 = none
    press_cycle: int = 0  # weapon wheel steps (+1 next, -1 prev)

    # --- combat / inventory ---
    weapons: list[str | None] = field(default_factory=lambda: [None] * WEAPON_SLOTS)
    slot: int = 0
    item: str | None = None
    super_charge: float = 0.0
    ability_cd: float = 0.0
    invuln_until: float = -1.0
    last_damage_time: float = -1e9
    next_shot_time: float = 0.0
    dash_until: float = 0.0
    dash_vx: float = 0.0
    dash_vy: float = 0.0
    super_kind: str | None = None
    super_until: float = 0.0
    super_next: float = 0.0
    super_data: dict = field(default_factory=dict)
    speed_buff_until: float = 0.0
    speed_buff_mult: float = 1.0
    damage_mods: int = 0  # personal weapon-damage modifier stacks from chests
    swing: dict | None = None  # active melee swing (windup/active phases)

    # --- misc ---
    stats: dict = field(default_factory=new_stats)  # session-only statistics
    revive_progress: float = 0.0
    joined_seq: int = 0
    last_seq: int = 0

    def alive(self) -> bool:
        return not self.downed


@dataclass
class Enemy:
    id: int
    kind: str
    name: str
    room_id: str
    x: float
    y: float
    hp: float
    max_hp: float
    radius: float
    speed: float
    damage: float
    color: str
    behavior: str
    tier: int = 0
    dmg_scale: float = 1.0
    is_boss: bool = False
    is_mini: bool = False
    wave: int = 0

    # AI runtime state
    ai_state: int = 0
    ai_timer: float = 0.0
    ai_cd: float = 0.0
    ai_aux: dict = field(default_factory=dict)
    slow_factor: float = 1.0
    slow_until: float = -1.0
    touch_cd: float = 0.0
    phase: int = 1


@dataclass
class Bullet:
    id: int
    room_id: str
    x: float
    y: float
    vx: float
    vy: float
    radius: float
    damage: float
    friendly: bool
    color: str
    ttl: float
    owner: int = 0
    pierce: int = 0
    homing: float = 0.0
    slow_factor: float = 0.0
    slow_duration: float = 0.0
    kind: str = "bullet"  # bullet | rocket
    aoe_radius: float = 0.0
    aoe_damage: float = 0.0
    hit_ids: set = field(default_factory=set)


@dataclass
class Pickup:
    id: int
    room_id: str
    kind: str  # coin | energy | weapon | item | upgrade | damage
    x: float
    y: float
    amount: int = 0
    weapon: str | None = None
    item: str | None = None
    upgrade: str | None = None
    owner: int | None = None
    ttl: float = 30.0


@dataclass
class RoomObject:
    id: int
    room_id: str
    kind: str  # chest | altar | fountain | shop_offer
    x: float
    y: float
    price: int = 0
    weapon: str | None = None
    item: str | None = None
    state: int = 0  # 0 - available, 1 - used/sold/opened


@dataclass
class Room:
    id: str
    gx: int
    gy: int
    depth: int
    type: str  # start | enemy | safe | boss
    w: int
    h: int
    subtype: str | None = None
    doors: dict[str, str | None] = field(default_factory=dict)
    rows: list[str] = field(default_factory=list)
    visited: bool = False
    cleared: bool = False
    locked: bool = False
    spawned: bool = False
    enemies: list[Enemy] = field(default_factory=list)
    bullets: list[Bullet] = field(default_factory=list)
    pickups: list[Pickup] = field(default_factory=list)
    objects: list[RoomObject] = field(default_factory=list)
    waves_total: int = 0
    wave_index: int = 0
    wave_pending: float = 0.0
    spawn_queue: int = 0  # enemies from triggered batches not yet spawned
    combat_started: bool = False
    boss_id: int | None = None
    block_hp: dict[str, float] = field(default_factory=dict)  # "tx,ty" -> hp (destructible)

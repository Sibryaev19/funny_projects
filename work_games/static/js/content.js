// Client-side cache of /api/meta and helpers.
let META = null;

export function setMeta(meta) { META = meta; }
export function getMeta() { return META; }

export function clsInfo(key) {
  return (META && META.classes && META.classes[key]) || null;
}
export function weaponInfo(id) {
  if (!id || !META) return null;
  return (META.weapons && META.weapons[id]) || null;
}
export function unarmedInfo() {
  return (META && META.unarmed) || null;
}
export function itemInfo(id) {
  if (!id || !META) return null;
  return (META.items && META.items[id]) || null;
}
export function upgradeInfo(id) {
  if (!id || !META || !META.upgrades) return null;
  const entry = META.upgrades[id];
  return entry && typeof entry === 'object' ? entry : null;
}
export function damageModsInfo() {
  return (META && META.damage_mods) || null;
}
export function upgradeMaxStacks() {
  return Number((META && META.upgrades && META.upgrades.max_stacks) || 0);
}
export function difficultyMax() {
  return Number((META && META.world && META.world.difficulty_max) || 5);
}
export function enemyInfo(kind) {
  if (!kind || !META) return null;
  return (META.enemies && META.enemies[kind]) || (META.bosses && META.bosses[kind]) || null;
}
export function isBossKind(kind) {
  return !!(META && META.bosses && META.bosses[kind]);
}
export function enemyBaseColor(kind) {
  const info = enemyInfo(kind);
  return info ? info.color : '#d0d6e2';
}
export function enemyColor(kind, tier) {
  const colors = (META && META.elite_colors) || [];
  if (tier > 0 && colors.length) return colors[(tier - 1) % colors.length];
  return enemyBaseColor(kind);
}
export function tileSize() { return (META && META.world && META.world.tile_size) || 48; }
export function playerRadius() { return (META && META.world && META.world.player_radius) || 0.36; }
export function pickupRange() { return (META && META.world && META.world.pickup_range) || 1.3; }
export function roomDims() {
  const w = (META && META.world) || {};
  return { w: w.room_width || 24, h: w.room_height || 14 };
}
export function abilityOf(clsKey) {
  const c = clsInfo(clsKey);
  if (!c || !META) return null;
  return (META.abilities && META.abilities[c.ability]) || null;
}
export function superOf(clsKey) {
  const c = clsInfo(clsKey);
  if (!c || !META) return null;
  return (META.supers && META.supers[c.super]) || null;
}
export function superMax() { return (META && META.super && META.super.max) || 100; }
export function speedBuffMult() {
  const it = (META && META.items && META.items.energy_drink) || null;
  return it && it.mult ? it.mult : 1.5;
}

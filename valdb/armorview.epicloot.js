// ---------- Epic Loot: character gear, profiles and the hit-by-hit fight ----------
// Put into armorview.template.html at build time (valdb.armorview.page). DATA.el comes from valdb.eldefense.
//
// A creature hit goes through these steps in game order. Armor is not linear, so what comes before it and
// what comes after it are never merged:
//   Epic Loot  1 physical turned into an element  2 avoid  3 % resistance (specific + group, capped)  4 night
//   game       6 difficulty (each step so far only multiplies, so its place among them does not matter)
//              7 eitr barrier, before armor  9 gear and effect modifiers  10 armor
//   Epic Loot  11 eitr shield, 12 coins, after armor
// Barrier, shield and coins measure the hit without spirit, but shrink every damage type alike.
//
// Profile file, version 2 (one object, or a list of them):
//   { format: 'valbalance-profile', version: 2, name,
//     set: set name or null, individual: false, slots: { utility: how many, trinket: how many },
//     pieces: { helmet|chest|legs|cape|utility1..6|trinket|trinket2|trinket3: { item: prefab, quality } },
//     food: { biome, serpent, state: 'full'|'refresh', items: [prefab] }, rarity: 'Epic' or null (= the biome's),
//     gear: { the piece slots above|shield|weapon: { rarity, kind (shield: shield|tower; weapon:
//             onehand|twohand|bow|staff|bloodstaff), effects: [{ type: Epic Loot effect, value }], shard: color or null } },
//     potions: [prefab], powers: [GP_ status effect], elSet: { id, pieces } or null, extra: { Epic Loot effect: value, 'ModifyArmor.helmet': value },
//     conditions: { night, eitr (% usable), coins, slow (% from weapon and shield), resting, bloodMagic, damage, rate,
//             eitrPotion (its eitr goes to the shields) } }
// Files from before forsaken powers have no powers: none on. Version 1 had no slots, no potions and one gear.utility, which loads as utility1.
// Values use Epic Loot's own units (percent as whole numbers). Anything a later import cannot place in gear
// (a second shardstone, say) can go in extra.
const ELD = DATA.el || { rarities: [], counts: {}, fx: {}, shards: {}, one: {}, sets: {}, biome_rarity: {}, slow_ref: 0.4 };
const gearSlots = count => [...BODY, ...slotKeys(count), 'shield', 'weapon'];
const GEAR = gearSlots(SLOT_MAX);
const GEAR_LABEL = { ...SLOT_LABEL, shield: 'Shield', weapon: 'Weapon' };
const KINDS = { shield: { shield: 'Shield', tower: 'Tower shield' },
  weapon: { onehand: 'One-handed', twohand: 'Two-handed', bow: 'Bow', staff: 'Elemental staff', bloodstaff: 'Blood staff' } };
const PROFILE_FORMAT = 'valbalance-profile', PROFILE_VERSION = 2;
const RESIST_TARGET = 0.30;    // design target only: drawn as a marker, never a clamp
const HIT_LIMIT = 999;
// Player.prefab: m_eiterRegen 2 (the code default of 5 is overridden there), m_eitrRegenDelay 1.
const EITR_REGEN = 2, EITR_DELAY = 1;
const LOW_HEALTH = 0.3;        // ModifyWithLowHealth.LowHealthDefaultThreshold
const COND = { night: false, eitr: 100, coins: 0, slow: 0, resting: false, bloodMagic: 0, damage: 100, rate: 1, eitrPotion: false };
const clamp01 = v => Math.max(0, Math.min(1, v));
const num = (v, lo, hi, d) => Number.isFinite(+v) && v !== '' && v !== null ? Math.max(lo, Math.min(hi, +v)) : d;
const fxName = t => ELD.fx[t]?.n || t;
const fxNum = v => +(+v).toFixed(2);
const kindOf = (slot, g) => KINDS[slot] ? (Object.hasOwn(KINDS[slot], g?.kind) ? g.kind : Object.keys(KINDS[slot])[0]) : SLOT_KIND[slot] || slot;
const twoHanded = gear => !!gear.weapon && kindOf('weapon', gear.weapon) !== 'onehand';

// ---- what the gear adds up to ----
// { sum: effect totals, piece: ModifyArmor % per body slot, setArmor, free: slots without speed penalty, low, cond }
function elBuild({ gear = {}, elSet = null, extra = {}, cond = COND, rarity } = {}) {
  const sum = {}, piece = {}, free = {}, from = {};
  let setArmor = 0;
  const add = (t, v, src) => { if (v) { sum[t] = (sum[t] || 0) + v; (from[t] ??= []).push(src); } };
  for (const slot of GEAR) {
    const g = gear[slot];
    if (!g || (slot === 'shield' && twoHanded(gear))) continue;
    for (const { type, value } of g.effects) {
      if (type === 'ModifyArmor' && BODY.includes(slot)) piece[slot] = (piece[slot] || 0) + value;
      else if (type === 'RemoveSpeedPenalty') { free[slot] = true; add(type, 1, slot); }
      else add(type, value, slot);
    }
    const s = shardOf(slot, g);
    if (s) add(s[0], s[1], slot);
  }
  const set = elSet && ELD.sets[elSet.id];
  if (set) for (const [count, type, values] of set.b) if (elSet.pieces >= count) {
    const v = values[rarity] ?? Object.values(values)[0];
    if (type === 'ModifyArmor') setArmor += v; else add(type, v, 'set');
  }
  for (const [k, v] of Object.entries(extra)) {
    if (k.startsWith('ModifyArmor.')) piece[k.slice(12)] = (piece[k.slice(12)] || 0) + v;
    else add(k, v, 'extra');
  }
  return { sum, piece, setArmor, free, from, cond,
    low: ['ModifyArmorLowHealth', 'AvoidDamageTakenLowHealth', 'ModifyEitrRegenLowHealth', 'ModifyMovementSpeedLowHealth'].some(t => sum[t]) };
}
const NO_EL = elBuild();
let EL = NO_EL;
function withEl(build, fn) { const keep = EL; EL = build; try { return fn(); } finally { EL = keep; } }
const el = k => EL.sum[k] || 0;
const cfg = (t, k, d) => ELD.fx[t]?.cfg?.[k] ?? d;
// [effect, value] of the shardstone in a piece, at the piece's rarity.
function shardOf(slot, g) {
  const s = g?.shard && ELD.shards[g.shard]?.[kindOf(slot, g)], v = s?.[1][g.rarity];
  return v == null ? null : [s[0], v];
}

const RESIST_EFFECT = { blunt: 'AddBluntResistancePercentage', slash: 'AddSlashingResistancePercentage',
  pierce: 'AddPiercingResistancePercentage', fire: 'AddFireResistancePercentage', frost: 'AddFrostResistancePercentage',
  lightning: 'AddLightningResistancePercentage', poison: 'AddPoisonResistancePercentage', spirit: 'AddSpiritResistancePercentage' };
const PDR = 'AddPhysicalResistancePercentage', EDR = 'AddElementalResistancePercentage';
const PHYSICAL = new Set(['blunt', 'slash', 'pierce']);
// ModifyResistance: specific + group, clamped to the specific effect's MaxResistance (else the group's).
const elUncapped = t => (el(RESIST_EFFECT[t]) + el(PHYSICAL.has(t) ? PDR : EDR)) / 100;
const elCap = t => DATA.el_caps[RESIST_EFFECT[t]] ?? DATA.el_caps[PHYSICAL.has(t) ? PDR : EDR] ?? 1;
const elResist = t => Math.max(0, Math.min(elUncapped(t), elCap(t)));

// Player.GetTotalFoodValue and Epic Loot's patches on it, in the order the s9 EpicLoot.dll applies them:
// BulkUp, flat health, BloodDrinker, stamina from eitr, DartingThoughts, then (Priority.Last) percent of the
// pool, health to eitr, and the eitr multipliers.
function pools(list) {
  const f = DATA.food_states[state.foodState];
  const sum = key => list.reduce((s, k) => s + DATA.foods[k][key], 0) * f;
  let hp = 25 + sum('h'), st = 50 + sum('s'), ei = sum('e');
  hp *= 1 + clamp01(el('BulkUp') / 100);
  hp += el('IncreaseHealth'); st += el('IncreaseStamina'); ei += el('IncreaseEitr');
  if (el('BloodDrinker') > 0) {
    const share = clamp01(el('BloodDrinker') * cfg('BloodDrinker', 'MaxHealthPercentPerValue', 2.5) / 100);
    if (share > 0) hp = Math.max(1, hp - Math.max(hp * share, cfg('BloodDrinker', 'MinHealthReduction', 10)));
  }
  if (el('DartingThoughts')) ei = Math.max(0, ei * (1 - el('DartingThoughts') / 100 * 0.5));
  hp *= 1 + el('PercentHealth') / 100;
  st *= 1 + el('PercentStamina') / 100;
  const moved = Math.max(0, Math.min(hp * Math.min(0.9, el('ConvertHealthToEitr') / 100), hp - 1));
  hp -= moved; ei += moved;
  ei *= 1 + el('PercentEitr') / 100;
  if (ei > 0) {
    ei *= 1 + Math.max(0, el('DeepWell')) / 100;
    ei += hp * el('HeartyEitr') / 100;
    ei += st * el('EnergeticEitr') / 100;
  }
  return { hp, st, ei };
}
function foodHealth(list) { return pools(list).hp; }

// ---- defense ----
// SE_Stats regen multipliers: above 1 they add, below 1 they multiply.
const regenOf = (effects, key) => [...effects.keys()].reduce((m, k) => {
  const r = DATA.effects[k].o[key]?.regenMultiplier;
  return r == null ? m : r > 1 ? m + r - 1 : m * r;
}, 1);
function eitrRegen(equipped, effects, low) {
  let m = regenOf(effects, 'eitr') + (el('ModifyEitrRegen') + (low ? el('ModifyEitrRegenLowHealth') : 0) + el('DartingThoughts')) / 100;
  if (el('DeepWell')) m -= Math.min(cfg('DeepWell', 'EitrRegenReduction', 30) / 100, Math.max(m, 0));
  return Math.max(0, m + equipped.reduce((s, e) => s + (DATA.pieces[e.prefab]?.er || 0), 0));
}
// PenaltyScaling.MovementPenalty: how much slower than the base jog the gear makes you, 0 to 1.
function slowdown(equipped, effects, low) {
  let speed = 1 - EL.cond.slow / 100 + (el('ModifyMovementSpeed') + (low ? el('ModifyMovementSpeedLowHealth') : 0)) / 100;
  for (const e of equipped) { const mv = DATA.pieces[e.prefab]?.mv || 0; speed += EL.free[e.key || e.slot] ? Math.max(0, mv) : mv; }
  const base = speed;
  for (const k of effects.keys()) speed += base * (DATA.effects[k].o.movement?.speed || 0);
  return clamp01(1 - Math.max(0, speed));
}
// equipped: [{slot, prefab, q}]; Player.GetBodyArmor / ApplyArmorDamageMods use body slots only, chest, legs, helmet, cape.
function defenseAt(equipped, low) {
  const mods = Object.fromEntries(TYPES.map(t => [t, 'Normal'])), effects = activeEffects(equipped);
  let every = 1, armor = 0;
  if (el('DayArmor') && !EL.cond.night) every *= 1 + el('DayArmor') / 100;
  if (el('ArmorFromMovementPenalty')) every *= 1 + el('ArmorFromMovementPenalty') / 100 * clamp01(slowdown(equipped, effects, low) / ELD.slow_ref);
  if (el('ReduceArmorIncreaseDamage') > 0) every *= Math.max(0, 1 - el('ReduceArmorIncreaseDamage') / 100);
  const all = EL.setArmor + (low ? el('ModifyArmorLowHealth') : 0);
  for (const slot of ['chest', 'legs', 'helmet', 'cape']) {
    const e = equipped.find(x => x.slot === slot);
    if (!e) continue;
    armor += pieceArmor(e.prefab, e.q) * (1 + ((EL.piece[slot] || 0) + all) / 100) * every;
    applyMods(mods, DATA.pieces[e.prefab]?.r);
  }
  for (const k of effects.keys()) {
    const se = DATA.effects[k];
    armor += se.aa || 0;
    if (se.am) armor *= 1 + se.am;
    applyMods(mods, se.r);
  }
  const weak = [['VeryWeakToFire', 'VeryWeak'], ['WeakToFire', 'Weak'], ['SlightlyWeakToFire', 'SlightlyWeak']].find(([t]) => el(t));
  if (weak) applyMods(mods, [['fire', weak[1]]]);
  return { armor, mods, effects, avoid: Math.min(0.99, Math.max(0, el('AvoidDamageTaken') + (low ? el('AvoidDamageTakenLowHealth') : 0)) / 100),
    regen: eitrRegen(equipped, effects, low), res: Object.fromEntries(TYPES.map(t => [t, elResist(t)])) };
}
function defense(equipped, foods) {
  const def = defenseAt(equipped, false);
  if (EL === NO_EL) return def;
  if (EL.low) def.low = defenseAt(equipped, true);
  def.lowAt = el('ModifyLowHealth') ? Math.min(LOW_HEALTH + el('ModifyLowHealth') / 100, cfg('ModifyLowHealth', 'Max', 1)) : LOW_HEALTH;
  const conv = [['fire', 'PhysToFire'], ['frost', 'PhysToFrost'], ['poison', 'PhysToPoison'], ['lightning', 'PhysToLightning']]
    .map(([t, k]) => [t, el(k) / 100]).filter(([, v]) => v);
  if (conv.length) def.conv = conv;
  if (EL.cond.night && el('DamageReductionAtNight') > 0) def.night = 1 - clamp01(el('DamageReductionAtNight') / 100);
  def.undying = el('Undying') > 0;
  const spend = { barrier: clamp01(el('EitrBarrier') / 100), shield: Math.max(0, el('EitrShield') / 100), coin: Math.max(0, el('Coinplated') / 100) };
  def.eitrMax = pools(foods || foodPick(state.serpent)).ei;
  def.eitr = def.eitrMax * EL.cond.eitr / 100;
  const eitrDrink = EL.cond.eitrPotion && equipped.map(e => DATA.effects[e.se]?.o.eitr).find(x => x?.overTime);
  if (eitrDrink) def.eitrDrink = { amount: eitrDrink.overTime, time: eitrDrink.overTimeDuration };
  if ((spend.barrier || spend.shield) && (def.eitr > 0 || eitrDrink && def.eitrMax > 0) || spend.coin && EL.cond.coins > 0) def.spend = { ...spend, coins: EL.cond.coins };
  return def;
}

// ---- one hit ----
// Damage by type at armor's door (all but the barrier), and the total the barrier measures.
function incoming(damage, def) {
  let dmg = damage;
  if (def.conv) {
    const phys = (damage.blunt || 0) + (damage.slash || 0) + (damage.pierce || 0), all = def.conv.reduce((s, [, v]) => s + v, 0);
    const share = Math.min(1, all);
    dmg = { ...damage };
    for (const t of PHYSICAL) if (dmg[t]) dmg[t] *= 1 - share;
    for (const [t, v] of def.conv) dmg[t] = (dmg[t] || 0) + phys * v / Math.max(1, all);
  }
  const after = {};
  let total = 0, raw = 0;
  for (const [t, v] of Object.entries(dmg)) {
    let x = v * state.difficulty * (1 - (def.res[t] || 0));
    if (def.night) x *= def.night;
    if (t !== 'spirit') raw += x;
    after[t] = x * MOD[def.mods[t] || 'Normal'];
    total += after[t];
  }
  return { after, total, raw, noSpirit: total - (after.spirit || 0), poison: after.poison || 0 };
}
// What lands from it. purse: { eitr, coins, up } (up = the barrier is standing), spent in place; null = nothing to spend.
function land(s, armor, def, purse) {
  let into = s.total;
  if (purse && purse.up && def.spend.barrier && s.raw > 0) {
    const per = cfg('EitrBarrier', 'DamagePerEitr', 1), took = Math.min(s.raw * def.spend.barrier, purse.eitr * per);
    into *= 1 - took / s.raw;
    purse.eitr -= took / per; purse.used += took / per;
  }
  let ratio = s.total > 0 ? applyArmor(into, armor) / s.total : 1;
  if (purse && ratio > 0 && s.noSpirit > 0) {
    if (def.spend.shield && purse.eitr > 0) {
      const left = s.noSpirit * ratio, took = Math.min(left * def.spend.shield, purse.eitr);
      ratio *= 1 - took / left;
      purse.eitr -= took; purse.used += took;
    }
    if (def.spend.coin && purse.coins > 0 && ratio > 0) {
      const left = s.noSpirit * ratio, took = Math.min(left, purse.coins * cfg('Coinplated', 'PoolPercent', 10) / 100 * def.spend.coin);
      ratio *= Math.max(0, 1 - took / left);
      purse.coins -= Math.min(purse.coins, Math.ceil(took / def.spend.coin));
    }
  }
  if (purse) return { hit: (s.total - s.poison) * ratio, poison: s.poison * ratio };
  let hit = 0, poison = 0;
  for (const [t, v] of Object.entries(s.after)) { if (t === 'poison') poison += v * ratio; else hit += v * ratio; }
  return { hit, poison };
}
// One hit taken with full eitr and coins (death novas).
function firstHit(damage, def) {
  return land(incoming(damage, def), def.armor, def, def.spend ? { eitr: def.eitr, coins: def.spend.coins, up: def.eitr >= cfg('EitrBarrier', 'MinEitr', 5), used: 0 } : null);
}
// Player.UpdateStats: regen per second = (2 + (1 - eitr/max) x 2) x multiplier, solved over a stretch of time.
function eitrAfter(eitr, max, cap, mult, seconds) {
  if (max <= 0 || mult <= 0 || seconds <= 0) return eitr;
  return Math.max(eitr, Math.min(cap, 2 * max - (2 * max - eitr) * Math.exp(-EITR_REGEN * mult * seconds / max)));
}

// ---- the fight ----
// One attack repeated until the player falls: every hit lands, eitr comes back between hits, low-health armor
// switches on when health is that low. { hit, poison, raw } of the first hit; htd whole hits; v the same with
// the last hit as a fraction (health / hit when nothing changes from hit to hit); avg hits with avoid counted;
// extra hits Undying adds. beat: a fight to be harder than; null as soon as this one is known to last longer.
// def.drink: one health potion drunk after hit number 'after' (fightWithPotion). def.eitrDrink: one eitr potion drunk as the fight starts.
function fight(damage, def, health, interval, beat) {
  const s = incoming(damage, def), raw = Object.values(damage).reduce((a, b) => a + b, 0);
  if (!def.spend && !def.low && !def.drink) {
    const r = land(s, def.armor, def, null), ok = r.hit > 0, htd = ok ? Math.ceil(health / r.hit) : null;
    return { ...r, raw, htd, v: ok ? health / r.hit : null, eff: r.hit, avg: ok && def.avoid ? htd / (1 - def.avoid) : null, extra: ok && def.undying ? htd : 0 };
  }
  const purse = def.spend ? { eitr: def.eitr, coins: def.spend.coins, up: true, used: 0 } : null;
  const wait = cfg('EitrBarrier', 'Cooldown', 5), back = cfg('EitrBarrier', 'MinEitr', 5);
  if (purse) purse.up = purse.eitr >= back;
  let left = health, avg = 0, down = 0, first = null, out = null, atOnce = false;
  for (let n = 1; n <= HIT_LIMIT; n++) {
    if (beat?.htd && !out && n - 1 > beat.v) return null;
    const now = def.low && left / health <= def.lowAt ? def.low : def;
    const eitr = purse?.eitr, coins = purse?.coins, up = purse?.up;
    if (purse) purse.used = 0;
    const r = land(s, now.armor, def, purse);
    first ??= r;
    avg += 1 / (1 - now.avoid);
    left -= r.hit;
    if (left <= health * 1e-12) {
      if (out) return { ...out, extra: n - out.htd };
      const v = n - 1 + (left + r.hit) / r.hit;
      out = { ...first, raw, htd: n, v, eff: health / v, avg: def.avoid || def.low?.avoid ? avg : null, extra: 0 };
      if (!def.undying) return out;
      left = health;
    }
    let changing = false;
    if (def.drink && n >= def.drink.after) {
      const { heal, time, step, after } = def.drink, from = (n - after) * interval, ticks = Math.round(time / step), done = t => Math.min(ticks, Math.floor(t / step + 1e-9));
      if (n === after) atOnce = def.drink.instant && left / health <= def.lowAt;     // Instant mead
      left = Math.min(health, left + (atOnce ? (n === after ? heal : 0) : heal / ticks * (done(from + interval) - done(from))));
    }
    if (purse && interval > 0) {
      const max = def.eitrMax, broke = purse.up && purse.eitr < 0.5;
      if (broke) { purse.up = false; down = 0; }
      purse.eitr = eitrAfter(purse.eitr, max, def.eitr, now.regen, interval - (purse.used > 0 ? EITR_DELAY : 0));
      if (def.eitrDrink) {
        const { amount, time } = def.eitrDrink, poured = s => Math.min(time, s);
        purse.eitr = Math.max(purse.eitr, Math.min(max, purse.eitr + amount / time * (poured(n * interval) - poured((n - 1) * interval))));
        changing = n * interval < time;
      }
      if (!purse.up) { down += interval; purse.up = down >= wait && purse.eitr >= back; }
    } else if (purse && purse.eitr < 0.5) purse.up = false;
    // Nothing changed over this hit, so the next ones are the same until low health or death: take them at once.
    if (!changing && !def.drink && (!purse || Math.abs(purse.eitr - eitr) < 1e-9 && purse.coins === coins && purse.up === up && (up || !def.spend.barrier))) {
      if (!(r.hit > 0)) break;
      const skip = Math.min(HIT_LIMIT, Math.floor((left - (def.low && now === def ? def.lowAt * health : 0)) / r.hit) - 1);
      if (skip > 0) { n += skip; left -= skip * r.hit; avg += skip / (1 - now.avoid); }
    }
  }
  if (beat?.htd && !out) return null;
  if (out) return { ...out, extra: HIT_LIMIT };
  if (!(left < health)) return { ...first, raw, htd: null, v: null, eff: 0, avg: null, extra: 0 };
  return { ...first, raw, htd: HIT_LIMIT, v: HIT_LIMIT, eff: health / HIT_LIMIT, avg: null, extra: 0 };
}
// The same fight with one health potion drunk at the moment that helps most. A one-shot stays one.
function fightWithPotion(damage, def, health, interval, drink) {
  let best = fight(damage, def, health, interval);
  if (!best.htd || best.htd >= HIT_LIMIT) return best;
  const last = best.htd - 1, span = interval > 0 ? Math.ceil(drink.time / interval) + 2 : 1;
  for (let after = Math.max(1, last - span); after <= last; after++) {
    const r = fight(damage, { ...def, drink: { ...drink, after } }, health, interval);
    if ((r.v ?? Infinity) > (best.v ?? Infinity)) best = r;
  }
  return best;
}
// Harder of two fights: fewer hits to die, then the bigger hit.
const harder = (a, b) => (a.v ?? Infinity) - (b.v ?? Infinity) || b.hit - a.hit;

// ---------- character and profiles ----------
// Slot counts within the limits, and enough for every slot something is in.
function cleanSlots(raw, pieces, gear) {
  const used = [pieces, gear].flatMap(o => Object.entries(Object(o)).filter(([, v]) => v).map(([k]) => k));
  return Object.fromEntries(Object.keys(SLOT_MIN).map(kind => {
    let n = Math.round(num(raw?.[kind], SLOT_MIN[kind], SLOT_MAX[kind], SLOT_MIN[kind]));
    while (n < SLOT_MAX[kind] && used.some(k => Array.from({ length: SLOT_MAX[kind] - n }, (_, i) => slotKey(kind, n + 1 + i)).includes(k))) n++;
    return [kind, n];
  }));
}
function cleanGear(raw, problems = []) {
  const gear = {};
  if (raw?.utility) { const { utility, ...rest } = raw; if (rest.utility1) problems.push('utility: Utility 1 is filled already'); raw = { utility1: utility, ...rest }; }
  for (const k of Object.keys(Object(raw))) if (!GEAR.includes(k)) problems.push(`gear slot ${k} left out`);
  for (const slot of GEAR) {
    const g = raw?.[slot];
    if (!g || typeof g !== 'object') continue;
    const rarity = ELD.rarities.includes(g.rarity) ? g.rarity : null;
    if (!rarity) { problems.push(`${slot}: unknown rarity`); continue; }
    const out = gear[slot] = { rarity, effects: [], shard: null };
    if (KINDS[slot]) out.kind = kindOf(slot, g);
    for (const e of Array.isArray(g.effects) ? g.effects : []) {
      if (!Object.hasOwn(ELD.fx, e?.type) || !Number.isFinite(+e.value)) problems.push(`${slot}: ${e?.type} left out`);
      else if (!out.effects.some(x => x.type === e.type)) out.effects.push({ type: e.type, value: num(e.value, 0, 1000, 0) });
    }
    if (g.shard) { if (Object.hasOwn(ELD.shards, g.shard)) out.shard = g.shard; else problems.push(`${slot}: shardstone ${g.shard} left out`); }
  }
  return gear;
}
const cleanCond = c => ({ night: !!c?.night, eitr: num(c?.eitr, 0, 100, 100), coins: num(c?.coins, 0, 1e6, 0), slow: num(c?.slow, 0, 100, 0),
  resting: !!c?.resting, bloodMagic: num(c?.bloodMagic, 0, 100, 0), damage: num(c?.damage, 0, 1e5, 100), rate: num(c?.rate, 0, 20, 1), eitrPotion: !!c?.eitrPotion });
const cleanPotions = (raw, problems = []) => [...new Set(Array.isArray(raw) ? raw : [])].filter(k => Object.hasOwn(DATA.potions, k) || (problems.push(`potion ${k} left out`), false));
const cleanPowers = (raw, problems = []) => [...new Set(Array.isArray(raw) ? raw : [])].filter(k => Object.hasOwn(DATA.powers, k) || (problems.push(`forsaken power ${k} left out`), false));
const cleanSet = s => s && Object.hasOwn(ELD.sets, s.id) ? { id: s.id, pieces: num(s.pieces, 0, ELD.sets[s.id].size, 0) } : null;
function cleanExtra(raw, problems = []) {
  const out = {};
  for (const [k, v] of Object.entries(Object(raw))) {
    if (!Number.isFinite(+v) || !+v) continue;
    if (Object.hasOwn(ELD.fx, k) || BODY.some(s => k === 'ModifyArmor.' + s)) out[k] = +v; else problems.push(`${k} left out`);
  }
  return out;
}
// Any object to a complete profile; null when it is not one. Problems are named for the import message.
function cleanProfile(raw, problems = []) {
  if (!raw || typeof raw !== 'object' || raw.format !== PROFILE_FORMAT) return null;
  if (raw.version > PROFILE_VERSION) problems.push(`written by a newer version (${raw.version})`);
  const pieces = {}, gear = cleanGear(raw.gear, problems);
  for (const k of Object.keys(Object(raw.pieces))) if (!Object.hasOwn(SLOT_KIND, k)) problems.push(`slot ${k} left out`);
  for (const slot of BODY.concat(EXTRA)) {
    const p = raw.pieces?.[slot];
    if (!p?.item) continue;
    if (Object.hasOwn(DATA.pieces, p.item) && DATA.pieces[p.item].slot === SLOT_KIND[slot]) pieces[slot] = { item: p.item, quality: Math.round(num(p.quality, 1, DATA.pieces[p.item].mq, 1)) };
    else problems.push(`${p.item} is not in this item list`);
  }
  const items = Array.isArray(raw.food?.items) ? raw.food.items : [];
  for (const k of items) if (!Object.hasOwn(DATA.foods, k)) problems.push(`food ${k} left out`);
  return { format: PROFILE_FORMAT, version: PROFILE_VERSION, name: String(raw.name || 'Unnamed').trim().slice(0, 60) || 'Unnamed',
    set: Object.hasOwn(DATA.sets, raw.set) ? raw.set : null, individual: !!raw.individual, slots: cleanSlots(raw.slots, pieces, gear), pieces,
    food: { biome: BIOMES.includes(raw.food?.biome) ? raw.food.biome : 'Swamp', serpent: !!raw.food?.serpent,
      state: Object.hasOwn(DATA.food_states, raw.food?.state) ? raw.food.state : 'full', items: [...new Set(items.filter(k => Object.hasOwn(DATA.foods, k)))].slice(0, 3) },
    rarity: ELD.rarities.includes(raw.rarity) ? raw.rarity : null, gear, potions: cleanPotions(raw.potions, problems), powers: cleanPowers(raw.powers, problems), elSet: cleanSet(raw.elSet),
    extra: cleanExtra(raw.extra, problems), conditions: cleanCond(raw.conditions) };
}
// The character on the page: state.char, plus the loadout, foods and state.el (the hand-typed extras).
state.char = { on: state.char?.on !== false, name: typeof state.char?.name === 'string' ? state.char.name : null, rarity: ELD.rarities.includes(state.char?.rarity) ? state.char.rarity : null,
  gear: cleanGear(state.char?.gear), potions: cleanPotions(state.char?.potions), powers: cleanPowers(state.char?.powers), elSet: cleanSet(state.char?.elSet), cond: cleanCond(state.char?.cond), target: state.char?.target || null, shards: state.char?.shards !== false };
state.slotCount = cleanSlots(state.slotCount, state.slots, state.char.gear);
state.el = cleanExtra(state.el);
state.profiles = (Array.isArray(state.profiles) ? state.profiles : []).map(p => cleanProfile(p)).filter(Boolean);
const savedProfile = () => state.profiles.find(p => p.name === state.char.name);
if (!savedProfile()) state.char.name = null;
const setBiome = () => DATA.sets[state.set]?.b || state.focus;
const biomeRarity = b => ELD.biome_rarity[b.toLowerCase()] || ELD.rarities[0];
const charRarity = () => state.char.rarity || biomeRarity(setBiome());
const charBuild = () => elBuild({ gear: state.char.gear, elSet: state.char.elSet, extra: state.el, cond: state.char.cond, rarity: charRarity() });
const charEmpty = () => !Object.keys(state.char.gear).length && !state.char.elSet && !Object.keys(state.el).length;
const charActive = () => state.char.on && !charEmpty() ? charBuild() : NO_EL;
const profLabel = () => state.char.name || 'This character';
// A saved profile keeps its set and food while the page's biomes change.
const held = () => state.char.on && !!state.char.name;
function snapshot(name = state.char.name || 'Unnamed') {
  const pieces = {};
  for (const slot of loadoutSlots()) { const s = state.slots[slot]; if (s?.prefab) pieces[slot] = { item: s.prefab, quality: s.q }; }
  return cleanProfile({ format: PROFILE_FORMAT, version: PROFILE_VERSION, name, set: state.set, individual: state.individual, slots: state.slotCount, pieces,
    food: { biome: state.foodBiome, serpent: state.serpent, state: state.foodState, items: foodPick(state.serpent) }, rarity: state.char.rarity,
    gear: state.char.gear, potions: state.char.potions, powers: state.char.powers, elSet: state.char.elSet, extra: state.el, conditions: state.char.cond });
}
const charEdited = () => { const p = savedProfile(); return !!p && !same(p, snapshot(p.name)); };
function saveProfile(p) {
  const i = state.profiles.findIndex(x => x.name === p.name);
  if (i < 0) state.profiles.push(p); else state.profiles[i] = p;
}
function loadProfile(p) {
  Object.assign(state, { set: p.set, individual: p.individual, foodBiome: p.food.biome, serpent: p.food.serpent, foodState: p.food.state, el: { ...p.extra }, autoPick: false, detail: null });
  state.slotCount = { ...p.slots };
  state.slots = Object.fromEntries(Object.entries(p.pieces).map(([slot, x]) => [slot, { prefab: x.item, q: x.quality }]));
  if (same(p.food.items, autoFoods(p.food.serpent))) delete state.foodProfiles[profileKey(p.food.serpent)];
  else state.foodProfiles[profileKey(p.food.serpent)] = p.food.items.slice();
  Object.assign(state.char, { on: true, name: p.name, rarity: p.rarity, gear: structuredClone(p.gear), potions: p.potions.slice(), powers: p.powers.slice(), elSet: p.elSet && { ...p.elSet }, cond: { ...p.conditions } });
  const b = DATA.sets[p.set]?.b;
  if (b && !viewBiomes().includes(b)) { state.selected = [b]; state.focus = b; }
}
const freeName = name => { let n = name, i = 2; while (state.profiles.some(p => p.name === n)) n = `${name} ${i++}`; return n; };

// ---- added slots ----
// Takes an added slot away; the ones after it move up.
function dropSlot(slot) {
  const kind = SLOT_KIND[slot], keys = Array.from({ length: state.slotCount[kind] }, (_, i) => slotKey(kind, i + 1)), at = keys.indexOf(slot);
  if (at < SLOT_MIN[kind]) return;
  const item = DATA.pieces[state.slots[slot]?.prefab]?.n, g = state.char.gear[slot];
  const held = [item, g && `${g.rarity} Epic Loot`].filter(Boolean).join(' and ');
  if (held && !confirm(`Remove ${SLOT_LABEL[slot]} with ${held} in it?`)) return;
  for (const o of [state.slots, state.char.gear]) keys.slice(at).forEach((k, i) => { const next = o[keys[at + i + 1]]; if (next) o[k] = next; else delete o[k]; });
  state.slotCount[kind]--;
}
// What the game would say about the worn items and stones: { slot: [[breaks a rule, text]] }. Picks are never changed.
// ExtraSlots lets the same utility be worn twice unless a "Unique utility items" group names it. Vanilla and ExtraSlots
// collect equipped effects in a set, so one given twice counts once. Epic Loot wears one Boss and one Unique shardstone.
function slotNotes() {
  const out = {}, say = (slot, bad, text) => (out[slot] ??= []).push([bad, text]);
  const equipped = loadoutEquipped(), name = e => DATA.pieces[e.prefab].n;
  equipped.forEach((e, i) => {
    if (!EXTRA.includes(e.key)) return;
    const before = equipped.slice(0, i), eq = DATA.pieces[e.prefab].eq, fx = DATA.effects[eq];
    const barred = before.find(o => o.slot === 'utility' && e.slot === 'utility' && DATA.slots.unique.some(g => g.includes(o.prefab) && g.includes(e.prefab)));
    const twin = before.find(o => o.prefab === e.prefab), shared = fx && before.find(o => DATA.pieces[o.prefab].eq === eq);
    if (barred) say(e.key, true, `Cannot be worn together with ${name(barred)} (${SLOT_LABEL[barred.key]}); still counted here`);
    else if (twin) say(e.key, false, `Same item as ${SLOT_LABEL[twin.key]}: Epic Loot counts from both${fx ? `, ${fx.n} counts once` : ''}`);
    else if (shared) say(e.key, false, `${fx.n} also comes from ${SLOT_LABEL[shared.key]}: counts once`);
  });
  const gear = state.char.gear, worn = GEAR.filter(s => gear[s]?.shard && !(s === 'shield' && twoHanded(gear)));
  for (const [category, colors] of Object.entries(ELD.one)) {
    const [first, ...rest] = worn.filter(s => colors.includes(gear[s].shard));
    for (const s of rest) say(s, true, `Only one ${category} shardstone can be worn: ${GEAR_LABEL[first]} has one; still counted here`);
  }
  return out;
}
const noteTags = list => (list || []).map(([bad, text]) => `<div><span class="res ${bad ? 'bad' : ''}">${esc(text)}</span></div>`).join('');

// ---- potions ----
const POTION_GROUPS = { resistance: 'Resistance', health: 'Health', stamina: 'Stamina', eitr: 'Eitr', other: 'Other' };
// The picks in order; clash = the earlier one that stops this one (Player.CanConsumeItem refuses a drink while its own
// effect, or one of the same category, is active). A clashing pick stays listed but does not count.
function potionRows() {
  const out = [];
  for (const k of state.char.potions) {
    const p = DATA.potions[k];
    out.push({ k, ...p, o: DATA.effects[p.se]?.o || {}, clash: out.find(x => !x.clash && p.se && (x.se === p.se || p.cat && x.cat === p.cat)) });
  }
  return out;
}
const restores = o => ['health', 'stamina', 'eitr'].find(k => o[k]?.overTime > 0);
// Seconds before the next drink: a potion can be drunk again once its effect has run out. Epic Loot's Mead cooldown
// (ModifyMeads) shortens that for the ones that restore something over time.
const potionWait = o => restores(o) && el('DecreaseMeadCooldown') ? Math.max(1, o.duration * clamp01(1 - el('DecreaseMeadCooldown') / 100)) : o.duration;
const potionTime = s => !s ? 'not in the item dump' : s % 60 ? `${f1(s)} s` : `${s / 60} min`;
const healthDrink = () => {
  const p = potionRows().find(p => !p.clash && restores(p.o) === 'health'), h = p?.o.health;
  return h && { name: p.n, wait: potionWait(p.o), heal: h.overTime, time: h.overTimeDuration || p.o.duration, step: h.overTimeInterval || 5, instant: el('InstantMead') > 0 };
};
const potionText = k => effectText(DATA.effects[DATA.potions[k].se]);
const listed = a => a.length > 1 ? `${a.slice(0, -1).join(', ')} and ${a.at(-1)}` : a[0];
// [[types], value] for the types that share a value.
const byValue = pairs => [...pairs.reduce((m, [t, v]) => m.set(v, [...(m.get(v) || []), t]), new Map())].map(([v, types]) => [types, v]);
// What a status effect gives, in words; null when the dump has no numbers for it.
function effectText(se) {
  const out = [], signed = v => `${v > 0 ? '+' : ''}${fxNum(v)}`;
  if (!se) return null;
  const o = se.o, more = v => `${signed(v * 100)}%`;
  for (const [types, m] of byValue(se.r)) out.push(`takes ${MOD[m] * 100}% of ${listed(types)} damage (${m.replace(/(?<=[a-z])(?=[A-Z])/g, ' ').toLowerCase()})`);
  if (se.aa) out.push(`armor ${signed(se.aa)}`);
  if (se.am) out.push(`armor ${more(se.am)}`);
  for (const s of ['health', 'stamina', 'eitr']) {
    if (o[s]?.overTime) out.push(`${o[s].overTime} ${s} over ${o[s].overTimeDuration || o.duration} s`);
    if (o[s]?.regenMultiplier != null) out.push(`${s} regen ${more(o[s].regenMultiplier - 1)}`);
  }
  // Humanoid.BlockAttack: what the percent leaves plus the flat part; below 0 the block gives stamina.
  const { blockFlat = 0, ...uses } = o.staminaUse || {};
  if (blockFlat < 0 && uses.block <= -1) { delete uses.block; out.push(`blocking costs no stamina and gives ${fxNum(-blockFlat)} back`); }
  else if (blockFlat) out.push(`stamina per block ${signed(blockFlat)}`);
  if (o.stamina?.runDrain) uses.run = o.stamina.runDrain;
  for (const [use, v] of Object.entries(uses)) out.push(`${use} stamina use ${more(v)}`);
  if (o.movement?.speed) out.push(`speed ${more(o.movement.speed)}`);
  if (o.movement?.jump?.y) out.push(`jump height ${more(o.movement.jump.y)}`);
  if (o.skills?.level) out.push(`${o.skills.level} skill ${signed(o.skills.levelModifier)}`);
  if (o.carryWeight) out.push(`carry weight ${signed(o.carryWeight)}`);
  // damage.skill 'None' with multiplier 0 is an unused field (SE_Stats.ModifyAttack only applies it to the named skill).
  for (const [types, v] of byValue(Object.entries(o.damage?.percentByType || {}))) if (v) out.push(`${TYPES.every(t => types.includes(t)) ? 'all' : listed(types)} damage you deal ${more(v)}`);
  if (o.stagger?.modifier) out.push(`stagger taken ${more(o.stagger.modifier)}`);
  if (o.adrenaline?.modifier) out.push(`adrenaline gained ${more(o.adrenaline.modifier)}`);
  if (/SailingPower/.test(o.attributes)) out.push('tailwind when sailing');
  return out.join(', ') || null;
}
// ---- forsaken powers ----
// Player.ActivateGuardianPower gives the caster's one selected power to every player within 10 m, so several can be on.
// Epic Loot's Forsaken cooldown shortens the caster's own cooldown only.
const powerWait = o => o.cooldown * Math.max(0, 1 - el('DecreaseForsakenCooldown') / 100);
const powerTime = s => [Math.floor(s / 60) && `${Math.floor(s / 60)} min`, s % 60 >= 0.05 && `${f1(s % 60)} s`].filter(Boolean).join(' ') || 'none';
function renderPowers() {
  const on = state.char.powers, cut = el('DecreaseForsakenCooldown');
  const rows = Object.entries(DATA.powers).map(([k, n]) => { const se = DATA.effects[k], wait = powerWait(se.o);
    return `<tr class="${on.includes(k) ? 'pinnedrow' : ''}"><th><label><input type="checkbox" data-cg="power|${esc(k)}" ${on.includes(k) ? 'checked' : ''}> ${esc(n)}</label></th>
      <td>${esc(effectText(se) || 'effect strength not in the item dump')}</td><td>${powerTime(se.o.duration)}</td><td>${powerTime(wait)}${cut ? ` <span class="muted">instead of ${powerTime(se.o.cooldown)}</span>` : ''}</td></tr>`; }).join('');
  return `<h2 style="margin-top:12px">Forsaken powers <span class="muted" style="font-weight:400">active on this character; not on the armor-set grid or the vanilla lines</span></h2>
    <div class="scroll"><table class="gear"><thead><tr><th>Power</th><th>Gives</th><th>Lasts</th><th>Cooldown</th></tr></thead><tbody>${rows}</tbody></table></div>
    ${on.length > 1 ? '<div class="note"><b>You can select only one power yourself.</b> The others must come from players within 10 m using theirs, or from a boss trophy on an upgraded longship.</div>' : ''}
    <div class="note">Resistances and regen count everywhere for this character, and speed lowers its slowdown. They never stack with an equal or better resistance from gear or potions. Damage you deal, stamina, stagger, adrenaline and carry weight are only described: add a damage bonus to "Your damage per hit" below yourself.${cut ? ` The Forsaken cooldown roll (${fxVal('DecreaseForsakenCooldown', cut)}) shortens only the power you use yourself.` : ''}</div>`;
}
const withoutPowers = fn => { const keep = state.char.powers; state.char.powers = []; try { return fn(); } finally { state.char.powers = keep; } };
function renderPotions() {
  const rows = potionRows(), picked = state.char.potions;
  const free = g => Object.entries(DATA.potions).filter(([k, p]) => p.g === g && !picked.includes(k)).sort((a, b) => a[1].n.localeCompare(b[1].n));
  const say = k => potionText(k) || 'effect strength not in the item dump';
  const adder = `<select data-cg="addPotion" aria-label="Add a potion"><option value="">+ Add potion</option>${Object.entries(POTION_GROUPS).map(([g, l]) => { const list = free(g);
    return list.length ? `<optgroup label="${l}">${list.map(([k, p]) => `<option value="${esc(k)}">${esc(p.n)} · ${esc(say(k))}</option>`).join('')}</optgroup>` : ''; }).join('')}</select>`;
  const body = Object.entries(POTION_GROUPS).map(([g, l]) => { const list = rows.filter(p => p.g === g);
    return list.length ? `<tr class="group"><td colspan="4">${l}</td></tr>` + list.map(p => `<tr><th>${esc(p.n)}<button class="x" data-cp="dropPotion|${esc(p.k)}" title="Remove" aria-label="Remove ${esc(p.n)}">×</button></th>
      <td>${esc(say(p.k))}${p.clash ? `<div><span class="res bad">Cannot be drunk while ${esc(p.clash.n)} is active: not counted</span></div>` : ''}</td><td>${potionTime(p.o.duration)}</td><td>${potionTime(potionWait(p.o))}</td></tr>`).join('') : ''; }).join('');
  const eitr = rows.find(p => !p.clash && restores(p.o) === 'eitr');
  return `<h2 style="margin-top:12px">Potions <span class="muted" style="font-weight:400">what this character has drunk; not on the armor-set grid or the vanilla lines</span></h2>
    ${body ? `<div class="scroll"><table class="gear"><thead><tr><th>Potion</th><th>Gives</th><th>Lasts</th><th>Next drink after</th></tr></thead><tbody>${body}</tbody></table></div>` : ''}
    <div class="bar" style="margin-top:6px">${adder}${eitr ? `<label title="One drink as the fight starts. Only Eitr shield and Eitr barrier spend it"><input type="checkbox" data-cg="cond|eitrPotion" ${state.char.cond.eitrPotion ? 'checked' : ''}> ${esc(eitr.n)} feeds the eitr shields</label>` : ''}</div>
    <div class="note">Resistances, speed and regen count everywhere for this character, and never stack with an equal resistance from gear. Restored health is not in HTD: see "With one health potion" below.</div>`;
}

// ---- fill ----
// The defenses a player would look for on each piece, best for HTD first; a fill takes as many as the rarity rolls.
const WANT = { helmet: ['ModifyArmor', 'phys', 'elem', 'AddHealthRegen', 'ModifyHealthRegen', 'ModifyLowHealth'],
  chest: ['ModifyArmor', 'phys', 'elem', 'IncreaseHealth', 'BulkUp', 'AvoidDamageTaken', 'ModifyArmorLowHealth'],
  legs: ['ModifyArmor', 'phys', 'elem', 'BulkUp', 'DodgeBuff'], cape: ['ModifyArmor', 'IncreaseHealth', 'AddHealthRegen', 'ModifyHealthRegen'],
  utility: ['IncreaseHealth', 'ModifyLowHealth', 'ModifyArmorLowHealth'], trinket: ['ModifyLowHealth', 'DodgeBuff'],
  shield: ['AvoidDamageTaken', 'ModifyBlockPower', 'ModifyParry', 'ModifyParryWindow', 'ModifyBlockStaminaUse', 'ReflectDamage'],
  weapon: ['LifeSteal', 'LifeAfterKill', 'ModifyBlockPower', 'ModifyParry'] };
const WANT_MAGE = { ...WANT, helmet: ['ModifyArmor', 'phys', 'elem', 'IncreaseEitr', 'AddHealthRegen'], cape: ['ModifyArmor', 'IncreaseHealth', 'ModifyEitrRegen', 'AddHealthRegen'],
  utility: ['IncreaseHealth', 'IncreaseEitr', 'ModifyLowHealth', 'ModifyArmorLowHealth'], weapon: ['IncreaseEitr', 'ModifyEitrRegen', 'ModifyBlockPower'] };
// Stones by slot. Slots of one kind take the next in the list, never the same twice: Epic Loot would allow and add up two
// alike, but a fill is meant as an ordinary kit, not a doubled shield. Past the list the socket stays empty.
const WANT_SHARD = { helmet: ['ModifyHealthRegen'], chest: ['PercentHealth'], legs: ['IncreaseHealth'], cape: ['BulkUp'], utility: ['AddHealthRegen', 'RollCleanse'],
  trinket: ['DayHealthRegen', 'PerfectDodge', 'AdrenalineIncreasesHealthRegen'], shield: ['LifeGainOnBlock'], weapon: ['LifeGainOnHit'] };
// Below Epic there is no PDR or EDR roll; each piece then takes another single type, so the set covers three of each.
const SINGLE = { phys: { helmet: 'pierce', chest: 'blunt', legs: 'slash' }, elem: { helmet: 'fire', chest: 'poison', legs: 'frost' } };
const canRoll = (type, kind, rarity) => !!ELD.fx[type]?.roll.includes(kind) && !!ELD.fx[type].v[rarity];
const clashes = (a, b) => a !== b && !!ELD.fx[a]?.x.includes(b);
const rollCount = (rarity, level) => {
  const t = ELD.counts[rarity] || [], all = t.reduce((s, [, w]) => s + w, 0);
  return !t.length ? 0 : level === 'low' ? Math.min(...t.map(x => x[0])) : level === 'max' ? Math.max(...t.map(x => x[0])) : Math.round(t.reduce((s, [n, w]) => s + n * w, 0) / all);
};
function fillGear(level, { rarity, mage = false, gear = {}, shards = true, count = SLOT_MIN }) {
  const out = {}, slots = gearSlots(count);
  for (const slot of slots) {
    const g = gear[slot], r = g?.rarity || rarity, base = SLOT_KIND[slot] || slot, kind = kindOf(slot, g || (slot === 'weapon' && mage ? { kind: 'staff' } : {}));
    const piece = out[slot] = { rarity: r, effects: [], shard: g?.shard || null, ...(KINDS[slot] ? { kind } : {}) };
    if (!piece.shard && shards) {
      const wants = slot === 'weapon' && kind.endsWith('staff') ? ['HealthOnEitrUse'] : base === 'utility' && mage ? ['EitrShield', ...WANT_SHARD.utility] : WANT_SHARD[base];
      const taken = slots.filter(s => s !== slot && SLOT_KIND[s] === base).map(s => shardOf(s, out[s] || gear[s])?.[0]);
      const stoneFor = want => Object.keys(ELD.shards).find(c => ELD.shards[c][kind]?.[0] === want && ELD.shards[c][kind][1][r] != null);
      piece.shard = wants.filter(w => !taken.includes(w)).map(stoneFor).find(Boolean) || null;
    }
    const stone = shardOf(slot, piece)?.[0];
    for (const want of (mage ? WANT_MAGE : WANT)[base]) {
      if (piece.effects.length >= rollCount(r, level)) break;
      const type = SINGLE[want] ? [want === 'phys' ? PDR : EDR, RESIST_EFFECT[SINGLE[want][slot]]].find(t => canRoll(t, kind, r)) : want;
      if (!type || !canRoll(type, kind, r) || clashes(type, stone) || piece.effects.some(e => clashes(type, e.type))) continue;
      const [lo, hi] = ELD.fx[type].v[r];
      piece.effects.push({ type, value: fxNum(level === 'low' ? lo : level === 'max' ? hi : (lo + hi) / 2) });
    }
  }
  return out;
}
// The biome's best health food and its two best eitr foods; an earlier biome's eitr foods when it has none.
function mageFoods(biome) {
  const i = BIOMES.indexOf(biome), by = (b, key) => Object.entries(DATA.foods).filter(([k, f]) => f.b === b && f[key] > 0 && !autoSkip(k)).sort((a, c) => c[1][key] - a[1][key]).map(([k]) => k);
  const from = BIOMES.slice(0, i + 1).reverse().find(b => by(b, 'e').length >= 2);
  const eitr = from ? by(from, 'e').slice(0, 2) : [];
  const health = BIOMES.slice(0, i + 1).reverse().concat(BIOMES.slice(i + 1)).map(b => topFoods(b, 9).find(k => !eitr.includes(k))).find(Boolean);
  return [health, ...eitr].filter(Boolean);
}

// ---------- character sheet ----------
const f1 = x => Math.round(x * 10) / 10;
const pct1 = x => f1(x * 100) + '%';
const fxVal = (t, v) => ELD.fx[t]?.yes ? 'yes' : fxNum(v) + (ELD.fx[t]?.u || '');
const fxRange = (t, r) => { const v = ELD.fx[t]?.v[r]; return !v ? '' : ELD.fx[t].yes ? 'yes' : v[0] === v[1] ? fxVal(t, v[0]) : `${fxNum(v[0])}–${fxVal(t, v[1])}`; };
function elInput(key, title) {
  return `<input type="number" step="1" data-el="${key}" value="${state.el[key] ?? ''}" placeholder="0" title="${esc(title || key)}" aria-label="${esc(title || key)}">`;
}
const condInput = (k, step, max) => `<input type="number" min="0" ${max ? `max="${max}"` : ''} step="${step}" data-cg="cond|${k}" value="${state.char.cond[k]}">`;
function renderBadge() {
  const c = state.char, name = c.name || (charEmpty() ? null : 'Unsaved character');
  $('profBadge').innerHTML = !name ? '<span class="muted">No Epic Loot on this character</span>'
    : `<span class="tag ${c.on ? 'new' : ''}">${c.on ? 'Epic Loot on' : 'Epic Loot off'}</span> <b>${esc(name)}</b>${charEdited() ? ' <span class="muted">(edited)</span>' : ''}
      <button class="chip" data-cp="toggle" title="${c.on ? 'Every HTD without Epic Loot' : 'Every HTD with this character’s Epic Loot'}">${c.on ? 'Turn off' : 'Turn on'}</button>`;
}
// HTD text with what stands beside it: one-shot, average with avoid, Undying.
const htdSide = h => (h.htd === 1 ? '<span class="tag">one-shot</span>' : '') +
  (h.avg ? `<br><small title="Average hits to die, counting the chance to avoid a hit">avg ${h.avg.toFixed(1)}</small>` : '') +
  (h.extra ? `<br><small title="Undying: back to full health once">+${h.extra} hits</small>` : '');

function gearRows() {
  const c = state.char, biome = setBiome(), rank = r => ELD.rarities.indexOf(r), rules = slotNotes();
  const rowOf = slot => {
    const g = c.gear[slot], kind = kindOf(slot, g), base = SLOT_KIND[slot], piece = DATA.pieces[state.slots[slot]?.prefab];
    const added = EXTRA.includes(slot) && slotKeys(SLOT_MIN).indexOf(slot) < 0;
    const head = `<th>${GEAR_LABEL[slot]}${added ? `<button class="x" data-cp="dropSlot|${slot}" title="Remove this slot" aria-label="Remove ${GEAR_LABEL[slot]}">×</button>` : ''}</th>
      <td>${!base ? '<span class="muted">not in the loadout</span>' : state.individual || EXTRA.includes(slot) ? slotPicker(slot) : piece ? esc(piece.n) : '<span class="muted">—</span>'}${noteTags(rules[slot])}</td>`;
    const rar = `<select data-cg="rarity|${slot}" aria-label="${GEAR_LABEL[slot]} rarity"><option value="">— no Epic Loot —</option>${ELD.rarities.map(r => `<option ${g?.rarity === r ? 'selected' : ''}>${r}</option>`).join('')}</select>` +
      (KINDS[slot] && g ? ` <select data-cg="kind|${slot}" aria-label="${GEAR_LABEL[slot]} kind">${Object.entries(KINDS[slot]).map(([k, l]) => `<option value="${k}" ${k === kind ? 'selected' : ''}>${l}</option>`).join('')}</select>` : '');
    if (!g) return `<tr>${head}<td>${rar}</td><td></td><td></td></tr>`;
    const notes = [], stone = shardOf(slot, g)?.[0], top = rollCount(g.rarity, 'max');
    if (rank(g.rarity) - rank(biomeRarity(biome)) > 2) notes.push(`More than 2 tiers above ${bl(biome)} (${biomeRarity(biome)})`);
    if (g.effects.length > top) notes.push(`${g.rarity} rolls at most ${top} effects`);
    if (slot === 'shield' && twoHanded(c.gear)) notes.push('Not counted: the weapon needs both hands');
    const slow = t => t !== 'RemoveSpeedPenalty' || (DATA.pieces[state.slots[slot]?.prefab]?.mv || 0) < 0;
    const legal = t => canRoll(t, kind, g.rarity) && slow(t) && !clashes(t, stone) && !g.effects.some(e => e.type === t || clashes(t, e.type));
    const rows = g.effects.map((e, i) => {
      const range = ELD.fx[e.type].v[g.rarity], ok = canRoll(e.type, kind, g.rarity), out = ok && !ELD.fx[e.type].yes && (e.value < range[0] || e.value > range[1]);
      const bad = !ok ? `cannot roll on ${GEAR_LABEL[slot].toLowerCase()} at ${g.rarity}` : clashes(e.type, stone) || g.effects.some(o => clashes(e.type, o.type)) ? 'cannot share the piece' : out ? 'outside the server range' : '';
      return `<div class="fx">${esc(fxName(e.type))} ${ELD.fx[e.type].yes ? '' : `<input type="number" step="${range?.[2] ?? 1}" data-cg="value|${slot}|${i}" value="${e.value}" aria-label="${esc(GEAR_LABEL[slot] + ' ' + fxName(e.type))}">${esc(ELD.fx[e.type].u)} <span class="muted">${fxRange(e.type, g.rarity)}</span>`}
        ${bad ? `<span class="res bad">${bad}</span>` : ''}<button class="x" data-cp="drop|${slot}|${i}" title="Remove" aria-label="Remove ${esc(fxName(e.type))}">×</button></div>`;
    }).join('');
    const free = Object.keys(ELD.fx).filter(legal);
    const adder = `<select data-cg="add|${slot}" aria-label="Add an effect to the ${GEAR_LABEL[slot].toLowerCase()}"><option value="">+ effect</option>` + [['htd', 'Counts in HTD'], ['avg', 'Average only'], ['via', 'Through eitr or slowdown'], ['sustain', 'Healing and dodge'], ['block', 'Only when blocking'], ['other', 'Other']]
      .map(([k, l]) => { const list = free.filter(t => ELD.fx[t].g === k); return list.length ? `<optgroup label="${l}">${list.map(t => `<option value="${t}">${esc(fxName(t))} · ${fxRange(t, g.rarity)}</option>`).join('')}</optgroup>` : ''; }).join('') + '</select>';
    const stones = Object.entries(ELD.shards).filter(([k, s]) => k === g.shard || s[kind]?.[1][g.rarity] != null && !g.effects.some(e => clashes(s[kind][0], e.type)));
    const shard = `<select data-cg="shard|${slot}" aria-label="${GEAR_LABEL[slot]} shardstone"><option value="">— none —</option>${stones.map(([k, s]) => `<option value="${k}" ${k === g.shard ? 'selected' : ''}>${esc(k)}: ${s[kind] ? `${esc(fxName(s[kind][0]))} ${fxVal(s[kind][0], s[kind][1][g.rarity] ?? 0)}` : 'nothing here'}</option>`).join('')}</select>`;
    return `<tr>${head}<td>${rar}${notes.map(n => `<div><span class="res bad">${n}</span></div>`).join('')}</td>
      <td>${rows}${adder} <span class="muted">${g.effects.length} of ${top} at most</span></td><td>${shard}</td></tr>`;
  };
  const kinds = Object.keys(SLOT_MIN), some = (n, kind) => `${n} ${kind} slot${n === 1 ? '' : 's'}`;
  const adder = `<tr><th></th><td colspan="4"><select data-cg="addSlot" aria-label="Add a slot"><option value="">+ Add slot</option>${kinds.map(k => `<option value="${k}" ${state.slotCount[k] < SLOT_MAX[k] ? '' : 'disabled'}>${cap1(k)}</option>`).join('')}</select>
    <span class="muted">The server gives ${kinds.map(k => some(SLOT_MIN[k], k)).join(' and ')}; add more for unique items that grant them, up to ${kinds.map(k => some(SLOT_MAX[k], k)).join(' and ')}.</span></td></tr>`;
  return BODY.concat(slotKeys(state.slotCount)).map(rowOf).join('') + adder + ['shield', 'weapon'].map(rowOf).join('');
}
// The fight against one creature with one effect taken away (or as is).
function against(name, without) {
  const build = without ? { ...EL, sum: { ...EL.sum, [without]: 0 }, ...(without === 'ModifyArmor' ? { piece: {}, setArmor: 0 } : {}) } : EL;
  return withEl(build, () => {
    const list = foodPick(state.serpent), def = defense(loadoutEquipped(), list);
    return creatureRow(name, DATA.creatures[name], def, foodHealth(list), state.starPins[name]);
  });
}
function targetName() {
  if (Object.hasOwn(DATA.creatures, state.char.target)) return state.char.target;
  const list = foodPick(state.serpent), r = evaluate(defense(loadoutEquipped(), list), foodHealth(list), state.focus).rows;
  return r[0]?.name || Object.keys(DATA.creatures)[0];
}
const hitsText = h => h?.v == null ? '—' : h.htd >= HIT_LIMIT ? HIT_LIMIT + '+' : h.v.toFixed(1);
// The creature's hardest attack when one health potion is drunk in the fight.
function againstWithPotion(name, drink) {
  const list = foodPick(state.serpent), def = defense(loadoutEquipped(), list);
  def.lowAt ??= LOW_HEALTH;
  return creatureRow(name, DATA.creatures[name], { ...def, potion: drink }, foodHealth(list), state.starPins[name]);
}
function renderVersus(name) {
  const now = against(name), none = withEl(NO_EL, () => against(name)), list = foodPick(state.serpent);
  const row = (label, h, note = '') => `<tr><th>${label}</th><td class="num cellnum ${band(h?.htd)}">${h?.htd ?? '—'}</td><td class="num">${hitsText(h)}</td><td class="num">${h ? h.hit.toFixed(1) : '—'}</td><td>${h ? attackCell(h) : ''}</td><td>${note}</td></tr>`;
  const side = [now?.htd === 1 ? '<b>one-shot</b>' : '', now?.avg ? `average ${now.avg.toFixed(1)} with avoid` : '', now?.extra ? `Undying: +${now.extra} hits` : ''].filter(Boolean).join(' · ');
  let rows = row('This character', now, side);
  for (const t of ['EitrShield', 'EitrBarrier', 'Coinplated']) if (el(t)) {
    const w = against(name, t);
    rows += row(`Without ${fxName(t)}`, w, now?.v != null && w?.v != null ? `${fxName(t)} adds ${(now.v - w.v).toFixed(1)} hits` : '');
  }
  if (state.char.powers.length) {
    const w = withoutPowers(() => against(name));
    rows += row('Without forsaken powers', w, now?.v != null && w?.v != null ? `${listed(state.char.powers.map(k => esc(DATA.powers[k])))} add${state.char.powers.length > 1 ? '' : 's'} ${(now.v - w.v).toFixed(1)} hits` : '');
  }
  const drink = healthDrink();
  if (drink) rows += row('With one health potion', againstWithPotion(name, drink), `${esc(drink.name)} drunk once, when it helps most`);
  rows += row('No Epic Loot', none);
  const def = defense(loadoutEquipped(), list), hp = foodHealth(list);
  const one = viewBiomes().flatMap(b => evaluate(def, hp, b).rows.filter(r => r.htd === 1).map(r => r.name));
  const groups = BIOMES.map(b => `<optgroup label="${bl(b)}">${Object.entries(DATA.creatures).filter(([, c]) => c.b === b).map(([n]) => `<option ${n === name ? 'selected' : ''}>${esc(n)}</option>`).join('')}</optgroup>`).join('');
  return `<h2 style="margin-top:12px">Against <select data-cg="target" aria-label="Creature">${groups}</select> <span class="muted" style="font-weight:400">${creatureCell({ name })}</span></h2>
    <div class="scroll"><table><thead><tr><th></th><th class="num">HTD</th><th class="num">Exact</th><th class="num">First hit</th><th>Attack</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>
    <div class="note">One-shot by, in the biomes shown: ${one.length ? one.map(esc).join(', ') : 'nothing'}.</div>`;
}
function renderSustain(pool, def, row) {
  const c = state.char.cond, list = foodPick(state.serpent), hp = pool.hp;
  const food = list.reduce((s, k) => s + (DATA.foods[k].rg || 0), 0);
  const blood = el('BloodMagicLevelIncreasesHealthRegen') * c.bloodMagic / 100;
  const regen = low => {
    let m = regenOf(def.effects, 'health') + (el('ModifyHealthRegen') + (low ? el('ModifyHealthRegenLowHealth') : 0) + el('GiantsBlood') * 4 +
      (c.night ? 0 : el('DayHealthRegen')) + (c.resting ? el('RestingHealthRegen') : 0) + blood) / 100;
    m -= Math.min(clamp01(el('BulkUp') / 100), Math.max(m, 0));
    return food > 0 ? (food + el('AddHealthRegen')) * m / 10 : 0;
  };
  const steal = low => (el('LifeSteal') + (low ? el('LifeStealLowHealth') : 0) + el('BloodDrinker') + el('LifeSiphon')) / 100 * c.damage + el('LifeGainOnHit') +
    el('HealthGainPerXDamageDone') * c.damage / Math.max(1, cfg('HealthGainPerXDamageDone', 'DamagePerTrigger', 200));
  const per = v => v.toFixed(1) + ' /s', rows = [];
  const add = (label, normal, low, note) => rows.push(`<tr><th>${label}</th><td class="num">${normal}</td><td class="num">${low === normal || low == null ? '' : low}</td><td class="muted">${note}</td></tr>`);
  add('Health regen', per(regen(false)), per(regen(true)), food > 0 ? `${f1(regen(false) * 10)} health every 10 s: food ${food} + ${fxNum(el('AddHealthRegen'))}, then the regen bonuses` : 'No food, no regen');
  add('Healing from your hits', per(steal(false) * c.rate), per(steal(true) * c.rate), `${steal(false).toFixed(1)} per hit of ${c.damage} damage, ${c.rate} hits per second`);
  const drink = healthDrink(), sip = drink ? drink.heal / drink.wait : 0;
  if (drink) add(`Health potion: ${esc(drink.name)}`, per(sip), null, `${drink.heal} health per drink, ${f1(drink.heal / drink.time)} per second for ${drink.time} s, then a wait until ${potionTime(drink.wait)} after the drink${drink.instant ? '; at once at low health' : ''}`);
  const all = low => regen(low) + steal(low) * c.rate + sip, taken = row?.iv > 0 ? row.hit / row.iv : 0;
  add('<b>Healing in all</b>', `<b>${per(all(false))}</b>`, per(all(true)), '');
  add(`Damage from ${esc(row?.name || '—')}`, per(taken), null, row ? `${row.hit.toFixed(1)} per hit, every ${row.iv} s, poison left out` : '');
  add('<b>Net</b>', `<b>${(all(false) - taken).toFixed(1)} /s</b>`, (all(true) - taken).toFixed(1) + ' /s', 'If every hit lands and nothing is blocked');
  if (pool.ei > 0) add('Eitr regen', per(EITR_REGEN * 1.5 * def.regen), def.low ? per(EITR_REGEN * 1.5 * def.low.regen) : null, `At half eitr, from ${EITR_DELAY} s after eitr was last used; ${(el('EitrLeech') * c.damage / 100).toFixed(1)} more per hit from leech`);
  for (const p of potionRows()) for (const k of ['stamina', 'eitr']) if (!p.clash && restores(p.o) === k) {
    const got = p.o[k], wait = potionWait(p.o), time = got.overTimeDuration || p.o.duration;
    add(`${cap1(k)} potion: ${esc(p.n)}`, per(got.overTime / wait), null, `${got.overTime} ${k} per drink, ${f1(got.overTime / time)} per second for ${time} s, next drink after ${potionTime(wait)}`);
  }
  const events = [['LifeAfterKill', v => `${fxNum(v)} health per kill`], ['LifeGainOnBlock', v => `${fxNum(v)} health per block`], ['HealthOnEitrUse', v => `${fxNum(v)} health per ${cfg('HealthOnEitrUse', 'EitrPerTrigger', 100)} eitr spent, the shield's included`],
    ['EitrGainOnBlock', v => `${fxNum(v)} eitr per block`], ['PerfectDodgeGivesHealth', v => `${f1(hp * v / 100)} health per perfect dodge`], ['PerfectDodgeGivesStamina', v => `${f1(pool.st * v / 100)} stamina per perfect dodge`],
    ['PerfectDodgeGivesEitr', v => `${f1(pool.ei * v / 100)} eitr per perfect dodge`], ['PerfectDodgeGivesSpeed', v => `+${fxNum(v)}% speed for ${cfg('PerfectDodgeGivesSpeed', 'BuffDuration', 1)} s after a perfect dodge`],
    ['PerfectDodge', v => `+${fxNum(v)}% stamina regen per perfect dodge, up to ${cfg('PerfectDodge', 'MaxStacks', 5)} times`], ['DodgeBuff', v => `+${fxNum(v)}% damage for 10 s after a dodge`],
    ['AdrenalineIncreasesHealthRegen', v => `+${fxNum(v)}% health regen for ${f1(v * cfg('AdrenalineIncreasesHealthRegen', 'SecondsPerPercent', 0.5))} s when the trinket fires`]]
    .filter(([t]) => el(t)).map(([t, text]) => `<span class="res">${text(el(t))}</span>`).join(' ');
  return `<h2 style="margin-top:12px">Staying alive <span class="muted" style="font-weight:400">healing against damage; none of it is in HTD</span></h2>
    <div class="bar" style="margin-bottom:6px"><label>Your damage per hit ${condInput('damage', 10)}</label><label>Hits per second ${condInput('rate', 0.1)}</label>
      <label>Blood magic skill ${condInput('bloodMagic', 5, 100)}</label><label><input type="checkbox" data-cg="cond|resting" ${c.resting ? 'checked' : ''}> Resting</label></div>
    <div class="scroll"><table><thead><tr><th></th><th class="num">Now</th><th class="num">At low health</th><th></th></tr></thead><tbody>${rows.join('')}</tbody></table></div>
    <div class="note">Per event: ${events || 'nothing on this character'}</div>`;
}
function renderDefenseList(name) {
  const r = charRarity(), now = against(name), fold = list => { const s = [...new Set(list)]; return s.join(', '); };
  const slotName = k => ({ tower: 'tower shield', onehand: 'one-handed', twohand: 'two-handed', bow: 'bow', staff: 'elemental staff', bloodstaff: 'blood staff' })[k] || k;
  const TITLES = [['htd', 'Counted in HTD', 'yes'], ['avg', 'Chance to avoid', 'average only'], ['via', 'Eitr and slowdown behind the shields and armor', 'through eitr or slowdown'],
    ['sustain', 'Healing and dodge', 'no, see Staying alive'], ['block', 'Only when blocking', 'only when blocking, not in HTD'], ['other', 'Other', 'no']];
  let html = `<h2 style="margin-top:12px">All Epic Loot defenses <span class="muted" style="font-weight:400">the server's values at ${r}; the last column is how many hits you lose against ${esc(name)} without it</span></h2>
    <div class="scroll"><table class="defs"><thead><tr><th>Defense</th><th>Where</th><th>Step in the hit</th><th>Server values at ${r}</th><th class="num">Yours</th><th>In HTD</th><th class="num">Worth, hits</th></tr></thead><tbody>`;
  for (const [g, title, inHtd] of TITLES) {
    html += `<tr class="group"><td colspan="7">${title}</td></tr>`;
    for (const [t, fx] of Object.entries(ELD.fx)) if (fx.g === g) {
      const stones = {}, where = [], values = [];
      for (const [color, slots] of Object.entries(ELD.shards)) for (const [k, [type, v]] of Object.entries(slots)) if (type === t) (stones[color] ??= [[], v[r]])[0].push(slotName(k));
      if (fx.roll.length) { where.push('rolls on ' + fold(fx.roll.map(slotName))); values.push(fx.v[r] ? 'roll ' + fxRange(t, r) : `no roll at ${r}`); }
      for (const [color, [slots, v]] of Object.entries(stones)) { where.push(`${color} shardstone in ${fold(slots)}`); values.push(v == null ? `no ${color} at ${r}` : `shardstone ${fxVal(t, v)}`); }
      for (const [id, s] of Object.entries(ELD.sets)) for (const [n, type, v] of s.b) if (type === t) { where.push(`${id} set, ${n} pieces`); values.push(v[r] == null ? `no set at ${r}` : `set ${fxVal(t, v[r])}`); }
      const pieces = t === 'ModifyArmor' ? Object.entries(EL.piece).filter(([, v]) => v) : null;
      const mine = pieces ? pieces.map(([s, v]) => `${s} ${fxVal(t, v)}`).concat(EL.setArmor ? [`set ${EL.setArmor}%`] : []).join('<br>') : el(t) ? fxVal(t, el(t)) : '';
      let worth = '';
      if (mine && (g === 'htd' || g === 'via') && now?.v != null) { const w = against(name, t); worth = w?.v == null ? 'all' : (now.v - w.v).toFixed(1); }
      const off = (t === 'DayArmor' && EL.cond.night) || (t === 'DamageReductionAtNight' && !EL.cond.night);
      html += `<tr class="${mine ? 'pinnedrow' : ''}"><td>${esc(fx.n)}${fx.d ? `<div class="muted" style="font-size:11px">${esc(fx.d)}</div>` : ''}</td><td>${fx.none ? '<span class="muted">not obtainable on the server</span>' : where.join('<br>')}</td><td>${fx.st}</td>
        <td>${values.join('<br>')}</td><td class="num">${mine}</td><td>${off && mine ? 'yes, but not at this time of day' : t === 'Undying' ? 'shown as + hits' : inHtd}</td><td class="num">${worth}</td></tr>`;
    }
  }
  return html + '</tbody></table></div>';
}
// The resistance total as a bar: the design target as a mark, the cap at its own.
function resistBar(t) {
  const now = elResist(t), over = now > RESIST_TARGET + 1e-9, cap = elCap(t);
  return `<span class="rbar" title="Target ${RESIST_TARGET * 100}%, cap ${Math.round(cap * 100)}%"><i class="${over ? 'over' : ''}" style="width:${now * 100}%"></i><b style="left:${RESIST_TARGET * 100}%"></b><b class="cap" style="left:${cap * 100}%"></b></span>` +
    (over ? `<span class="res bad">above the ${RESIST_TARGET * 100}% target</span>` : '') + (elUncapped(t) > cap + 1e-9 ? '<span class="res">at the cap</span>' : '');
}
function renderCharacter() {
  const c = state.char, equipped = loadoutEquipped(), food = foodPick(state.serpent), def = defense(equipped, food), pool = pools(food), f = DATA.food_states[state.foodState];
  const sum = key => food.reduce((s, k) => s + DATA.foods[k][key], 0) * f;
  const extraOf = k => c.on ? state.el[k] || 0 : 0;
  const gearPart = (k, u) => { const v = el(k) - extraOf(k); return v ? `+${fxNum(v)}${u}` : ''; };
  const vit = (label, base, foodPart, addKey, pctKey, total, others) => `<tr><th>${label}</th><td class="num">${base}</td><td class="num">${f1(foodPart)}</td>
    <td>${[gearPart(addKey, ''), gearPart(pctKey, '%'), ...others.filter(el).map(k => `${esc(fxName(k))} ${fxVal(k, el(k))}`)].filter(Boolean).join(', ')}</td>
    <td>${elInput(addKey, label + ', extra flat')}</td><td>${elInput(pctKey, label + ', extra percent')} %</td><td class="num"><b>${Math.round(total)}</b></td></tr>`;
  let armorRows = '';
  for (const slot of BODY) {
    const e = equipped.find(x => x.key === slot), base = e ? pieceArmor(e.prefab, e.q) : 0, own = EL.piece[slot] || 0;
    armorRows += `<tr><th>${SLOT_LABEL[slot]}</th><td>${e ? esc(DATA.pieces[e.prefab].n) + ` <span class="muted">q${e.q}</span>` : '<span class="muted">—</span>'}</td>
      <td class="num">${f1(base)}</td><td class="num">${own - extraOf('ModifyArmor.' + slot) ? `+${fxNum(own - extraOf('ModifyArmor.' + slot))}%` : ''}</td><td>${elInput('ModifyArmor.' + slot, SLOT_LABEL[slot] + ' armor, extra percent')} %</td>
      <td class="num">${f1(base * (1 + own / 100))}</td></tr>`;
  }
  const seArmor = [...def.effects.keys()].map(k => DATA.effects[k]).filter(se => se.aa || se.am)
    .map(se => `${esc(se.n)} ${se.aa ? '+' + se.aa : ''}${se.am ? ' ×' + (1 + se.am).toFixed(2) : ''}`);
  const slow = slowdown(equipped, def.effects, false), every = ['DayArmor', 'ArmorFromMovementPenalty', 'ReduceArmorIncreaseDamage', 'ModifyArmorLowHealth'].filter(el)
    .map(k => `${esc(fxName(k))} ${fxVal(k, el(k))}`).concat(EL.setArmor ? [`set +${EL.setArmor}%`] : []);
  let resRows = '';
  for (const t of TYPES) {
    const taken = (1 - def.res[t]) * MOD[def.mods[t]], own = el(RESIST_EFFECT[t]) - extraOf(RESIST_EFFECT[t]);
    resRows += `<tr><th>${t}</th><td><span class="res ${RESIST.has(def.mods[t]) ? 'good' : WEAK.has(def.mods[t]) ? 'bad' : ''}">${def.mods[t]}</span></td>
      <td class="num">${own ? fxNum(own) + '%' : ''}</td><td>${elInput(RESIST_EFFECT[t], t + ' resistance, extra percent')} %</td><td class="num">${pct1(def.res[t])}</td><td>${resistBar(t)}</td>
      <td class="num"><span class="res ${taken < 1 ? 'good' : taken > 1 ? 'bad' : ''}"><b>${Math.round(taken * 100)}%</b></span></td></tr>`;
  }
  const name = targetName(), row = against(name), rar = charRarity(), above = ELD.rarities.indexOf(rar) - ELD.rarities.indexOf(biomeRarity(setBiome())) > 2;
  const mage = sum('e') > 0, set = c.elSet && ELD.sets[c.elSet.id];
  $('character').innerHTML = `
    <h2>Character <span class="muted" style="font-weight:400">${state.set ? esc(state.set) + ' · ' : ''}${bl(state.foodBiome)} food${state.serpent ? ' + serpent' : ''}, ${state.foodState === 'full' ? 'full' : 'refresh point'} · applies to every HTD on the page${c.on ? '' : ' once Epic Loot is turned on'}</span></h2>
    <div class="bar" id="profiles">
      <label>Profile <select data-cg="load" aria-label="Load a profile"><option value="">${state.profiles.length ? '— load —' : '— none saved —'}</option>${state.profiles.map((p, i) => `<option value="${i}" ${p.name === c.name ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}</select></label>
      <label>Name <input type="search" id="profName" maxlength="60" value="${esc(c.name || '')}" placeholder="${esc(`${bl(setBiome())} ${rar}`)}"></label>
      <button class="chip" data-cp="save">Save</button><button class="chip" data-cp="dup">Duplicate</button><button class="chip" data-cp="del" ${c.name ? '' : 'disabled'}>Delete</button>
      <button class="chip" data-cp="export">Export</button><button class="chip" data-cp="exportAll" ${state.profiles.length ? '' : 'disabled'}>Export all</button><button class="chip" data-cp="import">Import</button><input type="file" id="profFile" accept=".json,application/json" data-cg="import" hidden>
      <span id="profMsg" class="muted" role="status">${esc(charMsg)}</span></div>
    <h2 style="margin-top:12px">Epic Loot gear <span class="muted" style="font-weight:400">only what the server lets each piece have</span></h2>
    <div class="bar" style="margin-bottom:6px">
      <label>Rarity <select data-cg="rarityAll" aria-label="Rarity of every piece"><option value="">By biome (${biomeRarity(setBiome())})</option>${ELD.rarities.map(r => `<option ${r === c.rarity ? 'selected' : ''}>${r}</option>`).join('')}</select></label>
      ${above ? `<span class="res bad">More than 2 tiers above ${bl(setBiome())} (${biomeRarity(setBiome())})</span>` : ''}
      <span>Fill every piece: <button class="chip" data-cp="fill|low">Low roll</button> <button class="chip" data-cp="fill|average">Average roll</button> <button class="chip" data-cp="fill|max">Max roll</button></span>
      <label title="Empty shardstone sockets get a defensive stone too"><input type="checkbox" data-cg="fillShards" ${c.shards ? 'checked' : ''}> with shardstones</label>
      <button class="chip" data-cp="mageFood" title="One health food and two eitr foods">Mage food</button>
      <button class="chip" data-cp="clear">Clear Epic Loot</button></div>
    <div class="scroll"><table class="gear"><thead><tr><th>Slot</th><th>Item</th><th>Rarity</th><th>Effects</th><th>Shardstone</th></tr></thead><tbody>${gearRows()}
      <tr><th>Epic Loot set</th><td colspan="4"><select data-cg="elSet" aria-label="Epic Loot set"><option value="">— none —</option>${Object.entries(ELD.sets).map(([id, s]) => `<option ${id === c.elSet?.id ? 'selected' : ''}>${id}</option>`).join('')}</select>
        ${set ? `pieces <input type="number" min="0" max="${set.size}" data-cg="elPieces" value="${c.elSet.pieces}" aria-label="Set pieces worn"> ${set.b.map(([n, t, v]) => `<span class="res ${c.elSet.pieces >= n ? 'good' : ''}">${n}: ${esc(fxName(t))} ${fxVal(t, v[rar] ?? Object.values(v)[0])}</span>`).join('')}${set.b[0][2][rar] == null ? `<span class="res bad">sets do not drop at ${rar}</span>` : ''}` : ''}</td></tr>
    </tbody></table></div>
    <div class="note">Fill picks defenses first, as many as that rarity rolls: ${rar} ${rollCount(rar, 'low')} on a low roll, ${rollCount(rar, 'average')} on average, ${rollCount(rar, 'max')} at best. Real drops also spend rolls on other effects. ${mage ? 'With eitr food the first utility stone is Eitr shield and the next health regen.' : 'Without eitr food Eitr shield does nothing, so the first utility stone is health regen and the next shortens burning and poison; Mage food changes that.'} Slots of one kind never get the same stone from a fill, though two alike may be worn and add up.</div>
    ${renderPotions()}
    ${renderPowers()}
    <h2 style="margin-top:12px">Conditions</h2>
    <div class="bar"><div class="seg" id="dayNight"><button data-cp="night|0" class="${c.cond.night ? '' : 'on'}">Day</button><button data-cp="night|1" class="${c.cond.night ? 'on' : ''}">Night</button></div>
      <label title="Mages spend eitr on spells; this share is there for the shields when the fight starts">Usable eitr ${condInput('eitr', 5, 100)} %</label><label>Coins carried ${condInput('coins', 100)}</label>
      <label title="Weapons and shields are not in the loadout, so their slowdown is typed in">Slowdown from weapon and shield ${condInput('slow', 1, 100)} %</label>
      <span class="muted">Slowdown now ${pct1(slow)}${def.eitrMax ? ` · eitr for the shields ${Math.round(def.eitr)} of ${Math.round(def.eitrMax)}` : ''} · low health below ${pct1(def.lowAt ?? LOW_HEALTH)}</span></div>
    ${renderVersus(name)}
    <h2 style="margin-top:12px">Health, stamina, eitr</h2>
    <div class="scroll"><table>
      <thead><tr><th>Pool</th><th class="num">Base</th><th class="num">Food</th><th>From gear</th><th>Extra flat</th><th>Extra percent</th><th class="num">Total</th></tr></thead><tbody>
      ${vit('Health', 25, sum('h'), 'IncreaseHealth', 'PercentHealth', pool.hp, ['BulkUp', 'BloodDrinker', 'ConvertHealthToEitr'])}
      ${vit('Stamina', 50, sum('s'), 'IncreaseStamina', 'PercentStamina', pool.st, [])}
      ${vit('Eitr', 0, sum('e'), 'IncreaseEitr', 'PercentEitr', pool.ei, ['DartingThoughts', 'ConvertHealthToEitr', 'DeepWell', 'HeartyEitr', 'EnergeticEitr'])}
    </tbody></table></div>
    <h2 style="margin-top:12px">Armor</h2>
    <div class="scroll"><table>
      <thead><tr><th>Slot</th><th>Item</th><th class="num">Armor</th><th class="num">From gear</th><th>Extra</th><th class="num">With its own bonus</th></tr></thead><tbody>
      ${armorRows}
      <tr><th>Total</th><td colspan="4">${[seArmor.length ? 'Status effects: ' + seArmor.join(', ') : '', every.length ? 'Every piece: ' + every.join(', ') : ''].filter(Boolean).join(' · ') || '<span class="muted">nothing else</span>'}</td><td class="num"><b>${f1(def.armor)}</b>${def.low && f1(def.low.armor) !== f1(def.armor) ? `<br><small>${f1(def.low.armor)} at low health</small>` : ''}</td></tr>
    </tbody></table></div>
    <h2 style="margin-top:12px">Resistances <span class="muted" style="font-weight:400">damage taken = (1 − Epic Loot %) × gear and effect modifier, before armor. The mark at ${RESIST_TARGET * 100}% is the design target, the one at ${Math.round(elCap('blunt') * 100)}% the server's cap</span></h2>
    <div class="bar" style="margin-bottom:6px">
      <label>Physical (blunt, slash, pierce) <b>${fxNum(el(PDR))}%</b> · extra ${elInput(PDR, 'Physical resistance, extra percent')} %</label>
      <label>Elemental (fire, frost, lightning, poison, spirit) <b>${fxNum(el(EDR))}%</b> · extra ${elInput(EDR, 'Elemental resistance, extra percent')} %</label>
    </div>
    <div class="scroll"><table>
      <thead><tr><th>Type</th><th>Gear / effects</th><th class="num">Specific, from gear</th><th>Specific, extra</th><th class="num">Epic Loot total</th><th></th><th class="num">Damage taken</th></tr></thead><tbody>${resRows}</tbody></table></div>
    <div class="bar" style="margin-top:8px"><label>Avoid damage, extra ${elInput('AvoidDamageTaken', 'Avoid damage, extra percent')} %</label><label>Damage reduction at night, extra ${elInput('DamageReductionAtNight', 'Damage reduction at night, extra percent')} %</label>
      <label>Eitr shield, extra ${elInput('EitrShield', 'Eitr shield, extra percent')} %</label></div>
    ${renderSustain(pool, def, row)}
    ${renderDefenseList(name)}
    <div class="note">HTD plays the hits out one by one: eitr and coins drain, eitr comes back between hits at the attack's own pace, low-health armor switches on, then health runs out. Poison is left out of HTD but the shields still pay for it.
      Eitr regen is ${EITR_REGEN}/s at full and ${EITR_REGEN * 2}/s when empty, ${EITR_DELAY} s after eitr was last used (Player prefab in the ripped game files; the code default of 5/s is overridden there), and 0 while attacking or dodging, which HTD does not know. Below 100% usable eitr it only refills to that share.
      An avoided hit is never counted in HTD, so avoid cannot hide a one-shot.</div>`;
}

// ---- presses and edits on the sheet (data-cp = button, data-cg = field) ----
let charMsg = '';
function download(name, data) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
const fileName = s => s.replace(/[^\w-]+/g, '-').toLowerCase() || 'profile';
const typedName = () => $('profName')?.value.trim().slice(0, 60) || `${bl(setBiome())} ${charRarity()}`;
function charPress(t) {
  const c = state.char, [act, a, b] = t.dataset.cp.split('|');
  charMsg = '';
  if (act === 'toggle') c.on = !c.on;
  else if (act === 'night') c.cond.night = a === '1';
  else if (act === 'drop') c.gear[a].effects.splice(+b, 1);
  else if (act === 'fill') { c.gear = fillGear(a, { rarity: charRarity(), gear: c.gear, mage: foodPick(state.serpent).some(k => DATA.foods[k].e > 0), shards: c.shards, count: state.slotCount }); c.on = true; }
  else if (act === 'dropSlot') dropSlot(a);
  else if (act === 'dropPotion') c.potions = c.potions.filter(k => k !== a);
  else if (act === 'mageFood') state.foodProfiles[profileKey(state.serpent)] = mageFoods(state.foodBiome);
  else if (act === 'clear') { c.gear = {}; c.elSet = null; state.el = {}; }
  else if (act === 'save') {
    const name = typedName();
    if (name !== c.name && state.profiles.some(p => p.name === name) && !confirm(`Replace the saved profile "${name}"?`)) return;
    saveProfile(snapshot(name)); c.name = name; charMsg = 'Saved in this browser';
  } else if (act === 'dup') { const name = freeName(`${typedName()} copy`); saveProfile(snapshot(name)); c.name = name; charMsg = `Now editing ${name}`; }
  else if (act === 'del') { if (!c.name || !confirm(`Delete the profile "${c.name}"?`)) return; state.profiles = state.profiles.filter(p => p.name !== c.name); c.name = null; charMsg = 'Deleted; the character stays on the page'; }
  else if (act === 'export') { const p = snapshot(typedName()); download(`valbalance-${fileName(p.name)}.json`, p); return; }
  else if (act === 'exportAll') { download('valbalance-profiles.json', state.profiles); return; }
  else if (act === 'import') { $('profFile').click(); return; }
  render();
}
function importProfiles(text) {
  let raw;
  try { raw = JSON.parse(text); } catch (e) { charMsg = 'Not a JSON file'; return; }
  const problems = [], list = (Array.isArray(raw) ? raw : [raw]).map(p => cleanProfile(p, problems)).filter(Boolean);
  if (!list.length) { charMsg = 'No profile in this file'; return; }
  for (const p of list) { p.name = freeName(p.name); saveProfile(p); }
  loadProfile(list[0]);
  charMsg = `Imported ${list.map(p => p.name).join(', ')}${problems.length ? `. Left out: ${problems.join('; ')}` : ''}`;
}
// A value keeps its place in the roll range when the rarity changes.
function setRarity(g, slot, rarity) {
  for (const e of g.effects) {
    const from = ELD.fx[e.type].v[g.rarity], to = ELD.fx[e.type].v[rarity];
    if (from && to) e.value = fxNum(from[1] > from[0] ? to[0] + (to[1] - to[0]) * (e.value - from[0]) / (from[1] - from[0]) : to[0]);
  }
  g.rarity = rarity;
}
function charChange(t) {
  const c = state.char, [act, a, b] = t.dataset.cg.split('|');
  charMsg = '';
  if (act === 'import') {
    const file = t.files?.[0];
    if (file) file.text().then(text => { importProfiles(text); render(); });
    return;
  }
  if (act === 'load') { if (t.value !== '') loadProfile(state.profiles[+t.value]); }
  else if (act === 'target') c.target = t.value;
  else if (act === 'addPotion') { if (Object.hasOwn(DATA.potions, t.value) && !c.potions.includes(t.value)) c.potions.push(t.value); }
  else if (act === 'power') c.powers = Object.keys(DATA.powers).filter(k => k === a ? t.checked : c.powers.includes(k));
  else if (act === 'addSlot') { if (Object.hasOwn(SLOT_MIN, t.value) && state.slotCount[t.value] < SLOT_MAX[t.value]) state.slotCount[t.value]++; }
  else if (act === 'fillShards') c.shards = t.checked;
  else if (act === 'rarityAll') { c.rarity = t.value || null; for (const [slot, g] of Object.entries(c.gear)) setRarity(g, slot, charRarity()); }
  else if (act === 'rarity') {
    if (!t.value) delete c.gear[a];
    else if (c.gear[a]) setRarity(c.gear[a], a, t.value);
    else c.gear[a] = { rarity: t.value, effects: [], shard: null, ...(KINDS[a] ? { kind: kindOf(a) } : {}) };
  } else if (act === 'kind') c.gear[a].kind = t.value;
  else if (act === 'add') { const v = t.value && ELD.fx[t.value].v[c.gear[a].rarity]; if (v) c.gear[a].effects.push({ type: t.value, value: fxNum((v[0] + v[1]) / 2) }); }
  else if (act === 'value') c.gear[a].effects[+b].value = num(t.value, 0, 1000, 0);
  else if (act === 'shard') c.gear[a].shard = t.value || null;
  else if (act === 'elSet') c.elSet = t.value ? { id: t.value, pieces: ELD.sets[t.value].size } : null;
  else if (act === 'elPieces') c.elSet.pieces = Math.round(num(t.value, 0, ELD.sets[c.elSet.id].size, 0));
  else if (act === 'cond') c.cond = cleanCond({ ...c.cond, [a]: t.type === 'checkbox' ? t.checked : t.value });
  render();
}

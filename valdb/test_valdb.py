"""valdb tests. Synthetic data only; no game or mod install needed.

    python -m unittest valdb.test_valdb
"""
import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path

import yaml

from valdb import armory, conversions, damage, dots, epicloot, importer, stars, timing, ttd, ttk

ZERO = {k: 0.0 for k in ('damage', 'blunt', 'slash', 'pierce', 'chop', 'pickaxe',
                         'fire', 'frost', 'lightning', 'poison', 'spirit')}
MAGICEFFECTS = {'MagicItemEffects': [
    {'Type': t, 'DisplayText': '', 'Requirements': {},
     'ValuesPerRarity': {r: {'MinValue': 10, 'MaxValue': 20, 'Increment': 1} for r in epicloot.RARITIES}}
    for t in ('ModifyDamage', 'AddPoisonDamage', 'AddFireDamage', 'AddBluntDamage', 'AddSlashingDamage',
              'AddPiercingDamage', 'AddFrostDamage', 'AddLightningDamage', 'AddSpiritDamage', 'ModifyArmor')]}
SHARDSTONES = {'Shards': {'DarkGreen': {'Category': 'Dark', 'Rarities': list(epicloot.RARITIES), 'TypeEffects': {
    'MeleeWeapon': {'EffectType': 'AddPoisonDamage', 'ValuesPerRarity': {'Ancient': 60}}}}}}


def item(item_type, skill='None', **stats):
    record = {'name_token': '$x', 'item_type': item_type, 'skill': skill, 'max_quality': 4,
              'damage': dict(ZERO), 'damage_per_level': dict(ZERO), 'attack': None, 'food': None,
              'armor': 0, 'armor_per_level': 0, 'source': 'vanilla'}
    for key, value in stats.items():
        if key in ('damage', 'damage_per_level'):
            record[key].update(value)
        else:
            record[key] = value
    return record


ITEMS = {
    'Sledge': item('TwoHandedWeapon', 'Clubs', damage={'blunt': 100}, damage_per_level={'blunt': 10},
                   attack={'animation': 'swing', 'stamina': 20, 'damage_multiplier': 1.0}),
    'Helm': item('Helmet', armor=20, armor_per_level=2),
    'Lamp': item('Utility', armor=10, armor_per_level=1),
    'Stew': item('Consumable', food={'health': 80, 'stamina': 26, 'eitr': 0, 'regen': 4, 'burn_time': 1800}),
}


class EpicLootTest(unittest.TestCase):
    def setUp(self):
        self.db = epicloot.EpicLootDB(MAGICEFFECTS, SHARDSTONES)

    def test_build_round_trips_and_validates(self):
        text = epicloot.build_magic_item(
            'Ancient', [epicloot.build_effect(self.db, 'ModifyDamage', 'Ancient', 18)], 'Test',
            sockets=[epicloot.build_socket(self.db, 'DarkGreen_Ancient_ShardStone', 'MeleeWeapon'),
                     epicloot.build_socket(self.db, 'DarkGreen_Ancient_ShardStone', 'MeleeWeapon', 0.5)])
        magic = epicloot.decode(text)
        self.assertEqual(epicloot.encode(magic), text)
        self.assertEqual(magic['Sockets'][1]['Effect']['EffectValue'], 30.0)
        totals, findings = epicloot.validate(self.db, magic, ITEMS['Sledge'])
        self.assertEqual(totals, {'ModifyDamage': 18.0, 'AddPoisonDamage': 90.0})
        self.assertEqual(findings, [])

    def test_out_of_range_and_unknown_are_warnings_not_errors(self):
        magic = epicloot.decode(epicloot.build_magic_item('Ancient', [
            epicloot.effect('ModifyDamage', 25), epicloot.effect('Onslaught', 3)], 'Test'))
        _, findings = epicloot.validate(self.db, magic, ITEMS['Sledge'])
        self.assertEqual([f['level'] for f in findings], ['warning', 'warning'])

    def test_wrong_shard_value_is_flagged(self):
        socket = epicloot.build_socket(self.db, 'DarkGreen_Ancient_ShardStone', 'MeleeWeapon')
        socket['Effect']['EffectValue'] = 99.0
        magic = epicloot.decode(epicloot.build_magic_item('Ancient', [], 'Test', sockets=[socket]))
        _, findings = epicloot.validate(self.db, magic, ITEMS['Sledge'])
        self.assertIn('shardstones.json gives AddPoisonDamage 60', findings[0]['message'])

    def test_etched_runestone_bonus_is_a_note(self):
        socket = {'Version': 2, 'Effect': epicloot.effect('ModifyArmor', 21.6),
                  'SourcePrefab': 'EtchedRunestoneAncient', 'SourceRarity': 5, 'ShardType': 97, 'StackMultiplier': 1.0}
        magic = epicloot.decode(epicloot.build_magic_item('Ancient', [], 'Test', sockets=[socket]))
        _, findings = epicloot.validate(self.db, magic, ITEMS['Helm'])
        self.assertEqual(findings[0]['level'], 'note')

    def test_build_effect_rejects_out_of_range(self):
        with self.assertRaises(ValueError):
            epicloot.build_effect(self.db, 'ModifyDamage', 'Magic', 50)


class NecroticFireTest(unittest.TestCase):
    def test_converts_highest_physical_into_fire_and_poison(self):
        out, change = conversions.necrotic_fire({'blunt': 200.0, 'slash': 50.0, 'fire': 10.0, 'poison': 0.0}, 1.2)
        self.assertEqual(out['blunt'], 0.0)
        self.assertEqual(out['slash'], 50.0)  # only the highest physical type converts
        self.assertAlmostEqual(out['fire'], 250.0)  # 10 + 240
        self.assertAlmostEqual(out['poison'], 240.0)
        self.assertEqual(change['converted'], 'blunt')

    def test_no_shard_or_no_physical_changes_nothing(self):
        damage = {'blunt': 0.0, 'fire': 30.0}
        self.assertEqual(conversions.necrotic_fire(damage, 0)[0], damage)
        self.assertEqual(conversions.necrotic_fire(damage, 1.2), (damage, None))

    def test_fader_shard_socket_validates(self):
        shards = copy.deepcopy(SHARDSTONES)
        shards['Shards']['Fader'] = {'Category': 'Boss', 'Rarities': ['Mythic', 'Ancient'], 'TypeEffects': {},
                                     'UniformEffect': {'EffectType': 'NecroticFire',
                                                       'ValuesPerRarity': {'Mythic': 1.0, 'Ancient': 1.2}}}
        db = epicloot.EpicLootDB(MAGICEFFECTS, shards)
        socket = epicloot.build_socket(db, 'Fader_Ancient_ShardStone', 'Legs')
        self.assertEqual(socket['Effect'], {'Version': 1, 'EffectValue': 1.2, 'EffectType': 'NecroticFire'})
        magic = epicloot.decode(epicloot.build_magic_item('Ancient', [], 'Legs', sockets=[socket]))
        totals, findings = epicloot.validate(db, magic, ITEMS['Helm'])
        self.assertEqual((totals, findings), ({'NecroticFire': 1.2}, []))


class StagedDamageTest(unittest.TestCase):
    @staticmethod
    def weapon(**base):
        return {'quality': 1, 'base_damage': base, 'per_quality': {}, 'attack_damage_multiplier': 1.0,
                'damage_per_missing_hp': 0.0}

    def test_physical_mod_then_convert(self):
        # 100 blunt, ModifyPhysical 10%, 100% conversion -> 110 fire and 110 poison, no blunt
        out = damage.hit(self.weapon(blunt=100), {'ModifyPhysicalDamage': 10, 'NecroticFire': 1.0})['damage']
        self.assertAlmostEqual(out['blunt'], 0)
        self.assertAlmostEqual(out['fire'], 110)
        self.assertAlmostEqual(out['poison'], 110)

    def test_elemental_mod_applies_after_conversion(self):
        out = damage.hit(self.weapon(blunt=100),
                         {'ModifyPhysicalDamage': 10, 'NecroticFire': 1.0, 'ModifyElementalDamage': 20})['damage']
        self.assertAlmostEqual(out['fire'], 132)
        self.assertAlmostEqual(out['poison'], 132)

    def test_modify_damage_does_not_double_dip_on_converted_damage(self):
        effects = {'ModifyDamage': 10, 'ModifyPhysicalDamage': 10, 'ModifyElementalDamage': 20, 'NecroticFire': 1.0}
        out = damage.hit(self.weapon(blunt=100, fire=50), effects)['damage']
        # blunt 100 x (1 + .1 + .1) = 120 -> converted 120 fire/poison x (1 + .2) = 144 each
        # native fire 50 x (1 + .2 + .1) = 65
        self.assertAlmostEqual(out['fire'], 144 + 65)
        self.assertAlmostEqual(out['poison'], 144)

    def test_modify_damage_alone_counts_once_everywhere(self):
        out = damage.hit(self.weapon(blunt=100, poison=40), {'ModifyDamage': 25})['damage']
        self.assertAlmostEqual(out['blunt'], 125)
        self.assertAlmostEqual(out['poison'], 50)


class DotTest(unittest.TestCase):
    def test_fire_5s_poison_15s(self):
        hit = {'blunt': 0.0, 'fire': 100.0, 'poison': 300.0}
        plan = dots.schedule(hit)
        self.assertEqual(plan['fire'], {'total': 100.0, 'seconds': 5.0, 'per_second': 20.0})
        self.assertEqual(plan['poison'], {'total': 300.0, 'seconds': 15.0, 'per_second': 20.0})
        self.assertAlmostEqual(dots.dealt_by(hit, 1), 40)    # 20 fire + 20 poison
        self.assertAlmostEqual(dots.dealt_by(hit, 5), 200)   # all fire + 100 poison
        self.assertAlmostEqual(dots.dealt_by(hit, 15), 400)  # everything
        self.assertAlmostEqual(dots.dealt_by(hit, 60), 400)

    def test_fire_adds_remaining_and_restarts_timer(self):
        rows = dots.timeline([(0, {'fire': 100.0}), (1, {'fire': 100.0})], [1, 6, 20])
        self.assertAlmostEqual(rows[0]['dealt']['fire'], 20)       # 80 left at the second hit
        self.assertAlmostEqual(rows[0]['remaining']['fire'], 180)  # 180 total, ticking 36/s
        self.assertAlmostEqual(rows[1]['dealt']['fire'], 200)      # done 5 s after the second hit
        self.assertAlmostEqual(rows[2]['total'], 200)

    def test_spirit_stacks_like_fire(self):
        rows = dots.timeline([(0, {'spirit': 100.0}), (1, {'spirit': 100.0})], [2])
        self.assertAlmostEqual(rows[0]['dealt']['spirit'], 20 + 36)

    def test_poison_only_replaced_by_stronger(self):
        weaker = dots.timeline([(0, {'poison': 150.0}), (5, {'poison': 90.0})], [5, 15])
        self.assertAlmostEqual(weaker[0]['remaining']['poison'], 100)  # 90 < 100 left: ignored
        self.assertAlmostEqual(weaker[1]['total'], 150)                # original timer ends at 15 s
        stronger = dots.timeline([(0, {'poison': 150.0}), (5, {'poison': 120.0})], [5, 20, 30])
        self.assertAlmostEqual(stronger[0]['remaining']['poison'], 120)  # replaced, not added
        self.assertAlmostEqual(stronger[1]['total'], 50 + 120)          # new 15 s timer ends at 20 s
        self.assertAlmostEqual(stronger[2]['total'], 170)


class TimingTest(unittest.TestCase):
    def write(self, folder, rows):
        path = Path(folder) / 't.csv'
        path.write_text('animation,animSetSpeed,chain_level,anim_speed,delta_ms,delta_s,breakpoint,pct_inc_over_last_bp\n'
                        + ''.join(f'{a},{s},{c},1,0,{d},0,\n' for a, s, c, d in rows), encoding='utf-8')
        return path

    def test_median_per_step_last_step_doubles_and_other_speeds_ignored(self):
        with tempfile.TemporaryDirectory() as folder:
            table = timing.load(self.write(folder, [
                ('battleaxe_attack', 'default', '0', 0.8), ('battleaxe_attack', 'default', '0', 0.9),
                ('battleaxe_attack', 'default', '0', 5.0), ('battleaxe_attack', 'default', '1', 1.0),
                ('battleaxe_attack', 'default', '2', 1.3), ('battleaxe_attack', '1.4', '2', 0.1),
                ('swing_sledge', 'default', '0', 2.2)]))
        axe = table['battleaxe_attack']
        self.assertEqual([h['delay_s'] for h in axe['hits']], [0.9, 1.0, 1.3])
        self.assertEqual([h['multiplier'] for h in axe['hits']], [1.0, 1.0, 2.0])
        self.assertAlmostEqual(axe['cycle_s'], 3.2)
        self.assertEqual(table['swing_sledge']['hits'][0]['multiplier'], 1.0)  # single hit: no bonus

    def test_split_chain_steps_share_the_last_step_bonus(self):
        with tempfile.TemporaryDirectory() as folder:
            table = timing.load(self.write(folder, [('dualaxes', 'default', c, 0.5)
                                                    for c in ('0', '1', '2a', '2b', '3a', '3b')]))
        self.assertEqual([h['multiplier'] for h in table['dualaxes']['hits']], [1, 1, 1, 1, 2, 2])  # 8x per combo

    def test_bows_have_no_timing(self):
        out = timing.for_record({'attack': {'animation': 'bow_fire'}}, table={})
        self.assertEqual(out['primary']['note'], timing.NOT_TIMED)


class StarsTest(unittest.TestCase):
    CFG = {'EnemyHealthMultiplier': 1.0, 'EnemyDamageLevelMultiplier': 0.25, 'BossEnemyHealthMultiplier': 0.3,
           'BossEnemyDamageMultiplier': 0.25, 'MaxLevel': 20, 'MaxBossLevel': 10}

    def settings(self):
        return stars.StarSettings({
            'biomeConfiguration': {'All': {'DamageRecievedModifiers': {'Poison': 1.5}},
                                   'AshLands': {'CustomCreatureLevelUpChance': {1: 100, 2: 100, 3: 100, 4: 50},
                                                'biomeMaxLevelOverride': 10}},
            'creatureConfiguration': {'Charred_Melee': {'customCreatureLevelUpChance': {1: 100}},
                                      'Dummy': {'creatureBaseValueModifiers': {'BaseHealth': 1.05, 'BaseDamage': 0.95},
                                                'creaturePerLevelValueModifiers': {'HealthPerLevel': 0.3,
                                                                                   'DamagePerLevel': 0.05}}},
            'defaultCreatureLevelUpChance': {1: 20, 2: 10}}, self.CFG)

    def test_floor_is_the_unbroken_run_of_100(self):
        self.assertEqual(stars.floor_from_table({1: 100, 2: 100, 3: 10, 4: 1}), 2)
        self.assertEqual(stars.floor_from_table({1: 20, 2: 100}), 0)
        s = self.settings()
        self.assertEqual(s.floor_stars('Asksvin', 'AshLands', 100), (3, 'biome'))
        self.assertEqual(s.floor_stars('Charred_Melee', 'AshLands', 100), (3, 'biome'))  # {1: 100} cannot lower it
        self.assertEqual(s.floor_stars('Charred_Melee', 'Meadows', 100), (1, 'creature'))  # but can raise it
        self.assertEqual(s.floor_stars('Boar', 'Meadows', 100), (0, 'default'))
        self.assertEqual(s.max_stars('Asksvin', 'AshLands', False), 10)  # caps are stars: max level = cap + 1

    def test_reachable_max_stars_walks_table_plus_distance_band(self):
        s = stars.StarSettings({'BiomeConfiguration': {'All': {'DistanceScaleModifier': 1.5},
                                                       'Swamp': {'CustomCreatureLevelUpChance': {1: 40, 2: 10, 3: 3},
                                                                 'BiomeMaxLevelOverride': 8}},
                                'CreatureConfiguration': {'Boss': {'DistanceScaleModifier': 0, 'CreatureMaxLevelOverride': 5,
                                                                   'CustomCreatureLevelUpChance': {1: 100, 2: 5}}},
                                'EnableDistanceLevelBonus': True,
                                'DistanceLevelBonus': {750: {1: 0, 2: 0, 3: 1}, 9100: {1: 1, 2: 1, 3: 1, 4: 1, 5: 1, 6: 1}}},
                               {'EnemyHealthMultiplier': 1, 'EnemyDamageLevelMultiplier': 0.25, 'BossEnemyHealthMultiplier': 0.3,
                                'BossEnemyDamageMultiplier': 0.25, 'MaxLevel': 20, 'MaxBossLevel': 10,
                                'EnableDistanceLevelScalingBonus': True})
        self.assertEqual(s.reachable_max_stars('Draugr', 'Swamp', False), (5, 9100))  # keys up to level 6
        # Modifier 0 still adds the band's keys, at chance 0: level 3 is the walk's last stop.
        self.assertEqual(s.reachable_max_stars('Boss', 'Swamp', True), (2, 750))

    def test_middle_of_the_road_baseline_counts_chances_of_10_or_more(self):
        self.assertEqual(stars.floor_from_table({1: 40, 2: 10, 3: 3}, 10), 2)
        self.assertEqual(stars.floor_from_table({1: 10, 2: 5}, 10), 1)
        s = self.settings()
        self.assertEqual(s.floor_stars('Asksvin', 'AshLands'), (4, 'biome'))   # default is 10%: 100,100,100,50
        self.assertEqual(s.floor_stars('Boar', 'Meadows'), (2, 'default'))     # default table {1: 20, 2: 10}

    def test_dumpdiff_reports_added_removed_and_changed_fields(self):
        from valdb import dumpdiff
        before = {'A': {'armor': {'armor': 10}, 'resistances': [{'type': 'Frost', 'modifier': 'Resistant'}]},
                  'Gone': {'name': 'x'}}
        after = {'A': {'armor': {'armor': 12}, 'resistances': []}, 'SE_New_DO': {'name': 'y'}}
        result = dumpdiff.diff(before, after)
        self.assertEqual(result['added'], ['SE_New_DO'])
        self.assertEqual(result['removed'], ['Gone'])
        self.assertEqual(result['changed'], {'A': {'armor.armor': [10, 12],
                                                   'resistances': [[{'type': 'Frost', 'modifier': 'Resistant'}], []]}})

    def test_armorview_builds_from_the_committed_scrape(self):
        from valdb import armorview
        data = armorview.build('s9')
        iron = data['sets']['swamp-iron']
        self.assertEqual(iron['b'], 'Swamp')
        self.assertEqual(data['pieces'][iron['p']['chest']]['slot'], 'chest')
        self.assertEqual(data['foods']['SerpentStew']['b'], 'serpent')
        self.assertTrue(data['effects']['Wet']['r'])
        self.assertIn('Greydwarf', data['creatures'])

    def test_world_rings_weight_the_distance_bands(self):
        world = stars.World(20000, [
            {'biome': 'ashlands', 'minDistance': 1.2, 'maxDistance': 1.6, 'centerY': 0.4},
            {'biome': 'plains', 'minDistance': 0.3, 'maxDistance': 0.8, 'amount': 0.6},
            {'biome': 'blackforest', 'minDistance': 0.06, 'maxDistance': 0.6, 'amount': 0.6},
            {'biome': 'blackforest', 'minDistance': 0.5}, {'biome': 'meadows'}])
        bands = [0, 5000, 9100]
        self.assertEqual(world.ranges('Meadows'), [(0, 10000)])            # the open blackforest entry ends it
        self.assertAlmostEqual(world.band_weights('Meadows', bands)[0], 0.25)       # 5000^2 / 10000^2
        self.assertAlmostEqual(world.band_weights('Meadows', bands)[2], 1 - 0.8281)
        self.assertAlmostEqual(world.band_weights('AshLands', bands)[2], 1)         # off centre, past the last band
        self.assertAlmostEqual(world.band_weights('Mountain', bands)[0], 1 / 16)    # not configured: whole world
        for biome in ('Meadows', 'BlackForest', 'Plains', 'AshLands', 'Mountain'):
            self.assertAlmostEqual(sum(world.band_weights(biome, bands)), 1)
        self.assertEqual(stars.World.load(Path('nowhere')).ranges('Meadows'), [(0, 10000)])   # vanilla radius

    def test_typical_star_chances(self):
        chances = [(0, {0: 80.0, 1: 20.0}), (5000, {1: 70.0, 2: 30.0})]
        typical = stars.typical_chances(chances, [0.25, 0.75])
        self.assertAlmostEqual(typical[1], 57.5)                           # 20 x 0.25 + 70 x 0.75
        self.assertEqual(stars.most_common(typical), 1)
        self.assertEqual(stars.most_common({2: 40.0, 1: 40.0, 0: 20.0}), 1)          # tie: the lower star

    def test_nova_base_and_availability(self):
        row = lambda source, **d: {'equipment_source': source, 'item': source, 'base_damage': {'m_' + k: v for k, v in d.items()}}
        # Surtling: 10 blunt + 40 fire at half = 30. Chop is not counted.
        self.assertEqual(stars.nova_base({'a': row('m_defaultItems[0]', blunt=10, fire=40, chop=99)}), (30, 'default'))
        # Slot 0 has no attack: (90 + 60) / 3 items.
        self.assertEqual(stars.nova_base({'a': row('m_defaultItems[1]', pierce=90), 'b': row('m_defaultItems[2]', pierce=60)}), (50, 'gaps'))
        # Weapon in hand: elements whole, poison / 6, averaged over the random weapons.
        self.assertEqual(stars.nova_base({'a': row('m_randomWeapon[0]', slash=20), 'b': row('m_randomWeapon[1]', fire=30, poison=60)}), (30, 'random'))
        self.assertEqual(stars.nova_base({}), (0, 'none'))
        self.assertEqual(stars.nova_base({'a': row('m_defaultItems[0]', blunt=900)})[0], 500)
        nova = {'Config': {'BasePower': 2, 'PerlevelPower': 0.1}}
        s = stars.StarSettings({'CreatureConfiguration': {'Surtling': {'RequiredModifiers': {'FireNova': 'Minor'}}}},
                               {**self.CFG, 'MaxMinorModifiersPerCreature': 3.0, 'MaxMinorModifiersPerBoss': 0.0},
                               {'MinorModifiers': {'FireNova': nova, 'FrostNova': {**nova, 'UnallowedCreatures': ['Hare']}}})
        self.assertEqual(s.nova_power()['FireNova'], [2, 0.1])
        self.assertEqual(s.novas('Surtling', 'Swamp', 5), {'FireNova': 0, 'FrostNova': 2})   # the required one takes a star
        self.assertEqual(s.novas('Hare', 'Meadows', 5), {'FireNova': 1})
        self.assertEqual(s.novas('Boar', 'Meadows', 0), {})                # no star, no roll
        self.assertEqual(s.novas('Bonemass', 'Swamp', 5, boss=True), {})

    def test_armorview_star_odds_and_novas(self):
        from valdb import armorview
        data = armorview.build('s9')
        for biome, weights in data['band_weights'].items():
            self.assertEqual(len(weights), len(data['bands']))
            self.assertAlmostEqual(sum(weights), 1, msg=biome)
        for name, c in data['creatures'].items():
            self.assertEqual(len(c['typ']), len(c['by']))
            self.assertAlmostEqual(sum(c['typ']), 100, places=2, msg=name)
        self.assertEqual(data['creatures']['Surtling']['nova'][:2], [30, 'default'])

    def test_armorview_stages_before_and_after_the_overrides(self):
        from valdb import armorview, tune
        se = 'SE_CrusaderArmor_DO'
        dump = armorview.DUMPS / 's9' / 'ObjectDBStatusEffects.yaml'
        if not dump.is_file() or se not in tune.load_overrides()['statusEffects']:
            self.skipTest('needs the s9 scrape and the server RecipeManager overrides')
        data = armorview.build('s9')
        original, no_armor = (data['stages'][k]['effects'][se] for k in ('original', 'noArmor'))
        self.assertIn(['slash', 'Resistant'], original['r'])
        self.assertEqual(original['am'], 0)
        self.assertEqual((no_armor['r'], no_armor['am']), ([], 0))
        self.assertEqual(data['effects'][se]['r'], [])
        # Armor sits on whichever effects the tuning picks; every one must be gone from the noArmor stage.
        tuned = [k for k, e in tune.load_overrides()['statusEffects'].items() if e.get('armor') and k in data['effects']]
        self.assertTrue(all(data['effects'][k]['am'] or data['effects'][k]['aa'] for k in tuned))
        self.assertTrue(all(data['stages']['noArmor']['effects'][k]['am'] == data['stages']['original']['effects'][k]['am'] for k in tuned))
        self.assertLessEqual(set(data['stages']['original']['pieces']), set(data['pieces']))
        self.assertTrue(all(len(a) == 3 for c in data['creatures'].values() for a in c['atk']))

    def test_tune_adds_a_status_effect_once(self):
        from valdb import tune
        changes = {'items': {'Helm': {'setBonus': {'name': 'S', 'size': 3, 'statusEffect': 'SE_New'}}},
                   'statusEffects': {'SE_New': {'action': 'Add', 'name': 'New', 'armor': {'multiplier': 0.15}},
                                     'SE_Old': {'armor': {'multiplier': 0.15}}}}
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()):
            path = Path(folder) / 'StatusEffects.yaml'
            path.write_text('# header\nstatusEffects:\n  mine:\n    action: Modify\n    prefab: SE_Old\n    resistances: []\n')
            tune.apply_to(folder, changes)
            first = path.read_text()
            tune.apply_to(folder, changes)
            self.assertEqual(path.read_text(), first)
            self.assertTrue(first.startswith('# header\n'))
            loaded = tune.load_overrides(folder)
            self.assertEqual(loaded['addedEffects'], {'SE_New': {'action': 'Add', 'prefab': 'SE_New', 'name': 'New',
                                                                 'armor': {'multiplier': 0.15}}})
            self.assertEqual(loaded['statusEffects'], {'SE_Old': {'action': 'Modify', 'prefab': 'SE_Old', 'resistances': [],
                                                                  'armor': {'multiplier': 0.15}}})
            self.assertEqual(loaded['items']['Helm']['setBonus']['size'], 3)
            # A later tweak without an action edits the Add entry, whatever it is called.
            path.write_text(first.replace('  SE_New:', '  renamed:'))
            tune.apply_to(folder, {'statusEffects': {'SE_New': {'armor': {'multiplier': 0.2}}}})
            loaded = tune.load_overrides(folder)
            self.assertEqual(loaded['addedEffects']['SE_New']['armor'], {'multiplier': 0.2})
            self.assertNotIn('SE_New', loaded['statusEffects'])

    def test_food_health_by_state(self):
        from valdb import spec
        items = {'F': {'food': {'health': 50.0, 'stamina': 10.0}}}
        full = spec.build({'name': 'x', 'foods': [{'prefab': 'F'}]}, items)
        self.assertAlmostEqual(full['totals']['health_before_effects'], 25 + 50)
        refresh = spec.build({'name': 'x', 'foods': [{'prefab': 'F'}]}, items, food_state='refresh')
        self.assertAlmostEqual(refresh['totals']['health_before_effects'], 25 + 50 * 0.5 ** 0.3)
        with self.assertRaises(ValueError):
            spec.build({'name': 'x', 'foods': []}, items, food_state='half')

    def test_scaling_matches_sls_formulas(self):
        s = self.settings()
        plain = s.scaling('Asksvin', 'AshLands', 3)
        self.assertAlmostEqual(plain['health_multiplier'], 4.0)    # 1 + 1.0 x 3
        self.assertAlmostEqual(plain['damage_multiplier'], 1.75)   # 1 + 0.25 x 3
        self.assertEqual(plain['damage_received']['poison'], 1.5)  # biome 'All'
        boss = s.scaling('Fader', 'AshLands', 3, boss=True)
        self.assertAlmostEqual(boss['health_multiplier'], 1.9)
        dummy = s.scaling('Dummy', None, 2)
        self.assertAlmostEqual(dummy['health_multiplier'], 1.05 + 0.6)
        self.assertAlmostEqual(dummy['damage_multiplier'], 1.1 * 0.95)


class TtkTest(unittest.TestCase):
    def test_immediate_hits(self):
        fight = ttk.simulate(100, [(1.0, {'blunt': 30.0})])
        self.assertEqual((fight['hits'], fight['killed_by']), (4, 'hit'))
        self.assertAlmostEqual(fight['seconds'], 4.0)

    def test_burn_finishes_between_hits_with_stacking(self):
        # Hit at 1 s: 100 fire (20/s). Hit at 2 s: 80 left + 100 = 180 (36/s). 50 hp: 20 by 2 s, 30 more in 0.833 s.
        fight = ttk.simulate(50, [(1.0, {'fire': 100.0})])
        self.assertEqual(fight['killed_by'], 'damage over time')
        self.assertAlmostEqual(fight['seconds'], 2 + 30 / 36, places=2)

    def test_sustained_dps_respects_poison_rule(self):
        self.assertAlmostEqual(ttk.sustained_dps([(1.0, {'blunt': 10.0})], seconds=10), 10)
        # Equal poison every second never replaces the running one: 150 over 15 s = 10/s, not 150/s.
        self.assertAlmostEqual(ttk.sustained_dps([(1.0, {'poison': 150.0})], seconds=15), 140 / 15, places=3)


class TtdTest(unittest.TestCase):
    def defense(self, **over):
        base = {'health': 300.0, 'armor': 100.0, 'resistance': {t: 0.0 for t in ttd.TYPES},
                'damage_modifiers': {t: 1.0 for t in ttd.TYPES}}
        base.update(over)
        return base

    def test_armor_formula(self):
        self.assertAlmostEqual(ttd.apply_armor(300, 100), 200)          # armor < dmg/2: flat
        self.assertAlmostEqual(ttd.apply_armor(100, 100), 25)           # 100^2 / 400

    def test_resistance_then_armor_on_combined_total(self):
        d = self.defense(resistance=dict({t: 0.0 for t in ttd.TYPES}, blunt=0.5))
        taken = ttd.damage_taken({'blunt': 400.0, 'fire': 100.0}, d)   # 200 + 100 = 300 -> 200 after armor
        self.assertAlmostEqual(taken['blunt'] + taken['fire'], 200)
        mixed = ttd.attack_result({'damage': {'blunt': 200.0, 'poison': 100.0}, 'total': 300.0}, 1.0, d)
        # 200 blunt x0.5 resist + 100 poison = 200, one armor pass for both: 200^2 / 400 = 100.
        self.assertAlmostEqual(mixed['taken_per_hit'] + mixed['poison_total'], 100)
        self.assertEqual(ttd.htd_text(mixed), f"{mixed['htd']} + (P) {round(mixed['poison_total'])}")
        self.assertAlmostEqual(ttd.damage_taken({'poison': 100.0}, d)['poison'], 25)   # armor covers poison too
        # Difficulty scales the hit before armor: 200 blunt x1.5 = 300 -> 300 - 100 armor = 200.
        self.assertAlmostEqual(ttd.damage_taken({'blunt': 200.0}, dict(self.defense(), difficulty=1.5))['blunt'], 200)

    def test_player_defense_from_profile(self):
        profile = {'totals': {'health_before_effects': 270.0, 'epicloot_effects': {
                       'IncreaseHealth': 30.0, 'PercentHealth': 10.0, 'AddPhysicalResistancePercentage': 60.0,
                       'AddBluntResistancePercentage': 50.0, 'AddElementalResistancePercentage': 20.0}},
                   'equipment': {'helmet': {'prefab': 'H', 'armor': 40.0, 'epicloot': {'effects': {'ModifyArmor': 50}}},
                                 'utility1': {'prefab': 'U', 'armor': 10.0}, 'cape': {'prefab': 'C', 'armor': 10.0},
                                 'extra': []}}
        items = {'C': {'damage_modifiers': {'frost': 'Resistant'}}, 'H': {}, 'U': {}}
        d = ttd.player_defense(profile, items, {'AddBluntResistancePercentage': 0.8})
        self.assertAlmostEqual(d['health'], 330)                       # (270 + 30) x 1.1
        self.assertAlmostEqual(d['armor'], 70)                         # 40 x 1.5 + 10; utility not counted
        self.assertAlmostEqual(d['resistance']['blunt'], 0.8)          # 110% capped at blunt's 80%
        self.assertAlmostEqual(d['resistance']['slash'], 0.6)
        self.assertEqual(d['damage_modifiers']['frost'], 0.5)


class StoreAndPresetTest(unittest.TestCase):
    def test_store_rebuilds_only_when_the_file_changes(self):
        import os
        from valdb.store import Store
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'a.yaml'
            path.write_text('1', encoding='utf-8')
            store, calls = Store(), []
            build = lambda: calls.append(1) or path.read_text()
            self.assertEqual(store.get('a', [path], build), '1')
            self.assertEqual(store.get('a', [path], build), '1')
            self.assertEqual(len(calls), 1)                      # served from memory
            path.write_text('22', encoding='utf-8')
            os.utime(path, ns=(1, 2_000_000_000))
            self.assertEqual(store.get('a', [path], build), '22')
            store.reload()
            store.get('a', [path], build)
            self.assertEqual(len(calls), 3)

    def test_weak_preset_is_ten_percent_of_the_group_max_on_allowed_pieces(self):
        from valdb import presets
        table = {name: {'ValuesPerRarity': {'Epic': {'MaxValue': 5}, 'Mythic': {'MaxValue': 8},
                                            'Ancient': {'MaxValue': 10}},
                        'Requirements': {'AllowedItemTypes': ['Helmet', 'Chest', 'Legs'],
                                         'AllowedRarities': ['Epic', 'Legendary', 'Mythic', 'Ancient']}}
                 for name in presets.GROUPS}
        pieces = [{'item_type': t} for t in ('Helmet', 'Chest', 'Legs', 'Shoulder')]
        out = presets.preset_effects('weak', pieces, table, 'Plains')          # Epic
        self.assertAlmostEqual(out['AddPhysicalResistancePercentage'], 1.5)   # 10% of 3 x 5
        self.assertAlmostEqual(presets.preset_effects('weak', pieces, table, 'DeepNorth')
                               ['AddElementalResistancePercentage'], 2.4)     # Mythic 8
        self.assertNotIn('AddPhysicalResistancePercentage',
                         presets.preset_effects('strong', pieces, table, 'Meadows'))   # Magic cannot roll it
        self.assertAlmostEqual(presets.preset_effects('medium', pieces, table, 'Plains')
                               ['AddPhysicalResistancePercentage'], 6.0)      # 40% of 15
        self.assertAlmostEqual(presets.preset_effects('strong', pieces, table, 'DeepNorth')
                               ['AddPhysicalResistancePercentage'], 19.2)     # 80% of 24
        self.assertEqual(presets.preset_effects('vanilla', pieces, table, 'Plains'), {})

    def test_weak_specific_rolls_pre_and_post_epic(self):
        from valdb import presets
        blunt = {'ValuesPerRarity': {'Magic': {'MaxValue': 5}, 'Rare': {'MaxValue': 8}, 'Epic': {'MaxValue': 11}}}
        table = {'AddBluntResistancePercentage': blunt,
                 'AddSpiritResistancePercentage': dict(blunt, Requirements={'NoRoll': True})}
        pieces = [{'item_type': 'Chest'}]
        self.assertEqual(presets.preset_effects('weak', pieces, table, 'Meadows'), {'AddBluntResistancePercentage': 2.5})
        self.assertEqual(presets.preset_effects('weak', pieces, table, 'Swamp'), {'AddBluntResistancePercentage': 4.0})
        self.assertEqual(presets.preset_effects('weak', pieces, table, 'Plains'), {})  # Epic: PDR/EDR only
        self.assertEqual(presets.preset_effects('medium', pieces, table, 'Plains'), {})  # no specific


class ArmoryTest(unittest.TestCase):
    def test_maps_internal_name_to_prefab_and_overrides_stats(self):
        with tempfile.TemporaryDirectory() as folder:
            cfg = Path(folder) / 'a.cfg'
            cfg.write_text('[Hammers - Flametal nature sledge]\n## comment\n'
                           'Flametalnaturesledge-blunt = 165\nFlametalnaturesledge-poison_per_level = 3\n'
                           'Flametalnaturesledge-primary_attack_stamina = 24\n[Dual - Missing]\nX-blunt = 1\n')
            sections = armory.parse_cfg(cfg)
        strings = ['Loading Hammers', 'Flametal nature sledge', 'VAsledge', 'sledge_asset']
        mapping, unmapped = armory.map_sections(sections, strings, {'VAsledge'})
        self.assertEqual(mapping, {'Hammers - Flametal nature sledge': 'VAsledge'})
        self.assertEqual(unmapped, ['Dual - Missing'])
        items = {'VAsledge': copy.deepcopy(ITEMS['Sledge'])}
        armory.apply(items, sections, mapping)
        self.assertEqual(items['VAsledge']['damage']['blunt'], 165)
        self.assertEqual(items['VAsledge']['damage_per_level']['poison'], 3)
        self.assertEqual(items['VAsledge']['attack']['stamina'], 24)


class ImporterTest(unittest.TestCase):
    def test_slots_spill_extra_pieces(self):
        lamp = {'prefab': 'Lamp', 'item_type': 'Utility'}
        equipped = [(lamp, {'mCustomdata': {'ExtraSlotsEquippedSlot': 'ExtraUtility1'}}),
                    (lamp, {'mCustomdata': {'ExtraSlotsEquippedSlot': 'Utility'}}),
                    (lamp, {'mCustomdata': {'ExtraSlotsEquippedSlot': 'ExtraUtility2'}}),
                    ({'prefab': 'Helm', 'item_type': 'Helmet'}, {}),
                    ({'prefab': 'Helm2', 'item_type': 'Helmet'}, {})]
        slots = importer.assign_slots(equipped)
        self.assertIsNotNone(slots['utility1'])
        self.assertIsNotNone(slots['utility2'])
        self.assertEqual([e['slot'] for e in slots['extra']], ['helmet2', 'utility3'])

    def test_end_to_end_writes_profiles_from_database_stats(self):
        el_db = epicloot.EpicLootDB(MAGICEFFECTS, SHARDSTONES)
        sledge_magic = epicloot.build_magic_item('Ancient', [epicloot.build_effect(el_db, 'ModifyDamage', 'Ancient', 20)],
                                                 'Test Sledge')
        export = {'name': 'Tester', 'skillLevels': {'Clubs': 100, 12345: 50},
                  'playerItems': [
                      {'prefabName': 'Sledge', 'mQuality': 3, 'mEquipped': True,
                       'mCustomdata': {epicloot.KEY: sledge_magic}},
                      {'prefabName': 'Helm', 'mQuality': 2, 'mEquipped': True},
                      {'prefabName': 'Lamp', 'mQuality': 1, 'mEquipped': True},
                      {'prefabName': 'Stew', 'mQuality': 1, 'mCustomdata': {'ExtraSlotsEquippedSlot': 'Food1'}}]}
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            db = folder / 'db'
            (db / 'epicloot').mkdir(parents=True)
            (db / 'items.yaml').write_text(yaml.safe_dump({'manifest': {'built_at': 'test'}, 'items': ITEMS}))
            (db / 'epicloot' / 'magiceffects.json').write_text(json.dumps(MAGICEFFECTS))
            (db / 'epicloot' / 'shardstones.json').write_text(json.dumps(SHARDSTONES))
            path = folder / 'Tester.yaml'
            path.write_text(yaml.safe_dump(export))
            profile_path, weapons, profile = importer.import_export(path, db, folder / 'out')
            self.assertTrue(profile_path.exists())
            self.assertEqual(profile['totals']['armor_before_effects'], 22)  # helm q2; lamp excluded
            self.assertEqual(profile['totals']['health_before_effects'], 105)
            (weapon_path, weapon), = weapons
            self.assertTrue(weapon_path.exists())
            # 100 + 2*10 blunt, +20% ModifyDamage, skill 100 roll range 0.85-1.0
            top = weapon['damage_summary']['per_hit_before_target_defenses']['max_roll']
            self.assertAlmostEqual(top['blunt'], 144.0)

    def test_unknown_prefab_stops_without_writing(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            db = folder / 'db'
            (db / 'epicloot').mkdir(parents=True)
            (db / 'items.yaml').write_text(yaml.safe_dump({'manifest': {'built_at': 'test'}, 'items': ITEMS}))
            (db / 'epicloot' / 'magiceffects.json').write_text(json.dumps(MAGICEFFECTS))
            (db / 'epicloot' / 'shardstones.json').write_text(json.dumps(SHARDSTONES))
            path = folder / 'x.yaml'
            path.write_text(yaml.safe_dump({'name': 'X', 'skillLevels': {}, 'playerItems': [
                {'prefabName': 'NotAThing', 'mQuality': 1, 'mEquipped': True}]}))
            with self.assertRaises(importer.ImportError_):
                importer.import_export(path, db, folder / 'out')
            self.assertFalse((folder / 'out').exists())


if __name__ == '__main__':
    unittest.main()

"""valdb tests. Synthetic data only; no game or mod install needed.

    python -m unittest valdb.test_valdb
"""
import contextlib
import copy
import io
import json
import math
import random
import re
import shutil
import subprocess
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


def _el_dir():
    from valdb import armorview
    return armorview.EPICLOOT


@unittest.skipUnless((_el_dir() / 'baseconfig' / 'shardstones.json').is_file(), 'server config not checked out')
class ElDefenseTableTest(unittest.TestCase):
    """The Epic Loot data embedded in the armor page against the server's own files."""
    @classmethod
    def setUpClass(cls):
        from valdb import eldefense
        cls.el = eldefense.table(_el_dir())

    def test_resistance_caps_are_the_servers_90(self):
        for kind, entry in self.el['fx'].items():
            if kind.endswith('ResistancePercentage'):
                self.assertEqual(entry['cfg']['MaxResistance'], 90, kind)

    def test_every_shardstone_patch_reaches_the_page(self):
        from valdb import eldefense
        slots = {}
        for kind, (_, _, _, slot) in eldefense.SLOTS.items():
            slots.setdefault(slot, []).append(kind)
        final = {}
        files = [json.loads(p.read_text(encoding='utf-8-sig')) for p in sorted((_el_dir() / 'patches').glob('*.shardstones.json'))]
        for file in sorted(files, key=lambda f: f.get('Priority', 0)):
            final.update({p['Path']: p['Value'] for p in file['Patches']})
        seen = 0
        for path, value in final.items():
            keys = re.findall(r"\['([^']+)'\]", path)
            if keys[0] != 'Shards' or 'ValuesPerRarity' not in keys:
                continue
            kinds = list(eldefense.SLOTS) if 'UniformEffect' in keys else slots[keys[3]]
            for kind in kinds:
                shown = self.el['shards'].get(keys[1], {}).get(kind)
                if shown:       # shards that are not a defense are left out
                    self.assertEqual(shown[1][keys[-1]], value, path)
                    seen += 1
        self.assertGreater(seen, 0)

    def test_rolls_match_the_patched_magic_effects(self):
        from valdb import presets
        effects, _ = presets.effective_effects(_el_dir() / 'baseconfig' / 'magiceffects.json', _el_dir() / 'patches')
        for kind, entry in self.el['fx'].items():
            for rarity, values in entry['v'].items():
                if not entry.get('yes'):
                    roll = effects[kind]['ValuesPerRarity'][rarity]
                    self.assertEqual(values[:2], [roll['MinValue'], roll['MaxValue']], (kind, rarity))

    def test_slots_and_exclusions(self):
        fx, shards = self.el['fx'], self.el['shards']
        self.assertEqual(shards['Cyan']['utility'][0], 'EitrShield')
        self.assertFalse(fx['EitrShield']['roll'])                       # shardstone only
        for kind in ('AddPhysicalResistancePercentage', 'AddElementalResistancePercentage'):
            self.assertNotIn('cape', fx[kind]['roll'])
            self.assertNotIn('Rare', fx[kind]['v'])
        self.assertIn('AddPhysicalResistancePercentage', fx['AddBluntResistancePercentage']['x'])
        self.assertNotIn('AddElementalResistancePercentage', fx['AddBluntResistancePercentage']['x'])
        for kind, entry in fx.items():
            for other in entry['x']:
                self.assertIn(kind, fx[other]['x'])

    def test_unknown_shardstone_patch_is_refused(self):
        from valdb import eldefense
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'baseconfig').mkdir()
            (folder / 'patches').mkdir()
            (folder / 'baseconfig' / 'shardstones.json').write_text(json.dumps(SHARDSTONES))
            patch = {'Action': 'Overwrite', 'Path': "$['Shards']['DarkGreen']['TypeEffects']['MeleeWeapon']['ValuesPerRarity']['Ancient']", 'Value': 7}
            target = folder / 'patches' / 'a.shardstones.json'
            target.write_text(json.dumps({'Patches': [patch]}))
            data, applied = eldefense.effective_json(folder, 'shardstones')
            self.assertEqual((applied, data['Shards']['DarkGreen']['TypeEffects']['MeleeWeapon']['ValuesPerRarity']['Ancient']), (1, 7))
            target.write_text(json.dumps({'Patches': [{**patch, 'Action': 'Append'}]}))
            with self.assertRaises(ValueError):
                eldefense.effective_json(folder, 'shardstones')


# ---- a second, separately written version of a creature hit, to check the page's JavaScript against ----
PHYS = ('blunt', 'slash', 'pierce')
MODIFIER = {'Normal': 1, 'Resistant': .5, 'VeryResistant': .25, 'SlightlyResistant': .75, 'Weak': 1.5, 'VeryWeak': 2,
            'SlightlyWeak': 1.25, 'Immune': 0, 'Ignore': 0}


def vanilla_armor(damage, armor):
    if armor >= damage / 2:
        return min(1.0, damage / (armor * 4)) * damage if armor > 0 else damage
    return damage - armor


def regen(eitr, top, cap, mult, seconds):
    """Runge-Kutta over de/dt = 2 x mult x (2 - e / top)."""
    if seconds <= 0 or not top:
        return eitr
    n, rate = 400, lambda e: 2 * mult * (2 - e / top)
    h = seconds / n
    for _ in range(n):
        a = rate(eitr); b = rate(eitr + h * a / 2); c = rate(eitr + h * b / 2); d = rate(eitr + h * c)
        eitr += h * (a + 2 * b + 2 * c + d) / 6
    return min(cap, eitr)


def reference_fight(hit, el, mods, armor, low_armor, hp, eitr_max, mult, interval, difficulty, usable, coins, night):
    """(hits to die, exact hits, first hit's health damage)."""
    get = lambda k: el.get(k, 0) / 100
    hit = {t: hit.get(t, 0) for t in MODIFIER_TYPES}
    # 1 conversion
    ways = {'fire': get('PhysToFire'), 'frost': get('PhysToFrost'), 'poison': get('PhysToPoison'), 'lightning': get('PhysToLightning')}
    whole = sum(ways.values())
    if whole:
        phys, scale = sum(hit[t] for t in PHYS), 1 / whole if whole > 1 else 1
        for t in PHYS:
            hit[t] *= 1 - whole * scale
        for t, share in ways.items():
            hit[t] += phys * share * scale
    # 3 resistances, 4 night, 6 difficulty
    names = {'blunt': 'Blunt', 'slash': 'Slashing', 'pierce': 'Piercing'}
    for t in hit:
        group = 'Physical' if t in PHYS else 'Elemental'
        total = get(f'Add{names.get(t, t.capitalize())}ResistancePercentage') + get(f'Add{group}ResistancePercentage')
        hit[t] *= 1 - min(total, .9)
        if night:
            hit[t] *= 1 - get('DamageReductionAtNight')
        hit[t] *= difficulty
    pool, left, first, up, down, count = eitr_max * usable, hp, None, None, 0.0, 0
    cap = pool
    up = pool >= 5
    while left > 1e-9 and count < 999:
        count += 1
        now, used = dict(hit), 0.0
        if up and get('EitrBarrier'):                                   # 7, before gear modifiers and armor
            seen = sum(v for t, v in now.items() if t != 'spirit')
            took = min(seen * get('EitrBarrier'), pool)
            now = {t: v * (1 - took / seen) for t, v in now.items()}
            pool -= took; used += took
        now = {t: v * MODIFIER[mods[t]] for t, v in now.items()}        # 9
        before = sum(now.values())
        after = vanilla_armor(before, low_armor if left / hp <= .3 else armor)   # 10
        now = {t: v * after / before for t, v in now.items()}
        if get('EitrShield') and pool > 0:                              # 11
            seen = sum(v for t, v in now.items() if t != 'spirit')
            took = min(seen * get('EitrShield'), pool)
            now = {t: v * (1 - took / seen) for t, v in now.items()}
            pool -= took; used += took
        if get('Coinplated') and coins > 0:                             # 12
            seen = sum(v for t, v in now.items() if t != 'spirit')
            took = min(seen, coins * .1 * get('Coinplated'))
            now = {t: v * (1 - took / seen) for t, v in now.items()}
            coins -= math.ceil(took / get('Coinplated'))
        lost = sum(v for t, v in now.items() if t != 'poison')
        first = lost if first is None else first
        left -= lost
        if up and pool < .5:
            up, down = False, 0.0
        pool = regen(pool, eitr_max, cap, mult, interval - (1 if used else 0))
        if not up:
            down += interval
            up = down >= 5 and pool >= 5
    return count, count - 1 + (left + lost) / lost, first


MODIFIER_TYPES = PHYS + ('fire', 'frost', 'lightning', 'poison', 'spirit')
NODE = shutil.which('node')


@unittest.skipUnless(NODE and (_el_dir() / 'baseconfig' / 'shardstones.json').is_file(), 'needs node and the server config')
class ArmorPageTest(unittest.TestCase):
    """The page's own script, run in node on the committed scrape."""
    @classmethod
    def setUpClass(cls):
        from valdb import armorview
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        cls.html = Path(cls.folder.name) / 'armor.html'
        cls.data = armorview.build('s9')
        cls.html.write_text(armorview.page(cls.data), encoding='utf-8')

    def js(self, code, **values):
        code = f'const IN = {json.dumps(values)};\n{code}'
        done = subprocess.run([NODE, str(Path(__file__).with_name('page_harness.js')), str(self.html)], input=code,
                              capture_output=True, encoding='utf-8', timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-1500:])
        return json.loads(done.stdout)

    def test_without_epic_loot_htd_is_health_over_the_hit_for_every_creature(self):
        rows = self.js("""
            state.difficulty = 1.5; const out = [], hp = foodHealth(foodPick(false));
            for (const set of ['swamp-iron', 'plains-padded', 'mistlands-eitr']) {
              const def = defense(stockEquipped(DATA.sets[set]));
              for (const [n, c] of Object.entries(DATA.creatures)) for (const [a, dmg, iv] of c.atk) out.push([n + ' ' + a, dmg, def.armor, def.mods, hp, fight(dmg, def, hp, iv)]);
            }
            return out;""")
        self.assertGreater(len(rows), 3 * len(self.data['creatures']) - 1)
        for name, damage, armor, mods, hp, got in rows:
            after = {t: v * 1.5 * MODIFIER[mods[t]] for t, v in damage.items()}
            total = sum(after.values())
            hit = vanilla_armor(total, armor) * (total - after.get('poison', 0)) / total if total else 0
            if hit <= 0:
                self.assertIsNone(got['htd'], name)
                continue
            self.assertAlmostEqual(got['hit'], hit, places=9, msg=name)
            self.assertIsNone(got['avg'])
            # The page rounds hp / hit up as it always has, so a hit of exactly the player's health (165 of 165) can
            # land on either side by floating point.
            if abs(hp / hit - round(hp / hit)) > 1e-9:
                self.assertEqual(got['htd'], math.ceil(hp / hit), name)

    def test_fight_matches_the_python_version(self):
        rng = random.Random(7)
        effects = ['PhysToFire', 'PhysToPoison', 'PhysToLightning', 'AddPhysicalResistancePercentage', 'AddElementalResistancePercentage',
                   'AddBluntResistancePercentage', 'AddFireResistancePercentage', 'AddPoisonResistancePercentage', 'DamageReductionAtNight',
                   'EitrShield', 'EitrBarrier', 'Coinplated', 'ModifyArmorLowHealth']
        cases = []
        for i in range(400):
            el = {k: rng.choice([5, 20, 45, 70]) for k in rng.sample(effects, rng.randint(1, 6))}
            hit = {t: rng.uniform(5, 160) for t in rng.sample(MODIFIER_TYPES, rng.randint(1, 4))}
            if set(hit) <= {'poison', 'spirit'}:
                hit['blunt'] = 60
            cases.append({'el': el, 'hit': hit, 'mods': {t: rng.choice(['Normal', 'Normal', 'Resistant', 'Weak']) for t in MODIFIER_TYPES},
                          'base': rng.uniform(0, 160), 'hp': rng.uniform(60, 320), 'eitr': rng.choice([0, 40, 130, 260]), 'mult': rng.choice([0, 1, 2.3]),
                          'iv': rng.choice([.8, 2, 4.5, 9]), 'usable': rng.choice([.5, 1]), 'coins': rng.choice([0, 700]), 'night': rng.random() < .5})
        got = self.js("""
            return IN.cases.map(c => {
              state.difficulty = 1.5;
              const build = elBuild({ extra: c.el, cond: { ...COND, night: c.night, coins: c.coins, eitr: c.usable * 100 } });
              return withEl(build, () => {
                const def = defense([], []);   // conversions, resistances and what may be spent; the rest is set here
                Object.assign(def, { armor: c.base, mods: c.mods, regen: c.mult, eitrMax: c.eitr, eitr: c.eitr * c.usable });
                if (def.low) def.low = { ...def, armor: c.base * (1 + (c.el.ModifyArmorLowHealth || 0) / 100), low: undefined };
                const s = { barrier: el('EitrBarrier') / 100, shield: el('EitrShield') / 100, coin: el('Coinplated') / 100, coins: c.coins };
                def.spend = (s.barrier || s.shield) && def.eitr > 0 || s.coin && c.coins ? s : undefined;
                const r = fight(c.hit, def, c.hp, c.iv);
                return [r.htd, r.v, r.hit];
              });
            });""", cases=cases)
        for c, (htd, exact, first) in zip(cases, got):
            want = reference_fight(c['hit'], c['el'], c['mods'], c['base'], c['base'] * (1 + c['el'].get('ModifyArmorLowHealth', 0) / 100), c['hp'],
                                   c['eitr'], c['mult'], c['iv'], 1.5, c['usable'], c['coins'], c['night'])
            if want[0] >= 999:
                self.assertTrue(htd is None or htd >= 999)
                continue
            self.assertAlmostEqual(first, want[2], places=6, msg=c)
            self.assertAlmostEqual(exact, want[1], places=3, msg=c)
            if abs(want[1] - round(want[1])) > 1e-3:
                self.assertEqual(htd, want[0], c)

    def test_defense_totals_from_gear(self):
        got = self.js("""
            const g = (rarity, effects, shard = null) => ({ rarity, shard, effects: Object.entries(effects).map(([type, value]) => ({ type, value })) });
            state.foodState = 'full';
            const gear = { helmet: g('Legendary', { ModifyArmor: 10, AddPhysicalResistancePercentage: 6 }), chest: g('Legendary', { ModifyArmor: 12, BulkUp: 20, IncreaseHealth: 15 }, 'Red'),
              utility1: g('Legendary', { IncreaseEitr: 20 }, 'Cyan'), legs: g('Legendary', { AddBluntResistancePercentage: 14 }) };
            const eq = stockEquipped(DATA.sets['mistlands-eitr']), food = mageFoods('Mistlands');
            return withEl(elBuild({ gear, extra: { DayArmor: 10, ReduceArmorIncreaseDamage: 5 } }), () => ({ def: defense(eq, food), pool: pools(food), bare: eq.map(e => [e.slot, pieceArmor(e.prefab, e.q)]),
              food: food.map(k => DATA.foods[k]), red: ELD.shards.Red.chest, cyan: ELD.shards.Cyan.utility, plain: withEl(NO_EL, () => defense(eq).armor) }));""")
        bonus = {'helmet': 1.10, 'chest': 1.12}
        se = got['plain'] - sum(a for _, a in got['bare'])
        self.assertAlmostEqual(got['def']['armor'], sum(a * bonus.get(s, 1) for s, a in got['bare']) * 1.10 * .95 + se)
        self.assertAlmostEqual(got['def']['res']['blunt'], .20)
        self.assertAlmostEqual(got['def']['res']['slash'], .06)
        self.assertEqual(got['red'][0], 'PercentHealth')
        # BulkUp on base and food, then flat health, then percent
        self.assertAlmostEqual(got['pool']['hp'], ((25 + sum(f['h'] for f in got['food'])) * 1.2 + 15) * (1 + got['red'][1]['Legendary'] / 100))
        self.assertAlmostEqual(got['def']['eitrMax'], sum(f['e'] for f in got['food']) + 20)
        self.assertAlmostEqual(got['def']['spend']['shield'], got['cyan'][1]['Legendary'] / 100)

    def test_resistance_stops_at_the_cap_and_not_at_the_target(self):
        got = self.js("return [40, 89, 95].map(v => withEl(elBuild({ extra: { AddPhysicalResistancePercentage: v } }), () => elResist('blunt')));")
        for value, want in zip(got, (.40, .89, .90)):
            self.assertAlmostEqual(value, want)

    def test_avoid_never_hides_a_one_shot_and_undying_stays_outside_htd(self):
        got = self.js("""const f = x => withEl(elBuild({ extra: x }), () => fight({ blunt: 1000 }, defense([], []), 100, 2));
            return [f({ AvoidDamageTaken: 50 }), f({ Undying: 1 })];""")
        self.assertEqual((got[0]['htd'], got[0]['avg']), (1, 2))
        self.assertEqual((got[1]['htd'], got[1]['extra']), (1, 1))

    def test_fills_only_use_legal_rolls(self):
        from valdb import presets
        got = self.js("""const out = [];
            for (const rarity of ELD.rarities) for (const mage of [false, true]) for (const level of ['low', 'average', 'max'])
              out.push([rarity, level, fillGear(level, { rarity, mage })]);
            return out;""")
        effects, _ = presets.effective_effects(_el_dir() / 'baseconfig' / 'magiceffects.json', _el_dir() / 'patches')
        groups = {'phys': ('Physical', 'Blunt', 'Slashing', 'Piercing'), 'elem': ('Elemental', 'Fire', 'Frost', 'Lightning', 'Poison', 'Spirit')}
        for rarity, level, gear in got:
            for slot, piece in gear.items():
                where = (rarity, level, slot)
                kinds = [e['type'] for e in piece['effects']]
                shard = self.data['el']['shards'].get(piece['shard'], {}).get(piece.get('kind', slot.rstrip('0123456789')))
                self.assertLessEqual(len(kinds), max(n for n, _ in self.data['el']['counts'][rarity]), where)
                for e in piece['effects']:
                    low, high = (effects[e['type']]['ValuesPerRarity'][rarity][k] for k in ('MinValue', 'MaxValue'))
                    self.assertTrue(low <= e['value'] <= high, where + (e,))
                for names in groups.values():
                    held = {f'Add{n}ResistancePercentage' for n in names} & set(kinds + ([shard[0]] if shard else []))
                    self.assertLessEqual(len(held), 1, where)

    def test_profile_survives_export_and_import(self):
        got = self.js("""
            applySet('mistlands-eitr'); state.foodBiome = 'Mistlands'; state.foodProfiles[profileKey(false)] = mageFoods('Mistlands');
            state.char.gear = fillGear('average', { rarity: 'Legendary', mage: true }); state.char.elSet = { id: 'Mimir', pieces: 4 }; state.el = { IncreaseHealth: 5 };
            state.char.cond.eitr = 60;
            const a = snapshot('Test mage'), hp = withEl(charActive(), () => against('Gjall'));
            state.char.gear = {}; state.char.elSet = null; state.el = {}; state.foodProfiles = {}; applySet('swamp-iron'); state.profiles = [];
            importProfiles(JSON.stringify(a));
            const b = snapshot('Test mage'), again = withEl(charActive(), () => against('Gjall'));
            const junk = JSON.parse(JSON.stringify(a)); junk.gear.chest.effects.push({ type: '__proto__', value: 1 }, { type: 'Nope', value: 1 }); junk.pieces.helmet.item = 'constructor';
            const problems = [], cleaned = cleanProfile(junk, problems);
            importProfiles('not json'); const msg = charMsg;
            return { a, b, hp, again, problems, msg, junk: cleaned.gear.chest.effects.length, name: state.char.name };""")
        self.assertEqual(got['a'], got['b'])
        self.assertEqual(got['hp'], got['again'])
        self.assertEqual((got['a']['format'], got['a']['version'], got['name']), ('valbalance-profile', 2, 'Test mage'))
        self.assertEqual(len(got['problems']), 3)
        self.assertEqual(got['junk'], len(got['a']['gear']['chest']['effects']))
        self.assertEqual(got['msg'], 'Not a JSON file')

    def test_off_switch_and_progression_lines(self):
        got = self.js("""
            render(); const bare = JSON.stringify(progData().map(d => [d.boss?.v, d.avg?.v]));
            state.progShow.roll = true; state.char.gear = fillGear('average', { rarity: 'Epic' }); state.char.on = true; render();
            const on = progData(), v = against('Fuling Berserker' in DATA.creatures ? 'Fuling Berserker' : targetName());
            const same = JSON.stringify(on.map(d => [d.boss?.v, d.avg?.v])) === bare;
            state.char.on = false; render();
            return { same, off: EL === NO_EL, v: v.v, plain: against(v.name).v, lines: on.map(d => [d.avg?.v, d.roll?.avg?.v, !!d.prof?.avg]) };""")
        self.assertTrue(got['same'] and got['off'])
        self.assertGreater(got['v'], got['plain'])
        for vanilla, rolled, profile in got['lines']:
            self.assertGreater(rolled, vanilla)
            self.assertTrue(profile)

    # ---- gear slots ----
    def test_slot_count_and_unique_groups_come_from_the_server_config(self):
        from valdb import armorview
        text = armorview.EXTRASLOTS.read_text(encoding='utf-8-sig')
        extra = int(re.search(r'^Amount of extra utility slots = (\d+)', text, re.M).group(1))
        self.assertEqual(self.data['slots']['utility'], 1 + extra)
        self.assertEqual(self.js('return slotKeys(state.slotCount);'), [f'utility{i + 1}' for i in range(1 + extra)] + ['trinket'])
        self.assertIn(['BeltStrength', 'BeltYmir_TW', 'InfusedBeltStrength'], self.data['slots']['unique'])
        path = Path(self.folder.name) / 'slots.cfg'
        path.write_text('Amount of extra utility slots = 3\nUnique utility items = $item_a:B,C\n', encoding='utf-8')
        items = {'A': {'name': '$item_a'}, 'A2': {'name': '$item_a'}, 'B': {'name': '$item_b'}}
        self.assertEqual(armorview._gear_slots(items, path), {'utility': 4, 'trinket': 1, 'unique': [['$item_a', 'A', 'A2', 'B'], ['C']]})
        path.write_text('Unique utility items = \n', encoding='utf-8')
        with self.assertRaises(KeyError):
            armorview._gear_slots(items, path)

    def test_every_slot_feeds_the_totals(self):
        got = self.js("""
            const g = (effects, shard = null) => ({ rarity: 'Legendary', shard, effects: Object.entries(effects).map(([type, value]) => ({ type, value })) });
            const add = value => charChange({ value, dataset: { cg: 'addSlot' } });
            applySet('mistlands-eitr'); state.foodProfiles[profileKey(false)] = mageFoods('Mistlands');
            state.char.gear = { utility1: g({ IncreaseHealth: 12 }, 'Cyan'), utility2: g({ IncreaseHealth: 15 }, 'Cyan') };
            const now = () => withEl(charActive(), () => { const d = defense(loadoutEquipped()); return { sum: EL.sum, armor: d.armor, regen: d.regen, shield: d.spend?.shield, v: against('Seeker').v }; });
            const two = now();
            add('utility'); add('trinket');
            state.char.gear.utility3 = g({ IncreaseHealth: 10 }, 'Red'); state.char.gear.trinket2 = g({ ModifyLowHealth: 12 });
            state.slots.utility3 = { prefab: 'ArmorMinerBelt_DO', q: 1 }; state.slots.trinket2 = { prefab: 'ArmorInspirationTrinketMistlands_DO', q: 1 };
            const more = now(), keys = slotKeys(state.slotCount);
            render(); state.page = 'character'; render();
            const shown = keys.every(k => $('loadout').innerHTML.includes(`data-slot="${k}"`) && $('character').innerHTML.includes(`data-slot="${k}"`));
            for (let i = 0; i < 9; i++) { add('utility'); add('trinket'); }
            return { two, more, keys, shown, most: state.slotCount, cyan: ELD.shards.Cyan.utility[1].Legendary, red: ELD.shards.Red.utility[1].Legendary };""")
        self.assertEqual(got['two']['sum']['IncreaseHealth'], 27)
        self.assertAlmostEqual(got['two']['shield'], 2 * got['cyan'] / 100)
        self.assertEqual((got['more']['sum']['IncreaseHealth'], got['more']['sum']['AddHealthRegen'], got['more']['sum']['ModifyLowHealth']), (37, got['red'], 12))
        self.assertAlmostEqual(got['more']['armor'], got['two']['armor'] + 1)      # Miner belt's effect gives 1 armor
        self.assertAlmostEqual(got['more']['regen'], got['two']['regen'] + .05)    # the trinket's own eitr regen
        self.assertGreater(got['more']['v'], got['two']['v'])
        self.assertEqual(got['keys'], ['utility1', 'utility2', 'utility3', 'trinket', 'trinket2'])
        self.assertTrue(got['shown'])
        self.assertEqual(got['most'], {'utility': 6, 'trinket': 3})

    def test_worn_together_rules(self):
        got = self.js("""
            const wear = (a, b) => { state.slots = { utility1: { prefab: a, q: 1 }, utility2: b && { prefab: b, q: 1 } }; return [defense(loadoutEquipped()).armor, slotNotes().utility2 || []]; };
            const one = wear('ArmorMinerBelt_DO'), same = wear('ArmorMinerBelt_DO', 'ArmorMinerBelt_DO');
            DATA.pieces.Other = { ...DATA.pieces.ArmorMinerBelt_DO, n: 'Other' }; DATA.pieces.InfusedBeltStrength = { ...DATA.pieces.BeltStrength, n: 'Infused' };
            const shared = wear('ArmorMinerBelt_DO', 'Other'), group = wear('BeltStrength', 'InfusedBeltStrength'), belts = wear('BeltStrength', 'BeltStrength'), fine = wear('BeltStrength', 'Demister');
            const kept = state.slots.utility1.prefab === 'BeltStrength' && !!state.slots.utility2;
            const boss = { utility: ['X', { Legendary: 1 }], helmet: ['X', { Legendary: 1 }] }; ELD.shards.Queen = boss; ELD.shards.Fader = boss;
            const g = shard => ({ rarity: 'Legendary', effects: [], shard });
            state.char.gear = { helmet: g('Queen'), utility2: g('Fader') }; const bossTwo = slotNotes().utility2;
            state.char.gear = { helmet: g('Red'), utility1: g('Red'), utility2: g('Red') }; const plain = slotNotes().utility2;
            return { one, same, shared, group, belts, fine, kept, bossTwo, plain };""")
        self.assertEqual((got['one'][0], got['same'][0], got['shared'][0]), (1, 1, 1))     # the effect's 1 armor counts once
        self.assertEqual([n[0] for n in got['same'][1] + got['shared'][1]], [False, False])
        for case in ('group', 'belts'):                                                    # the group holds the belt itself too
            self.assertTrue(got[case][1][0][0], case)
            self.assertIn('Cannot be worn together', got[case][1][0][1])
        self.assertEqual(got['fine'][1], [])
        self.assertTrue(got['kept'])
        self.assertIn('Only one Boss shardstone', got['bossTwo'][0][1])
        self.assertIsNone(got.get('plain'))

    def test_removing_a_slot_is_deliberate_and_moves_the_rest_up(self):
        got = self.js("""
            let asked = 0, answer = false; confirm = () => (asked++, answer);
            const drop = k => charPress({ dataset: { cp: 'dropSlot|' + k } });
            state.slotCount = { utility: 4, trinket: 1 };
            state.slots.utility4 = { prefab: 'Demister', q: 1 }; state.char.gear.utility3 = { rarity: 'Epic', effects: [], shard: null };
            drop('utility1'); drop('trinket'); const fixed = [state.slotCount.utility, state.slotCount.trinket, asked];
            drop('utility3'); const refused = [state.slotCount.utility, !!state.char.gear.utility3, asked];
            answer = true; drop('utility3'); const done = [state.slotCount.utility, !!state.char.gear.utility3, state.slots.utility3?.prefab, 'utility4' in state.slots, asked];
            state.slots.utility3 = null; answer = false; drop('utility3');
            return { fixed, refused, done, empty: [state.slotCount.utility, asked] };""")
        self.assertEqual(got['fixed'], [4, 1, 0])
        self.assertEqual(got['refused'], [4, True, 1])
        self.assertEqual(got['done'], [3, False, 'Demister', False, 2])
        self.assertEqual(got['empty'], [2, 2])                                             # an empty slot goes without asking

    def test_fill_covers_every_slot_without_repeating_a_stone(self):
        got = self.js("""return [false, true].map(mage => { const f = count => fillGear('average', { rarity: 'Legendary', mage, count });
            const a = f(), b = f({ utility: 4, trinket: 3 }), kept = fillGear('max', { rarity: 'Legendary', mage, gear: { utility2: { rarity: 'Epic', effects: [], shard: mage ? 'Cyan' : 'Red' } } });
            const stones = (g, kind) => Object.keys(g).filter(k => SLOT_KIND[k] === kind).map(k => shardOf(k, g[k])?.[0] || null);
            return [Object.keys(a), stones(a, 'utility'), stones(b, 'utility'), stones(b, 'trinket'), stones(kept, 'utility'), a.utility1.effects.length, a.utility2.effects.length]; });""")
        for slots, two, four, trinkets, kept, first, second in got:
            self.assertEqual(slots, ['helmet', 'chest', 'legs', 'cape', 'utility1', 'utility2', 'trinket', 'shield', 'weapon'])
            for stones in (two, four, trinkets, kept):
                real = [s for s in stones if s]
                self.assertEqual(len(real), len(set(real)))
            self.assertTrue(all(two) and first == second > 0)
        self.assertEqual(got[0][1][0], 'AddHealthRegen')
        self.assertEqual(got[1][1], ['EitrShield', 'AddHealthRegen'])

    def test_old_profiles_and_new_slots_round_trip(self):
        got = self.js("""
            const g = shard => ({ rarity: 'Epic', effects: [{ type: 'IncreaseHealth', value: 9 }], shard });
            const old = { format: 'valbalance-profile', version: 1, name: 'Old', set: 'swamp-iron', individual: true,
              pieces: { utility1: { item: 'Wishbone', quality: 1 }, utility2: { item: 'Demister', quality: 1 }, trinket: { item: 'TrinketIronHealth', quality: 1 } },
              food: { biome: 'Swamp', serpent: false, state: 'full', items: [] }, gear: { utility: g('Red'), trinket: { ...g(null), effects: [] } }, conditions: { eitr: 50 } };
            const problems = [], up = cleanProfile(old, problems);
            importProfiles(JSON.stringify(old)); const live = [{ ...state.slotCount }, state.char.gear.utility1, 'utility' in state.char.gear];
            charChange({ value: 'utility', dataset: { cg: 'addSlot' } }); charChange({ value: 'utility', dataset: { cg: 'addSlot' } });
            state.slots.utility3 = { prefab: 'BeltStrength', q: 1 }; state.char.gear.utility4 = g('Cyan'); state.char.potions = ['MeadPoisonResist', 'MeadHealthMinor'];
            const saved = snapshot('New'); saveProfile(saved); const text = JSON.stringify(saved);
            state.profiles = []; loadProfile(cleanProfile(old)); const back = { ...state.slotCount }, dry = state.char.potions.length;
            importProfiles(text);
            const far = []; cleanProfile({ ...old, gear: { utility9: g(null) }, pieces: { trinket8: { item: 'Wishbone' } }, potions: ['Nope'] }, far);
            const guess = cleanProfile({ ...old, slots: undefined, gear: { utility5: g(null) } }).slots;
            return { problems, up, live, saved, again: snapshot('New'), back, dry, far, guess };""")
        self.assertEqual(got['problems'], [])
        self.assertEqual((got['up']['version'], got['up']['slots'], got['up']['potions']), (2, {'utility': 2, 'trinket': 1}, []))
        self.assertEqual(got['up']['gear']['utility1'], {'rarity': 'Epic', 'effects': [{'type': 'IncreaseHealth', 'value': 9}], 'shard': 'Red'})
        self.assertEqual(sorted(got['up']['pieces']), ['trinket', 'utility1', 'utility2'])
        self.assertEqual(got['live'], [got['up']['slots'], got['up']['gear']['utility1'], False])
        self.assertEqual((got['back'], got['dry']), ({'utility': 2, 'trinket': 1}, 0))
        self.assertEqual(got['saved'], got['again'])
        self.assertEqual((got['again']['slots']['utility'], got['again']['pieces']['utility3']['item'], got['again']['gear']['utility4']['shard']), (4, 'BeltStrength', 'Cyan'))
        self.assertEqual(got['again']['potions'], ['MeadPoisonResist', 'MeadHealthMinor'])
        self.assertEqual(len(got['far']), 3)
        self.assertEqual(got['guess']['utility'], 5)

    def test_state_saved_by_the_old_page_moves_over(self):
        """The browser's own storage from before slots: one utility in the gear, no counts, no potions."""
        page = self.html.read_text(encoding='utf-8')
        old = json.dumps({'slots': {'utility1': {'prefab': 'Wishbone', 'q': 1}}, 'char': {'gear': {'utility': {'rarity': 'Epic', 'effects': [], 'shard': 'Red'}}}})
        moved = Path(self.folder.name) / 'moved.html'
        moved.write_text(page.replace('<script>', f"<script>localStorage.setItem('armor-htd-v2', {json.dumps(old)});", 1), encoding='utf-8')
        done = subprocess.run([NODE, str(Path(__file__).with_name('page_harness.js')), str(moved)], capture_output=True, encoding='utf-8', timeout=60,
                              input='return [state.slotCount, state.char.gear.utility1.shard, state.slots.utility1.prefab, state.char.potions];')
        self.assertEqual(done.returncode, 0, done.stderr[-1500:])
        self.assertEqual(json.loads(done.stdout), [{'utility': 2, 'trinket': 1}, 'Red', 'Wishbone', []])

    # ---- potions ----
    def test_every_mead_is_linked_to_its_effect(self):
        from valdb import armorview
        items = armorview._dump(armorview.DUMPS / 's9', 'ObjectDBItems.yaml')
        meads = {k for k in items if k.startswith(('Mead', 'BarleyWine', 'PotionEitr')) and 'Base' not in k and not k.endswith('_Unidentified')}
        self.assertEqual(set(self.data['potions']), meads)
        for prefab, potion in self.data['potions'].items():
            self.assertEqual(potion['se'], items[prefab]['food']['consumeStatusEffect'])
            self.assertIn(potion['se'], self.data['effects'])
        self.assertEqual(self.data['potions']['MeadHealthMinor'], {'n': 'Mead Health Minor', 'se': 'Potion_health_minor', 'cat': 'healthpotion', 'g': 'health'})
        silent = self.js('return Object.keys(DATA.potions).filter(k => !potionText(k));')
        self.assertEqual(sorted(silent), ['MeadBugRepellent', 'MeadTamer', 'MeadTrollPheromones'])    # no numbers in the dump

    def test_resistance_potion_goes_through_the_gear_rules(self):
        got = self.js("""
            state.difficulty = 1.5; applySet('swamp-iron'); state.stars = '0';
            const drink = (...p) => { state.char.potions = p; const d = defense(loadoutEquipped()), h = against('Leech'), n = firstHit({ blunt: 50, poison: 50 }, d); return [d.mods, h.v, h.hit, h.poison, d.armor, n.poison]; };
            const dry = drink(), wet = drink('MeadPoisonResist'), lines = JSON.stringify([rankedSets().map(r => r.worst), progData().map(d => [d.boss?.v, d.avg?.v])]);
            state.char.potions = []; const same = JSON.stringify([rankedSets().map(r => r.worst), progData().map(d => [d.boss?.v, d.avg?.v])]) === lines;
            const roll = () => { state.progShow.roll = true; return JSON.stringify(progData().map(d => d.roll)); }, before = roll(); state.char.potions = ['MeadPoisonResist', 'BarleyWine']; const rolls = roll() === before;
            const helmet = state.slots.helmet.prefab, gear = (r, ...p) => { DATA.pieces[helmet].r = r; return drink(...p)[0]; };
            return { dry, wet, same, rolls, armor: dry[4],
              equal: [gear([['frost', 'Resistant']]), gear([['frost', 'Resistant']], 'MeadFrostResist')], better: gear([['frost', 'VeryResistant']], 'MeadFrostResist').frost,
              weak: [gear([['frost', 'Weak']]).frost, gear([['frost', 'Weak']], 'MeadFrostResist').frost], zerk: [gear([], 'MeadBzerker').slash, gear([['slash', 'Resistant']], 'MeadBzerker').slash] };""")
        self.assertEqual((got['dry'][0]['poison'], got['wet'][0]['poison']), ('Normal', 'VeryResistant'))
        for factor, row in ((1, got['dry']), (.25, got['wet'])):       # Leech bite: 20 pierce + 70 poison, x1.5
            total = 30 + 105 * factor
            hit = vanilla_armor(total, got['armor'])
            self.assertAlmostEqual(row[2], hit * 30 / total)
            self.assertAlmostEqual(row[3], hit * 105 * factor / total)
        self.assertGreater(got['wet'][1], got['dry'][1])
        self.assertLess(got['wet'][5], got['dry'][5])                  # poison nova
        self.assertEqual(got['equal'][0], got['equal'][1])
        self.assertEqual(got['better'], 'VeryResistant')
        self.assertEqual(got['weak'], ['Weak', 'Resistant'])
        self.assertEqual(got['zerk'], ['Weak', 'Resistant'])
        self.assertTrue(got['same'] and got['rolls'])                  # set lines and average rolls drink nothing

    def test_health_potion_is_beside_htd_and_one_of_a_kind(self):
        got = self.js("""
            state.difficulty = 1.5; applySet('swamp-iron'); state.stars = '0'; state.page = 'character'; state.char.target = 'Draugr';
            const dry = against('Draugr'), all = JSON.stringify(Object.keys(DATA.creatures).map(n => against(n)?.v));
            state.char.potions = ['MeadHealthMinor', 'MeadHealthMajor', 'MeadHealthLingering', 'MeadStaminaMinor']; render();
            const plain = { armor: 0, mods: {}, res: {}, avoid: 0, lowAt: .3 }, d = healthDrink(), sip = (dmg, hp, iv, more) => { const f = fightWithPotion({ blunt: dmg }, plain, hp, iv, { ...d, ...more }); return [f.htd, f.v]; };
            state.difficulty = 1; const hand = [sip(40, 100, 20), sip(40, 100, 2), sip(100, 100, 2), sip(40, 100, 2, { instant: true })]; state.difficulty = 1.5;
            const cool = v => withEl(elBuild({ extra: { DecreaseMeadCooldown: v } }), () => healthDrink().wait);
            return { dry, wet: against('Draugr'), same: JSON.stringify(Object.keys(DATA.creatures).map(n => against(n)?.v)) === all, clash: potionRows().map(p => p.clash?.k || null), drink: d, hand,
              more: againstWithPotion('Draugr', d).v, html: $('character').innerHTML, waits: [cool(20), cool(100)], lasting: withEl(elBuild({ extra: { DecreaseMeadCooldown: 20 } }), () => potionWait(DATA.effects.Potion_poisonresist.o)) };""")
        self.assertEqual(got['dry'], got['wet'])
        self.assertTrue(got['same'])
        self.assertEqual(got['clash'], [None, 'MeadHealthMinor', 'MeadHealthMinor', None])
        self.assertEqual((got['drink']['heal'], got['drink']['time'], got['drink']['wait']), (50, 10, 120))
        # 100 health, 40 a hit: with 20 s between hits all 50 come back after hit 2 (20 -> 70); 2 s apart 10 come back per hit;
        # a one-shot stays one; Instant mead at low health gives the 50 at once.
        self.assertEqual(got['hand'], [[4, 3.75], [3, 3], [1, 1], [4, 3.75]])
        self.assertGreater(got['more'], got['dry']['v'])
        for text in ('With one health potion', '50 health per drink', '80 stamina per drink', 'Cannot be drunk while Mead Health Minor is active'):
            self.assertIn(text, got['html'])
        self.assertEqual(got['waits'], [96, 1])
        self.assertEqual(got['lasting'], 600)                          # only restoring meads are shortened

    def test_eitr_potion_feeds_the_shield_only_when_ticked(self):
        got = self.js("""
            state.difficulty = 1.5; applySet('mistlands-eitr'); state.foodBiome = 'Mistlands'; state.foodProfiles[profileKey(false)] = mageFoods('Mistlands');
            state.char.gear = fillGear('average', { rarity: 'Legendary', mage: true });
            const v = (eitr, on, ...p) => { state.char.potions = p; state.char.cond = cleanCond({ eitr, eitrPotion: on }); return withEl(charActive(), () => against('Seeker').v); };
            const plain = { armor: 0, mods: {}, res: {}, avoid: 0, regen: 0, eitrMax: 100, eitr: 0, spend: { barrier: 0, shield: .5, coin: 0, coins: 0 } }; state.difficulty = 1;
            const hand = [undefined, { amount: 100, time: 10 }].map(eitrDrink => fight({ blunt: 40 }, { ...plain, eitrDrink }, 100, 5).v); state.difficulty = 1.5;
            return { dry: v(5, false), off: v(5, false, 'MeadEitrMinor'), on: v(5, true, 'MeadEitrMinor'), none: v(5, true), empty: [v(0, false, 'MeadEitrMinor'), v(0, true, 'MeadEitrMinor')], hand };""")
        self.assertEqual(got['dry'], got['off'])
        self.assertEqual(got['dry'], got['none'])
        self.assertGreater(got['on'], got['dry'])
        self.assertGreater(got['empty'][1], got['empty'][0])
        self.assertAlmostEqual(got['hand'][0], 2.5)
        self.assertAlmostEqual(got['hand'][1], 4)                      # 40, then 50 eitr before each of the next two hits: 20 a hit

    # ---- forsaken powers ----
    def test_powers_come_from_the_dump(self):
        from valdb import armorview
        effects = armorview._dump(armorview.DUMPS / 's9', 'ObjectDBStatusEffects.yaml')
        self.assertEqual(set(self.data['powers']), {k for k in effects if k.startswith('GP_')})
        for k in self.data['powers']:
            self.assertEqual((self.data['effects'][k]['g'], self.data['effects'][k]['r']), ('power', [[r['type'].lower(), r['modifier']] for r in effects[k].get('resistances', [])]))
            self.assertEqual((self.data['effects'][k]['o']['duration'], self.data['effects'][k]['o']['cooldown']), (300, 1200))
        text = self.js('return Object.fromEntries(Object.keys(DATA.powers).map(k => [k, effectText(DATA.effects[k])]));')
        self.assertEqual(text['GP_Bonemass'], 'takes 75% of blunt, slash and pierce damage (slightly resistant), blocking costs no stamina and gives 5 back')
        self.assertEqual(text['GP_Fader'], 'takes 50% of fire damage (resistant), stagger taken -50%, adrenaline gained +100%')
        self.assertIn('all damage you deal +10%', text['GP_Yagluth'])
        self.assertIn('chop and pickaxe damage you deal +60%', text['GP_TheElder'])
        self.assertIn('eitr regen +100%', text['GP_Queen'])
        self.assertIn('run stamina use -60%', text['GP_Eikthyr'])

    def test_powers_change_their_damage_type_only(self):
        got = self.js("""
            state.difficulty = 1.5; applySet('swamp-iron'); state.stars = '0'; for (const s of BODY) if (state.slots[s]) DATA.pieces[state.slots[s].prefab].r = [];
            const on = (...p) => { state.char.powers = p; const d = defense(loadoutEquipped()); return { mods: d.mods, armor: d.armor, hit: Object.fromEntries(TYPES.map(t => { const h = firstHit({ [t]: 100 }, d); return [t, h.hit + h.poison]; })), nova: firstHit({ blunt: 20, poison: 90 }, d).poison }; };
            const lines = () => JSON.stringify([rankedSets().map(r => r.worst), progData().map(d => [d.boss?.v, d.avg?.v])]), everyone = () => JSON.stringify(Object.keys(DATA.creatures).map(n => against(n)));
            const off = on(), before = lines(), all = everyone(), one = Object.fromEntries(Object.keys(DATA.powers).map(k => [k, on(k)]));
            on(...Object.keys(DATA.powers)); const same = lines() === before, moved = everyone() !== all, vs = $('character'); render(); const html = $('character').innerHTML;
            on(); return { off, one, same, moved, html, back: everyone() === all };""")
        want = {'GP_Bonemass': dict.fromkeys(PHYS, 'SlightlyResistant'), 'GP_Moder': {'frost': 'Resistant'}, 'GP_Queen': {'poison': 'Resistant'},
                'GP_Yagluth': {'lightning': 'Resistant'}, 'GP_Fader': {'fire': 'Resistant'}, 'GP_TheElder': {}, 'GP_Eikthyr': {}}
        for power, mods in want.items():
            row = got['one'][power]
            self.assertEqual(row['armor'], got['off']['armor'])
            for t in MODIFIER_TYPES:
                self.assertEqual(row['mods'][t], mods.get(t, 'Normal'), (power, t))
                self.assertAlmostEqual(row['hit'][t], vanilla_armor(150 * MODIFIER[mods.get(t, 'Normal')], row['armor']), msg=(power, t))
        self.assertLess(got['one']['GP_Queen']['nova'], got['off']['nova'])
        self.assertTrue(got['same'] and got['moved'] and got['back'])  # set and vanilla lines have no powers; all off = as before
        for text in ('Without forsaken powers', 'You can select only one power yourself', 'Forsaken powers'):
            self.assertIn(text, got['html'])

    def test_bonemass_follows_the_gear_rules(self):
        got = self.js("""
            applySet('swamp-iron'); const helmet = state.slots.helmet.prefab;
            for (const s of BODY) if (state.slots[s]) DATA.pieces[state.slots[s].prefab].r = [];
            const at = (m, power, ...drink) => { DATA.pieces[helmet].r = m ? [['slash', m]] : []; state.char.powers = power ? ['GP_Bonemass'] : []; state.char.potions = drink; return defense(loadoutEquipped()).mods.slash; };
            return { gear: ['Resistant', 'VeryResistant', 'SlightlyResistant', 'Weak', 'VeryWeak'].map(m => [at(m, false), at(m, true)]), zerk: [at(null, false, 'MeadBzerker'), at(null, true, 'MeadBzerker')] };""")
        self.assertEqual(got['gear'], [['Resistant'] * 2, ['VeryResistant'] * 2, ['SlightlyResistant'] * 2, ['Weak', 'SlightlyResistant'], ['VeryWeak', 'SlightlyResistant']])
        self.assertEqual(got['zerk'], ['Weak', 'SlightlyResistant'])

    def test_power_regen_and_speed(self):
        got = self.js("""
            state.difficulty = 1.5; applySet('mistlands-eitr'); state.foodBiome = 'Mistlands'; state.foodProfiles[profileKey(false)] = mageFoods('Mistlands');
            state.char.gear = fillGear('average', { rarity: 'Legendary', mage: true });
            const at = (...p) => { state.char.powers = p; return withEl(charActive(), () => { const d = defense(loadoutEquipped()); return { regen: d.regen, health: regenOf(d.effects, 'health'), v: fight({ blunt: 150 }, d, 200, 8).v }; }); };
            const out = { off: at(), queen: at('GP_Queen'), elder: at('GP_TheElder') };
            state.char.potions = ['MeadEitrLingering']; out.drink = at(); out.both = at('GP_Queen'); state.char.potions = [];
            applySet('swamp-iron'); const slow = p => { state.char.powers = p; const e = loadoutEquipped(); return withEl(elBuild({ extra: { ArmorFromMovementPenalty: 20 }, cond: cleanCond({ slow: 10 }) }), () => [slowdown(e, activeEffects(e), false), defense(e).armor]); };
            return { ...out, slow: slow([]), moder: slow(['GP_Moder']) };""")
        self.assertAlmostEqual(got['queen']['regen'] - got['off']['regen'], 1)       # x2 adds 1 (SE_Stats.ModifyEitrRegen)
        self.assertAlmostEqual(got['both']['regen'] - got['drink']['regen'], 1)
        self.assertGreater(got['queen']['v'], got['off']['v'])
        self.assertAlmostEqual(got['elder']['health'], 1.3)
        self.assertAlmostEqual(1 - got['moder'][0], (1 - got['slow'][0]) * 1.1)      # +10% of the speed left after gear
        self.assertLess(got['moder'][1], got['slow'][1])

    def test_forsaken_cooldown_roll(self):
        fx = self.data['el']['fx']['DecreaseForsakenCooldown']
        self.assertEqual(fx['roll'], ['utility', 'trinket'])
        self.assertEqual(fx['v']['Epic'][:2], [6, 12])
        got = self.js("""
            const o = DATA.effects.GP_Bonemass.o, cool = v => withEl(elBuild({ extra: { DecreaseForsakenCooldown: v } }), () => powerWait(o));
            state.page = 'character'; const at = value => { state.char.gear = { utility1: { rarity: 'Epic', shard: null, effects: [{ type: 'DecreaseForsakenCooldown', value }] } }; render(); return $('character').innerHTML; };
            return [powerWait(o), cool(12), cool(150), at(12).includes('17 min 36 s')];""")
        self.assertEqual(got[0], 1200)
        self.assertAlmostEqual(got[1], 1056)
        self.assertEqual(got[2:], [0, True])

    def test_powers_survive_save_and_import(self):
        got = self.js("""
            applySet('swamp-iron'); const tick = (k, checked) => charChange({ checked, dataset: { cg: 'power|' + k } });
            const fresh = state.char.powers.length; const old = snapshot('Old'); delete old.powers;
            tick('GP_Queen', true); tick('GP_Bonemass', true); tick('GP_Fader', true); tick('GP_Fader', false);
            const saved = snapshot('New'); saveProfile(saved); const text = JSON.stringify(saved), kept = JSON.parse(localStorage.getItem('armor-htd-v2')).char.powers;
            importProfiles(JSON.stringify(old)); const none = state.char.powers.slice(); state.profiles = []; importProfiles(text);
            const far = [], bad = cleanProfile({ ...old, powers: ['GP_Nope', 'GP_Moder', 'GP_Moder'] }, far).powers;
            return { fresh, kept, none, saved, again: snapshot('New'), far, bad };""")
        self.assertEqual((got['fresh'], got['none']), (0, []))
        self.assertEqual(got['saved']['powers'], ['GP_Bonemass', 'GP_Queen'])
        self.assertEqual(got['kept'], got['saved']['powers'])
        self.assertEqual(got['saved'], got['again'])
        self.assertEqual((got['bad'], len(got['far'])), (['GP_Moder'], 1))


if __name__ == '__main__':
    unittest.main()

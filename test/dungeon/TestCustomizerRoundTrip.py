import logging
import os
import tempfile
import unittest

import yaml

import Main
from BaseClasses import DoorType, RegionType
from CLI import parse_cli
from source.classes.BabelFish import BabelFish

shuffled_types = (DoorType.Normal, DoorType.SpiralStairs, DoorType.Open, DoorType.StraightStairs, DoorType.Ladder)


def snapshot(world):
    def door_kinds():
        kinds = {}
        for (names, player), entry in world.spoiler.doorTypes.items():
            for name in names.rsplit(' (', 1)[0].split(' <-> '):
                kinds[name] = entry['type']
        return kinds

    def proposal(layout):
        return sorted(' <-> '.join(sorted(d.name for d in x)) if isinstance(x, tuple) else x.name for x in layout.proposal)

    lobby_doors = {p.door.name for p in world.dungeon_portals[1]}  # 'portals' covers these; placeholder names differ
    tables = world.data_tables[1]
    return {
        'underworld enemies': {room: [(s.kind, s.sub_type) for s in sprites]
                               for room, sprites in tables.uw_enemy_table.room_map.items()},
        'overworld enemies': {area: [s.kind for s in sprites] for area, sprites in tables.ow_enemy_table.items()},
        'bushes': {area: r.sprite for area, r in tables.bush_sprite_table.items()},
        'sprite sheets': {n: list(sheet.sub_groups) for n, sheet in tables.sprite_sheets.items()},
        'room sheets': {room: header.sprite_sheet for room, header in tables.room_headers.items()},
        'area sheets': {area: sheet.id for area, sheet in tables.overworld_sprite_sheets.items()},
        'doors': {d.name: getattr(d.dest, 'name', None) for d in world.doors
                  if d.player == 1 and d.type in shuffled_types and not d.traversal_only and d.name not in lobby_doors},
        'door types': door_kinds(),
        'portals': {p.name: p.door.name for p in world.dungeon_portals[1]},
        'placements': {l.name: l.item.name for l in world.get_locations() if l.item and l.player == 1},
        'key doors': {name: proposal(layout) for name, layout in world.key_layout[1].items()},
        'pits': {d.name: d.pit_terminal.name for d in world.doors if d.player == 1 and d.pit_terminal is not None},
        'entrances': {e.name: e.connected_region.name for r in world.regions if r.player == 1 and r.type != RegionType.Dungeon
                      for e in r.exits if e.connected_region is not None and e.door is None},
    }


class TestCustomizerRoundTrip(unittest.TestCase):
    """A world exported with --print_custom_yaml loads back unchanged."""

    def round_trip(self, argv, seeds=range(1, 6), inspect=None, settings=None):
        logging.disable(logging.WARNING)
        try:
            with tempfile.TemporaryDirectory() as out:
                base = ['--suppress_rom', '--spoiler', 'none', '--outputpath', out]
                if settings:  # settings only a customizer file can set
                    source = os.path.join(out, 'source.yaml')
                    with open(source, 'w') as f:
                        yaml.dump({'settings': {1: settings}}, f)
                    argv = argv + ['--customizer', source]
                for seed in seeds:  # the first seed that generates; generation failures aren't what this tests
                    try:
                        original = Main.main(parse_cli(argv + base + ['--print_custom_yaml', '--seed', str(seed)]),
                                             seed=seed, fish=BabelFish(lang='en'))
                        break
                    except Exception:
                        continue
                else:
                    self.skipTest(f'no seed in {list(seeds)} generates')
                custom = os.path.join(out, f'DR_{seed}_custom.yaml')
                if inspect:
                    with open(custom) as f:
                        inspect(yaml.safe_load(f))
                reloaded = Main.main(parse_cli(['--customizer', custom] + base), fish=BabelFish(lang='en'))
        finally:
            logging.disable(logging.NOTSET)
        before, after = snapshot(original), snapshot(reloaded)
        for aspect in before:
            with self.subTest(seed=seed, aspect=aspect):
                self.assertEqual(before[aspect], after[aspect])
        return before

    def test_basic_classic(self):
        self.round_trip(['--door_shuffle', 'basic', '--intensity', '2', '--dungeon_shuffle_algorithm', 'classic'])

    def test_standard_escape_weapon(self):
        # vanilla fill always arms the uncle with a sword, one of several in the pool
        before = self.round_trip(['--door_shuffle', 'basic', '--intensity', '2', '--mode', 'standard',
                                  '--dungeon_shuffle_algorithm', 'classic',
                                  '--algorithm', 'vanilla_fill'])
        self.assertEqual(before['placements']["Link's Uncle"], 'Progressive Sword')

    def test_crossed_experimental(self):
        self.round_trip(['--door_shuffle', 'crossed', '--intensity', '3', '--dungeon_shuffle_algorithm', 'experimental'])

    def test_standard_crossed_entrances(self):
        # standard's fixed connections are in the file too
        self.round_trip(['--door_shuffle', 'crossed', '--intensity', '2', '--mode', 'standard', '--shuffle', 'crossed'])

    def test_crossed_pits_and_warps(self):
        def drop_lobbies(custom):  # shuffled holes are lobbies, as in the spoiler
            doors = custom['doors'][1]
            self.assertIn('Skull Pot Circle Drop Portal', doors['lobbies'])
            self.assertNotIn('Skull Pot Circle Drop Portal Fall', doors['doors'])

        self.round_trip(['--door_shuffle', 'crossed', '--intensity', '4', '--dungeon_shuffle_algorithm', 'experimental',
                         '--key_logic_algorithm', 'experimental'], inspect=drop_lobbies)


    def test_enemies_and_sheets(self):
        for mode in ('open', 'standard', 'inverted'):
            with self.subTest(mode=mode):
                self.round_trip(['--door_shuffle', 'crossed', '--intensity', '3', '--mode', mode,
                                 '--dungeon_shuffle_algorithm', 'experimental', '--shuffleenemies', 'shuffled'])

    def test_bosses_and_enemies_vanilla_doors(self):
        self.round_trip(['--door_shuffle', 'vanilla', '--shuffleenemies', 'shuffled', '--shufflebosses', 'full'])

    def test_swordless_bosses(self):
        self.round_trip(['--door_shuffle', 'vanilla', '--shuffleenemies', 'shuffled', '--shufflebosses', 'full',
                         '--swords', 'swordless'])

    def test_forced_enemy(self):
        self.round_trip(['--door_shuffle', 'vanilla', '--shuffleenemies', 'shuffled'],
                        settings={'force_enemy': 'Stalfos'})


if __name__ == '__main__':
    unittest.main()

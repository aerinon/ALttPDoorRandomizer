import logging
import unittest

import Main
from BaseClasses import RegionType
from CLI import parse_cli
from source.classes.BabelFish import BabelFish
from source.dungeon.DungeonEntrances import entrance_units, is_cluster_mode, SPOT_SIZES
from source.dungeon.DungeonGenLocalSearch import DoorFlags

LW, DW = RegionType.LightWorld, RegionType.DarkWorld
SKULL_DOORS = {'Skull 1', 'Skull 2 East', 'Skull 2 West'}
SKULL_DROPS = {'Skull Pot Circle Drop Portal', 'Skull Left Drop Drop Portal', 'Skull Pinball Drop Portal',
               'Skull Back Drop Drop Portal'}


class Stop(Exception):
    pass


def measure(argv):
    """(entrance_units, is_cluster_mode) just before entrance shuffle, where allocation will run."""
    argv = ['--door_shuffle', 'crossed', '--dungeon_shuffle_algorithm', 'experimental',
            '--key_logic_algorithm', 'experimental', '--intensity', '3', '--suppress_rom', '--spoiler', 'none',
            '--seed', '1', *argv]
    original = Main.link_entrances_new
    result = []

    def capture(world, player):
        result.append((entrance_units(world, player, DoorFlags.for_player(world, player)),
                       is_cluster_mode(world, player)))
        raise Stop()

    Main.link_entrances_new = capture
    logging.disable(logging.WARNING)
    try:
        Main.main(parse_cli(argv), seed=1, fish=BabelFish(lang='en'))
    except Stop:
        pass
    finally:
        Main.link_entrances_new = original
        logging.disable(logging.NOTSET)
    return result[0]


def key(portals, drops=()):
    return tuple(sorted(portals)), tuple(sorted(drops))


def by_key(units):
    return {(u.portals, u.drops): u for u in units}


def touching(units, names):
    return {k: u for k, u in by_key(units).items() if set(u.portals + u.drops) & set(names)}


def singles(world=None):
    """Each Skull door and Drop Portal its own unit; Drop Portals at fixed_world=world."""
    expected = {key([d]): None for d in SKULL_DOORS}
    expected.update({key([], [d]): world for d in SKULL_DROPS})
    return expected


class TestDungeonEntrancesUnits(unittest.TestCase):
    # name -> (argv, the pieces checked, every unit touching them: {(portals, drops): fixed_world})
    rows = {
        'loose': (['--shuffle', 'crossed', '--skullwoods', 'loose'], SKULL_DOORS | SKULL_DROPS, singles(DW)),
        'followlinked_linked': (
            ['--shuffle', 'crossed', '--skullwoods', 'followlinked', '--linked_drops', 'linked'],
            SKULL_DOORS | SKULL_DROPS,
            {key(['Skull 1'], ['Skull Pot Circle Drop Portal']): None,
             key(['Skull 2 East'], ['Skull Back Drop Drop Portal']): None,
             key(['Skull 2 West']): None,
             key([], ['Skull Left Drop Drop Portal']): DW,
             key([], ['Skull Pinball Drop Portal']): DW}),
        'followlinked_independent': (
            ['--shuffle', 'crossed', '--skullwoods', 'followlinked', '--linked_drops', 'independent'],
            SKULL_DOORS | SKULL_DROPS, singles(None)),
        'original': (['--shuffle', 'crossed', '--skullwoods', 'original'], SKULL_DOORS | SKULL_DROPS,
                     {key(SKULL_DOORS, SKULL_DROPS): DW}),
        'restricted': (['--shuffle', 'crossed', '--skullwoods', 'restricted'], SKULL_DOORS | SKULL_DROPS, {}),
        'crossed_linked': (['--shuffle', 'crossed'], {'Sanctuary', 'Sewers Drop Portal'},
                           {key(['Sanctuary'], ['Sewers Drop Portal']): None}),
        'insanity': (['--shuffle', 'insanity'], {'Sanctuary', 'Sewers Drop Portal'},
                     {key(['Sanctuary']): None, key([], ['Sewers Drop Portal']): None}),
        'dungeonsfull': (['--shuffle', 'dungeonsfull'], {'Sanctuary', 'Sewers Drop Portal'},
                         {key(['Sanctuary']): LW, key([], ['Sewers Drop Portal']): LW}),
        'dungeonssimple_skull': (['--shuffle', 'dungeonssimple'], SKULL_DOORS | SKULL_DROPS,
                                 {**{key([d]): DW for d in SKULL_DOORS}, key([], SKULL_DROPS): DW}),
        'dungeonssimple_graveyard': (['--shuffle', 'dungeonssimple'], {'Sanctuary', 'Sewers Drop Portal'},
                                     {key(['Sanctuary']): LW, key([], ['Sewers Drop Portal']): LW}),
        'standard': (['--shuffle', 'crossed', '--mode', 'standard'], {'Sanctuary', 'Sewers Drop Portal'}, {}),
        'intensity1': (['--shuffle', 'crossed', '--intensity', '1'], {'Desert East', 'Desert West'},
                       {key(['Desert East', 'Desert West']): None}),
    }

    @classmethod
    def setUpClass(cls):
        cls.results = {name: measure(argv) for name, (argv, _, _) in cls.rows.items()}

    def test_rows(self):
        for name, (_, names, expected) in self.rows.items():
            with self.subTest(row=name):
                units, _ = self.results[name]
                found = touching(units, names)
                self.assertEqual(set(expected), set(found))
                for k, world in expected.items():
                    self.assertEqual(world, found[k].fixed_world, k)

    def test_skull_spot(self):
        units, cluster = self.results['dungeonssimple_skull']
        self.assertTrue(cluster)
        found = touching(units, SKULL_DOORS | SKULL_DROPS)
        self.assertEqual('Skull Woods', found[key([], SKULL_DROPS)].spot)
        for d in SKULL_DOORS:
            self.assertIsNone(found[key([d])].spot)

    def test_desert_bound_to_anchor(self):
        units, _ = self.results['intensity1']
        self.assertEqual('Desert Palace', by_key(units)[key(['Desert East', 'Desert West'])].bound_to_anchor)

    def test_unbound_by_default(self):
        units, cluster = self.results['crossed_linked']
        self.assertFalse(cluster)
        self.assertTrue(all(u.bound_to_anchor is None for u in units))

    def test_no_anchor_in_units(self):
        anchors = {'Hyrule Castle South', 'Eastern', 'Desert South', 'Hera', 'Agahnims Tower', 'Palace of Darkness',
                   'Swamp', 'Skull 3', 'Thieves Town', 'Ice', 'Mire', 'Turtle Rock Main', 'Ganons Tower'}
        for name, (units, _) in self.results.items():
            with self.subTest(row=name):
                self.assertFalse(anchors & {p for u in units for p in u.portals})

    def test_each_piece_in_one_unit(self):
        for name, (units, _) in self.results.items():
            with self.subTest(row=name):
                pieces = [p for u in units for p in u.portals + u.drops]
                self.assertEqual(len(pieces), len(set(pieces)))

    def test_spot_sizes(self):
        self.assertEqual(4, SPOT_SIZES['Skull Woods'])
        self.assertEqual(3, SPOT_SIZES['Hyrule Castle'])
        self.assertEqual(1, SPOT_SIZES['Eastern Palace'])


if __name__ == '__main__':
    unittest.main()

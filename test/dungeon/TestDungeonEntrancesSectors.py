import logging
import unittest

import DoorShuffle
import Main
from CLI import parse_cli
from source.classes.BabelFish import BabelFish
from source.dungeon.DropPortals import drop_portal_by_region
from source.dungeon.DungeonEntrances import bound_groups
from source.dungeon.DungeonGenLocalSearch import DoorFlags


class Stop(Exception):
    pass


def connections(world, player):
    return {(e.name, e.connected_region.name if e.connected_region else None)
            for r in world.regions if r.player == player for e in r.exits}


def real_groups(world, player):
    """Portal and Drop Portal groups of the sectors door generation builds, after the same prep it runs."""
    DoorShuffle.prep_world_for_doors_prototype(world, player)
    DoorShuffle.find_inaccessible_regions(world, player)
    DoorShuffle.handle_intensity_settings(DoorFlags.for_player(world, player), world, player)
    DoorShuffle.connect_custom(world, player)
    DoorShuffle.customize_lobbies(world, player)
    DoorShuffle.add_inaccessible_doors(world, player)
    groups = []
    for _, regions in world.dungeon_pool[player]:
        for sector in DoorShuffle.convert_to_sectors(regions, world, player):
            names = {p.name for p in sector.portals} | {r.name for r in sector.regions if r.name in drop_portal_by_region}
            if len(names) > 1:
                groups.append(frozenset(names))
    return groups


def measure(argv):
    """(bound_groups, whether bound_groups left the world unchanged, the real sector groups) just before door gen."""
    argv = ['--door_shuffle', 'crossed', '--dungeon_shuffle_algorithm', 'experimental',
            '--key_logic_algorithm', 'experimental', '--shuffle', 'vanilla', '--suppress_rom', '--spoiler', 'none',
            '--seed', '1', *argv]
    original = Main.link_doors_prototype
    result = []

    def capture(world, player):
        before = connections(world, player)
        groups = bound_groups(world, player, DoorFlags.for_player(world, player))
        unchanged = before == connections(world, player)
        result.append((groups, unchanged, real_groups(world, player)))
        raise Stop()

    Main.link_doors_prototype = capture
    logging.disable(logging.WARNING)
    try:
        Main.main(parse_cli(argv), seed=1, fish=BabelFish(lang='en'))
    except Stop:
        pass
    finally:
        Main.link_doors_prototype = original
        logging.disable(logging.NOTSET)
    return result[0]


def containing(groups, name):
    return [g for g in groups if name in g]


class TestDungeonEntrancesSectors(unittest.TestCase):
    cases = {
        'i1': ['--intensity', '1'],
        'i2': ['--intensity', '2'],
        'i3': ['--intensity', '3'],
        'i4': ['--intensity', '4'],
        'edges_none': ['--intensity', '2', '--customizer', 'test/customizer/intensity_edges_none.yaml'],
        'partitioned': ['--intensity', '1', '--door_shuffle', 'partitioned'],
        'standard': ['--intensity', '3', '--mode', 'standard'],
    }

    @classmethod
    def setUpClass(cls):
        cls.results = {name: measure(argv) for name, argv in cls.cases.items()}

    def groups(self, case):
        return self.results[case][0]

    def test_intensity1_desert(self):
        self.assertIn(frozenset({'Desert South', 'Desert East', 'Desert West'}), self.groups('i1'))

    def test_intensity2_no_desert_group(self):
        self.assertEqual([], containing(self.groups('i2'), 'Desert East'))

    def test_locked_drop_lobbies_bind_back_drop(self):
        # drop lobbies stay locked through intensity 3, but Skull 2 West's lobby only stays put below intensity 3
        self.assertTrue(any('Skull 2 West' in g for g in containing(self.groups('i2'), 'Skull Back Drop Drop Portal')))
        self.assertEqual([], containing(self.groups('i3'), 'Skull Back Drop Drop Portal'))

    def test_intensity4_back_drop_free(self):
        self.assertEqual([], containing(self.groups('i4'), 'Skull Back Drop Drop Portal'))

    def test_custom_intensity(self):
        self.assertIn(frozenset({'Desert South', 'Desert East', 'Desert West'}), self.groups('edges_none'))

    def test_world_unchanged(self):
        for case, (_, unchanged, _) in self.results.items():
            with self.subTest(case=case):
                self.assertTrue(unchanged)

    def test_matches_real_sectors(self):
        for case, (groups, _, real) in self.results.items():
            with self.subTest(case=case):
                self.assertEqual(sorted(map(sorted, real)), sorted(map(sorted, groups)))


if __name__ == '__main__':
    unittest.main()

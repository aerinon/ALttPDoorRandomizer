import logging
import os
import tempfile
import unittest
from unittest import mock

import yaml

import DoorShuffle
import Main
from CLI import parse_cli
from source.classes.BabelFish import BabelFish

BASE = ['--door_shuffle', 'crossed', '--dungeon_shuffle_algorithm', 'experimental',
        '--key_logic_algorithm', 'experimental', '--intensity', '3', '--shuffle', 'crossed',
        '--suppress_rom', '--spoiler', 'none', '--seed', '1']


class Stop(Exception):
    pass


def run(argv, link_entrances=None, prep_doors=None):
    """Main.main with the entrance shuffle and door prep hooks replaced; stops at the first Stop."""
    logging.disable(logging.WARNING)
    try:
        with mock.patch.object(Main, 'link_entrances_new', link_entrances or Main.link_entrances_new), \
                mock.patch.object(DoorShuffle, 'prep_world_for_doors_prototype',
                                  prep_doors or DoorShuffle.prep_world_for_doors_prototype):
            Main.main(parse_cli(BASE + argv), seed=1, fish=BabelFish(lang='en'))
    except Stop:
        pass
    finally:
        logging.disable(logging.NOTSET)


def at_entrance_shuffle(argv):
    """(owners, pool) of player 1 as entrance shuffle receives them."""
    seen = []

    def record(world, player):
        seen.append((dict(world.entrance_owner[player]), world.dungeon_pool.get(player)))
        raise Stop()

    run(argv, link_entrances=record)
    return seen[0]


class TestDungeonEntrancesPipeline(unittest.TestCase):
    def test_owners_set_before_er(self):
        owners, pool = at_entrance_shuffle(['--dungeon_entrances', 'free'])
        self.assertTrue(owners)
        self.assertTrue(pool)

    def test_vanilla_leaves_er_untouched(self):
        owners, pool = at_entrance_shuffle([])
        self.assertEqual({}, owners)
        self.assertIsNone(pool)

    def test_customizer_pins_applied(self):
        pins = {'Desert West': 'Eastern Palace', 'Sewers Drop Portal': 'Ice Palace'}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'pins.yaml')
            with open(path, 'w') as f:
                yaml.dump({'entrance_owners': {1: pins}}, f)
            owners, _ = at_entrance_shuffle(['--dungeon_entrances', 'free', '--customizer', path])
        self.assertEqual(pins, {name: owners[name] for name in pins})

    def test_pool_created_once(self):
        seen = {}
        original_er, original_prep = Main.link_entrances_new, DoorShuffle.prep_world_for_doors_prototype

        def record_er(world, player):
            seen['er'] = world.dungeon_pool[player]
            original_er(world, player)

        def record_prep(world, player):
            original_prep(world, player)
            seen['doors'] = world.dungeon_pool[player]
            raise Stop()

        run(['--dungeon_entrances', 'free', '--door_shuffle', 'paired'], record_er, record_prep)
        self.assertTrue(seen['er'])
        self.assertIs(seen['er'], seen['doors'])

    def test_one_sector_desert_without_its_back(self):
        """At intensity 1 Desert South, East and West share a sector. Without Desert Back that is Desert's only portal
        sector, so it goes to one builder."""
        from source.dungeon import DungeonGenLocalSearch
        built = {}
        original = DungeonGenLocalSearch.main_dungeon_builders

        def record(*args):
            built.update(original(*args))
            raise Stop()

        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'pins.yaml')
            with open(path, 'w') as f:
                yaml.dump({'entrance_owners': {1: {'Desert Back': 'Eastern Palace'}}}, f)
            with mock.patch.object(DungeonGenLocalSearch, 'main_dungeon_builders', record):
                run(['--dungeon_entrances', 'free', '--intensity', '1', '--customizer', path])
        self.assertIn('Desert Palace', built)
        self.assertNotIn('Desert Palace Back', built)

    def test_boss_exit_search_through_sanctuary_below_intensity_3(self):
        """Below intensity 3 the Sanctuary mirror route stays unconnected. A boss dungeon owning Sanctuary searches
        from it for its boss exit; reaching Sanctuary in both crystal states lists the route as an open door."""
        from DungeonGenerator import ExplorationState
        seen = {}
        original = DoorShuffle.refine_boss_exits

        def record(world, player):
            original(world, player)
            sanctuary = world.get_region('Sanctuary', player)
            state = ExplorationState(dungeon='Eastern Palace')
            state.visit_region(sanctuary)
            state.add_all_doors_check_unattached(sanctuary, world, player)
            state.add_all_doors_check_unattached(sanctuary, world, player)
            DoorShuffle.explore_state_not_inaccessible(state, world, player)
            seen['route'] = world.get_entrance('Sanctuary Mirror Route', player).connected_region
            raise Stop()

        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'pins.yaml')
            with open(path, 'w') as f:
                yaml.dump({'entrance_owners': {1: {'Sanctuary': 'Eastern Palace'}}}, f)
            with mock.patch.object(DoorShuffle, 'refine_boss_exits', record):
                run(['--dungeon_entrances', 'free', '--intensity', '1', '--customizer', path])
        self.assertIsNone(seen['route'])

    def test_standard_escape_rule_only_on_castle_portals(self):
        """Standard makes Hyrule Castle East and West destinations because the escape can't leave the castle. A
        castle portal another dungeon owns isn't part of the escape."""
        from source.dungeon import DungeonGenLocalSearch
        seen = {}

        def record(pool, sector_pool, portal_pool, gen_log, world, player):
            portal = world.get_portal('Hyrule Castle East', player)
            outside = {e.parent_region.name for e in world.get_region('Hyrule Castle East Portal', player).entrances}
            seen['destination'] = portal.destination
            seen['inaccessible'] = bool(outside & set(world.inaccessible_regions[player]))
            raise Stop()

        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'pins.yaml')
            with open(path, 'w') as f:
                yaml.dump({'entrance_owners': {1: {'Hyrule Castle East': 'Skull Woods'}}}, f)
            with mock.patch.object(DungeonGenLocalSearch, 'main_dungeon_builders', record):
                run(['--dungeon_entrances', 'free', '--shuffle', 'lite', '--mode', 'standard', '--customizer', path])
        self.assertEqual(seen['inaccessible'], seen['destination'])

if __name__ == '__main__':
    unittest.main()

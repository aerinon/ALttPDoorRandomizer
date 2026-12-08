import logging
import unittest
from types import SimpleNamespace

from CLI import parse_cli
from source.dungeon.DungeonEntrances import free_active, warn_ignored_pins, warn_inactive


def make_world(entrances='free', shuffle='crossed', doors='crossed', algorithm='experimental', pool=None,
               custom_pools=None):
    customizer = SimpleNamespace(get_custom_pools=lambda p: custom_pools) if custom_pools else None
    return SimpleNamespace(dungeon_entrances={1: entrances}, shuffle={1: shuffle}, doorShuffle={1: doors},
                           dungeon_shuffle_algorithm={1: algorithm}, dungeon_pool={1: pool} if pool else {},
                           customizer=customizer)


class TestDungeonEntrancesSetting(unittest.TestCase):
    def test_default_is_vanilla(self):
        self.assertEqual(parse_cli([]).dungeon_entrances[1], 'vanilla')

    def test_cli_free(self):
        self.assertEqual(parse_cli(['--dungeon_entrances', 'free']).dungeon_entrances[1], 'free')

    def test_active_matrix(self):
        self.assertTrue(free_active(make_world(), 1))
        self.assertFalse(free_active(make_world(shuffle='vanilla'), 1))
        self.assertFalse(free_active(make_world(shuffle='swapped'), 1))
        self.assertFalse(free_active(make_world(doors='basic'), 1))
        self.assertFalse(free_active(make_world(doors='vanilla'), 1))
        self.assertFalse(free_active(make_world(algorithm='classic'), 1))
        self.assertFalse(free_active(make_world(entrances='vanilla'), 1))

    def test_pool_membership(self):
        self.assertTrue(free_active(make_world(doors='basic', pool=[(['A', 'B'], [])]), 1))
        self.assertFalse(free_active(make_world(doors='crossed', pool=[(['A'], []), (['B'], [])]), 1))
        self.assertTrue(free_active(make_world(doors='basic', custom_pools=[['A', 'B'], ['C']]), 1))
        self.assertFalse(free_active(make_world(doors='crossed', custom_pools=[['A'], ['B']]), 1))

    def test_active_does_not_touch_pool(self):
        world = make_world(doors='crossed')
        free_active(world, 1)
        self.assertEqual(world.dungeon_pool, {})

    def test_swapped_warns(self):
        with self.assertLogs('', level='WARNING') as logs:
            warn_inactive(make_world(shuffle='swapped'), 1, mystery=False)
        self.assertEqual(len(logs.records), 1)
        self.assertIn('dungeon_entrances', logs.output[0])
        for world, mystery in ((make_world(shuffle='swapped'), True), (make_world(shuffle='vanilla'), False)):
            with self.assertNoLogs('', level='WARNING'):
                warn_inactive(world, 1, mystery=mystery)

    def test_ignored_pins_warn(self):
        def world_with(pins, **kwargs):
            world = make_world(**kwargs)
            world.customizer = SimpleNamespace(get_custom_pools=lambda p: None, get_entrance_owners=lambda p: pins)
            return world
        pins = {'Desert Back': 'Eastern Palace'}
        with self.assertLogs('', level='WARNING') as logs:
            warn_ignored_pins(world_with(pins, entrances='vanilla'), 1)
        self.assertIn('entrance_owners', logs.output[0])
        for world in (world_with(pins), world_with(None, entrances='vanilla'), make_world(entrances='vanilla')):
            with self.assertNoLogs('', level='WARNING'):
                warn_ignored_pins(world, 1)

    def test_settings_code_carries_setting(self):
        import base64
        from BaseClasses import Settings, settings_version
        for bit, value in ((0, 'vanilla'), (1, 'free')):
            args = parse_cli([])
            code = base64.b64encode(bytes(10) + bytes([settings_version, 0, 0, bit]), '+-'.encode()).decode()
            Settings.adjust_args_from_code(code, 1, args)
            self.assertEqual(args.dungeon_entrances[1], value)

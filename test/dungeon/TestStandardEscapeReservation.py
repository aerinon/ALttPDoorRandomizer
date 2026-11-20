import logging
import unittest

import Main
from CLI import parse_cli
from source.classes.BabelFish import BabelFish
from source.dungeon.EscapeNeeds import escape_needs


def generate_standard(seed, intensity):
    argv = ['--door_shuffle', 'crossed', '--intensity', str(intensity), '--dungeon_shuffle_algorithm', 'experimental',
            '--key_logic_algorithm', 'experimental', '--mode', 'standard', '--suppress_rom', '--spoiler', 'none',
            '--seed', str(seed)]
    logging.disable(logging.WARNING)
    try:
        return Main.main(parse_cli(argv), seed=seed, fish=BabelFish(lang='en'))
    finally:
        logging.disable(logging.NOTSET)


class TestStandardEscapeReservation(unittest.TestCase):
    """The escape keeps a spot free of dungeon items for each item it needs, chosen with the key doors, so the
    escape keys still fit."""

    @classmethod
    def setUpClass(cls):
        cls.world = generate_standard(1, 1)
        cls.builder = cls.world.dungeon_layouts[1]['Hyrule Castle']

    def test_reservation_leaves_room_for_the_escape_keys(self):
        self.assertIsNotNone(self.builder.escape_needs)
        self.assertLessEqual(len(self.builder.standard_reserved), self.builder.escape_needs.count)
        for name in self.builder.standard_reserved:
            item = self.world.get_location(name, 1).item
            with self.subTest(location=name):
                self.assertFalse(item.smallkey or item.bigkey or item.map or item.compass, item.name)

    def test_counting_leaves_the_world_unchanged(self):
        world, player = self.world, 1
        regions = [r for r in world.regions if r.player == player]
        spots = [e for r in regions for e in r.exits] + [loc for r in regions for loc in r.locations]
        before = [(spot, spot.access_rule, spot.verbose_rule) for spot in spots]
        exits = {r: list(r.exits) for r in regions}
        items = {loc: loc.item for r in regions for loc in r.locations}
        small = {door: door.smallKey for door in world.doors if door.player == player}
        bosses = {d: dict(d.bosses) for d in world.dungeons if d.player == player}
        key_logic = world.key_logic[player]
        escape_needs(world, player)
        for spot, access, verbose in before:
            self.assertIs(access, spot.access_rule, spot.name)
            self.assertIs(verbose, spot.verbose_rule, spot.name)
        self.assertEqual(exits, {r: list(r.exits) for r in regions})
        self.assertEqual(items, {loc: loc.item for r in regions for loc in r.locations})
        self.assertEqual(small, {door: door.smallKey for door in world.doors if door.player == player})
        self.assertEqual(bosses, {d: dict(d.bosses) for d in world.dungeons if d.player == player})
        self.assertIs(key_logic, world.key_logic[player])


if __name__ == '__main__':
    unittest.main()

import logging
import unittest

import Main
from BaseClasses import World
from CLI import parse_cli
from source.classes.BabelFish import BabelFish
from source.dungeon.DungeonEntrances import anchors, drop_owner, owned_portals
from source.dungeon.DungeonGenerationCommon import dungeon_portals


class Stop(Exception):
    pass


def generate_until_doors(owners, extra=()):
    """The world of the first seed of 1-8 whose door generation succeeds with owners set just before it."""
    argv = ['--door_shuffle', 'crossed', '--dungeon_shuffle_algorithm', 'experimental',
            '--key_logic_algorithm', 'experimental', '--shuffle', 'vanilla', '--suppress_rom', '--spoiler', 'none',
            *extra]
    original = Main.link_doors_prototype
    captured = []

    def link_with_owners(world, player):
        world.entrance_owner[player] = dict(owners)
        original(world, player)
        captured.append(world)
        raise Stop()

    Main.link_doors_prototype = link_with_owners
    logging.disable(logging.WARNING)
    try:
        for seed in range(1, 9):
            try:
                Main.main(parse_cli(argv + ['--seed', str(seed)]), seed=seed, fish=BabelFish(lang='en'))
            except Stop:
                return captured[-1]
            except Exception:
                continue
    finally:
        Main.link_doors_prototype = original
        logging.disable(logging.NOTSET)
    raise RuntimeError('no seed generated doors')


class TestDungeonEntrancesOwners(unittest.TestCase):

    def test_vanilla_lookups(self):
        args = parse_cli(['--suppress_rom', '--spoiler', 'none'])
        world = World(args.multi, args.shuffle, args.door_shuffle, args.logic, args.mode, args.swords,
                      args.difficulty, args.item_functionality, args.timer, args.progressive, args.goal,
                      args.algorithm, args.accessibility, args.shuffleganon, args.custom, args.customitemarray,
                      args.hints, args.spoiler)
        self.assertEqual(dungeon_portals['Desert Palace'], owned_portals(world, 1, 'Desert Palace'))
        self.assertEqual('Skull Woods', drop_owner(world, 1, 'Skull Back Drop Drop Portal'))
        self.assertEqual(['Hyrule Castle South'], anchors(world, 1)['Hyrule Castle'])
        world.mode[1] = 'standard'
        self.assertEqual(['Hyrule Castle South', 'Sanctuary'], anchors(world, 1)['Hyrule Castle'])

    def test_moved_portal_builds_into_owner(self):
        world = generate_until_doors({'Desert West': 'Eastern Palace'}, ['--intensity', '3'])
        self.assertEqual('Eastern Palace', world.get_region('Desert West Portal', 1).dungeon.name)

    def test_moved_drop_builds_into_owner(self):
        world = generate_until_doors({'Sewers Drop Portal': 'Eastern Palace'}, ['--intensity', '4'])
        self.assertEqual('Eastern Palace', world.get_region('Sewers Drop Portal', 1).dungeon.name)

    def test_moved_drop_builds_into_owner_locked(self):
        """Below intensity 4 a drop's landing is locked to its sector; the landing follows the drop's owner."""
        world = generate_until_doors({'Sewers Drop Portal': 'Eastern Palace'}, ['--intensity', '3'])
        self.assertEqual('Eastern Palace', world.get_region('Sewers Drop Portal', 1).dungeon.name)
        self.assertEqual('Eastern Palace', world.get_region('Sewers Rat Path', 1).dungeon.name)

    def test_moved_skull_drop_builds_into_owner_locked(self):
        world = generate_until_doors({'Skull Pinball Drop Portal': 'Ice Palace'}, ['--intensity', '3'])
        self.assertEqual('Ice Palace', world.get_region('Skull Pinball Drop Portal', 1).dungeon.name)

    def test_copy_world_keeps_owners(self):
        world = generate_until_doors({'Desert West': 'Eastern Palace'}, ['--intensity', '3'])
        self.assertEqual(world.entrance_owner, Main.copy_world(world).entrance_owner)


if __name__ == '__main__':
    unittest.main()

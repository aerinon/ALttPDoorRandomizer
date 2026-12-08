import logging
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import yaml

import Main
from CLI import parse_cli
from source.classes.BabelFish import BabelFish
from source.dungeon import DungeonGenLocalSearch
from source.dungeon.DungeonEntrances import OwnerAllocationError, portal_owner, splits_front_back
from source.dungeon.DungeonGenerationCommon import GenerationException, is_blind_escort_door

BASE = ['--door_shuffle', 'crossed', '--dungeon_shuffle_algorithm', 'experimental', '--key_logic_algorithm',
        'experimental', '--intensity', '3', '--suppress_rom', '--spoiler', 'none']
# Hera owns Desert Back and both Turtle Rock ledge portals; Desert Back often shares a ledge with one of them
HERA_PINS = {'Desert Back': 'Tower of Hera', 'Turtle Rock Eye Bridge': 'Tower of Hera',
             'Turtle Rock Lazy Eyes': 'Tower of Hera'}
# Skull Woods keeps only Skull 3 and shares a two-dungeon pool with Hera (a paired-pool layout)
SKULL_PAIR = {
    'entrance_owners': {1: {
        'Desert Back': 'Desert Palace',
        'Desert East': 'Agahnims Tower',
        'Desert West': 'Desert Palace',
        'Hyrule Castle East': 'Ganons Tower',
        'Hyrule Castle West': 'Hyrule Castle',
        'Sanctuary': 'Ganons Tower',
        'Sewers Drop Portal': 'Ganons Tower',
        'Skull 1': 'Tower of Hera',
        'Skull 2 East': 'Tower of Hera',
        'Skull 2 West': 'Tower of Hera',
        'Skull Back Drop Drop Portal': 'Tower of Hera',
        'Skull Left Drop Drop Portal': 'Tower of Hera',
        'Skull Pinball Drop Portal': 'Tower of Hera',
        'Skull Pot Circle Drop Portal': 'Tower of Hera',
        'Turtle Rock Chest': 'Turtle Rock',
        'Turtle Rock Eye Bridge': 'Swamp Palace',
        'Turtle Rock Lazy Eyes': 'Thieves Town'}},
    'doors': {1: {'pools': [
        ['Tower of Hera', 'Skull Woods'],
        ['Agahnims Tower', 'Desert Palace'],
        ['Swamp Palace', 'Thieves Town', 'Turtle Rock'],
        ['Ganons Tower', 'Hyrule Castle'],
        ['Eastern Palace', 'Palace of Darkness'],
        ['Ice Palace', 'Misery Mire']]}}}


def pin_owners(owners):
    return {'entrance_owners': {1: owners}}


SKULL_PORTALS = ('Skull 1', 'Skull 2 East', 'Skull 2 West')
SKULL_HOLES = ('Skull Back Drop Drop Portal', 'Skull Left Drop Drop Portal', 'Skull Pinball Drop Portal',
               'Skull Pot Circle Drop Portal')
# Hyrule Castle owns a Turtle Rock lobby and Desert West besides its own South and Sanctuary (standard allows two)
HC_EXTRA = {'Desert West': 'Hyrule Castle', 'Turtle Rock Eye Bridge': 'Hyrule Castle',
            'Hyrule Castle East': 'Tower of Hera', 'Hyrule Castle West': 'Thieves Town'}
# Hyrule Castle owns the whole Skull Woods forest unit: its portals and its holes
HC_FOREST = dict({p: 'Hyrule Castle' for p in SKULL_PORTALS + SKULL_HOLES},
                 **{'Hyrule Castle East': 'Palace of Darkness', 'Hyrule Castle West': 'Swamp Palace'})
# with followlinked drops the forest splits: Hyrule Castle owns two of its portals and every hole
FOREST_PORTALS = ('Skull 1', 'Skull 2 East')
HC_WOODS = dict({p: 'Hyrule Castle' for p in FOREST_PORTALS + SKULL_HOLES},
                **{'Skull 2 West': 'Skull Woods', 'Hyrule Castle East': 'Palace of Darkness',
                   'Hyrule Castle West': 'Swamp Palace'})
STANDARD = ['--shuffle', 'crossed', '--mode', 'standard', '--dungeon_entrances', 'free']
STANDARD_FOLLOWLINKED = STANDARD + ['--skullwoods', 'followlinked']


class Stop(Exception):
    pass


def at_builders(argv, seed, customizer=None, inspect=None):
    """Runs generation to the end of sector assignment and hands inspect(world, player, builders) the result."""
    original = DungeonGenLocalSearch.main_dungeon_builders

    def hook(pool, sector_pool, portal_pool, gen_log, world, player):
        builders = original(pool, sector_pool, portal_pool, gen_log, world, player)
        if inspect:
            inspect(world, player, builders)
        raise Stop()

    logging.disable(logging.WARNING)
    try:
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(DungeonGenLocalSearch, 'main_dungeon_builders', hook):
            extra = []
            if customizer:
                path = os.path.join(d, 'custom.yaml')
                with open(path, 'w') as f:
                    yaml.dump(customizer, f)
                extra = ['--customizer', path]
            Main.main(parse_cli(BASE + argv + extra + ['--seed', str(seed)]), seed=seed, fish=BabelFish(lang='en'))
    except Stop:
        pass
    finally:
        logging.disable(logging.NOTSET)


def through_doors(argv, seed, customizer):
    """Whether generation gets through door shuffle."""
    def stop(original):
        def wrapper(*a, **k):
            original(*a, **k)
            raise Stop()
        return wrapper

    logging.disable(logging.WARNING)
    try:
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(Main, 'link_doors_prototype', stop(Main.link_doors_prototype)), \
                mock.patch.object(Main, 'link_doors', stop(Main.link_doors)):
            path = os.path.join(d, 'custom.yaml')
            with open(path, 'w') as f:
                yaml.dump(customizer, f)
            Main.main(parse_cli(BASE + argv + ['--customizer', path, '--seed', str(seed)]), seed=seed,
                      fish=BabelFish(lang='en'))
    except Stop:
        return True
    except GenerationException:
        return False
    finally:
        logging.disable(logging.NOTSET)
    return True


class TestFreeGeneratorFixes(unittest.TestCase):

    def test_blind_escort_door(self):
        """With Blind as Thieves Town's boss, the boss room's only door can't be a portal: the maiden is led there
        inside the dungeon."""
        def world(boss):
            dungeon = SimpleNamespace(boss=SimpleNamespace(enemizer_name=boss))
            return SimpleNamespace(get_dungeon=lambda name, player: dungeon)
        door = SimpleNamespace(name='Thieves Boss SE')
        self.assertTrue(is_blind_escort_door(door, world('Blind'), 1))
        self.assertFalse(is_blind_escort_door(door, world('Moldorm'), 1))
        self.assertFalse(is_blind_escort_door(SimpleNamespace(name='Thieves Lobby N Edge'), world('Blind'), 1))

    def test_free_builds_skull_and_desert_whole(self):
        """Entrance shuffle by owner treats a dungeon's portals as one connector, so door generation builds Skull Woods
        and Desert whole under free; free off keeps the Front/Back halves."""
        for entrances, split in (('free', False), ('vanilla', True)):
            seen = {}

            def inspect(world, player, builders):
                seen['split'] = splits_front_back(world, player, 'Desert Palace')
                seen['names'] = set(builders)

            at_builders(['--shuffle', 'crossed', '--dungeon_entrances', entrances], 1, inspect=inspect)
            with self.subTest(entrances=entrances):
                self.assertEqual(split, seen['split'])
                self.assertEqual(split, 'Desert Palace Front' in seen['names'])
                self.assertEqual(split, 'Skull Woods Front' in seen['names'])

    def test_back_portals_depend_on_their_ledge(self):
        """Desert Back or Skull 3 sharing an inaccessible ledge with a destination portal of the same unsplit dungeon
        is entered from that ledge, so it depends on the destination and is never a start."""
        checked = 0
        for seed in range(1, 7):
            def inspect(world, player, builders):
                nonlocal checked
                for back in ('Desert Back', 'Skull 3'):
                    portal = world.get_portal(back, player)
                    owner = portal_owner(world, player, back)
                    outside = {e.parent_region.name for e in world.get_region(back + ' Portal', player).entrances}
                    shared = [p for p in ('Turtle Rock Eye Bridge', 'Turtle Rock Lazy Eyes', 'Desert West', 'Skull 2 West')
                              if p != back and portal_owner(world, player, p) == owner and world.get_portal(p, player).destination
                              and outside & {e.parent_region.name for e in world.get_region(p + ' Portal', player).entrances}]
                    if shared and not portal.destination:
                        checked += 1
                        self.assertIsNotNone(portal.dependent, (seed, back, owner))

            at_builders(['--shuffle', 'dungeonssimple', '--dungeon_entrances', 'free'], seed,
                        {'entrance_owners': {1: HERA_PINS}}, inspect)
        self.assertGreater(checked, 0)

    def test_single_portal_dungeon_in_a_pair_branches(self):
        """Skull Woods with only Skull 3 in a pool with Hera has valid layouts; branching must find one."""
        for seed in range(1, 16):
            with self.subTest(seed=seed):
                try:
                    at_builders(['--shuffle', 'crossed', '--dungeon_entrances', 'free'], seed, SKULL_PAIR)
                except GenerationException as e:
                    self.assertNotIn('branching', str(e))


    def test_escape_enters_only_through_the_south_portal(self):
        """In standard the escape starts at Hyrule Castle South, so every other portal the castle owns is a destination,
        whatever its name."""
        seen = {}

        def inspect(world, player, builders):
            seen.update({p: world.get_portal(p, player).destination for p in HC_EXTRA if HC_EXTRA[p] == 'Hyrule Castle'})
            seen['Hyrule Castle South'] = world.get_portal('Hyrule Castle South', player).destination

        at_builders(STANDARD, 1, pin_owners(HC_EXTRA), inspect)
        self.assertFalse(seen.pop('Hyrule Castle South'))
        self.assertEqual({p: True for p in seen}, seen)

    def test_castle_keeps_acquired_holes_with_acquired_portals(self):
        """In standard, holes Hyrule Castle acquired go to the same half as its acquired portals: a hole may open only
        from the overworld side of one of them."""
        for seed in range(1, 4):
            halves = {}

            def inspect(world, player, builders):
                for name in ('Hyrule Castle Sewers', 'Hyrule Castle Dungeon'):
                    regions = {r.name for s in builders[name].sectors for r in s.regions}
                    for item in FOREST_PORTALS + SKULL_HOLES:
                        region = item if item in SKULL_HOLES else item + ' Portal'
                        if region in regions:
                            halves[item] = name

            at_builders(STANDARD_FOLLOWLINKED, seed, pin_owners(HC_WOODS), inspect)
            with self.subTest(seed=seed):
                self.assertEqual(set(FOREST_PORTALS + SKULL_HOLES), set(halves))
                self.assertEqual(1, len(set(halves.values())), halves)

    def test_escape_owning_the_forest_builds(self):
        """The escape never enters by a hole, but a hole the castle owns whose rooms are reached only through it is a
        later way in, so the castle can own forest portals and every forest hole."""
        built = sum(through_doors(STANDARD_FOLLOWLINKED, seed, pin_owners(HC_WOODS)) for seed in range(1, 5))
        self.assertGreaterEqual(built, 3)

    def test_standard_refuses_the_castle_the_whole_forest(self):
        """The whole forest unit brings three portals, more than the two standard lets the castle block in the rain."""
        with self.assertRaises(OwnerAllocationError):
            at_builders(STANDARD, 1, pin_owners(HC_FOREST))

if __name__ == '__main__':
    unittest.main()

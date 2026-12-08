import logging
import os
import tempfile
import unittest
from unittest import mock

import yaml

import Main
from BaseClasses import RegionType
from CLI import parse_cli
from source.classes.BabelFish import BabelFish
from source.dungeon.DungeonEntrances import (ANCHORS, LITE_PROMISES, SKULL_DROPS, OwnerAllocationError,
                                             entrance_units, free_active, lite_promised_world, owned_drops,
                                             owned_portals)
from source.dungeon.DungeonGenLocalSearch import DoorFlags
from source.overworld.EntranceShuffle2 import linked_drop_map, portal_exit_map

LW, DW = RegionType.LightWorld, RegionType.DarkWorld
SEEDS = range(1, 11)
BASE = ['--door_shuffle', 'crossed', '--dungeon_shuffle_algorithm', 'experimental',
        '--key_logic_algorithm', 'experimental', '--intensity', '3', '--dungeon_entrances', 'free',
        '--suppress_rom', '--spoiler', 'none']
# owners that move units across worlds and dungeons; valid in open and inverted for full, dungeonsfull and lite
PINS = {'Desert Back': 'Swamp Palace', 'Turtle Rock Chest': 'Eastern Palace', 'Hyrule Castle West': 'Thieves Town',
        'Sanctuary': 'Palace of Darkness', 'Sewers Drop Portal': 'Palace of Darkness'}


class _AfterEntranceShuffle(Exception):
    pass


def after_entrance_shuffle(argv, seed, customizer=None):
    """The world right after entrance shuffle, generated with argv and an optional customizer dict."""
    original = Main.link_entrances_new

    def stop_after(world, player):
        original(world, player)
        raise _AfterEntranceShuffle(world)

    Main.link_entrances_new = stop_after
    logging.disable(logging.WARNING)
    try:
        with tempfile.TemporaryDirectory() as d:
            extra = []
            if customizer:
                path = os.path.join(d, 'custom.yaml')
                with open(path, 'w') as f:
                    yaml.dump(customizer, f)
                extra = ['--customizer', path]
            Main.main(parse_cli(BASE + argv + extra + ['--seed', str(seed)]), seed=seed, fish=BabelFish(lang='en'))
    except _AfterEntranceShuffle as stop:
        return stop.args[0]
    finally:
        Main.link_entrances_new = original
        logging.disable(logging.NOTSET)
    raise AssertionError('entrance shuffle did not run')


def entered_from(world, region_name, player=1):
    return {e.parent_region.type for e in world.get_region(region_name, player).entrances
            if e.parent_region.type in (LW, DW)}


def dungeon_worlds(world, player=1):
    """dungeon -> the worlds its portal regions and Drop Portal regions are entered from"""
    result = {}
    for dungeon in ANCHORS:
        regions = [f'{p} Portal' for p in owned_portals(world, player, dungeon)] + owned_drops(world, player, dungeon)
        result[dungeon] = set().union(*(entered_from(world, r, player) for r in regions))
    return result


def worlds(argv, pins=PINS):
    """(label, world) for a pinned generation and then fresh seeds."""
    yield 'pinned', after_entrance_shuffle(argv, 1, {'entrance_owners': {1: pins}})
    for seed in SEEDS:
        yield seed, after_entrance_shuffle(argv, seed)


class TestFreeEntrancesWorlds(unittest.TestCase):
    def test_portal_exit_map(self):
        from DoorShuffle import portal_map
        self.assertEqual({p: v[1] for p, v in portal_map.items()}, portal_exit_map)

    def test_whole_dungeon_one_world(self):
        for shuffle in ('full', 'dungeonsfull', 'lite'):
            for mode in ('open', 'inverted'):
                for label, world in worlds(['--shuffle', shuffle, '--mode', mode]):
                    with self.subTest(shuffle=shuffle, mode=mode, seed=label):
                        self.assertTrue(free_active(world, 1))
                        split = {d: w for d, w in dungeon_worlds(world).items() if len(w) != 1}
                        self.assertEqual({}, split)

    def test_dungeons_keep_a_reachable_entrance(self):
        """A dungeon with several entrances has one outside the regions reached only through dungeons."""
        from DoorShuffle import find_inaccessible_regions
        for shuffle in ('full', 'dungeonsfull', 'lite', 'lean', 'crossed'):
            for mode in ('open', 'inverted'):
                for label, world in worlds(['--shuffle', shuffle, '--mode', mode]):
                    find_inaccessible_regions(world, 1)
                    inaccessible = set(world.inaccessible_regions[1])
                    for dungeon in ANCHORS:
                        portals = owned_portals(world, 1, dungeon)
                        outside = {e.parent_region.name for p in portals
                                   for e in world.get_region(f'{p} Portal', 1).entrances}
                        with self.subTest(shuffle=shuffle, mode=mode, seed=label, dungeon=dungeon):
                            if len(portals) > 1:
                                self.assertTrue(outside - inaccessible, sorted(outside))

    def test_fixed_portal_is_a_reachable_entrance(self):
        """dungeonsfull leaves Sanctuary at the graveyard, so its owner already has a reachable entrance. These owners
        leave the inverted light world four reachable dungeon entrances for Hera, Mire, Hyrule Castle and one more."""
        owners = {'Skull Back Drop Drop Portal': 'Swamp Palace', 'Skull Pot Circle Drop Portal': 'Skull Woods',
                  'Skull 1': 'Eastern Palace', 'Desert Back': 'Turtle Rock', 'Turtle Rock Eye Bridge': 'Ice Palace',
                  'Desert East': 'Thieves Town', 'Desert West': 'Desert Palace', 'Turtle Rock Chest': 'Misery Mire',
                  'Turtle Rock Lazy Eyes': 'Desert Palace', 'Hyrule Castle East': 'Hyrule Castle',
                  'Sanctuary': 'Tower of Hera', 'Skull Pinball Drop Portal': 'Desert Palace',
                  'Skull 2 West': 'Desert Palace', 'Hyrule Castle West': 'Ganons Tower',
                  'Sewers Drop Portal': 'Misery Mire', 'Skull 2 East': 'Palace of Darkness',
                  'Skull Left Drop Drop Portal': 'Eastern Palace'}
        argv = ['--shuffle', 'dungeonsfull', '--mode', 'inverted', '--skullwoods', 'followlinked']
        for seed in range(1, 4):
            world = after_entrance_shuffle(argv, seed, {'entrance_owners': {1: owners}})
            with self.subTest(seed=seed):
                self.assertEqual({LW}, entered_from(world, 'Sanctuary Portal'))
                self.assertEqual({}, {d: w for d, w in dungeon_worlds(world).items() if len(w) != 1})

    def test_lite_owner_shuffle_spares_reachable_entrances(self):
        """Lite places the promised dungeons first. These owners give the dark world nine of them; when their extra
        exits come first on reachable entrances, the main shuffle still needs one reachable entrance per dark world
        must-exit."""
        import inspect
        import RaceRandom
        from source.overworld import EntranceShuffle2 as ES2
        owners = {'Hyrule Castle East': 'Tower of Hera', 'Desert West': 'Desert Palace',
                  'Hyrule Castle West': 'Misery Mire', 'Turtle Rock Lazy Eyes': 'Turtle Rock',
                  'Desert Back': 'Ganons Tower', 'Sanctuary': 'Palace of Darkness',
                  'Sewers Drop Portal': 'Palace of Darkness', 'Turtle Rock Eye Bridge': 'Ganons Tower',
                  'Skull 1': 'Swamp Palace', 'Skull 2 East': 'Swamp Palace', 'Skull 2 West': 'Swamp Palace',
                  'Skull Back Drop Drop Portal': 'Swamp Palace', 'Skull Left Drop Drop Portal': 'Swamp Palace',
                  'Skull Pinball Drop Portal': 'Swamp Palace', 'Skull Pot Circle Drop Portal': 'Swamp Palace',
                  'Desert East': 'Thieves Town', 'Turtle Rock Chest': 'Ice Palace'}
        must = {e for group in ES2.LW_Must_Exit + ES2.DW_Must_Exit
                for e in (group if isinstance(group, tuple) else (group,))}
        original = RaceRandom.shuffle

        def reachable_last(items):
            original(items)
            if inspect.stack()[1].function == 'do_limited_owner_shuffle':
                items.sort(key=lambda e: e not in must)  # popped from the end: reachable entrances go first

        with mock.patch.object(RaceRandom, 'shuffle', reachable_last):
            for seed in range(1, 4):
                world = after_entrance_shuffle(['--shuffle', 'lite'], seed, {'entrance_owners': {1: owners}})
                with self.subTest(seed=seed):
                    self.assertEqual({}, {d: w for d, w in dungeon_worlds(world).items() if len(w) != 1})

    def test_linked_pair_owner_world(self):
        pins = {'Sanctuary': 'Ice Palace', 'Sewers Drop Portal': 'Ice Palace'}
        for seed in SEEDS:
            world = after_entrance_shuffle(['--shuffle', 'full'], seed, {'entrance_owners': {1: pins}})
            with self.subTest(seed=seed):
                ice = entered_from(world, 'Ice Portal')
                self.assertEqual(1, len(ice))
                self.assertEqual(ice, entered_from(world, 'Sanctuary Portal'))
                self.assertEqual(ice, entered_from(world, 'Sewers Drop Portal'))

    def test_lite_promises_hold(self):
        for mode in ('open', 'inverted'):
            for label, world in worlds(['--shuffle', 'lite', '--mode', mode]):
                found = dungeon_worlds(world)
                for dungeon in LITE_PROMISES:
                    with self.subTest(mode=mode, seed=label, dungeon=dungeon):
                        self.assertEqual({lite_promised_world(world, 1, dungeon)}, found[dungeon])

    def test_linked_pair_world_without_dark_spots(self):
        """Inverted has no dark world linked spot outside Skull Woods, so the Sanctuary pair stays in the light world."""
        for mode, expected in (('inverted', LW), ('open', None)):
            world = after_entrance_shuffle(['--shuffle', 'full', '--mode', mode], 1)
            units = entrance_units(world, 1, DoorFlags.for_player(world, 1))
            sanctuary = next(u for u in units if 'Sanctuary' in u.portals)
            with self.subTest(mode=mode):
                self.assertEqual(expected, sanctuary.fixed_world)

    def test_lite_standard_world_split(self):
        """Lite's leftover shuffle has no single-entrance exits to absorb slack, and dungeons that took spare portals are
        fixed-size caves. Over a range of seeds every generation still places every dungeon in one world."""
        for seed in range(1, 51):
            world = after_entrance_shuffle(['--shuffle', 'lite', '--mode', 'standard'], seed)
            with self.subTest(seed=seed):
                self.assertEqual({}, {d: w for d, w in dungeon_worlds(world).items() if len(w) != 1})

    def test_linked_spot_capacity(self):
        """Inverted followlinked has two dark world linked spots, both Skull Woods pairs. With the Sanctuary pair owned
        by a dark world dungeon, no other dark world dungeon may also take both Skull pairs."""
        argv = ['--shuffle', 'lite', '--mode', 'inverted', '--skullwoods', 'followlinked']
        sanctuary = {'Sanctuary': 'Ice Palace', 'Sewers Drop Portal': 'Ice Palace'}
        both_skull_pairs = {**sanctuary, 'Skull 1': 'Misery Mire', 'Skull Pot Circle Drop Portal': 'Misery Mire',
                            'Skull 2 East': 'Turtle Rock', 'Skull Back Drop Drop Portal': 'Turtle Rock'}
        with self.assertRaisesRegex(OwnerAllocationError, 'hole spot'):
            after_entrance_shuffle(argv, 1, {'entrance_owners': {1: both_skull_pairs}})
        for seed in SEEDS:
            world = after_entrance_shuffle(argv, seed, {'entrance_owners': {1: sanctuary}})
            with self.subTest(seed=seed):
                self.assertEqual({DW}, entered_from(world, 'Sanctuary Portal'))
                dark = [d for d in ('Ice Palace', 'Misery Mire', 'Turtle Rock', 'Ganons Tower')
                        if lite_promised_world(world, 1, d) == DW]
                pairs = sum(1 for d in dark for p in ('Skull 1', 'Skull 2 East') if p in owned_portals(world, 1, d))
                self.assertLessEqual(pairs + 1, 2)

    def test_hyrule_castle_follows_its_holes(self):
        """Hyrule Castle has no fixed world outside standard: owning a forest hole puts all of it in the dark world."""
        for seed in SEEDS:
            world = after_entrance_shuffle(['--shuffle', 'full', '--skullwoods', 'loose'], seed)
            if set(SKULL_DROPS) & set(owned_drops(world, 1, 'Hyrule Castle')):
                with self.subTest(seed=seed):
                    self.assertEqual({DW}, dungeon_worlds(world)['Hyrule Castle'])

    def test_crossed_allows_mixed(self):
        pins = {'Desert Back': 'Swamp Palace', 'Turtle Rock Chest': 'Swamp Palace', 'Skull 2 West': 'Swamp Palace',
                'Hyrule Castle West': 'Swamp Palace'}
        mixed = 0
        for label, world in worlds(['--shuffle', 'crossed'], pins):
            mixed += any(len(w) > 1 for w in dungeon_worlds(world).values())
        self.assertGreater(mixed, 0)
        logging.disable(logging.WARNING)
        try:
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, 'pins.yaml')
                with open(path, 'w') as f:
                    yaml.dump({'entrance_owners': {1: pins}}, f)
                for seed in range(1, 6):
                    try:
                        world = Main.main(parse_cli(BASE + ['--shuffle', 'crossed', '--customizer', path,
                                                            '--outputpath', d, '--seed', str(seed)]),
                                          seed=seed, fish=BabelFish(lang='en'))
                        break
                    except Exception as e:  # only generation failures unrelated to entrance shuffle are retried
                        if type(e).__name__ not in ('GenerationException', 'FillError'):
                            raise
                else:
                    self.fail('no seed generates')
        finally:
            logging.disable(logging.NOTSET)
        self.assertEqual(pins, {name: world.entrance_owner[1][name] for name in pins})

    def test_pinned_entrance_and_owner(self):
        custom = {'entrance_owners': {1: {'Desert West': 'Swamp Palace'}},
                  'entrances': {1: {'two-way': {'Hype Cave': portal_exit_map['Desert West']}}}}
        for shuffle in ('full', 'lite', 'crossed'):
            world = after_entrance_shuffle(['--shuffle', shuffle], 1, custom)
            with self.subTest(shuffle=shuffle):
                self.assertEqual('Swamp Palace', world.entrance_owner[1]['Desert West'])
                hype = world.get_entrance('Hype Cave', 1)
                self.assertEqual('Desert West Portal', hype.connected_region.name)
                if shuffle != 'crossed':
                    self.assertEqual({DW}, dungeon_worlds(world)['Swamp Palace'])


if __name__ == '__main__':
    unittest.main()


class TestUnshuffledGanon(unittest.TestCase):
    MODES = ('lite', 'lean', 'full', 'crossed', 'dungeonsfull', 'dungeonssimple', 'simple', 'restricted')

    def test_ganons_tower_keeps_its_entrance(self):
        """With Ganon unshuffled Ganons Tower stays on its entrance (Agahnims Tower's in inverted) in every mode, and
        Agahnims Tower still gets a place."""
        for shuffle in self.MODES:
            for mode, gt in (('open', 'Ganons Tower'), ('inverted', 'Agahnims Tower')):
                for entrances in ('free', 'vanilla'):
                    world = after_entrance_shuffle(['--shuffle', shuffle, '--mode', mode, '--shuffleganon',
                                                    '--dungeon_entrances', entrances], 1)
                    with self.subTest(shuffle=shuffle, mode=mode, entrances=entrances):
                        tower = world.get_region('Ganons Tower Portal', 1)
                        self.assertEqual([gt], [e.name for e in tower.entrances if e.parent_region.type in (LW, DW)])
                        self.assertIsNotNone(world.get_entrance('Agahnims Tower Exit', 1).connected_region)


class TestForestWest(unittest.TestCase):

    def test_skull_2_west_is_a_must_exit(self):
        """With the forest not handled as a unit, dungeonsfull must serve Forest West, or the dungeons placed on both
        of its entrances can't be reached."""
        from source.overworld import EntranceShuffle2 as ES2
        seen = []
        original = ES2.split_caves_by_world

        def record(caves, free, must_exit, isolated, avail):
            seen.append({w: list(e) for w, e in must_exit.items()})
            return original(caves, free, must_exit, isolated, avail)

        with mock.patch.object(ES2, 'split_caves_by_world', record):
            for skull in ('loose', 'followlinked'):
                after_entrance_shuffle(['--shuffle', 'dungeonsfull', '--skullwoods', skull], 1)
        self.assertEqual(2, len(seen))
        for must_exit in seen:
            self.assertIn('Skull Woods Second Section Door (West)', must_exit['DarkWorld'])


class TestClusterDropOptions(unittest.TestCase):

    def test_followlinked_forest_doors_go_with_their_drops(self):
        """Simple and restricted with followlinked and linked drops: the forest doors whose exits the north and back
        holes take are left for the drop shuffle. Under free the forest is a spot whose occupant owns the holes, so
        the pairs hold only with free off."""
        for shuffle in ('simple', 'restricted'):
            for entrances in ('free', 'vanilla'):
                world = after_entrance_shuffle(['--shuffle', shuffle, '--skullwoods', 'followlinked', '--linked_drops',
                                                'linked', '--dungeon_entrances', entrances], 1)
                placed = {rec['exit']: ent for (ent, _, _), rec in world.spoiler.entrances.items()}
                if entrances == 'free':
                    continue
                with self.subTest(shuffle=shuffle, entrances=entrances):
                    for drop, ext in (('Skull Pot Circle Drop Portal', 'Skull Woods First Section Exit'),
                                      ('Skull Back Drop Drop Portal', 'Skull Woods Second Section Exit (East)')):
                        self.assertEqual(placed[ext], linked_drop_map[placed[drop]])

    def test_independent_drops_serve_the_pyramid_ledge(self):
        """Simple places every connector first; with independent drops the pyramid ledge takes a cave a hole drops
        into."""
        for mode in ('open', 'standard'):
            for entrances in ('free', 'vanilla'):
                world = after_entrance_shuffle(['--shuffle', 'simple', '--mode', mode, '--linked_drops', 'independent',
                                                '--dungeon_entrances', entrances], 1)
                with self.subTest(mode=mode, entrances=entrances):
                    cave = world.get_entrance('Pyramid Entrance', 1).connected_region
                    self.assertTrue(any(e.name.endswith(('Hole', 'Drop', 'Tree', 'Hole (North)', 'Hole (East)',
                                                         'Hole (West)', 'Grave'))
                                        and e.parent_region.type in (LW, DW) for e in cave.entrances))


class TestHyruleCastleWorld(unittest.TestCase):
    PAIR = {'entrance_owners': {1: {'Sanctuary': 'Hyrule Castle', 'Sewers Drop Portal': 'Hyrule Castle'}},
            'entrances': {1: {'two-way': {'Pyramid Entrance': 'Sanctuary Exit'},
                              'entrances': {'Pyramid Hole': 'Sewers Drop Portal'}}}}

    def test_drop_pair_decides(self):
        """Outside standard Hyrule Castle's world follows its drop pair, even to the dark world."""
        for shuffle in ('full', 'dungeonsfull'):
            world = after_entrance_shuffle(['--shuffle', shuffle], 1, self.PAIR)
            with self.subTest(shuffle=shuffle):
                self.assertEqual({DW}, dungeon_worlds(world)['Hyrule Castle'])

    def test_standard_keeps_the_light_world(self):
        for shuffle in ('full', 'dungeonsfull', 'simple'):
            for seed in range(1, 4):
                world = after_entrance_shuffle(['--shuffle', shuffle, '--mode', 'standard'], seed)
                with self.subTest(shuffle=shuffle, seed=seed):
                    self.assertEqual({LW}, dungeon_worlds(world)['Hyrule Castle'])

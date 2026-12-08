import logging
import os
import tempfile
import unittest

import yaml

import Main
from BaseClasses import RegionType
from CLI import parse_cli
from source.classes.BabelFish import BabelFish
from source.dungeon.DungeonEntrances import (ANCHORS, SKULL_DROPS, _overworld_entrances, drop_owner, free_active,
                                             owned_portals, portal_owner)
from source.dungeon.DungeonGenerationCommon import GenerationException, dungeon_portals
from source.overworld.EntranceShuffle2 import drop_map
from test.overworld.TestFreeEntrancesWorlds import BASE, SEEDS, after_entrance_shuffle

LW = RegionType.LightWorld
CLUSTER_MODES = ('dungeonssimple', 'simple', 'restricted')
SKULL_HOLES = [hole for hole, region in drop_map.items() if region in SKULL_DROPS]
# owners that change spot sizes: Eastern takes a large spot, Thieves Town the Skull Woods spot
PINS = {'Desert Back': 'Eastern Palace', 'Turtle Rock Chest': 'Eastern Palace',
        'Skull Pinball Drop Portal': 'Thieves Town'}


def spots(world, player=1):
    """home dungeon -> the overworld entrances of its spot"""
    located = _overworld_entrances(world, player)
    return {d: [located[p] for p in dungeon_portals[d] if p != 'Sanctuary'] for d in ANCHORS}


def portal_at(world, entrance, player=1):
    region = world.get_entrance(entrance, player).connected_region
    return region.name[:-len(' Portal')] if region is not None and region.name.endswith(' Portal') else None


def spot_owners(world, player=1):
    """home dungeon -> the owners of the portals its spot's entrances lead to (None for a non-portal)"""
    return {d: {portal_owner(world, player, p) if p else None for p in (portal_at(world, e, player) for e in ents)}
            for d, ents in spots(world, player).items()}


def cluster_worlds(mode, pins=PINS):
    for shuffle in CLUSTER_MODES:
        argv = ['--shuffle', shuffle, '--mode', mode]
        yield shuffle, 'pinned', after_entrance_shuffle(argv, 1, {'entrance_owners': {1: pins}})
        for seed in SEEDS:
            yield shuffle, seed, after_entrance_shuffle(argv, seed)


class TestFreeEntrancesSpots(unittest.TestCase):
    def test_each_spot_one_dungeon(self):
        for mode in ('open', 'inverted', 'standard'):
            for shuffle, label, world in cluster_worlds(mode):
                with self.subTest(shuffle=shuffle, mode=mode, seed=label):
                    self.assertTrue(free_active(world, 1))
                    owners = spot_owners(world)
                    self.assertEqual({}, {d: o for d, o in owners.items() if len(o) != 1 or None in o})
                    placed = [o.pop() for o in owners.values()]
                    self.assertCountEqual(list(ANCHORS), placed)
                    for home, occupant in zip(owners, placed):
                        size = len([p for p in owned_portals(world, 1, occupant) if p != 'Sanctuary'])
                        self.assertEqual(len(spots(world)[home]), size, occupant)
                    self.assertEqual(world.spot_occupant[1]['Skull Woods'], placed[list(owners).index('Skull Woods')])
                    if label == 'pinned':
                        self.assertEqual('Thieves Town', world.spot_occupant[1]['Skull Woods'])

    def test_skull_spot_holes_follow(self):
        for mode in ('open', 'inverted', 'standard'):
            for shuffle, label, world in cluster_worlds(mode):
                occupant = world.spot_occupant[1]['Skull Woods']
                with self.subTest(shuffle=shuffle, mode=mode, seed=label):
                    for hole in SKULL_HOLES:
                        region = world.get_entrance(hole, 1).connected_region
                        self.assertIn(region.name, SKULL_DROPS)
                        self.assertEqual(occupant, drop_owner(world, 1, region.name))
                    self.assertEqual({occupant}, spot_owners(world)['Skull Woods'])

    def test_sanctuary_fixed_unit_world(self):
        """dungeonssimple leaves Sanctuary at the graveyard, so its owner sits on a light world spot."""
        pins = {'Sanctuary': 'Palace of Darkness'}
        for mode in ('open', 'inverted'):
            argv = ['--shuffle', 'dungeonssimple', '--mode', mode]
            runs = [('pinned', after_entrance_shuffle(argv, 1, {'entrance_owners': {1: pins}}))]
            runs += [(seed, after_entrance_shuffle(argv, seed)) for seed in SEEDS]
            for label, world in runs:
                owner = portal_owner(world, 1, 'Sanctuary')
                with self.subTest(mode=mode, seed=label, owner=owner):
                    if label == 'pinned':
                        self.assertEqual('Palace of Darkness', owner)
                    self.assertEqual('Sanctuary', world.get_entrance('Sanctuary', 1).connected_region.name[:-7])
                    home = next(d for d, o in spot_owners(world).items() if o == {owner})
                    entrance = spots(world)[home][0]
                    self.assertEqual(LW, world.get_entrance(entrance, 1).parent_region.type)

    def test_unshuffled_ganons_tower_keeps_its_spot(self):
        """--shuffleganon turns Ganon shuffle off, so Ganons Tower stays on its own spot."""
        for shuffle in ('dungeonssimple', 'simple'):
            for mode in ('open', 'standard'):
                for seed in SEEDS:
                    world = after_entrance_shuffle(['--shuffle', shuffle, '--mode', mode, '--shuffleganon'], seed)
                    with self.subTest(shuffle=shuffle, mode=mode, seed=seed):
                        self.assertFalse(world.shuffle_ganon[1])
                        self.assertEqual({'Ganons Tower'}, spot_owners(world)['Ganons Tower'])

    def test_standard_escape(self):
        logging.disable(logging.WARNING)
        try:
            for shuffle in CLUSTER_MODES:
                with self.subTest(shuffle=shuffle), tempfile.TemporaryDirectory() as d:
                    world = None
                    for seed in range(1, 6):
                        try:
                            world = Main.main(parse_cli(BASE + ['--shuffle', shuffle, '--mode', 'standard',
                                                                '--outputpath', d, '--seed', str(seed)]),
                                              seed=seed, fish=BabelFish(lang='en'))
                            break
                        except Exception as e:  # only generation failures unrelated to entrance shuffle are retried
                            if not isinstance(e, GenerationException) and type(e).__name__ != 'FillError':
                                raise
                    self.assertIsNotNone(world, 'no seed generates')
                    self.assertTrue(free_active(world, 1))
                    self.assertEqual('Hyrule Castle', portal_owner(world, 1, 'Hyrule Castle South'))
                    self.assertEqual('Hyrule Castle South Portal',
                                     world.get_entrance('Hyrule Castle Entrance (South)', 1).connected_region.name)
                    self.assertEqual('Hyrule Castle', portal_owner(world, 1, 'Sanctuary'))
                    self.assertTrue(world.can_beat_game())
        finally:
            logging.disable(logging.NOTSET)


if __name__ == '__main__':
    unittest.main()

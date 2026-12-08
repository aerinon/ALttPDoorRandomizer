import logging
import os
import tempfile
import unittest
from collections import Counter
from unittest import mock

import yaml

import Main
import RaceRandom as random
from BaseClasses import RegionType
from CLI import parse_cli
from DoorShuffle import create_dungeon_pool
from source.classes.BabelFish import BabelFish
from source.dungeon.DropPortals import drop_portal_by_region
import source.dungeon.DungeonEntrances as DE
from source.dungeon.DungeonEntrances import (ANCHORS, ESCAPE_EXIT_LIMIT, ESCAPE_OPEN, LITE_PROMISES, SKULL_DROPS,
                                             SPOT_SIZES, EntranceUnit, OwnerAllocationError, anchors,
                                             assign_owners, entrance_units, escape_exits,
                                             lite_promised_world, owned_drops, owned_portals, vanilla_portal_owner)
from source.dungeon.DungeonGenLocalSearch import DoorFlags

LW, DW = RegionType.LightWorld, RegionType.DarkWorld
SEEDS = range(50)
BASE = ['--door_shuffle', 'crossed', '--dungeon_shuffle_algorithm', 'experimental',
        '--key_logic_algorithm', 'experimental', '--intensity', '3', '--dungeon_entrances', 'free',
        '--suppress_rom', '--spoiler', 'none']


class Stop(Exception):
    pass


def world_before_er(argv, stop_player=1):
    """The world as entrance shuffle receives it for stop_player, after allocation; earlier players shuffle."""
    original = Main.link_entrances_new
    captured = []

    def capture(world, player):
        if player < stop_player:
            return original(world, player)
        captured.append(world)
        raise Stop()

    Main.link_entrances_new = capture
    logging.disable(logging.WARNING)
    try:
        Main.main(parse_cli(BASE + ['--seed', '1', *argv]), seed=1, fish=BabelFish(lang='en'))
    except Stop:
        pass
    finally:
        Main.link_entrances_new = original
        logging.disable(logging.NOTSET)
    return captured[0]


def pinned(pins):
    """Customizer owner pins for the allocation."""
    return mock.patch.object(DE, 'customizer_pins', return_value=dict(pins))


def prepare(world, player=1):
    create_dungeon_pool(world, player)
    return entrance_units(world, player, DoorFlags.for_player(world, player))


def allocations(world, player=1):
    units = prepare(world, player)
    for n in SEEDS:
        random.seed(n)
        yield units, assign_owners(world, player, units)


def vanilla_owner(name):
    return vanilla_portal_owner.get(name) or drop_portal_by_region[name].owner


def fixed_worlds(units, owners):
    """dungeon -> worlds of the fixed-location units it owns"""
    result = {}
    for u in units:
        if u.fixed_world is not None:
            result.setdefault(owners[(u.portals + u.drops)[0]], set()).add(u.fixed_world)
    return result


def spot_sizes(world, owners, player=1):
    """dungeon -> spot entrances it owns: anchors and owned portals, Sanctuary excluded"""
    size = Counter({d: sum(1 for p in ps if p != 'Sanctuary') for d, ps in anchors(world, player).items()})
    for name, owner in owners.items():
        if name in vanilla_portal_owner and name != 'Sanctuary':
            size[owner] += 1
    return size


CLUSTER = ('simple', 'dungeonssimple', 'restricted', 'simple_partitioned', 'simple_intensity1',
           'restricted_intensity2', 'simple_standard', 'dungeonssimple_standard', 'simple_inverted')


class TestDungeonEntrancesAllocation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.worlds = {
            'crossed': world_before_er(['--shuffle', 'crossed']),
            'partitioned': world_before_er(['--shuffle', 'crossed', '--door_shuffle', 'partitioned']),
            'intensity1': world_before_er(['--shuffle', 'crossed', '--intensity', '1']),
            'full': world_before_er(['--shuffle', 'full']),
            'dungeonsfull': world_before_er(['--shuffle', 'dungeonsfull']),
            'lite': world_before_er(['--shuffle', 'lite']),
            'lite_inverted': world_before_er(['--shuffle', 'lite', '--mode', 'inverted']),
            'lite_partitioned': world_before_er(['--shuffle', 'lite', '--door_shuffle', 'partitioned']),
            'simple': world_before_er(['--shuffle', 'simple']),
            'dungeonssimple': world_before_er(['--shuffle', 'dungeonssimple']),
            'restricted': world_before_er(['--shuffle', 'restricted']),
            'simple_partitioned': world_before_er(['--shuffle', 'simple', '--door_shuffle', 'partitioned']),
            'simple_intensity1': world_before_er(['--shuffle', 'simple', '--intensity', '1']),
            'restricted_intensity2': world_before_er(['--shuffle', 'restricted', '--intensity', '2']),
            'simple_standard': world_before_er(['--shuffle', 'simple', '--mode', 'standard']),
            'dungeonssimple_standard': world_before_er(['--shuffle', 'dungeonssimple', '--mode', 'standard']),
            'simple_inverted': world_before_er(['--shuffle', 'simple', '--mode', 'inverted']),
            'crossed_standard': world_before_er(['--shuffle', 'crossed', '--mode', 'standard']),
        }

    def test_pool_respected(self):
        world = self.worlds['partitioned']
        for _, owners in allocations(world):
            groups = [set(group) for group, _ in world.dungeon_pool[1]]
            self.assertEqual(3, len(groups))
            for name, owner in owners.items():
                group = next(g for g in groups if vanilla_owner(name) in g)
                self.assertIn(owner, group, name)

    def test_every_unit_owned(self):
        for key, world in self.worlds.items():
            with self.subTest(world=key):
                for units, owners in allocations(world):
                    self.assertEqual({n for u in units for n in u.portals + u.drops}, set(owners))
                    for u in units:
                        self.assertEqual(1, len({owners[n] for n in u.portals + u.drops}), u)

    def test_owners_vary(self):
        units, first = next(allocations(self.worlds['crossed']))
        self.assertTrue(any(owners != first for _, owners in allocations(self.worlds['crossed'])))

    def test_anchor_never_moves(self):
        for key, world in self.worlds.items():
            with self.subTest(world=key):
                names = {p for ps in anchors(world, 1).values() for p in ps}
                for _, owners in allocations(world):
                    self.assertFalse(names & set(owners))

    def test_bound_units_stay_with_anchor(self):
        for _, owners in allocations(self.worlds['intensity1']):
            self.assertEqual('Desert Palace', owners['Desert East'])
            self.assertEqual('Desert Palace', owners['Desert West'])

    def test_same_world_fixed_units(self):
        for key in ('full', 'dungeonsfull', 'lite'):
            with self.subTest(world=key):
                for units, owners in allocations(self.worlds[key]):
                    for dungeon, worlds in fixed_worlds(units, owners).items():
                        self.assertEqual(1, len(worlds), dungeon)

    def test_lite_promises(self):
        for key in ('lite', 'lite_inverted', 'lite_partitioned'):
            world = self.worlds[key]
            with self.subTest(world=key):
                for units, owners in allocations(world):
                    for dungeon, worlds in fixed_worlds(units, owners).items():
                        promised = lite_promised_world(world, 1, dungeon)
                        if promised is not None:
                            self.assertEqual({promised}, worlds, dungeon)

    def test_lite_promised_world(self):
        lite, inverted = self.worlds['lite'], self.worlds['lite_inverted']
        for dungeon, promised in LITE_PROMISES.items():
            self.assertEqual(promised, lite_promised_world(lite, 1, dungeon), dungeon)
        self.assertEqual(DW, lite_promised_world(inverted, 1, 'Agahnims Tower'))
        self.assertEqual(LW, lite_promised_world(inverted, 1, 'Ganons Tower'))
        self.assertEqual(LW, lite_promised_world(inverted, 1, 'Eastern Palace'))
        self.assertIsNone(lite_promised_world(lite, 1, 'Palace of Darkness'))
        self.assertIsNone(lite_promised_world(self.worlds['full'], 1, 'Eastern Palace'))

    def test_multiworld_independent(self):
        world = world_before_er(['--multi', '2', '--p1', ' '.join(BASE + ['--shuffle', 'crossed']),
                                 '--p2', '--shuffle crossed --door_shuffle crossed --dungeon_entrances vanilla'],
                                stop_player=2)
        self.assertTrue(world.entrance_owner[1])
        self.assertEqual({}, world.entrance_owner.get(2, {}))
        for units, owners in allocations(world, 1):
            self.assertTrue(owners)

    def test_customizer_pins_kept(self):
        pins = {'Desert West': 'Eastern Palace', 'Sewers Drop Portal': 'Ice Palace'}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'pins.yaml')
            with open(path, 'w') as f:
                yaml.dump({'entrance_owners': {1: pins}}, f)
            world = world_before_er(['--shuffle', 'crossed', '--customizer', path])
        self.assertEqual(pins, {name: world.entrance_owner[1][name] for name in pins})
        for _, owners in allocations(world):
            for name, owner in pins.items():
                self.assertEqual(owner, owners[name])
            self.assertEqual('Ice Palace', owners['Sanctuary'])  # a pin on one member pins its unit

    def test_conflicting_pins_raise(self):
        world = self.worlds['crossed']
        units = prepare(world)
        with pinned({'Sanctuary': 'Eastern Palace', 'Sewers Drop Portal': 'Ice Palace'}):
            with self.assertRaisesRegex(OwnerAllocationError, 'Sanctuary'):
                assign_owners(world, 1, units)

    def test_pin_outside_pool_raises(self):
        world = self.worlds['partitioned']
        units = prepare(world)
        with pinned({'Desert West': 'Ice Palace'}):
            with self.assertRaisesRegex(OwnerAllocationError, 'Desert West'):
                assign_owners(world, 1, units)

    def test_pin_on_anchor_raises(self):
        world = self.worlds['crossed']
        units = prepare(world)
        with pinned({'Eastern': 'Ice Palace'}):
            with self.assertRaisesRegex(OwnerAllocationError, 'Eastern'):
                assign_owners(world, 1, units)

    def test_pin_breaking_lite_promise_raises(self):
        world = self.worlds['lite']
        units = prepare(world)
        with pinned({'Skull 1': 'Eastern Palace'}):
            with self.assertRaisesRegex(OwnerAllocationError, 'Skull 1'):
                assign_owners(world, 1, units)

    def synthetic(self, group):
        """full ER (no fixed anchors) with one door pool of group and three fixed units, LW and DW from Hyrule
        Castle, LW from Eastern Palace."""
        world = self.worlds['full']
        rest = [d for d in ANCHORS if d not in group]
        world.dungeon_pool[1] = [(list(group), []), (rest, [])]
        return world, [EntranceUnit(('Sanctuary',), (), LW, None),
                       EntranceUnit(('Hyrule Castle West',), (), DW, None),
                       EntranceUnit(('Eastern',), (), LW, None)][:3 if 'Eastern Palace' in group else 2]

    def test_backtracks_to_a_fit(self):
        world, units = self.synthetic(['Hyrule Castle', 'Eastern Palace'])
        try:
            for n in SEEDS:
                random.seed(n)
                owners = assign_owners(world, 1, units)
                self.assertNotEqual(owners['Sanctuary'], owners['Hyrule Castle West'])
                self.assertNotEqual(owners['Eastern'], owners['Hyrule Castle West'])
        finally:
            create_dungeon_pool(world, 1)

    def test_exhausted_search_raises(self):
        world, units = self.synthetic(['Hyrule Castle'])
        try:
            with self.assertRaisesRegex(OwnerAllocationError, 'Sanctuary|Hyrule Castle West'):
                assign_owners(world, 1, units)
        finally:
            create_dungeon_pool(world, 1)

    def test_requires_dungeon_pool(self):
        world = world_before_er(['--shuffle', 'crossed'])
        units = entrance_units(world, 1, DoorFlags.for_player(world, 1))
        world.dungeon_pool.pop(1, None)
        with self.assertRaisesRegex(OwnerAllocationError, 'dungeon_pool'):
            assign_owners(world, 1, units)

    def test_sizes_tile_spots(self):
        for key in CLUSTER:
            world = self.worlds[key]
            with self.subTest(world=key):
                for _, owners in allocations(world):
                    sizes = spot_sizes(world, owners)
                    self.assertEqual(sorted(SPOT_SIZES.values()), sorted(sizes.values()))
                    self.assertEqual(dict(sizes), world.dungeon_spot_size[1])

    def test_partitioned_closed(self):
        world = self.worlds['simple_partitioned']
        for _, owners in allocations(world):
            sizes = spot_sizes(world, owners)
            groups = [group for group, _ in world.dungeon_pool[1]]
            self.assertEqual(3, len(groups))
            for group in groups:
                self.assertEqual(sorted(SPOT_SIZES[d] for d in group), sorted(sizes[d] for d in group), group)

    def test_skull_spot_whole(self):
        for key in CLUSTER:
            world = self.worlds[key]
            with self.subTest(world=key):
                for _, owners in allocations(world):
                    occupant = world.spot_occupant[1]['Skull Woods']
                    self.assertEqual({occupant}, {owners[d] for d in SKULL_DROPS})
                    self.assertEqual(4, spot_sizes(world, owners)[occupant])
                    if key == 'restricted_intensity2':
                        self.assertEqual(occupant, owners['Skull 2 West'])

    def test_intensity1_desert(self):
        world = self.worlds['simple_intensity1']
        for _, owners in allocations(world):
            self.assertIn(spot_sizes(world, owners)['Desert Palace'], (3, 4))

    def test_standard_hc_spot(self):
        for key in ('simple_standard', 'dungeonssimple_standard'):
            world = self.worlds[key]
            with self.subTest(world=key):
                for _, owners in allocations(world):
                    self.assertEqual(3, spot_sizes(world, owners)['Hyrule Castle'])
                    self.assertEqual('Hyrule Castle', owners['Hyrule Castle West'])
                    self.assertEqual('Hyrule Castle', owners['Hyrule Castle East'])

    def test_cluster_occupants_vary(self):
        world = self.worlds['simple']
        occupants = set()
        for _ in allocations(world):
            occupants.add(world.spot_occupant[1]['Skull Woods'])
        self.assertGreater(len(occupants), 1)

    def test_fixed_units_fit_spot_worlds(self):
        """A dungeon holding a fixed-location unit takes a spot size its world has: dungeonssimple's graveyard units
        go to dungeons whose size a light world spot offers."""
        world = self.worlds['dungeonssimple']
        lw_sizes = {SPOT_SIZES[d] for d in ANCHORS if d != 'Skull Woods'
                    and world.get_entrance(DE._overworld_entrances(world, 1)[ANCHORS[d]], 1).parent_region.type == LW}
        for _, owners in allocations(world):
            sizes = spot_sizes(world, owners)
            for name in ('Sanctuary', 'Sewers Drop Portal'):
                self.assertNotEqual(world.spot_occupant[1]['Skull Woods'], owners[name])
                self.assertIn(sizes[owners[name]], lw_sizes, name)

    def test_hyrule_castle_light_world_in_standard(self):
        """Standard keeps Hyrule Castle in the light world: a size some light world spot has, never the Skull Woods
        spot."""
        world = world_before_er(['--shuffle', 'dungeonssimple', '--mode', 'standard'])
        lw_sizes = {SPOT_SIZES[d] for d in ANCHORS if d != 'Skull Woods'
                    and world.get_entrance(DE._overworld_entrances(world, 1)[ANCHORS[d]], 1).parent_region.type == LW}
        for _, owners in allocations(world):
            self.assertNotEqual('Hyrule Castle', world.spot_occupant[1]['Skull Woods'])
            self.assertIn(world.dungeon_spot_size[1]['Hyrule Castle'], lw_sizes)

    def cluster_synthetic(self, units):
        """simple ER with a door pool of Hyrule Castle (3, light world spot) and Turtle Rock (4, dark world spot)."""
        world = self.worlds['simple']
        group = ['Hyrule Castle', 'Turtle Rock']
        world.dungeon_pool[1] = [(group, []), ([d for d in ANCHORS if d not in group], [])]
        return world, units

    def test_spot_world_decides_size(self):
        """Two dark world units (a drop or Sanctuary fixes their location) fill the dark world spot; the search has to
        undo earlier choices when free portals took that spot's room first."""
        world, units = self.cluster_synthetic([
            EntranceUnit(('Turtle Rock Chest',), ('Sewers Drop Portal',), DW, None),
            EntranceUnit(('Hyrule Castle West', 'Sanctuary'), (), DW, None),
            EntranceUnit(('Hyrule Castle East',), (), None, None),
            EntranceUnit(('Turtle Rock Eye Bridge',), (), None, None),
            EntranceUnit(('Turtle Rock Lazy Eyes',), (), None, None)])
        try:
            for n in SEEDS:
                random.seed(n)
                owners = assign_owners(world, 1, units)
                sizes = world.dungeon_spot_size[1]
                self.assertEqual({3, 4}, {sizes['Hyrule Castle'], sizes['Turtle Rock']})
                dark = owners['Turtle Rock Chest']
                self.assertEqual(dark, owners['Hyrule Castle West'])
                self.assertEqual(4, sizes[dark])
                owned = spot_sizes(world, owners)
                self.assertEqual([sizes[d] for d in ('Hyrule Castle', 'Turtle Rock')],
                                 [owned[d] for d in ('Hyrule Castle', 'Turtle Rock')])
        finally:
            create_dungeon_pool(world, 1)

    def test_backtrack_undoes_parent(self):
        """Level 2 has no choice under level 1's first pick, so level 1 must move to its second."""
        picks = {}

        def options(i):
            if i == 2:
                return [] if picks[1] == 'a' else ['ok']
            return [['x'], ['b', 'a'], None, ['y', 'z']][i]

        chosen, _ = DE._backtrack(4, options, lambda i, c: picks.__setitem__(i, c),
                                  lambda i, c: picks.pop(i), DE._Budget())
        self.assertEqual(['x', 'b', 'ok', 'z'], chosen)

    def test_spot_world_infeasible_raises(self):
        """A dark world unit of one portal needs a dark world spot with room; Ice Palace's spot has none."""
        world = self.worlds['simple']
        group = ['Hyrule Castle', 'Ice Palace']
        world.dungeon_pool[1] = [(group, []), ([d for d in ANCHORS if d not in group], [])]
        units = [EntranceUnit(('Hyrule Castle West',), ('Sewers Drop Portal',), DW, None),
                 EntranceUnit(('Hyrule Castle East',), (), None, None)]
        try:
            with self.assertRaisesRegex(OwnerAllocationError, 'Hyrule Castle West'):
                assign_owners(world, 1, units)
        finally:
            create_dungeon_pool(world, 1)

    def test_pinned_skull_drop_picks_occupant(self):
        world = self.worlds['simple']
        units = prepare(world)
        with pinned({'Skull Pinball Drop Portal': 'Eastern Palace'}):
            for n in range(10):
                random.seed(n)
                owners = assign_owners(world, 1, units)
                self.assertEqual('Eastern Palace', world.spot_occupant[1]['Skull Woods'])
                self.assertEqual(4, spot_sizes(world, owners)['Eastern Palace'])

    def test_two_world_unit_raises(self):
        """A unit whose fixed-location members lie in both worlds cannot keep its owner in one world."""
        world = self.worlds['dungeonsfull']
        units = [EntranceUnit(('Skull 1',), ('Sewers Drop Portal',), None, None)]
        with self.assertRaisesRegex(OwnerAllocationError, 'Skull 1'):
            assign_owners(world, 1, units)

    def test_search_budget(self):
        for key in ('crossed', 'simple'):
            world = self.worlds[key]
            units = prepare(world)
            with self.subTest(world=key), mock.patch.object(DE, 'SEARCH_BUDGET', 3):
                random.seed(0)
                with self.assertRaisesRegex(OwnerAllocationError, 'search steps'):
                    assign_owners(world, 1, units)

    def test_standard_escape_exit_limit(self):
        """Standard: Hyrule Castle owns at most ESCAPE_EXIT_LIMIT portals besides South and Sanctuary; holes don't
        count."""
        for key in ('crossed_standard', 'simple_standard', 'dungeonssimple_standard'):
            world = self.worlds[key]
            extras = set()
            for _, owners in allocations(world):
                hc = [p for p in vanilla_portal_owner if p not in ESCAPE_OPEN
                      and owners.get(p, vanilla_portal_owner[p]) == 'Hyrule Castle']
                self.assertLessEqual(len(hc), ESCAPE_EXIT_LIMIT, key)
                extras.update(hc)
            if key == 'crossed_standard':  # the limit counts entrances, not names: others than East/West occur
                self.assertTrue(extras - {'Hyrule Castle East', 'Hyrule Castle West'})

    def test_standard_escape_pins_over_limit_raise(self):
        world = self.worlds['crossed_standard']
        units = prepare(world)
        pins = {'Hyrule Castle West': 'Hyrule Castle', 'Hyrule Castle East': 'Hyrule Castle',
                'Desert West': 'Hyrule Castle'}
        with pinned(pins):
            with self.assertRaisesRegex(OwnerAllocationError, 'standard allows Hyrule Castle'):
                assign_owners(world, 1, units)

    def test_escape_exits_vanilla(self):
        world = world_before_er(['--shuffle', 'crossed', '--mode', 'standard', '--dungeon_entrances', 'vanilla'])
        self.assertEqual(['Hyrule Castle West', 'Hyrule Castle East'], escape_exits(world, 1))

    def test_unknown_dungeon_raises(self):
        world = self.worlds['crossed']
        with self.assertRaises(KeyError):
            owned_portals(world, 1, 'Eastern Palaice')
        with self.assertRaises(KeyError):
            owned_drops(world, 1, 'Eastern Palaice')
        self.assertEqual([], owned_drops(world, 1, 'Eastern Palace'))


if __name__ == '__main__':
    unittest.main()

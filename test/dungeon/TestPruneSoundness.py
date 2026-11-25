import random
import unittest
from collections import defaultdict
from types import SimpleNamespace
from unittest import mock

import source.dungeon.DungeonGenTransitivity as transitivity
from BaseClasses import CrystalBarrier
from source.dungeon.DungeonGenTransitivity import Transitivity, find_transitivity_solution
from test.dungeon.transitivity_harness import capture_sectors, make_builder, hard_timeout, DUNGEONS

ORDERS = 20


class TestPruneSoundness(unittest.TestCase):
    """A prune may only reject a state no completion extends. Each vanilla dungeon is solved, then its wiring is
    connected again in random orders: no prefix of a valid wiring may be pruned, and every order ends complete.
    The crystal order rule (`color_access_missed`) restricts orders on purpose, so it is left out."""

    @classmethod
    def setUpClass(cls):
        cls.pools = {}
        for mode in ('open', 'standard'):
            sectors, flags = capture_sectors(3, seed=1, mode=mode)
            grouped = defaultdict(list)
            for s in sectors:
                dungeon = next((r.dungeon for r in s.regions if r.dungeon), None)
                if dungeon:
                    grouped[dungeon.name].append(s)
            cls.pools[mode] = (grouped, flags)

    def replay_all(self, mode):
        grouped, flags = self.pools[mode]
        for name in DUNGEONS:
            with self.subTest(mode=mode, dungeon=name):
                starts = []
                original = Transitivity.find_connectable_doors

                def record(t, c_info):
                    if not t.connection_map:  # the search's starting state
                        starts.append((t.copy(), c_info))
                    return original(t, c_info)

                Transitivity.find_connectable_doors = record
                try:
                    with hard_timeout(120):
                        solution = find_transitivity_solution(make_builder(name), grouped[name], flags)
                finally:
                    Transitivity.find_connectable_doors = original
                self.assertIsNotNone(solution, 'a vanilla dungeon is solvable')
                if solution.c_info is None:
                    continue
                t0, c_info = starts[-1]
                rng = random.Random(name)
                for _ in range(ORDERS):
                    self.assertEqual('ok', replay(t0, c_info, solution.state.connection_map, rng))

    def test_open(self):
        self.replay_all('open')

    def test_standard(self):
        self.replay_all('standard')



class TestForcedPathThroughPin(unittest.TestCase):
    """The stitcher pins a portal to its candidate lobby. Once the portal is open, the lobby is a way into its sector:
    a forced door whose only route in runs through the pinned lobby still has a path."""

    def test_a_pinned_lobby_whose_portal_is_open_is_a_way_in(self):
        forced, match, lobby = (mock.Mock(traversal_only=False, name=n) for n in ('forced', 'match', 'lobby'))
        portal = mock.Mock(traversal_only=True, name='portal')
        sector = SimpleNamespace(descriptor=SimpleNamespace(reachability={lobby: [(match, None, None)]}))
        c_info = SimpleNamespace(door_matches={forced: [match], match: [forced], lobby: [portal], portal: [lobby]},
                                 door_sector_map={match: sector, lobby: sector}, door_constraint_map={},
                                 restricted_doors={lobby: portal, portal: lobby})
        t = Transitivity([forced, match, lobby], [], [])
        t.unconnected_doors[portal] = CrystalBarrier.Orange  # an enabled dependent portal
        with mock.patch.object(transitivity, 'can_connect', return_value=False), \
                mock.patch.object(transitivity, 'valid_portal', return_value=False):
            self.assertFalse(t.detect_no_path_exists_for_forced({'forced': [forced]}, c_info))


class TestWinnowKeepsDistinctDoors(unittest.TestCase):
    """Winnowing explores one door per shape. Two doors of one shape are not interchangeable when one opens a pinned
    lobby, which takes only its portal: taking it as the other's stand-in loses solutions."""

    def test_a_door_opening_a_pinned_lobby_stands_for_no_other(self):
        plain, pinned_side, stairs, lobby, portal = (mock.Mock(traversal_only=False, portalAble=False, blocked=False,
                                                               name=n) for n in ('plain', 'pinned_side', 'stairs', 'lobby', 'portal'))
        lobby.portalAble = True
        shape = ('same',)
        sectors = {plain: {plain: [(plain, None, None), (stairs, None, None)]},
                   pinned_side: {pinned_side: [(pinned_side, None, None), (lobby, None, None)]}}
        c_info = SimpleNamespace(shape_map={plain: shape, pinned_side: shape},
                                 door_sector_map={d: SimpleNamespace(descriptor=SimpleNamespace(reachability=r))
                                                  for d, r in sectors.items()},
                                 restricted_doors={lobby: portal, portal: lobby})
        t = Transitivity([plain, pinned_side], [], [])
        with mock.patch.object(transitivity, 'hanger_from_door', return_value='north'), \
                mock.patch.object(transitivity, 'hanger_key', return_value='north'):
            kept = t.winnow_doors_to_check([plain, pinned_side], c_info)
        self.assertCountEqual([plain, pinned_side], kept)

def now_impossible_without_order_rule(t, c_info):
    original = Transitivity.color_access_missed
    Transitivity.color_access_missed = lambda self, constraint, remaining_set: False
    try:
        return t.now_impossible(c_info, set())
    finally:
        Transitivity.color_access_missed = original


def replay(t0, c_info, wiring, rng):
    """Connects the wiring's pairs in a random reachable order; reports the first prune or a bad end."""
    pairs = {frozenset(p) for p in wiring.items() if p[0] not in t0.connection_map}
    t = t0.copy()
    while pairs:
        ready = sorted((p for p in pairs if any(d in t.unconnected_doors for d in p)),
                       key=lambda q: sorted(d.name for d in q))
        if not ready:
            return 'stuck'
        p = rng.choice(ready)
        pairs.discard(p)
        a, b = sorted(p, key=lambda d: d.name)
        hook, hanger = (a, b) if a in t.unconnected_doors and (b not in t.unconnected_doors or rng.random() < .5) else (b, a)
        t = t.connect_door((hanger, hook), c_info)
        if pairs and not t.is_complete(c_info) and now_impossible_without_order_rule(t, c_info):
            return f'pruned after {sorted(d.name for d in p)}'
    return 'ok' if t.is_complete(c_info) else 'incomplete'


if __name__ == '__main__':
    unittest.main()

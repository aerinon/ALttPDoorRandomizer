import unittest
from unittest import mock

import source.dungeon.DungeonGenTransitivity as transitivity
import source.dungeon.TransitivityModel as model
from test.dungeon.transitivity_harness import capture_sectors, make_builder, hard_timeout, DUNGEONS


@unittest.skipUnless(model.available(), 'clingo not installed')
class TestTransitivityModel(unittest.TestCase):
    """The model is the final say when the search reaches its budget, so its verdict must match the search's own:
    every vanilla dungeon (and the vanilla pairs that take the search longest) is solvable with a wiring the engine
    accepts, and a dungeon cut in two by removing the sector that joins it has no solution."""

    @classmethod
    def setUpClass(cls):
        cls.pools = {}
        for intensity, mode in ((3, 'open'), (3, 'standard'), (4, 'open')):
            sectors, flags = capture_sectors(intensity, mode=mode)
            grouped = {}
            for s in sectors:
                dungeon = next((r.dungeon for r in s.regions if r.dungeon), None)
                if dungeon:
                    grouped.setdefault(dungeon.name, []).append(s)
            cls.pools[(intensity, mode)] = (grouped, flags)

    def decide(self, name, sector_list, flags):
        """The verdict with the model deciding from the start, as at the budget."""
        with hard_timeout(60), mock.patch.object(transitivity, 'MODEL_BUDGET', 0):
            return transitivity.do_transitivity_check(make_builder(name), sector_list, flags)

    def test_vanilla_dungeons_are_solvable(self):
        for key in ((3, 'open'), (3, 'standard')):
            grouped, flags = self.pools[key]
            for name in DUNGEONS:
                with self.subTest(pool=key, dungeon=name):
                    self.assertTrue(self.decide(name, grouped[name], flags))

    def test_slow_vanilla_pairs_are_solvable(self):
        grouped, flags = self.pools[(4, 'open')]
        for a, b in (('Eastern Palace', 'Ice Palace'), ('Ice Palace', 'Skull Woods')):
            with self.subTest(pair=(a, b)):
                self.assertTrue(self.decide(a, grouped[a] + grouped[b], flags))

    def test_a_dungeon_cut_in_two_has_no_solution(self):
        grouped, flags = self.pools[(3, 'open')]
        for name, cut in (('Eastern Palace', 'Eastern Compass Room'), ('Palace of Darkness', 'PoD Fairy Pool')):
            with self.subTest(dungeon=name, without=cut):
                rest = [s for s in grouped[name] if s.sector_key() != cut]
                self.assertEqual(len(grouped[name]) - 1, len(rest))
                self.assertFalse(self.decide(name, rest, flags))
                with mock.patch.object(transitivity, 'MODEL_BUDGET', transitivity.ITERATION_CAP):
                    self.assertFalse(transitivity.do_transitivity_check(make_builder(name), rest, flags),
                                     'the search agrees')


    def test_a_free_hook_reaches_nothing(self):
        """A free hook's overworld side is unreachable (the standard Sewers drop for the escape builders): the engine
        matches it to a Terminal but enters nothing through it, so the model may not either."""
        from test.dungeon.TestDropPortalTransitivity import fall_door
        sectors, flags = capture_sectors(4, mode='standard')
        hc = [s for s in sectors if any(r.dungeon is not None and r.dungeon.name == 'Hyrule Castle' for r in s.regions)]
        world = hc[0].regions[0].world
        fall, terminal = fall_door(world, 'Sewers Drop Portal'), world.get_door('Sewers Rat Path Terminal', 1)
        info = transitivity.ConstraintInfo(make_builder('Hyrule Castle Dungeon'), hc, [], flags)
        self.assertIn(fall, info.free_hooks)
        t = transitivity.Transitivity([d for s in hc for d in s.outstanding_doors],
                                      [c for c in info.constraints if c.type != transitivity.ConstraintType.Neutral], [])
        for sector in info.init_portals:
            t.append_sector_free(sector, info)
        t.remaining_doors.remove(fall)
        t.unconnected_doors[fall] = transitivity.CrystalBarrier.Orange
        facts, names = model.export(t, info, [(terminal, fall)])
        self.assertEqual('SAT', self.solve(facts))
        ids = {d: i for i, d in names.items()}
        # with the Secret Room's two-way doors left unpaired, only the fall leads into it
        facts += [f':- pair({ids[world.get_door(n, 1)]},_).' for n in ('Sewers Secret Room Up Stairs', 'Sewers Secret Room Key Door S')]
        self.assertEqual('UNSAT', self.solve(facts))

    def solve(self, facts):
        ctl = model.clingo.Control(['--models=1', '--warn=none'])
        ctl.add('base', [], model.RULES + '\n'.join(facts))
        ctl.ground([('base', [])])
        result = ctl.solve()
        return 'SAT' if result.satisfiable else 'UNSAT' if result.unsatisfiable else 'UNKNOWN'

if __name__ == '__main__':
    unittest.main()

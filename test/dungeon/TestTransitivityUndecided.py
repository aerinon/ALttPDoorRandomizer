import unittest
from types import SimpleNamespace
from unittest import mock

import source.dungeon.DungeonGenLocalSearch as L
import source.dungeon.DungeonStitcherV2 as St
from source.dungeon.DungeonGenerationCommon import TransitivityUndecided


class TestTransitivityUndecided(unittest.TestCase):
    """A check the model cannot decide is passed over by a search choosing among alternatives, and fails the attempt
    only when nothing else is proven."""

    def candidate_search(self, verdicts):
        def check(builder, sectors, flags, pins):
            verdict = verdicts[pins[0][0]]
            if verdict is None:
                raise TransitivityUndecided('limit')
            return verdict
        builder, portal = SimpleNamespace(sectors=[]), SimpleNamespace(door='portal')
        with mock.patch.object(St, 'do_transitivity_check', check):
            return St.find_passing_candidate(builder, list(verdicts), portal, None)

    def test_an_undecided_candidate_is_passed_over(self):
        for _ in range(20):
            self.assertEqual(self.candidate_search({'a': None, 'b': False, 'c': True}), 'c')

    def test_undecided_is_raised_when_no_candidate_passes(self):
        with self.assertRaises(TransitivityUndecided):
            self.candidate_search({'a': None, 'b': False})

    def test_refuted_candidates_still_give_none(self):
        self.assertIsNone(self.candidate_search({'a': False, 'b': False}))

    def test_local_search_counts_undecided_as_not_transitive(self):
        info = L.DungeonGenInfo(None, [], None, {'Eastern Palace': None})
        balance = L.Balance('Eastern Palace', info)

        def undecided(*a):
            raise TransitivityUndecided('limit')
        with mock.patch.object(L.Balance, 'non_transitive_balanced', return_value=True), \
                mock.patch.object(L, 'do_transitivity_check_new', undecided):
            self.assertFalse(balance.transitive())
        self.assertIsInstance(info.undecided, TransitivityUndecided)

    def test_fix_transitivity_raises_undecided_when_out_of_moves(self):
        info = SimpleNamespace(proposal={'Eastern Palace': []}, undecided=TransitivityUndecided('limit'))
        with self.assertRaises(TransitivityUndecided):
            L.fix_transitivity('Eastern Palace', {'Eastern Palace': None}, info)


if __name__ == '__main__':
    unittest.main()

import unittest
from unittest import mock

import source.dungeon.DungeonGenTransitivity as transitivity
import source.dungeon.TransitivityModel as model
from source.dungeon.DungeonGenTransitivity import ConstraintInfo
from test.dungeon.transitivity_harness import capture_sectors, hard_timeout, make_builder, sectors_by_dungeon, timed_check


class TestBlindPath(unittest.TestCase):
    """With Blind as the boss, the stitcher requires a path from Blind's Cell to Thieves Boss, so Transitivity must
    reject a layout where the walk from the cell can't reach the boss room."""

    def setUp(self):
        sectors, self.flags = capture_sectors(3)
        self.sector_list = sectors_by_dungeon(sectors)['Thieves Town']
        self.c_info = ConstraintInfo(make_builder('Thieves Town'), self.sector_list, [], self.flags)
        self.blind = self.c_info.blind

    def test_checked_when_blind_is_the_boss(self):
        self.assertIsNotNone(self.blind)
        self.assertTrue(timed_check(make_builder('Thieves Town'), self.sector_list, self.flags, limit=120)[0])

    def test_a_boss_room_the_cell_cannot_walk_into_is_rejected(self):
        self.assertTrue(self.blind.satisfied({}, self.c_info.door_matches))
        boss_doors = set(next(s for s in self.sector_list if self.blind.boss in s.regions).outstanding_doors)
        matches = {d: [m for m in ms if m not in boss_doors] for d, ms in self.c_info.door_matches.items()}
        self.assertFalse(self.blind.satisfied({}, matches))

    @unittest.skipUnless(model.available(), 'clingo not installed')
    def test_the_model_and_the_search_reject_an_unreachable_boss_room(self):
        elsewhere = sectors_by_dungeon(capture_sectors(3)[0])['Eastern Palace'][0].regions[0]
        create = transitivity.BlindCheck.create

        def unreachable(sector_list, flags, big_key):
            check = create(sector_list, flags, big_key)
            check.boss = elsewhere
            return check
        builder = make_builder('Thieves Town')
        with mock.patch.object(transitivity.BlindCheck, 'create', side_effect=unreachable):
            with self.subTest('search'), hard_timeout(120), \
                    mock.patch.object(transitivity, 'MODEL_BUDGET', transitivity.ITERATION_CAP):
                self.assertFalse(transitivity.do_transitivity_check(builder, self.sector_list, self.flags))
            # the model deciding at once: no pruning, so the search hands it the start state
            with self.subTest('model'), hard_timeout(120), mock.patch.object(transitivity, 'MODEL_BUDGET', 0), \
                    mock.patch.object(transitivity.Transitivity, 'now_impossible', return_value=False), \
                    mock.patch.object(model, 'replay', wraps=model.replay) as replay:
                self.assertFalse(transitivity.do_transitivity_check(make_builder('Thieves Town'), self.sector_list,
                                                                    self.flags))
                replay.assert_not_called()  # the model itself finds no wiring


if __name__ == '__main__':
    unittest.main()

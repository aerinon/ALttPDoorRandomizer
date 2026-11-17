import time
import unittest
from types import SimpleNamespace

from source.dungeon.SmallKeyDoorShuffle import find_contradiction_in_rules


class Loc:
    def __init__(self, name):
        self.name = name
        self.item = None
        self.forced_item = None


def rule(locations, needed):
    return SimpleNamespace(bk_conditional_set=None, check_locations_w_bk=set(locations), needed_keys_w_bk=needed)


class TestKeySatisfiability(unittest.TestCase):
    def setUp(self):
        self.locs = [Loc(f'Chest {i}') for i in range(30)]

    def test_unsatisfiable_rule_fails_fast(self):
        # a rule needing more keys than its own locations hold must be refused without enumerating subsets
        rules = [rule(self.locs, 1), rule(self.locs[:2], 3)]
        start = time.monotonic()
        self.assertIsNone(find_contradiction_in_rules(rules, 10, None))
        self.assertLess(time.monotonic() - start, 1)

    def test_rule_needing_more_than_keys_left_fails_fast(self):
        rules = [rule(self.locs, 1), rule(self.locs[10:], 5)]
        start = time.monotonic()
        self.assertIsNone(find_contradiction_in_rules(rules, 4, None))
        self.assertLess(time.monotonic() - start, 1)

    def test_finds_a_satisfying_set(self):
        rules = [rule(self.locs[:10], 2), rule(self.locs[5:15], 3)]
        chosen = find_contradiction_in_rules(rules, 4, None)
        self.assertIsNotNone(chosen)
        self.assertLessEqual(len(chosen), 4)
        for r in rules:
            self.assertGreaterEqual(len(chosen & r.check_locations_w_bk), r.needed_keys_w_bk)


if __name__ == '__main__':
    unittest.main()

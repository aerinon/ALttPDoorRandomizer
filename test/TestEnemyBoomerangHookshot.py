import unittest
from collections import defaultdict

from BaseClasses import CollectionState
from Items import ItemFactory
from source.enemizer.EnemyLogic import find_possible_rules
from test.TestBase import build_vanilla_world


class TestEnemyBoomerangHookshot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.world = build_vanilla_world()

    def can_clear(self, damage_type, items):
        vln = defaultdict(int, {damage_type: 1})
        clears = find_possible_rules({'enemy': vln}, defaultdict(int), self.world, 1)
        state = CollectionState(self.world)
        for item in items:
            state.collect(ItemFactory(item, 1), True)
        return any(rule.eval(state) for rule, _ in clears[frozenset({0})])

    def test_boomerang_vulnerable_needs_a_boomerang(self):
        self.assertTrue(self.can_clear('Boomerang', ['Blue Boomerang']))
        self.assertTrue(self.can_clear('Boomerang', ['Red Boomerang']))
        self.assertFalse(self.can_clear('Boomerang', ['Hookshot']))

    def test_hookshot_vulnerable_needs_the_hookshot(self):
        self.assertTrue(self.can_clear('Hookshot', ['Hookshot']))
        self.assertFalse(self.can_clear('Hookshot', ['Blue Boomerang']))
        self.assertFalse(self.can_clear('Hookshot', ['Red Boomerang']))


if __name__ == '__main__':
    unittest.main()

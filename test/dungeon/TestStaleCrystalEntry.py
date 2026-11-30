import unittest
from collections import deque

from BaseClasses import CollectionState, CrystalBarrier, Entrance, Region, RegionType


class TestStaleCrystalEntry(unittest.TestCase):
    """A region reached first in one crystal state and later in Either queues its exits twice. An item-gated exit
    whose target is already reached in the weaker state must stay blocked in Either, so collecting the item later
    still brings the target up to Either (seed 68: Hookshot, Mire Falling Bridge, Palace of Darkness boss)."""

    def setUp(self):
        self.ledge = Region('Ledge', RegionType.Dungeon, None, 1)
        self.chest = Region('Chest', RegionType.Dungeon, None, 1)
        self.hook = Entrance(1, 'Hook Path', self.ledge)
        self.hook.connect(self.chest)
        self.ledge.exits.append(self.hook)
        self.has_hook = False
        self.hook.access_rule = lambda state: self.has_hook

        self.state = CollectionState.__new__(CollectionState)
        self.state.dungeon_limits = None
        self.state.path = {}
        self.state.stale = {1: False}
        self.rrp = {self.ledge: CrystalBarrier.Either, self.chest: CrystalBarrier.Blue}
        self.bc = {self.hook: CrystalBarrier.Either}
        self.state.reachable_regions = {1: self.rrp}
        self.state.blocked_connections = {1: self.bc}

    def traverse(self, *entries):
        self.state.traverse_world(deque(entries), self.rrp, self.bc, 1)

    def test_stale_weaker_entry_keeps_the_stronger_block(self):
        self.traverse((self.hook, CrystalBarrier.Blue), (self.hook, CrystalBarrier.Either))
        self.assertEqual(self.bc.get(self.hook), CrystalBarrier.Either)

    def test_the_item_later_brings_the_target_to_either(self):
        self.traverse((self.hook, CrystalBarrier.Blue), (self.hook, CrystalBarrier.Either))
        self.has_hook = True
        self.traverse(*self.bc.items())
        self.assertEqual(self.rrp[self.chest], CrystalBarrier.Either)
        self.assertNotIn(self.hook, self.bc)

    def test_a_covered_entry_is_still_dropped(self):
        self.bc[self.hook] = CrystalBarrier.Blue
        self.traverse((self.hook, CrystalBarrier.Blue))
        self.assertNotIn(self.hook, self.bc)


if __name__ == '__main__':
    unittest.main()

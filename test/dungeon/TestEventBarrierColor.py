import unittest

from BaseClasses import CrystalBarrier
from test.dungeon.transitivity_harness import capture_sectors


class TestEventBarrierColor(unittest.TestCase):
    """A door an event opens needs the barrier color crossed to reach the event. In Swamp, Trench 2 drains only from
    the switch behind the Pots' blue barrier, so entering at Trench 2 Pots ES reaches Departure WS only in Blue."""

    @classmethod
    def setUpClass(cls):
        sectors, _ = capture_sectors(1)
        cls.sector = next(s for s in sectors if 'Swamp Trench 2 Pots' in s.region_set())

    def reach(self, entry, target):
        entry_door = next(d for d in self.sector.outstanding_doors if d.name == entry)
        return [(c, flag) for d, c, flag in self.sector.descriptor.reachability[entry_door] if d.name == target]

    def test_departure_needs_blue_from_the_pots(self):
        self.assertEqual([CrystalBarrier.Blue], [flag for c, flag in self.reach('Swamp Trench 2 Pots ES',
                                                                                'Swamp Trench 2 Departure WS')])


if __name__ == '__main__':
    unittest.main()

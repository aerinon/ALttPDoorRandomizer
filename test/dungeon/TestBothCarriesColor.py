import unittest
from types import SimpleNamespace

from BaseClasses import CrystalBarrier, DoorType
from source.dungeon.DungeonGenTransitivity import Transitivity
from source.dungeon.TransitivityModel import tag


class Door:
    def __init__(self, name):
        self.name, self.type = name, DoorType.Normal



class TestBothCarriesColor(unittest.TestCase):
    """A sector walk the descriptor marks Both reaches its door in either color with no switch on the way (e.g. the
    Thieves Hellway's two barrier paths), so a door entered in one color leaves in that color only."""

    def propagate(self, entered_in, arrive):
        entry, exit_door = Door('Entry'), Door('Exit')
        sector = SimpleNamespace(descriptor=SimpleNamespace(reachability={entry: [(exit_door, arrive, CrystalBarrier.Null)]}),
                                 portals=[])
        c_info = SimpleNamespace(door_sector_map={entry: sector, exit_door: sector}, dependent_lookup={})
        t = Transitivity.__new__(Transitivity)
        t.door_states, t.unconnected_doors = {entry: entered_in}, {}
        t.remaining_doors, t.connection_map = [exit_door], {}
        t.propagate_colors(c_info, {entry})
        return t.unconnected_doors[exit_door]

    def test_both_keeps_blue(self):
        self.assertEqual(CrystalBarrier.Blue, self.propagate(CrystalBarrier.Blue, CrystalBarrier.Both))

    def test_both_keeps_orange(self):
        self.assertEqual(CrystalBarrier.Orange, self.propagate(CrystalBarrier.Orange, CrystalBarrier.Both))

    def test_a_switch_still_gives_both_colors(self):
        self.assertEqual(CrystalBarrier.Both, self.propagate(CrystalBarrier.Blue, CrystalBarrier.Either))

    def test_model_walk_in_both_carries_the_color(self):
        self.assertEqual('none', tag(CrystalBarrier.Both))
        self.assertEqual('both', tag(CrystalBarrier.Either))


if __name__ == '__main__':
    unittest.main()

import unittest
from types import SimpleNamespace

from BaseClasses import DoorType
from source.dungeon.DungeonGenTransitivity import ConstraintInfo


class Door:
    def __init__(self, name, door_type):
        self.name, self.type = name, door_type


class Region:
    def __init__(self, name):
        self.name = name


class TestFreeHookLanding(unittest.TestCase):
    """A free hook (a fall that is never a way in, e.g. a hole in standard's escape builders) reaches nothing through
    the Terminal it lands on, so every room past that Terminal must be reachable through the sector's other doors."""

    def may_land(self, lobby_reaches, terminal_reaches):
        lobby, terminal = Door('Lobby S', DoorType.Normal), Door('Landing', DoorType.Terminal)
        cache = {lobby: SimpleNamespace(visited_map={r: None for r in lobby_reaches}),
                 terminal: SimpleNamespace(visited_map={r: None for r in terminal_reaches})}
        sector = SimpleNamespace(outstanding_doors=[lobby, terminal], portals=[],
                                 descriptor=SimpleNamespace(state_cache=cache))
        c_info = ConstraintInfo.__new__(ConstraintInfo)
        c_info.door_sector_map = {lobby: sector, terminal: sector}
        return c_info.free_hook_may_land(terminal)

    def test_rooms_only_past_the_landing_refuse_a_free_hook(self):
        lobby_room, pot_circle, big_chest = Region('Lobby'), Region('Pot Circle'), Region('Big Chest')
        self.assertFalse(self.may_land([lobby_room], [pot_circle, big_chest, lobby_room]))

    def test_rooms_the_lobby_also_reaches_allow_a_free_hook(self):
        lobby_room, pot_circle = Region('Lobby'), Region('Pot Circle')
        self.assertTrue(self.may_land([lobby_room, pot_circle], [pot_circle, lobby_room]))


if __name__ == '__main__':
    unittest.main()

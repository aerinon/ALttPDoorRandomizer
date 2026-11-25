import unittest

from source.dungeon import TransitivityModel as transitivity_model
from source.dungeon.DungeonGenTransitivity import ConstraintInfo, Transitivity
from test.dungeon.transitivity_harness import capture_sectors, make_builder, sectors_by_dungeon


class TestPortalRooms(unittest.TestCase):
    """The stitcher gives each room at most one portal lobby, so Transitivity must not plan two portals into one room.
    Vanilla Skull Woods at intensity 3: Skull Map Room SE and Skull 1 Lobby S share room 0x58."""

    @classmethod
    def setUpClass(cls):
        sectors, cls.flags = capture_sectors(3)
        cls.sectors = sectors_by_dungeon(sectors)['Skull Woods']
        cls.world = cls.sectors[0].regions[0].world
        cls.portal_doors = {p.name: p.door for s in cls.sectors for p in s.portals}

    def door(self, name):
        return self.world.get_door(name, 1)

    def start(self):
        """The search's first state with Skull 1 given Skull Map Room SE."""
        info = ConstraintInfo(make_builder('Skull Woods'), self.sectors, [], self.flags)
        t = Transitivity([d for s in self.sectors for d in s.outstanding_doors], list(info.constraints), [])
        for sector in info.init_portals:
            t.append_sector_free(sector, info)
        skull_1 = self.portal_doors['Skull 1']
        self.assertTrue(skull_1.traversal_only)
        self.assertIn(skull_1, t.unconnected_doors)
        return t.connect_door((self.door('Skull Map Room SE'), skull_1), info), info

    def test_search_offers_no_second_lobby_in_a_room(self):
        t, info = self.start()
        lobby = self.door('Skull 1 Lobby S')
        self.assertEqual(lobby.roomIndex, self.door('Skull Map Room SE').roomIndex)
        offered = [(a, b) for a, b in t.find_connectable_doors(info) if lobby in (a, b) and (a.traversal_only or b.traversal_only)]
        self.assertEqual([], [(a.name, b.name) for a, b in offered])

    def test_a_pinned_lobby_takes_its_room_before_it_is_connected(self):
        skull_1 = self.portal_doors['Skull 1']
        pin = [(self.door('Skull Map Room SE'), skull_1)]
        info = ConstraintInfo(make_builder('Skull Woods'), self.sectors, pin, self.flags)
        lobby = self.door('Skull 1 Lobby S')
        self.assertEqual([], [m.name for m in info.door_matches[lobby] if m.traversal_only])
        t = Transitivity([d for s in self.sectors for d in s.outstanding_doors], list(info.constraints), pin)
        for sector in info.init_portals:
            t.append_sector_free(sector, info)
        self.assertNotIn(skull_1, t.connection_map)
        self.assertTrue(t.portal_room_taken(lobby, info))
        self.assertFalse(t.portal_room_taken(self.door('Skull Map Room SE'), info), 'the pinned lobby keeps its own pin')

    @unittest.skipUnless(transitivity_model.available(), 'clingo not installed')
    def test_model_refuses_a_second_lobby_in_a_room(self):
        t, info = self.start()
        pin = [(self.door('Skull 1 Lobby S'), self.portal_doors['Skull 2 East'])]
        self.assertIsNone(transitivity_model.decide(t, info, pin))

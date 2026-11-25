import unittest
from types import SimpleNamespace
from unittest import mock

import source.dungeon.DungeonGenLocalSearch as local_search
from source.dungeon.DropPortals import portal_overworld_side
from test.dungeon.transitivity_harness import capture_sectors

HALVES = ['Skull Woods Back', 'Skull Woods Front']


class TestLandingBuilders(unittest.TestCase):
    """Skull 1 Lobby holds rooms reached only through the Pot Circle hole. With the hole shuffled onto Skull Woods
    Forest (West), entered only out of a Skull Woods portal, the lobby may only join a half of the split dungeon
    holding such a portal."""

    @classmethod
    def setUpClass(cls):
        sectors, _ = capture_sectors(3)
        cls.by_key = {s.sector_key(): s for s in sectors}
        cls.info = SimpleNamespace(proposal={
            'Skull Woods Back': [cls.by_key['Skull 3 Portal']],
            'Skull Woods Front': [cls.by_key[k] for k in ('Skull 1 Portal', 'Skull 2 East Portal', 'Skull 2 West Portal')]})
        cls.lobby = cls.by_key['Skull 1 Lobby']
        west = cls.lobby.regions[0].world.get_region('Skull Woods Forest (West)', 1)
        cls.hole_on_west = mock.patch.object(local_search, 'drop_parent_region', lambda region: west)

    def test_both_halves_open_onto_the_west_forest(self):
        with self.hole_on_west:  # Skull 3 and Skull 2 West both lead out onto it
            self.assertEqual(HALVES, local_search.landing_builders(self.lobby, HALVES, self.info))

    def test_a_moved_back_entrance_leaves_only_the_front(self):
        moved = lambda p, world: None if p.name == 'Skull 3' else portal_overworld_side(p, world)
        with self.hole_on_west, mock.patch.object(local_search, 'portal_overworld_side', moved):
            self.assertEqual(['Skull Woods Front'], local_search.landing_builders(self.lobby, HALVES, self.info))

    def test_with_no_half_open_the_choice_is_left_alone(self):
        with self.hole_on_west, mock.patch.object(local_search, 'portal_overworld_side', lambda p, world: None):
            self.assertEqual(HALVES, local_search.landing_builders(self.lobby, HALVES, self.info))

    def test_a_hole_on_open_ground_keeps_both_halves(self):
        with mock.patch.object(local_search, 'portal_overworld_side', lambda p, world: None):  # vanilla hole
            self.assertEqual(HALVES, local_search.landing_builders(self.lobby, HALVES, self.info))


class TestSelfOpeningBackPortal(unittest.TestCase):
    """Without lobby shuffle the Skull 2 West Lobby sector holds both its portal and the Back Drop landing. With that
    hole shuffled onto Skull Woods Forest (West) and Skull 2 West opening elsewhere, the sector cannot be the back
    half's only portal."""

    @classmethod
    def setUpClass(cls):
        sectors, _ = capture_sectors(2)
        by_key = {s.sector_key(): s for s in sectors}
        cls.west_lobby, cls.skull3 = by_key['Skull 2 West Lobby'], by_key['Skull 3 Lobby']
        west = cls.west_lobby.regions[0].world.get_region('Skull Woods Forest (West)', 1)
        cls.hole_on_west = mock.patch.object(local_search, 'drop_parent_region', lambda region: west)

    def test_its_own_portal_opening_onto_the_hole_suffices(self):
        with self.hole_on_west:
            self.assertEqual([self.west_lobby, self.skull3], local_search.self_opening([self.west_lobby, self.skull3]))

    def test_a_moved_entrance_rules_it_out(self):
        moved = lambda p, world: None if p.name == 'Skull 2 West' else portal_overworld_side(p, world)
        with self.hole_on_west, mock.patch.object(local_search, 'portal_overworld_side', moved):
            self.assertEqual([self.skull3], local_search.self_opening([self.west_lobby, self.skull3]))


if __name__ == '__main__':
    unittest.main()

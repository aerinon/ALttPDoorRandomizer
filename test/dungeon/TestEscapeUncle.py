import unittest
from types import SimpleNamespace
from unittest import mock

import source.dungeon.SmallKeyDoorShuffle as K
from source.dungeon.EscapeNeeds import EscapeNeeds, uncle_pool_item
from test.dungeon.TestStandardEscapeReservation import generate_standard


class TestEscapeUncle(unittest.TestCase):
    """The escape reservation gives Link's Uncle a needed item only when nothing else fits, and generate_itempool
    gives Uncle that item."""

    @classmethod
    def setUpClass(cls):
        cls.world = generate_standard(1, 1)

    def setUp(self):
        world, player = self.world, 1
        self.spots = {name: world.get_location(name, player) for name in ("Link's Uncle", 'Secret Passage', 'Sahasrahla')}
        self.kept = {loc: (loc.item, loc.locked) for loc in self.spots.values()}
        for loc in self.spots.values():  # empty, as while key doors are chosen
            loc.item, loc.locked = None, False
        self.keyless = SimpleNamespace(key_counters={0: SimpleNamespace(free_locations=set())})
        self.swords = world.swords[player]

    def tearDown(self):
        for loc, (item, locked) in self.kept.items():
            loc.item, loc.locked = item, locked
        self.world.swords[1] = self.swords

    def reserve(self, *reach_names):
        reach = [{self.spots[n] for n in names} for names in reach_names]
        needs = EscapeNeeds(['Fire Rod', 'Progressive Sword'], reach)
        with mock.patch.object(self.world.state, 'has_blunt_weapon', return_value=False):
            return K.choose_standard_escape_reservation(self.keyless, needs, self.world, 1)

    def test_uncle_takes_a_needed_weapon_when_nothing_else_fits(self):
        both = ("Link's Uncle", 'Secret Passage')
        reserved, fits, uncle = self.reserve(both, both)
        self.assertTrue(fits)
        self.assertIn(uncle, ('Fire Rod', 'Progressive Sword'))

    def test_uncle_is_left_alone_when_the_reservation_fits_without_it(self):
        reserved, fits, uncle = self.reserve(("Link's Uncle", 'Secret Passage'),
                                             ("Link's Uncle", 'Secret Passage', 'Sahasrahla'))
        self.assertTrue(fits)
        self.assertIsNone(uncle)

    def test_uncle_only_takes_weapons_it_may_hold(self):
        self.world.swords[1] = 'swordless'
        both = ("Link's Uncle", 'Secret Passage')
        self.assertEqual(self.reserve(both, both)[1:], (True, 'Fire Rod'))

    def test_no_uncle_when_link_starts_with_a_weapon(self):
        both = ("Link's Uncle", 'Secret Passage')
        needs = EscapeNeeds(['Fire Rod', 'Progressive Sword'], [{self.spots[n] for n in both}] * 2)
        with mock.patch.object(self.world.state, 'has_blunt_weapon', return_value=True):
            self.assertEqual(K.choose_standard_escape_reservation(self.keyless, needs, self.world, 1)[1:], (False, None))

    def test_the_pool_item_for_a_pinned_weapon(self):
        self.assertEqual(uncle_pool_item('Progressive Sword', ['Bow', 'Fighter Sword']), 'Fighter Sword')
        self.assertEqual(uncle_pool_item('Progressive Bow', ['Hammer', 'Bow']), 'Bow')
        self.assertIsNone(uncle_pool_item('Hammer', ['Fire Rod']))


class TestKeylessReservationCheck(unittest.TestCase):
    """A reservation that misses with no key doors misses with any: the search goes straight to 0 key doors."""

    def test_one_keyless_layout_instead_of_every_count(self):
        builder = SimpleNamespace(name='Hyrule Castle', escape_needs=None, standard_reserved=None, escape_uncle=None,
                                  bk_door_proposal=None, master_sector=SimpleNamespace(region_set=lambda: set()))
        layouts = []

        def setup(builder, event_starts, player, proposal, *a, **k):
            layouts.append(len(proposal))
            return SimpleNamespace(item_locations=[], key_logic=None)
        world = SimpleNamespace(bigkeyshuffle={1: False}, item_pool_config=SimpleNamespace(
            reserved_locations={1: set()}))
        with mock.patch.multiple(K, needs_standard_escape_reservation=lambda *a: True,
                                 escape_needs=lambda *a: object(), _key_layout_setup=setup,
                                 choose_standard_escape_reservation=lambda *a: (set(), False, None),
                                 determine_big_key_logic=lambda *a: {}, create_exhaustive_placement_rules=lambda *a: True,
                                 _sanity_check_placement_rules=lambda *a: False,
                                 is_key_door_layout_satisfiable=lambda *a, **k: True, log_placement_rules=lambda *a: None):
            K.exhaustive_key_logic_algorithm(builder, list(range(17)), 7, [], [], [], world, 1)
        self.assertEqual(layouts, [0, 0])


if __name__ == '__main__':
    unittest.main()

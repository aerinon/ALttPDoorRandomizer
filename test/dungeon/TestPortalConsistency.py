import itertools
import unittest
from types import SimpleNamespace
from unittest import mock

from BaseClasses import CrystalBarrier
from source.dungeon.DungeonGenTransitivity import Transitivity, primary_portal_possible, valid_portal
from source.dungeon.DungeonStitcherV2 import find_portal_candidates
from test.dungeon.transitivity_harness import capture_sectors

ROLES = ['primary', 'dead_end_able', 'destination']
# no boss yet, so the Blind escort rule (which only narrows Transitivity) stays out of the comparison
NO_BOSS = SimpleNamespace(get_dungeon=lambda name, player: SimpleNamespace(boss=None))


class Placeholder:
    """Stands in for the portal's own door, which valid_portal uses as a lookup key."""


def stitcher_accepts(door, role, split, bk, std, hc, vanilla_traps):
    """Whether the stitcher's candidate filter offers door for a portal of this role (determine_entrance_regions)."""
    bk_shuffle = bk or split
    hc_flag = std and hc
    rupee_bow = hc_flag  # a retro bow is modeled as always on here; it only narrows both sides the same way
    anything = SimpleNamespace(blocked=False, bk_shuffle_req=False, passage=True, deadEnd=False, standard_restricted=False,
                               rupee_bow_restricted=False)  # keeps the filter's lone-door fallback out of the way
    if role == 'primary':
        kept = find_portal_candidates([door, anything], vanilla_traps, standard=hc_flag, rupee_bow=rupee_bow, bk_shuffle=bk_shuffle)
    elif role == 'dead_end_able':
        kept = find_portal_candidates([door, anything], vanilla_traps, False, True, standard=hc_flag, rupee_bow=rupee_bow,
                                      bk_shuffle=True)
    else:
        kept = find_portal_candidates([door, anything], vanilla_traps, True, True, standard=std, rupee_bow=rupee_bow,
                                      bk_shuffle=True)
    return door in kept


def transitivity_accepts(door, role, split, bk, std, hc, vanilla_traps):
    """Whether Transitivity lets door serve a portal of this role: valid_portal, plus, for the primary portal,
    primary_portal_possible (a primary_lobby door). valid_portal has no notion of search order: every search step
    applies the same rule, so checking one call covers them all."""
    placeholder = Placeholder()
    portal = SimpleNamespace(door=placeholder, destination=role == 'destination',
                             dependent=SimpleNamespace() if role == 'dead_end_able' else None)
    sector = SimpleNamespace(portals=[portal])
    other = SimpleNamespace(portals=[SimpleNamespace(door=None, destination=False, dependent=None)])
    c_info = SimpleNamespace(builder=SimpleNamespace(name='Hyrule Castle' if hc else 'Some Dungeon', split_flag=split),
                             flags=SimpleNamespace(vanilla_traps=vanilla_traps, bk_shuffle_flag=bk, std_flag=std,
                                                   rupee_bow_flag=std and hc, world=NO_BOSS, player=1),
                             door_sector_map={placeholder: sector}, sector_list=[sector, other])
    c_info.primary_portal_doors = [placeholder] if role == 'primary' else []
    c_info.primary_portal_required = role == 'primary'
    return valid_portal(door, placeholder, c_info) and primary_portal_possible({placeholder: door}, c_info, True)


class TestPortalConsistency(unittest.TestCase):
    """Transitivity must not accept a portal door that the stitcher would never assign (a wrong True).
    The reverse only narrows randomness and is allowed."""

    def test_transitivity_never_accepts_what_the_stitcher_refuses(self):
        sectors, flags = capture_sectors(4)
        world = sectors[0].regions[0].world
        doors = [d for d in world.doors if d.player == 1 and d.portalAble]
        self.assertTrue(doors)
        wrong = []
        for door, role, split, bk, std, hc, traps in itertools.product(doors, ROLES, *[(False, True)] * 5):
            if transitivity_accepts(door, role, split, bk, std, hc, traps) and \
                    not stitcher_accepts(door, role, split, bk, std, hc, traps):
                wrong.append((door.name, role, dict(split=split, bk=bk, std=std, hc=hc, vanilla_traps=traps)))
        self.assertEqual([], wrong[:20], f'{len(wrong)} mismatches')



class TestDependentPortals(unittest.TestCase):
    """A dependent portal opens once the portal leading out onto its overworld side is reached. A linked portal lives in
    its lobby's sector, which becomes a start when it also holds a non-destination portal: starting there reaches it."""

    def test_a_start_sector_opens_the_dependents_of_its_portals(self):
        lobby, dest_lobby, dependent = (mock.Mock(name=n) for n in ('lobby', 'dest_lobby', 'dependent'))
        start, destination = SimpleNamespace(destination=False, door=lobby), SimpleNamespace(destination=True, door=dest_lobby)
        sector = mock.Mock(portals=[start, destination], descriptor=SimpleNamespace(
            reachability={lobby: [(lobby, CrystalBarrier.Null, CrystalBarrier.Null), (dest_lobby, CrystalBarrier.Null, CrystalBarrier.Null)]}))
        sector.sector_key.return_value = 'lobby sector'
        c_info = SimpleNamespace(switch_doors=[], dependent_lookup={dest_lobby: [dependent]})
        t = Transitivity([lobby, dest_lobby, dependent], [], [])
        t.append_sector_free(sector, c_info)
        self.assertIn(dependent, t.unconnected_doors)
        self.assertNotIn(dependent, t.remaining_doors)

if __name__ == '__main__':
    unittest.main()

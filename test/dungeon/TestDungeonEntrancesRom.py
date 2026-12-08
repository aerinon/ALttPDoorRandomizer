import logging
import os
import tempfile
import unittest
from types import SimpleNamespace

import yaml

import Main
from BaseClasses import Portal
from CLI import parse_cli
from DoorShuffle import check_entrance_fixes, refine_boss_exits
from Dungeons import dungeon_table
from Rom import JsonRom, patch_rom
from source.classes.BabelFish import BabelFish
from source.dungeon.DropPortals import drop_portals
from source.dungeon.DungeonEntrances import drop_owner, owned_portals, portal_owner, vanilla_portal_owner
from source.dungeon.DungeonGenerationCommon import dungeon_portals
from source.overworld.EntranceShuffle2 import ow_prize_table

HERE = os.path.dirname(__file__)
VANILLA_ROMS = [os.path.join(HERE, *up, 'orig', 'z3.sfc') for up in (['..'] * 3, ['..'] * 4)]  # checkout or worktree
VANILLA_ROM = next((p for p in VANILLA_ROMS if os.path.exists(p)), None)
DUNGEON_IDS = 0x151EF
BOSS_EXITS = 0x7939
SEWERS = 0x00  # the vanilla table gives Sanctuary and the Sewers drop the Sewers id; door shuffle rewrites them to 0x02
PINS = {'Desert West': 'Eastern Palace', 'Sewers Drop Portal': 'Eastern Palace'}
BASE = ['--door_shuffle', 'crossed', '--dungeon_shuffle_algorithm', 'experimental', '--key_logic_algorithm',
        'experimental', '--intensity', '3', '--shuffle', 'crossed', '--overworld_map', 'map', '--suppress_rom',
        '--spoiler', 'none', '--seed', '1']
BOSS_EXIT_INDEX = {'Eastern': 0, 'Desert Back': 1, 'Hera': 2, 'Swamp': 4, 'Palace of Darkness': 5, 'Skull 3': 6,
                   'Mire': 7, 'Ice': 8, 'Turtle Rock Main': 9, 'Thieves Town': 10}


def generate(argv):
    logging.disable(logging.WARNING)
    try:
        return Main.main(parse_cli(BASE + argv), seed=1, fish=BabelFish(lang='en'))
    finally:
        logging.disable(logging.NOTSET)


def generate_pinned(pins, pools=None, extra=()):
    customizer = {'entrance_owners': {1: pins}}
    if pools:
        customizer['doors'] = {1: {'pools': pools}}
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, 'pins.yaml')
        with open(path, 'w') as f:
            yaml.dump(customizer, f)
        return generate(['--dungeon_entrances', 'free', '--customizer', path, *extra])


def marker_coords(rom, dungeon):
    index = dungeon_table[dungeon].map_index
    return (rom[0x53E36 + index * 2] | rom[0x53E37 + index * 2] << 8,
            rom[0x53E56 + index * 2] | rom[0x53E57 + index * 2] << 8)


def portal_coords(world, portal):
    return tuple(ow_prize_table[world.get_portal(portal, 1).find_portal_entrance().name][:2])


def patched(world):
    rom = JsonRom()
    patch_rom(world, rom, 1, 0, False)
    data = {}
    for start, values in rom.patches.items():
        for i, value in enumerate(values):
            data[int(start) + i] = value
    return data


def spoiler_text(world):
    world.spoiler.settings = {'entrances'}
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, 'spoiler.txt')
        world.spoiler.to_file(path)
        with open(path) as f:
            return f.read()


def dungeon_id(world, dungeon):
    return world.get_dungeon(dungeon, 1).dungeon_id * 2


class TestDungeonIdTable(unittest.TestCase):

    @unittest.skipUnless(VANILLA_ROM, 'vanilla ROM not present')
    def test_vanilla_table_matches(self):
        with open(VANILLA_ROM, 'rb') as f:
            rom = f.read()
        world = generate([])
        for portal in world.dungeon_portals[1]:
            with self.subTest(portal=portal.name):
                expected = SEWERS if portal.name == 'Sanctuary' else dungeon_id(world, vanilla_portal_owner[portal.name])
                self.assertEqual(expected, rom[DUNGEON_IDS + portal.ent_offset])
        for drop in drop_portals:
            with self.subTest(drop=drop.region):
                expected = SEWERS if drop.owner == 'Hyrule Castle' else dungeon_id(world, drop.owner)
                self.assertEqual(expected, rom[DUNGEON_IDS + drop.entrance_id])


class TestDungeonEntrancesRom(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.world = generate_pinned(PINS)
        cls.rom = patched(cls.world)

    def test_moved_portal_written(self):
        offset = self.world.get_portal('Desert West', 1).ent_offset
        self.assertEqual(dungeon_id(self.world, 'Eastern Palace'), self.rom[DUNGEON_IDS + offset])

    def test_moved_hole_written(self):
        self.assertEqual(dungeon_id(self.world, 'Eastern Palace'), self.rom[DUNGEON_IDS + 0x81])

    def test_every_moved_entrance_written(self):
        for portal in self.world.dungeon_portals[1]:
            owner = portal_owner(self.world, 1, portal.name)
            if owner != vanilla_portal_owner[portal.name]:
                with self.subTest(portal=portal.name):
                    self.assertEqual(dungeon_id(self.world, owner), self.rom[DUNGEON_IDS + portal.ent_offset])
        for drop in drop_portals:
            owner = drop_owner(self.world, 1, drop.region)
            if owner != drop.owner:
                with self.subTest(drop=drop.region):
                    self.assertEqual(dungeon_id(self.world, owner), self.rom[DUNGEON_IDS + drop.entrance_id])

    def test_spoiler_section(self):
        text = spoiler_text(self.world)
        self.assertIn('\n\nDungeon Entrances:\n\n', text)
        self.assertIn('\nDesert West (Eastern Palace) <= Desert Palace Exit (West)\n', text)
        # a drop is listed with the hole entrance shuffle connected to it, as in the Entrances section
        hole = next(e.name for e in self.world.get_region('Sewers Drop Portal', 1).entrances
                    if f'\n{e.name} => Sewers Drop Portal\n' in text)
        self.assertIn(f'\nSewers Drop Portal (Eastern Palace) <= {hole}\n', text)
        self.world.spoiler.parse_meta()
        self.assertEqual(self.world.spoiler.metadata['dungeon_entrances'][1], 'free')

    def test_boss_exit_on_an_owned_entrance(self):
        """Each boss exit sits on a portal its dungeon owns, a non-destination one when the dungeon owns any."""
        holders = {p.boss_exit_idx: p for p in self.world.dungeon_portals[1] if p.boss_exit_idx > -1}
        self.assertEqual(sorted(BOSS_EXIT_INDEX.values()), sorted(holders))
        for vanilla, idx in BOSS_EXIT_INDEX.items():
            dungeon = vanilla_portal_owner[vanilla]
            owned = [self.world.get_portal(p, 1) for p in owned_portals(self.world, 1, dungeon)]
            with self.subTest(dungeon=dungeon):
                self.assertIn(holders[idx], owned)
                if any(not p.destination for p in owned):
                    self.assertFalse(holders[idx].destination)
                if holders[idx].name != vanilla:
                    self.assertEqual(holders[idx].current_room(), self.rom[BOSS_EXITS + idx])

    def test_map_marker_on_an_owned_entrance(self):
        for dungeon in dungeon_portals:
            owned = {portal_coords(self.world, p) for p in owned_portals(self.world, 1, dungeon)}
            with self.subTest(dungeon=dungeon):
                self.assertIn(marker_coords(self.rom, dungeon), owned)


class TestBasicPoolMarkers(unittest.TestCase):
    """basic door shuffle with custom pools: the markers use the fixed portal choice of basic."""
    POOLS = [['Eastern Palace', 'Desert Palace'], ['Skull Woods', 'Ice Palace']] + \
        [[d] for d in dungeon_portals if d not in ('Eastern Palace', 'Desert Palace', 'Skull Woods', 'Ice Palace')]

    @classmethod
    def setUpClass(cls):
        cls.world = generate_pinned({'Desert West': 'Eastern Palace', 'Skull 1': 'Ice Palace'}, cls.POOLS,
                                    ['--door_shuffle', 'basic'])
        cls.rom = patched(cls.world)

    def test_marker_on_the_vanilla_choice_when_owned_else_the_first_owned(self):
        expected = {'Hyrule Castle': 'Hyrule Castle South', 'Desert Palace': 'Desert Back', 'Skull Woods': 'Skull 3',
                    'Turtle Rock': 'Turtle Rock Eye Bridge'}
        for dungeon in dungeon_portals:
            owned = owned_portals(self.world, 1, dungeon)
            portal = expected[dungeon] if expected.get(dungeon) in owned else owned[0]
            with self.subTest(dungeon=dungeon, owned=owned):
                self.assertEqual(portal_coords(self.world, portal), marker_coords(self.rom, dungeon))


class TestDungeonEntrancesInactive(unittest.TestCase):

    def test_no_spoiler_section(self):
        world = generate([])
        self.assertNotIn('Dungeon Entrances:', spoiler_text(world))
        world.spoiler.parse_meta()
        self.assertIn('door_shuffle', world.spoiler.metadata)
        self.assertNotIn('dungeon_entrances', world.spoiler.metadata)


def stub_portals():
    portals = {}
    for dungeon, names in dungeon_portals.items():
        for name in names:
            portals[name] = Portal(1, name, None, 0, 0, BOSS_EXIT_INDEX.get(name, -1))
    return portals


class TestRefineBossExits(unittest.TestCase):

    def test_owner_with_only_destination_portals(self):
        # Desert keeps only its anchor, a destination: its boss exit moves there instead of failing
        portals = stub_portals()
        owners = {'Desert Back': 'Ice Palace', 'Desert West': 'Misery Mire', 'Desert East': 'Tower of Hera'}
        for name in ['Desert South', *owners, 'Skull 1', 'Skull 2 East', 'Skull 2 West', 'Turtle Rock Lazy Eyes',
                     'Turtle Rock Chest', 'Turtle Rock Eye Bridge']:  # one candidate each: no exploration in the stub
            portals[name].destination = True
        world = SimpleNamespace(entrance_owner={1: owners}, get_portal=lambda name, player: portals[name],
                                dungeon_portals={1: list(portals.values())}, inaccessible_regions={1: []})
        refine_boss_exits(world, 1)
        self.assertEqual(1, portals['Desert South'].boss_exit_idx)
        self.assertEqual(-1, portals['Desert Back'].boss_exit_idx)
        self.assertEqual(8, portals['Ice'].boss_exit_idx)


class TestEntranceFixes(unittest.TestCase):

    def test_dungeon_entered_by_a_drop_is_fixed(self):
        # Skull Woods keeps only Skull 3 but still owns its holes: its exit can be reached from another way in
        portals = stub_portals()
        lobby = SimpleNamespace(name='Skull 3 Portal', dungeon=SimpleNamespace(name='Skull Woods'))
        portals['Skull 3'].door = SimpleNamespace(entrance=SimpleNamespace(connected_region=lobby))
        outside = SimpleNamespace(connected_region=SimpleNamespace(dungeon=None))
        entrances = {'Skull Woods Final Section': SimpleNamespace(connected_region=lobby)}
        layout = SimpleNamespace(master_sector=SimpleNamespace(region_set=lambda: {'Skull 3 Lobby'}))
        owners = {'Skull 1': 'Turtle Rock', 'Skull 2 East': 'Turtle Rock', 'Skull 2 West': 'Turtle Rock'}
        world = SimpleNamespace(shuffle={1: 'crossed'}, mode={1: 'open'}, entrance_owner={1: owners},
                                get_entrance=lambda name, player: entrances.get(name, outside),
                                get_portal=lambda name, player: portals[name],
                                dungeon_layouts={1: {'Skull Woods': layout}},
                                force_fix={1: {'gt': False, 'sw': False, 'pod': False, 'tr': False}})
        check_entrance_fixes(world, 1)
        self.assertIs(portals['Skull 3'], world.force_fix[1]['sw'])

    def test_single_entrance_dungeon_is_not_fixed(self):
        portals = stub_portals()
        lobby = SimpleNamespace(name='Palace of Darkness Portal', dungeon=SimpleNamespace(name='Palace of Darkness'))
        portals['Palace of Darkness'].door = SimpleNamespace(entrance=SimpleNamespace(connected_region=lobby))
        outside = SimpleNamespace(connected_region=SimpleNamespace(dungeon=None))
        entrances = {'Palace of Darkness': SimpleNamespace(connected_region=lobby)}
        layout = SimpleNamespace(master_sector=SimpleNamespace(region_set=lambda: {'PoD Lobby'}))
        world = SimpleNamespace(shuffle={1: 'crossed'}, mode={1: 'open'}, entrance_owner={1: {}},
                                get_entrance=lambda name, player: entrances.get(name, outside),
                                get_portal=lambda name, player: portals[name],
                                dungeon_layouts={1: {'Palace of Darkness': layout}},
                                force_fix={1: {'gt': False, 'sw': False, 'pod': False, 'tr': False}})
        check_entrance_fixes(world, 1)
        self.assertFalse(world.force_fix[1]['pod'])


if __name__ == '__main__':
    unittest.main()

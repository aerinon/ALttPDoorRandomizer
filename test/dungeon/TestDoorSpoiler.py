import logging
import unittest

import Main
from CLI import parse_cli
from source.classes.BabelFish import BabelFish


class TestDoorSpoiler(unittest.TestCase):
    """The spoiler lists each door connection once, under the dungeon that holds it."""

    def test_standard_castle_doors_listed_once(self):
        # in standard the walk from Agahnims Tower passes Hyrule Castle Ledge, next to the castle's own entrances
        argv = ['--door_shuffle', 'basic', '--intensity', '2', '--mode', 'standard', '--bigkeyshuffle',
                '--suppress_rom', '--spoiler', 'none', '--seed', '1']
        logging.disable(logging.WARNING)
        try:
            world = Main.main(parse_cli(argv), seed=1, fish=BabelFish(lang='en'))
        finally:
            logging.disable(logging.NOTSET)
        listed = {}
        for entry in world.spoiler.doors.values():
            listed.setdefault(frozenset((entry['entrance'], entry['exit'])), []).append(entry['dname'])
        twice = {tuple(sorted(pair)): names for pair, names in listed.items() if len(names) > 1}
        self.assertEqual({}, twice)
        castle = [names[0] for pair, names in listed.items() if any(n.startswith('Hyrule Castle Lobby') for n in pair)]
        self.assertTrue(castle and all(name == 'Hyrule Castle' for name in castle), castle)


if __name__ == '__main__':
    unittest.main()

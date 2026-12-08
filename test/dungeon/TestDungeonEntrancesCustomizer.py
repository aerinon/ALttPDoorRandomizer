import logging
import os
import tempfile
import unittest

import yaml

import Main
from CLI import parse_cli
from source.classes.BabelFish import BabelFish
from source.classes.CustomSettings import CustomSettings
from source.dungeon.DungeonEntrances import free_active

PINS = {'Desert West': 'Eastern Palace', 'Sewers Drop Portal': 'Hyrule Castle'}
FREE = ['--dungeon_entrances', 'free', '--door_shuffle', 'crossed', '--intensity', '3',
        '--dungeon_shuffle_algorithm', 'experimental', '--key_logic_algorithm', 'experimental',
        '--shuffle', 'crossed']


def load(directory, content):
    path = os.path.join(directory, 'pins.yaml')
    with open(path, 'w') as f:
        yaml.dump(content, f)
    customizer = CustomSettings()
    customizer.load_yaml(path)
    return customizer


class TestDungeonEntrancesCustomizer(unittest.TestCase):
    def test_read_owners(self):
        with tempfile.TemporaryDirectory() as d:
            customizer = load(d, {'meta': {'players': 1}, 'entrance_owners': {1: PINS}})
            self.assertEqual(customizer.get_entrance_owners(1), PINS)
            self.assertIsNone(load(d, {'meta': {'players': 1}}).get_entrance_owners(1))

    def test_unknown_name_raises(self):
        with tempfile.TemporaryDirectory() as d:
            for bad, name in (({'Desert Nowhere': 'Eastern Palace'}, 'Desert Nowhere'),
                              ({'Desert West': 'Eastern Palaice'}, 'Eastern Palaice')):
                customizer = load(d, {'meta': {'players': 1}, 'entrance_owners': {1: bad}})
                with self.assertRaisesRegex(ValueError, name):
                    customizer.get_entrance_owners(1)

    def round_trip(self, reload):
        """Generates with PINS and --print_custom_yaml, checks the recorded owners, then optionally reloads."""
        logging.disable(logging.WARNING)
        try:
            with tempfile.TemporaryDirectory() as out:
                source = os.path.join(out, 'source.yaml')
                with open(source, 'w') as f:
                    yaml.dump({'entrance_owners': {1: PINS}}, f)
                base = ['--suppress_rom', '--spoiler', 'none', '--outputpath', out]
                for seed in range(1, 6):
                    try:
                        original = Main.main(parse_cli(FREE + base + ['--customizer', source, '--print_custom_yaml',
                                                                      '--seed', str(seed)]),
                                             seed=seed, fish=BabelFish(lang='en'))
                        break
                    except Exception as e:  # only generation failures unrelated to the pins are skipped
                        if type(e).__name__ not in ('GenerationException', 'FillError'):
                            raise
                else:
                    self.fail('no seed in 1-5 generates with the pinned owners')
                self.assertTrue(free_active(original, 1))
                owners = original.entrance_owner[1]
                self.assertEqual(PINS, {name: owners[name] for name in PINS})
                custom = os.path.join(out, f'DR_{seed}_custom.yaml')
                with open(custom) as f:
                    self.assertEqual(yaml.safe_load(f)['entrance_owners'][1], owners)
                if reload:
                    reloaded = Main.main(parse_cli(['--customizer', custom] + base), fish=BabelFish(lang='en'))
                    self.assertEqual(reloaded.entrance_owner[1], owners)
        finally:
            logging.disable(logging.NOTSET)

    def test_records_allocated_owners(self):
        self.round_trip(reload=False)

    def test_round_trip(self):
        self.round_trip(reload=True)

    def test_pins_ignored_unless_free(self):
        logging.disable(logging.WARNING)
        try:
            with tempfile.TemporaryDirectory() as out:
                source = os.path.join(out, 'source.yaml')
                with open(source, 'w') as f:
                    yaml.dump({'entrance_owners': {1: PINS}}, f)
                argv = ['--door_shuffle', 'crossed', '--intensity', '3', '--dungeon_shuffle_algorithm', 'experimental',
                        '--key_logic_algorithm', 'experimental', '--shuffle', 'crossed', '--suppress_rom',
                        '--spoiler', 'none', '--outputpath', out, '--customizer', source, '--seed', '1']
                world = Main.main(parse_cli(argv), seed=1, fish=BabelFish(lang='en'))
        finally:
            logging.disable(logging.NOTSET)
        self.assertEqual(world.dungeon_entrances[1], 'vanilla')
        self.assertEqual(world.entrance_owner[1], {})

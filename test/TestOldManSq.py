import logging
import os
import tempfile
import unittest

import yaml

import Main
from CLI import parse_cli
from source.classes.BabelFish import BabelFish


def generate(out, customizer, *extra):
    argv = ['--customizer', customizer, '--suppress_rom', '--spoiler', 'none', '--outputpath', out, '--seed', '1']
    return Main.main(parse_cli(argv + list(extra)), seed=1, fish=BabelFish(lang='en'))


class TestOldManSq(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.WARNING)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.out = tempfile.TemporaryDirectory()
        self.addCleanup(self.out.cleanup)

    def source(self, settings):
        path = os.path.join(self.out.name, 'source.yaml')
        with open(path, 'w') as f:
            yaml.dump({'settings': {1: settings}}, f)
        return path

    def test_default_is_vanilla(self):
        world = generate(self.out.name, self.source({}))
        self.assertEqual(world.old_man_sq[1], 'vanilla')

    def test_setting_is_exported_and_reloaded(self):
        for mode in ('two_options', 'three_options'):
            with self.subTest(mode=mode):
                generate(self.out.name, self.source({'old_man_sq': mode}), '--print_custom_yaml')
                custom = os.path.join(self.out.name, 'DR_1_custom.yaml')
                with open(custom) as f:
                    self.assertEqual(yaml.safe_load(f)['settings'][1]['old_man_sq'], mode)
                self.assertEqual(generate(self.out.name, custom).old_man_sq[1], mode)

    def test_unknown_value_raises(self):
        with self.assertRaises(ValueError):
            generate(self.out.name, self.source({'old_man_sq': 'leave'}))


if __name__ == '__main__':
    unittest.main()

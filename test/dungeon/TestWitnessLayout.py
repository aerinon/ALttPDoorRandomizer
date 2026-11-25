import logging
import unittest
from unittest import mock

import Main
from CLI import parse_cli
from source.classes.BabelFish import BabelFish
import source.dungeon.DungeonStitcherV2 as stitcher


class Stop(Exception):
    pass


class TestWitnessLayout(unittest.TestCase):
    """Past its search limit the stitcher takes the layout Transitivity found for the same sectors, so that layout,
    completed with the neutral sectors Transitivity leaves out, must pass the stitcher's own check."""

    def stitch_from_witness(self, seed, args):
        results = []
        original = stitcher.witness_layout

        def record(builder, *rest):
            layout = original(builder, *rest)
            results.append((builder.name, layout is not None))
            return layout

        def then_stop(link):
            def run(*a, **k):
                link(*a, **k)
                raise Stop()  # the door stage is done
            return run
        argv = ['--dungeon_shuffle_algorithm', 'experimental', '--key_logic_algorithm', 'experimental',
                '--suppress_rom', '--spoiler', 'none', '--seed', str(seed), *args]
        logging.disable(logging.WARNING)
        try:
            with mock.patch.object(stitcher, 'SEARCH_LIMIT', -1), \
                    mock.patch.object(stitcher, 'witness_layout', side_effect=record), \
                    mock.patch.object(Main, 'link_doors_prototype', then_stop(Main.link_doors_prototype)), \
                    mock.patch.object(Main, 'link_doors', then_stop(Main.link_doors)):
                with self.assertRaises(Stop):
                    Main.main(parse_cli(argv), seed=seed, fish=BabelFish(lang='en'))
        finally:
            logging.disable(logging.NOTSET)
        return results

    def test_every_dungeon_stitches_from_its_witness(self):
        for seed, args in ((1, ['--door_shuffle', 'crossed', '--intensity', '3']),
                           (2, ['--door_shuffle', 'basic', '--intensity', '2', '--mode', 'standard']),
                           (3, ['--door_shuffle', 'crossed', '--intensity', '4', '--mode', 'inverted'])):
            with self.subTest(seed=seed, args=args):
                results = self.stitch_from_witness(seed, args)
                self.assertGreater(len(results), 0)
                self.assertEqual([], [name for name, ok in results if not ok])


if __name__ == '__main__':
    unittest.main()

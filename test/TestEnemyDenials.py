import unittest

from source.dungeon.EnemyList import EnemySprite
from source.rom.DataTables import init_data_tables
from test.TestBase import build_vanilla_world


class TestEnemyDenials(unittest.TestCase):
    def test_no_terrorpin_under_ice_antechamber_block(self):
        # the right-hand Blue Bari slots by the liftable block: a Terrorpin there clips out of the room
        world = build_vanilla_world()
        denials = init_data_tables(world, 1).uw_enemy_denials
        for slot in (5, 7):
            self.assertIn(EnemySprite.Terrorpin, denials[0xce, slot])

    def test_no_leever_in_gt_tile_room_pocket(self):
        # the Blue Bari pair in the bottom pocket of GT's speed torch room: a trapped Leever is unfair to kill
        world = build_vanilla_world()
        denials = init_data_tables(world, 1).uw_enemy_denials
        for slot in (10, 12):
            self.assertIn(EnemySprite.Leever, denials[0x8d, slot])


if __name__ == '__main__':
    unittest.main()

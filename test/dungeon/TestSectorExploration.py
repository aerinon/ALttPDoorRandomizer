import unittest

from BaseClasses import CrystalBarrier, Door, DoorType, Entrance, Region, RegionType
from source.dungeon.DungeonGenSectorDesc import SimpleExplorationState
from source.dungeon.DungeonStitcher import ExplorableDoor


class TestSectorExploration(unittest.TestCase):

    def test_warp_into_its_own_room_finishes(self):
        """PoD Stalfos Basement Warp landing in its own room: an unforced Null and a forced Either visit alternate."""
        room = Region('PoD Stalfos Basement', RegionType.Dungeon, None, 1)
        warp = Door(1, 'PoD Stalfos Basement Warp', DoorType.Warp)
        warp.entrance = Entrance(1, warp.name, room)
        warp.entrance.door = warp
        warp.dest = warp
        room.exits.append(warp.entrance)
        warp.entrance.connect(room)

        state = SimpleExplorationState(False)
        state.visited_map[room] = CrystalBarrier.Either, CrystalBarrier.Blue
        state.avail_doors = [ExplorableDoor(warp, CrystalBarrier.Null, CrystalBarrier.Null),
                             ExplorableDoor(warp, CrystalBarrier.Either, CrystalBarrier.Blue)]
        steps = 0
        while state.avail_doors:
            steps += 1
            self.assertLess(steps, 100, 'exploration does not finish')
            exp_door = state.next_avail_door()
            state.crystal_forced = exp_door.flag
            if not state.visited(room):
                state.visit_region(room)
        self.assertEqual(state.visited_map[room], (CrystalBarrier.Either, CrystalBarrier.Null))

    def test_both_and_forced_either_visits_finish(self):
        """Thieves Spike Track (basic i2 standard seed 1, reloaded from its customizer file): an unforced Both and a
        forced Either visit, neither covering the other, alternate."""
        room = Region('Thieves Spike Track', RegionType.Dungeon, None, 1)
        loop = Door(1, 'Thieves Spike Track Loop', DoorType.Warp)
        loop.entrance = Entrance(1, loop.name, room)
        loop.entrance.door = loop
        loop.dest = loop
        room.exits.append(loop.entrance)
        loop.entrance.connect(room)

        state = SimpleExplorationState(False)
        state.visited_map[room] = CrystalBarrier.Either, CrystalBarrier.Blue
        state.entered_as[room].add((CrystalBarrier.Either, CrystalBarrier.Blue))
        state.avail_doors = [ExplorableDoor(loop, CrystalBarrier.Both, CrystalBarrier.Null),
                             ExplorableDoor(loop, CrystalBarrier.Either, CrystalBarrier.Blue)]
        steps = 0
        while state.avail_doors:
            steps += 1
            self.assertLess(steps, 100, 'exploration does not finish')
            exp_door = state.next_avail_door()
            state.crystal_forced = exp_door.flag
            if not state.visited(room):
                state.visit_region(room)


if __name__ == '__main__':
    unittest.main()

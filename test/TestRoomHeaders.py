import unittest

from Utils import snes_to_pc
from test.TestSheetPins import ROOM, enemize

HEADERS = snes_to_pc(0x358000)  # roomheaders.asm: 32 bytes per room


class FakeRom:
    def __init__(self):
        self.buffer = bytearray(0x200000)

    def write_byte(self, address, value):
        self.buffer[address] = value

    def write_bytes(self, address, values):
        self.buffer[address:address + len(values)] = bytes(values)


class TestRoomHeaders(unittest.TestCase):
    def test_header_carries_the_rooms_sprite_sheets(self):
        tables = enemize({'sprite_sheets': {1: {'Underworld': {'sheets': {70: [22, 32, 12, 83]},
                                                               'rooms': {ROOM: 70}}}}})
        rom = FakeRom()
        tables.write_room_headers(rom)
        for sheet in tables.sprite_sheets.values():
            sheet.write_to_rom(rom, snes_to_pc(0x00DB97))
        record = rom.buffer[HEADERS + ROOM * 32:][:32]
        self.assertEqual(record[3], 70 - 0x40)
        self.assertEqual(list(record[0x10:0x14]), [22, 32, 12, 83])


if __name__ == '__main__':
    unittest.main()

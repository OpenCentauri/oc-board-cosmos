"""Standalone UART contract tests; golden bytes checked against pinned Kalico."""
import importlib.util
from pathlib import Path
import unittest

PATH = Path(__file__).resolve().parents[1] / 'packages/klipper/simulator/tmc.py'
spec = importlib.util.spec_from_file_location('kalico_sim_tmc', PATH)
assert spec is not None and spec.loader is not None
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def crc8(data):
    crc = 0
    for byte in data:
        for bit in range(8):
            mix = (crc >> 7) ^ ((byte >> bit) & 1)
            crc = ((crc << 1) ^ (7 if mix else 0)) & 255
    return crc


def pack(data):
    bits = sum(((byte << 1) | 0x200) << (10 * i)
               for i, byte in enumerate(data))
    return bits.to_bytes((10 * len(data) + 7) // 8, 'little')


def request(address, register, value=None):
    data = bytes([0xf5, address, register | (0x80 if value is not None else 0)])
    if value is not None:
        data += value.to_bytes(4, 'big')
    return pack(data + bytes([crc8(data)]))


def decode(data, register):
    if len(data) != 10:
        raise AssertionError(f'Expected 10 UART bytes, got {data!r}')
    bits = int.from_bytes(data, 'little')
    raw = bytes((bits >> (10 * i + 1)) & 255 for i in range(8))
    assert raw[:3] == bytes([5, 255, register])
    assert raw[-1] == crc8(raw[:-1])
    assert pack(raw) == data
    return int.from_bytes(raw[3:7], 'big')


class TmcTests(unittest.TestCase):
    def setUp(self):
        self.tmc = module.TmcUart()

    def read(self, reg, oid=1, address=0):
        return decode(self.tmc.exchange(oid, request(address, reg), 10), reg)

    def write(self, reg, value, oid=1, address=0):
        self.assertEqual(self.tmc.exchange(oid, request(address, reg, value), 0), b'')

    def test_kalico_golden_ifcnt_reply(self):
        self.write(0, 0x1c4)
        self.assertEqual(self.tmc.exchange(1, request(0, 2), 10),
                         bytes.fromhex('0afa4f2080000228a0e2'))

    def test_write_readback_and_ifcnt(self):
        for reg, value in ((0, 0x1c4), (0x6c, 0x34010053), (0x70, 0x4f0c0f12)):
            self.write(reg, value)
            self.assertEqual(self.read(reg), value)
        self.assertEqual(self.read(2), 3)

    def test_driver_oid_and_address_are_independent(self):
        self.write(0x40, 130)
        self.write(0x40, 99, address=3)
        self.assertEqual(self.read(0x40), 130)
        self.assertEqual(self.read(0x40, address=3), 99)
        self.assertEqual(self.read(0x40, oid=2), 0)
        self.assertEqual(self.read(2, oid=2), 0)
        self.assertEqual(self.read(2, address=3), 1)

    def test_ifcnt_wraps_at_256(self):
        for _ in range(257):
            self.write(0x40, 130)
        self.assertEqual(self.read(2), 1)

    def test_gstat_is_write_one_to_clear(self):
        self.assertEqual(self.read(1), 1)  # power-up reset flag, no faults
        self.write(1, 0)
        self.assertEqual(self.read(1), 1)
        self.write(1, 1)
        self.assertEqual(self.read(1), 0)
        self.write(1, 7)
        self.assertEqual(self.read(1), 0)

    def test_idle_registers_and_address_straps(self):
        self.assertEqual(self.read(0x12), 0xfffff)
        self.assertEqual(self.read(0x6a), 0)
        for address in range(4):
            ioin = self.read(6, address=address)
            self.assertEqual(ioin >> 24, 0x21)
            self.assertEqual((ioin >> 2) & 3, address)
            self.assertTrue(ioin & 1)  # ENN: disabled, no motion model
            self.assertFalse(ioin & (1 << 4))  # DIAG: no fault/stall

    def test_drv_status_tracks_current_and_chopper(self):
        self.write(0x10, (19 << 8) | 7)
        self.write(0, 0x1c0)  # spreadCycle disabled
        status = self.read(0x6f)
        self.assertEqual((status >> 16) & 31, 7)  # hold current at standstill
        self.assertTrue(status & (1 << 31))
        self.assertTrue(status & (1 << 30))
        self.assertEqual(status & 0xffff, 0)
        self.write(0, 0x1c4)
        self.assertFalse(self.read(0x6f) & (1 << 30))

    def test_alternate_sync_and_full_width_readback(self):
        raw = bytes([5, 0, 0xf0]) + (0xffffffff).to_bytes(4, 'big')
        self.assertEqual(self.tmc.exchange(1, pack(raw + bytes([crc8(raw)])), 0), b'')
        self.assertEqual(self.read(0x70), 0xffffffff)

    def test_reserved_and_read_only_writes_do_not_mutate(self):
        self.write(0x40, 130)
        before = {key: dict(value) for key, value in self.tmc.drivers.items()}
        for reg, value, count in ((0x7f, 1, 0), (2, 99, 0), (0x7f, None, 10)):
            self.assertEqual(self.tmc.exchange(7, request(3, reg, value), count), b'')
        self.assertEqual(self.tmc.drivers, before)

    def test_malformed_requests_do_not_mutate(self):
        self.write(0x40, 130)
        good = request(0, 0x40, 99)
        bad_crc = bytearray([0xf5, 0, 0xc0, 0, 0, 0, 99, 0])
        bad_crc[-1] = crc8(bad_crc[:-1]) ^ 1
        bad_sync = bytearray(bad_crc)
        bad_sync[0] = 0xf4
        bad_sync[-1] = crc8(bad_sync[:-1])
        bad_address = request(4, 0x40, 99)
        bad_start = bytes([good[0] | 1]) + good[1:]
        bad_stop = bytes([good[0], good[1] & ~2]) + good[2:]
        for data, count in ((b'', 0), (good[:-1], 0), (good + b'\0', 0),
                            (pack(bad_crc), 0), (pack(bad_sync), 0),
                            (bad_start, 0), (bad_stop, 0), (bad_address, 0),
                            (good, 10), (request(0, 0x40), 0),
                            (request(0, 0x40), 9), (request(0, 0x40), 255)):
            with self.subTest(data=data.hex(), read_len=count):
                self.assertEqual(self.tmc.exchange(1, data, count), b'')
                self.assertEqual(self.read(0x40), 130)
                self.assertEqual(self.read(2), 1)


if __name__ == '__main__':
    unittest.main()

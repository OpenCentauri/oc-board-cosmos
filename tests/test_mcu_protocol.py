import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
BOARDS = {
    'main': ('config.afc-lite-usb', 'stm32h723xx'),
    'hotend': ('centauri-carbon-1/config.toolhead', 'stm32f401xc'),
    'bed': ('centauri-carbon-1/config.bed', 'stm32f401xc'),
    'canvas': ('centauri-carbon-1/config.canvas', 'stm32f401xc'),
}


def load_protocol():
    path = ROOT / 'packages/klipper/simulator/protocol.py'
    spec = importlib.util.spec_from_file_location('kalico_sim_protocol', path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class BoardContractTests(unittest.TestCase):
    def test_rules_build_every_real_dictionary(self):
        rules = (ROOT / 'packages/klipper/debian/rules').read_text()
        self.assertIn('build-sim-$$board', rules)
        self.assertIn('/dicts/$$board.dict', rules)
        for board, (config, _) in BOARDS.items():
            with self.subTest(board=board):
                self.assertIn(config, rules)
        self.assertNotIn('config.mainboard', rules)


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        if 'KALICO_MSGPROTO' in os.environ:
            return
        for candidate in (
            Path('/upstream/kalico/klippy/msgproto.py'),
            Path.home() / '.cache/oc-board-cosmos/upstream/kalico/klippy/msgproto.py',
        ):
            if candidate.exists():
                os.environ['KALICO_MSGPROTO'] = str(candidate)
                break

    def dictionary_path(self, board):
        override = os.environ.get('KALICO_SIM_DICT_DIR')
        if override:
            path = Path(override) / f'{board}.dict'
            self.assertTrue(path.is_file(), path)
            return path
        packages = list((ROOT / 'out').glob('klipper_*.deb'))
        if not packages:
            self.skipTest('run after the arm64 package build')
        package = max(packages, key=lambda item: item.stat().st_mtime)
        extracted = tempfile.TemporaryDirectory()
        self.addCleanup(extracted.cleanup)
        subprocess.run(['dpkg-deb', '-x', str(package), extracted.name], check=True)
        path = Path(extracted.name) / f'usr/share/kalico-mcu-sim/dicts/{board}.dict'
        self.assertTrue(path.is_file(), path)
        return path

    def decode_frames(self, sim, data):
        messages = []
        while data:
            length = sim.parser.check_packet(data)
            self.assertGreater(length, 0, 'incomplete or invalid response frame')
            if length == sim.mp.MESSAGE_MIN:
                data = data[length:]
                continue
            messages.append(sim.parser.parse(data[:length]))
            data = data[length:]
        return messages

    def test_identify_serves_compressed_dictionary_in_requested_chunks(self):
        module = load_protocol()
        sim = module.McuProtocol(self.dictionary_path('main'))
        command = sim.parser.create_command('identify offset=0 count=40')
        response = sim.feed(module.encode_frame(sim.parser, 0x10, command))
        messages = self.decode_frames(sim, response)
        self.assertEqual(messages[0]['#name'], 'identify_response')
        self.assertEqual(messages[0]['data'], sim.identify_data[:40])
        self.assertEqual(zlib.decompress(messages[0]['data'] + sim.identify_data[40:]),
                         sim.raw_dictionary)

    def test_crc_config_and_oid_lifecycle(self):
        module = load_protocol()
        sim = module.McuProtocol(self.dictionary_path('main'))
        for command in ('identify offset=0 count=40', 'allocate_oids count=4',
                        'finalize_config crc=12345'):
            encoded = sim.parser.create_command(command)
            sim.feed(module.encode_frame(sim.parser, sim.next_sequence, encoded))
        command = sim.parser.create_command('get_config')
        response = sim.feed(module.encode_frame(sim.parser, sim.next_sequence, command))
        config = next(item for item in self.decode_frames(sim, response)
                      if item['#name'] == 'config')
        self.assertEqual(config['is_config'], 1)
        self.assertEqual(config['crc'], 12345)
        self.assertGreater(config['move_count'], 0)

    def test_bad_crc_returns_nak_without_advancing_sequence(self):
        module = load_protocol()
        sim = module.McuProtocol(self.dictionary_path('main'))
        command = sim.parser.create_command('get_clock')
        packet = bytearray(module.encode_frame(sim.parser, 0x10, command))
        packet[-2] ^= 1
        response = sim.feed(bytes(packet))
        self.assertEqual(response, module.encode_frame(sim.parser, 0x10, []))
        self.assertEqual(sim.next_sequence, 0x10)

    def test_two_commands_in_one_frame_are_dispatched(self):
        module = load_protocol()
        sim = module.McuProtocol(self.dictionary_path('main'))
        first = sim.parser.create_command('allocate_oids count=2')
        second = sim.parser.create_command('finalize_config crc=99')
        response = sim.feed(module.encode_frame(sim.parser, 0x10, first + second))
        self.assertTrue(response)
        self.assertTrue(sim.configured)
        self.assertEqual(sim.oid_count, 2)
        self.assertEqual(sim.config_crc, 99)

    def test_adc_telemetry_is_deterministic_and_bounded(self):
        module = load_protocol()
        now = [100.0]
        sim = module.McuProtocol(self.dictionary_path('bed'), clock=lambda: now[0])
        sim.handle_command({'#name': 'config_analog_in', 'oid': 3, 'report_time': 1})
        first = self.decode_frames(sim, sim.telemetry())
        now[0] += 1.0
        second = self.decode_frames(sim, sim.telemetry())
        self.assertEqual(first[0]['value'], 2048)
        self.assertEqual(second[0]['value'], 2048)
        self.assertGreater(second[0]['next_clock'], first[0]['next_clock'])

    def test_unknown_response_command_is_not_silently_accepted(self):
        module = load_protocol()
        sim = module.McuProtocol(self.dictionary_path('main'))
        with self.assertRaises(module.UnsupportedCommand):
            sim.handle_command({'#name': 'tmcuart_read', 'oid': 1})
        self.assertEqual(sim.unsupported, ['tmcuart_read'])


if __name__ == '__main__':
    unittest.main()

import importlib.util
import os
import struct
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'packages/klipper/simulator'))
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
        packages = list((ROOT / 'out').glob('cosmos-klipper_*.deb'))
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

    def test_reset_restarts_sequence_and_emits_starting(self):
        module = load_protocol()
        sim = module.McuProtocol(self.dictionary_path('main'))
        self.send_command(sim, 'allocate_oids count=1')
        self.send_command(sim, 'finalize_config crc=99')
        response = self.send_command(sim, 'reset')
        messages = self.decode_frames(sim, response)
        self.assertEqual(messages[0]['#name'], 'starting')
        self.assertEqual(sim.next_sequence, sim.mp.MESSAGE_DEST)
        self.assertFalse(sim.configured)
        self.assertEqual(sim.adc, {})
        response = self.send_command(sim, 'identify offset=0 count=40')
        messages = self.decode_frames(sim, response)
        self.assertEqual(messages[0]['#name'], 'identify_response')

    def send_command(self, sim, command):
        module = load_protocol()
        payload = sim.parser.create_command(command)
        return sim.feed(module.encode_frame(sim.parser, sim.next_sequence, payload))

    def test_adc_uses_wire_query_scheduling_and_accumulates_samples(self):
        module = load_protocol()
        now = [1.0]
        sim = module.McuProtocol(self.dictionary_path('bed'), clock=lambda: now[0])
        self.send_command(sim, 'config_analog_in oid=3 pin=PA0')
        query_clock = sim.ticks() + 84
        self.send_command(
            sim,
            f'query_analog_in oid=3 clock={query_clock} sample_ticks=1'
            ' sample_count=2 rest_ticks=168 min_value=0 max_value=65535'
            ' range_check_count=0',
        )
        self.assertEqual(sim.telemetry(), b'')
        now[0] += 84 / sim.clock_freq
        first = self.decode_frames(sim, sim.telemetry())
        self.assertEqual(first[0]['#name'], 'analog_in_state')
        self.assertEqual(first[0]['value'], round(4095 * 100000 / 104700 * 2))
        self.assertEqual(first[0]['next_clock'], query_clock + 168)
        self.assertEqual(sim.telemetry(), b'')
        now[0] += 168 / sim.clock_freq
        second = self.decode_frames(sim, sim.telemetry())
        self.assertEqual(second[0]['next_clock'], query_clock + 336)
        self.assertEqual(second[0]['value'], round(4095 * 100000 / 104700 * 2))

    def test_adc_schedule_survives_clock_wrap(self):
        module = load_protocol()
        frequency = 84000000
        absolute_now = [2**32 - 8]
        sim = module.McuProtocol(
            self.dictionary_path('bed'),
            clock=lambda: absolute_now[0] / frequency,
        )
        current = sim.ticks()
        query_clock = (current + 4) & 0xFFFFFFFF
        self.send_command(sim, 'config_analog_in oid=3 pin=PA0')
        self.send_command(
            sim,
            f'query_analog_in oid=3 clock={query_clock} sample_ticks=1'
            ' sample_count=1 rest_ticks=8 min_value=0 max_value=65535'
            ' range_check_count=0',
        )
        self.assertEqual(sim.telemetry(), b'')
        absolute_now[0] += 8
        first = self.decode_frames(sim, sim.telemetry())
        self.assertEqual(first[0]['next_clock'], (query_clock + 8) & 0xFFFFFFFF)
        absolute_now[0] += 3
        self.assertEqual(sim.telemetry(), b'')
        absolute_now[0] += 1
        second = self.decode_frames(sim, sim.telemetry())
        self.assertEqual(second[0]['next_clock'], (query_clock + 16) & 0xFFFFFFFF)

    def test_factory_calibration_reads_use_real_wire_responses(self):
        module = load_protocol()
        for board, addresses in (
            ('bed', (0x1FFF7A2C, 0x1FFF7A2E)),
            ('main', (0x1FF1E820, 0x1FF1E840)),
        ):
            with self.subTest(board=board):
                sim = module.McuProtocol(self.dictionary_path(board))
                values = []
                for address in addresses:
                    response = self.send_command(
                        sim, f'debug_read order=1 addr={address}')
                    message = self.decode_frames(sim, response)[0]
                    self.assertEqual(message['#name'], 'debug_result')
                    self.assertGreater(message['val'], 0)
                    self.assertLess(message['val'], 4096)
                    values.append(message['val'])
                self.assertGreater(values[1], values[0])

    def test_unknown_calibration_memory_is_not_silently_zero_filled(self):
        module = load_protocol()
        sim = module.McuProtocol(self.dictionary_path('bed'))
        with self.assertRaises(module.UnsupportedCommand):
            self.send_command(sim, 'debug_read order=1 addr=0')

    def test_normal_adc_values_and_limits(self):
        module = load_protocol()
        for board in ('main', 'bed', 'hotend'):
            sim = module.McuProtocol(self.dictionary_path(board))
            for oid, pin in enumerate(('PA0', 'ADC_TEMPERATURE')):
                self.send_command(sim, f'config_analog_in oid={oid} pin={pin}')
                for count in (1, 2, 8):
                    self.send_command(sim,
                        f'query_analog_in oid={oid} clock={sim.ticks()}'
                        f' sample_ticks=1 sample_count={count} rest_ticks=100'
                        ' min_value=0 max_value=65535 range_check_count=0')
                    raw = sim.adc[oid]['value'] / count
                    if pin == 'PA0':
                        fraction = raw / sim.adc_max
                        resistance = 4700 * fraction / (1 - fraction)
                        self.assertAlmostEqual(resistance, 100000, delta=300)
                    else:
                        high_temp = 130 if board == 'main' else 110
                        temperature = 30 + (raw - 1000) * (high_temp - 30) / 300
                        self.assertAlmostEqual(temperature, 35, delta=.2)
            with self.assertRaises(module.UnsupportedCommand):
                self.send_command(sim, 'query_analog_in oid=0 clock=0'
                    ' sample_ticks=1 sample_count=255 rest_ticks=100'
                    ' min_value=0 max_value=65535 range_check_count=0')
            with self.assertRaises(module.UnsupportedCommand):
                self.send_command(sim, 'query_analog_in oid=0 clock=0'
                    ' sample_ticks=1 sample_count=8 rest_ticks=100'
                    ' min_value=0 max_value=10 range_check_count=0')

    def test_idle_stepper_endstop_and_fan_queries(self):
        module = load_protocol()
        sim = module.McuProtocol(self.dictionary_path('main'), clock=lambda: 1)
        sim.handle_command({'#name': 'config_stepper', 'oid': 1})
        response = self.send_command(sim, 'stepper_get_position oid=1')
        self.assertEqual(self.decode_frames(sim, response)[0]['pos'], 0)
        for oid, pin, raw in ((2, 'PE14', 0), (3, 'PE15', 0), (4, 'PE2', 1)):
            self.send_command(sim, f'config_endstop oid={oid} pin={pin} pull_up=0')
            response = self.send_command(sim, f'endstop_query_state oid={oid}')
            state = self.decode_frames(sim, response)[0]
            self.assertEqual((state['homing'], state['pin_value']), (0, raw))
        self.send_command(sim, 'config_counter oid=5 pin=PA1 pull_up=0')
        self.send_command(sim, f'query_counter oid=5 clock={sim.ticks()}'
                          ' poll_ticks=100 sample_ticks=1000')
        state = self.decode_frames(sim, sim.telemetry())[0]
        self.assertEqual((state['#name'], state['count']), ('counter_state', 0))

    def test_idle_buttons_report_filament_present_and_canvas_absent(self):
        module = load_protocol()
        for board, pin, raw in (('main', 'PC0', 1), ('hotend', 'PB12', 0)):
            sim = module.McuProtocol(self.dictionary_path(board), clock=lambda: 1)
            self.send_command(sim, 'config_buttons oid=1 button_count=1')
            self.send_command(sim, f'buttons_add oid=1 pos=0 pin={pin} pull_up=1')
            self.send_command(sim, f'buttons_query oid=1 clock={sim.ticks()}'
                              ' rest_ticks=100 retransmit_count=50 invert=0')
            state = self.decode_frames(sim, sim.telemetry())[0]
            self.assertEqual((state['#name'], state['state']),
                             ('buttons_state', bytes([raw])))
            self.send_command(sim, 'buttons_ack oid=1 count=1')
            self.assertEqual(sim.telemetry(), b'')

    def test_uart_wire_empty_write_reply_readback_and_reset(self):
        from test_mcu_tmc import request, decode
        sim = load_protocol().McuProtocol(self.dictionary_path('main'))
        write = request(0, 0x40, 130).hex()
        response = self.send_command(sim, f'tmcuart_send oid=1 write={write} read=0')
        message = self.decode_frames(sim, response)[0]
        self.assertEqual((message['#name'], message['read']), ('tmcuart_response', b''))
        query = request(0, 2).hex()
        response = self.send_command(sim, f'tmcuart_send oid=1 write={query} read=10')
        self.assertEqual(decode(self.decode_frames(sim, response)[0]['read'], 2), 1)
        self.send_command(sim, 'reset')
        response = self.send_command(sim, f'tmcuart_send oid=1 write={query} read=10')
        self.assertEqual(decode(self.decode_frames(sim, response)[0]['read'], 2), 0)

    def test_loadcell_wire_enum_pins_bulk_data_and_reset(self):
        now = [1.0]
        sim = load_protocol().McuProtocol(self.dictionary_path('bed'), clock=lambda: now[0])
        self.send_command(sim, 'config_hx711s oid=3 sensor_count=4 gain_channel=1')
        for index in range(4):
            self.send_command(sim,
                f'add_hx711s oid=3 index={index} dout_pin=PB14 sclk_pin=PB13')
        self.send_command(sim, f'query_hx711s oid=3 rest_ticks={sim.clock_freq // 800}')
        now[0] += 4 / 80
        messages = self.decode_frames(sim, sim.telemetry())
        block = next(m for m in messages if m['#name'] == 'sensor_bulk_data')
        self.assertEqual(struct.unpack('<12i', block['data']), (71000,) * 12)
        response = self.send_command(sim, 'query_hx711s_status oid=3')
        status = self.decode_frames(sim, response)[-1]
        self.assertEqual(status['#name'], 'sensor_bulk_status')
        self.assertEqual(status['next_sequence'], 1)
        self.assertEqual(status['possible_overflows'], 0)
        self.send_command(sim, 'reset')
        self.assertEqual(sim.loadcells.sensors, {})
        self.assertEqual(sim.telemetry(), b'')

    def test_lis2dw_identity_and_register_readback(self):
        sim = load_protocol().McuProtocol(self.dictionary_path('hotend'))
        sim.handle_command({'#name': 'config_spi', 'oid': 1})
        response = self.send_command(sim, 'spi_transfer oid=1 data=8f00')
        self.assertEqual(self.decode_frames(sim, response)[0]['response'], b'\0\x44')
        self.send_command(sim, 'spi_send oid=1 data=2094')
        response = self.send_command(sim, 'spi_transfer oid=1 data=a000')
        self.assertEqual(self.decode_frames(sim, response)[0]['response'], b'\0\x94')

    def test_unconfigured_objects_are_rejected(self):
        module = load_protocol()
        sim = module.McuProtocol(self.dictionary_path('main'))
        for name in ('stepper_get_position', 'endstop_query_state', 'buttons_add',
                     'buttons_query', 'buttons_ack', 'query_counter', 'spi_send',
                     'spi_transfer', 'query_analog_in'):
            with self.subTest(name=name), self.assertRaisesRegex(
                    module.UnsupportedCommand, 'unknown oid 255'):
                sim.handle_command({'#name': name, 'oid': 255, 'data': b'\x8f\0'})

    def test_unknown_response_command_is_not_silently_accepted(self):
        module = load_protocol()
        sim = module.McuProtocol(self.dictionary_path('main'))
        with self.assertRaises(module.UnsupportedCommand):
            sim.handle_command({'#name': 'tmcuart_read', 'oid': 1})
        self.assertEqual(sim.unsupported, ['tmcuart_read'])


if __name__ == '__main__':
    unittest.main()

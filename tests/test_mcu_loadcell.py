import importlib.util
import json
import os
from pathlib import Path
import struct
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    'sim_loadcell', ROOT / 'packages/klipper/simulator/loadcell.py')
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
LoadCells = MODULE.LoadCells


class LoadCellTests(unittest.TestCase):
    def setUp(self):
        self.model = LoadCells(84000000)
        self.period = 1050000  # 80 samples/second; rest_ticks polls at 800 Hz.
        self.send('config_hx711s', sensor_count=4, gain_channel=1)
        for index, pins in enumerate(((30, 29), (40, 39), (31, 38), (8, 41))):
            self.send('add_hx711s', index=index, dout_pin=pins[0], sclk_pin=pins[1])

    def send(self, name, now=0, oid=3, **params):
        return self.model.command(dict(params, **{'#name': name, 'oid': oid}), now)

    def status(self, now=0):
        return self.send('query_hx711s_status', now=now)[-1][1]

    def start(self, now=0):
        return self.send('query_hx711s', now=now, rest_ticks=self.period // 10)

    def test_exact_payload_cadence_and_partial_status(self):
        self.assertEqual(self.model.telemetry(100), [])
        self.start()
        self.assertEqual(self.model.telemetry(self.period - 1), [])
        status = self.status(self.period)
        self.assertEqual(status, dict(
            oid=3, clock=self.period, query_ticks=0, next_sequence=0,
            buffered=16, possible_overflows=0))
        self.assertEqual(self.status(2 * self.period)['buffered'], 32)
        rows = self.model.telemetry(3 * self.period)
        self.assertEqual(rows, [('sensor_bulk_data', dict(
            oid=3, sequence=0, data=struct.pack('<12i', *([71000] * 12))))])
        self.assertEqual(len(rows[0][1]['data']), 48)
        self.assertEqual(struct.unpack('<12i', rows[0][1]['data']), (71000,) * 12)
        self.assertEqual(self.status(3 * self.period)['buffered'], 0)
        self.assertEqual(self.status(3 * self.period)['next_sequence'], 1)
        self.assertEqual(self.model.telemetry(3 * self.period), [])
        rows = self.model.telemetry(9 * self.period)
        self.assertEqual([row[1]['sequence'] for row in rows], [1, 2])

    def test_stop_restart_reset(self):
        self.start()
        self.model.telemetry(4 * self.period)
        before = self.status(4 * self.period)
        self.send('query_hx711s', now=4 * self.period, rest_ticks=0)
        self.assertEqual(self.model.telemetry(20 * self.period), [])
        self.assertEqual(self.status(20 * self.period)['buffered'], before['buffered'])
        self.assertEqual(self.status(20 * self.period)['next_sequence'], 1)
        self.start(now=20 * self.period)
        self.assertEqual(self.status(20 * self.period)['buffered'], 0)
        self.assertEqual(self.status(20 * self.period)['next_sequence'], 0)
        self.model.reset()
        self.assertEqual(self.model.telemetry(40 * self.period), [])
        self.assertEqual((self.model.sensors, self.model.probes, self.model.filters),
                         ({}, {}, {}))
        with self.assertRaises(ValueError):
            self.status()
        self.send('config_hx711s', sensor_count=4, gain_channel=1)

    def test_clock_and_sequence_wrap(self):
        start = 0xFFFFFFFF - self.period
        self.start(now=start)
        self.assertEqual(self.model.telemetry((start + self.period - 1) & 0xFFFFFFFF), [])
        self.assertEqual(self.status(0xFFFFFFFF)['buffered'], 16)
        self.model.sensors[3]['sequence'] = 0xFFFF
        rows = self.model.telemetry((start + 6 * self.period) & 0xFFFFFFFF)
        self.assertEqual([row[1]['sequence'] for row in rows], [65535, 0])
        status = self.status((start + 6 * self.period) & 0xFFFFFFFF)
        self.assertEqual(status['next_sequence'], 1)
        self.assertEqual(status['buffered'], 0)
        self.assertEqual(status['clock'], (start + 6 * self.period) & 0xFFFFFFFF)

    def test_sos_configuration_and_probe_associations_only(self):
        self.send('config_sos_filter', oid=4, max_sections=1)
        self.send('config_load_cell_probe', oid=5, sos_filter_oid=4)
        self.send('hx711s_attach_load_cell_probe', load_cell_probe_oid=5)
        self.send('sos_filter_set_section', oid=4, section_idx=0,
                  sos0=536870912, sos1=-123, sos2=0, sos3=-456, sos4=0)
        self.send('sos_filter_set_state', oid=4, section_idx=0, state0=-1, state1=2)
        self.send('sos_filter_set_active', oid=4, n_sections=1, coeff_int_bits=2)
        self.send('load_cell_probe_set_range', oid=5, safety_counts_min=-1000,
                  safety_counts_max=1000000, tare_counts=284000,
                  trigger_grams=50, grams_per_count=-624)
        self.assertTrue(self.model.filters[4]['active'])
        self.assertEqual(self.model.filters[4]['states'][0], (-1, 2))
        self.assertEqual(self.model.probes[5]['sos_filter_oid'], 4)
        self.assertEqual(self.model.sensors[3]['probe_oid'], 5)
        self.assertEqual(len(self.model.sensors[3]['channels']), 4)
        self.assertEqual(self.send('load_cell_probe_query_state', oid=5), [
            ('load_cell_probe_state', dict(oid=5, is_homing_trigger=0, trigger_ticks=0))])
        self.assertNotIn('load_cell_probe_home', LoadCells.COMMANDS)
        with self.assertRaises(ValueError):
            self.send('load_cell_probe_home', oid=5)

    def test_invalid_parameters(self):
        self.send('add_hx711s', index=0, dout_pin='PB14', sclk_pin='PB13')
        self.assertEqual(self.model.sensors[3]['channels'][0], ('PB14', 'PB13'))
        with self.assertRaises(ValueError):
            self.send('query_hx711s', rest_ticks=1)
        cases = [
            ('config_hx711s', dict(oid=8, sensor_count=0, gain_channel=1)),
            ('config_hx711s', dict(oid=8, sensor_count=5, gain_channel=1)),
            ('config_hx711s', dict(oid=8, sensor_count=4, gain_channel=0)),
            ('config_hx711s', dict(sensor_count=4, gain_channel=1)),
            ('add_hx711s', dict(index=-1, dout_pin=0, sclk_pin=1)),
            ('add_hx711s', dict(index=4, dout_pin=0, sclk_pin=1)),
            ('query_hx711s', dict(rest_ticks=-1)),
            ('query_hx711s_status', dict(oid=9)),
            ('hx711s_attach_load_cell_probe', dict(load_cell_probe_oid=9)),
            ('config_load_cell_probe', dict(oid=5, sos_filter_oid=9)),
        ]
        for name, params in cases:
            with self.subTest(name=name, params=params), self.assertRaises(ValueError):
                self.send(name, **params)
        self.send('config_sos_filter', oid=4, max_sections=0)
        with self.assertRaises(ValueError):
            self.send('sos_filter_set_state', oid=4, section_idx=0, state0=0, state1=0)
        with self.assertRaises(ValueError):
            self.send('sos_filter_set_active', oid=4, n_sections=0, coeff_int_bits=31)
        with self.assertRaises(ValueError):
            self.send('query_hx711s', oid=-1, rest_ticks=1)
        self.send('config_hx711s', oid=8, sensor_count=1, gain_channel=1)
        with self.assertRaises(ValueError):
            self.send('query_hx711s', oid=8, rest_ticks=1)

    def test_actual_dictionary_response_contract(self):
        directory = os.environ.get('KALICO_SIM_DICT_DIR')
        if not directory:
            self.skipTest('set KALICO_SIM_DICT_DIR to real firmware dictionaries')
        path = Path(directory) / 'bed.dict'
        self.assertTrue(path.is_file(), path)
        dictionary = json.loads(path.read_text())
        commands = {fmt.split()[0] for fmt in dictionary['commands']}
        self.assertTrue(LoadCells.COMMANDS <= commands)
        responses = {fmt.split()[0]: {item.split('=')[0] for item in fmt.split()[1:]}
                     for fmt in dictionary['responses']}
        self.start()
        rows = self.send('query_hx711s_status', now=3 * self.period)
        self.assertEqual(len(rows), 2)
        for name, kwargs in rows:
            self.assertEqual(set(kwargs), responses[name])
        self.assertEqual(dictionary['config']['CLOCK_FREQ'], self.model.clock_freq)


if __name__ == '__main__':
    unittest.main()

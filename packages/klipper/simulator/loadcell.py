"""Idle HX711S bulk data; no force, filter, or homing physics are simulated."""

import struct


class LoadCells:
    COMMANDS = {
        'config_hx711s', 'add_hx711s', 'hx711s_attach_load_cell_probe',
        'query_hx711s', 'query_hx711s_status', 'config_sos_filter',
        'sos_filter_set_section', 'sos_filter_set_state', 'sos_filter_set_active',
        'config_load_cell_probe', 'load_cell_probe_set_range',
        'load_cell_probe_query_state',
    }

    def __init__(self, clock_freq: int):
        if type(clock_freq) is not int or clock_freq < 80:
            raise ValueError('invalid load-cell clock frequency')
        self.clock_freq = clock_freq
        self.reset()

    def reset(self) -> None:
        self.sensors = {}
        self.filters = {}
        self.probes = {}

    @staticmethod
    def _int(params, key, low=0, high=0xFFFFFFFF):
        value = params[key]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f'invalid {key}: {value!r}')
        return value

    def _lookup(self, objects, oid):
        if oid not in objects:
            raise ValueError(f'unknown load-cell object {oid}')
        return objects[oid]

    def command(self, params: dict, now: int) -> list:
        name = params['#name']
        if name not in self.COMMANDS:
            raise ValueError(f'unsupported load-cell command: {name}')
        oid = self._int(params, 'oid', 0, 255)
        if name.startswith('config_'):
            if oid in self.sensors or oid in self.filters or oid in self.probes:
                raise ValueError(f'duplicate load-cell object {oid}')
            if name == 'config_hx711s':
                count = self._int(params, 'sensor_count', 1, 4)
                gain = self._int(params, 'gain_channel', 1, 4)
                sample = struct.pack('<' + 'i' * count, *([71000] * count))
                self.sensors[oid] = dict(
                    sensor_count=count, gain_channel=gain, channels={},
                    probe_oid=None, sample=sample, samples_per_block=51 // len(sample),
                    sequence=0, buffered=0, period=0, next=None)
            elif name == 'config_sos_filter':
                maximum = self._int(params, 'max_sections', 0, 255)
                self.filters[oid] = dict(max_sections=maximum, sections={},
                                         states={}, n_sections=0, active=False)
            else:
                filter_oid = self._int(params, 'sos_filter_oid', 0, 255)
                self._lookup(self.filters, filter_oid)
                self.probes[oid] = dict(sos_filter_oid=filter_oid)
            return []
        if name.startswith('sos_filter_'):
            state = self._lookup(self.filters, oid)
            if name == 'sos_filter_set_active':
                count = self._int(params, 'n_sections', 0, state['max_sections'])
                bits = self._int(params, 'coeff_int_bits', 1, 30)
                state.update(n_sections=count, coeff_int_bits=bits, active=True)
            else:
                index = self._int(params, 'section_idx', 0, state['max_sections'] - 1)
                fields = ('sos0', 'sos1', 'sos2', 'sos3', 'sos4') if (
                    name == 'sos_filter_set_section') else ('state0', 'state1')
                values = tuple(self._int(params, key, -(1 << 31), (1 << 31) - 1)
                               for key in fields)
                target = 'sections' if name == 'sos_filter_set_section' else 'states'
                state[target][index] = values
                state['active'] = False
            return []
        if name.startswith('load_cell_probe_'):
            state = self._lookup(self.probes, oid)
            if name == 'load_cell_probe_query_state':
                return [('load_cell_probe_state', dict(
                    oid=oid, is_homing_trigger=0, trigger_ticks=0))]
            fields = ('safety_counts_min', 'safety_counts_max', 'tare_counts',
                      'grams_per_count')
            values = {key: self._int(params, key, -(1 << 31), (1 << 31) - 1)
                      for key in fields}
            values['trigger_grams'] = self._int(params, 'trigger_grams')
            if values['safety_counts_min'] > values['safety_counts_max']:
                raise ValueError('inverted load-cell safety range')
            state.update(values)
            return []
        state = self._lookup(self.sensors, oid)
        if name == 'add_hx711s':
            index = self._int(params, 'index', 0, state['sensor_count'] - 1)
            pins = tuple(params[key] for key in ('dout_pin', 'sclk_pin'))
            if any(not ((type(pin) is int and pin >= 0) or
                        (isinstance(pin, str) and pin)) for pin in pins):
                raise ValueError('invalid HX711S pin')
            state['channels'][index] = pins
        elif name == 'hx711s_attach_load_cell_probe':
            probe_oid = self._int(params, 'load_cell_probe_oid', 0, 255)
            self._lookup(self.probes, probe_oid)
            state['probe_oid'] = probe_oid
        elif name == 'query_hx711s':
            rest = self._int(params, 'rest_ticks', 0, (0x7FFFFFFF // 10))
            if rest:
                if rest * 10 < self.clock_freq // 80:
                    raise ValueError('HX711S sampling rate exceeds 80 SPS')
                if len(state['channels']) != state['sensor_count']:
                    raise ValueError('HX711S channels are not configured')
                # The host polls ten times per conversion (80 SPS in production).
                period = rest * 10
                state.update(period=period, next=(now + period) & 0xFFFFFFFF,
                             sequence=0, buffered=0)
            else:
                output = self.telemetry(now)
                state['next'] = None
                state['period'] = 0
                return output
        elif name == 'query_hx711s_status':
            output = self.telemetry(now)
            output.append(('sensor_bulk_status', dict(
                oid=oid, clock=now & 0xFFFFFFFF, query_ticks=0,
                next_sequence=state['sequence'],
                buffered=state['buffered'] * len(state['sample']),
                possible_overflows=0)))
            return output
        return []

    def telemetry(self, now: int) -> list:
        output = []
        for oid, state in self.sensors.items():
            target = state['next']
            if target is None:
                continue
            elapsed = (now - target) & 0xFFFFFFFF
            if elapsed >= 0x80000000:
                continue
            count = elapsed // state['period'] + 1
            state['next'] = (target + count * state['period']) & 0xFFFFFFFF
            blocks, state['buffered'] = divmod(
                state['buffered'] + count, state['samples_per_block'])
            data = state['sample'] * state['samples_per_block']
            for _ in range(blocks):
                output.append(('sensor_bulk_data', dict(
                    oid=oid, sequence=state['sequence'], data=data)))
                state['sequence'] = (state['sequence'] + 1) & 0xFFFF
        return output

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import time
import zlib

from loadcell import LoadCells
from tmc import TmcUart


class UnsupportedCommand(RuntimeError):
    pass


def encode_frame(parser, sequence, payload):
    block = parser.encode_msgblock(sequence, payload)
    return bytes(block[:-2] + block[-2] + block[-1:])


def clock_due(now, target):
    return ((now - target) & 0xFFFFFFFF) < 0x80000000


def load_msgproto():
    path = Path(os.environ.get(
        'KALICO_MSGPROTO', '/usr/share/klipper/klippy/msgproto.py'))
    spec = importlib.util.spec_from_file_location('kalico_msgproto', path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f'Cannot load Kalico msgproto from {path}')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class McuProtocol:
    def __init__(self, dictionary_path, clock=time.monotonic):
        self.dictionary_path = Path(dictionary_path)
        self.raw_dictionary = self.dictionary_path.read_bytes()
        self.identify_data = zlib.compress(self.raw_dictionary, 9)
        self.mp = load_msgproto()
        self.parser = self.mp.MessageParser()
        self.parser.process_identify(self.raw_dictionary, decompress=False)
        self.clock_freq = self.parser.get_constant_int('CLOCK_FREQ')
        self.clock = clock
        self.next_sequence = self.mp.MESSAGE_DEST
        self.rx = bytearray()
        self.configured = False
        self.config_crc = 0
        self.move_count = 0
        self.oid_count = 0
        self.shutdown = False
        self.adc = {}
        self.unsupported = []
        self.mcu = self.parser.get_constant('MCU')
        self.adc_max = self.parser.get_constant_int('ADC_MAX')
        self.pin_names = {value: name for name, value in
                          self.parser.get_enumerations()['pin'].items()}
        # Synthetic factory calibration: 30C and 110C (F401) / 130C (H723).
        addresses = {
            'stm32f401xc': (0x1FFF7A2C, 0x1FFF7A2E),
            'stm32h723xx': (0x1FF1E820, 0x1FF1E840),
        }.get(self.mcu, ())
        self.calibration = dict(zip(addresses, (1000, 1300)))
        self.steppers = {}
        self.endstops = {}
        self.buttons = {}
        self.counters = {}
        self.spi = {}
        self.outputs = {}
        self.tmc = TmcUart()
        self.loadcells = LoadCells(self.clock_freq)

    def adc_fraction(self, pin):
        if self.pin_names.get(pin, pin) == 'ADC_TEMPERATURE':
            # Match temperature_mcu.py's calibration curves at an idle 35C.
            high_temperature = 130 if self.mcu == 'stm32h723xx' else 110
            return (1000 + 300 * 5 / (high_temperature - 30)) / self.adc_max
        # 100k NTC at 25C, with the production 4.7k pull-up.
        return 100000 / 104700

    def idle_pin(self, pin, pull_up=0):
        name = self.pin_names.get(pin, pin)
        if name == 'PB12':
            return 0  # Canvas-detection input: no physical Canvas attached.
        if name in ('PC0', 'PE2'):
            return 1  # Filament present / normally-open inverted Z endstop.
        return int(bool(pull_up))

    def ticks(self):
        return int(self.clock() * self.clock_freq) & 0xFFFFFFFF

    def frame(self, payload):
        return encode_frame(self.parser, self.next_sequence, payload)

    def response(self, name, **params):
        fmt = self.parser.messages_by_name.get(name)
        if fmt is None:
            raise UnsupportedCommand(f'missing response format: {name}')
        return self.frame(fmt.encode_by_name(**params))

    def ack(self):
        return self.frame([])

    def commands(self, packet):
        end = len(packet) - self.mp.MESSAGE_TRAILER_SIZE
        pos = self.mp.MESSAGE_HEADER_SIZE
        while pos < end:
            start = pos
            msgid, pos = self.parser.msgid_parser.parse(packet, pos)
            fmt = self.parser.messages_by_id.get(msgid)
            if fmt is None or fmt.name == '#unknown':
                raise UnsupportedCommand(f'unknown message id {msgid}')
            params, pos = fmt.parse(packet, start)
            params['#name'] = fmt.name
            yield params

    def lookup_object(self, objects, params):
        oid = params['oid']
        if oid not in objects:
            raise UnsupportedCommand(f"{params['#name']} for unknown oid {oid}")
        return objects[oid]

    def handle_command(self, params):
        name = params['#name']
        if name == 'identify':
            offset = params['offset']
            count = params['count']
            data = self.identify_data[offset:offset + count]
            return [self.response('identify_response', offset=offset, data=data)]
        if name in self.loadcells.COMMANDS:
            try:
                replies = self.loadcells.command(params, self.ticks())
            except (ValueError, KeyError) as error:
                raise UnsupportedCommand(f'{name}: {error}') from error
            return [self.response(reply, **values) for reply, values in replies]
        if name == 'tmcuart_send':
            data = self.tmc.exchange(params['oid'], params['write'], params['read'])
            return [self.response('tmcuart_response', oid=params['oid'], read=data)]
        if name == 'debug_read':
            order = params['order']
            if order in (0, 1, 2):
                memory = {address + i: byte
                          for address, value in self.calibration.items()
                          for i, byte in enumerate(value.to_bytes(2, 'little'))}
                addresses = range(params['addr'], params['addr'] + (1 << order))
                if all(address in memory for address in addresses):
                    value = int.from_bytes(bytes(memory[a] for a in addresses),
                                           'little')
                    return [self.response('debug_result', val=value)]
        if name == 'get_clock':
            return [self.response('clock', clock=self.ticks())]
        if name == 'get_uptime':
            return [self.response('uptime', high=0, clock=self.ticks())]
        if name == 'get_config':
            return [self.response(
                'config', is_config=int(self.configured),
                crc=self.config_crc, is_shutdown=int(self.shutdown),
                move_count=self.move_count)]
        if name == 'allocate_oids':
            self.oid_count = params['count']
            return []
        if name == 'finalize_config':
            self.config_crc = params['crc']
            self.configured = True
            self.move_count = 1024
            return []
        if name in ('reset', 'config_reset'):
            self.configured = False
            self.config_crc = 0
            self.move_count = 0
            self.oid_count = 0
            self.shutdown = False
            for state in (self.adc, self.steppers, self.endstops, self.buttons,
                          self.counters, self.spi, self.outputs):
                state.clear()
            self.tmc = TmcUart()
            self.loadcells.reset()
            if name == 'reset':
                self.next_sequence = self.mp.MESSAGE_DEST
                self.rx.clear()
                return [self.response('starting')]
            return []
        if name == 'clear_shutdown':
            self.shutdown = False
            return []
        if name == 'emergency_stop':
            self.shutdown = True
            return []
        if name == 'config_analog_in':
            self.adc[params['oid']] = {
                'oid': params['oid'],
                'pin': params['pin'],
                'period': 0,
                'next': None,
                'sample_count': 0,
                'value': 0,
            }
            return []
        if name == 'query_analog_in':
            state = self.lookup_object(self.adc, params)
            count = params['sample_count']
            value = round(self.adc_fraction(state['pin']) * self.adc_max * count)
            if count and not (params['min_value'] <= value <=
                              min(params['max_value'], 65535)):
                raise UnsupportedCommand('ambient ADC outside query limits')
            state.update({
                'period': params['rest_ticks'] & 0xFFFFFFFF,
                'next': params['clock'] & 0xFFFFFFFF if count else None,
                'sample_count': count,
                'value': value,
            })
            return []
        if name == 'config_stepper':
            self.steppers[params['oid']] = 0
            return []
        if name == 'stepper_get_position':
            return [self.response('stepper_position', oid=params['oid'],
                                  pos=self.lookup_object(self.steppers, params))]
        if name == 'reset_step_clock':
            return []
        if name == 'config_endstop':
            self.endstops[params['oid']] = self.idle_pin(params['pin'])
            return []
        if name == 'endstop_query_state':
            return [self.response('endstop_state', oid=params['oid'], homing=0,
                                  next_clock=0,
                                  pin_value=self.lookup_object(self.endstops, params))]
        if name == 'endstop_home' and not params['sample_count']:
            return []
        if name == 'trsync_start' and not params['report_ticks']:
            return []
        if name == 'config_buttons':
            self.buttons[params['oid']] = {
                'pins': {}, 'next': None, 'pending': b'', 'ack_count': 0,
            }
            return []
        if name == 'buttons_add':
            state = self.lookup_object(self.buttons, params)
            state['pins'][params['pos']] = self.idle_pin(
                params['pin'], params['pull_up'])
            return []
        if name == 'buttons_query':
            state = self.lookup_object(self.buttons, params)
            raw = sum(value << pos for pos, value in state['pins'].items())
            state.update(next=params['clock'] if params['rest_ticks'] else None,
                         pending=bytes([raw]), ack_count=0,
                         period=params['rest_ticks'])
            return []
        if name == 'buttons_ack':
            state = self.lookup_object(self.buttons, params)
            state['pending'] = state['pending'][params['count']:]
            state['ack_count'] = (state['ack_count'] + params['count']) & 0xFF
            return []
        if name == 'config_counter':
            self.counters[params['oid']] = {'next': None, 'period': 0}
            return []
        if name == 'query_counter':
            self.lookup_object(self.counters, params).update(
                next=params['clock'] if params['sample_ticks'] else None,
                period=params['sample_ticks'])
            return []
        if name == 'config_spi':
            self.spi[params['oid']] = {0x0F: 0x44}  # LIS2DW WHO_AM_I.
            return []
        if name in ('spi_send', 'spi_transfer'):
            data = params['data']
            registers = self.lookup_object(self.spi, params)
            if not data:
                raise UnsupportedCommand('empty SPI transaction')
            address = data[0] & 0x7F
            if not data[0] & 0x80:
                registers.update((address + i, value)
                                 for i, value in enumerate(data[1:]))
            if name == 'spi_transfer':
                response = bytes([0] + [registers.get(address + i, 0)
                                        for i in range(len(data) - 1)])
                return [self.response('spi_transfer_response',
                                      oid=params['oid'], response=response)]
            return []
        if name in ('spi_set_bus', 'spi_set_software_bus',
                    'set_digital_out', 'update_digital_out', 'queue_digital_out',
                    'set_pwm_out', 'queue_pwm_out', 'set_digital_out_pwm_cycle',
                    'set_next_step_dir'):
            self.outputs[(name, params.get('oid', params.get('pin')))] = params
            return []
        if name == 'query_lis2dw' and not params['rest_ticks']:
            return []
        # Configuration acceptance is not a peripheral simulation claim.
        if name.startswith('config_'):
            return []
        self.unsupported.append(name)
        raise UnsupportedCommand(name)

    def handle_packet(self, packet):
        sequence = packet[self.mp.MESSAGE_POS_SEQ]
        if sequence != self.next_sequence:
            return self.ack()
        self.next_sequence = (
            ((sequence + 1) & self.mp.MESSAGE_SEQ_MASK)
            | self.mp.MESSAGE_DEST)
        output = []
        for params in self.commands(packet):
            output.extend(self.handle_command(params))
        output.append(self.ack())
        return b''.join(output)

    def feed(self, data):
        self.rx.extend(data)
        output = []
        while True:
            if len(self.rx) < self.mp.MESSAGE_MIN:
                break
            if self.rx[0] == self.mp.MESSAGE_SYNC:
                del self.rx[0]
                continue
            length = self.rx[self.mp.MESSAGE_POS_LEN]
            if length < self.mp.MESSAGE_MIN or length > self.mp.MESSAGE_MAX:
                sync = self.rx.find(bytes([self.mp.MESSAGE_SYNC]), 1)
                if sync < 0:
                    self.rx.clear()
                    break
                del self.rx[:sync]
                continue
            if len(self.rx) < length:
                break
            packet = bytes(self.rx[:length])
            del self.rx[:length]
            crc = self.mp.crc16_ccitt(packet[:-self.mp.MESSAGE_TRAILER_SIZE])
            if (packet[-self.mp.MESSAGE_TRAILER_SYNC] != self.mp.MESSAGE_SYNC
                    or crc != list(packet[
                        -self.mp.MESSAGE_TRAILER_CRC:
                        -self.mp.MESSAGE_TRAILER_SYNC])):
                output.append(self.ack())
                continue
            output.append(self.handle_packet(packet))
        return b''.join(output)

    def telemetry(self):
        now = self.ticks()
        output = []
        for state in self.adc.values():
            next_clock = state['next']
            if (next_clock is None or not state['sample_count']
                    or not clock_due(now, next_clock)):
                continue
            next_clock = (next_clock + state['period']) & 0xFFFFFFFF
            state['next'] = next_clock
            output.append(self.response(
                'analog_in_state', oid=state['oid'],
                next_clock=next_clock, value=state['value']))
        output.extend(self.response(reply, **values)
                      for reply, values in self.loadcells.telemetry(now))
        for oid, state in self.buttons.items():
            if (state['next'] is not None and state['pending']
                    and clock_due(now, state['next'])):
                output.append(self.response('buttons_state', oid=oid,
                                            ack_count=state['ack_count'],
                                            state=state['pending']))
                state['next'] = (now + state['period']) & 0xFFFFFFFF
        for oid, state in self.counters.items():
            if state['next'] is not None and clock_due(now, state['next']):
                state['next'] = (now + state['period']) & 0xFFFFFFFF
                output.append(self.response('counter_state', oid=oid,
                                            next_clock=state['next'],
                                            count=0, count_clock=0))
        return b''.join(output)

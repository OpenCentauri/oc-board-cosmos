from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import time
import zlib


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

    def handle_command(self, params):
        name = params['#name']
        if name == 'identify':
            offset = params['offset']
            count = params['count']
            data = self.identify_data[offset:offset + count]
            return [self.response('identify_response', offset=offset, data=data)]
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
            self.adc.clear()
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
                'period': 0,
                'next': None,
                'sample_count': 0,
                'value': 0,
            }
            return []
        if name == 'query_analog_in':
            state = self.adc.get(params['oid'])
            if state is None:
                raise UnsupportedCommand(
                    f"query_analog_in for unknown oid {params['oid']}")
            count = params['sample_count']
            state.update({
                'period': params['rest_ticks'] & 0xFFFFFFFF,
                'next': params['clock'] & 0xFFFFFFFF if count else None,
                'sample_count': count,
                'value': (2048 * count) & 0xFFFF,
            })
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
        return b''.join(output)

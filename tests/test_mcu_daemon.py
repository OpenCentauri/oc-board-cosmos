import importlib.util
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
DAEMON = ROOT / 'packages/klipper/simulator/daemon.py'
sys.path.insert(0, str(DAEMON.parent))
BOARDS = ('main', 'hotend', 'bed', 'canvas')


def load_protocol():
    path = ROOT / 'packages/klipper/simulator/protocol.py'
    spec = importlib.util.spec_from_file_location('kalico_sim_protocol', path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DaemonTests(unittest.TestCase):
    def setUp(self):
        if 'KALICO_MSGPROTO' not in os.environ:
            candidate = Path.home() / '.cache/oc-board-cosmos/upstream/kalico/klippy/msgproto.py'
            if candidate.exists():
                os.environ['KALICO_MSGPROTO'] = str(candidate)
        self.dict_dir = os.environ.get('KALICO_SIM_DICT_DIR')
        if not self.dict_dir:
            self.skipTest('set KALICO_SIM_DICT_DIR to real built dictionaries')
        assert self.dict_dir is not None
        self.protocol = load_protocol()

    def wait_for_link(self, process, path):
        for _ in range(100):
            if os.path.islink(path):
                return
            if process.poll() is not None:
                self.fail(f'daemon exited: {process.stderr.read()}')
            time.sleep(0.02)
        self.fail(f'no simulator link appeared: {path}')

    def read_messages(self, fd, parser, timeout=3):
        data = bytearray()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            ready, _, _ = select.select([fd], [], [], max(0, deadline - time.monotonic()))
            if not ready:
                break
            data.extend(os.read(fd, 65536))
            messages = []
            while data:
                length = parser.check_packet(data)
                if length <= 0:
                    break
                packet = bytes(data[:length])
                del data[:length]
                if length > 5:
                    messages.append(parser.parse(packet))
            if messages:
                return messages
        self.fail('no complete non-ACK response from daemon')

    def test_stop_interrupts_a_full_serial_write_buffer(self):
        spec = importlib.util.spec_from_file_location('kalico_sim_daemon', DAEMON)
        assert spec is not None and spec.loader is not None
        assert self.dict_dir is not None
        daemon_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(daemon_module)
        daemon = daemon_module.PtyDaemon(
            'bed', Path(self.dict_dir) / 'bed.dict', '/unused-test-link')
        daemon.master = 7
        attempts = []

        def full_buffer(fd, data):
            if attempts:
                raise AssertionError('write loop ignored the stop request')
            attempts.append(fd)
            daemon.stop = True
            raise BlockingIOError()

        with mock.patch.object(daemon_module.os, 'write', side_effect=full_buffer):
            daemon.write_all(b'pending telemetry')
        self.assertEqual(attempts, [7])

    def test_reopen_with_active_adc(self):
        dict_dir = self.dict_dir
        assert dict_dir is not None
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'sim-bed'
            process = subprocess.Popen([
                sys.executable, str(DAEMON), '--board', 'bed',
                '--dictionary', str(Path(dict_dir) / 'bed.dict'),
                '--path', str(path),
            ], env=os.environ.copy(), stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True)
            fd = None
            try:
                self.wait_for_link(process, path)
                local = self.protocol.McuProtocol(Path(dict_dir) / 'bed.dict')
                fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
                assert fd is not None
                command = local.parser.create_command('get_clock')
                os.write(fd, self.protocol.encode_frame(local.parser, 0x10, command))
                messages = self.read_messages(fd, local.parser)
                clock = next(item['clock'] for item in messages
                             if item['#name'] == 'clock')
                payload = local.parser.create_command(
                    'config_analog_in oid=3 pin=PA0')
                payload += local.parser.create_command(
                    f'query_analog_in oid=3 clock={(clock + 1000) & 0xFFFFFFFF}'
                    ' sample_ticks=1 sample_count=1 rest_ticks=8400000'
                    ' min_value=0 max_value=65535 range_check_count=0')
                os.write(fd, self.protocol.encode_frame(local.parser, 0x11, payload))
                for _ in range(4):
                    messages = self.read_messages(fd, local.parser)
                    if any(item['#name'] == 'analog_in_state' for item in messages):
                        break
                else:
                    self.fail('ADC did not produce telemetry')
                command = local.parser.create_command('reset')
                os.write(fd, self.protocol.encode_frame(local.parser, 0x12, command))
                messages = self.read_messages(fd, local.parser)
                self.assertTrue(any(item['#name'] == 'starting' for item in messages))
                os.close(fd)
                fd = None
                fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
                assert fd is not None
                command = local.parser.create_command('identify offset=0 count=40')
                os.write(fd, self.protocol.encode_frame(local.parser, 0x10, command))
                messages = self.read_messages(fd, local.parser)
                self.assertTrue(any(item['#name'] == 'identify_response'
                                    for item in messages))
                self.assertIsNone(process.poll())
            finally:
                if fd is not None:
                    os.close(fd)
                if process.poll() is None:
                    process.send_signal(signal.SIGTERM)
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    self.fail('daemon did not stop on SIGTERM')
                assert process.stdout is not None
                assert process.stderr is not None
                process.stdout.close()
                process.stderr.close()
            self.assertFalse(os.path.lexists(path))

    def test_each_dictionary_runs_a_real_pty_daemon(self):
        for board in BOARDS:
            with self.subTest(board=board), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / f'sim-{board}'
                env = os.environ.copy()
                process = subprocess.Popen([
                    sys.executable, str(DAEMON), '--board', board,
                    '--dictionary', str(Path(self.dict_dir) / f'{board}.dict'),
                    '--path', str(path),
                ], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True)
                fd = None
                try:
                    self.wait_for_link(process, path)
                    local = self.protocol.McuProtocol(
                        Path(self.dict_dir) / f'{board}.dict')
                    command = local.parser.create_command('identify offset=0 count=40')
                    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
                    os.write(fd, self.protocol.encode_frame(local.parser, 0x10, command))
                    ready, _, _ = select.select([fd], [], [], 3)
                    self.assertTrue(ready, 'no identify response from daemon')
                    response = os.read(fd, 65536)
                    self.assertTrue(response)
                    length = local.parser.check_packet(response)
                    self.assertGreater(length, 0)
                    message = local.parser.parse(response[:length])
                    self.assertEqual(message['#name'], 'identify_response')
                    self.assertEqual(message['data'], local.identify_data[:40])
                    command = local.parser.create_command('stepper_get_position oid=255')
                    os.write(fd, self.protocol.encode_frame(local.parser, 0x11, command))
                    time.sleep(.05)
                    self.assertIsNone(process.poll(), 'unknown OID killed the daemon')
                    command = local.parser.create_command('get_clock')
                    os.write(fd, self.protocol.encode_frame(local.parser, 0x12, command))
                    messages = self.read_messages(fd, local.parser)
                    self.assertTrue(any(item['#name'] == 'clock' for item in messages))
                finally:
                    if fd is not None:
                        os.close(fd)
                    if process.poll() is None:
                        process.send_signal(signal.SIGTERM)
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                        self.fail('daemon did not stop on SIGTERM')
                    assert process.stdout is not None
                    assert process.stderr is not None
                    process.stdout.close()
                    process.stderr.close()
                self.assertFalse(os.path.lexists(path))


if __name__ == '__main__':
    unittest.main()

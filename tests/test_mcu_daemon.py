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

ROOT = Path(__file__).resolve().parents[1]
DAEMON = ROOT / 'packages/klipper/simulator/daemon.py'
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

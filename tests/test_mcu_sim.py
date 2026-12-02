import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'packages/klipper/debian/kalico-mcu-sim'
UNIT = ROOT / 'packages/klipper/debian/kalico-mcu-sim.service'
TEMPLATE_UNIT = ROOT / 'packages/klipper/debian/kalico-mcu-sim@.service'
RULES = ROOT / 'packages/klipper/debian/rules'
EXAMPLE = ROOT / 'packages/klipper/debian/kalico-mcu-sim.cfg'
ALL_EXAMPLE = ROOT / 'packages/klipper/debian/kalico-mcu-sim-all.cfg'
DEFAULT_SERIAL = '/dev/sim-main'
BOARDS = ('main', 'hotend', 'bed', 'canvas')


class McuSimulatorTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.calls = self.root / 'calls'
        self.binary = self.root / 'fake-mcu'
        self.binary.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$CALL_LOG"\n')
        self.binary.chmod(0o755)
        self.dict_dir = self.root / 'dicts'
        self.dict_dir.mkdir()
        for board in BOARDS:
            (self.dict_dir / f'{board}.dict').write_bytes(b'{}')
        self.lock_dir = self.root / 'locks'
        self.serial = self.root / 'serial/main'

    def tearDown(self):
        self.temporary.cleanup()

    def run_helper(self, action, board='main'):
        env = os.environ.copy()
        env.update({
            'KALICO_MCU_SIM_BOARD': board,
            'KALICO_MCU_SIM_SERIAL': str(self.serial),
            'KALICO_MCU_SIM_BINARY': str(self.binary),
            'KALICO_MCU_SIM_DICT_DIR': str(self.dict_dir),
            'KALICO_MCU_SIM_LOCK_DIR': str(self.lock_dir),
            'CALL_LOG': str(self.calls),
        })
        return subprocess.run(
            ['/bin/sh', str(HELPER), action], env=env,
            text=True, capture_output=True,
        )

    def test_start_uses_requested_path_and_replaces_stale_sim_link(self):
        self.serial.parent.mkdir()
        self.serial.symlink_to('/dev/pts/99')
        result = self.run_helper('start')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls.read_text(),
                         f'--board\nmain\n--dictionary\n{self.dict_dir}/main.dict\n'
                         f'--path\n{self.serial}\n')
        self.assertIn('/etc/klipper/config/printer.cfg', result.stdout)
        self.assertIn('[mcu]', result.stdout)
        self.assertIn(f'serial: {self.serial}', result.stdout)
        self.assertIn('restart_method: command', result.stdout)
        self.assertIn('systemctl restart klipper', result.stdout)
        self.assertFalse(os.path.lexists(self.serial))

    def test_each_board_uses_its_dictionary_and_section(self):
        for board in BOARDS:
            with self.subTest(board=board):
                self.serial = self.root / f'serial/{board}'
                result = self.run_helper('start', board)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f'{self.dict_dir}/{board}.dict', self.calls.read_text())
                section = '[mcu]' if board == 'main' else f'[mcu {board}]'
                self.assertIn(section, result.stdout)

    def test_start_and_stop_refuse_real_serial_links(self):
        self.serial.parent.mkdir()
        self.serial.symlink_to('/dev/ttyUSB0')
        for action in ('start', 'stop'):
            with self.subTest(action=action):
                result = self.run_helper(action)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('Refusing', result.stderr)
                self.assertEqual(os.readlink(self.serial), '/dev/ttyUSB0')

    def test_real_regular_file_is_never_removed(self):
        self.serial.parent.mkdir()
        self.serial.write_text('real device placeholder')
        result = self.run_helper('start')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.serial.read_text(), 'real device placeholder')

    def test_stop_removes_stale_sim_link(self):
        self.serial.parent.mkdir()
        self.serial.symlink_to('/dev/pts/42')
        result = self.run_helper('stop')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(os.path.lexists(self.serial))

    def test_duplicate_board_start_is_rejected(self):
        self.binary.write_text(
            '#!/bin/sh\n'
            'ln -s /dev/pts/42 "$KALICO_MCU_SIM_SERIAL"\n'
            'printf started > "$CALL_LOG"\n'
            'exec sleep 5\n',
        )
        self.binary.chmod(0o755)
        env = os.environ.copy()
        env.update({
            'KALICO_MCU_SIM_SERIAL': str(self.serial),
            'KALICO_MCU_SIM_BINARY': str(self.binary),
            'KALICO_MCU_SIM_DICT_DIR': str(self.dict_dir),
            'KALICO_MCU_SIM_LOCK_DIR': str(self.lock_dir),
            'CALL_LOG': str(self.calls),
        })
        first = subprocess.Popen(['/bin/sh', str(HELPER), 'start'], env=env,
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        try:
            for _ in range(50):
                if self.calls.exists():
                    break
                time.sleep(0.02)
            self.assertEqual(os.readlink(self.serial), '/dev/pts/42')
            second = self.run_helper('start')
            self.assertNotEqual(second.returncode, 0)
            self.assertIn('already running', second.stderr)
            self.assertEqual(os.readlink(self.serial), '/dev/pts/42')
            stopped = self.run_helper('stop')
            self.assertEqual(stopped.returncode, 0, stopped.stderr)
            self.assertEqual(os.readlink(self.serial), '/dev/pts/42')
        finally:
            first.terminate()
            first.wait(timeout=3)
        stopped = self.run_helper('stop')
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.assertFalse(os.path.lexists(self.serial))

    def test_service_is_manual_and_example_configs_use_fixed_names(self):
        for unit in (UNIT.read_text(), TEMPLATE_UNIT.read_text()):
            self.assertNotIn('[Install]', unit)
            self.assertIn('Before=klipper.service', unit)
            self.assertIn('ExecStart=/usr/libexec/kalico-mcu-sim start', unit)
            self.assertIn('ExecStopPost=/usr/libexec/kalico-mcu-sim stop', unit)
        self.assertIn(DEFAULT_SERIAL, UNIT.read_text())
        self.assertIn('Environment=KALICO_MCU_SIM_BOARD=%i', TEMPLATE_UNIT.read_text())
        self.assertIn('/dicts/%i.dict', TEMPLATE_UNIT.read_text())
        rules = RULES.read_text()
        self.assertIn('linuxprocess.config', rules)
        self.assertIn('kalico-mcu-sim@.service', rules)
        self.assertIn('simulator/daemon.py', rules)
        self.assertIn('simulator/protocol.py', rules)
        self.assertIn('simulator/tmc.py', rules)
        self.assertIn('simulator/loadcell.py', rules)
        self.assertIn('--no-enable --no-start', rules)
        self.assertIn(f'serial: {DEFAULT_SERIAL}', EXAMPLE.read_text())
        all_example = ALL_EXAMPLE.read_text()
        for board in BOARDS:
            self.assertIn(f'/dev/sim-{board}', all_example)
        self.assertEqual(all_example.count('restart_method: command'), 4)
        self.assertIn('restart_method: command', EXAMPLE.read_text())
        for example in (EXAMPLE.read_text(), all_example):
            self.assertIn('kinematics: none', example)
            self.assertNotIn('max_z_velocity', example)
            self.assertNotIn('max_z_accel', example)


if __name__ == '__main__':
    unittest.main()

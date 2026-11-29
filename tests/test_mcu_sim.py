import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'packages/klipper/debian/kalico-mcu-sim'
UNIT = ROOT / 'packages/klipper/debian/kalico-mcu-sim.service'
RULES = ROOT / 'packages/klipper/debian/rules'
EXAMPLE = ROOT / 'packages/klipper/debian/kalico-mcu-sim.cfg'
DEFAULT_SERIAL = '/dev/serial/by-path/platform-xhci-hcd.0.auto-usb-0:1.1:1.0-sim'


class McuSimulatorTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.calls = self.root / 'calls'
        self.binary = self.root / 'fake-mcu'
        self.binary.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$CALL_LOG"\n')
        self.binary.chmod(0o755)
        self.serial = self.root / 'serial/main'

    def tearDown(self):
        self.temporary.cleanup()

    def run_helper(self, action):
        env = os.environ.copy()
        env.update({
            'KALICO_MCU_SIM_SERIAL': str(self.serial),
            'KALICO_MCU_SIM_BINARY': str(self.binary),
            'CALL_LOG': str(self.calls),
        })
        return subprocess.run(
            ['/bin/sh', str(HELPER), action], env=env, text=True, capture_output=True,
        )

    def test_start_uses_requested_path_and_replaces_stale_sim_link(self):
        self.serial.parent.mkdir()
        self.serial.symlink_to('/dev/pts/99')
        result = self.run_helper('start')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls.read_text(), f'-I\n{self.serial}\n')
        self.assertIn('/etc/klipper/config/printer.cfg', result.stdout)
        self.assertIn('[mcu]', result.stdout)
        self.assertIn(f'serial: {self.serial}', result.stdout)
        self.assertIn('systemctl restart klipper', result.stdout)
        self.assertFalse(os.path.lexists(self.serial))

    def test_start_and_stop_refuse_real_serial_links(self):
        self.serial.parent.mkdir()
        self.serial.symlink_to('/dev/ttyUSB0')
        for action in ('start', 'stop'):
            with self.subTest(action=action):
                result = self.run_helper(action)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('Refusing', result.stderr)
                self.assertEqual(os.readlink(self.serial), '/dev/ttyUSB0')

    def test_stop_removes_stale_sim_link(self):
        self.serial.parent.mkdir()
        self.serial.symlink_to('/dev/pts/42')
        result = self.run_helper('stop')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(os.path.lexists(self.serial))

    def test_service_is_manual_and_example_config_is_valid_for_linux_mcu(self):
        unit = UNIT.read_text()
        self.assertNotIn('[Install]', unit)
        self.assertIn('Before=klipper.service', unit)
        self.assertIn('ExecStart=/usr/libexec/kalico-mcu-sim start', unit)
        self.assertIn('ExecStopPost=/usr/libexec/kalico-mcu-sim stop', unit)
        self.assertIn(DEFAULT_SERIAL, unit)
        rules = RULES.read_text()
        self.assertIn('linuxprocess.config', rules)
        self.assertIn('--no-enable --no-start', rules)
        example = EXAMPLE.read_text()
        self.assertIn(f'serial: {DEFAULT_SERIAL}', example)
        self.assertIn('kinematics: none', example)
        self.assertNotIn('max_z_velocity', example)
        self.assertNotIn('max_z_accel', example)


if __name__ == '__main__':
    unittest.main()

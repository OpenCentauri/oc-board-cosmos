from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return (ROOT / path).read_text()


class ServicePackagingTests(unittest.TestCase):
    def test_klipper_service(self):
        unit = read('packages/klipper/debian/klipper.service')
        rules = read('packages/klipper/debian/rules')
        self.assertIn('Type=simple', unit)
        self.assertIn('-X lazy_imports=all -X no_debug_ranges', unit)
        self.assertIn('/etc/klipper/config/printer.cfg', unit)
        self.assertIn('-l /board-resource/klippy.log -a /run/klippy.sock', unit)
        self.assertIn('Environment=TMPDIR=/user-resource/.tmp', unit)
        self.assertIn('cosmos-klipper-prestart', unit)
        self.assertIn('canvas_rfid.py', rules)
        self.assertIn('canvas_filament_sensor.py', rules)
        self.assertIn('debian/klipper.service debian/cosmos-klipper/usr/lib/systemd/system/klipper.service', rules)
        self.assertIn('dh_installsystemd -pcosmos-klipper', rules)
        self.assertNotIn('dh_installsystemd -pklipper', rules)
        self.assertNotIn('/etc/init.d', rules)
        self.assertNotIn('klipper-readonly', rules)
        self.assertNotIn('config/printer.cfg', rules)
        self.assertNotIn('grumpyscreen', unit)

    def test_moonraker_service(self):
        unit = read('packages/moonraker/debian/moonraker.service')
        rules = read('packages/moonraker/debian/rules')
        control = read('packages/moonraker/debian/control')
        self.assertIn('Type=simple', unit)
        self.assertIn('Environment=PYTHONPATH=/usr/share/moonraker', unit)
        self.assertIn('-m moonraker.moonraker -d /etc/klipper', unit)
        self.assertIn('-l /board-resource/moonraker.log -u /run/moonraker.sock', unit)
        self.assertIn('cosmos-moonraker-prestart', unit)
        self.assertIn('s/provider: sysvinit/provider: systemd_cli/', rules)
        self.assertIn('web_client: /etc/webui', rules)
        self.assertIn(
            '/cosmos/meta-opencentauri/recipes-apps/moonraker/files/swu_deploy.py',
            rules,
        )
        self.assertIn(
            'debian/cosmos-moonraker/usr/share/moonraker/moonraker/components/update_manager/swu_deploy.py',
            rules,
        )
        self.assertIn('debian/moonraker.service debian/cosmos-moonraker/usr/lib/systemd/system/moonraker.service', rules)
        self.assertIn('dh_installsystemd -pcosmos-moonraker moonraker.service', rules)
        self.assertIn('cosmos-addon', control)
        self.assertIn('cosmos-fluidd', control)
        self.assertNotIn('/etc/init.d', rules)

    def test_ustreamer_service_has_one_usrmerged_unit_path(self):
        rules = read('packages/ustreamer/debian/rules')
        unit = read('packages/ustreamer/debian/ustreamer.service')
        control = read('packages/ustreamer/debian/control')
        wrapper = read('packages/ustreamer/debian/ustreamer-wrapper')
        self.assertNotIn('debian/ustreamer/lib/systemd/system', rules)
        self.assertIn('debian/ustreamer.service debian/cosmos-ustreamer/usr/lib/systemd/system/ustreamer.service', rules)
        self.assertIn('dh_installsystemd -pcosmos-ustreamer ustreamer.service', rules)
        self.assertIn('ExecStart=/usr/bin/cosmos-ustreamer', unit)
        self.assertIn('cosmos-config', control)
        self.assertIn('config-manager camera resolution', wrapper)
        self.assertIn('config-manager camera fps', wrapper)
        self.assertIn('exec /usr/bin/ustreamer', wrapper)

    def test_config_and_addon_packages(self):
        rules = read('packages/cosmos-config/debian/rules')
        helper = read('packages/cosmos-config/debian/cosmos-moonraker-prestart')
        addon = read('packages/addon/debian/rules')
        defaults = read('packages/cosmos-config/debian/default-machine.conf')
        builder = read('packages/cosmos-config/debian/build-klipper-var-config')
        native_patch = read('packages/cosmos-config/debian/patches/native-config-manager.patch')
        control = read('packages/cosmos-config/debian/control')
        self.assertIn('debian/default-machine.conf', rules)
        self.assertIn('debian/build-klipper-var-config', rules)
        self.assertIn('debian/patches/native-config-manager.patch', rules)
        self.assertIn('Build-Depends: debhelper-compat (= 13), patch', control)
        self.assertIn('drop_unsupported_options', native_patch)
        self.assertIn('drop_unsupported_options(user_config, machine_config)', native_patch)
        self.assertIn('web_ui = fluidd', defaults)
        self.assertNotIn('[update]', defaults)
        self.assertNotIn('screen_ui', defaults)
        self.assertNotIn('screen_brightness', defaults)
        self.assertNotIn('enclosed', defaults)
        self.assertIn('sudo systemctl restart klipper', defaults)
        self.assertIn('sudo systemctl restart moonraker', defaults)
        self.assertIn('sudo systemctl restart ustreamer', defaults)
        self.assertIn('sudo systemctl restart klipper', builder)
        self.assertNotIn('swupdate', builder)
        self.assertNotIn('@MACHINE@', builder)
        self.assertNotIn('enclosed', builder)
        self.assertIn('build-klipper-var-config', rules)
        self.assertNotIn('printer.cfg', rules)
        self.assertNotIn('extras-readonly/', rules)
        self.assertIn('config-manager ui web_ui', helper)
        self.assertIn('addons init', helper)
        self.assertIn('ln -s /user-resource/gcodes /etc/klipper/gcodes', helper)
        klipper_helper = read('packages/cosmos-config/debian/cosmos-klipper-prestart')
        self.assertIn('mkdir -p /etc/klipper/config/moonraker-readonly', klipper_helper)
        self.assertIn('ln -s /user-resource/gcodes /etc/klipper/gcodes', klipper_helper)
        self.assertNotIn('mkdir -p /etc/klipper/gcodes', klipper_helper)
        self.assertIn('systemctl', addon)
        self.assertIn('/usr/bin/addons', addon)

    def test_new_packages_are_integrated_into_build(self):
        build = read('scripts/build-inside.sh')
        fetch = read('scripts/fetch-cosmos-pins.py')
        dockerfile = read('Dockerfile')
        cosmos = read('packages/cosmos/debian/control')
        self.assertIn('katapult', build)
        self.assertIn('cosmos-mcu-flash oc-board-config cosmos', build)
        self.assertIn('"cosmos-mcu-flash":', fetch)
        self.assertIn('gcc-arm-none-eabi', dockerfile)
        self.assertIn('libnewlib-arm-none-eabi', dockerfile)
        self.assertIn('binutils-arm-none-eabi', dockerfile)
        self.assertIn('cosmos-mcu-flash', cosmos)
        self.assertIn('cosmos-config-cb2', cosmos)
        config_control = read('packages/cosmos-config/debian/control')
        self.assertIn('cosmos-config-common', config_control)
        self.assertIn('python3', config_control)
        self.assertNotIn('cosmos-klipper-config', config_control)
        grumpy_rules = read('packages/grumpyscreen/debian/rules')
        self.assertIn('dh_installinit --name=grumpyscreen', grumpy_rules)
        self.assertTrue((ROOT / 'packages/grumpyscreen/debian/cosmos-grumpyscreen.grumpyscreen.init').is_file())

    def test_binary_package_names_follow_convention(self):
        expected = {
            'cosmos', 'cosmos-config', 'cosmos-mcu-flash',
            'cosmos-addon', 'cosmos-afc', 'cosmos-flashtool',
            'cosmos-fluidd', 'cosmos-grumpyscreen', 'cosmos-klipper',
            'cosmos-mainsail', 'cosmos-mcu-flasher', 'cosmos-moonraker',
            'cosmos-config-common', 'cosmos-config-cb2',
            'cosmos-tmc-autotune', 'cosmos-ustreamer',
            'python3-apprise', 'python3-inotify-simple',
            'python3-preprocess-cancellation', 'python3-streaming-form-data',
        }
        actual = set()
        for control in sorted((ROOT / 'packages').glob('*/debian/control')):
            for line in control.read_text().splitlines():
                if line.startswith('Package: '):
                    actual.add(line.removeprefix('Package: ').strip())
        self.assertEqual(actual, expected)
        for package in actual:
            self.assertTrue(
                package == 'cosmos' or package.startswith(('cosmos-', 'python3-')),
                package,
            )

    def test_purge_maintainer_scripts(self):
        scripts = {
            'packages/cosmos-config/debian/postrm',
            'packages/addon/debian/postrm',
            'packages/klipper/debian/postrm',
            'packages/moonraker/debian/postrm',
            'packages/oc-board-config/debian/cosmos-config-common.postrm',
        }
        for name in scripts:
            with self.subTest(package=name):
                path = ROOT / name
                self.assertTrue(path.is_file(), name)
                text = path.read_text()
                self.assertIn('purge)', text)
                self.assertIn('#DEBHELPER#', text)
        for name in ('klipper', 'moonraker'):
            self.assertNotIn(
                'rmdir --ignore-fail-on-non-empty /board-resource',
                read(f'packages/{name}/debian/postrm'),
            )
        self.assertIn(
            'ln -s /board-resource debian/cosmos-moonraker/etc/klipper/logs',
            read('packages/moonraker/debian/rules'),
        )

    def test_main_firmware_uses_the_package_owned_config(self):
        rules = read('packages/cosmos-mcu-flash/debian/rules')
        recipe = rules.split('override_dh_auto_build:\n', 1)[1]
        recipe = recipe.split('\noverride_dh_auto_install:', 1)[0]
        # Record config copies without touching upstream sources or building.
        script = 'cp() { if [ "$#" -eq 2 ]; then printf "%s\\n" "$1"; fi; }\n'
        script += recipe.replace('$$', '$').replace('$(MAKE)', 'true')
        result = subprocess.run(
            ['sh', '-ec', script], check=True, capture_output=True, text=True,
        )
        root = '/cosmos/meta-opencentauri/recipes-apps'
        self.assertEqual(result.stdout.splitlines(), [
            f'{root}/klipper/files/centauri-carbon-1/config.bed',
            f'{root}/klipper/files/centauri-carbon-1/config.toolhead',
            f'{root}/klipper/files/centauri-carbon-1/config.canvas',
            '/src/files/centauri-carbon-1-ocboard/config.main',
            f'{root}/katapult/files/centauri-carbon-1/config.bed',
            f'{root}/katapult/files/centauri-carbon-1/config.toolhead',
            f'{root}/katapult/files/centauri-carbon-1/config.canvas',
        ])

    def test_firmware_is_oc_board_and_gated(self):
        rules = read('packages/cosmos-mcu-flash/debian/rules')
        self.assertIn('files/centauri-carbon-1/config.', rules)
        self.assertNotIn('centauri-carbon-2', rules)
        self.assertIn('usr/lib/systemd/system', read('packages/cosmos-mcu-flash/debian/install'))
        self.assertIn('dh_installsystemd --no-start --no-restart-after-upgrade --no-stop-on-upgrade', rules)
        self.assertEqual(rules.count('olddefconfig'), 2)
        self.assertIn('for board in bed toolhead canvas main; do', rules)
        self.assertIn('config.$$board', rules)
        self.assertNotIn('"build-kalico-$$board" defconfig', rules)
        self.assertNotIn('"build-katapult-$$board" defconfig', rules)
        self.assertIn('/src/files/centauri-carbon-1-ocboard/config.main', rules)
        self.assertNotIn('klipper-firmware-main', rules)
        for board in ('bed', 'toolhead', 'canvas'):
            unit = read(f'packages/cosmos-mcu-flash/debian/units/klipper-firmware-{board}.service')
            script = read(f'packages/cosmos-mcu-flash/debian/scripts/klipper-firmware-{board}')
            self.assertIn('Type=oneshot', unit)
            self.assertIn('After=local-fs.target', unit)
            self.assertNotIn('After=multi-user.target', unit)
            self.assertNotIn('ConditionPathExists=', unit)
            self.assertIn('Conflicts=klipper.service', unit)
            self.assertIn('OnFailure=klipper.service', unit)
            self.assertIn('if [ ! -f /etc/mcu-flash-enable ]', script)
            self.assertIn('if [ ! -e "$SERIALPORT" ]', script)
            self.assertIn('cp "$FIRMWARE_VERSION" "$INSTALLED_VERSION" || exit 1', script)
            self.assertIn('New plan needed for booting into Katapult', script)
            self.assertNotIn('gpioset', script)
            self.assertNotIn('gpioget', script)
            self.assertNotIn('psplash-write', script)
            self.assertNotIn('platform-4101400', script)
            self.assertNotIn('platform-4200000', script)
        canvas = read('packages/cosmos-mcu-flash/debian/scripts/klipper-firmware-canvas')
        self.assertIn('config-manager extras elegoo_canvas True || exit 1', canvas)


if __name__ == '__main__':
    unittest.main()

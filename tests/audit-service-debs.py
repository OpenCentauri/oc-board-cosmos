#!/usr/bin/env python3
from pathlib import Path
import importlib.util
import os
import sys
import json
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'out'

sys.path.insert(0, str(ROOT / 'scripts'))
spec = importlib.util.spec_from_file_location(
    'fetch_cosmos_pins', ROOT / 'scripts/fetch-cosmos-pins.py'
)
assert spec is not None and spec.loader is not None
fetch_cosmos_pins = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fetch_cosmos_pins)
expected_firmware_version = fetch_cosmos_pins.kalico_firmware_version(
    os.environ.get('COSMOS_ROOT', '/cosmos/meta-opencentauri')
)


def deb(name):
    matches = list(OUT.glob(f'{name}_*.deb'))
    assert len(matches) == 1, f'{name}: expected one deb, got {matches}'
    return matches[0]


def contents(package):
    return subprocess.check_output(['dpkg-deb', '--contents', str(deb(package))], text=True)


def extract(package, destination):
    subprocess.check_call(['dpkg-deb', '-x', str(deb(package)), str(destination)])


def assert_manual_simulator(postinst):
    for line in postinst.splitlines():
        if 'kalico-mcu-sim' not in line or '.service' not in line:
            continue
        assert 'deb-systemd-helper enable ' not in line, line
        assert not re.search(
            r'deb-systemd-invoke\s+(start|restart|try-restart|stop)\s', line,
        ), line


for package in ('cosmos-klipper', 'cosmos-moonraker', 'cosmos-config', 'cosmos-addon', 'cosmos-mcu-flash'):
    listing = contents(package)
    assert '/etc/init.d/' not in listing, f'{package}: stale init script'

klipper = contents('cosmos-klipper')
assert '/etc/klipper/config/printer.cfg' not in klipper
assert '/etc/klipper/config/klipper-readonly/' not in klipper
assert '/lib/systemd/system/klipper.service' in klipper
assert '/usr/lib/systemd/system/kalico-mcu-sim.service' in klipper
assert '/usr/libexec/kalico-linux-mcu' in klipper
assert '/usr/libexec/kalico-mcu-sim' in klipper
assert '/usr/share/doc/klipper/examples/kalico-mcu-sim.cfg' in klipper
assert '/usr/share/doc/klipper/examples/kalico-mcu-sim-all.cfg' in klipper
assert '/usr/lib/systemd/system/kalico-mcu-sim@.service' in klipper
assert '/usr/share/kalico-mcu-sim/daemon.py' in klipper
assert '/usr/share/kalico-mcu-sim/protocol.py' in klipper
assert '/usr/share/kalico-mcu-sim/tmc.py' in klipper
assert '/usr/share/kalico-mcu-sim/loadcell.py' in klipper
for board in ('main', 'hotend', 'bed', 'canvas'):
    assert f'/usr/share/kalico-mcu-sim/dicts/{board}.dict' in klipper
assert 'canvas_rfid.py' in klipper
assert 'canvas_filament_sensor.py' in klipper

ustreamer = contents('cosmos-ustreamer')
assert '/usr/bin/cosmos-ustreamer' in ustreamer
ustreamer_units = [
    line for line in ustreamer.splitlines()
    if line.endswith('/ustreamer.service')
]
assert len(ustreamer_units) == 1, ustreamer_units
assert ustreamer_units[0].endswith('./usr/lib/systemd/system/ustreamer.service')

moonraker = contents('cosmos-moonraker')
assert '/lib/systemd/system/moonraker.service' in moonraker
assert '/etc/klipper/config/moonraker.conf' in moonraker
assert '/etc/klipper/config/moonraker-readonly/moonraker.conf' in moonraker
assert '/etc/klipper/moonraker.asvc' in moonraker
assert '/usr/share/moonraker/moonraker/components/update_manager/swu_deploy.py' in moonraker

config = contents('cosmos-config')
assert '/etc/klipper/config/printer.cfg' not in config
assert not re.search(r'/etc/klipper/config/.+\.cfg$', config, re.M)

with tempfile.TemporaryDirectory(prefix='oc-board-deb-audit-') as tmp:
    root = Path(tmp)
    for package in ('cosmos-klipper', 'cosmos-moonraker', 'cosmos-config', 'cosmos-addon', 'cosmos-mcu-flash', 'cosmos-ustreamer'):
        extract(package, root)

    logs = root / 'etc/klipper/logs'
    assert logs.is_symlink()
    assert logs.readlink() == Path('/board-resource')
    assert (
        root / 'usr/share/moonraker/moonraker/components/update_manager/swu_deploy.py'
    ).is_file()

    readonly = (root / 'etc/klipper/config/moonraker-readonly/moonraker.conf').read_text()
    assert 'provider: systemd_cli' in readonly
    assert 'web_client: /etc/webui' in readonly
    defaults = (root / 'usr/share/config-manager/default-machine.conf').read_text()
    assert 'web_ui = fluidd' in defaults
    assert '[update]' not in defaults
    assert 'screen_ui' not in defaults
    assert 'screen_brightness' not in defaults
    assert 'enclosed' not in defaults
    assert 'sudo systemctl restart klipper' in defaults
    manager = (root / 'usr/bin/config-manager').read_text()
    assert 'drop_unsupported_options(user_config, machine_config)' in manager
    builder = (root / 'usr/bin/build-klipper-var-config').read_text()
    assert 'swupdate' not in builder
    assert '@MACHINE@' not in builder
    assert 'enclosed' not in builder
    assert 'sudo systemctl restart klipper' in builder
    camera_unit = (root / 'usr/lib/systemd/system/ustreamer.service').read_text()
    assert 'ExecStart=/usr/bin/cosmos-ustreamer' in camera_unit
    camera_wrapper = (root / 'usr/bin/cosmos-ustreamer').read_text()
    assert 'config-manager camera resolution' in camera_wrapper
    assert 'config-manager camera fps' in camera_wrapper
    camera_depends = subprocess.check_output(['dpkg-deb', '-f', str(deb('cosmos-ustreamer')), 'Depends'], text=True)
    assert 'cosmos-config' in camera_depends
    addons = (root / 'usr/bin/addons').read_text()
    assert '"systemctl", "restart", f"{service}.service"' in addons
    assert 'INIT_DIR' not in addons
    config_depends = subprocess.check_output(['dpkg-deb', '-f', str(deb('cosmos-config')), 'Depends'], text=True)
    cosmos_depends = subprocess.check_output(['dpkg-deb', '-f', str(deb('cosmos')), 'Depends'], text=True)
    assert 'cosmos-config-common' in config_depends
    assert re.search(r'(?:^|,\s*)python3(?:,|$)', config_depends)
    assert 'cosmos-klipper-config' not in config_depends
    assert 'cosmos-config-cb2' in cosmos_depends
    mcu_flash_depends = subprocess.check_output(
        ['dpkg-deb', '-f', str(deb('cosmos-mcu-flash')), 'Depends'], text=True
    )
    assert 'udev' in mcu_flash_depends

    klipper_unit = (root / 'usr/lib/systemd/system/klipper.service').read_text()
    assert 'grumpyscreen' not in klipper_unit
    sim_unit = (root / 'usr/lib/systemd/system/kalico-mcu-sim.service').read_text()
    sim_path = '/dev/sim-main'
    assert sim_path in sim_unit
    assert '[Install]' not in sim_unit
    assert 'Before=klipper.service' in sim_unit
    assert 'ExecStart=/usr/libexec/kalico-mcu-sim start' in sim_unit
    template_unit = (root / 'usr/lib/systemd/system/kalico-mcu-sim@.service').read_text()
    assert '[Install]' not in template_unit
    assert 'Environment=KALICO_MCU_SIM_BOARD=%i' in template_unit
    assert '/dev/sim-%i' in template_unit
    sim_config = (root / 'usr/share/doc/klipper/examples/kalico-mcu-sim.cfg').read_text()
    assert f'serial: {sim_path}' in sim_config
    assert 'restart_method: command' in sim_config
    all_config = (root / 'usr/share/doc/klipper/examples/kalico-mcu-sim-all.cfg').read_text()
    assert all_config.count('restart_method: command') == 4
    for board in ('main', 'hotend', 'bed', 'canvas'):
        assert f'/dev/sim-{board}' in all_config
    sim_helper = root / 'usr/libexec/kalico-mcu-sim'
    sim_binary = root / 'usr/share/kalico-mcu-sim/daemon.py'
    assert sim_helper.stat().st_mode & 0o111
    assert sim_binary.stat().st_mode & 0o111
    for board, expected_mcu in (
        ('main', 'stm32h723xx'),
        ('hotend', 'stm32f401xc'),
        ('bed', 'stm32f401xc'),
        ('canvas', 'stm32f401xc'),
    ):
        dictionary = root / f'usr/share/kalico-mcu-sim/dicts/{board}.dict'
        raw = dictionary.read_bytes()
        assert raw.startswith(b'{'), f'{board}: expected raw JSON dictionary'
        data = json.loads(raw)
        assert data['config']['MCU'] == expected_mcu, (board, data['config'].get('MCU'))
        assert data['commands'], board
        assert data['responses'], board
        info = (root / 'usr/share/kalico-mcu-sim/BUILD-INFO').read_text()
        assert f'{board}_config=' in info
    klipper_control = root / 'klipper-control'
    subprocess.check_call(['dpkg-deb', '-e', str(deb('cosmos-klipper')), str(klipper_control)])
    klipper_postinst = (klipper_control / 'postinst').read_text()
    assert_manual_simulator(klipper_postinst)

    control = root / 'control'
    subprocess.check_call(['dpkg-deb', '-e', str(deb('cosmos-mcu-flash')), str(control)])
    postinst = (control / 'postinst').read_text()
    assert 'deb-systemd-helper' in postinst
    for forbidden in ('deb-systemd-invoke start', 'deb-systemd-invoke restart', 'deb-systemd-invoke try-restart'):
        assert forbidden not in postinst

    for board in ('bed', 'toolhead', 'canvas', 'main'):
        firmware = root / f'usr/lib/firmware/klipper-{board}.bin'
        version = root / f'usr/lib/firmware/klipper-{board}.bin.ver'
        assert firmware.stat().st_size > 0
        assert version.read_text() == expected_firmware_version, (
            board, version.read_text(), expected_firmware_version,
        )

    for board in ('bed', 'toolhead', 'canvas'):
        deployer = root / f'usr/lib/firmware/katapult-deployer-{board}.bin'
        unit = root / f'usr/lib/systemd/system/klipper-firmware-{board}.service'
        script = root / f'usr/libexec/cosmos-mcu-flash/klipper-firmware-{board}'
        assert deployer.stat().st_size > 0
        assert unit.is_file()
        unit_text = unit.read_text()
        assert 'After=local-fs.target' in unit_text
        assert 'After=multi-user.target' not in unit_text
        assert 'ConditionPathExists=' not in unit_text
        assert 'OnSuccess=klipper.service' in unit_text
        assert 'OnFailure=klipper.service' in unit_text
        assert script.stat().st_mode & 0o111
        script_text = script.read_text()
        for forbidden in ('gpioset', 'gpioget', 'psplash-write', 'platform-4101400', 'platform-4200000'):
            assert forbidden not in script_text

    assert not (root / 'usr/lib/firmware/katapult-deployer-main.bin').exists()
    assert not (root / 'usr/lib/systemd/system/klipper-firmware-main.service').exists()
    assert not (root / 'usr/libexec/cosmos-mcu-flash/klipper-firmware-main').exists()

    for package in ('cosmos-config', 'cosmos-addon', 'cosmos-klipper', 'cosmos-moonraker', 'cosmos-config-common'):
        purge_control = root / f'{package}-purge-control'
        subprocess.check_call(['dpkg-deb', '-e', str(deb(package)), str(purge_control)])
        postrm = purge_control / 'postrm'
        assert postrm.is_file(), f'{package}: missing postrm'
        subprocess.check_call(['sh', '-n', str(postrm)])

    common_postinst = (
        root / 'cosmos-config-common-purge-control/postinst'
    ).read_text()
    assert common_postinst.index('ucf --purge') < common_postinst.index('ucf --debconf-ok')

print('DEB service/config/firmware payload audit: OK')

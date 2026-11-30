#!/bin/bash
set -euo pipefail

if [ "${COSMOS_TEST_CONTAINER:-}" != 1 ] || [ ! -f /.dockerenv ]; then
  printf '%s\n' 'This harness requires a disposable Docker test container.' >&2
  exit 2
fi

config_deb=$(find /src/out -maxdepth 1 -name 'cosmos-config_*.deb' -print -quit)
addon_deb=$(find /src/out -maxdepth 1 -name 'cosmos-addon_*.deb' -print -quit)
ustreamer_deb=$(find /src/out -maxdepth 1 -name 'cosmos-ustreamer_*.deb' -print -quit)
moonraker_deb=$(find /src/out -maxdepth 1 -name 'cosmos-moonraker_*.deb' -print -quit)
klipper_deb=$(find /src/out -maxdepth 1 -name 'cosmos-klipper_*.deb' -print -quit)
common_deb=$(find /src/out -maxdepth 1 -name 'cosmos-config-common_*.deb' -print -quit)
test -n "$config_deb"
test -n "$addon_deb"
test -n "$ustreamer_deb"
test -n "$moonraker_deb"
test -n "$klipper_deb"
test -n "$common_deb"
dpkg -x "$config_deb" /
dpkg -x "$addon_deb" /
dpkg -x "$ustreamer_deb" /
dpkg -x "$moonraker_deb" /
test -f /usr/share/moonraker/moonraker/components/update_manager/swu_deploy.py
python3 -m py_compile /usr/share/moonraker/moonraker/components/update_manager/swu_deploy.py
dpkg -x "$common_deb" /
test "$(readlink /etc/klipper/logs)" = /board-resource

# A config deleted under an older package leaves stale ucf state. Installing
# the current package must recreate the authoritative printer.cfg.
dpkg-deb -e "$common_deb" /tmp/common-control
mkdir -p /etc/klipper/config /var/lib/ucf
rm -f /etc/klipper/config/printer.cfg
if [ -f /var/lib/ucf/hashfile ]; then
  grep -v '/etc/klipper/config/printer.cfg' /var/lib/ucf/hashfile > /tmp/ucf-hashfile || true
  mv /tmp/ucf-hashfile /var/lib/ucf/hashfile
fi
md5=$(md5sum /usr/share/oc-board-config/printer.cfg | awk '{print $1}')
printf '%s  /etc/klipper/config/printer.cfg\n' "$md5" >> /var/lib/ucf/hashfile
sh /tmp/common-control/postinst configure
cmp /usr/share/oc-board-config/printer.cfg /etc/klipper/config/printer.cfg

mkdir -p /etc/klipper/config/klipper-readonly
mkdir -p /etc/klipper/config/extras-readonly
printf '[include klipper-readonly/*.cfg]\n' > /etc/klipper/config/printer.cfg
before=$(sha256sum /etc/klipper/config/printer.cfg)
mkdir -p /etc/klipper/config/moonraker-readonly
cat > /etc/klipper/config/moonraker-readonly/zupdate.conf <<'EOF'
[update_manager cosmos]
type: swupdate
asset_name: cosmos-@MACHINE@.swu
EOF

/usr/bin/cosmos-klipper-prestart
test -d /etc/klipper/config/moonraker-readonly
test "$(readlink /etc/klipper/gcodes)" = /user-resource/gcodes
python3 - <<'PY'
from configparser import ConfigParser
from pathlib import Path
config_text = Path('/etc/klipper/config/cosmos.conf').read_text()
config = ConfigParser()
config.read_string(config_text)
assert config.sections() == ['ui', 'extras', 'camera', 'klipper']
assert dict(config['ui']) == {'web_ui': 'fluidd'}
assert dict(config['extras']) == {'elegoo_canvas': 'False'}
assert dict(config['camera']) == {'resolution': '864x480', 'fps': '10'}
assert sum(len(options) for options in config.values()) == 17
assert 'sudo systemctl restart klipper' in config_text
assert 'sudo systemctl restart moonraker' in config_text
assert 'sudo systemctl restart ustreamer' in config_text
vars_text = Path('/etc/klipper/config/klipper-readonly/_vars.cfg').read_text()
assert 'sudo systemctl restart klipper' in vars_text
generated = ConfigParser()
generated.read_string(vars_text)
for option, value in config['klipper'].items():
    assert generated['gcode_macro _COSMOS_SETTINGS']['variable_' + option] == value
update = Path('/etc/klipper/config/moonraker-readonly/zupdate.conf').read_text()
assert '[update_manager' not in update
assert 'swupdate' not in update
assert '@MACHINE@' not in update
PY

# Simulate an upgrade with unsupported legacy settings and one supported override.
python3 - <<'PY'
from configparser import ConfigParser
from pathlib import Path
path = Path('/etc/klipper/config/cosmos.conf')
config = ConfigParser()
config.read(path)
config['ui']['screen_ui'] = 'none'
config['ui']['screen_brightness'] = '20'
config['extras']['enclosed'] = 'True'
config['update'] = {'release': 'nightly', 'check_for_updates': 'True'}
config['klipper']['heatsoak'] = '7'
with path.open('w') as stream:
    config.write(stream)
PY
/usr/bin/config-manager extras elegoo_canvas
/usr/bin/build-klipper-var-config
python3 - <<'PY'
from configparser import ConfigParser
from pathlib import Path
config = ConfigParser()
config.read('/etc/klipper/config/cosmos.conf')
assert config.sections() == ['ui', 'extras', 'camera', 'klipper']
assert sum(len(options) for options in config.values()) == 17
assert config['klipper']['heatsoak'] == '7'
assert 'screen_ui' not in config['ui']
assert 'screen_brightness' not in config['ui']
assert 'enclosed' not in config['extras']
assert not config.has_section('update')
generated = ConfigParser()
generated.read('/etc/klipper/config/klipper-readonly/_vars.cfg')
assert generated['gcode_macro _COSMOS_SETTINGS']['variable_heatsoak'] == '7'
print('Legacy upgrade allowlist and supported-value preservation: OK')
PY

/usr/bin/config-manager extras elegoo_canvas True
/usr/bin/build-klipper-var-config
python3 - <<'PY'
from pathlib import Path
assert '[include ../extras-readonly/canvas.cfg]' in Path('/etc/klipper/config/klipper-readonly/zextras.cfg').read_text()
assert Path('/etc/klipper/config/moonraker-readonly/zupdate.conf').is_file()
PY

/usr/bin/config-manager extras elegoo_canvas False
/usr/bin/config-manager extras enclosed True
/usr/bin/build-klipper-var-config
python3 - <<'PY'
from pathlib import Path
extras = Path('/etc/klipper/config/klipper-readonly/zextras.cfg').read_text()
assert '[include ../extras-readonly/canvas.cfg]' not in extras
assert 'enclosed.cfg' not in extras
from configparser import ConfigParser
config = ConfigParser()
config.read('/etc/klipper/config/cosmos.conf')
assert 'enclosed' not in config['extras']
assert sum(len(options) for options in config.values()) == 17
PY

test "$before" = "$(sha256sum /etc/klipper/config/printer.cfg)"
printf '#*# migration-test\n' >> /etc/klipper/config/printer.cfg
rm -rf /etc/klipper/config/config-backups
rm -f /etc/klipper-config.ver
/usr/bin/cosmos-klipper-prestart
backup_count=$(find /etc/klipper/config/config-backups -name 'printer-*.cfg' | wc -l)
test "$backup_count" -eq 1
if grep -q '^#\*#' /etc/klipper/config/printer.cfg; then
  printf '%s\n' 'SAVE_CONFIG lines were not removed' >&2
  exit 1
fi
/usr/bin/cosmos-moonraker-prestart
test "$(readlink /etc/webui)" = /var/www/fluidd
/usr/bin/addons -h >/dev/null

cat > /usr/bin/ustreamer <<'SH'
#!/bin/sh
printf '%s\n' "$@" > /tmp/ustreamer.args
SH
chmod +x /usr/bin/ustreamer
/usr/bin/config-manager camera resolution 1280x720
/usr/bin/config-manager camera fps 20
/usr/bin/cosmos-ustreamer
python3 - <<'PY'
from pathlib import Path
args = Path('/tmp/ustreamer.args').read_text().splitlines()
assert args == [
    '-d', '/dev/video0', '-r', '1280x720', '-c', 'HW', '-m', 'MJPEG',
    '-b', '1', '-w', '1', '-f', '20', '-l', '--host=0.0.0.0',
    '--allow-origin=*',
]
PY

/usr/bin/config-manager camera resolution 999x999 > /tmp/camera-invalid.out 2> /tmp/camera-invalid.err
/usr/bin/cosmos-ustreamer
python3 - <<'PY'
from configparser import ConfigParser
from pathlib import Path
args = Path('/tmp/ustreamer.args').read_text().splitlines()
assert args[args.index('-r') + 1] == '864x480'
assert args[args.index('-f') + 1] == '20'
config = ConfigParser()
config.read('/etc/klipper/config/cosmos.conf')
assert config['camera']['resolution'] == '864x480'
assert 'Invalid value' in Path('/tmp/camera-invalid.err').read_text()
print('Invalid camera value fallback: OK')
PY
printf '%s\n' 'Cosmos config, Canvas toggle, Fluidd selection, camera settings, and addon init: OK'

# Exercise the actual built maintainer scripts, including missing-file purge reruns.
rm -rf /tmp/purge-controls
for name in config addon klipper moonraker common; do
  mkdir -p "/tmp/purge-controls/$name"
done
dpkg-deb -e "$config_deb" /tmp/purge-controls/config
dpkg-deb -e "$addon_deb" /tmp/purge-controls/addon
dpkg-deb -e "$klipper_deb" /tmp/purge-controls/klipper
dpkg-deb -e "$moonraker_deb" /tmp/purge-controls/moonraker
dpkg-deb -e "$common_deb" /tmp/purge-controls/common

mkdir -p /etc/klipper/plugins /etc/klipper/database /user-resource/gcodes /board-resource
printf '%s\n' log > /board-resource/klippy.log
printf '%s\n' log > /board-resource/klippy.log.1
printf '%s\n' log > /board-resource/moonraker.log
printf '%s\n' log > /board-resource/moonraker.log.2.gz
printf '%s\n' keep > /user-resource/gcodes/keep.gcode
printf '%s\n' keep > /etc/klipper/plugins/keep
printf '%s\n' keep > /etc/klipper/database/keep

for control in config addon klipper moonraker common; do
  sh "/tmp/purge-controls/$control/postrm" remove
done
for path in \
  /etc/klipper/config/cosmos.conf \
  /etc/klipper/config/printer.cfg \
  /etc/klipper/config/klipper-readonly/_vars.cfg \
  /etc/klipper/config/klipper-readonly/zextras.cfg \
  /etc/klipper/config/moonraker-readonly/zupdate.conf \
  /etc/klipper/config/moonraker-readonly/addons.conf \
  /etc/klipper-config.ver \
  /board-resource/klippy.log /board-resource/moonraker.log; do
  test -f "$path"
done
test -L /etc/klipper/gcodes
test -L /etc/webui
test -L /etc/klipper/logs

for _ in 1 2; do
  for control in config addon klipper moonraker common; do
    sh "/tmp/purge-controls/$control/postrm" purge
  done
done

for path in \
  /etc/klipper/config/cosmos.conf \
  /etc/klipper/config/printer.cfg \
  /etc/klipper/config/klipper-readonly/_vars.cfg \
  /etc/klipper/config/klipper-readonly/zextras.cfg \
  /etc/klipper/config/moonraker-readonly/zupdate.conf \
  /etc/klipper/config/moonraker-readonly/addons.conf \
  /etc/klipper-config.ver; do
  test ! -e "$path"
done
test ! -e /etc/klipper/config/config-backups
test ! -L /etc/klipper/gcodes
test ! -L /etc/webui
test -d /board-resource
test -z "$(find /board-resource -maxdepth 1 -name 'klippy.log*' -print -quit)"
test -z "$(find /board-resource -maxdepth 1 -name 'moonraker.log*' -print -quit)"
test -f /user-resource/gcodes/keep.gcode
test -f /etc/klipper/plugins/keep
test -f /etc/klipper/database/keep

# A user replacement is not a package-owned symlink and must survive purge.
ln -s /user-resource /etc/klipper/gcodes
sh /tmp/purge-controls/config/postrm purge
test "$(readlink /etc/klipper/gcodes)" = /user-resource
printf '%s\n' 'Normal remove preservation and idempotent purge cleanup: OK'

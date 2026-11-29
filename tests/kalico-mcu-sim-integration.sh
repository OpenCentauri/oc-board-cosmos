#!/bin/bash
set -euo pipefail

boards=(main hotend bed canvas)
dropin=/etc/systemd/system/klipper.service.d/50-kalico-mcu-sim-integration.conf
log=/tmp/kalico-mcu-sim-integration-klippy.log
wait_for_sim_link() {
    for _ in $(seq 1 50); do
        test -L "/dev/sim-$1" && return 0
        sleep 0.1
    done
    return 1
}
cleanup() {
    systemctl stop moonraker.service klipper.service 2>/dev/null || true
    for board in "${boards[@]}"; do
        systemctl stop "kalico-mcu-sim@${board}.service" 2>/dev/null || true
        test ! -L "/dev/sim-${board}"
    done
    rm -f "$dropin"
    rmdir "$(dirname "$dropin")" 2>/dev/null || true
    systemctl daemon-reload
}
trap cleanup EXIT

mkdir -p "$(dirname "$dropin")"
cat >"$dropin" <<EOF
[Service]
ExecStart=
ExecStart=/usr/bin/python3 -X lazy_imports=all -X no_debug_ranges /usr/share/klipper/klippy/klippy.py /usr/share/doc/klipper/examples/kalico-mcu-sim-all.cfg -l $log -a /run/klippy.sock
EOF
rm -f "$log"
systemctl daemon-reload
systemctl stop moonraker.service klipper.service
systemctl reset-failed klipper.service moonraker.service || true
for board in "${boards[@]}"; do
    systemctl start "kalico-mcu-sim@${board}.service"
    wait_for_sim_link "$board"
done
systemctl restart klipper.service
systemctl restart moonraker.service
python3 - <<'PY'
import json
import time
import urllib.request

for _ in range(120):
    try:
        with urllib.request.urlopen('http://127.0.0.1/server/info', timeout=1) as response:
            result = json.load(response)['result']
        if result.get('klippy_connected') and result.get('klippy_state') == 'ready':
            print('Moonraker: klippy_connected=True, klippy_state=ready')
            break
    except (OSError, KeyError, json.JSONDecodeError):
        pass
    time.sleep(0.5)
else:
    raise SystemExit('Klippy/Moonraker did not become ready')
PY
grep -q "Loaded MCU 'mcu'" "$log"
grep -q "Configured MCU 'mcu'" "$log"
grep -q "Loaded MCU 'hotend'" "$log"
grep -q "Loaded MCU 'bed'" "$log"
grep -q "Loaded MCU 'canvas'" "$log"
printf 'All four simulator/Klippy integration checks: OK\n'

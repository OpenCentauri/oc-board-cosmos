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
wait_ready() {
    python3 - "${1:-}" "${2:-}" <<'PY'
import json
import subprocess
import sys
import time
import urllib.request

old_pid = sys.argv[1]
same_pid = sys.argv[2] == 'same'
for _ in range(120):
    try:
        with urllib.request.urlopen('http://127.0.0.1/server/info', timeout=1) as response:
            result = json.load(response)['result']
        pid = subprocess.check_output([
            'systemctl', 'show', '-p', 'MainPID', '--value', 'klipper.service',
        ], text=True).strip()
        pid_valid = not old_pid or (pid != '0' and (
            pid == old_pid if same_pid else pid != old_pid))
        if (result.get('klippy_connected') and result.get('klippy_state') == 'ready'
                and pid_valid):
            print(f'Moonraker: klippy_connected=True, klippy_state=ready, klippy_pid={pid}')
            break
    except (OSError, KeyError, json.JSONDecodeError, subprocess.CalledProcessError):
        pass
    time.sleep(0.5)
else:
    raise SystemExit('Klippy/Moonraker did not become ready')
PY
}
wait_reconfigured() {
    for _ in $(seq 1 120); do
        complete=1
        for name in mcu hotend bed canvas; do
            count=$(grep -c "Configured MCU '$name'" "$log" || true)
            test "$count" -ge 3 || complete=0
        done
        test "$complete" -eq 1 && return 0
        sleep 0.5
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
check_sim_pids() {
    for board in "${boards[@]}"; do
        systemctl is-active --quiet "kalico-mcu-sim@${board}.service"
        test "$(systemctl show -p MainPID --value "kalico-mcu-sim@${board}.service")" = "${sim_pids[$board]}"
    done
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
wait_ready
for name in mcu hotend bed canvas; do
    grep -q "Loaded MCU '$name'" "$log"
    grep -q "Configured MCU '$name'" "$log"
done

declare -A sim_pids=()
for board in "${boards[@]}"; do
    sim_pids[$board]=$(systemctl show -p MainPID --value "kalico-mcu-sim@${board}.service")
    test "${sim_pids[$board]}" -gt 0
done

old_klippy_pid=$(systemctl show -p MainPID --value klipper.service)
systemctl restart klipper.service
wait_ready "$old_klippy_pid"
check_sim_pids
printf 'Klippy restart preserved all four simulator processes: OK\n'

firmware_pid=$(systemctl show -p MainPID --value klipper.service)
python3 - <<'PY'
import urllib.request

request = urllib.request.Request(
    'http://127.0.0.1/printer/firmware_restart',
    data=b'{}', headers={'Content-Type': 'application/json'}, method='POST')
with urllib.request.urlopen(request, timeout=10) as response:
    print(f'FIRMWARE_RESTART API: HTTP {response.status}')
PY
wait_reconfigured
wait_ready "$firmware_pid" same
check_sim_pids
printf 'FIRMWARE_RESTART reset/reconfigured all four simulators: OK\n'

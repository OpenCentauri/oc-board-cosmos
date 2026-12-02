# oc-board-cosmos

Debian packages of the OpenCentauri Cosmos printer stack for Armbian on Debian 13 (Trixie), `arm64`.

This repository checks out [OpenCentauri/cosmos](https://github.com/OpenCentauri/cosmos) `main`, applies the patches shipped beside those recipes, and builds `.deb` packages with `dpkg-buildpackage` inside Debian Trixie `arm64`.

## Packages

| Package | Contents |
|---|---|
| `cosmos-klipper` | Kalico `klippy`, compiled `c_helper.so`, and native systemd service. |
| `cosmos-grumpyscreen` | Native touch UI, built from the revision pinned by Cosmos. |
| `cosmos-moonraker` | Moonraker plus the Cosmos patches and native systemd service. |
| `cosmos-fluidd` | Static web UI. |
| `cosmos-mainsail` | Static web UI. |
| `cosmos-afc` | AFC-Klipper-Add-On extras and optional AFC/BoxTurtle/RFID configuration files. |
| `cosmos-tmc-autotune` | TMC stepper autotuning extra and motor database. |
| `cosmos-addon` | Cosmos addon manager with systemd service restarts. |
| `cosmos-config` | `cosmos.conf` manager, generated fragments, and daemon prestart helpers. |
| `cosmos-mcu-flash` | Prebuilt CC1 bed/toolhead/Canvas Kalico + Katapult payloads and STM32H723 main Kalico firmware with gated flash units for the three bootloader-equipped MCUs. |
| `cosmos-mcu-flasher` | MCU flashing utility. |
| `cosmos-flashtool` | Auxiliary flash utility. |
| `cosmos-ustreamer` | Camera streamer and native systemd service. |
| `cosmos-config-common` | Shared CC1 + OpenCentauri board printer configuration and optional Canvas payloads. |
| `cosmos-config-cb2` | CB2 host paths, optional Canvas wrapper, and the manual `RESET_USB` recovery helper. |
| `cosmos` | Metapackage depending on the packages above. |

Cosmos applications, services, and configuration packages use the `cosmos-` prefix; the metapackage remains `cosmos`. Python libraries retain the standard `python3-` prefix.

`cosmos-config` intentionally depends on the separately maintained `cosmos-config-common` package. The `cosmos` metapackage selects `cosmos-config-cb2` for the tested BTT CB2 host. Together they provide `printer.cfg` and the static readonly configuration under `/etc/klipper/config`; this repository does not generate those static files.

Firmware units are enabled at boot but never started or restarted by package installation or upgrade. Flashing requires an `/etc/mcu-flash-enable` file and the expected device. OC-board Katapult entry is not solved yet; the scripts retain the existing fallback flow without the unsupported stock GPIO operations.

The STM32H723 main MCU ships as `/usr/lib/firmware/klipper-main.bin` from a 12 MHz crystal, PA11/PA12 USB, no-bootloader configuration. Its complete build configuration is tracked in this repository at `files/centauri-carbon-1-ocboard/config.main`; bed, toolhead, and Canvas profiles still come from the selected Cosmos revision. It has no Katapult deployer or flash unit yet; the firmware must be loaded externally until a bootloader is added.

Python dependencies are declared on the packages that consume them:
`cosmos-klipper`, `cosmos-afc`, `cosmos-tmc-autotune`, and `cosmos-moonraker`. Moonraker also declares `curl`, because the
selected upstream recipe and startup/update paths use it. Trixie packages
are used for modules already in the Trixie index. The custom Debian binary
packages `python3-inotify-simple`, `python3-preprocess-cancellation`,
`python3-streaming-form-data`, and `python3-apprise` are built from the
selected Moonraker source's exact or bounded PyPI metadata. Downloads are
verified against PyPI SHA-256 metadata and safely unpacked.

`python3-inotify` is not used for Moonraker's `inotify_simple` import:
it is a separate Python module/package. Moonraker's `msgspec` and `uvloop`
dependencies are compatible with Trixie's `python3-msgspec` 0.19.0 and
`python3-uvloop` 0.21.0 in package metadata terms; the exact upstream
compatibility matrix beyond those package versions was not hardware-tested
in this environment. Optional notification backend features are provided
through `apprise`. Optional Moonraker speedups are declared because the
selected Cosmos recipe lists `msgspec` and `uvloop`.

## Install

Choose **one** channel. Both examples use the same source-list file, so running the
other replaces the selected channel. Do not enable both feeds at once.

### Release

The release feed contains eligible published Cosmos releases. It remains empty
until the first eligible release has been built; use nightly while no release
index is available. See [APT channels](CHANNELS.md) for the publication rules.

```bash
echo 'deb [trusted=yes arch=arm64] https://opencentauri.github.io/oc-board-cosmos/release/trixie/arm64/ ./' \
  | sudo tee /etc/apt/sources.list.d/oc-board-cosmos.list
sudo apt update
sudo apt install cosmos
```

### Nightly

The nightly feed tracks Cosmos `main`.

```bash
echo 'deb [trusted=yes arch=arm64] https://opencentauri.github.io/oc-board-cosmos/nightly/trixie/arm64/ ./' \
  | sudo tee /etc/apt/sources.list.d/oc-board-cosmos.list
sudo apt update
sudo apt install cosmos
```

The archives are unsigned for now. `trusted=yes` is required.

Normal removal preserves configuration, generated files, and logs while removing auto-installed dependencies that are no longer needed:

```bash
sudo apt autoremove cosmos
```

To also purge Cosmos configuration, generated files, config backups, and Klippy/Moonraker logs:

```bash
sudo apt autoremove --purge cosmos
```

Purge removes `cosmos.conf` and `printer.cfg`; missing files are ignored. User G-code, third-party addons under `/etc/klipper/plugins`, and Moonraker database/history are preserved. Python packages marked manually installed or still required by another package are also retained.

## Configuration

The `cosmos` metapackage currently selects `cosmos-config-cb2`. The common
package creates `/etc/klipper/config/printer.cfg` from its template with `ucf`;
local changes default to being retained on upgrade and normal package removal,
but are deleted by purge.

Matching Cosmos on CC2, Klippy and Moonraker write logs under `/board-resource`;
`/etc/klipper/logs` is a symlink to that directory.

The `cosmos.conf` file controls the supported native settings: `ui.web_ui`
(default `fluidd`), `extras.elegoo_canvas`, camera resolution/FPS, and the Cosmos
Klipper macro settings. Canvas enablement includes its MCU, AFC, toolhead, lane,
and sensor configuration; disabling it removes that include. COSMOS SWUpdate,
screen selection/brightness, and `enclosed` are intentionally not exposed because
this APT-based host does not implement them.

Reboot to apply all changes, or restart only the affected service:

```bash
# Klipper macro settings and Canvas include changes:
sudo systemctl restart klipper
# Fluidd/Mainsail selection:
sudo systemctl restart moonraker
# Camera resolution/FPS:
sudo systemctl restart ustreamer
```

`FIRMWARE_RESTART` does not rerun the `cosmos.conf` generator; use the Klipper
service restart above for those changes.

On CB2, `RESET_USB` manually rebinds the USB controller. All USB devices
disconnect briefly, including any attached storage, cameras, and MCUs.

### Optional MCU protocol simulators

The `cosmos-klipper` package includes four manually started MCU protocol simulators. They
let Klippy/Moonraker exercise serial framing, firmware identification, real per-MCU
Kalico command dictionaries, configuration, reconnects, and deterministic ADC test
telemetry without MCUs attached.

The idle model returns synthetic normal values: about 25°C for 100k thermistors,
35°C for STM32 temperature sensors, TMC2209 register readback with no faults,
open endstops, zero fan RPM, filament present, and Canvas detection absent. It also
provides LIS2DW identity/configuration readback and unloaded HX711S bulk samples
at the production configuration's 71000-count per-channel tare.

These **do not emulate physical hardware**: heating, motion, homing, accelerometer
captures, load-cell force/filter dynamics, and Canvas filament/RFID behavior are not
modeled. Other unsupported response-producing commands fail explicitly. Keep real
heaters and motion disabled; reaching `ready` proves protocol/configuration
compatibility, not a safe or printable machine.

The fixed endpoints and firmware identities are:

- `/dev/sim-main`: OpenCentauri main board (STM32H723)
- `/dev/sim-hotend`: hotend board (STM32F401)
- `/dev/sim-bed`: bed board (STM32F401 UART)
- `/dev/sim-canvas`: Canvas board (STM32F401)

The services are static/manual-only. Installing or upgrading `cosmos-klipper` never starts
them, and they do not start at boot.

#### Start three or four simulators

For main + hotend + bed:

```bash
sudo systemctl start kalico-mcu-sim@main kalico-mcu-sim@hotend kalico-mcu-sim@bed
```

Add Canvas for the four-MCU setup:

```bash
sudo systemctl start kalico-mcu-sim@canvas
```

Verify that each service created its private PTY link:

```bash
for board in main hotend bed canvas; do
  printf '%-7s ' "$board"
  readlink "/dev/sim-$board" || true
done
```

Omit `canvas` from that loop for a three-MCU setup. Targets such as `/dev/pts/3`
are expected. The helper refuses to replace a real serial device or a non-simulator
symlink.

Each unit's startup journal also prints its matching `printer.cfg` override:

```bash
sudo journalctl -u kalico-mcu-sim@main -n 12 --no-pager
```

#### Configure Klippy

Edit `/etc/klipper/config/printer.cfg`. Update the existing MCU sections instead of
adding duplicate section names, and retain any other options already in those
sections. For three MCUs, omit the Canvas section.

```ini
[mcu]
serial: /dev/sim-main
restart_method: command

[mcu hotend]
serial: /dev/sim-hotend
restart_method: command
is_non_critical: true

[mcu bed]
serial: /dev/sim-bed
restart_method: command
baud: 250000
is_non_critical: true

# Optional fourth MCU; omit this section for main + hotend + bed only.
[mcu canvas]
serial: /dev/sim-canvas
restart_method: command
is_non_critical: true
```

`restart_method: command` is required for simulated firmware restart support.
Secondary MCUs are marked non-critical, but this does not guarantee startup when
a board required by the production configuration is absent. Start every MCU that
your configuration uses and check the logs below to confirm each one connected.
The bed baud rate matches the real bed-board configuration.

The packaged standalone examples are also available for inspection:

```bash
cat /usr/share/doc/klipper/examples/kalico-mcu-sim.cfg
cat /usr/share/doc/klipper/examples/kalico-mcu-sim-all.cfg
```

The first is a minimal primary-MCU test. The second is a complete four-MCU test
configuration using `kinematics: none`; it is an example, not a replacement for a
production printer configuration.

#### Start Klippy and verify readiness

Start or restart Klippy after the simulator services are running and the config has
been updated:

```bash
sudo systemctl restart klipper
sudo systemctl start moonraker
curl -fsS http://127.0.0.1/server/info | python3 -m json.tool
```

Wait until the JSON contains both:

```text
"klippy_connected": true
"klippy_state": "ready"
```

Even if Klippy reports `ready`, confirm that it configured all requested boards:

```bash
sudo grep -E "Loaded MCU|Configured MCU" /board-resource/klippy.log | tail -n 20
```

For four MCUs, the log must include `mcu`, `hotend`, `bed`, and `canvas`. If it does
not become ready, inspect the errors with:

```bash
sudo tail -n 100 /board-resource/klippy.log
sudo journalctl -u klipper -n 100 --no-pager
```

Klippy service restarts leave the simulator processes and PTYs running. A
`FIRMWARE_RESTART` resets each simulated MCU's configuration, reconnects using its
real dictionary, and returns to ready without restarting the simulator daemons:

```bash
curl -fsS -X POST \
  -H 'Content-Type: application/json' \
  -d '{}' \
  http://127.0.0.1/printer/firmware_restart
```

#### Stop and restore real hardware

Before returning to physical MCUs, restore their original `serial:` values in
`printer.cfg`. Then stop the simulators and restart Klippy:

```bash
sudo systemctl stop kalico-mcu-sim@main kalico-mcu-sim@hotend \
  kalico-mcu-sim@bed kalico-mcu-sim@canvas
sudo systemctl restart klipper
```

Stopping a unit removes only its `/dev/pts/*` simulator link. Do not leave Klippy
pointing at `/dev/sim-*` after stopping the corresponding service.

## Rebuilds

GitHub Actions polls `OpenCentauri/cosmos` `main` daily and also runs on `workflow_dispatch` and pushes to this repository. A publish is skipped only when both the recorded Cosmos SHA and a fingerprint of the packaging inputs are unchanged.

## CI sanity checks

Every nightly/release workflow invocation runs source-only checks before deciding whether a package build is needed. From the repository root:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 scripts/test-sanity.py source
```

When packages are built, the builder runs the complete Python suite against that build's selected Cosmos/Kalico sources and extracted simulator dictionaries, then audits the actual DEB payloads. A missing input, empty suite, failed test, or skipped test fails the build.

Before APT staging, a fresh offline container runs the configuration/remove/purge harness against those DEBs. This checks stale-ucf printer.cfg recovery, native settings generation, module presence/syntax, and owned-file cleanup while preserving user-data sentinels. It never runs on the host or a printer. A failed check prevents staging and publication.

To rerun only the lifecycle checks on an existing complete `out/` build:

```bash
docker run --rm --pull never --network none \
  -v "$PWD:/src:ro" \
  -e COSMOS_TEST_CONTAINER=1 \
  -e DEBIAN_FRONTEND=noninteractive \
  -w /src oc-board-cosmos-builder:local \
  bash /src/tests/test-cosmos-config-container.sh
```

Use the same builder image as the package build. Never invoke the lifecycle script directly on a host: it writes/removes files under `/etc`, `/usr`, `/var/lib/ucf`, and the resource directories inside its disposable container.

No-change polls run source checks only. These gates do not validate actual firmware flashing, physical hardware, printer readiness, full Moonraker startup, or a clean APT install/autoremove transaction.

## Build caches and offline rebuilds

Local builds persist compiler caches, pinned sources, download archives, and Cargo inputs under `~/.cache/oc-board-cosmos` by default. Set `CACHE_DIR` to override this location. GitHub restores the compiler/download/Cargo caches before building and saves a new snapshot only after a successful build.

Warm an exact local Cosmos checkout using a locally built arm64 builder image:

```bash
COSMOS_DIR="$PWD/../cosmos"
COSMOS_SHA=$(git -C "$COSMOS_DIR" rev-parse HEAD)
DOCKER_PULL=0 BUILDER_IMAGE=oc-board-cosmos-builder:local \
  COSMOS_DIR="$COSMOS_DIR" APT_CHANNEL=nightly PACKAGE_BUILD_NUMBER=0 \
  bash scripts/build-debs.sh "$COSMOS_SHA"
```

Then rebuild the same pin without network access:

```bash
COSMOS_DIR="$PWD/../cosmos"
COSMOS_SHA=$(git -C "$COSMOS_DIR" rev-parse HEAD)
OFFLINE=1 BUILDER_IMAGE=oc-board-cosmos-builder:local \
  COSMOS_DIR="$COSMOS_DIR" APT_CHANNEL=nightly PACKAGE_BUILD_NUMBER=0 \
  bash scripts/build-debs.sh "$COSMOS_SHA"
```

Offline mode runs the package container with `--network none` and fails if any required source or download was not cached by an earlier online build. Rebuilding the builder image itself still requires network access unless its base image and APT inputs are managed separately.

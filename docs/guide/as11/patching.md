# Building Air11 firmware

Airbreak is built from an unmodified Air11 firmware image, normally
the backup of your device. The build patches the model definition
(`CONF`) and the application (`APPL`) with the features you select
and, depending on the input, extends or replaces the bootloader. To
pick patches in a window instead of the terminal, use
[AirBreaker](../airbreaker.md).

## Contents

- [Prerequisites](#prerequisites)
- [Input file](#input-file)
- [What each patch does](#what-each-patch-does)
  - [Therapy unlocks](#therapy-unlocks)
  - [Therapy modifications](#therapy-modifications)
  - [Therapy data and reporting](#therapy-data-and-reporting)
  - [Connectivity and control](#connectivity-and-control)
  - [Quality of life](#quality-of-life)
  - [Miscellaneous](#miscellaneous)
- [Selecting patches](#selecting-patches)
- [Build](#build)
  - [Without make](#without-make)

## Prerequisites

The build needs Git, GNU Make, Python 3.10 or later with the
`cryptography` package and the Arm GNU Toolchain (`arm-none-eabi`). The
[Windows](../wsl_setup.md) and [macOS](../macos_setup.md) setup guides
install them. On Debian or Ubuntu, install them and clone the
repository:

```bash
sudo apt install git make gcc-arm-none-eabi binutils-arm-none-eabi python3-cryptography
git clone https://github.com/m-kozlowski/airbreak-plus.git
cd airbreak-plus
```

Run the build from the repository root. The first build downloads the
pinned bootloader components, so it needs an internet connection.

## Input file

`make` reads `as11.bin` from the repository root or, if there is no
`as11.bin`, `as11-apcx.bin`, the backup without the bootloader. It
prints which file it used. To build from a file with another name or
location, add `AS11_FIRMWARE=PATH` to the `make` command.

The input must be unmodified. To check a file, run
`python3 python/resmed_image.py info FILE`. The `Boot:` line shows its
bootloader, and every CRC should read `ok`.

A full CAN backup of a device with the fgbl-service extension already
contains a patched bootloader. Build from an
[original image](service_dump.md#rebuild-an-original-image) instead,
rebuilt with the factory bootloader from the reference image.

An image from another device works if it is an unmodified 2 MiB image
with bootloader 1.1.0. The repository does not distribute firmware, so
such an image has to come from you.

## What each patch does

The Default column shows whether `make as11` includes a patch. Each
name links to more detail in [Features](features.md).

### Therapy unlocks

| Patch | What it does | Default | Switch |
|---|---|---|---|
| [Unlock features](features.md#supported-therapy-modes) | Makes all therapy modes available and their settings editable in the clinical menu | on | `--patch-unlock-features` |
| [ASV pressure-support range](features.md#asv-pressure-support-range) | Removes the stock 5 cmH2O minimum gap between minimum and maximum pressure support in ASV and ASVAuto | on | `--patch-asv-ps-range` |

### Therapy modifications

| Patch | What it does | Default | Switch |
|---|---|---|---|
| [ASV backup rate](features.md#asv-backup-rate) | Adds a Backup Rate setting in ASV and ASVAuto. `Off` stops automatic backup breaths, `On` keeps the stock behavior | on | `--patch-asv-backup-rate` |
| [Therapy screen](features.md#therapy-screen) | Adds leak, minute ventilation, respiratory rate, tidal volume and I:E ratio to the CPAP and AutoSet therapy screens, and inspiratory time in ASV and ASVAuto | on | `--patch-therapy-screen` |
| [Therapy View](features.md#therapy-screen) | Adds a Therapy View setting that chooses the therapy screen layout | on | `--patch-therapy-screen-style` |
| [FlowWave](features.md#therapy-screen) | Shows live flow and mask pressure graphs in the Flow view. Needs custom settings and replaces Reminders | off | `--patch-flow-wave` |
| [Custom settings](features.md#custom-settings) | Adds the menu settings that ASV backup rate, header clock and Therapy View use. Backup Rate and Clock take the place of Reminders | on | `--patch-custom-settings` |

### Therapy data and reporting

| Patch | What it does | Default | Switch |
|---|---|---|---|
| [EDF superset](features.md#edf-recording) | Records all available signals to the SD card in every therapy mode, so switching modes does not drop data | on | `--patch-edf-superset` |
| [Variant reporting](features.md#variant-reporting) | Reports a device variant that matches the therapy mode, so myAir accepts the data | on | `--patch-vid-spoof` |

### Connectivity and control

| Patch | What it does | Default | Switch |
|---|---|---|---|
| [RPC profile visibility](features.md#remote-access) | Makes the additional therapy and feature settings visible to tools that connect over Bluetooth or CAN | on | `--patch-rpc-json-profile-visibility` |
| [RPC permissions](features.md#remote-access) | Allows setting the clock, installing updates and restarting the device over paired Bluetooth, and lets tools read and change Warmup. [Bluetooth updates](flashing.md#bluetooth-updates) rely on it | on | `--patch-rpc-permissions` |
| [Time zone](features.md#time-zone) | Allows changing the time zone without erasing therapy data | on | `--patch-timezone-write` |
| [PLX oximeter compatibility](features.md#plx-oximeter-compatibility-optional) | Works around pairing and measurement problems with some Bluetooth pulse oximeters. Experimental | off | `--patch-ble-oxi-fallback` |
| [Cloud updates](features.md#cloud-updates-optional) | Stops the device from installing firmware updates pushed over the cellular network. Modem and alarm-module updates are not affected | off | `--patch-cloud-firmware-change` |
| [Cellular downloads](features.md#cellular-downloads-optional) | Adds a command that downloads a file from a URL over the cellular modem | off | `--patch-cellular-download` |

> [!NOTE]
> The default build still installs firmware updates that ResMed pushes
> over the cellular network, and such an update replaces Airbreak. To
> block them, add `--patch-cloud-firmware-change y`.

### Quality of life

| Patch | What it does | Default | Switch |
|---|---|---|---|
| [Languages](features.md#languages-and-defaults) | Makes all languages in the firmware selectable | on | `--patch-unlock-languages` |
| [Defaults](features.md#languages-and-defaults) | Changes the factory defaults of selected settings, such as patient access to ramp and pressure relief. Values already saved on the device stay | on | `--patch-defaults` |
| [Header clock](features.md#header-clock) | Shows the time in the header and, during therapy, the time and usage time. Turn it on with Clock under Configuration in the clinical menu | on | `--patch-header-clock` |
| [Screen keep-awake](features.md#screen-keep-awake) | A three-finger hold for two seconds keeps the display on until the device restarts. Firmware 8.4 or later | on | `--patch-screen-keep-awake` |
| [Backlight](#selecting-patches) | Sets the automatic brightness levels and thresholds | off | `--patch-backlight` |
| [Faster menu scrolling](features.md#faster-menu-scrolling-optional) | Scrolls menus 50% faster | off | `--patch-scroll-animation` |
| [Startup logo](features.md#startup-logo-optional) | Chooses the logo shown at startup | off | `--patch-startup-logo` |
| [Sensitivity graphic](features.md#sensitivity-split-screen-optional) | Shows a picture next to the Trigger and Cycle choices | off | `--patch-sensitivity-split-screen` |
| Airplane-mode reminder | Removes the reminder about airplane mode in standby | on | `--patch-airplane-reminder` |
| [Design-life message](features.md#device-design-life-message) | Removes the "Your device has reached its design life" message. The runtime counter keeps counting | on | `--patch-motor-nagscreen` |

### Miscellaneous

| Patch | What it does | Default | Switch |
|---|---|---|---|
| [Build information](features.md#build-information) | Lets tools read the Airbreak version and the installed patches | on | `--patch-airbreak-info` |
| [fgbl-service](features.md#fgbl-service) | Adds a service mode to the factory 1.1.0 bootloader for backups and installation over CAN. Applies only to a full image with that bootloader | on | `--patch-fgbl-service` |

## Selecting patches

Each switch takes `y` or `n`. Put the switches you want to change in
`AIR11_PATCH_ARGS`, and every other patch keeps its default setting.
Some patches also take options, which go in the same place and apply
only when the patch is on. This build adds the AirSense 11 startup logo
and leaves out the header clock:

```bash
make as11 AIR11_PATCH_ARGS='--patch-startup-logo y --startup-logo 1 --patch-header-clock n'
```

| Option | Patch | Values | Default |
|---|---|---|---|
| `--startup-logo` | Startup logo | `0` none, `1` AirSense 11, `2` AirCurve 11, `3` Lumis 11, `4` ResMed | `4` |
| `--header-clock-usage` | Header clock | `PPD` shows mask use since the last noon, `PUD` only the current mask-on period | `PPD` |
| `--cloud-firmware-change-mode` | Cloud updates | `metadata` keeps only the update details, `stage` also downloads and verifies the file without installing it | `metadata` |
| `--rpc-permission` | RPC permissions | Allows or blocks one command or setting and can be repeated. See [RPC permission selectors](../../as11/rpc_protocol.md#rpc-permission-selectors) | built-in rules |
| `--backlight-threshold-low` | Backlight | `0` to `255`. Dim mode is selected below this `AmbientLight` value | `10` |
| `--backlight-threshold-high` | Backlight | `0` to `255`. Bright mode is selected at or above this `AmbientLight` value | `19` |
| `--backlight-low` | Backlight | `0` to `100`. Dim brightness, in percent | `20` |
| `--backlight-high` | Backlight | `0` to `100`. Bright brightness, in percent | `100` |
| `--backlight-delay-ms` | Backlight | `0` to `65534`. How long the light level has to call for the other mode before the brightness changes, in ms | `3000` |

Between the two backlight thresholds, the device keeps its previous
mode. On firmware 8.4.0 and later, the screen also has to be idle for
more than 10 seconds before it dims.

To keep a selection for later builds, save it as a preset in
[AirBreaker](../airbreaker.md) or put it in `patch-airsense-s11.config`.
A preset called `night` is then used with
`AIR11_PATCH_ARGS='--preset night'`, and switches given on the command
line override it. [Patch options](../../patch_options.md) describes
where the files live and in which order settings apply.

## Build

With the input in place, run:

```bash
make as11
```

`make` applies the [default patches](#what-each-patch-does) and any changes from
`AIR11_PATCH_ARGS`, and writes the result to `build/as11-patched.bin` in
the same format as the input: a full 2 MiB image stays full, and a
backup without the bootloader stays without it. A full image with the
factory 1.1.0 bootloader also gets the
[fgbl-service extension](features.md#fgbl-service).

If you install over SWD and the device should run OpenFGBL afterwards,
add `OPENFGBL=1`. With the factory 2.1.0 bootloader this is always the
case. The result is then a full 2 MiB image with OpenFGBL in place of
the factory bootloader:

```bash
make as11 OPENFGBL=1
```

For the same build in [AirBreaker](../airbreaker.md#building-a-firmware-image),
tick **Build with OpenFGBL** and untick the factory bootloader patches
under **Miscellaneous**. The first build with OpenFGBL asks you to
accept its [license](openfgbl.md#build).

Over CAN or Bluetooth the installed bootloader stays as it is, so plain
`make as11` is enough there.

The console shows one line for each patch, and `make.log` holds the
full log of the last build. Add `V=1` to see the full log in the
terminal as well. For an input with OpenFGBL or without a bootloader,
the line `patch-fgbl-service [SKIP]` is expected, because there is no
factory bootloader to extend. A patch that you switch on explicitly
stops the build instead of being skipped, so in AirBreaker or a preset,
switch fgbl-service off for such inputs.

### Without make

To run the patcher yourself, build the payloads first and then give the
patcher the input, the output and the switches. `--all-patches n`
starts from no patches instead of the default set, so this builds an
image with only the feature unlocks and the SD-card recording:

```bash
make as11-binaries
python3 python/patch-airsense-s11.py as11.bin build/as11-minimal.bin PATCH --all-patches n --patch-unlock-features y --patch-edf-superset y
```

## Next

[Install the patched image](flashing.md).

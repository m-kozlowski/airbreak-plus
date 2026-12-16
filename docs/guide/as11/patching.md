# Air11 Patching

Use the Air11 patcher to build a firmware image with the features you want.

## Firmware Image

For a first installation, [check the installed bootloader](flashing.md#check-the-installed-bootloader)
before building. A successful build alone cannot tell you whether the
device will start with the patched firmware.

The examples use a complete, unmodified 2 MiB Air11 image from
[SWD](openocd.md#dump-the-firmware), a [CAN firmware dump](service_dump.md)
or another source. The patcher also accepts a 1920 KiB backup without
the bootloader and skips bootloader patches for that file.

The repository does not distribute firmware images or patched builds. Retain
an unmodified firmware dump for recovery.

Using firmware from a different release or model can change which model
the device reports and may reset saved settings or sleep data on first boot.

## Prerequisites

- an unmodified Air11 firmware image (`as11.bin` by default)
- Git
- Python 3.10 or newer
- GNU Make
- `arm-none-eabi-gcc`, linker, and objcopy

Build from a Git clone of Airbreak. Make automatically downloads the pinned
revision of `fgbl-service-core` if it is missing locally.

## Standard Build

```bash
make as11
```

The patched firmware is saved as:

```text
build/as11-patched.bin
```

The console shows compact patch status by default. A verbose transcript of the
latest build is written to `make.log`; use `make as11 V=1` to also show it on
the console.

To use different paths:

```bash
make as11 AS11_FIRMWARE=/path/to/original.bin \
    AS11_PATCHED=build/my-as11-patched.bin
```

To build a full image with [OpenFGBL](openfgbl.md#full-firmware-image)
and patch it in one step, use `make as11 OPENFGBL=1`.

## What Each Patch Does

### Therapy Unlocks

| Patch | What it does | Switch |
|-------|--------------|--------|
| Unlock features | Enables additional supported therapy modes and settings and makes them editable in the clinical menu | `--patch-unlock-features` |
| Unlock ASV PS range | Removes the stock 5 cmH2O separation between minimum and maximum pressure support in ASV and ASVAuto | `--patch-asv-ps-range` |

### Therapy Modifications

| Patch | What it does | Switch |
|-------|--------------|--------|
| ASV backup rate | Allows automatic backup breaths to be disabled in ASV and ASVAuto; the Backup Rate setting controls the behavior | `--patch-asv-backup-rate` |
| Therapy screen | Shows additional respiratory statistics in CPAP, AutoSet, AutoSet For Her, ASV, and ASVAuto | `--patch-therapy-screen` |
| Therapy-screen style | Lets you choose and save the therapy-screen layout | `--patch-therapy-screen-style` |
| [FlowWave](features.md#therapy-screen) (optional) | Shows live breathing flow and mask pressure in the Flow view; requires custom settings | `--patch-flow-wave` |
| [Custom settings](../../as11/custom_settings.md) | Adds clinical-menu settings used by other patches and preserves their values across restarts | `--patch-custom-settings` |

### Therapy Data and Reporting

| Patch | What it does | Switch |
|-------|--------------|--------|
| EDF superset | Adds all supported signals to SD-card therapy files, including signals used by unlocked modes | `--patch-edf-superset` |
| VID spoof | Reports the mapped AirSense or AirCurve variant when therapy mode changes | `--patch-vid-spoof` |

### Connectivity and Control

| Patch | What it does | Switch |
|-------|--------------|--------|
| RPC profile visibility | Makes additional therapy and feature settings visible to compatible tools | `--patch-rpc-json-profile-visibility` |
| [RPC permissions](features.md#remote-access) | Controls which commands and settings tools can access over each connection | `--patch-rpc-permissions` |
| [PLX oximeter compatibility](features.md#plx-oximeter-compatibility-optional) (optional) | Works around pairing and measurement-status incompatibilities in Bluetooth PLX pulse oximeters | `--patch-ble-oxi-fallback` |
| Cloud firmware changes | Retains cellular flow-generator updates without installing them | `--patch-cloud-firmware-change` |
| [Cellular downloads](features.md#cellular-downloads-optional) (optional) | Downloads a supplied HTTP URL through the cellular modem into firmware-update storage | `--patch-cellular-download` |
| Time-zone write | Allows the time zone to be changed through RPC or the device menu after therapy history exists | `--patch-timezone-write` |

### Quality of Life

| Patch | What it does | Switch |
|-------|--------------|--------|
| Unlock languages | Enables all configured language choices | `--patch-unlock-languages` |
| Defaults | Changes the initial values of selected settings without replacing values already saved on the device | `--patch-defaults` |
| Header clock | Shows local time and usage time in the header during therapy | `--patch-header-clock` |
| Screen keep-awake | Uses a three-finger hold to toggle whether inactivity turns off the display | `--patch-screen-keep-awake` |
| Backlight (optional) | Sets ambient-light thresholds, LCD brightness levels, and response delay at build time | `--patch-backlight` |
| [Faster menu scrolling](features.md#faster-menu-scrolling-optional) (optional) | Shortens menu scrolling by increasing the animation step by 50% | `--patch-scroll-animation` |
| Startup logo (optional) | Selects the logo shown when the device starts | `--patch-startup-logo` |
| Sensitivity split screen (optional) | Shows a graphic beside Trigger/Cycle sensitivity choices in supported modes | `--patch-sensitivity-split-screen` |
| Motor nag removal | Removes the design-life warning while preserving the runtime counter | `--patch-motor-nagscreen` |
| Airplane-mode reminder | Removes the automatic airplane-mode reminder | `--patch-airplane-reminder` |

### Miscellaneous

| Patch | What it does | Switch |
|-------|--------------|--------|
| [Runtime identity](../../as11/patch_airbreak_info.md) | Exposes the Airbreak version and installed changes through RPC | `--patch-airbreak-info` |
| [fgbl-service](#fgbl-service) | Lets you back up and restore firmware and device data over CAN | `--patch-fgbl-service` |

See [Features](features.md) for additional behavior details.

## Selecting Patches

Most switches use `y` to enable a patch or `n` to disable it. For example, to enable only
feature unlocks and expanded SD-card recording:

```bash
python3 python/patch-airsense-s11.py \
    as11.bin build/as11-minimal.bin PATCH \
    --all-patches n \
    --patch-unlock-features y \
    --patch-edf-superset y
```

When building through Make, options can also be passed with `AIR11_PATCH_ARGS`,
or with `PATCH_ARGS` when `AIR11_PATCH_ARGS` is not set.
See [patch options](../../patch_options.md) for examples and saved preferences.

`--startup-logo` selects the logo of `--patch-startup-logo`: `0` Off,
`1` AirSense 11, `2` AirCurve 11, `3` Lumis 11, or `4` ResMed (default).

For example, add both optional patches to the standard build:

```bash
make as11 AIR11_PATCH_ARGS='--patch-startup-logo y --patch-sensitivity-split-screen y'
```

## Backlight

Enable `--patch-backlight y` to configure automatic brightness when building
the image:

| Option | Range | Default | Meaning |
|--------|-------|---------|---------|
| `--backlight-threshold-low` | 0..255 | 10 | Dim mode is selected below this `AmbientLight` value |
| `--backlight-threshold-high` | 0..255 | 19 | Bright mode is selected at or above this `AmbientLight` value |
| `--backlight-low` | 0..100 | 20 | Dim LCD brightness, in percent |
| `--backlight-high` | 0..100 | 100 | Bright LCD brightness, in percent |
| `--backlight-delay-ms` | 0..65534 | 3000 | Time the requested ambient mode must differ from the current mode before switching, in ms |

Between the thresholds, the device holds the previous mode.
On firmware 8.4.0 and later, the screen also needs more than 10 seconds
of inactivity before it dims.

For example, use 10%/80% LCD brightness, ambient thresholds of 5/30, and a
one-second response delay:

```bash
make as11 AIR11_PATCH_ARGS='--patch-backlight y --backlight-threshold-low 5 --backlight-threshold-high 30 --backlight-low 10 --backlight-high 80 --backlight-delay-ms 1000'
```

## fgbl-service

If your device runs [OpenFGBL](openfgbl.md), it already has fgbl-service.

The standard build includes the [fgbl-service extension](features.md#fgbl-service)
when the input file contains a supported bootloader. If the stock
bootloader checks firmware signatures at startup, the patched bootloader
does not enforce those checks.

SWD installs fgbl-service only if it can write the patched bootloader.
The default CAN update keeps the existing bootloader. To install
fgbl-service over CAN, [check the installed bootloader](flashing.md#check-the-installed-bootloader)
and follow [Prepare the bootloader](service_dump.md#prepare-the-bootloader).

See [Enter service mode](service_dump.md#enter-service-mode) and
[as11_flash service](../../tools/as11_flash.md#fgbl-service) for
the CAN and AirCANnect commands.

## Next

- [Flashing](flashing.md)

# Air11 patch features

The default Air11 build includes the features below, except those
marked optional. See [Selecting patches](patching.md#selecting-patches)
to change the selection.

## Contents

- [Therapy unlocks](#therapy-unlocks)
  - [Supported therapy modes](#supported-therapy-modes)
  - [ASV pressure-support range](#asv-pressure-support-range)
- [Therapy modifications](#therapy-modifications)
  - [ASV backup rate](#asv-backup-rate)
  - [Therapy screen](#therapy-screen)
  - [Custom settings](#custom-settings)
- [Therapy data and reporting](#therapy-data-and-reporting)
  - [EDF recording](#edf-recording)
  - [Variant reporting](#variant-reporting)
- [Connectivity and control](#connectivity-and-control)
  - [Remote access](#remote-access)
  - [Time zone](#time-zone)
  - [PLX oximeter compatibility (optional)](#plx-oximeter-compatibility-optional)
  - [Cloud updates (optional)](#cloud-updates-optional)
  - [Cellular downloads (optional)](#cellular-downloads-optional)
- [Quality of life](#quality-of-life)
  - [Languages and defaults](#languages-and-defaults)
  - [Header clock](#header-clock)
  - [Screen keep-awake](#screen-keep-awake)
  - [Faster menu scrolling (optional)](#faster-menu-scrolling-optional)
  - [Startup logo (optional)](#startup-logo-optional)
  - [Sensitivity split screen (optional)](#sensitivity-split-screen-optional)
  - [Device design-life message](#device-design-life-message)
- [Miscellaneous](#miscellaneous)
  - [Build information](#build-information)
  - [fgbl-service](#fgbl-service)

## Therapy unlocks

### Supported therapy modes

The mode and clinical-setting patch exposes:

- CPAP
- AutoSet
- AutoSet for Her
- S
- ST
- T
- VAuto
- ASV
- ASVAuto
- iVAPS
- PAC

Mode-specific pressure, timing, trigger, cycle, and comfort settings are made
editable where the firmware provides a supported setting path.

### ASV pressure-support range

In ASV and ASVAuto, you can set minimum and maximum pressure support less
than 5 cmH2O apart.

## Therapy modifications

### ASV backup rate

The ASV backup-rate patch adds a persistent `Backup Rate` control to the
clinical therapy settings in ASV and ASVAuto. `On` preserves stock behavior
and `Off` suppresses backup breaths. The default is `On`.

### Therapy screen

The therapy-screen patch adds leak, minute ventilation, respiratory rate,
tidal volume, and I:E ratio to the CPAP, AutoSet, and AutoSet for Her therapy
screens. It also adds inspiratory time to ASV and ASVAuto.

The separate `therapy-screen-style patch` adds `Therapy View` under Configuration,
with `Simple`, `Pressure`, `Flow`, and `Auto` choices. `Auto` shows `Simple`
in CPAP, AutoSet, and AutoSet for Her, and `Pressure` in all other modes.

With the optional FlowWave patch, `Flow` shows the last 12 seconds of breathing
flow and mask pressure, with the current pressure in the upper-left corner.
The graph makes room when you expand the statistics. This patch requires
custom settings and replaces Reminders.
Without FlowWave, selecting `Flow` displays the Simple screen.

### Custom settings

The custom-settings patch adds the `Backup Rate` and `Clock` menu controls
used by the corresponding patches, and the `Therapy View` selector. Their
values are saved across restarts. Backup Rate and Clock replace the stock
Reminders feature; Therapy View preserves it when used on its own.

## Therapy data and reporting

### EDF recording

Stock Air11 variants and therapy modes record different subsets of the
available EDF data. The patch enables a common recording superset so switching
therapy mode does not remove data that the firmware is able to record.

The files remain standard EDF files on the SD card. Signals not used or
produced by the active therapy mode or connected hardware may remain empty or
zero, and the additional channels can make the files slightly larger.

Signal layouts are documented in the
[Air11 EDF Signal Reference](../../as11/edf_signals.md).

### Variant reporting

When you save a therapy mode, the device reports the matching AirSense or
AirCurve variant in EDF files and cloud reports, if a mapping is known for
that mode.

## Connectivity and control

### Remote access

The remote-access patches expose additional therapy and feature settings to
compatible tools. They can make selected commands available over connections
where the stock firmware blocks them. By default, this includes `SetDateTime`
and `ApplyUpgrade` over paired Bluetooth, allowing the date and time to be set
and firmware to be updated without extracting the device OTA key. `ResetDevice`
is also enabled for remote restarts. Commands can also be blocked on selected
direct-control connections.

Selected device settings can also be made available for remote reading or
writing. By default, this includes Warmup, which preheats the humidifier before
therapy.

### Time zone

The time-zone patch allows the configured time zone to be changed without
erasing patient data.

### PLX oximeter compatibility (optional)

Works around pairing and measurement-status incompatibilities in Bluetooth
PLX pulse oximeters, such as the ChoiceMMed MD300C208S sold as Medisana PM100
Connect. This patch is experimental.

### Cloud updates (optional)

An optional cloud-update patch prevents flow-generator updates received from
the cellular service from being installed. By default, it records the update
details without downloading the file. It can instead download and retain the
file for inspection without installing it. Modem and alarm-module updates are
unaffected.

### Cellular downloads (optional)

The [AirbreakDownload](../../as11/patch_cellular_download.md) RPC object
downloads a file from an HTTP URL over the cellular modem into firmware-update
storage. The patch is disabled by default.

## Quality of life

### Languages and defaults

The language patch enables the configured language set. The default patch
changes firmware defaults for selected patient and device settings, including
patient access to ramp and pressure relief.

Persisted settings can take precedence over firmware defaults on an existing
device. A default patch is not a command to overwrite every current setting.

### Header clock

The home screen header shows local time. During therapy, the header shows
local time and usage time side by side.

Usage time is the total hours and minutes of mask use since the last local
noon, including earlier sessions. Build with `--header-clock-usage PUD` to
show only the current mask-on interval.

To enable the feature, turn on `Clock` under Configuration in the clinical
menu. The default is `Off`.

### Screen keep-awake

Hold three fingers on the screen for two seconds to prevent inactivity from
turning off the display. Repeat the gesture to restore normal behavior. The
display pulses when keep-awake is enabled and fades out when it is disabled.
The setting lasts until the device restarts. Requires firmware 8.4 or later.

### Faster menu scrolling (optional)

`--patch-scroll-animation y` shortens menu scrolling by increasing the animation
step by 50%.

### Startup logo (optional)

Choose the startup logo when building the image: AirSense 11, AirCurve 11,
Lumis 11, ResMed, or none. The first startup after flashing can still show the
previous logo; the next startup uses the new selection. If splash-screen
display has been disabled on the device, it remains disabled.

### Sensitivity split screen (optional)

Adds a graphic beside the choice list when editing Trigger or Cycle in the
clinical therapy settings. Trigger uses this layout in CPAP, S, ST, iVAPS,
and PAC; Cycle in S, ST, and iVAPS. VAuto keeps its existing editors.
The patch changes presentation, not sensitivity values or therapy behavior.

### Device design-life message

The motor patch suppresses the "Your device has reached its design life"
message shown when accumulated runtime reaches its firmware threshold. The
stored runtime counter continues to track device usage.

## Miscellaneous

### Build information

The build-information patch exposes the Airbreak version, patch results, and
custom-setting assignments through RPC `Get AirbreakInfo`. Compatible tools
can use this information to identify the installed modifications.

See [AirbreakInfo](../../as11/patch_airbreak_info.md) for the reported fields.

### fgbl-service

Stock Air11 bootloaders can receive updates over CAN but cannot send a
copy of the firmware back to your computer. The fgbl-service extension
lets you back up and restore both the firmware and the data on the
separate memory chip over CAN, even when the device cannot start normally.

Airbreak adds fgbl-service by patching the stock bootloader.
If your device runs [OpenFGBL](openfgbl.md), a drop-in replacement for the
stock Air11 bootloader, you already have fgbl-service.

See [CAN backup](service_dump.md) to install the patch without
opening the case and to back up the device.

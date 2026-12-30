# General Features

The standard `build/stm32-patched.bin` image includes the features below,
except those marked optional. `build/stm32-plus.bin` also includes Fall Time,
ST iBR, and iVAPS AutoEPAP. See
[Selecting patches](../patching.md#selecting-patches) to change the selection.

## Contents

- [Therapy unlocks](#therapy-unlocks)
  - [All Therapy Modes](#all-therapy-modes)
  - [Clinical Settings and Pressure Range](#clinical-settings-and-pressure-range)
- [Therapy modifications](#therapy-modifications)
  - [Fall Time](#fall-time)
  - [ST iBR](#st-ibr)
  - [iVAPS AutoEPAP](#ivaps-autoepap)
  - [Learn Targets](#learn-targets)
- [Humidification](#humidification)
  - [Target Humidity](#target-humidity)
  - [Humid Start](#humid-start)
- [Display](#display)
  - [Therapy Screen](#therapy-screen)
  - [Header Clock](#header-clock)
  - [Keep Backlight](#keep-backlight)
  - [Motor Runtime Warning](#motor-runtime-warning)
- [Recording and reporting](#recording-and-reporting)
  - [EDF Recording](#edf-recording)
  - [myAir Cloud Compatibility](#myair-cloud-compatibility)
- [Hardware](#hardware)
  - [Replacement LCD Driver](#replacement-lcd-driver)

## Therapy unlocks

### All Therapy Modes

Stock firmware lists only the modes sold with a particular model. This patch
enables all of them: CPAP, AutoSet, APAP, S, ST, T, VAuto, ASV, ASVAuto, iVAPS,
PAC, and AutoSet for Her.

<p align="center">
  <img src="../../images/unlocked-therapy-modes-1.png" alt="Unlocked therapy modes, first page" width="220">
  <img src="../../images/unlocked-therapy-modes-2.png" alt="Unlocked therapy modes, second page" width="220">
</p>

It also enables snore and flow-limitation signals, central and obstructive
apnea classification, event history, and event indexes.

### Clinical Settings and Pressure Range

The clinical menu includes the settings of all unlocked modes. Pressures can be
set from 1.0 to 30.0 cmH2O.

In ASV and ASVAuto, pressure support can be set from 0 to 25 cmH2O, and Min PS
can equal Max PS.

<p align="center">
  <img src="../../images/unlocked-pressure-ranges.png" alt="Unlocked ASVAuto pressure ranges" width="240">
</p>

## Therapy modifications

### Fall Time

This optional patch adjusts the stock pressure transition from IPAP to EPAP
in S, ST, T, PAC, and iVAPS. Longer times make the pressure fall more gradually.
S/ST/T/PAC use a linear fall; iVAPS retains its curved pressure transition.

It requires custom settings, which add to clinical **Therapy**:

| Setting | UART | Values | Default |
|---------|------|--------|---------|
| Fall Time | RCW | 100-900 ms, step 50 ms | 100 ms |

In S, turn Easy-Breathe Off to use Fall Time. In S/ST/T/PAC,
[Square Wave](squarewave.md) supplies its own pressure waveform; turn it Off to
use Fall Time.

### ST iBR

This optional patch adds adaptive backup timing in ST. With **iBR Off**,
the existing **Backup Rate** (`RRT`) sets the fixed backup frequency. With
**iBR On**, the same setting supplies the target rate for adaptive backup.

After a spontaneous breath, the machine allows up to 1.5 times the target breath
period before delivering a timed breath. Successive timed breaths shorten this
period toward the target: approximately 1.5, 1.375, 1.25, 1.125, then 1 times the
target period. A spontaneous trigger restarts this sequence.

It requires custom settings, which add to clinical **Therapy**:

| Setting | UART | Values | Default |
|---------|------|--------|---------|
| iBR | RXW | Off, On | Off |

### iVAPS AutoEPAP

This optional patch adds Lumis-style automatic EPAP adjustment to iVAPS.

AutoEPAP raises EPAP in response to inspiratory flow shape and sustained
reductions in flow, then gradually lowers it when those responses subside.
The existing iVAPS controller continues to adjust pressure support toward
Target Va.

With custom settings, clinical **Therapy** contains:

| Setting | UART | Values | Default |
|---------|------|--------|---------|
| AutoEPAP | RSA | Off, On | Off |
| Min EPAP | RDF | iVAPS EPAP range, step 0.2 cmH2O | 5.0 cmH2O |
| Max EPAP | RDM | iVAPS EPAP range, step 0.2 cmH2O | 15.0 cmH2O |

With AutoEPAP On, Min/Max EPAP replace the fixed EPAP setting in the menu.

### Learn Targets

This patch calculates **Target Pt Rate** and **Target Va** for iVAPS from
breathing during a 20-minute learning session.

With custom settings, **Learn Targets** appears in clinical **Therapy**.
Set **Height** for the person being measured before starting. When learning
finishes, review **Targets Learnt** and choose **Accept** to use the results.
Use **Stop Learning** to cancel the session.

During learning, the device uses the fixed **EPAP** setting even if AutoEPAP
is On.

## Humidification

### Target Humidity

The humidifier calculates how much moisture the air should carry, subtracts the
moisture already in the room air, and sets the heater power for the current
airflow. Stock firmware aims for 85% relative humidity at a reference
temperature. This patch makes that percentage adjustable.

With a heated tube, the reference is:

| Climate Control | Tube Temperature | Reference temperature |
|-----------------|------------------|-----------------------|
| Auto | Auto | 27 °C |
| Auto | Selected temperature | Measured tube temperature |
| Manual | Any | Set by Humidity Level |

While the tube warms up, Auto with Tube Temperature on Auto requests the moisture
for 27 °C from the start. With 27 °C selected, the request rises with the tube
temperature.

Without a heated tube, Humidity Level always sets the reference. The levels
correspond to:

| Humidity Level | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|----------------|---|---|---|---|---|---|---|---|
| Heated tube, °C | 16 | 21 | 24 | 27 | 30 | 33 | 35 | 37 |
| Other tubes, °C | 13 | 15 | 17 | 19 | 23 | 27 | 30 | 35 |

In Manual, Target RH scales the moisture requested at every level. For example,
level 4 with a heated tube requests 18 mg/L at 70%, 22 mg/L at 85%, and 26 mg/L
at 100%.

At 100% the air is saturated at the reference temperature, so any cooling below
it causes condensation.

With custom settings, clinical **Comfort** contains:

| Setting | UART | Values | Default |
|---------|------|--------|---------|
| Target RH (%) | RCH | 70-100%, step 1% | 85% |

`--target-rh` changes the default. Without custom settings, it sets the fixed
target.

### Humid Start

This optional patch holds the heated tube back at the start of therapy
until the humidifier has warmed the water, so the air reaches the target
humidity sooner. It has no menu setting. See [Humid Start](humid_start.md).

## Display

### Therapy Screen

This patch adds a choice of pressure display and live traces to the
therapy screen. With custom settings, clinical **Options** contains:

| Setting | UART | Values | Default |
|---------|------|--------|---------|
| Therapy scr. | RXH | Auto, Simple, Bar, Auto+Graph, Simple+Graph, Bar+Graph | Bar |

- **Simple** shows a round pressure indicator.
- **Bar** shows a pressure bar.
- **Auto** selects Simple in CPAP, AutoSet, APAP, and AutoSet for Her, and Bar in
  the other modes.
- **+Graph** adds live flow and pressure traces.

The patch also enables both data pages of the therapy screen:

- SpO2, pulse, leak, RR, MV, Vt, Va, target Va, and target MV
- trigger and cycle type, Ti Min, Ti Max, I:E, Ti, and the percentages of
  spontaneous triggers and cycles

### Header Clock

This patch can replace the Home and active therapy-screen titles with the device
time in 24-hour `HH:MM` format. With custom settings, clinical **Options**
contains:

| Setting | UART | Values | Default |
|---------|------|--------|---------|
| Clock | RXF | Off, On | Off |

### Keep Backlight

Hold the dial for three seconds to toggle screen keep-awake.
Home and dial illumination blink once when enabled and twice when disabled.
The switch works during therapy and in standby, and starts Off after reboot.

### Motor Runtime Warning

The patch removes the "Motor life exceeded" nag screen that stock firmware can
show after roughly 20,000 blower runtime hours.

## Recording and reporting

### EDF Recording

Stock models record different sets of EDF signals. This patch extends recording
to cover all therapy modes. Signals are listed in the
[Air10 EDF Signal Reference](../../edf_signals.md).

Signals not used or produced by the active therapy mode or connected hardware
may remain empty or zero.

### myAir Cloud Compatibility

myAir accepts sessions only when the selected therapy mode is supported by the
reported device model. This patch changes the reported variant ID to
match the selected mode:

| Therapy mode | Variant ID | Model |
|--------------|------------|-------|
| CPAP, AutoSet, APAP | 26 | AirSense 10 AutoSet |
| AutoSet for Her | 25 | AirSense 10 AutoSet for Her |
| S | 11 | AirCurve 10 S |
| ST, T | 7 | AirCurve 10 ST |
| VAuto | 9 | AirCurve 10 VAuto |
| ASV, ASVAuto | 19 | AirCurve 10 ASV |
| iVAPS, PAC | 46 | Lumis VPAP 150 ST-A |

## Hardware

### Replacement LCD Driver

This optional driver supports ILI9325 and ILI9328 panels, which are among the
most readily available replacement displays for these devices. The controller is
detected at startup, so the same image also works with the original ILI9341
panel. Enable the driver with `--patch-fw-lcd y`.

# Air11 Quickstart

This guide installs Airbreak on an AirSense 11 or AirCurve 11 that still
runs its factory firmware. If the device already has Airbreak, OpenFGBL
or the fgbl-service extension, go to
[Installing firmware](flashing.md#choose-a-method) instead.

There are five steps: check the bootloader, back up the firmware, build
Airbreak from the backup, install it and verify it. The bootloader
version decides how you connect for the backup and the installation:

| Bootloader version | Connection | Case |
|---|---|---|
| `1.1.0.736edbdfd` | CAN or SWD | Stays closed with CAN |
| `2.1.0.8046cc2bd` | SWD | Must be opened |

CAN connects through the power socket, with a USB-CAN adapter and a
pass-through cable or with an AirCANnect bridge. SWD connects a
programmer to the board inside the case. [Connections](connection.md)
lists the hardware. Step 1 needs neither, so check the version before
you buy anything.

## Before you start

Set up the tools with the [Windows](../wsl_setup.md) or
[macOS](../macos_setup.md) guide. On Debian or Ubuntu:

```bash
sudo apt install git make gcc-arm-none-eabi binutils-arm-none-eabi python3-cryptography python3-bleak
git clone https://github.com/m-kozlowski/airbreak-plus.git
cd airbreak-plus
```

Run all commands from the repository root.

## 1. Check the bootloader

All you need is a computer with Bluetooth. Scan for the device, pair
with it using the code it shows, and then read its bootloader ID
(`BID`) and protection status (`SBE`). Replace `ADDRESS` with the
address from the scan, and on Windows, run the commands in
[PowerShell](../wsl_setup.md#bluetooth-for-air11) rather than WSL.

```bash
python3 python/as11_config.py devices scan
python3 python/as11_config.py devices pair ADDRESS
python3 python/as11_config.py -d ble:ADDRESS get BID SBE
```

`_BID` ends with the bootloader version. If that version is not in the
table above, this guide does not cover the device. `_SBE` is `On` when
the bootloader is protected, which happens only with 2.1.0.

> [!WARNING]
> **A protected bootloader is erased during installation.** With `_SBE`
> set to `On`, step 4 follows the [factory-secured procedure](factory_secured.md),
> which erases the factory bootloader to remove the protection and puts
> OpenFGBL in its place. Your backup cannot include the protected
> bootloader, so restoring it later needs a separate copy.

With a CAN connection, you can run the last command with your
[CAN target](connection.md#can-targets) instead of `ble:ADDRESS`. Over
SWD, `./run-ocd.sh as11 -c identify` shows the same information on its
`Bootloader` and `SECURITY` lines.

## 2. Back up the firmware

The Air11's internal flash holds three blocks. The bootloader (`FGBL`)
starts the device and installs updates. The model definition (`CONF`)
sets the therapy modes, settings and limits that the device offers. The
application (`APPL`) runs the device.

Step 3 builds Airbreak from the backup, and the same backup restores
the factory firmware later. Keep an unchanged copy.

### Back up over SWD

[Open the case](disassembly.md), [connect the programmer](connection.md#swd)
and power the device from its own supply. Then run:

```bash
./run-ocd.sh as11 -c dump
```

OpenOCD saves the full 2 MiB image as `as11.bin`. On a protected device,
it prints `WARNING: FGBL is protected` and saves `as11-apcx.bin`
instead, which holds only `CONF` and `APPL`.

> [!TIP]
> **While the programmer is connected, [back up the NOR chip](openocd.md#back-up-the-nor-chip).**
> It holds the serial number, sensor calibration, settings and Bluetooth
> update key of this device. None of it is in the firmware backup, and
> none of it can be taken from another device.

### Back up over CAN

This works only with 1.1.0. The factory bootloader cannot read firmware
back, so you first replace it with one that can: OpenFGBL or, if you
have an unmodified image of another Air11, the fgbl-service extension.
[CAN backup](service_dump.md) covers both and ends with `as11-apcx.bin`.
The new bootloader stays on the device, and step 4 uses it.

> [!WARNING]
> **Keep the device and adapter powered while the new bootloader
> installs.** If the write is interrupted, the device may not start,
> and recovery needs an opened case and an SWD programmer.

> [!TIP]
> **Before you leave service mode, [back up the NOR chip and the update key](service_dump.md#back-up-the-nor-chip-and-ota-key)**
> over the same connection.

### Use an existing image instead

With 1.1.0, you can skip the backup and build from an unmodified 2 MiB
image of another Air11 with the same bootloader. Check it with
`python3 python/resmed_image.py info FILE` (the `Boot:` line), then copy
it to `as11.bin`.

## 3. Build Airbreak

`make` builds from `as11.bin`, or from `as11-apcx.bin` if there is no
`as11.bin`, and prints which file it used. Move away any older
`as11.bin` that is not from this backup.

With 1.1.0, build the standard image:

```bash
make as11
```

With 2.1.0, build it together with OpenFGBL, because the factory 2.1.0
bootloader does not start a modified application. The first build asks
you to accept the OpenFGBL license.

```bash
make as11 OPENFGBL=1
```

The result is `build/as11-patched.bin`. To see which patches the
default build contains and choose others, see
[What each patch does](patching.md#what-each-patch-does).

To build in [AirBreaker](../airbreaker.md#building-a-firmware-image),
select your backup as **Input firmware**. Tick **Build with OpenFGBL**
for 2.1.0 and leave it off for 1.1.0. If you build with OpenFGBL or
use `as11-apcx.bin`, untick **Add bootloader support for firmware dump
and restore over CAN** under **Miscellaneous**.

## 4. Install

Install `build/as11-patched.bin` over the connection you used for the
backup.

### Install over SWD

> [!WARNING]
> **Do not use `flash_new` on a protected device.** If `_SBE` was `On`
> or OpenOCD printed `FGBL is protected`, follow
> [Factory-secured devices](factory_secured.md) instead. `flash_new`
> would leave the factory 2.1.0 bootloader in place, and it would refuse
> to start the patched application.

```bash
./run-ocd.sh as11 -c "flash_new build/as11-patched.bin"
```

OpenOCD verifies the write and restarts the device. The bootloader is
replaced too: 1.1.0 gets the fgbl-service extension, which allows CAN
backups and installation later, and 2.1.0 is replaced by OpenFGBL.

### Install over CAN

Close the clinical menu and put the device in standby. Replace `TARGET`
with your [CAN target](connection.md#can-targets):

| Bootloader on the device | Command |
|---|---|
| Factory 1.1.0, after using an existing image | `python3 python/as11_flash.py -d TARGET flash -f build/as11-patched.bin` |
| fgbl-service extension or OpenFGBL, after a CAN backup | `python3 python/as11_flash.py -d TARGET service flash -f build/as11-patched.bin` |

The device restarts to finish. Leave it powered until the home screen
returns.

## 5. Verify

Hold two fingers on the home screen for three seconds to open the
clinical menu. Under **Settings**, the
[additional therapy modes](features.md#supported-therapy-modes) should be
available. If you opened the case,
[reassemble the device](disassembly.md#reassembly).

> [!TIP]
> **Later builds can go over [Bluetooth](flashing.md#bluetooth-updates)**,
> without a cable or an open case.

## Restoring the original firmware

Install your backup from step 2 the same way you installed Airbreak, as
described in [Restoring the original firmware](flashing.md#restoring-the-original-firmware).
`as11-apcx.bin` restores `CONF` and `APPL` and keeps the installed
bootloader.

## Detailed guides

| Guide | What it covers |
|---|---|
| [Connections](connection.md) | Bluetooth pairing, CAN adapters and SWD wiring |
| [Disassembly](disassembly.md) | Opening the case for SWD |
| [SWD with OpenOCD](openocd.md) | Bootloader check, firmware and NOR backup, update key, clock |
| [CAN backup](service_dump.md) | Backup through the power socket and service mode |
| [Building](patching.md) and [Features](features.md) | Patch selection and build options |
| [AirBreaker](../airbreaker.md) | Building and installing from a window |
| [Installing firmware](flashing.md) | Every installation method, Bluetooth updates and restoring a backup |
| [OpenFGBL](openfgbl.md) | The replacement bootloader on its own |
| [Factory-secured devices](factory_secured.md) | Installation over a protected bootloader and recovery |

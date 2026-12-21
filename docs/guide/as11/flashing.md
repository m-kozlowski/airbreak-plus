# Installing Air11 firmware

This page covers every way to install a firmware image on an Air11 and
to put your original firmware back. For a first installation, the
[Quickstart](quickstart.md) tells you which method to use. Run the
commands from the repository root and replace `TARGET` with your
[CAN target](connection.md#can-targets).

## Contents

- [Choose a method](#choose-a-method)
- [SWD](#swd)
- [Native CAN](#native-can)
- [CAN in service mode](#can-in-service-mode)
- [Bluetooth updates](#bluetooth-updates)
- [Verify](#verify)
- [Restoring the original firmware](#restoring-the-original-firmware)

## Choose a method

The methods available depend on the bootloader on the device right now.
After a CAN backup, that is the bootloader you installed for the backup,
not the factory one.

| Installed bootloader | Methods |
|---|---|
| Factory 1.1.0 | [Native CAN](#native-can) or [SWD](#swd) |
| Factory 1.1.0 with the fgbl-service extension | [CAN in service mode](#can-in-service-mode) or [SWD](#swd) |
| OpenFGBL | Service mode over [CAN](#can-in-service-mode) or [Bluetooth in AirBreaker](../airbreaker.md#openfgbl-over-ble), or [SWD](#swd) with an image that contains OpenFGBL or no bootloader |
| Factory 2.1.0, unprotected | [SWD](#swd), with an image built with `OPENFGBL=1` |
| Factory 2.1.0, protected | [Factory-secured devices](factory_secured.md) |

The factory 2.1.0 bootloader checks ResMed's signatures on the model
definition (`CONF`) and the application (`APPL`) and does not start a
modified application. It also accepts a new
bootloader over CAN only if ResMed signed it, so moving away from it
always takes SWD. Over CAN, `as11_flash.py` refuses to send it a
patched image.

Once Airbreak runs, later updates can also go over
[Bluetooth](#bluetooth-updates). [AirBreaker](../airbreaker.md#flashing)
can install over SWD, CAN and Bluetooth from a window.

## SWD

> [!WARNING]
> **On a protected bootloader, follow [Factory-secured devices](factory_secured.md)
> instead.** If OpenOCD reports `SECURITY: enabled` or `FGBL is protected`,
> `flash_new` cannot reach the bootloader and writes only `CONF` and
> `APPL`, which the factory 2.1.0 bootloader then refuses to start.

[Connect the programmer](connection.md#swd) and write the image:

```bash
./run-ocd.sh as11 -c "flash_new build/as11-patched.bin"
```

`flash_new` writes what the image contains. A full 2 MiB image replaces
the bootloader too, while a backup without the bootloader updates only
`CONF` and `APPL`. OpenOCD verifies the write and restarts the device.
[Check the installation](#verify) before you
[reassemble the device](disassembly.md#reassembly).

## Native CAN

Native CAN uses the factory update mechanism, so the application has to
be running. Use it with the factory 1.1.0 bootloader. Close the clinical
menu, put the device in standby and send the image:

```bash
python3 python/as11_flash.py -d TARGET flash -f build/as11-patched.bin
```

The tool checks the device before it sends anything. When the device
accepts the update, the tool prints `MatchingFileUpgradeTriggered` and
exits. The device then restarts and installs the update, which updates
`CONF` and `APPL` and keeps the bootloader. Leave it powered until the
home screen returns, then [check the installation](#verify).

If the tool stops before sending, nothing on the device has changed:

- `requires a valid signature` means the device has the factory 2.1.0
  bootloader. Do not retry with `--force`. The device would install the
  update and then refuse to start it. Use [SWD](#swd) instead.
- `isn't in the compatibility presets` means the tool does not know the
  application version on the device. Check the
  [known versions](../../as11/ota_protocol.md#0005-compatibility-fingerprints) before going further.

## CAN in service mode

Service mode is part of the fgbl-service extension and of OpenFGBL. It
writes flash directly, so it works even if the application does not
start. If the application is running, put the device in standby. The
command enters service mode by itself:

```bash
python3 python/as11_flash.py -d TARGET service flash -f build/as11-patched.bin
```

The service writes `CONF` and `APPL`, verifies them and restarts the
device. [Check the installation](#verify) once the home screen returns.
If the write fails, the device stays in service mode, and you can run
the command again.

## Bluetooth updates

Once Airbreak is installed, you can send later builds over Bluetooth to
a [paired device](connection.md#bluetooth). The examples use the alias
`bedroom`. There are two ways to authorize the update.

With the standard [remote access patches](features.md#remote-access),
the paired device accepts an update without its update key:

```bash
python3 python/as11_flash.py -d ble:bedroom flash -f build/as11-patched.bin --apply-plain
```

Without those patches, the update has to be authenticated with the
device's OTA key. Read the key over [SWD](openocd.md#back-up-the-nor-chip)
or over [CAN](service_dump.md#back-up-the-nor-chip-and-ota-key), store it
with the paired device once, and then update as usual:

```bash
python3 python/as11_config.py devices ota-key bedroom --key-file ota-key.hex
python3 python/as11_flash.py -d ble:bedroom flash -f build/as11-patched.bin
```

Either way, the device installs the update after it restarts. Then
[check the installation](#verify).

## Verify

After the restart, check a [feature](features.md) you included in the
build. For the default build, hold two fingers on the home screen for
three seconds to open the clinical menu. Under **Settings**, the
[additional therapy modes](features.md#supported-therapy-modes) should be
available.

## Restoring the original firmware

To restore the firmware you had before Airbreak, install your backup
with the method for the installed bootloader, using its file name in
place of `BACKUP`. A full backup also restores its bootloader when
written over SWD to an unprotected device. A backup without the
bootloader restores `CONF` and `APPL` only. For example, after a
factory-secured installation, restoring `as11-apcx.bin` leaves OpenFGBL
on the device, which then starts your original application.

| Method | Command |
|---|---|
| SWD | `./run-ocd.sh as11 -c "flash_new BACKUP"` |
| CAN in service mode | `python3 python/as11_flash.py -d TARGET service flash -f BACKUP` |
| Native CAN, factory 1.1.0 | `python3 python/as11_flash.py -d TARGET flash -f BACKUP` |

Service mode can restore a device whose application no longer starts.
In that case, [enter service mode](service_dump.md#enter-service-mode)
first. To choose other regions over CAN, see
[firmware inputs](../../tools/as11_flash.md#firmware-inputs).

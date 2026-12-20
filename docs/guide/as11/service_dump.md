# Air11 CAN backup

With bootloader 1.1.0, you can back up an Air11 through its power
socket without opening the case. The factory bootloader can install
firmware over CAN but cannot read it back, so the backup starts by
installing a bootloader that has a service mode for reading and writing
flash. You then enter service mode, save the firmware and, while you
are there, the NOR chip.

> [!WARNING]
> **Installing a bootloader must not be interrupted.** If power or the
> connection drops during the write, the device may no longer start.
> The only way back is then an [SWD programmer](#recover-from-a-failed-bootloader-write)
> with the case open.

You need a [CAN connection](connection.md#can) and the
[build tools](patching.md#prerequisites). Replace `TARGET` in the
commands with your [CAN target](connection.md#can-targets). If the
device already has the fgbl-service extension or OpenFGBL, go straight
to [Enter service mode](#enter-service-mode).

A device with the factory 2.1.0 bootloader cannot be backed up this
way, because that bootloader accepts a replacement over CAN only if
ResMed signed it. Back it up [over SWD](openocd.md#back-up-the-firmware)
instead.

## Contents

- [Install a bootloader with service mode](#install-a-bootloader-with-service-mode)
  - [OpenFGBL](#openfgbl)
  - [fgbl-service extension](#fgbl-service-extension)
- [Enter service mode](#enter-service-mode)
- [Back up the firmware](#back-up-the-firmware)
- [Back up the NOR chip and OTA key](#back-up-the-nor-chip-and-ota-key)
- [Leave service mode](#leave-service-mode)
- [Rebuild an original image](#rebuild-an-original-image)
- [Remove the extension](#remove-the-extension)
- [Recover from a failed bootloader write](#recover-from-a-failed-bootloader-write)

## Install a bootloader with service mode

Use OpenFGBL unless you want to keep the factory bootloader. It needs
nothing but the build tools, and its service mode also works over
Bluetooth. The fgbl-service extension keeps the factory bootloader and
adds a service mode to it, but you need an unmodified image from
another Air11 to build it.

| Bootloader | You need | The device gets | Going back to the factory bootloader |
|---|---|---|---|
| [OpenFGBL](#openfgbl) (recommended) | Only the build tools | A replacement bootloader with service mode over CAN and Bluetooth | Needs a separate copy of the factory bootloader |
| [fgbl-service extension](#fgbl-service-extension) | An unmodified image from another Air11 with bootloader 1.1.0, called the reference image below | The factory 1.1.0 bootloader with service mode over CAN | [Reinstall it](#remove-the-extension) from the reference image |

Either way, the device keeps running its current application. Close the
clinical menu and put the device in standby before you start.

### OpenFGBL

[Build the OpenFGBL bootloader](openfgbl.md#build), then install it.
`--include-bootloader` confirms that you mean to replace the
bootloader:

```bash
python3 python/as11_flash.py -d TARGET flash --fgbl build/openfgbl/openfgbl-image.bin --include-bootloader
```

The tool prints `MatchingFileUpgradeTriggered` when the device accepts
the update. The device then restarts and installs it. **Keep the device
and adapter powered until the home screen returns.**

### fgbl-service extension

First check the reference image. Its `Boot:` line must read
`1.1.0.736edbdfd`, and the CRC of its bootloader block (`FGBL`) must
show `ok`:

```bash
python3 python/resmed_image.py info reference.bin
```

Build an image that contains only the fgbl-service patch:

```bash
make as11-binaries
python3 python/patch-airsense-s11.py reference.bin build/service-enabled.bin PATCH --all-patches n --patch-fgbl-service y
```

If the patcher reports `patch-fgbl-service [OK]`, install just the
bootloader from that image:

```bash
python3 python/as11_flash.py -d TARGET flash --fgbl build/service-enabled.bin --include-bootloader
```

The device restarts and installs the extended bootloader. **Keep the
device and adapter powered until the home screen returns.**

## Enter service mode

With the application running, this command restarts the device straight
into service mode:

```bash
python3 python/as11_flash.py -d TARGET service enter
```

Once the service answers, the command prints its `Service:` and `FGBL:`
versions. If the application does not start, run the same command and
switch the device on while it waits, which it does for up to 30 seconds.
You can also hold Start/Stop while connecting power and release it when
the status light starts blinking.

## Back up the firmware

To build Airbreak, you need the model definition (`CONF`) and the
application (`APPL`). Save them and check the result:

```bash
python3 python/as11_flash.py -d TARGET service read-flash as11-apcx.bin APCX
python3 python/resmed_image.py info as11-apcx.bin
```

Every CRC in the output should show `ok`. Keep an unchanged copy of
`as11-apcx.bin`.

You can also save all three blocks in one 2 MiB file. Keep in mind that
its bootloader is the one you have just installed, not the factory one:

```bash
python3 python/as11_flash.py -d TARGET service read-flash device-dump.bin
```

To build Airbreak from a full backup that contains the fgbl-service
extension, [rebuild an original image](#rebuild-an-original-image)
first.

## Back up the NOR chip and OTA key

The separate NOR chip holds the data that belongs to this particular
device: its serial number, factory calibration, your settings and
recordings, and the key for authenticated Bluetooth updates. Save the
whole chip while you are in service mode:

```bash
python3 python/as11_flash.py -d TARGET service read-nor device-nor.bin
```

A complete backup is 16 MiB. If you only need the Bluetooth update key,
save just that:

```bash
python3 python/as11_flash.py -d TARGET service ota-key ota-key.hex
```

Keep both files private, because they contain your device's keys.

## Leave service mode

Restart the device into its application:

```bash
python3 python/as11_flash.py -d TARGET service reset
```

Leave the new bootloader on the device. You will install Airbreak
through the same service mode, as described in
[Installing firmware](flashing.md#can-in-service-mode). Next,
[build Airbreak](patching.md) from `as11-apcx.bin`.

## Rebuild an original image

A full backup made after installing the fgbl-service extension contains
your `CONF` and `APPL` together with the extended bootloader. To get a
full image with the factory bootloader again, take the bootloader from
the reference image:

```bash
python3 python/resmed_image.py replace device-dump.bin device-original.bin --fgbl reference.bin
```

`device-original.bin` combines your `CONF` and `APPL` with the factory
1.1.0 bootloader. Save it as `as11.bin` to build from it. The device
itself keeps the extension.

## Remove the extension

To return the device to the plain factory 1.1.0 bootloader, reinstall it
from the reference image. Service mode, and with it CAN backups, will no
longer be available. Put the device in standby first.

```bash
python3 python/as11_flash.py -d TARGET flash --fgbl reference.bin --include-bootloader
```

**Keep the device and adapter powered until the home screen returns.**

## Recover from a failed bootloader write

If the device no longer starts after an interrupted bootloader write,
[open the case](disassembly.md), [connect an SWD programmer](connection.md#swd)
and [install OpenOCD](openocd.md#before-you-start). Then write only the
bootloader again, from `reference.bin` for the factory 1.1.0 bootloader
or from `build/openfgbl/openfgbl-image.bin` for OpenFGBL:

```bash
./run-ocd.sh as11 -c "flash_fgbl reference.bin"
```

OpenOCD verifies the write and restarts the device. Check that the home
screen appears before you
[reassemble the device](disassembly.md#reassembly).

# Air11 Quickstart

End-to-end guide for unlocking ResMed AirSense 11 and AirCurve 11 devices.

## What You Need

### Check the bootloader first

The bootloader starts the device and installs firmware updates.
[Check its version over Bluetooth](flashing.md#check-the-installed-bootloader)
before buying hardware. Follow this guide only if the table lists an
installation method for your bootloader.

### Path A: you already have an unmodified Air11 image

Use a complete 2 MiB firmware file from an Air11. It can come from a
different model or firmware release. Keep an unchanged copy. After
[preparing the tools](#1-prepare-the-tools), put the file in the
repository root as `as11.bin` and go to [step 3 (patch)](#3-patch).

### Path B: dump the firmware from the device

You can open the case and use an SWD programmer to
[back up the firmware](openocd.md#dump-the-firmware).

On devices that support CAN installation, the
[CAN firmware dump](service_dump.md) uses a separate, unmodified reference
image and replaces the device bootloader. Read the recovery warning
before choosing this path.

### Connection hardware

CAN uses the power connector, so the case stays closed.
Use an [AirCANnect bridge](connection.md)
or a [supported USB-CAN adapter](../../as11/can_connection.md#tested-adapters)
with a [PSU and CAN pass-through cable](../../as11/can_connection.md#connector-and-pinout).
Serial SLCAN adapters also require Python serial support.

SWD requires the following hardware.

- an SWD programmer, such as ST-Link or WeAct MiniDebugger
- a TC2050-IDC cable and jumper wires
- access to the TC2050 footprint on the Air11 main board

See [Disassembly](disassembly.md) to reach the board and
[Connection](connection.md#swd) to wire the programmer.

## 1. Prepare the Tools

Both paths use the [Air11 build tools](patching.md#prerequisites).

On Debian or Ubuntu:

```bash
sudo apt install git make gcc-arm-none-eabi binutils-arm-none-eabi python3
git clone https://github.com/m-kozlowski/airbreak-plus.git
cd airbreak-plus
```

For Windows, see [WSL2 Setup](../wsl_setup.md).

For SWD, also install:

```bash
sudo apt install openocd telnet-ssl
```

For a serial SLCAN adapter, also install:

```bash
sudo apt install python3-serial
```

## 2. Obtain the Firmware Image

*Path B only. Path A already has `as11.bin`; go to [step 3](#3-patch).*

### SWD

[Open the device](disassembly.md) and
[connect the SWD programmer](connection.md#swd), then dump the flash in one
command from the repository root:

```bash
./run-ocd.sh as11 -c dump -c shutdown
```

Keep an unchanged copy of the file OpenOCD saved.

- `as11.bin` is the complete image used in [step 3](#3-patch).
- If OpenOCD warns that the bootloader is protected, it saves
  `as11-apcx.bin` without the bootloader. Keep it for
  [recovery](flashing.md#restoring-the-original-image) and build from it
  in step 3 with `make as11 AS11_FIRMWARE=as11-apcx.bin`.

To run several commands in one interactive session instead, see
[OpenOCD and Firmware Dump](openocd.md): the same SWD session can also
[retrieve the device-specific OTA key](../../as11/ota_protocol.md#retrieving-the-local-ota-key)
or check and correct the device's hardware clock (RTC).

### CAN (no SWD)

Follow [CAN firmware dump](service_dump.md) and use the resulting
`device-original.bin` as `as11.bin`.

The device stores its identity, factory calibration and Bluetooth update
key (OTA key) on a separate memory chip. While in service mode, you can
[back up that chip or save just the key](service_dump.md#optional-back-up-the-nor-chip-and-ota-key)
for [later updates](#later-ble-updates).

## 3. Patch

In [AirBreaker](../airbreaker.md), select `air11` and choose your firmware
file. To build from `as11.bin` in a terminal, run the following command.

```bash
make as11
```

The patched image is written to:

```text
build/as11-patched.bin
```

Do not continue if the patcher reports an error or unexpectedly skips a
selected patch.

## 4. Flash

Use only a method listed for your
[installed bootloader](flashing.md#check-the-installed-bootloader).

### CAN installation

Set up the [CAN connection](connection.md#can). The default update installs
Airbreak and keeps the existing bootloader. This example uses a serial
SLCAN adapter.

```bash
python3 python/as11_flash.py flash \
    -d can:/dev/ttyACM0 \
    -f build/as11-patched.bin
```

The upload is verified before the image is applied. The device reboots when the
update completes.

### SWD installation

With the programmer attached:

```bash
./run-ocd.sh as11 -c "flash_new build/as11-patched.bin" -c shutdown
```

## 5. Verify

Open the clinical menu and confirm that the expected therapy modes and settings
are available.

## Restoring the Original Image

Over SWD, use your original backup file. If it
[omits the bootloader](flashing.md#restoring-the-original-image), the
installed bootloader stays in place.

```bash
./run-ocd.sh as11 -c "flash_new /path/to/as11-original.bin" -c shutdown
```

If the device still starts normally, you can also
[restore over CAN](flashing.md#restoring-the-original-image).
This keeps the installed bootloader.

## Later BLE Updates

Official ResMed updates over Bluetooth (BLE) require the device's OTA key.
You can save it [over SWD](../../as11/ota_protocol.md#retrieving-the-local-ota-key)
or [over CAN in service mode](service_dump.md#optional-back-up-the-nor-chip-and-ota-key).

With the standard Airbreak patches installed, you can also
[update over Bluetooth without the key](flashing.md#ble).

## Detailed Guide

| Guide | Content |
|-------|---------|
| [Disassembly](disassembly.md) | Opening the enclosure and reaching the SWD footprint |
| [Connection](connection.md) | SWD wiring and optional CAN hardware |
| [OpenOCD](openocd.md) | Back up the firmware, save the OTA key and set the device clock |
| [CAN firmware dump](service_dump.md) | Back up firmware and device data without opening the case |
| [Features](features.md) | Standard patch behavior and current limits |
| [Patching](patching.md) | Build targets and patch selection |
| [Flashing](flashing.md) | SWD, CAN, and BLE installation and restoring the original image |

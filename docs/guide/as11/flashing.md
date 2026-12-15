# Air11 Flashing

Check whether this guide covers your bootloader before installing Airbreak.
You can use Bluetooth (BLE) for [later updates](#ble).

## Check the installed bootloader

Read `BootloaderIdentifier` while the application is running. Use
[`as11_config get`](../../tools/as11_config.md#get) over any
[supported Air11 connection](../../tools/as11_config.md#connection) or
**Check device** in [AirBreaker](../airbreaker.md#flashing). Bluetooth
needs no extra hardware, so you can check before buying an adapter or
opening the case.

| Stock `BootloaderIdentifier` suffix | First Airbreak installation |
|---|---|
| `1.1.0.736edbdfd` | [CAN](#can) or [SWD](#swd). |
| `2.1.0.8046cc2bd` | This guide does not cover first installation on this version. Do not install a patched image over CAN or SWD. |

The stock 2.1.0 bootloader (`FGBL`) requires a ResMed-signed update to
replace itself over CAN. It checks the signatures on the model definition
(`CONF`) and application (`APPL`) after an update and at startup.

- **Over CAN**, `as11_flash` refuses the patched update. Do not override
  that refusal with `--force`.
- **Over SWD**, OpenOCD leaves a protected bootloader in place even when
  you supply a full image. Even if OpenOCD verifies the write, the
  bootloader refuses to start the application if either signature is invalid.

## SWD

For a first installation, [check the installed bootloader](#check-the-installed-bootloader)
and [back up the firmware](openocd.md#dump-the-firmware). With the
programmer attached, run this from the repository root.

```bash
./run-ocd.sh as11 -c "flash_new build/as11-patched.bin" -c shutdown
```

OpenOCD verifies what it wrote, then resets the device.

## CAN

For a first installation, use CAN or AirCANnect only if the
[installed bootloader](#check-the-installed-bootloader) supports it.
Leave the clinical menu and return the device to standby. The default
update keeps the installed bootloader.
Installing the [fgbl-service extension](features.md#fgbl-service) is a
separate operation.

For a serial SLCAN adapter:

```bash
python3 python/as11_flash.py flash \
    -d can:/dev/ttyACM0 \
    -f build/as11-patched.bin
```

For SocketCAN:

```bash
python3 python/as11_flash.py flash \
    -d can:can0 \
    -f build/as11-patched.bin
```

The command uploads and verifies the image, then applies the update. The device
reboots automatically.

Adapter setup and wiring are documented in
[Air11 CAN Connection](../../as11/can_connection.md). The full command
reference, including partial images and advanced apply modes, is in
[as11_flash](../../tools/as11_flash.md).

## BLE

Stock authenticated BLE updates require the device-specific OTA key, retrieved
over SWD or through [fgbl-service](service_dump.md#optional-back-up-the-nor-chip-and-ota-key).
After pairing the device, store the key with its alias:

```bash
python3 python/as11_config.py devices ota-key bedroom --key-file ota-key.hex
```

Then flash with:

```bash
python3 python/as11_flash.py flash \
    -d ble:bedroom \
    -f build/as11-patched.bin
```

After `patch-rpc-permissions` has been installed, later BLE updates can use
plain apply without the OTA key:

```bash
python3 python/as11_flash.py flash \
    -d ble:bedroom \
    -f build/as11-patched.bin \
    --apply-plain
```

Pairing and device aliases are documented under
[as11_config devices](../../tools/as11_config.md#devices). OTA-key handling is
documented under
[Retrieving the local OTA key](../../as11/ota_protocol.md#retrieving-the-local-ota-key).

## Verify

After the reboot, open the clinical menu and confirm that the expected therapy
modes and settings are available.

## Restoring the Original Image

Use the backup you made before installing Airbreak, even if you used a
different firmware file to build the patched image. A backup without
the bootloader restores only the model definition and application.
The installed bootloader stays in place.

To restore it over SWD, with the programmer attached:

```bash
./run-ocd.sh as11 -c "flash_new /path/to/as11-original.bin" -c shutdown
```

If the device still starts normally, you can restore the firmware over CAN.
This keeps the installed bootloader, including fgbl-service if present.

```bash
python3 python/as11_flash.py flash \
    -d can:/dev/ttyACM0 \
    -f /path/to/as11-original.bin
```

Leave the clinical menu and put the device in standby before applying the
image. If CAN communication is unavailable, use SWD.

Restoring the device's own backup does not require a settings reset.
Firmware from another model may change or reset saved data.

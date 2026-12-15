# CAN firmware dump

Use the [fgbl-service extension](features.md#fgbl-service) to copy the
Air11 firmware to your computer over CAN without opening the case.
If you already have fgbl-service, see the
[fgbl-service commands](../../tools/as11_flash.md#fgbl-service).

> **Before you start:** This procedure replaces the bootloader, which starts
> the device and applies firmware updates. If power or CAN communication is
> lost while it is being written, the device may stop booting and require SWD
> recovery. Keep the device and adapter powered until the update completes.

## Why this works

The factory bootloader can receive firmware updates over CAN but cannot
send a copy of the firmware back to your computer. The fgbl-service
extension adds that ability. The device can update the bootloader
separately, so installing fgbl-service leaves the rest of your firmware
intact.

## Requirements

- a device that starts normally and has a
  [bootloader that supports CAN installation](flashing.md#check-the-installed-bootloader)
- a **reference image**, a complete, unmodified 2 MiB Air11 image that
  supplies the bootloader for fgbl-service
- the [Airbreak build tools](patching.md#prerequisites)
- a [CAN connection](connection.md#can)
- an SWD programmer if bootloader recovery becomes necessary

The reference image can come from another AirSense 11 or AirCurve 11.
The repository does not distribute ResMed firmware.

## Prepare the bootloader

Check the reference image separately. The `Boot:` line identifies the
bootloader in the file. For this procedure, use the build listed for
[CAN installation](flashing.md#check-the-installed-bootloader).

```
python3 python/resmed_image.py info reference.bin
```

Build the code for fgbl-service.

```
make as11-binaries
```

Create a firmware image with only fgbl-service enabled.

```
python3 python/patch-airsense-s11.py \
    reference.bin build/service-enabled.bin PATCH \
    --all-patches n \
    --patch-fgbl-service y
```

Install only the patched bootloader. The `--block bootloader` option
selects it and `--include-bootloader` confirms the replacement.

```
python3 python/as11_flash.py flash \
    -d can:/dev/ttyACM0 \
    -f build/service-enabled.bin \
    --block bootloader \
    --include-bootloader
```

## Enter service mode

1. Remove power from the device.
2. Hold the physical Start/Stop button.
3. Restore power while holding the button.
4. Release the button when the status LED starts blinking.

Alternatively, run this command with the device powered off:

```
python3 python/as11_flash.py \
    -d can:/dev/ttyACM0 service enter
```

Restore power while the command is running. It stops when the device
enters service mode.

Confirm that fgbl-service responds.

```
python3 python/as11_flash.py \
    -d can:/dev/ttyACM0 service info
```

## Copy the firmware

```
python3 python/as11_flash.py \
    -d can:/dev/ttyACM0 service read-flash device-dump.bin
```

Check the dump:

```
python3 python/resmed_image.py info device-dump.bin
```

Look for `Air11` on the `Type:` line. The `FGBL` (bootloader), `CONF`
(model definition) and `APPL` (application) lines must each show `(ok)`
after the `crc` value.

## Rebuild an unmodified image

The copy you just saved includes the patched bootloader. To prepare an
unmodified image for patching, replace the bootloader in the file with
the original from the reference image.

```
python3 python/resmed_image.py replace \
    device-dump.bin device-original.bin \
    --fgbl reference.bin
```

Use `device-original.bin` for [patching](patching.md). Only the bootloader
comes from the reference image. The rest comes from your device.

See the [`resmed_image.py` reference](../../tools/resmed_image.md) for other
file operations.

## Optional: back up the NOR chip and OTA key

The device stores its identity, factory calibration, settings, recordings
and key for Bluetooth updates (OTA key) on a separate memory chip (NOR).
The firmware backup omits this chip. Some of its data is unique to your
device and cannot be recreated.

Back up the entire chip:

```
python3 python/as11_flash.py \
    -d can:/dev/ttyACM0 service read-nor device-nor.bin
```

For authenticated Bluetooth updates, you can save just the OTA key instead:

```
python3 python/as11_flash.py -d can:/dev/ttyACM0 service ota-key ota-key.hex
```

If you already have a NOR backup, you can read the key from the file
offline.

```
python3 python/as11_nor_tool.py device-nor.bin key-get OTA -o ota-key.hex
```

Save the key for later updates. Replace `bedroom` with the Bluetooth
alias of your paired device.

```
python3 python/as11_config.py devices ota-key bedroom --key-file ota-key.hex
```

See [Retrieving the local OTA key](../../as11/ota_protocol.md#retrieving-the-local-ota-key)
for key handling and [`as11_nor_tool.py`](../../tools/as11_nor_tool.md) for other
NOR contents.

## Leave service mode

Release the Start/Stop button or stop `service enter` if it is still
running. Then restart the device:

```
python3 python/as11_flash.py \
    -d can:/dev/ttyACM0 service reset
```

## Restore the stock bootloader

To remove fgbl-service, install only the unmodified bootloader from the
reference image.

```
python3 python/as11_flash.py flash \
    -d can:/dev/ttyACM0 \
    -f reference.bin \
    --block bootloader \
    --include-bootloader
```

Once the stock bootloader starts, holding Start/Stop at power-up no
longer opens service mode.

## Recover a failed bootloader update

If the device no longer boots, connect an SWD programmer as described in the
[connection guide](connection.md#swd) and start OpenOCD:

```
./run-ocd.sh as11
```

In the OpenOCD console, write only the bootloader from the reference image:

```
flash_fgbl reference.bin
```

`flash_fgbl` writes and verifies only the bootloader. It accepts a
complete 2 MiB firmware image or a 128 KiB bootloader file.

## Next

- [Patching](patching.md)

# OpenFGBL Bootloader

[OpenFGBL][project] replaces the stock Air11 bootloader. If your backup
contains only the configuration (CONF) and application (APPL), OpenFGBL
can start the device with those two regions restored. It boots stock or
patched firmware, supports native OTA updates and provides
[fgbl-service](../../tools/as11_flash.md#fgbl-service) over CAN and
Bluetooth Low Energy (BLE).

See [Before you start][before] for the risks associated with interrupted
writes, firmware signatures and flash protection.

## Prerequisites

- a Git clone of Airbreak
- GNU Make and the Arm GNU Toolchain (`arm-none-eabi`)
- Python 3.10 or newer and the `cryptography` package for the default build

## Build

You can build OpenFGBL without a firmware dump. Save your
[build settings][settings] in `openfgbl.config` at the Airbreak repository
root or pass `OPENFGBL_CONFIG=PATH` to both commands below.

Make checks out the pinned OpenFGBL release in `openfgbl/` and looks for
[public keys for trusted BLE clients][ble] in `openfgbl/keys/ble/`. To
use another checkout, pass `OPENFGBL_DIR=PATH` to both commands. The
default key directory then becomes `PATH/keys/ble/`.

On the host, use [`as11_config.py devices service-key`][service-key] to
save the path to the matching private key so `as11_flash.py` uses it by
default for that device.

From the Airbreak repository root, check the effective settings and key
fingerprints, then build the bootloader.

```bash
make as11-openfgbl-config
make as11-openfgbl
```

The build writes the 128 KiB image to `build/openfgbl/openfgbl-image.bin`.

On the first build, enter `v` to read the license or `y` to accept it.
Make remembers acceptance in the Airbreak checkout until the license changes.
For an unattended build, review `openfgbl/LICENSE` or the `LICENSE` file
in `OPENFGBL_DIR` if you use a local checkout. Pass its SHA-256 digest
as `OPENFGBL_ACCEPT_LICENSE=<sha256>` to accept it for that build only.

## Full firmware image

Build a 2 MiB image with OpenFGBL and a byte-for-byte copy of CONF and
APPL from your [firmware backup](openocd.md#dump-the-firmware).

Make reads `as11.bin` from the repository root, or `as11-apcx.bin` if
`as11.bin` is missing. To use another 2 MiB dump or 1920 KiB APCX backup,
pass `AS11_FIRMWARE=PATH`. Make shows the selected file in the console
and `make.log`.

```bash
make as11-openfgbl-full
```

Make saves the image as `build/as11-openfgbl-full.bin`. To also apply
[Airbreak patches](patching.md), run the following command. Make saves
the patched image as `build/as11-patched.bin`.

```bash
make as11 OPENFGBL=1
```

Before flashing, [check the installed bootloader][bootloader].
OpenOCD does not replace a protected bootloader, so a full image does
not install OpenFGBL on that device.

## Distribution

When supplying an OpenFGBL binary, give the recipient the Project Notice
below and a copy of the [OpenFGBL License 1.0][license] or a link to it.
See sections 2-4 for modified builds, paid installation and firmware sales.
[Third-party components][third-party] have separate licenses.

> The original OpenFGBL source code is available free of charge at
> <https://github.com/m-kozlowski/openFGBL>

[project]: https://github.com/m-kozlowski/openFGBL/tree/v0.12.0
[before]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/README.md#before-you-start
[settings]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/README.md#build-configuration
[ble]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/README.md#trusted-ble-clients
[service-key]: ../../tools/as11_config.md#devices
[bootloader]: flashing.md#check-the-installed-bootloader
[license]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/LICENSE
[third-party]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/third_party/README.md

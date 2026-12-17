# OpenFGBL Bootloader

[OpenFGBL][project] replaces the stock Air11 bootloader. If your backup
contains only the configuration (CONF) and application (APPL), OpenFGBL
can start the device with those two regions restored. It boots stock or
patched firmware, supports native OTA updates and provides
[fgbl-service](../../tools/as11_flash.md#fgbl-service) over CAN and
Bluetooth Low Energy (BLE).

See [Before you start][before] for the risks associated with interrupted
writes, firmware signatures and flash protection.

## Contents

- [Prerequisites](#prerequisites)
- [Build](#build)
- [Full firmware image](#full-firmware-image)
- [Installation](#installation)
  - [CAN](#can)
  - [fgbl-service](#fgbl-service)
  - [SWD](#swd)
  - [Verify the installation](#verify-the-installation)
- [Distribution](#distribution)

## Prerequisites

- a Git clone of Airbreak
- GNU Make and the Arm GNU Toolchain (`arm-none-eabi`)
- Python 3.10 or newer and the `cryptography` package for the default build

## Build

You can build OpenFGBL without a firmware dump. Save your
[build settings][settings] in `openfgbl.config` at the Airbreak repository
root or pass `OPENFGBL_CONFIG=PATH` to both commands below.

From the Airbreak repository root, check the effective settings, then
build the bootloader.

```bash
make as11-openfgbl-config
make as11-openfgbl
```

When building with `make` it writes the 128 KiB image to `build/openfgbl/openfgbl-image.bin`.

On the first build, enter `v` to read the license or `y` to accept it.
`make` remembers acceptance in the Airbreak checkout until the license
changes. For an unattended build, review `openfgbl/LICENSE` and pass its
SHA-256 digest as `OPENFGBL_ACCEPT_LICENSE=<sha256>` to accept it for
that build only.

To give BLE clients full service access without pressing Start/Stop,
add their [public keys][ble] to `openfgbl/keys/ble/` and build again.
`make as11-openfgbl-config` lists their fingerprints. On the host, use
[`as11_config.py devices service-key`][service-key] to save the path to
the matching private key so `as11_flash.py` uses it by default for that
device.

## Full firmware image

Build a 2 MiB image with OpenFGBL and a byte-for-byte copy of CONF and
APPL from your [firmware backup](openocd.md#dump-the-firmware).

`make` reads `as11.bin` from the repository root, or `as11-apcx.bin`, the
[backup without the bootloader](openocd.md#dump-the-firmware), if
`as11.bin` is missing. To use another backup, pass `AS11_FIRMWARE=PATH`.
`make` shows the selected file in the console and `make.log`.

```bash
make as11-openfgbl-full
```

`make` saves the image as `build/as11-openfgbl-full.bin`. To also apply
[Airbreak patches](patching.md), run the following command. `make` saves
the patched image as `build/as11-patched.bin`.

```bash
make as11 OPENFGBL=1
```

To install it, see [SWD](#swd).

## Installation

Use the [128 KiB image](#build) to replace just the bootloader.
[Check the installed bootloader][bootloader] before choosing a method.

| Method | When to use it |
|---|---|
| [CAN](#can) | The application is running with stock FGBL `1.1.0.736edbdfd`. |
| [fgbl-service](#fgbl-service) | OpenFGBL or the [fgbl-service extension](features.md#fgbl-service) is already installed and flash protection is off. |
| [SWD](#swd) | You have an SWD programmer and FGBL is unprotected. Use this method for a [full image](#full-firmware-image). |

> **Install a build with `REQUIRE_APCX_SIGNATURES=1` only over signed
> CONF and APPL.** Airbreak patches invalidate the factory signatures.
> If either signature is missing or invalid, OpenFGBL stays in CAN
> service and the application does not start.

> **Keep the device and adapter powered throughout the update.** If the
> write fails, do not reset or power off the device. Restarting with an
> incomplete bootloader can leave SWD as the only recovery option.

Run the commands from the repository root. If the application is
running, leave the clinical menu and return the device to standby.
The CAN examples use a serial adapter. For SocketCAN or AirCANnect,
replace `can:/dev/ttyACM0` with your [CAN target](connection.md#can).

### CAN

Stock FGBL 2.1.0 rejects bootloader updates in the OTA format that
`as11_flash.py` builds.

The `--fgbl` option selects the bootloader and `--include-bootloader`
confirms its replacement.

```bash
python3 python/as11_flash.py -d can:/dev/ttyACM0 flash \
    --fgbl build/openfgbl/openfgbl-image.bin --include-bootloader
```

Wait for the device to restart and finish installing the update.

### fgbl-service

The service writes the bootloader directly over CAN.
`service enter` resets the device if the service is inactive.

```bash
python3 python/as11_flash.py -d can:/dev/ttyACM0 service enter
python3 python/as11_flash.py -d can:/dev/ttyACM0 service security-info
```

Continue only if `SECURITY enabled` and `FGBL protected` both read `no`.
On service 0.17.0 or later, also run [`service diagnostics`][diagnostics]
and check that `Write readiness` reads `Ready` and `OTA pending` reads
`No`.

```bash
python3 python/as11_flash.py -d can:/dev/ttyACM0 service flash \
    --fgbl build/openfgbl/openfgbl-image.bin --include-bootloader
```

The service resets the device after a successful write. If the write
fails, stay in service mode and [recover the interrupted write][recovery].

### SWD

Connect the [SWD programmer](connection.md#swd) and
[back up the firmware](openocd.md#dump-the-firmware). If OpenOCD reports
`FGBL is protected`, stop. On a protected device, `flash_fgbl` refuses
the write and `flash_new` writes only CONF and APPL.

Use `flash_fgbl` to replace just the bootloader.

```bash
./run-ocd.sh as11 \
    -c "flash_fgbl build/openfgbl/openfgbl-image.bin" -c shutdown
```

To replace all three regions instead, use `flash_new` with the
[full image](#full-firmware-image) built from this device's backup.
For the patched image from `make as11 OPENFGBL=1`, substitute
`build/as11-patched.bin` in the command below.

```bash
./run-ocd.sh as11 \
    -c "flash_new build/as11-openfgbl-full.bin" -c shutdown
```

OpenOCD verifies the write and resets the device.

### Verify the installation

After the device restarts, check the running build. If the application
has [`patch-airbreak-info`][identity], read `OpenFgblVersion` and
`OpenFgblPolicy` with [`as11_config.py get`][get]. The standard
`BootloaderIdentifier` reports a compatibility ID.

Service mode works over [BLE][service-ble] or CAN even if the
application cannot start. Over CAN, enter service mode and check
the installed firmware.

```bash
python3 python/as11_flash.py -d can:/dev/ttyACM0 service enter
python3 python/as11_flash.py -d can:/dev/ttyACM0 service diagnostics
```

The `FGBL` line should show `OpenFGBL` and the version you built. Under
`Installed firmware`, look for `OK` for all three CRCs and any required
signatures. If the device entered service mode on its own,
[check the entry reason][entry].

If the checks pass and `OTA pending` reads `No`, return to the
application.

```bash
python3 python/as11_flash.py -d can:/dev/ttyACM0 service reset
```

## Distribution

When supplying an OpenFGBL binary, give the recipient the
[Project Notice][notice] and a copy of the [OpenFGBL License 1.0][license]
or a link to it.
See sections 2-4 for modified builds, paid installation and firmware sales.
[Third-party components][third-party] have separate licenses.

[project]: https://github.com/m-kozlowski/openFGBL/tree/v0.12.0
[before]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/README.md#before-you-start
[settings]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/README.md#build-configuration
[ble]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/README.md#trusted-ble-clients
[service-key]: ../../tools/as11_config.md#devices
[bootloader]: flashing.md#check-the-installed-bootloader
[recovery]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/docs/recovery.md#recover-an-interrupted-write
[diagnostics]: ../../tools/as11_flash.md#diagnostics
[identity]: ../../as11/patch_airbreak_info.md#openfgbl-version-and-policy
[get]: ../../tools/as11_config.md#get
[service-ble]: ../../tools/as11_flash.md#openfgbl-over-ble
[entry]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/docs/recovery.md#find-the-entry-reason
[notice]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/LICENSE#L26-L27
[license]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/LICENSE
[third-party]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/third_party/README.md

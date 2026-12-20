# OpenFGBL for Air11

[OpenFGBL][project] is an open replacement for the Air11's factory
bootloader. It starts the original application or Airbreak, installs
firmware updates and has a service mode for backing up and writing
firmware over CAN and Bluetooth. Airbreak needs it on a device with the
factory 2.1.0 bootloader, because that bootloader refuses to start a
modified application.

This page covers OpenFGBL on its own: building it, installing it without
Airbreak and checking which version runs. To install Airbreak, follow the
[Quickstart](quickstart.md), which builds OpenFGBL into the image when
the device needs it. Before you replace a bootloader, read the project's
[precautions][before].

## Contents

- [Build](#build)
  - [Trusted Bluetooth clients](#trusted-bluetooth-clients)
- [Full firmware image](#full-firmware-image)
- [Install](#install)
  - [Over native CAN](#over-native-can)
  - [Over CAN in service mode](#over-can-in-service-mode)
  - [Over SWD](#over-swd)
- [Check the installation](#check-the-installation)
- [License](#license)

## Build

OpenFGBL builds without a firmware backup. Its settings live in
`openfgbl.config` in the repository root, as described in
[build settings][settings]. To use another file, pass
`OPENFGBL_CONFIG=PATH` to both commands. The first command shows the
settings that will be used, and the second builds the bootloader:

```bash
make as11-openfgbl-config
make as11-openfgbl
```

The result is the 128 KiB `build/openfgbl/openfgbl-image.bin`.

The first build asks you to accept the license. Enter `v` to read it or
`y` to accept it. `make` remembers the acceptance in your checkout until
the license changes. For an unattended build, review `openfgbl/LICENSE`
and pass its SHA-256 digest as `OPENFGBL_ACCEPT_LICENSE=<sha256>`, which
accepts it for that build only.

### Trusted Bluetooth clients

To let Bluetooth clients use the full service mode without pressing
Start/Stop on the device, add their [public keys][ble] to
`openfgbl/keys/ble/` and build again. `make as11-openfgbl-config` lists
the fingerprints of the keys it finds. On the computer,
[`as11_config.py devices service-key`][service-key] stores the path to
the matching private key, so `as11_flash.py` uses it for that device.

## Full firmware image

A full 2 MiB image combines OpenFGBL with the model definition
(`CONF`) and application (`APPL`) of an existing image, unchanged:

```bash
make as11-openfgbl-full
```

`make` takes `CONF` and `APPL` from `as11.bin`, or from `as11-apcx.bin`
if there is no `as11.bin`, and shows which file it used. The result is
`build/as11-openfgbl-full.bin`.

The image suits every installation method. Over SWD, `flash_new`
writes all of it, and over CAN in service mode, `service flash` writes
its `CONF` and `APPL` and keeps the installed bootloader. With OpenFGBL
and the unmodified `CONF` and `APPL` in one file, it is also a clean
[input](patching.md#input-file) for later Airbreak builds. To add the
Airbreak patches right away, build with `make as11 OPENFGBL=1` instead,
which writes `build/as11-patched.bin`.

## Install

> [!WARNING]
> **Keep the device and adapter powered throughout the update.** If the
> write fails, do not reset or power off the device. Restarting with an
> incomplete bootloader can leave SWD as the only way back.

The method depends on the bootloader installed now, which you can
[check over Bluetooth, CAN or SWD](quickstart.md#1-check-the-bootloader):

| Installed bootloader | Method |
|---|---|
| Factory 1.1.0, with the application running | [Native CAN](#over-native-can) |
| fgbl-service extension or OpenFGBL, without flash protection | [CAN in service mode](#over-can-in-service-mode) |
| Any bootloader without flash protection | [SWD](#over-swd) |
| Factory 2.1.0, protected | [Factory-secured devices](factory_secured.md), with a [full image](#full-firmware-image) |

The factory 2.1.0 bootloader accepts a new bootloader over CAN only if
ResMed signed it, so OpenFGBL goes onto it over SWD. Replace `TARGET` in
the CAN commands with your [CAN target](connection.md#can-targets).

### Over native CAN

Close the clinical menu and put the device in standby, then send the
bootloader:

```bash
python3 python/as11_flash.py -d TARGET flash --fgbl build/openfgbl/openfgbl-image.bin --include-bootloader
```

The tool prints `MatchingFileUpgradeTriggered` when the device accepts
the update. The device then restarts and installs OpenFGBL. When the
home screen returns, [check the installation](#check-the-installation).

### Over CAN in service mode

Enter service mode and make sure that flash protection is off:

```bash
python3 python/as11_flash.py -d TARGET service enter
python3 python/as11_flash.py -d TARGET service security-info
```

Continue only if `SECURITY enabled` and `FGBL protected` both read `no`.
Then run [`service diagnostics`][diagnostics] and check that
`Write readiness` reads `Ready` and `OTA pending` reads `No`. An older
fgbl-service extension rejects this command, and you can skip the check
there. Then write the bootloader:

```bash
python3 python/as11_flash.py -d TARGET service flash --fgbl build/openfgbl/openfgbl-image.bin --include-bootloader
```

The service restarts the device after a successful write. Then
[check the installation](#check-the-installation). If the write fails,
stay in service mode and [recover the interrupted write][recovery].

### Over SWD

> [!WARNING]
> **On a protected factory bootloader, follow [Factory-secured devices](factory_secured.md).**
> If OpenOCD reports `SECURITY: enabled` or `FGBL is protected`,
> `flash_fgbl` refuses the write and `flash_new` leaves the factory
> bootloader in place.

With the [programmer connected](connection.md#swd), write the
bootloader alone:

```bash
./run-ocd.sh as11 -c "flash_fgbl build/openfgbl/openfgbl-image.bin"
```

Or write a [full image](#full-firmware-image) built from this device's
backup, which also puts back its original `CONF` and `APPL`:

```bash
./run-ocd.sh as11 -c "flash_new build/as11-openfgbl-full.bin"
```

OpenOCD verifies the write and restarts the device. Then [check the installation](#check-the-installation)
before you [reassemble the device](disassembly.md#reassembly).

## Check the installation

With OpenFGBL installed, the `BootloaderIdentifier` that the
application reports is a compatibility value and does not show
OpenFGBL. Service mode shows the real version, over CAN or
[Bluetooth][service-ble], even if the application does not start:

```bash
python3 python/as11_flash.py -d TARGET service enter
python3 python/as11_flash.py -d TARGET service diagnostics
```

The `FGBL` line shows `OpenFGBL` and its version. Under
`Installed firmware`, all three CRCs and any required signatures should
read `OK`. If the device entered service mode on its own,
[find the entry reason][entry]. When the checks pass and `OTA pending`
reads `No`, return to the application:

```bash
python3 python/as11_flash.py -d TARGET service reset
```

Two other ways show the version as well:

- Over SWD, `./run-ocd.sh as11 -c identify` shows `OpenFGBL` and its
  version on the `Bootloader` line.
- With Airbreak and its [build information][identity] patch,
  [`as11_config.py get`][get] reads `OpenFgblVersion` over Bluetooth or
  CAN.

## License

The [OpenFGBL License 1.0][license] covers the project code and
documentation. See sections 3 and 4 for distribution and paid
installation. [Third-party components][third-party] have separate
licenses.

[project]: https://github.com/m-kozlowski/openFGBL/tree/v0.12.0
[before]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/README.md#before-you-start
[settings]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/README.md#build-configuration
[ble]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/README.md#trusted-ble-clients
[service-key]: ../../tools/as11_config.md#devices
[recovery]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/docs/recovery.md#recover-an-interrupted-write
[diagnostics]: ../../tools/as11_flash.md#diagnostics
[identity]: ../../as11/patch_airbreak_info.md#openfgbl-version-and-policy
[get]: ../../tools/as11_config.md#get
[service-ble]: ../../tools/as11_flash.md#openfgbl-over-ble
[entry]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/docs/recovery.md#find-the-entry-reason
[license]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/LICENSE
[third-party]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/third_party/README.md

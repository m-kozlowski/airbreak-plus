# as11_flash

## Name

`as11_flash.py` - build and transfer Air11 firmware and access device
storage through the [fgbl-service extension](../guide/as11/features.md#fgbl-service).

## Contents

- [Synopsis](#synopsis)
- [Description](#description)
- [Arguments](#arguments)
- [Options](#options)
  - [Container options](#container-options)
- [Commands](#commands)
  - [identify](#identify)
  - [flash](#flash)
  - [upload](#upload)
  - [build](#build)
  - [info](#info)
  - [extract](#extract)
  - [apply](#apply)
  - [targets](#targets)
- [Firmware inputs](#firmware-inputs)
- [Apply modes](#apply-modes)
  - [Apply over BLE](#apply-over-ble)
- [fgbl-service](#fgbl-service)
  - [Transport options](#transport-options)
  - [OpenFGBL over BLE](#openfgbl-over-ble)
  - [service session](#service-session)
  - [enter](#enter)
  - [info / reset](#info--reset)
  - [diagnostics](#diagnostics)
  - [service flash](#service-flash)
  - [Read storage](#read-storage)
  - [Write storage](#write-storage)
  - [RTC backup registers](#rtc-backup-registers)
- [Output](#output)
- [Environment](#environment)
- [Files](#files)
- [Exit Status](#exit-status)
- [Examples](#examples)
- [See Also](#see-also)

## Synopsis

```text
as11_flash.py build INPUT_OPTIONS -o ABC [OPTIONS]
as11_flash.py info ABC
as11_flash.py extract ABC -o BIN [--block NAME | --segment INDEX] [--base BIN] [--overwrite]
as11_flash.py targets
as11_flash.py -d DEVICE identify
as11_flash.py -d DEVICE flash INPUT_OPTIONS [OPTIONS]
as11_flash.py -d DEVICE upload ABC [OPTIONS]
as11_flash.py -d DEVICE apply ABC [OPTIONS]
as11_flash.py -d DEVICE apply --hash HEX64 [OPTIONS]
as11_flash.py -d DEVICE service [--key-file PATH] COMMAND [ARGUMENTS] [OPTIONS]
```

## Description

Build, inspect, extract, upload and apply Air11 OTA containers in formats
`0005` and `0006`. The [installed bootloader][formats] determines which
formats and targets the device accepts.
[fgbl-service](#fgbl-service) provides direct access to internal flash,
SPI NOR, SRAM and RTC backup registers.

[formats]: ../as11/ota_protocol.md#format-selection

## Arguments

| Argument | Meaning |
|----------|---------|
| `DEVICE` | [Transport target](#options) |
| `INPUT_OPTIONS` | Firmware source options listed under [Firmware inputs](#firmware-inputs) |
| `ABC` | Path to an OTA container |
| `BIN` | Path to a raw binary image, block or segment |
| `HEX64` | 64 hexadecimal digits |

## Options

Device options are accepted before or after the command.

| Option | Meaning | Default |
|--------|---------|---------|
| `-d`, `--device TARGET` | `ble:ADDRESS`, `can:TARGET` or `tcp:HOST[:PORT]`. See [connection syntax](as11_config.md#connection) | `AS11_DEVICE` |
| `--addr ADDRESS` | Compatibility shortcut for `-d ble:ADDRESS` | None |
| `-p`, `--port PORT` | Compatibility shortcut for `-d can:PORT` | None |
| `--can-flavour NAME` | `slcan` (alias `canable`), `socketcan` or `waveshare` | Inferred from target |
| `--can-frame-interval-ms MS` | CAN frame transmit interval in milliseconds | `0.25` for legacy SLCAN, `0` for Elmue/SocketCAN, `2` for Waveshare |
| `--debug` | Transport packet logging | Off |
| `-h`, `--help` | Show help | -- |

### Container options

| Option | Commands | Meaning / default |
|--------|----------|-------------------|
| `-o`, `--output ABC` | `build` | Required output container path |
| `--format {0005,0006}` | `build`, `flash` | OTA container format. Default `0005` |
| `--signing-key PEM` | `build`, `flash` | RSA-4096 private key in PEM format. Required for `0006` or `--sign-blocks` |
| `--sign-blocks` | `build`, `flash` | Sign each included CONF and APPL block and update its CRC16 |
| `--save-abc PATH` | `flash` | Save the built container |
| `--fingerprint-preset NAME` | `build`, `flash` | Compatibility preset from `build --help`. Default `auto` detects the installed release during live `flash` |
| `--conf-appl-fingerprint U32` | `build`, `flash` | Override CONF/APPL compatibility fingerprint |
| `--fgbl-appl-fingerprint U32` | `build`, `flash` | Override FGBL/APPL compatibility fingerprint |
| `--fg-security-fingerprint U32` | `build`, `flash` | FGBL public key fingerprint (`_SKF`). Default from the device for `flash`, `0` offline |
| `--fix-crc` | `build`, `flash` | Recompute block CRC16 values |
| `--force` | `build`, `flash`, `upload`, `apply ABC` | Allow the local validation failures listed below |
| `--dry-run` | `flash`, `upload` | Validate inputs offline. Saving a `0005` container with `--save-abc` requires the same fingerprints as `build` |
| `--verify-timeout SECONDS` | `flash`, `upload` | Verification and apply timeout (default `120`) |

Fingerprint options apply only to `0005`. For offline `0005` builds other
than FGCB, supply a preset or the
[required fingerprints](../as11/ota_protocol.md#0005-compatibility-fingerprints).
Explicit values override the preset. For FGBL 2.1.0, also supply
`--fg-security-fingerprint`.

| Commands | Errors treated as warnings with `--force` |
|----------|-------------------------|
| `build`, `flash`, `upload`, `apply ABC` | Block CRC16 mismatch |
| `flash`, `upload`, `apply ABC` | Bootloader replacement policy conflicts and CONF/APPL signature failures on application updates |
| `upload`, `apply ABC` | Descriptor marker, rest length, CRC32 or local container signature check failures |
| `upload` without apply | Secure-area handoff conflicts |

`--force` applies to [local validation](resmed_image.md#validation) for
one command. If the installed bootloader requires a `0006` signature,
the tool must verify it before transfer or apply.

> **Stock FGBL 2.1.0 checks block signatures after programming.** A block with
> an invalid signature can leave the device unable to boot.

## Commands

See [Firmware inputs](#firmware-inputs), [Container options](#container-options)
and [Apply modes](#apply-modes) for shared options.

### identify

```text
identify
```

Show `ApplicationIdentifier` and `BootloaderIdentifier` over RPC. When
the application reports [`OpenFgblVersion`][openfgbl-version], `Bootloader`
shows the OpenFGBL version and `Compatibility` shows `BootloaderIdentifier`.

[openfgbl-version]: ../as11/patch_airbreak_info.md#openfgbl-version-and-policy

### flash

```text
flash INPUT_OPTIONS [OPTIONS]
```

Build, upload, verify and [apply](#apply-modes) an OTA container.
Use the same [signing options](#build) as for an offline build.

```sh
as11_flash.py -d ble:as11 flash -f patched.bin
as11_flash.py -d can:can0 flash -f patched.bin --block full --include-bootloader
```

### upload

```text
upload ABC [OPTIONS]
```

Upload and verify `ABC`. The tool reads the format from the file.
Select an [apply mode](#apply-modes) to install the update after verification.

```sh
as11_flash.py -d ble:as11 upload patched.abc --apply
```

### build

```text
build INPUT_OPTIONS -o ABC [OPTIONS]
```

Build a container offline from [firmware inputs](#firmware-inputs).
The default format is `0005`.

```sh
as11_flash.py build --full patched.bin --block fgcb -o full.abc
```

To sign a `0006` container for OpenFGBL, use the private key matching
one of its [public keys][openfgbl-keys]. For an encrypted PEM file,
enter the passphrase at the terminal prompt.

```sh
as11_flash.py build --full as11.bin --format 0006 \
    --signing-key owner-private.pem -o update.abc
```

By default, `--format 0006` signs only the container. CONF and APPL
keep their signatures from the input image. In either format,
`--sign-blocks` signs each included CONF and APPL block with
`--signing-key`. Signing requires an existing type 1 signature or
an empty signature area.

To verify a saved file with `info`, `extract`, `upload` or `apply ABC`,
save the public key as `keys/fgbl/<skf>.pem`. Use the eight lowercase
hex digits of the SKF printed by `build`. OpenFGBL reports only its
first key's SKF over RPC. If a required signature matches another local
key, the tool warns that it cannot confirm whether the device trusts it.

[openfgbl-keys]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/README.md#public-keys

### info

```text
info ABC
```

Show the target, segment offsets, flash destinations and firmware block
checks. Trailing bytes outside the declared container are reported
separately.

For `0005`, show the compatibility fingerprints and container CRCs.
For [`0006` PacificFG](../as11/ota_protocol.md#pacificfg-signed-container),
show the signed metadata in hex and check the container signature
against the public keys in `keys/fgbl/`.

`not checked` gives the reason a check could not run. `unverified` means
the host could not establish a match with the available keys. `invalid`
means verification failed with a specific required key.

### extract

```text
extract ABC -o BIN [--block NAME | --segment INDEX] [--base BIN] [--overwrite]
```

Extract firmware or a raw segment from a `0005` or `0006` PacificFG
container. The default output is a 2 MiB image with segments at their
flash addresses and gaps filled with `0xFF`.

| Option | Meaning |
|--------|---------|
| `-o`, `--output BIN` | Required output path |
| `--block NAME` | Extract a [named region](#firmware-inputs). Default `full` |
| `--segment INDEX` | Copy one segment verbatim by its zero-based index from `info` |
| `--base BIN` | Supply blocks outside the OTA target from a complete 2 MiB image. Incompatible with `--segment` |
| `--overwrite` | Replace an existing output file. The output path must differ from both inputs |

| Input | Result |
|-------|--------|
| APCX without `--base` | A full image has an empty FGBL. Use `--block APCX` for CONF and APPL only |
| Partial container | Missing data in the selection is an error. Available blocks are checked independently |
| Container CRC mismatch or unverified container signature | Warning. Extracted bytes are unchanged |
| Trailing bytes | Excluded from the output |

```sh
as11_flash.py extract downloaded.abc --base original.bin -o firmware.bin
as11_flash.py extract downloaded.abc --block conf -o conf.bin
as11_flash.py extract downloaded.abc --segment 0 -o segment0.bin
```

### apply

```text
apply ABC [OPTIONS]
apply --hash HEX64 [OPTIONS]
```

Apply a verified upload. Supply the original `ABC` file for the same
checks as `upload`. With only the SHA-256 hash, the tool cannot check
the container or its compatibility with the installed bootloader.

| Option | Meaning |
|--------|---------|
| `--hash HEX64` | SHA-256 of the uploaded container |
| `--authentication HEX64` | Precomputed HMAC. Implies [authenticated apply](#apply-modes) and excludes `--key` and `--key-file` |
| `--force` | With a host `ABC` file, allow the same [local validation failures](#container-options) as `upload` |

```sh
as11_flash.py -d ble:as11 apply patched.abc
as11_flash.py -d can:/dev/ttyACM0 apply --hash HASH64 --authentication HMAC64
```

### targets

```text
targets
```

List firmware input combinations and their inferred OTA targets.

## Firmware inputs

`build`, `flash` and `service flash` accept raw blocks or images containing
the requested blocks. Individual block options override `--full`.

| Inputs | Default target | Content | Target aliases |
|--------|----------------|---------|----------------|
| `--fgbl PATH` | `FGBL` | Bootloader | `bootloader` |
| `--conf PATH` | `CONF` | Configuration | `config` |
| `--appl PATH` | `APPL` | Application | `app`, `firmware` |
| `--conf PATH --appl PATH` or `-f PATH` | `APCX` | CONF and APPL | `conf+app`, `config+firmware` |
| `--fgbl PATH --conf PATH --appl PATH` | `FGCB` | Complete internal flash | `full`, `all` |

| Option | Selection |
|--------|-----------|
| `-f`, `--full PATH` | Complete 2 MiB image or raw 1920 KiB APCX (CONF and APPL) |
| `--block NAME` | Select a target fully covered by the inputs. Names and aliases are case-insensitive |
| `--include-bootloader` | Required for `flash` and `service flash` targets containing FGBL. With `--full` and no `--block`, selects FGCB |

**Flashing erases the selected target before programming it.**

## Apply modes

| Flag | Effect |
|------|--------|
| no apply flag on `upload` | Stop after verification |
| no apply flag on BLE `flash`/`apply` | Authenticated apply |
| no apply flag on CAN/TCP `flash`/`apply` | Plain apply |
| `--apply`, `--apply-authenticated` | Authenticate the update with the device's OTA key |
| `--apply-plain` | Apply without authentication |
| `--reset-settings` | Restore default settings on plain apply (default off) |
| `--key HEX64` | Device OTA key for HMAC authentication as 64 hex characters |
| `--key-file PATH` | Device OTA key for HMAC authentication as 32 raw bytes or hex text |

`--key` and `--key-file` are mutually exclusive. If omitted, the tool uses
`$AS11_OTA_KEY`, then the stored BLE device `otaKey`.

### Apply over BLE

| Mode | Requirement |
|------|-------------|
| Authenticated (default) | [Device-specific OTA key](../as11/ota_protocol.md#retrieving-the-local-ota-key) or a precomputed HMAC for `apply` |
| `--apply-plain` | Firmware with [`ApplyUpgrade` enabled for encrypted BLE](../as11/rpc_protocol.md#rpc-permission-selectors) |

## fgbl-service

`service` requires [OpenFGBL](https://github.com/m-kozlowski/openFGBL) or
the Airbreak [`--patch-fgbl-service` extension](../guide/as11/service_dump.md).

### Transport options

| Transport | Service entry |
|-----------|---------------|
| CAN, AirCANnect TCP | `service enter`, `service flash` and commands with `--enter` reset the device if the service is inactive |
| [OpenFGBL over BLE](#openfgbl-over-ble) | [Start service mode](https://github.com/m-kozlowski/openFGBL/blob/master/docs/recovery.md#connect-over-ble) before connecting |

| Option | Meaning | Default |
|--------|---------|---------|
| `--enter` | Request [service mode](#enter) before the command (30-second entry window) | Off |
| `--timeout SECONDS` | Response timeout, entry window for `enter`, or total scan time for `diagnostics` | `5` (`30` for `enter` and `diagnostics`) |
| `--block-size FRAMES` | Direct CAN receive block size, `0..255` (`0` for unlimited) | `255` |
| `--key-file PATH` | OpenFGBL BLE client key (unencrypted X25519 private key in PEM format) | [`devices service-key`](as11_config.md#devices) or a fresh key per connection |

### OpenFGBL over BLE

`-d ble:TARGET` accepts a MAC address, UUID, stored alias, or unique
advertised name (`OpenFGBL-XXXXXXXX`). If prompted, press Start/Stop
within 30 seconds to approve the connection. See
[Trusted BLE clients](https://github.com/m-kozlowski/openFGBL#trusted-ble-clients).

### service session

```text
service session [--enter] [OPTIONS]
```

Run one command per line on a single connection, omitting the `service`
prefix. Set [transport options](#transport-options) at startup. Individual
commands can override `--timeout`.

| Input | Effect |
|-------|--------|
| `help [COMMAND]` | List commands or show command help |
| `quit`, `exit`, `q`, Ctrl+D | Disconnect without resetting the device |
| Command that resets the device | End the session after reset |
| Pipe or file | Stop at the first error |

### enter

```text
service enter [--timeout SECONDS]
```

Over CAN, `enter` reuses an active service or resets the device and sends
the entry burst until the service responds or the timeout expires.
Output matches [`service info`](#info--reset). See
[transport options](#transport-options) and
[manual entry](../guide/as11/service_dump.md#enter-service-mode).

### info / reset

```text
service info [--timeout SECONDS]
service security-info [--timeout SECONDS]
service reset [--timeout SECONDS]
```

| Command | Result |
|---------|--------|
| `info` | Service version and bootloader build ID. Service 0.17.0+ also reports entry reason, failure and retry details |
| `security-info` | Protection flags and public key digests. Service 0.16.0+ adds signature requirements by region and bootloader replacement policy by OTA format |
| `reset` | Leave service mode and reset the device. Release Start/Stop first for a normal boot |

### diagnostics

```text
service diagnostics [--full] [--json] [--timeout SECONDS]
```

Report service entry, firmware integrity, hardware and OTA status
(read-only, service 0.17.0+).

| Option | Meaning | Default |
|--------|---------|---------|
| `--full` | Check the staged file on OpenFGBL (CRC32 for `0005`, RSA-PSS when required for `0006`) | Identify format and target |
| `--json` | Print JSON with numeric [diagnostic codes](https://github.com/m-kozlowski/fgbl-service-core/blob/master/docs/protocol.md#diagnostics-0x0a) | Text |

A staged file can be present without a pending update. `N/A` means the
check does not apply. `Not checked` means it was skipped.

### service flash

```text
service flash INPUT_OPTIONS [OPTIONS]
```

Program the selected [firmware regions](#firmware-inputs), verify and reset.
A failed write leaves the service active.

| Option | Meaning | Default |
|--------|---------|---------|
| `--fix-crc` | Recompute block CRC16 values | Off |
| `--force` | Allow a block CRC16 mismatch | Off |

```sh
as11_flash.py -d can:/dev/ttyACM0 service flash -f patched.bin --block APPL
as11_flash.py -d can:/dev/ttyACM0 service flash --conf conf.bin --appl appl.bin
```

### Read storage

```text
service read-flash FILE [REGION | OFFSET LENGTH] [--enter] [OPTIONS]
service read-nor FILE [VOLUME | OFFSET LENGTH] [--enter] [OPTIONS]
service read-bkpsram FILE [OFFSET LENGTH] [--enter] [OPTIONS]
service read-sram FILE [OFFSET LENGTH] [--enter] [OPTIONS]
service ota-key FILE [--enter] [OPTIONS]
```

Save the selected bytes to `FILE` and leave the service active. Omit the
range to read the entire target. `LENGTH` is a positive byte count.

| Command | Target | `OFFSET` | Named selection |
|---------|--------|----------|-----------------|
| `read-flash` | 2 MiB internal flash | Absolute address from `0x08000000` | `REGION` from [Firmware inputs](#firmware-inputs) |
| `read-nor` | 16 MiB SPI NOR | Zero-based | [`VOLUME`](as11_nor_tool.md#layout) = `settings`, `datalog`, `upgrade` or `nor:0` to `nor:2` |
| `read-bkpsram` | 4 KiB backup SRAM | Zero-based | -- |
| `read-sram` | 512 KiB AXI SRAM | Absolute address from `0x24000000` | -- |

`ota-key` writes 64 hexadecimal characters for [authenticated apply](#apply-modes).

```sh
as11_flash.py -d can:/dev/ttyACM0 service read-flash part.bin 0x08040000 0x20000
as11_flash.py -d can:/dev/ttyACM0 service read-nor settings.bin settings
```

### Write storage

```text
service write-flash FILE [REGION | OFFSET LENGTH] [OPTIONS]
service write-nor FILE [OFFSET LENGTH] [OPTIONS]
service write-bkpsram FILE [OFFSET LENGTH] [OPTIONS]
service write-sram FILE OFFSET LENGTH [OPTIONS]
```

Write and verify data from `FILE`. Supply either the selected bytes or a
complete target image. [Read storage](#read-storage) defines the offsets
and sizes. Omitting an optional range selects the entire target.

| Command | Range requirements |
|---------|--------------------|
| `write-flash` | Erases the selected region or range. Align offset and length to 128 KiB |
| `write-nor` | Erases the selected range. Align offset and length to 64 KiB |
| `write-bkpsram` | Optional byte range |
| `write-sram` | Explicit address and length required |

Writing AXI SRAM used by the running service can interrupt the connection.

```sh
as11_flash.py -d can:/dev/ttyACM0 service write-flash flash.bin APPL
as11_flash.py -d can:/dev/ttyACM0 service write-bkpsram bkpsram.bin
```

### RTC backup registers

```text
service read-rtc-bkp [INDEX] [--enter] [OPTIONS]
service write-rtc-bkp INDEX VALUE [OPTIONS]
```

| Argument | Values |
|----------|--------|
| `INDEX` | `0..31` or a register name such as `BKP3R`. Omit to read all 32 registers |
| `VALUE` | Unsigned 32-bit integer in decimal or `0x`-prefixed hexadecimal |

## Output

| Destination | Content |
|-------------|---------|
| stdout | Text reports, OTA progress and `service diagnostics --json` output |
| stderr | Service transfer progress, transport logs, warnings and errors |
| Output files | OTA containers, extracted images or segments, raw storage dumps and hex OTA keys |

A failed `service read-*` transfer leaves the bytes already received in `FILE`.

## Environment

| Variable | Meaning |
|----------|---------|
| `AS11_DEVICE` | Target in `-d` format when `-d`, `--addr` and `--port` are omitted |
| `AS11_OTA_KEY` | OTA key used when no explicit key argument is supplied |

## Files

| File | Use |
|------|-----|
| `~/.as11_ble.json` | BLE pairing, aliases, `otaKey` and `serviceKeyFile` |
| `--key-file PATH` for authenticated apply | Device-specific OTA key, binary or hex text |
| `service --key-file PATH` | [OpenFGBL BLE client key](#openfgbl-over-ble) |
| `ABC` | OTA container used by `info`, `upload`, or `apply` |

## Exit Status

| Status | Meaning |
|--------|---------|
| `0` | Operation completed |
| `1` | Target, file, validation, transport, RPC, or timeout error |
| `2` | Invalid command-line syntax or argument type |
| `130` | Interrupted by Ctrl-C |

## Examples

Build, upload and apply an application update in separate steps.

```sh
as11_flash.py build --appl patched.bin --fingerprint-preset 16.8.5.0 -o patched.abc
as11_flash.py -d can:can0 upload patched.abc
as11_flash.py -d can:can0 apply patched.abc
```

Read the entire NOR and inspect the dump.

```sh
as11_flash.py -d can:can0 service enter
as11_flash.py -d can:can0 service read-nor nor.bin
as11_flash.py -d can:can0 service reset
as11_nor_tool.py nor.bin info
```

## See Also

[OTA protocol](../as11/ota_protocol.md),
[fgbl-service protocol](../as11/bootloader_service_protocol.md),
[as11_config](as11_config.md), [as11_nor_tool](as11_nor_tool.md),
[Air11 flashing guide](../guide/as11/flashing.md).

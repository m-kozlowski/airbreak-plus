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
  - [enter](#enter)
  - [info / reset](#info--reset)
  - [diagnostics](#diagnostics)
  - [service flash](#service-flash)
  - [Read storage](#read-storage)
  - [Write storage](#write-storage)
  - [Transport options](#transport-options)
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
as11_flash.py -d DEVICE flash INPUT_OPTIONS [OPTIONS]
as11_flash.py -d DEVICE upload ABC [OPTIONS]
as11_flash.py -d DEVICE apply ABC [OPTIONS]
as11_flash.py -d DEVICE apply --hash HEX64 [OPTIONS]
as11_flash.py -d DEVICE service COMMAND [ARGUMENTS] [OPTIONS]
```

## Description

Builds, inspects and extracts OTA containers, checks firmware CRCs, uploads images,
verifies staging, and applies upgrades. Selects and combines firmware regions
from complete images or separate blocks.

With fgbl-service, the tool can program firmware and read or write
internal flash, external NOR, SRAM and RTC backup registers.

## Arguments

| Argument | Meaning |
|----------|---------|
| `DEVICE` | Transport target; see the device options below |
| `INPUT_OPTIONS` | Firmware source options listed under [Firmware inputs](#firmware-inputs) |
| `ABC` | Host path to an OTA container; output for `build`, input for `info`, `extract`, `upload`, and `apply` |
| `HEX64` | SHA-256 container hash as 64 hexadecimal digits |

## Options

Device options are accepted before or after the command.

| Option | Meaning | Default |
|--------|---------|---------|
| `-d`, `--device TARGET` | `ble:ADDRESS`, `can:TARGET`, or `tcp:HOST[:PORT]` | `AS11_DEVICE` |
| `--addr ADDRESS` | Compatibility shortcut for `-d ble:ADDRESS` | None |
| `-p`, `--port PORT` | Compatibility shortcut for `-d can:PORT` | None |
| `--can-flavour NAME` | `slcan`, `socketcan`, or `waveshare`; `canable` aliases `slcan` | Inferred from target |
| `--can-frame-interval-ms MS` | CAN frame transmit interval in milliseconds | Legacy SLCAN: `0.25`; Elmue/SocketCAN: `0`; Waveshare: `2` |
| `--debug` | Transport packet logging | Off |
| `-h`, `--help` | Show help | -- |

BLE targets accept a MAC, UUID, or stored alias. TCP targets use the AirCANnect
bridge, default port `39011`. See [connection syntax](as11_config.md#connection).

### Container options

| Option | Commands | Meaning / default |
|--------|----------|-------------------|
| `--fingerprint-preset NAME` | `build`, `flash` | Default `auto`: live `flash` queries `ApplicationIdentifier`; for FGBL-only updates, a missing application preset falls back to `BootloaderIdentifier`. Offline `build` requires an explicit preset or fingerprint overrides when needed |
| `--conf-appl-fingerprint U32` | `build`, `flash` | Override CONF/APPL compatibility fingerprint |
| `--fgbl-appl-fingerprint U32` | `build`, `flash` | Override FGBL/APPL compatibility fingerprint |
| `--fg-security-fingerprint U32` | `build`, `flash` | Select the FGBL public-key digest by `_SKF`; queried live, zero offline |
| `--fix-crc` | `build`, `flash` | Repair input CRC footers in memory |
| `--force` | `build`, `flash`, `upload`, `apply ABC` | Allow the local validation failures listed below |
| `--dry-run` | `flash`, `upload` | Validate and preview the plan offline; `flash` requires explicit fingerprints when automatic discovery would need the device |
| `--verify-timeout SECONDS` | `flash`, `upload` | `CheckUpgradeFile` and apply timeout; default `120` |

`build --help` lists fingerprint presets. Individual fingerprint options
override preset values.

| Commands | Accepted with `--force` |
|----------|-------------------------|
| `build`, `flash`, `upload`, `apply ABC` | A block CRC16 mismatch, with any bootloader |
| `flash`, `upload`, `apply ABC` | A `CONF` or `APPL` signature that fails verification when the device reports FGBL 2.1.0 and the update leaves the device's FGBL in place |
| `upload`, `apply ABC` | Selected container errors, including descriptor and payload CRC32 mismatches |

The bootloader determines which checks a block must pass; see
[resmed_image validation](resmed_image.md#validation). For live OTA, the
client uses the incoming FGBL if the update includes one, and otherwise the
device's `BootloaderIdentifier`.

If `upload` requires `--force`, repeat it for a separate `apply ABC`.
To repair the CRC16 before creating the container, use `build --fix-crc`
or `flash --fix-crc`.

> **Stock FGBL 2.1.0 checks block signatures after programming.** A block with
> an invalid signature can leave the device unable to boot.

For the security fingerprint, live `flash` reads `_SBA` and `_SKF` unless
overridden. When `_SBA` is `No`, it uses zero. An offline `build` for a device
with FGBL 2.1.0 requires `--fg-security-fingerprint`; the full digest is
derived from the matching public key in `keys/fgbl/`.

Input options and target selection are listed under [Firmware inputs](#firmware-inputs).
Apply options are listed under [Apply modes](#apply-modes).

## Commands

### flash

```text
flash INPUT_OPTIONS [OPTIONS]
```

Build, upload, verify, and apply an OTA container from
[firmware inputs](#firmware-inputs), using authenticated apply on BLE and
plain apply on CAN/TCP by default.

| Option | Meaning |
|--------|---------|
| `--save-abc PATH` | Save the built container |

Shared flags are listed under [Container options](#container-options) and
[Apply modes](#apply-modes).

```sh
as11_flash.py -d ble:as11 flash -f patched.bin
as11_flash.py -d can:can0 flash -f patched.bin --block full --include-bootloader
```

### upload

```text
upload ABC [OPTIONS]
```

Upload a pre-built `ABC` container and stop after `CheckUpgradeFile` by default.

| Option | Meaning | Default |
|--------|---------|---------|
| `--apply`, `--apply-authenticated` | Apply after verification, using an OTA key | Off |
| `--apply-plain` | Apply after verification without authentication | Off |

Validation and timeout flags are in [Container options](#container-options);
keys and reset settings are in [Apply modes](#apply-modes).

```sh
as11_flash.py -d ble:as11 upload patched.abc
as11_flash.py -d ble:as11 upload patched.abc --apply
```

### build

```text
build INPUT_OPTIONS -o ABC [OPTIONS]
```

Assemble an `ABC` container offline from [firmware inputs](#firmware-inputs).

| Option | Meaning |
|--------|---------|
| `-o`, `--output PATH` | Required output container path |

Use the input release's [fingerprint preset](#container-options) for targets
with release-specific fingerprints. Offline builds do not require
`--include-bootloader`.

```sh
as11_flash.py build --appl patched.bin --fingerprint-preset 16.8.5.0 -o patched.abc
as11_flash.py build --full patched.bin --block fgcb -o full.abc
```

### info

```text
info ABC
```

Inspect an existing `.abc` container.

Displays target, compatibility fingerprints, segment file offsets and flash
destinations, and CRC results. Bytes after the declared container end are
reported separately and excluded from payload CRC and segment decoding.

```sh
as11_flash.py info patched.abc
```

### extract

```text
extract ABC -o BIN [--block NAME | --segment INDEX] [--base BIN] [--overwrite]
```

Extract a `0005` container offline. By default, reconstruct a 2 MiB internal-flash
image, placing each segment at its destination address and filling gaps with
`0xFF`. CRCs are reported but not repaired; a CRC mismatch produces a warning.
A partial container can supply a complete block or segment when all bytes needed
for that selection are present. Missing bytes inside the selection are an error;
they are not filled with `0xFF`. The whole-payload CRC cannot be verified for a
partial container; extracted blocks still have their own CRCs checked.

| Option | Meaning |
|--------|---------|
| `-o`, `--output BIN` | Required output path |
| `--block NAME` | Output `full` (default), `CONF`, `APPL`, `APCX`, or `FGBL`; accepts the same aliases as `build --block` |
| `--segment INDEX` | Extract one segment verbatim, using its zero-based index from `info` |
| `--base BIN` | Complete 2 MiB image supplying blocks outside the OTA target |
| `--overwrite` | Replace an existing output; input files are never overwritten |

For an APCX update, `--base` supplies FGBL. Gaps inside CONF and APPL remain
`0xFF`, not bytes from the base image. Without a base, a reconstructed full image
has an empty bootloader and is not a complete device backup. Select `--block apcx`
to extract only the updated range. Trailing bytes beyond the declared container
end are excluded from extraction.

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

Apply a previously uploaded and verified container without repeating
`CheckUpgradeFile`.

| Option | Meaning |
|--------|---------|
| `--hash HEX64` | Successful upload's SHA-256 instead of a host `ABC` file |
| `--authentication HEX64` | Precomputed HMAC instead of an OTA key |
| `--force` | With a host `ABC` file, allow the same [local validation failures](#container-options) as `upload` |

Default apply mode and key sources are listed under [Apply modes](#apply-modes).
The host file must be the same container that was uploaded.

```sh
as11_flash.py -d ble:as11 apply patched.abc
as11_flash.py -d can:/dev/ttyACM0 apply --hash HASH64 --authentication HMAC64
```

### targets

```text
targets
```

List firmware input combinations and their inferred OTA targets.

```sh
as11_flash.py targets
```

## Firmware inputs

| Inputs | OTA target | Content | `flash` confirmation |
|--------|------------|---------|--------------------------------|
| `--fgbl PATH` | `FGBL` | bootloader and lower updater | `--include-bootloader` |
| `--conf PATH` | `CONF` | model definition | -- |
| `--appl PATH` | `APPL` | application firmware | -- |
| `--conf PATH --appl PATH` | `APCX` | model definition and application firmware | -- |
| `--fgbl PATH --conf PATH --appl PATH` | `FGCB` | complete internal flash | `--include-bootloader` |
| `-f PATH` / `--full PATH` | `APCX` | configuration and application from a complete image | -- |
| `-f PATH --include-bootloader` | `FGCB` | complete internal flash | `--include-bootloader` |

Each regional option accepts an exact raw region or a complete 2 MiB image.
`-f`, `--full` requires a complete image. A regional option supplied alongside
`--full` replaces that region's source.

`--block NAME` selects a target from the supplied regions; without it, the
input combination determines the target. Inputs must cover the target without
gaps; additional regions are ignored. Names and aliases are case-insensitive.

| Target | Aliases |
|--------|---------|
| `FGBL` | `bootloader` |
| `CONF` | `config` |
| `APPL` | `app`, `firmware` |
| `APCX` | `conf+app`, `config+firmware` |
| `FGCB` | `full`, `all` |

Offline `build` defaults a complete image to `APCX`; use `--block FGCB`
for a complete-image container. Live `flash` and `service flash` require
`--include-bootloader` for any target containing `FGBL`.
The updater erases the selected target before programming it.

## Apply modes

| Flag | Effect |
|------|--------|
| no apply flag on `upload` | Verify only; stop after `CheckUpgradeFile` |
| no apply flag on BLE `flash`/`apply` | authenticated apply |
| no apply flag on CAN/TCP `flash`/`apply` | plain `ApplyUpgrade` |
| `--apply` | Use `ApplyAuthenticatedUpgrade` |
| `--apply-authenticated` | Synonym for `--apply` |
| `--apply-plain` | Use `ApplyUpgrade` (unauthenticated) |
| `--reset-settings` | Send `resetSettingsToDefault=true`; plain apply only; default is false |
| `--key HEX64` | OTA signing key as 64 hex characters |
| `--key-file PATH` | OTA signing key as 32 raw bytes or hex text |

`upload` and `flash` always run `CheckUpgradeFile` before applying.

Authenticated apply resolves the OTA signing key from `--key`, `--key-file`,
`$AS11_OTA_KEY`, or a stored BLE device `otaKey`. The standalone `apply`
command can instead receive the resulting HMAC through `--authentication`.

### Apply over BLE

| Mode | Requirement |
|------|-------------|
| Authenticated (default) | Device-specific OTA key; see [key retrieval](../as11/ota_protocol.md#retrieving-the-local-ota-key) |
| `--apply-plain` | Firmware with `ApplyUpgrade` enabled for encrypted BLE, e.g. `patch-rpc-permissions` installed through SWD or CAN |

CAN exposes plain `ApplyUpgrade` natively, without a key or permission patch.
Encrypted-BLE selectors are listed in
[RPC permissions](../as11/rpc_protocol.md#rpc-permission-selectors).

## fgbl-service

The `service` command communicates with fgbl-service over CAN or an
AirCANnect TCP bridge. [OpenFGBL](https://github.com/m-kozlowski/openFGBL)
includes fgbl-service. On a stock Air11 bootloader, Airbreak adds it
with `--patch-fgbl-service`. See the
[installation and entry guide](../guide/as11/service_dump.md).

| Command | Operation |
|---------|-----------|
| `enter` | Enter service mode, or report an already-running service |
| `info` | Report service identity and entry reason |
| `diagnostics` | Show entry details and run read-only checks |
| `security-info` | Report current protection, signature requirements and public key digests |
| `reset` | Leave service mode and reset |
| `flash` | Program selected firmware regions and reset |
| `read-flash` / `write-flash` | Read/write internal flash |
| `read-nor` / `write-nor` | Read/write physical NOR |
| `ota-key` | Save the device-specific OTA key as 64 hexadecimal characters |
| `read-bkpsram` / `write-bkpsram` | Read/write backup SRAM |
| `read-sram` / `write-sram` | Read/write AXI SRAM |
| `read-rtc-bkp` / `write-rtc-bkp` | Read/write RTC backup registers |

### enter

```text
service enter [--timeout SECONDS]
```

Report an already-running service without resetting it, or send
`ResetDevice(Fast)` and request service mode during reboot. Once connected,
`enter` displays the same entry details as [`info`](#info--reset).

| Option | Meaning | Default |
|--------|---------|---------|
| `--timeout SECONDS` | Entry window | `30` |

Direct CAN sends a continuous 1 Mbit/s entry burst with `INFO` probes every
100 ms until the service responds. AirCANnect runs this sequence at the
bridge and handles the response as described in the
[TCP service protocol](../as11/bootloader_service_protocol.md#aircannect-tcp-transport).

For manual entry, hold Start/Stop or send the CAN entry burst during reset
or power-on. Release the button or stop the burst when the status LED starts
alternating between white and green.

```sh
as11_flash.py -d can:/dev/ttyACM0 service enter
```

### info / reset

```text
service info [--timeout SECONDS]
service security-info [--timeout SECONDS]
service reset [--timeout SECONDS]
```

`info` reports the service version and bootloader build ID. With service
0.17.0 or later it also reads the entry reason, failure and retry details
recorded when the session started.

Release Start/Stop before `reset` to request a normal boot.

`security-info` reads the current hardware flags and the running
bootloader's policy. With service 0.16.0 or later it shows separate
FGBL and CONF/APPL signature requirements and whether each OTA format
allows bootloader replacement. Older services provide a subset of these
fields. A missing value is reported as unknown.

| Option | Meaning | Default |
|--------|---------|---------|
| `--timeout SECONDS` | Service response timeout | `5` |

```sh
as11_flash.py -d tcp:aircannect service info
as11_flash.py -d can:/dev/ttyACM0 service reset
```

### diagnostics

```text
service diagnostics [--full] [--json] [--timeout SECONDS]
```

Run read-only checks in an active service session (service 0.17.0 or
later). The report shows the original entry reason and any retry, then
current hardware status and pending OTA requests.

Both bootloaders report the CPU clock and SPI NOR JEDEC ID and check
the CRC16 of installed CONF and APPL. The Airbreak extension also checks
the FGBL CRC16 on stock 1.1. Stock 2.1 has no FGBL CRC16 footer, so that
field reads `N/A`. A skipped check reads `Not checked`.

OpenFGBL also checks its own CRC16 and required region signatures.
The default scan identifies the format and target of a staged update.
A staged file can be present without a pending update.

Use `--full` on OpenFGBL to read the entire staged file. For `0005` this
checks the container CRC32. For `0006` it verifies the RSA-PSS signature
only when the bootloader requires it.

Use `--json` to print the report with numeric
[diagnostic codes](https://github.com/m-kozlowski/fgbl-service-core/blob/master/docs/protocol.md#diagnostics-0x0a).
The timeout covers the whole scan, including any follow-up requests.

### service flash

```text
service flash INPUT_OPTIONS [OPTIONS]
```

Enter service mode if necessary, program selected internal-flash regions,
verify each fragment by readback, and reset.

| Option | Meaning | Default |
|--------|---------|---------|
| `--fix-crc` | Repair input CRC footers in memory before programming | Off |
| `--force` | Allow a block CRC16 mismatch, with any bootloader | Off |

[Firmware inputs](#firmware-inputs) and [Transport options](#transport-options)
apply. CRC checks run before connecting. An already-running service is reused
without an initial reset; a failed write leaves it active for another attempt.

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

`read-flash` reads internal STM32 flash, `read-nor` reads the physical SPI NOR,
`read-bkpsram` reads the 4 KiB battery-backed SRAM, and `read-sram` reads the
512 KiB AXI SRAM. Their default range is the complete target. `ota-key` reads
just the key and writes a hex file for `--key-file`. All read commands require
an output file `FILE`. `--enter` first
enters service mode as [enter](#enter) does, within a 30-second entry window;
the service stays active after the read.
`REGION` selects a named flash region. `OFFSET` and `LENGTH` select a byte
range: flash uses absolute addresses from `0x08000000`; NOR and backup SRAM
use zero-based offsets. Backup-SRAM offset zero corresponds to `0x38800000`;
AXI SRAM uses absolute addresses starting at `0x24000000`.

`VOLUME` selects `settings`, `datalog`, or `upgrade` (also `nor:0`, `nor:1`,
or `nor:2`). The file contains only that physical volume, starting at file
offset zero. Volume sizes and NOR offsets are listed in the
[NOR layout](as11_nor_tool.md#layout).

Flash reads accept the named regions `FGBL`, `CONF`, `APPL`, `APCX`, and
`FGCB`, together with their normal `as11_flash.py` aliases. For the raw
`read-*` commands, a failed transfer leaves the bytes received before the
failure in that file.

Complete NOR and single-volume dumps can be inspected and extracted with
[`as11_nor_tool.py`](as11_nor_tool.md).

```sh
as11_flash.py -d can:/dev/ttyACM0 service read-flash part.bin 0x08040000 0x20000
as11_flash.py -d can:/dev/ttyACM0 service read-flash device-dump.bin --enter
as11_flash.py -d tcp:aircannect service read-nor nor.bin
as11_flash.py -d can:/dev/ttyACM0 service read-nor settings.bin settings
```

### Write storage

```text
service write-flash FILE [REGION | OFFSET LENGTH] [OPTIONS]
service write-nor FILE [OFFSET LENGTH] [OPTIONS]
service write-bkpsram FILE [OFFSET LENGTH] [OPTIONS]
service write-sram FILE OFFSET LENGTH [OPTIONS]
```

`write-flash` and `write-nor` erase the selected storage units, program them,
and verify each fragment by readback.

`FILE` is the host input image; range arguments follow [Read storage](#read-storage).
Ranges must align to the storage erase unit: 128 KiB for internal flash and
64 KiB for SPI NOR.

`write-bkpsram` writes backup SRAM directly and verifies it without erase. Its
offset is relative to `0x38800000`; without a range it writes all 4096 bytes.
`write-sram` writes the selected AXI SRAM range directly and verifies it without
erase. The range is required. Writing memory used by the running service can
interrupt the connection before verification completes.

For a named flash region or numeric range, the input may contain either that
range alone or the complete 2 MiB internal-flash image. A numeric SPI-NOR range
similarly accepts either the selected range or a complete physical-NOR image.

```sh
as11_flash.py -d can:/dev/ttyACM0 service write-flash flash.bin APPL
as11_flash.py -d can:/dev/ttyACM0 service write-bkpsram bkpsram.bin
```

### RTC backup registers

```text
service read-rtc-bkp [INDEX] [--enter] [OPTIONS]
service write-rtc-bkp INDEX VALUE [OPTIONS]
```

`INDEX` is `0..31` or a register name such as `BKP3R`. Without an index,
`read-rtc-bkp` prints all 32 values. `VALUE` is an unsigned 32-bit integer in
decimal or `0x`-prefixed hexadecimal. Writes are verified by the service.

```sh
as11_flash.py -d can:/dev/ttyACM0 service read-rtc-bkp BKP3R
```

### Transport options

Storage reads and writes use LZ4 compression when the Python `lz4` module and
service support it. AXI SRAM transfers use uncompressed blocks.

| Option | Meaning | Default |
|--------|---------|---------|
| `--timeout SECONDS` | Response timeout, entry window for `enter` or scan timeout for `diagnostics` | `5` (`30` for `enter` and `diagnostics`) |
| `--block-size FRAMES` | Direct CAN receive block size, `0..255`; `0` disables intermediate Flow Control | `255` |

Direct CAN advertises zero separation time. AirCANnect selects its own receive
block size. Device flow control and framing are specified in the
[service protocol](../as11/bootloader_service_protocol.md#iso-tp-framing).

## Output

Text identity, container, validation, and transfer reports. Transport logs and
errors go to stderr. `build`, `--save-abc`, and service storage reads write binary
files; failed storage reads leave partial output at the requested path.

## Environment

| Variable | Meaning |
|----------|---------|
| `AS11_DEVICE` | Optional target in `-d` format; explicit `-d`, `--addr`, or `--port` takes precedence |
| `AS11_OTA_KEY` | OTA key used when no explicit key argument is supplied |

## Files

| File | Use |
|------|-----|
| `~/.as11_ble.json` | BLE pairing, aliases, and fallback `otaKey` |
| `--key-file PATH` | Device-specific OTA key, binary or hex text |
| `ABC` | OTA container used by `info`, `upload`, or `apply` |

## Exit Status

| Status | Meaning |
|--------|---------|
| `0` | Operation completed |
| `1` | Target, file, validation, transport, RPC, or timeout error |
| `2` | Invalid command-line syntax or argument type |
| `130` | Interrupted by Ctrl-C |

## Examples

Build an application container, verify its upload, then apply it:

```sh
as11_flash.py build --appl patched.bin --fingerprint-preset 16.8.5.0 -o patched.abc
as11_flash.py -d can:can0 upload patched.abc
as11_flash.py -d can:can0 apply patched.abc
```

Enter service mode, capture NOR, then inspect the dump:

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

# Air11 OTA Protocol

Air11 firmware upgrades are staged through RPC, verified by the running
application, then applied after reboot by the lower updater path.

The local BLE and CAN upload flows use the same RPC methods and OTA container
formats.

## Contents

- [RPC sequence](#rpc-sequence)
- [Transfer blocks](#transfer-blocks)
- [Staged file](#staged-file)
- [Hash and authentication](#hash-and-authentication)
- [Retrieving the local OTA key](#retrieving-the-local-ota-key)
- [Common primary header](#common-primary-header)
- [Format 0005](#format-0005)
- [PacificFG targets and segments](#pacificfg-targets-and-segments)
- [0005 compatibility fingerprints](#0005-compatibility-fingerprints)
- [Format 0006](#format-0006)
  - [PacificFG signed container](#pacificfg-signed-container)
- [Format selection](#format-selection)
- [Error codes](#error-codes)

## RPC sequence

Upload:

```text
InitiateUpgrade({"upgradeFileSize": N})
  -> {"xferBlockSize": 500}

UpgradeDataBlock({
  "fileOffset": offset,
  "encoding": "AsciiHex",
  "data": "<hex bytes>"
})
  -> true

CheckUpgradeFile({"upgradeFileHash": "<SHA256 of full OTA file>"})
  -> true
```

Apply:

```text
ApplyAuthenticatedUpgrade({
  "upgradeFileHash": "<SHA256 of full OTA file>",
  "authentication": "<HMAC-SHA256 tag>"
})
```

Service transports can also expose:

```text
ApplyUpgrade({
  "upgradeFileHash": "<SHA256 of full OTA file>",
  "resetSettingsToDefault": false
})
```

Successful authenticated apply returns:

```json
{
  "confirmResult": "MatchingFileUpgradeTriggered",
  "estimatedApplySec": 40
}
```

The device then disconnects/reboots into the apply path.

## Transfer blocks

`InitiateUpgrade` returns `xferBlockSize`. On tested 15.8.4.0 firmware this is
500 raw bytes.

`UpgradeDataBlock.data` is ASCII hex, so the JSON string contains up to 1000
hex characters per 500-byte block.

Blocks are offset-addressed. Retrying the same block with the same
`fileOffset` and same bytes is safe.

## Staged file

The local upload path and cloud-style path converge on a staged file in NOR:

```text
nor:2:\UPGRADE\Upgrade.abc
```

The first four bytes give the container length as a little-endian
integer. The container starts at `OTA!` immediately after this prefix.
`CheckUpgradeFile` hashes exactly the declared number of bytes, excluding
the prefix and any unused space at the end of the NOR file.

## Hash and authentication

`upgradeFileHash` is:

```text
SHA256(full OTA container bytes)
```

It is sent as uppercase hex.

`ApplyAuthenticatedUpgrade.authentication` is:

```text
HMAC-SHA256(ota_key, raw_sha256_digest)
```

The tag is sent as uppercase hex. The HMAC input is the raw 32-byte SHA-256
digest, not the ASCII hex string.

The OTA key is loaded at runtime by the firmware security-material provider.
Device dumps so far indicate the OTA key can vary per device.

## Retrieving the local OTA key

With the [fgbl-service extension](../guide/as11/features.md#fgbl-service)
installed, you can save the key directly to a file over CAN.

```sh
python3 python/as11_flash.py -d can:/dev/ttyACM0 service ota-key ota-key.hex --enter
```

The device stays in service mode after the read. Use `service reset` to return
to the application.

For a device connected over SWD/OpenOCD, the repository includes a small
read-only helper:

```text
tcl/as11-keys.tcl
```

It resets and halts the target, configures the SPI5 NOR pins used by the
device, reads a 32-byte slot from the firmware `SecurityData` area, prints it
as 64 uppercase hex characters, then resets/runs the target again. The OTA
key is selected by default.

At the OpenOCD prompt:

```tcl
as11_keys::key
```

`as11_keys::key OTA` selects the same identified OTA slot. Numeric indexes
`0..7` provide raw access to 32-byte chunks in the second half of
`SecurityData`:

```tcl
as11_keys::key OTA
as11_keys::key 0
```

Index `0` contains the OTA key. The individual roles of indexes `1..7` are not
identified.

The helper refuses all-00/all-ff reads as suspicious. Treat the printed value
as device secret material; do not paste it into logs or public docs.

A key file can contain the 64 hexadecimal characters as plain text. Its filename
and extension are arbitrary; examples use `ota-key.hex`.

`python/as11_config.py devices ota-key <alias> --key-file <path>` can store the
device's OTA key in the existing BLE credential record; see
[as11_config devices](../tools/as11_config.md#devices).  
`python/as11_flash.py` uses stored BLE `otaKey` values for authenticated apply
when `--key`, `--key-file`, and `AS11_OTA_KEY` are not set.  
Explicit command-line keys still take precedence.

## Common primary header

Both formats start with a `0x58`-byte primary header. Container offsets
start at the `OTA!` magic. Integer fields in the descriptors and segment
tables are little-endian.

| Offset | Size | Field |
|--------|------|-------|
| `0x00` | 4 | ASCII `OTA!` |
| `0x04` | 4 | ASCII format, `0005` or `0006` |
| `0x08` | 64 | format/component-specific reserved data |
| `0x48` | 16 | component string, NUL-padded |

Known component strings:

| Component | Notes |
|-----------|-------|
| `PacificFG` | main device firmware path |
| `PacificBT` | Bluetooth module path in app verifier |
| `AlarmModule` | accepted only on supported hardware/config paths |

## Format 0005

`0005` carries a target, a segment table and two CRC32 checksums.
The [installed bootloader](#format-selection) determines which targets
it accepts.

Layout:

| Offset | Size | Meaning |
|--------|------|---------|
| `0x000` | `0x58` | primary header |
| `0x058` | `0x50` | secondary descriptor |
| `0x0a8` | rest | segment table plus segment data |

Secondary descriptor:

| Offset | Size | Meaning |
|--------|------|---------|
| `0x00` | 4 | marker, must be `1` |
| `0x04` | 4 | ASCII [target code](#pacificfg-targets-and-segments) |
| `0x08` | 4 | CONF/APPL compatibility fingerprint |
| `0x0c` | 4 | FGBL/APPL compatibility fingerprint |
| `0x10` | 32 | FGBL public-key SHA-256 digest for 2.1.0; zero for 1.1.0. The first 4 bytes are the little-endian `_SKF` value |
| `0x30` | 16 | Zero in the 19.8.8.0 containers |
| `0x40` | 4 | rest length |
| `0x44` | 4 | CRC32 over rest |
| `0x48` | 4 | segment count, required `1..0xff` for apply |
| `0x4c` | 4 | CRC32 over primary header plus descriptor bytes `0x00..0x4b` |

The application-side verifier can accept a descriptor with segment count 0 if
the rest CRC matches, but the lower apply path has no segment to write. Valid
containers should use at least one segment.

## PacificFG targets and segments

Both `0005` and `0006` use the same target codes and flash ranges.
The end address is exclusive.

| Code | Flash range | Size | Meaning |
|------|-------------|------|---------|
| `FGBL` | `0x08000000..0x08020000` | `0x020000` | low updater / boot region |
| `CONF` | `0x08020000..0x08040000` | `0x020000` | config/aux block |
| `APPL` | `0x08040000..0x08200000` | `0x1c0000` | main application |
| `APCX` | `0x08020000..0x08200000` | `0x1e0000` | `CONF` plus `APPL` |
| `FGCB` | `0x08000000..0x08200000` | `0x200000` | complete internal flash |

The rest of the container consists of the segment table followed by
the segment data in table order. Each entry gives the byte length and
absolute STM32 flash address of one segment.

```text
rest = segment_count * {u32 length, u32 flash_start} || segment_data
rest_length = 8 * segment_count + sum(segment lengths)
```

Segments can cover less than the full target. Gaps represent erased
bytes (`0xff`). A segment can span a region boundary within the target,
such as the end of CONF and the start of APPL in an APCX update.
OpenFGBL accepts segments in any order if they are nonempty, disjoint
and entirely within the target.

The `0005` payload CRC32 and the `0006` signature cover the table and
data in file order, including any `0xff` bytes stored in the segments.
Region checks cover the reconstructed flash contents, including gaps.
The CRC16-CCITT offsets below are relative to the full flash image.

| Region | CRC coverage |
|--------|--------------|
| `FGBL` | bytes `0x00000..0x1fffd`, stored big-endian at `0x1fffe` |
| `CONF` | bytes `0x20000..0x3fffd`, stored big-endian at `0x3fffe` |
| `APPL` | bytes `0x40000..0x1ffffd`, stored big-endian at `0x1ffffe` |

The `FGBL` row applies to stock FGBL 1.1.0 and OpenFGBL. Stock FGBL 2.1.0
ends with a 512-byte RSA signature and has no CRC16 field.

The stock 1.1.0 updater checks the installed CONF and APPL CRC16 values
after programming, including for a bootloader update.

## 0005 compatibility fingerprints

The secondary descriptor carries compatibility fingerprints for the two
internal-flash component boundaries:

| CLI override | Boundary |
|--------------|----------|
| `--conf-appl-fingerprint` | CONF/APPL |
| `--fgbl-appl-fingerprint` | FGBL/APPL |

The application verifier checks a boundary fingerprint when an update replaces
only one side of that boundary. A target that replaces both sides does not need
that fingerprint.

| Target | CONF/APPL fingerprint | FGBL/APPL fingerprint |
|--------|-----------------------|-----------------------|
| `CONF` | checked | ignored |
| `APPL` | checked | checked |
| `APCX` | ignored | checked |
| `FGBL` | ignored | checked |
| `FGCB` | ignored | ignored |

The boundary fingerprints are compared with constants compiled into the
running APPL. They are independent of the payload and descriptor CRCs. The
SRAM updater does not repeat these checks.

The APPL compares the first four digest bytes with `_SKF` when `_SBA`
is `Yes`; a mismatch emits `FgUpgradeFileFingerprintMismatch`.
FGBL 2.1.0 also compares the complete 32-byte digest with its public key during apply.
FGBL 1.1.0 does not check this digest.

Known values:

| Firmware | CONF/APPL | FGBL/APPL |
|----------|-----------|-----------|
| 14.8.3.0 | `0x2D89E58F` | `0xBEB37EE2` |
| 15.8.4.0 | `0xD785ABA6` | `0xBEB37EE2` |
| 16.8.5.0 | `0x7862CBA7` | `0xBEB37EE2` |
| 17.8.6.0 | `0xBECBC5BC` | `0xBEB37EE2` |
| 18.8.7.0 | `0x1B460250` | `0xBEB37EE2` |
| 19.8.8.0 | `0x94A7F622` | `0xBEB37EE2` |

## Format 0006

The application reads the component name from the
[primary header](#common-primary-header) and treats the bytes from
`0x58` onward as component data. The component's updater interprets those
bytes. A successful `CheckUpgradeFile` confirms the upload hash even if the
updater rejects the format after reset.

| Component | Application target code | Handling |
|-----------|------------------------:|----------|
| `PacificFG` | 5 | Staged for the installed bootloader to process after reset |
| `AlarmModule` | 7 | Forwarded to the external alarm module when its platform gate is enabled |
| `PacificBT` | none | Rejected for `0006` |

For `AlarmModule`, Air11 forwards the staged file using the module's
`InitiateUpgrade`, `UpgradeDataBlock`, `CheckUpgradeFile` and
`ApplyUpgrade` methods.

### PacificFG signed container

The `0x248`-byte secondary header contains a 512-byte signature followed
by a `0x48`-byte descriptor. Offsets below are relative to `OTA!`.

| Offset | Size | Field |
|--------|------|-------|
| `0x000` | `0x58` | Primary header with `OTA!0006` and NUL-padded `PacificFG` |
| `0x058` | `0x200` | RSA-PSS signature |
| `0x258` | 4 | Descriptor marker, must be `1` |
| `0x25c` | 4 | ASCII [target code](#pacificfg-targets-and-segments) |
| `0x260` | `0x38` | Opaque signed metadata |
| `0x298` | 4 | Rest length in bytes, including the segment table |
| `0x29c` | 4 | Segment count (`1..255`) |
| `0x2a0` | `8 * segment_count` | Segment table |
| `0x2a0 + 8 * segment_count` | remaining bytes | Segment data in table order |

The container length is `0x2a0 + rest_length`. The signature covers
every byte from `0x258` to the end of the container, including the
descriptor, segment table and data. RSA-PSS uses a 4096-bit key,
SHA-256, MGF1 with SHA-256 and a 32-byte salt. Format `0006` has no
container CRC32 fields.

Both descriptors start with a `0x40`-byte prefix containing the marker,
target and 56 bytes of metadata. In [`0005`](#format-0005) the metadata
includes the compatibility fingerprints and public-key digest. The
field layout for `0006` is unconfirmed. Stock FGBL 2.1.0 authenticates
these bytes as part of the signed descriptor. OpenFGBL accepts the
zero-filled metadata generated by [`as11_flash.py`](../tools/as11_flash.md#build).

## Format selection

For `PacificFG`, the running bootloader determines which targets pass
container validation. Flash protection can still prevent a write.

| Installed bootloader | `0005` targets | `0006` targets |
|----------------------|----------------|----------------|
| Stock FGBL 1.1.0 | All five | None. The updater rejects the format before erase. |
| Stock FGBL 2.1.0 | `CONF`, `APPL`, `APCX` | All five with a valid container signature |
| OpenFGBL | All five subject to build policy | All five subject to build policy |

Stock FGBL 2.1.0 verifies both `0005` CRC32 checksums or the `0006`
container signature before erase. After programming either format it
checks the signatures of the installed APPL and CONF, including regions
outside the update target.

[OpenFGBL policy](patch_airbreak_info.md#openfgbl-version-and-policy)
controls container and region signatures independently.
`REQUIRE_OTA0006_SIGNATURE` applies to the container.
`REQUIRE_APCX_SIGNATURES` applies to CONF and APPL. OpenFGBL accepts
each signature from any trusted key. `DISALLOW_OTA0005_FGBL` and
`DISALLOW_OTA0006_FGBL` each block `FGBL` and `FGCB` for their format.

## Error codes

Observed OTA errors:

| Code | Message | Confirmed stage or condition |
|------|---------|------------------------------|
| `-11001` | unknown | returned by an `InitiateUpgrade` pre-check; exact predicate not identified |
| `-11004` | unknown | returned by an `InitiateUpgrade` pre-check; exact predicate not identified |
| `-11305` | `UpgradeFileIntegrityFailure` | SHA-256, descriptor CRC, rest CRC, or region CRC verification failed |
| `-11306` | `UpgradeFileAuthenticationFailure` | authenticated-apply HMAC verification failed |
| `-11308` | `UpgradeFileIncompatible` | format, component, or target compatibility gate rejected the container |
| `-11309` | `UpgradeFileInvalid` | OTA container structure was rejected as malformed |

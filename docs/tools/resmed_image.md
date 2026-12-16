# resmed_image

## Name

`resmed_image.py` - inspect, extract, replace, and compose firmware blocks.

## Contents

- [Synopsis](#synopsis)
- [Description](#description)
- [Arguments](#arguments)
- [Commands](#commands)
  - [info](#info)
  - [extract](#extract)
  - [replace](#replace)
  - [compose](#compose)
- [Options](#options)
- [Validation](#validation)
- [Output](#output)
- [Exit Status](#exit-status)
- [Examples](#examples)
- [See Also](#see-also)

## Synopsis

```text
resmed_image.py info IMAGE
resmed_image.py extract IMAGE BLOCK_OPTIONS
resmed_image.py replace IMAGE OUTPUT BLOCK_OPTIONS [--force]
resmed_image.py compose OUTPUT BLOCK_OPTIONS [--force]
```

## Description

Identifies firmware images and blocks, checks their integrity, extracts selected
blocks, replaces blocks in an existing image, and assembles complete images
from separate sources, entirely offline.

## Arguments

| Argument | Meaning |
|----------|---------|
| `IMAGE` | Input image for `info` or `extract`, standalone block for `info`, or full base image for `replace` |
| `OUTPUT` | Complete output image |
| `BLOCK_OPTIONS` | One or more block-path options listed under each command |

Supported layouts:

| Platform | Full image | Blocks | Bootloader layout |
|----------|------------|--------|-------------------|
| Air 10 | 1 MiB | `BLX`, `CCX`, `CDX` | `SX577-0200`, `SX585-0200` |
| Air11 | 2 MiB | `FGBL`, `CONF`, `APPL` | `1.1.0.736edbdfd`, `2.1.0.8046cc2bd`, `OpenFGBL x.y.z` |

Air11 `info` and `extract` also accept raw 1920 KiB APCX (CONF and APPL).
In a full dump, eight zero bytes at the start of flash or an entire FGBL
region filled with `0xFF` indicate that FGBL is unavailable.

## Commands

### info

```text
info IMAGE
```

Identify an image or standalone block and report each applicable CRC and
RSA signature. For raw Air11 APCX, dumps with unavailable FGBL and standalone
CONF or APPL, `info` reports a result for each known public key fingerprint
(SKF). Look for `ok` under the same SKF on both CONF and APPL. Only the CRC
determines the exit status when FGBL is unavailable.

When the input contains OpenFGBL, `Policy` shows the policy byte in hex
and each [build flag][policy] as `0` (off) or `1` (on).

```sh
resmed_image.py info firmware.bin
```

[policy]: https://github.com/m-kozlowski/openFGBL/blob/v0.12.0/README.md#build-configuration

### extract

```text
extract IMAGE BLOCK_OPTIONS
```

Extract available blocks from `IMAGE`, checking each block's integrity before
writing.

| Option | Output paths |
|--------|----------------|
| `--blx PATH`, `--ccx PATH`, `--cdx PATH` | Air 10 blocks |
| `--fgbl PATH`, `--conf PATH`, `--appl PATH` | Air11 blocks |

At least one block must be selected.

```sh
resmed_image.py extract firmware.bin --blx bootloader.bin --cdx application.bin
resmed_image.py extract air11.bin --fgbl bootloader.bin \
    --conf configuration.bin --appl application.bin
```

### replace

```text
replace IMAGE OUTPUT BLOCK_OPTIONS [--force]
```

Copy complete `IMAGE` to `OUTPUT` with the selected blocks replaced.

| Option | Block sources |
|--------|----------------|
| `--blx PATH`, `--ccx PATH`, `--cdx PATH` | Air 10 blocks |
| `--fgbl PATH`, `--conf PATH`, `--appl PATH` | Air11 blocks |

Supply a complete image or a standalone block of the expected size from the
same platform. If the base image lacks FGBL, supply it with `--fgbl`.

```sh
resmed_image.py replace base.bin output.bin --ccx donor.bin --cdx donor.bin
resmed_image.py replace air11.bin output.bin --conf configuration.bin
```

### compose

```text
compose OUTPUT BLOCK_OPTIONS [--force]
```

Assemble all three blocks for one platform into `OUTPUT`.

| Option | Block sources |
|--------|----------------|
| `--blx PATH`, `--ccx PATH`, `--cdx PATH` | Air 10 blocks |
| `--fgbl PATH`, `--conf PATH`, `--appl PATH` | Air11 blocks |

BLX or FGBL selects the layout; Air 10 and Air11 options cannot be mixed.
Sources accept complete images or standalone blocks of the expected size.

```sh
resmed_image.py compose output.bin \
    --blx bootloader.bin --ccx config.bin --cdx application.bin
resmed_image.py compose air11.bin \
    --fgbl bootloader.bin --conf configuration.bin --appl application.bin
```

## Options

| Option | Commands | Effect |
|--------|----------|--------|
| `--force` | `compose`, `replace` | Treat CRC and signature failures as warnings and copy the blocks unchanged. |
| `-h`, `--help` | All | Show global or command-specific help. |

## Validation

Block operations require:

- supported bootloader IDs matching the selected layout
- block sizes matching that layout
- valid CRCs and required signatures for `compose` and `replace` unless `--force` is used
- a CDX for the selected platform family
- matching software versions when CCX and CDX come from full images

For Air11 `compose` and `replace`, CONF and APPL may come from raw APCX or
from a full image with a different bootloader ID. The output bootloader
determines which checks these blocks must pass.

With Air11 FGBL 1.1.0 or OpenFGBL, `resmed_image.py` checks CRC16 on all
three blocks. If the OpenFGBL policy sets `REQUIRE_APCX_SIGNATURES`, CONF
and APPL must each have a signature that verifies with at least one public
key in `keys/fgbl/`. The two signatures can verify with different keys.

With FGBL 2.1.0, all three signatures must verify with the public key
identified by FGBL. CONF and APPL also require CRC16.

If the required public key or the Python `cryptography` package is missing,
required signature checks fail and optional checks report `not checked`.

## Output

`info` prints image identity and block integrity results. Other commands write binary
files to the supplied paths and print operation summaries. Existing output files
are replaced automatically. Warnings and errors go to stderr.

## Exit Status

| Status | Meaning |
|--------|---------|
| `0` | Successful operation; all required checks passed for `info` |
| `1` | Invalid image, failed mandatory check, or file error |
| `2` | Invalid command-line syntax |

## Examples

Extract a bootloader, replace it in another image, and inspect the result:

```sh
resmed_image.py extract reference.bin --blx bootloader.bin
resmed_image.py replace base.bin output.bin --blx bootloader.bin
resmed_image.py info output.bin
```

## See Also

[resmed_flash](resmed_flash.md), [as11_flash](as11_flash.md),
[Air 10 serial dump guide](../guide/serial_dump.md),
[Air11 service dump guide](../guide/as11/service_dump.md),
[OpenFGBL guide](../guide/as11/openfgbl.md).

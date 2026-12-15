# AirbreakInfo

`patch-airbreak-info` adds the read-only `AirbreakInfo` root to JSON RPC.
It identifies the Airbreak build and describes how the patches change
the meaning of stock DataItems. Two separate read-only roots report the
[OpenFGBL version and policy](#openfgbl-version-and-policy).

Use [`Get`](rpc_protocol.md#get) to read `AirbreakInfo` alongside the stock
firmware identity in `_SID`.

```bash
./python/as11_config.py -d can:/dev/ttyACM0 get AirbreakInfo _SID
```

## Object format

| Field | Type | Meaning |
|-------|------|---------|
| `schema` | integer | `AirbreakInfo` object-format version |
| `version` | string | Airbreak build version |
| `builtAt` | string | UTC time when the patched image manifest was generated |
| `patches` | object | enabled patches grouped into `ok`, `warn`, and `skip` arrays; empty groups are omitted |
| `disabledFeatures` | array | stock features removed because their resources were reclaimed |
| `dataItems` | object | stock DataItems assigned a different runtime purpose |

Patch names omit the `patch-` command-line prefix.

Each `dataItems` member is keyed by its RPC short selector and has these
fields:

| Field | Type | Meaning |
|-------|------|---------|
| `name` | string | Airbreak runtime meaning |
| `owner` | string | patch that assigned the meaning |
| `stock` | string | original long name, when available |
| `menu.section` | string | custom-settings menu section |
| `menu.modes` | array | `_MOP` values for which the custom menu row is visible |
| `enum` | array | exact enum strings accepted and returned by JSON RPC |

A client may display a DataItem without `enum`, but must not infer an editor
from its name.

For example, an ASV backup-rate build with custom settings reports `_RIF` as
`ASVBackupRateEnable`, owned by `asv-backup-rate`, and reports
`Reminders` under `disabledFeatures`.

The patcher uses `AIRBREAK_VERSION` when that environment variable is set.
Otherwise it records `git describe --tags --always --dirty`; builds made
without repository metadata use `unknown`. `builtAt` uses the current
UTC time or `SOURCE_DATE_EPOCH` when reproducible build input is supplied.

## OpenFGBL version and policy

Use `Get` to read `OpenFgblVersion` and `OpenFgblPolicy` directly. The patch
exposes both roots when the 12-byte manifest at ITCM address `0x0000fef0`
starts with the eight ASCII bytes `OpenFGBL`.

| Root | JSON type | Manifest offset | Meaning |
|------|-----------|-----------------|---------|
| `OpenFgblVersion` | string | `0x08..0x0a` | Running OpenFGBL version in `major.minor.patch` form |
| `OpenFgblPolicy` | integer | `0x0b` | Bitmask of signature requirements and OTA restrictions on bootloader replacement |

The [policy bits][policy] match the OpenFGBL-specific `SECURITY_INFO`
reply. Zero means all four policy switches are off. If the root is
unavailable, the policy is unknown.

[`GetVersion`](rpc_protocol.md#getversion) reports a compatibility ID in
`BootloaderIdentifier`. OpenFGBL supplies `2.1.0.8046cc2bd` through
boot-info. If the boot-info magic is absent, APPL reads the fallback ID
`1.1.0.736edbdfd` from flash. Neither ID uniquely identifies OpenFGBL.

[policy]: https://github.com/m-kozlowski/fgbl-service-core/blob/master/docs/protocol.md#security_info-0x09

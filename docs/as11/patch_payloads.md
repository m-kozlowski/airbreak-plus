# Air11 Patch Payloads

This reference covers building, linking, and integrating compiled Air11
payloads. For individual patch behavior and options, see the
[Air11 patching guide](../guide/as11/patching.md#what-each-patch-does).

## Contents

- [Payload registration](#payload-registration)
- [Code caves](#code-caves)
- [Build pipeline](#build-pipeline)
- [Patcher checks](#patcher-checks)
- [Versioned firmware symbols](#versioned-firmware-symbols)
- [ABI slots](#abi-slots)
- [Payload integration](#payload-integration)
- [MOP callback dispatcher](#mop-callback-dispatcher)
- [RPC dispatcher](#rpc-dispatcher)
- [Adding a payload](#adding-a-payload)

## Payload registration

`Makefile.as11` selects the payloads and native stubs for each firmware
region. The patcher derives `<version>` from the first three components of
the region's version string. For example, APPX `8.5.0.9cd562102` selects
`8_5_0`.

| Region | Version source | Payload list | Stubs in `patches/as11/` |
|--------|----------------|--------------|--------------------------|
| APPL | APPX | `AS11_PAYLOADS_<version>` | `stubs_<version>.S` |
| FGBL | BID | `AS11_FGBL_PAYLOADS_<version>` | `fgbl_stubs_<version>.S` |

The build reserves space for every listed payload. Patch selection determines
which payloads the patcher installs in an image.

## Code caves

`patches/as11_code_caves.tsv` lists available half-open ranges for each
version and region.

```text
version  region      storage_start  storage_end  image_base  runtime_base  priority
8_5_0    appl        0x081DBAD0     0x081FFCF8   0x08000000  0x08000000    0
1_1_0    fgbl_sram   0x08014100     0x0801CFFF   0x08004100  0x24000000    0
1_1_0    fgbl        0x0801D000     0x0801FFFE   0x08000000  0x08000000    0
```

The patcher writes bytes at `storage`. The linker places the code at
`runtime = runtime_base + (storage - image_base)`. FGBL payloads listed in
`AS11_FGBL_SRAM_PAYLOADS_<version>` use the `fgbl_sram` mapping for code
copied from flash into SRAM. Other FGBL payloads use `fgbl`.

Within each version, sort ranges by storage address and align each start
to 4 bytes. Ranges must be disjoint. Set `priority` to a non-negative
integer. The allocator tries lower values first and breaks ties by storage
address.

## Build pipeline

APPL and FGBL use the same two-pass link process.

1. compile each versioned source with `APPX_VER_<version>` and `FGBL_VER_<version>`
2. probe-link each payload with its stubs at the runtime address mapped from
   the first code cave for that version and region
3. convert each probe ELF to a binary and record its measured size
4. allocate payloads by cave priority, then address
5. align each allocation to 4 bytes
6. write the layout with columns `payload`, `runtime`, `size`, `runtime_end`,
   `storage`, and `storage_end`
7. link final ELFs at their assigned addresses
8. convert final ELFs to the binaries consumed by the patcher

The allocator processes payloads in the order of the version's payload list.
It places each payload in the first eligible cave with enough space, advancing
upward within that cave. A later payload can still fit in a preferred cave
that a larger payload skipped. Allocation fails if no cave has enough space.

Both link passes use `AS11_PAYLOAD_template` in `Makefile.as11`. Each final
binary must match its measured size. Declare per-payload build settings
before Make expands the template.

| Makefile variable | Purpose |
|-------------------|---------|
| `AS11_PAYLOAD_CFLAGS_<payload>` | Extra compiler flags for the payload's C source |
| `AS11_PAYLOAD_EXTRA_DEPS_<payload>` | Additional prerequisites for both links, including any extra `.o` inputs |
| `AS11_PAYLOAD_LDFLAGS_<payload>` | Extra linker flags for both passes, such as `-T` for a linker script |

`make as11` and `make as11-binaries` check out the pinned revision of
`patches/as11/fgbl-service-core`. To use a separate checkout for the
service and LZ4, pass `FGBL_SERVICE_CORE=~/src/fgbl-service-core` to Make.

Build all payloads and inspect the APPL and FGBL layouts for the relevant
version keys.

```bash
make as11-binaries
cat build/as11_payload_layout_8_5_0.tsv
cat build/as11_fgbl_payload_layout_1_1_0.tsv
```

## Patcher checks

`python/patch-airsense-s11.py` selects artifacts by region and version.
The shared `CompiledPayloadMixin` in `python/lib/compiled_payload.py` checks
the following conditions before injection.

- the payload exists in the selected region's versioned layout
- the binary size matches the measured layout size
- the final ELF `.text` address matches the assigned address
- flattening the final ELF reproduces the supplied binary exactly
- the storage allocation lies inside the selected firmware region
- the destination contains the expected empty byte throughout (`0xFF` by
  default) or already matches the prepared payload byte for byte

Use `_inject_payload()` to validate and install a single payload. For a patch
with multiple writes, prepare each payload with `_validate_payload()` and
check the original hook bytes or pointers before making the first change.
`_install_payload()` rechecks the destination when writing a prepared payload.

The layout assigns space. Patch-specific code checks hook compatibility
using reviewed version data in `python/lib/as11_patch_versions.py` and
symbols from the final ELF.

## Versioned firmware symbols

### Variable IDs

In APPL payload sources, include `vars.h`. It selects `vars_<version>.h`
through `APPX_VER_<version>`. Use the `VAR_ID_<SHORT_NAME>` macros for
variable IDs that can move between APPX versions.

### Native functions

Define native entry points in the [versioned stubs](#payload-registration)
for the target region. Payload source calls the symbols by name and the
linker resolves the firmware addresses.

## ABI slots

An ABI slot is a named data object in the payload that the patcher fills
with a value determined for the selected image. Use the final ELF symbol to
locate the slot. Keep firmware constants in the versioned headers and stubs.

For values available before injection, pass `abi={symbol: value_bytes}` to
`_inject_payload()` or `_validate_payload()`. The framework checks each
value against the symbol's declared size and the slot against the payload
bounds. It fills the slots before comparing the prepared bytes with the
destination.

Use `custom_setting_bind(setting, payload, symbol)` to fill a 16-bit slot
with a DataItem ID during [custom settings finalization](custom_settings.md#optional-integration).
For optional settings, initialize the slot to `0xFFFF` and define the
payload's standalone behavior for that value.

## Payload integration

All payloads use the same build rules. A payload can combine roles, for
example by installing a direct hook and providing an RPC object.

| Role | Integration |
|------|-------------|
| Direct hook | The patcher redirects a verified firmware call or callback to a function in the payload. |
| MOP handler | The patcher registers a function with the [MOP dispatcher](#mop-callback-dispatcher). |
| RPC provider | The patcher registers one or more object descriptors with the [RPC dispatcher](#rpc-dispatcher). |
| Dispatcher | The finalizer installs one shared firmware hook and populates a table from the registered handlers or objects. |

Check dispatcher availability before modifying the image. If the check
returns `SKIP`, return that outcome from the dependent patch. Each
dispatcher is installed only when its table has at least one registration.

## MOP callback dispatcher

Call `mop_callback_dispatcher_available()`, resolve a `void handler(void)`
function from the payload's final ELF, and pass its address to
`mop_callback_register_handler(handler, name)`. The patcher deduplicates
handlers by address and preserves registration order.

`patch_mop_callback_dispatcher()` redirects the stock `EnumDataItem`
writeback callback to `as11_mop_callback_dispatcher`. It fills
`mop_callback_handler_table` with the original callback, up to four handlers,
and a `0xFFFFFFFF` sentinel. The dispatcher calls the original writeback on
every invocation, then runs the handlers only for `MOP`.

## RPC dispatcher

Call `rpc_dispatcher_available()`, resolve each `rpc_object_t` descriptor
from the provider's final ELF, and pass its address to
`rpc_object_register(rpc_object, name)`. The patcher deduplicates descriptors
by address.

`patch_rpc_dispatcher()` installs `as11_rpc_dispatcher` in the stock JSON RPC
profile-formatter registry and fills `rpc_object_table` with up to eight
descriptors followed by a `0xFFFFFFFF` sentinel. The dispatcher resolves
object names for the stock `Get` and `Set` methods. See the
[Air11 RPC Provider Interface](patch_rpc_dispatcher.md) for the descriptor
ABI, callback contracts, and a complete provider example.

## Adding a payload

1. Register `as11_<name>` in the applicable version lists in `Makefile.as11`.
2. Provide `patches/as11/<name>.c` or `patches/as11/<name>.S` with the ELF
   entry point `start`. Hooks and registrations can use other named symbols.
3. Add native functions to the versioned stubs and hook locations to the
   patch version registry. For new APPX inputs, extend discovery and
   `--self-check` in `python/maintenance/as11_version_tool.py`.
4. Build the payloads and check the generated layouts for all target versions.
5. In the patcher, check any dispatcher dependencies and load the binary and
   ELF with `_load_versioned_payload(name)`. Pass `region="FGBL"` to the load
   and injection helpers for bootloader payloads.
6. Resolve hook targets and ABI objects with `_elf_symbol_addr(elf_path, symbol)`.
   Check the firmware hook sites before injection. Register handlers or
   objects before the corresponding dispatcher finalizer runs.
7. Test the patch on a separate output image for each supported target.

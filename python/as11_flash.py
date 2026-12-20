#!/usr/bin/env python3
"""AS11 Flash / OTA Tool.

Build, upload and apply firmware images on AirSense 11 / AirCurve 11
devices. Works over BLE, CAN, and AirCANnect TCP; transport selected with
-d/--device:

    -d ble:<mac|uuid|alias>     BLE (service also accepts the advertised OpenFGBL name)
    -d can:<target>             CAN target (slcan, socketcan, or waveshare)
    -d tcp:<host>[:<port>]      AirCANnect TCP bridge (default port 39011)
    --addr <x>                  same as -d ble:<x>
    -p/--port <x>               same as -d can:<target>

Offline subcommands (no device needed):
    targets    list base firmware input combinations and inferred targets
    build      assemble a .abc container from firmware bytes
    info       inspect a .abc container
    extract    extract firmware blocks or individual segments from .abc

Device-touching subcommands:
    upload     push and verify a pre-built .abc; apply only when requested
    flash      build .abc from firmware, upload, and apply by transport default
    apply      apply a previously uploaded and verified .abc by file or hash
    service    use the bootloader service over CAN, AirCANnect TCP or OpenFGBL BLE

Apply-mode flags, highest precedence first:
    --apply-plain          ApplyUpgrade (unauthenticated)
    --apply-authenticated  ApplyAuthenticatedUpgrade (+HMAC)
    --apply                alias for --apply-authenticated

When no apply-mode flag is given:
    upload                 stop after CheckUpgradeFile
    flash on BLE           authenticated apply (uses stored otaKey)
    flash on CAN / TCP     plain ApplyUpgrade
    apply on BLE           authenticated apply (uses stored otaKey)
    apply on CAN / TCP     plain ApplyUpgrade

Authenticated apply key resolution: --key HEX64, --key-file PATH, $AS11_OTA_KEY,
or stored BLE device otaKey.

"""

from __future__ import annotations

import argparse
import binascii
import hashlib
import hmac
import io
import json
import logging
import os
import re
import sys
import time
from dataclasses import asdict, dataclass, field, replace
from enum import Enum, auto
from pathlib import Path


_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE / "lib"))

try:  # optional: only used to register CAN-specific CLI args
    import as11_can_transport as _can_transport  # noqa: E402
except ModuleNotFoundError as exc:  # pragma: no cover - dev setups may omit CAN support
    if exc.name == "as11_can_transport":
        _can_transport = None
    else:
        raise

try:  # optional: AirCANnect TCP bridge
    import as11_aircannect as _aircannect_transport  # noqa: E402
except ModuleNotFoundError as exc:  # pragma: no cover
    if exc.name == "as11_aircannect":
        _aircannect_transport = None
    else:
        raise

from as11_rpc import (  # noqa: E402
    Transport, TransportError, FramingError, build_request,
)
from resmed_credentials import load_all_credentials  # noqa: E402
from lib.as11_firmware import (  # noqa: E402
    AS11_APCX_BLOCKS, AS11_BLOCK_NAMES, AS11_FLASH_BASE as FLASH_BASE,
    AS11_FULL_IMAGE_SIZE as FULL_FLASH_SIZE, AS11_IMAGE_SIZES, AS11_LAYOUT,
    FGBL_KEY_DIR, OPENFGBL, Air11Bootloader, Air11Integrity, Air11Verifier, RunningBootloader,
    as11_boot_id, as11_bootloader, as11_has_fgbl, as11_integrity_error, as11_layout_for_fgbl, as11_layout_for_image,
    as11_standalone_block, fgbl_public_key_sha256, fgbl_skf, load_fgbl_public_key,
    openfgbl_policy, openfgbl_version,
)
from lib.as11_openfgbl import OpenFgblPolicy  # noqa: E402
from lib.as11_patch_versions import (  # noqa: E402
    AS11_FGBL_PATCH_VERSIONS,
    AS11_OTA_COMPATIBILITY_FINGERPRINT_PRESETS,
    AS11_OTA_FGBL_COMPATIBILITY_FINGERPRINTS,
)
from lib.firmware_io import ImageError, block_crc, paths_alias, read_file, write_output  # noqa: E402


log = logging.getLogger("as11.flash")


_FORCE_CRC_HELP = "allow a block CRC16 mismatch"
_FORCE_OTA_HELP = (
    _FORCE_CRC_HELP + ". Treat checks against the installed bootloader's OTA policy as warnings. "
    "The device still enforces its policy. "
    "Stock FGBL 2.1 checks signatures after programming and may fail to boot."
)
_FORCE_CONTAINER_HELP = _FORCE_OTA_HELP + " Also treat selected container errors, including CRC32 mismatches, as warnings."


MAGIC          = b"OTA!"
FORMAT_0005    = b"0005"
PRIMARY_SIZE   = 0x58
DESCRIPTOR_SIZE = 0x50
PAYLOAD_OFFSET_0005 = PRIMARY_SIZE + DESCRIPTOR_SIZE   # 0xa8
SEGMENT_ENTRY_SIZE = 8

OFF_MAGIC      = 0x00
OFF_FORMAT     = 0x04
OFF_COMPONENT  = 0x48
COMPONENT_LEN  = 0x10

DEFAULT_COMPONENT_0005 = "PacificFG"

XFER_RAW_BYTES    = 500
LONG_RPC_TIMEOUT  = 120.0
BLOCK_RPC_TIMEOUT = 15.0

@dataclass(frozen=True)
class TargetRegion:
    code: str
    layout: dict[str, tuple[int, int]] = field(default_factory=lambda: AS11_LAYOUT, repr=False, hash=False)
    conf_appl_compatibility_fingerprint_required: bool = False
    fgbl_appl_compatibility_fingerprint_required: bool = False
    danger_flag: str | None = None
    notes: str = ""

    def __post_init__(self) -> None:
        if len(self.code.encode("ascii")) != 4:
            raise ValueError(
                f"TargetRegion code must be exactly 4 ASCII bytes, "
                f"got {self.code!r}")

    @property
    def blocks(self) -> tuple[str, ...]:
        if self.code == "FGCB":
            return AS11_BLOCK_NAMES
        if self.code == "APCX":
            return AS11_APCX_BLOCKS
        return (self.code,)

    @property
    def full_image_offset(self) -> int:
        return self.layout[self.blocks[0]][0]

    @property
    def flash_start(self) -> int:
        return FLASH_BASE + self.full_image_offset

    @property
    def size(self) -> int:
        return sum(self.layout[name][1] for name in self.blocks)

    @property
    def flash_end(self) -> int:
        return self.flash_start + self.size


@dataclass(frozen=True)
class SegmentEntry:
    length: int
    flash_start: int

    @property
    def flash_end(self) -> int:
        return self.flash_start + self.length


TARGETS: dict[str, TargetRegion] = {
    "APPL": TargetRegion(
        "APPL",
        conf_appl_compatibility_fingerprint_required=True,
        fgbl_appl_compatibility_fingerprint_required=True,
        notes="main app image"),
    "CONF": TargetRegion(
        "CONF",
        conf_appl_compatibility_fingerprint_required=True,
        notes="config/aux block before app"),
    "APCX": TargetRegion(
        "APCX",
        fgbl_appl_compatibility_fingerprint_required=True,
        notes="combined CONF+APPL range"),
    "FGBL": TargetRegion(
        "FGBL",
        fgbl_appl_compatibility_fingerprint_required=True,
        danger_flag="include_bootloader",
        notes="bootloader / low updater region"),
    "FGCB": TargetRegion(
        "FGCB",
        danger_flag="include_bootloader",
        notes="complete internal flash image"),
}


BLOCK_ALIASES: dict[str, str] = {
    # canonical codes always accepted, any case
    **{code.lower(): code for code in TARGETS},
    # friendly names
    "config":          "CONF",
    "firmware":        "APPL",
    "app":             "APPL",
    "conf+app":        "APCX",
    "config+firmware": "APCX",
    "bootloader":      "FGBL",
    "full":            "FGCB",
    "all":             "FGCB",
}

# Per-firmware compatibility fingerprint presets for 0005 containers.
# Only CONF/APPL/APCX/FGBL targets need them. FGCB ignores these fields.
COMPATIBILITY_FINGERPRINT_PRESETS = AS11_OTA_COMPATIBILITY_FINGERPRINT_PRESETS


def u32_le(value: int) -> bytes:
    if not 0 <= value <= 0xFFFFFFFF:
        raise ValueError(f"u32 out of range: {value!r}")
    return value.to_bytes(4, "little")


def get_u32(buf: bytes, off: int) -> int:
    return int.from_bytes(buf[off:off + 4], "little")


def put_u32(buf: bytearray, off: int, value: int) -> None:
    buf[off:off + 4] = u32_le(value)


def crc32_final(data: bytes) -> int:
    return binascii.crc32(data) & 0xFFFFFFFF


def regions_in_payload(target: TargetRegion) -> list[tuple[str, int, int]]:
    start = target.full_image_offset
    regions = []
    for name in target.blocks:
        offset, size = target.layout[name]
        regions.append((name, offset - start, size))
    return regions


@dataclass(frozen=True)
class CheckedPayload:
    target: TargetRegion
    data: bytes
    checks: dict[str, Air11Integrity]

    def has_boot_signature_bypass(self) -> bool:
        if "FGBL" not in self.checks or self.checks["FGBL"].boot_id != "2.1.0.8046cc2bd":
            return False
        sites = AS11_FGBL_PATCH_VERSIONS["2_1_0"]
        return all(
            self.data[address - self.target.flash_start:address - self.target.flash_start + 2] == bytes.fromhex(after)
            for address, _, after in sites["integrity_check"]
        )

    def checks_for_device(self, device: RunningBootloader) -> dict[str, Air11Integrity]:
        """Select the running bootloader's key only when the update retains it."""
        if "FGBL" in self.checks:
            return self.checks
        bid = device.bid
        boot = device.profile
        skf = device.primary_skf if device.source == "rpc" else None
        apcx_key_digests = device.public_key_digests if device.apcx_signatures_required else None
        checks = {}
        verifier = None
        for name, off, size in regions_in_payload(self.target):
            result = self.checks[name]
            signed = name in boot.signed_blocks
            same_coverage = (result.crc is not None) == (name in boot.crc_blocks)
            if apcx_key_digests is None and same_coverage and (not signed or skf in result.signatures):
                signatures = {skf: result.signatures[skf]} if signed else {}
                checks[name] = replace(result, boot_id=bid, signatures=signatures, signature_errors=())
            else:
                if verifier is None:
                    verifier = Air11Verifier(bid, skf=skf, apcx_key_digests=apcx_key_digests)
                checks[name] = verifier.check(name, self.data[off:off + size])
        return checks


def check_payload(payload: bytes, target: TargetRegion, *, fix_crc: bool = False) -> CheckedPayload:
    """Check the supplied bytes with the incoming FGBL, or all known keys for a partial update."""
    bid = as11_boot_id(payload) if "FGBL" in target.blocks else None
    verifier = Air11Verifier(bid, fgbl=payload, layout=target.layout)
    target = replace(target, layout=verifier.layout)
    if len(payload) != target.size:
        raise ImageError(f"{target.code}: expected {target.size} bytes, got {len(payload)}")
    checks = {}
    buf = bytearray(payload) if fix_crc else None
    for name, off, size in regions_in_payload(target):
        result = verifier.check(name, payload[off:off + size])
        if fix_crc and result.crc and not result.crc[2]:
            crc = result.crc[1]
            buf[off + size - 2:off + size] = crc.to_bytes(2, "big")
            # The CRC footer lies outside the signed bytes.
            result = replace(result, crc=block_crc(buf[off:off + size]))
            print(f"  fixed {name} CRC -> 0x{crc:04X}")
        checks[name] = result
    return CheckedPayload(target, bytes(buf) if fix_crc else bytes(payload), checks)


def build_segment_table(segments: list[SegmentEntry]) -> bytes:
    if not 1 <= len(segments) <= 0xFF:
        raise ValueError(f"0005 segment count must be 1..255, got {len(segments)}")
    out = bytearray()
    for seg in segments:
        out += u32_le(seg.length)
        out += u32_le(seg.flash_start)
    return bytes(out)


def build_0005_rest(target: TargetRegion, payload: bytes
                    ) -> tuple[bytes, list[SegmentEntry]]:
    segments = [SegmentEntry(length=len(payload), flash_start=target.flash_start)]
    return build_segment_table(segments) + payload, segments


def parse_0005_segments(descriptor: bytes, rest: bytes,
                        *, absolute_payload_offset: int = PAYLOAD_OFFSET_0005
                        ) -> dict:
    """Decode the SRAM-updater segment table stored at descriptor+0x48.

        segment_count * {u32 length, u32 destination} + concatenated data.
    """
    count = get_u32(descriptor, 0x48)
    table_size = count * SEGMENT_ENTRY_SIZE
    table_ok = 1 <= count <= 0xFF and table_size <= len(rest)
    segments = []
    data_cursor = 0

    if table_ok:
        for idx in range(count):
            off = idx * SEGMENT_ENTRY_SIZE
            length = get_u32(rest, off)
            flash_start = get_u32(rest, off + 4)
            segments.append({
                "index": idx,
                "length": length,
                "flash_start": flash_start,
                "flash_end": flash_start + length,
                "data_offset": absolute_payload_offset + table_size + data_cursor,
                "rest_data_offset": table_size + data_cursor,
            })
            data_cursor += length

    segment_data_size = len(rest) - table_size if table_ok else None
    segment_data_len_ok = (segment_data_size is not None
                           and data_cursor == segment_data_size)
    return {
        "segment_count": count,
        "segment_table_size": table_size,
        "segment_table_ok": table_ok,
        "segment_data_size": segment_data_size,
        "segment_data_expected_size": data_cursor if table_ok else None,
        "segment_data_len_ok": segment_data_len_ok,
        "segments": segments,
    }


def parse_u32(text: str) -> int:
    s = text.strip().replace("_", "")
    try:
        if s.lower().startswith("0x"):
            value = int(s, 16)
        elif any(c in "abcdefABCDEF" for c in s):
            value = int(s, 16)
        else:
            value = int(s, 10)
    except ValueError as e:
        raise argparse.ArgumentTypeError(
            f"not an integer: {text!r}") from e
    if not 0 <= value <= 0xFFFFFFFF:
        raise argparse.ArgumentTypeError(
            f"value does not fit in u32: {text!r}")
    return value


_VERSION_RE = re.compile(r"(?<!\d)(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})(?!\d)")


def normalize_version(raw: str | None) -> str | None:
    """Extract the first 4-dotted-digit semver-like prefix"""
    if not raw:
        return None
    m = _VERSION_RE.search(str(raw))
    return m.group(1) if m else None


def read_rpc_boot_info(t: Transport, device: RunningBootloader) -> RunningBootloader:
    """APPL reports protection and the primary SKF from the last boot."""
    try:
        resp = t.rpc("Get", ["_SBA", "_SKF", "_SBE"], timeout=10.0)
    except Exception as e:
        log.warning("Get(_SBA,_SKF) failed: %s", e)
        return device
    result = resp.get("result")
    # InvalidObject keeps the successful selectors in error.data.
    error = resp.get("error")
    if isinstance(error, dict) and error.get("code") == -11201:
        partial = error.get("data")
        if isinstance(partial, dict) and partial.get("InvalidObjects") == ["_SBE"]:
            result = partial
    if not isinstance(result, dict):
        log.warning("Get(_SBA,_SKF) returned unexpected shape: %r", result)
        return device

    available = result.get("_SBA")
    fingerprint = result.get("_SKF")
    try:
        value = int(fingerprint, 0) if isinstance(fingerprint, str) else fingerprint
    except ValueError:
        value = None
    if type(value) is int and -0x80000000 <= value <= 0xFFFFFFFF:
        value &= 0xFFFFFFFF
        skf_text = f"0x{value:08x}"
    else:
        value = None
        skf_text = repr(fingerprint)
    log.info("device reports _SBA=%r  _SKF=%s", available, skf_text)

    if available == "No":
        return replace(device, boot_info_available=False, primary_skf=None, fgbl_secure=None)
    if available != "Yes" or fingerprint is None:
        log.warning("unexpected FG security values: _SBA=%r _SKF=%s", available, skf_text)
        if available != "Yes":
            return device
    elif value is None:
        log.warning("Get(_SKF) returned an invalid 32-bit fingerprint: %r", fingerprint)
    status = result.get("_SBE")
    secure = status == "On" if status in ("On", "Off") else None
    return replace(device, boot_info_available=True, primary_skf=value, fgbl_secure=secure)


def fg_security_digest(skf: int) -> bytes:
    if skf == 0:
        return bytes(32)
    path = FGBL_KEY_DIR / f"{skf:08x}.pem"
    if not path.is_file():
        raise SystemExit(f"unknown FGBL public key (SKF 0x{skf:08x}); cannot build the 0005 security digest")
    try:
        return fgbl_public_key_sha256(load_fgbl_public_key(path))
    except (ImageError, OSError) as exc:
        raise SystemExit(str(exc)) from exc


def fetch_firmware_value(t: Transport, name: str) -> object:
    """Query optional objects separately so an unknown name cannot hide other values."""
    try:
        resp = t.rpc("Get", [name], timeout=10.0)
    except Exception as e:
        log.warning("Get(%s) failed: %s", name, e)
        return None
    result = resp.get("result")
    return result.get(name) if isinstance(result, dict) else result


def fetch_firmware_identifier(t: Transport, name: str) -> str | None:
    result = fetch_firmware_value(t, name)
    return result if isinstance(result, str) else None


def resolve_block(raw: str) -> TargetRegion:
    code = BLOCK_ALIASES.get(raw.lower())
    if code is None:
        canon = sorted(TARGETS)
        aliases = sorted(k for k in BLOCK_ALIASES if k not in {c.lower() for c in TARGETS})
        raise SystemExit(f"unknown block {raw!r}. "
                         f"Canonical codes: {', '.join(canon)}. "
                         f"Aliases: {', '.join(aliases)}.")
    return TARGETS[code]


FIRMWARE_SOURCE_ARGS = (
    ("fgbl", "--fgbl", "FGBL"),
    ("conf", "--conf", "CONF"),
    ("appl", "--appl", "APPL"),
    ("full", "--full", "FGCB"),
)

TARGET_BY_SOURCE_SET = {
    frozenset(("FGBL",)): "FGBL",
    frozenset(("CONF",)): "CONF",
    frozenset(("APPL",)): "APPL",
    frozenset(("CONF", "APPL")): "APCX",
    frozenset(("FGBL", "CONF", "APPL")): "FGCB",
    # A full image defaults to the normal application update range. `flash`
    # can promote it to FGCB with --include-bootloader.
    frozenset(("FGCB",)): "APCX",
}


def firmware_source_set_label(source_set: frozenset[str]) -> str:
    return " + ".join(
        label for _attr, label, code in FIRMWARE_SOURCE_ARGS
        if code in source_set
    )


def firmware_sources(args) -> list[tuple[str, str, TargetRegion]]:
    return [
        (label, value, TARGETS[code])
        for attr, label, code in FIRMWARE_SOURCE_ARGS
        if (value := getattr(args, attr, None))
    ]


def resolve_target_from_args(args) -> TargetRegion:
    sources = firmware_sources(args)
    if not sources:
        raise SystemExit(
            "firmware source required: pass --fgbl, --conf, --appl, or --full")

    if (block := getattr(args, "block", None)) is not None:
        target = resolve_block(block)
        required = set(target.blocks)
        available = {
            code
            for _label, _path, source_region in sources
            for code in source_region.blocks
        }
        missing = required - available
        if missing:
            labels = {
                code: label for _attr, label, code in FIRMWARE_SOURCE_ARGS
                if code != "FGCB"
            }
            missing_args = ", ".join(labels[code] for code in sorted(missing))
            raise SystemExit(
                f"--block {target.code} needs additional input: {missing_args}")
        return target

    source_set = frozenset(region.code for _label, _path, region in sources)
    if "FGCB" in source_set:
        # A full image defaults to the application update range. Explicitly
        # acknowledging the bootloader promotes it to the complete image.
        target_code = (
            "FGCB" if getattr(args, "include_bootloader", False) else "APCX"
        )
    else:
        target_code = TARGET_BY_SOURCE_SET.get(source_set)
    if target_code is None:
        selected = " + ".join(label for label, _path, _region in sources)
        supported = ", ".join(
            firmware_source_set_label(combination)
            for combination in TARGET_BY_SOURCE_SET
        )
        raise SystemExit(
            f"unsupported firmware source combination: {selected}. "
            f"Use one of {supported}")
    return TARGETS[target_code]


def normalize_key_hex(text: str, *, source: str) -> bytes:
    clean = "".join(text.split())
    try:
        raw = bytes.fromhex(clean)
    except ValueError as exc:
        raise SystemExit(f"{source}: K_ota must be hex: {exc}") from exc
    if len(raw) != 32:
        raise SystemExit(f"K_ota must be exactly 32 bytes, got {len(raw)} "
                         f"(source: {source})")
    return raw


def find_credential_target(creds: dict, target: str) -> tuple[str, dict] | None:
    target_upper = target.upper()
    for addr, data in creds.items():
        if addr.upper() == target_upper:
            return addr, data
        if isinstance(data, dict) and data.get("alias") == target:
            return addr, data
    return None


def stored_ota_key_for_device(args) -> tuple[str, str] | None:
    """Return (hex_key, source_label) for a BLE device credential otaKey."""
    try:
        spec = _resolve_device_spec(args)
    except SystemExit:
        return None
    if not spec.startswith("ble:"):
        return None
    target = spec[4:]
    if not target:
        return None

    found = find_credential_target(load_all_credentials(), target)
    if found is None:
        return None
    addr, data = found
    if not isinstance(data, dict):
        return None
    key_hex = data.get("otaKey")
    if not key_hex:
        return None
    alias = data.get("alias")
    label = f"stored otaKey for {alias or addr}"
    return key_hex, label


def parse_key(key_hex: str | None, key_file: str | None,
              stored_key: tuple[str, str] | None = None) -> bytes:
    """Resolve K_ota.

    Precedence: --key > --key-file > AS11_OTA_KEY > stored BLE otaKey.
    """
    if key_hex and key_file:
        raise SystemExit("pass only one of --key / --key-file")
    if key_hex:
        raw = normalize_key_hex(key_hex, source="--key")
        source = "--key"
    elif key_file:
        data = Path(key_file).read_bytes()
        if len(data) == 32:
            raw = data
        else:
            raw = normalize_key_hex(
                data.decode("ascii"), source=f"--key-file {key_file}"
            )
        source = f"--key-file {key_file}"
    elif os.environ.get("AS11_OTA_KEY"):
        raw = normalize_key_hex(os.environ["AS11_OTA_KEY"],
                                source="AS11_OTA_KEY")
        source = "AS11_OTA_KEY"
    elif stored_key:
        key_hex, source = stored_key
        raw = normalize_key_hex(key_hex, source=source)
        log.info("using %s", source)
    else:
        raise SystemExit(
            "authenticated apply needs an OTA key: pass --key, --key-file, "
            "set AS11_OTA_KEY, store one with `as11_config.py devices "
            "ota-key <alias>` for BLE aliases."
        )
    return raw



def load_payload(args, target: TargetRegion) -> tuple[TargetRegion, bytes]:
    """Slice each source using its own file offsets and assemble the target in flash order."""
    paths = {region.code: path for _, path, region in firmware_sources(args)}
    cache = {}
    pieces: dict[str, bytes] = {}
    for code in target.blocks:
        path = paths.get(code) or paths["FGCB"]
        if path not in cache:
            data = read_file(path)
            layout = as11_layout_for_image(data)[1] if len(data) in AS11_IMAGE_SIZES else None
            cache[path] = data, layout
        data, layout = cache[path]
        if layout is None:
            if code not in paths:
                raise SystemExit(f"{path}: --full expects a full image or raw APCX")
            block = as11_standalone_block(data)
            if not block:
                raise SystemExit(f"{path}: unrecognized Air11 {code} block ({len(data)} bytes)")
            actual, _, block_layout = block
            if actual != code:
                raise SystemExit(f"{path}: expected {code}, found {actual}")
            if len(target.blocks) == 1:
                target = replace(target, layout=block_layout)
            pieces[code] = data
        else:
            if code not in layout:
                raise SystemExit(f"{path}: {code} unavailable in input image")
            if "FGBL" in layout and "FGBL" not in target.blocks:
                target = replace(target, layout=layout)
            start, size = layout[code]
            pieces[code] = data[start:start + size]

    if "FGBL" in pieces:
        if not as11_has_fgbl(pieces["FGBL"]):
            raise SystemExit("FGBL unavailable in input image")
        _, layout = as11_layout_for_fgbl(pieces["FGBL"])
        target = replace(target, layout=layout)
    for code, data in pieces.items():
        expected = target.layout[code][1]
        if len(data) != expected:
            raise SystemExit(f"{code}: expected {expected} bytes, got {len(data)}")
    return target, b"".join(pieces[code] for code in target.blocks)


def resolve_descriptor_fingerprints(
        args, target: TargetRegion, *, transport: Transport | None = None,
        device: RunningBootloader | None = None,
        ) -> tuple[int, int, int] | None:
    """Return descriptor values, or None when a dry run needs automatic detection."""
    conf_appl = args.conf_appl_compatibility_fingerprint
    fgbl_appl = args.fgbl_appl_compatibility_fingerprint
    security = args.fg_security_fingerprint
    need_conf = target.conf_appl_compatibility_fingerprint_required
    need_fgbl = target.fgbl_appl_compatibility_fingerprint_required
    if (need_conf and conf_appl == 0) or (need_fgbl and fgbl_appl == 0):
        raise SystemExit(f"{target.code} requires nonzero compatibility fingerprints")

    preset = COMPATIBILITY_FINGERPRINT_PRESETS.get(args.fingerprint_preset, {})
    need_preset = (need_conf and conf_appl is None) or (need_fgbl and fgbl_appl is None)
    if args.fingerprint_preset == "auto" and need_preset:
        if device is not None:
            preset = detect_compatibility_fingerprints(transport, target, device.compatibility_id)
        elif getattr(args, "dry_run", False):
            return None

    if conf_appl is None:
        conf_appl = preset.get("conf_appl_compatibility_fingerprint", 0)
    if fgbl_appl is None:
        fgbl_appl = preset.get("fgbl_appl_compatibility_fingerprint", 0)
    missing = []
    if need_conf and not conf_appl:
        missing.append("--conf-appl-fingerprint")
    if need_fgbl and not fgbl_appl:
        missing.append("--fgbl-appl-fingerprint")
    if missing:
        known = ", ".join(sorted(COMPATIBILITY_FINGERPRINT_PRESETS))
        raise SystemExit(
            f"{target.code} needs {', '.join(missing)}. "
            f"Use --fingerprint-preset (one of {known}) or pass explicit "
            "compatibility fingerprints.")

    if security is None and device is not None:
        if device.primary_skf is None and device.boot_info_available is not False:
            device = read_rpc_boot_info(transport, device)
        # Only the descriptor uses zero when APPL has no boot information.
        security = 0 if device.boot_info_available is False else device.primary_skf
        if security is None:
            raise SystemExit(
                "could not resolve the device FG security fingerprint; "
                "pass --fg-security-fingerprint explicitly")
        print(f"[auto] using FG security fingerprint 0x{security:08x} in descriptor")
    return conf_appl, fgbl_appl, security or 0


def build_primary_header(*, fmt: bytes, component: str) -> bytes:
    hdr = bytearray(PRIMARY_SIZE)
    hdr[OFF_MAGIC:OFF_MAGIC + 4]   = MAGIC
    hdr[OFF_FORMAT:OFF_FORMAT + 4] = fmt
    comp_bytes = component.encode("ascii")
    if len(comp_bytes) > COMPONENT_LEN:
        raise ValueError(f"component too long: {component!r}")
    hdr[OFF_COMPONENT:OFF_COMPONENT + len(comp_bytes)] = comp_bytes
    return bytes(hdr)


def build_descriptor(target: TargetRegion, rest: bytes,
                     *, primary_header: bytes,
                     conf_appl_compatibility_fingerprint: int,
                     fgbl_appl_compatibility_fingerprint: int,
                     fg_security_fingerprint: int,
                     segment_count: int) -> bytes:
    if len(primary_header) != PRIMARY_SIZE:
        raise ValueError(f"primary header must be {PRIMARY_SIZE} bytes")
    if not 1 <= segment_count <= 0xFF:
        raise SystemExit(
            f"0005 segment count out of range: {segment_count}")
    desc = bytearray(DESCRIPTOR_SIZE)
    put_u32(desc, 0x00, 1)
    desc[0x04:0x08] = target.code.encode("ascii")
    put_u32(desc, 0x08, conf_appl_compatibility_fingerprint)
    put_u32(desc, 0x0C, fgbl_appl_compatibility_fingerprint)
    desc[0x10:0x30] = fg_security_digest(fg_security_fingerprint)
    put_u32(desc, 0x40, len(rest))
    put_u32(desc, 0x44, crc32_final(rest))
    put_u32(desc, 0x48, segment_count)
    # Descriptor CRC (0x4c) covers primary header + descriptor[0:0x4c]
    put_u32(desc, 0x4C, crc32_final(primary_header + bytes(desc[:0x4C])))
    return bytes(desc)


def build_0005(target: TargetRegion, payload: bytes,
               *, conf_appl_compatibility_fingerprint: int,
               fgbl_appl_compatibility_fingerprint: int,
               fg_security_fingerprint: int = 0,
               ) -> bytes:
    primary = build_primary_header(fmt=FORMAT_0005,
                                   component=DEFAULT_COMPONENT_0005)
    rest, segments = build_0005_rest(target, payload)
    descriptor = build_descriptor(
        target, rest,
        primary_header=primary,
        conf_appl_compatibility_fingerprint=conf_appl_compatibility_fingerprint,
        fgbl_appl_compatibility_fingerprint=fgbl_appl_compatibility_fingerprint,
        fg_security_fingerprint=fg_security_fingerprint,
        segment_count=len(segments),
    )
    return primary + descriptor + rest


def target_for_container(info: dict, *, base=None, layout=AS11_LAYOUT) -> TargetRegion | None:
    """Resolve the OTA target against the incoming or retained flash layout."""
    target = TARGETS.get(info.get("code"))
    if info["format"] != FORMAT_0005 or target is None:
        return None
    if "FGBL" in target.blocks:
        layout = info.get("layout", layout)
    elif base is not None and as11_has_fgbl(base):
        _, layout = as11_layout_for_image(base)
    return replace(target, layout=layout)


def parse_container(data: bytes) -> dict:
    """Decode the OTA header and segment table, including their stored and computed CRCs."""
    if len(data) < PRIMARY_SIZE:
        raise ValueError(f"file too short for OTA container: {len(data)} bytes")
    primary   = data[:PRIMARY_SIZE]
    magic     = primary[OFF_MAGIC:OFF_MAGIC + 4]
    fmt       = primary[OFF_FORMAT:OFF_FORMAT + 4]
    comp_raw  = primary[OFF_COMPONENT:OFF_COMPONENT + COMPONENT_LEN]
    component = comp_raw.split(b"\x00", 1)[0].decode("ascii", "replace")

    info = {
        "file_size":  len(data),
        "file_sha256": hashlib.sha256(data).digest(),
        "magic":      magic,
        "magic_ok":   magic == MAGIC,
        "format":     fmt,
        "component":  component,
    }

    if fmt != FORMAT_0005:
        raise ValueError(
            f"unsupported OTA format {fmt!r}; expected {FORMAT_0005!r}")
    if len(data) < PAYLOAD_OFFSET_0005:
        raise ValueError(f"0005 container too short: {len(data)} bytes")
    descriptor = data[PRIMARY_SIZE:PAYLOAD_OFFSET_0005]
    exp_payload_len = get_u32(descriptor, 0x40)
    container_size = PAYLOAD_OFFSET_0005 + exp_payload_len
    # NOR file allocation can extend beyond the container's declared end.
    rest = data[PAYLOAD_OFFSET_0005:container_size]
    exp_payload_crc = get_u32(descriptor, 0x44)
    exp_desc_crc    = get_u32(descriptor, 0x4C)
    act_payload_crc = crc32_final(rest)
    act_desc_crc    = crc32_final(primary + descriptor[:0x4C])
    seg_info = parse_0005_segments(descriptor, rest)
    info.update({
        "payload_offset":     PAYLOAD_OFFSET_0005,
        "payload_size":       len(rest),
        "rest_size":          len(rest),
        "container_size":     container_size,
        "trailing_size":      max(0, len(data) - container_size),
        "code":               descriptor[0x04:0x08].decode("ascii", "replace"),
        "marker":             get_u32(descriptor, 0x00),
        "conf_appl_compatibility_fingerprint": get_u32(descriptor, 0x08),
        "fgbl_appl_compatibility_fingerprint": get_u32(descriptor, 0x0C),
        "fg_security_fingerprint": get_u32(descriptor, 0x10),
        "payload_len_ok":     len(data) == container_size,
        "expected_payload_len": exp_payload_len,
        "payload_crc":        act_payload_crc,
        "expected_payload_crc": exp_payload_crc,
        "payload_crc_ok":     act_payload_crc == exp_payload_crc,
        "descriptor_crc":     act_desc_crc,
        "expected_desc_crc":  exp_desc_crc,
        "descriptor_crc_ok":  act_desc_crc == exp_desc_crc,
    })
    info.update(seg_info)
    return info


def container_payload(data: bytes, info: dict) -> CheckedPayload:
    if info["component"] != DEFAULT_COMPONENT_0005:
        raise ValueError(f"unsupported OTA component {info['component']!r}")
    target = target_for_container(info)
    if target is None:
        raise ValueError(f"unknown OTA target {info['code']!r}")
    if not info["segment_table_ok"] or not info["segment_data_len_ok"]:
        raise ValueError("cannot verify incomplete OTA segments")
    return check_payload(extract_firmware(data, info, target), target)


def inspect_container(data: bytes) -> dict:
    """Include diagnostic checks where the container can be reconstructed."""
    info = parse_container(data)
    if info["segment_table_ok"] and info["segment_data_len_ok"]:
        try:
            checked = container_payload(data, info)
            info["checks"] = checked.checks
            info["layout"] = checked.target.layout
        except (ValueError, ImageError) as exc:
            info["check_error"] = str(exc)
    return info


def print_info(info: dict, path: str | None = None) -> None:
    if path:
        print(f"File:          {path}")
    print(f"Total size:    {info['file_size']} bytes")
    print(f"SHA256:        {info['file_sha256'].hex().upper()}")
    print(f"Magic:         {info['magic']!r}  "
          f"({'ok' if info['magic_ok'] else 'INVALID - expected OTA!'})")
    print(f"Format:        {info['format']!r}")
    print(f"Component:     {info['component']!r}")
    print(f"Payload size:  {info.get('payload_size', '?')}")
    print(f"Declared size: {info['container_size']} bytes")
    if info['trailing_size']:
        print(f"Trailing data: {info['trailing_size']} bytes outside the container")
    elif info['file_size'] < info['container_size']:
        print(f"Missing data:  {info['container_size'] - info['file_size']} bytes")
    if info["format"] == FORMAT_0005:
        print(f"Code:          {info['code']}  marker={info['marker']}")
        print("Compatibility: "
              f"CONF/APPL=0x{info['conf_appl_compatibility_fingerprint']:08X}  "
              f"FGBL/APPL=0x{info['fgbl_appl_compatibility_fingerprint']:08X}")
        print("FG security:   "
              f"0x{info['fg_security_fingerprint']:08x}")
        print(f"Segment count: {info['segment_count']}")
        table_tag = "ok" if info["segment_table_ok"] else "INVALID"
        data_tag = "ok" if info["segment_data_len_ok"] else "MISMATCH"
        print(f"Segments:      table={info['segment_table_size']} B {table_tag}; "
              f"data={info.get('segment_data_size')} B {data_tag}")
        for seg in info.get("segments", []):
            print(f"  [{seg['index']:02d}] file=0x{seg['data_offset']:08X} len=0x{seg['length']:08X} "
                  f"dest=0x{seg['flash_start']:08X}..0x{seg['flash_end']:08X}")
        print(f"Rest CRC:      0x{info['payload_crc']:08X}  "
              f"({'ok' if info['payload_crc_ok'] else 'MISMATCH, desc says 0x'+format(info['expected_payload_crc'],'08X')})")
        print(f"Desc CRC:      0x{info['descriptor_crc']:08X}  "
              f"({'ok' if info['descriptor_crc_ok'] else 'MISMATCH, desc says 0x'+format(info['expected_desc_crc'],'08X')})")
        print(f"Desc CRC span: primary[0:0x58] + descriptor[0:0x4c]")

    for name, result in info.get("checks", {}).items():
        print(f"  {name}: {result}")
    if "check_error" in info:
        print(f"Verification unavailable: {info['check_error']}")


BLOCK_ATTEMPTS = 3  # per-UpgradeDataBlock retry budget


def _upgrade_result(method: str, response: dict) -> object:
    if "error" in response:
        error = response["error"]
        if isinstance(error, dict):
            raise SystemExit(
                f"{method}: RPC error {error.get('code', '?')}: {error.get('message', '?')}")
        raise SystemExit(f"{method}: malformed RPC error")
    if response.get("result") is None:
        raise SystemExit(f"{method}: missing or null RPC result")
    return response["result"]


def _send_block(t: Transport, params: dict) -> None:
    """Send one UpgradeDataBlock. Retries up to BLOCK_ATTEMPTS times on FramingError / TimeoutError.
       UpgradeDataBlock is offset-addressed, so retrying is safe
    """
    last_exc: Exception | None = None
    for attempt in range(1, BLOCK_ATTEMPTS + 1):
        try:
            resp = t.rpc("UpgradeDataBlock", params,
                         timeout=BLOCK_RPC_TIMEOUT,
                         post_send_delay=0.0)
            block = f"UpgradeDataBlock @0x{params['fileOffset']:08x}"
            result = _upgrade_result(block, resp)
            if result is True:
                return
            raise SystemExit(
                f"{block} rejected by device (result={result!r}). "
                "Restart the upload with a fresh InitiateUpgrade.")
        except (TimeoutError, FramingError) as exc:
            last_exc = exc
            if attempt < BLOCK_ATTEMPTS:
                log.warning("block @0x%08x attempt %d/%d: %s; retrying",
                            params['fileOffset'], attempt, BLOCK_ATTEMPTS, exc)
                continue
            raise
    assert last_exc is not None
    raise last_exc



ApplyMode = str
APPLY_NONE          = "none"
APPLY_PLAIN         = "plain"
APPLY_AUTHENTICATED = "authenticated"


def resolve_apply_mode(args, *, default: ApplyMode = APPLY_NONE) -> ApplyMode:
    """Pick an apply disposition:
        --apply-plain               -> PLAIN   (ApplyUpgrade)
        --apply / --apply-authenticated -> AUTHENTICATED (ApplyAuthenticatedUpgrade + HMAC)
        (nothing)                   -> caller-supplied default
    """
    want_auth = bool(getattr(args, "apply", False)
                     or getattr(args, "apply_authenticated", False)
                     or getattr(args, "authentication", None))
    want_plain = bool(getattr(args, "apply_plain", False))
    if want_auth and want_plain:
        raise SystemExit(
            "pass only one of --apply / --apply-authenticated / "
            "--apply-plain")
    if want_plain:
        return APPLY_PLAIN
    if want_auth:
        return APPLY_AUTHENTICATED
    return default


def build_transport_for_flash(args) -> Transport:
    spec = _resolve_device_spec(args)

    if spec.startswith("ble:"):
        target = spec[4:]
        if not target:
            raise SystemExit("ble: spec needs MAC / UUID / alias")
        from as11_ble import BleTransport
        t = BleTransport.from_args(target, args)
        t.connect()
        return t

    if spec.startswith("can:"):
        target = spec[4:]
        if not target:
            raise SystemExit("can: spec needs adapter target (serial path or interface name)")
        if _can_transport is not None:
            t = _can_transport.from_args(target, args)
        else:
            from as11_can_transport import from_args as can_transport_from_args
            t = can_transport_from_args(target, args)
        t.connect()
        return t

    if spec.startswith("tcp:"):
        target = spec[4:]
        if not target:
            raise SystemExit("tcp: spec needs host[:port]")
        if _aircannect_transport is not None:
            t = _aircannect_transport.from_args(target, args)
        else:
            from as11_aircannect import from_args as aircannect_from_args
            t = aircannect_from_args(target, args)
        t.connect()
        return t

    raise SystemExit(
        f"unrecognised device spec {spec!r}; "
        "expected ble:<addr>, can:<port>, or tcp:<host>[:<port>]"
    )


def build_service_client(args):
    from as11_service import (
        ISOTP_RX_BLOCK_SIZE,
        ServiceCanClient,
        ServicePacketClient,
    )

    spec = _resolve_device_spec(args)
    if args.service_key_file is not None and not spec.startswith("ble:"):
        raise SystemExit("service --key-file applies only to OpenFGBL BLE")
    if spec.startswith("can:"):
        target = spec[4:]
        if not target:
            raise SystemExit(
                "can: spec needs adapter target (serial path or interface name)"
            )
        if _can_transport is not None:
            transport = _can_transport.from_args(target, args)
        else:
            from as11_can_transport import from_args as can_transport_from_args
            transport = can_transport_from_args(target, args)
        transport.connect()
        client = ServiceCanClient(
            transport.dev,
            block_size=(args.block_size if args.block_size is not None
                        else ISOTP_RX_BLOCK_SIZE),
        )
        return client, transport

    if args.block_size is not None:
        raise SystemExit("--block-size applies only to direct CAN service transport")

    if spec.startswith("ble:"):
        target = spec[4:]
        if not target:
            raise SystemExit("ble: service needs an OpenFGBL name, MAC, UUID or alias")
        from as11_ble_service import BleServiceTransport
        transport = BleServiceTransport(target, key_file=args.service_key_file)
        transport.connect()
        return ServicePacketClient(transport), transport

    if spec.startswith("tcp:"):
        target = spec[4:]
        if not target:
            raise SystemExit("tcp: spec needs host[:port]")
        if _aircannect_transport is not None:
            transport = _aircannect_transport.service_from_args(target, args)
        else:
            from as11_aircannect import service_from_args
            transport = service_from_args(target, args)
        transport.connect()
        return ServicePacketClient(transport), transport

    raise SystemExit(
        "service mode requires -d ble:<target>, can:<target> or tcp:<host>[:<port>]"
    )


def _service_storage(kind: str):
    from as11_service import (
        AXI_SRAM_BASE,
        AXI_SRAM_SIZE,
        BKPSRAM_SIZE,
        FLASH_BASE,
        FLASH_ERASE_SIZE,
        FLASH_PROGRAM_SIZE,
        FLASH_SIZE,
        NOR_ERASE_SIZE,
        NOR_SIZE,
        TARGET_BKPS,
        TARGET_FGCB,
        TARGET_SRAM,
        TARGET_SPIN,
    )

    if kind == "flash":
        return (
            TARGET_FGCB, "FGCB", FLASH_BASE, FLASH_SIZE,
            FLASH_ERASE_SIZE, FLASH_PROGRAM_SIZE,
        )
    if kind == "nor":
        return TARGET_SPIN, "SPIN", 0, NOR_SIZE, NOR_ERASE_SIZE, 1
    if kind == "bkpsram":
        return TARGET_BKPS, "BKPS", 0, BKPSRAM_SIZE, 0, 1
    if kind == "sram":
        return TARGET_SRAM, "SRAM", AXI_SRAM_BASE, AXI_SRAM_SIZE, 0, 1
    raise ValueError(f"unknown service storage kind: {kind}")


def _service_range(kind: str, selection: list[str], *, read: bool = False):
    (target, target_name, target_start, target_size,
     erase_size, program_size) = _service_storage(kind)

    if not selection:
        offset = target_start
        length = target_size
    elif kind == "flash" and len(selection) == 1:
        region = resolve_block(selection[0])
        offset = region.flash_start
        length = region.size
        target_name = region.code
    elif read and kind == "nor" and len(selection) == 1:
        from as11_nor import VOLUME_NAMES, VOLUME_RANGES, volume_index

        try:
            index = volume_index(selection[0])
        except KeyError as exc:
            raise SystemExit(str(exc)) from exc
        offset, length = VOLUME_RANGES[index]
        target_name = f"SPIN/{VOLUME_NAMES[index]}"
    elif len(selection) == 2:
        try:
            offset = _service_u32(selection[0])
            length = _service_length(selection[1])
        except argparse.ArgumentTypeError as exc:
            raise SystemExit(str(exc)) from exc
    else:
        expected = (
            "[REGION | OFFSET LENGTH]" if kind == "flash"
            else "[VOLUME | OFFSET LENGTH]" if read and kind == "nor"
            else "[OFFSET LENGTH]"
        )
        raise SystemExit(f"expected {expected}")

    target_end = target_start + target_size
    if offset < target_start or offset >= target_end:
        raise SystemExit(
            f"{target_name} offset 0x{offset:08X} is outside "
            f"0x{target_start:08X}..0x{target_end:08X}"
        )
    if length > target_end - offset:
        raise SystemExit(
            f"{target_name} range 0x{offset:08X}+0x{length:X} "
            "extends past the target"
        )
    return (
        target, target_name, offset, length, target_start, target_size,
        erase_size, program_size,
    )


def _explicit_device_spec(args) -> str | None:
    explicit = [
        ("-d/--device", getattr(args, "device", None)),
        ("--addr", getattr(args, "addr", None)),
        ("-p/--port", getattr(args, "port", None)),
    ]
    selected = [(name, value) for name, value in explicit if value]
    if len(selected) > 1:
        names = ", ".join(name for name, _ in selected)
        raise SystemExit(f"conflicting device selectors: {names}; pass one")
    if selected:
        name, value = selected[0]
        if name == "--addr":
            return f"ble:{value}"
        if name == "-p/--port":
            return f"can:{value}"
        return value
    return None


def _resolve_device_spec(args) -> str:
    explicit = _explicit_device_spec(args)
    if explicit:
        return explicit
    if os.environ.get("AS11_DEVICE"):
        return os.environ["AS11_DEVICE"]
    raise SystemExit(
        "no device: pass -d/--device ble:<addr>, can:<port>, or "
        "tcp:<host>[:<port>]; or --addr <ble>, -p <can-port>, "
        "or set AS11_DEVICE"
    )


def default_device_apply_mode(args) -> ApplyMode:
    spec = _resolve_device_spec(args)
    if spec.startswith("ble:"):
        return APPLY_AUTHENTICATED
    if spec.startswith("can:"):
        return APPLY_PLAIN
    if spec.startswith("tcp:"):
        # AirCANnect bridges over CAN; same security policy as plaintext CAN.
        return APPLY_PLAIN
    return APPLY_NONE


def default_apply_mode_for_command(args) -> ApplyMode:
    if args.cmd == "flash":
        if getattr(args, "dry_run", False):
            return APPLY_NONE
        return default_device_apply_mode(args)
    if args.cmd == "apply":
        return default_device_apply_mode(args)
    return APPLY_NONE


def resolved_apply_mode_for_command(args) -> ApplyMode:
    return resolve_apply_mode(
        args, default=default_apply_mode_for_command(args))


def validate_reset_settings(args) -> None:
    if not getattr(args, "reset_settings", False):
        return
    if resolved_apply_mode_for_command(args) != APPLY_PLAIN:
        raise SystemExit(
            "--reset-settings only applies with plain ApplyUpgrade")


def transport_supports_encrypted(t: Transport) -> bool:
    return bool(getattr(t, "supports_encrypted", False))


# Upload phases. Synchronous, transport-backed.

def phase_initiate(t: Transport, total: int) -> int:
    """InitiateUpgrade -> device-advertised raw-bytes-per-block."""
    print(f"[1/3] InitiateUpgrade size={total}")
    resp = t.rpc("InitiateUpgrade",
                 {"upgradeFileSize": total},
                 timeout=BLOCK_RPC_TIMEOUT)
    result = _upgrade_result("InitiateUpgrade", resp)
    if not isinstance(result, dict):
        raise SystemExit(f"InitiateUpgrade: unexpected result {result!r}")
    raw_block = int(result.get("xferBlockSize", XFER_RAW_BYTES))
    if raw_block <= 0 or raw_block > XFER_RAW_BYTES:
        raise RuntimeError(f"device returned suspicious xferBlockSize={raw_block}")
    if raw_block != XFER_RAW_BYTES:
        print(f"  device advertised xferBlockSize={raw_block}")
    return raw_block


def phase_stream(t: Transport, abc: bytes, raw_block: int) -> None:
    """UpgradeDataBlock loop with progress bar."""
    total = len(abc)
    n_blocks = (total + raw_block - 1) // raw_block
    print(f"[2/3] UpgradeDataBlock x{n_blocks} "
          f"({raw_block} raw B/block, {raw_block * 2} hex chars/block)")

    # Silence noisy per-frame debug logs so the progress line stays readable.
    noisy_loggers = [logging.getLogger(n) for n in
                     ("as11_ble", "as11.ble",
                      "as11.can_waveshare", "as11.flash")]
    prev_levels = [(lg, lg.level) for lg in noisy_loggers]
    for lg, _ in prev_levels:
        if lg.level < logging.WARNING:
            lg.setLevel(logging.WARNING)

    t0 = time.monotonic()
    last_print = t0
    try:
        for i in range(n_blocks):
            off = i * raw_block
            chunk = abc[off:off + raw_block]
            _send_block(
                t,
                {"fileOffset": off, "encoding": "AsciiHex",
                 "data": chunk.hex().upper()})
            now = time.monotonic()
            if now - last_print >= 1.0 or i == n_blocks - 1:
                done = min(off + raw_block, total)
                elapsed = max(now - t0, 0.001)
                rate = done / elapsed
                eta = (total - done) / rate if rate > 0 else 0
                print(f"  block {i+1}/{n_blocks}  {done}/{total} B  "
                      f"{100.0 * done / total:5.1f}%  "
                      f"{rate/1024:.1f} KiB/s  ETA {eta:4.0f}s",
                      end="\r", flush=True)
                last_print = now
    finally:
        for lg, lvl in prev_levels:
            lg.setLevel(lvl)
    print()


def phase_check(t: Transport, file_hash: str,
                *, verify_timeout: float) -> None:
    """CheckUpgradeFile. can take tens of seconds."""

    print(f"[3/3] CheckUpgradeFile hash={file_hash}  "
          f"(timeout {verify_timeout:.0f}s)")
    resp = t.rpc("CheckUpgradeFile",
                 {"upgradeFileHash": file_hash},
                 timeout=verify_timeout)
    result = _upgrade_result("CheckUpgradeFile", resp)
    print(f"  result: {result!r}")
    if result is not True:
        raise SystemExit(
            f"CheckUpgradeFile rejected the staged file (result={result!r})")


def phase_apply(t: Transport, *,
                mode: ApplyMode,
                file_hash: str, file_hash_bytes: bytes,
                key: bytes,
                authentication: str | None,
                reset_settings: bool,
                timeout: float) -> None:
    """ApplyUpgrade or ApplyAuthenticatedUpgrade."""
    if mode == APPLY_PLAIN:
        params = {
            "upgradeFileHash": file_hash,
            "resetSettingsToDefault": bool(reset_settings),
        }
        method = "ApplyUpgrade"
        print(f"[apply] {method}  (timeout {timeout:.0f}s)")
    elif mode == APPLY_AUTHENTICATED:
        tag = authentication
        if tag is None:
            tag = hmac.new(
                key, file_hash_bytes, hashlib.sha256).hexdigest().upper()
        method = "ApplyAuthenticatedUpgrade"
        print(f"[apply] {method} tag={tag[:16]}...  "
              f"(timeout {timeout:.0f}s)")
        params = {"upgradeFileHash": file_hash, "authentication": tag}
    else:
        raise ValueError(f"phase_apply called with mode={mode!r}; caller bug")

    result = _upgrade_result(method, t.rpc(method, params, timeout=timeout))
    if not isinstance(result, dict) or result.get("confirmResult") != "MatchingFileUpgradeTriggered":
        raise SystemExit(f"{method}: device did not confirm the upgrade (result={result!r})")
    print(f"  result: {result!r}")
    if mode == APPLY_AUTHENTICATED:
        print("Device should reboot and hand off to the bootloader/apply stage.")


def transfer_container(t: Transport, abc: bytes, *, apply_mode: ApplyMode,
                       reset_settings: bool, key: bytes, verify_timeout: float) -> int:
    total = len(abc)
    file_hash_bytes = hashlib.sha256(abc).digest()
    file_hash = file_hash_bytes.hex().upper()

    raw_block = phase_initiate(t, total)
    phase_stream(t, abc, raw_block)
    phase_check(t, file_hash, verify_timeout=verify_timeout)

    if apply_mode == APPLY_NONE:
        print()
        print("CheckUpgradeFile succeeded. Not committing.")
        print("Use `apply FILE.abc` once you're ready to reboot.")
        return 0

    phase_apply(t,
                mode=apply_mode,
                file_hash=file_hash,
                file_hash_bytes=file_hash_bytes,
                key=key, authentication=None,
                reset_settings=reset_settings,
                timeout=verify_timeout)
    return 0



def check_danger_ack(args, target: TargetRegion) -> None:
    if not target.danger_flag:
        return
    if getattr(args, target.danger_flag, False):
        return
    flag = "--" + target.danger_flag.replace("_", "-")
    raise SystemExit(
        f"{target.code} targets {target.notes} "
        f"({target.flash_start:#010x}..{target.flash_end:#010x}); "
        f"pass {flag} to continue.")


def require_known_bootloader(device: RunningBootloader) -> Air11Bootloader:
    boot = device.profile
    if boot is None:
        identifier = device.build_id if device.build_id is not None else device.compatibility_id
        raise SystemExit(f"cannot verify update for unknown device bootloader {identifier!r}")
    return boot


def openfgbl_replacement(policy: OpenFgblPolicy | None) -> tuple[str, str] | None:
    if policy is None:
        return None
    return (
        "disallowed" if policy & OpenFgblPolicy.DISALLOW_OTA0005_FGBL else "allowed",
        "disallowed" if policy & OpenFgblPolicy.DISALLOW_OTA0006_FGBL else "allowed",
    )


def read_rpc_bootloader(t: Transport, target: TargetRegion) -> RunningBootloader:
    """Keep APPL's original compatibility ID for OTA fingerprint presets."""
    identifier = fetch_firmware_identifier(t, "BootloaderIdentifier")
    version = fetch_firmware_identifier(t, "OpenFgblVersion")
    build_id = f"OpenFGBL {version}"
    if openfgbl_version(build_id) is None:
        build_id = None
    else:
        log.info("device reports %s (BootloaderIdentifier %s)", build_id, identifier)
    device = RunningBootloader("rpc", build_id=build_id, compatibility_id=identifier)
    boot = require_known_bootloader(device)
    if boot is OPENFGBL:
        raw = fetch_firmware_value(t, "OpenFgblPolicy")
        if raw is None:
            return device
        try:
            policy = OpenFgblPolicy.decode(raw)
        except ValueError as exc:
            return replace(device, policy_error=str(exc))
        log.info("device reports OpenFgblPolicy=0x%02x", policy)
        ota_signature = policy & OpenFgblPolicy.REQUIRE_OTA0006_SIGNATURE
        device = replace(
            device,
            apcx_signatures_required=bool(policy & OpenFgblPolicy.REQUIRE_APCX_SIGNATURES),
            fgbl_replacement=openfgbl_replacement(policy),
            ota0006_signature_policy="required" if ota_signature else "not_required",
        )
        if device.apcx_signatures_required and target.code != "FGBL":
            return read_rpc_boot_info(t, device)
    elif "FGBL" not in target.blocks and any(name in boot.signed_blocks for name in target.blocks):
        return read_rpc_boot_info(t, device)
    return device


def read_service_bootloader(client, info, timeout: float, target: TargetRegion) -> RunningBootloader:
    """Reuse the connection probe or read a fresh identity for a session command."""
    info = info or client.info(timeout=timeout)
    device = RunningBootloader("service", build_id=info.fgbl_build_id)
    boot = require_known_bootloader(device)
    if "FGBL" in target.blocks and not boot.signed_blocks:
        return device
    security = client.security_info(timeout=timeout)
    digest = security.public_key_sha256
    return replace(
        device,
        security_enabled=security.security_enabled,
        fgbl_secure=security.fgbl_secure,
        primary_skf=fgbl_skf(digest) if digest is not None else None,
        public_key_digests=security.public_key_digests,
        boot_signatures_enforced=security.boot_signatures_enforced,
        fgbl_signature_required=security.fgbl_signature_required,
        apcx_signatures_required=security.apcx_signatures_required,
        fgbl_replacement=security.fgbl_replacement or openfgbl_replacement(security.policy),
        ota0006_signature_policy=security.ota0006_signature_policy,
    )


class SignaturePolicy(Enum):
    ENFORCE = auto()
    WARN = auto()
    IGNORE = auto()


def require_integrity(checks: dict[str, Air11Integrity], *, label: str, allow_crc_mismatch: bool = False,
                      signatures: SignaturePolicy = SignaturePolicy.ENFORCE) -> None:
    """Check block CRC16 and signature requirements independently."""
    allow_unsigned = signatures in (SignaturePolicy.WARN, SignaturePolicy.IGNORE)
    for name, result in checks.items():
        if error := as11_integrity_error(name, result, allow_crc_mismatch=allow_crc_mismatch,
                                         allow_unsigned=allow_unsigned):
            raise SystemExit(f"{label}: {error}")
        if signatures is SignaturePolicy.WARN and result.signature_failed(name):
            warning = ("OpenFGBL checks signatures before installation." if result.require_apcx_signature else
                       "Stock FGBL 2.1 checks signatures after programming and may fail to boot.")
            log.warning("--force: %s signature unverified (%s). %s", name, result, warning)


def verify_device_payload(device: RunningBootloader, checked: CheckedPayload, *,
                          allow_crc_mismatch: bool = False,
                          signatures: SignaturePolicy = SignaturePolicy.ENFORCE) -> None:
    target = checked.target
    bid = device.bid
    boot = device.profile
    if "FGBL" in target.blocks:
        image_id = checked.checks["FGBL"].boot_id
        if target.layout != boot.layout:
            raise SystemExit(f"flash layout mismatch: device runs {bid}, image has {image_id}")
        if bid != image_id:
            log.warning("replacing FGBL %s with %s", bid, image_id)
        incoming = as11_bootloader(image_id)
        requires_apcx = bool(incoming.signed_blocks)
        if openfgbl_version(image_id) is not None:
            requires_apcx = bool(openfgbl_policy(checked.data) & OpenFgblPolicy.REQUIRE_APCX_SIGNATURES)
            if requires_apcx and target.code == "FGCB":
                log.warning("Checking CONF and APPL against local keys. The incoming OpenFGBL manifest "
                            "does not identify which keys it trusts.")
        if target.code == "FGBL" and requires_apcx:
            log.warning("FGBL %s requires signed CONF and APPL. The installed blocks cannot be verified "
                        "from an FGBL-only image.", image_id)
    elif any(target.layout[name] != boot.layout[name] for name in target.blocks):
        raise SystemExit(f"{target.code}: flash layout mismatch for device bootloader {bid}")
    require_integrity(checked.checks_for_device(device), label=target.code,
                      allow_crc_mismatch=allow_crc_mismatch, signatures=signatures)


def verify_openfgbl_ota(device: RunningBootloader, checked: CheckedPayload, *, force: bool) -> None:
    """Check the installed OpenFGBL's OTA!0005 policy."""
    bid = device.bid
    if device.policy_error is not None:
        if not force:
            raise SystemExit(f"invalid OpenFgblPolicy: {device.policy_error}")
        log.warning("--force: invalid OpenFgblPolicy: %s", device.policy_error)
        return
    if device.fgbl_replacement is None:
        log.warning("OpenFgblPolicy unavailable. Cannot check the installed %s OTA policy.", bid)
        return
    target = checked.target
    if "FGBL" in target.blocks and device.fgbl_replacement[0] == "disallowed":
        message = f"{bid} rejects {target.code} in OTA!0005 (DISALLOW_OTA0005_FGBL)"
        if not force:
            raise SystemExit(message)
        log.warning("--force: %s", message)
    if not device.apcx_signatures_required or target.code == "FGBL":
        return

    # Partial images were checked with all local keys. For FGCB those
    # results describe the incoming loader, so check APCX independently.
    checks = checked.checks
    if target.code == "FGCB":
        start = target.layout["CONF"][0]
        checks = check_payload(checked.data[start:], TARGETS["APCX"]).checks
    checks = {name: replace(result, boot_id=bid, require_apcx_signature=True) for name, result in checks.items()}
    require_integrity(checks, label=target.code, allow_crc_mismatch=force,
                      signatures=SignaturePolicy.WARN if force else SignaturePolicy.ENFORCE)

    for name, result in checks.items():
        if result.valid_signature and not result.signatures.get(device.primary_skf):
            log.warning("%s signature matches a local key. RPC cannot confirm whether %s trusts it.", name, bid)


def verify_device_update(device: RunningBootloader, checked: CheckedPayload, *, force: bool = False) -> None:
    bid = device.bid
    boot = device.profile
    target = checked.target
    signatures = SignaturePolicy.ENFORCE
    if "FGBL" in target.blocks:
        if not boot.accepts_fgbl_ota0005:
            # Stock APPL can report the same BID and SKF for OpenFGBL and stock.
            if not force:
                raise SystemExit(f"FGBL {bid} does not accept {target.code} in OTA!0005")
            log.warning("--force: OpenFGBL unconfirmed. Stock FGBL %s does not accept %s in OTA!0005.",
                        bid, target.code)
    elif force and any(name in boot.signed_blocks for name in target.blocks):
        signatures = SignaturePolicy.WARN
    verify_device_payload(device, checked, allow_crc_mismatch=force, signatures=signatures)
    if boot is OPENFGBL:
        verify_openfgbl_ota(device, checked, force=force)


def verify_service_update(device: RunningBootloader, checked: CheckedPayload, *, force: bool) -> None:
    boot = device.profile
    replacing = "FGBL" in checked.target.blocks
    if replacing:
        enforced = device.boot_signatures_enforced if boot.signed_blocks else False
    else:
        enforced = device.apcx_signatures_required
        if enforced is None and (boot.signed_blocks or boot is OPENFGBL):
            raise SystemExit(f"{device.bid} did not report its CONF/APPL signature policy")
    signatures = SignaturePolicy.ENFORCE
    if enforced is False and (not replacing or checked.has_boot_signature_bypass()):
        signatures = SignaturePolicy.IGNORE
    verify_device_payload(device, checked, allow_crc_mismatch=force, signatures=signatures)


def prepare_payload(args, target: TargetRegion, *, signatures: SignaturePolicy = SignaturePolicy.ENFORCE) -> CheckedPayload:
    target, payload = load_payload(args, target)
    checked = check_payload(payload, target, fix_crc=args.fix_crc)
    for name, result in checked.checks.items():
        print(f"  {name}: {result}")
    require_integrity(checked.checks, label="input image", allow_crc_mismatch=args.force, signatures=signatures)
    return checked


def _build_container(args, checked: CheckedPayload, *, transport: Transport | None = None,
                     device: RunningBootloader | None = None) -> bytes | None:
    fingerprints = resolve_descriptor_fingerprints(args, checked.target, transport=transport, device=device)
    if fingerprints is None:
        return None
    conf_appl, fgbl_appl, security = fingerprints
    return build_0005(
        checked.target, checked.data,
        conf_appl_compatibility_fingerprint=conf_appl,
        fgbl_appl_compatibility_fingerprint=fgbl_appl,
        fg_security_fingerprint=security,
    )


def cmd_targets(_args) -> int:
    print(f"{'Input':30s} {'Target':6s} {'Range':26s} {'Size':>12s}")
    for source_set, code in TARGET_BY_SOURCE_SET.items():
        source = firmware_source_set_label(source_set)
        t = TARGETS[code]
        flag = ""
        if t.danger_flag:
            option = t.danger_flag.replace("_", "-")
            flag = f"  (flash needs --{option})"
        print(f"{source:30s} {code:6s} "
              f"{t.flash_start:#010x}..{t.flash_end:#010x}  "
              f"{t.size:>10d} B{flag}")
    t = TARGETS["FGCB"]
    print(f"{'--full + --include-bootloader':30s} {'FGCB':6s} "
          f"{t.flash_start:#010x}..{t.flash_end:#010x}  "
          f"{t.size:>10d} B")
    return 0




def _connect_service_or_enter(args, *, entry_timeout: float):
    ble = _resolve_device_spec(args).startswith("ble:")
    client, transport = build_service_client(args)
    try:
        info = client.info(timeout=args.timeout if ble else min(args.timeout, 1.0))
    except (TimeoutError, TransportError) as exc:
        log.debug("service INFO probe failed: %s", exc)
        transport.close()
        if ble:
            raise
        client, transport = build_service_client(args)
        try:
            info = _service_enter(client, transport, entry_timeout=entry_timeout)
        except Exception:
            transport.close()
            raise
    else:
        print("Service mode already active.")
    return client, transport, info


def _prepare_service_command(args, default_timeout=None):
    if args.timeout is None:
        args.timeout = default_timeout or (30.0 if args.service_cmd in ("enter", "diagnostics") else 5.0)
    if args.service_cmd == "flash":
        target = resolve_target_from_args(args)
        check_danger_ack(args, target)
        # Decide the signature policy once the running service reports its state.
        return prepare_payload(args, target, signatures=SignaturePolicy.IGNORE)
    return None


def cmd_service(args) -> int:
    default_timeout = args.timeout
    service_flash = _prepare_service_command(args)
    if args.service_cmd in ("enter", "flash") or getattr(args, "enter", False):
        entry_timeout = args.timeout if args.service_cmd == "enter" else 30.0
        client, transport, info = _connect_service_or_enter(
            args, entry_timeout=entry_timeout
        )
    else:
        client, transport = build_service_client(args)
        info = None
    try:
        if args.service_cmd == "session":
            _service_session(client, info, default_timeout)
        else:
            _run_service_command(client, args, service_flash, info)
        return 0
    finally:
        transport.close()


def _service_session(client, info, default_timeout) -> None:
    from as11_service import ServiceResponseError
    from as11_session import session_commands

    parser = argparse.ArgumentParser(prog="service", epilog="Use help COMMAND, or quit to disconnect.")
    _add_service_commands(parser, in_session=True)
    interactive = sys.stdin.isatty()
    if interactive:
        _print_service_identity(info or client.info(timeout=default_timeout or 5.0))
        print("Type help for commands or quit to disconnect.")

    for tokens in session_commands(parser, "service> ", fail_fast=not interactive):
        try:
            args = parser.parse_args(tokens)
            service_flash = _prepare_service_command(args, default_timeout)
            if _run_service_command(client, args, service_flash):
                break
        except SystemExit as exc:
            if exc.code == 0:
                continue
            if not interactive:
                raise
            if isinstance(exc.code, str):
                print(exc.code, file=sys.stderr)
        except (ServiceResponseError, ImageError, FileNotFoundError, IsADirectoryError, PermissionError) as exc:
            if not interactive:
                raise
            print(f"error: {exc}", file=sys.stderr)


def _run_service_command(client, args, service_flash, info=None) -> bool:
    """Run one command on the open transport and report whether it sent RESET."""
    if args.service_cmd == "info":
        info = client.info(timeout=args.timeout)
    if info is not None:
        _print_service_identity(info)
    if args.service_cmd in ("info", "enter"):
        if info.supports_diagnostics:
            _print_service_entry(client.entry_summary(timeout=args.timeout))
        return False

    if args.service_cmd == "diagnostics":
        info = client.info(timeout=args.timeout)
        report = client.diagnostics(full=args.full, timeout=args.timeout)
        if args.json:
            print(json.dumps({
                "service_version": ".".join(map(str, info.service_version)),
                "fgbl_build_id": info.fgbl_build_id,
                "diagnostics": asdict(report),
            }, indent=2))
        else:
            _print_service_identity(info)
            _print_service_entry(report)
            _print_service_checks(report.checks)
        return False

    if args.service_cmd == "security-info":
        _print_service_security(client.security_info(timeout=args.timeout))
        return False

    if args.service_cmd in ("enable-security", "disable-security"):
        if args.service_cmd == "enable-security":
            client.enable_security(timeout=args.timeout)
            print("FGBL protection requested for the next reset.")
        else:
            client.disable_security(timeout=args.timeout)
            print("OpenFGBL verified that FGBL protection is off.")
        client.reset(timeout=args.timeout)
        print("Reset requested. Verify protection with service security-info or _SBE after boot.")
        return True

    if args.service_cmd == "flash":
        from as11_service import MAX_WRITE_DATA

        target_region = service_flash.target
        device = read_service_bootloader(client, info, args.timeout, target_region)
        verify_service_update(device, service_flash, force=args.force)
        (service_target, _target_name, target_start, target_size,
         erase_size, program_size) = _service_storage("flash")
        _service_write(
            client, service_target, target_region.code,
            target_region.flash_start, target_region.size,
            service_flash.data,
            target_start=target_start,
            target_size=target_size,
            erase_size=erase_size,
            program_size=program_size,
            max_write_data=MAX_WRITE_DATA,
            timeout=args.timeout,
        )
        client.reset(timeout=args.timeout)
        time.sleep(0.1)
        print("Reset requested.")
        return True

    if args.service_cmd == "reset":
        client.reset(timeout=args.timeout)
        print("Reset requested.")
        return True

    if args.service_cmd == "ota-key":
        from as11_nor import OTA_KEY, NorFormatError
        from as11_service import TARGET_SPIN

        value = client.read(TARGET_SPIN, OTA_KEY.offset, OTA_KEY.size, timeout=args.timeout)
        try:
            text = OTA_KEY.hex_text(value)
        except NorFormatError as exc:
            raise SystemExit(str(exc)) from exc
        path = Path(args.file)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="ascii")
        print(f"Saved OTA key to {args.file}")
        return False

    if args.service_cmd == "read-rtc-bkp":
        from as11_service import RTC_BKP_COUNT, TARGET_RTCB

        start = 0 if args.index is None else args.index
        count = RTC_BKP_COUNT if args.index is None else 1
        data = client.read(TARGET_RTCB, start * 4, count * 4, timeout=args.timeout)
        for position in range(count):
            value = int.from_bytes(data[position * 4:position * 4 + 4], "little")
            print(f"BKP{start + position}R: 0x{value:08X}")
        return False

    if args.service_cmd == "write-rtc-bkp":
        from as11_service import TARGET_RTCB

        client.write(TARGET_RTCB, args.index * 4, args.value.to_bytes(4, "little"), timeout=args.timeout)
        print(f"BKP{args.index}R: 0x{args.value:08X}")
        return False

    if args.service_cmd in ("read-flash", "read-nor", "read-bkpsram", "read-sram"):
        (target, target_name, offset, length, _target_start, _target_size,
         _erase_size, _program_size) = _service_range(
            args.service_cmd.removeprefix("read-"), args.selection, read=True
        )
        _service_read_to_file(
            client, target, target_name, offset, length,
            Path(args.file), timeout=args.timeout,
        )
        return False

    if args.service_cmd in ("write-flash", "write-nor", "write-bkpsram", "write-sram"):
        from as11_service import MAX_WRITE_DATA

        (target, target_name, offset, length, target_start, target_size,
         erase_size, program_size) = _service_range(
            args.service_cmd.removeprefix("write-"), args.selection
        )

        _service_write(
            client, target, target_name, offset, length,
            Path(args.file), target_start=target_start,
            target_size=target_size, erase_size=erase_size,
            program_size=program_size,
            max_write_data=MAX_WRITE_DATA,
            timeout=args.timeout,
        )
        return False

    raise SystemExit(f"unknown service command {args.service_cmd!r}")


def _print_service_identity(info) -> None:
    version = ".".join(str(part) for part in info.service_version)
    print(f"Service: {version}")
    print(f"FGBL:    {info.fgbl_build_id}")


_ENTRY_REASONS = {
    0: "Unknown", 3: "Installed image check failed", 5: "Manual", 7: "Flash read failed",
    8: "Watchdog setup failed", 9: "OTA installation failed", 10: "Flash protection failed",
    11: "Boot limit reached", 12: "Supply monitor failed", 13: "Clock setup failed",
}
_DIAGNOSTIC_TARGETS = ("Unknown", "FGBL", "CONF", "APPL", "APCX", "FGCB")
_DIAGNOSTIC_OPERATIONS = (
    "Unknown", "Image check", "Preparation", "Erase", "Programming", "Verification",
    "Supply monitoring", "Clock setup", "APPL handoff", "Watchdog setup", "Flash protection",
)
_DIAGNOSTIC_ERRORS = (
    "Unknown", "CRC mismatch", "Invalid signature", "Read failure", "Not writable", "Erase failure",
    "Write failure", "Read-back mismatch", "Timeout", "Setup failure", "Staged sector changed",
)
_CHECK_RESULTS = ("Not checked", "OK", "Invalid", "Read error", "Not required", "N/A", "Malformed")
_RESET_FLAGS = {
    17: "CPU", 19: "D1", 20: "D2", 21: "Brownout", 22: "Pin", 23: "Power-on",
    24: "Software", 26: "IWDG1", 28: "WWDG1", 30: "Low power",
}


def _diagnostic_label(code: int, labels: tuple[str, ...]) -> str:
    return labels[code] if code < len(labels) else f"Unknown ({code})"


def _diagnostic_count(value: int, limit: int = 0xFFFF) -> str:
    return f"{value}+" if value == limit else str(value)


def _diagnostic_event(event) -> str:
    parts = []
    if event.operation:
        parts.append(_diagnostic_label(event.operation, _DIAGNOSTIC_OPERATIONS))
    if event.region:
        parts.append(_diagnostic_label(event.region, _DIAGNOSTIC_TARGETS))
    if event.address:
        parts.append(f"at 0x{event.address:08X}")
    if event.error:
        error = _diagnostic_label(event.error, _DIAGNOSTIC_ERRORS)
        parts.append(f"({error})" if parts else error)
    return " ".join(parts)


def _print_service_entry(report) -> None:
    print(f"Entry:   {report.reason} ({_ENTRY_REASONS.get(report.reason, 'Unknown')})")
    if report.target:
        print(f"Target:  {_diagnostic_label(report.target, _DIAGNOSTIC_TARGETS)}")
    if failure := _diagnostic_event(report.failure):
        print(f"Failure: {failure}")
    if report.retry_result:
        result = _diagnostic_label(report.retry_result, ("None", "Successful", "Failed", "Interrupted"))
        print(f"Retry:   {_diagnostic_event(report.retry)}")
        print(f"         Result: {result}")
    if report.nor_retries:
        print(f"NOR CRC retries at boot: {_diagnostic_count(report.nor_retries)} "
              f"({_diagnostic_count(report.nor_recovered)} recovered)")


def _print_service_checks(checks) -> None:
    def show(name, value):
        print(f"  {name + ':':23s} {value}")

    flags = checks.reset_flags
    if flags != 0xFFFFFFFF or checks.boot_count != 0xFFFFFFFF:
        print("\nBoot")
    if flags != 0xFFFFFFFF:
        labels = [label for bit, label in _RESET_FLAGS.items() if flags & (1 << bit)]
        show("Reset flags", f"0x{flags:08X}" + (f" ({', '.join(labels)})" if labels else ""))
    if checks.boot_count != 0xFFFFFFFF:
        show("Boot counter", checks.boot_count)

    print("\nInstalled firmware")
    print(f"  {'Region':12s} {'CRC16':18s} RSA")
    for region, code in checks.crc.items():
        crc = _diagnostic_label(code, _CHECK_RESULTS)
        rsa = _diagnostic_label(checks.rsa[region], _CHECK_RESULTS)
        print(f"  {region:12s} {crc:18s} {rsa}")

    print("\nHardware")
    show("CPU clock", _diagnostic_label(checks.cpu, ("Unknown", "HSI 64 MHz", "PLL1P 200 MHz")))
    show("FDCAN clock", _diagnostic_label(checks.fdcan, (
        "Unknown", "HSE", "PLL1Q from HSE", "PLL1Q from HSI", "PLL2Q from HSI",
    )))
    show("FDCAN init failures", _diagnostic_count(checks.init_failures, 255))
    if checks.first_timeout:
        show("First FDCAN timeout", _diagnostic_label(checks.first_timeout, (
            "None", "Leave clock stop", "Enter INIT", "Enable configuration", "Leave INIT", "Transmit",
        )))
    voltage = "Unavailable" if checks.supply_adc == 0xFFFF else f"{checks.supply_adc * 22 / 2199:.1f} V"
    show("Supply voltage", voltage)
    show("Write readiness", _diagnostic_label(checks.write_gate, (
        "Unknown", "Ready", "Flash timing unconfirmed", "Voltage scaling unconfirmed",
        "Low supply", "ADC unavailable", "Waiting for stable supply",
    )))
    sectors = [str(i) for i in range(16) if checks.failed_sectors & (1 << i)]
    show("Failed flash sectors", ", ".join(sectors) or "None")

    print("\nExternal storage")
    show("NOR JEDEC ID", bytes(checks.jedec).hex(" ").upper() if any(checks.jedec) else "Unavailable")
    show("Upgrade volume", _diagnostic_label(checks.volume, _CHECK_RESULTS))
    file_status = {1: "Present", 2: "Missing"}.get(checks.file, _diagnostic_label(checks.file, _CHECK_RESULTS))
    show("Upgrade file", file_status)
    if checks.container:
        show("Staged container", f"{checks.container:04d}")
    if checks.staged_target:
        show("Staged target", _diagnostic_label(checks.staged_target, _DIAGNOSTIC_TARGETS))
    integrity = "Container integrity"
    if checks.container == 5 and (checks.remaining == 2 or checks.integrity in (1, 2)):
        integrity = "Container CRC32"
    elif checks.container == 6 and checks.integrity in (1, 2, 4):
        integrity = "Container RSA-PSS"
    result = _diagnostic_label(checks.integrity, _CHECK_RESULTS)
    if checks.remaining == 2:
        result += " (use --full)"
    show(integrity, result)
    if checks.scan_retries:
        show("NOR CRC retries", f"{_diagnostic_count(checks.scan_retries)} "
             f"({_diagnostic_count(checks.scan_recovered)} recovered)")
    show("OTA pending", _diagnostic_label(checks.pending, ("Unknown", "No", "Yes")))


def _print_service_security(info) -> None:
    state = {True: "yes", False: "no", None: "unknown"}
    print(f"SECURITY enabled:        {state[info.security_enabled]}")
    print(f"FGBL protected:          {state[info.fgbl_secure]}")
    if info.fgbl_replacement is not None:
        requirement = {True: "required", False: "not required", None: "unknown"}
        print(f"FGBL signature:          {requirement[info.fgbl_signature_required]}")
        print(f"CONF/APPL signatures:    {requirement[info.apcx_signatures_required]}")
    elif info.policy is None:
        print(f"Boot signatures enforced: {state[info.boot_signatures_enforced]}")
    else:
        print(f"CONF/APPL signatures:    {'required' if info.apcx_signatures_required else 'not required'}")
    print(f"OTA0006 signature:       {info.ota0006_signature_policy.replace('_', ' ')}")
    replacement = info.fgbl_replacement or openfgbl_replacement(info.policy)
    if replacement is None:
        digest = info.public_key_sha256
        print(f"Public key SHA-256:      {digest.hex() if digest is not None else 'unavailable'}")
        return
    print("Bootloader replacement:")
    for fmt, status in zip(("0005", "0006"), replacement):
        print(f"  OTA {fmt}:              {status}")
    print("Trusted keys:" if info.public_key_digests else "Trusted keys:            none")
    for index, digest in enumerate(info.public_key_digests):
        print(f"  [{index}] SKF 0x{fgbl_skf(digest):08x}{' (primary)' if index == 0 else ''}")
        print(f"      SHA-256 {digest.hex()}")


def _service_enter(client, transport, *, entry_timeout: float):
    from as11_can_common import CanTxBufferFull

    if not hasattr(client, "raw_can"):
        return client.enter(timeout=entry_timeout + 5.0)

    request = build_request(
        "ResetDevice", {"type": "Fast"},
        int(time.time() * 1000) & 0x7FFFFFFF,
    )
    try:
        transport.send_payload(request)
    except CanTxBufferFull:
        pass
    else:
        print("ResetDevice(Fast) sent.")

    burst_frame = b"\x00" * 8
    def burst(duration):
        deadline = time.monotonic() + duration
        while time.monotonic() < deadline:
            try:
                client.raw_can.send_frame(
                    0x7FF, burst_frame, extended=False, remote=False
                )
            except CanTxBufferFull:
                time.sleep(0.001)
                continue
            time.sleep(0.0005)

    print(f"CAN entry burst (up to {entry_timeout:g} s)...")
    return client.info_during_activity(burst, timeout=entry_timeout)


def _service_read_to_file(client, target: int, target_name: str,
                          offset: int, length: int, output: Path, *,
                          timeout: float) -> None:
    done = 0
    started = time.monotonic()
    next_report = started + 1.0

    print(
        f"\rREAD {target_name}: 0/{length} bytes (  0.0%, 0 B/s)",
        end="",
        file=sys.stderr,
        flush=True,
    )

    with output.open("wb") as stream:
        for chunk in client.iter_read(
                target, offset, length, timeout=timeout):
            stream.write(chunk)
            done += len(chunk)
            now = time.monotonic()
            if done == length or now >= next_report:
                elapsed = max(now - started, 0.001)
                print(
                    f"\rREAD {target_name}: {done}/{length} bytes "
                    f"({done * 100.0 / length:5.1f}%, "
                    f"{done / elapsed:.0f} B/s)",
                    end="" if done != length else "\n",
                    file=sys.stderr,
                    flush=True,
                )
                next_report = now + 1.0

    elapsed = max(time.monotonic() - started, 0.001)
    print(
        f"Saved {length} bytes from {target_name} "
        f"0x{offset:08X} to {output} ({length / elapsed:.0f} B/s)"
    )


def _service_write(client, target: int, target_name: str,
                   offset: int, length: int, input_source: Path | bytes, *,
                   target_start: int, target_size: int,
                   erase_size: int, program_size: int,
                   max_write_data: int, timeout: float) -> None:
    if isinstance(input_source, bytes):
        input_size = len(input_source)
        input_label = "firmware image"
        stream = io.BytesIO(input_source)
    else:
        if not input_source.is_file():
            raise SystemExit(f"write input is not a file: {input_source}")
        input_size = input_source.stat().st_size
        input_label = str(input_source)
        stream = input_source.open("rb")
    if input_size == length:
        input_offset = 0
    elif input_size == target_size:
        input_offset = offset - target_start
    else:
        raise SystemExit(
            f"{target_name} write requires a {length}-byte range image or a "
            f"{target_size}-byte complete target image; {input_label} has "
            f"{input_size} bytes"
        )
    if erase_size and (offset % erase_size or length % erase_size):
        raise SystemExit(
            f"{target_name} write range must be aligned to the "
            f"{erase_size}-byte erase unit"
        )
    chunk_size = max_write_data - (max_write_data % program_size)
    if chunk_size <= 0:
        raise SystemExit(
            f"service write limit {max_write_data} is smaller than "
            f"the {target_name} program unit {program_size}"
        )

    done = 0
    started = time.monotonic()
    next_report = started
    unit_size = erase_size or length
    sector_count = length // unit_size
    status_width = 0

    def report_progress(detail: str, *, final: bool = False) -> None:
        nonlocal status_width
        elapsed = max(time.monotonic() - started, 0.001)
        line = (
            f"WRITE {target_name}: {done}/{length} bytes "
            f"({done * 100.0 / length:5.1f}%, {done / elapsed:.0f} B/s; "
            f"{detail})"
        )
        status_width = max(status_width, len(line))
        print(
            f"\r{line:<{status_width}}",
            end="\n" if final else "",
            file=sys.stderr,
            flush=True,
        )

    with stream:
        stream.seek(input_offset)
        for sector_relative in range(0, length, unit_size):
            sector_length = unit_size
            sector_offset = offset + sector_relative
            if erase_size:
                sector_index = sector_relative // unit_size + 1
                report_progress(
                    f"erasing sector {sector_index}/{sector_count}"
                )
                client.erase(
                    target, sector_offset, sector_length, timeout=timeout
                )
            sector_done = 0
            while sector_done < sector_length:
                write_length = min(chunk_size, sector_length - sector_done)
                if write_length % program_size:
                    raise SystemExit(
                        f"{target_name} write tail is not aligned to "
                        f"the {program_size}-byte program unit"
                    )
                data = stream.read(write_length)
                if len(data) != write_length:
                    raise SystemExit(
                        f"write input ended at "
                        f"{sector_relative + sector_done} bytes"
                    )
                client.write(
                    target, sector_offset + sector_done, data,
                    timeout=timeout,
                )
                sector_done += write_length
                done = sector_relative + sector_done
                now = time.monotonic()
                if now >= next_report or done == length:
                    report_progress("programming", final=done == length)
                    next_report = now + 1.0

    elapsed = max(time.monotonic() - started, 0.001)
    print(
        f"Wrote {length} bytes to {target_name} at 0x{offset:08X} "
        f"({length / elapsed:.0f} B/s)"
    )


def cmd_build(args) -> int:
    target = resolve_target_from_args(args)
    checked = prepare_payload(args, target)
    if _explicit_device_spec(args) and args.fg_security_fingerprint is None:
        log.warning("build runs offline and ignores the device selector. "
                    "Defaulting to --fg-security-fingerprint 0.")
    abc = _build_container(args, checked)
    out = Path(args.output)
    out.write_bytes(abc)
    print(f"Wrote {out} ({len(abc)} bytes, format {FORMAT_0005.decode('ascii')}, "
          f"target {target.code})")
    print_info(parse_container(abc))
    return 0


def cmd_info(args) -> int:
    try:
        info = inspect_container(read_file(args.file))
    except ValueError as exc:
        raise SystemExit(f"{args.file}: {exc}") from exc
    print_info(info, path=args.file)
    return 0


def reconstruct_image(data: bytes, info: dict, block: TargetRegion, base: bytes | None = None):
    """Place available segments in flash, retaining the FGBL needed to interpret the requested block."""
    if base is not None and len(base) != FULL_FLASH_SIZE:
        raise ValueError('--base must be a complete 2 MiB internal-flash image')
    target = target_for_container(info, base=base, layout=block.layout)
    if info['component'] != DEFAULT_COMPONENT_0005 or target is None:
        raise ValueError('firmware extraction requires a known PacificFG target; use --segment for raw data')
    image = bytearray(base) if base is not None else bytearray(b'\xff' * FULL_FLASH_SIZE)
    # A base supplies only the blocks outside the target. Gaps in the OTA stay erased.
    start = target.full_image_offset
    image[start:start + target.size] = b'\xff' * target.size
    end = min(len(data), info['container_size'])
    missing = []
    for seg in info['segments']:
        if not target.flash_start <= seg['flash_start'] <= seg['flash_end'] <= target.flash_end:
            raise ValueError(f"segment {seg['index']} is outside {target.code}")
        start = seg['flash_start'] - FLASH_BASE
        offset = seg['data_offset']
        length = min(seg['length'], max(0, end - offset))
        image[start:start + length] = data[offset:offset + length]
        if length < seg['length']:
            missing.append((seg['index'], seg['flash_start'] + length, seg['flash_end']))

    if "FGBL" in target.blocks:
        boot = as11_bootloader(as11_boot_id(image))
        if boot:
            target = replace(target, layout=boot.layout)
    block = replace(block, layout=target.layout)
    for index, first, last in missing:
        if first < block.flash_end and last > block.flash_start:
            raise ValueError(f"cannot extract {block.code}: missing data in segment {index}")
    return image, target, block


def extract_firmware(data: bytes, info: dict, block: TargetRegion, base: bytes | None = None) -> bytes:
    image, _, block = reconstruct_image(data, info, block, base)
    start = block.full_image_offset
    return bytes(image[start:start + block.size])


def cmd_extract(args) -> int:
    data, info = read_container(args.file)
    if not info['magic_ok'] or not info['segment_table_ok']:
        raise SystemExit('cannot extract: invalid or truncated container/segment table')
    if info['segment_table_size'] + info['segment_data_expected_size'] != info['expected_payload_len']:
        raise SystemExit('cannot extract: segment lengths do not match declared payload size')
    if any(paths_alias(args.output, path) for path in (args.file, args.base) if path):
        raise SystemExit('output must differ from the input container and base image')
    for name in ('descriptor', 'payload'):
        if name == 'payload' and info['file_size'] < info['container_size']:
            print('Warning: incomplete container; payload CRC cannot be verified.', file=sys.stderr)
            continue
        if not info[name + '_crc_ok']:
            print(f'Warning: {name} CRC mismatch; extracting unchanged bytes.', file=sys.stderr)

    if args.segment is not None:
        if args.base:
            raise SystemExit('--base applies to firmware reconstruction, not --segment')
        if not 0 <= args.segment < info['segment_count']:
            raise SystemExit(f"segment index must be 0..{info['segment_count'] - 1}")
        seg = info['segments'][args.segment]
        if seg['data_offset'] + seg['length'] > min(len(data), info['container_size']):
            raise SystemExit(f'cannot extract segment {args.segment}: missing data')
        payload = data[seg['data_offset']:seg['data_offset'] + seg['length']]
        label = f"segment {args.segment}, destination 0x{seg['flash_start']:08X}"
    else:
        block = resolve_block(args.block or 'full')
        base = Path(args.base).read_bytes() if args.base else None
        try:
            image, target, block = reconstruct_image(data, info, block, base)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        start = block.full_image_offset
        payload = bytes(image[start:start + block.size])
        label = f'{block.code}, 0x{block.flash_start:08X}..0x{block.flash_end:08X}'
        print('OTA gaps: filled with 0xFF')
        print(f"Outside {info['code']}: " + (f'kept from {args.base}' if args.base else 'filled with 0xFF'))
        bid = as11_boot_id(image)
        verifier = Air11Verifier(bid, fgbl=image, layout=block.layout)
        for name, off, size in regions_in_payload(block):
            if base is None and name not in target.blocks:
                print(f'  {name}: absent from OTA, filled with 0xFF')
                continue
            if name == "FGBL" and not as11_has_fgbl(payload):
                print("  FGBL: unavailable")
                continue
            result = verifier.check(name, payload[off:off + size])
            print(f"  {name}: {result}")
    write_output(args.output, payload, overwrite=args.overwrite)
    print(f'Wrote {args.output} ({len(payload)} bytes; {label})')
    if info['trailing_size']:
        print(f"Excluded {info['trailing_size']} trailing bytes outside the container")
    return 0


def read_container(path: str) -> tuple[bytes, dict]:
    data = read_file(path)
    try:
        return data, parse_container(data)
    except ValueError as exc:
        raise SystemExit(f"{path}: {exc}") from exc


def detect_compatibility_fingerprints(t: Transport, target: TargetRegion,
                                      device_id: str | None) -> dict[str, int]:
    """Use the APPL preset, or a known BID for bootloader-only updates."""
    print("[auto] querying device firmware version...")
    detected = normalize_version(fetch_firmware_identifier(t, "ApplicationIdentifier"))
    if detected in COMPATIBILITY_FINGERPRINT_PRESETS:
        print(f"[auto] device reports {detected}; using matching preset")
        return COMPATIBILITY_FINGERPRINT_PRESETS[detected]

    if target.code == "FGBL":
        fingerprint = AS11_OTA_FGBL_COMPATIBILITY_FINGERPRINTS.get(device_id)
        if fingerprint is None:
            raise SystemExit(
                f"no FGBL/APPL fingerprint for application {detected!r} "
                f"or bootloader {device_id!r}; pass --fgbl-appl-fingerprint explicitly")
        print(f"[auto] bootloader {device_id}; using FGBL/APPL fingerprint 0x{fingerprint:08X}")
        return {"fgbl_appl_compatibility_fingerprint": fingerprint}

    if detected is None:
        raise SystemExit(
            "auto-detect failed: device didn't return ApplicationIdentifier. "
            "Pass --fingerprint-preset or explicit compatibility fingerprints.")
    known = ", ".join(sorted(COMPATIBILITY_FINGERPRINT_PRESETS))
    raise SystemExit(
        f"device reports firmware {detected!r} which isn't in "
        f"the compatibility presets ({known}). Pass explicit "
        "compatibility fingerprints or add a reviewed preset; see "
        "docs/as11/ota_protocol.md.")


def _upload_kwargs_from_args(args, *, apply_mode: ApplyMode) -> dict:
    """Build the keyword arguments for transfer_container()."""
    if apply_mode == APPLY_AUTHENTICATED:
        key = parse_key(getattr(args, "key", None),
                        getattr(args, "key_file", None),
                        stored_key=stored_ota_key_for_device(args))
    else:
        key = b""   # unused downstream; phase_apply guards on mode
    return dict(
        apply_mode=apply_mode,
        reset_settings=bool(getattr(args, "reset_settings", False)),
        key=key,
        verify_timeout=args.verify_timeout,
    )


def parse_sha256_arg(value: str, option: str) -> tuple[str, bytes]:
    clean = (value or "").strip()
    if re.fullmatch(r"[0-9A-Fa-f]{64}", clean) is None:
        raise SystemExit(f"{option} must be exactly 64 hex chars")
    raw = bytes.fromhex(clean)
    return clean.upper(), raw


def apply_input(args) -> tuple[str, bytes, CheckedPayload | None]:
    has_abc_file = bool(getattr(args, "file", None))
    has_hash = bool(getattr(args, "hash", None))
    if has_abc_file == has_hash:
        raise SystemExit("pass either an .abc file or --hash")
    if has_hash:
        if args.force:
            raise SystemExit("apply --force requires an .abc file")
        return (*parse_sha256_arg(args.hash, "--hash"), None)

    data, info = read_container(args.file)
    checked = validate_container(data, info, args.file, force=args.force)
    digest = info["file_sha256"]
    return digest.hex().upper(), digest, checked


def _apply_kwargs_from_args(args, *, apply_mode: ApplyMode) -> dict:
    authentication = None
    if apply_mode == APPLY_AUTHENTICATED:
        if getattr(args, "authentication", None):
            if getattr(args, "key", None) or getattr(args, "key_file", None):
                raise SystemExit(
                    "--authentication cannot be combined with --key or --key-file")
            authentication, _ = parse_sha256_arg(
                args.authentication, "--authentication")
            key = b""
        else:
            key = parse_key(getattr(args, "key", None),
                            getattr(args, "key_file", None),
                            stored_key=stored_ota_key_for_device(args))
    else:
        key = b""
    return dict(
        mode=apply_mode,
        key=key,
        authentication=authentication,
        reset_settings=bool(getattr(args, "reset_settings", False)),
        timeout=LONG_RPC_TIMEOUT,
    )


def cmd_apply(args) -> int:
    file_hash, file_hash_bytes, checked = apply_input(args)
    if checked is not None:
        print(f"SHA256:        {file_hash}")
    apply_mode = resolved_apply_mode_for_command(args)
    kwargs = _apply_kwargs_from_args(args, apply_mode=apply_mode)

    t = build_transport_for_flash(args)
    with t:
        if checked is not None:
            device = read_rpc_bootloader(t, checked.target)
            verify_device_update(device, checked, force=args.force)
        phase_apply(t,
                    file_hash=file_hash,
                    file_hash_bytes=file_hash_bytes,
                    **kwargs)
    return 0


def validate_container(data: bytes, info: dict, path: str, *, force: bool) -> CheckedPayload:
    """Check a local OTA file before opening a transport."""
    if not info["magic_ok"]:
        raise SystemExit(f"{path}: bad magic {info['magic']!r}, expected {MAGIC!r}")
    if info["file_size"] < info["container_size"]:
        raise SystemExit(f"{path}: incomplete OTA container, missing {info['container_size'] - info['file_size']} bytes")
    try:
        checked = container_payload(data, info)
    except (ValueError, ImageError) as exc:
        raise SystemExit(f"{path}: {exc}") from exc

    def warn_or_fail(message: str) -> None:
        if not force:
            raise SystemExit(f"{path}: {message} (use --force to treat this check as a warning)")
        log.warning("ignoring: %s (--force)", message)

    if info["marker"] != 1:
        warn_or_fail(f"0005 descriptor marker={info['marker']} (verifier requires 1)")
    if info["segment_data_size"] != checked.target.size:
        warn_or_fail(f"0005 segment data totals {info['segment_data_size']} bytes, "
                     f"but {checked.target.code} target size is {checked.target.size} bytes")
    if not info["payload_len_ok"]:
        warn_or_fail("descriptor rest length field doesn't match actual payload size")
    if not info["payload_crc_ok"]:
        warn_or_fail("descriptor rest CRC mismatch")
    if not info["descriptor_crc_ok"]:
        warn_or_fail("descriptor CRC mismatch")
    require_integrity(checked.checks, label=path, allow_crc_mismatch=force)
    for name, result in checked.checks.items():
        if result.crc and not result.crc[2]:
            log.warning("--force: %s CRC16 mismatch (%s)", name, result)
        elif result.signature_errors:
            log.warning("%s: %s", name, result)
    return checked


def report_dry_run(checked: CheckedPayload) -> None:
    print("dry-run: device not contacted")
    if "FGBL" in checked.checks:
        print("Device checks pending: installed bootloader ID, flash layout and support for bootloader updates in OTA!0005.")
        if checked.target.code == "FGBL":
            print("The installed CONF and APPL are unavailable for verification.")
    else:
        print("Device checks pending: installed bootloader ID, flash layout and required signing key (SKF).")


def report_flash_container(args, target: TargetRegion, abc: bytes) -> None:
    print(f"Built {FORMAT_0005.decode('ascii')} container for {target.code}  "
          f"({target.flash_start:#010x}..{target.flash_end:#010x}, "
          f"{len(abc)} bytes)")
    if args.save_abc:
        Path(args.save_abc).write_bytes(abc)
        print(f"Saved built container to {args.save_abc}")


def run_upload(args, checked: CheckedPayload, *, apply_mode: ApplyMode, abc: bytes | None = None) -> int:
    upload_kwargs = _upload_kwargs_from_args(args, apply_mode=apply_mode)
    t = build_transport_for_flash(args)
    try:
        device = read_rpc_bootloader(t, checked.target)
        verify_device_update(device, checked, force=args.force)
        if abc is None:
            abc = _build_container(args, checked, transport=t, device=device)
            report_flash_container(args, checked.target, abc)
        return transfer_container(t, abc, **upload_kwargs)
    finally:
        t.close()


def cmd_upload(args) -> int:
    apply_mode = resolve_apply_mode(args)
    abc, info = read_container(args.file)
    checked = validate_container(abc, info, args.file, force=args.force)
    if args.dry_run:
        print_info({**info, "checks": checked.checks}, path=args.file)
        report_dry_run(checked)
        return 0

    return run_upload(args, checked, apply_mode=apply_mode, abc=abc)


def cmd_flash(args) -> int:
    target = resolve_target_from_args(args)
    check_danger_ack(args, target)
    checked = prepare_payload(args, target)
    apply_mode = resolved_apply_mode_for_command(args)
    if not args.dry_run:
        return run_upload(args, checked, apply_mode=apply_mode)

    abc = _build_container(args, checked)
    if abc is None:
        print(f"Checked {target.code} input. Building the container needs device compatibility "
              "fingerprints or an explicit --fingerprint-preset.")
    else:
        if args.fg_security_fingerprint is None:
            print("Using 0 for the FG security fingerprint offline. Flashing reads it from the device.")
        report_flash_container(args, checked.target, abc)
        print_info(parse_container(abc))
    report_dry_run(checked)
    if abc is None and args.save_abc:
        raise SystemExit("cannot save an .abc without compatibility fingerprints")
    return 0


def _add_input_args(p: argparse.ArgumentParser) -> None:
    """Firmware sources. Their combination determines the OTA target."""
    p.add_argument("--fgbl", metavar="PATH",
                   help="FGBL source: raw region or full 2 MiB image")
    p.add_argument("--conf", metavar="PATH",
                   help="CONF source: raw region or full 2 MiB image")
    p.add_argument("--appl", metavar="PATH",
                   help="APPL source: raw region or full 2 MiB image")
    p.add_argument("-f", "--full", metavar="PATH",
                   help="complete 2 MiB internal image or raw 1920 KiB APCX")


def _add_build_args(p: argparse.ArgumentParser) -> None:
    """Descriptor and image-validation options."""
    # 0005 descriptor knobs
    p.add_argument("--fingerprint-preset", default="auto",
                   choices=(["auto"] +
                            sorted(COMPATIBILITY_FINGERPRINT_PRESETS) +
                            ["none"]),
                   help="fill compatibility fingerprints from a known firmware "
                        "preset (default: auto). With `auto`, `flash` queries "
                        "the device's ApplicationIdentifier and matches it to "
                        "the preset table; `build` requires an explicit version.")
    p.add_argument("--conf-appl-fingerprint", type=parse_u32,
                   dest="conf_appl_compatibility_fingerprint", metavar="U32",
                   help="override the CONF/APPL compatibility fingerprint")
    p.add_argument("--fgbl-appl-fingerprint", type=parse_u32,
                   dest="fgbl_appl_compatibility_fingerprint", metavar="U32",
                   help="override the FGBL/APPL compatibility fingerprint")
    p.add_argument("--fg-security-fingerprint", type=parse_u32, default=None, metavar="U32",
                   help="select the FGBL public-key digest by its _SKF value; "
                        "flash reads it from the device, while offline build "
                        "defaults to 0 (FGBL 1.1 only)")
    p.add_argument("--fix-crc", action="store_true",
                   help="recompute and patch CRC16-CCITT footers in memory "
                        "before building (for hand-edited payloads where "
                        "the patcher didn't fix up footers)")


def _add_upload_args(p: argparse.ArgumentParser) -> None:
    """Upload + apply options."""
    p.add_argument("--apply", action="store_true",
                   help="after CheckUpgradeFile succeeds, call "
                        "ApplyAuthenticatedUpgrade (uses --key, "
                        "AS11_OTA_KEY, or stored BLE otaKey)")
    p.add_argument("--apply-authenticated", action="store_true",
                   help="synonym for --apply")
    p.add_argument("--apply-plain", action="store_true",
                   help="after CheckUpgradeFile succeeds, call "
                        "unauthenticated ApplyUpgrade.")
    p.add_argument("--reset-settings", action="store_true",
                   help="send resetSettingsToDefault=true with plain ApplyUpgrade "
                        "(default sends false to preserve settings)")
    p.add_argument("--key", metavar="HEX64",
                   help="K_ota as 64 hex chars")
    p.add_argument("--key-file", metavar="PATH",
                   help="K_ota as a 32-byte binary file or a hex-text file")
    p.add_argument("--verify-timeout", type=float, default=LONG_RPC_TIMEOUT,
                   metavar="SECONDS",
                   help=(f"timeout for CheckUpgradeFile and Apply* "
                         f"(default: {int(LONG_RPC_TIMEOUT)}). "
                         f"The device drains NOR staging before replying."))
    p.add_argument("--dry-run", action="store_true",
                   help="validate the container and print the plan; "
                        "do not contact the device")


def _add_apply_args(p: argparse.ArgumentParser) -> None:
    """Apply-only options."""
    p.add_argument("--apply", action="store_true",
                   help="call ApplyAuthenticatedUpgrade (uses --key, "
                        "AS11_OTA_KEY, or stored BLE otaKey)")
    p.add_argument("--apply-authenticated", action="store_true",
                   help="synonym for --apply")
    p.add_argument("--apply-plain", action="store_true",
                   help="call unauthenticated ApplyUpgrade")
    p.add_argument("--reset-settings", action="store_true",
                   help="send resetSettingsToDefault=true with plain ApplyUpgrade "
                        "(default sends false to preserve settings)")
    p.add_argument("--key", metavar="HEX64",
                   help="K_ota as 64 hex chars")
    p.add_argument("--key-file", metavar="PATH",
                   help="K_ota as a 32-byte binary file or a hex-text file")
    p.add_argument("--authentication", metavar="HEX64",
                   help="precomputed ApplyAuthenticatedUpgrade authentication; "
                        "implies authenticated apply")


def _add_debug_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument("--debug", action="store_true", default=argparse.SUPPRESS,
                   help="verbose transport-level packet logging")


def _add_device_args(p: argparse.ArgumentParser, *, show_help: bool = True) -> None:
    """Device-selection args, matching as11_config.py conventions."""
    suppr = argparse.SUPPRESS
    _add_debug_arg(p)
    g = p.add_argument_group("device selection")
    g.add_argument("-d", "--device", default=suppr,
                   help=("device spec: ble:<address|alias>, can:<port>, tcp:<host>[:<port>] "
                         "(env: AS11_DEVICE). BLE service also accepts the advertised OpenFGBL name.")
                   if show_help else suppr)
    g.add_argument("--addr", default=suppr,
                   help=("BLE target (compat for -d ble:<x>)"
                         if show_help else suppr))
    g.add_argument("-p", "--port", default=suppr,
                   help=("CAN target (compat for -d can:<x>)" if show_help else suppr))
    if _can_transport is not None:
        _can_transport.add_args(p, show_help=show_help)
    if _aircannect_transport is not None:
        _aircannect_transport.add_args(p)


def _service_u32(text: str) -> int:
    try:
        value = int(text.replace("_", ""), 0)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid integer {text!r}") from exc
    if not 0 <= value <= 0xFFFFFFFF:
        raise argparse.ArgumentTypeError("value must be in range 0..0xffffffff")
    return value


def _service_length(text: str) -> int:
    value = _service_u32(text)
    if value == 0:
        raise argparse.ArgumentTypeError("length must be positive")
    return value


def _service_bkp_index(text: str) -> int:
    match = re.fullmatch(r"BKP(\d{1,2})R", text, re.IGNORECASE)
    index = int(match.group(1)) if match else _service_u32(text)
    from as11_service import RTC_BKP_COUNT
    if index >= RTC_BKP_COUNT:
        raise argparse.ArgumentTypeError(f"backup register index must be 0..{RTC_BKP_COUNT - 1}")
    return index


def _service_block_size(text: str) -> int:
    try:
        value = int(text, 0)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid block size {text!r}") from exc
    if not 0 <= value <= 0xFF:
        raise argparse.ArgumentTypeError("block size must be in range 0..255")
    return value


def _service_timeout(text: str) -> float:
    try:
        value = float(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid timeout {text!r}") from exc
    if value <= 0:
        raise argparse.ArgumentTypeError("timeout must be positive")
    return value


def _add_service_link_args(p: argparse.ArgumentParser, *, defaults: bool,
                           timeout_help: str =
                           "service response timeout (default: 5)") -> None:
    p.add_argument(
        "--timeout", type=_service_timeout,
        default=None if defaults else argparse.SUPPRESS,
        metavar="SECONDS", help=timeout_help,
    )
    p.add_argument(
        "--block-size", type=_service_block_size,
        default=None if defaults else argparse.SUPPRESS,
        metavar="FRAMES",
        help="direct CAN receive block size, 0 for unlimited (default: 255)",
    )
    p.add_argument(
        "--key-file", dest="service_key_file", metavar="PATH",
        default=None if defaults else argparse.SUPPRESS,
        help="OpenFGBL BLE client X25519 private key (PEM), overrides the device's serviceKeyFile",
    )


def _add_service_commands(parser, *, in_session=False):
    commands = parser.add_subparsers(dest="service_cmd", required=True)

    def command(name, *, enter=False, timeout_help="service response timeout (default: 5)", **options):
        sub = commands.add_parser(name, **options)
        if in_session:
            sub.add_argument("--timeout", type=_service_timeout, metavar="SECONDS", help=timeout_help)
        else:
            _add_device_args(sub, show_help=False)
            _add_service_link_args(sub, defaults=False, timeout_help=timeout_help)
            if enter:
                sub.add_argument("--enter", action="store_true", help="enter service mode first, as service enter does")
        return sub

    if not in_session:
        command("session", enter=True, help="run service commands on one connection",
                description="Enter service commands without the service prefix. Use help or quit at the prompt.",
                timeout_help="default response timeout for commands in this session")
        command("enter", help="enter service mode during reset or connect to an active BLE service",
                timeout_help="CAN entry window (default: 30)")
    command("info", help="show service identity and entry reason")
    p_s_diag = command("diagnostics", help="report service entry details and run read-only checks",
                       timeout_help="diagnostic scan timeout (default: 30)")
    p_s_diag.add_argument("--full", action="store_true", help="also scan the staged OTA payload on OpenFGBL")
    p_s_diag.add_argument("--json", action="store_true", help="print the report as JSON with numeric codes")

    command("security-info", help="show flash protection and firmware signature requirements")
    for name, summary, description in (
            ("enable-security", "request FGBL protection and reset",
             "Request FGBL protection and reset the device. Removing protection may require erasing flash."),
            ("disable-security", "remove OpenFGBL protection and reset",
             "Remove OpenFGBL protection and reset the device after verification.")):
        p_s_change = command(name, enter=True, help=summary, description=description, allow_abbrev=False)
        p_s_change.add_argument("--confirm-security-change", action="store_true", required=True,
                                help="confirm changing FGBL protection and resetting the device")

    command("reset", help="leave service mode and reset")
    p_s_flash = command("flash", help="program firmware and reset" if in_session else
                        "enter service mode, program firmware, and reset")
    _add_input_args(p_s_flash)
    p_s_flash.add_argument(
        "--block", metavar="NAME",
        help="select CONF, APPL, APCX, FGBL, or FGCB from the supplied "
             "firmware regions",
    )
    p_s_flash.add_argument(
        "--include-bootloader", action="store_true",
        help="include FGBL; with --full and no --block, select the complete "
             "FGCB target",
    )
    p_s_flash.add_argument(
        "--fix-crc", action="store_true",
        help="recompute and patch CRC16-CCITT footers in memory before "
             "programming",
    )
    p_s_flash.add_argument("--force", action="store_true", help=_FORCE_CRC_HELP)

    p_s_bkp_read = command("read-rtc-bkp", enter=True, help="show RTC backup register values")
    p_s_bkp_read.add_argument("index", nargs="?", type=_service_bkp_index,
                              metavar="INDEX", help="0..31 or BKP3R; omit to read all")

    p_s_bkp_write = command("write-rtc-bkp", help="write one RTC backup register")
    p_s_bkp_write.add_argument("index", type=_service_bkp_index, metavar="INDEX",
                               help="0..31 or BKP3R")
    p_s_bkp_write.add_argument("value", type=_service_u32, metavar="VALUE",
                               help="unsigned 32-bit value, decimal or 0x-prefixed hex")

    for name, selection_help in (
            ("read-flash", "optional REGION or absolute OFFSET LENGTH"),
            ("read-nor", "optional VOLUME (settings, datalog, upgrade, nor:N) or physical OFFSET LENGTH"),
            ("read-bkpsram", "optional OFFSET LENGTH"),
            ("read-sram", "optional absolute OFFSET LENGTH"),
            ("ota-key", None)):
        p_s_read = command(
            name, enter=True, help="save the device OTA key as hex" if name == "ota-key" else "read storage to a raw file"
        )
        p_s_read.add_argument("file", help="output file")
        if selection_help:
            p_s_read.add_argument(
                "selection", nargs="*", metavar="RANGE",
                help=f"{selection_help}; omit for the complete target",
            )

    for name, selection_help in (
            ("write-flash", "optional REGION or absolute OFFSET LENGTH"),
            ("write-nor", "optional physical OFFSET LENGTH"),
            ("write-bkpsram", "optional OFFSET LENGTH"),
            ("write-sram", "absolute OFFSET LENGTH")):
        p_s_write = command(
            name, help="write storage from a raw file"
        )
        p_s_write.add_argument("file", help="input file")
        p_s_write.add_argument(
            "selection", nargs=2 if name == "write-sram" else "*", metavar="RANGE",
            help=(selection_help if name == "write-sram" else
                  f"{selection_help}; omit for the complete target"),
        )


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")

    ap = argparse.ArgumentParser(
        description="Air11 firmware upgrade and service tool.")
    _add_device_args(ap)
    sub = ap.add_subparsers(dest="cmd", required=True)

    # targets
    p_t = sub.add_parser(
        "targets", help="list base firmware input combinations")
    _add_debug_arg(p_t)
    p_t.set_defaults(func=cmd_targets)

    # build
    p_b = sub.add_parser("build", help="build an .abc container locally")
    _add_debug_arg(p_b)
    _add_input_args(p_b)
    p_b.add_argument("--block", metavar="NAME",
                     help="select CONF, APPL, APCX, FGBL, or FGCB from the "
                          "supplied firmware regions")
    _add_build_args(p_b)
    p_b.add_argument("-o", "--output", required=True,
                     help="output .abc path")
    p_b.add_argument("--force", action="store_true",
                     help=_FORCE_CRC_HELP + ". Use --fix-crc to recalculate block checksums.")
    p_b.set_defaults(func=cmd_build)

    # info
    p_i = sub.add_parser("info", help="inspect an .abc container")
    _add_debug_arg(p_i)
    p_i.add_argument("file", help=".abc file to inspect")
    p_i.set_defaults(func=cmd_info)

    # extract
    p_e = sub.add_parser('extract', help='extract firmware or a raw segment from .abc')
    p_e.add_argument('file', help='.abc file to extract')
    p_e.add_argument('-o', '--output', required=True, help='output binary path')
    selection = p_e.add_mutually_exclusive_group()
    selection.add_argument('--block', help='output block: full (default), CONF, APPL, APCX or FGBL')
    selection.add_argument('--segment', type=int, help='extract one raw segment by its zero-based index')
    p_e.add_argument('--base', help='complete firmware image supplying blocks outside the OTA target')
    p_e.add_argument('--overwrite', action='store_true', help='replace an existing output file')
    p_e.set_defaults(func=cmd_extract)

    # upload
    p_u = sub.add_parser("upload",
                         help="push a pre-built .abc; CheckUpgradeFile only "
                              "unless an apply mode is selected")
    _add_device_args(p_u, show_help=False)
    p_u.add_argument("file", help=".abc file to upload")
    _add_upload_args(p_u)
    p_u.add_argument("--force", action="store_true", help=_FORCE_CONTAINER_HELP)
    p_u.set_defaults(func=cmd_upload)

    # apply only
    p_a = sub.add_parser("apply",
                         help="apply a previously uploaded and verified .abc")
    _add_device_args(p_a, show_help=False)
    p_a.add_argument("file", nargs="?", metavar="ABC",
                     help="matching .abc file; SHA-256 is computed locally")
    p_a.add_argument("--hash", metavar="HEX64",
                     help="SHA-256 reported by the earlier upload/flash run")
    p_a.add_argument("--force", action="store_true", help="with an .abc file, " + _FORCE_CONTAINER_HELP)
    _add_apply_args(p_a)
    p_a.set_defaults(func=cmd_apply)

    # flash (build + upload)
    p_f = sub.add_parser("flash",
                         help="build .abc from firmware and upload in one step; "
                               "applies by default (BLE authenticated, "
                              "CAN/TCP plain)")
    _add_device_args(p_f, show_help=False)
    _add_input_args(p_f)
    p_f.add_argument("--block", metavar="NAME",
                     help="select CONF, APPL, APCX, FGBL, or FGCB from the "
                          "supplied firmware regions")
    _add_build_args(p_f)
    p_f.add_argument("--include-bootloader", action="store_true",
                     help="include FGBL; with --full and no --block, select "
                          "the complete FGCB target")
    p_f.add_argument("--save-abc", metavar="PATH",
                     help="also write the built .abc to this path")
    _add_upload_args(p_f)
    p_f.add_argument("--force", action="store_true", help=_FORCE_OTA_HELP)
    p_f.set_defaults(func=cmd_flash)

    # Bootloader service mode
    p_s = sub.add_parser(
        "service", help="communicate with the bootloader service",
        description=("For BLE, enter OpenFGBL service on the device first. Use -d ble:<name> "
                     "with the advertised OpenFGBL name, address or alias. Press Start/Stop when prompted."),
    )
    _add_device_args(p_s, show_help=False)
    _add_service_link_args(p_s, defaults=True)
    _add_service_commands(p_s)
    p_s.set_defaults(func=cmd_service)

    args = ap.parse_args(argv)
    _explicit_device_spec(args)
    if getattr(args, "debug", False):
        logging.getLogger().setLevel(logging.DEBUG)

    validate_reset_settings(args)
    # apply-mode mutual exclusion is enforced inside resolve_apply_mode() now.

    return args.func(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\ninterrupted.", file=sys.stderr)
        sys.exit(130)
    except SystemExit:
        raise
    except argparse.ArgumentTypeError as e:
        print(f"\nerror: {e}", file=sys.stderr)
        sys.exit(2)
    except TimeoutError as e:
        print(f"\ntimeout: {e}", file=sys.stderr)
        sys.exit(1)
    except TransportError as e:
        print(f"\ntransport error: {e}", file=sys.stderr)
        sys.exit(1)
    except (OSError, ImageError) as e:
        print(f"\nerror: {e}", file=sys.stderr)
        sys.exit(1)
    except RuntimeError as e:
        if str(e).startswith("RPC error "):
            print(f"\n{e}", file=sys.stderr)
            sys.exit(1)
        raise
    except Exception as e:
        log.exception("fatal: %s", e)
        sys.exit(1)

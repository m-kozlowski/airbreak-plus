"""Build, decode and reconstruct Air11 OTA containers."""

from __future__ import annotations

import binascii
import hashlib
import re
import struct
from dataclasses import dataclass, field, replace

from .as11_firmware import (
    AS11_APCX_BLOCKS, AS11_BLOCK_NAMES, AS11_FLASH_BASE, AS11_FULL_IMAGE_SIZE, AS11_LAYOUT, AS11_SIGNATURE_SIZE,
    as11_boot_id, as11_bootloader, as11_has_fgbl, as11_layout_for_image, as11_sign, fgbl_skf,
)


MAGIC = b"OTA!"
FORMAT_0005 = b"0005"
FORMAT_0006 = b"0006"
PRIMARY_SIZE = 0x58
DESCRIPTOR_PREFIX = struct.Struct("<I4s56s")
METADATA_0005 = struct.Struct("<II32s16x")
DESCRIPTOR_SIZE_0005 = DESCRIPTOR_PREFIX.size + 0x10
PAYLOAD_OFFSET_0005 = PRIMARY_SIZE + DESCRIPTOR_SIZE_0005
DESCRIPTOR_SIZE_0006 = DESCRIPTOR_PREFIX.size + 0x08
DESCRIPTOR_OFFSET_0006 = PRIMARY_SIZE + AS11_SIGNATURE_SIZE
PAYLOAD_OFFSET_0006 = DESCRIPTOR_OFFSET_0006 + DESCRIPTOR_SIZE_0006
SEGMENT_ENTRY = struct.Struct("<II")
MAX_SEGMENTS = 255
FLASH_WORD_SIZE = 32
ERASED_RUN = re.compile(rb"\xff{%d,}" % FLASH_WORD_SIZE)

OFF_MAGIC = 0x00
OFF_FORMAT = 0x04
OFF_COMPONENT = 0x48
COMPONENT_LEN = 0x10

PACIFIC_FG = "PacificFG"


@dataclass(frozen=True)
class TargetRegion:
    code: str
    layout: dict[str, tuple[int, int]] = field(default_factory=lambda: AS11_LAYOUT, repr=False, hash=False)
    conf_appl_compatibility_fingerprint_required: bool = False
    fgbl_appl_compatibility_fingerprint_required: bool = False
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
        return AS11_FLASH_BASE + self.full_image_offset

    @property
    def size(self) -> int:
        return sum(self.layout[name][1] for name in self.blocks)

    @property
    def flash_end(self) -> int:
        return self.flash_start + self.size


@dataclass(frozen=True)
class SegmentEntry:
    """One flash range and its byte offset in the source buffer."""

    length: int
    flash_start: int
    data_offset: int = 0

    @property
    def data_end(self) -> int:
        return self.data_offset + self.length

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
        notes="bootloader / low updater region"),
    "FGCB": TargetRegion(
        "FGCB",
        notes="complete internal flash image"),
}


def get_u32(buf: bytes, off: int) -> int:
    return int.from_bytes(buf[off:off + 4], "little")


def put_u32(buf: bytearray, off: int, value: int) -> None:
    if not 0 <= value <= 0xFFFFFFFF:
        raise ValueError(f"u32 out of range: {value!r}")
    buf[off:off + 4] = value.to_bytes(4, "little")


def crc32_final(data: bytes) -> int:
    return binascii.crc32(data) & 0xFFFFFFFF


def regions_in_payload(target: TargetRegion) -> list[tuple[str, int, int]]:
    start = target.full_image_offset
    regions = []
    for name in target.blocks:
        offset, size = target.layout[name]
        regions.append((name, offset - start, size))
    return regions


def build_segment_table(segments: list[SegmentEntry]) -> bytes:
    if not 1 <= len(segments) <= MAX_SEGMENTS:
        raise ValueError(f"segment count must be 1..{MAX_SEGMENTS}, got {len(segments)}")
    return b"".join(SEGMENT_ENTRY.pack(seg.length, seg.flash_start) for seg in segments)


def payload_segments(target: TargetRegion, payload: bytes) -> list[SegmentEntry]:
    """Omit erased runs containing at least one complete, aligned flash word."""
    if not payload:
        raise ValueError("empty OTA payload")
    base = target.flash_start
    first, last = 0, len(payload)
    gaps = []
    for run in ERASED_RUN.finditer(payload):
        start, end = run.span()
        word_start = start + (-(base + start) % FLASH_WORD_SIZE)
        if word_start + FLASH_WORD_SIZE > end:
            continue
        if start == 0:
            first = end
        elif end == len(payload):
            last = start
        else:
            gaps.append((start, end))

    # An entirely erased target still needs one segment.
    if first == last:
        first = 0

    # Only interior gaps cost a table entry. Keep the largest ones in address order.
    if len(gaps) >= MAX_SEGMENTS:
        gaps.sort(key=lambda gap: gap[1] - gap[0], reverse=True)
        gaps = sorted(gaps[:MAX_SEGMENTS - 1])

    segments = []
    for start, end in gaps:
        segments.append(SegmentEntry(start - first, base + first, first))
        first = end
    segments.append(SegmentEntry(last - first, base + first, first))
    return segments


def build_segmented_payload(target: TargetRegion, payload: bytes) -> tuple[bytes, int]:
    segments = payload_segments(target, payload)
    data = memoryview(payload)
    chunks = [data[seg.data_offset:seg.data_end] for seg in segments]
    return b"".join([build_segment_table(segments), *chunks]), len(segments)


def parse_segments(rest: bytes, count: int, *, table_offset: int) -> dict:
    """Decode entries in file order, retaining the declared ranges even for partial files."""
    table_size = count * SEGMENT_ENTRY.size
    table_ok = 1 <= count <= MAX_SEGMENTS and table_size <= len(rest)
    segments = []
    data_cursor = 0

    if table_ok:
        for length, flash_start in SEGMENT_ENTRY.iter_unpack(rest[:table_size]):
            segments.append(SegmentEntry(length, flash_start, table_offset + table_size + data_cursor))
            data_cursor += length

    segment_data_size = len(rest) - table_size if table_ok else None
    return {
        "segment_count": count,
        "segment_table_size": table_size,
        "segment_table_ok": table_ok,
        "segment_data_size": segment_data_size,
        "segment_data_expected_size": data_cursor if table_ok else None,
        "segment_data_len_ok": table_ok and data_cursor == segment_data_size,
        "segments": segments,
    }


def validate_segment_table(info: dict, target: TargetRegion | None = None) -> None:
    """Check the declared layout, even when only part of the file is available."""
    if not info["segment_table_ok"]:
        raise ValueError("invalid or truncated segment table")
    if info["segment_table_size"] + info["segment_data_expected_size"] != info["expected_payload_len"]:
        raise ValueError("segment lengths do not match declared payload size")
    if target is None:
        return

    # Check destinations in address order, keeping indices and data in file order.
    segments = info["segments"]
    previous = None
    for index in sorted(range(len(segments)), key=lambda i: segments[i].flash_start):
        seg = segments[index]
        if not seg.length:
            raise ValueError(f"segment {index} has zero length")
        if not target.flash_start <= seg.flash_start < seg.flash_end <= target.flash_end:
            raise ValueError(f"segment {index} is outside {target.code}")
        if previous is not None and seg.flash_start < segments[previous].flash_end:
            raise ValueError(f"segment {index} overlaps segment {previous}")
        previous = index


def build_primary_header(*, fmt: bytes, component: str) -> bytes:
    hdr = bytearray(PRIMARY_SIZE)
    hdr[OFF_MAGIC:OFF_MAGIC + 4] = MAGIC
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
                     public_key_digest: bytes,
                     segment_count: int) -> bytes:
    if len(primary_header) != PRIMARY_SIZE:
        raise ValueError(f"primary header must be {PRIMARY_SIZE} bytes")
    if not 1 <= segment_count <= MAX_SEGMENTS:
        raise ValueError(f"0005 segment count out of range: {segment_count}")
    if len(public_key_digest) != 32:
        raise ValueError("expected a 32-byte FGBL public-key digest")
    fingerprints = conf_appl_compatibility_fingerprint, fgbl_appl_compatibility_fingerprint
    for value in fingerprints:
        if not 0 <= value <= 0xFFFFFFFF:
            raise ValueError(f"u32 out of range: {value!r}")
    metadata = METADATA_0005.pack(*fingerprints, public_key_digest)
    desc = bytearray(DESCRIPTOR_SIZE_0005)
    DESCRIPTOR_PREFIX.pack_into(desc, 0, 1, target.code.encode("ascii"), metadata)
    put_u32(desc, 0x40, len(rest))
    put_u32(desc, 0x44, crc32_final(rest))
    put_u32(desc, 0x48, segment_count)
    # Descriptor CRC (0x4c) covers primary header + descriptor[0:0x4c]
    put_u32(desc, 0x4C, crc32_final(primary_header + bytes(desc[:0x4C])))
    return bytes(desc)


def build_0005(target: TargetRegion, payload: bytes, *,
               conf_appl_compatibility_fingerprint: int,
               fgbl_appl_compatibility_fingerprint: int,
               public_key_digest: bytes) -> bytes:
    primary = build_primary_header(fmt=FORMAT_0005, component=PACIFIC_FG)
    rest, segment_count = build_segmented_payload(target, payload)
    descriptor = build_descriptor(
        target, rest,
        primary_header=primary,
        conf_appl_compatibility_fingerprint=conf_appl_compatibility_fingerprint,
        fgbl_appl_compatibility_fingerprint=fgbl_appl_compatibility_fingerprint,
        public_key_digest=public_key_digest,
        segment_count=segment_count,
    )
    return primary + descriptor + rest


def build_0006(target: TargetRegion, payload: bytes, *, signing_key) -> bytes:
    """Sign the PacificFG descriptor and segments in file order."""
    primary = build_primary_header(fmt=FORMAT_0006, component=PACIFIC_FG)
    rest, count = build_segmented_payload(target, payload)
    # OpenFGBL ignores the 56 opaque metadata bytes. Leave them zero.
    prefix = DESCRIPTOR_PREFIX.pack(1, target.code.encode("ascii"), b"")
    signed = prefix + struct.pack("<II", len(rest), count) + rest
    signature = as11_sign(signed, signing_key)
    if len(signature) != AS11_SIGNATURE_SIZE:
        raise ValueError("OTA!0006 requires an RSA-4096 signing key")
    return primary + signature + signed


def target_for_container(info: dict, *, base=None, layout=AS11_LAYOUT) -> TargetRegion | None:
    """Resolve the OTA target against the incoming or retained flash layout."""
    target = TARGETS.get(info.get("code"))
    if target is None:
        return None
    if "FGBL" in target.blocks:
        layout = info.get("layout", layout)
    elif base is not None and as11_has_fgbl(base):
        _, layout = as11_layout_for_image(base)
    return replace(target, layout=layout)


def parse_container(data: bytes) -> dict:
    """Decode the OTA header, integrity fields and segment table in file order."""
    if len(data) < PRIMARY_SIZE:
        raise ValueError(f"file too short for OTA container: {len(data)} bytes")
    primary = data[:PRIMARY_SIZE]
    magic = primary[OFF_MAGIC:OFF_MAGIC + 4]
    fmt = primary[OFF_FORMAT:OFF_FORMAT + 4]
    comp_raw = primary[OFF_COMPONENT:OFF_COMPONENT + COMPONENT_LEN]
    component = comp_raw.split(b"\x00", 1)[0].decode("ascii", "replace")

    if fmt == FORMAT_0005:
        descriptor_offset = PRIMARY_SIZE
        payload_offset = PAYLOAD_OFFSET_0005
    elif fmt == FORMAT_0006:
        if comp_raw != PACIFIC_FG.encode("ascii").ljust(COMPONENT_LEN, b"\x00"):
            raise ValueError(f"unsupported OTA!0006 component {comp_raw!r}; expected PacificFG")
        descriptor_offset = DESCRIPTOR_OFFSET_0006
        payload_offset = PAYLOAD_OFFSET_0006
    else:
        raise ValueError(f"unsupported OTA format {fmt!r}; expected 0005 or 0006")
    if len(data) < payload_offset:
        raise ValueError(f"{fmt.decode('ascii')} container too short: {len(data)} bytes")

    descriptor = data[descriptor_offset:payload_offset]
    marker, code, metadata = DESCRIPTOR_PREFIX.unpack_from(descriptor)
    exp_payload_len = get_u32(descriptor, DESCRIPTOR_PREFIX.size)
    container_size = payload_offset + exp_payload_len
    # NOR file allocation can extend beyond the container's declared end.
    rest = data[payload_offset:container_size]
    info = {
        "file_size": len(data),
        "file_sha256": hashlib.sha256(data).digest(),
        "magic": magic,
        "magic_ok": magic == MAGIC,
        "format": fmt,
        "component": component,
        "payload_offset": payload_offset,
        "payload_size": len(rest),
        "rest_size": len(rest),
        "container_size": container_size,
        "trailing_size": max(0, len(data) - container_size),
        "code": code.decode("ascii", "replace"),
        "marker": marker,
        "payload_len_ok": len(data) == container_size,
        "expected_payload_len": exp_payload_len,
    }
    if fmt == FORMAT_0005:
        conf_appl, fgbl_appl, key_digest = METADATA_0005.unpack(metadata)
        count = get_u32(descriptor, 0x48)
        exp_payload_crc = get_u32(descriptor, 0x44)
        exp_desc_crc = get_u32(descriptor, 0x4C)
        act_payload_crc = crc32_final(rest)
        act_desc_crc = crc32_final(primary + descriptor[:0x4C])
        info.update({
            "conf_appl_compatibility_fingerprint": conf_appl,
            "fgbl_appl_compatibility_fingerprint": fgbl_appl,
            "fg_security_fingerprint": fgbl_skf(key_digest),
            "payload_crc": act_payload_crc,
            "expected_payload_crc": exp_payload_crc,
            "payload_crc_ok": act_payload_crc == exp_payload_crc,
            "descriptor_crc": act_desc_crc,
            "expected_desc_crc": exp_desc_crc,
            "descriptor_crc_ok": act_desc_crc == exp_desc_crc,
        })
    else:
        count = get_u32(descriptor, 0x44)
        info.update({
            "signature": data[PRIMARY_SIZE:descriptor_offset],
            "signed_offset": descriptor_offset,
            "metadata": metadata,
        })
    info.update(parse_segments(rest, count, table_offset=payload_offset))
    return info


def reconstruct_image(data: bytes, info: dict, block: TargetRegion,
                      base: bytes | None = None) -> tuple[bytearray, TargetRegion, TargetRegion]:
    """Place available segments in flash, retaining the FGBL needed to interpret the requested block."""
    if base is not None and len(base) != AS11_FULL_IMAGE_SIZE:
        raise ValueError('--base must be a complete 2 MiB internal-flash image')
    target = target_for_container(info, base=base, layout=block.layout)
    if info['component'] != PACIFIC_FG or target is None:
        raise ValueError('firmware extraction requires a known PacificFG target; use --segment for raw data')
    validate_segment_table(info, target)
    image = bytearray(base) if base is not None else bytearray(b'\xff' * AS11_FULL_IMAGE_SIZE)
    # A base supplies only the blocks outside the target. Gaps in the OTA stay erased.
    start = target.full_image_offset
    image[start:start + target.size] = b'\xff' * target.size
    missing = []
    for index, seg in enumerate(info['segments']):
        start = seg.flash_start - AS11_FLASH_BASE
        chunk = data[seg.data_offset:min(seg.data_end, info['container_size'])]
        image[start:start + len(chunk)] = chunk
        if len(chunk) < seg.length:
            missing.append((index, seg.flash_start + len(chunk), seg.flash_end))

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

#!/usr/bin/env python3

"""Prepare the version-specific inputs needed for a new Air11 APPX release."""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import struct
import sys


PYTHON_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = PYTHON_DIR.parent
sys.path.insert(0, str(PYTHON_DIR))

from as11_descriptors import APPX_BASE, AS11Firmware, FLASH_BASE  # noqa: E402
from lib.as11_patch_versions import (  # noqa: E402
    AS11_OTA_COMPATIBILITY_FINGERPRINT_PRESETS,
    AS11_PATCH_VERSIONS,
)


PATCHES_DIR = REPO_ROOT / "patches" / "as11"
MAKEFILE_PATH = REPO_ROOT / "Makefile.as11"
CODE_CAVES_PATH = REPO_ROOT / "patches" / "as11_code_caves.tsv"

STUB_RE = re.compile(
    r"^NSTUB\((0x[0-9A-Fa-f]+),\s*([A-Za-z_]\w*)\)\s*$",
    re.MULTILINE,
)


# Results retain both the selected value and the evidence used to select it.
# Generated files can therefore distinguish reviewed-looking candidates from
# unresolved addresses without silently promoting either to known metadata.
@dataclass(frozen=True)
class Identity:
    path: Path
    appx_version: str
    appx_key: str
    firmware_release: str
    application_id: str
    sha256: str
    appx_offset: int


@dataclass(frozen=True)
class RawCandidate:
    address: int
    score: int
    support: int
    widths: tuple[int, ...]


@dataclass(frozen=True)
class AddressResult:
    source_address: int
    address: int | None
    quality: str
    evidence: str
    alternatives: tuple[int, ...] = ()


@dataclass(frozen=True)
class MopCandidates:
    writeback: AddressResult
    vtable_slot: int | None
    pointer_refs: tuple[int, ...]


@dataclass
class HeaderClockCandidates:
    sites: dict[str, AddressResult]
    text_ids: dict[str, int | None]
    page_ids: tuple[int, int, int] | None


@dataclass
class ScreenKeepAwakeCandidates:
    sites: dict[str, AddressResult]


@dataclass
class TimezoneWriteCandidates:
    sites: dict[str, AddressResult]


@dataclass
class CustomSettingsCandidates:
    rpc_enum_symbols: AddressResult
    rpc_enum_symbol_count: int | None
    first_text_id: int | None
    sites: dict[str, AddressResult]
    row_constructor: AddressResult
    scheduler_target: AddressResult
    reference_reminders: dict


@dataclass(frozen=True)
class AsvCandidates:
    vtable_slot: int | None
    pointer_refs: tuple[int, ...]
    reference_label: str | None
    label_ids: tuple[int, ...]

    @property
    def label_id(self) -> int | None:
        return self.label_ids[0] if len(self.label_ids) == 1 else None


@dataclass(frozen=True)
class OtaCompatibilityCandidates:
    table: AddressResult
    conf_appl_compatibility_fingerprint: int | None
    fgbl_appl_compatibility_fingerprint: int | None


@dataclass(frozen=True)
class RpcDispatcherCandidates:
    init_entry: AddressResult


@dataclass(frozen=True)
class CloudFirmwareChangeCandidates:
    sites: dict[str, AddressResult]


@dataclass(frozen=True)
class CellularDownloadCandidates:
    task_pointer_slot: AddressResult
    can_start_vtable_slot: AddressResult
    set_state_prologue: str | None


@dataclass
class PortCandidates:
    stubs: dict[str, AddressResult]
    cloud_firmware_change: CloudFirmwareChangeCandidates
    cellular_download: CellularDownloadCandidates | None
    rpc_dispatcher: RpcDispatcherCandidates
    mop: MopCandidates
    timezone_write: TimezoneWriteCandidates
    header_clock: HeaderClockCandidates
    screen_keep_awake: ScreenKeepAwakeCandidates | None
    custom_settings: CustomSettingsCandidates
    therapy_screen_style: dict[str, int | None]
    asv: AsvCandidates
    ota_compatibility: OtaCompatibilityCandidates
    ble_oxi_fallback: dict[str, AddressResult] | None
    scroll_animation: AddressResult | None
    flow_wave: dict[str, AddressResult] | None
    airplane_reminder: AddressResult | None
    backlight: dict[str, AddressResult] | None
    therapy_screen_style_sites: dict[str, AddressResult]


@dataclass(frozen=True)
class CandidateValue:
    value: object | None
    quality: str
    evidence: str = ""


@dataclass(frozen=True)
class SelfCheckItem:
    component: str
    status: str
    expected: object
    actual: object | None
    detail: str = ""


def appx_key(version: str) -> str:
    match = re.match(r"^(\d+)\.(\d+)\.(\d+)(?:\.|$)", version)
    if match is None:
        raise ValueError("cannot derive APPX key from %r" % version)
    return "_".join(match.groups())


def image_identity(path: Path, fw: AS11Firmware) -> Identity:
    records = {record["kind"]: record for record in fw.version_records()}
    appx = records.get("appx")
    conf = records.get("conf")
    if appx is None or conf is None or "offset" not in appx:
        raise ValueError("firmware does not contain a located APPX identity")

    release = "%d.%s" % (
        conf["data_version"], ".".join(appx["version"].split(".")[:3])
    )
    return Identity(
        path=path,
        appx_version=appx["version"],
        appx_key=appx_key(appx["version"]),
        firmware_release=release,
        application_id=appx["identifier"],
        sha256=hashlib.sha256(fw.data).hexdigest(),
        appx_offset=appx["offset"],
    )


def parse_stubs(version_key: str) -> dict[str, int]:
    path = PATCHES_DIR / ("stubs_%s.S" % version_key)
    if not path.is_file():
        raise ValueError("reference stubs do not exist: %s" % path)
    stubs = {
        name: int(address, 16)
        for address, name in STUB_RE.findall(path.read_text(encoding="ascii"))
    }
    if not stubs:
        raise ValueError("no NSTUB definitions found in %s" % path)
    return stubs


class AddressMatcher:
    """Transfer source addresses through unchanged code and data islands.

    Windows before and after a source address independently vote for a target
    address. This tolerates changed literals and inserted code while rewarding
    a consistent local layout. ``site`` returns the voted instruction/data
    location; ``function`` additionally tries to recover the function entry.

    A ``strong`` result means that the automated evidence met this tool's
    threshold. It is still a candidate until reviewed against the target image.
    """

    WIDTHS = ((48, 8), (32, 6), (24, 5), (16, 3), (12, 2))

    def __init__(self, source: bytes, target: bytes):
        self.source = source
        self.target = target
        self._find_cache: dict[bytes, int | None] = {}

    @staticmethod
    def _useful(chunk: bytes) -> bool:
        size = len(chunk)
        return (
            len(set(chunk)) >= 5
            and chunk.count(0) <= size * 0.7
            and chunk.count(0xFF) <= size * 0.7
        )

    def _unique_find(self, chunk: bytes) -> int | None:
        if chunk in self._find_cache:
            return self._find_cache[chunk]
        first = self.target.find(chunk, APPX_BASE)
        if first < 0 or self.target.find(chunk, first + 1) >= 0:
            first = None
        self._find_cache[chunk] = first
        return first

    def raw_candidates(self, address: int) -> list[RawCandidate]:
        source_off = address - FLASH_BASE
        scores: dict[int, list] = defaultdict(lambda: [0, 0, set()])

        # A matching window at source_off + relative implies a target base at
        # found - relative. Wider unique windows contribute more confidence.
        for width, weight in self.WIDTHS:
            for relative in range(-96, 193, 2):
                start = source_off + relative
                if start < APPX_BASE or start + width > len(self.source):
                    continue
                chunk = bytes(self.source[start:start + width])
                if not self._useful(chunk):
                    continue
                found = self._unique_find(chunk)
                if found is None:
                    continue
                candidate = found - relative
                if not APPX_BASE <= candidate < len(self.target):
                    continue
                if candidate % 2 != source_off % 2:
                    continue
                scores[candidate][0] += weight
                scores[candidate][1] += 1
                scores[candidate][2].add(width)

        ranked = sorted(
            scores.items(),
            key=lambda item: (item[1][0], item[1][1]),
            reverse=True,
        )
        return [
            RawCandidate(
                address=FLASH_BASE + offset,
                score=values[0],
                support=values[1],
                widths=tuple(sorted(values[2], reverse=True)),
            )
            for offset, values in ranked[:5]
        ]

    def _local_prefix_matches(
            self, source_address: int, around: int) -> tuple[list[int], int]:
        source_off = source_address - FLASH_BASE
        target_off = around - FLASH_BASE
        low = max(APPX_BASE, target_off - 128)
        high = min(len(self.target), target_off + 128)

        for width in (16, 14, 12, 10, 8, 6, 4):
            prefix = self.source[source_off:source_off + width]
            matches = []
            pos = low
            while True:
                pos = self.target.find(prefix, pos, high + width)
                if pos < 0:
                    break
                if pos % 2 == source_off % 2:
                    matches.append(FLASH_BASE + pos)
                pos += 1
            if matches:
                return matches, width
        return [], 0

    @staticmethod
    def _raw_quality(candidates: list[RawCandidate]) -> str:
        if not candidates:
            return "missing"
        first = candidates[0]
        second_score = candidates[1].score if len(candidates) > 1 else 0
        if (first.score >= 80 and first.support >= 15 and
                (second_score == 0 or first.score >= second_score * 2)):
            return "strong"
        if first.score >= 20 and first.support >= 6:
            return "weak"
        return "missing"

    def site(self, source_address: int) -> AddressResult:
        candidates = self.raw_candidates(source_address)
        quality = self._raw_quality(candidates)
        if not candidates:
            return AddressResult(
                source_address, None, "missing", "no unique local byte islands"
            )
        first = candidates[0]
        alternatives = tuple(item.address for item in candidates[1:])
        evidence = "score=%d support=%d widths=%s" % (
            first.score,
            first.support,
            ",".join(map(str, first.widths)),
        )
        if quality == "missing":
            alternatives = (first.address,) + alternatives
        return AddressResult(
            source_address,
            first.address if quality != "missing" else None,
            quality,
            evidence,
            alternatives,
        )

    def function(self, source_address: int) -> AddressResult:
        candidates = self.raw_candidates(source_address)
        quality = self._raw_quality(candidates)
        if not candidates:
            return AddressResult(
                source_address, None, "missing", "no unique local byte islands"
            )

        first = candidates[0]
        # Tiny getters often share the same load and differ only in a B.W
        # displacement. Match the callee, not bytes from that displacement.
        tail = thumb2_bw_target(self.source, source_address + 2)
        if tail is not None:
            callee = self.function(tail)
            prefix = self.source[source_address - FLASH_BASE:source_address - FLASH_BASE + 2]
            matches = [
                address for address in range(first.address - 128, first.address + 130, 2)
                if self.target[address - FLASH_BASE:address - FLASH_BASE + 2] == prefix
                and thumb2_bw_target(self.target, address + 2) == callee.address
            ] if callee.address is not None else []
            return AddressResult(
                source_address, matches[0] if len(matches) == 1 else None,
                callee.quality if len(matches) == 1 else "missing",
                "load/tail-call wrapper: %d matches for transferred callee" % len(matches),
                tuple(matches) if len(matches) != 1 else (),
            )
        starts, width = self._local_prefix_matches(
            source_address, first.address
        )
        alternatives = [item.address for item in candidates[1:]]
        if len(starts) == 1:
            # The transferred context and the source entry prefix agree on one
            # function start, which is the strongest fully automatic case.
            address = starts[0]
            evidence = (
                "score=%d support=%d, unique %d-byte entry prefix" %
                (first.score, first.support, width)
            )
            if first.score >= 80 and first.support >= 15:
                quality = "strong"
        elif first.address in starts:
            # Short prologues are commonly shared. Keep the unique contextual
            # result and expose the other prefix matches for manual review.
            address = first.address
            alternatives = [item for item in starts if item != address] + alternatives
            evidence = (
                "score=%d support=%d, unique contextual match; "
                "%d-byte entry prefix has %d matches" %
                (first.score, first.support, width, len(starts))
            )
            if quality != "strong":
                quality = "weak"
        elif starts:
            # Context points nearby, but it does not identify which matching
            # entry owns that context. Do not pick one arbitrarily.
            address = None
            alternatives = starts + alternatives
            evidence = "%d possible function entries near best byte match" % len(starts)
            quality = "weak"
        else:
            # Some functions have a changed entry but a highly stable body.
            # Report that body-derived address as weak even when its vote was
            # strong, because the entry could not be checked independently.
            address = first.address if quality == "strong" else None
            evidence = (
                "score=%d support=%d, function entry not independently matched" %
                (first.score, first.support)
            )
            if address is not None:
                quality = "weak"

        return AddressResult(
            source_address,
            address,
            quality,
            evidence,
            tuple(
                value for value in dict.fromkeys(alternatives)
                if value != address
            ),
        )


# Thumb-2 and firmware-structure helpers used to corroborate generic matches.
def thumb2_bl_target(data: bytes, address: int) -> int | None:
    off = address - FLASH_BASE
    if off < 0 or off + 4 > len(data):
        return None
    first, second = struct.unpack_from("<HH", data, off)
    if (first & 0xF800) != 0xF000 or (second & 0xD000) != 0xD000:
        return None
    sign = (first >> 10) & 1
    j1 = (second >> 13) & 1
    j2 = (second >> 11) & 1
    i1 = (~(j1 ^ sign)) & 1
    i2 = (~(j2 ^ sign)) & 1
    immediate = (
        (sign << 24)
        | (i1 << 23)
        | (i2 << 22)
        | ((first & 0x03FF) << 12)
        | ((second & 0x07FF) << 1)
    )
    if immediate & (1 << 24):
        immediate -= 1 << 25
    return address + 4 + immediate


def thumb16_adr_target(
        data: bytes, address: int, register: int | None = None) -> int | None:
    """Resolve one Thumb ADR Rd, label instruction."""
    off = address - FLASH_BASE
    if off < 0 or off + 2 > len(data):
        return None
    instruction = struct.unpack_from("<H", data, off)[0]
    if instruction & 0xF800 != 0xA000:
        return None
    if register is not None and ((instruction >> 8) & 7) != register:
        return None
    return ((address + 4) & ~3) + (instruction & 0xFF) * 4


def thumb16_compare_branch(
        data: bytes, address: int) -> tuple[bool, int, int] | None:
    """Return (nonzero, register, target) for one Thumb CBZ or CBNZ."""
    off = address - FLASH_BASE
    if off < 0 or off + 2 > len(data):
        return None
    instruction = struct.unpack_from("<H", data, off)[0]
    if instruction & 0xF500 != 0xB100:
        return None
    immediate = ((instruction >> 9) & 1) << 6 | ((instruction >> 3) & 0x1F) << 1
    return bool(instruction & 0x0800), instruction & 7, address + 4 + immediate


def thumb16_branch_target(data: bytes, address: int) -> int | None:
    """Resolve one 16-bit unconditional Thumb branch."""
    off = address - FLASH_BASE
    if off < 0 or off + 2 > len(data):
        return None
    instruction = struct.unpack_from("<H", data, off)[0]
    if instruction & 0xF800 != 0xE000:
        return None
    displacement = (instruction & 0x7FF) << 1
    if displacement & 0x800:
        displacement -= 0x1000
    return address + 4 + displacement


def rel32_target(data: bytes, address: int) -> int | None:
    """Decode one signed 32-bit relative initializer-table entry."""
    off = address - FLASH_BASE
    if off < 0 or off + 4 > len(data):
        return None
    value = struct.unpack_from("<I", data, off)[0]
    displacement = value
    if displacement & 0x80000000:
        displacement -= 0x100000000
    return (address + displacement) & 0xFFFFFFFF


def rel32_references_to(data: bytes, target: int) -> tuple[int, ...]:
    return tuple(
        FLASH_BASE + off
        for off in range(APPX_BASE, len(data) - 3, 4)
        if rel32_target(data, FLASH_BASE + off) == target
    )


def resolve_rpc_dispatcher_candidates(
        target_data: bytes,
        reference: dict,
        stubs: dict[str, AddressResult]) -> RpcDispatcherCandidates:
    """Resolve the formatter-registry constructor and its init-table entry."""
    registry_name = "rpc_profile_json_formatter_registry_ctor"
    registry = stubs.get(registry_name)
    if registry is None:
        return RpcDispatcherCandidates(AddressResult(
            reference["init_entry"], None, "missing",
            "registry constructor is absent from reference stubs",
        ))

    # A changed provider list can leave the generic matcher on a function-body
    # address. The init table independently identifies the containing entry.
    body_candidates = tuple(dict.fromkeys(
        value for value in (registry.address, *registry.alternatives)
        if value is not None
    ))
    matches = []
    for off in range(APPX_BASE + 4, len(target_data) - 7, 4):
        entry = FLASH_BASE + off
        target = rel32_target(target_data, entry)
        previous = rel32_target(target_data, entry - 4)
        following = rel32_target(target_data, entry + 4)
        if not all(
                value is not None and value & 1 and
                FLASH_BASE + APPX_BASE <= value < FLASH_BASE + len(target_data)
                for value in (previous, target, following)):
            continue
        function = target & ~1
        if any(function <= body < function + 16 for body in body_candidates):
            matches.append((entry, function))
    matches = list(dict.fromkeys(matches))

    if len(matches) == 1:
        init_entry, function = matches[0]
        stubs[registry_name] = AddressResult(
            registry.source_address,
            function,
            "strong",
            "unique REL32 initializer containing transferred function body",
        )
        return RpcDispatcherCandidates(AddressResult(
            reference["init_entry"],
            init_entry,
            "strong",
            "unique REL32 reference to formatter registry constructor",
        ))

    init_refs = (
        rel32_references_to(target_data, registry.address | 1)
        if registry.address is not None else ()
    )
    if len(init_refs) == 1:
        return RpcDispatcherCandidates(AddressResult(
            reference["init_entry"],
            init_refs[0],
            registry.quality,
            "unique REL32 reference to transferred registry constructor",
        ))
    return RpcDispatcherCandidates(AddressResult(
        reference["init_entry"],
        None,
        "missing",
        "found %d matching constructor-table entries" % len(matches),
        tuple(entry for entry, _function in matches),
    ))


def thumb2_movw_immediate(
        data: bytes, address: int, register: int | None = None) -> int | None:
    """Decode a Thumb-2 MOVW immediate, optionally for one register."""
    off = address - FLASH_BASE
    if off < 0 or off + 4 > len(data):
        return None
    first, second = struct.unpack_from("<HH", data, off)
    if (first & 0xFBF0) != 0xF240:
        return None
    target = (second >> 8) & 0x0F
    if register is not None and target != register:
        return None
    return (
        ((first & 0x000F) << 12)
        | (((first >> 10) & 1) << 11)
        | (((second >> 12) & 7) << 8)
        | (second & 0x00FF)
    )


def thumb2_mov_immediate(
        data: bytes, address: int, register: int | None = None) -> int | None:
    """Decode a Thumb-2 MOVW or MOV.W immediate, optionally for one register."""
    value = thumb2_movw_immediate(data, address, register)
    off = address - FLASH_BASE
    if value is not None or off < 0 or off + 4 > len(data):
        return value
    first, second = struct.unpack_from("<HH", data, off)
    # MOV.W T2 with Rn = PC: 11110 i 0 0010 S 1111 | 0 imm3 Rd imm8.
    if (first & 0xFBEF) != 0xF04F or second & 0x8000:
        return None
    if register is not None and (second >> 8) & 0x0F != register:
        return None
    imm12 = (((first >> 10) & 1) << 11) | (((second >> 12) & 7) << 8) | (second & 0xFF)
    imm8 = imm12 & 0xFF
    if imm12 >> 10 == 0:
        return (imm8, imm8 * 0x00010001, imm8 * 0x01000100, imm8 * 0x01010101)[(imm12 >> 8) & 3]
    rotation = imm12 >> 7
    unrotated = 0x80 | (imm12 & 0x7F)
    return ((unrotated >> rotation) | (unrotated << (32 - rotation))) & 0xFFFFFFFF


def thumb2_bw_target(data: bytes, address: int) -> int | None:
    """Decode an unconditional Thumb-2 B.W target."""
    off = address - FLASH_BASE
    if off < 0 or off + 4 > len(data):
        return None
    first, second = struct.unpack_from("<HH", data, off)
    if (first & 0xF800) != 0xF000 or (second & 0xD000) != 0x9000:
        return None
    sign = (first >> 10) & 1
    j1 = (second >> 13) & 1
    j2 = (second >> 11) & 1
    i1 = (~(j1 ^ sign)) & 1
    i2 = (~(j2 ^ sign)) & 1
    immediate = (
        (sign << 24)
        | (i1 << 23)
        | (i2 << 22)
        | ((first & 0x03FF) << 12)
        | ((second & 0x07FF) << 1)
    )
    if immediate & (1 << 24):
        immediate -= 1 << 25
    return address + 4 + immediate


def unique_pointer(data: bytes, value: int) -> tuple[int | None, tuple[int, ...]]:
    needle = struct.pack("<I", value)
    matches = []
    pos = APPX_BASE
    while True:
        pos = data.find(needle, pos)
        if pos < 0:
            break
        matches.append(FLASH_BASE + pos)
        pos += 1
    return (matches[0] if len(matches) == 1 else None, tuple(matches))


def resolve_vtable_slot(
        data: bytes, source_slot: int, stubs: dict[str, AddressResult], name: str,
        relative_to: AddressResult | None = None, relative_offset: int = 0) -> AddressResult:
    """Find a transferred method pointer, optionally at an anchored slot offset."""
    function = stubs.get(name)
    if function is None or function.address is None:
        return AddressResult(source_slot, None, "missing", "%s was not transferred" % name)
    slot, refs = unique_pointer(data, function.address | 1)
    quality = function.quality
    evidence = "unique vtable pointer to transferred %s" % name
    if relative_to is not None:
        slot = relative_to.address + relative_offset if relative_to.address is not None else None
        slot = slot if slot in refs else None
        if relative_to.quality != "strong":
            quality = relative_to.quality
        evidence = "pointer to transferred %s at anchor slot %+d" % (name, relative_offset)
    if slot is None:
        evidence = "no verified slot: " + evidence
    return AddressResult(source_slot, slot, quality if slot is not None else "missing",
        evidence, refs if slot is None else ())


def resolve_cellular_download_candidates(
        target_data: bytes,
        matcher: AddressMatcher,
        reference: dict,
        stubs: dict[str, AddressResult]) -> CellularDownloadCandidates:
    """Resolve the native FileFetcher hooks and runtime task pointer slot."""
    task_entry_offset = 0xFC
    reference_task_base = reference["task_pointer_slot"] - task_entry_offset
    source_literal, source_literals = unique_pointer(
        matcher.source, reference_task_base
    )
    if source_literal is None:
        task_slot = AddressResult(
            reference["task_pointer_slot"], None, "missing",
            "reference task-registry base has %d literal references" %
            len(source_literals),
        )
    else:
        literal = matcher.site(source_literal)
        def task_slot_at(address: int) -> int:
            off = address - FLASH_BASE
            return struct.unpack_from("<I", target_data, off)[0] + task_entry_offset

        alternatives = tuple(task_slot_at(item) for item in literal.alternatives)
        if literal.address is None:
            task_slot = AddressResult(
                reference["task_pointer_slot"], None, literal.quality,
                "task-registry base literal: %s" % literal.evidence,
                alternatives,
            )
        else:
            task_slot = AddressResult(
                reference["task_pointer_slot"],
                task_slot_at(literal.address),
                literal.quality,
                "transferred cellular task-registry base plus FileFetcher entry offset",
                alternatives,
            )

    set_state = stubs.get("upgrade_command_executor_set_state")
    set_state_prologue = (
        image_bytes_at(target_data, set_state.address, 4)
        if set_state is not None and set_state.address is not None else None
    )
    return CellularDownloadCandidates(
        task_pointer_slot=task_slot,
        can_start_vtable_slot=resolve_vtable_slot(
            target_data, reference["can_start_vtable_slot"], stubs,
            "gfile_fetcher_control_can_start",
        ),
        set_state_prologue=set_state_prologue,
    )


def thumb2_bl_calls_to(data: bytes, target: int) -> tuple[int, ...]:
    calls = []
    for off in range(APPX_BASE, len(data) - 3, 2):
        address = FLASH_BASE + off
        if thumb2_bl_target(data, address) == target:
            calls.append(address)
    return tuple(calls)


def decode_str_row_index(data: bytes, address: int) -> int | None:
    off = address - FLASH_BASE
    if off < 0 or off + 4 > len(data):
        return None
    first, second = struct.unpack_from("<HH", data, off)
    if (first & 0xFFF0) != 0xF8C0:
        return None
    immediate = second & 0x0FFF
    if immediate % 4:
        return None
    return immediate // 4


def find_row_label_load(data: bytes, call_address: int) -> tuple[int, int] | None:
    """Find the immediate load into r1 used as the row's GUI text ID."""
    candidates = []
    call_off = call_address - FLASH_BASE
    for off in range(max(APPX_BASE, call_off - 12), call_off, 2):
        first = struct.unpack_from("<H", data, off)[0]
        if (first & 0xF800) == 0x2000 and ((first >> 8) & 7) == 1:
            candidates.append((FLASH_BASE + off, 2))
        if off + 4 > call_off:
            continue
        second = struct.unpack_from("<H", data, off + 2)[0]
        register = (second >> 8) & 0x0F
        is_movw = (first & 0xFBF0) == 0xF240
        is_mov_immediate = (first & 0xFBFF) == 0xF04F
        if register == 1 and (is_movw or is_mov_immediate):
            candidates.append((FLASH_BASE + off, 4))
    return candidates[-1] if candidates else None


def find_row_array_store(data: bytes, call_address: int, base_register: int = 11) -> int | None:
    """Find the post-constructor STR.W r0 into the array held in base_register."""
    start = call_address - FLASH_BASE + 4
    end = min(len(data) - 3, start + 16)
    for off in range(start, end, 2):
        first, second = struct.unpack_from("<HH", data, off)
        if first == 0xF8C0 | base_register and second >> 12 == 0:
            return FLASH_BASE + off
    return None


def exact_gui_text_ids(fw: AS11Firmware, text: str) -> list[int]:
    if not fw._ensure_gui_text_decoder():
        return []
    matches = []
    for text_id in range(fw.gui_text_count):
        try:
            if fw.decode_gui_text(text_id, 0) == text:
                matches.append(text_id)
        except (IndexError, UnicodeError, ValueError, struct.error):
            continue
    return matches


def corroborate(result: AddressResult, evidence: str) -> AddressResult:
    if result.address is None:
        return result
    return AddressResult(
        source_address=result.source_address,
        address=result.address,
        quality="strong",
        evidence=result.evidence + "; " + evidence,
        alternatives=result.alternatives,
    )


def confirm_from_callers(matcher: AddressMatcher, function: AddressResult) -> AddressResult:
    """Confirm an entry when independently matched BL sites agree on one candidate."""
    candidates = tuple(a for a in (function.address, *function.alternatives) if a is not None)
    if function.quality == "strong" or not candidates:
        return function
    confirmed = {}
    for call in thumb2_bl_calls_to(matcher.source, function.source_address):
        site = matcher.site(call)
        if site.quality != "strong":
            continue
        target = thumb2_bl_target(matcher.target, site.address)
        if target is None or target not in candidates:
            return function
        confirmed[target] = (call, site.address)
    if len(confirmed) != 1:
        return function
    target, calls = confirmed.popitem()
    return AddressResult(function.source_address, target, "strong",
                         "BL at transferred callsite 0x%08X -> 0x%08X selects this entry" % calls,
                         tuple(a for a in candidates if a != target))


def resolve_callsite(
        data: bytes,
        site: AddressResult,
        target: AddressResult,
        target_name: str) -> AddressResult:
    """Corroborate a transferred callsite using its transferred BL target."""
    if target.address is None:
        return site

    calls = thumb2_bl_calls_to(data, target.address)
    if site.address is not None and site.address in calls:
        return corroborate(site, "BL target matches transferred %s" % target_name)

    hints = []
    if site.address is not None:
        hints.append(site.address)
    hints.extend(site.alternatives)
    nearby = [
        call for call in calls
        if any(abs(call - hint) <= 32 for hint in hints)
    ]
    if len(nearby) == 1:
        return AddressResult(
            source_address=site.source_address,
            address=nearby[0],
            quality="strong",
            evidence="BL to transferred %s near local byte candidates" % target_name,
            alternatives=tuple(
                value for value in dict.fromkeys(hints) if value != nearby[0]
            ),
        )
    if len(calls) == 1:
        return AddressResult(
            source_address=site.source_address,
            address=calls[0],
            quality="strong",
            evidence="unique BL reference to transferred %s" % target_name,
            alternatives=tuple(dict.fromkeys(hints)),
        )
    return site


def resolve_mop_candidates(
        data: bytes,
        matcher: AddressMatcher,
        reference: dict) -> MopCandidates:
    """Locate the MOP writeback callback and its vtable registration slot."""
    writeback = matcher.function(reference["writeback"])
    vtable_slot = None
    pointer_refs: tuple[int, ...] = ()
    if writeback.address is not None:
        vtable_slot, pointer_refs = unique_pointer(
            data, writeback.address | 1
        )
    return MopCandidates(writeback, vtable_slot, pointer_refs)


def find_exact_gui_text_id(fw: AS11Firmware, value: str) -> int | None:
    """Return the unique English GUI text ID for an exact string."""
    if not fw._ensure_gui_text_decoder():
        return None
    matches = []
    for text_id in range(fw.gui_text_count):
        try:
            text = fw.decode_gui_text(text_id, 0)
        except (ValueError, UnicodeError, IndexError, struct.error):
            continue
        if text == value:
            matches.append(text_id)
    return matches[0] if len(matches) == 1 else None


def resolve_home_page_store(data: bytes, source: int, home_text_id: int | None) -> AddressResult:
    stores = []
    if home_text_id is not None:
        # The dashboard constructor gets 1 on the stack and the Home title in r3.
        # Other pages can share either the constructor or the Home title.
        for setup in re.compile(rb"\x01\x22\x00\x92").finditer(data, APPX_BASE, len(data) - 16):
            off = setup.end()  # after movs r2,#1; str r2,[sp]
            if off % 2:
                continue
            op = struct.unpack_from("<H", data, off)[0]
            if op >> 8 == 0x23:  # movs r3,#imm8
                title, off = op & 0xFF, off + 2
            else:
                title, off = thumb2_mov_immediate(data, FLASH_BASE + off, register=3), off + 4
            call = FLASH_BASE + off + 2
            if title != home_text_id or data[off:off + 2] != b"\x22\x00" or thumb2_bl_target(data, call) is None:
                continue  # movs r2,r4; bl constructor
            store = find_row_array_store(data, call, base_register=9)
            if store is not None:
                stores.append(store)
    return AddressResult(source, stores[0] if len(stores) == 1 else None,
                         "strong" if len(stores) == 1 else "missing",
                         "page-array store after constructor with Home title and stack argument 1",
                         tuple(stores) if len(stores) != 1 else ())


def decode_header_clock_pages(data: bytes, sites: dict[str, AddressResult]) -> tuple[int, int, int] | None:
    """Derive page IDs from menu-array stores and the native lookup's ADD."""
    names = ("home_page_store", "single_pressure_page_store", "pressure_bar_page_store")
    if any(sites[name].address is None for name in (*names, "page_array_base")):
        return None
    off = sites["page_array_base"].address - FLASH_BASE
    if off < 0 or off + 4 > len(data):
        return None
    first, second = struct.unpack_from("<HH", data, off)
    if first & 0xFE00 == 0x1C00:  # ADDS Rd, Rn, #imm3
        base = (first >> 6) & 7
    elif first & 0xFFF0 == 0xF100 and second & 0xF000 == 0:
        base = second & 0xFF  # ADD.W Rd, Rn, #imm8, without rotation
    else:
        return None
    slots = [decode_str_row_index(data, sites[name].address) for name in names]
    if base % 4 or any(slot is None or slot * 4 < base for slot in slots):
        return None
    return tuple(slot - base // 4 for slot in slots)


def resolve_header_clock_candidates(
        fw: AS11Firmware,
        matcher: AddressMatcher,
        stubs: dict[str, AddressResult],
        reference: dict) -> HeaderClockCandidates:
    """Locate clock draw hooks, root constructor, and owned-timer callback."""
    data = fw.data
    sites = {
        name: matcher.site(reference[name])
        for name in (
            "draw_call", "root_ctor_call",
            "timer_callback_slot",
            "single_pressure_page_store",
            "pressure_bar_page_store", "page_array_base",
        )
        if name in reference
    }

    draw_stub = stubs["GuiPaint_DrawLocalizedTextById"]
    ctor_stub = stubs["user_interface_root_widget_ctor"]
    sites["draw_call"] = resolve_callsite(
        data, sites["draw_call"], draw_stub, "GuiPaint_DrawLocalizedTextById"
    )
    sites["root_ctor_call"] = resolve_callsite(
        data, sites["root_ctor_call"], ctor_stub, "root-widget constructor"
    )

    callback_name = (
        "user_interface_root_widget_status_blink_timer_callback_adjustor"
    )
    callback = stubs[callback_name]
    if callback.address is not None:
        slot, refs = unique_pointer(data, callback.address | 1)
        if slot is not None:
            sites["timer_callback_slot"] = AddressResult(
                reference["timer_callback_slot"],
                slot,
                "strong",
                "unique pointer to transferred root-widget timer callback",
                tuple(value for value in refs if value != slot),
            )

        branches = [
            target
            for address in range(callback.address, callback.address + 0x50, 2)
            if (target := thumb2_bw_target(data, address)) is not None
        ]
        if len(branches) == 1:
            old = stubs[
                "thunk_gui_timer_handle_reschedule_with_optional_delay"
            ]
            stubs[
                "thunk_gui_timer_handle_reschedule_with_optional_delay"
            ] = AddressResult(
                old.source_address,
                branches[0],
                "strong",
                "tail branch from transferred root-widget timer callback",
                old.alternatives,
            )

    # Tiny owned-object wrappers share the same load; distinguish their callees
    # and require a transferred caller before replacing the generic match.
    old = stubs["gui_owned_object_invalidate"]
    source_callee = thumb2_bw_target(matcher.source, old.source_address + 2)
    if image_bytes_at(matcher.source, old.source_address, 2) == "4068" and source_callee is not None:
        callee = matcher.function(source_callee)
        if callee.address is not None and callee.quality == "strong":
            wrappers = [
                FLASH_BASE + off
                for off in range(APPX_BASE, len(data) - 5, 2)
                if data[off:off + 2] == b"\x40\x68"
                and thumb2_bw_target(data, FLASH_BASE + off + 2) == callee.address
            ]
            if len(wrappers) == 1:
                calls = set(thumb2_bl_calls_to(data, wrappers[0]))
                for address in thumb2_bl_calls_to(matcher.source, old.source_address):
                    site = matcher.site(address)
                    if site.quality == "strong" and site.address in calls:
                        stubs["gui_owned_object_invalidate"] = AddressResult(
                            old.source_address,
                            wrappers[0],
                            "strong",
                            "unique owned-object wrapper to transferred callee; "
                            "transferred BL caller 0x%08X -> 0x%08X" % (address, site.address),
                            tuple(value for value in old.alternatives if value != wrappers[0]),
                        )
                        break

    localized = stubs["GuiPaint_DrawLocalizedTextById"]
    raw_draw = stubs["GuiPaint_DrawStringInRect"]
    if localized.address is not None and raw_draw.address is not None:
        calls = [
            (address, target)
            for address in range(localized.address, localized.address + 0x60, 2)
            if (target := thumb2_bl_target(data, address)) is not None
        ]
        raw_calls = [
            index for index, (_address, target) in enumerate(calls)
            if target == raw_draw.address
        ]
        if len(raw_calls) == 1 and raw_calls[0] > 0:
            old = stubs["gui_localized_text_font_slot_for_id"]
            stubs["gui_localized_text_font_slot_for_id"] = AddressResult(
                old.source_address,
                calls[raw_calls[0] - 1][1],
                "strong",
                "call immediately before localized text reaches raw drawing",
                old.alternatives,
            )

    text_ids = {
        "home_text_id": find_exact_gui_text_id(fw, "Home"),
        "empty_text_id": find_exact_gui_text_id(fw, ""),
    }
    sites["home_page_store"] = resolve_home_page_store(data, reference["home_page_store"], text_ids["home_text_id"])
    return HeaderClockCandidates(sites, text_ids, decode_header_clock_pages(data, sites))


def resolve_screen_keep_awake_candidates(
        data: bytes,
        matcher: AddressMatcher,
        stubs: dict[str, AddressResult],
        reference: dict) -> ScreenKeepAwakeCandidates:
    """Locate the touch, UI-consumer, and LCD-fade integration sites."""
    sites = {
        name: matcher.site(reference[name])
        for name in (
            "touch_report_vtable_slot",
            "process_touch_events_call",
            "fade_transition_call",
            "target_intensity_call",
        )
    }
    sites["runtime_state_init"] = matcher.site(
        reference["runtime_state_init"]["address"]
    )

    report = stubs["touch_screen_controller_process_report"]
    if report.address is not None:
        slot, refs = unique_pointer(data, report.address | 1)
        if slot is not None:
            sites["touch_report_vtable_slot"] = AddressResult(
                reference["touch_report_vtable_slot"],
                slot,
                "strong",
                "unique pointer to transferred touch-report processor",
                tuple(value for value in refs if value != slot),
            )

    sites["process_touch_events_call"] = resolve_callsite(
        data,
        sites["process_touch_events_call"],
        stubs["user_interface_process_touch_events"],
        "user-interface touch-event consumer",
    )
    sites["fade_transition_call"] = resolve_callsite(
        data,
        sites["fade_transition_call"],
        stubs["led_channel_schedule_transition"],
        "LED timeout transition",
    )
    sites["target_intensity_call"] = resolve_callsite(
        data, sites["target_intensity_call"],
        stubs["led_channel_select_target_intensity"], "LED target intensity selector")
    return ScreenKeepAwakeCandidates(sites)


def resolve_backlight_candidates(matcher: AddressMatcher, reference: dict) -> dict[str, AddressResult]:
    """Locate the immediate loads and compares within their native functions."""
    sites = {}
    for name, address in reference.items():
        result = matcher.site(address)
        if result.address is not None:
            # Hysteresis gained extra code in newer releases. Local instruction
            # matching corrects the offset suggested by the surrounding islands.
            matches, width = matcher._local_prefix_matches(address, result.address)
            selected = matches[0] if len(matches) == 1 else None
            if selected is None and result.address in matches:
                selected = result.address
            result = AddressResult(address, selected,
                result.quality if selected is not None else "missing",
                "%s; %d-byte instruction prefix, %d matches" % (result.evidence, width, len(matches)),
                tuple(matches) if selected is None else ())
        sites[name] = result
    return sites


def resolve_scroll_animation_candidate(
        data: bytes, stubs: dict[str, AddressResult], reference: dict) -> AddressResult:
    """Find the clamped step store in the transferred scroller constructor."""
    ctor = stubs["GuiScroller_ctor"]
    matches = []
    if ctor.address is not None:
        start = ctor.address - FLASH_BASE
        # The older layout stores the step before initializing the position;
        # the newer layout initializes the target before storing the step.
        patterns = (bytes.fromhex("d8bf0a23ab6305f13c03"),
                    bytes.fromhex("d8bf0a2329640121ab63"))
        matches = [FLASH_BASE + off + 4 for off in range(start, start + 0x100, 2)
                   if any(data[off:off + len(pattern)] == pattern for pattern in patterns)]
    if len(matches) == 1:
        return AddressResult(reference["step_init"], matches[0], ctor.quality,
            "unique minimum-10 clamp and step store in GuiScroller_ctor")
    return AddressResult(reference["step_init"], None, "missing",
        "found %d clamped step stores in transferred constructor" % len(matches), tuple(matches))


def resolve_ble_oxi_fallback_candidates(
        data: bytes, matcher: AddressMatcher, stubs: dict[str, AddressResult],
        reference: dict) -> dict[str, AddressResult]:
    """Locate OXI interface slots from their transferred native methods.

    The C payload's object layout and BGAPI state/event constants still need
    review on a new release; finding the slots does not validate that ABI.
    """
    sites = {}
    for name, address in reference.items():
        method = stubs[name]
        slot, refs = unique_pointer(data, method.address | 1) if method.address is not None else (None, ())
        if slot is not None:
            sites[name] = AddressResult(address, slot, method.quality,
                "unique pointer to transferred OXI method; review client layout", refs)
        else:
            sites[name] = matcher.site(address)
    return sites


def tss_switch_pointers(firmware: AS11Firmware, stubs: dict[str, AddressResult]) -> list[int]:
    """Return literals holding the TSS DataItem-switch object address."""
    # The constructor call loads R1 with the TSS var ID and R0 from a literal
    # containing the switch object address.
    data = firmware.data
    tss = firmware._resolve_var_ident("TSS")
    switch_ctor = stubs.get("GuiDataItemSwitch_ctor")
    pointers = []
    if tss is not None and switch_ctor is not None and switch_ctor.address is not None:
        for call in thumb2_bl_calls_to(data, switch_ctor.address):
            if thumb2_mov_immediate(data, call - 8, register=1) != tss:
                continue
            first, second = struct.unpack_from("<HH", data, call - 4 - FLASH_BASE)
            if first == 0xF8DF and second >> 12 == 0:
                pointers.append((call & ~3) + (second & 0xFFF))
    return pointers


def resolve_therapy_screen_style_sites(
        firmware: AS11Firmware, stubs: dict[str, AddressResult],
        reference: dict) -> dict[str, AddressResult]:
    """Locate the native PressureBar registration and TSS==1 consumer calls."""
    data = firmware.data
    tss = firmware._resolve_var_ident("TSS")
    pointers = tss_switch_pointers(firmware, stubs)
    switch = struct.unpack_from("<I", data, pointers[0] - FLASH_BASE)[0] if len(pointers) == 1 else None
    registrations = []
    add = stubs.get("GuiSwitchAction_add")
    if switch is not None and add is not None and add.address is not None:
        for call in thumb2_bl_calls_to(data, add.address):
            # ldr r4,[pc,#imm] (switch); movs r1,#1; movs r0,r4; bl add.
            load = struct.unpack_from("<H", data, call - 6 - FLASH_BASE)[0]
            literal = ((call - 2) & ~3) + (load & 0xFF) * 4
            if (data[call - 4 - FLASH_BASE:call - FLASH_BASE] == bytes.fromhex("01212000") and
                    load & 0xFF00 == 0x4C00 and
                    struct.unpack_from("<I", data, literal - FLASH_BASE)[0] == switch):
                registrations.append(call)
    reads = []
    read = stubs["DataItem_read_value_by_id"]
    if tss is not None and read.address is not None:
        # movw/mov.w r0,#TSS; bl read; cmp r0,#1. The switch constructor uses R1.
        reads = [call for call in thumb2_bl_calls_to(data, read.address)
                 if thumb2_mov_immediate(data, call - 4, register=0) == tss and
                 data[call + 4 - FLASH_BASE:call + 6 - FLASH_BASE] == b"\x01\x28"]
    sites = {}
    for name, calls, evidence in (
            ("pressure_bar_registration_call", registrations, "TSS switch value-1 registrations"),
            ("pressure_bar_style_read_call", reads, "TSS reads compared with PressureBar")):
        sites[name] = AddressResult(
            reference.get(name, 0), calls[0] if len(calls) == 1 else None,
            "strong" if len(calls) == 1 else "missing", "%s: %d" % (evidence, len(calls)),
            tuple(calls) if len(calls) != 1 else (),
        )
    return sites


def resolve_flow_wave_candidates(
        firmware: AS11Firmware, matcher: AddressMatcher, stubs: dict[str, AddressResult],
        reference: dict) -> dict[str, AddressResult]:
    """Locate the reclaimed page construction and native TSS selector."""
    # Block boundaries are candidates, not proof that no branch enters their
    # interior. Review control flow and the payload's native widget layouts
    # alongside these addresses when porting to another APPX.
    data = firmware.data
    sites = {name: matcher.site(address) for name, address in reference.items()}
    name = "user_interface_update_gui_state_and_cache"
    # A changed prologue can leave a match inside the update function. Its
    # caller identifies the entry; only accept a call into that matched body.
    function = stubs[name]
    call = sites["gui_update_call"]
    if function.quality == "weak" and function.address is not None:
        entries = {
            target for address in ((call.address,) if call.address else ()) + call.alternatives
            if (target := thumb2_bl_target(data, address)) is not None
            and abs(function.address - target) <= 16
        }
        if len(entries) == 1:
            stubs[name] = AddressResult(function.source_address, entries.pop(), "strong",
                                       "GUI update call resolves the entry of the matched function body")
    sites["gui_update_call"] = resolve_callsite(data, sites["gui_update_call"], stubs[name], name)
    name = "GuiMenuCentre_is_therapy_page"
    for site in ("therapy_page_state_call", "therapy_page_policy_call"):
        sites[site] = resolve_callsite(data, sites[site], stubs[name], name)

    pointers = tss_switch_pointers(firmware, stubs)
    sites["tss_switch_pointer"] = AddressResult(
        reference["tss_switch_pointer"], pointers[0] if len(pointers) == 1 else None,
        "strong" if len(pointers) == 1 else "missing",
        "TSS DataItem-switch constructor: %d pointer literals" % len(pointers),
        tuple(pointers) if len(pointers) != 1 else (),
    )
    return sites


def find_custom_text_lookup(fw: AS11Firmware, localized_draw: int | None):
    """Find the decoder by its reference to this image's language-row table."""
    if not fw._ensure_gui_text_decoder():
        return None, None, None
    data = fw.data
    matches = []
    # mov r3,r0; mov/uxth r2,r6; mov r1,r5; mov r0,r4; pop {r4-r6,lr}; b.w decoder
    epilogue = rb"\x03\x46(?:\x32\x46|\xb2\xb2)\x29\x46\x20\x46\xbd\xe8\x70\x40"
    for match in re.finditer(epilogue, data):
        site = FLASH_BASE + match.end()
        target = thumb2_bw_target(data, site)
        if target is None or not FLASH_BASE + APPX_BASE <= target < FLASH_BASE + len(data) - 0x30:
            continue
        for addr in range(target, target + 0x30, 2):
            op = struct.unpack_from("<H", data, addr - FLASH_BASE)[0]
            if op >> 8 == 0x49:  # ldr r1, [pc, #imm]
                literal = ((addr + 4) & ~3) + 4 * (op & 0xFF)
                if fw.u32(literal - FLASH_BASE) == fw.gui_text_record_base:
                    matches.append((site, target))
                    break

    first = None
    if localized_draw is not None:
        # The neighbouring formatted-value draw supplies the no-label ID in
        # r7, then pushes it as the fifth formatter argument (str r7,[sp]).
        off = localized_draw - FLASH_BASE
        store = data.find(bytes.fromhex("009700234322"), off, off + 0xA0)
        if store >= 0:
            sentinel = thumb2_mov_immediate(data, FLASH_BASE + store - 8, register=7)
            if sentinel in (fw.gui_text_count, fw.gui_text_count - 1):
                first = sentinel + 1
    branch, decoder = matches[0] if len(matches) == 1 else (None, None)
    return branch, decoder, first


def resolve_custom_settings_candidates(
        firmware: AS11Firmware,
        matcher: AddressMatcher,
        stubs: dict[str, AddressResult],
        reference: dict) -> CustomSettingsCandidates:
    """Locate the clinical-menu hook and the stock Reminders resources."""
    data = firmware.data
    firmware._ensure_option_table()
    enum_table_off = firmware.opt_table_off
    rpc_enum_symbols = AddressResult(
        reference["rpc_enum_symbols"],
        (
            firmware.off_to_addr(enum_table_off)
            if enum_table_off is not None else None
        ),
        "strong" if enum_table_off is not None else "missing",
        "structurally decoded RPC enum symbol table",
    )
    reminders = reference["reclaim"]["reminders"]
    sites = {
        "scroller_call": matcher.site(reference["menu"]["scroller_call"]),
    }
    for name in ("gui_enum_count_pointer", "gui_enum_table_pointer"):
        sites[name] = matcher.site(reference[name])
    branch, decoder, first_text_id = find_custom_text_lookup(firmware, stubs["GuiPaint_DrawLocalizedTextById"].address)
    for name, value in (("text_lookup_branch", branch), ("text_decode", decoder)):
        sites[name] = AddressResult(reference[name], value, "strong" if value is not None else "missing",
                                    "language-row table referenced by the tail-called text decoder")
    for name in ("row_call", "row_label", "row_store", "scheduler_call"):
        value = reminders[name]
        sites[name] = matcher.site(
            value[0] if isinstance(value, tuple) else value
        )
    for name in ("row_build_start", "row_build_end"):
        if name in reminders:
            sites[name] = matcher.site(reminders[name])

    row_constructor = matcher.function(reminders["row_call"][1])
    scheduler_target = matcher.function(reminders["scheduler_call"][1])

    # Calls provide stronger identities than surrounding bytes. In particular,
    # the scroller call can recover GuiScroller_ctor when its entry itself moved
    # too far for the generic function matcher.
    scroller_stub = stubs.get("GuiScroller_ctor")
    if scroller_stub is not None:
        sites["scroller_call"] = resolve_callsite(
            data,
            sites["scroller_call"],
            scroller_stub,
            "GuiScroller_ctor",
        )
        scroller_site = sites["scroller_call"]
        if scroller_stub.address is None and scroller_site.address is None:
            valid_calls = []
            for candidate in scroller_site.alternatives:
                target = thumb2_bl_target(data, candidate)
                if target is not None:
                    valid_calls.append((candidate, target))
            if len(valid_calls) == 1:
                call, target = valid_calls[0]
                sites["scroller_call"] = AddressResult(
                    source_address=scroller_site.source_address,
                    address=call,
                    quality="strong",
                    evidence="only local byte candidate that decodes as BL",
                    alternatives=tuple(
                        value for value in scroller_site.alternatives
                        if value != call
                    ),
                )
                stubs["GuiScroller_ctor"] = AddressResult(
                    source_address=scroller_stub.source_address,
                    address=target,
                    quality="strong",
                    evidence="target of transferred clinical scroller BL",
                    alternatives=scroller_stub.alternatives,
                )

    sites["row_call"] = resolve_callsite(
        data, sites["row_call"], row_constructor, "Reminders row constructor"
    )
    sites["scheduler_call"] = resolve_callsite(
        data, sites["scheduler_call"], scheduler_target, "reminder scheduler"
    )

    row_call = sites["row_call"].address
    if row_call is not None:
        # Recover the label load and array store from their roles around the
        # transferred constructor call instead of transferring them separately.
        label_load = find_row_label_load(data, row_call)
        if label_load is not None:
            current = sites["row_label"]
            sites["row_label"] = AddressResult(
                source_address=current.source_address,
                address=label_load[0],
                quality="strong",
                evidence=(
                    "immediate GUI label load before transferred row constructor"
                ),
                alternatives=tuple(
                    value for value in dict.fromkeys(
                        ([current.address] if current.address is not None else [])
                        + list(current.alternatives)
                    )
                    if value != label_load[0]
                ),
            )

        row_store = find_row_array_store(data, row_call)
        if row_store is not None:
            current = sites["row_store"]
            sites["row_store"] = AddressResult(
                source_address=current.source_address,
                address=row_store,
                quality="strong",
                evidence=(
                    "STR.W r0 into clinical item array after row constructor"
                ),
                alternatives=tuple(
                    value for value in dict.fromkeys(
                        ([current.address] if current.address is not None else [])
                        + list(current.alternatives)
                    )
                    if value != row_store
                ),
            )

    row_cluster = ("row_label", "row_call", "row_store")
    if all(sites[name].address is not None for name in row_cluster):
        # The three instructions form one menu-row construction sequence. Its
        # preserved geometry is independent corroboration for all three sites.
        reference_addresses = {name: reminders[name][0] for name in row_cluster}
        target_addresses = {name: sites[name].address for name in row_cluster}
        reference_deltas = {
            name: reference_addresses[name] - reference_addresses["row_call"]
            for name in row_cluster
        }
        target_deltas = {
            name: target_addresses[name] - target_addresses["row_call"]
            for name in row_cluster
        }
        if target_deltas == reference_deltas:
            for name in row_cluster:
                sites[name] = corroborate(
                    sites[name],
                    "Reminders row cluster preserves reference geometry",
                )

    return CustomSettingsCandidates(
        rpc_enum_symbols=rpc_enum_symbols,
        rpc_enum_symbol_count=(
            firmware.opt_table_count if enum_table_off is not None else None
        ),
        sites=sites,
        first_text_id=first_text_id,
        row_constructor=row_constructor,
        scheduler_target=scheduler_target,
        reference_reminders=reminders,
    )


def resolve_asv_candidates(
        target_fw: AS11Firmware,
        reference_fw: AS11Firmware,
        stubs: dict[str, AddressResult],
        reference: dict) -> AsvCandidates:
    """Locate the native ASV callback slot and matching GUI label ID."""
    asv_stub = stubs.get("AsvFeature_update")
    vtable_slot = None
    pointer_refs: tuple[int, ...] = ()
    if asv_stub is not None and asv_stub.address is not None:
        vtable_slot, pointer_refs = unique_pointer(
            target_fw.data, asv_stub.address | 1
        )

    reference_label = None
    label_ids: tuple[int, ...] = ()
    if reference_fw._ensure_gui_text_decoder():
        reference_label = reference_fw.decode_gui_text(
            reference["label_id"], 0
        )
        label_ids = tuple(exact_gui_text_ids(target_fw, reference_label))
    return AsvCandidates(
        vtable_slot=vtable_slot,
        pointer_refs=pointer_refs,
        reference_label=reference_label,
        label_ids=label_ids,
    )


def resolve_ota_compatibility_candidates(
        target_data: bytes,
        reference_data: bytes,
        matcher: AddressMatcher,
        reference_release: str) -> OtaCompatibilityCandidates:
    """Recover compatibility fingerprints from the upgrade-verifier table."""
    preset = AS11_OTA_COMPATIBILITY_FINGERPRINT_PRESETS.get(reference_release)
    if preset is None:
        return OtaCompatibilityCandidates(
            AddressResult(
                0, None, "missing",
                "reference release has no reviewed compatibility fingerprint preset",
            ),
            None,
            None,
        )

    # The verifier table stores FGBL/APPL before CONF/APPL. Their values change
    # with the release, so the unchanged table suffix is a better anchor than
    # either value. Generic address transfer is the fallback.
    pair = struct.pack(
        "<II",
        preset["fgbl_appl_compatibility_fingerprint"],
        preset["conf_appl_compatibility_fingerprint"],
    )
    source_off = reference_data.find(pair, APPX_BASE)
    if source_off < 0:
        return OtaCompatibilityCandidates(
            AddressResult(
                0, None, "missing",
                "reviewed fingerprint pair not found in reference firmware",
            ),
            None,
            None,
        )
    source_address = FLASH_BASE + source_off
    if reference_data.find(pair, source_off + 1) >= 0:
        return OtaCompatibilityCandidates(
            AddressResult(
                source_address, None, "missing",
                "reviewed fingerprint pair is not unique in reference firmware",
            ),
            None,
            None,
        )

    table = None
    for width in (32, 24, 16, 12):
        suffix = reference_data[source_off + 8:source_off + 8 + width]
        if len(suffix) != width or not matcher._useful(suffix):
            continue
        found = target_data.find(suffix, APPX_BASE)
        if found < 0 or target_data.find(suffix, found + 1) >= 0:
            continue
        target_off = found - 8
        if target_off % 4 != source_off % 4:
            continue
        table = AddressResult(
            source_address,
            FLASH_BASE + target_off,
            "strong",
            "unique %d-byte verifier-table suffix" % width,
        )
        break
    if table is None:
        table = matcher.site(source_address)
    if table.address is None:
        return OtaCompatibilityCandidates(table, None, None)
    target_off = table.address - FLASH_BASE
    if target_off < APPX_BASE or target_off + 8 > len(target_data):
        return OtaCompatibilityCandidates(
            AddressResult(
                source_address, None, "missing",
                "transferred fingerprint pair lies outside APPX",
                table.alternatives,
            ),
            None,
            None,
        )
    (fgbl_appl_compatibility_fingerprint,
     conf_appl_compatibility_fingerprint) = struct.unpack_from(
         "<II", target_data, target_off)
    return OtaCompatibilityCandidates(
        table,
        conf_appl_compatibility_fingerprint,
        fgbl_appl_compatibility_fingerprint,
    )


def resolve_timezone_menu_warning_action(
        target_fw: AS11Firmware,
        matcher: AddressMatcher,
        source_address: int) -> AddressResult:
    """Corroborate the Time Zone row's saved-history warning action."""
    direct = matcher.site(source_address)
    tzg_var_id = target_fw._resolve_var_ident("TZG")
    dispatch = (
        target_fw.dispatch_var_id(tzg_var_id)
        if tzg_var_id is not None else None
    )
    if dispatch is None or dispatch[0] != "g[5]":
        return AddressResult(
            source_address, None, "missing",
            "TZG does not resolve to a g[5] descriptor",
            direct.alternatives,
        )

    seeds = []
    if direct.address is not None:
        seeds.append(direct.address)
    seeds.extend(direct.alternatives)
    seeds.extend(
        candidate.address
        for candidate in matcher.raw_candidates(source_address)
    )

    matches = []
    data = target_fw.data
    for seed in dict.fromkeys(seeds):
        start = max(FLASH_BASE + APPX_BASE, seed - 0x10)
        end = min(FLASH_BASE + len(data) - 4, seed + 0x12)
        for address in range(start & ~1, end + 1, 2):
            first_target = thumb2_bl_target(data, address)
            off = address - FLASH_BASE
            if first_target is None or struct.unpack_from(
                    "<H", data, off + 4)[0] != 0x200C:
                continue

            tzg_loads = []
            row_alloc_setups = []
            for candidate in range(address + 4, address + 0x30, 2):
                candidate_off = candidate - FLASH_BASE
                if struct.unpack_from("<H", data, candidate_off)[0] == 0x2050:
                    row_alloc_setups.append(candidate)
                if (thumb2_movw_immediate(data, candidate, register=1) ==
                        tzg_var_id):
                    tzg_loads.append(candidate)
            if len(tzg_loads) != 1 or len(row_alloc_setups) != 1:
                continue
            load_off = tzg_loads[0] - FLASH_BASE
            if struct.unpack_from("<H", data, load_off - 2)[0] != 0x2201:
                continue
            later_targets = [
                target
                for candidate in range(
                    row_alloc_setups[0] - 8, row_alloc_setups[0], 2
                )
                if (target := thumb2_bl_target(data, candidate)) is not None
            ]
            if later_targets == [first_target]:
                matches.append(address)

    matches = list(dict.fromkeys(matches))
    if len(matches) != 1:
        return AddressResult(
            source_address, None, "missing",
            "found %d structurally matching Time Zone warning actions" %
            len(matches),
            tuple(matches) or direct.alternatives,
        )
    evidence = (
        "unique warning-action prepend followed by resolved TZG=1 action"
    )
    if direct.address == matches[0] or matches[0] in direct.alternatives:
        evidence += "; generic site transfer agrees"
    return AddressResult(source_address, matches[0], "strong", evidence)


def resolve_timezone_write_candidates(
        target_fw: AS11Firmware,
        matcher: AddressMatcher,
        reference: dict) -> TimezoneWriteCandidates:
    """Transfer the time-zone metadata, data-rule, and menu-action sites."""
    metadata = matcher.site(reference["metadata_gate"]["address"])
    source_gate = reference["data_rule_gate"]["address"]
    direct_data_rule_gate = matcher.site(source_gate)
    source_gate_off = source_gate - FLASH_BASE
    prologues = []
    for signature in (bytes.fromhex("f0b58db0"), bytes.fromhex("78b58db0")):
        start = max(APPX_BASE, source_gate_off - 0x60)
        while True:
            found = matcher.source.find(signature, start, source_gate_off)
            if found < 0:
                break
            prologues.append(found)
            start = found + 1
    if len(prologues) != 1:
        data_rule_gate = AddressResult(
            source_gate, None, "missing",
            "reference time-zone data-rule prologue is not unique",
        )
        return TimezoneWriteCandidates({
            "metadata_gate": metadata,
            "data_rule_gate": data_rule_gate,
            "menu_warning_action": resolve_timezone_menu_warning_action(
                target_fw, matcher,
                reference["menu_warning_action"]["address"]
            ),
        })

    source_callback = FLASH_BASE + prologues[0]
    callback = matcher.function(source_callback)
    body_candidates = matcher.raw_candidates(source_callback)
    body_strong = bool(
        body_candidates
        and body_candidates[0].score >= 80
        and body_candidates[0].support >= 15
    )
    matches = []
    callback_candidates = []
    if callback.address is not None:
        callback_candidates.append(callback.address)
    callback_candidates.extend(callback.alternatives)
    for callback_address in dict.fromkeys(callback_candidates):
        callback_off = callback_address - FLASH_BASE
        end = min(len(matcher.target), callback_off + 0x80)
        patterns = (
            bytes.fromhex("17ead47f0ed06846"),
            bytes.fromhex("16ead47f0ed06846"),
            bytes.fromhex("002f00bf0ed06846"),
            bytes.fromhex("002e00bf0ed06846"),
        )
        for pattern in patterns:
            start = callback_off
            while True:
                found = matcher.target.find(pattern, start, end)
                if found < 0:
                    break
                matches.append(FLASH_BASE + found)
                start = found + 1
    matches = list(dict.fromkeys(matches))
    if len(matches) == 1:
        direct_agreement = (
            direct_data_rule_gate.address == matches[0]
            or matches[0] in direct_data_rule_gate.alternatives
        )
        quality = (
            "strong" if direct_agreement or body_strong else callback.quality
        )
        evidence = "unique FTS gate in transferred time-zone data rule: %s" % callback.evidence
        if direct_agreement:
            evidence += "; direct site transfer agrees"
        elif body_strong:
            evidence += "; strong body transfer"
        data_rule_gate = AddressResult(
            source_gate,
            matches[0],
            quality,
            evidence,
        )
    else:
        data_rule_gate = AddressResult(
            source_gate,
            None,
            "missing",
            "found %d FTS gates in transferred time-zone data rule" %
            len(matches),
            tuple(matches),
        )
    return TimezoneWriteCandidates({
        "metadata_gate": metadata,
        "data_rule_gate": data_rule_gate,
        "menu_warning_action": resolve_timezone_menu_warning_action(
            target_fw, matcher,
            reference["menu_warning_action"]["address"]
        ),
    })


def resolve_cloud_firmware_change_candidates(
        target_data: bytes,
        matcher: AddressMatcher,
        reference: dict,
        stubs: dict[str, AddressResult]) -> CloudFirmwareChangeCandidates:
    """Locate the download gate and the ApplyFile callback pair."""
    download_source = reference["suppress_download"]["address"]
    download_direct = matcher.site(download_source)

    def literal_is(address: int | None, value: bytes) -> bool:
        if address is None:
            return False
        off = address - FLASH_BASE
        return 0 <= off <= len(target_data) - len(value) and target_data[off:off + len(value)] == value

    # Current releases compare FG, AM, and CM through one helper. Version 8.0.1
    # uses separate FG and CM predicate wrappers around the same configuration
    # lookup. In both layouts, the first CBNZ accepts flow-generator downloads.
    download_matches = []
    for off in range(APPX_BASE + 6, len(target_data) - 0x10, 2):
        address = FLASH_BASE + off
        branch = thumb16_compare_branch(target_data, address)
        if branch is None or not branch[0] or branch[1] != 0:
            continue
        accepted = branch[2]
        if not literal_is(accepted, bytes.fromhex("0120")):
            continue

        compare = thumb2_bl_target(target_data, address - 4)
        fg_literal = thumb16_adr_target(target_data, address - 6, register=1)
        if compare is not None and literal_is(fg_literal, b"FG\0"):
            compared_types = set()
            for candidate in range(address + 2, accepted, 2):
                literal = thumb16_adr_target(target_data, candidate, register=1)
                if not (literal_is(literal, b"AM\0") or literal_is(literal, b"CM\0")):
                    continue
                if any(
                        thumb2_bl_target(target_data, call) == compare
                        for call in range(candidate + 2, min(candidate + 12, accepted), 2)):
                    compared_types.add(bytes(
                        target_data[literal - FLASH_BASE:literal - FLASH_BASE + 2]
                    ))
            if compared_types == {b"AM", b"CM"}:
                download_matches.append(address)
                continue

        fg_predicate = compare
        cm_predicate = thumb2_bl_target(target_data, address + 4)
        second_branch = thumb16_compare_branch(target_data, address + 8)
        fg_type = None if fg_predicate is None else thumb16_adr_target(
            target_data, fg_predicate + 4, register=2
        )
        cm_type = None if cm_predicate is None else thumb16_adr_target(
            target_data, cm_predicate + 4, register=2
        )
        if (fg_predicate is not None and cm_predicate is not None and
                literal_is(fg_type, b"FG\0") and literal_is(cm_type, b"CM\0") and
                second_branch is not None and not second_branch[0] and
                second_branch[1] == 0):
            download_matches.append(address)
    if len(download_matches) == 1:
        download = download_matches[0]
        evidence = "FG type predicate and shared accepted branch"
        if (download_direct.address == download or
                download in download_direct.alternatives):
            evidence += "; generic site transfer agrees"
        download_result = AddressResult(
            download_source, download, "strong", evidence
        )
    else:
        download_result = AddressResult(
            download_source,
            None,
            "missing",
            "found %d flow-generator download gates" % len(download_matches),
            tuple(download_matches) or download_direct.alternatives,
        )

    # ApplyFile::enter tail-calls the Set(OtaUpgradeStatus=Apply) wrapper.
    # CheckFile::enter has the same body but selects the preceding operation.
    source_slot = reference["apply_file_vtable_slot"]
    enter = "upgrade_state_apply_file_enter"
    reported = "upgrade_state_apply_file_reported"
    entry = resolve_vtable_slot(target_data, source_slot + 4, stubs, enter)
    if entry.address is not None:
        selector = thumb2_bw_target(target_data, stubs[enter].address + 6)
        dispatcher = thumb16_branch_target(target_data, selector + 2) if selector is not None else None
        if (dispatcher is None or not literal_is(selector, b"\x03\x22") or
                not literal_is(selector - 4, b"\x02\x22") or
                thumb16_branch_target(target_data, selector - 2) != dispatcher):
            entry = AddressResult(source_slot + 4, None, "missing", "unexpected ApplyFile storage selector")

    # This short callback is ambiguous on its own. Confirm the transition
    # to Done (state 6) and the executor's set_state prologue at its target.
    if entry.address is not None:
        callback = struct.unpack_from("<I", target_data, entry.address - 4 - FLASH_BASE)[0] - 1
        set_state = thumb2_bw_target(target_data, callback + 4)
        if literal_is(callback, b"\xc0\x68\x06\x21") and literal_is(set_state, b"\x73\xb5\x04\x46\x01\xa9"):
            stubs[reported] = AddressResult(
                stubs[reported].source_address, callback, entry.quality, "ApplyFile status callback advances to Done"
            )
        else:
            stubs[reported] = AddressResult(
                stubs[reported].source_address, None, "missing", "unexpected ApplyFile status callback"
            )
    pair = resolve_vtable_slot(target_data, source_slot, stubs, reported, entry, -4)

    return CloudFirmwareChangeCandidates({
        "suppress_download": download_result,
        "apply_file_vtable_slot": pair,
    })


def resolve_port_candidates(
        target_fw: AS11Firmware,
        reference_fw: AS11Firmware,
        reference_key: str,
        reference_release: str) -> PortCandidates:
    """Resolve every version-specific input represented by the shared registry."""
    reference = AS11_PATCH_VERSIONS.get(reference_key)
    if reference is None:
        raise ValueError(
            "no reviewed patch data for reference APPX %s" % reference_key
        )
    required = (
        ("cloud FirmwareChange", "cloud_firmware_change"),
        ("RPC dispatcher", "rpc_dispatcher"),
        ("MOP dispatcher", "mop_callback_dispatcher"),
        ("time-zone write", "timezone_write"),
        ("header clock", "header_clock"),
        ("custom settings", "custom_settings"),
        ("ASV backup rate", "asv_backup_rate"),
    )
    for label, feature in required:
        if feature not in reference:
            raise ValueError(
                "%s is not ported to reference APPX %s" %
                (label, reference_key)
            )
        if reference[feature] is None:
            raise ValueError(
                "%s does not apply to reference APPX %s; use another "
                "reference image" % (label, reference_key)
            )

    matcher = AddressMatcher(reference_fw.data, target_fw.data)
    stubs = {
        name: matcher.function(address)
        for name, address in parse_stubs(reference_key).items()
    }
    for name in ("json_encoder_write_raw_span", "led_status_controller_singleton"):
        if name in stubs:
            stubs[name] = confirm_from_callers(matcher, stubs[name])
    cloud_firmware_change = resolve_cloud_firmware_change_candidates(
        target_fw.data, matcher, reference["cloud_firmware_change"], stubs
    )
    cellular_download = (
        resolve_cellular_download_candidates(
            target_fw.data, matcher, reference["cellular_download"], stubs
        )
        if "cellular_download" in reference else None
    )
    rpc_dispatcher = resolve_rpc_dispatcher_candidates(
        target_fw.data, reference["rpc_dispatcher"], stubs
    )
    mop = resolve_mop_candidates(
        target_fw.data, matcher, reference["mop_callback_dispatcher"]
    )
    timezone_write = resolve_timezone_write_candidates(
        target_fw, matcher, reference["timezone_write"]
    )
    header_clock = resolve_header_clock_candidates(
        target_fw, matcher, stubs, reference["header_clock"]
    )
    screen_keep_awake = (
        resolve_screen_keep_awake_candidates(
            target_fw.data, matcher, stubs, reference["screen_keep_awake"]
        )
        if "screen_keep_awake" in reference else None
    )
    custom_settings = resolve_custom_settings_candidates(
        target_fw, matcher, stubs, reference["custom_settings"]
    )
    # Pressure has duplicate GUI strings; use the first exact text ID, as in
    # the reviewed mapping. Missing labels remain TODOs in the bundle.
    therapy_screen_style = {}
    for name, text in (("label_id", "Therapy View"), ("simple", "Simple"),
                       ("pressure", "Pressure"), ("flow", "Flow"), ("auto", "Auto")):
        matches = exact_gui_text_ids(target_fw, text)
        therapy_screen_style[name] = matches[0] if matches else None
    therapy_screen_style_sites = resolve_therapy_screen_style_sites(
        target_fw, stubs, reference.get("therapy_screen_style") or {}
    )
    asv = resolve_asv_candidates(
        target_fw, reference_fw, stubs, reference["asv_backup_rate"]
    )
    ota_compatibility = resolve_ota_compatibility_candidates(
        target_fw.data,
        reference_fw.data,
        matcher,
        reference_release,
    )
    ble_oxi_fallback = (
        resolve_ble_oxi_fallback_candidates(target_fw.data, matcher, stubs, reference["ble_oxi_fallback"])
        if "ble_oxi_fallback" in reference else None
    )
    scroll_animation = (
        resolve_scroll_animation_candidate(target_fw.data, stubs, reference["scroll_animation"])
        if "scroll_animation" in reference else None
    )
    flow_wave = (
        resolve_flow_wave_candidates(target_fw, matcher, stubs, reference["flow_wave"])
        if reference.get("flow_wave") is not None else None
    )
    backlight = resolve_backlight_candidates(matcher, reference["backlight"]) if reference.get("backlight") else None
    airplane_reminder = None
    if reference.get("airplane_reminder") is not None:
        address = reference["airplane_reminder"]["address"]
        target = thumb2_bl_target(reference_fw.data, address)
        if target is None:
            raise ValueError("reference airplane reminder site is not a BL")
        airplane_reminder = resolve_callsite(
            target_fw.data, matcher.site(address), matcher.function(target), "airplane reminder")
    return PortCandidates(
        stubs, cloud_firmware_change, cellular_download, rpc_dispatcher, mop,
        timezone_write, header_clock, screen_keep_awake, custom_settings, therapy_screen_style, asv,
        ota_compatibility, ble_oxi_fallback, scroll_animation, flow_wave, airplane_reminder, backlight,
        therapy_screen_style_sites
    )


# Inputs generated directly from target firmware layout and descriptor data.
def generate_vars_header(fw: AS11Firmware, identity: Identity) -> str:
    """Generate the complete three-letter tag to var_id namespace."""
    by_tag: dict[str, int] = {}
    for var_id, tag in fw.name_buckets.items():
        if not re.fullmatch(r"[A-Z0-9]{3}", tag):
            raise ValueError("short tag %r cannot form a VAR_ID macro" % tag)
        previous = by_tag.get(tag)
        if previous is not None and previous != var_id:
            raise ValueError(
                "short tag %s maps to both 0x%04X and 0x%04X" %
                (tag, previous, var_id)
            )
        by_tag[tag] = var_id

    guard = "AS11_VARS_%s_H" % identity.appx_key.upper()
    lines = [
        "#ifndef %s" % guard,
        "#define %s" % guard,
        "",
        "/* Generated from the Air11 APPX %s descriptor namespace. */" %
        ".".join(identity.appx_version.split(".")[:3]),
    ]
    lines.extend(
        "#define VAR_ID_%s 0x%04Xu" % (tag, var_id)
        for tag, var_id in sorted(by_tag.items())
    )
    lines.extend(("", "#endif", ""))
    return "\n".join(lines)


def generated_cave(identity: Identity, data: bytes) -> tuple[int, int]:
    """Return the aligned erased APPL tail immediately before its identity."""
    end = identity.appx_offset
    start = end
    while start > APPX_BASE and data[start - 1] == 0xFF:
        start -= 1
    start = (start + 3) & ~3
    if start >= end or any(value != 0xFF for value in data[start:end]):
        raise ValueError("no contiguous erased APPL tail before APPX identity")
    return FLASH_BASE + start, FLASH_BASE + end


def image_bytes_at(
        data: bytes, address: int | None, size: int) -> str | None:
    if address is None:
        return None
    off = address - FLASH_BASE
    if off < 0 or off + size > len(data):
        return None
    return data[off:off + size].hex()


def parse_code_caves() -> dict[str, tuple[int, int]]:
    caves = {}
    for line in CODE_CAVES_PATH.read_text(encoding="ascii").splitlines():
        line = line.partition("#")[0].strip()
        if not line:
            continue
        version, region, start, end, _image_base, _runtime_base, _priority = line.split()
        if region != "appl":
            continue
        caves[version] = (int(start, 0), int(end, 0))
    return caves


# Known-answer checks compare candidates against metadata already reviewed for
# a target version. They measure autoporter coverage; they do not replace the
# manual review required for a genuinely new release.
def derived_candidate(
        value: object | None,
        source: AddressResult,
        evidence: str) -> CandidateValue:
    quality = source.quality if value is not None else "missing"
    return CandidateValue(value, quality, evidence)


def compare_candidate(
        component: str,
        expected: object,
        candidate: CandidateValue) -> SelfCheckItem:
    if candidate.value is None or candidate.quality != "strong":
        detail = candidate.quality
        if candidate.evidence:
            detail += ": " + candidate.evidence
        return SelfCheckItem(
            component, "missed", expected, candidate.value, detail
        )
    status = "recovered" if candidate.value == expected else "wrong"
    return SelfCheckItem(
        component, status, expected, candidate.value, candidate.evidence
    )


def self_check_candidates(
        target_fw: AS11Firmware,
        target_id: Identity,
        candidates: PortCandidates,
        vars_text: str,
        cave: tuple[int, int]) -> list[SelfCheckItem]:
    """Compare a generated bundle with the repository's reviewed target data."""
    expected_version = AS11_PATCH_VERSIONS.get(target_id.appx_key)
    if expected_version is None:
        raise ValueError(
            "self-check requires reviewed data for target APPX %s" %
            target_id.appx_key
        )

    checks = []
    expected_stubs = parse_stubs(target_id.appx_key)
    for name, expected in expected_stubs.items():
        result = candidates.stubs.get(name)
        candidate = (
            CandidateValue(result.address, result.quality, result.evidence)
            if result is not None
            else CandidateValue(None, "missing", "not present in reference stubs")
        )
        checks.append(compare_candidate("stub.%s" % name, expected, candidate))

    expected_vars_path = PATCHES_DIR / ("vars_%s.h" % target_id.appx_key)
    if not expected_vars_path.is_file():
        raise ValueError("self-check vars file does not exist: %s" % expected_vars_path)
    expected_vars = expected_vars_path.read_text(encoding="ascii")
    expected_vars_hash = hashlib.sha256(expected_vars.encode("ascii")).hexdigest()
    actual_vars_hash = hashlib.sha256(vars_text.encode("ascii")).hexdigest()
    checks.append(compare_candidate(
        "vars",
        expected_vars_hash,
        CandidateValue(actual_vars_hash, "strong", "SHA256 of generated header"),
    ))

    expected_caves = parse_code_caves()
    if target_id.appx_key not in expected_caves:
        raise ValueError(
            "self-check has no code cave for APPX %s" % target_id.appx_key
        )
    expected_cave = expected_caves[target_id.appx_key]
    cave_status = (
        "recovered"
        if cave[0] <= expected_cave[0] and cave[1] >= expected_cave[1]
        else "wrong"
    )
    checks.append(SelfCheckItem(
        "code_cave",
        cave_status,
        expected_cave,
        cave,
        "generated erased tail must contain the reviewed allocation range",
    ))

    cloud_expected = expected_version.get("cloud_firmware_change")
    if cloud_expected is not None:
        gate = candidates.cloud_firmware_change.sites["suppress_download"]
        for field, value in (("address", gate.address),
                             ("before", image_bytes_at(target_fw.data, gate.address, 2)),
                             ("after", "00bf" if gate.address is not None else None)):
            checks.append(compare_candidate(
                "cloud_firmware_change.suppress_download" + ("" if field == "address" else "_" + field),
                cloud_expected["suppress_download"][field],
                CandidateValue(value, gate.quality, gate.evidence),
            ))
        slot = candidates.cloud_firmware_change.sites["apply_file_vtable_slot"]
        checks.append(compare_candidate(
            "cloud_firmware_change.apply_file_vtable_slot",
            cloud_expected["apply_file_vtable_slot"],
            CandidateValue(slot.address, slot.quality, slot.evidence),
        ))

    cellular_expected = expected_version.get("cellular_download")
    if cellular_expected is not None:
        cellular = candidates.cellular_download
        if cellular is None:
            for name in (
                    "task_pointer_slot", "can_start_vtable_slot",
                    "set_state_prologue"):
                checks.append(compare_candidate(
                    "cellular_download.%s" % name,
                    cellular_expected[name],
                    CandidateValue(
                        None, "missing",
                        "reference APPX has no cellular-download metadata",
                    ),
                ))
        else:
            for name in ("task_pointer_slot", "can_start_vtable_slot"):
                result = getattr(cellular, name)
                checks.append(compare_candidate(
                    "cellular_download.%s" % name,
                    cellular_expected[name],
                    CandidateValue(
                        result.address, result.quality, result.evidence
                    ),
                ))
            set_state = candidates.stubs.get(
                "upgrade_command_executor_set_state"
            )
            checks.append(compare_candidate(
                "cellular_download.set_state_prologue",
                cellular_expected["set_state_prologue"],
                CandidateValue(
                    cellular.set_state_prologue,
                    set_state.quality if set_state is not None else "missing",
                    "first four bytes of transferred state setter",
                ),
            ))

    rpc_dispatcher_expected = expected_version.get("rpc_dispatcher")
    if rpc_dispatcher_expected is not None:
        result = candidates.rpc_dispatcher.init_entry
        checks.append(compare_candidate(
            "rpc_dispatcher.init_entry",
            rpc_dispatcher_expected["init_entry"],
            CandidateValue(result.address, result.quality, result.evidence),
        ))

    mop_expected = expected_version.get("mop_callback_dispatcher")
    if mop_expected is not None:
        writeback = candidates.mop.writeback
        checks.append(compare_candidate(
            "mop_callback_dispatcher.writeback",
            mop_expected["writeback"],
            CandidateValue(writeback.address, writeback.quality, writeback.evidence),
        ))
        checks.append(compare_candidate(
            "mop_callback_dispatcher.vtable_slot",
            mop_expected["vtable_slot"],
            derived_candidate(
                candidates.mop.vtable_slot,
                writeback,
                "unique pointer to transferred writeback",
            ),
        ))

    timezone_expected = expected_version.get("timezone_write")
    if timezone_expected is not None:
        for name in ("metadata_gate", "data_rule_gate", "menu_warning_action"):
            result = candidates.timezone_write.sites[name]
            checks.append(compare_candidate(
                "timezone_write.%s" % name,
                timezone_expected[name]["address"],
                CandidateValue(result.address, result.quality, result.evidence),
            ))

    header_clock_expected = expected_version.get("header_clock")
    if header_clock_expected is not None:
        for name in (
                "draw_call", "root_ctor_call",
                "timer_callback_slot", "home_page_store", "single_pressure_page_store",
                "pressure_bar_page_store", "page_array_base"):
            if name not in header_clock_expected:
                continue
            expected = header_clock_expected[name]
            result = candidates.header_clock.sites[name]
            checks.append(compare_candidate(
                "header_clock.%s" % name,
                expected,
                CandidateValue(result.address, result.quality, result.evidence),
            ))
        page_sites = [candidates.header_clock.sites[name] for name in (
            "home_page_store", "single_pressure_page_store", "pressure_bar_page_store", "page_array_base")]
        checks.append(compare_candidate(
            "header_clock.page_ids", header_clock_expected["page_ids"],
            CandidateValue(candidates.header_clock.page_ids,
                           "strong" if all(site.quality == "strong" for site in page_sites) else "weak",
                           "native menu-array stores relative to the lookup base"),
        ))
        for name in ("home_text_id", "empty_text_id"):
            if name not in header_clock_expected:
                continue
            value = candidates.header_clock.text_ids[name]
            checks.append(compare_candidate(
                "header_clock.%s" % name,
                header_clock_expected[name],
                CandidateValue(
                    value,
                    "strong" if value is not None else "missing",
                    "unique exact English GUI text match",
                ),
            ))

    screen_expected = expected_version.get("screen_keep_awake")
    if screen_expected is not None:
        screen = candidates.screen_keep_awake
        for name in (
                "touch_report_vtable_slot",
                "process_touch_events_call",
                "fade_transition_call",
                "target_intensity_call"):
            result = (
                screen.sites[name]
                if screen is not None else
                AddressResult(0, None, "missing", "reference has no patch data")
            )
            checks.append(compare_candidate(
                "screen_keep_awake.%s" % name,
                screen_expected[name],
                CandidateValue(result.address, result.quality, result.evidence),
            ))

        state_result = (
            screen.sites["runtime_state_init"]
            if screen is not None else
            AddressResult(0, None, "missing", "reference has no patch data")
        )
        state_expected = screen_expected["runtime_state_init"]
        checks.append(compare_candidate(
            "screen_keep_awake.runtime_state_init",
            state_expected["address"],
            CandidateValue(
                state_result.address,
                state_result.quality,
                state_result.evidence,
            ),
        ))
        checks.append(compare_candidate(
            "screen_keep_awake.runtime_state_init_before",
            state_expected["before"],
            derived_candidate(
                image_bytes_at(target_fw.data, state_result.address, 4),
                state_result,
                "bytes at transferred channel-state initialization",
            ),
        ))

    for name, value in expected_version.get("ble_oxi_fallback", {}).items():
        result = (candidates.ble_oxi_fallback or {}).get(
            name, AddressResult(0, None, "missing", "reference has no patch data"))
        checks.append(compare_candidate("ble_oxi_fallback.%s" % name, value,
            CandidateValue(result.address, result.quality, result.evidence)))

    for name, value in expected_version.get("backlight", {}).items():
        result = (candidates.backlight or {}).get(
            name, AddressResult(0, None, "missing", "reference has no patch data"))
        checks.append(compare_candidate("backlight.%s" % name, value,
            CandidateValue(result.address, result.quality, result.evidence)))

    reminder_expected = expected_version.get("airplane_reminder")
    if reminder_expected is not None:
        result = candidates.airplane_reminder or AddressResult(0, None, "missing", "reference has no patch data")
        checks.append(compare_candidate("airplane_reminder.address", reminder_expected["address"],
            CandidateValue(result.address, result.quality, result.evidence)))
        checks.append(compare_candidate("airplane_reminder.before", reminder_expected["before"],
            derived_candidate(image_bytes_at(target_fw.data, result.address, 4), result,
                              "call to standby airplane-mode reminder")))

    scroll_expected = expected_version.get("scroll_animation")
    if scroll_expected is not None:
        result = candidates.scroll_animation or AddressResult(0, None, "missing", "reference has no patch data")
        checks.append(compare_candidate("scroll_animation.step_init", scroll_expected["step_init"],
            CandidateValue(result.address, result.quality, result.evidence)))
        checks.append(compare_candidate("scroll_animation.before", scroll_expected["before"],
            derived_candidate(image_bytes_at(target_fw.data, result.address, 6), result,
                              "displaced instructions and native step store")))

    for name, value in (expected_version.get("flow_wave") or {}).items():
        result = (candidates.flow_wave or {}).get(
            name, AddressResult(0, None, "missing", "reference has no patch data"))
        checks.append(compare_candidate("flow_wave.%s" % name, value,
            CandidateValue(result.address, result.quality, result.evidence)))

    custom_expected = expected_version.get("custom_settings")
    if custom_expected is not None:
        enum_table = candidates.custom_settings.rpc_enum_symbols
        checks.append(compare_candidate(
            "custom_settings.rpc_enum_symbols",
            custom_expected["rpc_enum_symbols"],
            CandidateValue(
                enum_table.address, enum_table.quality, enum_table.evidence
            ),
        ))
        checks.append(compare_candidate(
            "custom_settings.rpc_enum_symbol_count",
            custom_expected["rpc_enum_symbol_count"],
            CandidateValue(
                candidates.custom_settings.rpc_enum_symbol_count,
                enum_table.quality,
                "record count of structurally decoded RPC enum symbol table",
            ),
        ))

        sites = candidates.custom_settings.sites
        first = candidates.custom_settings.first_text_id
        checks.append(compare_candidate("custom_settings.first_custom_text_id", custom_expected["first_custom_text_id"],
                                        CandidateValue(first, "strong" if first is not None else "missing", "ID after formatter sentinel")))
        for name in ("gui_enum_count_pointer", "gui_enum_table_pointer", "text_lookup_branch", "text_decode"):
            result = sites[name]
            checks.append(compare_candidate(
                "custom_settings." + name, custom_expected[name],
                CandidateValue(result.address, result.quality, result.evidence),
            ))
        reminders = custom_expected["reclaim"]["reminders"]
        scroller = sites["scroller_call"]
        checks.append(compare_candidate(
            "custom_settings.menu.scroller_call",
            custom_expected["menu"]["scroller_call"],
            CandidateValue(scroller.address, scroller.quality, scroller.evidence),
        ))

        for name in ("row_call", "row_label", "row_store", "scheduler_call"):
            result = sites[name]
            checks.append(compare_candidate(
                "custom_settings.reminders.%s" % name,
                reminders[name][0],
                CandidateValue(result.address, result.quality, result.evidence),
            ))
        for name in ("row_build_start", "row_build_end"):
            if name in reminders:
                result = sites.get(name, AddressResult(0, None, "missing", "reference has no construction boundary"))
                checks.append(compare_candidate("custom_settings.reminders." + name, reminders[name],
                    CandidateValue(result.address, result.quality, result.evidence)))

        row_call = sites["row_call"]
        row_call_target = (
            thumb2_bl_target(target_fw.data, row_call.address)
            if row_call.address is not None else None
        )
        checks.append(compare_candidate(
            "custom_settings.reminders.row_constructor",
            reminders["row_call"][1],
            derived_candidate(
                row_call_target, row_call, "BL target at transferred row call"
            ),
        ))

        scheduler_call = sites["scheduler_call"]
        scheduler_target = (
            thumb2_bl_target(target_fw.data, scheduler_call.address)
            if scheduler_call.address is not None else None
        )
        checks.append(compare_candidate(
            "custom_settings.reminders.scheduler_target",
            reminders["scheduler_call"][1],
            derived_candidate(
                scheduler_target,
                scheduler_call,
                "BL target at transferred scheduler call",
            ),
        ))

        row_store = sites["row_store"]
        row_index = (
            decode_str_row_index(target_fw.data, row_store.address)
            if row_store.address is not None else None
        )
        checks.append(compare_candidate(
            "custom_settings.reminders.row_index",
            reminders["row_index"],
            derived_candidate(
                row_index, row_store, "decoded clinical item-array store"
            ),
        ))

        for name in ("row_label", "row_store"):
            result = sites[name]
            expected_hex = reminders[name][1]
            actual_hex = image_bytes_at(
                target_fw.data, result.address, len(bytes.fromhex(expected_hex))
            )
            checks.append(compare_candidate(
                "custom_settings.reminders.%s_bytes" % name,
                expected_hex,
                derived_candidate(
                    actual_hex, result, "bytes at transferred instruction"
                ),
            ))

    asv_expected = expected_version.get("asv_backup_rate")
    if asv_expected is not None:
        asv_stub = candidates.stubs.get("AsvFeature_update")
        asv_quality = asv_stub or AddressResult(
            0, None, "missing", "AsvFeature_update was not transferred"
        )
        checks.append(compare_candidate(
            "asv_backup_rate.vtable_slot",
            asv_expected["vtable_slot"],
            derived_candidate(
                candidates.asv.vtable_slot,
                asv_quality,
                "unique pointer to transferred AsvFeature_update",
            ),
        ))
        label_quality = "strong" if candidates.asv.label_id is not None else "missing"
        checks.append(compare_candidate(
            "asv_backup_rate.label_id",
            asv_expected["label_id"],
            CandidateValue(
                candidates.asv.label_id,
                label_quality,
                "unique exact GUI-text match",
            ),
        ))

    ota_expected = AS11_OTA_COMPATIBILITY_FINGERPRINT_PRESETS.get(
        target_id.firmware_release)
    if ota_expected is not None:
        ota = candidates.ota_compatibility
        for field in (
                "conf_appl_compatibility_fingerprint",
                "fgbl_appl_compatibility_fingerprint"):
            checks.append(compare_candidate(
                "ota_compatibility.%s" % field,
                ota_expected[field],
                derived_candidate(
                    getattr(ota, field),
                    ota.table,
                    "word at transferred verifier table",
                ),
            ))

    style_expected = expected_version.get("therapy_screen_style")
    if style_expected is not None:
        expected_labels = dict(zip(("simple", "pressure", "flow", "auto"), style_expected["option_labels"]))
        expected_labels["label_id"] = style_expected["label_id"]
        for name, expected in expected_labels.items():
            value = candidates.therapy_screen_style[name]
            checks.append(compare_candidate(
                "therapy_screen_style." + name, expected,
                CandidateValue(value, "strong" if value is not None else "missing", "exact GUI text"),
            ))
        for name, result in candidates.therapy_screen_style_sites.items():
            if name in style_expected:
                checks.append(compare_candidate("therapy_screen_style." + name, style_expected[name],
                    CandidateValue(result.address, result.quality, result.evidence)))
    return checks


def format_address(value: int | None) -> str:
    return "TODO" if value is None else "0x%08X" % value


def format_text_id(value: int | None) -> str:
    return "TODO" if value is None else "0x%04X" % value


def format_check_value(value: object | None) -> str:
    if value is None:
        return ""
    if isinstance(value, int):
        return "0x%X" % value
    if isinstance(value, tuple):
        return ",".join(format_check_value(item) for item in value)
    return str(value)


def result_line(kind: str, name: str, result: AddressResult) -> str:
    alternatives = ",".join("0x%08X" % item for item in result.alternatives)
    return "\t".join((
        kind,
        name,
        "0x%08X" % result.source_address,
        "" if result.address is None else "0x%08X" % result.address,
        result.quality,
        result.evidence,
        alternatives,
    ))


def prepare(args) -> int:
    # Identify both images before consulting versioned patch metadata. APPX is
    # authoritative for native addresses; the full release selects OTA words.
    target_path = Path(args.firmware).resolve()
    reference_path = Path(args.reference).resolve()
    target_fw = AS11Firmware(target_path)
    reference_fw = AS11Firmware(reference_path)
    target_id = image_identity(target_path, target_fw)
    reference_id = image_identity(reference_path, reference_fw)
    if target_id.appx_key == reference_id.appx_key:
        print("warning: target and reference use the same APPX key", file=sys.stderr)

    # Refuse to mix a new bundle with arbitrary old output. --force replaces
    # only files owned by this tool and leaves unrelated files untouched.
    output = (
        Path(args.output).resolve()
        if args.output
        else REPO_ROOT / "tmp" / ("as11-version-%s" % target_id.appx_key)
    )
    if output.exists() and not output.is_dir():
        raise ValueError("output path is not a directory: %s" % output)
    if output.exists() and any(output.iterdir()) and not args.force:
        raise ValueError("output directory is not empty; use --force: %s" % output)
    output.mkdir(parents=True, exist_ok=True)
    if args.force:
        generated_names = (
            "REPORT.txt",
            "address_candidates.tsv",
            "integration.txt",
            "patcher_snippets.py",
            "patcher_snippets.txt",
            "self_check.tsv",
            "stubs_%s.S" % target_id.appx_key,
            "vars_%s.h" % target_id.appx_key,
        )
        for name in generated_names:
            path = output / name
            if path.is_file():
                path.unlink()

    # Transfer all reviewed, version-specific patch inputs in one pass so the
    # generated reports share a consistent candidate set.
    candidates = resolve_port_candidates(
        target_fw,
        reference_fw,
        reference_id.appx_key,
        reference_id.firmware_release,
    )
    stub_results = candidates.stubs
    cloud_firmware_change = candidates.cloud_firmware_change
    cellular_download = candidates.cellular_download
    rpc_enum_symbols = candidates.custom_settings.rpc_enum_symbols
    rpc_enum_symbol_count = candidates.custom_settings.rpc_enum_symbol_count
    rpc_dispatcher_init_entry = candidates.rpc_dispatcher.init_entry
    mop_writeback = candidates.mop.writeback
    mop_vtable = candidates.mop.vtable_slot
    mop_vtable_matches = candidates.mop.pointer_refs
    timezone_write_sites = candidates.timezone_write.sites
    header_clock_sites = candidates.header_clock.sites
    screen_keep_awake_sites = (
        candidates.screen_keep_awake.sites
        if candidates.screen_keep_awake is not None else None
    )
    custom_site_results = candidates.custom_settings.sites
    row_ctor_result = candidates.custom_settings.row_constructor
    scheduler_target_result = candidates.custom_settings.scheduler_target
    reminder_ref = candidates.custom_settings.reference_reminders
    asv_vtable = candidates.asv.vtable_slot
    asv_vtable_matches = candidates.asv.pointer_refs
    reference_label = candidates.asv.reference_label
    target_label_ids = candidates.asv.label_ids
    target_label_id = candidates.asv.label_id
    ota_compatibility = candidates.ota_compatibility

    address_rows: list[tuple[str, str, AddressResult]] = [
        ("cloud_firmware_change", name, result)
        for name, result in cloud_firmware_change.sites.items()
    ] + [
        ("custom_settings", "rpc_enum_symbols", rpc_enum_symbols),
        ("rpc_dispatcher", "init_entry", rpc_dispatcher_init_entry),
        ("mop", "writeback", mop_writeback),
        ("ota", "compatibility_fingerprints", ota_compatibility.table),
    ]
    if cellular_download is not None:
        address_rows.extend((
            ("cellular_download", "task_pointer_slot",
             cellular_download.task_pointer_slot),
            ("cellular_download", "can_start_vtable_slot",
             cellular_download.can_start_vtable_slot),
        ))
    address_rows.extend(
        ("timezone_write", name, result)
        for name, result in timezone_write_sites.items()
    )
    address_rows.extend(
        ("header_clock", name, result)
        for name, result in header_clock_sites.items()
    )
    if screen_keep_awake_sites is not None:
        address_rows.extend(
            ("screen_keep_awake", name, result)
            for name, result in screen_keep_awake_sites.items()
        )
    address_rows.extend(
        ("custom_settings", name, result)
        for name, result in custom_site_results.items()
    )
    address_rows.extend(
        ("ble_oxi_fallback", name, result)
        for name, result in (candidates.ble_oxi_fallback or {}).items()
    )
    if candidates.scroll_animation is not None:
        address_rows.append(("scroll_animation", "step_init", candidates.scroll_animation))
    if candidates.airplane_reminder is not None:
        address_rows.append(("airplane_reminder", "address", candidates.airplane_reminder))
    address_rows.extend(
        ("backlight", name, result)
        for name, result in (candidates.backlight or {}).items()
    )
    address_rows.extend(
        ("flow_wave", name, result)
        for name, result in (candidates.flow_wave or {}).items()
    )
    address_rows.extend(
        ("therapy_screen_style", name, result)
        for name, result in candidates.therapy_screen_style_sites.items()
    )
    address_rows.extend((
        ("custom_settings", "row_constructor", row_ctor_result),
        ("custom_settings", "scheduler_target", scheduler_target_result),
    ))

    # Files below are direct build inputs. They intentionally remain candidates
    # until copied into the repository after target-image review.
    cave_start, cave_end = generated_cave(target_id, target_fw.data)

    vars_text = generate_vars_header(target_fw, target_id)
    vars_path = output / ("vars_%s.h" % target_id.appx_key)
    vars_path.write_text(
        vars_text, encoding="ascii", newline="\n"
    )

    stubs_lines = [
        "// Candidate Air11 APPX %s native function addresses." %
        ".".join(target_id.appx_version.split(".")[:3]),
        "// Review every address and its call ABI before installing this file.",
        "",
        "#define NSTUB(addr, name) \\",
        "\t.global name; \\",
        "\t.type name, %function; \\",
        "\t.thumb_set name, addr",
        "",
        ".text",
        "",
    ]
    for name, result in stub_results.items():
        if result.address is None or result.quality != "strong":
            values = []
            if result.address is not None:
                values.append(result.address)
            values.extend(result.alternatives)
            candidate_text = ", ".join(
                "0x%08X" % value for value in dict.fromkeys(values)
            ) or "none"
            stubs_lines.append(
                "// TODO NSTUB(..., %s) %s candidates: %s" %
                (name, result.quality, candidate_text)
            )
        else:
            stubs_lines.append(
                "// %s candidate: %s" % (result.quality, result.evidence)
            )
            stubs_lines.append("NSTUB(0x%08X, %s)" % (result.address, name))
    stubs_path = output / ("stubs_%s.S" % target_id.appx_key)
    stubs_path.write_text("\n".join(stubs_lines) + "\n", encoding="ascii", newline="\n")

    # Convert semantic candidates into the exact compact values consumed by the
    # shared version registry: call targets, row index, and expected bytes.
    row_call = custom_site_results["row_call"].address
    row_label = custom_site_results["row_label"].address
    row_store = custom_site_results["row_store"].address
    scheduler_call = custom_site_results["scheduler_call"].address
    row_ctor = thumb2_bl_target(target_fw.data, row_call) if row_call else None
    scheduler_target = (
        thumb2_bl_target(target_fw.data, scheduler_call)
        if scheduler_call else None
    )
    row_index = decode_str_row_index(target_fw.data, row_store) if row_store else None
    label_load = find_row_label_load(target_fw.data, row_call) if row_call else None
    label_size = label_load[1] if label_load is not None else len(
        bytes.fromhex(reminder_ref["row_label"][1])
    )
    store_size = len(bytes.fromhex(reminder_ref["row_store"][1]))

    reviewed_timezone = AS11_PATCH_VERSIONS.get(
        target_id.appx_key, {}
    ).get("timezone_write")
    timezone_snippet_lines = ["    \"timezone_write\": {"]
    for name in ("metadata_gate", "data_rule_gate", "menu_warning_action"):
        result = timezone_write_sites[name]
        if reviewed_timezone is not None:
            before = reviewed_timezone[name]["before"]
            after = reviewed_timezone[name]["after"]
        elif result.address is not None:
            width = 2 if name == "metadata_gate" else 4
            off = result.address - FLASH_BASE
            before = bytes(target_fw.data[off:off + width]).hex()
            if name == "metadata_gate":
                after = "0121" if before == "e10f" else "TODO"
            elif name == "menu_warning_action":
                after = "00bf00bf"
            else:
                after = {
                    "17ead47f": "002f00bf",
                    "16ead47f": "002e00bf",
                }.get(before, "TODO")
        else:
            before = after = "TODO"
        timezone_snippet_lines.extend((
            "        \"%s\": {" % name,
            "            \"address\": %s," % format_address(result.address),
            "            \"before\": \"%s\"," % before,
            "            \"after\": \"%s\"," % after,
            "        },",
        ))
    timezone_snippet_lines.append("    },")

    gate = cloud_firmware_change.sites["suppress_download"].address
    slot = cloud_firmware_change.sites["apply_file_vtable_slot"].address
    cloud_snippet_lines = [
        '    "cloud_firmware_change": {',
        '        "suppress_download": {',
        '            "address": %s,' % format_address(gate),
        '            "before": %r,' % (image_bytes_at(target_fw.data, gate, 2) or "TODO"),
        '            "after": %r,' % ("00bf" if gate is not None else "TODO"),
        '        },',
        '        "apply_file_vtable_slot": %s,' % format_address(slot),
        '    },',
    ]

    screen_keep_awake_snippet_lines = []
    if screen_keep_awake_sites is not None:
        state_result = screen_keep_awake_sites["runtime_state_init"]
        reference_state = AS11_PATCH_VERSIONS[
            reference_id.appx_key
        ]["screen_keep_awake"]["runtime_state_init"]
        screen_keep_awake_snippet_lines = [
            "    \"screen_keep_awake\": {",
            "        \"touch_report_vtable_slot\": %s," % format_address(
                screen_keep_awake_sites["touch_report_vtable_slot"].address
            ),
            "        \"process_touch_events_call\": %s," % format_address(
                screen_keep_awake_sites["process_touch_events_call"].address
            ),
            "        \"fade_transition_call\": %s," % format_address(
                screen_keep_awake_sites["fade_transition_call"].address
            ),
            "        \"target_intensity_call\": %s," % format_address(
                screen_keep_awake_sites["target_intensity_call"].address
            ),
            "        \"runtime_state_init\": {",
            "            \"address\": %s," % format_address(
                state_result.address
            ),
            "            \"before\": %r," % (
                image_bytes_at(target_fw.data, state_result.address, 4) or
                "TODO"
            ),
            "            \"after\": %r," % reference_state["after"],
            "        },",
            "    },",
        ]

    cellular_snippet_lines = []
    if cellular_download is not None:
        cellular_snippet_lines = [
            "    \"cellular_download\": {",
            "        \"task_pointer_slot\": %s," % format_address(
                cellular_download.task_pointer_slot.address
            ),
            "        \"can_start_vtable_slot\": %s," % format_address(
                cellular_download.can_start_vtable_slot.address
            ),
            "        \"set_state_prologue\": %r," % (
                cellular_download.set_state_prologue or "TODO"
            ),
            "    },",
        ]

    oxi_snippet_lines = []
    if candidates.ble_oxi_fallback is not None:
        oxi_snippet_lines = [
            '    "ble_oxi_fallback": {',
            *('        "%s": %s,' % (name, format_address(result.address))
              for name, result in candidates.ble_oxi_fallback.items()),
            '    },',
        ]

    backlight_snippet_lines = []
    if candidates.backlight is not None:
        backlight_snippet_lines = [
            '    "backlight": {',
            *('        "%s": %s,' % (name, format_address(result.address))
              for name, result in candidates.backlight.items()),
            '    },',
        ]

    scroll_snippet_lines = []
    if candidates.scroll_animation is not None:
        site = candidates.scroll_animation.address
        scroll_snippet_lines = [
            '    "scroll_animation": {',
            '        "step_init": %s,' % format_address(site),
            '        "before": %r,' % (image_bytes_at(target_fw.data, site, 6) or "TODO"),
            '    },',
        ]

    reminder_snippet_lines = []
    if candidates.airplane_reminder is not None:
        site = candidates.airplane_reminder.address
        reminder_snippet_lines = [
            '    "airplane_reminder": {',
            '        "address": %s,' % format_address(site),
            '        "before": %r,' % (image_bytes_at(target_fw.data, site, 4) or "TODO"),
            '        "after": "00bf00bf",',
            '    },',
        ]

    flow_wave_snippet_lines = []
    if candidates.flow_wave is not None:
        flow_wave_snippet_lines = [
            '    "flow_wave": {',
            *('        "%s": %s,' % (name, format_address(result.address))
              for name, result in candidates.flow_wave.items()),
            '    },',
        ]

    snippets = [
        "# Candidate entry for AS11_PATCH_VERSIONS.",
        "# Verify against the target firmware before copying.",
        "",
        "%r: {" % target_id.appx_key,
        *cellular_snippet_lines,
        *oxi_snippet_lines,
        *backlight_snippet_lines,
        *scroll_snippet_lines,
        *reminder_snippet_lines,
        *flow_wave_snippet_lines,
        *cloud_snippet_lines,
        "    \"rpc_dispatcher\": {",
        "        \"init_entry\": %s," % format_address(
            rpc_dispatcher_init_entry.address
        ),
        "    },",
        "    \"mop_callback_dispatcher\": {",
        "        \"writeback\": %s," % format_address(mop_writeback.address),
        "        \"vtable_slot\": %s," % format_address(mop_vtable),
        "    },",
        *timezone_snippet_lines,
        *screen_keep_awake_snippet_lines,
        "    \"header_clock\": {",
        "        \"draw_call\": %s," % format_address(
            header_clock_sites["draw_call"].address
        ),
        "        \"root_ctor_call\": %s," % format_address(
            header_clock_sites["root_ctor_call"].address
        ),
        "        \"timer_callback_slot\": %s," % format_address(
            header_clock_sites["timer_callback_slot"].address
        ),
        *["        \"%s\": %s," % (name, format_address(header_clock_sites[name].address))
          for name in ("home_page_store", "single_pressure_page_store", "pressure_bar_page_store", "page_array_base")],
        "        \"page_ids\": %r," % (candidates.header_clock.page_ids,),
        "        \"home_text_id\": %s," % format_text_id(
            candidates.header_clock.text_ids["home_text_id"]
        ),
        "        \"empty_text_id\": %s," % format_text_id(
            candidates.header_clock.text_ids["empty_text_id"]
        ),
        "    },",
        "    \"custom_settings\": {",
        "        \"gui_enum_count_pointer\": %s," % format_address(custom_site_results["gui_enum_count_pointer"].address),
        "        \"gui_enum_table_pointer\": %s," % format_address(custom_site_results["gui_enum_table_pointer"].address),
        "        \"text_lookup_branch\": %s," % format_address(custom_site_results["text_lookup_branch"].address),
        "        \"text_decode\": %s," % format_address(custom_site_results["text_decode"].address),
        "        \"first_custom_text_id\": %s," % format_text_id(candidates.custom_settings.first_text_id),
        "        \"rpc_enum_symbols\": %s," % format_address(
            rpc_enum_symbols.address
        ),
        "        \"rpc_enum_symbol_count\": %s," % (
            "TODO" if rpc_enum_symbol_count is None
            else str(rpc_enum_symbol_count)
        ),
        "        \"menu\": {",
        "            \"scroller_call\": %s," % format_address(
            custom_site_results["scroller_call"].address
        ),
        "        },",
        "        \"reclaim\": {",
        "            \"reminders\": {",
        "                \"row_index\": %s," % (
            "TODO" if row_index is None else "0x%X" % row_index
        ),
        "                \"row_call\": (%s, %s)," %
        (format_address(row_call), format_address(row_ctor)),
        "                \"row_label\": (%s, %r)," %
        (format_address(row_label), image_bytes_at(
            target_fw.data, row_label, label_size
        )),
        "                \"row_store\": (%s, %r)," %
        (format_address(row_store), image_bytes_at(
            target_fw.data, row_store, store_size
        )),
        "                \"scheduler_call\": (%s, %s)," %
        (format_address(scheduler_call), format_address(scheduler_target)),
        *("                \"%s\": %s," % (name, format_address(custom_site_results[name].address))
          for name in ("row_build_start", "row_build_end") if name in custom_site_results),
        "            },",
        "        },",
        "    },",
        "    \"asv_backup_rate\": {",
        "        \"vtable_slot\": %s," % format_address(asv_vtable),
        "        \"label_id\": %s," % (
            "TODO" if target_label_id is None else "0x%04X" % target_label_id
        ),
        "    },",
        "    \"therapy_screen_style\": {",
        "        \"label_id\": %s," % format_text_id(candidates.therapy_screen_style["label_id"]),
        "        \"option_labels\": (%s)," % ", ".join(
            format_text_id(candidates.therapy_screen_style[name]) for name in ("simple", "pressure", "flow", "auto")
        ),
        *("        \"%s\": %s," % (name, format_address(result.address))
          for name, result in candidates.therapy_screen_style_sites.items()),
        "    },",
        "},",
        "",
    ]
    snippets_path = output / "patcher_snippets.txt"
    snippets_path.write_text("\n".join(snippets), encoding="ascii", newline="\n")

    # Integration notes cover every repository location needed to make the new
    # version buildable; the tool never edits those locations itself.
    makefile = MAKEFILE_PATH.read_text(encoding="ascii")
    versions_match = re.search(
        r"^AS11_PAYLOAD_LAYOUT_VERSIONS\s*:=\s*(.+)$", makefile, re.MULTILINE
    )
    versions = versions_match.group(1).split() if versions_match else []
    versions_with_target = versions + (
        [] if target_id.appx_key in versions else [target_id.appx_key]
    )
    ota_ready = (
        ota_compatibility.table.quality == "strong"
        and ota_compatibility.conf_appl_compatibility_fingerprint is not None
        and ota_compatibility.fgbl_appl_compatibility_fingerprint is not None
    )
    ota_conf_appl_compatibility_fingerprint = (
        "0x%08X" % ota_compatibility.conf_appl_compatibility_fingerprint
        if ota_ready else "TODO"
    )
    ota_fgbl_appl_compatibility_fingerprint = (
        "0x%08X" % ota_compatibility.fgbl_appl_compatibility_fingerprint
        if ota_ready else "TODO"
    )
    integration = [
        "Generated integration snippets; review before applying.",
        "",
        "Makefile.as11:",
        "AS11_PAYLOAD_LAYOUT_VERSIONS := %s" % " ".join(versions_with_target),
        "AS11_PAYLOADS_%s := $(AS11_PAYLOADS_%s)" %
        (target_id.appx_key, reference_id.appx_key),
        "",
        "patches/as11/vars.h:",
        "#elif defined(APPX_VER_%s)" % target_id.appx_key,
        "#include \"vars_%s.h\"" % target_id.appx_key,
        "",
        "patches/as11_code_caves.tsv:",
        "%s\tappl\t0x%08X\t0x%08X\t0x%08X\t0x%08X\t0" %
        (target_id.appx_key, cave_start, cave_end, FLASH_BASE, FLASH_BASE),
        "",
        "python/lib/as11_patch_versions.py "
        "AS11_OTA_COMPATIBILITY_FINGERPRINT_PRESETS:",
        ("%r: {\"conf_appl_compatibility_fingerprint\": %s, "
         "\"fgbl_appl_compatibility_fingerprint\": %s},") %
        (target_id.firmware_release,
         ota_conf_appl_compatibility_fingerprint,
         ota_fgbl_appl_compatibility_fingerprint),
        "",
        "Copy after review:",
        "  %s -> patches/as11/%s" % (vars_path.name, vars_path.name),
        "  %s -> patches/as11/%s" % (stubs_path.name, stubs_path.name),
        "  patcher_snippets.txt -> python/lib/as11_patch_versions.py",
        "",
    ]
    (output / "integration.txt").write_text(
        "\n".join(integration), encoding="ascii", newline="\n"
    )

    # Machine-readable evidence is kept separate from copy-ready snippets so a
    # reviewer can inspect alternatives and weak matches before integration.
    address_rows = [
        ("stub", name, result) for name, result in stub_results.items()
    ] + address_rows
    candidate_lines = [
        "kind\tname\treference\tcandidate\tquality\tevidence\talternatives"
    ]
    candidate_lines.extend(
        result_line(kind, name, result)
        for kind, name, result in address_rows
    )
    (output / "address_candidates.tsv").write_text(
        "\n".join(candidate_lines) + "\n", encoding="ascii", newline="\n"
    )

    self_checks = []
    if args.self_check:
        self_checks = self_check_candidates(
            target_fw,
            target_id,
            candidates,
            vars_text,
            (cave_start, cave_end),
        )
        check_lines = ["status\tcomponent\texpected\tactual\tdetail"]
        check_lines.extend(
            "\t".join((
                item.status,
                item.component,
                format_check_value(item.expected),
                format_check_value(item.actual),
                item.detail,
            ))
            for item in self_checks
        )
        (output / "self_check.tsv").write_text(
            "\n".join(check_lines) + "\n", encoding="ascii", newline="\n"
        )

    # REPORT.txt is the review entry point and summarizes the generated inputs,
    # structural cross-checks, and any known-answer self-check results.
    strong_stubs = sum(
        result.address is not None and result.quality == "strong"
        for result in stub_results.values()
    )
    unresolved_stubs = len(stub_results) - strong_stubs
    report = [
        "# Air11 APPX %s preparation report" % target_id.appx_key,
        "",
        "Target:",
        "  file: %s" % target_id.path,
        "  application: %s" % target_id.application_id,
        "  sha256: %s" % target_id.sha256,
        "",
        "Reference:",
        "  file: %s" % reference_id.path,
        "  application: %s" % reference_id.application_id,
        "  sha256: %s" % reference_id.sha256,
        "",
        "Generated:",
        "  %s: %d short-name definitions" %
        (vars_path.name, len(target_fw.name_buckets)),
        "  %s: %d strong candidates, %d unresolved" %
        (stubs_path.name, strong_stubs, unresolved_stubs),
        "  code cave candidate: 0x%08X..0x%08X (%d bytes)" %
        (cave_start, cave_end, cave_end - cave_start),
        "",
        "Cross-checks:",
        "  MOP writeback pointer refs: %s" % (
            ", ".join("0x%08X" % value for value in mop_vtable_matches)
            or "none"
        ),
        "  ASV update pointer refs: %s" % (
            ", ".join("0x%08X" % value for value in asv_vtable_matches)
            or "none"
        ),
        "  ASV label text: %r -> %s" % (
            reference_label,
            ", ".join("0x%04X" % value for value in target_label_ids)
            or "not found",
        ),
        "  OTA compatibility fingerprints: %s -> CONF/APPL=%s FGBL/APPL=%s" % (
            format_address(ota_compatibility.table.address),
            ota_conf_appl_compatibility_fingerprint,
            ota_fgbl_appl_compatibility_fingerprint,
        ),
    ]
    if self_checks:
        recovered = sum(item.status == "recovered" for item in self_checks)
        missed = sum(item.status == "missed" for item in self_checks)
        wrong = sum(item.status == "wrong" for item in self_checks)
        report.extend((
            "",
            "Self-check:",
            "  recovered: %d" % recovered,
            "  missed: %d" % missed,
            "  wrong: %d" % wrong,
            "  details: %s" % (output / "self_check.tsv"),
        ))
    else:
        wrong = 0
    report.extend((
        "",
        "Manual review required:",
        "  - confirm every native function entry and ABI",
        "  - confirm each hook/callsite and expected stock bytes",
        "  - confirm the erased APPL tail is unused by the release",
        "  - confirm both compatibility fingerprints at the transferred "
        "verifier table",
        "  - build all payloads and run the patcher against a disposable copy",
        "",
    ))
    (output / "REPORT.txt").write_text(
        "\n".join(report), encoding="ascii", newline="\n"
    )

    print("APPX %s -> %s" % (reference_id.appx_key, target_id.appx_key))
    print("output: %s" % output)
    print("vars: %d definitions" % len(target_fw.name_buckets))
    print(
        "stubs: %d strong candidates, %d unresolved" %
        (strong_stubs, unresolved_stubs)
    )
    print("code cave candidate: 0x%08X..0x%08X" % (cave_start, cave_end))
    if self_checks:
        print(
            "self-check: %d recovered, %d missed, %d wrong" %
            (recovered, missed, wrong)
        )
    print("review: %s" % (output / "REPORT.txt"))
    return 1 if wrong else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Generate candidate stubs, variable IDs, patcher snippets, and "
            "integration notes for a new Air11 APPX version."
        )
    )
    parser.add_argument("firmware", help="new 2 MiB Air11 firmware image")
    parser.add_argument(
        "--reference",
        required=True,
        help="known firmware image whose registered version should be ported",
    )
    parser.add_argument(
        "-o", "--output",
        help="output directory (default: tmp/as11-version-APPX_KEY)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="replace files in an existing output directory",
    )
    parser.add_argument(
        "--self-check",
        action="store_true",
        help="compare candidates with reviewed data for a known target version",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return prepare(args)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())

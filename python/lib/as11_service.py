#!/usr/bin/env python3
"""Binary packet protocol for the AS11 bootloader service."""

from __future__ import annotations

import binascii
import struct
import time
from dataclasses import dataclass

try:
    import lz4.block as _lz4_block
except ImportError:
    _lz4_block = None

from as11_can_common import CanTxBufferFull
from as11_openfgbl import OpenFgblPolicy
from as11_rpc import FramingError, TransportError


SERVICE_REQUEST_ID = 0x3C1
SERVICE_RESPONSE_ID = 0x3C0
PROTOCOL_VERSION = 2
PACKET_MAGIC = 0xA5

COMMAND_AIRCANNECT_ENTER = 0x01
COMMAND_INFO = 0x02
COMMAND_READ = 0x03
COMMAND_ERASE = 0x04
COMMAND_WRITE = 0x05
COMMAND_RESET = 0x06
COMMAND_READ_LZ4 = 0x07
COMMAND_WRITE_LZ4 = 0x08
COMMAND_SECURITY_INFO = 0x09
COMMAND_DIAGNOSTICS = 0x0A
COMMAND_ENABLE_SECURITY = 0x0D
COMMAND_DISABLE_SECURITY = 0x0E

STATUS_OK = 0x00
STATUS_BAD_COMMAND = 0x01
STATUS_NAMES = {
    0x00: "OK",
    0x01: "BadCommand",
    0x02: "BadLength",
    0x03: "BadCrc",
    0x04: "BadVersion",
    0x05: "BadTarget",
    0x06: "RangeError",
    0x07: "ReadFailure",
    0x08: "EraseFailure",
    0x09: "WriteFailure",
    0x0A: "VerifyFailure",
    0x0B: "EntryTimeout",
    0x0C: "DecodeFailure",
    0x0D: "Busy",
    0x0E: "SecurityConflict",
}

TARGET_FGCB = 0x01
TARGET_SPIN = 0x02
TARGET_BKPS = 0x03
TARGET_SRAM = 0x04
TARGET_RTCB = 0x05

FLASH_BASE = 0x08000000
FLASH_SIZE = 0x00200000
FLASH_ERASE_SIZE = 0x00020000
FLASH_PROGRAM_SIZE = 32
NOR_SIZE = 0x01000000
NOR_ERASE_SIZE = 0x00010000
BKPSRAM_SIZE = 0x00001000
AXI_SRAM_BASE = 0x24000000
AXI_SRAM_SIZE = 0x00080000
RTC_BKP_COUNT = 32

ISOTP_SINGLE_FRAME = 0x00
ISOTP_FIRST_FRAME = 0x10
ISOTP_CONSECUTIVE_FRAME = 0x20
ISOTP_FLOW_CONTROL = 0x30
ISOTP_TYPE_MASK = 0xF0
ISOTP_FLOW_STATUS_CTS = 0x00
ISOTP_FLOW_STATUS_WAIT = 0x01
ISOTP_FLOW_STATUS_OVERFLOW = 0x02
ISOTP_RX_BLOCK_SIZE = 255
ISOTP_MAX_PACKET_SIZE = 0xFFF

_HEADER = struct.Struct("<BBBBHH")
_CRC = struct.Struct("<H")
_INFO = struct.Struct("<BBB16s")
_DIAGNOSTICS_VERSION = (0, 17, 0)
_DIAGNOSTICS_ENTRY = struct.Struct("<4B8s8sHH")
_DIAGNOSTICS_EVENT = struct.Struct("<3BxI")
_DIAGNOSTICS_CHECKS = struct.Struct("<IIHH6B3s3s3s5BHHB3x")
_SECURITY_FLAGS = struct.Struct("<BBBB")
_UNIFIED_SECURITY_VERSION = (0, 16, 0)
_UNIFIED_SECURITY_SELECTOR = b"\x01"
_UNIFIED_SECURITY_FLAGS = struct.Struct("<7B")
_REPLACEMENT_POLICIES = {0: "disallowed", 1: "allowed", 2: "unsupported", 0xFF: "unknown"}
_SECURITY_VALUES = {0: False, 1: True, 0xFF: None}
_OTA0006_SIGNATURE_POLICIES = {0: "not_required", 1: "required", 2: "unsupported", 0xFF: "unknown"}
_READ = struct.Struct("<BIH")
_ERASE = struct.Struct("<BII")
_WRITE = struct.Struct("<BI")
_READ_LZ4_RESPONSE = struct.Struct("<BH")
_WRITE_LZ4 = struct.Struct("<BIH")
SERVICE_HEADER_SIZE = _HEADER.size
MAX_REQUEST_PAYLOAD = ISOTP_MAX_PACKET_SIZE - _HEADER.size - _CRC.size
MAX_RESPONSE_PACKET_SIZE = ISOTP_MAX_PACKET_SIZE
MAX_RESPONSE_PAYLOAD = MAX_RESPONSE_PACKET_SIZE - _HEADER.size - _CRC.size
MAX_READ_DATA = MAX_RESPONSE_PAYLOAD
MAX_WRITE_DATA = MAX_REQUEST_PAYLOAD - _WRITE.size
MAX_LZ4_DATA = 4080
MAX_WRITE_LZ4_DATA = MAX_REQUEST_PAYLOAD - _WRITE_LZ4.size

CODEC_RAW = 0
CODEC_LZ4 = 1


class ServiceResponseError(TransportError):
    """The service decoded the request but returned an explicit error."""

    def __init__(self, command: int, status: int) -> None:
        self.command = command
        self.status = status
        name = STATUS_NAMES.get(status, f"status-{status}")
        super().__init__(f"service command 0x{command:02X} failed: {name}")


@dataclass(frozen=True)
class ServicePacket:
    command: int
    status: int
    sequence: int
    payload: bytes


@dataclass(frozen=True)
class ServiceInfo:
    service_version: tuple[int, int, int]
    fgbl_build_id: str

    @property
    def supports_diagnostics(self) -> bool:
        return self.service_version >= _DIAGNOSTICS_VERSION


@dataclass(frozen=True)
class DiagnosticEvent:
    operation: int
    error: int
    region: int
    address: int


@dataclass(frozen=True)
class DiagnosticChecks:
    reset_flags: int
    boot_count: int
    failed_sectors: int
    supply_adc: int
    cpu: int
    fdcan: int
    init_failures: int
    first_timeout: int
    write_gate: int
    pending: int
    crc: dict[str, int]
    rsa: dict[str, int]
    jedec: tuple[int, int, int]
    volume: int
    file: int
    container: int
    staged_target: int
    integrity: int
    scan_retries: int
    scan_recovered: int
    remaining: int


@dataclass(frozen=True)
class ServiceDiagnostics:
    format: int
    reason: int
    target: int
    retry_result: int
    failure: DiagnosticEvent
    retry: DiagnosticEvent
    nor_retries: int
    nor_recovered: int
    checks: DiagnosticChecks | None


@dataclass(frozen=True)
class ServiceSecurityInfo:
    security_enabled: bool | None = None
    fgbl_secure: bool | None = None
    boot_signatures_enforced: bool | None = None
    ota0006_signature_policy: str = "unknown"
    public_key_digests: tuple[bytes, ...] = ()
    policy: OpenFgblPolicy | None = None
    fgbl_signature_required: bool | None = None
    apcx_signatures_required: bool | None = None
    fgbl_replacement: tuple[str, str] | None = None

    @property
    def public_key_sha256(self) -> bytes | None:
        return self.public_key_digests[0] if self.public_key_digests else None


class _ServiceClient:
    """Common request and response handling for service transports."""

    def __init__(self) -> None:
        self._identity: ServiceInfo | None = None
        self._sequence = time.monotonic_ns() & 0xFFFF
        self._read_lz4_supported = _lz4_block is not None
        self._write_lz4_supported = _lz4_block is not None

    def _next_sequence(self) -> int:
        self._sequence = (self._sequence + 1) & 0xFFFF
        return self._sequence

    def _prepare_request(self, command: int,
                         payload: bytes) -> tuple[int, bytes]:
        sequence = self._next_sequence()
        packet = encode_packet(
            ServicePacket(command, STATUS_OK, sequence, payload)
        )
        return sequence, packet

    @staticmethod
    def _accept_response(response: ServicePacket, command: int,
                         sequence: int) -> bytes:
        if response.sequence != sequence:
            raise TransportError(
                f"service sequence mismatch: sent 0x{sequence:04X}, "
                f"received 0x{response.sequence:04X}"
            )
        if response.command != command:
            raise TransportError(
                f"service command mismatch: sent 0x{command:02X}, "
                f"received 0x{response.command:02X}"
            )
        if response.status != STATUS_OK:
            if response.payload:
                raise FramingError("service error response must not carry a payload")
            raise ServiceResponseError(response.command, response.status)
        return response.payload

    def info(self, *, timeout: float = 5.0) -> ServiceInfo:
        payload = self.request(COMMAND_INFO, timeout=timeout)
        return self._decode_info(payload)

    def _decode_info(self, payload: bytes) -> ServiceInfo:
        if len(payload) != _INFO.size:
            raise FramingError(
                f"service INFO payload has {len(payload)} bytes; expected "
                f"{_INFO.size}"
            )
        major, minor, patch, build_id_raw = _INFO.unpack(payload)
        build_id = build_id_raw.split(b"\0", 1)[0].decode(
            "ascii", errors="replace"
        )
        self._identity = ServiceInfo(
            service_version=(major, minor, patch),
            fgbl_build_id=build_id,
        )
        return self._identity

    def entry_summary(self, *, timeout: float = 5.0) -> ServiceDiagnostics:
        """Read the recorded service entry details without scanning storage."""
        return self._diagnostic_request(0, timeout=timeout)

    def diagnostics(self, *, full: bool = False, timeout: float = 30.0) -> ServiceDiagnostics:
        """Run service checks. A full scan also reads the staged OTA payload."""
        deadline = time.monotonic() + timeout
        for step in range(128):
            time_left = deadline - time.monotonic()
            if time_left <= 0:
                raise TimeoutError("service diagnostics timed out")
            report = self._diagnostic_request(1 if step == 0 else 2, timeout=time_left)
            assert report.checks is not None
            remaining = report.checks.remaining
            if remaining == 0 or (remaining == 2 and not full):
                return report
            if remaining not in (1, 2):
                raise FramingError(f"invalid DIAGNOSTICS remaining work code {remaining}")
        raise FramingError("service diagnostics exceeded 128 requests")

    def _diagnostic_request(self, selector: int, *, timeout: float) -> ServiceDiagnostics:
        identity = self._identity or self.info(timeout=timeout)
        if not identity.supports_diagnostics:
            raise TransportError("diagnostics requires service 0.17.0 or later")
        payload = self.request(COMMAND_DIAGNOSTICS, bytes([selector]), timeout=timeout)
        size = _DIAGNOSTICS_ENTRY.size + (_DIAGNOSTICS_CHECKS.size if selector else 0)
        if len(payload) != size:
            raise FramingError(f"DIAGNOSTICS payload has {len(payload)} bytes, expected {size}")
        if payload[0] != 2:
            raise FramingError(f"unsupported DIAGNOSTICS format {payload[0]}")

        version, reason, target, result, failure, retry, count, recovered = _DIAGNOSTICS_ENTRY.unpack_from(payload)
        checks = None
        if selector:
            (flags, boots, sectors, adc, cpu, fdcan, failures, first_timeout, write_gate, pending,
             crc, rsa, jedec, volume, file, container, staged_target, integrity, scan_retries,
             scan_recovered, remaining) = _DIAGNOSTICS_CHECKS.unpack_from(payload, _DIAGNOSTICS_ENTRY.size)
            regions = ("FGBL", "CONF", "APPL")
            checks = DiagnosticChecks(
                flags, boots, sectors, adc, cpu, fdcan, failures, first_timeout, write_gate, pending,
                dict(zip(regions, crc)), dict(zip(regions, rsa)), tuple(jedec),
                volume, file, container, staged_target, integrity, scan_retries, scan_recovered, remaining,
            )
        return ServiceDiagnostics(
            version, reason, target, result,
            DiagnosticEvent(*_DIAGNOSTICS_EVENT.unpack(failure)),
            DiagnosticEvent(*_DIAGNOSTICS_EVENT.unpack(retry)),
            count, recovered, checks,
        )

    def security_info(self, *, timeout: float = 5.0) -> ServiceSecurityInfo:
        identity = self._identity or self.info(timeout=timeout)
        unified = identity.service_version >= _UNIFIED_SECURITY_VERSION
        selector = _UNIFIED_SECURITY_SELECTOR if unified else b""
        try:
            payload = self.request(COMMAND_SECURITY_INFO, selector, timeout=timeout)
        except ServiceResponseError as exc:
            if not unified and exc.command == COMMAND_SECURITY_INFO and exc.status == STATUS_BAD_COMMAND:
                return ServiceSecurityInfo()
            raise
        if unified:
            return self._decode_unified_security(payload)
        return self._decode_legacy_security(payload)

    @staticmethod
    def _key_digests(payload: bytes, start: int, required: bool) -> tuple[bytes, ...]:
        digests = tuple(payload[i:i + 32] for i in range(start, len(payload), 32))
        if len(set(digests)) != len(digests):
            raise FramingError("duplicate SECURITY_INFO key digests")
        if required and not digests:
            raise FramingError("SECURITY_INFO requires signatures but lists no keys")
        return digests

    @classmethod
    def _decode_unified_security(cls, payload: bytes) -> ServiceSecurityInfo:
        if len(payload) not in (7, 39, 71):
            raise FramingError(f"unified SECURITY_INFO payload has {len(payload)} bytes, expected 7, 39 or 71")
        flags = _UNIFIED_SECURITY_FLAGS.unpack_from(payload)
        if (any(value not in _SECURITY_VALUES for value in flags[:4])
                or flags[4] not in _OTA0006_SIGNATURE_POLICIES
                or any(value not in _REPLACEMENT_POLICIES for value in flags[5:])):
            raise FramingError(f"invalid unified SECURITY_INFO flags: {flags}")
        fgbl, apcx = (_SECURITY_VALUES[value] for value in flags[2:4])
        return ServiceSecurityInfo(
            security_enabled=_SECURITY_VALUES[flags[0]],
            fgbl_secure=_SECURITY_VALUES[flags[1]],
            boot_signatures_enforced=fgbl if fgbl == apcx else None,
            ota0006_signature_policy=_OTA0006_SIGNATURE_POLICIES[flags[4]],
            public_key_digests=cls._key_digests(payload, _UNIFIED_SECURITY_FLAGS.size, 1 in flags[2:5]),
            fgbl_signature_required=fgbl,
            apcx_signatures_required=apcx,
            fgbl_replacement=(_REPLACEMENT_POLICIES[flags[5]], _REPLACEMENT_POLICIES[flags[6]]),
        )

    @classmethod
    def _decode_legacy_security(cls, payload: bytes) -> ServiceSecurityInfo:
        if len(payload) not in (3, 35, 67, 4, 36):
            raise FramingError(f"service SECURITY_INFO payload has {len(payload)} bytes; expected 3, 35, 67, 4 or 36")
        if any(value not in _SECURITY_VALUES for value in payload[:2]):
            raise FramingError(f"invalid service SECURITY_INFO flash flags: {tuple(payload[:2])}")
        if len(payload) in (3, 35, 67):
            try:
                policy = OpenFgblPolicy.decode(payload[2])
            except ValueError as exc:
                raise FramingError(str(exc)) from exc
            ota = bool(policy & OpenFgblPolicy.REQUIRE_OTA0006_SIGNATURE)
            apcx = bool(policy & OpenFgblPolicy.REQUIRE_APCX_SIGNATURES)
            digests = cls._key_digests(payload, 3, ota or apcx)
            return ServiceSecurityInfo(
                security_enabled=_SECURITY_VALUES[payload[0]],
                fgbl_secure=_SECURITY_VALUES[payload[1]],
                boot_signatures_enforced=None if apcx else False,
                ota0006_signature_policy="required" if ota else "not_required",
                public_key_digests=digests,
                policy=policy,
                apcx_signatures_required=apcx,
            )
        flags = _SECURITY_FLAGS.unpack_from(payload)
        if flags[2] not in _SECURITY_VALUES or flags[3] not in _OTA0006_SIGNATURE_POLICIES:
            raise FramingError(f"invalid service SECURITY_INFO flags: {flags}")
        return ServiceSecurityInfo(
            security_enabled=_SECURITY_VALUES[flags[0]],
            fgbl_secure=_SECURITY_VALUES[flags[1]],
            boot_signatures_enforced=_SECURITY_VALUES[flags[2]],
            apcx_signatures_required=_SECURITY_VALUES[flags[2]],
            ota0006_signature_policy=_OTA0006_SIGNATURE_POLICIES[flags[3]],
            public_key_digests=(payload[_SECURITY_FLAGS.size:],) if len(payload) == 36 else (),
        )

    def enable_security(self, *, timeout: float = 5.0) -> None:
        """Queue FGBL protection for the next reset."""
        payload = self.request(COMMAND_ENABLE_SECURITY, timeout=timeout)
        if payload:
            raise FramingError("service ENABLE_SECURITY response must not carry a payload")

    def disable_security(self, *, timeout: float = 5.0) -> None:
        """Wait for OpenFGBL to remove protection and verify the result."""
        payload = self.request(COMMAND_DISABLE_SECURITY, timeout=timeout)
        if payload:
            raise FramingError("service DISABLE_SECURITY response must not carry a payload")

    def read(self, target: int, offset: int, length: int, *,
             timeout: float = 5.0) -> bytes:
        payload = self.request(
            COMMAND_READ, _READ.pack(target, offset, length),
            timeout=timeout,
        )
        if len(payload) != length:
            raise FramingError(
                f"service READ length mismatch: requested {length}, "
                f"received {len(payload)}"
            )
        return payload

    def _read_lz4(self, target: int, offset: int, length: int, *,
                  timeout: float) -> bytes:
        payload = self.request(
            COMMAND_READ_LZ4, _READ.pack(target, offset, length),
            timeout=timeout,
        )
        if len(payload) < _READ_LZ4_RESPONSE.size:
            raise FramingError("service READ_LZ4 response is too short")
        codec, raw_length = _READ_LZ4_RESPONSE.unpack_from(payload)
        encoded = payload[_READ_LZ4_RESPONSE.size:]
        if raw_length != length:
            raise FramingError(
                f"service READ_LZ4 length mismatch: requested {length}, "
                f"response describes {raw_length}"
            )
        if codec == CODEC_RAW:
            data = encoded
        elif codec == CODEC_LZ4:
            try:
                data = _lz4_block.decompress(
                    encoded, uncompressed_size=raw_length
                )
            except Exception as exc:
                raise FramingError(
                    f"service READ_LZ4 decompression failed: {exc}"
                ) from exc
        else:
            raise FramingError(f"unknown service codec 0x{codec:02X}")
        if len(data) != raw_length:
            raise FramingError(
                f"service READ_LZ4 produced {len(data)} bytes; "
                f"expected {raw_length}"
            )
        return data

    def iter_read(self, target: int, offset: int, length: int, *,
                  timeout: float = 5.0):
        done = 0
        while done < length:
            # The codec scratch buffer resides in AXI SRAM.
            if target != TARGET_SRAM and self._read_lz4_supported:
                chunk_length = min(MAX_LZ4_DATA, length - done)
                try:
                    chunk = self._read_lz4(
                        target, offset + done, chunk_length, timeout=timeout
                    )
                except ServiceResponseError as exc:
                    if (exc.command != COMMAND_READ_LZ4 or
                            exc.status != STATUS_BAD_COMMAND):
                        raise
                    self._read_lz4_supported = False
                    chunk = self.read(
                        target, offset + done, chunk_length, timeout=timeout
                    )
            else:
                chunk_length = min(MAX_READ_DATA, length - done)
                chunk = self.read(
                    target, offset + done, chunk_length, timeout=timeout
                )
            yield chunk
            done += chunk_length

    def erase(self, target: int, offset: int, length: int, *,
              timeout: float = 5.0) -> None:
        request = _ERASE.pack(target, offset, length)
        payload = self.request(COMMAND_ERASE, request, timeout=timeout)
        if payload:
            raise FramingError("service ERASE response must not carry a payload")

    def write(self, target: int, offset: int, data: bytes, *,
              timeout: float = 5.0) -> None:
        data = bytes(data)
        if target != TARGET_SRAM and self._write_lz4_supported and len(data) <= MAX_LZ4_DATA:
            encoded = _lz4_block.compress(
                data, mode="fast", acceleration=1, store_size=False
            )
            if len(encoded) < len(data) and len(encoded) <= MAX_WRITE_LZ4_DATA:
                metadata = _WRITE_LZ4.pack(target, offset, len(data))
                try:
                    payload = self.request(
                        COMMAND_WRITE_LZ4, metadata + encoded,
                        timeout=timeout,
                    )
                except ServiceResponseError as exc:
                    if (exc.command != COMMAND_WRITE_LZ4 or
                            exc.status != STATUS_BAD_COMMAND):
                        raise
                    self._write_lz4_supported = False
                else:
                    if payload:
                        raise FramingError(
                            "service WRITE_LZ4 response must not carry a payload"
                        )
                    return
        metadata = _WRITE.pack(target, offset)
        payload = self.request(
            COMMAND_WRITE, metadata + data, timeout=timeout
        )
        if payload:
            raise FramingError("service WRITE response must not carry a payload")

    def reset(self, *, timeout: float = 5.0) -> None:
        self._identity = None
        payload = self.request(COMMAND_RESET, timeout=timeout)
        if payload:
            raise FramingError("service RESET response must not carry a payload")


def encode_packet(packet: ServicePacket) -> bytes:
    body = _HEADER.pack(
        PACKET_MAGIC,
        PROTOCOL_VERSION,
        packet.command,
        packet.status,
        packet.sequence,
        len(packet.payload),
    ) + packet.payload
    return body + _CRC.pack(binascii.crc_hqx(body, 0xFFFF))


def response_packet_size(header: bytes) -> int:
    """Bound a streamed service reply before receiving its payload."""
    if len(header) != _HEADER.size:
        raise FramingError(f"service header has {len(header)} bytes, expected {_HEADER.size}")
    if header[0] != PACKET_MAGIC:
        raise FramingError(f"service response has bad magic 0x{header[0]:02X}")
    size = _HEADER.size + _HEADER.unpack(header)[-1] + _CRC.size
    if size > MAX_RESPONSE_PACKET_SIZE:
        raise FramingError(f"service response declares {size} bytes, limit is {MAX_RESPONSE_PACKET_SIZE}")
    return size


def decode_packet(data: bytes) -> ServicePacket:
    if len(data) < _HEADER.size + _CRC.size:
        raise ValueError(f"service packet is too short ({len(data)} bytes)")
    magic, version, command, status, sequence, payload_length = _HEADER.unpack_from(data)
    expected_length = _HEADER.size + payload_length + _CRC.size
    if len(data) != expected_length:
        raise ValueError(
            f"service packet length mismatch: header says {expected_length}, "
            f"received {len(data)}"
        )
    if magic != PACKET_MAGIC:
        raise ValueError(f"bad service packet magic 0x{magic:02X}")
    if version != PROTOCOL_VERSION:
        raise ValueError(
            f"unsupported service protocol version {version}; "
            f"expected {PROTOCOL_VERSION}"
        )
    expected_crc = _CRC.unpack_from(data, len(data) - _CRC.size)[0]
    actual_crc = binascii.crc_hqx(data[:-_CRC.size], 0xFFFF)
    if actual_crc != expected_crc:
        raise ValueError(
            f"service packet CRC mismatch: expected 0x{expected_crc:04X}, "
            f"got 0x{actual_crc:04X}"
        )
    payload = bytes(data[_HEADER.size:-_CRC.size])
    return ServicePacket(command, status, sequence, payload)


def _send_can_frame(raw_can, can_id: int, data: bytes) -> None:
    raw_can.send_frame(can_id, data, extended=False, remote=False)


def _send_can_frames(raw_can, can_id: int, frames: list[bytes]) -> None:
    send_batch = getattr(raw_can, "send_frames_batch", None)
    if send_batch is not None and len(frames) > 1:
        send_batch(can_id, frames, extended=False)
        return
    for frame in frames:
        _send_can_frame(raw_can, can_id, frame)


def _read_can_frame(raw_can, can_id: int, deadline: float):
    while time.monotonic() < deadline:
        frame = raw_can.read_frame(deadline=deadline)
        if frame is None:
            break
        if not frame.extended and not frame.remote and frame.can_id == can_id:
            return frame.data
    raise TimeoutError(f"no ISO-TP frame on 0x{can_id:03X}")


def _decode_stmin(value: int) -> float:
    if value <= 0x7F:
        return value / 1000.0
    if 0xF1 <= value <= 0xF9:
        return (value - 0xF0) / 10000.0
    raise FramingError(f"unsupported ISO-TP STmin 0x{value:02X}")


def _wait_flow_control(raw_can, can_id: int,
                       deadline: float) -> tuple[int, float]:
    while True:
        data = _read_can_frame(raw_can, can_id, deadline)
        if not data or data[0] & ISOTP_TYPE_MASK != ISOTP_FLOW_CONTROL:
            continue
        if len(data) < 3:
            raise FramingError("ISO-TP flow-control frame is too short")
        status = data[0] & 0x0F
        if status == ISOTP_FLOW_STATUS_WAIT:
            continue
        if status == ISOTP_FLOW_STATUS_OVERFLOW:
            raise FramingError("ISO-TP receiver rejected the packet")
        if status != ISOTP_FLOW_STATUS_CTS:
            raise FramingError(f"unknown ISO-TP flow status 0x{status:X}")
        return data[1], _decode_stmin(data[2])


def _send_isotp(raw_can, tx_id: int, fc_id: int, packet: bytes,
                 deadline: float) -> None:
    if len(packet) <= 7:
        _send_can_frame(raw_can, tx_id, bytes([len(packet)]) + packet)
        return

    length = len(packet)
    _send_can_frame(
        raw_can, tx_id,
        bytes([ISOTP_FIRST_FRAME | (length >> 8), length & 0xFF]) + packet[:6],
    )
    block_size, stmin = _wait_flow_control(raw_can, fc_id, deadline)
    offset = 6
    sequence = 1
    while offset < length:
        if time.monotonic() >= deadline:
            raise TimeoutError("ISO-TP send timed out")

        frames = []
        while offset < length and (block_size == 0 or len(frames) < block_size):
            chunk = packet[offset:offset + 7]
            frames.append(
                bytes([ISOTP_CONSECUTIVE_FRAME | sequence]) + chunk
            )
            offset += len(chunk)
            sequence = (sequence + 1) & 0x0F

        if stmin == 0:
            _send_can_frames(raw_can, tx_id, frames)
        else:
            for index, frame in enumerate(frames):
                _send_can_frame(raw_can, tx_id, frame)
                if index + 1 < len(frames):
                    delay = min(stmin, deadline - time.monotonic())
                    if delay <= 0:
                        raise TimeoutError("ISO-TP send timed out")
                    time.sleep(delay)

        if offset < length and block_size:
            block_size, stmin = _wait_flow_control(raw_can, fc_id, deadline)


def _receive_isotp(raw_can, rx_id: int, fc_id: int, deadline: float, *,
                   max_packet_size: int,
                   block_size: int = ISOTP_RX_BLOCK_SIZE) -> bytes:
    while True:
        data = _read_can_frame(raw_can, rx_id, deadline)
        if not data:
            raise FramingError("empty ISO-TP frame")
        frame_type = data[0] & ISOTP_TYPE_MASK
        if frame_type != ISOTP_FLOW_CONTROL:
            break
    if frame_type == ISOTP_SINGLE_FRAME:
        length = data[0] & 0x0F
        if length == 0 or length > len(data) - 1 or length > max_packet_size:
            raise FramingError("invalid ISO-TP single-frame length")
        return bytes(data[1:1 + length])
    if frame_type != ISOTP_FIRST_FRAME or len(data) < 2:
        raise FramingError("expected an ISO-TP first frame")

    length = ((data[0] & 0x0F) << 8) | data[1]
    if length <= 7 or length > max_packet_size:
        raise FramingError(f"invalid ISO-TP packet length {length}")
    result = bytearray(data[2:])
    del result[length:]
    _send_can_frame(
        raw_can, fc_id,
        bytes([ISOTP_FLOW_CONTROL | ISOTP_FLOW_STATUS_CTS,
               block_size, 0]),
    )

    sequence = 1
    block_count = 0
    while len(result) < length:
        data = _read_can_frame(raw_can, rx_id, deadline)
        if not data or data[0] & ISOTP_TYPE_MASK != ISOTP_CONSECUTIVE_FRAME:
            raise FramingError("expected an ISO-TP consecutive frame")
        if data[0] & 0x0F != sequence:
            raise FramingError(
                f"ISO-TP sequence mismatch: expected {sequence}, "
                f"received {data[0] & 0x0F}"
            )
        result.extend(data[1:])
        del result[length:]
        sequence = (sequence + 1) & 0x0F
        block_count += 1
        if len(result) < length and block_size and block_count == block_size:
            block_count = 0
            _send_can_frame(
                raw_can, fc_id,
                bytes([ISOTP_FLOW_CONTROL | ISOTP_FLOW_STATUS_CTS,
                       block_size, 0]),
            )
    return bytes(result)


class ServiceCanClient(_ServiceClient):
    """Synchronous service client over an already-open raw CAN backend."""

    def __init__(self, raw_can, *,
                 block_size: int = ISOTP_RX_BLOCK_SIZE) -> None:
        super().__init__()
        self.raw_can = raw_can
        self.block_size = block_size

    def request(self, command: int, payload: bytes = b"", *,
                timeout: float = 5.0) -> bytes:
        sequence, request = self._prepare_request(command, payload)
        deadline = time.monotonic() + timeout
        try:
            _send_isotp(
                self.raw_can, SERVICE_REQUEST_ID, SERVICE_RESPONSE_ID,
                request, deadline,
            )
            complete = _receive_isotp(
                self.raw_can, SERVICE_RESPONSE_ID, SERVICE_REQUEST_ID, deadline,
                max_packet_size=MAX_RESPONSE_PACKET_SIZE,
                block_size=self.block_size,
            )
            response = decode_packet(complete)
        except ValueError as exc:
            raise FramingError(f"service response framing failed: {exc}") from exc
        return self._accept_response(response, command, sequence)

    def info_during_activity(self, activity, *, timeout: float) -> ServiceInfo:
        read_pending = getattr(self.raw_can, "read_pending_frame", None)
        if read_pending is None:
            activity(timeout)
            return self.info(timeout=min(timeout, 5.0))

        sequence, request = self._prepare_request(COMMAND_INFO, b"")
        length = len(request)
        first_frame = bytes([
            ISOTP_FIRST_FRAME | (length >> 8), length & 0xFF,
        ]) + request[:6]
        final_frame = bytes([
            ISOTP_CONSECUTIVE_FRAME | 1,
        ]) + request[6:]
        deadline = time.monotonic() + timeout
        next_probe = 0.0

        while time.monotonic() < deadline:
            activity(0.001)
            now = time.monotonic()
            if now >= next_probe:
                try:
                    _send_can_frame(
                        self.raw_can, SERVICE_REQUEST_ID, first_frame
                    )
                except CanTxBufferFull:
                    pass
                next_probe = now + 0.1

            while True:
                frame = read_pending()
                if frame is None:
                    break
                data = frame.data
                if (frame.extended or frame.remote
                        or frame.can_id != SERVICE_RESPONSE_ID
                        or not data
                        or data[0] & ISOTP_TYPE_MASK != ISOTP_FLOW_CONTROL
                        or data[0] & 0x0F != ISOTP_FLOW_STATUS_CTS):
                    continue

                while True:
                    try:
                        _send_can_frame(
                            self.raw_can, SERVICE_REQUEST_ID, final_frame
                        )
                        break
                    except CanTxBufferFull:
                        time.sleep(0.001)

                try:
                    complete = _receive_isotp(
                        self.raw_can, SERVICE_RESPONSE_ID,
                        SERVICE_REQUEST_ID, time.monotonic() + 5.0,
                        max_packet_size=MAX_RESPONSE_PACKET_SIZE,
                        block_size=self.block_size,
                    )
                    response = decode_packet(complete)
                except ValueError as exc:
                    raise FramingError(
                        f"service response framing failed: {exc}"
                    ) from exc
                payload = self._accept_response(
                    response, COMMAND_INFO, sequence
                )
                return self._decode_info(payload)

        raise TimeoutError(
            f"service mode did not respond within {timeout:g}s"
        )


class ServicePacketClient(_ServiceClient):
    """Service client over a transport carrying complete binary packets."""

    def __init__(self, packet_transport) -> None:
        super().__init__()
        self.packet_transport = packet_transport

    def request(self, command: int, payload: bytes = b"", *,
                timeout: float = 5.0) -> bytes:
        sequence, request = self._prepare_request(command, payload)
        raw_response = self.packet_transport.exchange_service_packet(
            request, timeout=timeout
        )
        try:
            response = decode_packet(raw_response)
        except ValueError as exc:
            raise FramingError(
                f"service response framing failed: {exc}"
            ) from exc
        result = self._accept_response(response, command, sequence)
        confirm = getattr(self.packet_transport, "confirm_service_response", None)
        if confirm is not None and not result and command in (COMMAND_RESET, COMMAND_ENABLE_SECURITY):
            confirm(command, sequence, timeout=timeout)
        return result

    def enter(self, *, timeout: float = 35.0) -> ServiceInfo:
        payload = self.request(
            COMMAND_AIRCANNECT_ENTER, timeout=timeout
        )
        return self._decode_info(payload)

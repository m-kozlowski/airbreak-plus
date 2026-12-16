"""OpenFGBL service packet transport over BLE."""

from __future__ import annotations

import asyncio
import logging
import re
import sys
import time

from as11_ble_common import BleakClient, BleakScanner, BleLoop, RX_CHAR_UUID, TX_CHAR_UUID
from as11_rpc import FramingError, TransportError
from as11_service import MAX_RESPONSE_PACKET_SIZE
from resmed_credentials import load_credentials, load_service_key, resolve_address

try:
    from cryptography.hazmat.primitives import serialization
    from dissononce.dh.x25519.private import PrivateKey
    from dissononce.exceptions.decrypt import DecryptFailedException
    from dissononce.extras.meta.protocol.factory import NoiseProtocolFactory
    from dissononce.processing.impl.handshakestate import HandshakeState
except ImportError as exc:
    raise TransportError(f"OpenFGBL BLE requires dissononce and cryptography ({exc}). "
                         "On Ubuntu, install python3-dissononce.") from exc


log = logging.getLogger("as11.ble")
logging.getLogger("dissononce").setLevel(logging.WARNING)
_TAG_SIZE = 16


def _start_handshake(address: str, key_file: str | None) -> tuple[HandshakeState, bytes]:
    entry = load_credentials(address) if key_file is None else {}
    protocol = NoiseProtocolFactory().get_noise_protocol("Noise_XN_25519_ChaChaPoly_SHA256")
    if key_file is not None or "serviceKeyFile" in entry:
        _, key = load_service_key(key_file if key_file is not None else entry["serviceKeyFile"])
        raw = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                serialization.NoEncryption())
        identity = protocol.dh.generate_keypair(PrivateKey(raw))
        remember = b"\x01"
    else:
        identity = protocol.dh.generate_keypair()
        remember = b"\x00"

    state = protocol.create_handshakestate()
    state.initialize(protocol.pattern, initiator=True, prologue=b"OpenFGBL BLE v1", s=identity)
    return state, remember


async def _bluez_mtu(characteristic) -> int | None:
    """Read the live ATT MTU when Bleak has cached the discovery-time value."""
    obj = getattr(characteristic, "obj", None)
    if sys.platform != "linux" or not isinstance(obj, tuple) or not obj:
        return None
    path = obj[0]
    if not isinstance(path, str) or not path.startswith("/org/bluez/"):
        return None

    try:
        from dbus_fast import BusType, Message, MessageType
        from dbus_fast.aio import MessageBus
        from dbus_fast.errors import AuthError, DBusError
    except ImportError:
        return None

    try:
        bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
        try:
            reply = await bus.call(Message(
                destination="org.bluez", path=path,
                interface="org.freedesktop.DBus.Properties", member="Get",
                signature="ss", body=["org.bluez.GattCharacteristic1", "MTU"],
            ))
            if reply.message_type == MessageType.METHOD_RETURN and reply.signature == "v":
                mtu = reply.body[0].value
                if isinstance(mtu, int) and 23 <= mtu <= 517:
                    return mtu
        finally:
            bus.disconnect()
    except (OSError, EOFError, AuthError, DBusError) as exc:
        log.debug("BlueZ MTU query failed: %s", exc)
    return None


class BleServiceTransport(BleLoop):
    """One encrypted OpenFGBL connection, one packet at a time."""

    _NAME = re.compile(r"OpenFGBL-[0-9A-F]{8}")
    _SCAN_TIMEOUT = 6.0

    def __init__(self, target: str, *, key_file: str | None = None) -> None:
        super().__init__()
        self._by_name = bool(self._NAME.fullmatch(target))
        self._target = target if self._by_name else resolve_address(
            target, allow_uuid=True, expected_family="as11"
        ).lower()
        self._key_file = key_file
        self._client = None
        self._encryptor = self._decryptor = None

    async def _find_device(self):
        # Use the advertised name. The OS may cache the name used by APPL.
        if self._by_name:
            devices = await BleakScanner.discover(timeout=self._SCAN_TIMEOUT, return_adv=True)
            matches = [device for device, adv in devices.values() if adv.local_name == self._target]
            if len(matches) > 1:
                raise TransportError("multiple OpenFGBL devices matched. Select a BLE address.")
            if matches:
                return matches[0], self._target
        else:
            name = None

            def matches_address(device, adv):
                nonlocal name
                if device.address.lower() != self._target or not self._NAME.fullmatch(adv.local_name or ""):
                    return False
                name = adv.local_name
                return True

            device = await BleakScanner.find_device_by_filter(matches_address, timeout=self._SCAN_TIMEOUT)
            if device is not None:
                return device, name
        raise TransportError("OpenFGBL advertisement not found. Enter service mode on the device first.")

    async def _connect(self):
        if not self._by_name:
            state, remember = _start_handshake(self._target, self._key_file)
        device, name = await self._find_device()
        if self._by_name:
            state, remember = _start_handshake(device.address, self._key_file)
        queue = self._incoming = asyncio.Queue()
        client = self._client = BleakClient(
            device, timeout=15.0, disconnected_callback=lambda _: queue.put_nowait(None)
        )
        await client.connect()
        tx = self._tx = client.services.get_characteristic(TX_CHAR_UUID)
        rx = client.services.get_characteristic(RX_CHAR_UUID)
        if tx is None or rx is None or "notify" not in rx.properties:
            raise TransportError("OpenFGBL service characteristics unavailable")
        self._response = "write-without-response" not in tx.properties
        if self._response and "write" not in tx.properties:
            raise TransportError("OpenFGBL write characteristic unavailable")
        self._write_limit = None
        await client.start_notify(rx, lambda _, data: queue.put_nowait(bytes(data)))
        try:
            ready = await asyncio.wait_for(self._handshake(state, remember), 5.0)
        except asyncio.TimeoutError as exc:
            raise TimeoutError("OpenFGBL BLE handshake timed out") from exc
        if ready == b"\x00":
            print(f"Press Start/Stop on {name} now to approve this BLE connection.", file=sys.stderr)
            try:
                ready = await asyncio.wait_for(self._decrypt(1), 30.0)
            except asyncio.TimeoutError as exc:
                raise TimeoutError("OpenFGBL BLE approval timed out") from exc
        if ready != b"\x01":
            raise FramingError("expected OpenFGBL BLE approval")
        try:
            mtu = await asyncio.wait_for(_bluez_mtu(tx), timeout=1.0)
        except asyncio.TimeoutError:
            mtu = None
        # Keep following Bleak if both still report the initial 20-byte limit.
        self._write_limit = mtu - 3 if mtu is not None else None
        if self._write_limit == 20 and tx.max_write_without_response_size == 20:
            self._write_limit = None

    def connect(self) -> None:
        if self._client is not None:
            return
        self._start_loop()
        try:
            self._run(self._connect, timeout=60.0)
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        try:
            if self._client is not None and self._client.is_connected:
                self._submit(self._client.disconnect(), timeout=10.0)
        except Exception as exc:
            log.warning("BLE disconnect failed: %s", exc)
        finally:
            self._client = None
            self._encryptor = self._decryptor = None
            self._stop_loop()

    async def _handshake(self, state: HandshakeState, remember: bytes) -> bytes:
        hello = bytearray()
        state.write_message(b"", hello)
        await self._write(hello)
        reply = await self._receive(48)
        try:
            state.read_message(reply, bytearray())
        except (ValueError, DecryptFailedException) as exc:
            raise FramingError("invalid OpenFGBL BLE handshake reply") from exc
        proof = bytearray()
        self._encryptor, self._decryptor = state.write_message(remember, proof)
        await self._write(proof)
        return await self._decrypt(1)

    async def _receive(self, expected: int | None = None) -> bytes:
        # Each Noise message has its own length prefix, including the handshake.
        data = bytearray()
        size = None
        while size is None or len(data) < size + 2:
            fragment = await self._incoming.get()
            if fragment is None:
                raise TransportError("OpenFGBL BLE connection closed")
            if not fragment:
                raise FramingError("empty OpenFGBL BLE notification")
            data.extend(fragment)
            if size is None and len(data) >= 2:
                size = int.from_bytes(data[:2], "little")
                if not _TAG_SIZE <= size <= MAX_RESPONSE_PACKET_SIZE + _TAG_SIZE:
                    raise FramingError(f"invalid OpenFGBL BLE record size {size}")
                if expected is not None and size != expected:
                    raise FramingError(f"expected {expected} bytes in OpenFGBL BLE record, got {size}")
        if len(data) != size + 2:
            raise FramingError("trailing bytes in OpenFGBL BLE record")
        return bytes(data[2:])

    async def _write(self, message: bytes) -> None:
        if not self._client.is_connected:
            raise TransportError("OpenFGBL BLE connection closed")
        if not self._incoming.empty():
            raise FramingError("unexpected data on OpenFGBL BLE connection")
        chunk = min(244, self._write_limit or self._tx.max_write_without_response_size or 20)
        if chunk < 20:
            raise TransportError("BLE write limit below 20 bytes")
        packet = len(message).to_bytes(2, "little") + message
        for pos in range(0, len(packet), chunk):
            await self._client.write_gatt_char(self._tx, packet[pos:pos + chunk], response=self._response)

    async def _decrypt(self, expected: int | None = None) -> bytes:
        message = await self._receive(None if expected is None else expected + _TAG_SIZE)
        try:
            return self._decryptor.decrypt_with_ad(b"", message)
        except DecryptFailedException as exc:
            raise FramingError("OpenFGBL BLE authentication failed") from exc

    async def _send(self, packet: bytes) -> None:
        await self._write(self._encryptor.encrypt_with_ad(b"", packet))

    async def _exchange(self, packet: bytes) -> bytes:
        await self._send(packet)
        return await self._decrypt()

    def _run(self, operation, *args, timeout: float):
        if self._loop is None:
            raise TransportError("OpenFGBL BLE transport not connected")
        try:
            return self._submit(asyncio.wait_for(operation(*args), timeout), timeout=timeout + 5)
        except TransportError:
            raise
        except (asyncio.TimeoutError, TimeoutError) as exc:
            raise TimeoutError(str(exc) or "OpenFGBL BLE request timed out") from exc
        except Exception as exc:
            raise TransportError(f"OpenFGBL BLE failed: {exc}") from exc

    def exchange_service_packet(self, packet: bytes, *, timeout: float) -> bytes:
        return self._run(self._exchange, packet, timeout=timeout)

    def confirm_service_response(self, command: int, sequence: int, *, timeout: float) -> None:
        receipt = bytes((0x06, command)) + sequence.to_bytes(2, "little")
        self._run(self._send, receipt, timeout=timeout)
        # Keep the connection open while the adapter drains its TX queue.
        if not self._response:
            time.sleep(0.1)

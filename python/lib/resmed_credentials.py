"""Shared Bluetooth application credentials and address resolution.

The historical file name is retained so existing AirSense 11 pairings keep
working. Entries without a family field are existing AirSense 11 records.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from as11_rpc import TransportError


CRED_FILE = Path.home() / ".as11_ble.json"
MAC_RE = re.compile(r"^[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}$")
UUID_RE = re.compile(r"^[0-9A-Fa-f]{8}-([0-9A-Fa-f]{4}-){3}[0-9A-Fa-f]{12}$")


def _credential_key(address: str) -> str:
    return address.upper() if MAC_RE.fullmatch(address) or UUID_RE.fullmatch(address) else address


def load_all_credentials() -> dict:
    try:
        value = json.loads(CRED_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise TransportError(f"cannot read credentials {CRED_FILE}: {exc}") from exc
    if not isinstance(value, dict) or any(not isinstance(entry, dict) for entry in value.values()):
        raise TransportError(f"invalid credentials in {CRED_FILE}: expected address-to-object mapping")
    normalized = {}
    for address, entry in value.items():
        key = _credential_key(address)
        if key in normalized:
            raise TransportError(f"duplicate device address in {CRED_FILE}: {key}")
        normalized[key] = entry
    return normalized


def save_all_credentials(credentials: dict) -> None:
    payload = json.dumps(credentials, indent=2) + "\n"
    CRED_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{CRED_FILE.name}.", dir=CRED_FILE.parent
    )
    temp_path = Path(temp_name)
    try:
        # mkstemp creates mode 0600 on POSIX; Windows uses inherited ACLs.
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            fd = -1
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, CRED_FILE)
    finally:
        if fd >= 0:
            os.close(fd)
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass


def load_credentials(address: str) -> dict:
    return load_all_credentials().get(_credential_key(address), {})


def load_service_key(key_file: str):
    """Return the absolute path and X25519 private key for OpenFGBL BLE."""
    try:
        from cryptography.exceptions import UnsupportedAlgorithm
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    except ImportError as exc:
        raise TransportError("OpenFGBL BLE key validation requires cryptography") from exc

    if not isinstance(key_file, str) or not key_file.strip():
        raise TransportError("OpenFGBL BLE service key path must be a nonempty string")
    try:
        path = Path(key_file).expanduser().absolute()
        data = path.read_bytes()
    except (OSError, RuntimeError, ValueError) as exc:
        raise TransportError(f"cannot read BLE service key {key_file}: {exc}") from exc
    try:
        key = serialization.load_pem_private_key(data, password=None)
    except (TypeError, ValueError, UnsupportedAlgorithm) as exc:
        raise TransportError(f"{key_file}: expected an unencrypted PEM private key") from exc
    if not isinstance(key, X25519PrivateKey):
        raise TransportError(f"{key_file}: expected an X25519 private key")
    return path, key


def save_credentials(address: str, credentials: dict) -> None:
    address = _credential_key(address)
    all_credentials = load_all_credentials()
    existing = all_credentials.get(address, {})
    existing.update(credentials)
    all_credentials[address] = existing
    save_all_credentials(all_credentials)


def credential_family(credentials: dict) -> str:
    """Return the device family, preserving compatibility with old records."""
    return credentials.get("family") or "as11"


def resolve_address(
    target: str | None,
    *,
    allow_uuid: bool,
    expected_family: str | None = None,
) -> str:
    """Resolve a direct Bluetooth address or a shared credential alias."""
    if not target:
        raise SystemExit("no address: pass a device address or alias")
    if MAC_RE.fullmatch(target) or (allow_uuid and UUID_RE.fullmatch(target)):
        return target.upper()
    for address, credentials in load_all_credentials().items():
        if credentials.get("alias") == target:
            if (expected_family is not None
                    and credential_family(credentials) != expected_family):
                continue
            if not allow_uuid and not MAC_RE.fullmatch(address):
                continue
            return _credential_key(address)
    address_types = "MAC/UUID/alias" if allow_uuid else "MAC/alias"
    raise SystemExit(f"no {address_types} matched: {target!r}")


__all__ = [
    "CRED_FILE", "MAC_RE", "UUID_RE",
    "load_all_credentials", "save_all_credentials",
    "load_credentials", "save_credentials", "load_service_key", "credential_family",
    "resolve_address",
]

"""Shared Air11 firmware regions, descriptors, and patching primitives."""

# This work was not produced in affiliation with any of the device manufactures and is,
# and is intended to be, an independent, third-party research project.
#
# This work is presented for research and educational purposes only. Any use or reproduction
# of this work is at your sole risk. The work is provided "as is" and "as available", and without
# warranties of any kind, whether express or implied, including, but not limited to, implied
# warranties of merchantability, non-infringement of third party rights, or fitness for a
# particular purpose.
#
# See LICENSE in main repository for distribution license and additional restrictions.

import hashlib
import re
import struct
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .as11_conf_discovery import discover_conf_global_count, discover_dataitem_layout
from .as11_openfgbl import OpenFgblPolicy
from .firmware_io import ImageError, block_crc, paths_alias, read_ascii_id, read_file, write_output


AS11_FLASH_BASE = 0x08000000
AS11_FULL_IMAGE_SIZE = 0x200000

AS11_LAYOUT = {
    "FGBL": (0x00000, 0x20000),
    "CONF": (0x20000, 0x20000),
    "APPL": (0x40000, 0x1C0000),
}
AS11_BLOCK_NAMES = tuple(AS11_LAYOUT)
AS11_APCX_BLOCKS = ("CONF", "APPL")
AS11_SIGNATURE_SIZE = 512
AS11_SIGNATURE_HEADER = struct.Struct("<II")
AS11_APCX_SIZE = AS11_FULL_IMAGE_SIZE - AS11_LAYOUT["CONF"][0]
AS11_IMAGE_SIZES = (AS11_FULL_IMAGE_SIZE, AS11_APCX_SIZE)
AS11_BID_SIZE = 0x20
AS11_PLATFORM = "SIMPLICITY"
FGBL_KEY_DIR = Path(__file__).resolve().parents[2] / "keys" / "fgbl"


@dataclass(frozen=True)
class Air11Bootloader:
    bid_offset: int
    layout: dict[str, tuple[int, int]]
    crc_blocks: tuple[str, ...]
    signed_blocks: tuple[str, ...]
    accepts_fgbl_ota0005: bool
    accepts_ota0006: bool
    supports_secure_area_handoff: bool
    public_key_offset: int | None = None
    can_write_protected_fgbl: bool | None = None

    def public_key_sha256(self, fgbl):
        """Check the stored digest of the RSA modulus and exponent in FGBL."""
        start = self.public_key_offset
        if start is None:
            raise ImageError("unknown FGBL public key location")
        end = start + 512 + 3
        digest = hashlib.sha256(fgbl[start:end]).digest()
        if digest != fgbl[end:end + 32]:
            raise ImageError("FGBL public key SHA-256 mismatch")
        return digest


AS11_BOOTLOADERS = {
    "1.1.0.736edbdfd": Air11Bootloader(
        bid_offset=0x4000, layout=AS11_LAYOUT,
        crc_blocks=AS11_BLOCK_NAMES, signed_blocks=(),
        accepts_fgbl_ota0005=True, accepts_ota0006=False, supports_secure_area_handoff=False),
    "2.1.0.8046cc2bd": Air11Bootloader(
        bid_offset=0x6B04, layout=AS11_LAYOUT,
        crc_blocks=AS11_APCX_BLOCKS, signed_blocks=AS11_BLOCK_NAMES,
        accepts_fgbl_ota0005=False, accepts_ota0006=True, supports_secure_area_handoff=True,
        public_key_offset=0x5914),
}

OPENFGBL = Air11Bootloader(
    bid_offset=0x4024, layout=AS11_LAYOUT,
    crc_blocks=AS11_BLOCK_NAMES, signed_blocks=(),
    accepts_fgbl_ota0005=True, accepts_ota0006=True, supports_secure_area_handoff=True,
    can_write_protected_fgbl=False)


def openfgbl_version(identifier):
    """Parse the bootloader build ID, independent of the CAN service version."""
    if not identifier:
        return None
    bid = identifier.removeprefix("SW04601.00.")
    match = re.fullmatch(r"OpenFGBL (0|[1-9][0-9]{0,2})\.(0|[1-9][0-9]{0,2})\.(0|[1-9][0-9]{0,2})", bid)
    if not match or len(bid) > 16:
        return None
    version = tuple(map(int, match.groups()))
    return version if max(version) <= 255 else None


def openfgbl_policy(fgbl):
    """Read the policy byte from an identified OpenFGBL image."""
    try:
        return OpenFgblPolicy.decode(fgbl[OPENFGBL.bid_offset + 11])
    except (IndexError, ValueError) as exc:
        raise ImageError(f"invalid OpenFGBL manifest: {exc}") from exc


def as11_bootloader(bid, *, require_known_version=False):
    """OpenFGBL's image layout is shared, but protection checks need a verified release."""
    version = openfgbl_version(bid)
    if version is not None:
        if require_known_version and version not in ((0, 11, 0), (0, 12, 0)):
            return None
        return OPENFGBL
    return AS11_BOOTLOADERS.get(bid)


@dataclass(frozen=True)
class RunningBootloader:
    """Bootloader state reported for one operation. None means unknown.

    RPC reports FGBL protection at boot. The service reports live flash
    protection and can identify trusted keys by their full digests.
    """

    source: Literal["rpc", "service"]
    build_id: str | None = None
    compatibility_id: str | None = None
    boot_info_available: bool | None = None
    security_enabled: bool | None = None
    fgbl_secure: bool | None = None
    primary_skf: int | None = None
    public_key_digests: tuple[bytes, ...] | None = None
    boot_signatures_enforced: bool | None = None
    fgbl_signature_required: bool | None = None
    apcx_signatures_required: bool | None = None
    fgbl_replacement: tuple[str, str] | None = None  # OTA!0005, OTA!0006
    ota0006_signature_policy: str = "unknown"
    policy_error: str | None = None

    @property
    def bid(self) -> str:
        """Use APPL's compatibility ID when the running build is unconfirmed."""
        return (self.build_id or self.compatibility_id or "").removeprefix("SW04601.00.")

    @property
    def profile(self) -> Air11Bootloader | None:
        return as11_bootloader(self.bid)

    @property
    def protection_active(self) -> bool | None:
        """Only the service can confirm MCU SECURITY is off. RPC reports FGBL coverage at boot."""
        if self.security_enabled or self.fgbl_secure:
            return True
        if self.security_enabled is False and self.fgbl_secure is False:
            return False
        return None


def as11_has_fgbl(data):
    """Protected dumps have zero vectors. OTA extraction fills absent flash with 0xFF."""
    if len(data) == AS11_APCX_SIZE or data[:8] == bytes(8):
        return False
    size = AS11_LAYOUT["FGBL"][1]
    return data[:8] != b"\xFF" * 8 or data.count(0xFF, 0, size) != size


def as11_boot_id(data):
    """Return the image identity used by tools and CAN INFO."""
    if not as11_has_fgbl(data):
        return None

    offset = OPENFGBL.bid_offset
    manifest = data[offset:offset + 12]
    if manifest[:8] == b"OpenFGBL":
        if len(manifest) != 12:
            return None
        bid = "OpenFGBL " + ".".join(map(str, manifest[8:11]))
        return bid if openfgbl_version(bid) is not None else None

    unknown = None
    for offset in dict.fromkeys(boot.bid_offset for boot in AS11_BOOTLOADERS.values()):
        value = read_ascii_id(data, offset, AS11_BID_SIZE, padding=b"\xff")
        if value in AS11_BOOTLOADERS:
            if AS11_BOOTLOADERS[value].bid_offset == offset:
                return value
        elif value and re.fullmatch(r"\d+\.\d+\.\d+\.[0-9a-f]{7,40}", value):
            unknown = value
    return unknown


def as11_layout_for_fgbl(data):
    boot_id = as11_boot_id(data)
    boot = as11_bootloader(boot_id)
    if boot is None:
        raise ImageError(f"unsupported Air11 bootloader ID {boot_id!r}")
    return boot_id, boot.layout


def as11_layout_for_image(data):
    """Return the BID and file-relative locations of the available blocks."""
    if len(data) not in AS11_IMAGE_SIZES:
        raise ImageError(f"expected a full Air11 image or raw APCX, got {len(data)} bytes")
    if not as11_has_fgbl(data):
        base = AS11_FULL_IMAGE_SIZE - len(data)
        return None, {name: (offset - base, size)
                      for name, (offset, size) in AS11_LAYOUT.items() if name in AS11_APCX_BLOCKS}
    return as11_layout_for_fgbl(data)


def as11_standalone_block(data):
    """Identify a standalone block independently of its CRC and signature."""
    if len(data) == AS11_LAYOUT["CONF"][1]:
        platform_id = struct.unpack_from("<I", data, 4)[0]
        if platform_id == 46 and read_ascii_id(data, 0x18) == AS11_PLATFORM:
            return "CONF", None, AS11_LAYOUT

    for name in ("FGBL", "APPL"):
        offset, size = AS11_LAYOUT[name]
        if len(data) != size:
            continue
        stack, reset = struct.unpack_from("<II", data)
        start = AS11_FLASH_BASE + offset
        if not stack or stack % 4 or not (reset & 1) or not start <= reset < start + size:
            continue
        if name == "FGBL":
            return name, *as11_layout_for_fgbl(data)
        return name, None, AS11_LAYOUT
    return None


def as11_has_crc(name, boot_id):
    if not boot_id:
        return name in AS11_APCX_BLOCKS
    return name in as11_bootloader(boot_id).crc_blocks


def fgbl_skf(digest):
    return int.from_bytes(digest[:4], "little")


def fgbl_public_key_sha256(key):
    numbers = key.public_numbers()
    if numbers.e.bit_length() > 24:
        raise ImageError("FGBL public exponent exceeds 3 bytes")
    return hashlib.sha256(numbers.n.to_bytes(512, "big") + numbers.e.to_bytes(3, "big")).digest()


def load_fgbl_public_key(path, *, expected_digest=None):
    """Only trust a repository key whose identity matches its filename and FGBL."""
    try:
        from cryptography.exceptions import UnsupportedAlgorithm
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
    except ImportError as exc:
        raise ImageError(f"{path.name}: Air11 RSA verification requires the cryptography package") from exc
    try:
        key = serialization.load_pem_public_key(read_file(path))
    except (ValueError, UnsupportedAlgorithm) as exc:
        raise ImageError(f"{path}: invalid FGBL public key") from exc
    if not isinstance(key, rsa.RSAPublicKey) or key.key_size != 4096:
        raise ImageError(f"{path}: expected an RSA-4096 public key")
    digest = fgbl_public_key_sha256(key)
    skf = fgbl_skf(digest)
    if path.name != f"{skf:08x}.pem":
        raise ImageError(f"{path}: public key has SKF 0x{skf:08x}")
    if expected_digest is not None and digest != expected_digest:
        raise ImageError(f"{path}: public key SHA-256 differs from FGBL")
    return key


def load_as11_signing_key(path, *, password_prompt=None):
    """Load an RSA-4096 private key for Air11 signatures."""
    try:
        from cryptography.exceptions import UnsupportedAlgorithm
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
    except ImportError as exc:
        raise ImageError("Air11 signing requires the cryptography package") from exc

    data = read_file(path)
    try:
        try:
            key = serialization.load_pem_private_key(data, password=None)
        except TypeError:
            if password_prompt is None:
                raise ImageError("encrypted signing key requires an interactive terminal")
            password = password_prompt("Signing key passphrase: ").encode("utf-8")
            key = serialization.load_pem_private_key(data, password=password)
    except EOFError as exc:
        raise ImageError("signing key passphrase was not provided") from exc
    except (TypeError, ValueError, UnsupportedAlgorithm) as exc:
        raise ImageError(f"{path}: invalid PEM private key or incorrect passphrase") from exc
    if not isinstance(key, rsa.RSAPrivateKey) or key.key_size != 4096:
        raise ImageError(f"{path}: expected an RSA-4096 private key")
    return key


def _as11_pss_parameters():
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    sha256 = hashes.SHA256()
    return padding.PSS(mgf=padding.MGF1(sha256), salt_length=32), sha256


def as11_sign(data, key):
    """Sign firmware or an OTA container with an Air11 signing key."""
    return key.sign(data, *_as11_pss_parameters())


def as11_signature_valid(data, signature, key):
    """Verify a region or OTA signature with one loaded RSA key."""
    from cryptography.exceptions import InvalidSignature

    try:
        key.verify(signature, data, *_as11_pss_parameters())
    except InvalidSignature:
        return False
    return True


def as11_sign_block(name, block, key):
    """Replace a CONF or APPL signature and cover the new trailer with CRC16."""
    if name not in AS11_APCX_BLOCKS or len(block) != AS11_LAYOUT[name][1]:
        raise ImageError("expected a complete CONF or APPL block")
    end = len(block) - AS11_SIGNATURE_SIZE - 2
    header = end - AS11_SIGNATURE_HEADER.size
    data = bytearray(block)
    marker, _ = AS11_SIGNATURE_HEADER.unpack_from(data, header)
    if marker != 1:
        trailer = data[header:-2]
        if trailer != b"\xff" * len(trailer) and trailer != bytes(len(trailer)):
            raise ImageError(f"{name}: refusing to overwrite an unrecognized signature trailer")
        AS11_SIGNATURE_HEADER.pack_into(data, header, 1, 0)
    signature = as11_sign(bytes(data[:end]), key)
    if len(signature) != AS11_SIGNATURE_SIZE:
        raise ImageError(f"{name}: expected an RSA-4096 signature")
    data[end:-2] = signature
    data[-2:] = block_crc(data)[1].to_bytes(2, "big")
    return bytes(data)


@dataclass(frozen=True)
class Air11Integrity:
    boot_id: str | None
    crc: tuple[int, int, bool] | None
    signature_present: bool
    signatures: dict[int, bool]
    signature_errors: tuple[str, ...] = ()
    require_apcx_signature: bool = False
    local_keys_only: bool = False

    @property
    def matches_any_key(self) -> bool:
        return any(self.signatures.values())

    @property
    def valid_signature(self) -> bool:
        """Check the signature against the selected bootloader's block policy."""
        if self.require_apcx_signature:
            return self.matches_any_key
        return not self.signature_errors and len(self.signatures) == 1 and all(self.signatures.values())

    def signature_failed(self, name: str) -> bool:
        """Return whether this block failed a signature check required by its bootloader."""
        boot = as11_bootloader(self.boot_id)
        required = self.require_apcx_signature or (boot is not None and name in boot.signed_blocks)
        return required and not self.valid_signature

    def __str__(self):
        checks = []
        if self.crc:
            stored, computed, valid = self.crc
            state = "ok" if valid else f"bad, computed 0x{computed:04X}"
            checks.append(f"crc=0x{stored:04X} ({state})")
        if not self.signature_present:
            checks.append("RSA-PSS=absent")
        elif not self.signatures and not self.signature_errors:
            checks.append("RSA-PSS=present")
        if self.local_keys_only and self.signatures and not self.matches_any_key:
            tried = ", ".join(f"0x{skf:08x}" for skf in self.signatures)
            checks.append(f"RSA-PSS=unverified (no matching local key, tried SKF {tried})")
        else:
            mismatch = "no match" if self.local_keys_only else "invalid"
            for skf, valid in self.signatures.items():
                state = "ok" if valid else mismatch
                checks.append(f"RSA-PSS (SKF 0x{skf:08x})={state}")
        for error in self.signature_errors:
            checks.append(f"RSA-PSS=not checked ({error})")
        return " ".join(checks)


class Air11Verifier:
    """Report block checks for one bootloader or all known keys if FGBL is absent."""

    def __init__(self, boot_id, *, fgbl=None, skf=None, layout=AS11_LAYOUT, apcx_key_digests=None,
                 local_key=None):
        self.boot_id = boot_id
        self.boot = as11_bootloader(boot_id)
        self.layout = self.boot.layout if self.boot else layout
        self.keys = {}
        self.key_errors = []
        if boot_id and self.boot is None:
            raise ImageError(f"unsupported Air11 bootloader ID {boot_id!r}")
        self.policy = None
        self.require_apcx = apcx_key_digests is not None
        if not self.require_apcx and self.boot is OPENFGBL and fgbl is not None:
            self.policy = openfgbl_policy(fgbl)
            self.require_apcx = bool(self.policy & OpenFgblPolicy.REQUIRE_APCX_SIGNATURES)
        try:
            self._load_keys(fgbl, skf, apcx_key_digests, local_key)
        except (ImageError, OSError) as exc:
            self.key_errors.append(str(exc))

    def _load_keys(self, fgbl, skf, apcx_key_digests, local_key):
        if apcx_key_digests is not None:
            if not apcx_key_digests:
                raise ImageError("CONF/APPL signature verification requires at least one key digest")
            # The SKF selects a file, but only the complete digest identifies a trusted key.
            paths = [(FGBL_KEY_DIR / f"{fgbl_skf(digest):08x}.pem", digest) for digest in apcx_key_digests]
        elif self.boot and self.boot.signed_blocks:
            digest = None
            if fgbl is not None:
                digest = self.boot.public_key_sha256(fgbl)
                skf = fgbl_skf(digest)
            if skf is None:
                raise ImageError(f"FGBL {self.boot_id} SKF is unknown")
            path = FGBL_KEY_DIR / f"{skf:08x}.pem"
            if not path.is_file():
                raise ImageError(f"unknown FGBL public key (SKF 0x{skf:08x})")
            paths = [(path, digest)]
        elif self.boot is None or self.require_apcx or local_key is not None:
            # An incoming OpenFGBL manifest gives the policy but no key digests.
            if local_key is not None:
                self.keys[fgbl_skf(fgbl_public_key_sha256(local_key))] = local_key
            paths = [(path, None) for path in sorted(FGBL_KEY_DIR.glob("*.pem"))]
            if not paths and not self.keys:
                raise ImageError(f"no FGBL public keys in {FGBL_KEY_DIR}")
        else:
            return

        for path, digest in paths:
            if not re.fullmatch(r"[0-9a-f]{8}\.pem", path.name):
                self.key_errors.append(f"{path}: expected an eight-digit lowercase SKF filename")
                continue
            try:
                self.keys[int(path.stem, 16)] = load_fgbl_public_key(path, expected_digest=digest)
            except ImageError as exc:
                self.key_errors.append(str(exc))

    def verify_signature(self, data, signature):
        """Check a region or OTA signature against each loaded public key."""
        return {skf: as11_signature_valid(data, signature, key) for skf, key in self.keys.items()}

    def check(self, name, block):
        if name == "FGBL" and not self.boot_id:
            raise ImageError("unsupported Air11 bootloader ID")
        expected = self.layout[name][1]
        if len(block) != expected:
            raise ImageError(f"{name}: expected {expected} bytes, got {len(block)}")
        crc = block_crc(block) if as11_has_crc(name, self.boot_id) else None
        end = len(block) - AS11_SIGNATURE_SIZE - (2 if crc is not None else 0)
        marker, _ = AS11_SIGNATURE_HEADER.unpack_from(block, end - AS11_SIGNATURE_HEADER.size)
        present = marker == 1
        required = self.require_apcx and name in AS11_APCX_BLOCKS
        check_local = self.keys and name in AS11_APCX_BLOCKS
        if not present or (self.boot and name not in self.boot.signed_blocks and not required and not check_local):
            return Air11Integrity(self.boot_id, crc, present, {}, require_apcx_signature=required)
        signatures = {}
        if self.keys:
            data, signature = bytes(block[:end]), bytes(block[end:end + AS11_SIGNATURE_SIZE])
            signatures = self.verify_signature(data, signature)
        return Air11Integrity(self.boot_id, crc, present, signatures, tuple(self.key_errors), required)


def as11_integrity_error(name: str, result: Air11Integrity, *, allow_crc_mismatch=False,
                         allow_unsigned=False) -> str | None:
    """Check a block against the integrity requirements of its selected FGBL."""
    if not allow_unsigned and result.signature_failed(name):
        return f"{name}: FGBL {result.boot_id} requires a valid signature. {result}"
    if result.crc and not result.crc[2] and not allow_crc_mismatch:
        return f"{name} CRC mismatch: {result}"
    return None


DATAITEM_FLAG_MASKS = {
    "ACT": 0x0001,
    "VIS": 0x0002,
    "MOD": 0x0004,
    "SGN": 0x0008,
    "INH": 0x0010,
    "VAL": 0x0020,
    "ULK": 0x0040,
    "RAW": 0x0080,
    "MON": 0x0100,
    "RPC": 0x0200,
    "RPW": 0x0400,
    "PST": 0x0800,
}


class S11Firmware(object):

    FLASH_BASE = AS11_FLASH_BASE

    GLOBALS_REL = 0x104

    G1_STRIDE = 10
    G2_STRIDE = 32
    G3_STRIDE = 20
    G5_STRIDE = 16
    G10_STRIDE = 14

    DESCRIPTOR_FIELDS = {
        "g1": {
            "flags": (0x00, 2),
            "data_rule_id": (0x02, 1),
            "linked_counter_index": (0x04, 2),
            "change_event_queue_index": (0x06, 1),
            "buffer_capacity": (0x08, 2),
        },
        "g2": {
            "flags": (0x00, 2),
            "data_rule_id": (0x02, 1),
            "linked_counter_index": (0x04, 2),
            "change_event_queue_index": (0x06, 1),
            "default": (0x08, 4),
            "max": (0x0C, 4),
            "min": (0x10, 4),
            "decimal_places": (0x14, 1),
            "scale": (0x16, 2),
            "step": (0x18, 2),
            "bounds_slot": (0x1A, 1),
            "sample_block_signal_id": (0x1B, 1),
            "quantity_class": (0x1C, 1),
        },
        "g3": {
            "flags": (0x00, 2),
            "data_rule_id": (0x02, 1),
            "linked_counter_index": (0x04, 2),
            "change_event_queue_index": (0x06, 1),
            "default_mask": (0x08, 4),
            "editable_mask": (0x0C, 4),
            "bit_count": (0x10, 1),
            "selection_order_offset": (0x12, 2),
        },
        "g5": {
            "flags": (0x00, 2),
            "data_rule_id": (0x02, 1),
            "linked_counter_index": (0x04, 2),
            "change_event_queue_index": (0x06, 1),
            "default_option": (0x08, 1),
            "n_options": (0x09, 1),
            "reserved": (0x0A, 2),
            "option_mask": (0x0C, 4),
        },
    }

    def __init__(self, fileobj):
        self.input_path = getattr(fileobj, "name", None)
        self.fw = bytearray(fileobj.read())
        self.bid, layout = as11_layout_for_image(self.fw)
        self.has_fgbl = "FGBL" in layout
        self.layout = layout if self.has_fgbl else AS11_LAYOUT
        self.input_offset = AS11_FULL_IMAGE_SIZE - len(self.fw)
        if self.input_offset:
            # Keep all internal offsets relative to the flash base.
            self.fw[:0] = bytes(self.input_offset)
        self.FGBL_OFF, self.FGBL_SIZE = self.layout["FGBL"]
        self.CONF_OFF, self.CONF_SIZE = self.layout["CONF"]
        self.APPL_OFF, self.APPL_SIZE = self.layout["APPL"]
        self.CONF_CRC_OFF = self.CONF_OFF + self.CONF_SIZE - 2
        self._missing_fgbl = None if self.has_fgbl else bytes(self.fw[:self.CONF_OFF])
        self._rpc_json_index = None
        self._conf_free = None

        self.data_version = self.u32(self.CONF_OFF)
        self.platform = self.read_str(self.CONF_OFF + 0x18, 16)
        self.model = self.read_str(self.CONF_OFF + 0x28, 16)
        self.codename = self.read_str(self.CONF_OFF + 0x38, 16)
        self.appl_ver = self.find_app_version() or "unknown"

        if self.platform != AS11_PLATFORM:
            raise IOError("Not an AS11 firmware (platform='%s')" % self.platform)

        self.verifier = Air11Verifier(self.bid, fgbl=self.fw)
        self.input_checks = {
            name: self.verifier.check(name, self.fw[off:off + size])
            for name, off, size in self.blocks()
        }
        self._unverified_blocks = {}
        self.boot_signatures_disabled = False
        self._prepared = False

    def print_info(self):
        print("Firmware Info:")
        print("  Bootloader       " + (self.bid if self.has_fgbl else "unavailable"))
        print("  Application      " + self.appl_ver)
        print("  Platform         %s / %s / %s" % (self.platform, self.model, self.codename))
        for name, result in self.input_checks.items():
            print(f"  {name:<16} {result}")

    def prepare_for_patching(self):
        """Check the input before building the descriptor and application indexes."""
        for name, off, size in self.blocks():
            result = self.input_checks[name]
            if result.crc and not result.crc[2]:
                raise ValueError(f"input {name} CRC mismatch: {result}")
            if name == "FGBL":
                if error := as11_integrity_error(name, result):
                    raise ValueError(f"invalid input firmware: {error}")
            elif not self.has_fgbl and result.signature_present and not result.matches_any_key:
                # Detect changes to signed APCX data even without a matching public key.
                length = size - (2 if result.crc else 0)
                self._unverified_blocks[name] = (length, hashlib.sha256(self.fw[off:off + length]).digest())

        self.setup_arrays()
        self.short_names = self.build_short_names()
        self.appl_nodes = self.build_appl_nodes()
        self._prepared = True

    def blocks(self):
        names = AS11_BLOCK_NAMES if self.has_fgbl else AS11_APCX_BLOCKS
        for name in names:
            yield name, *self.layout[name]

    def find_app_version(self):
        last = None
        appl = bytes(self.fw[self.APPL_OFF:self.APPL_OFF + self.APPL_SIZE])
        for match in re.finditer(rb"(\d+\.\d+\.\d+\.[0-9a-f]{7,40})", appl):
            last = match.group(1).decode("ascii", errors="replace")
        if last:
            return last

        text = appl.decode("latin1", errors="ignore")
        last = None
        for match in re.finditer(r"SW\d+\.(\d+\.\d+\.\d+\.\d+(?:\.[0-9a-f]{7,40})?)", text):
            last = match.group(1)
        if last:
            return last
        for match in re.finditer(r"(?<!\d)(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})(?!\d)", text):
            last = match.group(1)
        return last

    def appx_version_key(self):
        match = re.match(r"^(\d+)\.(\d+)\.(\d+)(?:\.|$)", self.appl_ver)
        if match is None:
            raise ValueError("cannot derive APPX payload version from %r" % self.appl_ver)
        return "_".join(match.groups())

    def read_str(self, off, length):
        return bytes(self.fw[off:off + length]).decode("ascii", errors="replace").split("\x00")[0]

    def u8(self, off):
        return self.fw[off]

    def u16(self, off):
        return struct.unpack_from("<H", self.fw, off)[0]

    def u32(self, off):
        return struct.unpack_from("<I", self.fw, off)[0]

    def write_u8(self, off, value):
        self.fw[off] = value & 0xFF

    def write_u16(self, off, value):
        struct.pack_into("<H", self.fw, off, value & 0xFFFF)

    def write_u32(self, off, value):
        struct.pack_into("<I", self.fw, off, value & 0xFFFFFFFF)

    def ptr_to_off(self, ptr):
        off = ptr - self.FLASH_BASE
        if 0 <= off < len(self.fw):
            return off
        return None

    def off_to_addr(self, off):
        return self.FLASH_BASE + off

    def string_at_ptr(self, ptr, max_len=120, allow_empty=False):
        off = self.ptr_to_off(ptr)
        if off is None:
            return None
        end_limit = min(len(self.fw), off + max_len + 1)
        end = self.fw.find(b"\x00", off, end_limit)
        if end < 0:
            return None
        if end == off and not allow_empty:
            return None
        raw = bytes(self.fw[off:end])
        if any(byte < 0x20 or byte > 0x7E for byte in raw):
            return None
        return raw.decode("ascii")

    @property
    def search_start(self):
        return self.FGBL_OFF if self.has_fgbl else self.CONF_OFF

    def find_bytes(self, dataseq, start=0, unique=True):
        if isinstance(dataseq, str):
            dataseq = bytes.fromhex(dataseq)
        needle = tuple(dataseq)

        def find_from(pos):
            end = len(self.fw) - len(needle) + 1
            for off in range(pos, end):
                for idx, byte in enumerate(needle):
                    if byte is not None and self.fw[off + idx] != byte:
                        break
                else:
                    return off
            return -1

        i1 = find_from(max(start, self.search_start))
        if i1 < 0:
            raise ValueError("Passed sequence not found")
        if not unique:
            return i1
        i2 = find_from(i1 + 1)
        if i2 >= 0:
            raise ValueError("Passed sequence is not unique! Found at 0x%x and 0x%x" % (i1, i2))
        return i1

    def read_thumb2_bl_target(self, off):
        # Decode the target of a Thumb-2 immediate BL instruction.
        first = self.u16(off)
        second = self.u16(off + 2)
        if (first & 0xF800) != 0xF000 or (second & 0xD000) != 0xD000:
            raise ValueError("instruction at 0x%08X is not Thumb-2 BL" % self.off_to_addr(off))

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
        return self.off_to_addr(off) + 4 + immediate

    def write_thumb2_bl_target(self, off, target):
        """Replace a Thumb-2 BL target while preserving the call site."""
        source = self.off_to_addr(off)
        immediate = (target & ~1) - (source + 4)
        if immediate & 1 or not -(1 << 24) <= immediate < (1 << 24):
            raise ValueError(
                "Thumb-2 BL from 0x%08X cannot reach 0x%08X" %
                (source, target)
            )

        encoded = immediate & ((1 << 25) - 1)
        sign = (encoded >> 24) & 1
        i1 = (encoded >> 23) & 1
        i2 = (encoded >> 22) & 1
        j1 = ((~i1) & 1) ^ sign
        j2 = ((~i2) & 1) ^ sign
        first = 0xF000 | (sign << 10) | ((encoded >> 12) & 0x03FF)
        second = (
            0xD000 | (j1 << 13) | (j2 << 11) |
            ((encoded >> 1) & 0x07FF)
        )
        self.write_u16(off, first)
        self.write_u16(off + 2, second)

    def thumb2_bw_bytes(self, off, target):
        """Encode an unconditional Thumb-2 B.W from an image offset."""
        source = self.off_to_addr(off)
        immediate = (target & ~1) - (source + 4)
        if immediate & 1 or not -(1 << 24) <= immediate < (1 << 24):
            raise ValueError(
                "Thumb-2 B.W from 0x%08X cannot reach 0x%08X" %
                (source, target)
            )

        encoded = immediate & ((1 << 25) - 1)
        sign = (encoded >> 24) & 1
        i1 = (encoded >> 23) & 1
        i2 = (encoded >> 22) & 1
        j1 = ((~i1) & 1) ^ sign
        j2 = ((~i2) & 1) ^ sign
        first = 0xF000 | (sign << 10) | ((encoded >> 12) & 0x03FF)
        second = (
            0x9000 | (j1 << 13) | (j2 << 11) |
            ((encoded >> 1) & 0x07FF)
        )
        return struct.pack("<HH", first, second)

    def patch(self, patchdata, addr=None, dataseq=None, verbose=True,
              checkempty=False, clobber=False):
        patchdata = bytes(patchdata)
        if addr is None:
            if dataseq is None:
                raise ValueError("Need addr or dataseq")
            addr = self.find_bytes(dataseq)
        if verbose:
            print("Patching %d bytes at 0x%x" % (len(patchdata), addr))
        if checkempty and not clobber and bytes(self.fw[addr:addr + len(patchdata)]) != b"\xFF" * len(patchdata):
            raise ValueError("Appears data in section you want me to patch! Bailing out...")
        self.fw[addr:addr + len(patchdata)] = patchdata

    def patch_exact(self, address, before, after):
        """Replace one fixed-size site when its current bytes are known."""
        before = bytes.fromhex(before) if isinstance(before, str) else bytes(before)
        after = bytes.fromhex(after) if isinstance(after, str) else bytes(after)
        off = address - self.FLASH_BASE
        current = bytes(self.fw[off:off + len(before)])
        if current not in (before, after):
            raise ValueError(
                "patch site 0x%08X contains %s, expected %s" %
                (address, current.hex(), before.hex())
            )
        if current == before:
            self.fw[off:off + len(after)] = after
            return True
        return False

    def globals_addr(self):
        # Master table: trampoline at CONF+0x100, pointer at CONF+0x104.
        ptr = self.u32(self.CONF_OFF + self.GLOBALS_REL)
        off = self.ptr_to_off(ptr)
        if off is None:
            raise ValueError("globals pointer 0x%08X is outside image" % ptr)
        return off

    def read_globals(self):
        out = []
        base = self.globals_addr()
        count = discover_conf_global_count(self.fw, base)
        for idx in range(count):
            value = self.u32(base + idx * 4)
            off = self.ptr_to_off(value)
            out.append({
                "index": idx,
                "value": value,
                "offset": off,
            })
        return out

    def globals_offset(self, idx):
        row = self.globals[idx]
        if row["offset"] is None:
            raise ValueError(
                "globals[%d] value 0x%08X is not a flash pointer" %
                (idx, row["value"])
            )
        return row["offset"]

    def allocate_conf(self, size, alignment=4):
        """Reserve bytes from the high end of the main erased CONF area."""
        if self._conf_free is None:
            # Use the large gap between the tables and footer, not small FF
            # fields inside descriptors. Keep reservations even before writing.
            runs = list(re.finditer(rb"\xff+", self.fw[self.CONF_OFF:self.CONF_CRC_OFF]))
            if not runs:
                raise ValueError("CONF has no erased allocation space")
            gap = max(runs, key=lambda run: run.end() - run.start())
            self._conf_free = (self.CONF_OFF + gap.start(), self.CONF_OFF + gap.end())
        start, end = self._conf_free
        off = (end - size) // alignment * alignment
        if off < start:
            raise ValueError("CONF allocation exhausted: need %d bytes" % size)
        self._conf_free = (start, off)
        return off

    def find_storage_group(self, name):
        """Return the g[6] header for a three-letter settings filename stem."""
        base = self.globals_offset(6)
        for index in range(7):
            off = base + index * 16
            if self.read_str(off, 4) == name.upper():
                return off
        raise ValueError("unknown settings storage group %s" % name)

    def extend_storage_group(self, name, identifiers):
        """Append DataItems to a settings group and bind its update counter."""
        header = self.find_storage_group(name)
        counter = self.u16(header + 4)
        old_off = self.ptr_to_off(self.u32(header + 8))
        old_count = self.u8(header + 12)
        members = [self.u16(old_off + index * 2) for index in range(old_count)]
        rows = []
        for identifier in identifiers:
            matches = self.find_descriptors(identifier)
            if not matches:
                raise ValueError("unknown storage DataItem %s" % identifier)
            rows.extend(matches)
        for row in rows:
            if row["var_id"] not in members:
                members.append(row["var_id"])

        if len(members) > 255:
            raise ValueError("storage group %s exceeds 255 members" % name)
        if len(members) != old_count:
            data = struct.pack("<%dH" % len(members), *members)
            off = self.allocate_conf(len(data))
            self.fw[off:off + len(data)] = data
            # Only the member list moves; the header and original list stay put.
            self.write_u32(header + 8, self.FLASH_BASE + off)
            self.write_u8(header + 12, len(members))
            print("Extending %s storage: %d -> %d members at 0x%08X" %
                  (name, old_count, len(members), self.FLASH_BASE + off))

        # Membership controls serialization; the counter makes a Set schedule
        # a write even when no other member of this group has changed.
        for row in rows:
            self.write_descriptor_fields(row, {"linked_counter_index": counter})

    def setup_arrays(self):
        self.globals = self.read_globals()
        self.perm_table = self.globals_offset(18)

        item_layout = discover_dataitem_layout(self.fw, self.APPL_OFF)
        self.arrays = {
            "g1": dict(base=self.globals_offset(1), stride=self.G1_STRIDE,
                       count=item_layout.g1_count, id_base=item_layout.g1_base),
            "g2": dict(base=self.globals_offset(2), stride=self.G2_STRIDE,
                       count=item_layout.g2_count, id_base=item_layout.g2_base),
            "g3": dict(base=self.globals_offset(3), stride=self.G3_STRIDE,
                       count=item_layout.g3_count, id_base=item_layout.g3_base),
            "g5": dict(base=self.globals_offset(5), stride=self.G5_STRIDE,
                       count=item_layout.g5_count, id_base=item_layout.g5_base),
        }

        print("Arrays:    g1=%d g2=%d g3=%d g5=%d" % (
            item_layout.g1_count, item_layout.g2_count,
            item_layout.g3_count, item_layout.g5_count,
        ))
        print("Globals:   %d known entries, g11=%d" % (
            len(self.globals), self.globals[11]["value"]
        ))

    def build_short_names(self):
        base = self.globals_offset(9)
        g5 = self.arrays["g5"]
        count = g5["id_base"] + g5["count"]
        return {
            vid: bytes(self.fw[base + vid * 3:base + vid * 3 + 3]).decode("ascii")
            for vid in range(count)
        }

    def valid_appl_name_entry(self, off):
        if off + 8 > len(self.fw):
            return False
        ptr = self.u32(off)
        vid = self.u16(off + 4)
        pad = self.u16(off + 6)
        if pad != 0 or not (vid < 0x1000 or vid == 0x7FFF):
            return False
        return self.string_at_ptr(ptr, allow_empty=True) is not None

    def build_appl_nodes(self):
        # APPL has a large [name pointer, var_id] metadata table. This gives
        # long setting names such as ActiveTherapyProfile and TherapyLEDAlwaysOn.
        appl_end = self.APPL_OFF + self.APPL_SIZE
        best_named = 0
        best_count = 0
        best_start = None
        for start in range(self.APPL_OFF, appl_end - 8, 4):
            if not self.valid_appl_name_entry(start):
                continue
            if start > self.APPL_OFF and self.valid_appl_name_entry(start - 8):
                continue
            count = 0
            named = 0
            off = start
            while off + 8 <= appl_end and self.valid_appl_name_entry(off):
                name = self.string_at_ptr(self.u32(off), allow_empty=True)
                if name:
                    named += 1
                count += 1
                off += 8
            if count >= 100 and named >= 50 and (named, count) > (best_named, best_count):
                best_named = named
                best_count = count
                best_start = start
        if best_start is None:
            return {}

        out = {}
        for idx in range(best_count):
            off = best_start + idx * 8
            vid = self.u16(off + 4)
            if vid >= 0x1000:
                continue
            name = self.string_at_ptr(self.u32(off), allow_empty=True)
            if name:
                out[vid] = name
        return out

    def var_name(self, vid):
        return self.appl_nodes.get(vid, "") or self.short_names.get(vid, "")

    def descriptor(self, array, idx):
        spec = self.arrays[array]
        if idx < 0 or idx >= spec["count"]:
            raise IndexError("%s[%d] outside table" % (array, idx))
        off = spec["base"] + idx * spec["stride"]
        vid = spec["id_base"] + idx
        short_name = self.short_names.get(vid, "")
        long_name = self.appl_nodes.get(vid, "")
        row = {
            "array": array,
            "index": idx,
            "offset": off,
            "address": self.off_to_addr(off),
            "var_id": vid,
            "short_name": short_name,
            "long_name": long_name,
            "name": long_name or short_name,
            "flags": self.u16(off),
            "active": bool(self.u16(off) & 1),
        }
        if array == "g5":
            row.update({
                "default_option": self.u8(off + 8),
                "n_options": self.u8(off + 9),
                "reserved": self.u16(off + 10),
                "option_mask": self.u32(off + 12),
            })
        elif array == "g3":
            row.update({
                "default_mask": self.u32(off + 8),
                "editable_mask": self.u32(off + 12),
                "bit_count": self.u8(off + 16),
                "selection_order_offset": self.u16(off + 18),
            })
        return row

    def iter_descriptors(self, array):
        for idx in range(self.arrays[array]["count"]):
            yield self.descriptor(array, idx)

    def find_descriptors(self, identifier, arrays=("g1", "g2", "g3", "g5")):
        rows = []
        if isinstance(identifier, int):
            for array in arrays:
                spec = self.arrays[array]
                idx = identifier - spec["id_base"]
                if 0 <= idx < spec["count"]:
                    rows.append(self.descriptor(array, idx))
        else:
            wanted_short = identifier.upper().lstrip("_")
            for array in arrays:
                for row in self.iter_descriptors(array):
                    short_name = row["short_name"]
                    if ((short_name and short_name.upper().lstrip("_") == wanted_short) or
                            row["long_name"] == identifier):
                        rows.append(row)
        return rows

    def update_descriptor_flags(self, row, values):
        """Set selected DataItem flags while preserving all other bits."""
        flags = self.u16(row["offset"])
        updated = flags
        for name, enabled in values.items():
            flag = name.upper()
            if flag not in DATAITEM_FLAG_MASKS:
                raise ValueError("unknown DataItem flag %s" % name)
            mask = DATAITEM_FLAG_MASKS[flag]
            updated = updated | mask if enabled else updated & ~mask
        if updated != flags:
            self.write_u16(row["offset"], updated)
        return flags, updated

    def _descriptor_field_layout(self, row, fields):
        layout = self.DESCRIPTOR_FIELDS[row["array"]]
        unknown = set(fields) - set(layout)
        if unknown:
            raise ValueError(
                "unknown %s descriptor field(s): %s" %
                (row["array"], ", ".join(sorted(unknown)))
            )
        return [(field,) + layout[field] for field in fields]

    def write_descriptor_fields(self, row, fields):
        """Update named fields in an existing DataItem descriptor."""
        writers = {
            1: self.write_u8,
            2: self.write_u16,
            4: self.write_u32,
        }
        for field, field_off, width in self._descriptor_field_layout(row, fields):
            writers[width](row["offset"] + field_off, fields[field])

    def read_descriptor_fields(self, row, fields):
        """Read named fields from an existing DataItem descriptor."""
        readers = {
            1: self.u8,
            2: self.u16,
            4: self.u32,
        }
        return {
            field: readers[width](row["offset"] + field_off)
            for field, field_off, width in self._descriptor_field_layout(row, fields)
        }

    def enum_rpc_symbols(self, row, table):
        """Map raw g[5] values to their firmware RPC names."""
        if row["array"] != "g5":
            raise ValueError("enum RPC values require a g5 descriptor")

        table_off = self.ptr_to_off(table["rpc_enum_symbols"])
        symbols = {}
        for index in range(table["rpc_enum_symbol_count"]):
            off = table_off + index * 12
            enum_index = self.u32(off)
            raw_value = self.u32(off + 4)
            if enum_index == row["index"]:
                symbol = self.string_at_ptr(self.u32(off + 8))
                if symbol is not None:
                    symbols[raw_value] = symbol
        return symbols

    def enum_rpc_values(self, row, table):
        """Return enabled RPC symbols from a final g[5] descriptor."""
        symbols = self.enum_rpc_symbols(row, table)
        enabled = [
            option for option in range(row["n_options"])
            if option >= 32 or row["option_mask"] & (1 << option)
        ]
        missing = [option for option in enabled if option not in symbols]
        if missing:
            raise ValueError(
                "missing RPC enum symbols for %s option(s) %s" %
                (row["short_name"], ", ".join(map(str, missing)))
            )
        return [symbols[option] for option in enabled]

    def rpc_json_index(self):
        if self._rpc_json_index is None:
            rows = {}
            nodes = {}
            for off in range(self.APPL_OFF, len(self.fw) - 12, 4):
                if self.u32(off + 8) != 0x00007FFF:
                    continue
                name = self.string_at_ptr(self.u32(off))
                value = self.string_at_ptr(self.u32(off + 4))
                if not name or not value:
                    continue
                rows[off] = (name, value)
                if value.startswith("!") and value[1:].isdigit():
                    nodes[name] = int(value[1:])
            self._rpc_json_index = rows, nodes
        return self._rpc_json_index

    def find_rpc_feature_setting_names(self):
        rows, _ = self.rpc_json_index()
        feature_offsets = [
            off for off, (name, value) in rows.items()
            if (name.endswith("Feature") and
                value.startswith("!") and value[1:].isdigit())
        ]
        if not feature_offsets:
            return []

        # In the APPL JSON model, feature profile nodes are followed by their
        # backing settings. The next therapy profile node ends the feature area.
        names = []
        seen = set()
        off = max(feature_offsets) + 12
        while True:
            row = rows.get(off)
            if row is None:
                break
            name, value = row
            if value.startswith("!") and value[1:].isdigit():
                if name.endswith("Profile"):
                    break
            elif value not in seen:
                seen.add(value)
                names.append(value)
            off += 12
        return names

    def fix_crcs(self):
        print("Updating checksums")
        for name, off, size in self.blocks():
            if not as11_has_crc(name, self.bid):
                continue
            _, new_crc, _ = block_crc(self.fw[off:off + size])
            struct.pack_into(">H", self.fw, off + size - 2, new_crc)
            print("  block @0x%05X (%d bytes) -> CRC %04X" % (off, size, new_crc))

    def write_output(self, filename, overwrite=False):
        if not self._prepared:
            raise ValueError("firmware has not been prepared for patching")
        if self.input_path and paths_alias(self.input_path, filename):
            raise ValueError("input and output images must have different paths")
        if len(self.fw) != AS11_FULL_IMAGE_SIZE or as11_boot_id(self.fw) != self.bid:
            raise ValueError("patching changed the image size or bootloader identity")
        if not self.has_fgbl and self.fw[:self.CONF_OFF] != self._missing_fgbl:
            raise ValueError("patching changed the unavailable FGBL region")
        for name, off, size in self.blocks():
            result = self.verifier.check(name, self.fw[off:off + size])
            if result.crc and not result.crc[2]:
                raise ValueError(f"output {name} CRC mismatch: {result}")
            if error := as11_integrity_error(name, result):
                if name == "FGBL":
                    if not self.boot_signatures_disabled:
                        raise ValueError(f"refusing to write a modified signed FGBL: {error}")
                elif not self.boot_signatures_disabled:
                    print(f"warning: {name} {result}. FGBL {self.bid} will reject this image.", file=sys.stderr)
                continue
            if name in self._unverified_blocks:
                length, original = self._unverified_blocks[name]
                if hashlib.sha256(self.fw[off:off + length]).digest() != original:
                    print(f"warning: {name} changed without a new signature. "
                          "Bootloaders requiring signed images will reject it.", file=sys.stderr)
            for skf, valid in self.input_checks[name].signatures.items():
                if valid and not result.signatures.get(skf) and not self.boot_signatures_disabled:
                    print(f"warning: {name} signature invalid after patching. "
                          f"FGBL with SKF 0x{skf:08x} will reject this image.", file=sys.stderr)
        write_output(filename, memoryview(self.fw)[self.input_offset:], overwrite=overwrite)

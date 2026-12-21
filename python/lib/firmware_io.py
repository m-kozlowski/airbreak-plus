"""Shared firmware file I/O, block identifiers and CRC checks."""

import binascii
from contextlib import contextmanager
import os
from pathlib import Path
import tempfile


class ImageError(Exception):
    pass


def read_file(path):
    try:
        return Path(path).read_bytes()
    except OSError as exc:
        raise ImageError(f"cannot read {path}: {exc}") from exc


def read_ascii_id(data, offset, size=16, *, padding=b""):
    raw = data[offset:offset + size]
    if len(raw) != size:
        return None
    text = raw.split(b"\0", 1)[0].rstrip(padding)
    try:
        return text.decode("ascii")
    except UnicodeDecodeError:
        return None


def block_crc(block):
    if len(block) < 2:
        return None, None, False
    stored = int.from_bytes(block[-2:], "big")
    computed = binascii.crc_hqx(block[:-2], 0xFFFF)
    return stored, computed, stored == computed


@contextmanager
def open_output(path, overwrite=False):
    """Stream to a temporary file and publish it atomically on success."""
    path = Path(path)
    name = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.' + path.name + '.', delete=False) as handle:
            name = handle.name
            yield handle
            handle.flush()
            os.fsync(handle.fileno())
        if overwrite:
            os.replace(name, path)
        else:
            os.link(name, path)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)


def write_output(path, data, overwrite=False):
    """Publish a complete file atomically, without clobbering by default."""
    with open_output(path, overwrite=overwrite) as handle:
        handle.write(data)


def paths_alias(a, b):
    a, b = Path(a), Path(b)
    return a.resolve() == b.resolve() or (a.exists() and b.exists() and os.path.samefile(a, b))


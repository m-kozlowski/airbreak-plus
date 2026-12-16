#!/usr/bin/env python3

"""Inspect and assemble block-based Air10 and Air11 firmware images."""

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from lib.as11_firmware import (
    AS11_APCX_SIZE, AS11_BLOCK_NAMES, AS11_FULL_IMAGE_SIZE, AS11_IMAGE_SIZES,
    Air11Verifier, as11_integrity_error, as11_layout_for_image, as11_standalone_block,
)
from lib.as11_openfgbl import OpenFgblPolicy
from lib.firmware_io import ImageError, block_crc, read_ascii_id, read_file


AIR10_FULL_IMAGE_SIZE = 0x100000
AIR10_BID_OFFSET = 0x3F80

AIR10_LAYOUTS = {
    "SX577-0200": {
        "family": "SX567",
        "BLX": (0x00000, 0x04000),
        "CCX": (0x04000, 0x3C000),
        "CDX": (0x40000, 0xC0000),
    },
    "SX585-0200": {
        "family": "SX584",
        "BLX": (0x00000, 0x04000),
        "CCX": (0x04000, 0x1C000),
        "CDX": (0x20000, 0xE0000),
    },
}

AIR10_BLOCK_NAMES = ("BLX", "CCX", "CDX")


@dataclass
class BlockSource:
    data: bytes
    path: Path
    source_id: str | None
    standalone: bool
    flash_offset: int | None = None


def image_bid(data):
    return read_ascii_id(data, AIR10_BID_OFFSET)


def layout_for_image(data):
    if len(data) != AIR10_FULL_IMAGE_SIZE:
        raise ImageError(
            f"expected a {AIR10_FULL_IMAGE_SIZE}-byte Air10 full image, "
            f"got {len(data)} bytes")
    bid = image_bid(data)
    if bid not in AIR10_LAYOUTS:
        raise ImageError(f"unsupported bootloader ID {bid!r}")
    return bid, AIR10_LAYOUTS[bid]


def integrity_failure(path, message, *, warn_only):
    if not warn_only:
        raise ImageError(f"{path}: {message}")
    print(f"Warning: {path}: {message}", file=sys.stderr)


def check_air10_crc(name, block, path, *, warn_only):
    stored, computed, valid = block_crc(block)
    if not valid:
        message = f"{name} CRC mismatch: stored=0x{stored:04X}, computed=0x{computed:04X}"
        integrity_failure(path, message, warn_only=warn_only)


def cdx_sid(block):
    sid = read_ascii_id(block, 0)
    if sid and re.fullmatch(r"SX\d{3}-\d{4}(?:[!+][A-Za-z0-9]{3,5})?", sid):
        return sid
    return None


def stock_sid(sid):
    return sid[:10] if sid else None


def extract_from_full(data, layout, name):
    offset, size = layout[name]
    return data[offset:offset + size]


def load_block_source(path, name, target_bid, target_layout):
    path = Path(path)
    data = read_file(path)
    source_id = None
    standalone = len(data) != AIR10_FULL_IMAGE_SIZE

    if not standalone:
        source_bid, source_layout = layout_for_image(data)
        if source_bid != target_bid:
            raise ImageError(
                f"{path}: {source_bid} image cannot supply {name} for {target_bid}")
        source_id = cdx_sid(extract_from_full(data, source_layout, "CDX"))
        data = extract_from_full(data, source_layout, name)
    else:
        expected_size = target_layout[name][1]
        if len(data) != expected_size:
            raise ImageError(
                f"{path}: {name} must be {expected_size} bytes, got {len(data)}")

    if name == "BLX":
        bid = image_bid(data)
        if bid != target_bid:
            raise ImageError(f"{path}: BLX ID is {bid!r}, expected {target_bid}")
    elif name == "CDX":
        sid = cdx_sid(data)
        if not sid:
            raise ImageError(f"{path}: CDX software ID not found")
        if not stock_sid(sid).startswith(target_layout["family"] + "-"):
            raise ImageError(
                f"{path}: CDX {sid} does not match {target_bid} platform")
        source_id = sid

    return BlockSource(data, path, source_id, standalone)


def validate_source_versions(sources):
    selected_sid = sources["CDX"].source_id
    cdx_version = stock_sid(selected_sid)
    source = sources["CCX"]
    source_version = stock_sid(source.source_id)
    if source_version and source_version != cdx_version:
        raise ImageError(
            f"{source.path}: CCX came from {source_version}, "
            f"but the selected CDX is {cdx_version}")
    return selected_sid


def load_as11_block_source(path, data, name):
    if len(data) in AS11_IMAGE_SIZES:
        bid, layout = as11_layout_for_image(data)
        if name not in layout:
            raise ImageError(f"{path}: {name} unavailable")
        flash_offset = AS11_FULL_IMAGE_SIZE - len(data) + layout[name][0]
        return BlockSource(extract_from_full(data, layout, name), path, bid, False, flash_offset)

    block = as11_standalone_block(data)
    if block is None:
        raise ImageError(f"{path}: unrecognized Air11 {name} block ({len(data)} bytes)")
    actual, bid, layout = block
    if actual != name:
        raise ImageError(f"{path}: expected {name}, found {actual}")
    return BlockSource(data, path, bid, True, layout[name][0])


def compose_as11_image(paths, *, base_path=None, base_data=None, force=False):
    files = {}
    if base_path is not None:
        files[Path(base_path)] = base_data
        base_id, base_layout = as11_layout_for_image(base_data)
        if base_id is None and not paths["FGBL"]:
            raise ImageError("base image has no FGBL, supply --fgbl for a complete image")
    sources = {}
    for name in AS11_BLOCK_NAMES:
        path = Path(paths[name] or base_path)
        if path not in files:
            files[path] = read_file(path)
        sources[name] = load_as11_block_source(path, files[path], name)

    boot_id = sources["FGBL"].source_id
    verifier = Air11Verifier(boot_id, fgbl=sources["FGBL"].data)
    if base_path is not None and any(verifier.layout[name] != region for name, region in base_layout.items()):
        raise ImageError(f"{base_path}: flash layout differs from FGBL {boot_id}")

    image = bytearray(b"\xFF" * AS11_FULL_IMAGE_SIZE)
    for name, source in sources.items():
        offset, size = verifier.layout[name]
        if (source.flash_offset, len(source.data)) != (offset, size):
            raise ImageError(f"{source.path}: {name} layout differs from FGBL {boot_id}")
        result = verifier.check(name, source.data)
        if error := as11_integrity_error(name, result):
            integrity_failure(source.path, error, warn_only=force)
        image[offset:offset + size] = source.data
    return bytes(image), sources


def report_as11_output(output, sources):
    print(f"Wrote {output} ({AS11_FULL_IMAGE_SIZE} bytes)")
    print(f"  Boot: {sources['FGBL'].source_id}")
    for name in AS11_BLOCK_NAMES:
        print(f"  {name}: {sources[name].path}")


def write_output(path, data):
    path = Path(path)
    try:
        path.write_bytes(data)
    except OSError as exc:
        raise ImageError(f"cannot write {path}: {exc}") from exc


def print_openfgbl_policy(policy):
    if policy is None:
        return
    print(f"Policy: 0x{policy:02X}")
    for flag in OpenFgblPolicy:
        print(f"  {flag.name:<25} {int(flag in policy)}")


def info_as11(path, data):
    boot_id, layout = as11_layout_for_image(data)
    print(f"Image: {path}")
    print(f"Size:  {len(data)} bytes")
    print("Type:  Air11 APCX" if len(data) == AS11_APCX_SIZE else "Type:  Air11")
    print(f"Boot:  {boot_id or 'unavailable'}")
    verifier = Air11Verifier(boot_id, fgbl=data)
    print_openfgbl_policy(verifier.policy)
    valid_image = True
    for name, (offset, size) in layout.items():
        result = verifier.check(name, extract_from_full(data, layout, name))
        print(f"{name}:   offset=0x{offset:05X} size={size:7d} {result}")
        if as11_integrity_error(name, result):
            valid_image = False
    return 0 if valid_image else 1


def cmd_info(args):
    path = Path(args.image)
    data = read_file(path)

    if len(data) in AS11_IMAGE_SIZES:
        return info_as11(path, data)

    if len(data) == AIR10_FULL_IMAGE_SIZE:
        bid, layout = layout_for_image(data)
        sid = cdx_sid(extract_from_full(data, layout, "CDX"))
        print(f"Image: {path}")
        print(f"Size:  {len(data)} bytes")
        print(f"BID:   {bid}")
        print(f"SID:   {sid or 'unknown'}")
        valid_image = sid is not None
        for name in AIR10_BLOCK_NAMES:
            offset, size = layout[name]
            block = extract_from_full(data, layout, name)
            stored, computed, valid = block_crc(block)
            state = "ok" if valid else f"bad, computed 0x{computed:04X}"
            print(f"{name}:   offset=0x{offset:05X} size={size:7d} "
                  f"crc=0x{stored:04X} ({state})")
            valid_image = valid_image and valid
        return 0 if valid_image else 1

    block = as11_standalone_block(data)
    if block:
        name, boot_id, layout = block
        print(f"Image: {path}")
        print(f"Size:  {len(data)} bytes")
        print(f"Type:  Air11 {name}")
        if boot_id:
            print(f"Boot:  {boot_id}")
        verifier = Air11Verifier(boot_id, fgbl=data, layout=layout)
        print_openfgbl_policy(verifier.policy)
        result = verifier.check(name, data)
        print(result)
        return 1 if as11_integrity_error(name, result) else 0

    matches = []
    for bid, layout in AIR10_LAYOUTS.items():
        for name in AIR10_BLOCK_NAMES:
            if len(data) == layout[name][1]:
                if name != "BLX" or image_bid(data) == bid:
                    matches.append((bid, name))
    if not matches:
        raise ImageError(f"{path}: unrecognized image or block ({len(data)} bytes)")

    print(f"Image: {path}")
    print(f"Size:  {len(data)} bytes")
    for bid, name in matches:
        extra = ""
        if name == "BLX":
            extra = f" BID={image_bid(data)}"
        elif name == "CDX":
            extra = f" SID={cdx_sid(data) or 'unknown'}"
        print(f"Type:  {bid} {name}{extra}")
    stored, computed, valid = block_crc(data)
    state = "ok" if valid else f"bad, computed 0x{computed:04X}"
    print(f"CRC:   0x{stored:04X} ({state})")
    return 0 if valid else 1


def cmd_extract(args):
    data = read_file(args.image)
    as11_outputs = {"FGBL": args.fgbl, "CONF": args.conf, "APPL": args.appl}
    air10_outputs = {"BLX": args.blx, "CCX": args.ccx, "CDX": args.cdx}

    if len(data) in AS11_IMAGE_SIZES:
        if any(air10_outputs.values()):
            raise ImageError("Air11 image has no BLX, CCX, or CDX block")
        if not any(as11_outputs.values()):
            raise ImageError(
                "Air11 extract requires at least one of --fgbl, --conf, or --appl")
        boot_id, layout = as11_layout_for_image(data)
        if args.fgbl and boot_id is None:
            raise ImageError(f"{args.image}: FGBL unavailable")
        verifier = Air11Verifier(boot_id, fgbl=data)
        blocks = {}
        for name, path in as11_outputs.items():
            if not path:
                continue
            block = extract_from_full(data, layout, name)
            result = verifier.check(name, block)
            if result.signatures and not any(result.signatures.values()):
                integrity_failure(args.image, f"{name}: {result}", warn_only=True)
            elif error := as11_integrity_error(name, result):
                integrity_failure(args.image, error, warn_only=True)
            else:
                print(f"{name}: {result}")
            blocks[name] = block
        for name, block in blocks.items():
            path = as11_outputs[name]
            write_output(path, block)
            print(f"Wrote {name} from {boot_id or args.image}: {path} ({len(block)} bytes)")
        return 0

    if any(as11_outputs.values()):
        raise ImageError("Air10 image has no FGBL, CONF, or APPL block")
    bid, layout = layout_for_image(data)
    if not any(air10_outputs.values()):
        raise ImageError("extract requires at least one of --blx, --ccx, or --cdx")
    for name in AIR10_BLOCK_NAMES:
        path = air10_outputs[name]
        if not path:
            continue
        block = extract_from_full(data, layout, name)
        check_air10_crc(name, block, args.image, warn_only=True)
        write_output(path, block)
        print(f"Wrote {name} from {bid}: {path} ({len(block)} bytes)")
    return 0


def compose_image(bid, layout, paths, *, force=False):
    sources = {
        name: load_block_source(paths[name], name, bid, layout)
        for name in AIR10_BLOCK_NAMES
    }
    sid = validate_source_versions(sources)
    image = bytearray(b"\xFF" * AIR10_FULL_IMAGE_SIZE)
    for name, source in sources.items():
        check_air10_crc(name, source.data, source.path, warn_only=force)
        offset, size = layout[name]
        image[offset:offset + size] = source.data
    return bytes(image), sources, sid


def report_output(output, bid, sid, sources):
    print(f"Wrote {output} ({AIR10_FULL_IMAGE_SIZE} bytes)")
    print(f"  BID: {bid}")
    print(f"  SID: {sid}")
    for name in AIR10_BLOCK_NAMES:
        print(f"  {name}: {sources[name].path}")
    if sources["CCX"].standalone:
        print("  Note: standalone CCX has no source SID; version compatibility "
              "could not be checked")


def cmd_compose(args):
    as11_paths = {"FGBL": args.fgbl, "CONF": args.conf, "APPL": args.appl}
    air10_paths = {"BLX": args.blx, "CCX": args.ccx, "CDX": args.cdx}
    if any(as11_paths.values()):
        if any(air10_paths.values()):
            raise ImageError("compose cannot mix Air10 and Air11 block options")
        missing = ["--" + name.lower() for name, path in as11_paths.items()
                   if not path]
        if missing:
            raise ImageError(f"Air11 compose requires {', '.join(missing)}")

        image, sources = compose_as11_image(as11_paths, force=args.force)
        write_output(args.output, image)
        report_as11_output(args.output, sources)
        return 0

    missing = ["--" + name.lower() for name, path in air10_paths.items()
               if not path]
    if missing:
        raise ImageError(f"Air10 compose requires {', '.join(missing)}")
    blx_data = read_file(args.blx)
    if len(blx_data) == AIR10_FULL_IMAGE_SIZE:
        bid, layout = layout_for_image(blx_data)
    else:
        bid = image_bid(blx_data)
        layout = AIR10_LAYOUTS.get(bid)
        if not layout:
            raise ImageError(f"{args.blx}: unsupported BLX ID {bid!r}")
    image, sources, sid = compose_image(bid, layout, air10_paths, force=args.force)
    write_output(args.output, image)
    report_output(args.output, bid, sid, sources)
    return 0


def cmd_replace(args):
    base_data = read_file(args.image)
    as11_replacements = {
        "FGBL": args.fgbl, "CONF": args.conf, "APPL": args.appl,
    }
    air10_replacements = {
        "BLX": args.blx, "CCX": args.ccx, "CDX": args.cdx,
    }

    if len(base_data) == AS11_FULL_IMAGE_SIZE:
        if any(air10_replacements.values()):
            raise ImageError("Air11 image has no BLX, CCX, or CDX block")
        if not any(as11_replacements.values()):
            raise ImageError(
                "Air11 replace requires at least one of --fgbl, --conf, or --appl")
        image, sources = compose_as11_image(as11_replacements, base_path=args.image, base_data=base_data, force=args.force)
        write_output(args.output, image)
        report_as11_output(args.output, sources)
        return 0

    if any(as11_replacements.values()):
        raise ImageError("Air10 image has no FGBL, CONF, or APPL block")
    bid, layout = layout_for_image(base_data)
    paths = {name: args.image for name in AIR10_BLOCK_NAMES}
    if not any(air10_replacements.values()):
        raise ImageError("replace requires at least one of --blx, --ccx, or --cdx")
    for name, path in air10_replacements.items():
        if path:
            paths[name] = path
    image, sources, sid = compose_image(bid, layout, paths, force=args.force)
    write_output(args.output, image)
    report_output(args.output, bid, sid, sources)
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        description="Inspect, extract, replace, and compose ResMed firmware blocks")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("info", help="show image layout, IDs, and block integrity")
    p.add_argument("image")
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("extract", help="extract blocks from a full image or raw Air11 APCX")
    p.add_argument("image")
    p.add_argument("--blx", metavar="PATH", help="write BLX to PATH")
    p.add_argument("--ccx", metavar="PATH", help="write CCX to PATH")
    p.add_argument("--cdx", metavar="PATH", help="write CDX to PATH")
    p.add_argument("--fgbl", metavar="PATH", help="write FGBL to PATH")
    p.add_argument("--conf", metavar="PATH", help="write CONF to PATH")
    p.add_argument("--appl", metavar="PATH", help="write APPL to PATH")
    p.set_defaults(func=cmd_extract)

    compose = sub.add_parser("compose", help="compose a full image from three block sources")
    compose.set_defaults(func=cmd_compose)
    replace = sub.add_parser("replace", help="replace selected blocks in a full image")
    replace.add_argument("image", help="base full image")
    replace.set_defaults(func=cmd_replace)

    for p in (compose, replace):
        p.add_argument("output")
        p.add_argument("--blx", help="BLX block or full image supplying BLX")
        p.add_argument("--ccx", help="CCX block or full image supplying CCX")
        p.add_argument("--cdx", help="CDX block or full image supplying CDX")
        p.add_argument("--fgbl", help="FGBL block or full image supplying FGBL")
        p.add_argument("--conf", help="CONF block, full image or APCX supplying CONF")
        p.add_argument("--appl", help="APPL block, full image or APCX supplying APPL")
        p.add_argument("--force", action="store_true", help="treat CRC and signature failures as warnings")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except ImageError as exc:
        print(f"[!] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

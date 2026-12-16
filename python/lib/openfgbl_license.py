"""Confirm the OpenFGBL license before building it from Airbreak."""

import hashlib
import os
from pathlib import Path
import subprocess
import sys

from .firmware_io import write_output


ACCEPTED = Path(__file__).absolute().parents[2] / ".openfgbl-license-accepted"


def license_link(path, pin):
    if pin:
        diff = subprocess.run(["git", "diff", "--quiet", pin, "--", path.name], cwd=path.parent)
        if diff.returncode == 0:
            return f"https://github.com/m-kozlowski/openFGBL/blob/{pin}/LICENSE"
    return str(path.resolve())


def check_license(source, pin):
    path = Path(source) / "LICENSE"
    data = path.read_bytes()
    if not data.strip():
        raise SystemExit(f"Empty OpenFGBL license: {path}")
    digest = hashlib.sha256(data).hexdigest()
    supplied = os.environ.get("OPENFGBL_ACCEPT_LICENSE")
    if supplied is not None:
        if supplied.lower() != digest:
            raise SystemExit(f"OPENFGBL_ACCEPT_LICENSE does not match {path} (SHA-256 {digest})")
        return
    if ACCEPTED.is_file() and ACCEPTED.read_bytes().strip() == digest.encode("ascii"):
        return

    text = data.decode("utf-8")
    print(text.splitlines()[0].replace(", Version ", " "))
    print("OpenFGBL is free to use, modify and distribute.")
    print("Notice requirements apply to distribution, firmware sales and paid installation.")
    print(f"\nFull license: {license_link(path, pin)}\n", flush=True)
    if not sys.stdin.isatty():
        raise SystemExit("OpenFGBL license acceptance required. To accept for this build, pass\n"
                         f"OPENFGBL_ACCEPT_LICENSE={digest}")

    while True:
        answer = input("Do you accept the OpenFGBL License? [y/N/v] (v to view) ").strip().lower()
        if answer in ("y", "yes"):
            write_output(ACCEPTED, (digest + "\n").encode("ascii"), overwrite=True)
            return
        if answer in ("", "n", "no"):
            raise SystemExit("OpenFGBL license declined. Build cancelled.")
        if answer == "v":
            print(text)


if __name__ == "__main__":
    try:
        check_license(*sys.argv[1:])
    except (EOFError, KeyboardInterrupt):
        raise SystemExit("\nOpenFGBL build cancelled.") from None
    except (OSError, UnicodeError) as exc:
        raise SystemExit(str(exc)) from exc

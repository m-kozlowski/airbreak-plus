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


def check_license(source, pin=None, *, confirm=None):
    """Ask once per license, using the caller's dialog or the terminal."""
    path = Path(source) / "LICENSE"
    data = path.read_bytes()
    if not data.strip():
        raise ValueError(f"Empty OpenFGBL license: {path}")
    digest = hashlib.sha256(data).hexdigest()
    supplied = os.environ.get("OPENFGBL_ACCEPT_LICENSE")
    if supplied is not None:
        if supplied.lower() != digest:
            raise ValueError(f"OPENFGBL_ACCEPT_LICENSE does not match {path} (SHA-256 {digest})")
        return True
    if ACCEPTED.is_file() and ACCEPTED.read_bytes().strip() == digest.encode("ascii"):
        return True

    text = data.decode("utf-8").replace("\r\n", "\n")
    title = text.splitlines()[0].replace(", Version ", " ")
    summary = ("OpenFGBL is free to use, modify and distribute.\n"
               "Notice requirements apply to distribution, firmware sales and paid installation.")
    if confirm is None:
        print(title)
        print(summary)
        print(f"\nFull license: {license_link(path, pin)}\n", flush=True)
        if not sys.stdin.isatty():
            raise SystemExit("OpenFGBL license acceptance required. To accept for this build, pass\n"
                             f"OPENFGBL_ACCEPT_LICENSE={digest}")
        accepted = confirm_terminal(text)
    else:
        accepted = confirm(title, summary, text)
    if not accepted:
        return False
    write_output(ACCEPTED, (digest + "\n").encode("ascii"), overwrite=True)
    return True


def confirm_terminal(text):
    while True:
        answer = input("Do you accept the OpenFGBL License? [y/N/v] (v to view) ").strip().lower()
        if answer in ("y", "yes"):
            return True
        if answer in ("", "n", "no"):
            return False
        if answer == "v":
            print(text)


if __name__ == "__main__":
    try:
        if not check_license(*sys.argv[1:]):
            raise SystemExit("OpenFGBL license declined. Build cancelled.")
    except (EOFError, KeyboardInterrupt):
        raise SystemExit("\nOpenFGBL build cancelled.") from None
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc

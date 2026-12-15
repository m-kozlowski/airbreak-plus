"""Check out the pinned service core or stage a release selected by the maintainer."""

import os
from pathlib import Path
import re
import subprocess
import sys


def git(*args, cwd=None):
    return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()


def release_tag(core):
    tag = os.environ.get("VERSION")
    if tag:
        ref = f"refs/tags/{tag}"
        if subprocess.run(["git", "check-ref-format", ref]).returncode:
            raise SystemExit(f"Invalid tag: {tag}")
        if not git("tag", "--list", "--", tag, cwd=core):
            git("fetch", "--no-tags", "origin", f"{ref}:{ref}", cwd=core)
        return tag

    git("fetch", "--no-tags", "origin", "refs/tags/v*:refs/tags/v*", cwd=core)
    tags = git("tag", "--sort=-v:refname", cwd=core).splitlines()
    for tag in tags:
        if re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(-[0-9]+)?", tag):
            return tag
    raise SystemExit("No fgbl-service-core release tags found")


def main(action, path, pin):
    if action not in ("checkout", "update"):
        raise SystemExit(f"Unknown service core action: {action}")
    core = Path(path)
    if not pin:
        raise SystemExit(f"Cannot resolve {core}. Set FGBL_SERVICE_CORE for a local checkout")
    initialized = (core / ".git").exists()
    if initialized and git("status", "--porcelain", "-unormal", cwd=core):
        raise SystemExit(f"{core} has local changes")

    if action == "checkout" or not initialized:
        git("submodule", "update", "--init", "--checkout", "--", path)
        if not (core / ".git").exists() or git("rev-parse", "HEAD", cwd=core) != pin:
            raise SystemExit(f"Expected {core} at {pin}")
    if action == "checkout":
        return

    tag = release_tag(core)
    git("switch", "--detach", f"refs/tags/{tag}", cwd=core)
    git("add", "--", path)
    print(f"fgbl-service-core {tag} ({git('rev-parse', '--short', 'HEAD', cwd=core)})")


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.returncode)

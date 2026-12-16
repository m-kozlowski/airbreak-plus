"""Check out a pinned submodule or stage a release selected by the maintainer."""

import os
from pathlib import Path
import re
import subprocess
import sys


def git(*args, cwd=None):
    return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()


def release_tag(module):
    tag = os.environ.get("VERSION")
    if tag:
        ref = f"refs/tags/{tag}"
        if subprocess.run(["git", "check-ref-format", ref]).returncode:
            raise SystemExit(f"Invalid tag: {tag}")
        if not git("tag", "--list", "--", tag, cwd=module):
            git("fetch", "--no-tags", "origin", f"{ref}:{ref}", cwd=module)
        return tag

    git("fetch", "--no-tags", "origin", "refs/tags/v*:refs/tags/v*", cwd=module)
    tags = git("tag", "--sort=-v:refname", cwd=module).splitlines()
    for tag in tags:
        if re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(-[0-9]+)?", tag):
            return tag
    raise SystemExit(f"No {module.name} release tags found")


def main(action, path, pin, override):
    if action not in ("checkout", "update"):
        raise SystemExit(f"Unknown submodule action: {action}")
    module = Path(path)
    if not pin:
        raise SystemExit(f"Cannot resolve {module}. Set {override} for a local checkout")
    initialized = (module / ".git").exists()
    if initialized and git("status", "--porcelain", "-unormal", cwd=module):
        raise SystemExit(f"{module} has local changes")

    if action == "checkout" or not initialized:
        git("submodule", "update", "--init", "--checkout", "--", path)
        if not (module / ".git").exists() or git("rev-parse", "HEAD", cwd=module) != pin:
            raise SystemExit(f"Expected {module} at {pin}")
    if action == "checkout":
        return

    tag = release_tag(module)
    git("switch", "--detach", f"refs/tags/{tag}", cwd=module)
    git("add", "--", path)
    print(f"{module.name} {tag} ({git('rev-parse', '--short', 'HEAD', cwd=module)})")


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.returncode)

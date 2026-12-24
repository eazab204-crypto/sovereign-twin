#!/usr/bin/env python3
"""Fetch the Blender this project was built against, and print its path.

Blender is 1.3 GB unpacked, so it does not live in the repository. This script makes the
download repeatable instead of remembered: it names the version, the URL and the checksum,
verifies what it downloaded, and does nothing at all when the binary is already there.

    python3 scripts/fetch_blender.py                 # fetch into the scratch directory
    python3 scripts/fetch_blender.py --dest /opt     # or wherever you keep tools
    python3 scripts/fetch_blender.py --print-path    # just say where it is

Exit codes: 0 = a usable Blender is at the printed path, 1 = the download or the checksum
failed, 2 = a Blender is already there and needs nothing.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

#: The version this project was built and tested against. Not a guess: every Blender
#: result quoted in the Phase 4 report came from this build.
VERSION = "4.2.9"
URL = ("https://download.blender.org/release/Blender4.2/"
       "blender-4.2.9-linux-x64.tar.xz")
SHA256 = "dfbc127a7d28f9c2175b23bf9d6701b2855f31eedfb391f9a6e60adb24572846"
ARCHIVE_ROOT = "blender-4.2.9-linux-x64"

#: Where the binary ends up: scratch by default, because 1.3 GB does not belong in a repo
#: or on a small volume.
DEFAULT_DEST = Path(tempfile.gettempdir()) / "sovereign-twin-tools"


def binary_in(directory: Path) -> Path:
    return directory / ARCHIVE_ROOT / "blender"


def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", default=str(DEFAULT_DEST))
    parser.add_argument("--print-path", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    dest = Path(args.dest)
    binary = binary_in(dest)
    if binary.is_file() and not args.force:
        print(binary)
        return 2
    if args.print_path:
        print(f"not installed: {binary}")
        return 1
    dest.mkdir(parents=True, exist_ok=True)
    archive = dest / Path(URL).name
    if not archive.is_file():
        print(f"downloading {URL}", file=sys.stderr)
        completed = subprocess.run(["curl", "-sSL", "--max-time", "1800", "-o", str(archive), URL])
        if completed.returncode != 0:
            print(f"download failed with {completed.returncode}", file=sys.stderr)
            return 1
    found = digest(archive)
    if found != SHA256:
        print(f"checksum mismatch: {found} != {SHA256}", file=sys.stderr)
        return 1
    with tarfile.open(archive, "r:xz") as tar:
        tar.extractall(dest)  # noqa: S202 - a fixed, checksummed archive from blender.org
    if not binary.is_file():
        print(f"the archive did not produce {binary}", file=sys.stderr)
        return 1
    os.chmod(binary, 0o755)
    print(binary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

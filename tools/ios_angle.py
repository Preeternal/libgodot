#!/usr/bin/env python3
"""Fetch explicitly or validate and stage the pinned Simulator-only ANGLE archives."""

import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import urllib.request
import zipfile

from mobile_profile import ANGLE_SHA256, ANGLE_VERSION

NAME = "godot-angle-static-arm64-ios-sim-release.zip"
ARCHIVE = Path(__file__).resolve().parents[1] / "build" / "angle" / ANGLE_VERSION / NAME
URL = f"https://github.com/godotengine/godot-angle-static/releases/download/{ANGLE_VERSION}/{NAME}"
LIBRARIES = {f"lib{name}.ios.arm64.simulator.a" for name in ("ANGLE", "EGL", "GLES")}


def verify(data):
    if hashlib.sha256(data).hexdigest() != ANGLE_SHA256:
        raise ValueError(f"SHA-256 mismatch for {ANGLE_VERSION}/{NAME}")


def stage(archive, directory):
    if not archive.is_file():
        raise ValueError(f"Missing {archive}. Run python3 tools/ios_angle.py --download")
    verify(archive.read_bytes())
    with zipfile.ZipFile(archive) as package:
        if sorted(package.namelist()) != sorted(LIBRARIES):
            raise ValueError("Expected only libANGLE, libEGL and libGLES for arm64 iOS Simulator")
        for name in sorted(LIBRARIES):
            library = directory / name
            library.write_bytes(package.read(name))
            arch = subprocess.check_output(["lipo", "-archs", library], text=True).strip()
            metadata = subprocess.check_output(["otool", "-l", library], text=True)
            platforms = re.findall(r"^\s*platform\s+(\S+)", metadata, re.MULTILINE)
            if arch != "arm64" or not platforms or set(platforms) - {"7", "IOSSIMULATOR"}:
                raise ValueError(f"Expected arm64 iOS Simulator objects in {name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--download", action="store_true")
    action.add_argument("--stage", type=Path)
    args = parser.parse_args()
    try:
        if args.download:
            with urllib.request.urlopen(URL, timeout=60) as response:
                data = response.read()
            verify(data)
            ARCHIVE.parent.mkdir(parents=True, exist_ok=True)
            ARCHIVE.write_bytes(data)
            print(f"Verified {ARCHIVE} SHA-256 {ANGLE_SHA256}")
        else:
            stage(ARCHIVE, args.stage)
    except (ValueError, OSError, subprocess.CalledProcessError, zipfile.BadZipFile) as error:
        parser.exit(1, f"Simulator ANGLE: {error}\n")

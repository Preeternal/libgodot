"""Resolve one SDK tag for the engine, Maven, manifests and GitHub release."""

import argparse
import json
import os
import re
from pathlib import Path

from mobile_profile import maven_version
from release_matrix import actions_matrix

ROOT = Path(__file__).resolve().parents[1]
# Push builds and local development have no release form.
FIRST_RC = "4.8.0.preeternal.1-rc.1"
DEFAULT_TAG = FIRST_RC
TAG = re.compile(r"4\.8\.0\.preeternal\.[1-9][0-9]*(?:-rc\.[1-9][0-9]*)?")


def base_version():
    tag = os.environ.get("GODOT_PUBLISH_VERSION", DEFAULT_TAG)
    maven_version(tag)  # Validate the unsuffixed local base.
    return tag


def check_version(header, tag):
    actual = ".".join(str(header["version_" + part]) for part in ("major", "minor", "patch", "status"))
    if actual != tag:
        raise ValueError(f"Engine API version {actual} differs from SDK tag {tag}")


def notes_path(tag):
    if not TAG.fullmatch(tag):
        raise ValueError("Expected 4.8.0.preeternal.N or 4.8.0.preeternal.N-rc.M")
    path = ROOT / "releases" / f"{tag}.md"
    if not path.is_file() or path.is_symlink() or not path.read_text(encoding="utf-8").strip():
        raise ValueError(f"Missing or empty release notes: {path}")
    return path


def dispatch_tag(mode, tag, audio):
    if mode not in ("build", "draft", "publish"):
        raise ValueError("Unknown release mode")
    if mode == "build":
        tag = tag or DEFAULT_TAG
        if not TAG.fullmatch(tag):
            raise ValueError("Invalid 4.8 SDK tag")
    else:
        notes_path(tag)
        if audio != "both":
            raise ValueError("A GitHub release requires both audio variants")
    if audio == "both" and any(
        os.environ.get(key, value) != value
        for key, value in (
            ("LIBGODOT_ANDROID_GRAPHICS", "standard"),
            ("LIBGODOT_IOS_GRAPHICS", "standard"),
            ("LIBGODOT_IOS_SIMULATOR", "angle"),
            ("LIBGODOT_OPTIMIZE", "speed_trace"),
        )
    ):
        raise ValueError(
            "The full release matrix requires the form defaults (including Simulator ANGLE). "
            "Select one audio mode for a custom experiment."
        )
    return tag


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ci", action="store_true")
    parser.add_argument("--check-api", type=Path)
    args = parser.parse_args()
    if args.ci:
        tag = dispatch_tag(os.environ["RELEASE_MODE"], os.environ["RELEASE_TAG"], os.environ["AUDIO_SELECTION"])
        with open(os.environ["GITHUB_OUTPUT"], "a") as output, open(os.environ["GITHUB_ENV"], "a") as env:
            for key, value in (("GODOT_PUBLISH_VERSION", tag), ("GODOT_VERSION_STATUS", tag.split(".", 3)[3])):
                print(f"{key}={value}", file=output)
                print(f"{key}={value}", file=env)
            matrix = actions_matrix(os.environ["AUDIO_SELECTION"])
            print("matrix=" + json.dumps(matrix, separators=(",", ":")), file=output)
    elif args.check_api:
        check_version(json.loads(args.check_api.read_text())["header"], base_version())
    else:
        print(base_version())


if __name__ == "__main__":
    main()

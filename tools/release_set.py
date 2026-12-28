#!/usr/bin/env python3
"""Index the two local mobile builds with one shared pair of C++ SDKs."""

import argparse
import json
import os
from pathlib import Path

from artifact_manifest import digest, verify
import mobile_profile
from release_version import base_version, check_version


def release_index(root, base):
    index = {"schema": "libgodot-mobile-release/v1", "tag": base, "variants": {}, "archives": {}}
    for variant in ("no-record", "with-recording"):
        os.environ["LIBGODOT_AUDIO_VARIANT"] = variant
        version = mobile_profile.maven_version(base)
        os.environ["GODOT_PUBLISH_VERSION"] = version
        directory = root / variant
        manifest = verify(directory, "android-ios-local")
        check_version(manifest["version"], base)
        for key in ("revisions", "contract_sha256", "build_scripts_sha256", "version"):
            if index.setdefault(key, manifest[key]) != manifest[key]:
                raise ValueError(f"Release inputs disagree on {key}")
        index["variants"][variant] = {
            "manifest_sha256": digest(directory / "artifacts-manifest.json"),
            "maven_version": version, "mobile_profiles": manifest["mobile_profiles"],
        }
        android = "libgodot-android" + mobile_profile.suffix("android")
        names = [android + ".zip", android + "-native-symbols.zip",
                 "libgodot" + mobile_profile.suffix("ios") + ".xcframework.zip"]
        if variant == "no-record":
            names.extend(["godot-cpp-android.zip", "libgodot-cpp.xcframework.zip"])
        if sorted(names) != sorted(name for name in manifest["files"] if name.endswith(".zip")):
            raise ValueError(f"Unexpected set of archives for {variant}")
        for name in names:
            index["archives"][name] = {"path": f"{variant}/{name}", **manifest["files"][name]}
    return index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    index = release_index(args.root, base_version())
    path = args.root / "release.json"
    if args.verify:
        if json.loads(path.read_text()) != index:
            raise ValueError("Release index differs from verified artifacts")
    else:
        with path.open("x") as stream:
            json.dump(index, stream, indent=2)
            stream.write("\n")
    print(f"Verified mobile release set: {path}")


if __name__ == "__main__":
    main()

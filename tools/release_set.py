"""Index the two mobile builds with one shared pair of C++ SDKs."""

import argparse
import json
import os
from pathlib import Path

import mobile_profile
from artifact_manifest import digest, verify
from release_version import base_version, check_version

ABIS = {"arm64": "arm64-v8a", "arm32": "armeabi-v7a"}
VARIANTS = ("no-record", "with-recording")
BINDINGS = {"android": "godot-cpp-android.zip", "ios": "libgodot-cpp.xcframework.zip"}


def new_index(base):
    return {"schema": "libgodot-mobile-release/v1", "tag": base, "variants": {}, "archives": {}}


def release_variant(android, ios, base):
    """Use verified package manifests for both local and split Actions inputs."""
    version = mobile_profile.maven_version(base)
    if android["maven_version"] != version:
        raise ValueError("Unexpected Maven coordinate")
    android_profile = android["mobile_profiles"]["android"]
    ios_profile = ios["mobile_profiles"]["ios"]
    evidence = android["android_renderer_evidence"]
    if set(evidence) != set(ABIS.values()) or any(
        row["drivers"] != android_profile["drivers"] for row in evidence.values()
    ):
        raise ValueError("Android driver evidence must match the profile on both ABIs")
    slices = ios["renderer_evidence"]["slices"]
    expected = {"ios-arm64": ios_profile["drivers"], "ios-arm64-simulator": ios_profile["simulator_drivers"]}
    if (
        len(slices) != 2
        or any(row["architecture"] != "arm64" or row["minimum_os"] != "15.0" for row in slices)
        or {row["identifier"]: row["available_drivers"] for row in slices} != expected
    ):
        raise ValueError("iOS driver evidence must match the device and Simulator profiles")

    prefix = "libgodot-android" + mobile_profile.suffix("android")
    return {
        "maven_version": version,
        "mobile_profiles": {
            "android": {
                **android_profile,
                "archive": prefix + ".zip",
                "bindings": BINDINGS["android"],
                "symbols": prefix + "-native-symbols.zip",
                "abis": list(ABIS.values()),
                "ndk": android["tools"]["ndk"],
            },
            "ios": {
                **ios_profile,
                "archive": "libgodot" + mobile_profile.suffix("ios") + ".xcframework.zip",
                "bindings": BINDINGS["ios"],
                "xcframework": "libgodot.xcframework",
                "slices": list(expected),
                "ios_sdk": ios["tools"]["ios_sdk"],
                "simulator_sdk": ios["tools"]["simulator_sdk"],
                "minimum_os": "15.0",
            },
        },
    }


def add_archives(index, variant, files):
    profiles = index["variants"][variant]["mobile_profiles"]
    names = [profiles["android"]["archive"], profiles["android"]["symbols"], profiles["ios"]["archive"]]
    if variant == "no-record":
        names.extend(BINDINGS.values())
    for name in names:
        if name not in files or name in index["archives"]:
            raise ValueError(f"Missing or duplicate SDK archive: {name}")
        index["archives"][name] = {"path": f"{variant}/{name}", **files[name]}
    return set(names)


def release_index(root, base):
    index = new_index(base)
    for variant in VARIANTS:
        os.environ["LIBGODOT_AUDIO_VARIANT"] = variant
        os.environ["GODOT_PUBLISH_VERSION"] = mobile_profile.maven_version(base)
        directory = root / variant
        manifest = verify(directory, "android-ios-local")
        check_version(manifest["version"], base)
        for key in ("revisions", "contract_sha256", "build_scripts_sha256", "version"):
            if index.setdefault(key, manifest[key]) != manifest[key]:
                raise ValueError(f"Release inputs disagree on {key}")
        index["variants"][variant] = {
            "manifest_sha256": digest(directory / "artifacts-manifest.json"),
            **release_variant(manifest, manifest, base),
        }
        names = add_archives(index, variant, manifest["files"])
        if names != {name for name in manifest["files"] if name.endswith(".zip")}:
            raise ValueError(f"Unexpected set of archives for {variant}")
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

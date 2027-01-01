"""Index the complete mobile release and verify each platform package."""

import argparse
import hashlib
import json
import os
import zipfile
from pathlib import Path

import mobile_profile
from artifact_manifest import digest, verify
from release_matrix import AUDIO, RELEASE
from release_version import base_version, check_version

ABIS = {"arm64": "arm64-v8a", "arm32": "armeabi-v7a"}
SLICES = ("ios-arm64", "ios-arm64-simulator")
BINDINGS = {"android": "godot-cpp-android.zip", "ios": "libgodot-cpp.xcframework.zip"}
SDK_KEYS = {"android": ("ndk",), "ios": ("ios_sdk", "simulator_sdk")}
CI_PREFIX = {"android": "libgodot-android", "ios": "libgodot-ios-xcframeworks"}
CI_STAGE = {"android": "android-package", "ios": "ios-packages"}
SCHEMA = "libgodot-mobile-release/v1"


def layout(base):
    """Derive the exact consumer contract independently of the incoming files."""
    variants = {}
    archives = {}
    for build in RELEASE:
        platform = build.platform
        with build.select(base):
            profile = mobile_profile.profile(platform)
            suffix = mobile_profile.suffix(platform)
            key = build.audio if build.standard else profile["id"]
            row = variants.setdefault(key, {"mobile_profiles": {}})
            if platform in row["mobile_profiles"]:
                raise ValueError(f"Duplicate release profile: {key}/{platform}")
            row["mobile_profiles"][platform] = profile
            profile["bindings"] = BINDINGS[platform]
            if platform == "android":
                row["maven_version"] = os.environ["GODOT_PUBLISH_VERSION"]
                prefix = "libgodot-android" + suffix
                profile.update(
                    archive=prefix + ".zip", symbols=prefix + "-native-symbols.zip", abis=list(ABIS.values())
                )
            else:
                profile.update(
                    archive=f"libgodot{suffix}.xcframework.zip",
                    xcframework="libgodot.xcframework",
                    slices=list(SLICES),
                    minimum_os="15.0",
                )
            names = [profile["archive"]]
            if platform == "android":
                names.append(profile["symbols"])
            if build.shared_bindings:
                names.append(profile["bindings"])
            for name in names:
                if name in archives:
                    raise ValueError(f"Duplicate SDK archive: {name}")
                archives[name] = {"path": f"{build.audio}/{name}"}
    return {"schema": SCHEMA, "tag": base, "variants": variants, "archives": archives}


def check_evidence(platform, manifest, profile):
    if platform == "android":
        evidence = manifest["android_renderer_evidence"]
        if set(evidence) != set(ABIS.values()) or any(
            row["drivers"] != profile["drivers"] for row in evidence.values()
        ):
            raise ValueError("Android driver evidence must match the profile on both ABIs")
    else:
        slices = manifest["renderer_evidence"]["slices"]
        expected = dict(zip(SLICES, (profile["drivers"], profile["simulator_drivers"])))
        if (
            len(slices) != 2
            or any(row["architecture"] != "arm64" or row["minimum_os"] != "15.0" for row in slices)
            or {row["identifier"]: row["available_drivers"] for row in slices} != expected
        ):
            raise ValueError("iOS driver evidence must match the device and Simulator profiles")


def binding_headers(path, platform, contract):
    """Check the interface and both library slices before sharing one SDK."""
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if len(set(names)) != len(names):
            raise ValueError(f"Duplicate binding entry in {path}")
        headers = {n: hashlib.sha256(archive.read(n)).hexdigest() for n in names if n.endswith((".h", ".hpp"))}
        android = platform == "android"
        targets = ABIS.values() if android else ("ios-arm64", "ios-arm64_x86_64-simulator")
        for target in targets:
            root = f"godot-cpp-android/{target}" if android else f"libgodot-cpp.xcframework/{target}"
            include = root + ("/include" if android else "/Headers")
            library = root + "/libgodot-cpp.a"
            if library not in names or not archive.getinfo(library).file_size:
                raise ValueError(f"Missing C++ SDK library: {library}")
            if headers.get(include + "/gdextension_interface.h") != contract["gdextension_interface.h"]:
                raise ValueError(f"Shared binding headers differ from API: {root}")
            if android:
                abi = json.loads(archive.read(root + "/abi-layout.json"))
                with archive.open(library) as stream:
                    library_sha = hashlib.file_digest(stream, "sha256").hexdigest()
                if (
                    abi["abi"] != target
                    or abi["api_sha256"] != contract["godotcpp_extension_api.json"]
                    or abi["library_sha256"] != library_sha
                ):
                    raise ValueError(f"Binding ABI or API mismatch: {target}")
        return headers


def add_build_metadata(index, profile, platform, manifest, sdks):
    """Reconcile source, API and toolchain identities across all package manifests."""
    check_version(manifest["version"], index["tag"])
    for field in ("revisions", "version", "contract_sha256", "build_scripts_sha256"):
        if index.setdefault(field, manifest[field]) != manifest[field]:
            raise ValueError(f"Release inputs disagree on {field} in {profile['id']}")
    for field in SDK_KEYS[platform]:
        value = manifest["tools"][field]
        if not value or sdks.setdefault(field, value) != value:
            raise ValueError(f"Inconsistent {field} in {profile['id']}")
        profile[field] = value


def verified_packages(root, base, *, ci):
    index = layout(base)
    packages = []
    sdks = {}
    bindings = {}
    for build in RELEASE:
        platform = build.platform
        with build.select(base):
            suffix = mobile_profile.suffix(platform)
            config = mobile_profile.profile(platform)
            key = build.audio if build.standard else config["id"]
            row = index["variants"][key]
            profile = row["mobile_profiles"][platform]
            if ci:
                directory = root / (CI_PREFIX[platform] + suffix)
                stage = CI_STAGE[platform]
            else:
                directory = root / "inputs" / (platform + suffix)
                stage = platform + "-local"
            manifest = verify(directory, stage)
        if ci and manifest["run"].get("GITHUB_SHA") != os.environ.get("GITHUB_SHA"):
            raise ValueError("Unexpected Actions commit")
        add_build_metadata(index, profile, platform, manifest, sdks)
        profile["manifest_sha256"] = digest(directory / "artifacts-manifest.json")
        check_evidence(platform, manifest, profile)
        names = {profile["archive"]}
        if platform == "android":
            if manifest["maven_version"] != row["maven_version"]:
                raise ValueError("Unexpected Maven coordinate")
            names.update({f"{arch}-native-symbols.zip" for arch in ABIS} if ci else {profile["symbols"]})
        if ci or build.shared_bindings:
            names.add(profile["bindings"])
        if names != {name for name in manifest["files"] if name.endswith(".zip")}:
            raise ValueError(f"Unexpected set of archives in {directory}")
        if profile["bindings"] in names:
            headers = binding_headers(directory / profile["bindings"], platform, index["contract_sha256"])
            if bindings.setdefault(platform, headers) != headers:
                raise ValueError(f"Shared binding headers differ in {directory}")
        if not ci:
            for name in names:
                entry = index["archives"][name]
                entry.update(manifest["files"][name])
                exposed = root / entry["path"]
                if not exposed.samefile(directory / name) and digest(exposed) != entry["sha256"]:
                    raise ValueError(f"Local archive differs from verified input: {name}")
        packages.append((build, directory, manifest, profile))
    inputs = root if ci else root / "inputs"
    if {d for d in inputs.iterdir() if d.is_dir()} != {d for _, d, _, _ in packages}:
        raise ValueError(f"Unexpected package directories in {inputs}")
    if not ci:
        for audio in AUDIO:
            expected = {name for name, item in index["archives"].items() if item["path"].startswith(audio + "/")}
            if {p.name for p in (root / audio).glob("*.zip")} != expected:
                raise ValueError(f"Unexpected local archives for {audio}")
    return index, packages


def release_index(root, base):
    return verified_packages(root, base, ci=False)[0]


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

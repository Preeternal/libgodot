"""Stage verified mobile SDKs without publishing or rewriting SDK ZIPs."""

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import artifact_manifest as artifacts
import mobile_profile
from release_version import base_version, check_version
from check_no_record import maven_aar
from engine_config import ndk_version
from release_set import release_index

ROOT = artifacts.ROOT
ABIS = {"arm64": "arm64-v8a", "arm32": "armeabi-v7a"}
VARIANTS = ("no-record", "with-recording")


def notices(ndk):
    parts = ["LibGodot mobile SDK third-party notices\nKeep applicable notices with redistributed components.\n"]

    def add(title, path):
        data = path.read_bytes()
        if not data.strip():
            raise ValueError(f"Empty notice: {path}")
        parts.append(f"\n--- {title} ---\n\n" + data.decode("utf-8").rstrip() + "\n")

    add("Godot Engine", ROOT / "godot/LICENSE.txt")
    add("Godot Engine third-party components", ROOT / "godot/COPYRIGHT.txt")
    add("godot-cpp", ROOT / "godot-cpp/LICENSE.md")
    add(
        "AccessKit C 0.23.1, MIT option. Copyright 2023 The AccessKit Authors",
        ROOT / "godot/thirdparty/accesskit/LICENSE-MIT",
    )
    if mobile_profile.simulator_backend() == "angle":
        add("Preeternal tools, Simulator thread-name helper", Path(__file__).with_name("LICENSE"))
        extra = Path(__file__).with_name("angle-notices.txt")
        if mobile_profile.ANGLE_VERSION not in extra.read_text():
            raise ValueError("Update the notices for the selected ANGLE version")
        add("ANGLE, iOS Simulator only", ROOT / "godot/thirdparty/angle/LICENSE")
        add("ANGLE build and dependencies", extra)
    for file in ("NOTICE", "NOTICE.toolchain"):
        add(f"Android NDK {ndk.name} {file}", ndk / file)
    return "".join(parts)


def build_id(readelf, path):
    notes = subprocess.check_output([readelf, "-n", path], text=True)
    ids = re.findall(r"Build ID: ([0-9a-f]+)", notes)
    if len(ids) != 1:
        raise ValueError(f"Missing or ambiguous build ID in {path}")
    return ids[0]


def symbols(inputs, output, maven, version, readelf):
    # Local builds already have a combined archive. Actions builds each ABI separately.
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(io.BytesIO(maven_aar(maven, version))) as aar:
        files = {}
        for path, abis in inputs:
            with zipfile.ZipFile(path) as archive:
                names = [n for n in archive.namelist() if not n.endswith("/")]
                expected = [f"{abi}/{lib}" for abi in abis for lib in ("libgodot_android.so", "libc++_shared.so")]
                if sorted(names) != sorted(expected):
                    raise ValueError(f"Unexpected symbol entries in {path}")
                for name in names:
                    raw = Path(tmp) / name
                    raw.parent.mkdir(exist_ok=True)
                    with archive.open(name) as src, raw.open("xb") as dst:
                        shutil.copyfileobj(src, dst)
                    packed = Path(tmp) / "packed.so"
                    packed.write_bytes(aar.read("jni/" + name))
                    if build_id(readelf, raw) != build_id(readelf, packed):
                        raise ValueError(f"Build ID mismatch for {name}")
                    files[name] = raw
        if len(inputs) == 1:
            shutil.copyfile(inputs[0][0], output)
        else:
            with zipfile.ZipFile(output, "x", zipfile.ZIP_DEFLATED) as merged:
                for name, raw in files.items():
                    merged.write(raw, name)


def binding_headers(path):
    with zipfile.ZipFile(path) as archive:
        headers = {
            n: hashlib.sha256(archive.read(n)).hexdigest() for n in archive.namelist() if n.endswith((".h", ".hpp"))
        }
        if not headers or not any(n.endswith("/libgodot-cpp.a") for n in archive.namelist()):
            raise ValueError(f"Missing C++ SDK in {path}")
        return headers


def collect(root, dest, ci, base, ndk):
    local = None
    if not ci:
        local = release_index(root, base)
        if local != json.loads((root / "release.json").read_text()):
            raise ValueError("Local release index differs from verified artifacts")
    host = "darwin-x86_64" if sys.platform == "darwin" else "linux-x86_64"
    readelf = ndk / "toolchains/llvm/prebuilt" / host / "bin/llvm-readelf"
    index = {"schema": "libgodot-release-assets/v1", "tag": base, "variants": {}}
    (dest / "THIRD_PARTY_NOTICES.txt").write_text(notices(ndk))
    with zipfile.ZipFile(dest / "provenance.zip", "x", zipfile.ZIP_DEFLATED) as evidence:
        if local:
            evidence.write(root / "release.json", "release.json")
        for variant in VARIANTS:
            os.environ["LIBGODOT_AUDIO_VARIANT"] = variant
            version = mobile_profile.maven_version(base)
            os.environ["GODOT_PUBLISH_VERSION"] = version
            android = "libgodot-android" + mobile_profile.suffix("android")
            ios = "libgodot" + mobile_profile.suffix("ios") + ".xcframework.zip"
            if ci:
                dirs = {
                    "android-package": root / android,
                    "ios-packages": root / ("libgodot-ios-xcframeworks" + mobile_profile.suffix("ios")),
                }
            else:
                dirs = {"android-ios-local": root / variant}
            profiles = {}
            for stage, directory in dirs.items():
                if ci:
                    manifest = artifacts.verify(directory, stage)
                    if manifest["run"].get("GITHUB_SHA") != os.environ.get("GITHUB_SHA"):
                        raise ValueError("Unexpected Actions commit")
                else:
                    manifest = json.loads((directory / "artifacts-manifest.json").read_text())
                for key in ("revisions", "version", "contract_sha256", "build_scripts_sha256"):
                    if index.setdefault(key, manifest[key]) != manifest[key]:
                        raise ValueError(f"Inconsistent {key} in {directory}")
                check_version(manifest["version"], base)
                profiles.update(manifest["mobile_profiles"])
                if stage.startswith("android") and manifest["maven_version"] != version:
                    raise ValueError("Unexpected Maven coordinate")
                for file in ["artifacts-manifest.json", *manifest["files"]]:
                    if "/" not in file and (file.endswith(".json") or file in artifacts.CONTRACT):
                        evidence.write(directory / file, f"{variant}/{stage}/{file}")
            index["variants"][variant] = {"mobile_profiles": profiles, "maven_version": version}
            android_dir = dirs["android-package"] if ci else root / variant
            ios_dir = dirs["ios-packages"] if ci else root / variant
            for directory, name in ((android_dir, android + ".zip"), (ios_dir, ios)):
                shutil.copyfile(directory / name, dest / name)
            for directory, name in (
                (android_dir, "godot-cpp-android.zip"),
                (ios_dir, "libgodot-cpp.xcframework.zip"),
            ):
                if variant == "no-record":
                    binding_headers(directory / name)
                    shutil.copyfile(directory / name, dest / name)
                elif ci and binding_headers(directory / name) != binding_headers(dest / name):
                    raise ValueError(f"Shared binding headers differ: {name}")
            name = android + "-native-symbols.zip"
            inputs = (
                [(android_dir / f"{arch}-native-symbols.zip", [abi]) for arch, abi in ABIS.items()]
                if ci
                else [(android_dir / name, ABIS.values())]
            )
            symbols(inputs, dest / name, dest / (android + ".zip"), version, readelf)

    index["files"] = artifacts.inventory(dest)
    if local:
        for name, item in local["archives"].items():
            if index["files"][name]["sha256"] != item["sha256"]:
                raise ValueError(f"Staged ZIP differs from release set: {name}")
    (dest / "mobile-release.json").write_text(json.dumps(index, indent=2) + "\n")
    sums = {name: info["sha256"] for name, info in index["files"].items()}
    sums["mobile-release.json"] = artifacts.digest(dest / "mobile-release.json")
    (dest / "SHA256SUMS").write_text("".join(f"{sums[name]}  {name}\n" for name in sorted(sums)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Verified --both directory or downloaded Actions packages")
    parser.add_argument("output", type=Path, help="New directory for manual upload")
    parser.add_argument("--ci", action="store_true", help="Verify the four same-run Actions packages")
    args = parser.parse_args()
    version = ndk_version(ROOT / "godot")
    sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    ndk = Path(sdk) / "ndk" / version if sdk else Path(os.environ["ANDROID_NDK_ROOT"])
    if f"Pkg.Revision = {version}" not in (ndk / "source.properties").read_text().splitlines():
        raise ValueError(f"Expected NDK {version}")
    if args.output.exists():
        parser.error(f"Destination already exists: {args.output}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        dest = Path(tmp) / "assets"
        dest.mkdir()
        collect(args.root, dest, args.ci, base_version(), ndk)
        dest.rename(args.output)
    print(f"Prepared release assets: {args.output}")


if __name__ == "__main__":
    main()

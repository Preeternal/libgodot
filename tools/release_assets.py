"""Stage verified mobile SDKs without publishing or rewriting SDK ZIPs."""

import argparse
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
from check_elf_alignment import check_alignment
from check_no_record import maven_aar
from engine_config import ndk_version
from release_set import ABIS, verified_packages
from release_version import base_version

ROOT = artifacts.ROOT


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


def android_exports(library, abi, evidence, readelf):
    if artifacts.digest(library) != evidence["aar_library_sha256"]:
        raise ValueError(f"Android renderer evidence differs from AAR for {abi}")
    header = subprocess.check_output([readelf, "-h", library], text=True)
    machine = "AArch64" if abi == "arm64-v8a" else "ARM"
    if not re.search(rf"^\s*Machine:\s+{machine}\s*$", header, re.MULTILINE):
        raise ValueError(f"Wrong ELF machine for {abi}")
    nm = readelf.with_name("llvm-nm")
    symbols = subprocess.check_output([nm, "-D", "--defined-only", library], text=True)
    exports = {line.split()[-1] for line in symbols.splitlines() if " T " in line}
    required = {"libgodot_create_godot_instance_android", "libgodot_destroy_godot_instance"}
    jni = {name for name in exports if name.startswith("Java_")}
    if not required <= exports or "Java_org_godotengine_godot_GodotLib_initialize" not in jni:
        raise ValueError(f"Missing LibGodot or JNI exports for {abi}")
    return jni


def ios_symbols(path, evidence, tools):
    def uuid(binary):
        output = subprocess.check_output([tools / "llvm-dwarfdump", "--uuid", binary], text=True)
        matches = re.findall(r"^UUID: ([0-9A-Fa-f-]{36}) \(arm64\)", output, re.MULTILINE)
        if len(matches) != 1:
            raise ValueError(f"Expected one arm64 UUID for {binary}")
        return matches[0]

    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(path) as archive:
        for row in evidence["slices"]:
            prefix = "libgodot.xcframework/" + row["identifier"]
            binary = Path(archive.extract(prefix + "/libgodot.framework/libgodot", tmp))
            debug = archive.extract(prefix + "/dSYMs/libgodot.framework.dSYM/Contents/Resources/DWARF/libgodot", tmp)
            if artifacts.digest(binary) != row["binary_sha256"]:
                raise ValueError(f"iOS renderer evidence differs from {prefix}")
            if uuid(binary) != uuid(debug):
                raise ValueError(f"dSYM UUID mismatch for {prefix}")
            symbols = subprocess.check_output([tools / "llvm-nm", "-g", binary], text=True)
            if re.search(r"\bU _SDL_", symbols):
                raise ValueError(f"Unresolved SDL import in {prefix}")


def symbols(inputs, output, maven, version, readelf, evidence):
    # Local builds already have a combined archive. Actions builds each ABI separately.
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(io.BytesIO(maven_aar(maven, version))) as aar:
        files = {}
        jni = {}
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
                    packed = raw.with_name("packed.so")
                    packed.write_bytes(aar.read("jni/" + name))
                    if build_id(readelf, raw) != build_id(readelf, packed):
                        raise ValueError(f"Build ID mismatch for {name}")
                    abi = name.split("/")[0]
                    headers = subprocess.check_output([readelf, "-lW", packed], text=True)
                    check_alignment(headers, "arm64" if abi == "arm64-v8a" else "arm32")
                    if name.endswith("/libgodot_android.so"):
                        jni[abi] = android_exports(packed, abi, evidence[abi], readelf)
                    files[name] = raw
        if jni["arm64-v8a"] != jni["armeabi-v7a"]:
            raise ValueError("JNI exports differ between Android ABIs")
        if len(inputs) == 1:
            shutil.copyfile(inputs[0][0], output)
        else:
            with zipfile.ZipFile(output, "x", zipfile.ZIP_DEFLATED) as merged:
                for name, raw in files.items():
                    merged.write(raw, name)
        return jni["arm64-v8a"]


def collect(root, dest, base, ndk, *, ci=False):
    """Stage only verified inputs. Local archives must survive staging unchanged."""
    index, packages = verified_packages(root, base, ci=ci)
    if not ci and index != json.loads((root / "release.json").read_text()):
        raise ValueError("Local release index differs from verified artifacts")
    host = "darwin-x86_64" if sys.platform == "darwin" else "linux-x86_64"
    readelf = ndk / "toolchains/llvm/prebuilt" / host / "bin/llvm-readelf"
    exports = None
    (dest / "THIRD_PARTY_NOTICES.txt").write_text(notices(ndk))
    with zipfile.ZipFile(dest / "provenance.zip", "x", zipfile.ZIP_DEFLATED) as evidence:
        if not ci:
            evidence.write(root / "release.json", "release.json")
        for build, directory, manifest, profile in packages:
            for file in ["artifacts-manifest.json", *manifest["files"]]:
                if "/" not in file and (file.endswith(".json") or file in artifacts.CONTRACT):
                    evidence.write(directory / file, f"{profile['id']}/{file}")
            names = [profile["archive"]]
            if build.shared_bindings:
                names.append(profile["bindings"])
            for name in names:
                shutil.copyfile(directory / name, dest / name)
                if ci:
                    index["archives"][name].update(manifest["files"][name])
            engine = dest / profile["archive"]
            if build.platform == "ios":
                ios_symbols(engine, manifest["renderer_evidence"], readelf.parent)
                continue
            name = profile["symbols"]
            inputs = (
                [(directory / f"{arch}-native-symbols.zip", [abi]) for arch, abi in ABIS.items()]
                if ci
                else [(directory / name, ABIS.values())]
            )
            jni = symbols(
                inputs, dest / name, engine, manifest["maven_version"], readelf, manifest["android_renderer_evidence"]
            )
            if exports is not None and exports != jni:
                raise ValueError(f"JNI exports differ across Android profiles: {profile['id']}")
            exports = jni

    files = artifacts.inventory(dest)
    if set(files) != set(index["archives"]) | {"provenance.zip", "THIRD_PARTY_NOTICES.txt"}:
        raise ValueError("Unexpected staged assets")
    for name, item in index["archives"].items():
        if ci and name.endswith("-native-symbols.zip"):
            item.update(files[name])
        elif item["sha256"] != files[name]["sha256"] or item["bytes"] != files[name]["bytes"]:
            raise ValueError(f"Staged ZIP differs from verified input: {name}")
    (dest / "mobile-release.json").write_text(json.dumps(index, indent=2) + "\n")
    sums = {name: info["sha256"] for name, info in files.items()}
    sums["mobile-release.json"] = artifacts.digest(dest / "mobile-release.json")
    (dest / "SHA256SUMS").write_text("".join(f"{sums[name]}  {name}\n" for name in sorted(sums)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Verified --both directory or downloaded Actions packages")
    parser.add_argument("output", type=Path, help="New directory for manual upload")
    parser.add_argument("--ci", action="store_true", help="Verify the ten same-run Actions packages")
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
        collect(args.root, dest, base_version(), ndk, ci=args.ci)
        dest.rename(args.output)
    print(f"Prepared release assets: {args.output}")


if __name__ == "__main__":
    main()

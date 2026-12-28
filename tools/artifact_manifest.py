#!/usr/bin/env python3
"""Generate/verify the complete uploaded file inventory and build provenance."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
from engine_config import ndk_version
import mobile_profile


ROOT = Path(__file__).resolve().parents[1]


def command(*args: str, cwd: Path = ROOT) -> str:
    return subprocess.check_output(args, cwd=cwd, text=True, stderr=subprocess.STDOUT).strip()


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def revisions() -> dict:
    return {name: command("git", "rev-parse", "HEAD", cwd=ROOT / directory)
            for name, directory in (("libgodot", "."), ("godot", "godot"), ("godot_cpp", "godot-cpp"))}


def inventory(directory: Path) -> dict:
    return {str(path.relative_to(directory)): {"bytes": path.stat().st_size, "sha256": digest(path)}
            for path in sorted(directory.rglob("*"))
            if path.is_file() and path != directory / "artifacts-manifest.json"}


def audio_variant(profile: str) -> str:
    if profile.startswith(("android", "ios")):
        return mobile_profile.audio_variant()
    return "standard"


def profiles(stage):
    return {platform: mobile_profile.profile(platform, device_only=stage == "ios-device") for platform in mobile_profile.GRAPHICS
            if stage.startswith(platform) or stage == "android-ios-local"}


def check_audio_audits(directory: Path, profile: str) -> None:
    audits = [json.loads(path.read_text()) for path in directory.rglob("*no-record-audit.json")]
    required = {"android", "ios"} if profile == "android-ios-local" else {"ios" if profile.startswith("ios") else "android"}
    seen = set()
    for audit in audits:
        if (audit.get("schema") != "libgodot-no-record/v1" or audit.get("audio_variant") != "no-record"
                or audit.get("microphone_api_references") != [] or not audit.get("libraries")):
            raise ValueError("Invalid no-record binary audit")
        seen.add(audit.get("platform"))
    if not required.issubset(seen):
        raise ValueError(f"Missing no-record binary audit for {sorted(required - seen)}")


def verify(directory: Path) -> dict:
    manifest = json.loads((directory / "artifacts-manifest.json").read_text())
    if manifest["revisions"] != revisions():
        raise ValueError("Artifact source revisions do not match this checkout")
    for key in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"):
        if os.environ.get(key) and manifest["run"].get(key) != os.environ[key]:
            raise ValueError(f"Artifact is not from this run/attempt: {key}")
    if manifest["files"] != inventory(directory):
        raise ValueError("Uploaded file inventory/digests differ from manifest")
    if manifest.get("profile") and audio_variant(manifest["profile"]) == "no-record":
        if manifest.get("audio_variant") != "no-record":
            raise ValueError("Expected no-record artifact; refusing a recording-capable or unidentified input")
        check_audio_audits(directory, manifest["profile"])
    elif manifest.get("audio_variant") and manifest["audio_variant"] != audio_variant(manifest["profile"]):
        raise ValueError("Artifact audio variant does not match the selected build")
    selected = profiles(manifest.get("profile", ""))
    if selected and manifest.get("mobile_profiles") != selected:
        raise ValueError("Artifact mobile profiles do not match the selected build")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--profile")
    parser.add_argument("--flags", default="")
    parser.add_argument("--api-dir", type=Path, default=ROOT / "build/gdextension")
    args = parser.parse_args()
    if args.verify:
        verify(args.directory)
        print(f"Artifact inventory/provenance PASS: {args.directory}")
        return
    if not args.profile:
        parser.error("--profile is required when generating")
    args.directory.mkdir(parents=True, exist_ok=True)
    tools = {"python": command("python3", "--version"), "scons": command("scons", "--version"),
             "python_hash_seed": os.environ.get("PYTHONHASHSEED", "random")}
    if command("uname", "-s") == "Darwin":
        tools.update(xcode=command("xcodebuild", "-version"),
                     ios_sdk=command("xcrun", "--sdk", "iphoneos", "--show-sdk-version"),
                     simulator_sdk=command("xcrun", "--sdk", "iphonesimulator", "--show-sdk-version"),
                     macos_sdk=command("xcrun", "--sdk", "macosx", "--show-sdk-version"))
    else:
        tools["clang"] = command("clang", "--version")
    if args.profile.startswith("android"):
        tools["ndk"] = ndk_version(ROOT / "godot")
        tools["java"] = command("java", "-version")
        tools["gradle_wrapper"] = (ROOT / "godot/platform/android/java/gradle/wrapper/gradle-wrapper.properties").read_text()
        tools["android_sdk_config"] = (ROOT / "godot/platform/android/java/app/config.gradle").read_text().split("ext.getExportPackageName")[0]
    contract = {}
    for name in ("extension_api.json", "godotcpp_extension_api.json", "gdextension_interface.h", "gdextension_interface.json"):
        path = args.api_dir / name
        if not path.is_file():
            raise ValueError(f"Missing generated contract: {path}")
        contract[name] = digest(path)
    version = json.loads((args.api_dir / "extension_api.json").read_text())["header"]
    variant = audio_variant(args.profile)
    if variant == "no-record" and command("git", "diff", "HEAD", "--name-only", cwd=ROOT / "godot"):
        raise ValueError("Commit the engine source and pin it before generating no-record release provenance")
    if variant == "no-record":
        check_audio_audits(args.directory, args.profile)
    manifest = {
        "schema": "libgodot-ci-artifacts/v1", "profile": args.profile,
        "revisions": revisions(), "run": {key: os.environ.get(key) for key in
            ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_SHA", "GITHUB_REPOSITORY")},
        "version": version, "build_flags": args.flags, "tools": tools,
        "audio_variant": variant, "mobile_profiles": profiles(args.profile),
        "audio_capabilities": {"playback": True, "microphone_capture": variant != "no-record"},
        "maven_version": os.environ.get("GODOT_PUBLISH_VERSION") if args.profile.startswith("android") else None,
        "build_scripts_sha256": {name: digest(ROOT / name) for name in
            ("build_libgodot.sh", "build_libgodot_xcframework.sh", "build_godotcpp_android.sh",
             "build_godotcpp_xcframework.sh", "build_prebuilt_release.sh", "tools/package_android.py",
             "tools/mobile_profile.py", "tools/ios_angle.py", "tools/angle_thread_name.cpp",
             "tools/check_android_renderers.py", "tools/check_elf_alignment.py",
             "tools/prebuilt.init.gradle", "tools/prepare_godotcpp_api.py",
             "tools/check_android_cpp_abi.py", "tools/check_ios_renderers.py", "tools/check_no_record.py")},
        "contract_sha256": contract,
        "debug_symbols": "See file inventory: Android unstripped native libraries; iOS framework dSYM directories",
        "files": inventory(args.directory),
    }
    if args.profile in ("android-local", "android-package", "android-ios-local"):
        manifest["android_renderer_evidence"] = json.loads((args.directory / "android-renderers.json").read_text())
    if args.profile.startswith("ios") or (args.directory / "renderer-slices.json").is_file():
        evidence = "renderer-slices.json" if (args.directory / "renderer-slices.json").is_file() else "renderer-manifest.json"
        manifest["renderer_evidence"] = json.loads((args.directory / evidence).read_text())
    (args.directory / "artifacts-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    verify(args.directory)
    print(f"Artifact manifest written and verified: {args.directory}")


if __name__ == "__main__":
    main()

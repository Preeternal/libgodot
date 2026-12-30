"""Generate/verify the complete uploaded file inventory and build provenance."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import check_no_record as audio
import mobile_profile
from engine_config import ndk_version

ROOT = Path(__file__).resolve().parents[1]


CONTRACT = (
    "extension_api.json",
    "godotcpp_extension_api.json",
    "gdextension_interface.h",
    "gdextension_interface.json",
)
SCRIPTS = (
    "build_libgodot.sh",
    "build_libgodot_xcframework.sh",
    "build_godotcpp_android.sh",
    "build_godotcpp_xcframework.sh",
    "build_prebuilt_release.sh",
    "tools/package_android.py",
    "tools/mobile_profile.py",
    "tools/ios_angle.py",
    "tools/angle_thread_name.cpp",
    "tools/check_android_renderers.py",
    "tools/check_elf_alignment.py",
    "tools/prebuilt.init.gradle",
    "tools/prepare_godotcpp_api.py",
    "tools/check_android_cpp_abi.py",
    "tools/check_ios_renderers.py",
    "tools/check_no_record.py",
    "tools/artifact_manifest.py",
    "tools/engine_config.py",
    "tools/stage_public_headers.py",
    "tools/release_set.py",
    "tools/release_matrix.py",
    "tools/release_assets.py",
    "tools/release_version.py",
    "tools/github_release.py",
)
STAGES = (
    "host",
    "macos",
    "contract",
    "ios-device",
    "ios-simulator",
    "ios-packages",
    "ios-local",
    "android-arm64",
    "android-arm32",
    "android-package",
    "android-local",
    "android-ios-local",
)


def command(*args: str, cwd: Path = ROOT) -> str:
    return subprocess.check_output(args, cwd=cwd, text=True, stderr=subprocess.STDOUT).strip()


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def hashes(directory, names):
    return {name: digest(directory / name) for name in names}


def revisions() -> dict:
    result = {name: command("git", "rev-parse", "HEAD", cwd=ROOT / directory)
              for name, directory in (("libgodot", "."), ("godot", "godot"), ("godot_cpp", "godot-cpp"))}
    for name in ("godot", "godot-cpp"):
        if result[name.replace("-", "_")] != command("git", "rev-parse", f"HEAD:{name}"):
            raise ValueError(f"{name} checkout differs from committed gitlink")
        if command("git", "status", "--porcelain", cwd=ROOT / name):
            raise ValueError(f"Uncommitted changes in {name}")
    if command("git", "status", "--porcelain", "--untracked-files=no"):
        raise ValueError("Uncommitted changes in LibGodot")
    if command("git", "ls-files", "--others", "--exclude-standard", "--", "tools", "libgodot_framework", "*.sh"):
        raise ValueError("Untracked build inputs in LibGodot")
    return result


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


def check_audio(directory, stage, version):
    recording = mobile_profile.audio_variant() == "with-recording"
    for platform in profiles(stage):
        if not recording:
            prefix = platform + "-" if stage.endswith("-local") else ""
            path = directory / (prefix + "no-record-audit.json")
            if not path.is_file():
                raise ValueError(f"Missing no-record binary audit for {platform}")
            audit = json.loads(path.read_text())
        if stage in ("android-arm64", "android-arm32"):
            abi = "arm64-v8a" if stage == "android-arm64" else "armeabi-v7a"
            results = [audio.inspect_library(directory / abi / "libgodot_android.so", platform, recording=recording)]
        elif stage in ("ios-device", "ios-simulator"):
            suffix = ".simulator" if stage == "ios-simulator" else ""
            library = directory / f"libgodot.ios.template_release.arm64{suffix}.a"
            results = [audio.inspect_library(library, platform, recording=recording)]
        elif platform == "ios":
            package = directory / f"libgodot{mobile_profile.suffix('ios')}.xcframework.zip"
            results = audio.inspect_ios_zip(package, recording=recording)
        else:
            if not version or version != os.environ.get("GODOT_PUBLISH_VERSION", version):
                raise ValueError("Missing or mismatched Maven version")
            package = directory / f"libgodot-android{mobile_profile.suffix('android')}.zip"
            aar = audio.maven_aar(package, version)
            results = audio.inspect_aar(aar, package.name, recording=recording)
            if stage == "android-package":
                direct = directory / "godot-lib.template_release.aar"
                if direct.read_bytes() != aar:
                    raise ValueError("AAR differs from Maven archive")
                results = audio.inspect_aar(aar, direct.name, recording=recording) + results
        if not recording and (audit.get("schema") != "libgodot-no-record/v1" or audit.get("platform") != platform
                              or audit.get("audio_variant") != "no-record" or audit.get("microphone_api_references") != []
                              or audit.get("libraries") != results):
            raise ValueError(f"Invalid no-record binary audit for {platform}")


def verify(directory: Path, expected_stage=None) -> dict:
    manifest = json.loads((directory / "artifacts-manifest.json").read_text())
    if manifest["revisions"] != revisions():
        raise ValueError("Artifact source revisions do not match this checkout")
    for key in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"):
        if os.environ.get(key) and manifest["run"].get(key) != os.environ[key]:
            raise ValueError(f"Artifact is not from this run/attempt: {key}")
    if manifest["files"] != inventory(directory):
        raise ValueError("Uploaded file inventory/digests differ from manifest")
    stage = manifest.get("profile")
    if stage not in STAGES or (expected_stage and stage != expected_stage):
        raise ValueError(f"Unexpected artifact stage: {stage}")
    variant = audio_variant(stage)
    if manifest.get("audio_variant") != variant:
        raise ValueError(f"Expected {variant} artifact")
    if manifest.get("mobile_profiles") != profiles(stage):
        raise ValueError("Artifact mobile profiles do not match the selected build")
    if manifest.get("build_scripts_sha256") != hashes(ROOT, SCRIPTS):
        raise ValueError("Build script hashes differ from checkout")
    if manifest.get("contract_sha256") != hashes(directory, CONTRACT):
        raise ValueError("Contract hashes differ from delivered API")
    if manifest.get("version") != json.loads((directory / CONTRACT[0]).read_text())["header"]:
        raise ValueError("Version differs from delivered API")
    if manifest.get("audio_capabilities") != {"playback": True, "microphone_capture": variant != "no-record"}:
        raise ValueError("Audio capabilities differ from selected variant")
    check_audio(directory, stage, manifest.get("maven_version"))
    for name, key in (("android-renderers.json", "android_renderer_evidence"),
                      ("renderer-slices.json", "renderer_evidence"), ("renderer-manifest.json", "renderer_evidence")):
        if (directory / name).exists() and manifest.get(key) != json.loads((directory / name).read_text()):
            raise ValueError(f"Renderer evidence differs from {name}")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--profile", choices=STAGES)
    parser.add_argument("--flags", default="")
    parser.add_argument("--api-dir", type=Path, default=ROOT / "build/gdextension")
    args = parser.parse_args()
    if args.verify:
        verify(args.directory, args.profile)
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
    contract = hashes(args.api_dir, CONTRACT)
    for name in CONTRACT:
        target = args.directory / name
        if not target.exists():
            shutil.copyfile(args.api_dir / name, target)
        elif digest(target) != contract[name]:
            raise ValueError(f"Staged contract differs from host API: {name}")
    version = json.loads((args.api_dir / CONTRACT[0]).read_text())["header"]
    variant = audio_variant(args.profile)
    manifest = {
        "schema": "libgodot-ci-artifacts/v1", "profile": args.profile,
        "revisions": revisions(), "run": {key: os.environ.get(key) for key in
            ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_SHA", "GITHUB_REPOSITORY")},
        "version": version, "build_flags": args.flags, "tools": tools,
        "audio_variant": variant, "mobile_profiles": profiles(args.profile),
        "audio_capabilities": {"playback": True, "microphone_capture": variant != "no-record"},
        "maven_version": os.environ.get("GODOT_PUBLISH_VERSION") if args.profile.startswith("android") else None,
        "build_scripts_sha256": hashes(ROOT, SCRIPTS),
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

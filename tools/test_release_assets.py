"""Exercise local and Actions release staging without building native code."""

import hashlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import github_release
import mobile_profile
import release_assets as assets
import release_set
from release_matrix import RELEASE
from release_version import FIRST_RC as BASE

COMMIT = "a" * 40


def archive(path, entries):
    with zipfile.ZipFile(path, "w") as output:
        for name, value in entries.items():
            output.writestr(name, value)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def bindings(path, platform, *, header=b"api", api_hash=None):
    entries = {}
    if platform == "android":
        for abi in assets.ABIS.values():
            root = f"godot-cpp-android/{abi}"
            entries[root + "/include/gdextension_interface.h"] = b"interface"
            entries[root + "/include/api.hpp"] = header
            entries[root + "/libgodot-cpp.a"] = b"cpp"
            entries[root + "/abi-layout.json"] = json.dumps(
                {"abi": abi, "library_sha256": sha(b"cpp"), "api_sha256": api_hash or sha(b"cpp-api")}
            )
    else:
        for target in ("ios-arm64", "ios-arm64_x86_64-simulator"):
            root = "libgodot-cpp.xcframework/" + target
            entries[root + "/Headers/gdextension_interface.h"] = b"interface"
            entries[root + "/Headers/api.hpp"] = header
            entries[root + "/libgodot-cpp.a"] = b"cpp"
    archive(path, entries)


class ReleaseAssetsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "packages"
        self.dest = Path(temp.name) / "assets"
        self.dest.mkdir()
        env = mock.patch.dict(os.environ, {"LIBGODOT_IOS_SIMULATOR": "eagl"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.root.mkdir()
        for name in ("NOTICE", "NOTICE.toolchain"):
            (self.root / name).write_text(name)
        self.packages = {}
        self.aar = io.BytesIO()
        self.native = {
            f"{abi}/{name}": name.encode()
            for abi in assets.ABIS.values()
            for name in ("libgodot_android.so", "libc++_shared.so")
        }
        archive(self.aar, {"jni/" + k: v for k, v in self.native.items()})
        for build in RELEASE:
            with build.select(BASE):
                platform = build.platform
                suffix = mobile_profile.suffix(platform)
                directory = self.root / (release_set.CI_PREFIX[platform] + suffix)
                directory.mkdir()
                config = mobile_profile.profile(platform)
                manifest = {
                    "version": {
                        "version_major": 4,
                        "version_minor": 8,
                        "version_patch": 0,
                        "version_status": BASE.split(".", 3)[3],
                    },
                    "revisions": {"libgodot": COMMIT, "godot": "b" * 40, "godot_cpp": "c" * 40},
                    "run": {},
                    "build_scripts_sha256": {},
                    "contract_sha256": {
                        "gdextension_interface.h": sha(b"interface"),
                        "godotcpp_extension_api.json": sha(b"cpp-api"),
                    },
                    "mobile_profiles": {platform: config},
                    "tools": {"ndk": "29", "ios_sdk": "27.2", "simulator_sdk": "27.2"},
                }
                bindings(directory / release_set.BINDINGS[platform], platform)
                if platform == "android":
                    manifest["maven_version"] = mobile_profile.maven_version(BASE)
                    manifest["android_renderer_evidence"] = {
                        abi: {"drivers": config["drivers"], "aar_library_sha256": sha(b"libgodot_android.so")}
                        for abi in assets.ABIS.values()
                    }
                    (directory / (directory.name + ".zip")).write_bytes(config["id"].encode())
                    for arch, abi in assets.ABIS.items():
                        archive(
                            directory / (arch + "-native-symbols.zip"),
                            {n: v for n, v in self.native.items() if n.startswith(abi + "/")},
                        )
                else:
                    entries = {}
                    slices = []
                    for target, key in (("ios-arm64", "drivers"), ("ios-arm64-simulator", "simulator_drivers")):
                        prefix = f"libgodot.xcframework/{target}/"
                        entries[prefix + "libgodot.framework/libgodot"] = b"ios"
                        entries[prefix + "dSYMs/libgodot.framework.dSYM/Contents/Resources/DWARF/libgodot"] = b"debug"
                        slices.append(
                            {
                                "identifier": target,
                                "available_drivers": config[key],
                                "architecture": "arm64",
                                "minimum_os": "15.0",
                                "binary_sha256": sha(b"ios"),
                            }
                        )
                    manifest["renderer_evidence"] = {"slices": slices}
                    archive(directory / ("libgodot" + suffix + ".xcframework.zip"), entries)
                manifest["files"] = assets.artifacts.inventory(directory)
                (directory / "artifacts-manifest.json").write_text(json.dumps(manifest))
                self.packages[directory] = manifest

    def native_tool(self, args, **kwargs):
        if args[1] == "--uuid":
            return "UUID: 11111111-1111-1111-1111-111111111111 (arm64)"
        if args[1] == "-lW":
            return "LOAD 0x0 0x4000"
        if args[1] == "-h":
            return "Machine: " + ("AArch64" if args[-1].parent.name == "arm64-v8a" else "ARM")
        if args[1] == "-g":
            return ""
        return (
            "001 T libgodot_create_godot_instance_android\n002 T libgodot_destroy_godot_instance\n"
            "003 T Java_org_godotengine_godot_GodotLib_initialize\n"
        )

    def collect(self, ci=True):
        with (
            mock.patch.object(release_set, "verify", side_effect=self.verify),
            mock.patch.object(assets, "maven_aar", return_value=self.aar.getvalue()),
            mock.patch.object(assets.subprocess, "check_output", side_effect=self.native_tool),
            mock.patch.object(assets, "build_id", side_effect=lambda tool, p: p.read_bytes()),
        ):
            assets.collect(self.root, self.dest, BASE, self.root, ci=ci)
        sums = assets.artifacts.digest(self.dest / "SHA256SUMS")
        files = github_release.verify_bundle(self.dest, BASE, COMMIT, sums)
        self.assertEqual(len(files), 24)

    def verify(self, directory, stage):
        manifest = self.packages[directory]
        self.assertEqual(manifest["mobile_profiles"], assets.artifacts.profiles(stage))
        return manifest

    def test_complete_release_archives_and_sidecars(self):
        self.collect()
        index = json.loads((self.dest / "mobile-release.json").read_text())
        self.assertEqual(index["tag"], BASE)
        self.assertEqual(index["schema"], "libgodot-mobile-release/v1")
        self.assertEqual(len(index["archives"]), 20)
        self.assertEqual(len(list(self.dest.iterdir())), 24)
        self.assertEqual(index["variants"]["with-recording"]["maven_version"], BASE + "-with-recording")
        text = (self.dest / "THIRD_PARTY_NOTICES.txt").read_text()
        self.assertIn("xxHash Library", text)
        self.assertIn((Path(__file__).with_name("LICENSE")).read_text(), text)
        self.assertIn("Copyright 2018 The ANGLE Project Authors", text)
        for line in (self.dest / "SHA256SUMS").read_text().splitlines():
            digest, name = line.split("  ")
            self.assertEqual(assets.artifacts.digest(self.dest / name), digest)
        with zipfile.ZipFile(self.dest / "provenance.zip") as evidence:
            self.assertEqual(len(evidence.namelist()), 12)
        for row in index["variants"].values():
            profiles = row["mobile_profiles"]
            for profile in profiles.values():
                variant = "with-recording" if profile["audio_input"] else "no-record"
                if "symbols" in profile:
                    with zipfile.ZipFile(self.dest / profile["symbols"]) as symbols:
                        self.assertEqual(set(symbols.namelist()), set(self.native))
                for key in ("archive", "bindings", "symbols"):
                    if key in profile:
                        name = profile[key]
                        item = index["archives"][name]
                        audio = "no-record" if key == "bindings" else variant
                        self.assertEqual(item["path"], f"{audio}/{name}")
                        self.assertEqual(item["sha256"], assets.artifacts.digest(self.dest / name))

    def test_wrong_renderer_on_one_abi_rejected(self):
        android = self.packages[self.root / "libgodot-android-no-record"]
        android["android_renderer_evidence"]["armeabi-v7a"]["drivers"] = ["opengl3"]
        with self.assertRaisesRegex(ValueError, "Android driver"):
            self.collect()

    def test_metal_in_gles_device_slice_rejected(self):
        ios = self.packages[self.root / "libgodot-ios-xcframeworks-gles-speed_trace-sim-angle-with-recording"]
        ios["renderer_evidence"]["slices"][0]["available_drivers"] = ["metal", "opengl3"]
        with self.assertRaisesRegex(ValueError, "iOS driver"):
            self.collect()

    def test_wrong_simulator_driver_rejected(self):
        ios = self.packages[self.root / "libgodot-ios-xcframeworks-sim-angle-no-record"]
        ios["renderer_evidence"]["slices"][1]["available_drivers"] = ["opengl3"]
        with self.assertRaisesRegex(ValueError, "iOS driver"):
            self.collect()

    def test_stale_renderer_digest_rejected(self):
        ios = self.packages[self.root / "libgodot-ios-xcframeworks-sim-angle-no-record"]
        ios["renderer_evidence"]["slices"][0]["binary_sha256"] = "stale"
        with self.assertRaisesRegex(ValueError, "evidence differs"):
            self.collect()

    def test_wrong_maven_version_rejected(self):
        self.packages[self.root / "libgodot-android-with-recording"]["maven_version"] = BASE
        with self.assertRaisesRegex(ValueError, "Maven coordinate"):
            self.collect()

    def test_mismatched_dsym_rejected(self):
        tool = self.native_tool

        def mismatch(args, **kwargs):
            result = tool(args, **kwargs)
            return result.replace("1", "2") if args[1] == "--uuid" and "DWARF" in str(args[-1]) else result

        with (
            mock.patch.object(self, "native_tool", side_effect=mismatch),
            self.assertRaisesRegex(ValueError, "dSYM UUID mismatch"),
        ):
            self.collect()

    def test_unresolved_sdl_rejected(self):
        tool = self.native_tool

        def unresolved(args, **kwargs):
            return " U _SDL_IsTablet" if args[1] == "-g" else tool(args, **kwargs)

        with mock.patch.object(self, "native_tool", side_effect=unresolved), self.assertRaisesRegex(ValueError, "SDL"):
            self.collect()

    def test_under_aligned_arm64_rejected(self):
        tool = self.native_tool

        def bad_alignment(args, **kwargs):
            return "LOAD 0x0 0x1000" if args[1] == "-lW" else tool(args, **kwargs)

        with (
            mock.patch.object(self, "native_tool", side_effect=bad_alignment),
            self.assertRaisesRegex(ValueError, "16 KiB"),
        ):
            self.collect()

    def test_jni_mismatch_across_profiles_rejected(self):
        tool = self.native_tool
        calls = 0

        def different(args, **kwargs):
            nonlocal calls
            result = tool(args, **kwargs)
            if args[1] == "-D":
                calls += 1
                if calls > 2:
                    result += "004 T Java_extra\n"
            return result

        with (
            mock.patch.object(self, "native_tool", side_effect=different),
            self.assertRaisesRegex(ValueError, "across Android"),
        ):
            self.collect()

    def test_jni_mismatch_rejected(self):
        tool = self.native_tool

        def different(args, **kwargs):
            result = tool(args, **kwargs)
            if args[1] == "-D" and args[-1].parent.name == "armeabi-v7a":
                result += "004 T Java_extra\n"
            return result

        with (
            mock.patch.object(self, "native_tool", side_effect=different),
            self.assertRaisesRegex(ValueError, "JNI exports"),
        ):
            self.collect()

    def test_wrong_ci_commit_rejected(self):
        self.packages[self.root / "libgodot-android-no-record"]["run"] = {"GITHUB_SHA": "stale"}
        with self.assertRaisesRegex(ValueError, "Actions commit"):
            self.collect()

    def test_consistent_api_from_wrong_tag_rejected(self):
        for manifest in self.packages.values():
            manifest["version"]["version_status"] = "rc.2"
        with self.assertRaisesRegex(ValueError, "Engine API version"):
            self.collect()

    def test_mixed_contract_rejected(self):
        self.packages[self.root / "libgodot-android-gles-size-with-recording"]["contract_sha256"] = {"wrong": "input"}
        with self.assertRaisesRegex(ValueError, "contract_sha256"):
            self.collect()

    def test_incompatible_bindings_rejected(self):
        bindings(
            self.root / "libgodot-android-gles-size-with-recording/godot-cpp-android.zip", "android", header=b"wrong"
        )
        with self.assertRaisesRegex(ValueError, "headers differ"):
            self.collect()

    def test_wrong_symbols_rejected(self):
        archive(
            self.root / "libgodot-android-no-record/arm32-native-symbols.zip",
            {"armeabi-v7a/libgodot_android.so": b"wrong", "armeabi-v7a/libc++_shared.so": b"wrong"},
        )
        with self.assertRaisesRegex(ValueError, "Build ID mismatch"):
            self.collect()

    def test_missing_notice_rejected(self):
        (self.root / "NOTICE").write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "Empty notice"):
            self.collect()

    def test_wrong_binding_abi_rejected(self):
        bindings(self.root / "libgodot-android-gles-size-no-record/godot-cpp-android.zip", "android", api_hash="wrong")
        with self.assertRaisesRegex(ValueError, "Binding ABI"):
            self.collect()

    def test_stale_archive_rejected(self):
        directory = self.root / "libgodot-android-gles-speed_trace-no-record"
        (directory / (directory.name + ".zip")).write_bytes(b"changed after verification")
        with self.assertRaisesRegex(ValueError, "Staged ZIP"):
            self.collect()

    def test_missing_archive_rejected(self):
        for profile in ("standard-size", "gles-speed_trace"):
            with self.subTest(profile=profile):
                suffix = f"-{profile}-sim-angle-no-record"
                manifest = self.packages[self.root / ("libgodot-ios-xcframeworks" + suffix)]
                with mock.patch.dict(manifest["files"]):
                    manifest["files"].pop(f"libgodot{suffix}.xcframework.zip")
                    with self.assertRaisesRegex(ValueError, "archives"):
                        self.collect()

    def test_mixed_sdk_rejected(self):
        manifest = self.packages[self.root / "libgodot-ios-xcframeworks-standard-size-sim-angle-with-recording"]
        manifest["tools"]["simulator_sdk"] = "different"
        with self.assertRaisesRegex(ValueError, "simulator_sdk"):
            self.collect()

    def test_local_set_with_one_shared_sdk_per_platform(self):
        (self.root / "inputs").mkdir()
        for build in RELEASE:
            with build.select(BASE):
                suffix = mobile_profile.suffix(build.platform)
            source = self.root / (release_set.CI_PREFIX[build.platform] + suffix)
            directory = source.rename(self.root / "inputs" / (build.platform + suffix))
            manifest = self.packages.pop(source)
            if not build.shared_bindings:
                (directory / release_set.BINDINGS[build.platform]).unlink()
            if build.platform == "android":
                for arch in assets.ABIS:
                    (directory / f"{arch}-native-symbols.zip").unlink()
                archive(directory / f"libgodot-android{suffix}-native-symbols.zip", self.native)
            manifest["files"] = assets.artifacts.inventory(directory)
            (directory / "artifacts-manifest.json").write_text(json.dumps(manifest))
            self.packages[directory] = manifest
            exposed = self.root / build.audio
            exposed.mkdir(exist_ok=True)
            for path in directory.glob("*.zip"):
                (exposed / path.name).hardlink_to(path)
        with mock.patch.object(release_set, "verify", side_effect=self.verify):
            index = release_set.release_index(self.root, BASE)
            (self.root / "release.json").write_text(json.dumps(index))
            self.collect(ci=False)
            self.assertEqual(index, json.loads((self.dest / "mobile-release.json").read_text()))
            stale = self.root / "with-recording/libgodot-android-gles-size-with-recording.zip"
            stale.unlink()
            stale.write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "Local archive"):
                release_set.release_index(self.root, BASE)


if __name__ == "__main__":
    unittest.main()

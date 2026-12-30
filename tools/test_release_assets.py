"""Exercise manual upload staging without building native code."""

import hashlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import mobile_profile
import release_assets as assets


def archive(path, entries):
    with zipfile.ZipFile(path, "w") as output:
        for name, value in entries.items():
            output.writestr(name, value)


def package_evidence():
    android = mobile_profile.profile("android")
    ios = mobile_profile.profile("ios")
    return {
        "tools": {"ndk": "29", "ios_sdk": "27.2", "simulator_sdk": "27.2"},
        "android_renderer_evidence": {
            abi: {
                "drivers": android["drivers"],
                "aar_library_sha256": hashlib.sha256(b"libgodot_android.so").hexdigest(),
            }
            for abi in assets.ABIS.values()
        },
        "renderer_evidence": {
            "slices": [
                {
                    "identifier": target,
                    "available_drivers": ios[key],
                    "architecture": "arm64",
                    "minimum_os": "15.0",
                    "binary_sha256": hashlib.sha256(b"ios").hexdigest(),
                }
                for target, key in (("ios-arm64", "drivers"), ("ios-arm64-simulator", "simulator_drivers"))
            ]
        },
    }


class ReleaseAssetsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dest = self.root / "assets"
        self.dest.mkdir()
        env = mock.patch.dict(os.environ, {"LIBGODOT_IOS_SIMULATOR": "angle"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        for name in ("NOTICE", "NOTICE.toolchain"):
            (self.root / name).write_text(name)
        self.packages = {}
        self.aar = io.BytesIO()
        libraries = {}
        for variant in assets.VARIANTS:
            os.environ["LIBGODOT_AUDIO_VARIANT"] = variant
            android = "libgodot-android" + mobile_profile.suffix("android")
            ios = "libgodot-ios-xcframeworks" + mobile_profile.suffix("ios")
            for platform, name in (("android", android), ("ios", ios)):
                directory = self.root / name
                directory.mkdir()
                (directory / "artifacts-manifest.json").write_text("{}")
                self.packages[directory] = {
                    "version": {"version_major": 4, "version_minor": 8, "version_patch": 0, "version_status": "rc.1"},
                    "revisions": {},
                    "run": {},
                    "build_scripts_sha256": {},
                    "contract_sha256": {},
                    "maven_version": mobile_profile.maven_version("4.8.0.rc.1"),
                    "mobile_profiles": {platform: mobile_profile.profile(platform)},
                    "files": {},
                    **package_evidence(),
                }
            a = self.root / android
            i = self.root / ios
            (a / (android + ".zip")).write_bytes(b"maven")
            entries = {}
            for target in ("ios-arm64", "ios-arm64-simulator"):
                prefix = f"libgodot.xcframework/{target}/"
                entries[prefix + "libgodot.framework/libgodot"] = b"ios"
                entries[prefix + "dSYMs/libgodot.framework.dSYM/Contents/Resources/DWARF/libgodot"] = b"debug"
            archive(i / ("libgodot" + mobile_profile.suffix("ios") + ".xcframework.zip"), entries)
            for path in (a / "godot-cpp-android.zip", i / "libgodot-cpp.xcframework.zip"):
                archive(path, {"sdk/libgodot-cpp.a": b"cpp", "sdk/api.h": b"api"})
            for arch, abi in assets.ABIS.items():
                files = {f"{abi}/{name}": name.encode() for name in ("libgodot_android.so", "libc++_shared.so")}
                libraries.update({"jni/" + name: data for name, data in files.items()})
                archive(a / (arch + "-native-symbols.zip"), files)
        archive(self.aar, libraries)

    def native_tool(self, args, **kwargs):
        if args[1] == "--uuid":
            return "UUID: 11111111-1111-1111-1111-111111111111 (arm64)"
        if args[1] == "-h":
            return "Machine: " + ("AArch64" if args[-1].parent.name == "arm64-v8a" else "ARM")
        if args[1] == "-g":
            return ""
        return (
            "001 T libgodot_create_godot_instance_android\n002 T libgodot_destroy_godot_instance\n"
            "003 T Java_org_godotengine_godot_GodotLib_initialize\n"
        )

    def collect(self):
        with (
            mock.patch.object(assets.artifacts, "verify", side_effect=lambda d, s: self.packages[d]),
            mock.patch.object(assets, "maven_aar", return_value=self.aar.getvalue()),
            mock.patch.object(assets.subprocess, "check_output", side_effect=self.native_tool),
            mock.patch.object(assets, "build_id", side_effect=lambda tool, p: p.read_bytes()),
        ):
            assets.collect(self.root, self.dest, "4.8.0.rc.1", self.root)

    def test_four_packages_produce_eight_archives_and_sidecars(self):
        self.collect()
        index = json.loads((self.dest / "mobile-release.json").read_text())
        self.assertEqual(index["tag"], "4.8.0.rc.1")
        self.assertEqual(index["schema"], "libgodot-mobile-release/v1")
        self.assertEqual(len(index["archives"]), 8)
        self.assertEqual(len(list(self.dest.iterdir())), 12)
        self.assertEqual(index["variants"]["with-recording"]["maven_version"], "4.8.0.rc.1-with-recording")
        text = (self.dest / "THIRD_PARTY_NOTICES.txt").read_text()
        self.assertIn("xxHash Library", text)
        self.assertIn((Path(__file__).with_name("LICENSE")).read_text(), text)
        self.assertIn("Copyright 2018 The ANGLE Project Authors", text)
        for line in (self.dest / "SHA256SUMS").read_text().splitlines():
            digest, name = line.split("  ")
            self.assertEqual(assets.artifacts.digest(self.dest / name), digest)
        for variant in assets.VARIANTS:
            with zipfile.ZipFile(self.dest / f"libgodot-android-{variant}-native-symbols.zip") as symbols:
                self.assertEqual(len(symbols.namelist()), 4)
            profiles = index["variants"][variant]["mobile_profiles"]
            self.assertEqual(profiles["ios"]["archive"], f"libgodot-sim-angle-{variant}.xcframework.zip")
            self.assertEqual(profiles["ios"]["simulator_drivers"], ["opengl3", "opengl3_angle"])
            self.assertEqual(profiles["android"]["archive"], f"libgodot-android-{variant}.zip")
            for profile in profiles.values():
                self.assertEqual(profile["audio_input"], variant == "with-recording")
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
        self.packages[self.root / "libgodot-android-with-recording"]["maven_version"] = "4.8.0.rc.1"
        with self.assertRaisesRegex(ValueError, "Maven coordinate"):
            self.collect()

    def test_mismatched_dsym_rejected(self):
        with (
            mock.patch.object(
                self,
                "native_tool",
                side_effect=[
                    "UUID: 11111111-1111-1111-1111-111111111111 (arm64)",
                    "UUID: 22222222-2222-2222-2222-222222222222 (arm64)",
                ],
            ),
            self.assertRaisesRegex(ValueError, "dSYM UUID mismatch"),
        ):
            self.collect()

    def test_unresolved_sdl_rejected(self):
        tool = self.native_tool

        def unresolved(args, **kwargs):
            return " U _SDL_IsTablet" if args[1] == "-g" else tool(args, **kwargs)

        with mock.patch.object(self, "native_tool", side_effect=unresolved), self.assertRaisesRegex(ValueError, "SDL"):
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
        self.packages[self.root / "libgodot-android-with-recording"]["contract_sha256"] = {"wrong": "input"}
        with self.assertRaisesRegex(ValueError, "contract_sha256"):
            self.collect()

    def test_incompatible_bindings_rejected(self):
        archive(
            self.root / "libgodot-android-with-recording/godot-cpp-android.zip",
            {"sdk/api.h": b"wrong", "sdk/libgodot-cpp.a": b"cpp"},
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

    def test_eagl_excludes_simulator_addendum(self):
        os.environ["LIBGODOT_IOS_SIMULATOR"] = "eagl"
        self.assertNotIn("xxHash Library", assets.notices(self.root))


if __name__ == "__main__":
    unittest.main()

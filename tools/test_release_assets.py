"""Exercise manual upload staging without building native code."""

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
                }
            a = self.root / android
            i = self.root / ios
            (a / (android + ".zip")).write_bytes(b"maven")
            (i / ("libgodot" + mobile_profile.suffix("ios") + ".xcframework.zip")).write_bytes(b"ios")
            for path in (a / "godot-cpp-android.zip", i / "libgodot-cpp.xcframework.zip"):
                archive(path, {"sdk/libgodot-cpp.a": b"cpp", "sdk/api.h": b"api"})
            for arch, abi in assets.ABIS.items():
                files = {f"{abi}/{name}": name.encode() for name in ("libgodot_android.so", "libc++_shared.so")}
                libraries.update({"jni/" + name: data for name, data in files.items()})
                archive(a / (arch + "-native-symbols.zip"), files)
        archive(self.aar, libraries)

    def collect(self):
        with (
            mock.patch.object(assets.artifacts, "verify", side_effect=lambda d, s: self.packages[d]),
            mock.patch.object(assets, "maven_aar", return_value=self.aar.getvalue()),
            mock.patch.object(assets, "build_id", side_effect=lambda tool, p: p.read_bytes()),
        ):
            assets.collect(self.root, self.dest, True, "4.8.0.rc.1", self.root)

    def test_four_packages_produce_eight_archives_and_sidecars(self):
        self.collect()
        index = json.loads((self.dest / "mobile-release.json").read_text())
        self.assertEqual(index["tag"], "4.8.0.rc.1")
        self.assertEqual(len(index["files"]), 10)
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
            self.assertEqual((self.dest / f"libgodot-sim-angle-{variant}.xcframework.zip").read_bytes(), b"ios")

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

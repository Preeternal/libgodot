"""Regression checks for release selection, identities and binary evidence."""

import itertools
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import artifact_manifest
import release_set
from check_android_renderers import METHODS, driver_methods
from check_no_record import CAPTURE, PLAYBACK
from mobile_profile import flags, maven_version, profile, suffix
from test_ci_tools import fixture_manifest
from test_release_assets import package_evidence

ROOT = Path(__file__).resolve().parents[1]
BASE = "4.8.0.preeternal.1-rc.1"


class MobileProfileTest(unittest.TestCase):
    def test_release_combinations(self):
        versions = set()
        for platform, modern in (("android", "vulkan"), ("ios", "metal")):
            ids, suffixes = set(), set()
            for graphics, optimize, audio in itertools.product(
                    ("standard", "gles", modern), ("speed_trace", "size"), ("no-record", "with-recording")):
                options = {f"LIBGODOT_{platform.upper()}_GRAPHICS": graphics,
                           "LIBGODOT_OPTIMIZE": optimize, "LIBGODOT_AUDIO_VARIANT": audio}
                with self.subTest(options), mock.patch.dict(os.environ, options, clear=True):
                    selected = profile(platform)
                    ids.add(selected["id"])
                    suffixes.add(suffix(platform))
                    self.assertEqual(selected["audio_input"], audio == "with-recording")
                    args = dict(arg.split("=") for arg in flags(platform).split())
                    self.assertEqual(args["optimize"], optimize)
                    self.assertEqual(args["opengl3"], "no" if graphics == modern else "yes")
                    self.assertEqual(args[modern], "no" if graphics == "gles" else "yes")
                    self.assertEqual(args.get("rendering_device", "yes"), "no" if graphics == "gles" else "yes")
                    self.assertNotIn("optimize=", flags(platform, release=False))
                    if platform == "android":
                        self.assertEqual(args["lto"], "none")
                        versions.add(maven_version(BASE))
                    else:
                        self.assertEqual(args["lto"], "full")
                        self.assertEqual(args["vulkan"], "no")
                        self.assertIn("opengl3=yes vulkan=no metal=no", flags("ios", True))
                        self.assertIn("optimize=" + optimize, flags("ios", True))
                        self.assertEqual(maven_version(BASE), BASE + ("" if optimize == "speed_trace" else "-standard-size")
                                         + ("" if audio == "no-record" else "-with-recording"))
            self.assertEqual(len(ids), 12)
            self.assertEqual(len(suffixes), 12)
            self.assertIn("-no-record", suffixes)
            self.assertIn("-with-recording", suffixes)
        self.assertEqual(len(versions), 12)
        self.assertIn(BASE, versions)
        self.assertIn(BASE + "-with-recording", versions)

    def test_simulator_angle_does_not_change_device_or_android(self):
        ids, suffixes = set(), set()
        for graphics, optimize, audio in itertools.product(
                ("standard", "gles", "metal"), ("speed_trace", "size"), ("no-record", "with-recording")):
            options = {"LIBGODOT_IOS_GRAPHICS": graphics, "LIBGODOT_OPTIMIZE": optimize, "LIBGODOT_AUDIO_VARIANT": audio}
            with self.subTest(options), mock.patch.dict(os.environ, options, clear=True):
                device = artifact_manifest.profiles("ios-device")
                iphone = flags("ios")
                android = (profile("android"), flags("android"), maven_version(BASE))
                self.assertIn("angle=no", iphone)
                for backend in ("eagl", "angle"):
                    os.environ["LIBGODOT_IOS_SIMULATOR"] = backend
                    selected = profile("ios")
                    ids.add(selected["id"])
                    suffixes.add(suffix("ios"))
                    self.assertEqual(flags("ios"), iphone)
                    self.assertEqual(artifact_manifest.profiles("ios-device"), device)
                    self.assertEqual((profile("android"), flags("android"), maven_version(BASE)), android)
                    angle = backend == "angle"
                    self.assertEqual(selected["simulator_drivers"], ["opengl3", "opengl3_angle"] if angle else ["opengl3"])
                    self.assertIn("angle=yes" if angle else "angle=no", flags("ios", True))
                    self.assertIn("metal=no", flags("ios", True))
                    self.assertEqual("simulator_angle" in selected, angle)
        self.assertEqual(len(ids), 24)
        self.assertEqual(len(suffixes), 24)

    def test_release_set_rejects_mixed_contract_and_missing_archives(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {}, clear=True):
            root = Path(tmp)
            inputs = {}
            for variant in ("no-record", "with-recording"):
                directory = root / variant
                directory.mkdir()
                (directory / "artifacts-manifest.json").write_text("{}")
                names = [
                    f"libgodot-android-{variant}.zip",
                    f"libgodot-android-{variant}-native-symbols.zip",
                    f"libgodot-{variant}.xcframework.zip",
                ]
                if variant == "no-record":
                    names.extend(["godot-cpp-android.zip", "libgodot-cpp.xcframework.zip"])
                os.environ["LIBGODOT_AUDIO_VARIANT"] = variant
                inputs[directory] = {
                    "revisions": {},
                    "build_scripts_sha256": {},
                    "mobile_profiles": artifact_manifest.profiles("android-ios-local"),
                    "maven_version": maven_version(BASE),
                    **package_evidence(),
                    "version": {
                        "version_major": 4,
                        "version_minor": 8,
                        "version_patch": 0,
                        "version_status": "preeternal.1-rc.1",
                    },
                    "contract_sha256": {},
                    "files": {name: {} for name in names},
                }
            with mock.patch.object(release_set, "verify", side_effect=lambda directory, stage: inputs[directory]):
                index = release_set.release_index(root, BASE)
                self.assertEqual(len(index["archives"]), 8)
                ios = index["variants"]["with-recording"]["mobile_profiles"]["ios"]
                self.assertEqual(ios["archive"], "libgodot-with-recording.xcframework.zip")
                self.assertEqual(ios["simulator_drivers"], ["opengl3"])
                self.assertEqual(index["archives"][ios["bindings"]]["path"], "no-record/libgodot-cpp.xcframework.zip")
                inputs[directory]["contract_sha256"] = {"extension_api.json": "different"}
                with self.assertRaisesRegex(ValueError, "contract_sha256"):
                    release_set.release_index(root, BASE)
                inputs[directory]["contract_sha256"] = {}
                inputs[directory]["files"].popitem()
                with self.assertRaisesRegex(ValueError, "archive"):
                    release_set.release_index(root, BASE)

    def test_release_names_follow_graphics_optimization_and_audio(self):
        env = {"LIBGODOT_ANDROID_GRAPHICS": "gles", "LIBGODOT_OPTIMIZE": "size", "LIBGODOT_IOS_SIMULATOR": "angle"}
        with mock.patch.dict(os.environ, env, clear=True):
            for variant in release_set.VARIANTS:
                os.environ["LIBGODOT_AUDIO_VARIANT"] = variant
                manifest = {
                    "mobile_profiles": artifact_manifest.profiles("android-ios-local"),
                    "maven_version": maven_version(BASE),
                    **package_evidence(),
                }
                record = release_set.release_variant(manifest, manifest, BASE)
                profiles = record["mobile_profiles"]
                self.assertEqual(profiles["android"]["archive"], f"libgodot-android-gles-size-{variant}.zip")
                self.assertEqual(
                    profiles["ios"]["archive"], f"libgodot-standard-size-sim-angle-{variant}.xcframework.zip"
                )
                suffix = "" if variant == "no-record" else "-with-recording"
                self.assertEqual(record["maven_version"], BASE + "-gles-size" + suffix)

    def test_release_plan(self):
        env = {key: value for key, value in os.environ.items() if not key.startswith("LIBGODOT_")}
        env["GODOT_PUBLISH_VERSION"] = BASE

        def plan(*args, **options):
            return subprocess.run(
                [ROOT / "build_prebuilt_release.sh", "--plan", *args],
                check=False,
                capture_output=True,
                text=True,
                env={**env, **options},
            )

        result = plan("--both")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count("Destination:"), 2)
        self.assertIn(BASE + "-with-recording", result.stdout)
        self.assertIn(BASE + "\n", result.stdout)
        self.assertNotEqual(plan("--both", "--platform", "ios").returncode, 0)
        result = plan()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("release/no-record", result.stdout)
        result = plan("--platform", "android", LIBGODOT_ANDROID_GRAPHICS="gles", LIBGODOT_OPTIMIZE="size")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("release/android-gles-size-no-record", result.stdout)
        self.assertIn(BASE + "-gles-size", result.stdout)
        self.assertNotIn("iOS", result.stdout)
        result = plan("--platform", "ios", LIBGODOT_IOS_GRAPHICS="metal", LIBGODOT_AUDIO_VARIANT="with-recording")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("release/ios-metal-speed_trace-with-recording", result.stdout)
        self.assertNotIn("com.migeran", result.stdout)
        result = plan("--platform", "ios", LIBGODOT_IOS_SIMULATOR="angle")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("release/ios-sim-angle-no-record", result.stdout)
        self.assertIn("metal=yes angle=no", result.stdout)
        self.assertIn("metal=no angle=yes", result.stdout)
        for bad in (
            {"LIBGODOT_IOS_SIMULATOR": "metal"},
            {"LIBGODOT_ANDROID_GRAPHICS": "metal"},
            {"LIBGODOT_IOS_GRAPHICS": "angle"},
            {"LIBGODOT_OPTIMIZE": "fast"},
            {"LIBGODOT_AUDIO_VARIANT": "silent"},
            {"GODOT_PUBLISH_VERSION": BASE + "-gles-size"},
        ):
            with self.subTest(bad):
                self.assertNotEqual(plan(**bad).returncode, 0)

    def test_android_requires_embedded_window_and_driver(self):
        symbols = {name: "".join(f"0000 t {method}()\n" for method in methods) for name, methods in METHODS.items()}
        both = "".join(symbols.values())
        self.assertEqual(len(driver_methods(both, METHODS)), 4)
        for name, text in symbols.items():
            self.assertEqual(len(driver_methods(text, [name])), 2)
            for wrong in (both, text.replace(" t ", " U "), text.splitlines()[0]):
                with self.assertRaisesRegex(ValueError, name if wrong != both else "Unexpected"):
                    driver_methods(wrong, [name])

    def test_manifest_rejects_other_graphics_or_optimization(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(artifact_manifest, "revisions", return_value={}), \
                mock.patch.dict(os.environ, {"LIBGODOT_AUDIO_VARIANT": "with-recording"}, clear=True):
            path = Path(tmp)
            library = path / "armeabi-v7a/libgodot_android.so"
            library.parent.mkdir()
            library.write_bytes(b"\x7fELF" + b"\0".join(PLAYBACK["android"]) + CAPTURE["android"])
            manifest = fixture_manifest(path, "android-arm32")
            (path / "artifacts-manifest.json").write_text(json.dumps(manifest))
            artifact_manifest.verify(path)
            for option in ({"LIBGODOT_ANDROID_GRAPHICS": "gles"}, {"LIBGODOT_OPTIMIZE": "size"}):
                with mock.patch.dict(os.environ, option), self.assertRaisesRegex(ValueError, "mobile profiles"):
                    artifact_manifest.verify(path)


if __name__ == "__main__":
    unittest.main()

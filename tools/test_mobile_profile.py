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
from release_matrix import actions_matrix
from test_ci_tools import fixture_manifest

ROOT = Path(__file__).resolve().parents[1]
BASE = "4.8.0.preeternal.1-rc.1"


class MobileProfileTest(unittest.TestCase):
    def test_release_combinations(self):
        versions = set()
        for platform, modern in (("android", "vulkan"), ("ios", "metal")):
            ids, suffixes = set(), set()
            for graphics, optimize, audio in itertools.product(
                ("standard", "gles", modern), ("speed_trace", "size"), ("no-record", "with-recording")
            ):
                options = {
                    f"LIBGODOT_{platform.upper()}_GRAPHICS": graphics,
                    "LIBGODOT_OPTIMIZE": optimize,
                    "LIBGODOT_AUDIO_VARIANT": audio,
                }
                with self.subTest(options), mock.patch.dict(os.environ, options, clear=True):
                    selected = profile(platform)
                    ids.add(selected["id"])
                    suffixes.add(suffix(platform))
                    self.assertEqual(selected["audio_input"], audio == "with-recording")
                    args = dict(arg.split("=") for arg in flags(platform).split())
                    self.assertEqual(args["deprecated"], "yes")
                    self.assertIn("deprecated=yes", flags(platform, release=False).split())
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
                        self.assertIn("deprecated=yes", flags("ios", True).split())
                        self.assertIn("optimize=" + optimize, flags("ios", True))
                        self.assertEqual(
                            maven_version(BASE),
                            BASE
                            + ("" if optimize == "speed_trace" else "-standard-size")
                            + ("" if audio == "no-record" else "-with-recording"),
                        )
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
            ("standard", "gles", "metal"), ("speed_trace", "size"), ("no-record", "with-recording")
        ):
            options = {
                "LIBGODOT_IOS_GRAPHICS": graphics,
                "LIBGODOT_OPTIMIZE": optimize,
                "LIBGODOT_AUDIO_VARIANT": audio,
            }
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
                    self.assertEqual(
                        selected["simulator_drivers"], ["opengl3", "opengl3_angle"] if angle else ["opengl3"]
                    )
                    self.assertIn("angle=yes" if angle else "angle=no", flags("ios", True))
                    self.assertIn("metal=no", flags("ios", True))
                    self.assertEqual("simulator_angle" in selected, angle)
        self.assertEqual(len(ids), 24)
        self.assertEqual(len(suffixes), 24)

    def test_release_layout_and_ci_matrix(self):
        expected = {
            ("android", "standard", "speed_trace"),
            ("android", "gles", "speed_trace"),
            ("android", "gles", "size"),
            ("ios", "standard", "speed_trace"),
            ("ios", "gles", "speed_trace"),
            ("ios", "standard", "size"),
        }
        env = {
            "LIBGODOT_IOS_SIMULATOR": "eagl",
            "LIBGODOT_ANDROID_GRAPHICS": "vulkan",
            "LIBGODOT_IOS_GRAPHICS": "metal",
            "LIBGODOT_OPTIMIZE": "size",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            index = release_set.layout(BASE)
            self.assertEqual(dict(os.environ), env)
            builds = actions_matrix("both")["include"]
            self.assertEqual(len(builds), 12)
            self.assertEqual(len(index["variants"]), 10)
            self.assertEqual(len(index["archives"]), 20)
            for audio in ("no-record", "with-recording"):
                selected = {(b["platform"], b["graphics"], b["optimize"]) for b in builds if b["audio"] == audio}
                self.assertEqual(selected, expected)
                self.assertTrue(all(b["simulator"] == "angle" for b in builds))
                row = index["variants"][audio]
                self.assertEqual(set(row["mobile_profiles"]), {"android", "ios"})
                for platform, graphics, optimize in expected:
                    identifier = (
                        f"{platform}-{graphics}-{optimize}" + ("-sim-angle" if platform == "ios" else "") + "-" + audio
                    )
                    standard = graphics == "standard" and optimize == "speed_trace"
                    item = row if standard else index["variants"][identifier]
                    if not standard:
                        self.assertEqual(set(item["mobile_profiles"]), {platform})
                    current = item["mobile_profiles"][platform]
                    self.assertEqual(current["id"], identifier)
                    self.assertEqual(current["audio_input"], audio == "with-recording")
                    self.assertEqual(current["graphics"], graphics)
                    self.assertEqual(current["optimize"], optimize)
                    suffix = "" if standard else f"-{graphics}-{optimize}"
                    if platform == "android":
                        self.assertEqual(current["archive"], f"libgodot-android{suffix}-{audio}.zip")
                        self.assertEqual(
                            item["maven_version"], BASE + suffix + ("" if audio == "no-record" else "-with-recording")
                        )
                    else:
                        self.assertEqual(current["archive"], f"libgodot{suffix}-sim-angle-{audio}.xcframework.zip")
                        self.assertEqual(current["simulator_drivers"], ["opengl3", "opengl3_angle"])
                        if graphics == "gles":
                            self.assertEqual(current["drivers"], ["opengl3"])
                            self.assertFalse(current["rendering_device"])
                        if not standard:
                            self.assertNotIn("maven_version", item)
                single = actions_matrix(audio)["include"]
                self.assertEqual([b["graphics"] for b in single], ["vulkan", "metal"])
                self.assertTrue(all(b["optimize"] == "size" and b["simulator"] == "eagl" for b in single))

    def test_first_rc_notes_cover_every_engine_and_binding(self):
        notes = (ROOT / "releases" / (BASE + ".md")).read_text()
        for name in release_set.layout(BASE)["archives"]:
            if not name.endswith("-native-symbols.zip"):
                self.assertIn(f"`{name}`", notes)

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
        self.assertEqual(result.stdout.count("Destination:"), 12)
        locations = {line for line in result.stdout.splitlines() if line.startswith("Destination:")}
        self.assertEqual(len(locations), 12)
        self.assertEqual(result.stdout.count("metal=no angle=yes"), 6)
        self.assertEqual(result.stdout.count("metal=no angle=no rendering_device=no optimize=speed_trace"), 2)
        versions = {line for line in result.stdout.splitlines() if line.startswith("com.migeran")}
        self.assertEqual(len(versions), 6)
        for row in release_set.layout(BASE)["variants"].values():
            for config in row["mobile_profiles"].values():
                self.assertEqual(result.stdout.count('"id": "' + config["id"] + '"'), 1)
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
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(artifact_manifest, "revisions", return_value={}),
            mock.patch.dict(os.environ, {"LIBGODOT_AUDIO_VARIANT": "with-recording"}, clear=True),
        ):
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

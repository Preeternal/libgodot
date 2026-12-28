#!/usr/bin/env python3
"""Regression checks for the package include closure and artifact integrity gates."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import artifact_manifest
from stage_public_headers import stage_headers
from engine_config import ndk_version


ROOT = Path(__file__).resolve().parents[1]


def fixture_manifest(directory, stage):
    for name in artifact_manifest.CONTRACT:
        (directory / name).write_text(json.dumps({"header": {"fixture": name}}))
    variant = artifact_manifest.audio_variant(stage)
    return {"profile": stage, "revisions": {}, "run": {}, "files": artifact_manifest.inventory(directory),
            "audio_variant": variant, "mobile_profiles": artifact_manifest.profiles(stage),
            "version": {"fixture": "extension_api.json"},
            "audio_capabilities": {"playback": True, "microphone_capture": variant != "no-record"},
            "build_scripts_sha256": artifact_manifest.hashes(ROOT, artifact_manifest.SCRIPTS),
            "contract_sha256": artifact_manifest.hashes(directory, artifact_manifest.CONTRACT)}


class ArtifactsTest(unittest.TestCase):
    def test_ios_packaging_requires_sdl_and_metal_before_framework_build(self):
        # Exercise the packaging script with a real validator and inert native tools.
        # No compiler, SCons or xcodebuild is executed by this fixture.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copy2(ROOT / "build_libgodot_xcframework.sh", root)
            (root / "tools").mkdir()
            shutil.copy2(ROOT / "tools/mobile_profile.py", root / "tools")
            shutil.copy2(ROOT / "tools/check_ios_renderers.py", root / "tools")
            checker = root / "godot/tests/libgodot/check_library.py"
            checker.parent.mkdir(parents=True)
            shutil.copy2(ROOT / "godot/tests/libgodot/check_library.py", checker)
            archive = root / "godot/bin/libgodot.ios.template_release.arm64.a"
            archive.parent.mkdir(parents=True)
            archive.write_bytes(b"archive fixture; nm output is supplied below")
            for name in ("build/gdextension/gdextension_interface.h",
                         "godot/core/extension/libgodot.h",
                         "libgodot_framework/libgodot/placeholder"):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("/* fixture */\n")
            commands = root / "commands"
            commands.mkdir()
            scripts = {
                "uname": "echo Darwin\n",
                "sysctl": "echo 2\n",
                "git": "echo " + "a" * 40 + "\n",
                "nm": 'if [ "$1" = -g ]; then cat "$SDL_TEST_SYMBOLS"; else grep -v " U " "$SDL_TEST_SYMBOLS"; fi\n',
                "lipo": 'echo arm64\n',
                "xcodebuild": 'echo "$@" > "$SDL_TEST_LINK_MARKER"\nexit 77\n',
                # macOS uses sed -i ''; header rewriting is unrelated to this gate.
                "sed": "exit 0\n",
            }
            for name, body in scripts.items():
                path = commands / name
                path.write_text("#!/bin/sh\n" + body)
                path.chmod(0o755)
            symbols = root / "symbols.txt"
            marker = root / "framework-link-invoked"
            env = dict(os.environ, LIBGODOT_IOS_GRAPHICS="standard", LIBGODOT_IOS_SIMULATOR="eagl", PATH=str(commands) + os.pathsep + os.environ["PATH"],
                       SDL_TEST_SYMBOLS=str(symbols), SDL_TEST_LINK_MARKER=str(marker),
                       LIBGODOT_AUDIO_VARIANT="with-recording")
            exports = ("0000 T _libgodot_create_godot_instance\n"
                       "0001 T _libgodot_create_godot_instance_with_logger\n"
                       "0002 T _libgodot_destroy_godot_instance\n")
            metal = "0000 T __ZN26RenderingDeviceDriverMetal10initializeEv\n"
            metal += "0000 T __ZN27RenderingContextDriverMetal10initializeEv\n"
            gl = "0000 T __ZN14GLManagerApple10initializeEv\n0000 T __ZN15RasterizerGLES310initializeEv\n"
            sdl = ("SDL_IsTablet", "SDL_IsTV", "SDL_IsIPad", "SDL_IsAppleTV")

            def package(option):
                return subprocess.run(["/bin/bash", str(root / "build_libgodot_xcframework.sh"),
                                       "--target", "template_release", option],
                                      env=env, capture_output=True, text=True)

            for missing, have_metal in ((("SDL_IsIPad", "SDL_IsAppleTV"), True),
                                        (("SDL_IsAppleTV",), True), ((), False), ((), True)):
                with self.subTest(missing=missing, have_metal=have_metal):
                    marker.unlink(missing_ok=True)
                    symbols.write_text(exports + gl + (metal if have_metal else "") + "".join(
                        f"{' U' if name in missing else '0000 T'} _{name}\n" for name in sdl))
                    result = package("--no-sim")
                    if missing or not have_metal:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn("Missing defined iOS SDL symbols" if missing else
                                      "Missing defined metal driver methods", result.stderr)
                        self.assertFalse(marker.exists(), "Invalid archive reached framework build")
                    else:
                        self.assertEqual(result.returncode, 77, result.stdout + result.stderr)
                        self.assertTrue(marker.exists(), "Valid fixture did not reach the link step")
                        self.assertNotIn("libaccesskit.a", marker.read_text())

            simulator = archive.with_suffix(".simulator.a")
            simulator.write_bytes(archive.read_bytes())
            providers = "".join(f"0000 T _{name}\n" for name in sdl)
            for option, identifier in (("--no-sim", "ios-arm64"), ("--no-target", "ios-arm64-simulator")):
                with self.subTest(accesskit=identifier):
                    symbols.write_text(exports + (metal if option == "--no-sim" else "") + gl + providers + " U _accesskit_tree_update_set_tree_info\n")
                    marker.unlink(missing_ok=True)
                    result = package(option)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("Missing AccessKit", result.stderr)
                    self.assertFalse(marker.exists())
                    library = (archive.parent / "build_deps/accesskit/lib/ios/AccessKit.xcframework"
                               / identifier / "libaccesskit.a")
                    library.parent.mkdir(parents=True)
                    library.write_bytes(b"fixture")
                    result = package(option)
                    self.assertEqual(result.returncode, 77, result.stdout + result.stderr)
                    self.assertIn('OTHER_LDFLAGS=$(inherited) "', marker.read_text())
                    self.assertIn(f'/{identifier}/libaccesskit.a"', marker.read_text())

    def test_elf_alignment_uses_abi_specific_minimum(self):
        for arch, alignment, expected in (("arm32", 4096, 0), ("arm32", 16384, 0),
                                           ("arm32", 2048, 1), ("arm64", 4096, 1),
                                           ("arm64", 16384, 0), ("arm64", 65536, 0)):
            with self.subTest(arch=arch, alignment=alignment), tempfile.TemporaryDirectory() as tmp:
                headers = Path(tmp) / "program-headers.txt"
                headers.write_text(f"  LOAD 0x0 0x0 0x0 0x100 0x100 R E {alignment:#x}\n" * 3)
                result = subprocess.run([sys.executable, str(ROOT / "tools/check_elf_alignment.py"),
                                         str(headers), "--arch", arch], capture_output=True, text=True)
                self.assertEqual(result.returncode, expected, result.stdout + result.stderr)

    def test_elf_alignment_rejects_missing_load_segments(self):
        with tempfile.TemporaryDirectory() as tmp:
            headers = Path(tmp) / "program-headers.txt"
            headers.write_text("Type Offset VirtAddr PhysAddr FileSiz MemSiz Flg Align\n")
            for arch in ("arm32", "arm64"):
                result = subprocess.run([sys.executable, str(ROOT / "tools/check_elf_alignment.py"),
                                         str(headers), "--arch", arch], capture_output=True)
                self.assertEqual(result.returncode, 1)

    def test_elf_alignment_requires_explicit_supported_architecture(self):
        for arguments in ([], ["--arch", "unknown"]):
            result = subprocess.run([sys.executable, str(ROOT / "tools/check_elf_alignment.py"),
                                     "unused.txt", *arguments], capture_output=True)
            self.assertEqual(result.returncode, 2)

    def test_ndk_query_does_not_import_engine_dependencies(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = Path(tmp)
            source = engine / "platform/android"
            source.mkdir(parents=True)
            (source / "detect.py").write_text('import nonexistent_engine_module\ndef get_ndk_version():\n    return "29.0.14206865"\n')
            self.assertEqual(ndk_version(engine), "29.0.14206865")
        self.assertRegex(ndk_version(ROOT / "godot"), r"^\d+\.\d+\.\d+$")

    def test_inventory_retains_both_abis_and_rejects_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for abi, value in (("arm64-v8a", b"arm64"), ("armeabi-v7a", b"arm32")):
                (directory / abi).mkdir()
                (directory / abi / "libgodot_android.so").write_bytes(value)
            data = fixture_manifest(directory, "host")
            manifest = directory / "artifacts-manifest.json"
            manifest.write_text(json.dumps(data))
            with mock.patch.object(artifact_manifest, "revisions", return_value=data["revisions"]), \
                    mock.patch.dict(os.environ, {}, clear=True):
                self.assertEqual(len(artifact_manifest.verify(directory)["files"]), 2 + len(artifact_manifest.CONTRACT))
                (directory / "arm64-v8a/libgodot_android.so").write_bytes(b"arm32")
                with self.assertRaisesRegex(ValueError, "inventory/digests"):
                    artifact_manifest.verify(directory)

    def test_stale_contract_scripts_and_wrong_stage(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(artifact_manifest, "revisions", return_value={}), \
                mock.patch.dict(os.environ, {}, clear=True):
            directory = Path(tmp)
            path = directory / "artifacts-manifest.json"
            for field in ("contract_sha256", "build_scripts_sha256"):
                data = fixture_manifest(directory, "host")
                data[field][next(iter(data[field]))] = "stale"
                path.write_text(json.dumps(data))
                with self.assertRaisesRegex(ValueError, "hashes"):
                    artifact_manifest.verify(directory)
            with self.assertRaisesRegex(ValueError, "stage"):
                artifact_manifest.verify(directory, "android-arm64")

    def test_unknown_generator_metadata_requires_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "api.json"
            result = Path(tmp) / "generated.json"
            source.write_text(json.dumps({"arguments": [{"meta": "new_annotation"}]}))
            ran = subprocess.run([sys.executable, ROOT / "tools/prepare_godotcpp_api.py", source, result],
                                 text=True, capture_output=True)
            self.assertNotEqual(ran.returncode, 0)
            self.assertIn("new_annotation", ran.stderr)
            self.assertFalse(result.exists())

    def test_reject_dirty_or_unpinned_source(self):
        for outputs, reason in [
            (["sdk", "engine", "cpp", "other"], "gitlink"),
            (["sdk", "engine", "cpp", "engine", "?? local.cpp"], "godot"),
            (["sdk", "engine", "cpp", "engine", "", "cpp", "M source.cpp"], "godot-cpp"),
            (["sdk", "engine", "cpp", "engine", "", "cpp", "", "M tools"], "LibGodot"),
        ]:
            with mock.patch.object(artifact_manifest, "command", side_effect=outputs), self.assertRaisesRegex(ValueError, reason):
                artifact_manifest.revisions()

    def test_rejects_other_engine_and_other_ci_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            data = {"revisions": {"godot": "old"}, "run": {"GITHUB_RUN_ID": "old"}, "files": {}}
            (directory / "artifacts-manifest.json").write_text(json.dumps(data))
            with mock.patch.object(artifact_manifest, "revisions", return_value={"godot": "new"}):
                with self.assertRaisesRegex(ValueError, "revisions"):
                    artifact_manifest.verify(directory)
            with mock.patch.object(artifact_manifest, "revisions", return_value=data["revisions"]), \
                    mock.patch.dict(os.environ, {"GITHUB_RUN_ID": "new"}):
                with self.assertRaisesRegex(ValueError, "run/attempt"):
                    artifact_manifest.verify(directory)

    def test_android_headers_are_self_contained(self):
        # Host syntax only; a tiny JNI declaration fixture does not emulate an Android build.
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            stage_headers(ROOT / "godot", ROOT / "libgodot_framework/libgodot/gdextension_interface.h", output, True)
            (output / "jni.h").write_text("typedef struct JNIEnv JNIEnv;\ntypedef void *jobject;\n")
            for compiler, language in (("clang", "c"), ("clang++", "c++")):
                subprocess.run([compiler, "-I", str(output), "-Wall", "-Wextra", "-Werror",
                                "-x", language, "-fsyntax-only", "-"],
                               input="#include <libgodot_android.h>\n", text=True, check=True)


if __name__ == "__main__":
    unittest.main()

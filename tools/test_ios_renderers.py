#!/usr/bin/env python3
"""Regression checks for the iOS device/Simulator renderer contract."""

from pathlib import Path
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

import ios_angle
from check_ios_renderers import build_version, driver_symbols, xcframework_record

ROOT = Path(__file__).resolve().parents[1]


METAL = ("0000 T __ZN26RenderingDeviceDriverMetal10initializeEv\n"
         "0001 T __ZN27RenderingContextDriverMetal10initializeEv\n")
GL = ("0000 t __ZN14GLManagerApple10initializeEv\n"
      "0001 T __ZN15RasterizerGLES310initializeEv\n")
GL_48 = ("0000 t __ZN24DisplayServerEmbeddedIOS22gl_window_make_currentEi\n"
         "0001 T __ZN15RasterizerGLES310initializeEv\n")
EXPORTS = ("0000 T _libgodot_create_godot_instance\n"
           "0001 T _libgodot_create_godot_instance_with_logger\n"
           "0002 T _libgodot_destroy_godot_instance\n")


class IosRendererTest(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(os.environ, LIBGODOT_IOS_GRAPHICS="standard", LIBGODOT_IOS_SIMULATOR="eagl")
        patch.start()
        self.addCleanup(patch.stop)

    def test_angle_dependency_requires_pinned_simulator_archives(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            path = directory / "angle.zip"
            with self.assertRaisesRegex(ValueError, "Missing"):
                ios_angle.stage(path, directory)
            path.write_bytes(b"other release")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                ios_angle.stage(path, directory)
            with mock.patch("ios_angle.verify"):
                for missing in ios_angle.LIBRARIES:
                    with zipfile.ZipFile(path, "w") as package:
                        for name in ios_angle.LIBRARIES - {missing}:
                            package.writestr(name, b"fixture")
                    with self.assertRaisesRegex(ValueError, "Expected only"):
                        ios_angle.stage(path, directory)
                with zipfile.ZipFile(path, "w") as package:
                    for name in ios_angle.LIBRARIES:
                        package.writestr(name, b"fixture")
                for arch, platform in (("x86_64", "7"), ("arm64", "2"), ("arm64", "7\n platform 2")):
                    with mock.patch("ios_angle.subprocess.check_output", side_effect=[arch, " platform " + platform]), \
                            self.assertRaisesRegex(ValueError, "Expected arm64"):
                        ios_angle.stage(path, directory)

    def test_angle_requires_window_and_both_glad_loaders(self):
        methods = ["_initialize_egl", "_attach_window", "_detach_window", "gl_window_make_current", "swap_buffers"]
        angle = "".join(f"0000 T __ZN29DisplayServerEmbeddedIOSANGLE{len(m)}{m}Ev\n" for m in methods)
        loaders = "0000 T _gladLoadGLES2\n0001 T _gladLoadGLES2UserPtr\n"
        with self.assertRaisesRegex(ValueError, "Unexpected ANGLE"):
            driver_symbols(GL_48 + angle + loaders, "simulator")
        with mock.patch.dict(os.environ, LIBGODOT_IOS_SIMULATOR="angle"):
            self.assertIn("DisplayServerEmbeddedIOSANGLE", driver_symbols(GL_48 + angle + loaders, "simulator"))
            for wrong in (GL_48, GL_48 + angle, GL_48 + loaders, GL_48 + angle.replace(" T ", " U ") + loaders):
                with self.assertRaisesRegex(ValueError, "Missing"):
                    driver_symbols(wrong, "simulator")
            with self.assertRaisesRegex(ValueError, "Unexpected ANGLE"):
                driver_symbols(METAL + GL_48 + angle + loaders, "device")

    def test_device_profiles_do_not_change_the_simulator(self):
        for profile, expected, wrong in (("gles", GL_48, METAL), ("metal", METAL, GL_48)):
            with mock.patch.dict(os.environ, LIBGODOT_IOS_GRAPHICS=profile):
                self.assertEqual(len(driver_symbols(expected, "device")), 2)
                self.assertEqual(len(driver_symbols(GL_48, "simulator")), 2)
                with self.assertRaises(ValueError):
                    driver_symbols(wrong, "device")
                with self.assertRaisesRegex(ValueError, "Unexpected"):
                    driver_symbols(METAL + GL_48, "device")
                with self.assertRaisesRegex(ValueError, "Unexpected"):
                    driver_symbols(METAL + GL_48, "simulator")

    def test_build_script_requests_the_renderer_for_each_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copy2(ROOT / "build_libgodot.sh", root)
            (root / "godot").mkdir()
            (root / "godot/SConstruct").write_text('opts.Add(BoolVariable("audio_input", "Capture", True))\n')
            (root / "tools").mkdir()
            shutil.copy2(ROOT / "tools/mobile_profile.py", root / "tools")
            shutil.copy2(ROOT / "tools/check_no_record.py", root / "tools")
            headers = root / "build/gdextension"
            headers.mkdir(parents=True)
            (headers / "extension_api.json").write_text("{}\n")
            (headers / "gdextension_interface.h").write_text("/* fixture */\n")
            commands = root / "commands"
            commands.mkdir()
            for name, body in {"uname": 'case "$1" in -s) echo Darwin;; *) echo arm64;; esac\n',
                               "sysctl": "echo 2\n",
                               "nm": "printf '%s\\n' ' U _AudioOutputUnitStart' ' U _AudioUnitInitialize'\n"}.items():
                path = commands / name
                path.write_text("#!/bin/sh\n" + body)
                path.chmod(0o755)
            scons = commands / "scons"
            scons.write_text(f"#!{sys.executable}\nimport json,os,sys\n"
                             "from pathlib import Path\n"
                             "open(os.environ['TEST_SCONS_ARGS'], 'w').write(json.dumps(sys.argv[1:]))\n"
                             "suffix='.simulator' if 'ios_simulator=true' in sys.argv else ''\n"
                             "p=Path('bin')/('libgodot.ios.template_release.arm64'+suffix+'.a')\n"
                             "p.parent.mkdir(exist_ok=True)\n"
                             "p.write_bytes(b'!<arch>\\n_AudioOutputUnitStart\\0_AudioUnitInitialize\\0')\n")
            scons.chmod(0o755)
            log = root / "scons-arguments.json"
            env = dict(os.environ, LIBGODOT_IOS_GRAPHICS="standard", PATH=str(commands) + os.pathsep + os.environ["PATH"],
                       TEST_SCONS_ARGS=str(log), LIBGODOT_AUDIO_VARIANT="no-record")
            detect = root / "godot/platform/ios/detect.py"
            detect.parent.mkdir(parents=True)
            detect.write_text("ANGLE_ENABLED")
            for simulator, recording, backend in (
                    (False, False, "eagl"), (True, False, "eagl"), (False, True, "eagl"), (True, True, "eagl"),
                    (False, False, "angle"), (True, True, "angle"), (True, False, "angle")):
                env["LIBGODOT_IOS_SIMULATOR"] = backend
                args = ["/bin/bash", str(root / "build_libgodot.sh"), "--no-host", "--target", "ios",
                        "--target-arch", "arm64", "--release"] + (["--simulator"] if simulator else []) + (["--with-recording"] if recording else [])
                result = subprocess.run(args, env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                flags = json.loads(log.read_text())
                self.assertIn("metal=no" if simulator else "metal=yes", flags)
                self.assertNotIn("metal=yes" if simulator else "metal=no", flags)
                self.assertIn("disable_path_overrides=no", flags)
                self.assertIn("opengl3=yes", flags)
                self.assertIn("vulkan=no", flags)
                self.assertIn("angle=yes" if simulator and backend == "angle" else "angle=no", flags)
                self.assertIn("audio_input=yes" if recording else "audio_input=no", flags)
                if not recording:
                    manifest = root / f"build/audio-audits/ios-template_release-arm64-{int(simulator)}-no-record-audit.json"
                    name = json.loads(manifest.read_text())["libraries"][0]["name"]
                    self.assertEqual(name, "libgodot.ios.template_release.arm64" + (".simulator" if simulator else "") + ".a")

            # An old pin accepts the generic angle flag but lacks iOS support.
            detect.write_text("")
            log.unlink()
            result = subprocess.run(args, env=env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("engine pin", result.stderr)
            self.assertFalse(log.exists())

    def test_requires_defined_methods_of_both_driver_classes(self):
        self.assertEqual(len(driver_symbols(METAL + GL_48, "device")), 4)
        self.assertEqual(len(driver_symbols(GL, "simulator")), 2)
        self.assertIn("DisplayServerEmbeddedIOS", driver_symbols(GL_48, "simulator"))
        with self.assertRaisesRegex(ValueError, "window binding"):
            driver_symbols(GL_48.replace("22gl_window_make_current", "12swap_buffers"), "simulator")
        for slice_name, good in (("device", METAL), ("simulator", GL), ("simulator", GL_48)):
            for symbols in ("", good.replace(" T ", " U ").replace(" t ", " U "),
                            good.replace(" T ", " V ").replace(" t ", " V "), good.splitlines()[0]):
                with self.subTest(slice=slice_name, symbols=symbols), self.assertRaisesRegex(ValueError, "Missing defined"):
                    driver_symbols(symbols, slice_name)
        with self.assertRaises(ValueError):
            driver_symbols(METAL, "simulator")

    def test_rejects_wrong_platform_or_missing_deployment_metadata(self):
        for slice_name, platform in (("device", "2"), ("simulator", "7")):
            data = f"      cmd LC_BUILD_VERSION\n platform {platform}\n minos 15.0\n sdk 26.5\n"
            self.assertEqual(build_version(data, slice_name), "15.0")
            with self.assertRaisesRegex(ValueError, "platform/deployment"):
                build_version(data, "device" if slice_name == "simulator" else "simulator")
            with self.assertRaises(ValueError):
                build_version(data.replace(" minos 15.0\n", ""), slice_name)

    def test_final_package_checks_each_slice_and_retains_runtime_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            libraries = []
            for identifier, variant in (("ios-arm64", None), ("ios-arm64-simulator", "simulator")):
                framework = directory / identifier / "libgodot.framework"
                framework.mkdir(parents=True)
                (framework / "libgodot").write_bytes(identifier.encode())
                entry = {"LibraryIdentifier": identifier, "LibraryPath": "libgodot.framework",
                         "SupportedPlatform": "ios", "SupportedArchitectures": ["arm64"]}
                if variant:
                    entry["SupportedPlatformVariant"] = variant
                libraries.append(entry)
            info = directory / "Info.plist"
            info.write_bytes(plistlib.dumps({"AvailableLibraries": libraries}))
            bad_symbols = False
            minimum = "15.0"
            bad_platform = False
            bad_dependencies = False
            exports = EXPORTS
            device_symbols = METAL
            gl_types = "14GLManagerApple\n15RasterizerGLES3\n"
            gl_import = "_glGetError"
            angle_types = ""
            angle_imports = ""

            def command(*args):
                simulator = "simulator" in args[-1]
                if args[0] == "lipo":
                    return "arm64\n"
                if args[0] == "nm":
                    if "-u" in args:
                        if simulator and angle_imports:
                            return angle_imports
                        return f"_OBJC_CLASS_$_EAGLContext\n_OBJC_CLASS_$_CAEAGLLayer\n{gl_import}\n"
                    return exports + (GL if simulator else device_symbols)
                if args[0] == "strings":
                    return "" if bad_symbols and not simulator else gl_types + (angle_types if simulator else "")
                if args[-2] == "-l":
                    platform = "2" if bad_platform or not simulator else "7"
                    return f"cmd LC_BUILD_VERSION\n platform {platform}\n minos {minimum}\n sdk 26.5\n"
                return ("" if bad_dependencies else
                        "/System/Library/Frameworks/Metal.framework/Metal\n"
                        "/System/Library/Frameworks/OpenGLES.framework/OpenGLES\n"
                        "/System/Library/Frameworks/QuartzCore.framework/QuartzCore\n")

            with mock.patch("check_ios_renderers.command", side_effect=command):
                result = xcframework_record(directory)
                self.assertEqual({row["slice"] for row in result["slices"]}, {"device", "simulator"})
                self.assertTrue(all(row["minimum_os"] == "15.0" for row in result["slices"]))
                self.assertTrue(all(row["runtime"] == "UNVERIFIED" for row in result["slices"]))
                for line in EXPORTS.splitlines():
                    name = line.split()[-1]
                    exports = EXPORTS.replace(line, " U " + name)
                    with self.subTest(name=name), self.assertRaisesRegex(ValueError, "Missing LibGodot exports.*" + name):
                        xcframework_record(directory)
                exports = EXPORTS
                gl_types = "24DisplayServerEmbeddedIOS\n15RasterizerGLES3\n"
                with self.assertRaisesRegex(ValueError, "Missing EAGL"):
                    xcframework_record(directory)
                gl_import = "_glCheckFramebufferStatus"
                self.assertEqual(len(xcframework_record(directory)["slices"]), 2)
                with mock.patch.dict(os.environ, LIBGODOT_IOS_SIMULATOR="angle"):
                    with self.assertRaisesRegex(ValueError, "ANGLE Metal"):
                        xcframework_record(directory)
                    angle_types = ("29DisplayServerEmbeddedIOSANGLE\nANGLE Metal Renderer\neglCreateWindowSurface\n"
                                   "eglSwapBuffers\n/System/Library/Frameworks/OpenGLES.framework/OpenGLES\n")
                    angle_imports = ("_OBJC_CLASS_$_EAGLContext _OBJC_CLASS_$_CAEAGLLayer _OBJC_CLASS_$_CAMetalLayer "
                                     "_MTLCreateSystemDefaultDevice _dlopen _dlsym")
                    result = xcframework_record(directory)
                    self.assertIn("angle_metal", result["slices"][1]["compiled_evidence"])
                    for wrong in (" _eglSwapBuffers", " _glCheckFramebufferStatus"):
                        angle_imports += wrong
                        with self.assertRaises(ValueError):
                            xcframework_record(directory)
                        angle_imports = angle_imports.removesuffix(wrong)
                    gl_types += angle_types
                    with self.assertRaisesRegex(ValueError, "Unexpected ANGLE"):
                        xcframework_record(directory)
                    gl_types = gl_types.removesuffix(angle_types)
                angle_types = angle_imports = ""
                info.write_bytes(plistlib.dumps({"AvailableLibraries": libraries + libraries[1:]}))
                with self.assertRaisesRegex(ValueError, "Duplicate"):
                    xcframework_record(directory)
                info.write_bytes(plistlib.dumps({"AvailableLibraries": libraries}))
                with mock.patch.dict(os.environ, LIBGODOT_IOS_GRAPHICS="gles"):
                    with self.assertRaisesRegex(ValueError, "Unexpected metal"):
                        xcframework_record(directory)
                    device_symbols = GL_48
                    self.assertEqual(len(xcframework_record(directory)["slices"]), 2)
                    device_symbols = METAL
                with mock.patch.dict(os.environ, LIBGODOT_IOS_GRAPHICS="metal"):
                    with self.assertRaisesRegex(ValueError, "Unexpected compiled GL"):
                        xcframework_record(directory)
                    bad_symbols = True
                    self.assertEqual(len(xcframework_record(directory)["slices"]), 2)
                bad_symbols = True
                with self.assertRaisesRegex(ValueError, "Missing compiled GL"):
                    xcframework_record(directory)
                bad_symbols = False
                minimum = "16.0"
                with self.assertRaisesRegex(ValueError, "deployment target"):
                    xcframework_record(directory)
                minimum = "15.0"
                bad_platform = True
                with self.assertRaisesRegex(ValueError, "platform/deployment"):
                    xcframework_record(directory)
                bad_platform = False
                bad_dependencies = True
                with self.assertRaisesRegex(ValueError, "linked Metal/QuartzCore"):
                    xcframework_record(directory)
                bad_dependencies = False
                info.write_bytes(plistlib.dumps({"AvailableLibraries": libraries[:1]}))
                with self.assertRaisesRegex(ValueError, "requires slices"):
                    xcframework_record(directory)
                self.assertEqual(len(xcframework_record(directory, ("device",))["slices"]), 1)


if __name__ == "__main__":
    unittest.main()

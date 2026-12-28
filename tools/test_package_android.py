#!/usr/bin/env python3
"""Check the release packaging contract with a simulated Gradle publication."""

import io
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile

import package_android
from check_no_record import maven_aar


class AndroidPackageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / "release/sdk.zip"
        self.version = "4.8.0.preeternal.1-rc.1"
        self.group = "com.migeran.libgodot"
        self.abis = ["arm64-v8a", "armeabi-v7a"]
        self.extra_bytes = b""

    def publish(self, args, *, cwd, check, env):
        self.assertTrue(check)
        self.assertEqual(cwd, self.root / "godot/platform/android/java")
        self.assertEqual(args[args.index("--init-script") + 1], str(self.root / "tools/prebuilt.init.gradle"))
        self.assertIn(":lib:publishTemplateReleasePublicationToPrebuiltRepoRepository", args)
        self.assertEqual(args[args.index("-x") + 1], ":lib:compileGodotNativeLibsTemplateReleaseArm64")
        self.assertEqual(env["OSSRH_GROUP_ID"], "com.migeran.libgodot")
        self.assertEqual(env["GODOT_PUBLISH_VERSION"], self.version)
        aar = io.BytesIO()
        with zipfile.ZipFile(aar, "w") as archive:
            for abi in self.abis:
                archive.writestr(f"jni/{abi}/libgodot_android.so", abi)
        self.assembled = aar.getvalue()
        assembled = cwd / "lib/build/outputs/aar/godot-lib.template_release.aar"
        assembled.parent.mkdir(parents=True)
        assembled.write_bytes(self.assembled)
        self.repo = Path(env["PREBUILT_REPO"])
        directory = self.repo / "com/migeran/libgodot/godot" / self.version
        directory.mkdir(parents=True)
        (directory / f"godot-{self.version}.aar").write_bytes(self.assembled + self.extra_bytes)
        (directory / f"godot-{self.version}.pom").write_text(
            f"<project><groupId>{self.group}</groupId><artifactId>godot</artifactId>"
            f"<version>{self.version}</version></project>")

    def package(self):
        with mock.patch.object(package_android, "ROOT", self.root), \
                mock.patch.object(package_android.subprocess, "run", side_effect=self.publish) as run:
            package_android.package(self.output, self.version)
            run.assert_called_once()
        self.assertFalse(self.repo.exists())
        self.assertEqual(maven_aar(self.output, self.version), self.assembled)

    def test_no_record(self):
        self.package()

    def test_with_recording(self):
        self.version += "-with-recording"
        self.package()

    def test_reject_wrong_group(self):
        self.group = "org.godotengine"
        with self.assertRaisesRegex(ValueError, "POM"):
            self.package()
        self.assertFalse(self.output.exists())

    def test_reject_different_aar(self):
        self.extra_bytes = b"changed"
        with self.assertRaisesRegex(ValueError, "differs"):
            self.package()
        self.assertFalse(self.output.exists())

    def test_reject_missing_abi(self):
        self.abis.pop()
        with self.assertRaisesRegex(ValueError, "ARM32"):
            self.package()
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Package Godot's existing templateRelease publication in a local Maven ZIP."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from check_no_record import aar_libraries, maven_aar


ROOT = Path(__file__).resolve().parents[1]


def package(output: Path, version: str) -> None:
    android = ROOT / "godot/platform/android/java"
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / "maven"
        # Use the two engine libraries already produced by SCons. The Gradle
        # default would build the standalone template with different flags.
        env = dict(os.environ, OSSRH_GROUP_ID="com.migeran.libgodot",
                   GODOT_PUBLISH_VERSION=version, PREBUILT_REPO=str(repo))
        subprocess.run([
            "./gradlew", "--no-daemon", "--init-script", str(ROOT / "tools/prebuilt.init.gradle"),
            ":lib:assembleTemplateRelease", ":lib:publishTemplateReleasePublicationToPrebuiltRepoRepository",
            "-x", ":lib:compileGodotNativeLibsTemplateReleaseArm64",
        ], cwd=android, check=True, env=env)
        archive = Path(shutil.make_archive(str(repo), "zip", repo))
        aar = maven_aar(archive, version)
        if aar != (android / "lib/build/outputs/aar/godot-lib.template_release.aar").read_bytes():
            raise ValueError("Published AAR differs from the assembled templateRelease AAR")
        aar_libraries(aar, archive.name)
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(archive, output)
    print(f"Android Maven package verified: com.migeran.libgodot:godot:{version}")


if __name__ == "__main__":
    package(Path(sys.argv[1]), os.environ["GODOT_PUBLISH_VERSION"])

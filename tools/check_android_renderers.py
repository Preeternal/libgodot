#!/usr/bin/env python3
"""Check embedded drivers in both unstripped engines and match their code to the AAR."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from check_no_record import aar_libraries, maven_aar
from engine_config import ndk_version
from mobile_profile import profile

ROOT = Path(__file__).resolve().parents[1]
METHODS = {
    "opengl3": {"DisplayServerEmbeddedAndroid::gl_window_make_current", "RasterizerGLES3::make_current"},
    "vulkan": {"DisplayServerEmbeddedAndroid::_resize_window", "RenderingContextDriverVulkanAndroid::surface_create"},
}


def driver_methods(symbols, drivers):
    defined = set()
    for line in symbols.splitlines():
        if "DisplayServerEmbeddedAndroid::" in line or "RasterizerGLES3::" in line or "VulkanAndroid::" in line:
            parts = line.split(maxsplit=2)
            if len(parts) == 3 and parts[1] in ("T", "t"):
                defined.add(parts[2].split("(")[0])
    for driver, methods in METHODS.items():
        expected = methods if driver in drivers else set()
        if difference := (defined & methods) ^ expected:
            raise ValueError(f"Unexpected or missing Android {driver} methods: {sorted(difference)}")
    return sorted(defined & set.union(*METHODS.values()))


def text_digest(readelf, library):
    sections = subprocess.check_output([readelf, "-SW", library], text=True)
    match = re.search(r"\]\s+\.text\s+PROGBITS\s+\S+\s+([\da-fA-F]+)\s+([\da-fA-F]+)", sections)
    if not match:
        raise ValueError(f"Missing .text in {library}")
    offset, size = (int(value, 16) for value in match.groups())
    with library.open("rb") as stream:
        stream.seek(offset)
        code = stream.read(size)
    if not size or len(code) != size:
        raise ValueError(f"Invalid .text in {library}")
    return hashlib.sha256(code).hexdigest()


def check(archive, raw_dir):
    sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    ndk = Path(sdk) / "ndk" / ndk_version(ROOT / "godot") if sdk else Path(os.environ["ANDROID_NDK_ROOT"])
    host = "darwin-x86_64" if sys.platform == "darwin" else "linux-x86_64"
    tools = ndk / "toolchains/llvm/prebuilt" / host / "bin"
    nm, readelf = tools / "llvm-nm", tools / "llvm-readelf"
    drivers = profile("android")["drivers"]
    aar = maven_aar(archive, os.environ["GODOT_PUBLISH_VERSION"])
    result = {}
    with tempfile.TemporaryDirectory() as tmp:
        for name, binary in aar_libraries(aar, archive.name).items():
            _, abi, library = name.split("/")
            raw = raw_dir / abi / library
            packed = Path(tmp) / library
            packed.write_bytes(binary)
            symbols = subprocess.check_output([nm, "--defined-only", "-C", raw], text=True)
            evidence = driver_methods(symbols, drivers)
            digest = text_digest(readelf, raw)
            if digest != text_digest(readelf, packed):
                raise ValueError(f"AAR .text differs from audited {abi} engine")
            arch = "arm64" if abi == "arm64-v8a" else "arm32"
            headers = Path(tmp) / "program-headers.txt"
            headers.write_bytes(subprocess.check_output([readelf, "-lW", packed]))
            subprocess.run([sys.executable, ROOT / "tools/check_elf_alignment.py", headers, "--arch", arch], check=True)
            result[abi] = {"drivers": drivers, "defined_methods": evidence, "text_sha256": digest,
                           "aar_library_sha256": hashlib.sha256(binary).hexdigest(), "runtime": "UNVERIFIED"}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    args = parser.parse_args()
    raw = ROOT / "godot/platform/android/java/lib/libs/release"
    args.manifest.write_text(json.dumps(check(args.archive, raw), indent=2) + "\n")
    print("Android embedded driver methods and packaged .text PASS")

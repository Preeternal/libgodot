#!/usr/bin/env python3
"""Verify the selected renderers on each iOS slice without claiming runtime support."""

import argparse
import hashlib
import json
from pathlib import Path
import plistlib
import re
import subprocess

from mobile_profile import profile


ANGLE_WINDOW = "DisplayServerEmbeddedIOSANGLE"
DRIVERS = ("RenderingDeviceDriverMetal", "RenderingContextDriverMetal")
ENTRY_POINTS = {
    "_libgodot_create_godot_instance",
    "_libgodot_create_godot_instance_with_logger",
    "_libgodot_destroy_godot_instance",
}


def policy(slice_name):
    drivers = profile("ios")["drivers" if slice_name == "device" else "simulator_drivers"]
    return {"driver": drivers[0], "available_drivers": drivers, "rendering_method": "mobile" if "metal" in drivers else "gl_compatibility",
            "expected_build_flags": {name: name in drivers for name in ("metal", "opengl3", "vulkan")}
                                     | {"angle": "opengl3_angle" in drivers}}


def gl_drivers(text: str) -> tuple[str, str]:
    # 4.8 moved EAGL framebuffer management into the embedded display server.
    owner = "DisplayServerEmbeddedIOS" if "DisplayServerEmbeddedIOS" in text else "GLManagerApple"
    return owner, "RasterizerGLES3"


def driver_symbols(text: str, slice_name: str, *, linked=False) -> dict:
    # Undefined references, RTTI and unrelated Metal helpers are not providers.
    defined = [parts[-1] for line in text.splitlines()
               if len(parts := line.split()) >= 3 and parts[-2] in ("T", "t")]
    flags = policy(slice_name)["expected_build_flags"]
    evidence = {}
    for driver, classes in (("metal", DRIVERS), ("opengl3", gl_drivers(text))):
        for owner in classes:
            pattern = re.compile(r"__?ZNK?" + str(len(owner)) + owner + r"\d")
            methods = sorted(name for name in defined if pattern.search(name))
            if not flags[driver]:
                if methods and owner != "DisplayServerEmbeddedIOS":
                    raise ValueError(f"Unexpected {driver} driver methods: {owner}")
            elif not (linked and driver == "opengl3"):
                if not methods:
                    raise ValueError(f"Missing defined {driver} driver methods: {owner}")
                evidence[owner] = methods
    if "DisplayServerEmbeddedIOS" in evidence and not any(
        "22gl_window_make_current" in name for name in evidence["DisplayServerEmbeddedIOS"]
    ):
        raise ValueError("Missing defined opengl3 window binding in DisplayServerEmbeddedIOS")
    angle = [name for name in defined if f"{len(ANGLE_WINDOW)}{ANGLE_WINDOW}" in name]
    if not flags["angle"] and (angle or "_gladLoadGLES2" in defined or "_eglGetPlatformDisplay" in defined):
        raise ValueError(f"Unexpected ANGLE implementation in {slice_name}")
    if flags["angle"] and not linked:
        for method in ("_initialize_egl", "_attach_window", "_detach_window", "gl_window_make_current", "swap_buffers"):
            if not any(f"{len(method)}{method}" in name for name in angle):
                raise ValueError(f"Missing ANGLE window method: {method}")
        if not {"_gladLoadGLES2", "_gladLoadGLES2UserPtr"}.issubset(defined):
            raise ValueError("Missing GLAD loaders for ANGLE and EAGL")
        evidence[ANGLE_WINDOW] = sorted(angle)
    return evidence


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def archive_record(library: Path, symbols: Path, slice_name: str) -> dict:
    return {"slice": slice_name, **policy(slice_name), "binary_sha256": digest(library),
            "defined_driver_methods": driver_symbols(symbols.read_text(), slice_name),
            "evidence": "compiled driver methods only", "runtime": "UNVERIFIED"}


def build_version(load_commands: str, slice_name: str) -> str:
    blocks = re.findall(r"cmd LC_BUILD_VERSION\n(.*?)(?=Load command|\Z)", load_commands, re.DOTALL)
    expected = {"device": {"2", "IOS"}, "simulator": {"7", "IOSSIMULATOR"}}[slice_name]
    if len(blocks) != 1:
        raise ValueError("Expected one Mach-O LC_BUILD_VERSION for the selected architecture")
    platform = re.search(r"^\s*platform\s+(\S+)", blocks[0], re.MULTILINE)
    minimum = re.search(r"^\s*minos\s+(\S+)", blocks[0], re.MULTILINE)
    if not platform or platform[1] not in expected or not minimum:
        raise ValueError(f"Mach-O platform/deployment metadata does not match {slice_name}")
    return minimum[1]


def command(*args: str) -> str:
    return subprocess.check_output(args, text=True, stderr=subprocess.PIPE)


def xcframework_record(directory: Path, required_slices=("device", "simulator")) -> dict:
    info = plistlib.loads((directory / "Info.plist").read_bytes())
    result = []
    seen = set()
    for library in info["AvailableLibraries"]:
        if library["SupportedPlatform"] != "ios":
            raise ValueError("Expected iOS-only XCFramework")
        variant = library.get("SupportedPlatformVariant")
        if variant not in (None, "simulator"):
            raise ValueError(f"Unsupported iOS variant: {variant}")
        slice_name = "simulator" if variant else "device"
        if slice_name in seen:
            raise ValueError(f"Duplicate iOS slice: {slice_name}")
        seen.add(slice_name)
        identifier = library["LibraryIdentifier"]
        framework = directory / identifier / library["LibraryPath"]
        binary = framework / framework.stem
        architectures = command("lipo", "-archs", str(binary)).split()
        if sorted(architectures) != sorted(library["SupportedArchitectures"]):
            raise ValueError(f"XCFramework architecture metadata differs from binary: {identifier}")
        if policy(slice_name)["expected_build_flags"]["angle"] and architectures != ["arm64"]:
            raise ValueError("ANGLE requires an arm64-only Simulator slice")
        for arch in architectures:
            symbols = command("nm", "-arch", arch, "-gU", str(binary))
            exports = {parts[-1] for line in symbols.splitlines()
                       if len(parts := line.split()) >= 3 and parts[-2] == "T"}
            if missing := ENTRY_POINTS - exports:
                raise ValueError(f"Missing LibGodot exports in {identifier}/{arch}: {sorted(missing)}")
            minimum = build_version(command("otool", "-arch", arch, "-l", str(binary)), slice_name)
            dependencies = command("otool", "-arch", arch, "-L", str(binary))
            if minimum != "15.0":
                raise ValueError(f"Expected iOS 15.0 deployment target in {identifier}/{arch}, got {minimum}")
            flags = policy(slice_name)["expected_build_flags"]
            backends = [name for driver, name in (("metal", "Metal"), ("opengl3", "OpenGLES")) if flags[driver]]
            if flags["angle"]:
                backends.append("Metal")
            for backend in backends:
                if f"/{backend}.framework/" not in dependencies or "/QuartzCore.framework/" not in dependencies:
                    raise ValueError(f"Missing linked {backend}/QuartzCore framework: {identifier}/{arch}")
            # strip -x removes local GL methods. Retained C++ type identities
            # plus EAGL/GL imports prove compiled GL code, not a successful frame.
            types = command("strings", "-arch", arch, "-a", str(binary))
            drivers = gl_drivers(types)
            evidence = {"defined_methods": driver_symbols(symbols, slice_name, linked=True)}
            imports = set(command("nm", "-arch", arch, "-u", str(binary)).split())
            angle_type = f"{len(ANGLE_WINDOW)}{ANGLE_WINDOW}"
            markers = (angle_type, "ANGLE Metal Renderer", "eglCreateWindowSurface", "eglSwapBuffers")
            if any(re.match(r"_egl[A-Z]", name) for name in imports | exports):
                raise ValueError(f"Unresolved or public EGL entry points: {identifier}/{arch}")
            if flags["angle"]:
                if (not all(marker in types for marker in markers) or "_MTLCreateSystemDefaultDevice" not in imports
                        or any(re.match(r"_gl[A-Z]", name) for name in imports | exports)):
                    raise ValueError(f"Missing or conflicting static ANGLE Metal implementation: {identifier}/{arch}")
                evidence["angle_metal"] = list(markers)
            elif angle_type in types or "ANGLE Metal Renderer" in types:
                raise ValueError(f"Unexpected ANGLE implementation: {identifier}/{arch}")
            if flags["opengl3"]:
                required_types = [str(len(name)) + name for name in drivers]
                if not set(required_types).issubset(types.splitlines()):
                    raise ValueError(f"Missing compiled GL backend type identities: {identifier}/{arch}")
                gl_call = "_glCheckFramebufferStatus" if drivers[0] == "DisplayServerEmbeddedIOS" else "_glGetError"
                required_imports = ("_OBJC_CLASS_$_EAGLContext", "_OBJC_CLASS_$_CAEAGLLayer", gl_call)
                if flags["angle"]:
                    # The dual-provider slice resolves Apple's functions in the OpenGLES image only.
                    required_imports = (*required_imports[:2], "_dlopen", "_dlsym", "_OBJC_CLASS_$_CAMetalLayer")
                    if "/System/Library/Frameworks/OpenGLES.framework/OpenGLES" not in types:
                        raise ValueError(f"Missing EAGL GLAD provider: {identifier}/{arch}")
                if not set(required_imports).issubset(imports):
                    raise ValueError(f"Missing EAGL/OpenGL imports: {identifier}/{arch}")
                evidence.update(type_identities=required_types, system_imports=list(required_imports))
            elif "15RasterizerGLES3" in types.splitlines():
                raise ValueError(f"Unexpected compiled GL backend: {identifier}/{arch}")
            result.append({"slice": slice_name, "identifier": identifier, "architecture": arch,
                           "minimum_os": minimum, "binary_sha256": digest(binary),
                           **policy(slice_name), "compiled_evidence": evidence,
                           "linked_frameworks": re.findall(r"/([^/]+\.framework)/", dependencies),
                           "runtime": "UNVERIFIED"})
    if not set(required_slices).issubset({entry["slice"] for entry in result}):
        raise ValueError(f"iOS delivery requires slices: {', '.join(required_slices)}")
    return {"schema": "libgodot-ios-renderers/v1", "slices": result}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--library", type=Path)
    source.add_argument("--xcframework", type=Path)
    parser.add_argument("--symbols", type=Path)
    parser.add_argument("--slice", choices=("device", "simulator"))
    parser.add_argument("--require-slice", action="append", choices=("device", "simulator"))
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.library and (not args.symbols or not args.slice):
        parser.error("--library requires --symbols and --slice")
    try:
        result = (xcframework_record(args.xcframework, args.require_slice or ("device", "simulator")) if args.xcframework
                  else archive_record(args.library, args.symbols, args.slice))
        if args.verify:
            if json.loads(args.manifest.read_text()) != result:
                raise ValueError("Renderer slice manifest differs from the binary evidence")
        else:
            args.manifest.write_text(json.dumps(result, indent=2) + "\n")
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"iOS renderer check failed: {error}\n")
    print("iOS compiled renderer evidence PASS; runtime remains UNVERIFIED")


if __name__ == "__main__":
    main()

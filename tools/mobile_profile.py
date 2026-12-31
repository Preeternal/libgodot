#!/usr/bin/env python3
"""Resolve mobile engine profiles for SCons, local packaging and Actions."""

import argparse
import json
import os
import re

ANGLE_VERSION = "chromium/8118.1"
ANGLE_SHA256 = "ed7581a64950126648d98f922a16f6b4d8e896b666f1bea778568fbe0485f32d"

GRAPHICS = {
    "android": {"standard": ("opengl3", "vulkan"), "gles": ("opengl3",), "vulkan": ("vulkan",)},
    "ios": {"standard": ("metal", "opengl3"), "gles": ("opengl3",), "metal": ("metal",)},
}


def choice(key, choices):
    value = os.environ.get(key, next(iter(choices)))
    if value not in choices:
        raise ValueError(f"{key} must be one of {', '.join(choices)}, got {value!r}")
    return value


def audio_variant():
    return choice("LIBGODOT_AUDIO_VARIANT", ("no-record", "with-recording"))


def simulator_backend():
    return choice("LIBGODOT_IOS_SIMULATOR", ("eagl", "angle"))


def profile(platform, *, device_only=False):
    graphics = choice(f"LIBGODOT_{platform.upper()}_GRAPHICS", GRAPHICS[platform])
    optimize = choice("LIBGODOT_OPTIMIZE", ("speed_trace", "size"))
    audio = audio_variant()
    drivers = list(GRAPHICS[platform][graphics])
    result = {
        "id": f"{platform}-{graphics}-{optimize}-{audio}",
        "graphics": graphics, "optimize": optimize, "audio_input": audio == "with-recording",
        "lto": "none" if platform == "android" else "full",
        "drivers": drivers, "rendering_device": graphics != "gles",
    }
    if platform == "ios" and not device_only:
        result["simulator_drivers"] = ["opengl3"]
        if simulator_backend() == "angle":
            result["simulator_drivers"].append("opengl3_angle")
            result["simulator_angle"] = {"version": ANGLE_VERSION, "sha256": ANGLE_SHA256}
            result["id"] = f"ios-{graphics}-{optimize}-sim-angle-{audio}"
        result["simulator_rendering_device"] = True
    return result


def flags(platform, simulator=False, release=True):
    config = profile(platform)
    drivers = config["simulator_drivers" if simulator else "drivers"]
    keys = ("opengl3", "vulkan", "metal") if platform == "ios" else ("opengl3", "vulkan")
    args = [key + ("=yes" if key in drivers else "=no") for key in keys]
    if platform == "ios":
        args.append("angle=yes" if "opengl3_angle" in drivers else "angle=no")
    # GLES-only devices need no RD. Keep the standard Simulator configuration.
    rd = config["simulator_rendering_device" if simulator else "rendering_device"]
    if not rd:
        args.append("rendering_device=no")
    if release:
        args.extend(f"{key}={config[key]}" for key in ("optimize", "lto"))
    # The pinned godot-cpp loader still requires mem_alloc and other legacy entry points.
    args.append("deprecated=yes")
    return " ".join(args)


def variant(platform):
    config = profile(platform)
    if config["graphics"] == "standard" and config["optimize"] == "speed_trace":
        return ""
    return f"-{config['graphics']}-{config['optimize']}"


def suffix(platform):
    simulator = "-sim-angle" if platform == "ios" and simulator_backend() == "angle" else ""
    return variant(platform) + simulator + "-" + audio_variant()


def maven_version(base):
    if (not re.fullmatch(r"4\.8\.0\.[A-Za-z0-9][A-Za-z0-9._-]*", base)
            or base.endswith(("-with-recording", "-no-record", "-size", "-speed_trace")) or "SNAPSHOT" in base):
        raise ValueError("Expected a 4.8.0 Maven release base version without profile or audio suffix")
    return base + variant("android") + ("-with-recording" if profile("android")["audio_input"] else "")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("flags", "suffix", "plan", "maven", "ci"))
    parser.add_argument("platform", choices=(*GRAPHICS, "all"))
    parser.add_argument("--simulator", action="store_true")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()
    if args.platform == "all" and args.action != "plan":
        parser.error("select one platform")
    if args.simulator and args.platform != "ios":
        parser.error("simulator requires ios")
    try:
        if args.action == "plan":
            platforms = GRAPHICS if args.platform == "all" else [args.platform]
            print(json.dumps({p: profile(p) for p in platforms}, indent=2))
        elif args.action == "flags":
            print(flags(args.platform, args.simulator, not args.debug))
        elif args.action == "suffix":
            print(suffix(args.platform))
        elif args.action == "maven":
            print(maven_version(os.environ["GODOT_PUBLISH_VERSION"]))
        else:
            print("ARTIFACT_SUFFIX=" + suffix(args.platform))
            if args.platform == "ios":
                print("IOS_DEVICE_SUFFIX=" + variant("ios") + "-" + audio_variant())
            if args.platform == "android":
                print("GODOT_PUBLISH_VERSION=" + maven_version(os.environ["GODOT_PUBLISH_VERSION"]))
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()

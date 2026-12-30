#!/bin/bash
set -euo pipefail

BASE_DIR="$(cd "$(dirname "$0")" && pwd -P)"
cd "$BASE_DIR"
BUILD_DIR="$BASE_DIR/build"
platform=all
plan=0
host=1
both=0
while [[ $# -gt 0 ]]; do
    case "$1" in
        --platform) shift; platform="${1:-}" ;;
        --both) both=1 ;;
        --plan) plan=1 ;;
        --no-host) host=0 ;;
        *) echo "Usage: $0 [--platform android|ios|all] [--plan] [--no-host] [--both]" >&2; exit 1 ;;
    esac
    shift
done

export LIBGODOT_AUDIO_VARIANT="${LIBGODOT_AUDIO_VARIANT:-no-record}"
export PYTHONHASHSEED=0
GODOT_PUBLISH_VERSION=$(python3 -B tools/release_version.py)
export GODOT_PUBLISH_VERSION
export GODOT_VERSION_STATUS="${GODOT_PUBLISH_VERSION#*.*.*.}"
root="$BUILD_DIR/prebuilt/release"
if [[ "$both" == 1 ]]; then
    [[ "$platform" == all ]] || { echo '--both requires both platforms' >&2; exit 1; }
    root="$BUILD_DIR/prebuilt/sets/$(git rev-parse --short HEAD)"
fi

# Isolate each derived Maven coordinate and the cleanup of each staging directory.
build_variant() (
    export LIBGODOT_AUDIO_VARIANT="$1"
    bindings=1
    if [[ "$both" == 1 ]]; then
        platform="$2"
        export LIBGODOT_OPTIMIZE="$4" LIBGODOT_IOS_SIMULATOR="$5"
        if [[ "$platform" == android ]]; then
            export LIBGODOT_ANDROID_GRAPHICS="$3"
        else
            export LIBGODOT_IOS_GRAPHICS="$3"
        fi
        bindings="$6"
    fi
    python3 tools/mobile_profile.py plan "$platform"
    dest="$root"
    if [[ "$both" == 1 ]]; then dest+="/inputs"; fi
    flags="template_release production=yes disable_path_overrides=no swappy=no accesskit=yes"
    if [[ "$LIBGODOT_AUDIO_VARIANT" == no-record ]]; then flags+=" audio_input=no"; else flags+=" audio_input=yes"; fi
    if [[ "$platform" != ios ]]; then
        android_suffix=$(python3 tools/mobile_profile.py suffix android)
        GODOT_PUBLISH_VERSION=$(python3 tools/mobile_profile.py maven android)
        echo "com.migeran.libgodot:godot:$GODOT_PUBLISH_VERSION"
        flags+="; Android arm64+arm32 shared_library debug_symbols=yes separate_debug_symbols=yes $(python3 tools/mobile_profile.py flags android)"
    fi
    if [[ "$platform" != android ]]; then
        ios_suffix=$(python3 tools/mobile_profile.py suffix ios)
        flags+="; iOS arm64 static_library sdl=yes builtin_sdl=yes device $(python3 tools/mobile_profile.py flags ios) simulator $(python3 tools/mobile_profile.py flags ios --simulator)"
    fi
    case "$platform" in
        android) profile=android-local; dest+="/android$android_suffix" ;;
        ios) profile=ios-local; dest+="/ios$ios_suffix" ;;
        all)
            profile=android-ios-local
            if [[ "$android_suffix" == "-$LIBGODOT_AUDIO_VARIANT" && "$ios_suffix" == "$android_suffix" ]]; then
                dest+="/$LIBGODOT_AUDIO_VARIANT"
            else
                dest+="/android$android_suffix-ios$ios_suffix"
            fi ;;
    esac
    if [[ "$both" == 1 && -n "${SCONS_CACHE:-}" ]]; then
        export SCONS_CACHE="$SCONS_CACHE/${dest##*/}"
    fi
    echo "$flags"
    echo "Destination: $dest"
    if [[ "$plan" == 1 ]]; then exit 0; fi
    mkdir -p "$(dirname "$dest")"
    stage=$(mktemp -d "$dest.tmp.XXXXXXXX")
    trap 'rm -rf "$stage"' EXIT
    if [[ "$platform" != ios ]]; then
        for arch in arm64 arm32; do
            ./build_libgodot.sh --no-host --target android --release --target-arch "$arch"
        done
        maven="$stage/libgodot-android$android_suffix.zip"
        python3 tools/package_android.py "$maven"
        python3 tools/check_android_renderers.py "$maven" --manifest "$stage/android-renderers.json"
        cp godot/bin/android-template-release-native-symbols.zip "$stage/libgodot-android$android_suffix-native-symbols.zip"
        if [[ "$bindings" == 1 ]]; then
            ./build_godotcpp_android.sh --target template_release
            (cd build/godot-cpp-android/release && zip -qr "$stage/godot-cpp-android.zip" godot-cpp-android)
        fi
        if [[ "$LIBGODOT_AUDIO_VARIANT" == no-record ]]; then
            python3 tools/check_no_record.py --platform android --maven-zip "$maven" \
                --manifest "$stage/android-no-record-audit.json"
        fi
    fi
    if [[ "$platform" != android ]]; then
        ./build_libgodot.sh --no-host --target ios --release
        ./build_libgodot.sh --no-host --target ios --simulator --release
        ./build_libgodot_xcframework.sh --target template_release
        (cd build/libgodot/release && zip -qr "$stage/libgodot$ios_suffix.xcframework.zip" libgodot.xcframework)
        cp build/libgodot/release/renderer-slices.json "$stage/"
        if [[ "$bindings" == 1 ]]; then
            ./build_godotcpp_xcframework.sh --target template_release
            (cd build/godot-cpp/release && zip -qr "$stage/libgodot-cpp.xcframework.zip" libgodot-cpp.xcframework)
        fi
        if [[ "$LIBGODOT_AUDIO_VARIANT" == no-record ]]; then
            python3 tools/check_no_record.py --platform ios --xcframework build/libgodot/release/libgodot.xcframework \
                --manifest "$stage/ios-no-record-audit.json"
        fi
    fi
    python3 tools/artifact_manifest.py "$stage" --profile "$profile" --flags "$flags; godot-cpp template_release"
    python3 tools/artifact_manifest.py build/gdextension --profile host --verify
    # Replace only the selected package after all its checks pass.
    if [[ -d "$dest" ]]; then mv "$dest" "$stage.previous"; fi
    mv "$stage" "$dest"
    if [[ -d "$stage.previous" ]]; then rm -rf "$stage.previous"; fi
    if [[ "$both" == 1 ]]; then
        # Keep each input independently verifiable and expose flat ZIP names to consumers.
        mkdir -p "$root/$LIBGODOT_AUDIO_VARIANT"
        ln -f "$dest"/*.zip "$root/$LIBGODOT_AUDIO_VARIANT/"
    fi
    echo "Verified SDK: $dest"
)

if [[ "$plan" == 0 ]]; then
    PYTHONPATH=tools python3 -c 'from artifact_manifest import revisions; print(revisions())'
    if [[ ! -s godot/bin/build_deps/accesskit/version ]]; then
        echo "Install the pinned AccessKit SDK before building a release." >&2
        exit 1
    fi
    if [[ "$both" == 1 && -e "$root/release.json" ]]; then
        echo "Release set already exists at $root" >&2
        exit 1
    fi
    mkdir -p "$BUILD_DIR"
    lock="$BUILD_DIR/.prebuilt-lock"
    mkdir "$lock" || { echo "Use separate checkouts for simultaneous builds ($lock)" >&2; exit 1; }
    trap 'rmdir "$lock"' EXIT
    if [[ "$host" == 1 ]]; then
        ./build_libgodot.sh --no-target --host-rebuild --host-release --update-api
        python3 tools/artifact_manifest.py build/gdextension --profile host --flags 'editor --update-api'
    else
        python3 tools/artifact_manifest.py build/gdextension --profile host --verify
    fi
    python3 -B tools/release_version.py --check-api build/gdextension/extension_api.json
    python3 godot/tests/libgodot/check_api.py build/gdextension/extension_api.json
    cmp libgodot_framework/libgodot/gdextension_interface.h build/gdextension/gdextension_interface.h
fi
if [[ "$both" == 1 ]]; then
    matrix=$(python3 -B tools/release_matrix.py)
    while read -r target graphics optimize audio simulator shared; do
        build_variant "$audio" "$target" "$graphics" "$optimize" "$simulator" "$shared" </dev/null
    done <<< "$matrix"
    if [[ "$plan" == 0 ]]; then python3 tools/release_set.py "$root"; fi
else
    build_variant "$LIBGODOT_AUDIO_VARIANT"
fi

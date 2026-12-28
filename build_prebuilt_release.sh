#!/bin/bash
set -euo pipefail

BASE_DIR="$(cd "$(dirname "$0")" && pwd -P)"
cd "$BASE_DIR"
BUILD_DIR="$BASE_DIR/build"
platform=all
plan=0
host=1
while [[ $# -gt 0 ]]; do
    case "$1" in
        --platform) shift; platform="${1:-}" ;;
        --plan) plan=1 ;;
        --no-host) host=0 ;;
        *) echo "Usage: $0 [--platform android|ios|all] [--plan] [--no-host]" >&2; exit 1 ;;
    esac
    shift
done

export LIBGODOT_AUDIO_VARIANT="${LIBGODOT_AUDIO_VARIANT:-no-record}"
export PYTHONHASHSEED=0
export GODOT_VERSION_STATUS="preeternal.1-rc.1"
python3 tools/mobile_profile.py plan "$platform"
dest="$BUILD_DIR/prebuilt/release"
flags="template_release production=yes disable_path_overrides=no swappy=no accesskit=yes"
if [[ "$platform" != ios ]]; then
    android_suffix=$(python3 tools/mobile_profile.py suffix android)
    export GODOT_PUBLISH_VERSION="${GODOT_PUBLISH_VERSION:-4.8.0.$GODOT_VERSION_STATUS}"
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
echo "$flags"
echo "Destination: $dest"
if [[ "$plan" == 1 ]]; then exit 0; fi

# Unknown SCons arguments can otherwise be ignored by an older engine.
if [[ "$LIBGODOT_AUDIO_VARIANT" == no-record ]] && \
    ! grep -q 'BoolVariable("audio_input"' "$BASE_DIR/godot/SConstruct"; then
    echo 'Pin a Godot commit with audio_input=no before starting release builds.' >&2
    exit 1
fi
if [[ -n "$(git -C "$BASE_DIR/godot" diff HEAD --name-only)" ]]; then
    echo 'Commit the engine changes and pin that commit before release packaging.' >&2
    exit 1
fi
# The engine and bindings share mutable intermediate directories within a checkout.
mkdir -p "$BUILD_DIR"
lock="$BUILD_DIR/.prebuilt-lock"
mkdir "$lock" || { echo "Use separate checkouts for simultaneous builds ($lock)" >&2; exit 1; }
trap 'rmdir "$lock"' EXIT
if [[ "$host" == 1 ]]; then
    ./build_libgodot.sh --no-target --host-rebuild --host-release --update-api
fi
python3 godot/tests/libgodot/check_api.py build/gdextension/extension_api.json
cmp libgodot_framework/libgodot/gdextension_interface.h build/gdextension/gdextension_interface.h
mkdir -p "$(dirname "$dest")"
stage=$(mktemp -d "$dest.tmp.XXXXXXXX")
trap 'rm -rf "$stage"; rmdir "$lock"' EXIT
if [[ "$platform" != ios ]]; then
    for arch in arm64 arm32; do
        ./build_libgodot.sh --no-host --target android --release --target-arch "$arch"
    done
    maven="$stage/libgodot-android$android_suffix.zip"
    python3 tools/package_android.py "$maven"
    python3 tools/check_android_renderers.py "$maven" --manifest "$stage/android-renderers.json"
    cp godot/bin/android-template-release-native-symbols.zip "$stage/libgodot-android$android_suffix-native-symbols.zip"
    ./build_godotcpp_android.sh --target template_release
    (cd build/godot-cpp-android/release && zip -qr "$stage/godot-cpp-android.zip" godot-cpp-android)
    if [[ "$LIBGODOT_AUDIO_VARIANT" == no-record ]]; then
        python3 tools/check_no_record.py --platform android --maven-zip "$maven" \
            --manifest "$stage/android-no-record-audit.json"
    fi
fi
if [[ "$platform" != android ]]; then
    ./build_libgodot.sh --no-host --target ios --release
    ./build_libgodot.sh --no-host --target ios --simulator --release
    ./build_libgodot_xcframework.sh --target template_release
    ./build_godotcpp_xcframework.sh --target template_release
    (cd build/libgodot/release && zip -qr "$stage/libgodot$ios_suffix.xcframework.zip" libgodot.xcframework)
    cp build/libgodot/release/renderer-slices.json "$stage/"
    (cd build/godot-cpp/release && zip -qr "$stage/libgodot-cpp.xcframework.zip" libgodot-cpp.xcframework)
    if [[ "$LIBGODOT_AUDIO_VARIANT" == no-record ]]; then
        python3 tools/check_no_record.py --platform ios --xcframework build/libgodot/release/libgodot.xcframework \
            --manifest "$stage/ios-no-record-audit.json"
    fi
fi
python3 tools/artifact_manifest.py "$stage" --profile "$profile" --flags "$flags; godot-cpp template_release"
python3 tools/artifact_manifest.py "$stage" --verify
# Replace only the selected package after all its checks pass.
if [[ -d "$dest" ]]; then mv "$dest" "$stage.previous"; fi
mv "$stage" "$dest"
if [[ -d "$stage.previous" ]]; then rm -rf "$stage.previous"; fi
echo "Verified SDK: $dest"

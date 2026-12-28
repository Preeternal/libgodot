#!/bin/bash

set -eux

BASE_DIR="$( cd "$(dirname "$0")" ; pwd -P )"

BUILD_DIR=$BASE_DIR/build
PREBUILT_DIR=$BUILD_DIR/prebuilt
export LIBGODOT_AUDIO_VARIANT="${LIBGODOT_AUDIO_VARIANT:-no-record}"
case "$LIBGODOT_AUDIO_VARIANT" in
    no-record) artifact_suffix="-no-record"; audio_input=no ;;
    with-recording) artifact_suffix="-with-recording"; audio_input=yes ;;
    *) echo "Unknown audio variant: $LIBGODOT_AUDIO_VARIANT" >&2; exit 1 ;;
esac
PREBUILT_TARGET_DIR=$PREBUILT_DIR/release/$LIBGODOT_AUDIO_VARIANT
ANDROID_LIB_BUILD_DIR=$BUILD_DIR/android/release

export PYTHONHASHSEED=0
export GODOT_VERSION_STATUS="preeternal.1-rc.1"
export GODOT_PUBLISH_VERSION="${GODOT_PUBLISH_VERSION:-4.8.0.$GODOT_VERSION_STATUS}"
if [[ ! "$GODOT_PUBLISH_VERSION" =~ ^4\.8\.0\.[A-Za-z0-9][A-Za-z0-9._-]*$ || "$GODOT_PUBLISH_VERSION" == *-with-recording ]]; then
    echo 'Expected a 4.8.0 Maven base version without the audio suffix.' >&2
    exit 1
fi
if [[ "$LIBGODOT_AUDIO_VARIANT" == with-recording ]]; then
    export GODOT_PUBLISH_VERSION="${GODOT_PUBLISH_VERSION}-with-recording"
fi
if [[ "$GODOT_PUBLISH_VERSION" == *SNAPSHOT* ]]; then
    echo 'Release packaging requires a Maven version without SNAPSHOT.' >&2
    exit 1
fi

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
cd "$BASE_DIR"
./build_libgodot.sh --no-target --host-rebuild --host-release --update-api
python3 godot/tests/libgodot/check_api.py build/gdextension/extension_api.json
cmp libgodot_framework/libgodot/gdextension_interface.h build/gdextension/gdextension_interface.h
./build_libgodot.sh --target ios --release --host-release
./build_libgodot.sh --target ios --simulator --release --host-release
./build_libgodot.sh --target android --release --host-release
./build_libgodot.sh --target android --release --host-release --target-arch arm32

python3 tools/package_android.py "$ANDROID_LIB_BUILD_DIR/libgodot-android.zip"

./build_libgodot_xcframework.sh --target template_release
./build_godotcpp_xcframework.sh --target template_release

./build_godotcpp_android.sh --target template_release
BUILD_GODOT_CPP_ANDROID_DIR=$BUILD_DIR/godot-cpp-android

rm -rf $PREBUILT_TARGET_DIR
mkdir -p $PREBUILT_TARGET_DIR

cd $BUILD_DIR/libgodot/release
zip -r $PREBUILT_TARGET_DIR/libgodot${artifact_suffix}.xcframework.zip libgodot.xcframework
cp renderer-slices.json "$PREBUILT_TARGET_DIR/"

cd $BUILD_DIR/godot-cpp/release
zip -r $PREBUILT_TARGET_DIR/libgodot-cpp.xcframework.zip libgodot-cpp.xcframework

cd $BUILD_GODOT_CPP_ANDROID_DIR/release
zip -r $PREBUILT_TARGET_DIR/godot-cpp-android.zip godot-cpp-android

cp -vf "$ANDROID_LIB_BUILD_DIR/libgodot-android.zip" "$PREBUILT_TARGET_DIR/libgodot-android${artifact_suffix}.zip"
cp -vf "$BASE_DIR/godot/bin/android-template-release-native-symbols.zip" "$PREBUILT_TARGET_DIR/libgodot-android${artifact_suffix}-native-symbols.zip"

# Write provenance only after all builds and archives have completed successfully.
cd "$BASE_DIR"
if [[ "$LIBGODOT_AUDIO_VARIANT" == no-record ]]; then
    python3 tools/check_no_record.py --platform ios \
        --xcframework "$BUILD_DIR/libgodot/release/libgodot.xcframework" \
        --manifest "$PREBUILT_TARGET_DIR/ios-no-record-audit.json"
    python3 tools/check_no_record.py --platform android \
        --maven-zip "$PREBUILT_TARGET_DIR/libgodot-android${artifact_suffix}.zip" \
        --manifest "$PREBUILT_TARGET_DIR/android-no-record-audit.json"
fi
python3 tools/artifact_manifest.py "$PREBUILT_TARGET_DIR" --profile android-ios-local \
    --flags "host/API update; mobile template_release production=yes disable_path_overrides=no optimize=speed_trace opengl3=yes audio_input=$audio_input; Android arm64+arm32 shared_library vulkan=yes swappy=no debug_symbols=yes separate_debug_symbols=yes lto=none; iOS static_library vulkan=no metal=device-only sdl=yes builtin_sdl=yes lto=full; godot-cpp template_release (iOS ios_min_version=15.0)"
python3 tools/artifact_manifest.py "$PREBUILT_TARGET_DIR" --verify

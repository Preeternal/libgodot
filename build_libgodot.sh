#!/bin/bash

set -eux

BASE_DIR="$( cd "$(dirname "$0")" ; pwd -P )"

GODOT_DIR="$BASE_DIR/godot"
GODOT_CPP_DIR="$BASE_DIR/godot-cpp"
SWIFT_GODOT_DIR="$BASE_DIR/SwiftGodot"
SWIFT_GODOT_KIT_DIR="$BASE_DIR/SwiftGodotKit"
BUILD_DIR=$BASE_DIR/build
BUILD_GDEXTENSION_DIR="$BUILD_DIR/gdextension"

host_system="$(uname -s)"
host_arch="$(uname -m)"
host_target="editor"
target="editor"
target_arch=""
host_build_options=""
# Compatibility probes Vulkan before Metal, even without a Vulkan loader.
macos_arm64_editor_options="vulkan=no metal=yes opengl3=yes angle=no"
target_build_options=""
lib_suffix="so"
host_debug=1
debug=1
dev_build=0
force_host_rebuild=0
update_api=0
build_host=1
simulator=0
library_type="auto"
profiler_type=""
audio_variant="${LIBGODOT_AUDIO_VARIANT:-no-record}"

case "$host_system" in
    Linux)
        host_platform="linuxbsd"
        cpus="$(nproc)"
        target_platform="linuxbsd"
    ;;
    Darwin)
        host_platform="macos"
        cpus="$(sysctl -n hw.logicalcpu)"
        target_platform="macos"
        lib_suffix="dylib"
        if [[ "$host_arch" == arm64 ]]; then
            host_build_options="arch=arm64 $macos_arm64_editor_options"
        else
            host_build_options="use_volk=yes angle=no"
        fi
    ;;
    *)
        echo "System $host_system is unsupported"
        exit 1
    ;;
esac


while [ "${1:-}" != "" ]
do
    case "$1" in
        --host-rebuild)
            force_host_rebuild=1
        ;;
        --host-debug)
            host_debug=1
        ;;        
        --host-release)
            host_debug=0
        ;;
        --update-api)
            update_api=1
            force_host_rebuild=1
        ;;
        --debug)
            debug=1
        ;;
        --dev)
            debug=1
            dev_build=1
        ;;
        --release)
            debug=0
        ;;
        --target)
            shift
            target_platform="${1:-}"
        ;;
        --no-target)
            target_platform=""
        ;;
        --no-host)
            build_host=0
        ;;
        --simulator)
            simulator=1
        ;;
        --target-arch)
            shift
            target_arch="${1:-}"
        ;;
        --library-type)
            shift
            library_type="${1:-}"
        ;;
        --profiler-type)
            shift
            profiler_type="${1:-}"
        ;;
        --no-record)
            audio_variant="no-record"
        ;;
        --with-recording)
            audio_variant="with-recording"
        ;;
        *)
            echo "Usage: $0 [--host-debug] [--host-rebuild] [--host-release] [--no-host] [--debug] [--release] [--update-api] [--target <target platform>] [--target-arch <target platform>] [--profiler-type <profiler type>] [--no-record|--with-recording]"
            exit 1
        ;;
    esac
    shift
done

case "$audio_variant" in
    no-record|with-recording) ;;
    *) echo "Unsupported LIBGODOT_AUDIO_VARIANT: $audio_variant" >&2; exit 1 ;;
esac

if [[ "$target_platform" == ios || "$target_platform" == android ]]; then
    # Embedded hosts select a trusted asset directory (--path) or bundled project (--main-pack).
    target_build_options="$target_build_options disable_path_overrides=no"
    if [[ "$audio_variant" == no-record ]]; then
        # Fail before any build: older pins silently ignore unknown SCons options.
        if ! grep -q 'BoolVariable("audio_input"' "$GODOT_DIR/SConstruct"; then
            echo 'This Godot pin lacks audio_input=no support; update the engine pin first.' >&2
            exit 1
        fi
        target_build_options="$target_build_options audio_input=no"
    else
        target_build_options="$target_build_options audio_input=yes"
    fi
    profile_args=(flags "$target_platform")
    if [[ "$simulator" == 1 ]]; then profile_args+=(--simulator); fi
    if [[ "$debug" == 1 || "$dev_build" == 1 ]]; then profile_args+=(--debug); fi
    mobile_flags=$(python3 "$BASE_DIR/tools/mobile_profile.py" "${profile_args[@]}")
    target_build_options="$target_build_options $mobile_flags"
elif [[ "$target_platform" == macos && "${target_arch:-$host_arch}" == arm64 ]]; then
    # The default target builds another editor and can overwrite the host binary.
    target_build_options="$macos_arm64_editor_options"
else
    target_build_options="$target_build_options opengl3=yes"
fi

if [ "$target_platform" = "ios" ]
then
    target="template_release"
    target_build_options="$target_build_options sdl=yes builtin_sdl=yes library_type=static_library"
    lib_suffix="a"
    if [ $simulator -eq 1 ]
    then
        if [[ "${LIBGODOT_IOS_SIMULATOR:-eagl}" == angle ]]; then
            if [[ "${target_arch:-arm64}" != arm64 ]] || ! grep -q ANGLE_ENABLED "$GODOT_DIR/platform/ios/detect.py"; then
                echo 'Simulator ANGLE requires arm64 and an engine pin with embedded iOS ANGLE support.' >&2
                exit 1
            fi
        fi
        target_build_options="$target_build_options ios_simulator=true"
    fi
    if [ "$target_arch" = "" ]
    then
        target_arch="arm64"
    fi
fi

if [ "$target_platform" = "android" ]
then
    target="template_release"
    if [ "$library_type" = "auto" ]
    then
        library_type="shared_library"
    fi
    if [ "$target_arch" = "" ]
    then
        target_arch="arm64"
    fi
    if [ "$library_type" = "static_library" ]
    then
        lib_suffix="a"
        target_build_options="$target_build_options library_type=static_library"
    else
        lib_suffix="so"
        target_build_options="$target_build_options library_type=shared_library"
    fi
fi

if [ "$target_arch" = "" ]
then
    target_arch="$host_arch"
fi

host_godot_suffix="$host_platform.$host_target"

if [ $host_debug -eq 1 ]
then
    host_build_options="$host_build_options dev_build=yes"
    host_godot_suffix="$host_godot_suffix.dev"
else
    host_build_options="$host_build_options" 
    # host_build_options="$host_build_options production=yes optimize=size lto=full"
fi

host_godot_suffix="$host_godot_suffix.$host_arch"

target_godot_suffix="$target_platform.$target"

if [ $debug -eq 1 ]
then
    if [ "$target_platform" = "ios" ] || [ "$target_platform" = "android" ] 
    then
        target="template_debug"
        target_godot_suffix="$target_platform.$target"
    fi
fi

if [ $dev_build -eq 1 ]
then
    target_build_options="$target_build_options dev_build=yes lto=none"
    target_godot_suffix="$target_godot_suffix.dev"
fi

if [ "$profiler_type" = "tracy" ]
then
    host_build_options="$host_build_options profiler=tracy"
    target_build_options="$target_build_options profiler=tracy"
elif [ "$profiler_type" = "perfetto" ]
then
    host_build_options="$host_build_options profiler=perfetto"
    target_build_options="$target_build_options profiler=perfetto"
fi

if [ $dev_build -eq 0 ] && [ $debug -eq 0 ]
then
    target_build_options="$target_build_options production=yes"
    # Release build
    if [ "$target_platform" = "android" ]
    then
        # Keep symbols for crash symbolication, but let Gradle strip them from the
        # distributed AAR and emit a separate native-symbols archive instead.
        target_build_options="$target_build_options debug_symbols=yes separate_debug_symbols=yes"
    elif [ "$target_platform" != "ios" ]; then
        target_build_options="$target_build_options optimize=speed_trace lto=full"
    fi
fi

target_godot_suffix="$target_godot_suffix.$target_arch"

host_godot="$GODOT_DIR/bin/godot.$host_godot_suffix"
target_godot="$GODOT_DIR/bin/libgodot.$target_godot_suffix.$lib_suffix"

mkdir -p $BUILD_DIR

if [ "$build_host" -eq 0 ]; then
    if [ "$update_api" -eq 1 ] || [ ! -s "$BUILD_GDEXTENSION_DIR/extension_api.json" ] || \
        [ ! -s "$BUILD_GDEXTENSION_DIR/gdextension_interface.h" ]; then
        echo '--no-host requires a previously generated API/header and cannot update API.'
        exit 1
    fi
fi

# A cached arm64 editor may still include Vulkan. Let SCons check its build flags.
if [[ "$build_host" == 1 && ( ! -x "$host_godot" || "$force_host_rebuild" == 1 ||
        "$host_platform.$host_arch" == macos.arm64 ) ]]; then
    if [[ "$force_host_rebuild" == 1 ]]; then
        rm -f "$host_godot"
    fi
    cd "$GODOT_DIR"
    scons p=$host_platform target=$host_target $host_build_options "cache_path=${SCONS_CACHE:-}"
    cp -vf "$host_godot" "$BUILD_DIR/godot"
fi

if [ $update_api -eq 1 ] || [ ! -f $BUILD_GDEXTENSION_DIR/extension_api.json ]
then
    mkdir -p $BUILD_GDEXTENSION_DIR
    cd $BUILD_GDEXTENSION_DIR
    $host_godot --headless --dump-extension-api --dump-gdextension-interface --dump-gdextension-interface-json
    python3 "$BASE_DIR/tools/prepare_godotcpp_api.py" \
        "$BUILD_GDEXTENSION_DIR/extension_api.json" \
        "$BUILD_GDEXTENSION_DIR/godotcpp_extension_api.json"

    echo "Successfully updated the GDExtension API and interface headers."
fi

if [ "$target_platform" = "" ]
then
    echo "No target selected."
    exit 0
fi

cd $GODOT_DIR
scons p=$target_platform target=$target arch=$target_arch $target_build_options swappy=no "cache_path=${SCONS_CACHE:-}"

if [[ "$audio_variant" == no-record && ( "$target_platform" == ios || "$target_platform" == android ) ]]; then
    audit_library="$target_godot"
    if [[ "$target_platform" == ios && "$simulator" -eq 1 ]]; then
        audit_library="${target_godot%.a}.simulator.a"
    fi
    if [[ "$target_platform" == android && "$library_type" == shared_library ]]; then
        case "$target_arch" in
            arm64) audit_abi=arm64-v8a ;;
            arm32) audit_abi=armeabi-v7a ;;
            *) echo 'Unsupported Android architecture for no-record audit' >&2; exit 1 ;;
        esac
        audit_build_type=release
        if [[ "$debug" -eq 1 ]]; then audit_build_type=debug; fi
        if [[ "$dev_build" -eq 1 ]]; then audit_build_type=dev; fi
        audit_library="$GODOT_DIR/platform/android/java/lib/libs/$audit_build_type/$audit_abi/libgodot_android.so"
    fi
    python3 "$BASE_DIR/tools/check_no_record.py" --platform "$target_platform" --library "$audit_library" \
        --manifest "$BUILD_DIR/audio-audits/$target_platform-$target-$target_arch-$simulator-no-record-audit.json"
fi

function godot_to_android_arch() {
    godot_arch="$1"
    case "$godot_arch" in
        arm64)
            echo "arm64-v8a"
            ;;
        arm32)
            echo "armeabi-v7a"
            ;;
        *)
            echo "Unsupported arch: $godot_arch"
            exit 1
    esac
}

if [ "$target_platform" = "android" ]
then
    android_arch="$(godot_to_android_arch $target_arch)"
    android_build_type="release"
    android_target_build_type="release"
    if [ $debug -eq 1 ]
    then
        android_build_type="debug"
        android_target_build_type="debug"
    fi
    if [ $dev_build -eq 1 ]
    then
        android_build_type="dev"
        android_target_build_type="dev"
    fi
    if [ "$library_type" = "shared_library" ]
    then
        target_godot="$GODOT_DIR/platform/android/java/lib/libs/$android_build_type/${android_arch}/libgodot_android.so"
    fi
    mkdir -p $BUILD_DIR/android/$android_target_build_type/${android_arch}
    rm -f $BUILD_DIR/android/$android_target_build_type/${android_arch}/libgodot_android.*
    cp -vf $target_godot $BUILD_DIR/android/$android_target_build_type/${android_arch}/libgodot_android.$lib_suffix
fi

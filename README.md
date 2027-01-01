# LibGodot for Android and iOS

This fork of [Migeran’s LibGodot](https://github.com/migeran/libgodot) packages
[Godot Engine](https://github.com/godotengine/godot) for use inside mobile apps.
The host app controls the engine lifecycle and supplies the native surfaces
where Godot renders its windows.

This fork maintains the mobile build scripts, packages the engine with matching
C++ bindings, and checks the resulting SDK in CI. For an example of how an app
uses the SDK, see [Preeternal/react-native-godot](https://github.com/Preeternal/react-native-godot).

## Choosing a version

The `libgodot_48` branch targets Godot 4.8. It is under validation.
On Apple platforms, `libgodot_create_godot_instance` now takes three arguments.
Hosts using the five-argument API must resolve
`libgodot_create_godot_instance_with_logger` before switching SDKs.
Both use `libgodot_destroy_godot_instance`. Android keeps its JNI entry point.

For Godot 4.7.2, download the [SDK release](https://github.com/Preeternal/libgodot/releases/tag/4.7.2.preeternal.2)
or use the tag `4.7.2.preeternal.2` in the clone command below and follow the
instructions at that tag. The maintenance branch is `libgodot_47`.

## Getting the source

The mobile build uses two of the four submodules listed in [.gitmodules](.gitmodules).
The commands below use HTTPS for both, overriding the engine’s SSH URL locally.

```sh
git clone --branch libgodot_48 https://github.com/Preeternal/libgodot.git
cd libgodot
git config submodule.godot.url https://github.com/Preeternal/godot.git
git submodule update --init godot godot-cpp
git submodule status godot godot-cpp
```

The [Godot](godot) and [godot-cpp](godot-cpp) submodule entries pin the exact
revisions for each SDK commit. Run `git ls-tree HEAD godot godot-cpp` to see
both pins. The 4.8 branch uses a fork of Migeran’s bindings that resets the
interface after failed loads and between engine instances.
The build generates bindings from the pinned engine’s API.
Existing clones can pick up the new remote with `git submodule sync -- godot-cpp`
before updating submodules.

## SDK packages

| Target | Contents |
| --- | --- |
| Android | AAR, local Maven repository and C++ SDK for `arm64-v8a` and `armeabi-v7a` |
| iOS | Engine and godot-cpp XCFrameworks for ARM64 devices and Simulator |

The default engine contains GLES and Vulkan on Android, Metal and GLES on
iPhone, and GLES on Simulator. Select a compiled driver before creating the
instance. On iOS, pair Metal with `mobile` and `CAMetalLayer`, or OpenGL ES 3
with `gl_compatibility` and `CAEAGLLayer`.
The [optional arm64 Simulator build](doc/CI.md#optional-arm64-simulator-angle)
keeps system GLES and adds `opengl3_angle` with `gl_compatibility` and
`CAMetalLayer`. The device slice is independent of this option.

[Mobile release profiles](doc/CI.md#mobile-release-profiles) let you build
one platform, select a single driver and optimize for size or speed.
The iOS `gles` profile omits the Godot Metal driver and RenderingDevice on
iPhone. The release matrix pairs it with the same EAGL and ANGLE Simulator
slice options as `standard`, with or without microphone capture. Preview
a configuration without compiling anything.

```sh
LIBGODOT_ANDROID_GRAPHICS=gles LIBGODOT_OPTIMIZE=size ./build_prebuilt_release.sh --platform android --plan
LIBGODOT_IOS_GRAPHICS=gles LIBGODOT_IOS_SIMULATOR=angle python3 -B tools/mobile_profile.py plan ios
```

## Building from source

The examples assume a macOS host with Python 3.14+, SCons and Xcode. Android builds
also require the Android SDK and NDK. See the [profile workflow](.github/workflows/libgodot_48_profile.yml)
for the toolchain setup.

On Apple Silicon the host editor uses Metal and OpenGL Compatibility without
Vulkan or ANGLE. Run `./build_libgodot.sh --no-target --host-release` to refresh
`build/godot`. SCons checks existing arm64 editor binaries for changed build
options. Use `--no-host` to skip the editor when reusing a generated API.

Generate the API once, then run the command for your target.

```sh
./build_libgodot.sh --no-target --host-release --update-api

# iOS device
./build_libgodot.sh --no-host --target ios --release

# iOS Simulator
./build_libgodot.sh --no-host --target ios --release --simulator

# Android ARM64
./build_libgodot.sh --no-host --target android --release --target-arch arm64
```

These commands build individual libraries. To package the full mobile SDK,
follow [Local release packaging](doc/CI.md#local-release-packaging).

### Audio

Mobile builds include playback and omit microphone capture by default
(`no-record`). For microphone support, pass `--with-recording` to
`build_libgodot.sh` in a separate clean checkout. See
[Mobile audio variants](doc/Audio-variants.md) for packaging and verification.

### Android C++ headers

`build_godotcpp_android.sh` packages each ABI with its matching static library,
headers and ABI layout manifest:

```text
godot-cpp-android/
  arm64-v8a/
    libgodot-cpp.a
    include/
    abi-layout.json
  armeabi-v7a/
    libgodot-cpp.a
    include/
    abi-layout.json
```

Consumers must select the headers and library for the same `ANDROID_ABI`.
Mixing ARM32 headers with ARM64 libraries can corrupt generated builtin-wrapper
storage, so the package checks generated layouts and C++ sizes against the API
dump.

Use the same ABI directory for both paths in CMake.

```cmake
set_target_properties(godot-cpp PROPERTIES
    IMPORTED_LOCATION "${LIBGODOT_CPP_DIR}/${ANDROID_ABI}/libgodot-cpp.a")
target_include_directories(godot-cpp INTERFACE
    "${LIBGODOT_CPP_DIR}/${ANDROID_ABI}/include")
```

## Continuous integration

The [build workflow](.github/workflows/libgodot_48_builds.yml) runs on pushes to
`libgodot_48`, pull requests into that branch, pull requests from it to
`master`, and manual dispatch. On 4.8,
Linux generates the shared API once. Android builds and packages on Linux
even when macOS runners are unavailable. iOS packages separately on macOS. The
[contract checks](.github/workflows/libgodot_48_contract.yml) cover public headers,
generated bindings and engine lifecycle on macOS.
For manual runs, select **LibGodot 4.8 Builds** and choose `libgodot_48`
under **Use workflow from**. The defaults build the
[full release matrix](doc/CI.md#release-matrix) with both audio modes and Simulator ANGLE.
Choose [a release mode](doc/CI.md#github-releases) to build only, prepare a
draft with all 24 assets or publish after verification. Only the last two
modes can write to GitHub. The selected tag sets the SDK version and selects
the [release notes](releases/).

For a [local release set](doc/CI.md#local-release-packaging) run
`./build_prebuilt_release.sh --both` in a clean pinned checkout. This builds twelve
engine packages and one pair of shared C++ binding archives. The legacy Swift
sample targets older APIs and is outside this SDK's validation matrix.

See [CI and artifact verification](doc/CI.md) for build manifests and checksums.
Test rendering, input and lifecycle in the host app on each target device.

## Credits

Thanks to the Godot contributors for the engine and C++ bindings, and to
[Migeran](https://github.com/migeran/libgodot) for the LibGodot implementation
and embedding design. Migeran credits [Faolan-Rad’s LibGodot proposal](https://github.com/godotengine/godot/pull/72883)
as the basis for host registration through GDExtension and changes to the build system.

## Licensing

Preeternal's original code in [tools/](tools/) is [MIT-licensed](tools/LICENSE).
See [LICENSE.md](LICENSE.md) for the scope, inherited packaging files, engine,
bindings and third-party notices. See the [4.7.2 build notes](doc/CI.md#rebuilding-472preeternal2)
for the earlier playback-only iOS release.

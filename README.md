# LibGodot for Android and iOS

This fork of [Migeran’s LibGodot](https://github.com/migeran/libgodot) packages
[Godot Engine](https://github.com/godotengine/godot) for use inside mobile apps.
The host app controls the engine lifecycle and supplies the native surfaces
where Godot renders its windows.

This fork maintains the mobile build scripts, packages the engine with matching
C++ bindings, and checks the resulting SDK in CI. For an example of how an app
uses the SDK, see [Preeternal/react-native-godot](https://github.com/Preeternal/react-native-godot).

## Choosing a version

For Godot 4.7.2, download the [SDK release](https://github.com/Preeternal/libgodot/releases/tag/4.7.2.preeternal.2)
or build from the same tag using the commands below. The maintenance branch is
`libgodot_47`.

The `libgodot_48` branch is for the 4.8 port. It still pins the 4.7.2 engine
and bindings while work on the [4.8 engine branch](https://github.com/Preeternal/godot/tree/libgodot-4.8)
is pending.

## Getting the source

The mobile build uses two of the four submodules listed in [.gitmodules](.gitmodules).
The commands below use HTTPS for both, overriding the engine’s SSH URL locally.

```sh
git clone --branch 4.7.2.preeternal.2 https://github.com/Preeternal/libgodot.git
cd libgodot
git config submodule.godot.url https://github.com/Preeternal/godot.git
git submodule update --init godot godot-cpp
git submodule status godot godot-cpp
```

The release pins [Preeternal/godot](https://github.com/Preeternal/godot) at
`7e8d419ff9` and [migeran/godot-cpp](https://github.com/migeran/godot-cpp)
at `ace561a`. The build generates bindings from the pinned engine’s API.

## SDK packages

| Target | Contents |
| --- | --- |
| Android | AAR, local Maven repository and C++ SDK for `arm64-v8a` and `armeabi-v7a` |
| iOS | Engine and godot-cpp XCFrameworks for ARM64 devices and Simulator |

On iOS, select the renderer before creating the engine instance. Use Metal
(`metal`, `mobile`, `CAMetalLayer`) on devices and OpenGL ES 3
(`opengl3`, `gl_compatibility`, `CAEAGLLayer`) in Simulator.

## Building from source

The examples assume a macOS host with Python 3, SCons and Xcode. Android builds
also require the Android SDK and NDK. See the [build workflow](.github/workflows/libgodot_builds.yml)
for the toolchain setup.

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

The [build workflow](.github/workflows/libgodot_builds.yml) runs on pushes to
`libgodot_47` and `libgodot_48`, pull requests and manual dispatch. It builds
a macOS editor to generate the API, then packages the mobile libraries. The
[contract checks](.github/workflows/libgodot_contract.yml) cover public headers,
generated bindings and engine lifecycle on macOS.

See [CI and artifact verification](doc/CI.md) for build manifests and checksums.
Test rendering, input and lifecycle in the host app on each target device.

## Credits

Thanks to the Godot contributors for the engine and C++ bindings, and to
[Migeran](https://github.com/migeran/libgodot) for the LibGodot implementation
and embedding design. Migeran credits [Faolan-Rad’s LibGodot proposal](https://github.com/godotengine/godot/pull/72883)
as the basis for host registration through GDExtension and changes to the build system.

The SDK release uses the licenses included with
[Godot](https://github.com/Preeternal/godot/blob/7e8d419ff9f365d57d00dad067d9c33f0438401a/LICENSE.txt)
and [godot-cpp](https://github.com/migeran/godot-cpp/blob/ace561a285e8a2374e3d61457032d2e14afd5d03/LICENSE.md).

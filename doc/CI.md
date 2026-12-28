# Continuous integration

The [build workflow](../.github/workflows/libgodot_builds.yml) runs on pushes to
`libgodot_47` and `libgodot_48`, pull requests and manual dispatch. Each run
checks out the exact Godot and godot-cpp commits pinned by the SDK over HTTPS.
Check the build manifest for the engine revision during a version transition.
These jobs do not use SwiftGodot or SwiftGodotKit.

Mobile targets default to the [no-record audio variant](Audio-variants.md).
Manual dispatch can select graphics, optimization and microphone support.
Both audio variants retain playback.
The host editor and macOS contract jobs keep their regular audio configuration.

## Build pipeline

One macOS host job builds the editor and generates the extension API and
interface headers. Native jobs consume this same verified contract with
`--no-host`; Android ARM32 and ARM64 libraries build in parallel. Package jobs
use the native outputs to create the Android AAR/C++ SDK and iOS XCFrameworks.

SCons caches retain compiled objects, including when a later packaging step
fails. A fixed Python hash seed keeps generated C++ declaration ordering
consistent. Already-compressed iOS archives are uploaded without another
compression pass.

Native libraries are built in this repository's workflow so that the build
flags, generated headers, bindings and packages are checked together. Binaries
from other workflows or repositories are not reused automatically.

## Validation

- Android architecture, public exports and ELF LOAD alignment: at least 16 KiB
  for ARM64 and 4 KiB for ARM32.
- Per-ABI godot-cpp headers and builtin storage sizes, checked against the API
  dump with NDK C/C++ syntax checks.
- iOS architecture, public SDL device functions and definitions for any
  referenced iOS helpers. Check the selected device drivers and OpenGL ES 3 on Simulator archives.
- Final XCFramework architecture/platform metadata, deployment targets,
  exported LibGodot entry points, framework dependencies and binary hashes.
- Public C headers, generated bindings, drawable contracts, instance cleanup
  and recreate smoke checks.
- Source revisions, generated contract hashes and complete artifact inventories.
- For no-record mobile builds, absence of microphone API references and retained
  audio output references in native libraries and final packages.

Each native job installs the AccessKit version pinned by Godot. The iOS
packaging job needs its own copy because it runs in a separate checkout.
Godot 4.8 enables the screen reader driver when the SDK is present. Its
static iOS archive leaves AccessKit calls unresolved until the framework
link. When those references exist, the packager adds the matching arm64
library from AccessKit.xcframework (device or Simulator) to the inherited
linker flags. Archives built without AccessKit need no extra library.

The iOS framework links from three roots used by dynamic hosts. The standard
`libgodot_create_godot_instance` takes three arguments. Hosts that pass a log
callback and context must resolve `libgodot_create_godot_instance_with_logger`.
Both use `libgodot_destroy_godot_instance`. The package check requires all three
exports after stripping. Loading every archive member also pulls
in unused SDL HID, HarfBuzz and ICU code with unresolved dependencies.
Mobile templates and the macOS lifecycle test set `disable_path_overrides=no`.
Only pass trusted launch arguments. Android hosts select an asset directory
with `--path` and iOS hosts select a bundled pack with `--main-pack`.

The iOS C++ bindings use `ios_min_version=15.0` to match the engine.
The godot-cpp pin defaults to iOS 12, which the Xcode 27 libc++ headers
flag as unsupported.

After stripping, both engine slices must target iOS 15.0. GLES requires
rasterizer type identities and evidence of the EAGL provider. The optional
dual-provider Simulator slice uses GLAD and checks the Apple loader, ANGLE
window type, EGL entry table, Metal renderer and private symbol boundary. Metal requires defined Metal
driver methods. System framework dependencies alone cannot identify a driver. The macOS lifecycle host runs each scenario
in a separate process and checks its own success marker (`reject`, `unstarted`,
`stop`, `destroy`, `recreate`, `recover`).

GPU rendering, input and lifecycle behavior must also be tested in consumer
applications on the relevant devices and renderers. Compilation and package
checks alone do not establish runtime compatibility.

## Workflow artifacts

| Artifact | Contents |
| --- | --- |
| libgodot-host | macOS editor, generated API/interface, drawable checks and provenance |
| libgodot-android-arm64 / libgodot-android-arm32 | Native library, C++ runtime, symbols and source/contract manifest for one ABI |
| libgodot-android | ARM64/ARM32 engine libraries, AAR, local Maven ZIP, per-ABI C++ SDK, separate symbol ZIPs, manifests and logs |
| libgodot-ios-device | ARM64 device static library, generated contract, source/renderer manifests and tools |
| libgodot-ios-simulator | ARM64 Simulator static library, generated contract, source/renderer manifests and tools |
| libgodot-macos | ARM64 template_debug shared library, editor, generated contract, manifest and tools |
| libgodot-ios-xcframeworks | Engine and godot-cpp XCFramework archives, engine dSYMs, renderer metadata, native input provenance and logs |
| libgodot-contract | API/binding compilation and public C ABI lifecycle/recreate diagnostics |

All workflow artifact names above end in `-no-record` or `-with-recording`.
Mobile native and package jobs also include the platform's non-default profile
before that suffix. The host, macOS and reusable contract jobs share the audio
suffix only. Android packages include a local Maven ZIP, AAR and zipped C++ SDK.

The host editor uses Vulkan with Volk and Metal, so it does not require a
MoltenVK SDK. `tools/engine_config.py` reads the pinned engine's NDK requirement
without importing its SCons modules.

## Artifact verification

Each successful job writes `artifacts-manifest.json` with engine, build-repository
and binding commits; run ID/attempt; tool versions; build flags; and SHA-256/size
inventory. Download the complete artifact into its own directory, then verify
it from the matching repository and submodule checkout:

```sh
python3 tools/artifact_manifest.py /path/to/downloaded-artifact --verify
```

Use the same checkout, profile environment variables and audio selection.
Verification checks the gitlinks, source tree, inventory, build scripts and all
four delivered API files. It inspects audio references in the native binaries
and checks the no-record audit against each library. In CI each consumer also
requires its expected producer stage. Both packaging jobs compare all four
contract files between their inputs. These checks detect mismatched inputs.
Authenticate the release index independently when distributing the SDK.
Package and contract jobs verify native inputs before consuming them. Inputs
must come from the same workflow run and attempt. When retrying a workflow,
run the producers and consumers together rather than mixing attempts.

Failed jobs retain logs and may upload incomplete diagnostics without a
manifest. Such uploads are not complete binary packages.

## Android Maven ZIP

Local release builds and CI call [package_android.py](../tools/package_android.py)
after staging both native ABIs. Godot 4.8 provides a `templateRelease`
publication. The SDK passes [an init script](../tools/prebuilt.init.gradle)
only to this Gradle invocation to set the `:lib` coordinates, add a temporary
file repository and disable signing for this local ZIP. No remote publish
task is selected. The pinned project registers an ARM64 native build task by
default. Excluding that task preserves the engine libraries built with the SDK
flags. SCons must still be on PATH during Gradle configuration.

Before copying the ZIP, the packager checks the POM, Maven paths, version and
both ARM library entries. The published AAR must match the assembled AAR byte
for byte. [Renderer checks](../tools/check_android_renderers.py) look for the
selected embedded window and backend methods in each unstripped engine, reject
excluded providers, then compare its ELF `.text` hash to the packaged library
and check LOAD alignment. The [audio checks](Audio-variants.md) cover both variants.
Only the release packaging path has been adapted to 4.8.

## Local release packaging

In a clean checkout with the required build toolchains installed, prepare
the same AccessKit SDK as CI before building the host and mobile targets.

```sh
(cd godot && python3 misc/scripts/install_accesskit.py)
./build_prebuilt_release.sh
python3 tools/artifact_manifest.py build/prebuilt/release/no-record --verify
```

The default combined SDK goes to `build/prebuilt/release/no-record`. The
workflows do not publish releases.

To build a complete set from a single checkout, use the same setup and run

```sh
./build_prebuilt_release.sh --both --plan
./build_prebuilt_release.sh --both
python3 tools/release_set.py "build/prebuilt/sets/$(git rev-parse --short HEAD)" --verify
```

The builds run sequentially under one lock. Each audio directory contains
its own engine ZIPs, Android symbol ZIP, four API files and evidence. The
two shared C++ ZIPs are built once alongside the first variant (`no-record`).
Use `release.json` to locate the eight archives and verify SHA-256 values,
source revisions, API and both Maven versions. Only a complete pair produces
an index. Completed sets are preserved. Use a separate checkout to build
another set for the same commit. For a custom Maven base, keep the same
`GODOT_PUBLISH_VERSION` for the build and index verification.

## Mobile release profiles

The local release script and manual **LibGodot Builds** workflow use the
same [profile definitions](../tools/mobile_profile.py). Pushes and pull
requests build only the defaults. Each run builds one selected configuration.

| Environment variable | Dispatch input | Default | Other values |
| --- | --- | --- | --- |
| `LIBGODOT_ANDROID_GRAPHICS` | `android_graphics` | `standard` (GLES + Vulkan) | `gles`, `vulkan` |
| `LIBGODOT_IOS_GRAPHICS` | `ios_graphics` | `standard` (Metal + GLES) | `gles`, `metal` |
| `LIBGODOT_IOS_SIMULATOR` | `ios_simulator` | `eagl` (system GLES) | `angle` (EAGL and ANGLE on Metal) |
| `LIBGODOT_OPTIMIZE` | `optimization` | `speed_trace` (-O2) | `size` (-Os) |
| `LIBGODOT_AUDIO_VARIANT` | `audio_variant` | `no-record` | `with-recording` |

Graphics values other than `standard` select a single device driver. GLES-only
devices set `rendering_device=no`. On the pinned Android engine, disabling
Vulkan alone leaves an RD destructor calling a Vulkan-only function.
Simulator always uses GLES with the existing RD setting. Its provider selection is independent of the device profile.
Single-driver engines cannot fall back to a driver omitted at build time.
Confirm support on the intended hardware before distribution.

Optimization applies to the mobile release engines, including Simulator.
Android retains both ARM ABIs and `lto=none`. iOS retains `lto=full`. The host
and C++ binding build settings stay independent. Use separate platform runs
to choose different optimizations or microphone modes.

```sh
# Print the planned flags, directory and Android coordinate without compiling.
LIBGODOT_ANDROID_GRAPHICS=gles LIBGODOT_OPTIMIZE=size ./build_prebuilt_release.sh --platform android --plan

# Build only the iOS SDK and verify the result with the same selection.
export LIBGODOT_IOS_GRAPHICS=metal LIBGODOT_OPTIMIZE=size
./build_prebuilt_release.sh --platform ios
python3 tools/artifact_manifest.py build/prebuilt/release/ios-metal-size-no-record --verify
```

Omit `--platform` for both platforms. Use `--no-host` only after a release run
created a verified host manifest in `build/gdextension` at the same pin. Use separate clean checkouts
for concurrent builds. SCons, Gradle and Xcode share intermediates within
a checkout. A local lock prevents simultaneous release runs there.

The standard `speed_trace` configuration retains the original archive
names and Maven versions. Other engine archives and Android coordinates
insert `-<graphics>-<optimization>` before the audio suffix. Maven omits
`-no-record`, so Android GLES size uses `4.8.0.preeternal.1-rc.1-gles-size`
or `4.8.0.preeternal.1-rc.1-gles-size-with-recording`. Changing only iPhone
graphics leaves those coordinates unchanged. Single-platform directories
start with the platform. Combined custom directories include both selections.
Rebuilding replaces the selected directory after verification. Keep published
binaries immutable and use a fresh Maven base version for a new release.

### Optional arm64 Simulator ANGLE

The manual workflow fetches the [pinned Simulator ZIP](https://github.com/godotengine/godot-angle-static/releases/tag/chromium%2F8118.1)
only in the iOS packaging job when selected. For local builds, fetch it once
before packaging. The download and the packager both verify the SHA-256
in [mobile_profile.py](../tools/mobile_profile.py). The packager checks the
three archive names and their Mach-O architectures and platforms.

```sh
export LIBGODOT_IOS_SIMULATOR=angle
./build_prebuilt_release.sh --platform ios --plan
python3 tools/ios_angle.py --download
./build_prebuilt_release.sh --platform ios
python3 tools/artifact_manifest.py build/prebuilt/release/ios-sim-angle-no-record --verify
```

The Simulator artifact, engine cache and combined package add `-sim-angle`
before the audio suffix. The device artifact and its cache keep the original
name. The package contains one Simulator slice. Static libANGLE, libEGL and
libGLES are linked only into that slice. The pinned release relies on the
engine's ASTC decoder and needs a [thread naming function](../tools/angle_thread_name.cpp).
The Simulator framework exposes the three LibGodot entry points and keeps
the GL providers private. Before redistribution include the applicable notices
for [the build configuration](https://github.com/godotengine/godot-angle-static/blob/f02e3f66285540f57ac344f5a82234ab58373175/LICENSE.md),
[ANGLE](../godot/thirdparty/angle/LICENSE) and bundled third-party code.

Pass `--rendering-method gl_compatibility` with one of these arguments before
creating the instance. Set layer bounds and contents scale before attachment.

| Driver | Layer | GL entry points |
| --- | --- | --- |
| `--rendering-driver opengl3` (default GLES) | CAEAGLLayer | Apple OpenGLES |
| `--rendering-driver opengl3_angle` | CAMetalLayer | ANGLE via eglGetProcAddress |

The Godot Metal driver stays disabled on Simulator. The ANGLE path logs
the EGL vendor and GL renderer through the existing logger. Initialization
failure does not retry with EAGL. To build the control SDK, unset
`LIBGODOT_IOS_SIMULATOR`. Neither device nor Android requires these archives.

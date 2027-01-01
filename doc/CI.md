# Continuous integration

The [build workflow](../.github/workflows/libgodot_48_builds.yml) runs on pushes to
`libgodot_48`, pull requests into that branch, pull requests from it to
`master`, and manual dispatch. Each run
checks out the exact Godot and godot-cpp commits pinned by the SDK over HTTPS.
Check the build manifest for the engine revision during a version transition.
These jobs do not use SwiftGodot or SwiftGodotKit.

Push and pull request builds use the [no-record audio variant](Audio-variants.md).
Manual dispatch can select a single experiment or the complete release.
Each [profile job](../.github/workflows/libgodot_48_profile.yml) uses Python 3.14
with the standard Zstd module. Each job builds one platform configuration.
Both audio variants retain playback.
The host editor and macOS contract jobs keep their regular audio configuration.

## Build pipeline

On 4.8, one Ubuntu job builds a Linux editor and generates the API and interface
files for the whole run. Three independent paths consume that verified output.

- Ubuntu builds Android ARM32 and ARM64 in parallel. The Android AAR and C++
  SDK job waits only for these two ABIs in its audio profile.
- macOS builds the iPhone and Simulator slices in parallel. Each iOS package
  job waits only for its two slices.
- macOS builds a native editor for the lifecycle tests and a debug library
  once per run. The contract checks use the same API as both mobile SDKs.

If macOS runners are unavailable, successful Android packages remain available
in Actions even if the overall run fails. Only a successful run with both
audio profiles can produce the complete [release set](#manual-release-assets).

SCons caches retain compiled objects, including when a later packaging step
fails. A fixed Python hash seed keeps generated C++ declaration ordering
consistent. Already-compressed iOS archives are uploaded without another
compression pass.

Native libraries are built in this repository's workflow so that the build
flags, generated headers, bindings and packages are checked together. Binaries
from other workflows or repositories are not reused automatically.

## Validation

Before building the editor, run the same loader check as the Linux job with
`python3 -B -m unittest discover -s tools -p 'test_gdextension.py' -v`.
It compares godot-cpp lookups and resets with the pinned interface JSON and
rejects new deprecated dependencies and any missing reset. The macOS contract
also runs the binding lifecycle test against two simulated function tables
with the generated SDK headers and checks recovery after partial loads. Mobile profiles
explicitly enable compatibility code because godot-cpp still loads
`mem_alloc`. This source check cannot verify runtime function addresses.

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
`stop`, `destroy`, `recreate`, `recover`). The contract job also fails on
ObjectDB leak warnings or script errors in the host and headless shutdown logs.
The host and its test scene come from the pinned Godot commit. Check that
revision when interpreting the contents of `lifecycle.log`.

GPU rendering, input and lifecycle behavior must also be tested in consumer
applications on the relevant devices and renderers. Compilation and package
checks alone do not establish runtime compatibility.

## Workflow artifacts

| Artifact | Contents |
| --- | --- |
| libgodot-host | API and interface files generated on Linux, drawable checks, logs and provenance |
| libgodot-android-arm64 / libgodot-android-arm32 | Native library, C++ runtime, symbols and source/contract manifest for one ABI |
| libgodot-android | ARM64/ARM32 engine libraries, AAR, local Maven ZIP, per-ABI C++ SDK, separate symbol ZIPs, manifests and logs |
| libgodot-ios-device | ARM64 device static library, generated contract, source/renderer manifests and tools |
| libgodot-ios-simulator | ARM64 Simulator static library, generated contract, source/renderer manifests and tools |
| libgodot-macos | ARM64 template_debug shared library, editor, generated contract, manifest and tools |
| libgodot-ios-xcframeworks | Engine and godot-cpp XCFramework archives, engine dSYMs, renderer metadata, native input provenance and logs |
| libgodot-contract | API/binding compilation and public C ABI lifecycle/recreate diagnostics |
| libgodot-release-assets | 24 release files, available with `audio_variant=both` after all checks pass |

Only mobile native and package artifacts end in `-no-record` or `-with-recording`.
Non-default platform profiles appear before that suffix. For example, with
standard graphics and speed_trace, download `libgodot-android-no-record` for
the playback-only Maven ZIP, AAR, zipped C++ SDK and separate ABI symbols.

The macOS arm64 editor uses Metal and OpenGL Compatibility. Disabling Vulkan
keeps the editor's RenderingDevice probe on Metal even when Compatibility is
active. The macOS contract checks the built editor's driver list in
`editor-help.txt`. The separate macOS debug library still builds Vulkan with
Volk and Metal. Intel Mac editors retain Vulkan with Volk and OpenGL.

`tools/engine_config.py` reads the pinned engine's NDK requirement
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

## Release matrix

The [release matrix](../tools/release_matrix.py) drives local `--both` runs and
the Actions `audio_variant=both` selection. Each row builds once with
`no-record` and once with `with-recording`. Both retain playback. A consumer
chooses one row and audio mode per platform independently. The default on
each platform is `standard` with `speed_trace` and `no-record`.

| Platform | Consumer selection | Device drivers | Engine optimization | Archive pattern |
| --- | --- | --- | --- | --- |
| Android | `standard` | GLES + Vulkan | `speed_trace` | `libgodot-android-<audio>.zip` |
| Android | `gles` | GLES only | `speed_trace` | `libgodot-android-gles-speed_trace-<audio>.zip` |
| Android | `gles-size` | GLES only | `size` | `libgodot-android-gles-size-<audio>.zip` |
| iOS | `standard` | Metal + GLES | `speed_trace` | `libgodot-sim-angle-<audio>.xcframework.zip` |
| iOS | `gles` | GLES only | `speed_trace` | `libgodot-gles-speed_trace-sim-angle-<audio>.xcframework.zip` |
| iOS | `standard-size` | Metal + GLES | `size` | `libgodot-standard-size-sim-angle-<audio>.xcframework.zip` |

Android includes ARM64 and ARM32. GLES-only device builds disable RenderingDevice.
All iOS profiles include an arm64 iPhone slice and an arm64 Simulator slice
with EAGL and ANGLE. Only the Simulator links ANGLE. The compiler settings are
`speed_trace` (-O2) or `size` (-Os), with LTO off on Android and full LTO on iOS.
The [single-build controls](#mobile-release-profiles) also support experiments
outside this table.

## Local release packaging

In a clean checkout with the required build toolchains installed, prepare
the same AccessKit SDK as CI before building the host and mobile targets.

```sh
(cd godot && python3 misc/scripts/install_accesskit.py)
./build_prebuilt_release.sh
python3 tools/artifact_manifest.py build/prebuilt/release/no-record --verify
```

The default combined SDK goes to `build/prebuilt/release/no-record`. Local
scripts do not publish releases.

To build a complete set from a single checkout, use the same setup and run

```sh
./build_prebuilt_release.sh --both --plan
python3 tools/ios_angle.py --download
./build_prebuilt_release.sh --both
python3 tools/release_set.py "build/prebuilt/sets/$(git rev-parse --short HEAD)" --verify
```

The twelve builds run sequentially under one lock, with separate engine cache
directories when `SCONS_CACHE` is set. Each package under `inputs/` keeps its
manifest, four API files, reports and ZIPs. The script hard-links those ZIPs
into `no-record/` or `with-recording/`. The two shared C++ SDKs are built once
with the standard playback-only engines. Preserve the inputs for verification
and staging. Consumers need only `release.json` and the selected relative paths.
The [SDK manifest](#sdk-manifest) is written only after all 20 archives pass
verification. Completed sets are preserved. Use a separate checkout to build
another set for the same commit.

To match a specific Actions tag, export
`GODOT_PUBLISH_VERSION` with that tag before building. Keep it set through
index verification and staging. It also determines the engine version.

## GitHub releases

Open **Actions → LibGodot 4.8 Builds → Run workflow**. Choose
**libgodot_48** under **Use workflow from**. Enter the new tag in `release_tag`. For the first candidate,
use `4.8.0.preeternal.1-rc.1` with the form defaults of `standard` graphics on
both platforms, `speed_trace`, `ios_simulator=angle` and `audio_variant=both`.
The form defaults select the entire [release matrix](#release-matrix).
Choose one audio mode for a custom experiment in `build` mode. Push and pull
request builds use standard graphics, EAGL and playback only and cannot publish.

| Mode | Result after verification |
| --- | --- |
| `build` (default) | Downloadable Actions artifacts. Selecting `both` also prepares the full set. No GitHub release or tag. |
| `draft` | New draft with notes and 24 attached files. Review, edit and publish it from Releases. |
| `publish` | New draft followed by automatic publication after GitHub confirms all 24 file digests. |

### Before a release

1. Commit a nonempty UTF-8 Markdown file at `releases/<tag>.md` on the selected
   branch. See the [first RC notes](../releases/4.8.0.preeternal.1-rc.1.md).
   Include the applicable [licensing information](../LICENSE.md). Check that
   the selected drivers, asset names and compatibility notes match the release.
2. Choose an unused `4.8.0.preeternal.N-rc.M` for a prerelease or
   `4.8.0.preeternal.N` for a stable release. Both numbers start at 1.
   The tag supplies the Godot status and Maven base. The package checks verify
   the generated API header, Maven coordinates and source commits. Only
   `build` accepts an empty tag, using the [local default](../tools/release_version.py).
3. For `draft` and `publish`, select `both`. Preflight rejects custom graphics,
   Simulator or optimization settings with this selection. Before uploading,
   the workflow checks exact asset names, profile IDs, Maven versions, archive
   sizes, SHA-256 values and the twelve package manifests in `provenance.zip`.
   When changing CI, copy the three `.github/workflows/libgodot_48_*.yml`
   files unchanged to `master`. Keep the existing 4.7 workflows there.
   Only the selected `libgodot_48` commit supplies the scripts, engine pins
   and release notes. A new notes file alone needs no update to `master`.
   [GitHub restricts release creation](https://docs.github.com/en/rest/releases/releases#create-a-release)
   when the target commit changes workflows relative to the default branch.
   The build jobs use read-only permissions. Only the final manual release
   job requests `contents: write` with the built-in token.

The workflow targets the exact run SHA even if the branch advances.
It checks for an existing tag before compilation and checks for tags, drafts
and published releases again before uploading. A failure before upload leaves
no release. A partial upload or digest mismatch may leave a draft. Inspect it
before retrying. Existing releases and tags are never overwritten. To finish
a successful `draft`, publish it in the UI instead of starting another run.
If a runner fails before staging, rerun all jobs to keep all inputs on the
same attempt.

With the [GitHub CLI](https://cli.github.com/manual/gh_workflow_run), the
equivalent dispatch for a build without publication is

```sh
gh workflow run libgodot_48_builds.yml --ref libgodot_48 \
  -f mode=build -f release_tag=4.8.0.preeternal.1-rc.1 \
  -f android_graphics=standard -f ios_graphics=standard \
  -f ios_simulator=angle -f optimization=speed_trace -f audio_variant=both
```

## Manual release assets

For manual upload, choose `build` with `audio_variant=both`. Download
`libgodot-release-assets` from Actions within 14 days. Extract the outer ZIP
and run `shasum -a 256 -c SHA256SUMS` inside it. Check `tag` and
`revisions.libgodot` in `mobile-release.json`. Create that tag at the recorded
commit and attach the 24 files individually to the release. Leave the inner
ZIPs intact so consumers can fetch them by name.

For the local equivalent, use a clean Apple Silicon checkout with the pinned
submodules, Xcode, SCons, Python 3.14+, JDK 17 and Android SDK with the NDK
reported by `python3 tools/engine_config.py`. Set `ANDROID_HOME` to that SDK.

```sh
(cd godot && python3 misc/scripts/install_accesskit.py)
python3 tools/ios_angle.py --download
./build_prebuilt_release.sh --both --plan
./build_prebuilt_release.sh --both
sha=$(git rev-parse --short HEAD)
python3 -B tools/release_assets.py "build/prebuilt/sets/$sha" "build/assets/$sha"
(cd "build/assets/$sha" && shasum -a 256 -c SHA256SUMS)
```

For an existing verified set on the same clean revision and tag, run only
the last three commands. The destination must be new. Review
[licensing by component](../LICENSE.md) and third-party coverage before
redistribution. Use the commit in `mobile-release.json` for the tag.
Upload the files individually to one release. Keep the names and checksums.

| Files | Count | Contents |
| --- | ---: | --- |
| Android engine ZIPs from the [matrix](#release-matrix) | 6 | One Maven repository per ZIP with one AAR for ARM64 and ARM32 |
| iOS engine XCFramework ZIPs | 6 | iPhone and Simulator plus dSYMs |
| `godot-cpp-android.zip`, `libgodot-cpp.xcframework.zip` | 2 | Shared bindings from the playback-only build |
| Android engine name with `.zip` replaced by `-native-symbols.zip` | 6 | Symbols for both ABIs matched to AAR Build IDs |
| `provenance.zip` | 1 | Original manifests, API, audio audits and renderer evidence, grouped by input |
| `mobile-release.json`, `SHA256SUMS`, `THIRD_PARTY_NOTICES.txt` | 3 | SDK manifest, checksums and separate distribution notices |

The script preserves engine and binding ZIPs. CI combines per-ABI Android
symbols after verifying Build IDs. Staging compares renderer reports to engine
digests, checks ELF machines and LOAD alignment, compares JNI exports across
all ABIs and profiles, matches each Apple binary to its dSYM by UUID and
rejects unresolved SDL imports. All packages must agree on source revisions,
build scripts and the four API hashes. SDK versions must match per platform.
The binding check requires the generated interface and libraries for both
targets and matches Android ABI records against the API and static libraries.
CI also compares all binding headers for each platform before sharing a ZIP.
These checks do not run a mobile application.
Keep the notices alongside the downloads. A consumer downloading individual
SDKs needs the applicable notices as well.

## SDK manifest

The local `release.json` and staged `mobile-release.json` use
`libgodot-mobile-release/v1`. This replaces the draft
`libgodot-release-assets/v1` inventory for 4.8. Use `archives` for the 20 SDK
ZIPs and `SHA256SUMS` for the full staged directory, including the manifest,
notices and provenance. The original build reports remain in `provenance.zip`.

1. For standard `speed_trace`, select `variants["no-record"]` or
   `variants["with-recording"]`. Each contains Android and iOS entries in
   `mobile_profiles`. Each of the eight additional rows is keyed by the full
   profile ID and contains only its platform. For example,
   `variants["android-gles-size-no-record"].mobile_profiles.android` has
   `graphics="gles"` and `optimize="size"`. Look up the iOS row independently.
   Use `manifest_sha256` on each profile to check
   `<id>/artifacts-manifest.json` inside `provenance.zip`.
2. Check `graphics`, `audio_input`, `optimize`, `lto` and the device `drivers`.
   On iOS, read `simulator_drivers` separately. Only the Simulator can list
   `opengl3_angle`. The profile ID identifies the full configuration.
3. Use the profile's `archive` and `bindings` as keys into `archives`. Each
   key is the exact release asset name. Use its `path` relative to a local
   set, or download the key directly from the release named by `tag`.
   Verify `sha256` before extraction. Both recording modes reference the
   same bindings. Pin `revisions` and `contract_sha256` with the set.
4. For Android, use `com.migeran.libgodot:godot:<maven_version>` from the
   selected variant, the matching ABI directory in the bindings ZIP and
   the separate `symbols` archive. On iOS, `xcframework` is the engine path
   inside the ZIP. Each slice includes its own dSYM.

Inspect a staged set from the directory containing `mobile-release.json`.

```sh
python3 - <<'PYTHON'
import json
from pathlib import Path

index = json.loads(Path("mobile-release.json").read_text())
for variant in index["variants"].values():
    for platform, profile in variant["mobile_profiles"].items():
        name = profile["archive"]
        print(platform, profile["id"], profile["drivers"], profile.get("simulator_drivers", []))
        target = variant["maven_version"] if platform == "android" else profile["xcframework"]
        print(name, index["archives"][name]["sha256"], target)
PYTHON
```

## Rebuilding 4.7.2.preeternal.2

The [published manifest](https://github.com/Preeternal/libgodot/releases/download/4.7.2.preeternal.2/artifacts-manifest.json)
records LibGodot `23f417c`, Godot `7e8d419ff9`, godot-cpp `ace561a285`,
Xcode 26.6 (17F113) and SCons 4.11.0. The historical packaging script builds
both platforms and needs the corresponding Android toolchain. Use a fresh
checkout and the tool versions in that manifest.

```sh
git clone --branch 4.7.2.preeternal.2 https://github.com/Preeternal/libgodot.git libgodot-472
cd libgodot-472
git -c url."https://github.com/".insteadOf=git@github.com: submodule update --init godot godot-cpp
LIBGODOT_AUDIO_VARIANT=no-record ./build_prebuilt_release.sh
python3 tools/artifact_manifest.py build/prebuilt/release/no-record --verify
```

At that tag the Xcode framework target has an empty Sources phase and links
the engine archive with the Apple frameworks and C++ runtime. SDL is built
into the engine. The C++ bindings are a separate archive. The current
Simulator ANGLE helper is absent from that tag. This describes the tracked
build inputs, without a guarantee of byte-identical rebuilds. The published
`libgodot-no-record.xcframework.zip` SHA-256 is
`e088cbbf952bc073ec79748239c6fb10284b587158794de9cb3a2d59587b9239`.

## Mobile release profiles

The local release script and manual **LibGodot 4.8 Builds** workflow use the
same [profile definitions](../tools/mobile_profile.py). Pushes and pull
requests build the local defaults below. The manual form selects `angle` and
`both` by default. Local `--both` always uses the fixed [release matrix](#release-matrix).
Omit it to use the individual settings below.

| Environment variable | Dispatch input | Local default | Other values |
| --- | --- | --- | --- |
| `LIBGODOT_ANDROID_GRAPHICS` | `android_graphics` | `standard` (GLES + Vulkan) | `gles`, `vulkan` |
| `LIBGODOT_IOS_GRAPHICS` | `ios_graphics` | `standard` (Metal + GLES) | `gles`, `metal` |
| `LIBGODOT_IOS_SIMULATOR` | `ios_simulator` | `eagl` (system GLES) | `angle` (EAGL and ANGLE on Metal) |
| `LIBGODOT_OPTIMIZE` | `optimization` | `speed_trace` (-O2) | `size` (-Os) |
| `LIBGODOT_AUDIO_VARIANT` | `audio_variant` | `no-record` | `with-recording`, `both` (dispatch only) |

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

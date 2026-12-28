# Continuous integration

The [build workflow](../.github/workflows/libgodot_builds.yml) runs on pushes to
`libgodot_47` and `libgodot_48`, pull requests and manual dispatch. Each run
checks out the exact Godot and godot-cpp commits pinned by the SDK over HTTPS.
Check the build manifest for the engine revision during a version transition.
These jobs do not use SwiftGodot or SwiftGodotKit.

Mobile targets default to the [no-record audio variant](Audio-variants.md).
Manual dispatch can select `with-recording`; both variants retain playback.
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
  referenced iOS helpers. Check Metal on devices and OpenGL ES 3 on Simulator archives.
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

After stripping, both engine slices must target iOS 15.0 and retain GLES
type names, EAGL/GL imports and framework dependencies. The device slice must
also retain Metal driver methods. The macOS lifecycle host runs each scenario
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
| libgodot-android | ARM64/ARM32 engine libraries, AAR, per-ABI C++ SDK, generated contract, manifests and logs |
| libgodot-ios-device | ARM64 device static library, generated contract, source/renderer manifests and tools |
| libgodot-ios-simulator | ARM64 Simulator static library, generated contract, source/renderer manifests and tools |
| libgodot-macos | ARM64 template_debug shared library, editor, generated contract, manifest and tools |
| libgodot-ios-xcframeworks | Engine and godot-cpp XCFramework archives, engine dSYMs, renderer metadata, native input provenance and logs |
| libgodot-contract | API/binding compilation and public C ABI lifecycle/recreate diagnostics |

All workflow artifact names above append `-no-record` or `-with-recording` to
identify the selected mobile build. Android packages include a local Maven ZIP,
the AAR and a zipped C++ SDK. Engine ZIP filenames also contain the audio variant.
The reusable contract workflow receives the same artifact suffix.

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
for byte. The [audio checks](Audio-variants.md) run separately for no-record.
Only the release packaging path has been adapted to 4.8.

## Local release packaging

In a clean checkout with the required build toolchains installed, prepare
the same AccessKit SDK as CI before building the host and mobile targets.

```sh
(cd godot && python3 misc/scripts/install_accesskit.py)
./build_prebuilt_release.sh
python3 tools/artifact_manifest.py build/prebuilt/release/no-record --verify
```

The script builds and packages the mobile libraries and bindings, then writes
the combined manifest only after successful completion. Output is placed in
`build/prebuilt/release/<variant>`. Release publishing is a separate operation; the build
workflows do not create GitHub releases.

After generating the API, local checks can run without rebuilding the engine:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tools -p 'test_*.py' -v
PYTHONDONTWRITEBYTECODE=1 python3 godot/tests/libgodot/check_drawables.py -v
python3 godot/tests/libgodot/check_api.py build/gdextension/extension_api.json
git diff --check
```

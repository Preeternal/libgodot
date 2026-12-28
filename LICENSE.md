# Licensing by component

This repository packages Godot and its C++ bindings. The terms below apply
to the named components. There is no repository-wide MIT grant for the
packaging project.

## Preeternal tools

The original code contributed by Preeternal in [tools/](tools/) is licensed
under the [MIT License](tools/LICENSE), copyright (c) 2026 Preeternal.
This includes the Python build and validation tools, the Gradle init script
and [angle_thread_name.cpp](tools/angle_thread_name.cpp), including its
compiled form. Third-party material such as [the ANGLE notices](tools/angle-notices.txt)
retains its own terms. This grant does not extend to files outside `tools/`.

## Other packaging source and examples

This fork includes build scripts, Xcode projects and examples inherited from
[Migeran's packaging repository](https://github.com/migeran/libgodot/tree/fdd3f469b5dda8eee806a02d0ab5d64667bb8552).
We have not identified a general license for those files in the upstream
revision. Retain any file-specific notices. Please contact the respective
authors for permissions beyond the applicable terms.

## Mobile SDK

- [Godot Engine](https://github.com/Preeternal/godot/blob/591460f9aa63e7bfc699af49e323b309a6c8bc6a/LICENSE.txt) and [godot-cpp](https://github.com/Preeternal/godot-cpp/blob/ace561a285e8a2374e3d61457032d2e14afd5d03/LICENSE.md)
  carry their respective MIT licenses. The submodule revisions pinned by this
  checkout determine the source and notices. See Godot's
  [third-party notices](https://github.com/Preeternal/godot/blob/591460f9aa63e7bfc699af49e323b309a6c8bc6a/COPYRIGHT.txt) as well.
- Mobile builds use AccessKit C. Android includes the NDK C++ runtime.
  Applicable third-party terms continue to apply.
- The optional arm64 iOS Simulator build links ANGLE, EGL and GLES provider
  archives. See [ANGLE's BSD terms](https://github.com/Preeternal/godot/blob/591460f9aa63e7bfc699af49e323b309a6c8bc6a/thirdparty/angle/LICENSE) and
  [additional notices](tools/angle-notices.txt). This build also compiles
  [a small thread-name helper](tools/angle_thread_name.cpp) from this repository.
  The MIT grant for Preeternal tools above covers that helper.
- The mobile SDK packaging steps do not include the example applications,
  Swift submodules, build scripts or Xcode project files in the SDK archives.

Distribute the separate `THIRD_PARTY_NOTICES.txt` with the corresponding
[release files](doc/CI.md#manual-release-assets). Retain the applicable texts
when redistributing a component. Check the actual linked dependencies and
any additional notices required by the consumer application. The notices do
not grant rights to unrelated code in this repository.

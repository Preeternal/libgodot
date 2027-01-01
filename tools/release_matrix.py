"""One platform per build, shared by the local release script and Actions."""

import os
from contextlib import contextmanager
from dataclasses import asdict, dataclass

import mobile_profile

AUDIO = ("no-record", "with-recording")
PROFILES = (
    ("android", "standard", "speed_trace"),
    ("ios", "standard", "speed_trace"),
    ("android", "gles", "speed_trace"),
    ("ios", "gles", "speed_trace"),
    ("android", "gles", "size"),
    ("ios", "standard", "size"),
)


@dataclass(frozen=True)
class Build:
    platform: str
    graphics: str
    optimize: str
    audio: str
    simulator: str = "angle"

    @property
    def standard(self):
        return self.graphics == "standard" and self.optimize == "speed_trace"

    @property
    def shared_bindings(self):
        return self.standard and self.audio == "no-record"

    @contextmanager
    def select(self, base):
        # The existing artifact validators read the same environment as SCons.
        values = {
            f"LIBGODOT_{self.platform.upper()}_GRAPHICS": self.graphics,
            "LIBGODOT_OPTIMIZE": self.optimize,
            "LIBGODOT_AUDIO_VARIANT": self.audio,
            "LIBGODOT_IOS_SIMULATOR": self.simulator,
            "GODOT_PUBLISH_VERSION": base,
        }
        previous = {key: os.environ.get(key) for key in values}
        try:
            os.environ.update(values)
            if self.platform == "android":
                os.environ["GODOT_PUBLISH_VERSION"] = mobile_profile.maven_version(base)
            yield
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


RELEASE = tuple(Build(*profile, audio) for audio in AUDIO for profile in PROFILES)


def actions_matrix(audio):
    if audio == "both":
        builds = RELEASE
    else:
        if audio not in AUDIO:
            raise ValueError(f"Invalid audio selection: {audio}")
        builds = []
        for platform in mobile_profile.GRAPHICS:
            config = mobile_profile.profile(platform)
            builds.append(
                Build(platform, config["graphics"], config["optimize"], audio, mobile_profile.simulator_backend())
            )
    return {"include": [asdict(build) for build in builds]}


if __name__ == "__main__":
    for build in RELEASE:
        print(build.platform, build.graphics, build.optimize, build.audio, build.simulator, int(build.shared_bindings))

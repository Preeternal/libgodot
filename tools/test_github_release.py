"""Exercise release decisions and uploads without a token or network access."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import github_release as release
import release_version as version

RC = version.FIRST_RC
STABLE = "4.8.0.preeternal.2"
COMMIT = "a" * 40


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.files = self.root / "assets"
        self.files.mkdir()
        notes = self.root / "releases"
        notes.mkdir()
        for tag in (RC, STABLE):
            (notes / f"{tag}.md").write_text("Release notes")
        patch = mock.patch.object(version, "ROOT", self.root)
        self.addCleanup(patch.stop)
        patch.start()

    def bundle(self, tag=RC):
        for i in range(10):
            (self.files / str(i)).write_text(str(i))
        header = dict(version_major=4, version_minor=8, version_patch=0, version_status=tag.split(".", 3)[3])
        (self.files / "mobile-release.json").write_text(json.dumps({
            "tag": tag, "revisions": {"libgodot": COMMIT}, "version": header,
        }))
        sums = self.files / "SHA256SUMS"
        sums.write_text("".join(f"{release.sha256(p)}  {p.name}\n" for p in sorted(self.files.iterdir()) if p != sums))
        self.checksum = release.sha256(sums)
        self.draft = dict(id=7, html_url="draft-url", draft=True, target_commitish=COMMIT,
                          prerelease="-rc." in tag, tag_name=tag, assets=[
                              dict(name=p.name, state="uploaded", digest="sha256:" + release.sha256(p))
                              for p in self.files.iterdir()])

    def test_build_without_notes_and_strict_release_inputs(self):
        self.assertEqual(version.dispatch_tag("build", "", "no-record"), version.DEFAULT_TAG)
        self.assertEqual(version.dispatch_tag("build", STABLE + "-rc.3", "both"), STABLE + "-rc.3")
        for bad in ("", "v" + RC, RC + "\n", RC + "-with-recording", "../" + RC, "4.7.2.preeternal.2", "4.8.0.preeternal.0"):
            with self.subTest(bad), self.assertRaises(ValueError):
                version.dispatch_tag("publish", bad, "both")
        (self.root / "releases" / f"{STABLE}.md").write_text("  ")
        for tag in (STABLE, STABLE + "-rc.2"):
            with self.assertRaisesRegex(ValueError, "release notes"):
                version.dispatch_tag("draft", tag, "both")
        with self.assertRaisesRegex(ValueError, "audio"):
            version.dispatch_tag("draft", RC, "no-record")
        with mock.patch.dict(os.environ, {"LIBGODOT_IOS_SIMULATOR": "eagl"}), self.assertRaisesRegex(ValueError, "ANGLE"):
            version.dispatch_tag("publish", RC, "both")

    def test_ci_passes_selected_tag_to_engine_and_maven(self):
        for tag in (RC, STABLE + "-rc.3", STABLE):
            out = self.root / tag
            env = dict(os.environ, RELEASE_MODE="draft" if tag == RC else "build", RELEASE_TAG=tag,
                       AUDIO_SELECTION="both", LIBGODOT_IOS_SIMULATOR="angle", LIBGODOT_OPTIMIZE="speed_trace",
                       LIBGODOT_ANDROID_GRAPHICS="standard", LIBGODOT_IOS_GRAPHICS="standard",
                       GITHUB_OUTPUT=str(out), GITHUB_ENV=str(out) + ".env")
            subprocess.run([sys.executable, "-B", version.__file__, "--ci"], env=env, check=True)
            self.assertEqual(out.read_text(), Path(env["GITHUB_ENV"]).read_text())
            self.assertEqual(out.read_text(), f"GODOT_PUBLISH_VERSION={tag}\nGODOT_VERSION_STATUS={tag.split('.', 3)[3]}\n")

    def test_draft_and_publish_for_candidate_and_stable(self):
        for tag in (RC, STABLE):
            self.bundle(tag)
            for mode in ("draft", "publish"):
                refs = json.dumps([{"ref": "refs/tags/" + tag, "object": {"sha": COMMIT}}])
                responses = ["[]", "[[]]", "draft-url", json.dumps([[self.draft]]), "[]"]
                if mode == "publish":
                    responses += [json.dumps(dict(self.draft, draft=False, html_url="public-url")), refs]
                with self.subTest(tag=tag, mode=mode), mock.patch.object(release, "gh", side_effect=responses) as gh:
                    url = release.deliver(self.files, mode, tag, COMMIT, self.checksum)
                    self.assertEqual(url, "public-url" if mode == "publish" else "draft-url")
                    create = gh.call_args_list[2].args
                    self.assertEqual(create[:6], ("release", "create", tag, "--draft", "--target", COMMIT))
                    self.assertEqual("--prerelease" in create, tag == RC)
                    self.assertIn(str(version.notes_path(tag)), create)
                    self.assertEqual(set(create[-12:]), {str(p) for p in self.files.iterdir()})
                    self.assertEqual(any("draft=false" in c.args for c in gh.call_args_list), mode == "publish")

    def test_wrong_input_never_writes(self):
        self.bundle()
        with mock.patch.object(release, "gh") as gh:
            for args in (("build", RC, COMMIT, self.checksum), ("publish", STABLE, COMMIT, self.checksum),
                         ("draft", RC, "b" * 40, self.checksum), ("publish", RC, COMMIT, "wrong")):
                with self.assertRaises(ValueError):
                    release.deliver(self.files, *args)
            (self.files / "1").write_text("altered")
            with self.assertRaisesRegex(ValueError, "altered"):
                release.deliver(self.files, "publish", RC, COMMIT, self.checksum)
            gh.assert_not_called()

    def test_existing_tag_or_draft_rejected(self):
        self.bundle()
        refs = json.dumps([{"ref": "refs/tags/" + RC, "object": {"sha": COMMIT}}])
        for responses in ([refs], ["[]", json.dumps([[self.draft]])]):
            with mock.patch.object(release, "gh", side_effect=responses) as gh, self.assertRaisesRegex(ValueError, "exists"):
                release.deliver(self.files, "publish", RC, COMMIT, self.checksum)
            self.assertTrue(all(call.args[0] == "api" for call in gh.call_args_list))

    def test_partial_or_wrong_remote_assets_cannot_publish(self):
        self.bundle()
        for wrong in (dict(self.draft, target_commitish="other"), dict(self.draft, assets=self.draft["assets"][1:]),
                      dict(self.draft, assets=[dict(a, digest="wrong") for a in self.draft["assets"]])):
            with mock.patch.object(release, "gh", side_effect=["[]", "[[]]", "url", json.dumps([[wrong]])]) as gh:
                with self.assertRaises(ValueError):
                    release.deliver(self.files, "publish", RC, COMMIT, self.checksum)
                self.assertFalse(any("draft=false" in c.args for c in gh.call_args_list))


if __name__ == "__main__":
    unittest.main()

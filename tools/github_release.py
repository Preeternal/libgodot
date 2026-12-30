"""Upload a verified Actions bundle as a new draft, then optionally publish it."""

import hashlib
import json
import os
import subprocess
import zipfile
from pathlib import Path

from release_set import add_build_metadata, layout
from release_version import check_version, notes_path


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_bundle(directory, tag, commit, checksum):
    # The previous, read-only job supplies this digest separately from the ZIP.
    sums = directory / "SHA256SUMS"
    if sha256(sums) != checksum:
        raise ValueError("Unexpected SHA256SUMS from the download")
    expected = layout(tag)
    names = set(expected["archives"]) | {"mobile-release.json", "provenance.zip", "THIRD_PARTY_NOTICES.txt"}
    if {p.name for p in directory.iterdir()} != names | {sums.name}:
        raise ValueError("Incomplete or altered release asset names")
    files = {name: sha256(directory / name) for name in names}
    if sums.read_text() != "".join(f"{files[n]}  {n}\n" for n in sorted(files)):
        raise ValueError("Incomplete or altered release assets")
    index = json.loads((directory / "mobile-release.json").read_text())
    if index["tag"] != tag or index["revisions"]["libgodot"] != commit:
        raise ValueError("Release tag or build commit does not match this run")
    check_version(index["version"], tag)
    for name, item in expected["archives"].items():
        item.update(sha256=files[name], bytes=(directory / name).stat().st_size)
    sdks = {}
    with zipfile.ZipFile(directory / "provenance.zip") as evidence:
        for row in expected["variants"].values():
            for platform, profile in row["mobile_profiles"].items():
                manifest = profile["id"] + "/artifacts-manifest.json"
                if evidence.namelist().count(manifest) != 1:
                    raise ValueError(f"Missing or duplicate build evidence: {manifest}")
                data = evidence.read(manifest)
                profile["manifest_sha256"] = hashlib.sha256(data).hexdigest()
                report = json.loads(data)
                add_build_metadata(expected, profile, platform, report, sdks)
                engine = profile["archive"]
                if report["files"][engine]["sha256"] != files[engine]:
                    raise ValueError(f"Engine differs from build evidence: {engine}")
    if any(index.get(key) != value for key, value in expected.items()):
        raise ValueError("Release index differs from expected profiles, paths or archive digests")
    return {**files, sums.name: checksum}


def gh(*args):
    return subprocess.check_output(["gh", *args], text=True).strip()


def releases(tag):
    pages = json.loads(gh("api", "repos/{owner}/{repo}/releases?per_page=100", "--paginate", "--slurp"))
    return [r for page in pages for r in page if r["tag_name"] == tag]


def tag_target(tag):
    refs = json.loads(gh("api", f"repos/{{owner}}/{{repo}}/git/matching-refs/tags/{tag}"))
    return next((r["object"]["sha"] for r in refs if r["ref"] == f"refs/tags/{tag}"), None)


def deliver(directory, mode, tag, commit, checksum):
    if mode not in ("draft", "publish"):
        raise ValueError("Only draft and publish modes can write releases")
    notes = notes_path(tag)
    files = verify_bundle(directory, tag, commit, checksum)
    if tag_target(tag) or releases(tag):
        raise ValueError(f"Tag, draft or release already exists for {tag}")
    prerelease = "-rc." in tag
    # Keep the release private until GitHub has acknowledged every file.
    gh(
        "release",
        "create",
        tag,
        "--draft",
        "--target",
        commit,
        "--title",
        f"LibGodot {tag}",
        "--notes-file",
        str(notes),
        *(["--prerelease"] if prerelease else []),
        *(str(directory / name) for name in sorted(files)),
    )
    matches = releases(tag)
    if len(matches) != 1:
        raise ValueError(f"Expected one new draft for {tag}, found {len(matches)}")
    draft = matches[0]
    if not draft["draft"] or draft["target_commitish"] != commit or draft["prerelease"] != prerelease:
        raise ValueError("Unexpected GitHub draft target or release type")
    remote = {a["name"]: a.get("digest") for a in draft["assets"] if a["state"] == "uploaded"}
    if len(draft["assets"]) != len(files) or remote != {n: "sha256:" + digest for n, digest in files.items()}:
        raise ValueError("Review the draft: GitHub assets differ from the verified bundle")
    if tag_target(tag) not in (None, commit):
        raise ValueError("A different tag target appeared during upload")
    if mode == "draft":
        return draft["html_url"]
    published = json.loads(
        gh("api", f"repos/{{owner}}/{{repo}}/releases/{draft['id']}", "--method", "PATCH", "-F", "draft=false")
    )
    if (
        published["draft"]
        or published["prerelease"] != prerelease
        or published["tag_name"] != tag
        or tag_target(tag) != commit
    ):
        raise ValueError("Check the published release and tag target")
    return published["html_url"]


if __name__ == "__main__":
    url = deliver(
        Path("build/assets"),
        os.environ["RELEASE_MODE"],
        os.environ["RELEASE_TAG"],
        os.environ["GITHUB_SHA"],
        os.environ["CHECKSUM_DIGEST"],
    )
    print(url)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        print(f"[Open GitHub release]({url})", file=summary)

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

_ROOT = Path(__file__).resolve().parents[2]
_IMAGE = "ghcr.io/ak110/pyfltr"
_TAG = "v3.35.1"
_VERSION = _TAG[1:]
_SOURCE_SHA = "ab" * 20
_BASH = shutil.which("bash")
_TEST_ENV = pytest.mark.skipif(sys.platform == "win32" or not _BASH, reason="Ubuntu runnerのBashを使う")


def _workflow_job(workflow: str, job: str) -> dict[str, Any]:
    source = (_ROOT / ".github" / "workflows" / f"{workflow}.yaml").read_text(encoding="utf-8")
    jobs: dict[str, dict[str, Any]] = yaml.load(source, Loader=yaml.BaseLoader)["jobs"]
    return jobs[job]


def _bash(script: str, tmp_path: Path, **env: str) -> subprocess.CompletedProcess[str]:
    assert _BASH is not None
    return subprocess.run(
        [_BASH, "-c", script],
        cwd=tmp_path,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=10,
    )


@_TEST_ENV
@pytest.mark.parametrize(
    ("protect_latest", "newest_tag", "update_latest"),
    [
        pytest.param("true", _TAG, True, id="current-release"),
        pytest.param("true", "v3.35.2", False, id="older-release-rerun"),
        pytest.param("", "v3.35.2", True, id="manual-rebuild"),
    ],
)
def test_docker_push_tags(tmp_path: Path, protect_latest: str, newest_tag: str, *, update_latest: bool) -> None:
    steps = _workflow_job("docker-build", "build")["steps"]
    output = tmp_path / "output"
    select_tags = next((s for s in steps if s.get("id") == "tags"), None)
    output_values = {"tag": _TAG}
    if select_tags is not None:
        result = _bash(
            r"""
git() {
  [[ "$*" == "ls-remote --tags --refs --sort=-v:refname origin v*" ]] || return 2
  printf '123\trefs/tags/v3.99.0-rc1\n123\trefs/tags/%s\n' "$NEWEST_TAG"
}
"""
            + select_tags["run"],
            tmp_path,
            TAG=_TAG,
            NEWEST_TAG=newest_tag,
            PROTECT_LATEST=protect_latest,
            GITHUB_OUTPUT=str(output),
        )
        assert result.returncode == 0, result.stderr
        output_values["list"] = output.read_text(encoding="utf-8").split("list<<EOF\n")[1].rsplit("\nEOF", 1)[0]

    builds = [s for s in steps if s.get("with", {}).get("push") == "true"]
    assert len(builds) == 2
    expected = [f"{_IMAGE}:{_TAG}"]
    if update_latest:
        expected.append(f"{_IMAGE}:latest")
    for build in builds:
        tags = build["with"]["tags"].replace("${{ steps.version.outputs.tag }}", output_values["tag"])
        tags = tags.replace("${{ steps.tags.outputs.list }}", output_values.get("list", ""))
        assert tags.splitlines() == expected


def _run_release_notes(tmp_path: Path, existing: str | None) -> subprocess.CompletedProcess[str]:
    command = next(
        step["run"]
        for step in _workflow_job("release", "github-release")["steps"]
        if step.get("name") == "Publish GitHub Release with verification instructions"
    )
    script = Path("scripts/publish_release_notes.sh")
    (tmp_path / script.parent).mkdir(exist_ok=True)
    shutil.copyfile(_ROOT / script, tmp_path / script)
    bash_env = tmp_path / "mock-gh.bash"
    bash_env.write_text(_MOCK_RELEASE, encoding="utf-8")
    return _bash(
        command,
        tmp_path,
        BASH_ENV=str(bash_env),
        TAG=_TAG,
        VERSION=_VERSION,
        EXISTS="yes" if existing is not None else "no",
        BODY=existing or "",
    )


_MOCK_RELEASE = r"""
gh() {
  case "$1 $2" in
    'release view')
      [[ "$EXISTS" == yes ]] || return 1
      printf '%s\n' "$BODY"
      ;;
    'release edit'|'release create') printf '%s\n' "$2";;
    *) return 2;;
  esac
}
"""


@_TEST_ENV
@pytest.mark.parametrize(
    "existing",
    [
        pytest.param(None, id="new-release"),
        pytest.param("# Original", id="no-instructions"),
        pytest.param("# Original\n\n## コンテナイメージの来歴証明\n\n準備中。", id="heading-only"),
    ],
)
def test_release_notes_fill_missing_verification(tmp_path: Path, existing: str | None) -> None:
    notes = tmp_path / "CHANGES.md"
    changelog = "# Changelog\n\n**Full Changelog**: https://github.com/ak110/pyfltr/compare/v1...v2\n"
    notes.write_text(changelog, encoding="utf-8")
    result = _run_release_notes(tmp_path, existing)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ("edit" if existing is not None else "create")
    body = notes.read_text(encoding="utf-8")
    changes = existing if existing is not None else changelog.rstrip()
    assert body.startswith(changes + "\n\n")
    [notice] = body.removeprefix(changes).strip().splitlines()
    assert not notice.startswith("#")
    assert "https://ak110.github.io/pyfltr/guide/getting-started/#verification" in notice
    assert "https://github.com/ak110/pyfltr/attestations" in notice
    assert "gh attestation verify" not in notice

    repeated = _run_release_notes(tmp_path, body)
    assert repeated.returncode == 0, repeated.stderr
    assert repeated.stdout == ""
    assert notes.read_text(encoding="utf-8") == body


@_TEST_ENV
@pytest.mark.parametrize("previous", ["<!-- pyfltr-release-verification: pypi -->", "gh attestation verify dist/example.whl"])
def test_release_notes_preserve_previous_instructions(tmp_path: Path, previous: str) -> None:
    result = _run_release_notes(tmp_path, f"# Original\n\n{previous}")
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


@_TEST_ENV
@pytest.mark.parametrize(
    ("target_prefix", "target", "workflow"),
    [
        pytest.param("dist/pyfltr2-", f"dist/pyfltr2-{_VERSION}-py3-none-any.whl", "release", id="pypi"),
        pytest.param(f"oci://{_IMAGE}:", f"oci://{_IMAGE}:{_TAG}", "docker-build", id="ghcr"),
    ],
)
def test_published_verification_checks_the_tag_commit(tmp_path: Path, target_prefix: str, target: str, workflow: str) -> None:
    body = (_ROOT / "docs" / "guide" / "getting-started.md").read_text(encoding="utf-8")
    verifier = re.compile(rf"""^gh attestation verify ["']?{re.escape(target_prefix)}""", re.M)
    commands = [block for block in re.findall(r"```shell\n(.*?)```", body, re.S) if verifier.search(block)]
    assert len(commands) == 1
    result = _bash(
        r"""
pip() {
  [[ "$#" == 6 && "$1" == download && "$2" == --no-deps && "$3" == --only-binary=:all: &&
    "$4" == --dest && "$5" == dist && "$6" == "pyfltr2==$EXPECTED_VERSION" ]] || return 2
  printf 'download\n'
}
gh() {
  case "$1 $2" in
    "api repos/ak110/pyfltr/commits/$EXPECTED_TAG")
      [[ "$#" == 4 && "$3" == --jq && "$4" == .sha ]] || return 2
      printf '%s\n' "$EXPECTED_SHA"
      ;;
    'attestation verify') printf '%s\n' "$@";;
    *) return 2;;
  esac
}
"""
        + commands[0].replace("X.Y.Z", _VERSION),
        tmp_path,
        EXPECTED_SHA=_SOURCE_SHA,
        EXPECTED_TAG=_TAG,
        EXPECTED_VERSION=_VERSION,
    )
    assert result.returncode == 0, result.stderr
    downloads = ["download"] if workflow == "release" else []
    assert result.stdout.splitlines() == [
        *downloads,
        "attestation",
        "verify",
        target,
        "--repo",
        "ak110/pyfltr",
        "--signer-workflow",
        f"ak110/pyfltr/.github/workflows/{workflow}.yaml",
        "--source-digest",
        _SOURCE_SHA,
    ]


@_TEST_ENV
def test_untagged_commit_before_latest_release_cannot_allocate_a_version(tmp_path: Path) -> None:
    step = next(s for s in _workflow_job("release", "build")["steps"] if s.get("id") == "next")
    script = step["run"].replace("${{ github.event.inputs.bump }}", "PATCH")
    output = tmp_path / "output"
    result = _bash(
        r"""
git() {
  case "$1" in
    tag)
      if [[ "$2" != --points-at=HEAD ]]; then printf 'v3.35.2\n'; fi
      ;;
    merge-base) return 1;;
    *) return 2;;
  esac
}
"""
        + script,
        tmp_path,
        BUMP="PATCH",
        GITHUB_OUTPUT=str(output),
    )
    assert result.returncode != 0
    assert not output.exists()

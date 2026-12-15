# SPDX-License-Identifier: MIT
# Copyright (c) 2026 EoS Project

"""Tests for DepsManager."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from ebuild.deps import DEFAULT_CONFIG
from ebuild.deps.manager import DepsManager, SIBLING_DIR_NAMES


@pytest.fixture
def isolated_deps(tmp_path, monkeypatch):
    """Keep tests away from the real ~/.ebuild directory."""
    home = tmp_path / "ebuild-home"
    repos = home / "repos"
    config = home / "config.yaml"

    monkeypatch.setattr(
        "ebuild.deps.manager.ensure_ebuild_home",
        lambda: home,
    )
    monkeypatch.setattr(
        "ebuild.deps.manager.EBUILD_CONFIG_PATH",
        config,
    )
    monkeypatch.setenv("EBUILD_REPOS_DIR", str(repos))
    monkeypatch.delenv("EBUILD_EOS_PATH", raising=False)
    monkeypatch.delenv("EBUILD_EBOOT_PATH", raising=False)

    home.mkdir()
    repos.mkdir()

    return tmp_path


def _case_sensitive_is_dir(self: Path) -> bool:
    """Treat directory names as case-sensitive, as Linux does."""
    try:
        names = {child.name for child in self.parent.iterdir()}
    except OSError:
        return False

    return self.name in names


def test_eboot_aliases_include_github_casing():
    """eBoot should be recognized as an eboot sibling."""
    assert SIBLING_DIR_NAMES["eboot"] == ("eboot", "eBoot")


def test_sibling_eboot_resolves_camel_case(
    isolated_deps,
    monkeypatch,
):
    """Resolve an eBoot sibling directory."""
    workspace = isolated_deps / "ws"
    project = workspace / "ebuild"
    camel = workspace / "eBoot"

    project.mkdir(parents=True)
    camel.mkdir()

    monkeypatch.setattr(
        Path,
        "is_dir",
        _case_sensitive_is_dir,
    )

    resolved = DepsManager().get_repo_path(
        "eboot",
        project_dir=project,
    )

    assert resolved is not None
    assert resolved.name == "eBoot"


def test_sibling_eboot_still_resolves_lowercase(
    isolated_deps,
    monkeypatch,
):
    """Resolve the lowercase eboot sibling directory."""
    workspace = isolated_deps / "ws"
    project = workspace / "ebuild"
    lower = workspace / "eboot"

    project.mkdir(parents=True)
    lower.mkdir()

    monkeypatch.setattr(
        Path,
        "is_dir",
        _case_sensitive_is_dir,
    )

    resolved = DepsManager().get_repo_path(
        "eboot",
        project_dir=project,
    )

    assert resolved is not None
    assert resolved.name == "eboot"


def test_sibling_eboot_missing_returns_none(
    isolated_deps,
    monkeypatch,
):
    """Return None when no eboot sibling exists."""
    workspace = isolated_deps / "ws"
    project = workspace / "ebuild"

    project.mkdir(parents=True)

    monkeypatch.setattr(
        Path,
        "is_dir",
        _case_sensitive_is_dir,
    )

    resolved = DepsManager().get_repo_path(
        "eboot",
        project_dir=project,
    )

    assert resolved is None


def test_setters_do_not_mutate_module_defaults(
    isolated_deps,
):
    """Config changes must not mutate DEFAULT_CONFIG."""
    manager = DepsManager()

    manager.set_branch("eos", "dev")
    manager.set_url(
        "eboot",
        "https://example.invalid/eboot.git",
    )

    assert DEFAULT_CONFIG["repos"]["eos"]["branch"] == "master"
    assert DEFAULT_CONFIG["repos"]["eboot"]["url"].endswith(
        "/eBoot.git"
    )


def test_setup_uses_remote_default_branch_when_unconfigured(
    isolated_deps,
    monkeypatch,
):
    """Do not pass --branch when no branch is configured."""
    manager = DepsManager()

    manager._config["repos"]["eos"] = {
        "url": "https://example.invalid/eos.git",
    }

    clone_result = Mock()
    clone_result.returncode = 0
    clone_result.stderr = ""

    mock_run = Mock(return_value=clone_result)

    monkeypatch.setattr(
        "ebuild.deps.manager.subprocess.run",
        mock_run,
    )

    destination = manager.setup(
        "eos",
        shallow=False,
    )

    assert destination == manager.cache_dir / "eos"
    mock_run.assert_called_once()

    clone_command = mock_run.call_args.args[0]

    assert clone_command[:2] == ["git", "clone"]
    assert "https://example.invalid/eos.git" in clone_command
    assert "--branch" not in clone_command
    assert "master" not in clone_command


def _git(*args, cwd):
    import subprocess

    subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        env={
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid",
            "GIT_CONFIG_NOSYSTEM": "1",
            "HOME": str(cwd),
            "PATH": __import__("os").environ.get("PATH", ""),
        },
    )


@pytest.fixture
def shallow_origin(tmp_path):
    """A local origin with main, dev and an older tag on main."""
    import shutil

    if shutil.which("git") is None:
        pytest.skip("git not installed")

    origin = tmp_path / "origin"
    origin.mkdir()
    _git("init", "-q", "-b", "main", cwd=origin)
    (origin / "f").write_text("1")
    _git("add", "f", cwd=origin)
    _git("commit", "-q", "-m", "one", cwd=origin)
    _git("tag", "v1", cwd=origin)
    _git("checkout", "-q", "-b", "dev", cwd=origin)
    (origin / "f").write_text("dev")
    _git("commit", "-q", "-am", "dev", cwd=origin)
    _git("checkout", "-q", "main", cwd=origin)
    (origin / "f").write_text("2")
    _git("commit", "-q", "-am", "two", cwd=origin)

    return origin


@pytest.mark.parametrize("target, content", [("dev", "dev"), ("v1", "1")])
def test_setup_switches_branch_of_shallow_cached_clone(
    isolated_deps,
    shallow_origin,
    target,
    content,
):
    """A shallow clone is single-branch; switching must fetch the ref."""
    manager = DepsManager()
    url = shallow_origin.as_uri()

    dest = manager.setup("eos", url=url, branch="main", shallow=True)
    assert (dest / "f").read_text() == "2"

    dest = manager.setup("eos", branch=target)

    assert (dest / "f").read_text() == content


def test_setup_reports_missing_branch(isolated_deps, shallow_origin):
    """An unknown branch or tag raises instead of silently staying put."""
    manager = DepsManager()
    manager.setup("eos", url=shallow_origin.as_uri(), branch="main")

    with pytest.raises(RuntimeError, match="no-such-branch"):
        manager.setup("eos", branch="no-such-branch")


@pytest.mark.parametrize("text", ["repos:\n", "repos:\n  eos:\n"])
def test_load_config_tolerates_empty_keys(isolated_deps, monkeypatch, text):
    """Empty YAML keys load as None and must not crash resolution."""
    from ebuild.deps import manager as manager_module

    manager_module.EBUILD_CONFIG_PATH.write_text(text, encoding="utf-8")
    manager = DepsManager()

    assert manager.get_repo_path("eos") is None
    assert isinstance(manager.config["repos"]["eos"], dict)


def test_load_config_rejects_non_mapping(isolated_deps):
    """A config that is not a mapping fails with a clear message."""
    from ebuild.deps import manager as manager_module

    manager_module.EBUILD_CONFIG_PATH.write_text("- a\n", encoding="utf-8")

    with pytest.raises(ValueError, match="YAML mapping"):
        DepsManager()

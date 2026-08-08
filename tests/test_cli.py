from __future__ import annotations

import os
import stat
from pathlib import Path

from typer.testing import CliRunner

from dotfiles.cli import app

runner = CliRunner()


def _snapshot(root: Path) -> dict[str, tuple[int, str | bytes | None]]:
    snapshot: dict[str, tuple[int, str | bytes | None]] = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            payload: str | bytes | None = os.readlink(path)
        elif stat.S_ISREG(mode):
            payload = path.read_bytes()
        else:
            payload = None
        snapshot[relative] = (mode, payload)
    return snapshot


def test_list_and_installed_filter_are_read_only(tmp_path: Path) -> None:
    repository = tmp_path / "repository with spaces"
    home = tmp_path / "temporary home"
    xdg_config = home / "config with spaces"
    source_directory = repository / "source files"
    source_directory.mkdir(parents=True)
    xdg_config.mkdir(parents=True)

    installed_source = source_directory / "installed file.toml"
    missing_source = source_directory / "missing destination.toml"
    installed_source.write_text("installed = true\n")
    missing_source.write_text("missing = true\n")
    installed_destination = xdg_config / "installed.toml"
    installed_destination.symlink_to(installed_source)

    manifest = repository / "dotfiles.toml"
    manifest.write_text(
        """version = 1

[[dotfile]]
name = "installed-item"
source = "source files/installed file.toml"
root = "xdg_config"
destination = "installed.toml"

[[dotfile]]
name = "missing-item"
source = "source files/missing destination.toml"
root = "xdg_config"
destination = "missing.toml"
""",
        encoding="utf-8",
    )
    environment = {
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(xdg_config),
    }
    before = {
        "repository": _snapshot(repository),
        "home": _snapshot(home),
    }

    listed = runner.invoke(
        app,
        ["list", "--manifest", str(manifest)],
        env=environment,
    )

    assert listed.exit_code == 0, listed.output
    assert "installed-item" in listed.output
    assert "missing-item" in listed.output
    assert "configurado" in listed.output
    assert "inexistente" in listed.output

    installed = runner.invoke(
        app,
        ["list", "--installed", "--manifest", str(manifest)],
        env=environment,
    )

    assert installed.exit_code == 0, installed.output
    assert "installed-item" in installed.output
    assert "missing-item" not in installed.output
    assert os.readlink(installed_destination) == str(installed_source)
    assert {
        "repository": _snapshot(repository),
        "home": _snapshot(home),
    } == before


def test_cli_reports_invalid_manifest(tmp_path: Path) -> None:
    manifest = tmp_path / "dotfiles.toml"
    manifest.write_text("version = 2\n", encoding="utf-8")

    result = runner.invoke(
        app,
        ["list", "--manifest", str(manifest)],
        env={"HOME": str(tmp_path / "home")},
    )

    assert result.exit_code == 2
    assert "Erro:" in result.output
    assert "version" in result.output

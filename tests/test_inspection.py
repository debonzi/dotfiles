from __future__ import annotations

import os
from pathlib import Path

from dotfiles.inspection import inspect_dotfile
from dotfiles.manifest import DestinationRoot, DotfileSpec
from dotfiles.state import DotfileState


def _spec(source: str = "source.toml", destination: str = "destination.toml") -> DotfileSpec:
    return DotfileSpec(
        name="test",
        source=Path(source),
        root=DestinationRoot.HOME,
        destination=Path(destination),
    )


def test_missing_destination(tmp_path: Path) -> None:
    source = tmp_path / "source.toml"
    source.write_text("source")

    inspection = inspect_dotfile(
        _spec(), source=source, destination=tmp_path / "missing.toml"
    )

    assert inspection.state is DotfileState.MISSING


def test_local_file(tmp_path: Path) -> None:
    source = tmp_path / "source.toml"
    destination = tmp_path / "destination.toml"
    source.write_text("source")
    destination.write_text("local")

    inspection = inspect_dotfile(_spec(), source=source, destination=destination)

    assert inspection.state is DotfileState.LOCAL_FILE


def test_correct_absolute_link(tmp_path: Path) -> None:
    source = tmp_path / "source.toml"
    destination = tmp_path / "destination.toml"
    source.write_text("source")
    destination.symlink_to(source)

    inspection = inspect_dotfile(_spec(), source=source, destination=destination)

    assert inspection.state is DotfileState.CONFIGURED


def test_correct_relative_link_with_spaces(tmp_path: Path) -> None:
    source = tmp_path / "source directory" / "source file.toml"
    destination = tmp_path / "destination directory" / "destination file.toml"
    source.parent.mkdir()
    destination.parent.mkdir()
    source.write_text("source")
    destination.symlink_to(os.path.relpath(source, destination.parent))

    inspection = inspect_dotfile(
        _spec("source directory/source file.toml", "destination directory/destination file.toml"),
        source=source,
        destination=destination,
    )

    assert inspection.state is DotfileState.CONFIGURED


def test_broken_link(tmp_path: Path) -> None:
    source = tmp_path / "source.toml"
    destination = tmp_path / "destination.toml"
    source.write_text("source")
    destination.symlink_to(tmp_path / "does-not-exist.toml")

    inspection = inspect_dotfile(_spec(), source=source, destination=destination)

    assert os.path.lexists(destination)
    assert not destination.exists()
    assert inspection.state is DotfileState.BROKEN_LINK


def test_valid_link_to_another_location(tmp_path: Path) -> None:
    source = tmp_path / "source.toml"
    other = tmp_path / "other.toml"
    destination = tmp_path / "destination.toml"
    source.write_text("source")
    other.write_text("other")
    destination.symlink_to(other)

    inspection = inspect_dotfile(_spec(), source=source, destination=destination)

    assert inspection.state is DotfileState.OTHER_LINK


def test_directory_destination_is_blocked(tmp_path: Path) -> None:
    source = tmp_path / "source.toml"
    destination = tmp_path / "destination"
    source.write_text("source")
    destination.mkdir()

    inspection = inspect_dotfile(_spec(), source=source, destination=destination)

    assert inspection.state is DotfileState.BLOCKED
    assert "diretório" in (inspection.diagnostic or "")


def test_missing_source_is_blocked(tmp_path: Path) -> None:
    inspection = inspect_dotfile(
        _spec(),
        source=tmp_path / "missing-source.toml",
        destination=tmp_path / "destination.toml",
    )

    assert inspection.state is DotfileState.BLOCKED
    assert "fonte não existe" in (inspection.diagnostic or "")

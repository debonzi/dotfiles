from __future__ import annotations

from pathlib import Path

import pytest

from dotfiles.manifest import (
    DestinationRoot,
    ManifestValidationError,
    RootResolutionError,
    discover_manifest,
    load_manifest,
    resolve_destination_roots,
)


def _write_manifest(repository: Path, entries: str) -> Path:
    manifest = repository / "dotfiles.toml"
    manifest.write_text(f"version = 1\n\n{entries}", encoding="utf-8")
    return manifest


def test_loads_valid_manifest_and_discovers_it_from_nested_directory(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    nested = repository / "one" / "two"
    nested.mkdir(parents=True)
    (repository / "config").mkdir()
    (repository / "config" / "tool.toml").write_text("enabled = true\n")
    manifest_path = _write_manifest(
        repository,
        """
[[dotfile]]
name = "tool"
source = "config/tool.toml"
root = "xdg_config"
destination = "tool/config.toml"
""",
    )

    assert discover_manifest(nested) == manifest_path
    manifest = load_manifest(manifest_path)

    assert manifest.repository == repository.resolve()
    assert len(manifest.dotfiles) == 1
    assert manifest.dotfiles[0].root is DestinationRoot.XDG_CONFIG


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("source", "/absolute/source"),
        ("source", "../outside"),
        ("destination", "/absolute/destination"),
        ("destination", "safe/../../outside"),
    ],
)
def test_rejects_unsafe_paths(tmp_path: Path, field: str, value: str) -> None:
    values = {
        "source": "config/tool.toml",
        "destination": "tool/config.toml",
    }
    values[field] = value
    manifest_path = _write_manifest(
        tmp_path,
        f"""
[[dotfile]]
name = "tool"
source = "{values['source']}"
root = "home"
destination = "{values['destination']}"
""",
    )

    with pytest.raises(ManifestValidationError):
        load_manifest(manifest_path)


def test_rejects_source_resolving_outside_repository(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (repository / "linked").symlink_to(outside, target_is_directory=True)
    manifest_path = _write_manifest(
        repository,
        """
[[dotfile]]
name = "escaped"
source = "linked/file.toml"
root = "home"
destination = ".escaped"
""",
    )

    with pytest.raises(ManifestValidationError, match="dentro do repositório"):
        load_manifest(manifest_path)


def test_rejects_duplicate_names_and_destinations(tmp_path: Path) -> None:
    duplicate_name = _write_manifest(
        tmp_path,
        """
[[dotfile]]
name = "same"
source = "one"
root = "home"
destination = ".one"

[[dotfile]]
name = "same"
source = "two"
root = "home"
destination = ".two"
""",
    )
    with pytest.raises(ManifestValidationError, match="nome .* duplicado"):
        load_manifest(duplicate_name)

    duplicate_destination = _write_manifest(
        tmp_path,
        """
[[dotfile]]
name = "one"
source = "one"
root = "home"
destination = ".same"

[[dotfile]]
name = "two"
source = "two"
root = "home"
destination = ".same"
""",
    )
    with pytest.raises(ManifestValidationError, match="destino duplicado"):
        load_manifest(duplicate_destination)


def test_rejects_unknown_root_and_invalid_toml(tmp_path: Path) -> None:
    unknown_root = _write_manifest(
        tmp_path,
        """
[[dotfile]]
name = "tool"
source = "tool.toml"
root = "somewhere"
destination = "tool.toml"
""",
    )
    with pytest.raises(ManifestValidationError, match="raiz desconhecida"):
        load_manifest(unknown_root)

    unknown_root.write_text("version = [", encoding="utf-8")
    with pytest.raises(ManifestValidationError, match="TOML inválido"):
        load_manifest(unknown_root)


def test_resolves_home_and_xdg_fallbacks_without_real_home(tmp_path: Path) -> None:
    home = tmp_path / "home"
    roots = resolve_destination_roots({"HOME": str(home)})

    assert roots.home == home
    assert roots.xdg_config == home / ".config"
    assert roots.xdg_data == home / ".local/share"
    assert roots.xdg_state == home / ".local/state"

    with pytest.raises(RootResolutionError):
        resolve_destination_roots({"HOME": "relative/home"})

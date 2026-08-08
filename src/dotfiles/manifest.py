"""Manifest discovery, parsing, and validation."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

MANIFEST_NAME = "dotfiles.toml"


class DotfilesError(Exception):
    """Base class for errors that can be presented directly to CLI users."""


class ManifestDiscoveryError(DotfilesError):
    """Raised when no manifest can be found."""


class ManifestValidationError(DotfilesError):
    """Raised when the manifest does not satisfy its schema or safety rules."""


class RootResolutionError(DotfilesError):
    """Raised when HOME or an XDG root cannot be resolved safely."""


class DestinationRoot(str, Enum):
    """Destination roots accepted by the manifest."""

    HOME = "home"
    XDG_CONFIG = "xdg_config"
    XDG_DATA = "xdg_data"
    XDG_STATE = "xdg_state"


@dataclass(frozen=True, slots=True)
class DotfileSpec:
    """Validated declarative configuration for one dotfile."""

    name: str
    source: Path
    root: DestinationRoot
    destination: Path

    def source_path(self, repository: Path) -> Path:
        return repository / self.source


@dataclass(frozen=True, slots=True)
class Manifest:
    """A validated manifest and the repository that owns it."""

    path: Path
    repository: Path
    dotfiles: tuple[DotfileSpec, ...]


@dataclass(frozen=True, slots=True)
class DestinationRoots:
    """Concrete filesystem roots used to resolve manifest destinations."""

    home: Path
    xdg_config: Path
    xdg_data: Path
    xdg_state: Path

    def resolve(self, spec: DotfileSpec) -> Path:
        root = {
            DestinationRoot.HOME: self.home,
            DestinationRoot.XDG_CONFIG: self.xdg_config,
            DestinationRoot.XDG_DATA: self.xdg_data,
            DestinationRoot.XDG_STATE: self.xdg_state,
        }[spec.root]
        return root / spec.destination


def discover_manifest(start: Path | None = None) -> Path:
    """Find a manifest from a path or from this installed source checkout.

    Walking parents makes invocation from repository subdirectories work. The
    package location is a second anchor so an editable uv installation also
    works when the process is started outside the repository.
    """

    anchors = [Path.cwd() if start is None else Path(start), Path(__file__).resolve()]
    visited: set[Path] = set()

    for anchor in anchors:
        directory = anchor if anchor.is_dir() else anchor.parent
        for candidate_directory in (directory, *directory.parents):
            if candidate_directory in visited:
                continue
            visited.add(candidate_directory)
            candidate = candidate_directory / MANIFEST_NAME
            if candidate.is_file():
                return candidate

    raise ManifestDiscoveryError(
        f"não foi possível localizar {MANIFEST_NAME}; use --manifest para informar o caminho"
    )


def load_manifest(path: Path) -> Manifest:
    """Parse and validate a manifest without requiring its sources to exist."""

    manifest_path = Path(path)
    if manifest_path.is_dir():
        manifest_path /= MANIFEST_NAME

    try:
        with manifest_path.open("rb") as manifest_file:
            document = tomllib.load(manifest_file)
    except FileNotFoundError as exc:
        raise ManifestDiscoveryError(f"manifesto não encontrado: {manifest_path}") from exc
    except PermissionError as exc:
        raise ManifestDiscoveryError(f"sem acesso ao manifesto: {manifest_path}") from exc
    except OSError as exc:
        raise ManifestDiscoveryError(f"não foi possível ler o manifesto {manifest_path}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ManifestValidationError(f"TOML inválido em {manifest_path}: {exc}") from exc

    repository = manifest_path.parent.resolve()
    version = document.get("version")
    if type(version) is not int or version != 1:
        raise ManifestValidationError("o campo 'version' deve ser o inteiro 1")

    raw_dotfiles = document.get("dotfile")
    if not isinstance(raw_dotfiles, list) or not raw_dotfiles:
        raise ManifestValidationError("o manifesto deve conter ao menos uma tabela [[dotfile]]")

    specs: list[DotfileSpec] = []
    names: set[str] = set()
    destinations: set[tuple[DestinationRoot, Path]] = set()

    for index, raw_spec in enumerate(raw_dotfiles, start=1):
        spec = _parse_spec(raw_spec, index, repository)
        if spec.name in names:
            raise ManifestValidationError(f"nome de dotfile duplicado: {spec.name!r}")

        destination_key = (spec.root, spec.destination)
        if destination_key in destinations:
            raise ManifestValidationError(
                f"destino duplicado: {spec.root.value}/{spec.destination.as_posix()}"
            )

        names.add(spec.name)
        destinations.add(destination_key)
        specs.append(spec)

    return Manifest(
        path=manifest_path.resolve(),
        repository=repository,
        dotfiles=tuple(specs),
    )


def resolve_destination_roots(
    environ: Mapping[str, str] | None = None,
) -> DestinationRoots:
    """Resolve HOME and XDG roots using XDG-compliant fallbacks."""

    environment = os.environ if environ is None else environ
    home_value = environment.get("HOME")
    home = Path(home_value) if home_value else Path.home()
    _require_absolute_root("HOME", home)

    xdg_config = _xdg_root(environment, "XDG_CONFIG_HOME", home / ".config")
    xdg_data = _xdg_root(environment, "XDG_DATA_HOME", home / ".local/share")
    xdg_state = _xdg_root(environment, "XDG_STATE_HOME", home / ".local/state")
    return DestinationRoots(
        home=home,
        xdg_config=xdg_config,
        xdg_data=xdg_data,
        xdg_state=xdg_state,
    )


def _parse_spec(raw_spec: Any, index: int, repository: Path) -> DotfileSpec:
    label = f"dotfile #{index}"
    if not isinstance(raw_spec, dict):
        raise ManifestValidationError(f"{label} deve ser uma tabela TOML")

    name = _required_string(raw_spec, "name", label)
    source_value = _required_string(raw_spec, "source", label)
    root_value = _required_string(raw_spec, "root", label)
    destination_value = _required_string(raw_spec, "destination", label)

    try:
        root = DestinationRoot(root_value)
    except ValueError as exc:
        known = ", ".join(root.value for root in DestinationRoot)
        raise ManifestValidationError(
            f"raiz desconhecida em {label}: {root_value!r}; use uma de: {known}"
        ) from exc

    source = _safe_relative_path(source_value, "fonte", label)
    destination = _safe_relative_path(destination_value, "destino", label)

    try:
        resolved_source = (repository / source).resolve(strict=False)
        resolved_source.relative_to(repository)
    except (OSError, ValueError) as exc:
        raise ManifestValidationError(
            f"fonte em {label} deve permanecer dentro do repositório: {source_value!r}"
        ) from exc

    return DotfileSpec(
        name=name,
        source=source,
        root=root,
        destination=destination,
    )


def _required_string(document: Mapping[str, Any], key: str, label: str) -> str:
    value = document.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ManifestValidationError(f"campo {key!r} de {label} deve ser uma string não vazia")
    return value


def _safe_relative_path(value: str, field: str, label: str) -> Path:
    path = Path(value)
    if path.is_absolute() or not path.parts or ".." in path.parts:
        raise ManifestValidationError(
            f"{field} em {label} deve ser um caminho relativo sem '..': {value!r}"
        )
    return path


def _xdg_root(environment: Mapping[str, str], variable: str, fallback: Path) -> Path:
    value = environment.get(variable)
    root = Path(value) if value else fallback
    _require_absolute_root(variable, root)
    return root


def _require_absolute_root(variable: str, root: Path) -> None:
    if not root.is_absolute():
        raise RootResolutionError(f"{variable} deve conter um caminho absoluto: {root}")

"""Read-only inspection of dotfile sources and destinations."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path

from dotfiles.manifest import DestinationRoots, DotfileSpec, Manifest
from dotfiles.state import DotfileState


@dataclass(frozen=True, slots=True)
class DotfileInspection:
    """Observed state for one manifest entry."""

    spec: DotfileSpec
    source: Path
    destination: Path
    state: DotfileState
    diagnostic: str | None = None
    link_target: str | None = None
    destination_identity: tuple[int, int, int, int, int] | None = None

    @property
    def expected_action(self) -> str:
        return self.state.expected_action


def inspect_manifest(
    manifest: Manifest,
    roots: DestinationRoots,
) -> tuple[DotfileInspection, ...]:
    """Inspect every manifest entry without changing the filesystem."""

    return tuple(
        inspect_dotfile(
            spec,
            source=spec.source_path(manifest.repository),
            destination=roots.resolve(spec),
        )
        for spec in manifest.dotfiles
    )


def inspect_dotfile(
    spec: DotfileSpec,
    *,
    source: Path,
    destination: Path,
) -> DotfileInspection:
    """Classify one destination relative to its expected source."""

    source = Path(source)
    destination = Path(destination)

    source_error, resolved_source = _inspect_source(source)
    if source_error is not None:
        return _blocked(spec, source, destination, source_error)

    try:
        destination_exists = os.path.lexists(destination)
    except OSError as exc:
        return _blocked(
            spec,
            source,
            destination,
            f"não foi possível acessar o destino: {exc}",
        )

    if not destination_exists:
        # lexists() is required to distinguish a missing path from a dangling
        # symlink. lstat() also lets us surface access errors hidden by a False.
        try:
            destination.lstat()
        except FileNotFoundError:
            return DotfileInspection(
                spec=spec,
                source=source,
                destination=destination,
                state=DotfileState.MISSING,
            )
        except OSError as exc:
            return _blocked(
                spec,
                source,
                destination,
                f"não foi possível acessar o destino: {exc}",
            )

    try:
        destination_stat = destination.lstat()
    except OSError as exc:
        return _blocked(
            spec,
            source,
            destination,
            f"não foi possível inspecionar o destino: {exc}",
        )

    destination_identity = _stat_identity(destination_stat)
    if stat.S_ISLNK(destination_stat.st_mode):
        return _inspect_link(
            spec,
            source,
            destination,
            resolved_source,
            destination_identity,
        )

    if stat.S_ISREG(destination_stat.st_mode):
        return DotfileInspection(
            spec=spec,
            source=source,
            destination=destination,
            state=DotfileState.LOCAL_FILE,
            destination_identity=destination_identity,
        )

    if stat.S_ISDIR(destination_stat.st_mode):
        diagnostic = "o destino é um diretório e exige intervenção manual"
    else:
        diagnostic = "o destino não é arquivo regular nem link simbólico"
    return _blocked(
        spec,
        source,
        destination,
        diagnostic,
        destination_identity=destination_identity,
    )


def _inspect_source(source: Path) -> tuple[str | None, Path | None]:
    try:
        source_stat = source.stat()
    except FileNotFoundError:
        return "a fonte não existe", None
    except OSError as exc:
        return f"não foi possível acessar a fonte: {exc}", None

    if not stat.S_ISREG(source_stat.st_mode):
        return "a fonte não é um arquivo regular", None

    try:
        return None, source.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        return f"não foi possível resolver a fonte: {exc}", None


def _inspect_link(
    spec: DotfileSpec,
    source: Path,
    destination: Path,
    resolved_source: Path | None,
    destination_identity: tuple[int, int, int, int, int],
) -> DotfileInspection:
    try:
        link_target = os.readlink(destination)
    except OSError as exc:
        return _blocked(
            spec,
            source,
            destination,
            f"não foi possível ler o link de destino: {exc}",
            destination_identity=destination_identity,
        )

    try:
        destination.stat()
    except FileNotFoundError:
        return DotfileInspection(
            spec=spec,
            source=source,
            destination=destination,
            state=DotfileState.BROKEN_LINK,
            link_target=link_target,
            destination_identity=destination_identity,
        )
    except OSError as exc:
        return _blocked(
            spec,
            source,
            destination,
            f"não foi possível seguir o link de destino: {exc}",
            link_target=link_target,
            destination_identity=destination_identity,
        )

    try:
        resolved_destination = destination.resolve(strict=True)
    except FileNotFoundError:
        return DotfileInspection(
            spec=spec,
            source=source,
            destination=destination,
            state=DotfileState.BROKEN_LINK,
            link_target=link_target,
            destination_identity=destination_identity,
        )
    except (OSError, RuntimeError) as exc:
        return _blocked(
            spec,
            source,
            destination,
            f"não foi possível resolver o link de destino: {exc}",
            link_target=link_target,
            destination_identity=destination_identity,
        )

    state = (
        DotfileState.CONFIGURED
        if resolved_destination == resolved_source
        else DotfileState.OTHER_LINK
    )
    return DotfileInspection(
        spec=spec,
        source=source,
        destination=destination,
        state=state,
        link_target=link_target,
        destination_identity=destination_identity,
    )


def _blocked(
    spec: DotfileSpec,
    source: Path,
    destination: Path,
    diagnostic: str,
    *,
    link_target: str | None = None,
    destination_identity: tuple[int, int, int, int, int] | None = None,
) -> DotfileInspection:
    return DotfileInspection(
        spec=spec,
        source=source,
        destination=destination,
        state=DotfileState.BLOCKED,
        diagnostic=diagnostic,
        link_target=link_target,
        destination_identity=destination_identity,
    )


def _stat_identity(value: os.stat_result) -> tuple[int, int, int, int, int]:
    """Return stable metadata used to notice changes after planning."""

    return (
        value.st_mode,
        value.st_dev,
        value.st_ino,
        value.st_size,
        value.st_mtime_ns,
    )

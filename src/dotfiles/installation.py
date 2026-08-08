"""Safe, recorded execution of installation plans."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from dotfiles.inspection import DotfileInspection, inspect_dotfile
from dotfiles.manifest import DotfilesError
from dotfiles.planning import InstallAction, InstallationPlan, InstallationPlanItem
from dotfiles.state import DotfileState


class InstallationError(DotfilesError):
    """Raised when the installer cannot safely prepare or record an operation."""


class DestinationChangedError(InstallationError):
    """Raised when a destination no longer matches the reviewed plan."""


class ExecutionStatus(str, Enum):
    """Terminal result for one selected plan item."""

    INSTALLED = "installed"
    UNCHANGED = "unchanged"
    BLOCKED = "blocked"
    CONFIRMATION_REQUIRED = "confirmation_required"
    STATE_CHANGED = "state_changed"
    FAILED = "failed"

    @property
    def label(self) -> str:
        return {
            ExecutionStatus.INSTALLED: "instalado",
            ExecutionStatus.UNCHANGED: "sem alteração",
            ExecutionStatus.BLOCKED: "bloqueado",
            ExecutionStatus.CONFIRMATION_REQUIRED: "confirmação necessária",
            ExecutionStatus.STATE_CHANGED: "estado alterado; abortado",
            ExecutionStatus.FAILED: "falhou",
        }[self]


@dataclass(frozen=True, slots=True)
class InstallationItemResult:
    """Result for one item, including recovery information when applicable."""

    name: str
    status: ExecutionStatus
    error: str | None = None
    backup_path: Path | None = None
    rollback: str | None = None


@dataclass(frozen=True, slots=True)
class InstallationResult:
    """Result of one plan execution."""

    items: tuple[InstallationItemResult, ...]
    operation_directory: Path | None = None
    operation_manifest: Path | None = None

    @property
    def ok(self) -> bool:
        return all(
            item.status in {ExecutionStatus.INSTALLED, ExecutionStatus.UNCHANGED}
            for item in self.items
        )


@dataclass(frozen=True, slots=True)
class _BackupInfo:
    path: Path
    relative_path: str
    size: int
    sha256: str
    original_mode: int
    original_mtime_ns: int

    def record(self) -> dict[str, Any]:
        return {
            "path": self.relative_path,
            "size": self.size,
            "sha256": self.sha256,
            "original_mode": oct(self.original_mode),
            "original_mtime_ns": self.original_mtime_ns,
        }


class _OperationStore:
    """Private operation directory with an atomically updated JSON manifest."""

    def __init__(self, operation_directory: Path, document: dict[str, Any]) -> None:
        self.operation_directory = operation_directory
        self.backup_directory = operation_directory / "backups"
        self.manifest_path = operation_directory / "operation.json"
        self.document = document

    @classmethod
    def create(
        cls,
        *,
        state_root: Path,
        plan: InstallationPlan,
        manifest_path: Path | None,
        repository: Path | None,
    ) -> _OperationStore:
        state_root = Path(state_root)
        if not state_root.is_absolute():
            raise InstallationError(
                f"a raiz de estado deve ser absoluta: {state_root}"
            )

        try:
            state_root.mkdir(parents=True, exist_ok=True)
            dotfiles_directory = _ensure_private_directory(state_root / "dotfiles")
            operations_directory = _ensure_private_directory(
                dotfiles_directory / "operations"
            )
            operation_id = _new_operation_id()
            operation_directory = operations_directory / operation_id
            operation_directory.mkdir(mode=0o700)
            os.chmod(operation_directory, 0o700)
            backup_directory = operation_directory / "backups"
            backup_directory.mkdir(mode=0o700)
            os.chmod(backup_directory, 0o700)
        except OSError as exc:
            raise InstallationError(
                f"não foi possível criar o registro da operação em {state_root}: {exc}"
            ) from exc

        now = _utc_now()
        document: dict[str, Any] = {
            "version": 1,
            "id": operation_id,
            "status": "running",
            "created_at": now,
            "finished_at": None,
            "repository": str(repository) if repository is not None else None,
            "source_manifest": str(manifest_path) if manifest_path is not None else None,
            "items": [_initial_item_record(item) for item in plan.items],
        }
        store = cls(operation_directory, document)
        store.persist()
        return store

    def persist(self) -> None:
        payload = json.dumps(
            self.document,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        ).encode("utf-8") + b"\n"
        temporary = self.operation_directory / f".operation-{uuid.uuid4().hex}.tmp"
        descriptor: int | None = None
        try:
            descriptor = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
            with os.fdopen(descriptor, "wb") as output:
                descriptor = None
                output.write(payload)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, self.manifest_path)
            os.chmod(self.manifest_path, 0o600)
            _fsync_directory(self.operation_directory)
        except OSError as exc:
            raise InstallationError(
                f"não foi possível atualizar {self.manifest_path}: {exc}"
            ) from exc
        finally:
            if descriptor is not None:
                os.close(descriptor)
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass


def execute_installation(
    plan: InstallationPlan,
    *,
    state_root: Path,
    confirmed_replacements: frozenset[str] | set[str] = frozenset(),
    manifest_path: Path | None = None,
    repository: Path | None = None,
) -> InstallationResult:
    """Execute a reviewed plan item by item without claiming global atomicity.

    A link to another valid location is never replaced unless its item name is
    present in ``confirmed_replacements``. Every destination is inspected again
    immediately before replacement.
    """

    confirmed = frozenset(confirmed_replacements)
    has_mutation = any(
        item.action.changes_destination
        and (
            not item.requires_explicit_confirmation
            or item.name in confirmed
        )
        for item in plan.items
    )

    if not has_mutation:
        return InstallationResult(
            items=tuple(_non_mutating_result(item, confirmed) for item in plan.items)
        )

    store = _OperationStore.create(
        state_root=state_root,
        plan=plan,
        manifest_path=manifest_path,
        repository=repository,
    )
    records = store.document["items"]
    results: list[InstallationItemResult] = []

    for index, item in enumerate(plan.items):
        record = records[index]
        record["explicitly_confirmed"] = (
            item.requires_explicit_confirmation and item.name in confirmed
        )
        if item.action is InstallAction.NONE:
            result = InstallationItemResult(item.name, ExecutionStatus.UNCHANGED)
        elif item.action is InstallAction.BLOCKED:
            result = InstallationItemResult(
                item.name,
                ExecutionStatus.BLOCKED,
                error=item.inspection.diagnostic,
            )
        elif item.requires_explicit_confirmation and item.name not in confirmed:
            result = InstallationItemResult(
                item.name,
                ExecutionStatus.CONFIRMATION_REQUIRED,
                error="o link para outro local não recebeu confirmação explícita",
            )
        else:
            result = _execute_item(item, index=index, store=store, record=record)

        _update_item_record(record, result)
        store.persist()
        results.append(result)

    successful = all(
        result.status in {ExecutionStatus.INSTALLED, ExecutionStatus.UNCHANGED}
        for result in results
    )
    store.document["status"] = "completed" if successful else "partial_failure"
    store.document["finished_at"] = _utc_now()
    store.persist()
    return InstallationResult(
        items=tuple(results),
        operation_directory=store.operation_directory,
        operation_manifest=store.manifest_path,
    )


def _non_mutating_result(
    item: InstallationPlanItem,
    confirmed: frozenset[str],
) -> InstallationItemResult:
    if item.action is InstallAction.NONE:
        return InstallationItemResult(item.name, ExecutionStatus.UNCHANGED)
    if item.action is InstallAction.BLOCKED:
        return InstallationItemResult(
            item.name,
            ExecutionStatus.BLOCKED,
            error=item.inspection.diagnostic,
        )
    if item.requires_explicit_confirmation and item.name not in confirmed:
        return InstallationItemResult(
            item.name,
            ExecutionStatus.CONFIRMATION_REQUIRED,
            error="o link para outro local não recebeu confirmação explícita",
        )
    raise AssertionError("uma ação mutável deveria possuir um registro de operação")


def _execute_item(
    item: InstallationPlanItem,
    *,
    index: int,
    store: _OperationStore,
    record: dict[str, Any],
) -> InstallationItemResult:
    backup: _BackupInfo | None = None
    try:
        _assert_destination_unchanged(item)
        if item.action is InstallAction.BACKUP_AND_LINK:
            backup = _backup_local_file(item, index=index, store=store)
            record["backup"] = backup.record()
            record["status"] = "backup_created"
            store.persist()

        _install_absolute_link(item)
        verification = _reinspect(item)
        if verification.state is not DotfileState.CONFIGURED:
            raise InstallationError(
                "a verificação após a troca não encontrou o link configurado"
            )
        return InstallationItemResult(
            item.name,
            ExecutionStatus.INSTALLED,
            backup_path=backup.path if backup is not None else None,
        )
    except DestinationChangedError as exc:
        rollback, rollback_error = _restore_original(item, backup)
        message = str(exc)
        if rollback_error:
            message = f"{message}; rollback: {rollback_error}"
        return InstallationItemResult(
            item.name,
            ExecutionStatus.STATE_CHANGED,
            error=message,
            backup_path=backup.path if backup is not None else None,
            rollback=rollback,
        )
    except Exception as exc:
        rollback, rollback_error = _restore_original(item, backup)
        message = str(exc) or exc.__class__.__name__
        if rollback_error:
            message = f"{message}; rollback: {rollback_error}"
        return InstallationItemResult(
            item.name,
            ExecutionStatus.FAILED,
            error=message,
            backup_path=backup.path if backup is not None else None,
            rollback=rollback,
        )


def _install_absolute_link(item: InstallationPlanItem) -> None:
    destination = item.inspection.destination
    try:
        absolute_source = item.inspection.source.absolute()
        destination.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise InstallationError(
            f"não foi possível preparar o diretório de {destination}: {exc}"
        ) from exc

    temporary = destination.parent / (
        f".{destination.name}.dotfiles-{uuid.uuid4().hex}.tmp"
    )
    try:
        os.symlink(str(absolute_source), temporary)
        # This second check narrows the race window to the atomic replacement.
        _assert_destination_unchanged(item)
        os.replace(temporary, destination)
        _fsync_directory(destination.parent)
    except OSError as exc:
        raise InstallationError(
            f"não foi possível criar o link em {destination}: {exc}"
        ) from exc
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _backup_local_file(
    item: InstallationPlanItem,
    *,
    index: int,
    store: _OperationStore,
) -> _BackupInfo:
    destination = item.inspection.destination
    backup_path = store.backup_directory / f"{index + 1:04d}.backup"
    temporary = store.backup_directory / f".{index + 1:04d}-{uuid.uuid4().hex}.tmp"
    source_descriptor: int | None = None
    destination_descriptor: int | None = None
    digest = hashlib.sha256()

    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        source_descriptor = os.open(destination, flags)
        source_stat = os.fstat(source_descriptor)
        if not stat.S_ISREG(source_stat.st_mode):
            raise DestinationChangedError(
                f"{item.name}: o destino deixou de ser um arquivo regular"
            )
        if _stat_identity(source_stat) != item.inspection.destination_identity:
            raise DestinationChangedError(
                f"{item.name}: o destino mudou desde a apresentação do plano"
            )

        destination_descriptor = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600,
        )
        with os.fdopen(source_descriptor, "rb") as source_file:
            source_descriptor = None
            with os.fdopen(destination_descriptor, "wb") as backup_file:
                destination_descriptor = None
                while chunk := source_file.read(1024 * 1024):
                    backup_file.write(chunk)
                    digest.update(chunk)
                backup_file.flush()
                os.fsync(backup_file.fileno())

        _assert_destination_unchanged(item)
        os.replace(temporary, backup_path)
        os.chmod(backup_path, 0o600)
        _fsync_directory(store.backup_directory)
    except DestinationChangedError:
        raise
    except OSError as exc:
        raise InstallationError(
            f"não foi possível guardar o backup de {destination}: {exc}"
        ) from exc
    finally:
        if source_descriptor is not None:
            os.close(source_descriptor)
        if destination_descriptor is not None:
            os.close(destination_descriptor)
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass

    return _BackupInfo(
        path=backup_path,
        relative_path=backup_path.relative_to(store.operation_directory).as_posix(),
        size=source_stat.st_size,
        sha256=digest.hexdigest(),
        original_mode=stat.S_IMODE(source_stat.st_mode),
        original_mtime_ns=source_stat.st_mtime_ns,
    )


def _restore_original(
    item: InstallationPlanItem,
    backup: _BackupInfo | None,
) -> tuple[str, str | None]:
    """Restore only our own replacement; never overwrite a concurrent change."""

    try:
        current = _reinspect(item)
        if _same_observation(item.inspection, current):
            return "not_needed", None

        # A configured link is the only changed state this installer creates.
        if current.state is not DotfileState.CONFIGURED:
            return "not_safe", "o destino foi alterado externamente; não foi sobrescrito"

        original_state = item.inspection.state
        if original_state is DotfileState.MISSING:
            item.inspection.destination.unlink()
            _fsync_directory(item.inspection.destination.parent)
            return "restored", None

        if original_state is DotfileState.LOCAL_FILE:
            if backup is None:
                return "failed", "o backup necessário para restaurar não existe"
            _restore_local_file(item.inspection.destination, backup)
            return "restored", None

        if original_state in {DotfileState.BROKEN_LINK, DotfileState.OTHER_LINK}:
            target = item.previous_link_target
            if target is None:
                return "failed", "o alvo anterior do link não foi registrado"
            _replace_with_symlink(item.inspection.destination, target)
            return "restored", None

        return "not_safe", "o estado original não admite restauração automática"
    except Exception as exc:
        return "failed", str(exc) or exc.__class__.__name__


def _restore_local_file(destination: Path, backup: _BackupInfo) -> None:
    temporary = destination.parent / (
        f".{destination.name}.dotfiles-restore-{uuid.uuid4().hex}.tmp"
    )
    descriptor: int | None = None
    try:
        descriptor = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600,
        )
        with backup.path.open("rb") as backup_file:
            with os.fdopen(descriptor, "wb") as destination_file:
                descriptor = None
                shutil.copyfileobj(backup_file, destination_file)
                destination_file.flush()
                os.fsync(destination_file.fileno())
        os.chmod(temporary, backup.original_mode)
        os.utime(
            temporary,
            ns=(backup.original_mtime_ns, backup.original_mtime_ns),
        )
        os.replace(temporary, destination)
        _fsync_directory(destination.parent)
    finally:
        if descriptor is not None:
            os.close(descriptor)
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _replace_with_symlink(destination: Path, target: str) -> None:
    temporary = destination.parent / (
        f".{destination.name}.dotfiles-restore-{uuid.uuid4().hex}.tmp"
    )
    try:
        os.symlink(target, temporary)
        os.replace(temporary, destination)
        _fsync_directory(destination.parent)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _assert_destination_unchanged(item: InstallationPlanItem) -> None:
    current = _reinspect(item)
    if not _same_observation(item.inspection, current):
        detail = current.state.value
        if current.diagnostic:
            detail = f"{detail}: {current.diagnostic}"
        raise DestinationChangedError(
            f"{item.name}: o destino mudou desde o plano (agora: {detail})"
        )


def _reinspect(item: InstallationPlanItem) -> DotfileInspection:
    inspection = item.inspection
    return inspect_dotfile(
        inspection.spec,
        source=inspection.source,
        destination=inspection.destination,
    )


def _same_observation(
    planned: DotfileInspection,
    current: DotfileInspection,
) -> bool:
    return (
        planned.state is current.state
        and planned.diagnostic == current.diagnostic
        and planned.link_target == current.link_target
        and planned.destination_identity == current.destination_identity
    )


def _stat_identity(value: os.stat_result) -> tuple[int, int, int, int, int]:
    return (
        value.st_mode,
        value.st_dev,
        value.st_ino,
        value.st_size,
        value.st_mtime_ns,
    )


def _ensure_private_directory(path: Path) -> Path:
    if os.path.lexists(path):
        if path.is_symlink() or not path.is_dir():
            raise InstallationError(
                f"o caminho de estado gerenciado não é um diretório seguro: {path}"
            )
    else:
        path.mkdir(mode=0o700)
    os.chmod(path, 0o700)
    return path


def _initial_item_record(item: InstallationPlanItem) -> dict[str, Any]:
    return {
        "name": item.name,
        "source": str(item.inspection.source),
        "destination": str(item.inspection.destination),
        "planned_state": item.inspection.state.value,
        "action": item.action.value,
        "requires_explicit_confirmation": item.requires_explicit_confirmation,
        "explicitly_confirmed": False,
        "previous_link_target": item.previous_link_target,
        "diagnostic": item.inspection.diagnostic,
        "status": "pending",
        "error": None,
        "backup": None,
        "rollback": None,
    }


def _update_item_record(
    record: dict[str, Any],
    result: InstallationItemResult,
) -> None:
    record["status"] = result.status.value
    record["error"] = result.error
    record["rollback"] = result.rollback


def _new_operation_id() -> str:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    return f"{timestamp}-{uuid.uuid4().hex[:8]}"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _fsync_directory(path: Path) -> None:
    """Best-effort durability for directory entries on supported filesystems."""

    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError:
        return
    try:
        try:
            os.fsync(descriptor)
        except OSError:
            pass
    finally:
        os.close(descriptor)

"""Read-only access to persisted installation operation history."""

from __future__ import annotations

import hashlib
import json
import stat
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any


class BackupAvailability(str, Enum):
    """Observed availability and integrity of a recorded backup payload."""

    AVAILABLE = "disponível"
    MISSING = "payload ausente"
    RESTORED = "já restaurado manualmente"
    CORRUPT = "payload alterado"
    INACCESSIBLE = "payload inacessível"
    INVALID = "registro inválido"


@dataclass(frozen=True, slots=True)
class HistoryIssue:
    """A recoverable problem found while reading operation history."""

    path: Path
    message: str


@dataclass(frozen=True, slots=True)
class BackupRecord:
    """A backup reference from one operation item and its current state."""

    recorded_path: str
    payload_path: Path | None
    availability: BackupAvailability
    size: int | None = None
    sha256: str | None = None
    original_mode: int | None = None
    original_mtime_ns: int | None = None
    destination_matches: bool = False
    diagnostic: str | None = None


@dataclass(frozen=True, slots=True)
class HistoryItem:
    """One valid item recovered from an operation manifest."""

    operation_id: str
    operation_status: str
    created_at: str
    created_datetime: datetime | None
    manifest_path: Path
    name: str
    source: Path | None
    destination: Path
    status: str
    action: str | None
    rollback: str | None
    backup: BackupRecord | None

    @property
    def sort_key(self) -> tuple[datetime, str, str]:
        timestamp = self.created_datetime or datetime.min.replace(tzinfo=timezone.utc)
        return timestamp, self.operation_id, str(self.manifest_path)


@dataclass(frozen=True, slots=True)
class OperationHistory:
    """All readable history items plus non-fatal diagnostics."""

    operations_directory: Path
    items: tuple[HistoryItem, ...]
    issues: tuple[HistoryIssue, ...]

    @property
    def backups(self) -> tuple[HistoryItem, ...]:
        """Return items with backup records in deterministic newest-first order."""

        return tuple(
            sorted(
                (item for item in self.items if item.backup is not None),
                key=lambda item: item.sort_key,
                reverse=True,
            )
        )

    def latest_applicable(self, *, name: str, destination: Path) -> HistoryItem | None:
        """Find the latest successful installation record for one destination.

        Per-item success is authoritative even when the enclosing operation ended
        in a partial failure. A newer no-backup installation intentionally hides
        older backup records, which may describe a previous configuration cycle.
        """

        candidates = (
            item
            for item in self.items
            if item.name == name
            and item.destination == destination
            and item.status == "installed"
        )
        return max(candidates, key=lambda item: item.sort_key, default=None)

    def latest_incomplete_backup(
        self,
        *,
        name: str,
        destination: Path,
    ) -> HistoryItem | None:
        """Find a recorded backup from an interrupted item as a cautious fallback."""

        candidates = (
            item
            for item in self.items
            if item.name == name
            and item.destination == destination
            and item.status == "backup_created"
            and item.backup is not None
        )
        return max(candidates, key=lambda item: item.sort_key, default=None)


def read_operation_history(state_root: Path) -> OperationHistory:
    """Read operation manifests without creating or changing any state path.

    Broken manifests and item records become issues so the remaining valid
    operations are still useful.
    """

    dotfiles_directory = Path(state_root) / "dotfiles"
    operations_directory = dotfiles_directory / "operations"
    items: list[HistoryItem] = []
    issues: list[HistoryIssue] = []

    try:
        dotfiles_stat = dotfiles_directory.lstat()
    except FileNotFoundError:
        return OperationHistory(operations_directory, (), ())
    except OSError as exc:
        return OperationHistory(
            operations_directory,
            (),
            (
                HistoryIssue(
                    dotfiles_directory,
                    f"não foi possível acessar o diretório de estado: {exc}",
                ),
            ),
        )
    if stat.S_ISLNK(dotfiles_stat.st_mode) or not stat.S_ISDIR(dotfiles_stat.st_mode):
        return OperationHistory(
            operations_directory,
            (),
            (
                HistoryIssue(
                    dotfiles_directory,
                    "o caminho de estado gerenciado não é um diretório real e seguro",
                ),
            ),
        )

    try:
        directory_stat = operations_directory.lstat()
    except FileNotFoundError:
        return OperationHistory(operations_directory, (), ())
    except OSError as exc:
        return OperationHistory(
            operations_directory,
            (),
            (HistoryIssue(operations_directory, f"não foi possível acessar o histórico: {exc}"),),
        )

    if stat.S_ISLNK(directory_stat.st_mode) or not stat.S_ISDIR(directory_stat.st_mode):
        return OperationHistory(
            operations_directory,
            (),
            (
                HistoryIssue(
                    operations_directory,
                    "o caminho de operações não é um diretório real e seguro",
                ),
            ),
        )

    try:
        operation_directories = sorted(operations_directory.iterdir(), key=lambda path: path.name)
    except OSError as exc:
        return OperationHistory(
            operations_directory,
            (),
            (HistoryIssue(operations_directory, f"não foi possível listar o histórico: {exc}"),),
        )

    for operation_directory in operation_directories:
        manifest_path = operation_directory / "operation.json"
        try:
            operation_stat = operation_directory.lstat()
        except OSError as exc:
            issues.append(
                HistoryIssue(
                    operation_directory,
                    f"não foi possível inspecionar a operação: {exc}",
                )
            )
            continue
        if stat.S_ISLNK(operation_stat.st_mode) or not stat.S_ISDIR(operation_stat.st_mode):
            issues.append(
                HistoryIssue(
                    operation_directory,
                    "entrada de operação ignorada: não é um diretório real",
                )
            )
            continue

        document = _read_document(manifest_path, issues)
        if document is None:
            continue
        items.extend(
            _parse_operation_document(
                document,
                operation_directory=operation_directory,
                manifest_path=manifest_path,
                issues=issues,
            )
        )

    return OperationHistory(
        operations_directory=operations_directory,
        items=tuple(items),
        issues=tuple(issues),
    )


def _read_document(path: Path, issues: list[HistoryIssue]) -> dict[str, Any] | None:
    try:
        manifest_stat = path.lstat()
        if stat.S_ISLNK(manifest_stat.st_mode) or not stat.S_ISREG(manifest_stat.st_mode):
            issues.append(HistoryIssue(path, "manifesto de operação não é um arquivo regular"))
            return None
        with path.open("rb") as input_file:
            document = json.load(input_file)
    except FileNotFoundError:
        issues.append(HistoryIssue(path, "manifesto de operação ausente"))
        return None
    except PermissionError as exc:
        issues.append(HistoryIssue(path, f"manifesto de operação inacessível: {exc}"))
        return None
    except OSError as exc:
        issues.append(HistoryIssue(path, f"não foi possível ler o manifesto de operação: {exc}"))
        return None
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        issues.append(HistoryIssue(path, f"manifesto de operação inválido: {exc}"))
        return None

    if not isinstance(document, dict):
        issues.append(HistoryIssue(path, "manifesto de operação deve ser um objeto JSON"))
        return None
    if document.get("version") != 1:
        issues.append(HistoryIssue(path, "versão de manifesto de operação desconhecida"))
        return None
    return document


def _parse_operation_document(
    document: dict[str, Any],
    *,
    operation_directory: Path,
    manifest_path: Path,
    issues: list[HistoryIssue],
) -> list[HistoryItem]:
    raw_id = document.get("id")
    if isinstance(raw_id, str) and raw_id:
        operation_id = raw_id
        if raw_id != operation_directory.name:
            issues.append(HistoryIssue(manifest_path, "id da operação difere do nome do diretório"))
    else:
        operation_id = operation_directory.name
        issues.append(HistoryIssue(manifest_path, "id da operação ausente ou inválido"))

    raw_status = document.get("status")
    if isinstance(raw_status, str) and raw_status:
        operation_status = raw_status
    else:
        operation_status = "unknown"
        issues.append(HistoryIssue(manifest_path, "estado da operação ausente ou inválido"))

    raw_created_at = document.get("created_at")
    if isinstance(raw_created_at, str) and raw_created_at:
        created_at = raw_created_at
        created_datetime = _parse_datetime(raw_created_at)
        if created_datetime is None:
            issues.append(HistoryIssue(manifest_path, "data de criação da operação inválida"))
    else:
        created_at = "desconhecida"
        created_datetime = None
        issues.append(HistoryIssue(manifest_path, "data de criação da operação ausente"))

    raw_items = document.get("items")
    if not isinstance(raw_items, list):
        issues.append(HistoryIssue(manifest_path, "lista de itens ausente ou inválida"))
        return []

    parsed: list[HistoryItem] = []
    for index, raw_item in enumerate(raw_items, start=1):
        label = f"item #{index}"
        if not isinstance(raw_item, dict):
            issues.append(HistoryIssue(manifest_path, f"{label} ignorado: deve ser um objeto"))
            continue

        name = raw_item.get("name")
        destination_value = raw_item.get("destination")
        status = raw_item.get("status")
        if not isinstance(name, str) or not name:
            issues.append(HistoryIssue(manifest_path, f"{label} ignorado: nome inválido"))
            continue
        if not isinstance(destination_value, str) or not destination_value:
            issues.append(
                HistoryIssue(
                    manifest_path,
                    f"{label} ({name}) ignorado: destino inválido",
                )
            )
            continue
        destination = Path(destination_value)
        if not destination.is_absolute():
            issues.append(
                HistoryIssue(
                    manifest_path,
                    f"{label} ({name}) ignorado: destino não é absoluto",
                )
            )
            continue
        if not isinstance(status, str) or not status:
            issues.append(
                HistoryIssue(
                    manifest_path,
                    f"{label} ({name}) ignorado: estado inválido",
                )
            )
            continue

        source_value = raw_item.get("source")
        source = Path(source_value) if isinstance(source_value, str) and source_value else None
        action = raw_item.get("action")
        rollback = raw_item.get("rollback")
        backup = _parse_backup(
            raw_item.get("backup"),
            operation_directory=operation_directory,
            destination=destination,
            manifest_path=manifest_path,
            item_label=f"{label} ({name})",
            issues=issues,
        )
        parsed.append(
            HistoryItem(
                operation_id=operation_id,
                operation_status=operation_status,
                created_at=created_at,
                created_datetime=created_datetime,
                manifest_path=manifest_path,
                name=name,
                source=source,
                destination=destination,
                status=status,
                action=action if isinstance(action, str) else None,
                rollback=rollback if isinstance(rollback, str) else None,
                backup=backup,
            )
        )
    return parsed


def _parse_backup(
    raw_backup: Any,
    *,
    operation_directory: Path,
    destination: Path,
    manifest_path: Path,
    item_label: str,
    issues: list[HistoryIssue],
) -> BackupRecord | None:
    if raw_backup is None:
        return None
    if not isinstance(raw_backup, dict):
        message = f"{item_label}: registro de backup inválido"
        issues.append(HistoryIssue(manifest_path, message))
        return BackupRecord("<inválido>", None, BackupAvailability.INVALID, diagnostic=message)

    path_value = raw_backup.get("path")
    if not isinstance(path_value, str) or not path_value:
        message = f"{item_label}: caminho do backup ausente ou inválido"
        issues.append(HistoryIssue(manifest_path, message))
        return BackupRecord("<inválido>", None, BackupAvailability.INVALID, diagnostic=message)

    relative_path = Path(path_value)
    if relative_path.is_absolute() or ".." in relative_path.parts:
        message = f"{item_label}: caminho do backup escapa do diretório da operação"
        issues.append(HistoryIssue(manifest_path, message))
        return BackupRecord(path_value, None, BackupAvailability.INVALID, diagnostic=message)

    payload_path = operation_directory / relative_path
    path_error = _payload_path_error(operation_directory, payload_path)
    if path_error is not None:
        message = f"{item_label}: caminho do backup inseguro: {path_error}"
        issues.append(HistoryIssue(manifest_path, message))
        return BackupRecord(path_value, None, BackupAvailability.INVALID, diagnostic=message)

    size = raw_backup.get("size")
    sha256 = raw_backup.get("sha256")
    original_mode = _parse_mode(raw_backup.get("original_mode"))
    original_mtime_ns = raw_backup.get("original_mtime_ns")
    metadata_valid = (
        type(size) is int
        and size >= 0
        and isinstance(sha256, str)
        and len(sha256) == 64
        and all(character in "0123456789abcdefABCDEF" for character in sha256)
        and original_mode is not None
        and type(original_mtime_ns) is int
        and original_mtime_ns >= 0
    )
    destination_matches = (
        _regular_file_matches(destination, size, sha256) if metadata_valid else False
    )
    if not metadata_valid:
        message = f"{item_label}: metadados do backup inválidos"
        issues.append(HistoryIssue(manifest_path, message))
        return BackupRecord(
            path_value,
            payload_path,
            BackupAvailability.INVALID,
            diagnostic=message,
            destination_matches=destination_matches,
        )

    availability, diagnostic = _inspect_payload(payload_path, size=size, sha256=sha256)
    if availability is BackupAvailability.MISSING and destination_matches:
        availability = BackupAvailability.RESTORED
        diagnostic = "o payload não existe e seu conteúdo foi encontrado no destino original"

    return BackupRecord(
        recorded_path=path_value,
        payload_path=payload_path,
        availability=availability,
        size=size,
        sha256=sha256.lower(),
        original_mode=original_mode,
        original_mtime_ns=original_mtime_ns,
        destination_matches=destination_matches,
        diagnostic=diagnostic,
    )


def _payload_path_error(operation_directory: Path, payload_path: Path) -> str | None:
    """Reject payload paths whose existing parents traverse outside via symlinks."""

    try:
        resolved_operation = operation_directory.resolve(strict=True)
        resolved_parent = payload_path.parent.resolve(strict=False)
        resolved_parent.relative_to(resolved_operation)
    except FileNotFoundError:
        return "o diretório da operação não existe"
    except (OSError, RuntimeError) as exc:
        return str(exc)
    except ValueError:
        return "um componente do caminho aponta para fora da operação"
    return None


def _inspect_payload(
    path: Path,
    *,
    size: int,
    sha256: str,
) -> tuple[BackupAvailability, str | None]:
    try:
        payload_stat = path.lstat()
    except FileNotFoundError:
        return BackupAvailability.MISSING, None
    except PermissionError as exc:
        return BackupAvailability.INACCESSIBLE, str(exc)
    except OSError as exc:
        return BackupAvailability.INACCESSIBLE, str(exc)

    if not stat.S_ISREG(payload_stat.st_mode):
        return BackupAvailability.INVALID, "o payload não é um arquivo regular"
    if payload_stat.st_size != size:
        return BackupAvailability.CORRUPT, "o tamanho atual difere do registro"
    try:
        current_hash = _hash_file(path)
    except OSError as exc:
        return BackupAvailability.INACCESSIBLE, str(exc)
    if current_hash.lower() != sha256.lower():
        return BackupAvailability.CORRUPT, "o conteúdo atual difere do hash registrado"
    return BackupAvailability.AVAILABLE, None


def _regular_file_matches(path: Path, size: Any, sha256: Any) -> bool:
    if type(size) is not int or not isinstance(sha256, str):
        return False
    try:
        current_stat = path.lstat()
        if not stat.S_ISREG(current_stat.st_mode) or current_stat.st_size != size:
            return False
        return _hash_file(path).lower() == sha256.lower()
    except OSError:
        return False


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as input_file:
        while chunk := input_file.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_mode(value: Any) -> int | None:
    if not isinstance(value, str):
        return None
    try:
        mode = int(value, 8)
    except ValueError:
        return None
    return mode if 0 <= mode <= 0o7777 else None


def _parse_datetime(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)

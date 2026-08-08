"""Pure planning for conservative, read-only manual uninstall guidance."""

from __future__ import annotations

import shlex
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from dotfiles.history import (
    BackupAvailability,
    BackupRecord,
    HistoryItem,
    OperationHistory,
)
from dotfiles.inspection import DotfileInspection
from dotfiles.state import DotfileState


class GuideDisposition(str, Enum):
    """High-level outcome for one uninstall guide item."""

    RESTORE_BACKUP = "remover link e restaurar backup"
    REMOVE_LINK = "remover somente o link"
    ALREADY_RESTORED = "backup já restaurado; nenhuma ação"
    REVIEW_REQUIRED = "estado alterado; revisão manual necessária"


@dataclass(frozen=True, slots=True)
class UninstallGuideItem:
    """Commands and warnings for one item; constructing it changes no state."""

    inspection: DotfileInspection
    disposition: GuideDisposition
    history_item: HistoryItem | None
    commands: tuple[str, ...]
    warnings: tuple[str, ...]

    @property
    def name(self) -> str:
        return self.inspection.spec.name


@dataclass(frozen=True, slots=True)
class UninstallGuide:
    """A deterministic manual guide derived from current inspection and history."""

    items: tuple[UninstallGuideItem, ...]


def build_uninstall_guide(
    inspections: tuple[DotfileInspection, ...],
    history: OperationHistory,
) -> UninstallGuide:
    """Build shell instructions without executing or persisting anything."""

    return UninstallGuide(
        tuple(_plan_item(inspection, history) for inspection in inspections)
    )


def _plan_item(
    inspection: DotfileInspection,
    history: OperationHistory,
) -> UninstallGuideItem:
    successful = history.latest_applicable(
        name=inspection.spec.name,
        destination=inspection.destination,
    )
    incomplete = history.latest_incomplete_backup(
        name=inspection.spec.name,
        destination=inspection.destination,
    )
    history_item = successful
    interrupted_record = False
    if incomplete is not None and (
        successful is None or incomplete.sort_key > successful.sort_key
    ):
        history_item = incomplete
        interrupted_record = True

    warnings: list[str] = []
    if history_item is None:
        warnings.append(
            "nenhuma instalação aplicável foi encontrada no histórico; "
            "não há restauração automática a sugerir"
        )
    else:
        if interrupted_record:
            warnings.append(
                f"a operação {history_item.operation_id} foi interrompida após criar "
                "o backup; confirme o contexto antes de usar o payload"
            )
        elif history_item.operation_status != "completed":
            warnings.append(
                f"a operação {history_item.operation_id} terminou como "
                f"{history_item.operation_status}, mas este item foi registrado como instalado"
            )

    backup = history_item.backup if history_item is not None else None
    if _appears_manually_restored(inspection, backup):
        warnings.append(
            "o destino original já contém o conteúdo registrado no backup; "
            "ele parece ter sido restaurado manualmente"
        )
        return UninstallGuideItem(
            inspection=inspection,
            disposition=GuideDisposition.ALREADY_RESTORED,
            history_item=history_item,
            commands=(),
            warnings=tuple(warnings),
        )

    if inspection.state is not DotfileState.CONFIGURED:
        detail = inspection.state.value
        if inspection.diagnostic:
            detail = f"{detail}: {inspection.diagnostic}"
        warnings.append(
            f"o destino deixou de ser o link gerenciado (estado atual: {detail}); "
            "nenhum comando foi gerado para evitar sobrescrever mudanças locais"
        )
        return UninstallGuideItem(
            inspection=inspection,
            disposition=GuideDisposition.REVIEW_REQUIRED,
            history_item=history_item,
            commands=(),
            warnings=tuple(warnings),
        )

    unlink_command = _shell_command("unlink", "--", inspection.destination)
    if backup is None:
        if history_item is not None:
            warnings.append(
                f"a operação {history_item.operation_id} não possui payload de backup; "
                "somente a remoção do link é indicada"
            )
        return UninstallGuideItem(
            inspection=inspection,
            disposition=GuideDisposition.REMOVE_LINK,
            history_item=history_item,
            commands=(unlink_command,),
            warnings=tuple(warnings),
        )

    if (
        backup.availability is not BackupAvailability.AVAILABLE
        or backup.payload_path is None
        or backup.original_mode is None
    ):
        warnings.append(_unavailable_backup_warning(backup))
        return UninstallGuideItem(
            inspection=inspection,
            disposition=GuideDisposition.REMOVE_LINK,
            history_item=history_item,
            commands=(unlink_command,),
            warnings=tuple(warnings),
        )

    commands = (
        unlink_command,
        _shell_command("mkdir", "-p", "--", inspection.destination.parent),
        _shell_command("mv", "--", backup.payload_path, inspection.destination),
        _shell_command(
            "chmod",
            "--",
            format(backup.original_mode, "04o"),
            inspection.destination,
        ),
    )
    return UninstallGuideItem(
        inspection=inspection,
        disposition=GuideDisposition.RESTORE_BACKUP,
        history_item=history_item,
        commands=commands,
        warnings=tuple(warnings),
    )


def _appears_manually_restored(
    inspection: DotfileInspection,
    backup: BackupRecord | None,
) -> bool:
    return (
        backup is not None
        and backup.destination_matches
        and inspection.state is DotfileState.LOCAL_FILE
    )


def _unavailable_backup_warning(backup: BackupRecord) -> str:
    message = f"o backup registrado está {backup.availability.value}"
    if backup.diagnostic:
        message = f"{message}: {backup.diagnostic}"
    return f"{message}; somente a remoção do link é indicada"


def _shell_command(program: str, *arguments: str | Path) -> str:
    return " ".join((program, *(shlex.quote(str(argument)) for argument in arguments)))

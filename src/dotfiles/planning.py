"""Pure installation planning derived from read-only inspections."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from dotfiles.inspection import DotfileInspection
from dotfiles.state import DotfileState


class InstallAction(str, Enum):
    """Actions an installation plan can assign to an item."""

    NONE = "nenhuma alteração"
    CREATE_LINK = "criar link"
    REPAIR_LINK = "reparar link quebrado"
    BACKUP_AND_LINK = "guardar backup e criar link"
    REPLACE_LINK = "substituir link existente"
    BLOCKED = "bloqueado"

    @property
    def changes_destination(self) -> bool:
        return self in {
            InstallAction.CREATE_LINK,
            InstallAction.REPAIR_LINK,
            InstallAction.BACKUP_AND_LINK,
            InstallAction.REPLACE_LINK,
        }


@dataclass(frozen=True, slots=True)
class InstallationPlanItem:
    """One immutable action chosen from an observed destination state."""

    inspection: DotfileInspection
    action: InstallAction
    requires_explicit_confirmation: bool = False

    @property
    def name(self) -> str:
        return self.inspection.spec.name

    @property
    def previous_link_target(self) -> str | None:
        return self.inspection.link_target


@dataclass(frozen=True, slots=True)
class InstallationPlan:
    """A complete plan that can be displayed, filtered, or executed."""

    items: tuple[InstallationPlanItem, ...]

    def select(self, names: list[str] | tuple[str, ...]) -> InstallationPlan:
        """Return items in requested order, rejecting unknown names."""

        by_name = {item.name: item for item in self.items}
        selected: list[InstallationPlanItem] = []
        seen: set[str] = set()
        unknown: list[str] = []
        for name in names:
            if name in seen:
                continue
            seen.add(name)
            item = by_name.get(name)
            if item is None:
                unknown.append(name)
            else:
                selected.append(item)

        if unknown:
            available = ", ".join(by_name)
            requested = ", ".join(repr(name) for name in unknown)
            raise ValueError(
                f"item(ns) desconhecido(s): {requested}; disponíveis: {available}"
            )
        return InstallationPlan(tuple(selected))


def build_installation_plan(
    inspections: tuple[DotfileInspection, ...],
) -> InstallationPlan:
    """Map filesystem states to actions without changing the filesystem."""

    action_by_state = {
        DotfileState.CONFIGURED: InstallAction.NONE,
        DotfileState.MISSING: InstallAction.CREATE_LINK,
        DotfileState.BROKEN_LINK: InstallAction.REPAIR_LINK,
        DotfileState.LOCAL_FILE: InstallAction.BACKUP_AND_LINK,
        DotfileState.OTHER_LINK: InstallAction.REPLACE_LINK,
        DotfileState.BLOCKED: InstallAction.BLOCKED,
    }
    return InstallationPlan(
        tuple(
            InstallationPlanItem(
                inspection=inspection,
                action=action_by_state[inspection.state],
                requires_explicit_confirmation=(
                    inspection.state is DotfileState.OTHER_LINK
                ),
            )
            for inspection in inspections
        )
    )

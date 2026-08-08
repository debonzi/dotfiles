from __future__ import annotations

from pathlib import Path

import pytest

from dotfiles.inspection import DotfileInspection
from dotfiles.manifest import DestinationRoot, DotfileSpec
from dotfiles.planning import InstallAction, build_installation_plan
from dotfiles.state import DotfileState


def _inspection(state: DotfileState) -> DotfileInspection:
    spec = DotfileSpec(
        name=state.name.lower(),
        source=Path("source.toml"),
        root=DestinationRoot.HOME,
        destination=Path(f"{state.name.lower()}.toml"),
    )
    return DotfileInspection(
        spec=spec,
        source=Path("/repository/source.toml"),
        destination=Path("/home/test") / spec.destination,
        state=state,
        link_target="../old.toml" if state in {DotfileState.BROKEN_LINK, DotfileState.OTHER_LINK} else None,
    )


def test_maps_every_inspection_state_to_a_safe_action() -> None:
    inspections = tuple(_inspection(state) for state in DotfileState)

    plan = build_installation_plan(inspections)

    assert [item.action for item in plan.items] == [
        InstallAction.NONE,
        InstallAction.CREATE_LINK,
        InstallAction.REPAIR_LINK,
        InstallAction.BACKUP_AND_LINK,
        InstallAction.REPLACE_LINK,
        InstallAction.BLOCKED,
    ]
    other_link = next(item for item in plan.items if item.action is InstallAction.REPLACE_LINK)
    assert other_link.requires_explicit_confirmation
    assert other_link.previous_link_target == "../old.toml"
    assert not next(
        item for item in plan.items if item.action is InstallAction.CREATE_LINK
    ).requires_explicit_confirmation


def test_select_preserves_requested_order_deduplicates_and_rejects_unknown_names() -> None:
    plan = build_installation_plan(
        (_inspection(DotfileState.MISSING), _inspection(DotfileState.LOCAL_FILE))
    )

    selected = plan.select(["local_file", "missing", "local_file"])

    assert [item.name for item in selected.items] == ["local_file", "missing"]
    with pytest.raises(ValueError, match="desconhecido"):
        plan.select(["unknown"])

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

import dotfiles.installation as installation
from dotfiles.inspection import inspect_dotfile
from dotfiles.installation import ExecutionStatus, execute_installation
from dotfiles.manifest import DestinationRoot, DotfileSpec
from dotfiles.planning import InstallAction, InstallationPlan, build_installation_plan


def _spec(name: str, destination: str = "destination.toml") -> DotfileSpec:
    return DotfileSpec(
        name=name,
        source=Path(f"sources/{name}.toml"),
        root=DestinationRoot.HOME,
        destination=Path(destination),
    )


def _plan_for(spec: DotfileSpec, source: Path, destination: Path) -> InstallationPlan:
    return build_installation_plan(
        (inspect_dotfile(spec, source=source, destination=destination),)
    )


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_installs_missing_destination_with_absolute_link_and_is_idempotent(
    tmp_path: Path,
) -> None:
    source = tmp_path / "repository with spaces" / "sources" / "item.toml"
    destination = tmp_path / "home with spaces" / "nested directory" / "item.toml"
    state_root = tmp_path / "state with spaces"
    source.parent.mkdir(parents=True)
    source.write_text("managed = true\n")
    spec = _spec("item", "nested directory/item.toml")

    first = execute_installation(
        _plan_for(spec, source, destination),
        state_root=state_root,
    )

    assert first.ok
    assert first.items[0].status is ExecutionStatus.INSTALLED
    assert destination.is_symlink()
    assert os.readlink(destination) == str(source.absolute())
    assert first.operation_manifest is not None
    operation_count = len(list((state_root / "dotfiles/operations").iterdir()))

    second = execute_installation(
        _plan_for(spec, source, destination),
        state_root=state_root,
    )

    assert second.ok
    assert second.items[0].status is ExecutionStatus.UNCHANGED
    assert second.operation_manifest is None
    assert len(list((state_root / "dotfiles/operations").iterdir())) == operation_count


def test_local_file_is_backed_up_and_operation_record_is_private(tmp_path: Path) -> None:
    source = tmp_path / "repository" / "sources" / "item.toml"
    destination = tmp_path / "home" / "item.toml"
    state_root = tmp_path / "state"
    source.parent.mkdir(parents=True)
    destination.parent.mkdir()
    source.write_text("managed\n")
    destination.write_text("local settings\n")
    destination.chmod(0o640)
    spec = _spec("item", "item.toml")
    plan = _plan_for(spec, source, destination)

    assert plan.items[0].action is InstallAction.BACKUP_AND_LINK
    result = execute_installation(plan, state_root=state_root)

    item = result.items[0]
    assert item.status is ExecutionStatus.INSTALLED
    assert item.backup_path is not None
    assert item.backup_path.read_text() == "local settings\n"
    assert _mode(item.backup_path) == 0o600
    assert destination.is_symlink()
    assert result.operation_directory is not None
    assert result.operation_manifest is not None
    assert _mode(state_root / "dotfiles") == 0o700
    assert _mode(state_root / "dotfiles/operations") == 0o700
    assert _mode(result.operation_directory) == 0o700
    assert _mode(result.operation_directory / "backups") == 0o700
    assert _mode(result.operation_manifest) == 0o600

    record = json.loads(result.operation_manifest.read_text())
    recorded_item = record["items"][0]
    assert record["status"] == "completed"
    assert recorded_item["planned_state"] == "arquivo local"
    assert recorded_item["status"] == "installed"
    assert recorded_item["backup"]["path"] == "backups/0001.backup"
    assert len(recorded_item["backup"]["sha256"]) == 64
    assert recorded_item["backup"]["original_mode"] == "0o640"


def test_repairs_broken_link_and_records_old_target_without_backup(tmp_path: Path) -> None:
    source = tmp_path / "repository" / "source.toml"
    destination = tmp_path / "home" / "item.toml"
    state_root = tmp_path / "state"
    source.parent.mkdir()
    destination.parent.mkdir()
    source.write_text("managed")
    destination.symlink_to("missing old target.toml")
    plan = _plan_for(_spec("item", "item.toml"), source, destination)

    assert plan.items[0].action is InstallAction.REPAIR_LINK
    result = execute_installation(plan, state_root=state_root)

    assert result.ok
    assert destination.resolve() == source.resolve()
    assert result.operation_manifest is not None
    item_record = json.loads(result.operation_manifest.read_text())["items"][0]
    assert item_record["previous_link_target"] == "missing old target.toml"
    assert item_record["backup"] is None
    assert item_record["status"] == "installed"


def test_other_link_requires_confirmation_and_preserves_previous_target_in_record(
    tmp_path: Path,
) -> None:
    source = tmp_path / "repository" / "source.toml"
    old_source = tmp_path / "old settings.toml"
    destination = tmp_path / "home" / "item.toml"
    state_root = tmp_path / "state"
    source.parent.mkdir()
    destination.parent.mkdir()
    source.write_text("managed")
    old_source.write_text("old")
    destination.symlink_to(old_source)
    plan = _plan_for(_spec("item", "item.toml"), source, destination)

    denied = execute_installation(plan, state_root=state_root)

    assert denied.items[0].status is ExecutionStatus.CONFIRMATION_REQUIRED
    assert denied.operation_manifest is None
    assert os.readlink(destination) == str(old_source)
    assert not state_root.exists()

    confirmed = execute_installation(
        plan,
        state_root=state_root,
        confirmed_replacements={"item"},
    )

    assert confirmed.ok
    assert destination.resolve() == source.resolve()
    assert confirmed.operation_manifest is not None
    item_record = json.loads(confirmed.operation_manifest.read_text())["items"][0]
    assert item_record["previous_link_target"] == str(old_source)
    assert item_record["backup"] is None


def test_blocked_directory_is_never_modified(tmp_path: Path) -> None:
    source = tmp_path / "source.toml"
    destination = tmp_path / "destination"
    source.write_text("managed")
    destination.mkdir()
    plan = _plan_for(_spec("item", "destination"), source, destination)

    result = execute_installation(plan, state_root=tmp_path / "state")

    assert plan.items[0].action is InstallAction.BLOCKED
    assert result.items[0].status is ExecutionStatus.BLOCKED
    assert destination.is_dir()
    assert result.operation_manifest is None


def test_changed_destination_is_aborted_and_recorded(tmp_path: Path) -> None:
    source = tmp_path / "source.toml"
    destination = tmp_path / "destination.toml"
    source.write_text("managed")
    spec = _spec("item")
    plan = _plan_for(spec, source, destination)
    destination.write_text("created after planning")

    result = execute_installation(plan, state_root=tmp_path / "state")

    assert result.items[0].status is ExecutionStatus.STATE_CHANGED
    assert destination.read_text() == "created after planning"
    assert not destination.is_symlink()
    assert result.operation_manifest is not None
    item_record = json.loads(result.operation_manifest.read_text())["items"][0]
    assert item_record["status"] == "state_changed"
    assert "mudou desde" in item_record["error"]


def test_failed_link_creation_restores_local_file_and_keeps_backup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "source.toml"
    destination = tmp_path / "destination.toml"
    source.write_text("managed")
    destination.write_text("local")
    plan = _plan_for(_spec("item"), source, destination)

    def replace_then_fail(item: object) -> None:
        destination.unlink()
        destination.symlink_to(source.absolute())
        raise OSError("simulated failure after replacement")

    monkeypatch.setattr(installation, "_install_absolute_link", replace_then_fail)

    result = execute_installation(plan, state_root=tmp_path / "state")

    item = result.items[0]
    assert item.status is ExecutionStatus.FAILED
    assert item.rollback == "restored"
    assert destination.is_file()
    assert not destination.is_symlink()
    assert destination.read_text() == "local"
    assert item.backup_path is not None
    assert item.backup_path.exists()
    assert item.backup_path.read_text() == "local"

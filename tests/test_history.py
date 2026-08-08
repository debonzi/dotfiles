from __future__ import annotations

import hashlib
import json
from pathlib import Path

from dotfiles.history import BackupAvailability, read_operation_history


def _write_operation(
    state_root: Path,
    operation_id: str,
    *,
    created_at: str,
    items: list[dict[str, object]],
    status: str = "completed",
) -> Path:
    directory = state_root / "dotfiles" / "operations" / operation_id
    directory.mkdir(parents=True)
    manifest = directory / "operation.json"
    manifest.write_text(
        json.dumps(
            {
                "version": 1,
                "id": operation_id,
                "status": status,
                "created_at": created_at,
                "finished_at": created_at,
                "items": items,
            }
        ),
        encoding="utf-8",
    )
    return directory


def _backup(payload: bytes, path: str = "backups/0001.backup") -> dict[str, object]:
    return {
        "path": path,
        "size": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "original_mode": "0o640",
        "original_mtime_ns": 1,
    }


def _item(
    destination: Path,
    *,
    backup: dict[str, object] | None,
    status: str = "installed",
) -> dict[str, object]:
    return {
        "name": "item",
        "source": "/repository/source.toml",
        "destination": str(destination),
        "planned_state": "arquivo local",
        "action": "guardar backup e criar link",
        "status": status,
        "rollback": None,
        "backup": backup,
    }


def test_missing_history_is_empty_and_does_not_create_state(tmp_path: Path) -> None:
    state_root = tmp_path / "state"

    history = read_operation_history(state_root)

    assert history.items == ()
    assert history.issues == ()
    assert history.backups == ()
    assert not state_root.exists()


def test_reads_multiple_operations_and_classifies_payload_state(tmp_path: Path) -> None:
    state_root = tmp_path / "state"
    destination = tmp_path / "home" / "item.toml"
    destination.parent.mkdir()
    available_payload = b"available\n"
    restored_payload = b"restored\n"

    available = _write_operation(
        state_root,
        "old-operation",
        created_at="2026-01-01T00:00:00Z",
        items=[_item(destination, backup=_backup(available_payload))],
    )
    available_path = available / "backups" / "0001.backup"
    available_path.parent.mkdir()
    available_path.write_bytes(available_payload)

    _write_operation(
        state_root,
        "middle-operation",
        created_at="2026-01-02T00:00:00Z",
        items=[_item(destination, backup=_backup(b"missing\n"))],
    )
    restored = _write_operation(
        state_root,
        "new-operation",
        created_at="2026-01-03T00:00:00Z",
        items=[_item(destination, backup=_backup(restored_payload))],
        status="partial_failure",
    )
    # A manual `mv` consumed the payload and put its exact contents back.
    assert not (restored / "backups" / "0001.backup").exists()
    destination.write_bytes(restored_payload)

    history = read_operation_history(state_root)

    assert history.issues == ()
    assert [item.operation_id for item in history.backups] == [
        "new-operation",
        "middle-operation",
        "old-operation",
    ]
    availability = {
        item.operation_id: item.backup.availability
        for item in history.backups
        if item.backup is not None
    }
    assert availability == {
        "new-operation": BackupAvailability.RESTORED,
        "middle-operation": BackupAvailability.MISSING,
        "old-operation": BackupAvailability.AVAILABLE,
    }
    latest = history.latest_applicable(name="item", destination=destination)
    assert latest is not None
    assert latest.operation_id == "new-operation"
    assert latest.operation_status == "partial_failure"


def test_newer_success_without_backup_does_not_reuse_an_old_payload(
    tmp_path: Path,
) -> None:
    state_root = tmp_path / "state"
    destination = tmp_path / "home" / "item.toml"
    old = _write_operation(
        state_root,
        "old",
        created_at="2026-01-01T00:00:00Z",
        items=[_item(destination, backup=_backup(b"old"))],
    )
    (old / "backups").mkdir()
    (old / "backups" / "0001.backup").write_bytes(b"old")
    _write_operation(
        state_root,
        "new",
        created_at="2026-01-02T00:00:00Z",
        items=[_item(destination, backup=None)],
    )

    history = read_operation_history(state_root)
    latest = history.latest_applicable(name="item", destination=destination)

    assert latest is not None
    assert latest.operation_id == "new"
    assert latest.backup is None


def test_invalid_manifests_and_items_do_not_hide_other_valid_entries(
    tmp_path: Path,
) -> None:
    state_root = tmp_path / "state"
    operations = state_root / "dotfiles" / "operations"
    broken = operations / "broken"
    broken.mkdir(parents=True)
    (broken / "operation.json").write_text("{not json", encoding="utf-8")

    destination = tmp_path / "home" / "item.toml"
    valid = _item(destination, backup=_backup(b"valid"))
    valid_operation = _write_operation(
        state_root,
        "mixed",
        created_at="2026-01-01T00:00:00Z",
        items=[{"name": "invalid"}, valid],
    )
    (valid_operation / "backups").mkdir()
    (valid_operation / "backups" / "0001.backup").write_bytes(b"valid")

    history = read_operation_history(state_root)

    assert len(history.items) == 1
    assert history.items[0].name == "item"
    assert history.items[0].backup is not None
    assert history.items[0].backup.availability is BackupAvailability.AVAILABLE
    assert len(history.issues) == 2
    assert any("manifesto de operação inválido" in issue.message for issue in history.issues)
    assert any("destino inválido" in issue.message for issue in history.issues)


def test_unsafe_backup_path_is_reported_without_becoming_a_restore_path(
    tmp_path: Path,
) -> None:
    state_root = tmp_path / "state"
    destination = tmp_path / "home" / "item.toml"
    unsafe = _backup(b"payload", "../outside")
    _write_operation(
        state_root,
        "unsafe",
        created_at="2026-01-01T00:00:00Z",
        items=[_item(destination, backup=unsafe)],
    )

    history = read_operation_history(state_root)

    backup = history.items[0].backup
    assert backup is not None
    assert backup.payload_path is None
    assert backup.availability is BackupAvailability.INVALID
    assert any("escapa" in issue.message for issue in history.issues)


def test_backup_path_cannot_escape_through_a_symlinked_parent(tmp_path: Path) -> None:
    state_root = tmp_path / "state"
    destination = tmp_path / "home" / "item.toml"
    operation = _write_operation(
        state_root,
        "unsafe-symlink",
        created_at="2026-01-01T00:00:00Z",
        items=[_item(destination, backup=_backup(b"outside"))],
    )
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "0001.backup").write_bytes(b"outside")
    (operation / "backups").symlink_to(outside, target_is_directory=True)

    history = read_operation_history(state_root)

    backup = history.items[0].backup
    assert backup is not None
    assert backup.payload_path is None
    assert backup.availability is BackupAvailability.INVALID
    assert any("inseguro" in issue.message for issue in history.issues)

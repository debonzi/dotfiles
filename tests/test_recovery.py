from __future__ import annotations

import hashlib
import json
import shlex
from pathlib import Path

from dotfiles.history import read_operation_history
from dotfiles.inspection import inspect_dotfile
from dotfiles.manifest import DestinationRoot, DotfileSpec
from dotfiles.recovery import GuideDisposition, build_uninstall_guide


def _spec() -> DotfileSpec:
    return DotfileSpec(
        name="item",
        source=Path("source files/item.toml"),
        root=DestinationRoot.HOME,
        destination=Path("config/item.toml"),
    )


def _operation(
    state_root: Path,
    destination: Path,
    *,
    operation_id: str = "operation",
    created_at: str = "2026-01-01T00:00:00Z",
    item_status: str = "installed",
    payload: bytes | None,
    create_payload: bool = True,
) -> Path | None:
    directory = state_root / "dotfiles" / "operations" / operation_id
    directory.mkdir(parents=True)
    backup = None
    payload_path = None
    if payload is not None:
        payload_path = directory / "backups" / "0001.backup"
        backup = {
            "path": "backups/0001.backup",
            "size": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "original_mode": "0o640",
            "original_mtime_ns": 1,
        }
        if create_payload:
            payload_path.parent.mkdir()
            payload_path.write_bytes(payload)
    document = {
        "version": 1,
        "id": operation_id,
        "status": "completed" if item_status == "installed" else "running",
        "created_at": created_at,
        "finished_at": created_at if item_status == "installed" else None,
        "items": [
            {
                "name": "item",
                "source": "/repository/source.toml",
                "destination": str(destination),
                "action": "guardar backup e criar link",
                "status": item_status,
                "rollback": None,
                "backup": backup,
            }
        ],
    }
    (directory / "operation.json").write_text(json.dumps(document), encoding="utf-8")
    return payload_path


def _inspection(source: Path, destination: Path):
    return inspect_dotfile(_spec(), source=source, destination=destination)


def test_guide_with_backup_uses_safe_quoted_commands(tmp_path: Path) -> None:
    root = tmp_path / "paths with spaces and 'quotes'"
    source = root / "repository" / "source.toml"
    destination = root / "home" / "config" / "item [one].toml"
    state_root = root / "state"
    source.parent.mkdir(parents=True)
    destination.parent.mkdir(parents=True)
    source.write_text("managed")
    destination.symlink_to(source)
    payload = _operation(state_root, destination, payload=b"local")
    assert payload is not None

    guide = build_uninstall_guide(
        (_inspection(source, destination),),
        read_operation_history(state_root),
    )

    item = guide.items[0]
    assert item.disposition is GuideDisposition.RESTORE_BACKUP
    assert item.warnings == ()
    assert item.commands == (
        f"unlink -- {shlex.quote(str(destination))}",
        f"mkdir -p -- {shlex.quote(str(destination.parent))}",
        f"mv -- {shlex.quote(str(payload))} {shlex.quote(str(destination))}",
        f"chmod -- 0640 {shlex.quote(str(destination))}",
    )
    assert destination.is_symlink()
    assert payload.read_bytes() == b"local"


def test_guide_without_backup_only_suggests_unlink(tmp_path: Path) -> None:
    source = tmp_path / "repository" / "source.toml"
    destination = tmp_path / "home" / "item.toml"
    source.parent.mkdir()
    destination.parent.mkdir()
    source.write_text("managed")
    destination.symlink_to(source)
    _operation(tmp_path / "state", destination, payload=None)

    item = build_uninstall_guide(
        (_inspection(source, destination),),
        read_operation_history(tmp_path / "state"),
    ).items[0]

    assert item.disposition is GuideDisposition.REMOVE_LINK
    assert item.commands == (f"unlink -- {shlex.quote(str(destination))}",)
    assert any("não possui payload" in warning for warning in item.warnings)


def test_changed_destination_produces_warning_and_no_commands(tmp_path: Path) -> None:
    source = tmp_path / "repository" / "source.toml"
    destination = tmp_path / "home" / "item.toml"
    source.parent.mkdir()
    destination.parent.mkdir()
    source.write_text("managed")
    destination.write_text("changed after installation")
    _operation(tmp_path / "state", destination, payload=b"old local")

    item = build_uninstall_guide(
        (_inspection(source, destination),),
        read_operation_history(tmp_path / "state"),
    ).items[0]

    assert item.disposition is GuideDisposition.REVIEW_REQUIRED
    assert item.commands == ()
    assert any("deixou de ser o link gerenciado" in warning for warning in item.warnings)
    assert destination.read_text() == "changed after installation"


def test_backup_already_moved_to_destination_needs_no_action(tmp_path: Path) -> None:
    source = tmp_path / "repository" / "source.toml"
    destination = tmp_path / "home" / "item.toml"
    source.parent.mkdir()
    destination.parent.mkdir()
    source.write_text("managed")
    restored = b"restored local settings"
    destination.write_bytes(restored)
    payload = _operation(
        tmp_path / "state",
        destination,
        payload=restored,
        create_payload=False,
    )
    assert payload is not None and not payload.exists()

    item = build_uninstall_guide(
        (_inspection(source, destination),),
        read_operation_history(tmp_path / "state"),
    ).items[0]

    assert item.disposition is GuideDisposition.ALREADY_RESTORED
    assert item.commands == ()
    assert any("restaurado manualmente" in warning for warning in item.warnings)


def test_latest_applicable_operation_controls_the_restore_payload(tmp_path: Path) -> None:
    source = tmp_path / "repository" / "source.toml"
    destination = tmp_path / "home" / "item.toml"
    state_root = tmp_path / "state"
    source.parent.mkdir()
    destination.parent.mkdir()
    source.write_text("managed")
    destination.symlink_to(source)
    old_payload = _operation(
        state_root,
        destination,
        operation_id="old",
        created_at="2026-01-01T00:00:00Z",
        payload=b"old",
    )
    new_payload = _operation(
        state_root,
        destination,
        operation_id="new",
        created_at="2026-01-02T00:00:00Z",
        payload=b"new",
    )

    item = build_uninstall_guide(
        (_inspection(source, destination),),
        read_operation_history(state_root),
    ).items[0]

    assert item.history_item is not None
    assert item.history_item.operation_id == "new"
    assert old_payload is not None and str(old_payload) not in "\n".join(item.commands)
    assert new_payload is not None and str(new_payload) in "\n".join(item.commands)


def test_interrupted_backup_is_used_only_with_an_explicit_warning(tmp_path: Path) -> None:
    source = tmp_path / "repository" / "source.toml"
    destination = tmp_path / "home" / "item.toml"
    source.parent.mkdir()
    destination.parent.mkdir()
    source.write_text("managed")
    destination.symlink_to(source)
    _operation(
        tmp_path / "state",
        destination,
        item_status="backup_created",
        payload=b"local",
    )

    item = build_uninstall_guide(
        (_inspection(source, destination),),
        read_operation_history(tmp_path / "state"),
    ).items[0]

    assert item.disposition is GuideDisposition.RESTORE_BACKUP
    assert any("interrompida" in warning for warning in item.warnings)

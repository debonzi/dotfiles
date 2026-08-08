from __future__ import annotations

import os
import stat
from pathlib import Path

from typer.testing import CliRunner

from dotfiles.cli import app

runner = CliRunner()


def _repository(tmp_path: Path) -> tuple[Path, Path, Path, dict[str, str]]:
    repository = tmp_path / "repository with spaces"
    source = repository / "source files" / "item.toml"
    home = tmp_path / "home with spaces"
    state = tmp_path / "state with spaces"
    source.parent.mkdir(parents=True)
    source.write_text("managed = true\n")
    destination = home / "config with spaces" / "item.toml"
    destination.parent.mkdir(parents=True)
    destination.write_text("local = true\n")
    manifest = repository / "dotfiles.toml"
    manifest.write_text(
        """version = 1

[[dotfile]]
name = "item"
source = "source files/item.toml"
root = "home"
destination = "config with spaces/item.toml"
""",
        encoding="utf-8",
    )
    environment = {
        "HOME": str(home),
        "XDG_STATE_HOME": str(state),
    }
    return manifest, source, destination, environment


def _snapshot(root: Path) -> dict[str, tuple[int, str | bytes | None]]:
    if not root.exists():
        return {}
    snapshot: dict[str, tuple[int, str | bytes | None]] = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            payload: str | bytes | None = os.readlink(path)
        elif stat.S_ISREG(mode):
            payload = path.read_bytes()
        else:
            payload = None
        snapshot[relative] = (mode, payload)
    return snapshot


def test_complete_install_backup_and_guide_flow_is_read_only_after_install(
    tmp_path: Path,
) -> None:
    manifest, source, destination, environment = _repository(tmp_path)

    installed = runner.invoke(
        app,
        ["install", "item", "--yes", "--manifest", str(manifest)],
        env=environment,
    )
    assert installed.exit_code == 0, installed.output
    assert destination.is_symlink()
    assert destination.resolve() == source.resolve()

    roots = [manifest.parent, Path(environment["HOME"]), Path(environment["XDG_STATE_HOME"])]
    before = [_snapshot(root) for root in roots]

    backups = runner.invoke(app, ["backups"], env=environment)
    guide = runner.invoke(
        app,
        ["uninstall-guide", "item", "--manifest", str(manifest)],
        env=environment,
    )

    assert backups.exit_code == 0, backups.output
    assert "Operação" in backups.output
    assert "item" in backups.output
    assert "Destino original" in backups.output
    assert "disponível" in backups.output
    assert "0001.backup" in backups.output

    assert guide.exit_code == 0, guide.output
    assert "não foram executados" in guide.output
    assert "unlink --" in guide.output
    assert "mkdir -p --" in guide.output
    assert "mv --" in guide.output
    assert "chmod -- 0" in guide.output
    assert str(destination) in guide.output
    assert [_snapshot(root) for root in roots] == before


def test_backups_without_operations_is_successful_and_does_not_create_state(
    tmp_path: Path,
) -> None:
    environment = {
        "HOME": str(tmp_path / "home"),
        "XDG_STATE_HOME": str(tmp_path / "missing state"),
    }

    result = runner.invoke(app, ["backups"], env=environment)

    assert result.exit_code == 0, result.output
    assert "Nenhum payload de backup" in result.output
    assert not Path(environment["XDG_STATE_HOME"]).exists()


def test_invalid_operation_warns_but_preserves_valid_backup_output(
    tmp_path: Path,
) -> None:
    manifest, _, _, environment = _repository(tmp_path)
    installed = runner.invoke(
        app,
        ["install", "item", "--yes", "--manifest", str(manifest)],
        env=environment,
    )
    assert installed.exit_code == 0
    broken = Path(environment["XDG_STATE_HOME"]) / "dotfiles/operations/broken"
    broken.mkdir()
    (broken / "operation.json").write_text("not json", encoding="utf-8")

    result = runner.invoke(app, ["backups"], env=environment)

    assert result.exit_code == 0, result.output
    assert "Aviso de histórico" in result.output
    assert "inválido" in result.output
    assert "item" in result.output
    assert "disponível" in result.output


def test_uninstall_guide_warns_when_destination_changed_and_rejects_unknown_item(
    tmp_path: Path,
) -> None:
    manifest, _, destination, environment = _repository(tmp_path)
    installed = runner.invoke(
        app,
        ["install", "item", "--yes", "--manifest", str(manifest)],
        env=environment,
    )
    assert installed.exit_code == 0
    destination.unlink()
    destination.write_text("user changed this\n")

    changed = runner.invoke(
        app,
        ["uninstall-guide", "item", "--manifest", str(manifest)],
        env=environment,
    )
    unknown = runner.invoke(
        app,
        ["uninstall-guide", "unknown", "--manifest", str(manifest)],
        env=environment,
    )

    assert changed.exit_code == 0, changed.output
    assert "deixou de ser o link gerenciado" in changed.output
    assert "Nenhum comando sugerido" in changed.output
    assert "$ unlink" not in changed.output
    assert destination.read_text() == "user changed this\n"
    assert unknown.exit_code == 2
    assert "desconhecido" in unknown.output

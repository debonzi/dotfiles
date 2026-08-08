from __future__ import annotations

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
    destination = home / "config with spaces" / "item.toml"
    environment = {
        "HOME": str(home),
        "XDG_STATE_HOME": str(state),
    }
    return manifest, source, destination, environment


def test_dry_run_uses_full_plan_without_touching_destination_or_state(
    tmp_path: Path,
) -> None:
    manifest, source, destination, environment = _repository(tmp_path)

    result = runner.invoke(
        app,
        ["install", "--all", "--dry-run", "--manifest", str(manifest)],
        env=environment,
    )

    assert result.exit_code == 0, result.output
    assert "Plano completo" in result.output
    assert "criar link" in result.output
    assert "Dry-run" in result.output
    assert source.read_text() == "managed = true\n"
    assert not destination.exists()
    assert not Path(environment["XDG_STATE_HOME"]).exists()


def test_non_tty_requires_selection_and_confirmation(tmp_path: Path) -> None:
    manifest, _, destination, environment = _repository(tmp_path)

    no_selection = runner.invoke(
        app,
        ["install", "--yes", "--manifest", str(manifest)],
        env=environment,
    )
    no_confirmation = runner.invoke(
        app,
        ["install", "--all", "--manifest", str(manifest)],
        env=environment,
    )

    assert no_selection.exit_code == 2
    assert "não seleciona itens" in no_selection.output
    assert no_confirmation.exit_code == 2
    assert "sem TTY exige confirmação" in no_confirmation.output
    assert not destination.exists()


def test_explicit_non_interactive_install_succeeds_with_yes(tmp_path: Path) -> None:
    manifest, source, destination, environment = _repository(tmp_path)

    result = runner.invoke(
        app,
        ["install", "item", "--yes", "--manifest", str(manifest)],
        env=environment,
    )

    assert result.exit_code == 0, result.output
    assert destination.is_symlink()
    assert destination.resolve() == source.resolve()
    assert "Registro da operação" in result.output


def test_interactive_flow_can_inspect_select_and_confirm(
    tmp_path: Path,
    monkeypatch,
) -> None:
    manifest, source, destination, environment = _repository(tmp_path)
    monkeypatch.setattr("dotfiles.cli._is_interactive", lambda: True)

    result = runner.invoke(
        app,
        ["install", "--manifest", str(manifest)],
        env=environment,
        input="d\ne\ny\n",
    )

    assert result.exit_code == 0, result.output
    assert "fonte:" in result.output
    assert "Plano final" in result.output
    assert "Confirmar o plano completo" in result.output
    assert destination.resolve() == source.resolve()

"""Typer command-line interface for dotfile inspection."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table
from rich.text import Text

from dotfiles.inspection import DotfileInspection, inspect_manifest
from dotfiles.manifest import (
    DotfilesError,
    discover_manifest,
    load_manifest,
    resolve_destination_roots,
)
from dotfiles.state import DotfileState

app = typer.Typer(
    name="dotfiles",
    help="Inspeciona os dotfiles declarados neste repositório.",
    no_args_is_help=True,
)
console = Console()
error_console = Console(stderr=True)


@app.callback()
def cli() -> None:
    """Inspeciona os dotfiles declarados neste repositório."""


@app.command("list")
def list_dotfiles(
    installed: Annotated[
        bool,
        typer.Option(
            "--installed",
            help="Exibe somente links configurados para a fonte correta.",
        ),
    ] = False,
    manifest: Annotated[
        Path | None,
        typer.Option(
            "--manifest",
            envvar="DOTFILES_MANIFEST",
            help="Caminho para dotfiles.toml ou para o diretório do repositório.",
            exists=False,
            file_okay=True,
            dir_okay=True,
            resolve_path=False,
        ),
    ] = None,
) -> None:
    """Lista o estado atual sem alterar fontes ou destinos."""

    try:
        manifest_path = manifest if manifest is not None else discover_manifest()
        loaded_manifest = load_manifest(manifest_path)
        roots = resolve_destination_roots()
        inspections = inspect_manifest(loaded_manifest, roots)
    except DotfilesError as exc:
        message = Text("Erro: ", style="bold red")
        message.append(str(exc))
        error_console.print(message)
        raise typer.Exit(code=2) from exc

    if installed:
        inspections = tuple(
            inspection
            for inspection in inspections
            if inspection.state is DotfileState.CONFIGURED
        )

    console.print(_inspection_table(inspections))


def _inspection_table(inspections: tuple[DotfileInspection, ...]) -> Table:
    table = Table(show_header=True, header_style="bold")
    table.add_column("Nome", no_wrap=True)
    table.add_column("Fonte", overflow="fold")
    table.add_column("Destino", overflow="fold")
    table.add_column("Estado", overflow="fold")
    table.add_column("Ação esperada", overflow="fold")

    for inspection in inspections:
        state = inspection.state.value
        if inspection.diagnostic:
            state = f"{state}: {inspection.diagnostic}"
        table.add_row(
            inspection.spec.name,
            inspection.spec.source.as_posix(),
            str(inspection.destination),
            state,
            inspection.expected_action,
        )

    return table


def main() -> None:
    app()


if __name__ == "__main__":
    main()

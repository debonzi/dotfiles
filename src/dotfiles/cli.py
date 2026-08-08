"""Typer command-line interface for dotfile inspection and installation."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table
from rich.text import Text

from dotfiles.inspection import DotfileInspection, inspect_manifest
from dotfiles.installation import (
    InstallationItemResult,
    execute_installation,
)
from dotfiles.manifest import (
    DestinationRoots,
    DotfilesError,
    Manifest,
    discover_manifest,
    load_manifest,
    resolve_destination_roots,
)
from dotfiles.planning import (
    InstallationPlan,
    InstallationPlanItem,
    build_installation_plan,
)
from dotfiles.state import DotfileState

app = typer.Typer(
    name="dotfiles",
    help="Inspeciona e instala os dotfiles declarados neste repositório.",
    no_args_is_help=True,
)
console = Console()
error_console = Console(stderr=True)


@app.callback()
def cli() -> None:
    """Inspeciona e instala os dotfiles declarados neste repositório."""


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
        _, _, inspections = _load_inspections(manifest)
    except DotfilesError as exc:
        _fail(str(exc))

    if installed:
        inspections = tuple(
            inspection
            for inspection in inspections
            if inspection.state is DotfileState.CONFIGURED
        )

    console.print(_inspection_table(inspections))


@app.command("install")
def install_dotfiles(
    items: Annotated[
        list[str] | None,
        typer.Argument(
            help="Nomes dos itens a instalar. A seleção explícita é obrigatória sem TTY.",
        ),
    ] = None,
    all_items: Annotated[
        bool,
        typer.Option(
            "--all",
            help="Seleciona explicitamente todos os itens do manifesto.",
        ),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help="Mostra o plano sem alterar destinos ou criar registros.",
        ),
    ] = False,
    yes: Annotated[
        bool,
        typer.Option(
            "--yes",
            "-y",
            help="Confirma o plano já selecionado; nunca seleciona itens.",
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
    """Planeja, revisa e instala links com backups recuperáveis."""

    requested_items = list(items or [])
    explicit_selection = bool(requested_items) or all_items
    if requested_items and all_items:
        _fail("use nomes de itens ou --all, não ambos")
    if yes and not explicit_selection:
        _fail("--yes não seleciona itens; informe ITEM... ou --all")
    if not explicit_selection and not _is_interactive():
        _fail(
            "nenhum item foi selecionado e não há TTY; informe ITEM... ou --all"
        )

    try:
        loaded_manifest, roots, inspections = _load_inspections(manifest)
        complete_plan = build_installation_plan(inspections)
        if requested_items:
            selected_plan = complete_plan.select(requested_items)
        else:
            selected_plan = complete_plan
    except (DotfilesError, ValueError) as exc:
        _fail(str(exc))

    console.print("[bold]Plano completo[/bold]")
    console.print(_plan_table(selected_plan))

    confirmed_replacements: set[str] = set()
    if dry_run:
        if not explicit_selection:
            selected_plan, _ = _interactive_decisions(
                selected_plan,
                confirm_replacements=False,
            )
        console.print("[bold]Plano selecionado (dry-run)[/bold]")
        console.print(_plan_table(selected_plan))
        console.print(
            "[yellow]Dry-run: nenhum destino ou registro de operação foi alterado.[/yellow]"
        )
        return

    mutating_items = tuple(
        item for item in selected_plan.items if item.action.changes_destination
    )
    if not yes and mutating_items and not _is_interactive():
        _fail(
            "a execução sem TTY exige confirmação; revise com --dry-run e use --yes"
        )

    if yes:
        confirmed_replacements.update(
            item.name
            for item in selected_plan.items
            if item.requires_explicit_confirmation
        )
    elif _is_interactive():
        selected_plan, confirmed_replacements = _interactive_decisions(
            selected_plan,
            confirm_replacements=True,
        )

    if not selected_plan.items:
        console.print("Nenhum item selecionado; nada foi alterado.")
        return

    console.print("[bold]Plano final[/bold]")
    console.print(_plan_table(selected_plan))
    has_destination_changes = any(
        item.action.changes_destination for item in selected_plan.items
    )
    if has_destination_changes and not yes:
        if not typer.confirm(
            "Confirmar o plano completo e iniciar as alterações?",
            default=False,
        ):
            console.print("Operação cancelada; nada foi alterado.")
            return

    try:
        result = execute_installation(
            selected_plan,
            state_root=roots.xdg_state,
            confirmed_replacements=frozenset(confirmed_replacements),
            manifest_path=loaded_manifest.path,
            repository=loaded_manifest.repository,
        )
    except DotfilesError as exc:
        _fail(str(exc))

    console.print(_execution_table(result.items))
    if result.operation_manifest is not None:
        console.print(f"Registro da operação: {result.operation_manifest}")
    if not result.ok:
        raise typer.Exit(code=1)


def _load_inspections(
    manifest: Path | None,
) -> tuple[Manifest, DestinationRoots, tuple[DotfileInspection, ...]]:
    manifest_path = manifest if manifest is not None else discover_manifest()
    loaded_manifest = load_manifest(manifest_path)
    roots = resolve_destination_roots()
    return loaded_manifest, roots, inspect_manifest(loaded_manifest, roots)


def _interactive_decisions(
    plan: InstallationPlan,
    *,
    confirm_replacements: bool,
) -> tuple[InstallationPlan, set[str]]:
    selected: list[InstallationPlanItem] = []
    confirmed: set[str] = set()

    for item in plan.items:
        while True:
            choice = typer.prompt(
                f"{item.name}: [e]xecutar, [p]ular ou ver [d]etalhes",
                default="e",
                show_default=False,
            ).strip().lower()
            if choice in {"d", "detalhes"}:
                _print_plan_details(item)
                continue
            if choice in {"p", "pular"}:
                break
            if choice in {"e", "executar"}:
                if item.requires_explicit_confirmation and confirm_replacements:
                    target = item.previous_link_target or "<desconhecido>"
                    if not typer.confirm(
                        f"Substituir explicitamente o link de {item.name} que aponta para {target}?",
                        default=False,
                    ):
                        console.print(f"{item.name}: pulado.")
                        break
                    confirmed.add(item.name)
                selected.append(item)
                break
            error_console.print("Escolha e, p ou d.")

    return InstallationPlan(tuple(selected)), confirmed


def _print_plan_details(item: InstallationPlanItem) -> None:
    inspection = item.inspection
    console.print(f"[bold]{item.name}[/bold]")
    console.print(f"  fonte: {inspection.source}")
    console.print(f"  destino: {inspection.destination}")
    console.print(f"  estado: {inspection.state.value}")
    console.print(f"  ação: {item.action.value}")
    if inspection.link_target is not None:
        console.print(f"  alvo atual do link: {inspection.link_target}")
    if inspection.diagnostic:
        console.print(f"  diagnóstico: {inspection.diagnostic}")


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


def _plan_table(plan: InstallationPlan) -> Table:
    table = Table(show_header=True, header_style="bold")
    table.add_column("Nome", no_wrap=True)
    table.add_column("Estado", overflow="fold")
    table.add_column("Ação", overflow="fold")
    table.add_column("Destino", overflow="fold")
    table.add_column("Confirmação", overflow="fold")

    for item in plan.items:
        inspection = item.inspection
        state = inspection.state.value
        if inspection.diagnostic:
            state = f"{state}: {inspection.diagnostic}"
        table.add_row(
            item.name,
            state,
            item.action.value,
            str(inspection.destination),
            "explícita" if item.requires_explicit_confirmation else "normal",
        )
    return table


def _execution_table(items: tuple[InstallationItemResult, ...]) -> Table:
    table = Table(show_header=True, header_style="bold")
    table.add_column("Nome", no_wrap=True)
    table.add_column("Resultado", overflow="fold")
    table.add_column("Backup/diagnóstico", overflow="fold")
    for item in items:
        detail = str(item.backup_path) if item.backup_path is not None else ""
        if item.error:
            detail = item.error
        table.add_row(item.name, item.status.label, detail)
    return table


def _is_interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _fail(message: str) -> None:
    text = Text("Erro: ", style="bold red")
    text.append(message)
    error_console.print(text)
    raise typer.Exit(code=2)


def main() -> None:
    app()


if __name__ == "__main__":
    main()

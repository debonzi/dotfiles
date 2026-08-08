"""Typer interface for dotfile inspection, installation, and recovery guidance."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table
from rich.text import Text

from dotfiles.history import HistoryIssue, HistoryItem, read_operation_history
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
from dotfiles.recovery import UninstallGuideItem, build_uninstall_guide
from dotfiles.state import DotfileState

app = typer.Typer(
    name="dotfiles",
    help="Inspeciona, instala e orienta a recuperação dos dotfiles declarados.",
    no_args_is_help=True,
)
console = Console()
error_console = Console(stderr=True)


@app.callback()
def cli() -> None:
    """Inspeciona, instala e orienta a recuperação dos dotfiles declarados."""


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


@app.command("backups")
def list_backups() -> None:
    """Lista backups registrados e verifica sua disponibilidade sem alterar estado."""

    try:
        roots = resolve_destination_roots()
    except DotfilesError as exc:
        _fail(str(exc))

    history = read_operation_history(roots.xdg_state)
    _print_history_issues(history.issues)
    if not history.backups:
        console.print(
            f"Nenhum payload de backup registrado em {history.operations_directory}."
        )
        return
    console.print(_backup_table(history.backups))


@app.command("uninstall-guide")
def uninstall_guide(
    items: Annotated[
        list[str] | None,
        typer.Argument(
            help="Nomes dos itens. Sem nomes, gera o guia para todo o manifesto.",
        ),
    ] = None,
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
    """Gera instruções manuais de desinstalação; nunca executa os comandos."""

    try:
        _, roots, inspections = _load_inspections(manifest)
        selected = _select_inspections(inspections, list(items or []))
    except (DotfilesError, ValueError) as exc:
        _fail(str(exc))

    history = read_operation_history(roots.xdg_state)
    guide = build_uninstall_guide(selected, history)

    console.print(
        "[bold]Guia manual de desinstalação[/bold]\n"
        "[yellow]Os comandos abaixo são apenas instruções e não foram executados.[/yellow]"
    )
    _print_history_issues(history.issues)
    for item in guide.items:
        _print_uninstall_item(item)


def _load_inspections(
    manifest: Path | None,
) -> tuple[Manifest, DestinationRoots, tuple[DotfileInspection, ...]]:
    manifest_path = manifest if manifest is not None else discover_manifest()
    loaded_manifest = load_manifest(manifest_path)
    roots = resolve_destination_roots()
    return loaded_manifest, roots, inspect_manifest(loaded_manifest, roots)


def _select_inspections(
    inspections: tuple[DotfileInspection, ...],
    names: list[str],
) -> tuple[DotfileInspection, ...]:
    if not names:
        return inspections

    by_name = {inspection.spec.name: inspection for inspection in inspections}
    selected: list[DotfileInspection] = []
    unknown: list[str] = []
    seen: set[str] = set()
    for name in names:
        if name in seen:
            continue
        seen.add(name)
        inspection = by_name.get(name)
        if inspection is None:
            unknown.append(name)
        else:
            selected.append(inspection)
    if unknown:
        requested = ", ".join(repr(name) for name in unknown)
        available = ", ".join(by_name)
        raise ValueError(
            f"item(ns) desconhecido(s): {requested}; disponíveis: {available}"
        )
    return tuple(selected)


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
                    question = (
                        f"Substituir explicitamente o link de {item.name} "
                        f"que aponta para {target}?"
                    )
                    if not typer.confirm(question, default=False):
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


def _backup_table(items: tuple[HistoryItem, ...]) -> Table:
    # Paths and operation IDs are usually long. A compact two-column layout
    # remains legible at the default 80-column non-TTY width.
    table = Table(show_header=True, header_style="bold")
    table.add_column("Operação / data", overflow="fold", ratio=1)
    table.add_column("Detalhes do backup", overflow="fold", ratio=2)

    for item in items:
        backup = item.backup
        assert backup is not None
        payload = (
            str(backup.payload_path)
            if backup.payload_path is not None
            else backup.recorded_path
        )
        availability = backup.availability.value
        if backup.diagnostic:
            availability = f"{availability}: {backup.diagnostic}"
        table.add_row(
            f"{item.operation_id}\n{item.created_at}",
            "\n".join(
                (
                    f"Item: {item.name}",
                    f"Destino original: {item.destination}",
                    f"Payload: {payload}",
                    f"Disponibilidade: {availability}",
                )
            ),
        )
    return table


def _print_uninstall_item(item: UninstallGuideItem) -> None:
    console.print()
    title = Text()
    title.append(item.name, style="bold")
    title.append(f" — {item.disposition.value}")
    console.print(title)
    console.print(Text(f"Destino: {item.inspection.destination}"))
    if item.history_item is not None:
        console.print(Text(f"Operação aplicável: {item.history_item.operation_id}"))
    for warning in item.warnings:
        text = Text("Aviso: ", style="bold yellow")
        text.append(warning)
        console.print(text)
    if item.commands:
        console.print("Execute manualmente, na ordem, após revisar os caminhos:")
        for command in item.commands:
            # Shell instructions must remain copyable when stdout is not a TTY.
            console.print(f"  $ {command}", markup=False, soft_wrap=True)
    else:
        console.print("Nenhum comando sugerido para este item.")


def _print_history_issues(issues: tuple[HistoryIssue, ...]) -> None:
    for issue in issues:
        text = Text("Aviso de histórico: ", style="bold yellow")
        text.append(f"{issue.path}: {issue.message}")
        error_console.print(text)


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

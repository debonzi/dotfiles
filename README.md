# Dotfiles

Personal configuration files for the command-line tools, terminal applications, and AI coding agents I use. This repository keeps the settings versioned and makes them easy to reuse across environments.

## Contents

| Path | Description |
| --- | --- |
| `agents/` | Shared instructions for AI coding agents, including Pi-specific system prompt additions. |
| `herdr/` | Herdr terminal, interface, and keybinding configuration. |
| `starship/` | [Starship](https://starship.rs/) shell prompt configuration. |
| `wezterm/` | [WezTerm](https://wezterm.org/) terminal emulator configuration. |

## Dotfiles CLI

The repository includes a Python 3.11+ CLI managed with [uv](https://docs.astral.sh/uv/). Its manifest, [`dotfiles.toml`](dotfiles.toml), declares these mappings:

| Item | Source | Destination |
| --- | --- | --- |
| `herdr` | `herdr/config.toml` | `$XDG_CONFIG_HOME/herdr/config.toml` |
| `starship` | `starship/starship.toml` | `$XDG_CONFIG_HOME/starship.toml` |
| `wezterm` | `wezterm/wezterm.lua` | `$XDG_CONFIG_HOME/wezterm/wezterm.lua` |
| `global-agents` | `agents/GLOBAL_AGENTS.md` | `$HOME/.pi/agent/AGENTS.md` |
| `pi-system-prompt` | `agents/pi/APPEND_SYSTEM.md` | `$HOME/.pi/agent/APPEND_SYSTEM.md` |
| `pi-ship-commit-prompt` | `agents/pi/prompts/ship-commit.md` | `$HOME/.pi/agent/prompts/ship-commit.md` |
| `pi-session-list-prompt` | `agents/pi/prompts/session-list.md` | `$HOME/.pi/agent/prompts/session-list.md` |
| `pi-session-cleanup-prompt` | `agents/pi/prompts/session-cleanup.md` | `$HOME/.pi/agent/prompts/session-cleanup.md` |

`XDG_CONFIG_HOME` defaults to `$HOME/.config`; `XDG_STATE_HOME` defaults to `$HOME/.local/state`.

### Installation and development

Create the environment and run the test suite:

```sh
uv sync
uv run pytest
```

Commands can be run from the checkout with `uv run dotfiles`. For an editable `dotfiles` command available outside the checkout:

```sh
uv tool install --editable .
```

The examples below use `uv run`; omit that prefix when using the installed tool. Pass `--manifest /path/to/dotfiles.toml`, or set `DOTFILES_MANIFEST`, to select another checkout explicitly.

### Inspecting state

```sh
uv run dotfiles list
uv run dotfiles list --installed
```

`list` is read-only and reports each source, resolved destination, state, and expected action. `--installed` shows only symbolic links that resolve to the declared source.

| State | Meaning | Install behavior |
| --- | --- | --- |
| `configurado` | The destination is a link to the declared source. | No change. |
| `inexistente` | No destination exists. | Create the link. |
| `link quebrado` | A symbolic link exists but its target does not. | Replace the broken link. |
| `arquivo local` | A regular local file occupies the destination. | Back it up, then create the link. |
| `link para outro local` | A valid link points somewhere else. | Replace only after explicit confirmation; record the old target. |
| `bloqueado` | The source is unavailable, the destination is a directory or special file, or inspection failed. | Never change it automatically. |

### Installing links

With a TTY, `install` displays the plan and lets you execute, skip, or inspect each item. It then shows the final plan and asks for confirmation before the first change:

```sh
uv run dotfiles install
```

For a reproducible non-interactive flow, select item names or use `--all`. Review the same explicit selection with `--dry-run`, then confirm it with `--yes`:

```sh
uv run dotfiles install starship wezterm --dry-run
uv run dotfiles install starship wezterm --yes

uv run dotfiles install --all --dry-run
uv run dotfiles install --all --yes
```

`--yes` confirms but never selects items. Without a TTY, a missing selection or confirmation fails with guidance. Replacing a valid link to another location requires explicit confirmation. `--dry-run` creates neither links nor operation records.

The installer creates absolute symbolic links. It reinspects each destination immediately before an atomic per-item replacement and aborts that item if its reviewed state changed. If link creation fails after backing up a regular file, it restores the current item when safe. Installation is not globally atomic across multiple items.

### Operation history and backups

Every mutating invocation has a private operation directory:

```text
$XDG_STATE_HOME/dotfiles/operations/<id>/
├── operation.json
└── backups/
    └── 0001.backup
```

The default location is `~/.local/state/dotfiles/operations/<id>/`. Directories use mode `0700`, manifests and payloads use `0600`, and `operation.json` records every attempted item, including per-item failures and partial operations. Regular local files have payloads; missing destinations and replaced links do not. Link targets are recorded as metadata but are not copied. The CLI never removes backups automatically.

List all recorded payloads and verify their current availability and hash without changing the state directory:

```sh
uv run dotfiles backups
```

The output relates operation ID and date, item, original destination, and payload path. It distinguishes an available payload from a missing, altered, inaccessible, invalid, or apparently manually restored one. Invalid manifests are reported as warnings without hiding valid entries from other operations.

### Manual uninstall and recovery

The CLI deliberately has no automatic uninstall. Generate a read-only guide for every manifest item or a selected subset:

```sh
uv run dotfiles uninstall-guide
uv run dotfiles uninstall-guide starship wezterm
```

The guide inspects the destination again and chooses the newest applicable per-item operation, including successful items from an otherwise partial operation. When a verified payload exists, it prints safely quoted POSIX shell commands to:

1. remove the managed symbolic link with `unlink`;
2. recreate the destination parent with `mkdir -p`;
3. move the payload back to the original destination; and
4. restore its recorded mode with `chmod`.

When no payload exists, only safe link removal is suggested. If the destination is no longer the managed link, the payload is missing or altered, history is incomplete, or the backup already appears at the original destination, the guide prints a conservative warning. It does not emit commands that would overwrite the changed destination. **Generating the guide never executes any displayed command.** Review paths and current state before running instructions manually; `mv` consumes the backup payload.

### Command behavior and limitations

- `list`, `backups`, `uninstall-guide`, and `install --dry-run` are read-only. They do not create a missing state directory.
- Read-only commands never prompt and work without a TTY. A real non-interactive install requires explicit items (or `--all`) and `--yes`.
- Exit status `0` means the requested inspection or guide was produced, possibly with clearly labeled history/state warnings. Install returns `1` if a selected item fails and `2` is used for invalid usage, manifest, or environment configuration.
- Only regular-file sources and regular-file backup payloads are supported. Destination directories and special files require manual intervention.
- Recovery depends on operation manifests under the active `XDG_STATE_HOME`. Missing or damaged history cannot be reconstructed from the repository.
- The generated recovery commands target POSIX-compatible shells and are instructions, not a transaction. A failure between manual steps must be handled manually.

## Manual usage

Review each file before use, then copy or symlink it to the location expected by the corresponding tool. These settings reflect my personal environment and may require adjustments on other systems.

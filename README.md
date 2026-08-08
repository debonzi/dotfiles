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

| Source | Destination |
| --- | --- |
| `herdr/config.toml` | `$XDG_CONFIG_HOME/herdr/config.toml` |
| `starship/starship.toml` | `$XDG_CONFIG_HOME/starship.toml` |
| `wezterm/wezterm.lua` | `$XDG_CONFIG_HOME/wezterm/wezterm.lua` |
| `agents/GLOBAL_AGENTS.md` | `$HOME/.pi/agent/AGENTS.md` |
| `agents/pi/APPEND_SYSTEM.md` | `$HOME/.pi/agent/APPEND_SYSTEM.md` |

`XDG_CONFIG_HOME` defaults to `$HOME/.config` when unset.

Install the development environment and run the tests:

```sh
uv sync
uv run pytest
```

Run the CLI from the repository or one of its subdirectories:

```sh
uv run dotfiles list
uv run dotfiles list --installed
```

`list` reports each source, resolved destination, current state, and expected action. `--installed` shows only symbolic links that resolve to the declared source. Both commands are strictly read-only; installation and backup operations are not implemented yet.

For an editable command available outside the checkout, use `uv tool install --editable .`. The manifest can also be selected explicitly with `--manifest /path/to/dotfiles.toml` or the `DOTFILES_MANIFEST` environment variable.

## Manual usage

Review each file before use, then copy or symlink it to the location expected by the corresponding tool. These settings reflect my personal environment and may require adjustments on other systems.

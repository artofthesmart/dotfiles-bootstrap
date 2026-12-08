# dotfiles-bootstrap
Shell and developer-tool setup for standalone machines and container images.
Termux and Local AI desktop wizards remain separate entry points.

## Repository boundaries

| Repository | Responsibility |
|---|---|
| dotfiles-bootstrap | Shell configuration, tool installation, platform adapters, setup reports |
| fleet | Machine inventory, services, networking, model serving and enrollment |
| copilot-local | Copilot launcher, provider/model selection, endpoint validation |

The launcher scripts and public fleet enrollment guide are compatibility
surfaces retained until their owning repositories provide replacements. The
new installer contract never invokes them. Personal configuration and GitHub
authentication are a separate feature request, [#20](https://github.com/artofthesmart/dotfiles-bootstrap/issues/20).

## Dotfiles setup

Run the interactive bootstrap on macOS (requires [Homebrew](https://brew.sh))
or Ubuntu/Debian Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/artofthesmart/dotfiles-bootstrap/main/bootstrap.sh -o bootstrap.sh && bash ./bootstrap.sh
```

On Windows, install an Ubuntu distribution in WSL, then run this in PowerShell:

```powershell
wsl.exe -e bash -lc 'curl -fsSL https://raw.githubusercontent.com/artofthesmart/dotfiles-bootstrap/main/bootstrap.sh -o bootstrap.sh && bash ./bootstrap.sh'
```

Supported targets are macOS 13+, Debian 12+, and Ubuntu 22.04+, on x86_64/arm64.
macOS uses Homebrew for the shared tools. Legacy Linux-specific options (such as
Flatpak, Docker Engine, NVIDIA/CUDA, Steam, and GNOME tools) are only offered
on Ubuntu/Debian. The Windows command runs the Linux setup inside WSL.

A downloaded bootstrap fetches a fresh `setup.py` into a private temporary
folder and removes it afterwards. By default it uses the latest commit on
`main`; `--ref` selects a commit, tag, or branch (resolved to a commit before
download). Only the legacy latest-main lookup may fall back to the branch with
a warning. Inside a Git checkout it runs that checkout's own `setup.py`, even
when `--ref` is supplied. Automation should check out an immutable revision.

Zsh is installed first. Once it works, every later step runs in a zsh login
shell with job control disabled so setup retains the terminal for prompts instead of being suspended with `Stopped`.
PATH changes from earlier steps (Homebrew, uv, nvm, and so on) are
picked up. uv and Copilot CLI add `~/.local/bin` to `~/.profile`, the top of `~/.bashrc`, and `~/.zshenv`, so new terminals, SSH commands, and desktop sessions can find them. Open a new terminal afterwards; sign out and back in before launching desktop apps. If a component fails, setup records it and moves on; components that
depend on it are skipped. At the end it prints a report, saves it as JSON to
the target user's `${XDG_STATE_HOME:-$HOME/.local/state}/dotfiles-bootstrap/report.json`, and
exits nonzero if anything failed, so you (or an AI executor) can fix the cause
and rerun just those components.

### Unattended and container setup

```sh
bash ./bootstrap.sh --noninteractive --profile container --components default,fzf
```

- `--noninteractive` never prompts: `sudo` must not need a password (or run as
  root, which needs no `sudo`), and any step that would prompt fails instead.
- `--profile container` leaves the default shell alone, skips the full
  `apt-get upgrade`, and refuses host-level components (services, firewall,
  GPU drivers, GUI tools). Run it while building an image, not at every start.
- `--components` takes comma-separated IDs; `default` means the profile's
  defaults. IDs are listed in the `COMPONENTS` registry in `setup.py` (zsh,
  base, build-essentials, uv, gh, neovim, node, copilot-cli, fzf, and more).
- `--report PATH` changes the report location; `--ref REV` downloads `setup.py`
  from a specific commit or tag instead of the latest `main`.
- `--target-user NAME --target-home PATH` selects an existing account and its
  existing, owned home. On Linux, root runs user installers through `runuser`;
  system packages remain root operations. No account is created. Reports for
  another user must also live in that user's home.
- New explicit profiles/component selections do not upgrade the host or
  change its login shell unless `--allow-host-upgrade` or `--change-shell` is
  given. The no-option wizard and legacy environment-variable path preserve
  the original standalone defaults.
- `--legacy-host-components` opts into the retained service/networking
  components for explicit standalone runs. Containers reject this flag.
- `--command-timeout SECONDS` bounds unattended installer commands (default 900).

The report lists each component as `ok`, `failed`, or `skipped`, with a message
and follow-up actions, plus change state, tool paths/versions, source pins, and
target identity. It is private (mode 600) but may contain local paths and error
details: do not commit reports, private inventory, endpoints, tokens, or
personal configuration to this public repository or bake credentials into
image layers. See [the automation contract](docs/bootstrap-contract.md).
The older `BOOTSTRAP_AUTO=1 SETUP_NONINTERACTIVE=1` variables still
work; they must be `1`/`true`/`yes`/`on` or `0`/`false`/`no`/`off`.

The Flatpak/codecs option selects the available 7-Zip packages. If no RAR plugin is available, `unrar` still handles RAR files; if 7-Zip is unavailable, the installer skips it.

The bootstrap pins its Python dependencies in a dedicated virtual environment
at `${XDG_CACHE_HOME:-$HOME/.cache}/dotfiles-bootstrap/venv`, not global Python.
It uses an existing uv or falls back to pip in that environment. If dependency
provisioning fails, no components run; a prerequisite report is printed and
saved when Python is available. TLS verification stays enabled. Package-manager
packages follow the target's configured repositories; see [SOURCES.md](SOURCES.md)
for the remaining reproducibility limits.

## Local AI in VS Code

These independent setup wizards install/reuse VS Code and Ollama, prepare a
hardware-only prompt for you to paste into Gemini, check a local tool-capable
model, and configure a separate **Local AI** profile where you can open or clone
any repository.
The guides explain switching back to cloud Copilot. Local inference has no
per-request cloud-model fee; cloud features and billing remain separate.

| Your computer | One-page executive guide |
|---|---|
| M-series Mac | [Apple Silicon](docs/local-ai-macos-apple-silicon.md) |
| Intel Mac (CPU-only Ollama) | [Intel macOS](docs/local-ai-macos-intel.md) |
| Windows x64 | [Windows](docs/local-ai-windows.md) |
| Ubuntu / Debian desktop | [Ubuntu / Debian](docs/local-ai-ubuntu-debian.md) |

From this downloaded/extracted repository, inspect the script and launch it:

Mac / Linux:

```sh
bash ./scripts/setup-local-ai.sh
```

Windows PowerShell (normal user):

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\setup-local-ai.ps1
```

See [validation and troubleshooting](docs/local-ai-validation.md) for testing,
platform limitations and manual acceptance checks. These scripts do not change
telemetry/firewall settings and are not an offline/privacy solution.
The original `bootstrap.sh`, `setup.py`, and `setup_termux.sh` remain separate.

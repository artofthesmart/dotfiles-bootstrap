# Bootstrap automation contract

Use an immutable checkout and invoke `bootstrap.sh` with an explicit profile.
The wrapper installs only interpreter/download prerequisites and isolated
Python UI dependencies. `setup.py` owns component selection, execution,
target-user setup, failure isolation, and reporting. Run
`setup.py --list-components` with that environment's Python to inspect IDs.

```sh
bash ./bootstrap.sh --noninteractive --profile container \
  --components default,fzf --target-user developer \
  --target-home /home/developer --report /home/developer/bootstrap-report.json
```

The account/home must already exist. Linux root installs system packages
directly and runs user commands with `runuser`. A nonroot operator cannot
select another account. Homebrew must run as its owner, never root.
Root credentials and root XDG/shell configuration are not forwarded to a
different target account. No authentication or service enrollment is performed.

## Profiles and compatibility

Explicit profiles/component lists are the reusable interface. They reject
unknown/unsupported components before executing any component. Global
platform/target preflight errors return 2 and write a preflight report.
The wrapper may need prerequisites before Python can perform that preflight.

The container profile prohibits host upgrades, login-shell changes, services,
firewall changes, GPU drivers, and desktop applications. Standalone automation
allows upgrades or shell changes only with their separate permission flags.
No-option interactive and legacy environment-variable invocations retain
the original defaults and optional host components. `fleet` should never use
that legacy path: it owns services/networking itself.

Termux uses its own `pkg` adapter and remains outside this contract. Native
Windows uses the independent Local AI wizard; shell setup on Windows is WSL.

## Execution and preservation

Zsh is first in registry order. After installation, commands run in fresh zsh
login shells so changes written to startup files apply to the next command.
Package-manager/root commands remain isolated Bash operations. Python itself
remains the coordinator; arbitrary Bash bodies are not reinterpreted as zsh.
Input is closed in unattended mode, privilege prompts use `sudo -n`, and
unattended commands have a configurable timeout and isolated process group,
which is terminated along with child processes on timeout. Interactive commands
retain the controlling terminal for sudo/chsh authentication.
Startup failure falls back to Bash or
fails the zsh component, with a recorded reason.

An independent failure does not stop later components. Selected dependencies
that failed are skipped; implied dependencies are resolved automatically.
Installer errors and unexpected exceptions are explicit in output/report.
Ctrl-C records remaining components as skipped and returns 130.

Shell environment additions use a marked block. Existing lines and customized
plugin lists are preserved; assignment changes keep a `.bootstrap-backup`.
Symlink replacement is refused. Source clones are prepared in private staging
directories and renamed into place only after verifying required files.
Incomplete existing directories are preserved with an actionable failure,
not deleted automatically.

## JSON report v1

The report is atomically replaced with mode 600. A complete run includes:

| Field | Meaning |
|---|---|
| `schema_version`, `tool` | `1`, `dotfiles-bootstrap` |
| `revision`, `pins` | Bootstrap revision and reviewed source selections |
| `platform`, `target` | OS/release/architecture and destination account/home |
| `profile`, `noninteractive`, `shell` | Effective execution mode |
| `started_at`, `finished_at` | UTC timestamps |
| `status` | `ok`, `failed`, or `interrupted` |
| `components` | Registry-ordered result entries |

Each entry has `id`, `title`, `status` (`ok`, `failed`, `skipped`), `change`
(`changed`, `unchanged`, or `unknown` after a failure), `message`, `notes`, and
`tools`. Tool entries contain `name`, verification `status`, `path`, and
`version`. Change state reflects managed writes/installation steps, not a
byte-for-byte audit of everything an upstream package manager may alter.

Bootstrap/preflight failures have a reduced report with `phase`, `status`,
`message`, and an empty component list. If Python itself is unavailable the
wrapper can only print the prerequisite failure; it explicitly says JSON is
unavailable. Report-write failures are errors, never successful completion.

Exit codes are 0 for no failed components, 1 for component/report failure, 2 for
invalid input/preflight, and 130 for interruption. `skipped` is not success for
that component: executors must inspect entries, not just the overall status.

Reports can contain account names, paths, tool metadata, and error details.
Keep them outside Git and image layers containing secrets. Neither a launcher
offline flag nor local inference proves an offline/privacy boundary.

## Validation

Unit tests exercise errors, preflight, target identity, checksums, symlinks,
atomic reporting, and shell selection without modifying the invoking host.
`tests/container/` contains real Debian/Ubuntu root-to-nonroot installation and
rerun acceptance tests. These must pass before claiming container support is
validated; unit-test success alone is not equivalent.

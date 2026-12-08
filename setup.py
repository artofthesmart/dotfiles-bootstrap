# /// script
# requires-python = ">=3.9"
# dependencies = [
#     "rich==13.9.4",
#     "questionary==2.1.1",
#     "markdown-it-py==3.0.0",
#     "mdurl==0.1.2",
#     "pygments==2.19.2",
#     "prompt-toolkit==3.0.52",
#     "wcwidth==0.2.14",
#     "typing-extensions==4.16.0",
# ]
# ///

import argparse
import hashlib
import json
import os
import pwd
import re
import sys
import shlex
import shutil
import signal
import platform
import subprocess
import tempfile
import traceback
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
import questionary
from rich.console import Console
from rich.panel import Panel

console = Console()
HOME = os.path.expanduser("~")
USER = os.environ.get("USER", "root")
IS_MACOS = platform.system() == "Darwin"
REPORT_SCHEMA_VERSION = 1

# Run-wide settings, set by main().
NONINTERACTIVE = False
PROFILE = "standalone"
# Once the zsh component succeeds, user-level commands run in a zsh login
# shell so PATH changes written to the zsh startup files apply to later steps.
ZSH_PATH = None
_notes = []
_changed = False
TARGET = None
ALLOW_HOST_UPGRADE = True
CHANGE_SHELL = False
LEGACY_HOST_COMPONENTS = True
COMMAND_TIMEOUT = 900
PLATFORM_INFO = {}

PINS = {
    "omz": "2dee1cb94f5221de0bc13f4f3fa3680d58207f9e",
    "p10k": "610ca4e33874c424acf85b3a533b0a63ba92dfdb",
    "lazyvim": "803bc181d7c0d6d5eeba9274d9be49b287294d99",
    "zsh-autosuggestions": "85919cd1ffa7d2d5412f6d3fe437ebdbeeec4fc5",
    "zsh-syntax-highlighting": "e6683f20e5c38d3e5447f45845d04ddda75d0f23",
    "fzf": "838f46b476eb66b2e034c7fbb4ade86d1c973c66",
    "uv": "0.13.13",
    "nvm": "v0.40.4",
    "node": "24.23.0",
    "gemini": "0.72.0",
    "neovim": "v0.12.7",
    "fonts": "v3.5.1",
}
HASHES = {
    "uv": "6a1d7a83617dc91eaf8a991bc49a9995582d729805fb49eccc4706e9066c0f4d",
    "nvm": "4b7412c49960c7d31e8df72da90c1fb5b8cccb419ac99537b737028d497aba4f",
    "copilot": "00efcc2e196f0793d097935d6230062fc66e8247dc01334d2ac3eae4e26a1c7f",
    "tailscale": "4207f322e10ad26b3054abe7c99dfb54da09843c8d0a50d0a82f8eff4972a0d1",
    "gh-key": "6084d5d7bd8e288441e0e94fc6275570895da18e6751f70f057485dc2d1a811b",
    "steam-key": "98e9fc5b108bba854f03021a8ac38a5cbb01c32cb723c37433967c0d5d3db763",
    "fonts": "b5db570b0b2bf5a3a62911aeefd2c8df91a12dcb66261169e7353f984002d5b7",
    "nvim-arm64": "30a7b798b35426f6d3197c6b780f6f3860125c14f8cc12d10df1d43e60aee4eb",
    "nvim-x86_64": "bb488a65a18b75c4bf35f128ac91b962eab845ba0e89685f33609b70f6090a12",
}


def mark_changed():
    global _changed
    _changed = True


def validate_platform():
    system = platform.system()
    arch = {"aarch64": "arm64", "amd64": "x86_64"}.get(platform.machine(), platform.machine())
    if system not in ("Darwin", "Linux") or arch not in ("arm64", "x86_64"):
        raise ValueError("Supported platforms: macOS and Debian/Ubuntu, x86_64 or arm64")
    result = {"system": system, "machine": arch}
    if system == "Linux":
        fields = {}
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            key, separator, value = line.partition("=")
            if separator and key in ("ID", "VERSION_ID"):
                fields[key] = value.strip('"')
        distro, release = fields.get("ID"), fields.get("VERSION_ID", "")
        minimum = {"debian": 12, "ubuntu": 22}
        if distro not in minimum or not release or int(release.split(".")[0]) < minimum[distro]:
            raise ValueError("Linux requires Debian 12+ or Ubuntu 22.04+")
        if not shutil.which("apt-get"):
            raise ValueError("APT is required")
        result.update(distribution=distro, release=release)
    else:
        release = platform.mac_ver()[0]
        if not release or int(release.split(".")[0]) < 13:
            raise ValueError("macOS 13+ is required")
        if not shutil.which("brew"):
            raise ValueError("Homebrew is required on macOS")
        result["release"] = release
    return result


def configure_target(user=None, home=None):
    global TARGET, HOME, USER
    account = pwd.getpwnam(user) if user else pwd.getpwuid(os.getuid())
    if account.pw_uid != os.geteuid() and os.geteuid() != 0:
        raise ValueError("Run as root to install for another user")
    if IS_MACOS and os.geteuid() == 0:
        raise ValueError("Run macOS setup as the Homebrew owner, not root")
    target_home = Path(home or account.pw_dir)
    if not target_home.is_absolute() or not target_home.is_dir():
        raise ValueError("Target home must be an existing absolute directory")
    if target_home.resolve() == Path("/") or target_home.stat().st_uid != account.pw_uid:
        raise ValueError("Target home must belong to the target user and cannot be /")
    if account.pw_uid != os.geteuid() and not shutil.which("runuser"):
        raise ValueError("runuser is required for root to run user installers")
    TARGET, HOME, USER = account, str(target_home.resolve()), account.pw_name


def user_env():
    env = dict(os.environ)
    if TARGET:
        for key in ("ZSH", "ZSH_CUSTOM", "ZDOTDIR", "NVM_DIR", "BASH_ENV", "ENV"):
            env.pop(key, None)
        if TARGET.pw_uid != os.geteuid() or os.environ.get("HOME") != HOME:
            for key in ("XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
                env.pop(key, None)
        env.update(HOME=HOME, USER=USER, LOGNAME=USER)
        if TARGET.pw_uid != os.geteuid():
            for key in ("GH_TOKEN", "GITHUB_TOKEN", "COPILOT_GITHUB_TOKEN", "SSH_AUTH_SOCK",
                        "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_COUNT"):
                env.pop(key, None)
            env["PATH"] = "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    return env


def user_command(argv):
    if TARGET and TARGET.pw_uid != os.geteuid():
        # Pass only the selected user's environment paths, never the root account's.
        return ["runuser", "-u", USER, "--", *argv]
    return argv


def run_process(argv, timeout, **options):
    if options.pop("capture_output", False):
        options.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    isolated = options.get("stdin") == subprocess.DEVNULL or not sys.stdin.isatty()
    process = subprocess.Popen(argv, start_new_session=isolated, **options)
    try:
        # Interactive sudo/chsh need the caller's controlling terminal.
        stdout, stderr = process.communicate(timeout=timeout if isolated else None)
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        # This group belongs only to this installer invocation. Killing just
        # its shell would leave package installers running after the report.
        try:
            if isolated:
                os.killpg(process.pid, signal.SIGTERM)
            else:
                process.terminate()
        except ProcessLookupError:
            pass
        try:
            process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                if isolated:
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
            except ProcessLookupError:
                pass
            process.communicate()
        raise
    return subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)


def atomic_write(path, content, private=False):
    path = Path(path)
    if path.is_symlink():
        raise ComponentError(f"Refusing to replace symlink: {path}")
    if TARGET and TARGET.pw_uid != os.geteuid() and Path(HOME) not in path.resolve().parents:
        raise ComponentError("Target-user files and reports must stay inside the target home")
    user_directory(path.parent)
    mode = 0o600 if private else (path.stat().st_mode & 0o777 if path.exists() else 0o644)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
            os.fchmod(file.fileno(), mode)
            if TARGET and os.geteuid() == 0:
                os.fchown(file.fileno(), TARGET.pw_uid, TARGET.pw_gid)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def user_directory(path):
    if TARGET and TARGET.pw_uid != os.geteuid():
        resolved = Path(path).resolve()
        if resolved != Path(HOME) and Path(HOME) not in resolved.parents:
            raise ComponentError("Target-user directories must stay inside the target home")
    missing = []
    current = Path(path)
    while not current.exists():
        missing.append(current)
        current = current.parent
    Path(path).mkdir(parents=True, exist_ok=True)
    if TARGET and os.geteuid() == 0:
        for created in missing:
            os.chown(created, TARGET.pw_uid, TARGET.pw_gid)


def download(url, path, expected_hash, system=False):
    run_cmd(
        shlex.join(["curl", "--fail", "--location", "--show-error", "--proto", "=https",
                    "--proto-redir", "=https", "--connect-timeout", "20", "--max-time", "300",
                    url, "-o", str(path)]),
        "Downloading verified installer artifact",
        sudo=system,
    )
    actual = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    if actual != expected_hash:
        raise ComponentError("Download checksum mismatch; artifact was not executed")


def private_work(system=False):
    work = tempfile.TemporaryDirectory(prefix="dotfiles-bootstrap-")
    if TARGET and os.geteuid() == 0 and not system:
        os.chown(work.name, TARGET.pw_uid, TARGET.pw_gid)
    return work


def run_installer(url, digest, shell, description, environment=None, system=False):
    with private_work(system=system) as work:
        script = Path(work) / "install.sh"
        download(url, script, digest, system=system)
        prefix = shlex.join(["env", *(f"{key}={value}" for key, value in (environment or {}).items())])
        run_cmd(f"{prefix} {shell} {shlex.quote(str(script))}", description, sudo=system)
    mark_changed()


def ensure_clone(url, target, revision, required):
    target = Path(target)
    if target.exists():
        if not (target / required).is_file():
            raise ComponentError(f"Incomplete existing checkout: {target}; preserve or move it before retrying")
        return False
    parent = target.parent
    user_directory(parent)
    with tempfile.TemporaryDirectory(prefix=".bootstrap-clone-", dir=parent) as work:
        if TARGET and os.geteuid() == 0:
            os.chown(work, TARGET.pw_uid, TARGET.pw_gid)
        clone = Path(work) / "checkout"
        quoted = shlex.quote(str(clone))
        run_cmd(
            f"git init {quoted} && git -C {quoted} remote add origin {shlex.quote(url)} && "
            f"git -C {quoted} fetch --depth 1 origin {shlex.quote(revision)} && "
            f"git -C {quoted} checkout --detach FETCH_HEAD",
            f"Installing {target.name}",
        )
        if not (clone / required).is_file():
            raise ComponentError(f"Downloaded checkout is missing {required}")
        os.rename(clone, target)
    mark_changed()
    return True


class ComponentError(Exception):
    """A component failed; setup records it and continues with the rest."""


class ComponentSkipped(Exception):
    """A component does not apply to this machine."""


def add_note(message):
    """Record a follow-up action for the user or an automated executor."""
    _notes.append(message)
    console.print(f"[yellow]![/yellow] {message}")


def env_flag(name):
    value = os.environ.get(name, "").strip().lower()
    if value in ("", "0", "false", "no", "off"):
        return False
    if value in ("1", "true", "yes", "on"):
        return True
    console.print(f"[bold red]Error:[/bold red] {name} must be 1/true/yes/on or 0/false/no/off; got {os.environ[name]!r}.")
    sys.exit(2)


def append_line_once(path, line, prepend=False):
    content = ""
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as file:
            content = file.read()
    if line in content.splitlines():
        return False
    start = "# >>> dotfiles-bootstrap managed environment >>>"
    end = "# <<< dotfiles-bootstrap managed environment <<<"
    if start in content or end in content:
        if content.count(start) != 1 or content.count(end) != 1 or content.index(start) > content.index(end):
            raise ComponentError(f"Malformed managed environment block in {path}")
        content = content.replace(end, line + "\n" + end, 1)
    else:
        block = f"{start}\n{line}\n{end}\n"
        if prepend:
            content = block + content
        else:
            if content and not content.endswith("\n"):
                content += "\n"
            content += block
    atomic_write(path, content)
    mark_changed()
    return True


USER_BIN_PATH_LINE = 'case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac'


def ensure_user_bin_on_path():
    """Expose ~/.local/bin to new terminals, SSH commands, and desktop sessions."""
    changed = False
    for name, prepend in ((".profile", False), (".bashrc", True), (".zshenv", False)):
        # Ubuntu's .bashrc returns early for non-interactive shells.
        changed = append_line_once(os.path.join(HOME, name), USER_BIN_PATH_LINE, prepend) or changed
    for name in (".bash_profile", ".bash_login"):
        path = os.path.join(HOME, name)
        if os.path.isfile(path):
            # Bash ignores ~/.profile when either of these files exists.
            changed = append_line_once(path, USER_BIN_PATH_LINE) or changed
    if changed:
        add_note("Open a new terminal for ~/.local/bin commands; sign out and back in for desktop apps.")


def verify_user_command(name, description):
    command = shlex.join(["env", "-i", f"HOME={HOME}", f"USER={USER}", "PATH=/usr/bin:/bin",
                          "bash", "-lc", f"command -v {name} && {name} --version"])
    run_cmd(command, description)


def zsh_env():
    # Keep zsh startup from prompting (Oh My Zsh updates, insecure-directory
    # checks, the Powerlevel10k wizard) while it loads the user's PATH.
    return dict(user_env(), DISABLE_AUTO_UPDATE="true", ZSH_DISABLE_COMPFIX="true",
                POWERLEVEL9K_DISABLE_CONFIGURATION_WIZARD="true", ZDOTDIR=HOME)


def switch_to_zsh():
    global ZSH_PATH
    zsh = shutil.which("zsh")
    probe = zsh and run_process(user_command([zsh, "-l", "-i", "+m", "-c", "true"]), stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   env=zsh_env(), cwd=HOME, timeout=30)
    if not probe or probe.returncode != 0:
        add_note("Could not start a zsh login shell; remaining steps run in bash. Check ~/.zshrc.")
        return
    ZSH_PATH = zsh
    console.print("[cyan]Continuing in zsh so PATH changes from your zsh startup files apply.[/cyan]")


def install_packages(packages, description):
    names = shlex.split(packages)
    if IS_MACOS:
        missing = [name for name in names
                   if not run_cmd(f"brew list --versions {shlex.quote(name)} >/dev/null", allow_fail=True)]
    else:
        missing = [name for name in names if not run_cmd(
            f"dpkg-query -W -f='${{Status}}' {shlex.quote(name)} 2>/dev/null | grep -qx 'install ok installed'",
            allow_fail=True)]
    if not missing:
        console.print(f"[green]✓[/green] {description}: packages already installed.")
        return
    packages = shlex.join(missing)
    if IS_MACOS:
        run_cmd(f"brew install {packages}", description)
    else:
        run_cmd(f"apt-get install -y {packages}", description, sudo=True)
    mark_changed()


def replace_in_file(path, old, new):
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as file:
        content = file.read()
    updated = content.replace(old, new)
    if updated != content:
        backup = path + ".bootstrap-backup"
        if not os.path.exists(backup):
            atomic_write(backup, content)
        atomic_write(path, updated)
        mark_changed()


def set_config_assignment(path, name, value):
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as file:
        lines = file.readlines()
    updated = [f'{name}="{value}"\n' if line.startswith(f"{name}=") else line for line in lines]
    if updated != lines:
        backup = path + ".bootstrap-backup"
        if not os.path.exists(backup):
            atomic_write(backup, "".join(lines))
        atomic_write(path, "".join(updated))
        mark_changed()


def run_cmd(command, desc=None, sudo=False, allow_fail=False):
    shell = "/bin/bash"
    env = dict(os.environ)
    cwd = None
    if sudo:
        # Wrap the whole command in `sudo bash -c '...'` rather than just
        # prefixing "sudo " — commands are often multi-line `&&` chains, and
        # a bare prefix only elevates the first sub-command, leaving the
        # rest to run unprivileged (e.g. causing dpkg lock permission errors).
        # Root containers often have no sudo, so root runs bash directly.
        if NONINTERACTIVE:
            command = f"export DEBIAN_FRONTEND=noninteractive; {command}"
        command = f"set -o pipefail; {command}"
        argv = [shell, "-c", command]
        if os.geteuid() != 0:
            argv = ["sudo", *(["-n"] if NONINTERACTIVE else []), *argv]
    else:
        shell = ZSH_PATH or shell
        env = zsh_env() if ZSH_PATH else user_env()
        prefix = "unsetopt EQUALS; " if ZSH_PATH else ""
        # Load .zshrc without job control stealing the installer's foreground terminal.
        argv = user_command([shell, *(["-l", "-i", "+m"] if ZSH_PATH else []),
                             "-c", f"{prefix}set -o pipefail; {command}"])
        cwd = HOME

    # Output is streamed live (stdout/stderr/stdin all inherited from this
    # process) rather than captured, so slow steps stay visible and any
    # prompt a subcommand throws (e.g. a y/n confirmation) actually reaches
    # the user instead of silently blocking forever behind a spinner.
    # Unattended runs close stdin so a prompt fails instead of hanging.
    if desc:
        console.print(f"[bold cyan]→ {desc}...[/bold cyan]")

    stdin = subprocess.DEVNULL if NONINTERACTIVE else None
    try:
        process = run_process(argv, stdin=stdin, env=env, cwd=cwd, timeout=COMMAND_TIMEOUT)
    except subprocess.TimeoutExpired as error:
        raise ComponentError(f"{desc or 'Command'} timed out after {COMMAND_TIMEOUT}s") from error
    if process.returncode != 0 and not allow_fail:
        if desc:
            console.print(f"[bold red]Error:[/bold red] {desc} failed!")
        else:
            console.print(f"[bold red]Command failed:[/bold red] {command}")
        raise ComponentError(f"{desc or 'Command'} failed (exit {process.returncode})")
    elif process.returncode == 0 and desc:
        console.print(f"[green]✓[/green] {desc} completed.")
    return process.returncode == 0

def install_base():
    if IS_MACOS:
        run_cmd("brew update", "Updating Homebrew")
        pkgs = "vim python git ripgrep fd fontconfig gnupg make unzip wget"
        install_packages(pkgs, "Installing base utilities")
    else:
        if not ALLOW_HOST_UPGRADE:
            # Containers are rebuilt from their image; upgrading every package belongs there.
            run_cmd("apt-get update -y", "Updating APT package lists", sudo=True)
        else:
            run_cmd("apt-get update -y && apt-get upgrade -y", "Updating APT packages", sudo=True)
            mark_changed()
        pkgs = "vim python3 python3-pip python3-venv gpg make man-db gcc unzip wget curl git ripgrep fd-find fontconfig"
        install_packages(pkgs, "Installing base utilities")

def install_zsh():
    if not run_cmd("command -v zsh", allow_fail=True):
        if IS_MACOS:
            install_packages("zsh", "Installing Zsh")
        else:
            run_cmd("apt-get update -y && apt-get install -y zsh", "Installing Zsh", sudo=True)

    omz_dir = os.path.join(HOME, ".oh-my-zsh")
    zshrc = os.path.join(HOME, ".zshrc")
    ensure_clone("https://github.com/ohmyzsh/ohmyzsh.git", omz_dir, PINS["omz"], "oh-my-zsh.sh")
    if not os.path.isfile(zshrc):
        content = Path(omz_dir, "templates/zshrc.zsh-template").read_text(encoding="utf-8")
        atomic_write(zshrc, content)
        mark_changed()
    elif "oh-my-zsh.sh" not in Path(zshrc).read_text(encoding="utf-8"):
        add_note("Existing .zshrc preserved; source ~/.oh-my-zsh/oh-my-zsh.sh yourself if desired.")

    zsh_custom = os.path.join(HOME, ".oh-my-zsh/custom")
    p10k_dir = os.path.join(zsh_custom, "themes/powerlevel10k")
    theme_new = ensure_clone("https://github.com/romkatv/powerlevel10k.git", p10k_dir,
                             PINS["p10k"], "powerlevel10k.zsh-theme")
    if theme_new:
        set_config_assignment(zshrc, "ZSH_THEME", "powerlevel10k/powerlevel10k")
    if CHANGE_SHELL:
        zsh = shutil.which("zsh")
        if TARGET and TARGET.pw_shell != zsh:
            if NONINTERACTIVE and IS_MACOS:
                add_note(f"Run chsh -s {zsh} after setup; macOS requires interactive authentication.")
            else:
                run_cmd(shlex.join(["chsh", "-s", zsh, USER]), "Changing login shell", sudo=not IS_MACOS)
                mark_changed()

def install_build_essentials():
    if IS_MACOS:
        if not run_cmd("xcode-select -p", allow_fail=True):
            console.print("[bold red]Install Xcode Command Line Tools with `xcode-select --install`, then rerun setup.[/bold red]")
            raise ComponentError("Xcode Command Line Tools are missing; run `xcode-select --install`, then rerun setup")
        install_packages("pkg-config openssl readline xz", "Installing build essentials")
        return
    pkgs = ("build-essential libssl-dev libffi-dev libncurses-dev zlib1g-dev "
            "libbz2-dev libreadline-dev libsqlite3-dev llvm "
            "xz-utils tk-dev libxml2-dev libxmlsec1-dev liblzma-dev")
    install_packages(pkgs, "Installing build essentials")

def install_uv():
    if run_cmd("command -v uv", allow_fail=True):
        console.print("[green]✓[/green] uv already installed.")
    else:
        run_installer(f"https://astral.sh/uv/{PINS['uv']}/install.sh", HASHES["uv"], "sh",
                      "Installing Python uv", {"UV_NO_MODIFY_PATH": "1"})
    ensure_user_bin_on_path()
    verify_user_command("uv", "Verifying uv in a new login shell")

def install_gh():
    if run_cmd("command -v gh", allow_fail=True):
        console.print("[green]✓[/green] GitHub CLI already installed.")
        return
    if IS_MACOS:
        install_packages("gh", "Installing GitHub CLI")
        return
    with private_work(system=True) as work:
        key = Path(work) / "gh.gpg"
        download("https://cli.github.com/packages/githubcli-archive-keyring.gpg", key, HASHES["gh-key"], system=True)
        cmds = f"""
    mkdir -p -m 755 /etc/apt/keyrings && \
    cp {shlex.quote(str(key))} /etc/apt/keyrings/githubcli-archive-keyring.gpg && \
    chmod go+r /etc/apt/keyrings/githubcli-archive-keyring.gpg && \
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" | tee /etc/apt/sources.list.d/github-cli.list > /dev/null && \
    apt-get update -y && \
    apt-get install gh -y
    """
        run_cmd(cmds, "Installing GitHub CLI", sudo=True)
    mark_changed()

def install_neovim():
    if run_cmd("command -v nvim", allow_fail=True):
        console.print("[green]✓[/green] Neovim already installed.")
    elif IS_MACOS:
        install_packages("neovim", "Installing Neovim")
    else:
        # Neovim only ships prebuilt tarballs for x86_64 and arm64 (Pi 3/4/
        # Zero 2 W and other 64-bit ARM boards) — grabbing the wrong one
        # downloads a binary the kernel can't execute (exec format error).
        arch_map = {"x86_64": "x86_64", "aarch64": "arm64", "arm64": "arm64"}
        nvim_arch = arch_map.get(platform.machine())
        if not nvim_arch:
            console.print(f"[bold red]Error:[/bold red] No prebuilt Neovim binary for architecture '{platform.machine()}'.")
            raise ComponentError(f"No prebuilt Neovim binary for architecture '{platform.machine()}'")
        pkg = f"nvim-linux-{nvim_arch}"
        # Install a new versioned directory, never remove another installation.
        destination = f"/opt/{pkg}-{PINS['neovim']}"
        with private_work(system=True) as work:
            archive = Path(work) / f"{pkg}.tar.gz"
            download(f"https://github.com/neovim/neovim/releases/download/{PINS['neovim']}/{pkg}.tar.gz",
                     archive, HASHES[f"nvim-{nvim_arch}"], system=True)
            run_cmd(
                f'if [ ! -x {destination}/bin/nvim ]; then '
                'stage=$(mktemp -d /opt/.dotfiles-nvim.XXXXXXXX) && '
                'trap \'rm -rf "$stage"\' EXIT && '
                f'tar --strip-components=1 -C "$stage" -xzf {shlex.quote(str(archive))} && '
                f'chmod 755 "$stage" && test ! -e {destination} && mv "$stage" {destination} || exit 1; fi; '
                f"ln -sf {destination}/bin/nvim /usr/local/bin/nvim",
                "Installing Neovim", sudo=True,
            )
        mark_changed()

    nvim_config = os.path.join(HOME, ".config/nvim")
    if not os.path.exists(nvim_config):
        ensure_clone("https://github.com/LazyVim/starter.git", nvim_config,
                     PINS["lazyvim"], "init.lua")
    else:
        console.print("[green]✓[/green] Neovim config exists. Skipping LazyVim.")

def install_nvm():
    if not IS_MACOS:
        install_packages("xz-utils", "Installing Node archive support")
    nvm_dir = os.path.join(HOME, ".nvm")
    if not os.path.exists(nvm_dir):
        user_directory(nvm_dir)
        run_installer(f"https://raw.githubusercontent.com/nvm-sh/nvm/{PINS['nvm']}/install.sh",
                      HASHES["nvm"], "bash", "Installing NVM", {"PROFILE": "/dev/null", "NVM_DIR": nvm_dir})
    if not os.path.isfile(os.path.join(nvm_dir, "nvm.sh")):
        raise ComponentError("Existing ~/.nvm is incomplete; preserve or move it before retrying")
    append_line_once(os.path.join(HOME, ".zshrc"), 'export NVM_DIR="$HOME/.nvm"')
    append_line_once(os.path.join(HOME, ".zshrc"), '[ -s "$NVM_DIR/nvm.sh" ] && . "$NVM_DIR/nvm.sh"')
    prefix = f". {shlex.quote(nvm_dir + '/nvm.sh')}"
    if not run_cmd(f"{prefix} && nvm version {PINS['node']} | grep -qx v{PINS['node']}", allow_fail=True):
        run_cmd(f"{prefix} && nvm install {PINS['node']}", "Installing Node.js via NVM")
        mark_changed()
    run_cmd(f"{prefix} && nvm use {PINS['node']} && node --version", "Verifying Node.js")

ARCHIVE_PACKAGES = ("7zip", "7zip-rar", "p7zip-full", "p7zip-rar")


def apt_installable(packages):
    policy = subprocess.run(
        ["apt-cache", "policy", *packages],
        check=True, capture_output=True, text=True,
        env=dict(os.environ, LC_ALL="C"),
    )
    available, package = set(), None
    for line in policy.stdout.splitlines():
        if line and not line[0].isspace() and line.endswith(":"):
            package = line[:-1]
        elif package and line.strip().startswith("Candidate:"):
            if line.split(":", 1)[1].strip() not in ("", "(none)"):
                available.add(package)
    return available


def select_archive_packages():
    available = apt_installable(ARCHIVE_PACKAGES)
    if {"7zip", "7zip-rar"} <= available:
        return "7zip 7zip-rar"
    if {"p7zip-full", "p7zip-rar"} <= available:
        return "p7zip-full p7zip-rar"
    console.print("[yellow]![/yellow] No 7-Zip RAR plugin is available from APT; RAR files will use unrar.")
    if "7zip" in available:
        return "7zip"
    if "p7zip-full" in available:
        return "p7zip-full"
    console.print("[yellow]![/yellow] No 7-Zip package is available from APT; skipping it.")
    return ""


def install_flatpak_codecs():
    archive_packages = select_archive_packages()
    console.print(f"Archive packages: {archive_packages}")
    run_cmd(f"apt-get install -y flatpak gnome-software-plugin-flatpak ubuntu-restricted-extras fonts-crosextra-caladea fonts-crosextra-carlito ffmpegthumbnailer unrar {archive_packages}", "Installing Flatpak & Codecs", sudo=True)
    run_cmd("flatpak remote-add --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo", "Adding Flathub Repo", sudo=True)
    mark_changed()

def install_tailscale(exit_node=False):
    if run_cmd("command -v tailscale", allow_fail=True):
        console.print("[green]✓[/green] Tailscale already installed.")
    else:
        run_installer("https://tailscale.com/install.sh", HASHES["tailscale"], "sh",
                      "Installing Tailscale", system=True)

    if exit_node:
        configure_tailscale_exit_node()


def configure_tailscale_exit_node():
    if NONINTERACTIVE:
        raise ComponentSkipped("Exit-node activation requires an operator; fleet owns routing and enrollment")
    cmds = """
    tee /etc/sysctl.d/99-tailscale.conf > /dev/null <<EOF
net.ipv4.ip_forward = 1
net.ipv6.conf.all.forwarding = 1
EOF
    sysctl -p /etc/sysctl.d/99-tailscale.conf
    """
    run_cmd(cmds, "Enabling IP Forwarding", sudo=True)

    # We need a dynamic script for the net interface
    dispatcher_script = """
    mkdir -p /etc/networkd-dispatcher/routable.d/
    tee /etc/networkd-dispatcher/routable.d/50-tailscale > /dev/null <<'EOF'
#!/bin/sh
NET_INTERFACE=$(ip -o route get 8.8.8.8 | cut -f 5 -d " ")
if [ -n "$NET_INTERFACE" ]; then
    ethtool -K "$NET_INTERFACE" rx-udp-gro-forwarding on rx-gro-list off || true
fi
EOF
    chmod 755 /etc/networkd-dispatcher/routable.d/50-tailscale
    """
    run_cmd(dispatcher_script, "Setting up Network Dispatcher for Tailscale", sudo=True)

    console.print("[yellow]Tailscale requires manual routing approval via admin console.[/yellow]")
    add_note("Approve the exit node and advertised routes in the Tailscale admin console.")
    subnet_cmd = "SUBNET_ROUTE=$(ip route show dev $(ip -o route get 8.8.8.8 | cut -f 5 -d \" \") | grep -v default | awk '{print $1}' | head -n 1) && tailscale up --advertise-exit-node --advertise-routes=\"$SUBNET_ROUTE\" --accept-routes"
    run_cmd(subnet_cmd, "Activating Tailscale Exit Node", sudo=True)
    mark_changed()

def install_gemini():
    if run_cmd("command -v gemini", allow_fail=True):
        console.print("[green]✓[/green] Gemini CLI already installed.")
    else:
        nvm_dir = os.path.join(HOME, ".nvm")
        cmds = f". {shlex.quote(nvm_dir + '/nvm.sh')} && npm install -g @google/gemini-cli@{PINS['gemini']}"
        run_cmd(cmds, "Installing Gemini CLI")
        mark_changed()

def install_fonts():
    font_dir = os.path.join(HOME, "Library/Fonts" if IS_MACOS else ".local/share/fonts")
    if os.path.isfile(os.path.join(font_dir, "RobotoMonoNerdFont-Regular.ttf")):
        console.print("[green]✓[/green] Nerd Fonts already installed.")
    else:
        quoted_font_dir = shlex.quote(font_dir)
        with private_work() as work:
            archive = Path(work) / "RobotoMono.zip"
            download(f"https://github.com/ryanoasis/nerd-fonts/releases/download/{PINS['fonts']}/RobotoMono.zip",
                     archive, HASHES["fonts"])
            cmds = (f"mkdir -p {quoted_font_dir} && "
                    f"unzip -q -n {shlex.quote(str(archive))} -d {quoted_font_dir}")
            if not IS_MACOS:
                cmds += " && fc-cache -fv"
            run_cmd(cmds, "Installing Roboto Nerd Font")
        mark_changed()

def install_bat():
    install_packages("bat", "Installing bat")
    if not IS_MACOS and append_line_once(os.path.join(HOME, ".zshrc"), "alias bat='batcat'"):
        console.print("[green]✓[/green] Added bat alias.")

def install_fzf():
    fzf_dir = os.path.join(HOME, ".fzf")
    ensure_clone("https://github.com/junegunn/fzf.git", fzf_dir, PINS["fzf"], "install")
    if not os.path.isfile(os.path.join(fzf_dir, "bin/fzf")):
        run_cmd(f"{shlex.quote(fzf_dir + '/install')} --bin", "Installing fzf binary")
        mark_changed()
    append_line_once(os.path.join(HOME, ".zshrc"), 'export PATH="$HOME/.fzf/bin:$PATH"')

def install_monitors():
    install_packages("htop btop", "Installing htop & btop")

def install_fastfetch():
    install_packages("fastfetch", "Installing fastfetch")

def install_docker():
    run_cmd("apt-get install -y docker.io docker-compose", "Installing Docker & Compose", sudo=True)
    run_cmd(shlex.join(["usermod", "-aG", "docker", USER]), "Adding user to docker group", sudo=True)
    run_cmd("systemctl enable docker && systemctl start docker", "Starting Docker service", sudo=True)
    mark_changed()
    
    console.print(Panel.fit("[yellow]Docker is installed! Please create your docker-compose.yml file in another terminal or editor.[/yellow]"))
    if NONINTERACTIVE:
        add_note("Docker is installed; create your docker-compose.yml, then log out and back in for docker group access.")
    else:
        questionary.confirm("Press Enter to continue once you have created the file.", default=True).ask()

def install_zsh_plugins():
    zsh_custom = os.path.join(HOME, ".oh-my-zsh/custom")
    plugins_dir = os.path.join(zsh_custom, "plugins")
    plugins = {
        "zsh-autosuggestions": "https://github.com/zsh-users/zsh-autosuggestions",
        "zsh-syntax-highlighting": "https://github.com/zsh-users/zsh-syntax-highlighting.git",
    }
    for name, url in plugins.items():
        target = os.path.join(plugins_dir, name)
        ensure_clone(url, target, PINS[name], name + ".zsh")
    
    zshrc = os.path.join(HOME, ".zshrc")
    if os.path.isfile(zshrc):
        replace_in_file(zshrc, "plugins=(git)", "plugins=(git zsh-autosuggestions zsh-syntax-highlighting)")

def install_nvidia_cuda():
    if platform.machine() != "x86_64":
        # The graphics-drivers PPA and ubuntu-drivers tooling only target
        # x86_64 Ubuntu; NVIDIA's ARM (Jetson) stack is a different install
        # path entirely, so there's no equivalent package to fall back to.
        console.print(f"[yellow]![/yellow] Skipping NVIDIA/CUDA: not supported on architecture '{platform.machine()}'.")
        raise ComponentSkipped(f"NVIDIA/CUDA is not supported on architecture '{platform.machine()}'")
    run_cmd("add-apt-repository ppa:graphics-drivers/ppa -y && apt-get update -y", "Adding NVIDIA PPA", sudo=True)
    run_cmd("ubuntu-drivers install", "Installing recommended NVIDIA drivers", sudo=True)
    run_cmd("apt-get install -y nvidia-cuda-toolkit", "Installing CUDA Toolkit", sudo=True)
    zshrc = os.path.join(HOME, ".zshrc")
    append_line_once(zshrc, "export PATH=/usr/local/cuda/bin:$PATH")
    append_line_once(zshrc, "export LD_LIBRARY_PATH=/usr/local/cuda/lib64:$LD_LIBRARY_PATH")
    console.print("[green]✓[/green] Added CUDA paths to ~/.zshrc.")

def install_steam():
    if platform.machine() != "x86_64":
        # Valve doesn't ship a Linux Steam client for ARM at all, so there's
        # no alternate package to install here — just fail fast and clearly.
        console.print(f"[yellow]![/yellow] Skipping Steam: no Linux build exists for architecture '{platform.machine()}'.")
        raise ComponentSkipped(f"Steam has no Linux build for architecture '{platform.machine()}'")
    with private_work(system=True) as work:
        key = Path(work) / "steam.gpg"
        download("https://repo.steampowered.com/steam/archive/stable/steam.gpg", key, HASHES["steam-key"], system=True)
        cmds = f"""
    dpkg --add-architecture i386 && \
    apt-get update -y && \
    cp {shlex.quote(str(key))} /usr/share/keyrings/steam.gpg && \
    tee /etc/apt/sources.list.d/steam-stable.list > /dev/null <<'EOF'
deb [arch=amd64,i386 signed-by=/usr/share/keyrings/steam.gpg] https://repo.steampowered.com/steam/ stable steam
deb-src [arch=amd64,i386 signed-by=/usr/share/keyrings/steam.gpg] https://repo.steampowered.com/steam/ stable steam
EOF
    apt-get update -y && \
    apt-get install -y libgl1-mesa-dri:amd64 libgl1-mesa-dri:i386 libgl1:amd64 libgl1:i386 steam-launcher
    """
        run_cmd(cmds, "Installing Steam & Mesa drivers", sudo=True)
    mark_changed()

def install_copilot_cli():
    if run_cmd('command -v copilot || test -x "$HOME/.local/bin/copilot"', allow_fail=True):
        console.print("[green]✓[/green] GitHub Copilot CLI already installed.")
    else:
        run_installer("https://gh.io/copilot-install", HASHES["copilot"], "bash", "Installing GitHub Copilot CLI")
        add_note("Authenticate GitHub Copilot CLI: run `copilot`, then `/login`.")
    ensure_user_bin_on_path()
    verify_user_command("copilot", "Verifying GitHub Copilot CLI in a new login shell")

def install_gnome_tools():
    run_cmd("apt-get install -y gnome-tweaks gnome-shell-extension-manager", "Installing GNOME Customization Tools", sudo=True)
    mark_changed()

def install_extra_utilities():
    if IS_MACOS:
        install_packages("ncdu", "Installing ncdu")
        run_cmd("brew install --cask vlc", "Installing VLC")
    else:
        install_packages("ncdu vlc ufw", "Installing ncdu, vlc & ufw")
        run_cmd("ufw --force enable", "Enabling UFW Firewall", sudo=True)
    mark_changed()

@dataclass(frozen=True)
class Component:
    id: str
    title: str
    func: Callable[[], None]
    default: bool = False
    linux_only: bool = False
    container: bool = True
    requires: tuple = ()
    implies: tuple = ()
    ubuntu_only: bool = False
    architectures: tuple = ()


# Registry order is install order. Zsh comes first so every later step can run
# in a zsh login shell and see PATH changes from earlier steps.
COMPONENTS = [
    Component("zsh", "Zsh, Oh My Zsh, Powerlevel10k", install_zsh, default=True),
    Component("base", "Base System Utilities & Updates", install_base, default=True),
    Component("build-essentials", "Build Essentials (Compilers & Libraries)", install_build_essentials, default=True),
    Component("uv", "Python 'uv' Setup", install_uv, default=True),
    Component("gh", "GitHub CLI", install_gh, default=True),
    Component("neovim", "Neovim & LazyVim", install_neovim, default=True),
    Component("node", "Node.js (NVM)", install_nvm),
    Component("flatpak-codecs", "Flatpak Setup & System Codecs", install_flatpak_codecs,
              linux_only=True, container=False, ubuntu_only=True),
    Component("tailscale", "Tailscale", install_tailscale, linux_only=True, container=False),
    Component("tailscale-exit-node", "Tailscale Exit Node Configuration", configure_tailscale_exit_node,
              linux_only=True, container=False, requires=("tailscale",), implies=("tailscale",)),
    Component("gemini", "Gemini CLI", install_gemini, requires=("node",), implies=("node",)),
    Component("nerd-fonts", "Nerd Fonts", install_fonts),
    Component("docker", "Docker Engine & Compose", install_docker, linux_only=True, container=False),
    Component("zsh-plugins", "Zsh Plugins (Autosuggestions & Syntax Highlighting)", install_zsh_plugins,
              requires=("zsh",), implies=("zsh",)),
    Component("nvidia-cuda", "NVIDIA Drivers & CUDA Toolkit", install_nvidia_cuda, linux_only=True,
              container=False, ubuntu_only=True, architectures=("x86_64",)),
    Component("steam", "Steam & Gaming Setup", install_steam, linux_only=True,
              container=False, architectures=("x86_64",)),
    Component("copilot-cli", "GitHub Copilot CLI", install_copilot_cli),
    Component("gnome-tools", "GNOME Customization Tools", install_gnome_tools, linux_only=True, container=False),
    Component("extra-utilities", "Extra Utilities (ncdu, vlc, UFW firewall)", install_extra_utilities, container=False),
    Component("bat", "Advanced CLI: bat (Syntax Cat)", install_bat),
    Component("fzf", "Advanced CLI: fzf (Fuzzy Finder)", install_fzf),
    Component("monitors", "Advanced CLI: htop & btop (Monitors)", install_monitors),
    Component("fastfetch", "Advanced CLI: fastfetch (System Info)", install_fastfetch),
]


def available_components(profile):
    return [c for c in COMPONENTS
            if not (IS_MACOS and c.linux_only) and (profile != "container" or c.container)
            and (LEGACY_HOST_COMPONENTS or c.container)
            and not (c.ubuntu_only and PLATFORM_INFO.get("distribution") == "debian")
            and (not c.architectures or PLATFORM_INFO.get("machine", platform.machine()) in c.architectures)]


def resolve_components(requested, available):
    """Turn requested IDs into registry-ordered components, or explain why not."""
    by_id = {c.id: c for c in COMPONENTS}
    available_ids = {c.id for c in available}
    wanted = set()
    errors = []
    for item in requested:
        if item == "default":
            wanted.update(c.id for c in available if c.default)
        elif item not in by_id:
            errors.append(f"unknown component '{item}'")
        elif item not in available_ids:
            errors.append(f"component '{item}' is not available for this platform/profile")
        else:
            wanted.add(item)
    pending = list(wanted)
    while pending:
        item = pending.pop()
        for dep in by_id[item].implies:
            if dep not in available_ids:
                errors.append(f"component '{item}' requires unavailable component '{dep}'")
            elif dep not in wanted:
                wanted.add(dep)
                pending.append(dep)
    return [c for c in available if c.id in wanted], errors


def run_components(components):
    """Run each component, isolating failures, and return report entries."""
    global _notes, _changed
    results = []
    status_by_id = {}
    startup_notes = []
    if components and not any(c.id == "zsh" for c in components) and Path(HOME, ".zshrc").is_file():
        _notes = startup_notes
        switch_to_zsh()
    for index, component in enumerate(components):
        entry = {"id": component.id, "title": component.title, "status": "ok",
                 "change": "unchanged", "message": "", "notes": [], "tools": []}
        results.append(entry)
        if index == 0:
            entry["notes"].extend(startup_notes)
        blocked = [dep for dep in component.requires if status_by_id.get(dep) in ("failed", "skipped")]
        if blocked:
            entry.update(status="skipped", message=f"requires {', '.join(blocked)}, which did not complete")
            status_by_id[component.id] = "skipped"
            console.print(f"[yellow]-[/yellow] Skipping {component.title}: {entry['message']}.")
            continue
        console.print(f"\n[bold]» {component.title}[/bold]")
        _notes = entry["notes"]
        _changed = False
        try:
            component.func()
            if component.id == "zsh":
                switch_to_zsh()
            entry["tools"] = inspect_tools(component.id)
            if any(tool["status"] == "failed" for tool in entry["tools"]):
                raise ComponentError("Installed tool could not be verified; see tools in report")
        except ComponentSkipped as error:
            entry.update(status="skipped", message=str(error))
        except ComponentError as error:
            entry.update(status="failed", message=str(error))
        except KeyboardInterrupt:
            entry.update(status="failed", message="interrupted",
                         change="changed" if _changed else "unknown")
            for rest in components[index + 1:]:
                results.append({"id": rest.id, "title": rest.title, "status": "skipped",
                                "change": "unchanged", "tools": [],
                                "message": "not run: setup was interrupted", "notes": []})
            raise SetupInterrupted(results)
        except Exception as error:
            entry.update(status="failed", message=f"{type(error).__name__}: {error}")
            traceback.print_exc()
        entry["change"] = ("changed" if _changed else
                           ("unknown" if entry["status"] == "failed" else "unchanged"))
        status_by_id[component.id] = entry["status"]
        if entry["status"] == "failed":
            console.print(f"[bold red]✗[/bold red] {component.title} failed; continuing with the rest.")
    return results


TOOL_COMMANDS = {
    "zsh": ("zsh",), "base": ("git", "python3", "rg"), "uv": ("uv",),
    "gh": ("gh",), "neovim": ("nvim",), "node": ("node", "npm"),
    "gemini": ("gemini",), "copilot-cli": ("copilot",), "fzf": ("fzf",),
    "bat": ("bat" if IS_MACOS else "batcat",), "monitors": ("htop", "btop"),
    "fastfetch": ("fastfetch",),
}


def inspect_tools(component_id):
    tools = []
    for name in TOOL_COMMANDS.get(component_id, ()):
        shell = ZSH_PATH or "/bin/bash"
        command = f'command -v {name} && {name} --version'
        env = zsh_env() if ZSH_PATH else user_env()
        env["PATH"] = f"{HOME}/.local/bin:{HOME}/.fzf/bin:{env.get('PATH', '')}"
        try:
            result = run_process(
                user_command([shell, *(["-l", "-i"] if ZSH_PATH else []), "-c", command]),
                env=env, cwd=HOME, stdin=subprocess.DEVNULL, capture_output=True,
                text=True, timeout=30,
            )
            lines = result.stdout.strip().splitlines()
            tools.append({"name": name, "status": "ok" if result.returncode == 0 else "failed",
                          "path": lines[0] if lines else None,
                          "version": lines[1][:200] if len(lines) > 1 else None})
            if result.returncode != 0:
                tools[-1]["message"] = result.stderr.strip()[:500] or f"Verification exited {result.returncode}"
        except (OSError, subprocess.TimeoutExpired) as error:
            tools.append({"name": name, "status": "failed", "path": None,
                          "version": None, "message": str(error)})
    return tools


class SetupInterrupted(Exception):
    def __init__(self, results):
        super().__init__("interrupted")
        self.results = results


def default_report_path():
    state = user_env().get("XDG_STATE_HOME") or os.path.join(HOME, ".local/state")
    return os.path.join(state, "dotfiles-bootstrap", "report.json")


def write_report(path, report):
    atomic_write(path, json.dumps(report, indent=2) + "\n", private=True)


def save_report(path, report):
    try:
        write_report(path, report)
    except (OSError, ComponentError) as error:
        console.print(f"[bold red]Error:[/bold red] Could not write report to {path}: {error}")
        return False
    console.print(f"Report saved to {path}")
    return True


def print_summary(results):
    icons = {"ok": "[green]✓[/green]", "failed": "[bold red]✗[/bold red]", "skipped": "[yellow]-[/yellow]"}
    console.print("\n[bold]Setup report[/bold]")
    for entry in results:
        detail = f" — {entry['message']}" if entry["message"] else ""
        console.print(f"  {icons[entry['status']]} {entry['id']}: {entry['title']}{detail}")
    notes = [note for entry in results for note in entry["notes"]]
    if notes:
        console.print("[bold]Follow-up actions[/bold]")
        for note in notes:
            console.print(f"  • {note}")


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Install shell and developer tools.")
    parser.add_argument("--noninteractive", action="store_true",
                        help="never prompt; install --components or the profile defaults")
    parser.add_argument("--profile", choices=("standalone", "container"),
                        help="container skips host upgrades, services, firewall, and GUI components")
    parser.add_argument("--components",
                        help="comma-separated component IDs; 'default' expands to the profile defaults")
    parser.add_argument("--report", help="JSON report path (default: target user's state directory)")
    parser.add_argument("--target-user", help="existing account receiving user tools and shell config")
    parser.add_argument("--target-home", help="existing home owned by --target-user")
    parser.add_argument("--allow-host-upgrade", action="store_true",
                        help="explicitly allow the standalone base component to upgrade the host")
    parser.add_argument("--change-shell", action="store_true", help="change the target user's login shell")
    parser.add_argument("--legacy-host-components", action="store_true",
                        help="offer legacy services/networking components; not allowed in containers")
    parser.add_argument("--command-timeout", type=int, default=900,
                        help="maximum seconds for unattended installer commands")
    parser.add_argument("--list-components", action="store_true",
                        help="print component IDs available here and exit")
    return parser.parse_args(argv)


def main(argv=None):
    global NONINTERACTIVE, PROFILE, ZSH_PATH, TARGET, ALLOW_HOST_UPGRADE, CHANGE_SHELL
    global LEGACY_HOST_COMPONENTS, COMMAND_TIMEOUT, PLATFORM_INFO
    args = parse_args(sys.argv[1:] if argv is None else argv)
    flag = env_flag("SETUP_NONINTERACTIVE")
    NONINTERACTIVE = args.noninteractive or flag
    legacy = args.profile is None and args.components is None and not args.noninteractive
    PROFILE = args.profile or "standalone"
    ALLOW_HOST_UPGRADE = PROFILE != "container" and (args.allow_host_upgrade or legacy)
    CHANGE_SHELL = PROFILE != "container" and (args.change_shell or legacy)
    LEGACY_HOST_COMPONENTS = legacy or args.legacy_host_components
    COMMAND_TIMEOUT = args.command_timeout
    ZSH_PATH = None
    TARGET = None
    try:
        if COMMAND_TIMEOUT <= 0:
            raise ValueError("--command-timeout must be positive")
        if PROFILE == "container" and (args.change_shell or args.allow_host_upgrade or args.legacy_host_components):
            raise ValueError("Container profile forbids login-shell changes, host upgrades and host components")
        PLATFORM_INFO = validate_platform()
        configure_target(args.target_user, args.target_home)
        if not args.report:
            args.report = default_report_path()
    except (ValueError, KeyError, OSError) as error:
        console.print(f"[bold red]Preflight failed:[/bold red] {error}")
        saved = save_report(args.report or default_report_path(),
                            {"schema_version": REPORT_SCHEMA_VERSION, "status": "failed",
                             "phase": "preflight", "message": str(error), "components": []})
        return 2 if saved else 1
    available = available_components(PROFILE)

    if args.list_components:
        for c in available:
            console.print(f"{c.id}\t{'default' if c.default else 'optional'}\t{c.title}")
        return 0

    console.print(Panel.fit("[bold blue]Shell Setup[/bold blue]", subtitle="Modern Hybrid Installer"))

    if args.components is not None:
        requested = [item.strip() for item in args.components.split(",") if item.strip()]
        components, errors = resolve_components(requested, available)
        if errors or not components:
            for error in errors or ["no components requested"]:
                console.print(f"[bold red]Error:[/bold red] {error}.")
            console.print("Run with --list-components to see valid IDs.")
            saved = save_report(args.report, {"schema_version": REPORT_SCHEMA_VERSION, "status": "failed",
                                             "phase": "preflight", "message": "; ".join(errors), "components": []})
            return 2 if saved else 1
    elif NONINTERACTIVE:
        components = [c for c in available if c.default]
        console.print(f"[cyan]Non-interactive mode: installing defaults ({len(components)} components).[/cyan]")
    else:
        selected = questionary.checkbox(
            "Select the components you want to install:",
            choices=[questionary.Choice(c.title, value=c.id, checked=c.default) for c in available],
        ).ask()

        if selected is None:
            console.print("[yellow]Installation cancelled.[/yellow]")
            return 0
        components, _ = resolve_components(selected, available)

    started = datetime.now(timezone.utc)
    interrupted = False
    try:
        results = run_components(components)
    except SetupInterrupted as stop:
        results, interrupted = stop.results, True

    failed = [entry for entry in results if entry["status"] == "failed"]
    report = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "tool": "dotfiles-bootstrap",
        "revision": os.environ.get("DOTFILES_BOOTSTRAP_REVISION") or None,
        "platform": PLATFORM_INFO,
        "target": {"user": USER, "home": HOME},
        "pins": PINS,
        "profile": PROFILE,
        "noninteractive": NONINTERACTIVE,
        "shell": "zsh" if ZSH_PATH else "bash",
        "started_at": started.isoformat(),
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "status": "interrupted" if interrupted else ("failed" if failed else "ok"),
        "components": results,
    }
    print_summary(results)
    if not save_report(args.report, report):
        return 1

    if interrupted:
        return 130
    if failed:
        console.print(Panel.fit(f"[bold red]Setup finished with {len(failed)} failed component(s).[/bold red]\n"
                                "Review the report above, fix the cause, and rerun the failed components."))
        return 1
    console.print(Panel.fit("[bold green]Setup Complete![/bold green]\nRestart your terminal or re-login for the default shell and font changes to take effect."))
    return 0

if __name__ == "__main__":
    sys.exit(main())

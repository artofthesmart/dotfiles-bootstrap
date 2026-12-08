"""Test setup commands without installing tools or UI dependencies."""
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import pty
import shlex
import shutil
import subprocess
import sys
import tempfile
import termios
import unittest
from unittest.mock import MagicMock, patch


ROOT = Path(__file__).resolve().parents[1]


def load_setup():
    spec = importlib.util.spec_from_file_location("dotfiles_setup", ROOT / "setup.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {
        "questionary": MagicMock(),
        "rich": MagicMock(),
        "rich.console": MagicMock(),
        "rich.panel": MagicMock(),
    }):
        spec.loader.exec_module(module)
    return module


def policy(**candidates):
    return "".join(
        f"{name}:\n  Installed: (none)\n  Candidate: {version}\n  Version table:\n"
        for name, version in candidates.items()
    )


class FlatpakCodecsTests(unittest.TestCase):
    def setUp(self):
        self.setup = load_setup()

    def install(self, apt_policy):
        result = subprocess.CompletedProcess([], 0, stdout=apt_policy, stderr="")
        with patch.object(self.setup.subprocess, "run", return_value=result) as probe:
            with patch.object(self.setup, "run_cmd") as commands:
                self.setup.install_flatpak_codecs()
        probe.assert_called_once_with(
            ["apt-cache", "policy", "7zip", "7zip-rar", "p7zip-full", "p7zip-rar"],
            check=True, capture_output=True, text=True,
            env=dict(os.environ, LC_ALL="C"),
        )
        self.assertEqual(commands.call_count, 2)
        install, flathub = commands.call_args_list
        self.assertEqual(install.args[1], "Installing Flatpak & Codecs")
        self.assertEqual(install.kwargs, {"sudo": True})
        self.assertEqual(flathub.args, (
            "flatpak remote-add --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo",
            "Adding Flathub Repo",
        ))
        self.assertEqual(flathub.kwargs, {"sudo": True})
        return shlex.split(install.args[0])

    def test_modern_rar_plugin_is_preferred(self):
        packages = self.install(policy(**{
            "7zip": "26.00-1", "7zip-rar": "26.00-1", "p7zip-full": "(none)", "p7zip-rar": "(none)",
        }))
        self.assertEqual(packages, [
            "apt-get", "install", "-y", "flatpak", "gnome-software-plugin-flatpak",
            "ubuntu-restricted-extras", "fonts-crosextra-caladea",
            "fonts-crosextra-carlito", "ffmpegthumbnailer", "unrar", "7zip", "7zip-rar",
        ])

    def test_older_release_uses_legacy_packages(self):
        packages = self.install(policy(**{
            "7zip": "(none)", "7zip-rar": "(none)", "p7zip-full": "16.02", "p7zip-rar": "16.02",
        }))
        self.assertEqual(packages[-2:], ["p7zip-full", "p7zip-rar"])

    def test_missing_rar_plugins_never_request_unavailable_packages(self):
        cases = {
            "no candidate": policy(**{
                "7zip": "26.00-1", "7zip-rar": "(none)", "p7zip-full": "16.02", "p7zip-rar": "(none)",
            }),
            "unknown packages omitted": policy(**{"7zip": "26.00-1", "p7zip-full": "16.02"}),
        }
        for name, apt_policy in cases.items():
            with self.subTest(name):
                packages = self.install(apt_policy)
                self.assertEqual(packages[-2:], ["unrar", "7zip"])
                self.assertNotIn("p7zip-rar", packages)
                self.assertNotIn("7zip-rar", packages)

    def test_partial_or_missing_archive_packages_are_not_requested(self):
        cases = [
            (policy(**{"7zip-rar": "1", "p7zip-full": "1"}), ["unrar", "p7zip-full"]),
            (policy(**{"p7zip-rar": "1"}), ["ffmpegthumbnailer", "unrar"]),
            ("", ["ffmpegthumbnailer", "unrar"]),
        ]
        for apt_policy, expected in cases:
            with self.subTest(policy=apt_policy):
                packages = self.install(apt_policy)
                self.assertEqual(packages[-2:], expected)
                self.assertNotIn("7zip-rar", packages)
                self.assertNotIn("p7zip-rar", packages)

    def test_apt_cache_failure_is_not_treated_as_legacy_release(self):
        with patch.object(self.setup.subprocess, "run", side_effect=subprocess.CalledProcessError(
            100, ["apt-cache", "policy"],
        )):
            with patch.object(self.setup, "run_cmd") as commands:
                with self.assertRaises(subprocess.CalledProcessError):
                    self.setup.install_flatpak_codecs()
        commands.assert_not_called()

    def test_install_failure_does_not_add_flathub_or_report_completion(self):
        results = [
            subprocess.CompletedProcess([], 0, stdout=policy(**{"7zip": "1", "7zip-rar": "1"})),
            subprocess.CompletedProcess([], 100),
        ]
        with patch.object(self.setup.subprocess, "run", return_value=results[0]) as probe, \
                patch.object(self.setup, "run_process", return_value=results[1]) as commands:
            with self.assertRaises(self.setup.ComponentError):
                self.setup.install_flatpak_codecs()
        self.assertEqual(commands.call_count + probe.call_count, 2)
        self.assertIn("apt-get install -y", commands.call_args.args[0][-1])
        self.assertTrue(any("failed!" in call.args[0]
                            for call in self.setup.console.print.call_args_list))


class FontInstallTests(unittest.TestCase):
    def setUp(self):
        self.setup = load_setup()

    def font_command(self, macos=False):
        with patch.object(self.setup, "IS_MACOS", macos), \
                patch.object(self.setup, "HOME", "/tmp/font user's home"), \
                patch.object(self.setup.os.path, "isfile", return_value=False), \
                patch.object(self.setup, "download") as download, \
                patch.object(self.setup, "run_cmd") as command:
            self.setup.install_fonts()
        self.assertIn("/releases/download/v3.5.1/RobotoMono.zip", download.call_args.args[0])
        self.assertEqual(download.call_args.args[2], self.setup.HASHES["fonts"])
        command.assert_called_once()
        return command.call_args.args[0]

    def run_font_command(self, command, fail=None):
        stubs = []
        for tool in ("mkdir", "unzip", "fc-cache"):
            status = 1 if tool == fail else 0
            stubs.append(
                f"{tool}() {{ printf '%s\\n' {shlex.quote(tool)} \"$@\"; return {status}; }}"
            )
        return subprocess.run(
            ["bash", "-c", "\n".join(stubs) + "\n" + command],
            capture_output=True, text=True,
        )

    def test_linux_installs_fonts_and_refreshes_cache(self):
        result = self.run_font_command(self.font_command())
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[:6], [
            "mkdir", "-p", "/tmp/font user's home/.local/share/fonts", "unzip", "-q", "-n"])
        self.assertTrue(lines[6].endswith("/RobotoMono.zip"))
        self.assertEqual(lines[7:], ["-d", "/tmp/font user's home/.local/share/fonts", "fc-cache", "-fv"])

    def test_macos_uses_library_fonts_without_refreshing_cache(self):
        result = self.run_font_command(self.font_command(macos=True))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines().count("/tmp/font user's home/Library/Fonts"), 2)
        self.assertNotIn("fc-cache", result.stdout)

    def test_failed_install_stops_subsequent_commands(self):
        tools = ["mkdir", "unzip", "fc-cache"]
        for index, tool in enumerate(tools):
            with self.subTest(tool=tool):
                result = self.run_font_command(self.font_command(), fail=tool)
                self.assertNotEqual(result.returncode, 0)
                invoked = [line for line in result.stdout.splitlines() if line in tools]
                self.assertEqual(invoked, tools[:index + 1])

    def test_existing_font_skips_install(self):
        with patch.object(self.setup.os.path, "isfile", return_value=True), \
                patch.object(self.setup, "run_cmd") as command:
            self.setup.install_fonts()
        command.assert_not_called()


class ComponentRunnerTests(unittest.TestCase):
    def setUp(self):
        self.setup = load_setup()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.report = Path(temp.name) / "state" / "report.json"
        self.calls = []
        for attribute, value in (("validate_platform", {}), ("configure_target", None),
                                 ("inspect_tools", [])):
            mock = patch.object(self.setup, attribute, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)

    def component(self, id, error=None, **options):
        def install():
            self.calls.append(id)
            if error:
                raise error
        return self.setup.Component(id, f"Title {id}", install, **options)

    def run_main(self, components, *args, env=None):
        with patch.object(self.setup, "COMPONENTS", components), \
                patch.dict(os.environ, env or {}, clear=False), \
                patch.object(self.setup, "switch_to_zsh"):
            code = self.setup.main(["--report", str(self.report), *args])
        return code

    def test_failure_is_isolated_and_reported(self):
        setup = self.setup
        components = [
            self.component("zsh", default=True),
            self.component("gh", setup.ComponentError("Installing GitHub CLI failed (exit 1)"), default=True),
            self.component("neovim", RuntimeError("boom"), default=True),
            self.component("plugins", default=True, requires=("gh",)),
            self.component("fzf", default=True),
        ]
        code = self.run_main(components, "--noninteractive")
        self.assertEqual(code, 1)
        self.assertEqual(self.calls, ["zsh", "gh", "neovim", "fzf"])
        report = json.loads(self.report.read_text())
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual({c["id"]: c["status"] for c in report["components"]}, {
            "zsh": "ok", "gh": "failed", "neovim": "failed", "plugins": "skipped", "fzf": "ok"})
        by_id = {c["id"]: c for c in report["components"]}
        self.assertIn("GitHub CLI failed", by_id["gh"]["message"])
        self.assertEqual(by_id["neovim"]["message"], "RuntimeError: boom")
        self.assertIn("requires gh", by_id["plugins"]["message"])

    def test_success_report_and_notes(self):
        setup = self.setup

        def noted():
            setup.add_note("Run copilot login.")
        components = [setup.Component("copilot-cli", "Copilot", noted, default=True),
                      self.component("skip", setup.ComponentSkipped("not on this arch"), default=True)]
        self.assertEqual(self.run_main(components, "--noninteractive"), 0)
        report = json.loads(self.report.read_text())
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["components"][0]["notes"], ["Run copilot login."])
        self.assertEqual(report["components"][1]["status"], "skipped")

    def test_zsh_runs_first_and_later_commands_use_zsh_login_shell(self):
        setup = self.setup
        ids = [c.id for c in setup.COMPONENTS]
        self.assertEqual(ids[0], "zsh")
        commands = []

        def later():
            setup.run_cmd("echo $PATH", "Using new PATH")
        components = [self.component("zsh", default=True),
                      setup.Component("later", "Later", later, default=True)]
        ok = subprocess.CompletedProcess([], 0)
        with patch.object(setup, "COMPONENTS", components), \
                patch.object(setup.shutil, "which", return_value="/bin/zsh"), \
                patch.object(setup, "run_process", side_effect=lambda *a, **k: commands.append((a, k)) or ok):
            code = setup.main(["--noninteractive", "--report", str(self.report)])
        self.assertEqual(code, 0)
        probe, command = commands
        self.assertEqual(probe[0][0], ["/bin/zsh", "-l", "-i", "+m", "-c", "true"])
        self.assertEqual(command[0][0], ["/bin/zsh", "-l", "-i", "+m", "-c",
                                        "unsetopt EQUALS; set -o pipefail; echo $PATH"])
        self.assertEqual(command[1]["stdin"], subprocess.DEVNULL)
        self.assertEqual(command[1]["env"]["DISABLE_AUTO_UPDATE"], "true")
        self.assertEqual(command[1]["env"]["POWERLEVEL9K_DISABLE_CONFIGURATION_WIZARD"], "true")
        self.assertEqual(json.loads(self.report.read_text())["shell"], "zsh")

    def test_broken_zsh_startup_keeps_bash_and_records_note(self):
        setup = self.setup
        with patch.object(setup.shutil, "which", return_value="/bin/zsh"), \
                patch.object(setup, "run_process", return_value=subprocess.CompletedProcess([], 1)):
            setup.switch_to_zsh()
        self.assertIsNone(setup.ZSH_PATH)

    def test_zsh_failure_keeps_bash(self):
        setup = self.setup
        components = [self.component("zsh", setup.ComponentError("no zsh"), default=True)]
        with patch.object(setup, "COMPONENTS", components), \
                patch.object(setup, "switch_to_zsh") as switch:
            self.assertEqual(setup.main(["--noninteractive", "--report", str(self.report)]), 1)
        switch.assert_not_called()

    def test_invalid_components_fail_before_anything_runs(self):
        components = [self.component("zsh", default=True),
                      self.component("docker", container=False)]
        for args in (["--components", "zsh,nope"], ["--profile", "container", "--components", "zsh,docker"],
                     ["--components", ","]):
            with self.subTest(args=args):
                self.assertEqual(self.run_main(components, "--noninteractive", *args), 2)
        self.assertEqual(self.calls, [])
        self.assertEqual(json.loads(self.report.read_text())["phase"], "preflight")

    def test_container_defaults_exclude_host_components_and_keep_order(self):
        setup = self.setup
        container = [c.id for c in setup.available_components("container") if c.default]
        self.assertEqual(container, ["zsh", "base", "build-essentials", "uv", "gh", "neovim"])
        excluded = {c.id for c in setup.COMPONENTS} - {c.id for c in setup.available_components("container")}
        self.assertTrue({"docker", "tailscale", "extra-utilities", "steam"} <= excluded)

    def test_explicit_components_follow_registry_order_and_implications(self):
        setup = self.setup
        components = [self.component("tailscale", linux_only=True),
                      self.component("exit-node", linux_only=True, requires=("tailscale",),
                                     implies=("tailscale",)),
                      self.component("fzf")]
        with patch.object(setup, "IS_MACOS", False):
            self.assertEqual(self.run_main(components, "--noninteractive", "--components", "fzf,exit-node"), 0)
        self.assertEqual(self.calls, ["tailscale", "exit-node", "fzf"])

    def test_interrupt_records_remaining_components(self):
        components = [self.component("zsh", KeyboardInterrupt(), default=True),
                      self.component("gh", default=True)]
        self.assertEqual(self.run_main(components, "--noninteractive"), 130)
        report = json.loads(self.report.read_text())
        self.assertEqual(report["status"], "interrupted")
        self.assertEqual([c["status"] for c in report["components"]], ["failed", "skipped"])
        self.assertEqual(self.calls, ["zsh"])

    def test_setup_noninteractive_is_strict(self):
        components = [self.component("zsh", default=True)]
        self.setup.questionary.checkbox.return_value.ask.return_value = None
        self.assertEqual(self.run_main(components, env={"SETUP_NONINTERACTIVE": "0"}), 0)
        self.setup.questionary.checkbox.assert_called_once()
        self.assertEqual(self.calls, [])
        with self.assertRaises(SystemExit) as error:
            self.run_main(components, env={"SETUP_NONINTERACTIVE": "maybe"})
        self.assertEqual(error.exception.code, 2)
        self.assertEqual(self.run_main(components, env={"SETUP_NONINTERACTIVE": "yes"}), 0)
        self.assertEqual(self.calls, ["zsh"])


class CommandRunnerTests(unittest.TestCase):
    def setUp(self):
        self.setup = load_setup()

    @unittest.skipUnless(shutil.which("zsh"), "zsh required for terminal regression")
    def test_interactive_zsh_preserves_terminal_ownership(self):
        code = """
import os
import shutil
import sys
from pathlib import Path
from test_setup import load_setup

setup = load_setup()
setup.HOME = sys.argv[1]
setup.ZSH_PATH = shutil.which("zsh")
Path(setup.HOME, ".zshrc").write_text("export BOOTSTRAP_TEST_PATH=loaded\\n")
assert sys.stdin.isatty()
assert os.tcgetpgrp(0) == os.getpgrp()
for _ in range(2):
    setup.run_cmd("sh -c 'test \\"$BOOTSTRAP_TEST_PATH\\" = loaded'")
    assert os.tcgetpgrp(0) == os.getpgrp(), "zsh took foreground terminal ownership"
"""
        master, slave = pty.openpty()
        try:
            with tempfile.TemporaryDirectory() as home:
                result = subprocess.run(
                    [sys.executable, "-c", code, home],
                    cwd=ROOT / "tests", stdin=slave, capture_output=True, text=True,
                    start_new_session=True,
                    preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0),
                    timeout=10,
                )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        finally:
            os.close(slave)
            os.close(master)

    def sudo_call(self, uid=1000, noninteractive=True):
        self.setup.NONINTERACTIVE = noninteractive
        with patch.object(self.setup.os, "geteuid", return_value=uid), \
                patch.object(self.setup, "run_process",
                             return_value=subprocess.CompletedProcess([], 0)) as run:
            self.setup.run_cmd("apt-get install -y zsh", sudo=True)
        return run.call_args

    def test_noninteractive_sudo_never_prompts(self):
        call = self.sudo_call()
        self.assertEqual(call.args[0][:4], ["sudo", "-n", "/bin/bash", "-c"])
        self.assertIn("DEBIAN_FRONTEND=noninteractive", call.args[0][-1])
        self.assertEqual(call.kwargs["stdin"], subprocess.DEVNULL)

    def test_root_does_not_need_sudo(self):
        call = self.sudo_call(uid=0, noninteractive=False)
        self.assertEqual(call.args[0], ["/bin/bash", "-c", "set -o pipefail; apt-get install -y zsh"])
        self.assertIsNone(call.kwargs["stdin"])

    def test_failure_raises_component_error(self):
        with patch.object(self.setup, "run_process", return_value=subprocess.CompletedProcess([], 3)):
            with self.assertRaises(self.setup.ComponentError) as error:
                self.setup.run_cmd("false", "Doing thing")
        self.assertIn("Doing thing failed (exit 3)", str(error.exception))

    def test_user_bin_is_available_to_new_shells(self):
        bashrc = "case $- in\n    *i*) ;;\n      *) return;;\n esac\n"
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            (home / ".bashrc").write_text(bashrc)
            (home / ".local/bin").mkdir(parents=True)
            tool = home / ".local/bin/copilot"
            tool.write_text("#!/bin/sh\necho copilot-ok\n")
            tool.chmod(0o755)
            with patch.object(self.setup, "HOME", str(home)):
                self.setup.ensure_user_bin_on_path()
                self.setup.ensure_user_bin_on_path()
            self.assertTrue((home / ".bashrc").read_text().endswith(bashrc))
            shells = [["bash", "-lc"], ["bash", "-c", '. "$HOME/.bashrc"; "$0"'], ["sh", "-lc"]]
            if shutil.which("zsh"):
                shells.append(["zsh", "-c"])
            for shell in shells:
                with self.subTest(shell=shell[0]):
                    script = shell[2] if len(shell) > 2 else 'copilot; printf "%s\\n" "$PATH"'
                    command = "copilot" if len(shell) > 2 else ""
                    result = subprocess.run(
                        ["env", "-i", f"HOME={home}", "PATH=/usr/bin:/bin", shell[0], shell[1], script,
                         *([command] if command else [])],
                        capture_output=True, text=True, timeout=10,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("copilot-ok", result.stdout)
                    if not command:
                        self.assertEqual(result.stdout.count(f"{home}/.local/bin"), 1)

    def test_append_line_once_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / ".zshrc"
            path.write_text("existing")
            self.assertTrue(self.setup.append_line_once(str(path), "alias bat='batcat'"))
            self.assertFalse(self.setup.append_line_once(str(path), "alias bat='batcat'"))
            self.assertEqual(path.read_text().count("alias bat='batcat'"), 1)
            self.assertTrue(path.read_text().startswith("existing\n"))
            self.assertIn("# >>> dotfiles-bootstrap managed environment >>>", path.read_text())


if __name__ == "__main__":
    unittest.main()

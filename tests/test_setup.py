"""Test setup commands without installing tools or UI dependencies."""
import importlib.util
import os
from pathlib import Path
import shlex
import subprocess
import sys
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
        with patch.object(self.setup.subprocess, "run", side_effect=results) as commands:
            with self.assertRaises(SystemExit) as error:
                self.setup.install_flatpak_codecs()
        self.assertEqual(error.exception.code, 1)
        self.assertEqual(commands.call_count, 2)
        self.assertIn("apt-get install -y", commands.call_args.args[0])
        self.assertTrue(any("failed!" in call.args[0]
                            for call in self.setup.console.print.call_args_list))


class FontInstallTests(unittest.TestCase):
    def setUp(self):
        self.setup = load_setup()

    def font_command(self, macos=False):
        with patch.object(self.setup, "IS_MACOS", macos), \
                patch.object(self.setup, "HOME", "/tmp/font user's home"), \
                patch.object(self.setup.os.path, "isfile", return_value=False), \
                patch.object(self.setup, "run_cmd") as command:
            self.setup.install_fonts()
        command.assert_called_once()
        return command.call_args.args[0]

    def run_font_command(self, command, fail=None):
        stubs = []
        for tool in ("mkdir", "curl", "unzip", "rm", "fc-cache"):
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
        self.assertEqual(result.stdout.splitlines(), [
            "mkdir", "-p", "/tmp/font user's home/.local/share/fonts",
            "curl", "-fsSL", "-o", "/tmp/RobotoMono.zip",
            "https://github.com/ryanoasis/nerd-fonts/releases/latest/download/RobotoMono.zip",
            "unzip", "-q", "-o", "/tmp/RobotoMono.zip", "-d",
            "/tmp/font user's home/.local/share/fonts",
            "rm", "/tmp/RobotoMono.zip", "fc-cache", "-fv",
        ])

    def test_macos_uses_library_fonts_without_refreshing_cache(self):
        result = self.run_font_command(self.font_command(macos=True))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines().count("/tmp/font user's home/Library/Fonts"), 2)
        self.assertNotIn("fc-cache", result.stdout)

    def test_failed_install_stops_subsequent_commands(self):
        tools = ["mkdir", "curl", "unzip", "rm", "fc-cache"]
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


if __name__ == "__main__":
    unittest.main()

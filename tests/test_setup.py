"""Test setup package selection without installing tools or UI dependencies."""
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


class FlatpakCodecsTests(unittest.TestCase):
    def setUp(self):
        self.setup = load_setup()

    def install(self, policy):
        result = subprocess.CompletedProcess(
            ["apt-cache", "policy", "7zip-rar"], 0, stdout=policy, stderr="",
        )
        with patch.object(self.setup.subprocess, "run", return_value=result) as probe:
            with patch.object(self.setup, "run_cmd") as commands:
                self.setup.install_flatpak_codecs()
        probe.assert_called_once_with(
            ["apt-cache", "policy", "7zip-rar"],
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

    def test_ubuntu_2604_uses_modern_packages(self):
        packages = self.install(
            "7zip-rar:\n  Installed: (none)\n  Candidate: 26.00-1\n"
            "  Version table:\n     26.00-1 500\n"
        )
        self.assertEqual(packages, [
            "apt-get", "install", "-y", "flatpak", "gnome-software-plugin-flatpak",
            "ubuntu-restricted-extras", "fonts-crosextra-caladea",
            "fonts-crosextra-carlito", "ffmpegthumbnailer", "unrar", "7zip", "7zip-rar",
        ])

    def test_older_release_uses_legacy_packages(self):
        for policy in ("", "7zip-rar:\n  Installed: (none)\n  Candidate: (none)\n"):
            with self.subTest(policy=policy):
                packages = self.install(policy)
                self.assertEqual(packages[-2:], ["p7zip-full", "p7zip-rar"])
                self.assertNotIn("7zip-rar", packages)

    def test_apt_cache_failure_is_not_treated_as_legacy_release(self):
        with patch.object(self.setup.subprocess, "run", side_effect=subprocess.CalledProcessError(
            100, ["apt-cache", "policy", "7zip-rar"],
        )):
            with patch.object(self.setup, "run_cmd") as commands:
                with self.assertRaises(subprocess.CalledProcessError):
                    self.setup.install_flatpak_codecs()
        commands.assert_not_called()

    def test_install_failure_does_not_add_flathub_or_report_completion(self):
        results = [
            subprocess.CompletedProcess([], 0, stdout="7zip-rar:\n  Candidate: 26.00-1\n"),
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


if __name__ == "__main__":
    unittest.main()

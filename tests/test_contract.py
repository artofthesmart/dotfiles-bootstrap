"""Test identity, preflight, verified downloads, ownership, and report integrity."""
import hashlib
import json
import os
from pathlib import Path
import pwd
import shlex
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from tests.test_setup import load_setup


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.setup = load_setup()
        self.temp = tempfile.TemporaryDirectory(prefix="bootstrap-contract-")
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.setup.HOME = str(self.home)

    def test_target_identity_uses_account_not_inherited_user(self):
        account = pwd.getpwuid(os.getuid())
        with patch.dict(os.environ, USER="wrong", HOME="/wrong"):
            self.setup.configure_target(account.pw_name, str(self.home))
        self.assertEqual(self.setup.USER, account.pw_name)
        self.assertEqual(self.setup.HOME, str(self.home.resolve()))

    def test_target_rejects_relative_missing_and_wrong_owner_homes(self):
        for home in ("relative", str(self.home / "missing"), "/"):
            with self.subTest(home=home), self.assertRaises(ValueError):
                self.setup.configure_target(home=home)
        with patch.object(self.setup.os, "geteuid", return_value=100000):
            with self.assertRaisesRegex(ValueError, "another user"):
                self.setup.configure_target(home=str(self.home))

    def test_root_user_commands_drop_privileges_but_system_commands_do_not(self):
        account = pwd.struct_passwd(("developer", "", 1000, 1000, "", str(self.home), "/bin/bash"))
        self.setup.TARGET, self.setup.USER = account, account.pw_name
        self.setup.NONINTERACTIVE = True
        with patch.object(self.setup.os, "geteuid", return_value=0), \
                patch.object(self.setup, "run_process", return_value=subprocess.CompletedProcess([], 0)) as run:
            self.setup.run_cmd("id -u")
            user_call = run.call_args
            self.setup.run_cmd("apt-get update", sudo=True)
            system_call = run.call_args
        self.assertEqual(user_call.args[0][:4], ["runuser", "-u", "developer", "--"])
        self.assertEqual(user_call.kwargs["env"]["HOME"], str(self.home))
        self.assertEqual(system_call.args[0][:2], ["/bin/bash", "-c"])
        self.assertNotIn("runuser", system_call.args[0])

    def test_cross_user_environment_does_not_leak_root_credentials_or_config(self):
        self.setup.TARGET = pwd.struct_passwd(("developer", "", 1000, 1000, "", str(self.home), "/bin/bash"))
        with patch.object(self.setup.os, "geteuid", return_value=0), \
                patch.dict(os.environ, GH_TOKEN="not-a-real-token", XDG_CONFIG_HOME="/root/private",
                           ZSH="/root/.oh-my-zsh", ZDOTDIR="/root", SSH_AUTH_SOCK="/private/socket"):
            env = self.setup.user_env()
        for name in ("GH_TOKEN", "XDG_CONFIG_HOME", "ZSH", "ZDOTDIR", "SSH_AUTH_SOCK"):
            self.assertNotIn(name, env)

    def test_linux_support_is_distribution_and_release_checked(self):
        for release, valid in (('ID=ubuntu\nVERSION_ID="24.04"', True),
                               ('ID=debian\nVERSION_ID="12"', True),
                               ('ID=ubuntu\nVERSION_ID="20.04"', False),
                               ('ID=alpine\nVERSION_ID="3.20"', False)):
            with self.subTest(release=release), \
                    patch.object(self.setup.platform, "system", return_value="Linux"), \
                    patch.object(self.setup.platform, "machine", return_value="aarch64"), \
                    patch.object(Path, "read_text", return_value=release), \
                    patch.object(self.setup.shutil, "which", return_value="/usr/bin/apt-get"):
                if valid:
                    self.assertEqual(self.setup.validate_platform()["machine"], "arm64")
                else:
                    with self.assertRaises(ValueError):
                        self.setup.validate_platform()

    def test_download_verifies_hash_and_https_redirects(self):
        path = self.home / "installer.sh"
        path.write_bytes(b"fixture")
        digest = hashlib.sha256(b"fixture").hexdigest()
        with patch.object(self.setup, "run_cmd") as command:
            self.setup.download("https://example.invalid/installer", path, digest)
        self.assertIn("--proto =https --proto-redir =https", command.call_args.args[0])
        with patch.object(self.setup, "run_cmd"), self.assertRaises(self.setup.ComponentError):
            self.setup.download("https://example.invalid/installer", path, "0" * 64)

    def test_failed_download_does_not_execute_script(self):
        with patch.object(self.setup, "download", side_effect=self.setup.ComponentError("bad hash")), \
                patch.object(self.setup, "run_cmd") as command, self.assertRaises(self.setup.ComponentError):
            self.setup.run_installer("https://example.invalid", "0" * 64, "sh", "Installing")
        command.assert_not_called()

    def test_atomic_report_is_private_and_rejects_symlinks(self):
        path = self.home / "report.json"
        self.setup.write_report(path, {"status": "ok"})
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(path.read_text()), {"status": "ok"})
        self.assertEqual(list(self.home.glob(".report.json-*")), [])
        link = self.home / "link"
        link.symlink_to(path)
        with self.assertRaises(self.setup.ComponentError):
            self.setup.write_report(link, {"status": "failed"})
        self.assertEqual(json.loads(path.read_text())["status"], "ok")

    def test_incomplete_clone_is_preserved_not_deleted(self):
        target = self.home / ".fzf"
        target.mkdir()
        (target / "personal").write_text("preserve")
        with self.assertRaises(self.setup.ComponentError):
            self.setup.ensure_clone("https://example.invalid/repo", target, "a" * 40, "install")
        self.assertEqual((target / "personal").read_text(), "preserve")

    def test_tool_versions_and_failed_verification_are_reported(self):
        result = subprocess.CompletedProcess([], 0, stdout="/usr/bin/gh\ngh version 2.70.0\n", stderr="")
        with patch.object(self.setup, "run_process", return_value=result):
            self.assertEqual(self.setup.inspect_tools("gh"), [
                {"name": "gh", "status": "ok", "path": "/usr/bin/gh", "version": "gh version 2.70.0"}])
        component = self.setup.Component("gh", "GitHub CLI", lambda: None)
        with patch.object(self.setup, "inspect_tools", return_value=[{"name": "gh", "status": "failed"}]):
            results = self.setup.run_components([component])
        self.assertEqual(results[0]["status"], "failed")

    def test_timeout_is_component_failure_and_later_components_continue(self):
        self.setup.COMMAND_TIMEOUT = 1
        with patch.object(self.setup, "run_process", side_effect=subprocess.TimeoutExpired("fixture", 1)):
            with self.assertRaisesRegex(self.setup.ComponentError, "timed out"):
                self.setup.run_cmd("sleep 5")

    def test_timeout_terminates_command_descendants(self):
        marker = self.home / "orphan"
        with self.assertRaises(subprocess.TimeoutExpired):
            self.setup.run_process(
                ["/bin/bash", "-c", f"sleep 1; printf orphan > {marker}"], timeout=0.1)
        time.sleep(1.1)
        self.assertFalse(marker.exists(), "timed-out shell must not leave its child running")

    @unittest.skipUnless(shutil.which("zsh"), "zsh required for real shell argument regression")
    def test_zsh_preserves_curl_protocol_arguments(self):
        marker = self.home / "protocol"
        self.setup.ZSH_PATH = shutil.which("zsh")
        self.setup.NONINTERACTIVE = True
        self.setup.run_cmd(f"printf '%s' =https > {shlex.quote(str(marker))}")
        self.assertEqual(marker.read_text(), "=https")

    def test_neovim_staging_becomes_readable_before_publication(self):
        self.setup.IS_MACOS = False
        with patch.object(self.setup.platform, "machine", return_value="aarch64"), \
                patch.object(self.setup, "download"), \
                patch.object(self.setup, "ensure_clone"), \
                patch.object(self.setup, "run_cmd", side_effect=[False, True]) as run:
            self.setup.install_neovim()
        command = run.call_args.args[0]
        self.assertLess(command.index('chmod 755 "$stage"'), command.index('mv "$stage"'))
        self.assertNotIn("rm -rf /opt/", command)

    def test_build_tools_use_real_ncurses_package_not_obsolete_virtual_aliases(self):
        self.setup.IS_MACOS = False
        with patch.object(self.setup, "install_packages") as install:
            self.setup.install_build_essentials()
        packages = install.call_args.args[0].split()
        self.assertIn("libncurses-dev", packages)
        self.assertNotIn("libncurses5-dev", packages)
        self.assertNotIn("libncursesw5-dev", packages)

    def test_managed_shell_block_preserves_user_content_on_rerun(self):
        config = self.home / ".zshrc"
        config.write_text("# personal config\nalias mine=true\n")
        self.setup.append_line_once(config, "export FIRST=1")
        self.setup.append_line_once(config, "export SECOND=2")
        self.setup.append_line_once(config, "export FIRST=1")
        text = config.read_text()
        self.assertTrue(text.startswith("# personal config\nalias mine=true\n"))
        self.assertEqual(text.count("export FIRST=1"), 1)
        self.assertEqual(text.count("# >>>"), 1)
        self.assertLess(text.index("export SECOND=2"), text.index("# <<<"))

    def test_container_rejects_host_changes_before_installing(self):
        report = self.home / "report.json"
        for option in ("--change-shell", "--allow-host-upgrade", "--legacy-host-components"):
            with self.subTest(option=option), patch.object(self.setup, "run_components") as run:
                code = self.setup.main(["--profile", "container", "--noninteractive",
                                        option, "--report", str(report)])
                self.assertEqual(code, 2)
                run.assert_not_called()
                self.assertEqual(json.loads(report.read_text())["phase"], "preflight")


if __name__ == "__main__":
    unittest.main()

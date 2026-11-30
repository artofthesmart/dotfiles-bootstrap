"""Exercise the full bootstrap with isolated command stubs, never installing tools."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
STUB = r'''
import json
import os
from pathlib import Path
import sys

name = Path(sys.argv[0]).name
args = sys.argv[1:]
with open(os.environ["CALL_LOG"], "a") as log:
    log.write(json.dumps([name] + args) + "\n")
if name == "uname":
    print(os.environ["TEST_PLATFORM"])
elif name == "python3":
    if args[:2] != ["-m", "venv"]:
        sys.exit("Unexpected Python command")
    python = Path(args[2]) / "bin/python"
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_text(Path(__file__).read_text())
    python.chmod(0o755)
elif name == "uv":
    sys.exit(int(os.environ.get("UV_EXIT", "0")))
elif name == "python":
    if args[:2] == ["-m", "pip"]:
        sys.exit(int(os.environ.get("PIP_EXIT", "0")))
    if args and Path(args[0]).is_absolute():
        print("SETUP_CONTENT=" + Path(args[0]).read_text().strip())
    sys.exit(int(os.environ.get("SETUP_EXIT", "0")))
elif name == "curl":
    if os.environ.get("ALLOW_CURL") != "1":
        sys.exit("Unexpected network request")
    if "-o" in args:
        Path(args[args.index("-o") + 1]).write_text("# Downloaded fixture.\n")
    elif os.environ.get("API_FAIL") == "1":
        sys.exit(22)
    else:
        sys.stdout.write("a" * 40)
'''


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="bootstrap test ")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        for name in ("uname", "python3", "uv", "brew", "apt-get", "sudo", "zsh", "chsh", "curl"):
            command = self.bin / name
            command.write_text(f"#!{sys.executable}\n" + STUB)
            command.chmod(0o755)
        shutil.copy(ROOT / "bootstrap.sh", self.base)
        (self.base / "setup.py").write_text("# Fixture: do not run real setup.\n")
        subprocess.run(["git", "init", "-q", str(self.base)], check=True)
        subprocess.run(["git", "-C", str(self.base), "add", "bootstrap.sh", "setup.py"], check=True)
        self.log = self.base / "calls.jsonl"
        self.env = dict(os.environ, HOME=str(self.base), XDG_CACHE_HOME=str(self.base / "cache"),
                        PATH=f"{self.bin}:/usr/bin:/bin", SHELL=str(self.bin / "zsh"),
                        BOOTSTRAP_AUTO="1", CALL_LOG=str(self.log), TEST_PLATFORM="Darwin",
                        UV_EXIT="0", PIP_EXIT="0", SETUP_EXIT="0")

    def run_bootstrap(self, **overrides):
        result = subprocess.run(["bash", "./bootstrap.sh"], cwd=self.base,
                                env=dict(self.env, **overrides), text=True,
                                capture_output=True, timeout=10)
        self.calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        return result

    def test_uv_success_uses_isolated_python_without_pip_or_uv_run(self):
        result = self.run_bootstrap()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        venv = self.base / "cache/dotfiles-bootstrap/venv"
        self.assertIn(["brew", "install", "git", "python"], self.calls)
        self.assertIn(["python3", "-m", "venv", str(venv)], self.calls)
        self.assertIn(["uv", "pip", "install", "--python", str(venv / "bin/python"),
                       "rich", "questionary"], self.calls)
        self.assertEqual([call for call in self.calls if call[0] == "python"],
                         [["python", "setup.py"]])
        self.assertNotIn("Retrying", result.stdout)

    def test_uv_connection_failure_falls_back_to_pip_then_launches_once(self):
        result = self.run_bootstrap(UV_EXIT="1")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("WARNING: uv could not install", result.stdout)
        self.assertEqual([call for call in self.calls if call[0] == "python"], [
            ["python", "-m", "pip", "install", "rich", "questionary"],
            ["python", "setup.py"],
        ])

    def test_both_downloaders_failing_never_launches_wizard(self):
        result = self.run_bootstrap(UV_EXIT="1", PIP_EXIT="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn(["python", "setup.py"], self.calls)
        self.assertNotIn("Launching modern hybrid setup", result.stdout)
        self.assertIn("Both uv and pip failed", result.stdout)
        self.assertIn("files.pythonhosted.org", result.stdout)

    def test_wizard_failure_is_not_retried_as_dependency_failure(self):
        result = self.run_bootstrap(SETUP_EXIT="7")
        self.assertEqual(result.returncode, 7)
        self.assertEqual([call for call in self.calls if call[0] == "python"],
                         [["python", "setup.py"]])
        self.assertNotIn("Retrying", result.stdout)

    def test_linux_keeps_apt_path_and_supports_dependency_recovery(self):
        result = self.run_bootstrap(TEST_PLATFORM="Linux", UV_EXIT="1")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(["sudo", "apt-get", "update", "-y"], self.calls)
        self.assertFalse(any(call[0] == "brew" for call in self.calls))
        self.assertIn(["python", "-m", "pip", "install", "rich", "questionary"], self.calls)
        self.assertIn(["python", "setup.py"], self.calls)

    def run_standalone(self, **overrides):
        # A downloaded bootstrap.sh next to leftover setup.py files from earlier runs.
        script_dir = self.base / "downloads dir"
        script_dir.mkdir()
        shutil.move(self.base / "bootstrap.sh", script_dir / "bootstrap.sh")
        stale = "# Stale setup.py from an earlier run.\n"
        for leftover in (script_dir / "setup.py", self.base / "setup.py",
                         self.base / "cache/dotfiles-bootstrap/setup.py"):
            leftover.parent.mkdir(parents=True, exist_ok=True)
            leftover.write_text(stale)
        tmp = self.base / "tmp"
        tmp.mkdir()
        result = subprocess.run(["bash", str(script_dir / "bootstrap.sh")], cwd=self.base,
                                env=dict(self.env, ALLOW_CURL="1", TMPDIR=str(tmp), **overrides),
                                text=True, capture_output=True, timeout=10)
        self.calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertIn("SETUP_CONTENT=# Downloaded fixture.", result.stdout)
        self.assertNotIn("Stale", result.stdout)
        setup_runs = [call for call in self.calls if call[0] == "python" and call[1:2] != ["-m"]]
        self.assertEqual(len(setup_runs), 1)
        self.assertTrue(Path(setup_runs[0][1]).is_relative_to(tmp))
        self.assertEqual(list(tmp.iterdir()), [], "downloaded setup.py was not cleaned up")
        return result, [call for call in self.calls if call[0] == "curl"]

    def test_standalone_bootstrap_always_downloads_setup_pinned_to_latest_commit(self):
        result, curls = self.run_standalone()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("https://api.github.com/repos/artofthesmart/dotfiles-bootstrap/commits/main",
                      curls[0])
        self.assertIn("https://raw.githubusercontent.com/artofthesmart/dotfiles-bootstrap/"
                      + "a" * 40 + "/setup.py", curls[1])

    def test_standalone_falls_back_to_main_when_commit_lookup_fails(self):
        result, curls = self.run_standalone(API_FAIL="1")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("WARNING: Could not resolve the latest commit", result.stdout)
        self.assertIn("https://raw.githubusercontent.com/artofthesmart/dotfiles-bootstrap/main/setup.py",
                      curls[1])

    def test_standalone_setup_failure_still_cleans_up_and_propagates_status(self):
        result, _ = self.run_standalone(SETUP_EXIT="7")
        self.assertEqual(result.returncode, 7)


if __name__ == "__main__":
    unittest.main()

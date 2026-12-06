"""Acceptance checks inside disposable Debian/Ubuntu images, never on a host."""
import json
import os
from pathlib import Path
import pwd
import subprocess

home = Path("/home/developer")
account = pwd.getpwnam("developer")
report = json.loads((home / "report.json").read_text())
first = json.loads((home / "first-report.json").read_text())
assert first["status"] == report["status"] == "ok", (first, report)
assert report["shell"] == "zsh"
assert account.pw_shell == "/bin/bash", "container setup must not change the login shell"
assert not Path("/usr/bin/sudo").exists(), "acceptance must exercise root without sudo"
assert all(entry["change"] == "unchanged" for entry in report["components"]), report
assert all(tool["status"] == "ok" and tool["version"]
           for entry in report["components"] for tool in entry["tools"]), report
for path in home.rglob("*"):
    assert path.lstat().st_uid == account.pw_uid, (
        f"Wrong owner: {path}; descendants: "
        f"{[(str(child.relative_to(home)), child.lstat().st_uid) for child in path.rglob('*')]}"
    )
subprocess.run(
    ["runuser", "-u", "developer", "--", "env", f"HOME={home}",
     "DISABLE_AUTO_UPDATE=true", "ZSH_DISABLE_COMPFIX=true",
     "POWERLEVEL9K_DISABLE_CONFIGURATION_WIZARD=true", "zsh", "-lic",
     "set -e; command -v uv gh nvim fzf; uv --version; gh --version; nvim --version; fzf --version"],
    stdin=subprocess.DEVNULL, check=True, timeout=30,
)
assert report["target"] == {"user": "developer", "home": str(home)}
assert os.stat(home / "report.json").st_mode & 0o777 == 0o600
print("Root/nonroot identity, ownership, zsh PATH, repeatability, and reports verified.")

# Bootstrap contract and failure isolation

- Date: 2026-12-06, Pacific time
- Session: baf43568-0fb0-421a-bdec-a2911c3c841d
- Outcome: Implemented reusable shell/tool setup and validated standalone/container paths.
- References: Implementation PR #21; personal configuration and GitHub authentication feature request #20.

## Summary

Added explicit profiles, component selection, destination account/home,
permission flags for host upgrades and login-shell changes, and private atomic
JSON reporting. Component errors no longer stop independent work; dependent
components are skipped and interruption/timeout handling records failure.
Zsh is prioritized and later user commands load fresh login-shell environments.
Root package operations remain separate from target-user installers.

Improved platform/release validation, repeatability, managed shell configuration,
preservation of incomplete installs, source pins and download checksums. Added
regressions, real container acceptance, CI, and ownership-boundary documentation.

## Decisions

Dotfiles-bootstrap owns shell/tools; fleet owns machine/services/networking;
copilot-local owns launcher/provider behavior. Compatibility launcher and fleet
guide files remain until the other repositories supply replacements. No other
repository was changed and no fleet services were deployed. Personal skills,
configuration, and authentication were requested as a feature issue rather than
implemented here. Explicit automation is safer than the preserved legacy wizard.
Package repositories and some upstream installer internals remain non-hermetic.

## Verification and follow-up

Debian 12 and Ubuntu 22.04/24.04 ARM64 acceptance passed, including nonroot file
ownership, unchanged default reruns, tool metadata, and zsh PATH. Debian x86_64
acceptance passed under Docker emulation; Node/Gemini reruns also passed.
The full Linux suite passed: 93 tests, five Windows-only skips. Targeted macOS
tests, isolated-home reruns, Ruff correctness checks, and ShellCheck passed.
Two existing Linux hardware fixtures still fail when run directly on macOS;
their Linux runs pass. Native Windows and legacy service deployment were not
exercised. Docker Desktop was started with approval and remains running.
GitHub Actions passed all unit, Debian/Ubuntu container, and Node acceptance
jobs for the published implementation. Known test logs, lint cache, and the
throwaway home were removed after verification; the remote branch preserves
the implementation and this history. The open PR remains the review handoff.

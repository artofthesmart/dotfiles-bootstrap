# Installer tests

Standard-library unit tests stub installer commands and isolate temporary homes.
They must never install software or change the invoking account.

```sh
python3 -m unittest discover -s tests -p 'test_*.py'
```

`container/` contains real Debian/Ubuntu acceptance checks in disposable images.
Local AI tests cover the independent desktop wizards; native GPU, app, and
Windows behavior still requires platform-specific acceptance.

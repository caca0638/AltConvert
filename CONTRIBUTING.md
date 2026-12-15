# Contributing to AltConvert

Thank you for your interest in contributing to **AltConvert**!

## Development Setup (Windows 10/11)

Requirements: Python 3.11+ and [`uv`](https://docs.astral.sh/uv/).

```powershell
git clone https://github.com/caca0638/AltConvert.git
cd AltConvert
uv sync --extra dev
uv run python main.py
```

## Quality Checks

Before opening a Pull Request, please ensure all checks pass:

```powershell
uv run ruff check .
uv run mypy altconvert main.py
uv run pytest -v
```

## Translations (i18n)

AltConvert ships with **Turkish (`tr`)**, **English (`en`)**, and **Spanish (`es`)** locales under `altconvert/locales/`.
When adding a UI string:

1. Add the key to `altconvert/locales/en.json`, `tr.json`, and `es.json`.
2. Run `uv run pytest tests/test_release_readiness.py -v` to verify key parity across all locales.

## Pull Request Guidelines

- Keep PRs focused on a single bug fix or feature.
- Add or update unit/integration tests covering your changes.
- Avoid introducing hardcoded local machine paths or secrets.
- By contributing, you agree that your contributions will be licensed under the project's **AGPL-3.0-or-later** license.

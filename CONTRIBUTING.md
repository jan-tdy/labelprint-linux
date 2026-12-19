# Contributing

Thank you for your interest in contributing to NiimBlue Linux!

This is a Linux-only fork of [MultiMote/niimblue](https://github.com/MultiMote/niimblue). Changes to the label editor
itself that are not Linux-specific are best sent upstream first; they can be merged into this fork afterwards.

## Key points

- Open pull requests against `main` of this repository.

- Do not submit "Monster" pull requests. They are very difficult to review. Instead, please break down your changes into smaller, focused pull requests.

- Do not submit "format all files" pull requests.

- Add a short `CHANGELOG.md` entry if the change affects the user experience (refactoring, for example, doesn't need to be added).

- Run `npm run sv-check` and `npm run lint` before submitting a pull request.

- AI generated code is not appreciated unless you reviewed it and made sure it meets the project standards.

## The bundled editor

The desktop app runs a prebuilt copy of the Svelte editor from `niimblue_linux/www/` (Jadiv Code Master has no build step).
You don't have to rebuild it by hand: the **Build bundle** GitHub Action runs `npm run build:app` on every pull request
and pushes a `chore: rebuild bundle` commit to your branch. For PRs from forks the Action cannot push, so run
`npm ci && npm run build:app` and commit `niimblue_linux/www` yourself, otherwise the check fails.

## Python shell

The Linux shell lives in `niimblue_linux/` (entry point `main.py`). Run its tests with:

```bash
python3 -m pip install -r requirements.txt -r requirements-dev.txt
QT_QPA_PLATFORM=offscreen python3 -m pytest tests/
```

The same tests run in CI on Python 3.10 and 3.12.

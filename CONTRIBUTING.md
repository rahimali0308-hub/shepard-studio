# Contributing

Thanks for helping! A few simple rules keep the project healthy.

## Workflow
1. Open an issue first for bigger changes so we can agree on the approach.
2. Fork / branch from `main`: `feat/short-description`, `fix/short-description`, `docs/...`.
3. Keep pull requests small and focused; one topic per PR.
4. Use [Conventional Commits](https://www.conventionalcommits.org/) for commit messages:
   `feat: add pan up effect`, `fix: match videos by order when numbers differ`, `docs: explain timeline format`.
5. Open a pull request. CI must be green (lint + tests). Squash-merge into `main`.

## Local setup
```powershell
python -m venv .venv && .venv\Scripts\activate
pip install -r requirements-dev.txt
ruff check .
pytest
```
Rendering tests need `ffmpeg` / `ffprobe` on the `PATH`; they are skipped automatically otherwise.

## Guidelines
- Add or update **tests** for every behaviour change (`tests/`).
- Update **CHANGELOG.md** (`[Unreleased]` section) and the docs/README when behaviour changes.
- New tools belong in `modules/` – see `docs/MODULE_GUIDE.md`.
- Never commit media files, FFmpeg binaries, personal paths or secrets.
- Keep user-visible messages short and actionable (what happened, what to do).

## Releasing (maintainers)
1. Move the `[Unreleased]` notes to a new version section in `CHANGELOG.md` and bump `studio/__init__.py`.
2. Commit: `chore: release vX.Y.Z`.
3. `git tag vX.Y.Z && git push origin main --tags` - the *Release* workflow builds the `.exe` and creates the GitHub Release.

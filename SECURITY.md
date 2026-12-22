# Security Policy

## Supported versions
Only the latest release receives fixes.

## Reporting a vulnerability
Please **do not** open a public issue for security problems.
Use GitHub's *Security → Report a vulnerability* (private advisory) on this repository.
You can expect a first reply within a few days.

## Notes
- The app runs locally, makes no network requests of its own and stores its settings in `%USERPROFILE%\.shepard_automation`.
- It starts `ffmpeg` / `ffprobe` as child processes with arguments built from your project settings; file paths are passed as arguments, never through a shell.

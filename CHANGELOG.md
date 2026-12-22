# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.2.0] - 2026-12-12
### Added
- Studio shell with modules: **Clip Remix**, **B-Roll Editor**, **Batch Queue**; shared log, progress bar and Abort.
- Clip Remix: transitions after every *N* clips (Hard Cut by default), *Hot Flash* transition, caption/subtitle removal (per video), removal of existing transitions from source videos, per-block reset buttons.
- B-Roll Editor: Master Edit Timeline parser, script anchor matching, re-timing from script + voiceover, lead-in, several folders/files per type, image effects (gentle constant-speed zoom, zoom, pans) with rotation and live preview, picture fits (fill, blurred, black bars, dotted white paper) per image, host gaps, plan check.
- GPU encoding for NVIDIA / Intel / AMD with automatic fallback (full settings → simple settings → CPU) and adaptive GPU sessions.
- Test suite, lint configuration and CI.

[Unreleased]: https://github.com/<your-user>/shepard-studio/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/<your-user>/shepard-studio/releases/tag/v0.2.0

# Shepard Studio - how modules work

```
shepard_automation.py     launcher (icon, theme, window)
shepard_engine.py         Clip Remix video engine (FFmpeg, GPU + CPU)
studio/
  core.py                 Services (shared log, progress, job runner + Abort), BaseModule, auto-discovery
  ui_kit.py               shared dark theme + widgets (cards, spin boxes, reset button)
  shell.py                sidebar, Home page, shared log / progress bar / Abort
modules/
  clip_remix.py           module 1  - random clips, shuffle, transitions
  broll_editor.py         module   - script + Master Edit Timeline + numbered images/videos -> placed b-roll track
  (broll_engine.py)       the b-roll engine (timeline parser, planner, renderer) - lives next to shepard_engine.py
  batch_queue.py          module 2  - render several projects one after another
  _template.py            copy this to start a new module
```

## Add a module
1. Copy `modules/_template.py` to `modules/my_tool.py`.
2. Change the page and the `MyToolModule` class (id, title, icon, description).
3. Add `"my_tool"` to `BUILTIN` in `modules/__init__.py` (needed for the packaged .exe).
4. Start the studio - it is in the sidebar and on the Home page.

## What a module gets for free
- `svc.log(text)` - writes to the shared Processing Log (safe from any thread)
- `svc.progress(percent, message)` - drives the shared progress bar
- `svc.run_job(title, work, stop, done)` - runs `work()` in a background thread, one job at a time,
  the footer **Abort** button calls your `stop()`
- `svc.busy_changed` - signal to disable your Start button while a job runs
- `svc.modules["clip_remix"]` - other modules, e.g. Batch Queue reads Clip Remix settings
- `shutdown()` - called when the studio closes (save your state there)

## Module ideas
Audio Studio (loudness, ducking, voiceover) - Subtitles (auto captions) - Shorts / Thumbnail Maker -
Overlay & Branding (logo, intro/outro) - Source Downloader / Library

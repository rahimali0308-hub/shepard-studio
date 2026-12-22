"""
Shepard Studio core
  * Services   - what every module shares: one log, one progress bar, one job runner (with Abort)
  * BaseModule - the tiny interface a module has to implement
  * discover() - finds modules automatically (every file in /modules that defines a BaseModule subclass)
"""
from __future__ import annotations

import importlib
import pkgutil
import traceback

from PySide6.QtCore import QObject, QThread, Signal


class _Thread(QThread):
    done = Signal(bool, object)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            self.done.emit(True, self.fn())
        except BaseException as e:           # noqa - reported to the UI, never crashes the app
            self.done.emit(False, e)


class Services(QObject):
    log_msg = Signal(str)
    progress_changed = Signal(int, str)
    busy_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self.modules: dict[str, "BaseModule"] = {}     # id -> module instance (lets modules talk to each other)
        self.busy = False
        self._stop = None
        self._threads: set[_Thread] = set()

    # -- thread-safe helpers any module can call (also from worker threads)
    def log(self, text):
        self.log_msg.emit(str(text))

    def progress(self, percent, message=""):
        self.progress_changed.emit(int(percent), str(message))

    # -- long-running work: one job at a time, GPU/CPU stay free of clashes
    def run_job(self, title, work, stop=None, done=None) -> bool:
        """work(): runs in a background thread, return value is passed to done(ok, result_or_error_text).
        stop(): called when the user presses Abort (e.g. engine.stop)."""
        if self.busy:
            self.log("Another job is still running - wait for it or press Abort.")
            return False
        self.busy, self._stop = True, stop
        self.busy_changed.emit(True)
        self.progress(0, f"{title}...")
        t = _Thread(work)
        self._threads.add(t)
        t.finished.connect(lambda: self._threads.discard(t))

        def fin(ok, payload):
            aborted = (not ok) and type(payload).__name__ in ("Abort", "JobAborted")
            self.busy, self._stop = False, None
            if aborted:
                self.log("Aborted by user.")
            elif not ok:
                self.log("ERROR: " + str(payload))
            self.progress(100 if ok else 0, "Done" if ok else ("Stopped" if aborted else "Failed"))
            self.busy_changed.emit(False)
            if done:
                try:
                    done(ok, payload if ok else str(payload))
                except Exception:
                    self.log(traceback.format_exc(limit=3))

        t.done.connect(fin)
        t.start()
        return True

    def run_async(self, fn, callback):
        """Quick background call that does NOT block other jobs (e.g. hardware detection)."""
        t = _Thread(fn)
        self._threads.add(t)
        t.finished.connect(lambda: self._threads.discard(t))
        t.done.connect(lambda ok, payload: callback(ok, payload))
        t.start()

    def abort(self):
        if self.busy and self._stop:
            self.log("Aborting...")
            self.progress(0, "Aborting...")
            try:
                self._stop()
            except Exception:
                pass

    def shutdown(self):
        self.abort()
        for t in list(self._threads):
            t.wait(4000)


class BaseModule:
    """Subclass this in modules/<name>.py and the studio picks it up automatically."""
    id = "module"            # unique key
    title = "Module"         # shown in the sidebar
    icon = "•"               # one symbol in the sidebar
    order = 100              # sidebar position (low = higher up)
    description = ""         # shown on the Home page card

    def __init__(self, svc: Services):
        self.svc = svc

    def create_page(self):   # -> QWidget
        raise NotImplementedError

    def shutdown(self):      # called on exit: save your state here
        pass


def discover(package: str = "modules") -> list[type]:
    pkg = importlib.import_module(package)
    names = {m.name for m in pkgutil.iter_modules(pkg.__path__)} | set(getattr(pkg, "BUILTIN", []))
    found = []
    for name in sorted(n for n in names if not n.startswith("_")):
        try:
            mod = importlib.import_module(f"{package}.{name}")
        except Exception:
            traceback.print_exc()                      # a broken module must not kill the studio
            continue
        for obj in vars(mod).values():
            if (isinstance(obj, type) and issubclass(obj, BaseModule) and obj is not BaseModule
                    and obj.__module__ == mod.__name__):
                found.append(obj)
    return sorted(found, key=lambda c: (c.order, c.title))

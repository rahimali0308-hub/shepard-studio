"""
Shepard Studio  -  local Windows video studio (PySide6)
Run:  python shepard_automation.py
New tools go into the  modules/  folder - see MODULE_GUIDE.md
"""
import sys
import traceback
from pathlib import Path

HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))


def selftest():
    """`ShepardAutomation.exe --selftest` writes selftest.txt next to the exe (build_exe.bat reads it)."""
    out = (Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent) / "selftest.txt"
    try:
        import importlib
        for m in ("PySide6.QtWidgets", "shepard_engine", "studio.core", "studio.ui_kit", "studio.shell",
                  "broll_engine", "modules.clip_remix", "modules.broll_editor", "modules.batch_queue"):
            importlib.import_module(m)
        from studio.core import discover
        out.write_text("SELFTEST OK - modules found: " + ", ".join(c.id for c in discover()), encoding="utf-8")
    except Exception:
        out.write_text("SELFTEST FAILED:\n" + traceback.format_exc(), encoding="utf-8")


def main():
    if "--selftest" in sys.argv:
        selftest()
        return
    if sys.platform.startswith("win"):          # own taskbar identity (so the icon shows instead of Python's)
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Shepard.Automation.Studio")
        except Exception:
            pass
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox
    app = QApplication(sys.argv)
    try:
        from studio.shell import StudioWindow
        from studio.ui_kit import build_qss, resource
    except Exception:
        QMessageBox.critical(None, "Shepard Studio - startup error", traceback.format_exc())
        sys.exit(1)
    app.setStyleSheet(build_qss())
    icon = QIcon(resource("assets/shepard.ico"))
    app.setWindowIcon(icon)
    w = StudioWindow()
    w.setWindowIcon(icon)
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

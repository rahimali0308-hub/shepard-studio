"""
TEMPLATE for a new Shepard Studio module.
Copy this file to modules/my_tool.py (no underscore!), change the names - it shows up in the sidebar automatically.
Also add "my_tool" to BUILTIN in modules/__init__.py so the packaged .exe includes it.
"""
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from studio.core import BaseModule
from studio.ui_kit import card


class MyToolPage(QWidget):
    def __init__(self, svc):
        super().__init__()
        self.setObjectName("root")
        self.svc = svc
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        title = QLabel("My Tool")
        title.setObjectName("brand")
        lay.addWidget(title)

        f, l = card("Settings")                       # shared look: cards, spin boxes, reset buttons...
        go = QPushButton("Run")
        go.setObjectName("go")
        go.clicked.connect(self.run)
        l.addWidget(go)
        lay.addWidget(f)
        lay.addStretch()
        svc.busy_changed.connect(lambda busy: go.setEnabled(not busy))

    def run(self):
        def work():                                   # runs in a background thread
            self.svc.log("Doing the work...")         # -> shared log
            self.svc.progress(50, "Halfway")          # -> shared progress bar
            return "result text"

        self.svc.run_job("My Tool", work, stop=None, done=lambda ok, res: self.svc.log(str(res)))


class MyToolModule(BaseModule):
    id = "my_tool"
    title = "My Tool"
    icon = "★"
    order = 50
    description = "One line shown on the Home page."

    def create_page(self):
        return MyToolPage(self.svc)

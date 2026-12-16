from __future__ import annotations

from PySide6.QtWidgets import QMessageBox, QScrollArea, QVBoxLayout, QWidget

from ..ui.widgets import PageHeader


class Page(QWidget):
    """Base page: header + content area. Override load() for first-show work."""
    title = "Page"
    subtitle = ""
    scrollable = False

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx               # AppContext: monitors + settings
        self._first_load_done = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        if self.scrollable:
            area = QScrollArea()
            area.setWidgetResizable(True)
            inner = QWidget()
            area.setWidget(inner)
            outer.addWidget(area)
            host = inner
        else:
            host = QWidget()
            outer.addWidget(host)
        self.content = QVBoxLayout(host)
        self.content.setContentsMargins(32, 26, 32, 24)
        self.content.setSpacing(16)
        self.header = PageHeader(self.title, self.get_subtitle())
        self.content.addWidget(self.header)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if not self._first_load_done:
            self._first_load_done = True
            self.load()
        self.on_shown()

    def get_subtitle(self) -> str:
        return self.subtitle

    def load(self) -> None:
        pass

    def on_shown(self) -> None:
        pass

    # helpers
    def error(self, title: str, exc) -> None:
        QMessageBox.warning(self, title, str(exc))

    def confirm(self, title: str, text: str, ok: str = "Continue", danger: bool = False) -> bool:
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setText(text)
        box.setIcon(QMessageBox.Warning if danger else QMessageBox.Question)
        yes = box.addButton(ok, QMessageBox.AcceptRole)
        if danger:
            yes.setObjectName("Danger")
        box.addButton("Cancel", QMessageBox.RejectRole)
        box.exec()
        return box.clickedButton() is yes

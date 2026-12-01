"""Open Grammar Checker with a fresh local runtime session."""

import argparse
from contextlib import ExitStack
from pathlib import Path
from threading import Event, Thread

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtWidgets import QMessageBox, QProgressDialog

from .desktop import desktop_application, show_review_window
from .launcher_services import LocalSession, StartupCancelled, StartupError, launch_services


class _Startup(QObject):
    stage = Signal(str)
    started = Signal(object)
    failed = Signal(str)

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.cancel = Event()
        self.window = None
        self.progress = QProgressDialog("Preparing the local checker…", "Cancel", 0, 0)
        self.progress.setWindowTitle("Grammar Checker")
        self.progress.setMinimumWidth(345)
        self.progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.progress.setMinimumDuration(0)
        self.progress.setAutoClose(False)
        self.progress.setAutoReset(False)
        self.progress.canceled.connect(self.app.quit)
        self.app.aboutToQuit.connect(self.cancel.set)
        self.stage.connect(self.progress.setLabelText)
        self.started.connect(self._open)
        self.failed.connect(self._error)

    def work(self, stack: ExitStack, project: Path, with_qwen: bool | None) -> None:
        try:
            session = launch_services(stack, project, with_qwen, self.cancel, self.stage.emit)
        except StartupCancelled:
            return
        except StartupError as error:
            self.failed.emit(str(error))
        except Exception:
            self.failed.emit("The local checker could not start. See README.md for setup instructions.")
        else:
            self.started.emit(session)

    @Slot(object)
    def _open(self, session: LocalSession) -> None:
        if self.cancel.is_set():
            return
        self.window = show_review_window(self.app, session.port, session.token)
        if session.notice:
            self.window.status.setText(session.notice)
        self.progress.hide()
        self.app.setQuitOnLastWindowClosed(True)

    @Slot(str)
    def _error(self, message: str) -> None:
        if self.cancel.is_set():
            return
        self.progress.hide()
        QMessageBox.critical(None, "Grammar Checker could not start", message)
        self.app.exit(1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--with-qwen", dest="with_qwen", action="store_true", help="require the local Qwen runtime")
    mode.add_argument("--without-qwen", dest="with_qwen", action="store_false", help="start only LanguageTool")
    parser.set_defaults(with_qwen=None)
    args = parser.parse_args()
    app = desktop_application()
    app.setQuitOnLastWindowClosed(False)
    startup = _Startup(app)
    project = Path(__file__).resolve().parent.parent
    with ExitStack() as processes:
        worker = Thread(target=startup.work, args=(processes, project, args.with_qwen), name="local-startup")
        startup.progress.show()
        worker.start()
        try:
            return app.exec()
        finally:
            startup.cancel.set()
            worker.join()


if __name__ == "__main__":
    raise SystemExit(main())

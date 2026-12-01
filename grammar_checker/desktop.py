"""Desktop workspace for checking text and reviewing explicit edits."""

import argparse
from dataclasses import dataclass
import os
import sys

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QFont, QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFrame, QHBoxLayout, QLabel, QLayout, QMainWindow, QPlainTextEdit,
    QPushButton, QScrollArea, QSplitter, QVBoxLayout, QWidget,
)

from .desktop_api import DesktopApi


_MAX_TEXT = 12_000
_PAGE_SIZE = 12
_ENGINE_NAMES = {"lt": "LanguageTool", "llm": "Qwen"}
_STYLE = """
QMainWindow, QWidget#workspace { background: #eaf0ec; color: #19352d; }
QWidget { color: #19352d; }
QFrame#masthead { background: #173a30; border-radius: 12px; }
QLabel#title { color: #ffffff; font-size: 26px; font-weight: 650; }
QLabel#connection { color: #d5e8dd; font-size: 12px; }
QFrame#panel { background: #ffffff; border: 1px solid #d2dfd7; border-radius: 12px; }
QLabel#sectionTitle { font-size: 17px; font-weight: 650; }
QLabel#muted { color: #526a60; font-size: 12px; }
QLabel#status { color: #315649; font-size: 12px; }
QPlainTextEdit { background: #f8fbf9; border: 1px solid #d2dfd7; border-radius: 8px;
                 padding: 12px; font-size: 15px; selection-background-color: #bce0ce; selection-color: #173a30; }
QPlainTextEdit:focus { border: 1px solid #24735c; }
QPlainTextEdit#preview { background: #f3faf5; }
QPushButton { background: #fff; border: 1px solid #c7d7ce; border-radius: 7px;
              padding: 7px 11px; font-weight: 600; min-height: 20px; }
QPushButton:hover { background: #eff7f2; border-color: #8fb5a4; }
QPushButton:focus { border-color: #24735c; }
QPushButton:disabled { background: #f2f5f3; border-color: #dee7e1; color: #75867d; }
QPushButton#primary { background: #17684f; border-color: #17684f; color: white; padding: 8px 15px; }
QPushButton#primary:hover { background: #115741; }
QPushButton#primary:focus { border: 2px solid #91c6ad; padding: 7px 14px; }
QPushButton#primary:disabled { background: #e2eee6; border-color: #d4e5da; color: #677d70; }
QPushButton#reconnect { background: #21483b; color: #ffffff; border-color: #527d6c; }
QPushButton#reconnect:hover { background: #2d5949; }
QPushButton#reconnect:disabled { color: #afc4ba; }
QFrame#suggestion { background: #fff; border: 1px solid #d8e4dc; border-radius: 8px; }
QFrame#before { background: #f5f5f2; border-radius: 6px; }
QFrame#after { background: #e9f6ed; border-radius: 6px; }
QLabel#findingLabel { color: #275d4b; font-size: 12px; font-weight: 650; }
QLabel#conflict { color: #7d4a18; font-size: 12px; }
QScrollArea, QWidget#suggestionList { background: #fff; border: 0; }
QSplitter::handle { background: transparent; }
QCheckBox { spacing: 7px; }
QCheckBox:disabled { color: #75867d; }
"""


def _label(text: str, name: str = "", wrap: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(wrap)
    if name:
        widget.setObjectName(name)
    return widget


def _panel(name: str = "panel", margin: int = 16) -> tuple[QFrame, QVBoxLayout]:
    widget = QFrame()
    widget.setObjectName(name)
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(9)
    return widget, layout


@dataclass(frozen=True)
class _Finding:
    id: int
    start: int
    end: int
    original: str
    replacement: str | None
    explanation: str
    title: str
    conflicts: frozenset[int]

    @classmethod
    def read(cls, value: dict):
        edit = value["edit"]
        sources = " + ".join(_ENGINE_NAMES.get(source, source) for source in value["sources"])
        category = edit["category"].replace("_", " ").capitalize()
        finding_id = value["id"]
        replacement = edit["replacement"]
        if (type(finding_id) is not int or finding_id < 1 or not isinstance(edit["original"], str)
                or not isinstance(edit["explanation"], str)
                or (replacement is not None and not isinstance(replacement, str))):
            raise ValueError("invalid suggestion")
        return cls(finding_id, edit["start"], edit["end"], edit["original"], replacement, edit["explanation"],
                   f"{category}  ·  {sources}", frozenset(value["conflicts_with"]))


class ReviewWindow(QMainWindow):
    def __init__(self, api: DesktopApi, *, settings: QSettings | None = None):
        super().__init__()
        self._api = api
        self._settings = settings if settings is not None else QSettings("LocalGrammarChecker", "GrammarChecker")
        self._include_qwen = self._settings.value("includeQwen", True, type=bool)
        api.finished.connect(self._finished)
        self._pending: int | None = None
        self._action = ""
        self._health: int | None = None
        self._receipt = ""
        self._findings: list[_Finding] = []
        self._by_id: dict[int, _Finding] = {}
        self._selected: set[int] = set()
        self._applied: set[int] = set()
        self._choices: dict[int, QCheckBox] = {}
        self._page = 0
        self._notes = ""

        self.setWindowTitle("Grammar Checker")
        self.setMinimumSize(800, 580)
        self.resize(1140, 760)
        root = QWidget()
        root.setObjectName("workspace")
        main = QVBoxLayout(root)
        main.setContentsMargins(19, 17, 19, 13)
        main.setSpacing(13)
        self.setCentralWidget(root)
        self.setStyleSheet(_STYLE)

        masthead, mast_layout = _panel("masthead", 17)
        top = QHBoxLayout()
        top.addWidget(_label("Grammar Checker", "title"), 1)
        self.connection = _label("Connecting to local API…", "connection")
        top.addWidget(self.connection)
        self.reconnect_button = QPushButton("Reconnect")
        self.reconnect_button.setObjectName("reconnect")
        self.reconnect_button.clicked.connect(self._connect)
        top.addWidget(self.reconnect_button)
        mast_layout.addLayout(top)
        main.addWidget(masthead)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(12)
        split.addWidget(self._text_workspace())
        split.addWidget(self._review_workspace())
        split.setSizes([600, 500])
        split.setStretchFactor(0, 6)
        split.setStretchFactor(1, 5)
        main.addWidget(split, 1)
        self.status = _label("Enter text to start.", "status", wrap=True)
        main.addWidget(self.status)

        shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        shortcut.activated.connect(self._start_check)
        self._render_page()
        self._sync()
        self.editor.setFocus()
        QTimer.singleShot(0, self._connect)

    def _text_workspace(self) -> QWidget:
        area = QWidget()
        layout = QVBoxLayout(area)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        original, upper = _panel()
        header = QHBoxLayout()
        header.addWidget(_label("Original text", "sectionTitle"), 1)
        self.counter = _label("0 / 12,000 characters", "muted")
        header.addWidget(self.counter)
        upper.addLayout(header)
        self.editor = QPlainTextEdit()
        self.editor.setAccessibleName("Original text")
        self.editor.setPlaceholderText("Paste or type text to check…")
        self.editor.textChanged.connect(self._input_changed)
        upper.addWidget(self.editor, 1)
        commands = QHBoxLayout()
        self.qwen = QCheckBox("Include Qwen suggestions")
        self.qwen.setEnabled(False)
        self.qwen.setChecked(self._include_qwen)
        self.qwen.clicked.connect(self._remember_qwen)
        self.qwen.setToolTip("Available when Qwen is configured in the local API.")
        commands.addWidget(self.qwen, 1)
        self.check_button = QPushButton("Check text")
        self.check_button.setObjectName("primary")
        self.check_button.clicked.connect(self._start_check)
        commands.addWidget(self.check_button)
        upper.addLayout(commands)
        layout.addWidget(original, 3)

        preview, lower = _panel()
        header = QHBoxLayout()
        header.addWidget(_label("Correction preview", "sectionTitle"), 1)
        self.reset_button = QPushButton("Reset")
        self.reset_button.setAccessibleName("Reset preview to original")
        self.reset_button.clicked.connect(self._reset_preview)
        header.addWidget(self.reset_button)
        self.copy_button = QPushButton("Copy preview")
        self.copy_button.clicked.connect(self._copy_preview)
        header.addWidget(self.copy_button)
        lower.addLayout(header)
        self.preview = QPlainTextEdit(readOnly=True)
        self.preview.setObjectName("preview")
        self.preview.setAccessibleName("Correction preview")
        self.preview.setPlaceholderText("The checked text will appear here. Apply selected edits to update it.")
        lower.addWidget(self.preview, 1)
        layout.addWidget(preview, 2)
        return area

    def _review_workspace(self) -> QWidget:
        panel, layout = _panel()
        panel.setMinimumWidth(360)
        header = QHBoxLayout()
        header.addWidget(_label("Suggestions", "sectionTitle"), 1)
        self.finding_count = _label("", "muted")
        header.addWidget(self.finding_count)
        layout.addLayout(header)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("suggestionList")
        self.list_layout = QVBoxLayout(body)
        self.list_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.list_layout.setContentsMargins(0, 0, 3, 0)
        self.list_layout.setSpacing(9)
        self.scroll.setWidget(body)
        layout.addWidget(self.scroll, 1)
        self.page_bar = QWidget()
        pages = QHBoxLayout(self.page_bar)
        pages.setContentsMargins(0, 0, 0, 0)
        self.previous_button = QPushButton("Previous")
        self.previous_button.clicked.connect(lambda: self._turn_page(-1))
        pages.addWidget(self.previous_button)
        self.page_label = _label("", "muted")
        pages.addWidget(self.page_label, 1)
        self.next_button = QPushButton("Next")
        self.next_button.clicked.connect(lambda: self._turn_page(1))
        pages.addWidget(self.next_button)
        layout.addWidget(self.page_bar)
        footer = QHBoxLayout()
        self.selection_count = _label("0 selected", "muted")
        footer.addWidget(self.selection_count, 1)
        self.apply_button = QPushButton("Apply selected")
        self.apply_button.setObjectName("primary")
        self.apply_button.clicked.connect(self._start_apply)
        footer.addWidget(self.apply_button)
        layout.addLayout(footer)
        return panel

    def _connect(self) -> None:
        if self._health is None:
            self.connection.setText("Connecting to local API…")
            self.reconnect_button.setEnabled(False)
            self._health = self._api.send("health")

    def _remember_qwen(self, checked: bool) -> None:
        self._include_qwen = checked
        self._settings.setValue("includeQwen", checked)
        self._settings.sync()

    def _input_changed(self) -> None:
        if self._pending is not None:
            pending, self._pending = self._pending, None
            self._api.cancel(pending)
        self._clear_review()
        length = len(self.editor.toPlainText())
        self.counter.setText(f"{length:,} / {_MAX_TEXT:,} characters")
        self.status.setText("Shorten the passage to 12,000 characters." if length > _MAX_TEXT else
                            "Ready to check." if length else "Enter text to start.")
        self._sync()

    def _clear_review(self) -> None:
        had_review = bool(self._receipt)
        self._receipt = ""
        self._findings.clear()
        self._by_id.clear()
        self._selected.clear()
        self._applied.clear()
        self._notes = ""
        self._page = 0
        self.preview.clear()
        if had_review:
            self._render_page()

    def _start_check(self) -> None:
        text = self.editor.toPlainText()
        if self._pending is not None or not text.strip() or len(text) > _MAX_TEXT:
            return
        self._clear_review()
        self._action = "check"
        self.status.setText("Checking text with the local engines…")
        self._pending = self._api.send("check", {"text": text, "include_qwen": self.qwen.isEnabled() and self.qwen.isChecked()})
        self._sync()

    def _start_apply(self) -> None:
        if self._pending is not None or not self._receipt or not self._selected or self._selected == self._applied:
            return
        self._action = "apply"
        self.status.setText("Applying selected suggestions…")
        self._pending = self._api.send("apply", {"receipt": self._receipt, "suggestion_ids": sorted(self._selected)})
        self._sync()

    def _finished(self, request_id: int, data: object, error: str) -> None:
        if request_id == self._health:
            self._health = None
            self.reconnect_button.setEnabled(True)
            connected = not error and isinstance(data, dict) and data.get("status") == "ok"
            self.connection.setText("Local API connected" if connected else "Local API unavailable")
            available = connected and bool(data.get("qwen_configured"))
            self.qwen.setEnabled(available)
            self.qwen.setChecked(available and self._include_qwen)
            if error and self._pending is None:
                self.status.setText(error)
            return
        if request_id != self._pending:
            return
        self._pending = None
        if error:
            self.status.setText(error)
        else:
            try:
                if self._action == "check":
                    self._show_review(data)
                else:
                    preview = data["preview"]
                    if not isinstance(preview, str):
                        raise ValueError("invalid preview")
                    self.preview.setPlainText(preview)
                    self._applied = self._selected.copy()
                    count = len(self._applied)
                    noun = "suggestion" if count == 1 else "suggestions"
                    self.status.setText(f"Applied {count} selected {noun} to the preview.")
            except (AttributeError, TypeError, ValueError, KeyError):
                self.status.setText("The local API returned an invalid response. Try checking again.")
        self._sync()

    def _show_review(self, data: dict) -> None:
        review = data["review"]
        receipt = data["receipt"]
        text = self.editor.toPlainText()
        findings = [_Finding.read(item) for item in review["suggestions"]]
        by_id = {item.id: item for item in findings}
        if (not isinstance(receipt, str) or not receipt or review["original_text"] != text
                or review["preview"] != text or len(by_id) != len(findings)):
            raise ValueError("invalid review")
        if any(type(item.start) is not int or type(item.end) is not int
               or not 0 <= item.start <= item.end <= len(text) or text[item.start:item.end] != item.original
               for item in findings):
            raise ValueError("invalid suggestion span")
        states = [f"{_ENGINE_NAMES.get(engine['engine'], engine['engine'])} {engine['status']}"
                  for engine in review["engines"]]
        uncertainties = review["uncertainties"]
        alternatives = review["optional_alternatives"]
        notes = []
        if uncertainties:
            notes.append("Ambiguity to review\n" + "\n\n".join(uncertainties))
        if alternatives:
            notes.append("Optional phrasing\n" + "\n\n".join(alternatives))
        self._findings, self._by_id, self._receipt = findings, by_id, receipt
        self._notes = "\n\n".join(notes)
        self.preview.setPlainText(text)
        self.connection.setText("Local API connected")
        self.status.setText("  ·  ".join(states))
        self._render_page()

    def _render_page(self) -> None:
        self._choices.clear()
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        total = len(self._findings)
        start = self._page * _PAGE_SIZE
        self.finding_count.setText(f"{total} found" if self._receipt else "")
        if self._notes and self._page == 0:
            card, layout = _panel("suggestion", 11)
            layout.addWidget(_label(self._notes, wrap=True))
            self.list_layout.addWidget(card)
        if not total:
            self.list_layout.addWidget(_label("No suggestions available." if self._receipt else
                                              "Check your text to see suggestions here.", "muted", wrap=True))
        for item in self._findings[start:start + _PAGE_SIZE]:
            card, layout = _panel("suggestion", 11)
            layout.addWidget(_label(item.title, "findingLabel", wrap=True))
            if item.replacement is not None:
                comparison = QHBoxLayout()
                for title, value, color in (("Original", item.original or "Insertion", "before"),
                                            ("Suggested", item.replacement or "Remove text", "after")):
                    block, inside = _panel(color, 8)
                    inside.setSpacing(3)
                    caption = _label(title, "muted")
                    excerpt = _label(value, wrap=True)
                    caption.setMinimumHeight(caption.fontMetrics().lineSpacing())
                    excerpt.setMinimumHeight(excerpt.fontMetrics().lineSpacing())
                    inside.addWidget(caption)
                    inside.addWidget(excerpt)
                    comparison.addWidget(block, 1)
                layout.addLayout(comparison)
            elif item.original:
                layout.addWidget(_label(item.original, wrap=True))
            layout.addWidget(_label(item.explanation, wrap=True))
            actions = QHBoxLayout()
            if item.replacement is not None:
                choice = QCheckBox("Select suggestion")
                choice.setAccessibleName(f"Select {item.title}: {item.original} to {item.replacement}")
                choice.setChecked(item.id in self._selected)
                choice.toggled.connect(lambda checked, key=item.id: self._toggle(key, checked))
                self._choices[item.id] = choice
                actions.addWidget(choice)
            actions.addStretch(1)
            location = QPushButton("Show in text")
            location.clicked.connect(lambda checked=False, finding=item: self._show_location(finding))
            actions.addWidget(location)
            layout.addLayout(actions)
            if item.conflicts:
                layout.addWidget(_label("Conflicts with another suggestion. Choose one.", "conflict", wrap=True))
            self.list_layout.addWidget(card)
        self.list_layout.addStretch(1)
        self.page_bar.setVisible(total > _PAGE_SIZE)
        self.page_label.setText(f"{start + 1}–{min(start + _PAGE_SIZE, total)} of {total}" if total else "")
        self.previous_button.setEnabled(self._page > 0)
        self.next_button.setEnabled(start + _PAGE_SIZE < total)
        self.scroll.verticalScrollBar().setValue(0)

    def _turn_page(self, offset: int) -> None:
        self._page += offset
        self._render_page()
        self._sync()

    def _show_location(self, item: _Finding) -> None:
        text = self.editor.toPlainText()
        cursor = self.editor.textCursor()
        cursor.setPosition(len(text[:item.start].encode("utf-16-le")) // 2)
        cursor.setPosition(len(text[:item.end].encode("utf-16-le")) // 2, QTextCursor.MoveMode.KeepAnchor)
        self.editor.setTextCursor(cursor)
        self.editor.setFocus()

    def _toggle(self, finding_id: int, checked: bool) -> None:
        if checked:
            self._selected.add(finding_id)
        else:
            self._selected.discard(finding_id)
        self._sync()

    def _sync(self) -> None:
        text = self.editor.toPlainText()
        busy = self._pending is not None
        self.check_button.setEnabled(not busy and bool(text.strip()) and len(text) <= _MAX_TEXT)
        self.check_button.setText("Checking…" if busy and self._action == "check" else "Check text")
        self.apply_button.setEnabled(not busy and bool(self._receipt and self._selected) and self._selected != self._applied)
        self.apply_button.setText("Applying…" if busy and self._action == "apply" else "Apply selected")
        self.copy_button.setEnabled(bool(self._receipt))
        self.reset_button.setEnabled(not busy and bool(self._receipt and (self._selected or self._applied)))
        self.selection_count.setText(f"{len(self._selected)} selected")
        for key, choice in self._choices.items():
            choice.setEnabled(not busy and not self._selected.intersection(self._by_id[key].conflicts))

    def _reset_preview(self) -> None:
        self._selected.clear()
        self._applied.clear()
        self.preview.setPlainText(self.editor.toPlainText())
        self.status.setText("Preview reset to the original text.")
        self._render_page()
        self._sync()

    def _copy_preview(self) -> None:
        if self._receipt:
            QApplication.clipboard().setText(self.preview.toPlainText())
            self.status.setText("Preview copied to the clipboard.")


def desktop_application() -> QApplication:
    app = QApplication([sys.argv[0]])
    app.setApplicationName("Grammar Checker")
    app.setFont(QFont("Segoe UI", 10))
    return app


def show_review_window(app: QApplication, port: int, token: str) -> ReviewWindow:
    window = ReviewWindow(DesktopApi(port, token, app))
    available = app.primaryScreen().availableGeometry()
    window.resize(min(1140, available.width() - 32), min(760, available.height() - 40))
    window.show()
    return window


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18765, help="Local grammar API port")
    args = parser.parse_args()
    token = os.environ.get("GRAMMAR_API_TOKEN", "")
    if len(token) < 32 or not all(33 <= ord(char) <= 126 for char in token):
        parser.error("set GRAMMAR_API_TOKEN to the same session token used by the local API")
    if not 1 <= args.port <= 65535:
        parser.error("provide a port from 1 to 65535")
    app = desktop_application()
    window = show_review_window(app, args.port, token)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

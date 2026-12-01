import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QObject, QSettings, Signal
    from PySide6.QtWidgets import QApplication
except ImportError:
    raise unittest.SkipTest("install requirements-desktop.txt for desktop tests") from None

from grammar_checker.desktop import ReviewWindow


class FakeApi(QObject):
    finished = Signal(int, object, str)

    def __init__(self):
        super().__init__()
        self.requests = []
        self.cancelled = []

    def send(self, action, payload=None):
        self.requests.append((action, payload))
        return len(self.requests)

    def cancel(self, request_id):
        self.cancelled.append(request_id)

    def reply(self, data, error="", request_id=None):
        self.finished.emit(request_id or len(self.requests), data, error)


def finding(text, index, original, replacement, conflicts=()):
    start = text.index(original)
    return {"id": index, "sources": ["lt" if index == 1 else "llm"], "conflicts_with": list(conflicts),
            "edit": {"start": start, "end": start + len(original), "original": original,
                     "replacement": replacement, "category": "grammar", "explanation": "Example explanation."}}


def review(text, suggestions):
    return {"receipt": "test-receipt", "review": {"original_text": text, "preview": text,
                                                  "suggestions": suggestions, "uncertainties": [],
                                                  "optional_alternatives": [],
                                                  "engines": [{"engine": "lt", "status": "ok"}]}}


class DesktopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.settings_path = str(Path(directory.name) / "preferences.ini")
        self.settings = QSettings(self.settings_path, QSettings.Format.IniFormat)
        self.api = FakeApi()
        self.window = ReviewWindow(self.api, settings=self.settings)
        self.addCleanup(self.window.close)
        self.app.processEvents()
        self.assertEqual(self.api.requests[0], ("health", None))
        self.api.reply({"status": "ok", "qwen_configured": True})

    def test_opt_in_conflicts_and_explicit_apply(self):
        text = "The lid is lose."
        self.assertTrue(self.window.qwen.isChecked())
        self.assertTrue(self.window.qwen.isEnabled())
        self.window.editor.setPlainText(text)
        self.window.check_button.click()
        self.assertEqual(self.api.requests[-1], ("check", {"text": text, "include_qwen": True}))
        self.assertFalse(self.window.check_button.isEnabled())
        self.api.reply(review(text, [finding(text, 1, "lose", "lost", (2,)),
                                     finding(text, 2, "lose", "loose", (1,))]))
        self.assertEqual(self.window.preview.toPlainText(), text)
        self.assertFalse(self.window.apply_button.isEnabled())
        self.window._choices[2].click()
        self.assertFalse(self.window._choices[1].isEnabled())
        self.window.apply_button.click()
        self.assertEqual(self.api.requests[-1], ("apply", {"receipt": "test-receipt", "suggestion_ids": [2]}))
        self.api.reply({"preview": "The lid is loose."})
        self.assertEqual(self.window.preview.toPlainText(), "The lid is loose.")
        self.assertEqual(self.window.editor.toPlainText(), text)
        self.window.reset_button.click()
        self.assertEqual(self.window.preview.toPlainText(), text)

    def test_qwen_opt_out_survives_restart_and_health_changes(self):
        self.window.qwen.click()
        self.assertFalse(self.window.qwen.isChecked())
        self.window.editor.setPlainText("An example.")
        self.window.check_button.click()
        self.assertFalse(self.api.requests[-1][1]["include_qwen"])

        api = FakeApi()
        next_settings = QSettings(self.settings_path, QSettings.Format.IniFormat)
        restarted = ReviewWindow(api, settings=next_settings)
        self.addCleanup(restarted.close)
        self.app.processEvents()
        api.reply({"status": "ok", "qwen_configured": False})
        self.assertFalse(restarted.qwen.isEnabled())
        restarted.reconnect_button.click()
        api.reply({"status": "ok", "qwen_configured": True})
        self.assertTrue(restarted.qwen.isEnabled())
        self.assertFalse(restarted.qwen.isChecked())
        restarted.qwen.click()
        restarted.reconnect_button.click()
        api.reply({"status": "ok", "qwen_configured": False})
        restarted.reconnect_button.click()
        api.reply({"status": "ok", "qwen_configured": True})
        self.assertTrue(restarted.qwen.isChecked())
        self.assertTrue(next_settings.value("includeQwen", type=bool))

    def test_editing_discards_outstanding_check_and_stale_result(self):
        text = "I need a updated estimate."
        self.window.editor.setPlainText(text)
        self.window.check_button.click()
        request_id = len(self.api.requests)
        self.window.editor.setPlainText("A new passage.")
        self.assertEqual(self.api.cancelled, [request_id])
        self.api.reply(review(text, []), request_id=request_id)
        self.assertFalse(self.window.copy_button.isEnabled())
        self.assertFalse(self.window.apply_button.isEnabled())
        self.assertTrue(self.window.check_button.isEnabled())

    def test_protected_original_survives_failed_apply_and_utf16_location(self):
        text = "😊 This is a updated copy. Open settings.json."
        self.window.editor.setPlainText(text)
        self.window.check_button.click()
        self.api.reply(review(text, [finding(text, 1, "updated", "revised")]))
        self.window._show_location(self.window._findings[0])
        self.assertEqual(self.window.editor.textCursor().selectedText(), "updated")
        self.window._choices[1].click()
        self.window.apply_button.click()
        self.api.reply(None, "This review has expired. Check the text again.")
        self.assertEqual(self.window.preview.toPlainText(), text)
        self.assertIn("expired", self.window.status.text())

    def test_selection_survives_turning_pages(self):
        text = "I have a updated estimate."
        self.window.editor.setPlainText(text)
        self.window.check_button.click()
        self.api.reply(review(text, [finding(text, index, "updated", f"different {index}") for index in range(1, 14)]))
        self.window._choices[1].click()
        self.window.next_button.click()
        self.assertIn(13, self.window._choices)
        self.window.previous_button.click()
        self.assertTrue(self.window._choices[1].isChecked())
        self.assertEqual(self.window.selection_count.text(), "1 selected")


if __name__ == "__main__":
    unittest.main()

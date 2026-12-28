"""Native vocabulary form checks with in-memory preferences and no visible window."""

import unittest
from unittest.mock import MagicMock, patch

from AppKit import NSApplication, NSMakeRect, NSView, NSAlertFirstButtonReturn

from tests.test_preferences import MemoryDefaults
from vvrite import vocabulary_editor
from vvrite.preferences import Preferences
from vvrite.vocabulary import MAX_PROFILES, MAX_PROJECT_WORDS


class TestVocabularyEditor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        NSApplication.sharedApplication()

    def setUp(self):
        defaults_patch = patch("vvrite.preferences.NSUserDefaults")
        defaults_patch.start().standardUserDefaults.return_value = MemoryDefaults()
        self.addCleanup(defaults_patch.stop)
        self.prefs = Preferences()
        self.prefs.custom_words = "GlobalTerm"
        self.prefs.asr_language = "auto"
        self.prefs.project_vocabularies = [
            {"id": "first", "name": "프로젝트 A", "words": "useAuth"},
            {"id": "second", "name": "프로젝트 B", "words": "refresh_token"},
        ]
        self.prefs.active_vocabulary_id = "first"
        self.content = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 540, 440))
        self.window = MagicMock()
        self.window.contentView.return_value = self.content
        window_patch = patch.object(vocabulary_editor, "NSWindow")
        window_patch.start().alloc.return_value.initWithContentRect_styleMask_backing_defer_.return_value = self.window
        self.addCleanup(window_patch.stop)
        self.callback = MagicMock()
        self.editor = vocabulary_editor.VocabularyEditor.alloc().init()

    def configure(self, profile_id=""):
        self.editor.configure(self.prefs, profile_id, self.callback)

    def test_new_profile_saves_normalized_spellings_and_selects_it(self):
        self.configure()
        self.assertTrue(self.editor._delete.isHidden())
        self.editor._name.setStringValue_("  한글  ")
        self.editor._words.setString_("useAuth\n refreshToken, useAuth")
        self.editor.save_(None)
        profile = self.prefs.project_vocabularies[-1]
        self.assertEqual(profile["name"], "한글")
        self.assertEqual(profile["words"], "useAuth, refreshToken")
        self.assertEqual(len(profile["id"]), 32)
        self.assertEqual(self.prefs.active_vocabulary_id, profile["id"])
        self.assertEqual(self.prefs.custom_words, "GlobalTerm")
        self.assertEqual(self.prefs.asr_language, "auto")
        self.callback.assert_called_once_with()

    def test_edit_preserves_stable_id_and_other_project(self):
        self.configure("first")
        self.assertFalse(self.editor._delete.isHidden())
        self.assertEqual(self.editor._words.string(), "useAuth")
        self.editor._name.setStringValue_("Renamed")
        self.editor._words.setString_("refreshToken")
        self.editor.save_(None)
        self.assertEqual(self.prefs.project_vocabularies, [
            {"id": "first", "name": "Renamed", "words": "refreshToken"},
            {"id": "second", "name": "프로젝트 B", "words": "refresh_token"},
        ])
        self.assertEqual(self.prefs.active_vocabulary_id, "first")

    def test_cancel_discards_unsaved_edits(self):
        self.configure("first")
        before = self.prefs.project_vocabularies
        self.editor._words.setString_("unsaved")
        self.editor.cancel_(None)
        self.assertEqual(self.prefs.project_vocabularies, before)
        self.assertEqual(self.prefs.active_vocabulary_id, "first")

    def test_invalid_name_and_oversized_vocabulary_keep_sheet_open(self):
        self.configure()
        before = self.prefs.project_vocabularies
        for name in ("  ", "x" * 61, "bad\u200bname"):
            with self.subTest(name=name):
                self.editor._name.setStringValue_(name)
                self.editor.save_(None)
                self.assertTrue(self.editor._error.stringValue())
        self.editor._name.setStringValue_("Valid")
        self.editor._words.setString_(", ".join(f"term{i}" for i in range(MAX_PROJECT_WORDS + 1)))
        self.editor.save_(None)
        self.assertIn(str(MAX_PROJECT_WORDS), self.editor._error.stringValue())
        self.assertEqual(self.prefs.project_vocabularies, before)
        self.callback.assert_not_called()
        self.window.orderOut_.assert_not_called()

    def test_empty_words_are_valid_and_profile_limit_is_visible(self):
        self.configure("first")
        self.editor._words.setString_("")
        self.editor.save_(None)
        self.assertEqual(self.prefs.project_vocabularies[0]["words"], "")
        self.prefs.project_vocabularies = [
            {"id": str(i), "name": f"Project {i}", "words": ""}
            for i in range(MAX_PROFILES)
        ]
        self.configure()
        self.callback.reset_mock()
        self.editor._name.setStringValue_("Overflow")
        self.editor.save_(None)
        self.assertIn(str(MAX_PROFILES), self.editor._error.stringValue())
        self.assertEqual(len(self.prefs.project_vocabularies), MAX_PROFILES)
        self.callback.assert_not_called()

    def test_delete_requires_confirmation_then_clears_selection(self):
        self.configure("first")
        self.editor._delete_confirmed(NSAlertFirstButtonReturn + 1)
        self.assertEqual(len(self.prefs.project_vocabularies), 2)
        self.callback.assert_not_called()
        self.editor._delete_confirmed(NSAlertFirstButtonReturn)
        self.assertEqual(self.prefs.project_vocabularies, [
            {"id": "second", "name": "프로젝트 B", "words": "refresh_token"}
        ])
        self.assertEqual(self.prefs.active_vocabulary_id, "")
        self.assertEqual(self.prefs.custom_words, "GlobalTerm")
        self.callback.assert_called_once_with()

    def test_native_controls_preserve_identifier_input(self):
        self.configure()
        self.assertFalse(self.editor._words.isRichText())
        self.assertFalse(self.editor._words.isAutomaticTextReplacementEnabled())
        self.assertFalse(self.editor._words.isAutomaticQuoteSubstitutionEnabled())
        self.assertFalse(self.editor._words.isAutomaticDashSubstitutionEnabled())
        self.assertFalse(self.editor._words.isAutomaticSpellingCorrectionEnabled())
        self.assertFalse(self.editor._words.isAutomaticTextCompletionEnabled())
        parent = MagicMock()
        self.editor.present(parent)
        parent.beginSheet_completionHandler_.assert_called_once_with(self.window, None)
        self.editor.cancel_(None)
        parent.endSheet_.assert_called_once_with(self.window)

if __name__ == "__main__":
    unittest.main()

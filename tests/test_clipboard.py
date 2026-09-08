"""Tests for clipboard helper functions."""

import re
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from AppKit import NSPasteboard, NSPasteboardItem, NSPasteboardTypeString, NSData
from Quartz import kCGEventFlagMaskCommand

from vvrite import clipboard
from vvrite.locales import t


class TestClipboardHelpers(unittest.TestCase):
    @patch("vvrite.clipboard._post_keypress")
    def test_simulate_cmd_v_uses_command_modifier(self, mock_post_keypress):
        clipboard._simulate_cmd_v()

        mock_post_keypress.assert_called_once_with(
            clipboard.kVK_ANSI_V, kCGEventFlagMaskCommand
        )

    @patch("vvrite.clipboard._simulate_delete_backward")
    def test_retract_text_sends_delete_for_each_character(self, mock_delete):
        text = "한글 abc\n"

        result = clipboard.retract_text(text)

        self.assertTrue(result)
        mock_delete.assert_called_once_with(len(text))

    @patch("vvrite.clipboard._simulate_delete_backward")
    def test_retract_text_ignores_empty_text(self, mock_delete):
        self.assertFalse(clipboard.retract_text(""))
        mock_delete.assert_not_called()


class TestClipboardSwap(unittest.TestCase):
    """Exercise real pasteboard storage without accessing the user's clipboard."""

    def setUp(self):
        self.pb = NSPasteboard.pasteboardWithUniqueName()
        self.addCleanup(self.pb.releaseGlobally)
        pasteboard_class = SimpleNamespace(generalPasteboard=lambda: self.pb)
        self.pasteboard_patch = patch.object(clipboard, "NSPasteboard", pasteboard_class)
        self.pasteboard_patch.start()
        self.addCleanup(self.pasteboard_patch.stop)
        self._copy("original")

    def _copy(self, text):
        self.pb.clearContents()
        self.assertTrue(self.pb.setString_forType_(text, NSPasteboardTypeString))

    def _text(self):
        return self.pb.stringForType_(NSPasteboardTypeString)

    def test_paste_and_callback_precede_only_restoration_wait(self):
        events = []

        def paste():
            self.assertEqual(self._text(), "한글 useAuth")
            events.append("paste")

        def callback():
            self.assertEqual(events, ["paste"])
            self.assertEqual(self._text(), "한글 useAuth")
            events.append("callback")

        def wait(delay):
            self.assertEqual(events, ["paste", "callback"])
            self.assertEqual(self._text(), "한글 useAuth")
            events.append("wait")

        with patch.object(clipboard, "_simulate_cmd_v", side_effect=paste), patch.object(
            clipboard.time, "sleep", side_effect=wait
        ) as sleep:
            clipboard.paste_and_restore("한글 useAuth", on_paste=callback)

        sleep.assert_called_once_with(clipboard.CLIPBOARD_RESTORE_DELAY)
        self.assertEqual(events, ["paste", "callback", "wait"])
        self.assertEqual(self._text(), "original")

    def test_restores_rich_data_and_multiple_items_without_callback(self):
        original_items = []
        for text in ("first", "second"):
            item = NSPasteboardItem.alloc().init()
            item.setString_forType_(text, NSPasteboardTypeString)
            rich_data = text.encode() + b"\x00\xff"
            data = NSData.dataWithBytes_length_(rich_data, len(rich_data))
            item.setData_forType_(data, "com.vvrite.test-data")
            original_items.append(item)
        self.pb.clearContents()
        self.assertTrue(self.pb.writeObjects_(original_items))
        before = clipboard.backup()

        with patch.object(clipboard, "_simulate_cmd_v"), patch.object(clipboard.time, "sleep"):
            clipboard.paste_and_restore("temporary")

        self.assertEqual(clipboard.backup(), before)

    def test_preserves_new_copy_during_restoration_wait(self):
        with patch.object(clipboard, "_simulate_cmd_v"), patch.object(
            clipboard.time, "sleep", side_effect=lambda delay: self._copy("new copy")
        ):
            clipboard.paste_and_restore("transcription")

        self.assertEqual(self._text(), "new copy")

    def test_callback_error_still_restores_clipboard(self):
        def callback():
            raise RuntimeError("callback failed")

        with patch.object(clipboard, "_simulate_cmd_v"), patch.object(
            clipboard.time, "sleep"
        ) as sleep, self.assertRaisesRegex(RuntimeError, "callback failed"):
            clipboard.paste_and_restore("transcription", on_paste=callback)

        sleep.assert_called_once_with(clipboard.CLIPBOARD_RESTORE_DELAY)
        self.assertEqual(self._text(), "original")

    def test_event_failure_restores_without_notifying_paste(self):
        callback = Mock()
        with patch.object(
            clipboard, "_simulate_cmd_v", side_effect=RuntimeError("event failed")
        ), patch.object(clipboard.time, "sleep"):
            with self.assertRaisesRegex(RuntimeError, "event failed"):
                clipboard.paste_and_restore("transcription", on_paste=callback)

        callback.assert_not_called()
        self.assertEqual(self._text(), "original")

    def test_failed_write_does_not_paste_or_restore_over_new_owner(self):
        def failed_write(text, ptype):
            self._copy("new owner")
            return False

        proxy = SimpleNamespace(
            pasteboardItems=self.pb.pasteboardItems,
            clearContents=self.pb.clearContents,
            setString_forType_=failed_write,
            changeCount=self.pb.changeCount,
        )
        callback = Mock()
        with patch.object(
            clipboard.NSPasteboard, "generalPasteboard", return_value=proxy
        ), patch.object(clipboard, "_simulate_cmd_v") as paste, patch.object(
            clipboard.time, "sleep"
        ) as sleep:
            with self.assertRaisesRegex(RuntimeError, re.escape(t("errors.clipboard_changed"))):
                clipboard.paste_and_restore("transcription", on_paste=callback)

        callback.assert_not_called()
        paste.assert_not_called()
        sleep.assert_not_called()
        self.assertEqual(self._text(), "new owner")

    def test_concurrent_swap_waits_for_previous_restore_after_callback(self):
        first_waiting = threading.Event()
        release_first = threading.Event()
        first_notified = threading.Event()
        second_started = threading.Event()
        second_pasted = threading.Event()
        pasted = []
        errors = []

        def paste():
            pasted.append(self._text())
            if len(pasted) == 2:
                second_pasted.set()

        def wait(delay):
            if len(pasted) == 1:
                first_waiting.set()
                if not release_first.wait(2):
                    raise TimeoutError("test did not release clipboard restoration")

        def run(text, callback=None):
            try:
                if text == "second":
                    second_started.set()
                clipboard.paste_and_restore(text, on_paste=callback)
            except Exception as exc:
                errors.append(exc)

        with patch.object(clipboard, "_simulate_cmd_v", side_effect=paste), patch.object(
            clipboard.time, "sleep", side_effect=wait
        ):
            first = threading.Thread(target=run, args=("first", first_notified.set))
            second = threading.Thread(target=run, args=("second",))
            first.start()
            try:
                self.assertTrue(first_waiting.wait(2))
                self.assertTrue(first_notified.is_set())
                second.start()
                self.assertTrue(second_started.wait(2))
                self.assertFalse(second_pasted.wait(0.05))
                self.assertEqual(self._text(), "first")
            finally:
                release_first.set()
                first.join(2)
                if second.ident is not None:
                    second.join(2)

        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(pasted, ["first", "second"])
        self.assertEqual(self._text(), "original")


if __name__ == "__main__":
    unittest.main()

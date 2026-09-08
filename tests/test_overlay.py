"""Overlay state/layout tests with native views and an offscreen panel double."""

import unittest
from unittest.mock import MagicMock, patch

from AppKit import (
    NSLineBreakByTruncatingHead,
    NSMakeRect,
    NSView,
    NSWindowStyleMaskNonactivatingPanel,
    NSTimer,
)

from vvrite import overlay


class TestPartialOverlay(unittest.TestCase):
    def setUp(self):
        self.frame = NSMakeRect(0, 0, overlay.W, overlay.H)
        self.content = NSView.alloc().initWithFrame_(self.frame)
        self.panel = MagicMock()
        self.panel.contentView.return_value = self.content
        self.panel.frame.side_effect = lambda: self.frame
        self.panel.setFrame_display_.side_effect = self._set_frame
        self.panel.setFrameOrigin_.side_effect = self._set_origin
        self.panel.alphaValue.return_value = 0.0

        panel_patch = patch.object(overlay, "NSPanel")
        factory = panel_patch.start()
        self.addCleanup(panel_patch.stop)
        constructor = factory.alloc.return_value.initWithContentRect_styleMask_backing_defer_
        constructor.return_value = self.panel
        timer_patch = patch.object(overlay, "NSTimer")
        timer_factory = timer_patch.start()
        # Real timers exercise Objective-C selector dispatch, but are never
        # scheduled on a run loop. Tests explicitly fire them without waiting.
        timer_factory.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_.side_effect = (
            NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_
        )
        self.addCleanup(timer_patch.stop)

        self.controller = overlay.OverlayController.alloc().init()
        self.addCleanup(self.controller.dismiss)
        self.style_mask = constructor.call_args.args[1]
        self.screen = MagicMock()
        self.screen.visibleFrame.return_value = NSMakeRect(0, 0, 1440, 900)
        self.controller._find_active_screen = MagicMock(return_value=self.screen)

    def _set_frame(self, frame, display):
        self.frame = frame
        self.content.setFrame_(NSMakeRect(0, 0, frame.size.width, frame.size.height))

    def _set_origin(self, origin):
        self.frame = NSMakeRect(*origin, self.frame.size.width, self.frame.size.height)

    def _start_transcribing(self):
        self.controller.showRecording()
        self.controller.showTranscribing()

    def _assert_compact(self):
        self.assertEqual((self.frame.size.width, self.frame.size.height), (overlay.W, overlay.H))
        self.assertEqual(self.controller._partial_label.stringValue(), "")
        self.assertTrue(self.controller._partial_label.isHidden())
        self.assertEqual(self.controller._effect.frame().size, self.frame.size)

    def test_partial_expands_upward_at_same_center_without_activation(self):
        self._start_transcribing()
        old_center = self.frame.origin.x + self.frame.size.width / 2
        old_bottom = self.frame.origin.y

        self.controller.showPartial_("한국어와 영어 useAuth")

        self.assertTrue(self.style_mask & NSWindowStyleMaskNonactivatingPanel)
        self.assertEqual(
            (self.frame.size.width, self.frame.size.height),
            (overlay.PARTIAL_W, overlay.PARTIAL_H),
        )
        self.assertEqual(self.frame.origin.x + self.frame.size.width / 2, old_center)
        self.assertEqual(self.frame.origin.y, old_bottom)
        self.assertEqual(self.controller._effect.frame().size, self.frame.size)
        self.assertFalse(self.controller._partial_label.isHidden())
        self.assertFalse(self.controller._spinner.isHidden())
        self.assertFalse(self.controller._status_label.isHidden())
        self.assertTrue(self.controller._timer_label.isHidden())
        partial = self.controller._partial_label.frame()
        self.assertGreater(self.controller._status_label.frame().origin.y, partial.origin.y + partial.size.height)
        self.assertGreaterEqual(partial.origin.x, 0)
        self.assertLessEqual(partial.origin.x + partial.size.width, self.frame.size.width)
        self.panel.makeKeyAndOrderFront_.assert_not_called()
        self.panel.makeKeyWindow.assert_not_called()

    def test_updates_keep_unicode_intact_and_use_native_head_truncation(self):
        self._start_transcribing()
        self.controller.showPartial_("first")
        self.panel.setFrame_display_.reset_mock()
        self.controller._find_active_screen.reset_mock()
        text = ("긴 이전 문장 " * 100) + "👩🏽‍💻 e\u0301 한글\n마지막\t단어"

        self.controller.showPartial_(text)

        label = self.controller._partial_label
        self.assertEqual(label.stringValue(), " ".join(text.split()))
        self.assertEqual(label.maximumNumberOfLines(), 1)
        self.assertEqual(label.lineBreakMode(), NSLineBreakByTruncatingHead)
        self.panel.setFrame_display_.assert_not_called()
        self.controller._find_active_screen.assert_not_called()

    def test_empty_partial_does_not_expand_panel(self):
        self._start_transcribing()
        for text in (None, "", " \n\t "):
            self.controller.showPartial_(text)
        self._assert_compact()

    def test_recording_restores_dimensions_and_clears_previous_preview(self):
        self._start_transcribing()
        self.controller.showPartial_("previous")

        self.controller.showRecording()
        self.controller.showPartial_("late result")

        self._assert_compact()
        self.assertFalse(self.controller._timer_label.isHidden())
        self.assertTrue(self.controller._status_label.isHidden())
        self.assertTrue(self.controller._spinner.isHidden())
        self.controller.showTranscribing()
        self._assert_compact()

    def test_error_restores_compact_layout_and_rejects_late_preview(self):
        self._start_transcribing()
        self.controller.showPartial_("previous")

        self.controller.showError_("test error")
        self.controller.showPartial_("late result")

        self._assert_compact()
        self.assertEqual(self.controller._status_label.stringValue(), "test error")
        self.assertFalse(self.controller._status_label.isHidden())
        self.assertTrue(self.controller._spinner.isHidden())
        self.assertEqual(self.controller._status_label.frame().origin.y, overlay.CY - 10)

    def test_dismiss_clears_preview_and_rejects_late_updates(self):
        self._start_transcribing()
        self.controller.showPartial_("previous")

        self.controller.dismiss()
        self.controller.showPartial_("late result")

        self._assert_compact()
        self.panel.setAlphaValue_.assert_called_with(0.0)
        self.panel.orderOut_.assert_called_with(None)
        self.assertIsNone(self.controller._reposition_timer)
        self.assertIsNone(self.controller._update_timer)

    def test_error_timer_cannot_dismiss_retried_recording(self):
        self.controller.showError_("temporary error")
        timer = self.controller._error_dismiss_timer
        self.assertTrue(timer.isValid())
        self.controller.showRecording()
        self.panel.orderOut_.reset_mock()

        timer.fire()
        self.controller.dismissError_(timer)

        self.assertFalse(timer.isValid())
        self.assertIsNone(self.controller._error_dismiss_timer)
        self.panel.orderOut_.assert_not_called()
        self.assertFalse(self.controller._timer_label.isHidden())

    def test_error_timer_cannot_dismiss_transcription_preview(self):
        self.controller.showError_("temporary error")
        timer = self.controller._error_dismiss_timer
        self.controller.showTranscribing()
        self.controller.showPartial_("new transcription")
        self.panel.orderOut_.reset_mock()

        timer.fire()
        self.controller.dismissError_(timer)

        self.assertFalse(timer.isValid())
        self.assertIsNone(self.controller._error_dismiss_timer)
        self.panel.orderOut_.assert_not_called()
        self.assertEqual(self.controller._partial_label.stringValue(), "new transcription")

    def test_repeated_error_replaces_timer_and_only_current_timer_dismisses(self):
        self.controller.showError_("first error")
        old_timer = self.controller._error_dismiss_timer
        self.controller.showError_("second error")
        current_timer = self.controller._error_dismiss_timer
        self.panel.orderOut_.reset_mock()

        old_timer.fire()
        self.controller.dismissError_(old_timer)

        self.assertFalse(old_timer.isValid())
        self.assertTrue(current_timer.isValid())
        self.panel.orderOut_.assert_not_called()
        self.assertEqual(self.controller._status_label.stringValue(), "second error")
        current_timer.fire()
        self.panel.orderOut_.assert_called_once_with(None)
        self.assertFalse(current_timer.isValid())
        self.assertIsNone(self.controller._error_dismiss_timer)

    def test_manual_dismiss_invalidates_pending_error_timer(self):
        self.controller.showError_("temporary error")
        timer = self.controller._error_dismiss_timer

        self.controller.dismiss()
        self.panel.orderOut_.reset_mock()
        timer.fire()

        self.assertFalse(timer.isValid())
        self.assertIsNone(self.controller._error_dismiss_timer)
        self.panel.orderOut_.assert_not_called()


if __name__ == "__main__":
    unittest.main()

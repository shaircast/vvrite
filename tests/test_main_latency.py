"""Dictation lifecycle tests without microphones, event taps or real pastes."""

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from vvrite import main


class TestMainLatency(unittest.TestCase):
    def setUp(self):
        self.prefs = SimpleNamespace(
            max_tokens=4096,
            custom_words="useAuth, vvrite",
            asr_language="Korean",
            mic_device="test microphone",
            sound_start="start sound",
            start_volume=0.4,
            sound_stop="stop sound",
            stop_volume=0.6,
        )
        self.recorder = Mock()
        self.sessions = []
        self.pending = []
        self.session_factory = self._patch("DictationSession", side_effect=self._new_session)
        self._patch("Preferences", return_value=self.prefs)
        self._patch("Recorder", return_value=self.recorder)
        self._patch("NSLog")
        updater_patch = patch.object(main.updater, "SparkleUpdater")
        updater_patch.start()
        self.addCleanup(updater_patch.stop)
        sounds_patch = patch.object(main.sounds, "play")
        self.sounds = sounds_patch.start()
        self.addCleanup(sounds_patch.stop)

        self.delegate = main.AppDelegate.alloc().init()
        self.delegate._overlay = Mock()
        self.delegate._status_bar = Mock()
        self.dispatch = Mock(side_effect=self._enqueue)
        self.delegate.performSelectorOnMainThread_withObject_waitUntilDone_ = self.dispatch

    def _patch(self, name, **kwargs):
        patcher = patch.object(main, name, **kwargs)
        mock = patcher.start()
        self.addCleanup(patcher.stop)
        return mock

    def _new_session(self, transcribe, *, on_partial):
        session = Mock()
        session.latest_text = ""
        session.completed_segments = 0
        session.used_fallback = False
        session.finish.return_value = "recognized words"
        session.transcribe_callback = transcribe
        session.partial_callback = on_partial
        self.sessions.append(session)
        return session

    def _enqueue(self, selector, payload, wait):
        self.assertFalse(wait, "latency callbacks must not block on the main run loop")
        self.pending.append((selector, payload))

    def _deliver(self, selector):
        for index, (queued_selector, payload) in enumerate(self.pending):
            if queued_selector == selector:
                self.pending.pop(index)
                getattr(self.delegate, selector.replace(":", "_"))(payload)
                return
        self.fail(f"No queued callback for {selector}: {self.pending!r}")

    def _start(self):
        self.delegate.toggleRecording()
        return self.sessions[-1]

    def test_capture_feeds_session_from_start_and_freezes_recognition_preferences(self):
        events = []
        self.session_factory.side_effect = lambda *args, **kwargs: (
            events.append("session"), self._new_session(*args, **kwargs)
        )[1]
        self.recorder.start.side_effect = lambda **kwargs: events.append("capture")

        session = self._start()

        self.assertEqual(events, ["session", "capture"])
        args = self.recorder.start.call_args.kwargs
        self.assertEqual(args["device"], "test microphone")
        self.assertEqual(args["audio_callback"], session.feed)
        self.assertTrue(self.delegate._recording)
        self.sounds.assert_not_called()
        self.assertIn(("showRecordingUI:", None), self.pending)
        samples = np.array([1, 2, 3], dtype=np.int16)
        args["audio_callback"](samples, 16000)
        session.feed.assert_called_once_with(samples, 16000)

        self.prefs.max_tokens = 8
        self.prefs.custom_words = "changed during recording"
        self.prefs.asr_language = "English"
        partial, cancel = Mock(), Mock(return_value=False)
        with patch.object(main.transcriber, "transcribe_audio", return_value="text") as infer:
            result = session.transcribe_callback(
                samples, 16000, on_partial=partial, should_cancel=cancel
            )
        self.assertEqual(result, "text")
        frozen = infer.call_args.args[2]
        self.assertEqual((frozen.max_tokens, frozen.custom_words, frozen.asr_language),
                         (4096, "useAuth, vvrite", "Korean"))
        self.assertIs(infer.call_args.kwargs["on_partial"], partial)
        self.assertIs(infer.call_args.kwargs["should_cancel"], cancel)

    def test_capture_sound_and_levels_are_dispatched_to_main_selectors(self):
        self._start()
        self.sounds.assert_not_called()
        level_callback = self.recorder.start.call_args.kwargs["level_callback"]
        level_callback(0.25)
        self.assertIn(("updateRecordingLevel:", 0.25), self.pending)

        self._deliver("showRecordingUI:")
        self.sounds.assert_called_once_with("start sound", 0.4)
        self.delegate._overlay.showRecording.assert_called_once()
        self.delegate._status_bar.setRecording_.assert_called_with(True)
        self._deliver("updateRecordingLevel:")
        self.assertEqual(self.delegate._overlay._current_level, 0.25)
        self.assertTrue(self.delegate.respondsToSelector_("updateRecordingLevel:"))

    def test_project_switch_during_recording_does_not_change_inflight_segments(self):
        self.prefs.active_vocabulary_id = "frontend"
        self.prefs.project_vocabularies = [
            {"id": "frontend", "name": "Frontend", "words": "refreshToken"},
            {"id": "backend", "name": "Backend", "words": "refresh_token"},
        ]
        session = self._start()
        self.prefs.active_vocabulary_id = "backend"
        self.prefs.project_vocabularies[0]["words"] = "changed"
        with patch.object(main.transcriber, "transcribe_audio", return_value="refreshToken") as infer:
            session.transcribe_callback(np.ones(10, dtype=np.int16), 16000)
            self.assertEqual(infer.call_args.args[2].project_words, "refreshToken")
            self.delegate.cancelRecording()
            self._deliver("dismissAndResetUI:")
            next_session = self._start()
            next_session.transcribe_callback(np.ones(10, dtype=np.int16), 16000)
            self.assertEqual(infer.call_args.args[2].project_words, "refresh_token")
        self.assertTrue(self.delegate.respondsToSelector_("transcriptionPartial:"))

    def test_stop_passes_in_memory_audio_and_original_session_to_worker(self):
        session = self._start()
        audio = (np.array([1, 2, 3], dtype=np.int16), 16000)
        self.recorder.stop_audio.return_value = audio
        with patch.object(main.threading, "Thread") as worker:
            self.delegate.toggleRecording()

        self.recorder.stop_audio.assert_called_once_with()
        self.recorder.stop.assert_not_called()
        self.assertFalse(self.delegate._recording)
        self.assertTrue(self.delegate._busy)
        self.assertIn(("showTranscribingUI:", None), self.pending)
        arguments = worker.call_args.kwargs
        self.assertEqual(arguments["target"], self.delegate._transcribe_and_paste)
        self.assertIs(arguments["args"][0], audio)
        self.assertIs(arguments["args"][2], session)
        self.assertTrue(arguments["daemon"])
        worker.return_value.start.assert_called_once_with()
        with patch.object(main, "paste_and_restore") as paste:
            arguments["target"](*arguments["args"])
        session.finish.assert_called_once_with(audio)
        self.assertEqual(paste.call_args.args, ("recognized words",))
        self.assertTrue(callable(paste.call_args.kwargs["on_paste"]))

    def test_transcribing_ui_plays_stop_sound_and_shows_existing_prefix(self):
        session = self._start()
        session.latest_text = "already recognized"
        self.delegate.showTranscribingUI_(None)
        self.sounds.assert_called_once_with("stop sound", 0.6)
        self.delegate._overlay.showTranscribing.assert_called_once_with()
        self.delegate._overlay.showPartial_.assert_called_once_with("already recognized")
        self.delegate._status_bar.setRecording_.assert_called_once_with(False)

    def test_cancel_stops_session_and_discards_without_finalizing_audio(self):
        session = self._start()

        self.delegate.cancelRecording()

        session.cancel.assert_called_once_with()
        session.finish.assert_not_called()
        self.recorder.discard.assert_called_once_with()
        self.recorder.stop.assert_not_called()
        self.recorder.stop_audio.assert_not_called()
        self.assertFalse(self.delegate._recording)
        self.assertTrue(self.delegate._busy)
        self._deliver("dismissAndResetUI:")
        self.assertFalse(self.delegate._busy)
        self.delegate._overlay.dismiss.assert_called_once_with()

    def test_short_push_to_talk_discards_and_cancels_without_transcription(self):
        with patch.object(main.time, "monotonic", return_value=10.0):
            self.delegate.startRecordingPTT()
        with patch.object(main.time, "monotonic", return_value=10.1):
            self.delegate.stopRecordingPTT()

        self.sessions[0].cancel.assert_called_once_with()
        self.sessions[0].finish.assert_not_called()
        self.recorder.discard.assert_called_once_with()
        self.recorder.stop.assert_not_called()
        self.recorder.stop_audio.assert_not_called()
        self._deliver("dismissAndResetUI:")
        self.assertFalse(self.delegate._busy)

    def test_start_failure_cancels_session_and_reports_error_on_main(self):
        self.recorder.start.side_effect = RuntimeError("microphone unavailable")
        session = self._start()
        session.cancel.assert_called_once_with()
        self.assertFalse(self.delegate._recording)
        self.assertIn(("showErrorUI:", "microphone unavailable"), self.pending)
        self.sounds.assert_not_called()

    def test_failed_start_cannot_be_retried_before_queued_error_is_handled(self):
        self.recorder.start.side_effect = RuntimeError("microphone unavailable")
        self._start()
        self.recorder.start.side_effect = None

        self.delegate.toggleRecording()

        self.assertEqual(self.recorder.start.call_count, 1)
        self.assertFalse(self.delegate._recording)
        self._deliver("showErrorUI:")
        self.delegate.toggleRecording()
        self.assertEqual(self.recorder.start.call_count, 2)
        self.assertTrue(self.delegate._recording)

    def test_stop_failure_cancels_session_and_resets_busy_on_main(self):
        session = self._start()
        self.recorder.stop_audio.side_effect = RuntimeError("microphone disconnected")
        with patch.object(main.threading, "Thread") as worker:
            self.delegate.toggleRecording()
        session.cancel.assert_called_once_with()
        worker.assert_not_called()
        self._deliver("showErrorUI:")
        self.assertFalse(self.delegate._busy)
        self.delegate._overlay.showError_.assert_called_once_with("microphone disconnected")

    def test_empty_capture_cancels_session_without_starting_finish_worker(self):
        session = self._start()
        self.recorder.stop_audio.return_value = None
        with patch.object(main.threading, "Thread") as worker:
            self.delegate.toggleRecording()
        session.cancel.assert_called_once_with()
        session.finish.assert_not_called()
        worker.assert_not_called()
        self._deliver("transcriptionComplete:")
        self.assertFalse(self.delegate._busy)

    def test_paste_callback_completes_ui_before_cleanup_and_allows_next_capture(self):
        self._exercise_delayed_cleanup(fail_cleanup=False)

    def test_late_cleanup_error_does_not_reset_subsequent_recording(self):
        self._exercise_delayed_cleanup(fail_cleanup=True)

    def _exercise_delayed_cleanup(self, *, fail_cleanup):
        session = self._start()
        self._deliver("showRecordingUI:")
        self.delegate._recording = False
        self.delegate._busy = True
        posted = threading.Event()
        release_cleanup = threading.Event()
        errors = []

        def paste(text, *, on_paste):
            on_paste()
            posted.set()
            if not release_cleanup.wait(3):
                raise TimeoutError("test did not release clipboard cleanup")
            if fail_cleanup:
                raise RuntimeError("clipboard cleanup failed")

        def finish():
            try:
                self.delegate._transcribe_and_paste((np.array([1], dtype=np.int16), 16000), 0.0, session)
            except Exception as exc:
                errors.append(exc)

        with patch.object(main, "paste_and_restore", side_effect=paste):
            worker = threading.Thread(target=finish)
            worker.start()
            try:
                self.assertTrue(posted.wait(3))
                self.assertTrue(worker.is_alive(), "cleanup should still be pending")
                self.assertEqual(self.delegate._last_dictation_text, "recognized words")
                self._deliver("transcriptionComplete:")
                self.assertFalse(self.delegate._busy)
                self.delegate._overlay.dismiss.assert_called_once_with()
                self.delegate.toggleRecording()
                self._deliver("showRecordingUI:")
                self.assertTrue(self.delegate._recording)
                self.assertEqual(len(self.sessions), 2)
                self.assertEqual(self.recorder.start.call_count, 2)
                self.assertEqual(self.pending, [])
            finally:
                release_cleanup.set()
                worker.join(3)

        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertTrue(self.delegate._recording)
        self.assertFalse(self.delegate._busy)
        self.assertEqual(self.pending, [])
        self.delegate._overlay.dismiss.assert_called_once_with()
        self.delegate._overlay.showError_.assert_not_called()

    def test_partial_selector_rejects_stale_recording_and_completed_updates(self):
        self._start()
        session_id = self.delegate._dictation_id
        show = self.delegate._overlay.showPartial_
        self.delegate.transcriptionPartial_((session_id, "during recording"))
        show.assert_not_called()
        self.delegate._recording = False
        self.delegate._busy = True
        self.delegate.transcriptionPartial_((session_id - 1, "old session"))
        show.assert_not_called()
        self.delegate.transcriptionPartial_((session_id, "current"))
        show.assert_called_once_with("current")
        show.reset_mock()
        self.delegate._busy = False
        self.delegate.transcriptionPartial_((session_id, "after paste"))
        show.assert_not_called()
        self._start()
        self.delegate._recording = False
        self.delegate._busy = True
        self.delegate.transcriptionPartial_((session_id, "old queued result"))
        show.assert_not_called()

    def test_partial_callback_is_throttled_and_uses_main_thread_selector(self):
        session = self._start()
        session.partial_callback("while recording")
        self.assertEqual(self.pending, [("showRecordingUI:", None)])
        self.delegate._recording = False
        self.delegate._busy = True
        with patch.object(main.time, "monotonic", side_effect=[10.0, 10.02, 10.06]):
            session.partial_callback("first")
            session.partial_callback("too soon")
            session.partial_callback("latest")
        partials = [payload for name, payload in self.pending if name == "transcriptionPartial:"]
        self.assertEqual(partials, [(self.delegate._dictation_id, "first"),
                                    (self.delegate._dictation_id, "latest")])
        self.delegate._busy = False
        self._start()
        self.delegate._recording = False
        session.partial_callback("old worker")
        self.assertEqual(len([name for name, _ in self.pending if name == "transcriptionPartial:"]), 2)


if __name__ == "__main__":
    unittest.main()

"""Deterministic pause segmentation, fallback, and cancellation tests."""

import threading
import unittest

import numpy as np

from vvrite.dictation import DictationSession


class FakeTranscriber:
    """Record exact inference input and optionally block specific calls."""

    def __init__(self, *, responses=(), errors=None, blocked=(), honor_cancel=True):
        self.calls = []
        self.responses = responses
        self.errors = errors or {}
        self.honor_cancel = honor_cancel
        self._lock = threading.Lock()
        self.entered = [threading.Event() for _ in range(20)]
        self.release = [threading.Event() for _ in range(20)]
        for index, event in enumerate(self.release):
            if index not in blocked:
                event.set()

    def __call__(self, samples, sample_rate, *, on_partial, should_cancel):
        with self._lock:
            index = len(self.calls)
            self.calls.append((samples.copy(), sample_rate, threading.get_ident()))
        self.entered[index].set()
        if not self.release[index].wait(5):
            raise AssertionError("test did not release fake inference")
        # Publish even after cancellation to verify the session suppresses late
        # updates from a backend that is finishing an already-started token.
        on_partial(f"draft {index + 1}")
        if self.honor_cancel and should_cancel():
            return ""
        if index in self.errors:
            raise self.errors[index]
        return self.responses[index] if index < len(self.responses) else f"part {index + 1}"

    def unblock(self):
        for event in self.release:
            event.set()


class TestDictationSession(unittest.TestCase):
    def setUp(self):
        self.sessions = []
        self.transcribers = []

    def tearDown(self):
        for session in self.sessions:
            session.cancel()
        for transcriber in self.transcribers:
            transcriber.unblock()
        for session in self.sessions:
            session._thread.join(timeout=5)
            self.assertFalse(session._thread.is_alive(), "session worker leaked")

    def make_session(self, **kwargs):
        options = kwargs.pop("fake_options", {})
        transcriber = FakeTranscriber(**options)
        session = DictationSession(
            transcriber,
            min_segment_seconds=kwargs.pop("min_segment_seconds", 0.3),
            pause_seconds=kwargs.pop("pause_seconds", 0.1),
            **kwargs,
        )
        self.transcribers.append(transcriber)
        self.sessions.append(session)
        return session, transcriber

    @staticmethod
    def block(rate, seconds, value):
        result = np.full(round(rate * seconds), value, dtype=np.int16)
        result.flags.writeable = False
        return result

    @staticmethod
    def feed_all(session, chunks, rate):
        for chunk in chunks:
            session.feed(chunk, rate)
        return np.concatenate(chunks)

    def finish_async(self, session, full_audio):
        result = {}
        done = threading.Event()

        def finish():
            try:
                result["text"] = session.finish(full_audio)
            except Exception as exc:
                result["error"] = exc
            finally:
                done.set()

        thread = threading.Thread(target=finish, daemon=True)
        thread.start()
        return done, result

    def finish(self, session, full_audio):
        done, result = self.finish_async(session, full_audio)
        self.assertTrue(done.wait(5), "finish did not complete")
        if "error" in result:
            raise result["error"]
        return result["text"]

    def test_exact_sample_coverage_and_order_across_pauses_and_sample_rates(self):
        for rate in (8000, 11025, 16000, 22050, 32000, 44100, 48000, 88200, 96000):
            with self.subTest(sample_rate=rate):
                session, transcriber = self.make_session()
                chunks = [
                    self.block(rate, 0.2, 2100),
                    self.block(rate, 0.12, 0),
                    self.block(rate, 0.2, -3100),
                    self.block(rate, 0.12, 0),
                    self.block(rate, 0.05, 4100),
                ]
                full = self.feed_all(session, chunks, rate)
                result = self.finish(session, (full, rate))

                self.assertEqual(result, "part 1 part 2 part 3")
                self.assertEqual(session.completed_segments, 2)
                self.assertFalse(session.used_fallback)
                self.assertEqual(len(transcriber.calls), 3)
                np.testing.assert_array_equal(
                    np.concatenate([call[0] for call in transcriber.calls]), full
                )
                self.assertTrue(all(call[1] == rate for call in transcriber.calls))
                self.assertEqual(len({call[2] for call in transcriber.calls}), 1)
                self.assertNotEqual(transcriber.calls[0][2], threading.get_ident())

    def test_prefix_inference_starts_before_recording_finishes(self):
        rate = 16000
        session, transcriber = self.make_session(fake_options={"blocked": (0,)})
        prefix = [self.block(rate, 0.2, 2000), self.block(rate, 0.1, 0)]
        full_prefix = self.feed_all(session, prefix, rate)

        self.assertTrue(transcriber.entered[0].wait(5))
        self.assertFalse(session._done.is_set())
        # Capture can continue while inference is still blocked.
        tail = self.block(rate, 0.05, 4000)
        session.feed(tail, rate)
        transcriber.release[0].set()

        self.assertEqual(
            self.finish(session, (np.concatenate([full_prefix, tail]), rate)),
            "part 1 part 2",
        )

    def test_continuous_speech_is_not_cut_at_maximum_duration(self):
        rate = 16000
        session, transcriber = self.make_session()
        chunks = [self.block(rate, 0.1, 2000 + i) for i in range(25)]
        full = self.feed_all(session, chunks, rate)

        self.assertEqual(self.finish(session, (full, rate)), "part 1")
        self.assertEqual(session.completed_segments, 0)
        self.assertEqual(len(transcriber.calls), 1)
        np.testing.assert_array_equal(transcriber.calls[0][0], full)

    def test_slow_prefix_inference_preserves_order_of_queued_audio(self):
        rate = 16000
        session, transcriber = self.make_session(fake_options={"blocked": (0,)})
        chunks = [
            self.block(rate, 0.2, 2000), self.block(rate, 0.1, 0),
            self.block(rate, 0.2, 3000), self.block(rate, 0.1, 0),
            self.block(rate, 0.05, 4000),
        ]
        self.feed_all(session, chunks[:2], rate)
        self.assertTrue(transcriber.entered[0].wait(5))
        self.feed_all(session, chunks[2:], rate)
        full = np.concatenate(chunks)
        done, result = self.finish_async(session, (full, rate))

        self.assertFalse(done.is_set())
        self.assertEqual(len(transcriber.calls), 1)
        transcriber.release[0].set()

        self.assertTrue(done.wait(5))
        self.assertEqual(result, {"text": "part 1 part 2 part 3"})
        self.assertEqual(session.completed_segments, 2)
        np.testing.assert_array_equal(
            np.concatenate([call[0] for call in transcriber.calls]), full
        )

    def test_short_pauses_do_not_accumulate_across_speech(self):
        rate = 16000
        session, transcriber = self.make_session()
        chunks = [
            self.block(rate, 0.2, 2000), self.block(rate, 0.05, 0),
            self.block(rate, 0.2, 3000), self.block(rate, 0.05, 0),
            self.block(rate, 0.2, 4000),
        ]
        full = self.feed_all(session, chunks, rate)

        self.finish(session, (full, rate))

        self.assertEqual(len(transcriber.calls), 1)
        np.testing.assert_array_equal(transcriber.calls[0][0], full)

    def test_both_minimum_duration_and_pause_duration_are_required(self):
        rate = 16000
        session, transcriber = self.make_session(min_segment_seconds=0.5)
        chunks = [
            self.block(rate, 0.1, 2000), self.block(rate, 0.1, 0),
            self.block(rate, 0.2, 3000), self.block(rate, 0.1, 0),
            self.block(rate, 0.02, 4000),
        ]
        full = self.feed_all(session, chunks, rate)

        self.finish(session, (full, rate))

        self.assertEqual(session.completed_segments, 1)
        self.assertEqual(len(transcriber.calls), 2)
        np.testing.assert_array_equal(transcriber.calls[0][0], np.concatenate(chunks[:4]))

    def test_pause_crossing_callback_boundary_keeps_every_sample_once(self):
        rate = 16000
        session, transcriber = self.make_session()
        mixed = np.concatenate([self.block(rate, 0.01, 3000), self.block(rate, 0.04, 0)])
        chunks = [
            self.block(rate, 0.21, 2000), mixed,
            self.block(rate, 0.05, 0), self.block(rate, 0.05, 0),
            self.block(rate, 0.01, 4000),
        ]
        full = self.feed_all(session, chunks, rate)

        self.finish(session, (full, rate))

        self.assertEqual(session.completed_segments, 1)
        np.testing.assert_array_equal(
            np.concatenate([call[0] for call in transcriber.calls]), full
        )

    def test_quiet_speech_is_preserved_in_final_tail(self):
        rate = 16000
        session, transcriber = self.make_session()
        chunks = [
            self.block(rate, 0.2, 2000), self.block(rate, 0.1, 0),
            self.block(rate, 0.01, 1),
        ]
        full = self.feed_all(session, chunks, rate)

        self.finish(session, (full, rate))

        self.assertEqual(len(transcriber.calls), 2)
        np.testing.assert_array_equal(transcriber.calls[-1][0], chunks[-1])

    def test_prefix_failure_discards_partial_text_and_retries_complete_recording(self):
        rate = 16000
        partials = []
        session, transcriber = self.make_session(
            on_partial=partials.append,
            fake_options={"errors": {1: RuntimeError("prefix failed")},
                          "responses": ("first prefix", "", "whole recording")},
        )
        chunks = [
            self.block(rate, 0.2, 2000), self.block(rate, 0.1, 0),
            self.block(rate, 0.2, 3000), self.block(rate, 0.1, 0),
            self.block(rate, 0.05, 4000),
        ]
        full = self.feed_all(session, chunks, rate)

        self.assertEqual(self.finish(session, (full, rate)), "whole recording")
        self.assertTrue(session.used_fallback)
        self.assertEqual(session.completed_segments, 1)
        self.assertEqual(len(transcriber.calls), 3)
        np.testing.assert_array_equal(transcriber.calls[-1][0], full)
        self.assertEqual(partials[-1], "draft 3")

    def test_tail_failure_retries_complete_recording_without_prefix_duplication(self):
        rate = 16000
        session, transcriber = self.make_session(fake_options={
            "errors": {1: RuntimeError("tail failed")},
            "responses": ("prefix", "", "complete"),
        })
        chunks = [
            self.block(rate, 0.2, 2000), self.block(rate, 0.1, 0),
            self.block(rate, 0.05, 4000),
        ]
        full = self.feed_all(session, chunks, rate)

        self.assertEqual(self.finish(session, (full, rate)), "complete")
        self.assertTrue(session.used_fallback)
        self.assertEqual(len(transcriber.calls), 3)
        np.testing.assert_array_equal(transcriber.calls[-1][0], full)

    def test_fallback_failure_is_reported_instead_of_partial_success(self):
        rate = 16000
        fallback_error = RuntimeError("full recording also failed")
        session, transcriber = self.make_session(fake_options={
            "errors": {0: RuntimeError("prefix failed"), 1: fallback_error},
        })
        full = self.feed_all(session, [
            self.block(rate, 0.2, 2000), self.block(rate, 0.1, 0),
        ], rate)

        with self.assertRaises(RuntimeError) as raised:
            self.finish(session, (full, rate))

        self.assertIs(raised.exception, fallback_error)
        self.assertEqual(len(transcriber.calls), 2)

    def test_unsegmented_failure_does_not_retry_identical_full_input(self):
        rate = 16000
        failure = RuntimeError("whole recording failed")
        session, transcriber = self.make_session(fake_options={"errors": {0: failure}})
        full = self.feed_all(session, [self.block(rate, 0.2, 2000)], rate)

        with self.assertRaises(RuntimeError) as raised:
            self.finish(session, (full, rate))

        self.assertIs(raised.exception, failure)
        self.assertFalse(session.used_fallback)
        self.assertEqual(len(transcriber.calls), 1)

    def test_missing_feed_chunks_use_complete_authoritative_recording(self):
        rate = 16000
        for missing in ("first", "middle", "last", "all"):
            with self.subTest(missing=missing):
                session, transcriber = self.make_session()
                chunks = [
                    self.block(rate, 0.2, 2000), self.block(rate, 0.1, 0),
                    self.block(rate, 0.05, 4000),
                ]
                omitted = {"first": {0}, "middle": {1}, "last": {2}, "all": {0, 1, 2}}[missing]
                for index, chunk in enumerate(chunks):
                    if index not in omitted:
                        session.feed(chunk, rate)
                full = np.concatenate(chunks)

                result = self.finish(session, (full, rate))

                self.assertTrue(session.used_fallback)
                np.testing.assert_array_equal(transcriber.calls[-1][0], full)
                self.assertEqual(result, f"part {len(transcriber.calls)}")

    def test_changed_feed_sample_rate_uses_full_recording_rate(self):
        session, transcriber = self.make_session()
        first = self.block(16000, 0.2, 2000)
        second = self.block(16000, 0.1, 3000)
        session.feed(first, 16000)
        session.feed(second, 48000)
        full = np.concatenate([first, second])

        self.finish(session, (full, 16000))

        self.assertTrue(session.used_fallback)
        self.assertEqual(transcriber.calls[-1][1], 16000)
        np.testing.assert_array_equal(transcriber.calls[-1][0], full)

    def test_duplicate_feed_chunks_use_authoritative_recording_once(self):
        rate = 16000
        session, transcriber = self.make_session()
        chunks = [self.block(rate, 0.2, 2000), self.block(rate, 0.1, 0)]
        full = self.feed_all(session, chunks, rate)
        session.feed(chunks[0], rate)

        result = self.finish(session, (full, rate))

        self.assertTrue(session.used_fallback)
        self.assertEqual(result, f"part {len(transcriber.calls)}")
        np.testing.assert_array_equal(transcriber.calls[-1][0], full)

    def test_authoritative_sample_rate_mismatch_uses_full_recording_rate(self):
        session, transcriber = self.make_session()
        full = self.feed_all(session, [self.block(16000, 0.2, 2000)], 48000)

        self.finish(session, (full, 16000))

        self.assertTrue(session.used_fallback)
        self.assertEqual(transcriber.calls[-1][1], 16000)

    def test_digital_silence_does_not_invoke_recognition(self):
        rate = 16000
        session, transcriber = self.make_session()
        full = self.feed_all(session, [self.block(rate, 0.1, 0)] * 30, rate)

        self.assertEqual(self.finish(session, (full, rate)), "")
        self.assertEqual(transcriber.calls, [])

    def test_exactly_silent_tail_does_not_trigger_an_extra_inference(self):
        rate = 16000
        session, transcriber = self.make_session()
        full = self.feed_all(session, [
            self.block(rate, 0.2, 2000), self.block(rate, 0.1, 0),
            self.block(rate, 0.2, 0),
        ], rate)

        self.assertEqual(self.finish(session, (full, rate)), "part 1")
        self.assertEqual(len(transcriber.calls), 1)

    def test_empty_recording_needs_no_inference(self):
        session, transcriber = self.make_session()

        self.assertEqual(self.finish(session, (np.empty(0, dtype=np.int16), 16000)), "")
        self.assertEqual(transcriber.calls, [])

    def test_cancel_during_prefix_suppresses_late_updates_and_next_session_is_isolated(self):
        rate = 16000
        old_partials, new_partials = [], []
        old, old_transcriber = self.make_session(
            on_partial=old_partials.append,
            fake_options={"blocked": (0,), "honor_cancel": False,
                          "responses": ("stale text",)},
        )
        old_full = self.feed_all(old, [
            self.block(rate, 0.2, 2000), self.block(rate, 0.1, 0),
        ], rate)
        self.assertTrue(old_transcriber.entered[0].wait(5))

        old.cancel()
        new, new_transcriber = self.make_session(
            on_partial=new_partials.append,
            fake_options={"responses": ("new text",)},
        )
        new_full = self.feed_all(new, [self.block(rate, 0.2, 4000)], rate)
        self.assertEqual(self.finish(new, (new_full, rate)), "new text")
        old_transcriber.release[0].set()

        self.assertEqual(self.finish(old, (old_full, rate)), "")
        self.assertEqual(old_partials, [])
        self.assertEqual(new_partials, ["draft 1"])
        self.assertEqual(len(new_transcriber.calls), 1)
        self.assertEqual(len(old_transcriber.calls), 1)

    def test_cancel_during_final_inference_returns_no_stale_result(self):
        rate = 16000
        partials = []
        session, transcriber = self.make_session(
            on_partial=partials.append,
            fake_options={"blocked": (0,), "honor_cancel": False},
        )
        full = self.feed_all(session, [self.block(rate, 0.2, 2000)], rate)
        done, result = self.finish_async(session, (full, rate))
        self.assertTrue(transcriber.entered[0].wait(5))
        session.cancel()
        transcriber.release[0].set()

        self.assertTrue(done.wait(5))
        self.assertEqual(result, {"text": ""})
        self.assertEqual(partials, [])

    def test_cancel_before_finish_needs_no_inference(self):
        session, transcriber = self.make_session()
        session.cancel()
        session.feed(np.ones(1600, dtype=np.int16), 16000)
        self.assertTrue(session._done.wait(5))

        self.assertEqual(self.finish(session, (np.ones(1600, dtype=np.int16), 16000)), "")
        self.assertEqual(transcriber.calls, [])
        self.assertIsNone(session._full_audio)

    def test_partial_updates_include_only_completed_prefixes(self):
        rate = 16000
        partials = []
        session, _ = self.make_session(
            on_partial=partials.append,
            fake_options={"responses": ("first", "second")},
        )
        full = self.feed_all(session, [
            self.block(rate, 0.2, 2000), self.block(rate, 0.1, 0),
            self.block(rate, 0.05, 4000),
        ], rate)

        self.assertEqual(self.finish(session, (full, rate)), "first second")
        self.assertEqual(partials, ["draft 1", "first draft 2"])

    def test_feed_after_finish_is_ignored(self):
        rate = 16000
        session, transcriber = self.make_session()
        full = self.feed_all(session, [self.block(rate, 0.2, 2000)], rate)
        self.finish(session, (full, rate))

        session.feed(self.block(rate, 0.2, 3000), rate)

        self.assertTrue(session._queue.empty())
        self.assertEqual(len(transcriber.calls), 1)


if __name__ == "__main__":
    unittest.main()

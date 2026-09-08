"""Overlap transcription with long recordings at conservative pause boundaries.

Audio callbacks only enqueue owned PCM blocks. A single session worker consumes
them in order and retains no speculative output in the destination application.
Every sample belongs to exactly one segment; continuous speech is never forcibly
split. The caller retains the complete recording for recovery if any segment fails.
"""

from __future__ import annotations

import queue
import threading

import numpy as np


_FINISH = object()


class DictationSession:
    def __init__(self, transcribe, *, on_partial=None, min_segment_seconds=6.0,
                 pause_seconds=0.7):
        self._transcribe = transcribe
        self._on_partial = on_partial
        self._min_segment_seconds = min_segment_seconds
        self._pause_seconds = pause_seconds
        self._queue = queue.SimpleQueue()
        self._cancelled = threading.Event()
        self._done = threading.Event()
        self._full_audio = None
        self._result = ""
        self._error = None
        self._closed = False
        self._texts = []
        self.completed_segments = 0
        self.used_fallback = False
        self.latest_text = ""
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="vvrite-dictation")
        self._thread.start()

    def feed(self, samples, sample_rate):
        """Nonblocking capture callback; samples must be owned and immutable."""
        if not self._closed:
            self._queue.put((samples, sample_rate))

    def cancel(self):
        self._closed = True
        self._cancelled.set()
        self._queue.put(_FINISH)

    def finish(self, full_audio):
        """Call only after the recorder has stopped delivering callbacks."""
        if self._cancelled.is_set():
            return ""
        self._closed = True
        self._full_audio = full_audio
        self._queue.put(_FINISH)
        self._done.wait()
        # Also release the fallback copy if the worker failed before finish()
        # supplied it (its finally block may already have run).
        self._full_audio = None
        if self._cancelled.is_set():
            return ""
        if self._error is not None:
            raise self._error
        return self._result

    def _publish(self, text):
        self.latest_text = " ".join([*self._texts, text]).strip()
        if self._on_partial and not self._cancelled.is_set():
            self._on_partial(self.latest_text)

    def _infer(self, samples, sample_rate):
        return self._transcribe(
            samples, sample_rate, on_partial=self._publish,
            should_cancel=self._cancelled.is_set,
        )

    @staticmethod
    def _quiet(samples):
        # A boundary hint only: never remove samples based on this threshold.
        # Both RMS and peak must be low for the entire pause. No adaptive gate
        # that could progressively classify a quiet speaker as background noise.
        values = samples.astype(np.float32) / 32768.0
        return (not values.size or
                (np.max(np.abs(values)) < 0.015 and
                 np.mean(values * values) < 0.003 ** 2))

    def _run(self):
        frames = []
        count = quiet_count = 0
        received = 0
        has_signal = False
        sample_rate = None
        failed = False
        try:
            while not self._cancelled.is_set():
                item = self._queue.get()
                if item is _FINISH:
                    break
                samples, rate = item
                received += len(samples)
                if failed:
                    continue
                if sample_rate is not None and rate != sample_rate:
                    failed = True
                    frames.clear()
                    continue
                sample_rate = rate
                frames.append(samples)
                count += len(samples)
                quiet = self._quiet(samples)
                has_signal = has_signal or not quiet
                quiet_count = quiet_count + len(samples) if quiet else 0
                if (has_signal and count >= self._min_segment_seconds * rate and
                        quiet_count >= self._pause_seconds * rate):
                    try:
                        text = self._infer(np.concatenate(frames), rate)
                        if text:
                            self._texts.append(text)
                        self.completed_segments += 1
                    except Exception:
                        # The final full recording is authoritative. A failed
                        # prefix must not lose words or duplicate prior text.
                        failed = True
                    frames.clear()
                    count = quiet_count = 0
                    has_signal = False

            if self._cancelled.is_set():
                return
            if not np.any(self._full_audio[0]):
                return
            if (received != len(self._full_audio[0]) or
                    sample_rate != self._full_audio[1]):
                failed = True
            if failed:
                self.used_fallback = True
                self._texts.clear()
                samples, rate = self._full_audio
                self._result = self._infer(samples, rate)
            else:
                if frames:
                    tail = np.concatenate(frames)
                    # Only exact digital zero may be omitted after a completed
                    # segment. Quiet real speech still reaches the recognizer.
                    if not self.completed_segments or np.any(tail):
                        try:
                            text = self._infer(tail, sample_rate)
                        except Exception:
                            if not self.completed_segments or self._cancelled.is_set():
                                raise
                            self.used_fallback = True
                            self._texts.clear()
                            samples, rate = self._full_audio
                            text = self._infer(samples, rate)
                        if text:
                            self._texts.append(text)
                self._result = " ".join(self._texts).strip()
        except Exception as exc:
            if not self._cancelled.is_set():
                self._error = exc
        finally:
            if self._cancelled.is_set():
                self._texts.clear()
                self._result = self.latest_text = ""
            self._full_audio = None
            frames.clear()
            while not self._queue.empty():
                self._queue.get_nowait()
            self._done.set()

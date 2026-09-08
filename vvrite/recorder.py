"""Microphone recording using sounddevice."""

import logging
import os
import tempfile
import time
from typing import Callable

import numpy as np
import sounddevice as sd
import soundfile as sf

from vvrite.audio_devices import get_preferred_input_device, refresh_portaudio_device_list
from vvrite.locales import t
from vvrite.preferences import CHANNELS

logger = logging.getLogger(__name__)

# The recording overlay needs animation-rate updates, not one main-thread event
# for every audio hardware buffer.
_LEVEL_INTERVAL = 1.0 / 30.0


def _compute_rms(data: np.ndarray) -> float:
    """Compute RMS level normalized to 0.0-1.0 range for int16 audio."""
    float_data = data.astype(np.float64)
    rms = np.sqrt(np.mean(float_data ** 2))
    return min(rms / 32768.0, 1.0)


class Recorder:
    def __init__(self):
        self._frames: list[np.ndarray] = []
        self._stream = None
        self._stream_samplerate = None
        self._level_callback: Callable[[float], None] | None = None
        self._audio_callback: Callable[[np.ndarray, int], None] | None = None
        self._last_level_time = None

    def start(self, device=None, level_callback=None, audio_callback=None):
        """Start recording from the specified microphone.

        Args:
            device: Saved device identifier or None for the system default.
            level_callback: Called with RMS level (0.0-1.0), at most 30 Hz.
            audio_callback: Called for every captured chunk with a read-only,
                mono int16 array and the actual sample rate. The chunk owns its
                memory and can be queued for later processing. This callback
                runs on the audio thread: only enqueue data here, never run
                inference or wait for a worker.
        """
        if self._stream is not None:
            raise RuntimeError(t("errors.recording_active"))

        self._frames = []
        self._stream_samplerate = None
        self._level_callback = level_callback
        self._audio_callback = audio_callback
        self._last_level_time = None

        last_error = None
        for refresh in (False, True):
            try:
                if refresh:
                    refresh_portaudio_device_list()

                preferred_device = get_preferred_input_device(device)
                if preferred_device is None:
                    continue

                self._stream_samplerate = preferred_device.default_samplerate
                self._stream = sd.InputStream(
                    samplerate=self._stream_samplerate,
                    channels=CHANNELS,
                    dtype="int16",
                    device=preferred_device.index,
                    callback=self._callback,
                )
                self._stream_samplerate = int(round(self._stream.samplerate))
                self._stream.start()
                return
            except Exception as exc:
                last_error = exc
                # InputStream construction can succeed even when start fails.
                # Release that stream before refreshing PortAudio or retrying.
                if self._stream is not None:
                    try:
                        self._stream.close()
                    except Exception:
                        logger.exception("Failed to close microphone after start failure")
                self._stream = None
                self._stream_samplerate = None
                self._frames = []

        self._level_callback = None
        self._audio_callback = None
        raise RuntimeError("No usable microphone input device found") from last_error

    def _callback(self, indata, frames, time_info, status):
        # PortAudio reuses indata as soon as this callback returns. One owned
        # copy serves both the full recording and optional background work.
        chunk = indata[:, 0].copy()
        chunk.flags.writeable = False
        self._frames.append(chunk)
        if self._audio_callback is not None:
            try:
                self._audio_callback(chunk, self._stream_samplerate)
            except Exception:
                # An optional consumer must not terminate microphone capture.
                self._audio_callback = None
                logger.exception("Disabling failed recording audio callback")
        if self._level_callback is not None:
            now = time.monotonic()
            if self._last_level_time is None or now - self._last_level_time >= _LEVEL_INTERVAL:
                self._last_level_time = now
                try:
                    self._level_callback(_compute_rms(chunk))
                except Exception:
                    self._level_callback = None
                    logger.exception("Disabling failed recording level callback")

    def _stop_stream(self):
        stream, self._stream = self._stream, None
        try:
            if stream is not None:
                try:
                    stream.stop()
                finally:
                    stream.close()
        except Exception as exc:
            raise RuntimeError(t("errors.microphone_stop")) from exc
        finally:
            # close() has stopped audio callbacks before consumers are cleared.
            self._level_callback = None
            self._audio_callback = None

    def stop_audio(self) -> tuple[np.ndarray, int] | None:
        """Stop and return owned mono int16 samples plus their sample rate.

        No file is written. Draining the recording releases the captured chunks;
        subsequent stops return None until a new recording starts.
        """
        try:
            self._stop_stream()
        finally:
            frames, self._frames = self._frames, []
            samplerate, self._stream_samplerate = self._stream_samplerate, None

        if not frames:
            return None
        return np.concatenate(frames, axis=0).reshape(-1), samplerate

    def discard(self):
        """Stop and release a recording without concatenating or writing it."""
        try:
            self._stop_stream()
        finally:
            self._frames = []
            self._stream_samplerate = None

    def stop(self) -> str | None:
        """Stop recording and return path to the raw WAV file."""
        recording = self.stop_audio()
        if recording is None:
            return None

        audio, samplerate = recording
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:
            sf.write(path, audio, samplerate, subtype="PCM_16")
        except Exception:
            try:
                os.unlink(path)
            except OSError:
                pass
            raise
        return path

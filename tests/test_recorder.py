"""Tests for recorder module."""

import re
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

from vvrite.locales import t
from vvrite.recorder import Recorder


class TestRecorder(unittest.TestCase):
    def test_start_uses_device_default_samplerate(self):
        preferred_device = MagicMock(index=7, default_samplerate=48000)
        stream = MagicMock(samplerate=48000)

        with (
            patch("vvrite.recorder.get_preferred_input_device", return_value=preferred_device),
            patch("vvrite.recorder.sd.InputStream", return_value=stream) as input_stream,
        ):
            recorder = Recorder()
            recorder.start(device="Core Audio::USB Mic")

        input_stream.assert_called_once_with(
            samplerate=48000,
            channels=1,
            dtype="int16",
            device=7,
            callback=recorder._callback,
        )
        stream.start.assert_called_once()

    def test_start_raises_when_no_usable_device_exists(self):
        with (
            patch("vvrite.recorder.get_preferred_input_device", return_value=None),
            patch("vvrite.recorder.refresh_portaudio_device_list"),
        ):
            recorder = Recorder()
            with self.assertRaisesRegex(RuntimeError, "No usable microphone input device found"):
                recorder.start(device="missing")

    def test_start_refreshes_device_list_and_falls_back_after_unavailable_device(self):
        stale_device = MagicMock(index=7, default_samplerate=48000)
        default_device = MagicMock(index=5, default_samplerate=44100)
        stream = MagicMock(samplerate=44100)

        with (
            patch(
                "vvrite.recorder.get_preferred_input_device",
                side_effect=[stale_device, default_device],
            ),
            patch("vvrite.recorder.refresh_portaudio_device_list") as refresh_mock,
            patch(
                "vvrite.recorder.sd.InputStream",
                side_effect=[Exception("device unavailable"), stream],
            ) as input_stream,
        ):
            recorder = Recorder()
            recorder.start(device="Core Audio::USB Mic")

        refresh_mock.assert_called_once_with()
        self.assertEqual(input_stream.call_count, 2)
        _, second_kwargs = input_stream.call_args_list[1]
        self.assertEqual(second_kwargs["samplerate"], 44100)
        self.assertEqual(second_kwargs["device"], 5)
        stream.start.assert_called_once()

    def test_start_closes_stream_before_retry_after_start_failure(self):
        preferred_device = MagicMock(index=7, default_samplerate=48000)
        failed_stream = MagicMock(samplerate=48000)
        failed_stream.start.side_effect = RuntimeError("disconnected")
        good_stream = MagicMock(samplerate=48000)

        def refresh_after_close():
            failed_stream.close.assert_called_once_with()

        with (
            patch("vvrite.recorder.get_preferred_input_device", return_value=preferred_device),
            patch("vvrite.recorder.sd.InputStream", side_effect=[failed_stream, good_stream]),
            patch("vvrite.recorder.refresh_portaudio_device_list", side_effect=refresh_after_close),
        ):
            recorder = Recorder()
            recorder.start()

        good_stream.start.assert_called_once_with()
        self.assertIs(recorder._stream, good_stream)

    def test_start_does_not_replace_live_recording(self):
        recorder = Recorder()
        recorder._stream = MagicMock()
        recorder._frames = [np.array([123], dtype=np.int16)]

        with self.assertRaisesRegex(RuntimeError, re.escape(t("errors.recording_active"))):
            recorder.start()

        self.assertEqual(len(recorder._frames), 1)
        recorder._stream.close.assert_not_called()

    def test_audio_callback_owns_samples_and_uses_actual_stream_rate(self):
        preferred_device = MagicMock(index=7, default_samplerate=48000)
        stream = MagicMock(samplerate=44100)
        audio_callback = MagicMock()
        recorder = Recorder()
        with (
            patch("vvrite.recorder.get_preferred_input_device", return_value=preferred_device),
            patch("vvrite.recorder.sd.InputStream", return_value=stream),
        ):
            recorder.start(audio_callback=audio_callback)

        hardware_buffer = np.array([[1], [-32768], [32767]], dtype=np.int16)
        recorder._callback(hardware_buffer, 3, None, None)
        hardware_buffer.fill(0)

        chunk, samplerate = audio_callback.call_args.args
        self.assertEqual(samplerate, 44100)
        self.assertTrue(chunk.flags.owndata)
        self.assertFalse(chunk.flags.writeable)
        np.testing.assert_array_equal(chunk, [1, -32768, 32767])
        with self.assertRaises(ValueError):
            chunk[0] = 0
        audio, samplerate = recorder.stop_audio()
        self.assertEqual(samplerate, 44100)
        self.assertEqual(audio.dtype, np.int16)
        np.testing.assert_array_equal(audio, chunk)

    def test_level_updates_are_throttled_without_dropping_audio(self):
        recorder = Recorder()
        recorder._stream_samplerate = 48000
        recorder._level_callback = MagicMock()
        recorder._audio_callback = MagicMock()
        data = np.full((480, 1), 16384, dtype=np.int16)

        with patch("vvrite.recorder.time.monotonic", side_effect=[0, 0.01, 0.02, 0.04]):
            for _ in range(4):
                recorder._callback(data, 480, None, None)

        self.assertEqual(recorder._level_callback.call_count, 2)
        recorder._level_callback.assert_called_with(0.5)
        self.assertEqual(recorder._audio_callback.call_count, 4)
        audio, _ = recorder.stop_audio()
        self.assertEqual(len(audio), 1920)

    def test_failed_optional_callbacks_do_not_interrupt_capture(self):
        recorder = Recorder()
        recorder._stream_samplerate = 48000
        audio_callback = MagicMock(side_effect=RuntimeError("worker stopped"))
        level_callback = MagicMock(side_effect=RuntimeError("UI closed"))
        recorder._audio_callback = audio_callback
        recorder._level_callback = level_callback
        data = np.array([[42]], dtype=np.int16)

        with self.assertLogs("vvrite.recorder", level="ERROR") as logs:
            recorder._callback(data, 1, None, None)
            recorder._callback(data, 1, None, None)

        self.assertEqual(len(logs.records), 2)
        audio_callback.assert_called_once()
        level_callback.assert_called_once()
        audio, _ = recorder.stop_audio()
        np.testing.assert_array_equal(audio, [42, 42])

    def test_stop_audio_drains_recording_without_file_io(self):
        recorder = Recorder()
        stream = MagicMock()
        recorder._stream = stream
        recorder._stream_samplerate = 48000
        recorder._frames = [
            np.array([1, 2], dtype=np.int16),
            np.array([3, 4], dtype=np.int16),
        ]

        with (
            patch("vvrite.recorder.tempfile.mkstemp") as create_file,
            patch("vvrite.recorder.sf.write") as write_file,
        ):
            audio, samplerate = recorder.stop_audio()
            self.assertIsNone(recorder.stop_audio())

        np.testing.assert_array_equal(audio, [1, 2, 3, 4])
        self.assertEqual(samplerate, 48000)
        self.assertEqual(audio.shape, (4,))
        self.assertEqual(audio.dtype, np.int16)
        stream.stop.assert_called_once_with()
        stream.close.assert_called_once_with()
        create_file.assert_not_called()
        write_file.assert_not_called()
        self.assertEqual(recorder._frames, [])
        self.assertIsNone(recorder._stream_samplerate)

    def test_stop_audio_includes_final_callback_delivered_during_stop(self):
        recorder = Recorder()
        stream = MagicMock()
        stream.stop.side_effect = lambda: recorder._callback(
            np.array([[99]], dtype=np.int16), 1, None, None
        )
        recorder._stream = stream
        recorder._stream_samplerate = 48000

        audio, _ = recorder.stop_audio()

        np.testing.assert_array_equal(audio, [99])

    def test_discard_releases_stream_without_concatenating_or_writing(self):
        recorder = Recorder()
        stream = MagicMock()
        recorder._stream = stream
        recorder._stream_samplerate = 48000
        recorder._frames = [np.array([123], dtype=np.int16)]

        with (
            patch("vvrite.recorder.np.concatenate") as concatenate,
            patch("vvrite.recorder.tempfile.mkstemp") as create_file,
            patch("vvrite.recorder.sf.write") as write_file,
        ):
            recorder.discard()

        stream.stop.assert_called_once_with()
        stream.close.assert_called_once_with()
        concatenate.assert_not_called()
        create_file.assert_not_called()
        write_file.assert_not_called()
        self.assertIsNone(recorder.stop_audio())

    def test_stop_and_discard_release_resources_even_if_stream_stop_fails(self):
        for operation in ("stop_audio", "discard"):
            with self.subTest(operation=operation):
                recorder = Recorder()
                stream = MagicMock()
                stream.stop.side_effect = ValueError("disconnected")
                recorder._stream = stream
                recorder._stream_samplerate = 48000
                recorder._frames = [np.array([123], dtype=np.int16)]
                recorder._audio_callback = MagicMock()
                recorder._level_callback = MagicMock()

                with self.assertRaisesRegex(RuntimeError, re.escape(t("errors.microphone_stop"))):
                    getattr(recorder, operation)()

                stream.close.assert_called_once_with()
                self.assertEqual(recorder._frames, [])
                self.assertIsNone(recorder._stream)
                self.assertIsNone(recorder._stream_samplerate)
                self.assertIsNone(recorder._audio_callback)
                self.assertIsNone(recorder._level_callback)

    def test_stop_writes_audio_with_actual_stream_samplerate(self):
        recorder = Recorder()
        recorder._frames = [np.array([[1], [2], [3]], dtype=np.int16)]
        recorder._stream_samplerate = 48000

        with (
            patch("vvrite.recorder.tempfile.mkstemp", return_value=(10, "/tmp/test.wav")),
            patch("vvrite.recorder.os.close"),
            patch("vvrite.recorder.sf.write") as write_mock,
        ):
            path = recorder.stop()

        self.assertEqual(path, "/tmp/test.wav")
        write_mock.assert_called_once()
        args = write_mock.call_args[0]
        self.assertEqual(args[0], "/tmp/test.wav")
        self.assertEqual(args[2], 48000)
        self.assertEqual(write_mock.call_args.kwargs["subtype"], "PCM_16")

    def test_stop_removes_partial_wav_after_write_failure(self):
        recorder = Recorder()
        recorder._frames = [np.array([123], dtype=np.int16)]
        recorder._stream_samplerate = 48000

        with (
            patch("vvrite.recorder.tempfile.mkstemp", return_value=(10, "/tmp/test.wav")),
            patch("vvrite.recorder.os.close"),
            patch("vvrite.recorder.sf.write", side_effect=OSError("disk full")),
            patch("vvrite.recorder.os.unlink") as unlink,
        ):
            with self.assertRaisesRegex(OSError, "disk full"):
                recorder.stop()

        unlink.assert_called_once_with("/tmp/test.wav")


if __name__ == "__main__":
    unittest.main()

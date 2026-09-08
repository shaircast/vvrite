"""Tests for transcriber download/load split."""
from array import array
import os
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, MagicMock

import numpy as np


class TestGetModelSize(unittest.TestCase):
    @patch("vvrite.transcriber.model_info")
    def test_returns_size_in_bytes(self, mock_info):
        sibling = MagicMock()
        sibling.size = 600_000_000
        mock_info.return_value = MagicMock(siblings=[sibling, sibling])

        from vvrite.transcriber import get_model_size
        size = get_model_size("mlx-community/Qwen3-ASR-1.7B-8bit")
        self.assertEqual(size, 1_200_000_000)
        mock_info.assert_called_once_with("mlx-community/Qwen3-ASR-1.7B-8bit", files_metadata=True)

    @patch("vvrite.transcriber.model_info")
    def test_returns_zero_on_error(self, mock_info):
        mock_info.side_effect = Exception("network error")

        from vvrite.transcriber import get_model_size
        size = get_model_size("mlx-community/Qwen3-ASR-1.7B-8bit")
        self.assertEqual(size, 0)


class TestDownloadModel(unittest.TestCase):
    @patch("vvrite.transcriber.snapshot_download")
    def test_calls_snapshot_download(self, mock_dl):
        mock_dl.return_value = "/fake/path"

        from vvrite.transcriber import download_model
        path = download_model("test-model")
        self.assertEqual(path, "/fake/path")
        mock_dl.assert_called_once_with(repo_id="test-model")


class TestWarmUp(unittest.TestCase):
    def test_warm_up_runs_single_dummy_generate(self):
        import vvrite.transcriber as transcriber

        model = MagicMock()
        old_model = transcriber._model
        old_warmed_up = transcriber._warmed_up
        try:
            transcriber._model = model
            transcriber._warmed_up = False

            transcriber.warm_up()

            model.generate.assert_called_once()
            audio = model.generate.call_args.args[0]
            np.testing.assert_array_equal(
                audio,
                np.zeros(transcriber.SAMPLE_RATE // 2, dtype=np.float32),
            )
            self.assertEqual(model.generate.call_args.kwargs, {"max_tokens": 1})
            self.assertTrue(transcriber._warmed_up)
        finally:
            transcriber._model = old_model
            transcriber._warmed_up = old_warmed_up

    @patch("vvrite.transcriber._safe_warm_up")
    @patch("vvrite.transcriber.load_model", return_value=MagicMock())
    def test_load_from_local_triggers_warm_up(self, mock_load_model, mock_safe_warm_up):
        from vvrite.transcriber import load_from_local

        load_from_local("/tmp/model")

        mock_load_model.assert_called_once_with("/tmp/model")
        mock_safe_warm_up.assert_called_once_with()


class TestDecodeAudio(unittest.TestCase):
    @patch("vvrite.transcriber.miniaudio.decode_file")
    def test_decodes_as_mono_16khz_float32(self, mock_decode):
        from vvrite import transcriber

        mock_decode.return_value = MagicMock(samples=array("f", [0.25, -0.5]))

        audio = transcriber._decode_audio("/tmp/recording.wav")

        mock_decode.assert_called_once_with(
            "/tmp/recording.wav",
            output_format=transcriber.miniaudio.SampleFormat.FLOAT32,
            nchannels=1,
            sample_rate=transcriber.SAMPLE_RATE,
        )
        np.testing.assert_array_equal(
            audio,
            np.array([0.25, -0.5], dtype=np.float32),
        )


class TestMemoryTranscription(unittest.TestCase):
    def test_native_rate_int16_scaling_and_channels(self):
        from vvrite.transcriber import prepare_audio
        samples = np.array([[-32768], [0], [16384], [32767]], dtype=np.int16)
        np.testing.assert_array_equal(prepare_audio(samples, 16000),
                                      [-1.0, 0.0, 0.5, 32767 / 32768])

    def test_resampling_matches_previous_wav_decoder(self):
        import soundfile as sf
        from vvrite import transcriber
        for rate in (16000, 44100, 48000):
            with self.subTest(rate=rate), tempfile.TemporaryDirectory() as folder:
                rng = np.random.default_rng(7)
                pcm = rng.integers(-20000, 20000, rate, dtype=np.int16)
                path = os.path.join(folder, "sample.wav")
                sf.write(path, pcm, rate, subtype="PCM_16")
                np.testing.assert_allclose(transcriber.prepare_audio(pcm, rate),
                                           transcriber._decode_audio(path), atol=1e-6)

    def test_memory_path_preserves_recognition_options_and_callbacks(self):
        from vvrite import transcriber
        prefs = SimpleNamespace(max_tokens=300, custom_words=" vvrite ", asr_language="ko")
        on_partial, cancel = MagicMock(), MagicMock(return_value=False)
        with patch.object(transcriber, "generate_text", return_value="안녕") as generate:
            text = transcriber.transcribe_audio(np.ones(16000, dtype=np.int16), prefs=prefs,
                                                on_partial=on_partial, should_cancel=cancel)
        self.assertEqual(text, "안녕")
        self.assertEqual(generate.call_args.kwargs,
                         dict(max_tokens=300, system_prompt="Use the following spellings: vvrite",
                              language="Korean", on_partial=on_partial, should_cancel=cancel))

    def test_digital_silence_does_not_invoke_asr(self):
        from vvrite import transcriber
        with patch.object(transcriber, "generate_text") as generate:
            self.assertEqual(transcriber.transcribe_audio(np.zeros(16000, dtype=np.int16)), "")
        generate.assert_not_called()


if __name__ == "__main__":
    unittest.main()

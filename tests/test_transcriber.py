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
        from vvrite.model_adapter import BASE_REVISION
        size = get_model_size("mlx-community/Qwen3-ASR-1.7B-8bit")
        self.assertEqual(size, 1_200_000_000)
        mock_info.assert_called_once_with("mlx-community/Qwen3-ASR-1.7B-8bit",
                                          files_metadata=True, revision=BASE_REVISION)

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

    @patch("vvrite.transcriber.snapshot_download", return_value="/pinned/snapshot")
    def test_selected_base_download_is_pinned(self, mock_dl):
        from vvrite.transcriber import download_model
        from vvrite.model_adapter import BASE_REVISION, MODEL_ID

        self.assertEqual(download_model(MODEL_ID), "/pinned/snapshot")
        mock_dl.assert_called_once_with(repo_id=MODEL_ID, revision=BASE_REVISION)

    @patch("vvrite.transcriber.snapshot_download")
    def test_selected_base_cache_check_uses_same_pinned_revision(self, mock_dl):
        from vvrite.transcriber import is_model_cached
        from vvrite.model_adapter import BASE_REVISION, MODEL_ID

        self.assertTrue(is_model_cached(MODEL_ID))
        mock_dl.assert_called_once_with(repo_id=MODEL_ID, local_files_only=True,
                                       revision=BASE_REVISION)

    def test_load_downloads_then_uses_local_adapter_loading_path(self):
        from vvrite import transcriber

        with patch.object(transcriber.os.path, "isdir", return_value=False), \
                patch.object(transcriber, "download_model", return_value="/local/model") as download, \
                patch.object(transcriber, "load_from_local") as load_local:
            transcriber.load(SimpleNamespace(model_id="test-model"))
        download.assert_called_once_with("test-model")
        load_local.assert_called_once_with("/local/model")

    def test_load_existing_directory_skips_download(self):
        from vvrite import transcriber

        with tempfile.TemporaryDirectory() as directory, \
                patch.object(transcriber, "download_model") as download, \
                patch.object(transcriber, "load_from_local") as load_local:
            transcriber.load(SimpleNamespace(model_id=directory))
        download.assert_not_called()
        load_local.assert_called_once_with(directory)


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

    def test_load_from_local_applies_adapter_before_publish_and_warm_up(self):
        from vvrite import transcriber

        previous, candidate = object(), object()
        order = []

        def attach(model, path):
            order.append("adapter")
            self.assertIs(model, candidate)
            self.assertEqual(path, "/tmp/model")
            self.assertIs(transcriber._model, previous)
            self.assertTrue(transcriber._warmed_up)
            return True

        def warm_up():
            order.append("warm_up")
            self.assertIs(transcriber._model, candidate)
            self.assertFalse(transcriber._warmed_up)

        with patch.object(transcriber, "_model", previous), \
                patch.object(transcriber, "_warmed_up", True), \
                patch.object(transcriber, "load_model", return_value=candidate) as loader, \
                patch.object(transcriber, "apply_selected_adapter", side_effect=attach) as adapter, \
                patch.object(transcriber, "_safe_warm_up", side_effect=warm_up) as warm:
            transcriber.load_from_local("/tmp/model")
            self.assertIs(transcriber._model, candidate)
        loader.assert_called_once_with("/tmp/model")
        adapter.assert_called_once_with(candidate, "/tmp/model")
        warm.assert_called_once_with()
        self.assertEqual(order, ["adapter", "warm_up"])

    def test_load_or_adapter_failure_preserves_existing_model_and_warm_state(self):
        from vvrite import transcriber

        for failed_stage in ("load", "adapter"):
            with self.subTest(failed_stage=failed_stage):
                previous, candidate = object(), object()
                with patch.object(transcriber, "_model", previous), \
                        patch.object(transcriber, "_warmed_up", True), \
                        patch.object(transcriber, "load_model", return_value=candidate) as loader, \
                        patch.object(transcriber, "apply_selected_adapter", return_value=True) as adapter, \
                        patch.object(transcriber, "_safe_warm_up") as warm:
                    failed_call = loader if failed_stage == "load" else adapter
                    failed_call.side_effect = ValueError("model load failed")
                    with self.assertRaisesRegex(ValueError, "model load failed"):
                        transcriber.load_from_local("/tmp/model")
                    self.assertIs(transcriber._model, previous)
                    self.assertTrue(transcriber._warmed_up)
                    warm.assert_not_called()
                    if failed_stage == "load":
                        adapter.assert_not_called()

    def test_other_model_still_loads_and_warms_up_when_adapter_is_skipped(self):
        from vvrite import transcriber

        candidate = object()
        with patch.object(transcriber, "_model", None), \
                patch.object(transcriber, "_warmed_up", True), \
                patch.object(transcriber, "load_model", return_value=candidate), \
                patch.object(transcriber, "apply_selected_adapter", return_value=False) as adapter, \
                patch.object(transcriber, "_safe_warm_up") as warm:
            transcriber.load_from_local("/tmp/other-model")
            self.assertIs(transcriber._model, candidate)
            self.assertFalse(transcriber._warmed_up)
        adapter.assert_called_once_with(candidate, "/tmp/other-model")
        warm.assert_called_once_with()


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

    def test_project_prompt_is_used_by_direct_and_frozen_callers(self):
        from vvrite import transcriber
        for project_options in (
            dict(project_words="refresh_token, 한빛API"),
            dict(active_vocabulary_id="backend", project_vocabularies=[
                {"id": "frontend", "name": "Frontend", "words": "refreshToken"},
                {"id": "backend", "name": "Backend", "words": "refresh_token, 한빛API"},
            ]),
        ):
            prefs = SimpleNamespace(max_tokens=300, custom_words="Qwen", asr_language="auto",
                                    **project_options)
            with self.subTest(options=project_options), patch.object(
                transcriber, "generate_text", return_value="한빛API의 refresh_token"
            ) as generate:
                transcriber.transcribe_audio(np.ones(16000, dtype=np.int16), prefs=prefs)
                self.assertEqual(generate.call_args.kwargs["system_prompt"],
                                 "Use the following spellings: refresh_token, 한빛API, Qwen")
                self.assertNotIn("language", generate.call_args.kwargs)


if __name__ == "__main__":
    unittest.main()

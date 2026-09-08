"""Tests for lossless Qwen token streaming and interruption."""

import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

from vvrite import qwen_inference


class FakeQwen:
    sample_rate = 16000

    def __init__(self, pieces):
        self.pieces = pieces
        self.closed = False
        self.started = False
        self.generated = 0
        self._tokenizer = SimpleNamespace(decode=self.decode)
        self.generate = MagicMock(return_value=SimpleNamespace(text=" fallback "))

    def decode(self, tokens, *, skip_special_tokens):
        assert skip_special_tokens
        return b"".join(self.pieces[i] for i in tokens).decode("utf-8", errors="replace")

    def extract_language(self, text):
        if text.startswith("language ") and "<asr_text>" in text:
            header, text = text.split("<asr_text>", 1)
            return header[len("language "):], text
        return "English", text

    def stream_generate(self, audio, **kwargs):
        self.started = True
        self.audio = audio
        self.kwargs = kwargs
        try:
            for token in range(len(self.pieces)):
                self.generated += 1
                yield token, None
        finally:
            self.closed = True


class FakeWrapper:
    def __init__(self, model):
        self._model = model

    def generate(self, *args, **kwargs):
        return self._model.generate(*args, **kwargs)


class TestQwenInference(unittest.TestCase):
    def setUp(self):
        # Load native MLX before patch.dict snapshots sys.modules; removing a
        # freshly imported native extension would attempt to initialize it twice.
        self.mlx_patch = patch("mlx.core.clear_cache")
        self.cache = self.mlx_patch.start()
        self.addCleanup(self.mlx_patch.stop)
        module = SimpleNamespace(Qwen3ASRModel=FakeQwen, Model=FakeWrapper)
        self.module_patch = patch.dict(sys.modules, {qwen_inference._QWEN_MODULE: module})
        self.module_patch.start()
        self.addCleanup(self.module_patch.stop)
        self.audio = np.zeros(16000, dtype=np.float32)

    def test_korean_split_bytes_and_header_are_never_exposed(self):
        # The first syllable spans three tokens, as real byte-level BPE can.
        syllable = "화".encode("utf-8")
        model = FakeQwen([
            b"language", b" Korean", b"<asr_text>", b" ",
            syllable[:1], syllable[1:2], syllable[2:], "면입니다.".encode(),
        ])
        partials = []
        text = qwen_inference.generate_text(
            FakeWrapper(model), self.audio, on_partial=partials.append,
        )
        self.assertEqual(text, "화면입니다.")
        self.assertEqual(partials, ["화", "화면입니다."])
        self.assertTrue(model.closed)
        self.assertFalse(model.generate.called)
        self.cache.assert_called_once_with()

    def test_forced_language_prompt_budget_and_minimum_padding(self):
        model = FakeQwen([" 안녕".encode(), "하세요 ".encode()])
        original = np.ones(8000, dtype=np.float32)
        partials = []
        text = qwen_inference.generate_text(
            model, original, max_tokens=64, language="Korean",
            system_prompt="Use the following spellings: vvrite", on_partial=partials.append,
        )
        self.assertEqual(text, "안녕하세요")
        self.assertEqual(model.kwargs, {
            "max_tokens": 64, "language": "Korean",
            "system_prompt": "Use the following spellings: vvrite",
        })
        self.assertEqual(model.audio.shape, (16000,))
        np.testing.assert_array_equal(model.audio[:8000], original)
        np.testing.assert_array_equal(model.audio[8000:], 0)
        self.assertEqual(original.shape, (8000,))
        self.assertEqual(partials, ["안녕", "안녕하세요"])

    def test_without_preview_decodes_only_once(self):
        model = FakeQwen([b"language English<asr_text>", b"hello", b" world"])
        model._tokenizer.decode = MagicMock(wraps=model.decode)
        self.assertEqual(qwen_inference.generate_text(model, self.audio), "hello world")
        model._tokenizer.decode.assert_called_once_with([0, 1, 2], skip_special_tokens=True)

    def test_cancel_before_generation_does_not_start_work(self):
        model = FakeQwen([b"hello"])
        with self.assertRaises(qwen_inference.TranscriptionCancelled):
            qwen_inference.generate_text(model, self.audio, should_cancel=lambda: True)
        self.assertFalse(model.started)
        model.generate.assert_not_called()

    def test_cancel_mid_stream_closes_generator_and_discards_output(self):
        model = FakeQwen([b"one", b" two", b" three"])
        cancelled = False
        partials = []

        def preview(text):
            nonlocal cancelled
            partials.append(text)
            cancelled = True

        with self.assertRaises(qwen_inference.TranscriptionCancelled):
            qwen_inference.generate_text(
                model, self.audio, language="English", on_partial=preview,
                should_cancel=lambda: cancelled,
            )
        self.assertEqual(partials, ["one"])
        self.assertLess(model.generated, len(model.pieces))
        self.assertTrue(model.closed)
        self.cache.assert_called_once_with()

    def test_callback_failure_releases_inference_resources(self):
        model = FakeQwen([b"hello", b" world"])
        with self.assertRaisesRegex(RuntimeError, "preview failed"):
            qwen_inference.generate_text(
                model, self.audio, language="English",
                on_partial=MagicMock(side_effect=RuntimeError("preview failed")),
            )
        self.assertTrue(model.closed)
        self.cache.assert_called_once_with()

    def test_unknown_model_and_lookalike_keep_existing_generate_path(self):
        for model in [MagicMock(), SimpleNamespace(
            sample_rate=16000, _tokenizer=MagicMock(), stream_generate=MagicMock(),
            extract_language=MagicMock(), generate=MagicMock(),
        )]:
            with self.subTest(model=type(model)):
                model.generate.return_value.text = " result "
                preview = MagicMock()
                self.assertEqual(qwen_inference.generate_text(
                    model, self.audio, max_tokens=17, language="Korean",
                    system_prompt="spellings", on_partial=preview,
                ), "result")
                self.assertIs(model.generate.call_args.args[0], self.audio)
                self.assertEqual(model.generate.call_args.kwargs, {
                    "max_tokens": 17, "language": "Korean", "system_prompt": "spellings",
                })
                preview.assert_not_called()
                model.stream_generate.assert_not_called()

    def test_long_audio_retains_upstream_chunking(self):
        model = FakeQwen([b"unused"])
        audio = np.empty(16000 * 1200 + 1, dtype=np.int8)
        self.assertEqual(qwen_inference.generate_text(model, audio), "fallback")
        self.assertIs(model.generate.call_args.args[0], audio)
        self.assertFalse(model.started)

    def test_cancel_after_fallback_discards_result(self):
        model = MagicMock()
        with self.assertRaises(qwen_inference.TranscriptionCancelled):
            qwen_inference.generate_text(
                model, self.audio, should_cancel=lambda: model.generate.called,
            )
        model.generate.assert_called_once()

    def test_empty_transcription_does_not_emit_metadata(self):
        model = FakeQwen([b"language None<asr_text>"])
        preview = MagicMock()
        self.assertEqual(qwen_inference.generate_text(model, self.audio, on_partial=preview), "")
        preview.assert_not_called()


if __name__ == "__main__":
    unittest.main()

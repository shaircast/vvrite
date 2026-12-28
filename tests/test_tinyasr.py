"""TinyASR backend tests with a fake native library: no dylib, model or network."""

import ctypes
import gc
import gzip
import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

from vvrite import tinyasr, transcriber
from vvrite.locales import SUPPORTED_LANGUAGES, set_locale
from vvrite.model_adapter import MODEL_ID as QWEN_MODEL_ID
from vvrite.qwen_inference import TranscriptionCancelled


def prefs(model_id=tinyasr.MODEL_ID, asr_language="ko", **options):
    return SimpleNamespace(model_id=model_id, asr_language=asr_language, max_tokens=100,
                           **{"custom_words": "", "project_words": "", **options})


def fake_library(pieces=(), load_result=1234, job=99, message=b""):
    lib = MagicMock()

    def fail_with(result):
        def call(*arguments):
            if not result:
                arguments[-2].value = message
            return result
        return call

    lib.tinyasr_load_file.side_effect = fail_with(load_result)
    lib.tinyasr_file_new.side_effect = fail_with(job)
    lib.tinylid_load.return_value = 77
    lib.tinylid_set_vad.return_value = 0
    lib.tinyasr_file_next.side_effect = [
        json.dumps(piece).encode() for piece in pieces] + [None]
    return lib


class FakeModelTestCase(unittest.TestCase):
    def load(self, lib, model_id=f"{tinyasr.MODEL_ID}#ko"):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        paths = []
        for index, name in enumerate(tinyasr._files(model_id)):
            paths.append(os.path.join(folder.name, str(index)))
            with gzip.open(paths[-1], "wb") as target:
                target.write(name.encode())
        with patch.object(tinyasr, "_library", return_value=lib), \
                patch.object(tinyasr, "download", return_value=paths) as download:
            model = tinyasr.TinyASR(model_id)
        download.assert_called_once_with(model_id, local_files_only=True)
        return model


class TestSelection(unittest.TestCase):
    def test_every_app_language_has_a_model(self):
        self.assertEqual(set(tinyasr._PACKS), {code for code, _ in SUPPORTED_LANGUAGES})

    def test_follows_the_recognition_language_setting(self):
        for language, expected in (("de", "de"), ("auto", "auto"), ("unknown", "auto")):
            with self.subTest(language=language):
                self.assertEqual(transcriber.selected_model(prefs(asr_language=language)),
                                 f"{tinyasr.MODEL_ID}#{expected}")

    def test_qwen_id_does_not_depend_on_language(self):
        self.assertEqual(transcriber.selected_model(prefs(QWEN_MODEL_ID)), QWEN_MODEL_ID)


class TestDownload(unittest.TestCase):
    def test_fetches_only_the_pinned_files_of_one_language(self):
        with patch.object(tinyasr, "hf_hub_download", side_effect=lambda _, name, **k: name) as get:
            model_id = f"{tinyasr.MODEL_ID}#pt"
            self.assertEqual(transcriber.download_model(model_id), model_id)
        self.assertEqual([call.args[1] for call in get.call_args_list],
                         ["models/silero_vad.onnx.gz", "models/en-es-it-pt.tzf.gz"])
        for call in get.call_args_list:
            self.assertEqual(call.kwargs, dict(revision=tinyasr.REVISION, local_files_only=False))

    def test_automatic_needs_the_detector_and_every_language_once(self):
        files = tinyasr._files(f"{tinyasr.MODEL_ID}#auto")
        self.assertEqual(len(files), len(set(files)))
        self.assertEqual(set(files), {"models/silero_vad.onnx.gz", "models/tinylid.bin.gz"} | {
            f"models/{pack}.tzf.gz" for pack in tinyasr._PACKS.values()})

    def test_cached_only_when_every_file_is_local(self):
        def get(_, name, *, revision, local_files_only):
            self.assertTrue(local_files_only)
            if name == "models/ja.tzf.gz":
                raise FileNotFoundError(name)
            return name

        with patch.object(tinyasr, "hf_hub_download", side_effect=get):
            self.assertTrue(transcriber.is_model_cached(f"{tinyasr.MODEL_ID}#ko"))
            self.assertFalse(transcriber.is_model_cached(f"{tinyasr.MODEL_ID}#ja"))
            self.assertFalse(transcriber.is_model_cached(f"{tinyasr.MODEL_ID}#auto"))

    def test_size_excludes_other_languages_and_checkpoints(self):
        files = [SimpleNamespace(rfilename=name, size=size) for name, size in (
            ("models/ko.tzf.gz", 30), ("models/silero_vad.onnx.gz", 2),
            ("models/ja.tzf.gz", 500), ("checkpoints/float32/ko/model.safetensors", 9000))]
        with patch.object(tinyasr, "model_info", return_value=SimpleNamespace(siblings=files)):
            self.assertEqual(transcriber.get_model_size(f"{tinyasr.MODEL_ID}#ko"), 32)


class TestTranscribe(FakeModelTestCase):
    def test_joins_pieces_and_reports_progress(self):
        lib = fake_library([
            [{"text": "안"}, {"text": "녕,", "join": True}, {"text": "나"}],
            [{"text": "GitHub"}],
        ])
        partials = []
        audio = np.array([0.0, 0.5, -0.5], dtype=np.float32)
        pushed = []
        lib.tinyasr_file_push.side_effect = lambda job, data, count: pushed.append(
            np.ctypeslib.as_array(data, (count,)).copy())
        text = self.load(lib).transcribe(audio, on_partial=partials.append)
        self.assertEqual(text, "안녕, 나 GitHub")
        self.assertEqual(partials, ["안녕, 나", "안녕, 나 GitHub"])
        np.testing.assert_array_equal(pushed[0], audio)
        self.assertEqual(lib.tinyasr_file_new.call_args.args[:3], (1234, b"ko", 0))
        lib.tinyasr_file_set_context.assert_not_called()
        lib.tinyasr_file_free.assert_called_once_with(99)

    def test_cancellation_stops_between_pieces_and_frees_the_job(self):
        lib = fake_library([[{"text": "one"}], [{"text": "two"}]])
        cancelled = iter([False, True])
        partial = MagicMock()
        with self.assertRaises(TranscriptionCancelled):
            self.load(lib).transcribe(np.ones(10), on_partial=partial,
                                      should_cancel=lambda: next(cancelled))
        self.assertEqual(lib.tinyasr_file_next.call_count, 1)
        partial.assert_not_called()
        lib.tinyasr_file_free.assert_called_once_with(99)

    def test_native_errors_are_reported(self):
        with self.assertRaisesRegex(RuntimeError, "corrupted file"):
            self.load(fake_library(load_result=None, message=b"corrupted file"))
        model = self.load(fake_library(job=None, message=b"no such language"))
        with self.assertRaisesRegex(RuntimeError, "no such language"):
            model.transcribe(np.ones(10))

    def test_library_gets_unpacked_files(self):
        lib, contents = fake_library(), []

        def load(asr_path, vad_path, error, size):
            for path in (asr_path, vad_path):
                with open(path, "rb") as source:
                    contents.append(source.read())
            return 1234

        lib.tinyasr_load_file.side_effect = load
        self.load(lib)
        self.assertEqual(contents, [b"models/ko.tzf.gz", b"models/silero_vad.onnx.gz"])

    def test_native_model_is_freed_with_the_object(self):
        lib = fake_library()
        model = self.load(lib)
        lib.tinyasr_free.assert_not_called()
        del model
        gc.collect()
        lib.tinyasr_free.assert_called_once_with(1234)

    def test_thread_count_is_small_and_positive(self):
        self.assertIn(tinyasr._thread_count(), range(1, 5))


class TestLanguageDetection(FakeModelTestCase):
    """The fake speaks the language whose code number is the sample value."""

    CODES = [None, "ko", "en", "zh-Hans", "zh-Hant", "ru"]

    def setUp(self):
        self.addCleanup(set_locale, "en")
        set_locale("ko")
        self.confidence = {}  # by whole seconds of audio
        self.lib = fake_library()
        self.lib.tinylid_detect.side_effect = self.detect
        self.model = self.load(self.lib, f"{tinyasr.MODEL_ID}#auto")

    def detect(self, handle, data, count, candidates, language, size, probability):
        samples = np.ctypeslib.as_array(data, (count,))
        values, counts = np.unique(samples[samples > 0], return_counts=True)
        heard = [self.CODES[round(value * 10)] for value in values[np.argsort(-counts)]]
        heard = [code for code in heard if code in candidates.decode().split(",")]
        if not heard:
            return 0
        language.value = heard[0].encode()
        probability._obj.value = self.confidence.get(round(count / 16000), 0.95)
        return 1

    @staticmethod
    def speech(*parts):
        """(language, seconds) parts with half a second of silence between them."""
        audio = []
        for code, seconds in parts:
            value = TestLanguageDetection.CODES.index(code) / 10
            audio += [np.full(int(seconds * 16000), value), np.zeros(8000)]
        return np.concatenate(audio[:-1]).astype(np.float32)

    def languages(self, *parts):
        audio = self.speech(*parts)
        runs = self.model._by_language(audio)
        np.testing.assert_array_equal(np.concatenate([part for _, part in runs]), audio)
        return [language for language, _ in runs]

    def test_uses_the_detected_language_and_loads_its_file_once(self):
        self.assertEqual(self.lib.tinyasr_load_file.call_count, 1)  # the app's language
        for code in ("en", "ru", "ko"):
            self.lib.tinyasr_file_next.side_effect = [None]
            self.model.transcribe(self.speech((code, 3)))
            self.assertEqual(self.lib.tinyasr_file_new.call_args.args[1], code.encode())
        paths = [call.args[0] for call in self.lib.tinyasr_load_file.call_args_list]
        self.assertEqual([os.path.basename(path) for path in paths], [b"ko.tzf", b"en-ru-uk.tzf"])
        self.assertFalse(any(os.path.exists(path) for path in paths), "temporary files remain")

    def test_only_recently_used_files_stay_loaded(self):
        handles = iter(range(1, 100))
        self.lib.tinyasr_load_file.side_effect = lambda *arguments: next(handles)
        model = self.load(self.lib, f"{tinyasr.MODEL_ID}#auto")
        for code in ("en", "ja", "ko", "ru", "fr"):  # ko=1, en and ru=2, ja=3, fr=4
            model._recognizer(code)
        self.lib.tinyasr_free.assert_called_once_with(3)
        self.assertEqual(model._recognizer("ja"), 5)
        self.assertEqual(self.lib.tinyasr_free.call_args.args, (1,))
        self.lib.tinyasr_free.reset_mock()
        del model
        gc.collect()
        self.assertEqual({call.args[0] for call in self.lib.tinyasr_free.call_args_list}, {2, 4, 5})

    def test_uncertain_detection_keeps_the_last_certain_language(self):
        self.confidence = {1: 0.4}
        self.assertEqual(self.languages(("en", 1)), ["ko"], "the app's language at first")
        self.assertEqual(self.languages(("en", 3)), ["en"])
        self.assertEqual(self.languages(("ko", 1)), ["en"])
        self.assertEqual(self.languages((None, 1)), ["en"])

    def test_a_sentence_in_another_language_gets_its_own_recognizer(self):
        self.assertEqual(self.languages(("ko", 4), ("en", 2), ("en", 1), ("ko", 3)),
                         ["ko", "en", "ko"])

    def test_short_or_uncertain_parts_do_not_introduce_a_language(self):
        self.assertEqual(self.languages(("ko", 4), ("en", 0.8), ("ko", 3)), ["ko"])
        self.confidence = {2: 0.6}
        self.assertEqual(self.languages(("ko", 4), ("en", 2)), ["ko"])

    def test_unclear_parts_go_with_their_neighbour(self):
        self.assertEqual(self.languages(("en", 3), ("ko", 0.8), ("en", 3), ("ko", 8)),
                         ["en", "ko"])
        self.assertEqual(self.languages(("ko", 0.5), ("en", 3), ("ko", 8)), ["en", "ko"])

    def test_chinese_is_written_as_in_the_app(self):
        for app_language, expected in (("ko", "zh-Hans"), ("zh-Hans", "zh-Hans"),
                                       ("zh-Hant", "zh-Hant")):
            set_locale(app_language)
            self.assertEqual(self.languages((expected, 3)), [expected])
            names = self.lib.tinylid_detect.call_args.args[3].decode().split(",")
            self.assertEqual([name for name in names if name.startswith("zh")], [expected])

    def test_an_explicit_language_is_never_second_guessed(self):
        model = self.load(self.lib, f"{tinyasr.MODEL_ID}#ko")
        self.lib.tinylid_detect.reset_mock()
        audio = self.speech(("en", 3), ("ko", 3))
        self.assertEqual([language for language, _ in model._by_language(audio)], ["ko"])
        self.lib.tinylid_detect.assert_not_called()


class TestTranscriberIntegration(FakeModelTestCase):
    def test_uses_the_loaded_backend_with_plain_spelling_hints(self):
        lib = fake_library([[{"text": "vvrite"}]])
        options = prefs(custom_words=" vvrite ", project_words="useAuth")
        with patch.object(transcriber, "_model", self.load(lib)), \
                patch.object(transcriber, "generate_text") as qwen:
            text = transcriber.transcribe_audio(np.ones(1600, dtype=np.int16), prefs=options)
        self.assertEqual(text, "vvrite")
        qwen.assert_not_called()
        self.assertEqual(lib.tinyasr_file_set_context.call_args.args,
                         (99, b"useAuth, vvrite", None, None, tinyasr._HINT_SCORE))

    def test_loaded_check_distinguishes_models_and_languages(self):
        with patch.object(transcriber, "_model", self.load(fake_library())):
            self.assertTrue(transcriber.is_model_loaded())
            self.assertTrue(transcriber.is_model_loaded(f"{tinyasr.MODEL_ID}#ko"))
            self.assertFalse(transcriber.is_model_loaded(f"{tinyasr.MODEL_ID}#en"))
            self.assertFalse(transcriber.is_model_loaded(QWEN_MODEL_ID))
        with patch.object(transcriber, "_model", object()):
            self.assertTrue(transcriber.is_model_loaded(QWEN_MODEL_ID))
            self.assertFalse(transcriber.is_model_loaded(f"{tinyasr.MODEL_ID}#ko"))
        with patch.object(transcriber, "_model", None):
            self.assertFalse(transcriber.is_model_loaded(QWEN_MODEL_ID))

    def test_load_replaces_qwen_and_failure_keeps_it(self):
        previous, candidate = object(), self.load(fake_library())
        with patch.object(transcriber, "_model", previous), \
                patch.object(transcriber, "_warmed_up", False), \
                patch.object(tinyasr, "download"), \
                patch.object(transcriber.mx, "clear_cache") as clear, \
                patch.object(tinyasr, "TinyASR", side_effect=[RuntimeError("bad"), candidate]):
            with self.assertRaisesRegex(RuntimeError, "bad"):
                transcriber.load(prefs())
            self.assertIs(transcriber._model, previous)
            clear.assert_not_called()
            transcriber.load(prefs())
            self.assertIs(transcriber._model, candidate)
            clear.assert_called_once_with()


@unittest.skipUnless(tinyasr.is_available(), "run scripts/prepare_tinyasr.sh")
class TestBuiltLibrary(unittest.TestCase):
    def test_exports_the_expected_api_and_rejects_bad_models(self):
        lib = tinyasr._library()
        error = ctypes.create_string_buffer(512)
        self.assertIsNone(lib.tinyasr_load_file(b"/missing", b"/missing", error, len(error)))
        self.assertTrue(error.value)
        self.assertIsNone(lib.tinylid_load(b"bad", 3))


if __name__ == "__main__":
    unittest.main()

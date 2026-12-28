"""TinyASR: a small CPU recognizer, selectable instead of Qwen3-ASR.

The engine is a native library (GPL-3.0-or-later, https://github.com/dkaraush/tinyasr)
built by scripts/prepare_tinyasr.sh and called through ctypes. Its models are one
~35 MB file per language group, and each recognition takes exactly one language.
A loadable model is ``TelegramMessenger/TinyASR#<locale code>``, or ``#auto`` for
all of the app's languages plus the engine's language detector.
"""

from __future__ import annotations

import ctypes
from functools import lru_cache
import gzip
import json
import os
from pathlib import Path
import shutil
import tempfile
import weakref

from huggingface_hub import hf_hub_download, model_info
import numpy as np

from vvrite.locales import get_locale
from vvrite.qwen_inference import _check_cancelled


MODEL_ID = "TelegramMessenger/TinyASR"
REVISION = "7a22af6ecb5b28aab96afb92be6b528b079a4d7d"
_API_VERSION = 10
_VAD_FILE = "models/silero_vad.onnx.gz"
_DETECTOR_FILE = "models/tinylid.bin.gz"
_AUTO = "auto"

# App locale code -> model file. The codes are also the ones the models use.
_PACKS = {
    "en": "en-ru-uk", "ru": "en-ru-uk",
    "es": "en-es-it-pt", "it": "en-es-it-pt", "pt": "en-es-it-pt",
    "fr": "fr-de", "de": "fr-de",
    "zh-Hans": "zh", "zh-Hant": "zh",
    "ko": "ko", "ja": "ja", "ar": "ar", "hi": "hi-mr-ur", "tr": "tr-az",
}

# Strength of the spelling hints. On FLEURS recordings with 40-word glossaries,
# 2.0 recovered extra terms without inserting any that were not spoken; from 3.0
# the decoder starts to insert glossary words and can repeat them endlessly.
_HINT_SCORE = 2.0

# Least probability to believe a detected language. On FLEURS recordings in 13
# languages, 1 of 1011 parts between pauses was above it with a wrong language.
_CONFIDENT = 0.7
_MIN_SWITCH_SECONDS = 1.5
_PAUSE_SECONDS = 0.4
_MAX_LOADED_FILES = 3  # ~55 MB of memory each; loading one takes ~0.2 s
_SAMPLE_RATE = 16000


def is_tinyasr(model_id: str) -> bool:
    return model_id.partition("#")[0] == MODEL_ID


def model_id_for(prefs) -> str:
    language = prefs.asr_language if prefs.asr_language in _PACKS else _AUTO
    return f"{MODEL_ID}#{language}"


def _pack_file(language: str) -> str:
    return f"models/{_PACKS[language]}.tzf.gz"


def _files(model_id: str) -> list[str]:
    language = model_id.partition("#")[2]
    if language == _AUTO:
        return [_VAD_FILE, _DETECTOR_FILE, *sorted({_pack_file(code) for code in _PACKS})]
    return [_VAD_FILE, _pack_file(language)]


def download(model_id: str, *, local_files_only: bool = False) -> list[str]:
    """Fetch only the files this id needs: the repository holds ~10 GB in total."""
    return [hf_hub_download(MODEL_ID, name, revision=REVISION,
                            local_files_only=local_files_only)
            for name in _files(model_id)]


def download_size(model_id: str) -> int:
    names = _files(model_id)
    info = model_info(MODEL_ID, revision=REVISION, files_metadata=True)
    return sum(s.size for s in info.siblings if s.rfilename in names and s.size)


def _library_path() -> Path | None:
    """The bundled library, or the one built for running from source."""
    here = Path(__file__).resolve()
    for path in (here.with_name("libtinyasr.dylib"),
                 here.parents[1] / "vendor" / "tinyasr" / "libtinyasr.dylib"):
        if path.is_file():
            return path
    return None


def is_available() -> bool:
    return _library_path() is not None


@lru_cache(maxsize=1)
def _library():
    path = _library_path()
    if path is None:
        raise RuntimeError("TinyASR is not built. Run scripts/prepare_tinyasr.sh.")
    lib = ctypes.CDLL(str(path))
    handle, text, size = ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t
    for name, result, *arguments in (
        ("tinyasr_version", ctypes.c_uint32),
        ("tinyasr_load_file", handle, text, text, text, size),
        ("tinyasr_free", None, handle),
        ("tinyasr_set_threads", None, handle, ctypes.c_uint32),
        ("tinyasr_file_new", handle, handle, text, ctypes.c_uint32, text, size),
        ("tinyasr_file_set_context", None, handle, text, text, text, ctypes.c_float),
        ("tinyasr_file_push", None, handle, ctypes.POINTER(ctypes.c_float), size),
        ("tinyasr_file_finish", None, handle),
        ("tinyasr_file_next", text, handle),
        ("tinyasr_file_free", None, handle),
        ("tinylid_load", handle, text, size),
        ("tinylid_free", None, handle),
        ("tinylid_set_vad", ctypes.c_int32, handle, text, size),
        ("tinylid_set_threads", None, handle, ctypes.c_uint32),
        ("tinylid_detect", ctypes.c_int32, handle, ctypes.POINTER(ctypes.c_float), size,
         text, text, size, ctypes.POINTER(ctypes.c_float)),
    ):
        function = getattr(lib, name)
        function.restype, function.argtypes = result, arguments
    if lib.tinyasr_version() != _API_VERSION:
        raise RuntimeError(f"Unsupported TinyASR library version: {lib.tinyasr_version()}")
    return lib


def _thread_count() -> int:
    """Performance cores only (waiting on slower cores costs time), at most 4."""
    cores, size = ctypes.c_int(0), ctypes.c_size_t(ctypes.sizeof(ctypes.c_int))
    ctypes.CDLL(None).sysctlbyname(b"hw.perflevel0.physicalcpu", ctypes.byref(cores),
                                   ctypes.byref(size), None, ctypes.c_size_t(0))
    return max(1, min(4, cores.value))


def _samples(audio: np.ndarray):
    return audio.ctypes.data_as(ctypes.POINTER(ctypes.c_float))


def _split_at_pauses(audio: np.ndarray) -> list[np.ndarray]:
    """Contiguous parts of the audio, cut in the middle of each clear pause."""
    frame = _SAMPLE_RATE // 50
    frames = audio[:len(audio) // frame * frame].reshape(-1, frame)
    level = np.sqrt(np.mean(frames * frames, axis=1))
    if not level.size:
        return [audio]
    quiet = level < max(0.003, 0.1 * float(np.percentile(level, 95)))
    edges = np.flatnonzero(np.diff(np.concatenate(([False], quiet, [False])).astype(np.int8)))
    cuts = [(start + end) // 2 * frame for start, end in edges.reshape(-1, 2)
            if start > 0 and end < len(quiet) and end - start >= _PAUSE_SECONDS * 50]
    return np.split(audio, cuts)


class TinyASR:
    """A loaded model. Calls must be serialized, as transcriber.py does."""

    def __init__(self, model_id: str):
        self.model_id = model_id
        self._language = model_id.partition("#")[2]
        self._lib = _library()
        # Look up every file now, so a missing one fails here and not mid-dictation.
        self._paths = dict(zip(_files(model_id), download(model_id, local_files_only=True)))
        # Loaded when needed: {file: (native model, function releasing it)}, with
        # the most recently used last.
        self._recognizers = {}
        self._detector = None
        if self._language == _AUTO:
            self._detector = self._load_detector()
            # Assumed whenever a recording is too short to tell its language.
            self._recent_language = get_locale() if get_locale() in _PACKS else "en"
            self._recognizer(self._recent_language)
        else:
            self._recognizer(self._language)

    def _unpack(self, name: str, folder: str) -> bytes:
        """Decompress a file into the folder and return its path."""
        path = os.path.join(folder, Path(name).stem)
        with gzip.open(self._paths[name]) as source, open(path, "wb") as target:
            shutil.copyfileobj(source, target)
        return os.fsencode(path)

    def _release_with_self(self, free, handle):
        """Free the native object with this one (not at exit), or when called."""
        release = weakref.finalize(self, free, handle)
        release.atexit = False
        return release

    def _load_detector(self):
        data, vad = (gzip.decompress(Path(self._paths[name]).read_bytes())
                     for name in (_DETECTOR_FILE, _VAD_FILE))
        handle = self._lib.tinylid_load(data, len(data))
        if not handle:
            raise RuntimeError("TinyASR: invalid language detection model")
        self._release_with_self(self._lib.tinylid_free, handle)
        if self._lib.tinylid_set_vad(handle, vad, len(vad)):
            raise RuntimeError("TinyASR: invalid voice activity model")
        self._lib.tinylid_set_threads(handle, _thread_count())
        return handle

    def _recognizer(self, language: str):
        name = _pack_file(language)
        loaded = self._recognizers.pop(name, None)
        if loaded is None:
            while len(self._recognizers) >= _MAX_LOADED_FILES:
                _, release = self._recognizers.pop(next(iter(self._recognizers)))
                release()
            error = ctypes.create_string_buffer(512)
            # Read from disk piecewise: unpacking a model in memory takes, and
            # keeps, several times the memory of the loaded model.
            with tempfile.TemporaryDirectory(prefix="vvrite-") as folder:
                handle = self._lib.tinyasr_load_file(
                    self._unpack(name, folder), self._unpack(_VAD_FILE, folder),
                    error, len(error))
            if not handle:
                raise RuntimeError(f"TinyASR: {error.value.decode(errors='replace')}")
            loaded = handle, self._release_with_self(self._lib.tinyasr_free, handle)
            self._lib.tinyasr_set_threads(handle, _thread_count())
        self._recognizers[name] = loaded
        return loaded[0]

    def _detect(self, audio: np.ndarray) -> str | None:
        """The app language spoken, unless that is uncertain."""
        # Both ways of writing Chinese sound the same: offer the one the app uses.
        unused = "zh-Hans" if get_locale() == "zh-Hant" else "zh-Hant"
        candidates = ",".join(code for code in _PACKS if code != unused)
        language, probability = ctypes.create_string_buffer(32), ctypes.c_float()
        found = self._lib.tinylid_detect(
            self._detector, _samples(audio), audio.size, candidates.encode(),
            language, len(language), ctypes.byref(probability))
        if found != 1 or probability.value < _CONFIDENT:
            return None
        return language.value.decode()

    def _by_language(self, audio: np.ndarray) -> list[tuple[str, np.ndarray]]:
        """The audio in order, divided where the speaker changes to another language.

        A recognizer drops or garbles speech in other languages, so a sentence in
        a second language needs its own. A wrong guess would do the same to correct
        speech: parts that are short or uncertain go with the part before them, or
        at the start with the first certain one.
        """
        if self._detector is None:
            return [(self._language, audio)]
        self._recent_language = self._detect(audio) or self._recent_language
        parts = _split_at_pauses(audio)
        if len(parts) == 1:
            return [(self._recent_language, audio)]
        languages = [self._detect(part) if part.size >= _MIN_SWITCH_SECONDS * _SAMPLE_RATE
                     else None for part in parts]
        current = next(filter(None, languages), self._recent_language)
        runs = []
        for part, language in zip(parts, languages):
            current = language or current
            if runs and runs[-1][0] == current:
                runs[-1][1].append(part)
            else:
                runs.append((current, [part]))
        return [(language, np.concatenate(parts)) for language, parts in runs]

    def transcribe(self, audio: np.ndarray, *, hints: str = "", on_partial=None,
                   should_cancel=None) -> str:
        """Transcribe mono 16 kHz audio, reporting progress after each sentence.

        Raises TranscriptionCancelled, like the Qwen backend, between sentences.
        """
        _check_cancelled(should_cancel)
        audio = np.ascontiguousarray(audio, dtype=np.float32)
        text = ""
        for language, part in self._by_language(audio):
            for piece in self._recognize(language, part, hints):
                for word in piece:
                    # Chinese characters and the like are separate, joined "words".
                    text += word["text"] if word.get("join") else " " + word["text"]
                _check_cancelled(should_cancel)
                if on_partial is not None and text.strip():
                    on_partial(text.strip())
        return text.strip()

    def _recognize(self, language: str, audio: np.ndarray, hints: str):
        """Yield the words of each sentence."""
        lib = self._lib
        error = ctypes.create_string_buffer(512)
        job = lib.tinyasr_file_new(self._recognizer(language), language.encode(), 0,
                                   error, len(error))
        if not job:
            raise RuntimeError(f"TinyASR: {error.value.decode(errors='replace')}")
        try:
            if hints:
                lib.tinyasr_file_set_context(job, hints.encode("utf-8", "ignore"),
                                             None, None, _HINT_SCORE)
            lib.tinyasr_file_push(job, _samples(audio), audio.size)
            lib.tinyasr_file_finish(job)
            while (piece := lib.tinyasr_file_next(job)) is not None:
                yield json.loads(piece)
        finally:
            lib.tinyasr_file_free(job)

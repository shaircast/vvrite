"""Responsive, cancellable transcription for the pinned Qwen MLX backend.

mlx-audio 0.4.0's high-level streaming API decodes individual tokens, which
breaks characters whose UTF-8 bytes span multiple tokens. Its non-streaming
API also computes audio features twice to count prompt tokens. Consume raw
tokens instead, decoding complete prefixes only when a preview is requested.
"""

from __future__ import annotations

import sys
from typing import Callable

import numpy as np


_QWEN_MODULE = "mlx_audio.stt.models.qwen3_asr.qwen3_asr"
_MAX_STREAM_SECONDS = 1200.0


class TranscriptionCancelled(Exception):
    """The caller cancelled this transcription; its partial text is discarded."""


def _check_cancelled(should_cancel):
    if should_cancel is not None and should_cancel():
        raise TranscriptionCancelled()


def _qwen_backend(model):
    """Use the fast path only for the already-loaded, known Qwen implementation.

    Looking in sys.modules avoids importing all mlx-audio backends just to
    inspect an unrelated model (or a test double).
    """
    module = sys.modules.get(_QWEN_MODULE)
    backend_type = getattr(module, "Qwen3ASRModel", None)
    wrapper_type = getattr(module, "Model", None)
    if backend_type is None:
        return None
    if type(model) is wrapper_type:
        model = model._model
    if type(model) is not backend_type:
        return None
    if (
        getattr(model, "sample_rate", None) != 16000
        or not callable(getattr(model, "stream_generate", None))
        or not callable(getattr(model, "extract_language", None))
        or not callable(getattr(getattr(model, "_tokenizer", None), "decode", None))
    ):
        return None
    return model


def _transcript(backend, tokens, language, *, partial):
    text = backend._tokenizer.decode(tokens, skip_special_tokens=True)
    if language is None:
        # The language prefix is generated before the actual transcription.
        # Never expose a fragment of that protocol header in the overlay.
        if partial and "<asr_text>" not in text:
            return ""
        _, text = backend.extract_language(text)
    if partial:
        # A byte-level token can end halfway through a Unicode character.
        # Decode the full prefix again on the next token to recover it.
        text = text.rstrip("\ufffd")
    return text.strip()


def generate_text(
    model,
    audio: np.ndarray,
    *,
    max_tokens: int = 8192,
    language: str | None = None,
    system_prompt: str | None = None,
    on_partial: Callable[[str], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> str:
    """Return a final transcription, optionally reporting complete text prefixes.

    ``audio`` is mono 16 kHz audio, as in the app's existing generate call.
    Callbacks run synchronously on the inference thread. A true cancellation
    predicate raises :class:`TranscriptionCancelled` at the next token boundary;
    an in-flight encoder/prefill operation cannot be interrupted midway.

    Unknown models and recordings requiring upstream's long-audio chunking
    retain the original ``generate`` path. They support cancellation checks
    before and after generation, but cannot produce intermediate callbacks.
    """
    _check_cancelled(should_cancel)
    kwargs = {"max_tokens": max_tokens}
    if language is not None:
        kwargs["language"] = language
    if system_prompt is not None:
        kwargs["system_prompt"] = system_prompt

    backend = _qwen_backend(model)
    if (
        backend is None
        or not isinstance(audio, np.ndarray)
        or audio.ndim != 1
        or len(audio) > int(16000 * _MAX_STREAM_SECONDS)
        or max_tokens <= 0
    ):
        result = model.generate(audio, **kwargs)
        _check_cancelled(should_cancel)
        return result.text.strip()

    # Match generate's split_audio_into_chunks(min_chunk_duration=1.0).
    if len(audio) < 16000:
        audio = np.pad(audio, (0, 16000 - len(audio)))

    tokens = []
    previous_partial = ""
    stream = backend.stream_generate(audio, **kwargs)
    try:
        for token, _ in stream:
            _check_cancelled(should_cancel)
            tokens.append(int(token))
            if on_partial is not None:
                text = _transcript(backend, tokens, language, partial=True)
                if text and text != previous_partial:
                    on_partial(text)
                    previous_partial = text
        _check_cancelled(should_cancel)
        return _transcript(backend, tokens, language, partial=False)
    finally:
        # Closing releases the generation KV cache on success, cancellation,
        # and callback errors. Keep upstream's between-utterance cache cleanup.
        stream.close()
        import mlx.core as mx

        mx.clear_cache()

#!/usr/bin/env python3
"""Benchmark caller-supplied audio against a locally cached vvrite model.

No microphone, playback, clipboard, preferences writes, or model downloads.
JSONL goes to stdout; library diagnostics go to stderr.
"""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
from types import SimpleNamespace


_OUTPUT = sys.stdout
_DEFAULT_MODEL = "mlx-community/Qwen3-ASR-1.7B-8bit"


def emit(phase, **values):
    print(json.dumps({"phase": phase, **values}, ensure_ascii=False), file=_OUTPUT, flush=True)


def positive_int(value):
    result = int(value)
    if result <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return result


def positive_float(value):
    result = float(value)
    if not 0 < result < float("inf"):
        raise argparse.ArgumentTypeError("must be a finite number greater than zero")
    return result


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audio", nargs="+", action="extend", required=True, type=Path,
                        help="audio files to read; may be specified more than once")
    parser.add_argument("--model", default=_DEFAULT_MODEL,
                        help="existing local model directory or already-cached Hub model ID")
    parser.add_argument("--repeats", type=positive_int, default=3,
                        help="serialized measurements per input (default: 3)")
    parser.add_argument("--max-tokens", type=positive_int, default=8192,
                        help="identical generation limit for baseline and each app inference")
    parser.add_argument("--language", default="auto",
                        help="recognition locale code, for example auto, en, or ko")
    parser.add_argument("--custom-words", default="",
                        help="explicit spelling hints; never reads saved app preferences")
    parser.add_argument("--realtime", action="store_true",
                        help="also replay every input at its real duration through DictationSession")
    parser.add_argument("--min-segment-seconds", type=positive_float, action="append",
                        help="replay minimum segment duration; repeat to compare settings (default: 6)")
    parser.add_argument("--pause-seconds", type=positive_float, default=0.7,
                        help="replay pause threshold (default: 0.7)")
    parser.add_argument("--block-ms", type=positive_float, default=100.0,
                        help="simulated capture block duration (default: 100 ms)")
    args = parser.parse_args()
    for path in args.audio:
        if not path.is_file():
            parser.error(f"audio file does not exist: {path}")
    args.min_segment_seconds = args.min_segment_seconds or [6.0]
    return args


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def sysctl(name):
    try:
        return subprocess.check_output(["sysctl", "-n", name], text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def replay(transcriber, session_type, pcm, sample_rate, prefs, *, minimum, pause, block_ms):
    """Feed owned PCM blocks at capture pace; inference runs only on its worker."""
    started = time.perf_counter()
    first_partial = None
    segments = []

    def preview(text):
        nonlocal first_partial
        if text and first_partial is None:
            first_partial = time.perf_counter() - started

    def infer(samples, rate, **callbacks):
        segment_start = time.perf_counter()
        text = transcriber.transcribe_audio(samples, rate, prefs, **callbacks)
        segments.append({
            "started_from_record_start_s": segment_start - started,
            "audio_duration_s": len(samples) / rate,
            "inference_s": time.perf_counter() - segment_start,
        })
        return text

    session = session_type(infer, on_partial=preview, min_segment_seconds=minimum,
                           pause_seconds=pause)
    step = max(1, round(sample_rate * block_ms / 1000))
    try:
        for offset in range(0, len(pcm), step):
            end = min(offset + step, len(pcm))
            # A capture callback receives a block only after it has been recorded.
            deadline = started + end / sample_rate
            time.sleep(max(0.0, deadline - time.perf_counter()))
            session.feed(pcm[offset:end].copy(), sample_rate)
        stopped = time.perf_counter()
        completed_at_stop = session.completed_segments
        text = session.finish((pcm, sample_rate))
        return {
            "stop_to_final_s": time.perf_counter() - stopped,
            "record_wall_s": stopped - started,
            "first_partial_from_record_start_s": first_partial,
            "completed_segments_before_stop": completed_at_stop,
            "completed_segments": session.completed_segments,
            "used_fallback": session.used_fallback,
            "segment_inferences": segments,
            "text": text,
        }
    except BaseException:
        session.cancel()
        # Do not leave this process's MLX worker active after an interrupted run.
        session._done.wait()
        raise


def run(args):
    # Set before importing HF/Transformers. Even an uncached model ID must fail
    # locally rather than making an implicit download part of this benchmark.
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

    import miniaudio
    import numpy as np
    from huggingface_hub import snapshot_download
    from vvrite import transcriber
    from vvrite.dictation import DictationSession
    from vvrite.locales import ASR_LANGUAGE_MAP

    if args.language != "auto" and args.language not in ASR_LANGUAGE_MAP:
        raise ValueError(f"Unknown recognition locale: {args.language}")
    model_path = Path(args.model).expanduser()
    if not model_path.is_dir():
        model_path = Path(snapshot_download(args.model, local_files_only=True))
    emit("environment", python=platform.python_version(), platform=platform.platform(),
         cpu=sysctl("machdep.cpu.brand_string"), memory_bytes=sysctl("hw.memsize"),
         packages={name: importlib.metadata.version(name)
                   for name in ("mlx-audio", "mlx", "mlx-lm", "transformers", "miniaudio")},
         model=args.model, local_model_path=str(model_path.resolve()),
         config={key: value for key, value in vars(args).items() if key not in ("audio", "model")})

    started = time.perf_counter()
    model = transcriber.load_model(str(model_path))
    load_s = time.perf_counter() - started
    # This process owns one model. Use the app's inference function with explicit
    # settings and never construct Preferences/NSUserDefaults.
    transcriber._model = model
    transcriber._warmed_up = False
    started = time.perf_counter()
    transcriber.warm_up()
    emit("model_ready", load_s=load_s, warm_up_s=time.perf_counter() - started)

    prefs = SimpleNamespace(max_tokens=args.max_tokens, asr_language=args.language,
                            custom_words=args.custom_words)
    baseline_kwargs = {"max_tokens": args.max_tokens}
    if args.language != "auto":
        baseline_kwargs["language"] = ASR_LANGUAGE_MAP[args.language]
    if args.custom_words.strip():
        baseline_kwargs["system_prompt"] = f"Use the following spellings: {args.custom_words.strip()}"

    for path in args.audio:
        path = path.resolve()
        source = miniaudio.get_file_info(str(path))
        sample_rate = int(source.sample_rate)
        started = time.perf_counter()
        decoded = miniaudio.decode_file(
            str(path), output_format=miniaudio.SampleFormat.SIGNED16,
            nchannels=1, sample_rate=sample_rate,
        )
        pcm = np.asarray(decoded.samples, dtype=np.int16)
        decode_s = time.perf_counter() - started
        started = time.perf_counter()
        prepared = transcriber.prepare_audio(pcm, sample_rate)
        prepare_s = time.perf_counter() - started
        emit("audio_ready", audio=str(path), sha256=file_hash(path),
             source_sample_rate=sample_rate, source_channels=source.nchannels,
             audio_duration_s=len(pcm) / sample_rate, model_samples=len(prepared),
             decode_s=decode_s, prepare_s=prepare_s)

        for repeat in range(1, args.repeats + 1):
            # Baseline is intentionally the original upstream full-audio path,
            # not the new streaming adapter. Audio preparation is timed above.
            started = time.perf_counter()
            baseline = model.generate(prepared, **baseline_kwargs)
            baseline_s = time.perf_counter() - started
            baseline_text = baseline.text.strip()
            emit("baseline", audio=str(path), repeat=repeat, generate_s=baseline_s,
                 generation_tokens=getattr(baseline, "generation_tokens", None),
                 text=baseline_text)

            first_partial = None
            started = time.perf_counter()

            def preview(text):
                nonlocal first_partial
                if text and first_partial is None:
                    first_partial = time.perf_counter() - started

            current = transcriber.transcribe_audio(pcm, sample_rate, prefs, on_partial=preview)
            emit("current_full_audio", audio=str(path), repeat=repeat,
                 prepare_and_generate_s=time.perf_counter() - started,
                 first_partial_s=first_partial, exact_equal_to_baseline=current == baseline_text,
                 text=current)

            if args.realtime:
                for minimum in args.min_segment_seconds:
                    result = replay(transcriber, DictationSession, pcm, sample_rate, prefs,
                                    minimum=minimum, pause=args.pause_seconds, block_ms=args.block_ms)
                    emit("realtime", audio=str(path), repeat=repeat,
                         min_segment_seconds=minimum, pause_seconds=args.pause_seconds,
                         block_ms=args.block_ms, baseline_generate_s=baseline_s,
                         exact_equal_to_baseline=result["text"] == baseline_text, **result)


def main():
    args = parse_args()
    try:
        with redirect_stdout(sys.stderr):
            run(args)
    except KeyboardInterrupt:
        emit("interrupted")
        return 130
    except Exception as exc:
        emit("error", error_type=type(exc).__name__, message=str(exc))
        print(f"Benchmark failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# Dictation latency

vvrite overlaps transcription with recording at pauses, then transcribes the
remaining audio when recording stops. A single worker owns each session. The
destination application receives the final result once; intermediate text appears
in the overlay. Audio is retained in memory for full-recording recovery if a
segment fails. Continuous speech is not split at a fixed time limit.

The pause policy uses a minimum segment duration of 6 seconds and at least
0.7 seconds of low-energy audio. This is an energy-based boundary heuristic,
not a speech-recognition confidence measure. It preserves samples but changes
the recognition context, so punctuation and word formatting can change across
segment boundaries. Quiet speech and pauses within a sentence need further
evaluation with representative recordings.

## Reproduce measurements

Use the project's installed environment and an already-cached model. The script
does not download models, use the microphone, play audio, access the clipboard,
or read/write saved app preferences. It reads only the audio paths supplied on
the command line. Its JSONL output includes those inputs' final transcripts.

```bash
.venv/bin/python scripts/benchmark_latency.py \
  --audio /tmp/vvrite-latency/en.wav /tmp/vvrite-latency/ko.wav \
  --repeats 3 --max-tokens 1024 > /tmp/vvrite-short-latency.jsonl
```

Compare the original full-audio `model.generate` path, the current full-audio
path with previews, and real-time replay through `DictationSession`:

```bash
.venv/bin/python scripts/benchmark_latency.py \
  --audio /tmp/vvrite-latency/en-long.wav /tmp/vvrite-latency/ko-long.wav \
          /tmp/vvrite-latency/mixed-long.wav \
  --realtime --repeats 1 --max-tokens 1024 \
  --min-segment-seconds 6 --min-segment-seconds 12 \
  > /tmp/vvrite-replay-latency.jsonl
```

Each replay takes the actual audio duration. Measurements run serially using one
model and the app's warm-up. Avoid running another ASR or GPU workload at the
same time. `--model` accepts an existing directory or a cached Hub model ID;
the default is `mlx-community/Qwen3-ASR-1.7B-8bit`. Optional `--language ko`
and `--custom-words 'vvrite, refresh token'` apply the same settings to both
paths. `--block-ms` defaults to 100 to reproduce the measurements below; actual
microphone callback sizes can differ.

The JSONL phases distinguish:

- `environment`: hardware, runtime versions, model snapshot and options.
- `model_ready`: load and warm-up time.
- `audio_ready`: file decode and in-memory preparation time, sample rate and hash.
- `baseline`: original inference time on prepared audio, token count and text.
- `current_full_audio`: preparation plus inference time and time to first preview.
- `realtime`: time from the final fed block to the final result, first preview
  relative to recording start, completed segments, per-segment inference time,
  fallback status and text.

The replay's `stop_to_final_s` excludes hardware stream shutdown, UI dispatch and
paste delivery. The original baseline excludes audio preparation; that cost is
reported separately. Exact transcript equality is a diagnostic, not proof of
accuracy. Compare outputs to the supplied speech as well as to each other.
The token limit applies to each app segment; setting an artificially small limit
can truncate baseline and segmented outputs differently.

## Synthetic fixtures

The following generates the non-private English and Korean clips used below.
`say` writes files without playing them. Installed macOS voice versions can
change synthesized output; record the input hashes emitted by the benchmark.

```bash
mkdir -p /tmp/vvrite-latency
say -v Samantha -r 180 -o /tmp/vvrite-latency/en.aiff \
  'Please update the login flow so that an expired refresh token is retried once. If it fails, send the user back to the login screen.'
say -v Yuna -r 180 -o /tmp/vvrite-latency/ko.aiff \
  '로그인 화면에서 토큰이 만료되면 재시도는 한 번만 하고 실패하면 로그인 화면으로 보내 주세요. 숫자는 십오가 아니라 오십입니다.'
afconvert -f WAVE -d LEI16@16000 -c 1 /tmp/vvrite-latency/en.aiff /tmp/vvrite-latency/en.wav
afconvert -f WAVE -d LEI16@16000 -c 1 /tmp/vvrite-latency/ko.aiff /tmp/vvrite-latency/ko.wav
```

Create longer fixtures by repeating four coherent speech blocks with one second
of inserted digital silence between blocks. There is no added pause at the end.
These explicit synthetic pauses test scheduling; they do not represent measured
human pause behavior.

```bash
.venv/bin/python - <<'PY'
from pathlib import Path
import numpy as np
import soundfile as sf

directory = Path('/tmp/vvrite-latency')
en, en_rate = sf.read(directory / 'en.wav', dtype='int16')
ko, ko_rate = sf.read(directory / 'ko.wav', dtype='int16')
assert en_rate == ko_rate == 16000
pause = np.zeros(16000, dtype=np.int16)
for name, blocks in {
    'en-long': [en, en, en, en],
    'ko-long': [ko, ko, ko, ko],
    'mixed-long': [ko, en, ko, en],
}.items():
    parts = []
    for index, block in enumerate(blocks):
        if index:
            parts.append(pause)
        parts.append(block)
    sf.write(directory / f'{name}.wav', np.concatenate(parts), 16000, subtype='PCM_16')
PY
```

## Measurements on 2026-09-08

Environment: Apple M3 Max, 48 GiB unified memory, macOS 26.5.1 arm64,
Python 3.11.15, mlx-audio 0.4.0, mlx 0.31.1, mlx-lm 0.30.5,
Transformers 5.0.0rc3. Model: `mlx-community/Qwen3-ASR-1.7B-8bit`,
snapshot `a8379a2e2f9e313c9292cdf1af4055ab56d50d55`.

The short full-audio adapter was checked against the original backend with
English and Korean, automatic and forced language, custom spelling hints,
empty input, silence, half-second speech and mixed-language speech. All 12
final outputs matched, as did six additional token-budget cases. No partial
contained a replacement character. Prepared 44.1 and 48 kHz input also produced
the same text as the former WAV decode path. Resampler endpoint handling was
subsequently corrected and checked for exact sample equality in 55 cases,
including very short tails.

| Full-audio fixture | Original final result | First preview | Current final result |
|---|---:|---:|---:|
| English, 7.81 s | 304 ms | 121 ms | 304 ms |
| Korean, 8.88 s | 446 ms | 130 ms | 440 ms |

The larger improvement comes from inference performed while recording. In
real-time replay with a 6-second minimum and 0.7-second pause threshold:

| Fixture | Duration | Original inference after stop | Replay stop to final | Reduction |
|---|---:|---:|---:|---:|
| English | 34.25 s | 1.043 s | 0.343 s | 67% |
| Korean | 38.52 s | 1.617 s | 0.482 s | 70% |
| Korean + English | 36.38 s | 0.993 s | 0.350 s | 65% |

Three segments completed before recording stopped in each case. English text
matched exactly. Korean differed once in rendering the same numbers as
`십오`/`오십` instead of `15`/`50`. In the mixed-language fixture the original
batch output omitted the first Korean block; 6-second segmentation retained all
four blocks. A 12-second minimum paired Korean and English blocks and omitted
both Korean blocks, illustrating that segmentation can also worsen recognition.

These are single replay measurements on synthetic audio, not latency percentiles
or evidence of broad accuracy equivalence. The fixtures contain repeated speech
and explicit digital pauses. Uninterrupted speech, noisy or quiet microphones,
mid-sentence pauses, less capable Macs, thermal pressure and other applications
need separate evaluation. The goal is lower end-to-end task time, including
review and correction, rather than improving one inference number at any cost.

## Capture and delivery checks

Default microphone resolution originally made seven format-support probes and
took 205.97, 167.71 and 164.63 ms in three measurements. The revised path makes
one probe and measured 31.60, 22.57, 21.94, 22.04 and 22.97 ms in five
measurements. These are device-selection CPU/Core Audio costs; they are distinct
from ASR time and are not included in the replay table.

A direct microphone timing check retained no audio and compared the existing
high-latency PortAudio setting with the low-latency setting, five trials each:

| Capture setting | Median time to first buffer | Median stream stop | Status errors |
|---|---:|---:|---:|
| High, retained default | 79.9 ms | 128.3 ms | 0 |
| Low, experiment | 71.5 ms | 127.9 ms | 0 |

The default remains high: the roughly 8 ms improvement was small, and this
experiment did not establish reliability under sustained inference load.
Recorder cleanup now runs off the UI thread. The former fixed 50 ms wait before
paste was removed. Clipboard restoration still waits 200 ms, but the busy state
and overlay finish when paste is dispatched rather than after that cleanup.
Dispatch timing does not prove that the target application accepted the paste.

The included [benchmark smoke output](latency-benchmark.jsonl) records the
reproducible CLI's short English/Korean and English real-time smoke run. It
contains only the synthesized fixtures above. It is a runtime and JSONL-format
check, separate from the longer replay comparison.

## Backend constraints

The installed Qwen backend streams output tokens for a complete audio input;
it does not expose an incremental audio/KV-cache append API. Its high-level
`generate(stream=True)` decodes individual tokens, corrupting Korean characters
whose UTF-8 bytes span tokens. vvrite instead cumulatively decodes raw
`stream_generate` tokens and hides incomplete trailing characters in previews.
Unknown models and audio longer than the upstream 1200-second chunk limit keep
the original `generate` path.

Profiling found two mel-feature passes in the original path, including one only
for prompt-token accounting. Removing the duplicate saved roughly 0–11 ms on
short clips and 20–35 ms on a repeated 62.5-second English clip. Autoregressive
decoding remained the main cost. Disabling every MLX cache clear saved around
20 ms on short clips but retained approximately 1.2–1.3 GiB of allocator cache;
that global modification was not adopted.

No signed build, release or deployment is required to run this benchmark.

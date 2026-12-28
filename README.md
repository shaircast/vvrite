<p align="center">
  <img src="assets/icon.png" width="128" height="128" alt="vvrite icon">
</p>

<h1 align="center">vvrite</h1>

<p align="center">
  macOS menu bar app that transcribes your voice and pastes the text — powered by on-device AI.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/platform-macOS_(Apple_Silicon)-blue" alt="macOS">
  <img src="https://img.shields.io/badge/model-Qwen3--ASR--1.7B--8bit-green" alt="Model">
  <img src="https://img.shields.io/badge/runtime-MLX-orange" alt="MLX">
</p>

<p align="center">
  <a href="README.ko.md">한국어</a> · <a href="README.ja.md">日本語</a> · <a href="README.zh-Hans.md">简体中文</a> · <a href="README.zh-Hant.md">繁體中文</a> · <a href="README.es.md">Español</a> · <a href="README.fr.md">Français</a> · <a href="README.de.md">Deutsch</a>
</p>

---

## How It Works

1. Press the hotkey (default: `Option + Space`)
2. Speak — a recording overlay appears on screen
3. Press the hotkey again to stop
4. Your speech is transcribed locally and pasted into the active text field

Prefer hold-to-talk? Switch to **push-to-talk** mode in Settings and just hold a key — even a single modifier like Right `⌘` — while you speak, then release to transcribe.

Everything runs on-device using [MLX](https://github.com/ml-explore/mlx). No audio leaves your Mac.
The default model also brings strong multilingual ASR support, so supported languages such as Korean, English, Japanese, Chinese, Cantonese, French, German, and Spanish work out of the box.

## Features

- **On-device transcription** — Qwen3-ASR running via mlx-audio, no cloud API needed
- **Multilingual-ready** — the default Qwen3-ASR model supports language identification and transcription across 30 languages and 22 Chinese dialects, and vvrite does not lock transcription to a single language
- **Choice of model** — accurate Qwen3-ASR (2.3 GB) or small, fast TinyASR (about 40 MB for one language, 300 MB for automatic detection), in Settings → Language
- **Custom words and projects** — list names and terms you use, with a separate list for each project
- **Global hotkey** — trigger from any app, configurable in Settings
- **Two recording modes** — *toggle* (press to start/stop) or *push-to-talk* (hold to talk, even a single modifier like Right `⌘`), each with its own hotkey
- **Menu bar app** — lives quietly in your status bar
- **Recording overlay** — visual feedback with audio level bars and timer
- **ESC to cancel** — press Escape during recording to dismiss without transcribing
- **Auto-paste** — transcribed text is pasted directly into the active field
- **Guided onboarding** — first launch walks you through permissions and model download

## Language Support

vvrite uses [`mlx-community/Qwen3-ASR-1.7B-8bit`](https://huggingface.co/mlx-community/Qwen3-ASR-1.7B-8bit), which is an MLX conversion of [`Qwen/Qwen3-ASR-1.7B`](https://huggingface.co/Qwen/Qwen3-ASR-1.7B). According to the official Qwen model card, Qwen3-ASR-1.7B supports language identification and speech recognition for 30 languages and 22 Chinese dialects.

That includes Korean, English, Japanese, Chinese, Cantonese, Arabic, German, French, Spanish, Portuguese, Indonesian, Italian, Russian, Thai, Vietnamese, Turkish, Hindi, Malay, Dutch, Swedish, Danish, Finnish, Polish, Czech, Filipino, Persian, Greek, Hungarian, Macedonian, and Romanian, plus regional Chinese dialect support. vvrite runs this model through mlx-audio. The recognition language is configurable and detected automatically by default.

### TinyASR

[TinyASR](https://github.com/dkaraush/tinyasr) can be selected instead during setup or in Settings → Language → Model. It runs on the CPU and follows vvrite's recognition language setting:

- **A specific language** downloads only that language's files, about 40 MB.
- **Automatic** downloads all 14 of vvrite's languages and a language detector, about 300 MB. The language of every recording is detected, and a sentence in another language after a pause is usually recognized in that language too, though it can be missed, especially when much quieter than the rest. Clips under about 1.5 seconds may be too short to tell; they are then assumed to be in the previous language.

Each sentence is recognized in one language, so English terms inside, say, a Korean sentence are often written as they sound. Custom words and project vocabularies help only partly: in a check with 12 synthetic Korean clips, TinyASR wrote 8 of 24 listed English terms exactly, and Qwen3-ASR 9.

| Character error rate on FLEURS recordings | Qwen3-ASR | TinyASR |
|---|---:|---:|
| Korean, 48 recordings | **3.56%** | 4.40% |
| English, 30 recordings | **3.31%** | 4.68% |

This is a small check on read speech (FLEURS dev split) without a glossary, not a full benchmark.

## Requirements

- macOS 15+ on Apple Silicon for pre-built .app; macOS 13+ when building from source
- Disk space for the ASR model: 2.3 GB for Qwen3-ASR, or 40–300 MB for TinyASR
- [Rust](https://rustup.rs) to build TinyASR (optional when running from source)
- Microphone permission
- Accessibility permission (for global hotkey)

## Installation

### From Source

```bash
# Clone
git clone https://github.com/shaircast/vvrite.git
cd vvrite

# Install dependencies
pip install -r requirements.txt
./scripts/prepare_tinyasr.sh  # optional: adds TinyASR to the model list

# Run
python -m vvrite
```

### Build as .app

```bash
pip install -r requirements.txt
./scripts/prepare_sparkle.sh
vendor/Sparkle/bin/generate_keys --account vvrite
export SPARKLE_PUBLIC_ED_KEY="..."  # SUPublicEDKey from generate_keys
./scripts/build.sh
open dist/vvrite.dmg
```

`./scripts/build.sh` is the supported build path. It performs the PyInstaller build, Sparkle framework embedding, code signing, notarization, stapling, and DMG creation. It requires a configured Apple Developer signing identity, `notarytool` profile, and Sparkle EdDSA public key.

For release publishing, set `SPARKLE_GENERATE_APPCAST=1` to copy the final DMG into `dist/sparkle-updates/` and generate `appcast.xml`. The build script signs appcasts with the Keychain item from `SPARKLE_KEY_ACCOUNT` (`vvrite` by default). Upload both `appcast.xml` and the versioned DMG to the GitHub release; the default appcast URL is `https://github.com/shaircast/vvrite/releases/latest/download/appcast.xml`.

## Usage

| Action | Shortcut |
|---|---|
| Start / stop recording (toggle mode) | `Option + Space` (configurable) |
| Hold to talk (push-to-talk mode) | hold `Right ⌘` (configurable) |
| Cancel recording | `Escape` |
| Switch recording mode | Settings → General → Recording Mode |
| Open settings | Click menu bar icon → Settings |

On first launch, the onboarding wizard will guide you through:
1. Granting microphone and accessibility permissions
2. Setting your preferred hotkey
3. Choosing the recognition language and the ASR model, and downloading it (2.3 GB, or 40–300 MB for TinyASR)

## Tech Stack

| Component | Technology |
|---|---|
| UI | PyObjC (AppKit, Quartz) |
| ASR Model | [Qwen3-ASR-1.7B-8bit](https://huggingface.co/mlx-community/Qwen3-ASR-1.7B-8bit) or [TinyASR](https://huggingface.co/TelegramMessenger/TinyASR) |
| Inference | [mlx-audio](https://github.com/ml-explore/mlx-audio) on Apple Silicon GPU; [tinyasr](https://github.com/dkaraush/tinyasr) on CPU |
| Audio | sounddevice |
| Packaging | PyInstaller |

## License

MIT — see [LICENSE](LICENSE) for details.

The ASR model [Qwen3-ASR-1.7B-8bit](https://huggingface.co/mlx-community/Qwen3-ASR-1.7B-8bit) is licensed under Apache 2.0.

Release builds include the [TinyASR](https://github.com/dkaraush/tinyasr) library, licensed under the GNU GPL v3 or later, so they are distributed as a whole under the GPL v3. The library is built unmodified from the commit pinned in [`scripts/prepare_tinyasr.sh`](scripts/prepare_tinyasr.sh), and its models are licensed the same way. `TINYASR_ENABLED=0 ./scripts/build.sh` builds without it. vvrite's own source code remains under MIT.

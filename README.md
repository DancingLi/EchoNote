# EchoNote — Local Qwen3-ASR Meeting Transcription & AI Summarization Studio

A modern, privacy-first Windows desktop studio for **local GPU meeting transcription**, **zero-VRAM speaker diarization**, **simultaneous system audio + microphone recording**, and **zero-omission AI meeting summarization**.

Built for **8 GB laptop GPUs** (e.g., RTX 4060 Laptop) using [Qwen3-ASR](https://github.com/QwenLM/Qwen3-ASR) and [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx). Your meeting audio never leaves your computer.

---

## Features

- **8 GB VRAM-Safe Local GPU Transcription**
  - Auto-discovers locally installed `Qwen3-ASR-1.7B` / `Qwen3-ASR-0.6B` and `Qwen3-ForcedAligner-0.6B` models (from `ECHONOTE_MODELS_DIR`, `./models`, HuggingFace cache, ModelScope cache, or `AI-Models` folders).
  - **Pause-aware smart chunking:** Slices long audio/video files at quiet silence valleys (default `90 s`, configurable `45 s–240 s`) in $O(N)$ time.
  - **Strict two-stage sequential GPU isolation:** Loads `Qwen3-ASR` in `bfloat16` (`batch_size=1`), completely unloads and clears CUDA cache, then loads `Qwen3-ForcedAligner-0.6B` for word-level timestamps — never holding both models in VRAM at once.
  - **Automatic CUDA OOM recovery & resumable checkpoints:** Automatically bisects any chunk that hits OOM at its quietest midpoint and persists per-chunk checkpoints so multi-hour meetings can always resume cleanly.
- **100% Local Zero-VRAM Global Speaker Diarization**
  - Runs on **CPU (0 MiB GPU VRAM)** with **no HuggingFace gated token required**, powered by `sherpa-onnx` (**3D-Speaker CAM++ ZH/EN** + **Pyannote Segmentation 3.0**).
  - **Two-Stage Global Voiceprint Clustering & Short-Turn Absorption**: Extracts full-sentence L2-normalized CAM++ embeddings across the entire meeting (averaging sliding sub-windows on long turns), clusters reliable turns globally via hierarchical agglomerative clustering + centroid consolidation, and absorbs brief replies (`< 1.8 s`) into existing speakers so short interjections never invent ghost speakers.
  - Supports **Fast CPU Re-detect Speakers** (re-cluster any completed meeting in seconds without re-running GPU ASR), speaker filtering, one-click speaker renaming, and **Speaker Merging** (either via `Merge →` or assigning identical names).
- **Universal Windows Meeting Recorder (System Audio + Microphone)**
  - Uses Windows WASAPI Loopback (`pyaudiowpatch`) with lock-free callbacks and wall-clock timeline stitching to capture **both** remote participants (Teams, Zoom, Google Meet, Tencent Meeting, Feishu, WeChat, Discord, browser calls) and your microphone simultaneously — no bots joining your meeting, no per-app plugins.
  - **Silent Global Hotkey (`Right Alt + /`)**: Press **Right Alt + `/`** from any Windows app to silently enter meeting recording mode immediately with zero popups, alerts, or focus interruption.
- **Multi-Provider AI Summarizer & Live Model Pulling**
  - Bring your own API key, subscription relay/proxy, or local model server: **OpenAI**, **Anthropic Claude**, **Google Gemini**, **DeepSeek**, **Alibaba Qwen (DashScope)**, **Moonshot (Kimi)**, **Zhipu (GLM)**, **OpenRouter**, **SiliconFlow**, **Ollama**, **LM Studio**, or any custom OpenAI/Anthropic/Gemini-compatible endpoint.
  - **One-click Fetch Available Models:** Pulls the live model list directly from each provider so you can pick any available model from a searchable dropdown.
  - **Zero-Omission Summarization & Map-Reduce:** Uses structured meeting templates with clickable `[MM:SS]` audio-jump citations and automatically runs **multi-chapter Map-Reduce** extraction on long meetings so decisions, figures, deadlines, and action items are never dropped.
  - Includes **Ask This Meeting** grounded follow-up Q&A and exports to **Markdown (`.md`)**, **Plain Text (`.txt`)**, **Word-Aligned Subtitles (`.srt`)**, and **JSON (`.json`)**.
- **Modern Desktop Experience, System Tray Background Mode & Auto-Updates**
  - **Background Mode (Close to System Tray)**: Closing the window (`×`) hides EchoNote from the screen and Windows Taskbar while keeping recording, transcription, and `Right Alt + /` active in the Windows System Tray (double-click tray icon or Desktop shortcut to reopen instantly; right-click tray icon to Open, Start/Stop Recording, or Quit).
  - **Single-Instance Wakeup & Optional Boot Auto-Start**: Re-launching EchoNote immediately brings the existing window to front instead of starting duplicate instances; optionally enable silent background startup on Windows sign-in under **Settings → General**.
  - Clean Light Studio & Dark Slate themes, interactive Canvas waveform player, inline transcript editing, live GPU VRAM telemetry, and **one-click in-app auto-updates** backed by GitHub Releases with SHA-256 verification.

---

## Quick Start (Windows Installer)

1. Ensure you have:
   - Windows 10 / 11 (64-bit) with an NVIDIA CUDA GPU (8 GB+ VRAM recommended) and [FFmpeg](https://ffmpeg.org/) on `PATH`
   - Python 3.11+ with PyTorch CUDA (`torch+cu12x`) and `qwen-asr` installed
   - Local Qwen3 weights (`Qwen3-ASR-1.7B` or `Qwen3-ASR-0.6B`, plus optional `Qwen3-ForcedAligner-0.6B`) downloaded via HuggingFace or ModelScope
2. Download and run **`EchoNote-Setup-<version>.exe`** from [GitHub Releases](https://github.com/DancingLi/EchoNote/releases).
3. Launch **EchoNote** from the Start Menu or Desktop shortcut.
4. Open **AI Providers & Settings** to add your preferred AI provider API key / Base URL, click **Fetch Available Models**, and start transcribing & summarizing meetings.

> **Auto-Updates:** EchoNote checks GitHub Releases automatically on launch (configurable in **Settings → Updates**). When a new version is published, click **Download Update → Install & Restart** to upgrade seamlessly without manually downloading installers.

---

## Development Setup

```powershell
# 1. Create virtual environment & install Python dependencies
python -m venv .venv
.\.venv\Scripts\Activate.ps1
# Install PyTorch CUDA first according to https://pytorch.org/get-started/locally/
pip install -r requirements.txt

# 2. Build frontend
cd frontend
npm install
npm run build
cd ..

# 3. Run desktop app (or pass --browser)
python desktop.py
```

### Build Windows Installer (`.exe`)

Requires Rust (`cargo`), Node.js, Python, and Inno Setup 7 (`installer/tools/innosetup/ISCC.exe` or `ISCC.exe` on `PATH`):

```powershell
powershell -ExecutionPolicy Bypass -File .\installer\build-installer.ps1
```

Outputs `dist/EchoNote-Setup-<version>.exe` and `dist/SHA256SUMS.txt`.

### Run Tests

```powershell
python -X utf8 -m unittest discover -s tests -v
```

---

## Privacy & Security

- All audio recording, FFmpeg conversion, Qwen3-ASR GPU transcription, word alignment, and speaker diarization run **100% locally** on your Windows PC.
- Your meeting database, audio files, and provider credentials are stored locally under `%LOCALAPPDATA%\EchoNote` (when installed) or `./data` (in development) and are never uploaded anywhere except the transcript text you explicitly send to your chosen AI summarization provider.

## License

[MIT](LICENSE)

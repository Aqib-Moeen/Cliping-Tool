# Cliper Studio

Local AI-powered web app that turns long videos into vertical **9:16** viral shorts (`10s–30s`) with automatic burned-in English captions.

## Features
- **Upload & Convert to 9:16 (`1080×1920`)**: Center Fill Crop or Full Frame + Blurred Background framing via FFmpeg.
- **Custom Clip Count & 10s–30s Duration**: Choose how many shorts to generate (`1–15`) within a `10s–30s` window.
- **Auto English Captions**: Local `faster-whisper` transcription (`tiny` / `base` / `small`, plus optional translation to English) burned into the video in **Viral Pop** or **Clean Box** style, plus downloadable `.srt` files.
- **Viral Moment Picker**: Uses **OpenRouter (NVIDIA Nemotron)** models (`nvidia/nemotron-3.5-super-vl:free`, `nvidia/nemotron-3-ultra-550b-a55b:free`, etc.) with a built-in **Local Smart Scorer** fallback when no API key is configured.

## Quick Start
1. Ensure **Python 3.11+** and **FFmpeg** (with `libass`) are installed.
2. Create a virtual environment and install dependencies:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
3. Run the app (opens `http://127.0.0.1:8000` in your default browser):
   ```powershell
   .\.venv\Scripts\python.exe run.py
   ```
   Or double-click `start.bat` on Windows.

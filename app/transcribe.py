from __future__ import annotations

import math
import struct
import subprocess
import wave
from pathlib import Path
from typing import Any, Callable

from faster_whisper import WhisperModel

_MODEL_CACHE: dict[str, WhisperModel] = {}


def get_whisper_model(model_name: str) -> WhisperModel:
    if model_name not in _MODEL_CACHE:
        _MODEL_CACHE[model_name] = WhisperModel(
            model_name,
            device="cpu",
            compute_type="int8",
        )
    return _MODEL_CACHE[model_name]


def extract_audio_wav(video_path: Path, wav_path: Path) -> bool:
    """Extract mono 16kHz PCM WAV from input video. Returns False if no audio stream."""
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(video_path),
        "-vn",
        "-acodec",
        "pcm_s16le",
        "-ar",
        "16000",
        "-ac",
        "1",
        str(wav_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not wav_path.exists() or wav_path.stat().st_size < 1000:
        return False
    return True


def compute_energy_profile(wav_path: Path, bucket_sec: float = 0.5) -> list[float]:
    """Compute normalized RMS energy (0..1) per fixed time bucket."""
    if not wav_path.exists():
        return []
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        n_frames = wf.getnframes()
        frames_per_bucket = max(1, int(sr * bucket_sec))
        energies: list[float] = []
        read_frames = 0
        while read_frames < n_frames:
            raw = wf.readframes(frames_per_bucket)
            if not raw:
                break
            count = len(raw) // 2
            if count == 0:
                break
            samples = struct.unpack(f"<{count}h", raw[: count * 2])
            sq_sum = sum(s * s for s in samples)
            rms = math.sqrt(sq_sum / count) / 32768.0
            energies.append(rms)
            read_frames += frames_per_bucket

    if not energies:
        return []
    peak = max(energies) or 1.0
    return [round(e / peak, 4) for e in energies]


def transcribe_to_english(
    video_path: Path,
    work_dir: Path,
    whisper_size: str = "base",
    translate_to_english: bool = False,
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    """Extract audio and transcribe with word-level timestamps in English."""
    wav_path = work_dir / "audio_16k.wav"
    if progress_cb:
        progress_cb(12, "Extracting audio track for transcription...")

    has_audio = extract_audio_wav(video_path, wav_path)
    if not has_audio:
        return {
            "has_audio": False,
            "language": "unknown",
            "duration": 0.0,
            "segments": [],
            "energy_profile": [],
        }

    energy_profile = compute_energy_profile(wav_path, bucket_sec=0.5)

    # Choose multilingual model if translating non-English audio, else English-only for speed when available
    clean_size = whisper_size.replace(".en", "")
    if clean_size not in {"tiny", "base", "small", "medium"}:
        clean_size = "base"

    model_name = clean_size if translate_to_english else f"{clean_size}.en"
    task = "translate" if translate_to_english else "transcribe"

    if progress_cb:
        progress_cb(18, f"Loading Whisper ({model_name}) for English captions...")

    model = get_whisper_model(model_name)

    if progress_cb:
        progress_cb(24, "Transcribing speech & aligning word timestamps...")

    segments_iter, info = model.transcribe(
        str(wav_path),
        task=task,
        language=None if translate_to_english else "en",
        word_timestamps=True,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 350},
    )

    segments: list[dict[str, Any]] = []
    total_dur = float(getattr(info, "duration", 0.0) or 0.0)

    for idx, seg in enumerate(segments_iter):
        words = []
        if seg.words:
            for w in seg.words:
                txt = (w.word or "").strip()
                if not txt:
                    continue
                words.append(
                    {
                        "word": txt,
                        "start": round(float(w.start), 3),
                        "end": round(float(w.end), 3),
                    }
                )
        text = (seg.text or "").strip()
        if not text:
            continue
        segments.append(
            {
                "id": idx,
                "start": round(float(seg.start), 3),
                "end": round(float(seg.end), 3),
                "text": text,
                "words": words,
            }
        )
        if progress_cb and total_dur > 0:
            pct = 24 + int(min(1.0, float(seg.end) / total_dur) * 26)
            progress_cb(pct, f"Transcribing audio... {int(min(100, (float(seg.end)/total_dur)*100))}%")

    return {
        "has_audio": True,
        "language": getattr(info, "language", "en") or "en",
        "duration": total_dur,
        "segments": segments,
        "energy_profile": energy_profile,
    }

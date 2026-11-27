from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from app.config import BASE_DIR


def probe_video(video_path: Path) -> dict[str, Any]:
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(video_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {proc.stderr}")

    info = json.loads(proc.stdout)
    v_stream = next(
        (s for s in info.get("streams", []) if s.get("codec_type") == "video"),
        None,
    )
    a_stream = next(
        (s for s in info.get("streams", []) if s.get("codec_type") == "audio"),
        None,
    )
    if not v_stream:
        raise RuntimeError("No video stream found in uploaded file.")

    duration = float(info.get("format", {}).get("duration") or v_stream.get("duration") or 0.0)
    width = int(v_stream.get("width") or 1920)
    height = int(v_stream.get("height") or 1080)

    return {
        "duration": duration,
        "width": width,
        "height": height,
        "has_audio": a_stream is not None,
    }


def _ass_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int(round((sec - int(sec)) * 100))
    if cs >= 100:
        s += 1
        cs -= 100
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _srt_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    ms = int(round((sec - int(sec)) * 1000))
    if ms >= 1000:
        s += 1
        ms -= 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _escape_ass_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def _collect_clip_words(
    segments: list[dict[str, Any]],
    clip_start: float,
    clip_end: float,
) -> list[dict[str, Any]]:
    words: list[dict[str, Any]] = []
    clip_dur = max(0.1, clip_end - clip_start)

    for seg in segments:
        if seg["end"] <= clip_start or seg["start"] >= clip_end:
            continue
        seg_words = seg.get("words") or []
        if seg_words:
            for w in seg_words:
                mid = (w["start"] + w["end"]) / 2.0
                if clip_start - 0.08 <= mid <= clip_end + 0.08:
                    ws = max(0.0, w["start"] - clip_start)
                    we = min(clip_dur, max(ws + 0.08, w["end"] - clip_start))
                    words.append({"word": w["word"], "start": ws, "end": we})
        else:
            # Fallback if word timestamps unavailable: distribute evenly
            tokens = seg["text"].split()
            if not tokens:
                continue
            s_rel = max(0.0, seg["start"] - clip_start)
            e_rel = min(clip_dur, seg["end"] - clip_start)
            step = max(0.1, (e_rel - s_rel) / len(tokens))
            for idx, tok in enumerate(tokens):
                words.append(
                    {
                        "word": tok,
                        "start": round(s_rel + idx * step, 3),
                        "end": round(min(clip_dur, s_rel + (idx + 1) * step), 3),
                    }
                )

    return words


def _group_words_into_cues(
    words: list[dict[str, Any]],
    max_words: int = 4,
    max_chars: int = 24,
) -> list[list[dict[str, Any]]]:
    cues: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    char_len = 0

    for w in words:
        w_text = w["word"].strip()
        if not w_text:
            continue
        pause = (w["start"] - current[-1]["end"]) if current else 0.0
        would_exceed = (
            len(current) >= max_words
            or (char_len + len(w_text) + 1) > max_chars
            or pause > 0.45
        )
        if current and would_exceed:
            cues.append(current)
            current = []
            char_len = 0

        current.append(w)
        char_len += len(w_text) + 1

        if w_text.endswith((".", "!", "?", ",")) and len(current) >= 2:
            cues.append(current)
            current = []
            char_len = 0

    if current:
        cues.append(current)
    return cues


def build_caption_files(
    segments: list[dict[str, Any]],
    clip_start: float,
    clip_end: float,
    ass_path: Path,
    srt_path: Path,
    caption_style: str = "viral_pop",
) -> bool:
    """Create ASS and SRT English caption files for a clip. Returns True if any captions exist."""
    words = _collect_clip_words(segments, clip_start, clip_end)
    if not words:
        srt_path.write_text("", encoding="utf-8")
        return False

    cues = _group_words_into_cues(
        words,
        max_words=3 if caption_style == "viral_pop" else 5,
        max_chars=20 if caption_style == "viral_pop" else 34,
    )

    # Write standard SRT
    srt_lines: list[str] = []
    for idx, cue in enumerate(cues, start=1):
        c_start = cue[0]["start"]
        c_end = cue[-1]["end"]
        line_text = " ".join(w["word"] for w in cue)
        srt_lines.append(f"{idx}\n{_srt_time(c_start)} --> {_srt_time(c_end)}\n{line_text}\n")
    srt_path.write_text("\n".join(srt_lines), encoding="utf-8")

    if caption_style == "none":
        return False

    if caption_style == "clean_box":
        header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Segoe UI,54,&H00FFFFFF,&H00FFFFFF,&H00121212,&H99000000,-1,0,0,0,100,100,0,0,3,12,0,2,70,70,270,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
        events = []
        for cue in cues:
            c_start = cue[0]["start"]
            c_end = max(c_start + 0.15, cue[-1]["end"])
            text = _escape_ass_text(" ".join(w["word"] for w in cue))
            events.append(
                f"Dialogue: 0,{_ass_time(c_start)},{_ass_time(c_end)},Default,,0,0,0,,{text}"
            )
    else:
        # viral_pop: bold uppercase/mixed with active word highlighted in vibrant yellow
        header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,74,&H00FFFFFF,&H0035E1FF,&H00000000,&H80000000,-1,0,0,0,100,100,1,0,1,7,3,2,60,60,290,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
        events = []
        for cue_idx, cue in enumerate(cues):
            next_cue_start = cues[cue_idx + 1][0]["start"] if cue_idx + 1 < len(cues) else None
            for w_idx, w in enumerate(cue):
                w_start = w["start"]
                if w_idx + 1 < len(cue):
                    w_end = max(w_start + 0.06, cue[w_idx + 1]["start"])
                else:
                    w_end = max(w_start + 0.12, w["end"])
                    if next_cue_start is not None:
                        w_end = min(w_end, next_cue_start)

                line = ""
                for j, item in enumerate(cue):
                    raw_word = item["word"]
                    token = _escape_ass_text(raw_word.upper())
                    if j == w_idx:
                        styled = r"{\c&H0035E1FF&\fscx108\fscy108}" + token + r"{\c&H00FFFFFF&\fscx100\fscy100}"
                    else:
                        styled = token
                    if not line or raw_word.startswith(("-", "'", "’", ".", ",", "!", "?")):
                        line += styled
                    else:
                        line += " " + styled
                events.append(
                    f"Dialogue: 0,{_ass_time(w_start)},{_ass_time(w_end)},Default,,0,0,0,,{line}"
                )

    ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return True


def render_short_clip(
    input_video: Path,
    output_video: Path,
    thumb_path: Path,
    start: float,
    end: float,
    aspect_mode: str = "crop",
    ass_path: Path | None = None,
    has_audio: bool = True,
) -> None:
    """Render a 1080x1920 (9:16) short clip with burned-in ASS English captions."""
    duration = max(1.0, end - start)

    if aspect_mode == "blur_pad":
        vf_core = (
            "split[bg][fg];"
            "[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=25:5,eq=brightness=-0.14[bg2];"
            "[fg]scale=1080:1920:force_original_aspect_ratio=decrease,scale=trunc(iw/2)*2:trunc(ih/2)*2[fg2];"
            "[bg2][fg2]overlay=(W-w)/2:(H-h)/2,setsar=1"
        )
    else:
        # Default 9:16 center-fill crop
        vf_core = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1"

    if ass_path is not None and ass_path.exists():
        try:
            rel_ass = ass_path.resolve().relative_to(BASE_DIR.resolve()).as_posix()
        except ValueError:
            rel_ass = ass_path.as_posix().replace(":", r"\:")
        vf_full = f"{vf_core},ass='{rel_ass}'"
    else:
        vf_full = vf_core

    cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        f"{start:.3f}",
        "-i",
        str(input_video),
        "-t",
        f"{duration:.3f}",
        "-vf",
        vf_full,
        "-r",
        "30",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
    ]
    if has_audio:
        cmd.extend(["-c:a", "aac", "-b:a", "128k", "-ar", "44100"])
    else:
        cmd.append("-an")

    cmd.extend(["-movflags", "+faststart", str(output_video)])

    proc = subprocess.run(cmd, cwd=str(BASE_DIR), capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg render failed: {proc.stderr[-600:]}")

    # Generate thumbnail at 0.5s into rendered clip
    thumb_cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        "0.4",
        "-i",
        str(output_video),
        "-vframes",
        "1",
        "-q:v",
        "3",
        str(thumb_path),
    ]
    subprocess.run(thumb_cmd, capture_output=True, text=True)

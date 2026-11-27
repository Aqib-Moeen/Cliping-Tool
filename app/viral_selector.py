from __future__ import annotations

import json
import re
from typing import Any

import httpx

HOOK_WORDS = {
    "why",
    "how",
    "secret",
    "secrets",
    "mistake",
    "mistakes",
    "never",
    "always",
    "truth",
    "stop",
    "wait",
    "actually",
    "imagine",
    "worst",
    "best",
    "crazy",
    "insane",
    "viral",
    "nobody",
    "everyone",
    "money",
    "hack",
    "warning",
    "problem",
    "lesson",
    "number",
    "reason",
    "realize",
    "changed",
    "biggest",
    "billion",
    "million",
    "free",
}


def _fmt_ts(sec: float) -> str:
    m = int(sec // 60)
    s = sec - m * 60
    return f"{m:02d}:{s:05.2f}"


def _overlap_ratio(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    inter = max(0.0, min(a_end, b_end) - max(a_start, b_start))
    if inter <= 0:
        return 0.0
    shortest = max(0.1, min(a_end - a_start, b_end - b_start))
    return inter / shortest


def _snap_and_clamp_clip(
    start: float,
    end: float,
    video_duration: float,
    min_dur: float,
    max_dur: float,
    segments: list[dict[str, Any]],
) -> tuple[float, float]:
    """Snap clip boundaries near segment edges and strictly enforce [min_dur, max_dur]."""
    start = max(0.0, min(start, max(0.0, video_duration - 1.0)))
    end = max(start + 1.0, min(end, video_duration))

    if video_duration <= min_dur:
        return 0.0, round(min(video_duration, max_dur), 3)

    if segments:
        # Snap start to nearest segment start within 1.5s
        best_s = start
        best_s_dist = 1.6
        for seg in segments:
            d = abs(seg["start"] - start)
            if d < best_s_dist:
                best_s_dist = d
                best_s = seg["start"]
        start = best_s

        # Snap end to nearest segment end within 2.0s
        best_e = end
        best_e_dist = 2.1
        for seg in segments:
            d = abs(seg["end"] - end)
            if d < best_e_dist and seg["end"] > start + 2.0:
                best_e_dist = d
                best_e = seg["end"]
        end = best_e

    dur = end - start
    if dur < min_dur:
        needed = min_dur - dur
        # Prefer expanding forward, then backward
        extend_fwd = min(needed, max(0.0, video_duration - end))
        end += extend_fwd
        remaining = min_dur - (end - start)
        if remaining > 0:
            start = max(0.0, start - remaining)
    elif dur > max_dur:
        end = start + max_dur
        # Try to snap end cleanly back to a segment end within [start + min_dur, start + max_dur]
        if segments:
            valid_ends = [
                seg["end"]
                for seg in segments
                if start + min_dur <= seg["end"] <= start + max_dur
            ]
            if valid_ends:
                end = valid_ends[-1]

    start = max(0.0, round(start, 3))
    end = min(video_duration, round(end, 3))
    if end - start > max_dur:
        end = round(start + max_dur, 3)
    if end - start < min_dur and video_duration >= min_dur:
        if start + min_dur <= video_duration:
            end = round(start + min_dur, 3)
        else:
            start = round(max(0.0, video_duration - min_dur), 3)
            end = round(video_duration, 3)

    return start, end


def _window_energy_score(start: float, end: float, energy_profile: list[float]) -> float:
    if not energy_profile:
        return 0.5
    i0 = max(0, int(start / 0.5))
    i1 = min(len(energy_profile), max(i0 + 1, int(end / 0.5) + 1))
    vals = energy_profile[i0:i1]
    if not vals:
        return 0.5
    avg_e = sum(vals) / len(vals)
    peak_e = max(vals)
    return min(1.0, 0.6 * avg_e + 0.4 * peak_e)


def select_viral_clips_local(
    segments: list[dict[str, Any]],
    video_duration: float,
    clip_count: int,
    min_dur: float,
    max_dur: float,
    energy_profile: list[float] | None = None,
) -> list[dict[str, Any]]:
    """Heuristic viral-clip scorer using hook phrases, speech pacing, punctuation, and audio energy."""
    energy_profile = energy_profile or []

    if video_duration <= max_dur and video_duration <= min_dur * 1.3:
        text = " ".join(s["text"] for s in segments).strip() or "Full Video Highlight"
        return [
            {
                "start": 0.0,
                "end": round(min(video_duration, max_dur), 3),
                "title": (text[:48] + "...") if len(text) > 48 else text,
                "hook": text.split(".")[0][:90],
                "viral_score": 84,
                "reason": "Video fits within a single short clip window.",
                "source": "local_heuristic",
            }
        ]

    candidates: list[dict[str, Any]] = []

    if segments:
        n = len(segments)
        for i in range(n):
            w_start = segments[i]["start"]
            if w_start > max(0.0, video_duration - min_dur):
                break
            for j in range(i, n):
                w_end = segments[j]["end"]
                dur = w_end - w_start
                if dur < min_dur:
                    continue
                if dur > max_dur + 2.0:
                    break

                clamped_s, clamped_e = _snap_and_clamp_clip(
                    w_start, w_end, video_duration, min_dur, max_dur, segments
                )
                actual_dur = clamped_e - clamped_s
                if actual_dur < min(min_dur, video_duration):
                    continue

                window_segs = segments[i : j + 1]
                full_text = " ".join(s["text"] for s in window_segs).strip()
                words = re.findall(r"[A-Za-z0-9']+", full_text.lower())
                if len(words) < 8:
                    continue

                # Hook score from first segment
                first_words = set(re.findall(r"[A-Za-z0-9']+", window_segs[0]["text"].lower()))
                hook_hits = len(first_words & HOOK_WORDS)
                has_question = "?" in window_segs[0]["text"] or "?" in full_text
                has_exclaim = "!" in full_text
                ends_cleanly = full_text.endswith((".", "!", "?"))

                wps = len(words) / max(1.0, actual_dur)
                # Optimal speaking pace ~2.0 to 3.8 words/sec
                pace_score = max(0.0, 1.0 - abs(wps - 2.8) / 2.5)
                energy_score = _window_energy_score(clamped_s, clamped_e, energy_profile)
                ideal_dur_mid = (min_dur + max_dur) / 2.0
                dur_score = max(0.0, 1.0 - abs(actual_dur - ideal_dur_mid) / max(5.0, (max_dur - min_dur)))

                raw_score = (
                    52.0
                    + min(16.0, hook_hits * 5.5)
                    + (7.0 if has_question else 0.0)
                    + (4.0 if has_exclaim else 0.0)
                    + (5.0 if ends_cleanly else 0.0)
                    + pace_score * 8.0
                    + energy_score * 8.0
                    + dur_score * 4.0
                )
                viral_score = int(max(60, min(98, round(raw_score))))

                reasons = []
                if hook_hits > 0 or has_question:
                    reasons.append("strong opening hook")
                if energy_score >= 0.6:
                    reasons.append("high vocal energy")
                if wps >= 2.2:
                    reasons.append("engaging pacing")
                if ends_cleanly:
                    reasons.append("clean narrative payoff")
                if not reasons:
                    reasons.append("balanced self-contained segment")

                hook_line = window_segs[0]["text"].strip()
                title_words = hook_line.split()[:7]
                title = " ".join(title_words).rstrip(",.;:")

                candidates.append(
                    {
                        "start": clamped_s,
                        "end": clamped_e,
                        "title": title or f"Highlight {_fmt_ts(clamped_s)}",
                        "hook": hook_line[:110],
                        "viral_score": viral_score,
                        "reason": "Picked for " + ", ".join(reasons) + ".",
                        "source": "local_heuristic",
                    }
                )
    else:
        # Silent / music-only fallback using audio energy windows
        target_dur = min(max_dur, max(min_dur, 20.0))
        step = max(4.0, target_dur * 0.5)
        t = 0.0
        while t + min_dur <= video_duration + 0.1:
            s = t
            e = min(video_duration, t + target_dur)
            if e - s < min_dur and video_duration >= min_dur:
                s = max(0.0, video_duration - min_dur)
                e = video_duration
            e_score = _window_energy_score(s, e, energy_profile)
            candidates.append(
                {
                    "start": round(s, 3),
                    "end": round(e, 3),
                    "title": f"Highlight at {_fmt_ts(s)}",
                    "hook": "Visual & audio peak segment",
                    "viral_score": int(68 + e_score * 25),
                    "reason": "Selected from audio/energy peaks (no speech detected).",
                    "source": "local_heuristic",
                }
            )
            t += step

    candidates.sort(key=lambda c: c["viral_score"], reverse=True)

    chosen: list[dict[str, Any]] = []
    # First pass: strictly low-overlap (< 25%)
    for cand in candidates:
        if len(chosen) >= clip_count:
            break
        if all(_overlap_ratio(cand["start"], cand["end"], x["start"], x["end"]) < 0.25 for x in chosen):
            chosen.append(cand)

    # Second pass if user requested more clips than cleanly fit without overlap
    if len(chosen) < clip_count:
        for cand in candidates:
            if len(chosen) >= clip_count:
                break
            if all(_overlap_ratio(cand["start"], cand["end"], x["start"], x["end"]) < 0.65 for x in chosen):
                chosen.append(cand)

    # Final chronological fallback if still short
    if len(chosen) < clip_count and video_duration >= min_dur:
        target_dur = min(max_dur, max(min_dur, (min_dur + max_dur) / 2.0))
        step = max(min_dur, (video_duration - target_dur) / max(1, clip_count - 1)) if clip_count > 1 else target_dur
        idx = 0
        while len(chosen) < clip_count and idx < clip_count * 2:
            s = min(max(0.0, video_duration - target_dur), idx * step)
            e = min(video_duration, s + target_dur)
            s, e = _snap_and_clamp_clip(s, e, video_duration, min_dur, max_dur, segments)
            if all(_overlap_ratio(s, e, x["start"], x["end"]) < 0.8 for x in chosen):
                chosen.append(
                    {
                        "start": s,
                        "end": e,
                        "title": f"Clip #{len(chosen) + 1} ({_fmt_ts(s)})",
                        "hook": "Auto-selected highlight window",
                        "viral_score": 72,
                        "reason": "Added to satisfy requested clip count across video timeline.",
                        "source": "local_heuristic",
                    }
                )
            idx += 1

    chosen.sort(key=lambda c: c["viral_score"], reverse=True)
    return chosen[:clip_count]


def _extract_json_payload(raw_text: str) -> dict[str, Any] | list[Any]:
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL | re.IGNORECASE).strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, flags=re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        obj_match = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", cleaned)
        if not obj_match:
            raise
        return json.loads(obj_match.group(1))


async def select_viral_clips_openrouter(
    api_key: str,
    model_id: str,
    segments: list[dict[str, Any]],
    video_duration: float,
    clip_count: int,
    min_dur: float,
    max_dur: float,
    energy_profile: list[float] | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    """
    Use an OpenRouter (e.g. NVIDIA Nemotron) model to pick the most viral clips.
    Returns (clips, warning_or_none). Falls back safely if API errors occur.
    """
    if not segments:
        clips = select_viral_clips_local(
            segments, video_duration, clip_count, min_dur, max_dur, energy_profile
        )
        return clips, "No spoken transcript detected; used audio energy selection."

    # Build compact timestamped transcript (trim overly long transcripts gracefully)
    lines = []
    for seg in segments:
        lines.append(f"[{seg['start']:.2f} - {seg['end']:.2f}] {seg['text']}")
    transcript_block = "\n".join(lines)
    if len(transcript_block) > 48000:
        transcript_block = transcript_block[:48000] + "\n... [truncated]"

    system_prompt = (
        "You are an expert short-form viral video editor for TikTok, YouTube Shorts, and Instagram Reels. "
        "Your job is to select the most engaging, high-retention clips from a timestamped transcript. "
        "Return ONLY valid JSON matching the requested schema."
    )

    user_prompt = f"""Analyze this video transcript (total duration: {video_duration:.2f} seconds) and pick the BEST {clip_count} viral short clips.

STRICT RULES:
1. Return EXACTLY {clip_count} clips (unless the video is physically too short to fit {clip_count} distinct moments).
2. Every clip's duration (end - start) MUST be strictly between {min_dur:.0f} and {max_dur:.0f} seconds (10s to 30s).
3. Avoid overlapping clips.
4. Pick moments with:
   - An instant scroll-stopping hook in the first 2 seconds (bold claim, question, surprise, story opener, or actionable tip)
   - High emotional or informational payoff
   - Clean start and clean ending (do not cut mid-sentence)
5. Output ONLY valid JSON in this exact structure:
{{
  "clips": [
    {{
      "start": 12.4,
      "end": 34.8,
      "title": "Short punchy 3-7 word title",
      "hook": "The opening hook line from the clip",
      "viral_score": 94,
      "reason": "One concise sentence on why this clip can go viral"
    }}
  ]
}}

TRANSCRIPT:
{transcript_block}"""

    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "http://localhost:8000",
        "X-Title": "Cliper Shorts Studio",
    }
    payload = {
        "model": model_id.strip(),
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.35,
        "max_tokens": 2500,
    }

    try:
        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers=headers,
                json=payload,
            )
            if resp.status_code >= 400:
                detail = resp.text[:300]
                fallback = select_viral_clips_local(
                    segments, video_duration, clip_count, min_dur, max_dur, energy_profile
                )
                return fallback, f"OpenRouter API returned {resp.status_code} ({detail}). Used local viral scorer fallback."

            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            if isinstance(content, list):
                content = "".join(
                    part.get("text", "") for part in content if isinstance(part, dict)
                )

            parsed = _extract_json_payload(str(content))
            raw_clips = parsed["clips"] if isinstance(parsed, dict) and "clips" in parsed else parsed
            if not isinstance(raw_clips, list):
                raise ValueError("JSON did not contain a clips list.")

            validated: list[dict[str, Any]] = []
            for item in raw_clips:
                if not isinstance(item, dict):
                    continue
                try:
                    raw_s = float(item.get("start", 0.0))
                    raw_e = float(item.get("end", 0.0))
                except (TypeError, ValueError):
                    continue

                s, e = _snap_and_clamp_clip(
                    raw_s, raw_e, video_duration, min_dur, max_dur, segments
                )
                if e - s < min(min_dur, video_duration) - 0.5:
                    continue
                if any(_overlap_ratio(s, e, x["start"], x["end"]) >= 0.45 for x in validated):
                    continue

                score = item.get("viral_score", 85)
                try:
                    score = int(max(50, min(99, int(score))))
                except (TypeError, ValueError):
                    score = 85

                validated.append(
                    {
                        "start": s,
                        "end": e,
                        "title": str(item.get("title") or f"Viral Clip #{len(validated)+1}").strip()[:80],
                        "hook": str(item.get("hook") or "").strip()[:140],
                        "viral_score": score,
                        "reason": str(item.get("reason") or "Selected by OpenRouter NVIDIA AI.").strip()[:220],
                        "source": f"openrouter:{model_id}",
                    }
                )

            # Top up if AI returned fewer than requested
            if len(validated) < clip_count:
                extras = select_viral_clips_local(
                    segments, video_duration, clip_count * 2, min_dur, max_dur, energy_profile
                )
                for ex in extras:
                    if len(validated) >= clip_count:
                        break
                    if all(_overlap_ratio(ex["start"], ex["end"], x["start"], x["end"]) < 0.35 for x in validated):
                        validated.append(ex)

            validated.sort(key=lambda c: c["viral_score"], reverse=True)
            return validated[:clip_count], None

    except Exception as exc:
        fallback = select_viral_clips_local(
            segments, video_duration, clip_count, min_dur, max_dur, energy_profile
        )
        return fallback, f"OpenRouter request error ({exc}). Used local viral scorer fallback."

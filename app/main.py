from __future__ import annotations

import asyncio
import json
import re
import threading
import uuid
import zipfile
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.config import (
    OUTPUTS_DIR,
    PRESET_NVIDIA_MODELS,
    STATIC_DIR,
    UPLOADS_DIR,
    load_saved_config,
    mask_api_key,
    save_config,
)
from app.transcribe import transcribe_to_english
from app.video_processor import build_caption_files, probe_video, render_short_clip
from app.viral_selector import select_viral_clips_local, select_viral_clips_openrouter

app = FastAPI(title="Cliper — AI Viral 9:16 Shorts Studio", version="1.0.0")

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/media", StaticFiles(directory=str(OUTPUTS_DIR)), name="media")

JOBS: dict[str, dict[str, Any]] = {}


class ConfigUpdateRequest(BaseModel):
    api_key: str | None = None
    model_id: str | None = None


class TestKeyRequest(BaseModel):
    api_key: str
    model_id: str | None = None


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name or "video.mp4").strip("._")
    return cleaned or "video.mp4"


def _persist_job(job: dict[str, Any]) -> None:
    job_dir = OUTPUTS_DIR / job["job_id"]
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "job.json").write_text(json.dumps(job, indent=2), encoding="utf-8")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/config")
async def get_config() -> dict[str, Any]:
    cfg = load_saved_config()
    return {
        "has_api_key": bool(cfg["api_key"]),
        "masked_api_key": mask_api_key(cfg["api_key"]),
        "model_id": cfg["model_id"],
        "preset_models": PRESET_NVIDIA_MODELS,
    }


@app.post("/api/config")
async def update_config(req: ConfigUpdateRequest) -> dict[str, Any]:
    cfg = save_config(api_key=req.api_key, model_id=req.model_id)
    return {
        "ok": True,
        "has_api_key": bool(cfg["api_key"]),
        "masked_api_key": mask_api_key(cfg["api_key"]),
        "model_id": cfg["model_id"],
    }


@app.post("/api/openrouter/test")
async def test_openrouter_key(req: TestKeyRequest) -> dict[str, Any]:
    key = req.api_key.strip() or load_saved_config()["api_key"]
    if not key:
        raise HTTPException(status_code=400, detail="Please provide an OpenRouter API key.")

    headers = {
        "Authorization": f"Bearer {key}",
        "HTTP-Referer": "http://localhost:8000",
        "X-Title": "Cliper Shorts Studio",
    }
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get("https://openrouter.ai/api/v1/auth/key", headers=headers)
            if resp.status_code >= 400:
                raise HTTPException(
                    status_code=400,
                    detail=f"OpenRouter rejected the key (HTTP {resp.status_code}).",
                )
            info = resp.json().get("data", {})
            return {
                "ok": True,
                "label": info.get("label") or "Valid OpenRouter Key",
                "is_free_tier": info.get("is_free_tier"),
                "limit_remaining": info.get("limit_remaining"),
            }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Connection error: {exc}")


@app.get("/api/openrouter/models")
async def list_nvidia_models() -> dict[str, Any]:
    models = list(PRESET_NVIDIA_MODELS)
    seen = {m["id"] for m in models}
    live_loaded = False

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get("https://openrouter.ai/api/v1/models")
            if resp.status_code == 200:
                data = resp.json().get("data", [])
                for item in data:
                    mid = str(item.get("id") or "")
                    if not mid.startswith("nvidia/"):
                        continue
                    low = mid.lower()
                    if "embed" in low or "rerank" in low:
                        continue
                    if mid in seen:
                        continue
                    seen.add(mid)
                    pricing = item.get("pricing") or {}
                    is_free = str(pricing.get("prompt", "")) == "0" and str(pricing.get("completion", "")) == "0"
                    models.append(
                        {
                            "id": mid,
                            "name": item.get("name") or mid,
                            "note": "Free on OpenRouter" if is_free else "OpenRouter NVIDIA model",
                        }
                    )
                live_loaded = True
    except Exception:
        live_loaded = False

    return {"models": models, "live_loaded": live_loaded}


async def _run_job(
    job_id: str,
    input_path: Path,
    clip_count: int,
    min_dur: float,
    max_dur: float,
    aspect_mode: str,
    caption_style: str,
    whisper_size: str,
    translate_to_english: bool,
    selection_mode: str,
    api_key: str,
    model_id: str,
) -> None:
    job = JOBS[job_id]
    job_out_dir = OUTPUTS_DIR / job_id
    job_out_dir.mkdir(parents=True, exist_ok=True)

    def set_progress(pct: int, stage: str, msg: str) -> None:
        job["percent"] = pct
        job["stage"] = stage
        job["message"] = msg

    try:
        set_progress(5, "probe", "Inspecting uploaded video metadata...")
        meta = await asyncio.to_thread(probe_video, input_path)
        video_duration = meta["duration"]
        job["video_info"] = meta

        if video_duration < 2.0:
            raise RuntimeError("Uploaded video is too short (< 2 seconds).")

        # Transcription
        def tx_cb(pct: int, msg: str) -> None:
            set_progress(pct, "transcribe", msg)

        tx = await asyncio.to_thread(
            transcribe_to_english,
            input_path,
            job_out_dir,
            whisper_size,
            translate_to_english,
            tx_cb,
        )
        segments = tx["segments"]
        energy_profile = tx["energy_profile"]
        job["detected_language"] = tx["language"]
        job["transcript_preview"] = [
            {"start": s["start"], "end": s["end"], "text": s["text"]}
            for s in segments[:40]
        ]

        # Viral moment selection
        set_progress(54, "analyze", f"Finding top {clip_count} viral moments ({int(min_dur)}s–{int(max_dur)}s)...")
        use_openrouter = (selection_mode == "openrouter") or (
            selection_mode == "auto" and bool(api_key.strip())
        )

        warning: str | None = None
        if use_openrouter and api_key.strip():
            set_progress(56, "analyze", f"Asking {model_id} on OpenRouter to rank viral hooks...")
            selected, warning = await select_viral_clips_openrouter(
                api_key=api_key,
                model_id=model_id,
                segments=segments,
                video_duration=video_duration,
                clip_count=clip_count,
                min_dur=min_dur,
                max_dur=max_dur,
                energy_profile=energy_profile,
            )
        else:
            if selection_mode == "openrouter" and not api_key.strip():
                warning = "No OpenRouter API key provided; used local smart viral scorer instead."
            selected = await asyncio.to_thread(
                select_viral_clips_local,
                segments,
                video_duration,
                clip_count,
                min_dur,
                max_dur,
                energy_profile,
            )

        if not selected:
            raise RuntimeError("Could not extract any valid clip windows from this video.")

        if warning:
            job["warning"] = warning

        # Render each 9:16 clip with English captions
        total_clips = len(selected)
        rendered_clips: list[dict[str, Any]] = []

        for idx, clip in enumerate(selected, start=1):
            base_pct = 62 + int(((idx - 1) / total_clips) * 35)
            set_progress(
                base_pct,
                "render",
                f"Rendering 9:16 Short {idx}/{total_clips} with English captions...",
            )

            mp4_name = f"short_{idx:02d}.mp4"
            thumb_name = f"short_{idx:02d}.jpg"
            ass_name = f"short_{idx:02d}.ass"
            srt_name = f"short_{idx:02d}.srt"

            mp4_path = job_out_dir / mp4_name
            thumb_path = job_out_dir / thumb_name
            ass_path = job_out_dir / ass_name
            srt_path = job_out_dir / srt_name

            has_captions = await asyncio.to_thread(
                build_caption_files,
                segments,
                clip["start"],
                clip["end"],
                ass_path,
                srt_path,
                caption_style,
            )

            await asyncio.to_thread(
                render_short_clip,
                input_path,
                mp4_path,
                thumb_path,
                clip["start"],
                clip["end"],
                aspect_mode,
                ass_path if has_captions else None,
                meta["has_audio"],
            )

            rendered_clips.append(
                {
                    "index": idx,
                    "title": clip["title"],
                    "hook": clip["hook"],
                    "viral_score": clip["viral_score"],
                    "reason": clip["reason"],
                    "source": clip["source"],
                    "start": clip["start"],
                    "end": clip["end"],
                    "duration": round(clip["end"] - clip["start"], 2),
                    "video_url": f"/media/{job_id}/{mp4_name}",
                    "thumb_url": f"/media/{job_id}/{thumb_name}" if thumb_path.exists() else "",
                    "srt_url": f"/media/{job_id}/{srt_name}",
                    "has_captions": has_captions,
                }
            )
            job["clips"] = list(rendered_clips)

        # Remove temp wav to keep disk tidy
        wav_file = job_out_dir / "audio_16k.wav"
        if wav_file.exists():
            wav_file.unlink(missing_ok=True)

        job["status"] = "done"
        set_progress(100, "done", f"Ready! Generated {len(rendered_clips)} viral 9:16 shorts.")
        _persist_job(job)

    except Exception as exc:
        job["status"] = "error"
        job["error"] = str(exc)
        job["stage"] = "error"
        job["message"] = f"Processing failed: {exc}"
        _persist_job(job)


@app.post("/api/jobs")
async def create_job(
    file: UploadFile = File(...),
    clip_count: int = Form(3),
    min_duration: float = Form(10.0),
    max_duration: float = Form(30.0),
    aspect_mode: str = Form("crop"),
    caption_style: str = Form("viral_pop"),
    whisper_size: str = Form("base"),
    translate_to_english: bool = Form(False),
    selection_mode: str = Form("auto"),
    openrouter_api_key: str = Form(""),
    model_id: str = Form(""),
) -> dict[str, Any]:
    clip_count = max(1, min(15, int(clip_count)))
    min_duration = max(10.0, min(30.0, float(min_duration)))
    max_duration = max(min_duration, min(30.0, float(max_duration)))
    aspect_mode = aspect_mode if aspect_mode in {"crop", "blur_pad"} else "crop"
    caption_style = caption_style if caption_style in {"viral_pop", "clean_box", "none"} else "viral_pop"

    saved_cfg = load_saved_config()
    effective_key = openrouter_api_key.strip() or saved_cfg["api_key"]
    effective_model = model_id.strip() or saved_cfg["model_id"]

    job_id = uuid.uuid4().hex[:12]
    safe_name = _safe_filename(file.filename or "upload.mp4")
    input_path = UPLOADS_DIR / f"{job_id}_{safe_name}"

    # Stream upload to disk in 1MB chunks
    total_bytes = 0
    with input_path.open("wb") as f:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            f.write(chunk)
            total_bytes += len(chunk)

    if total_bytes < 1024:
        input_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="Uploaded video file appears to be empty.")

    JOBS[job_id] = {
        "job_id": job_id,
        "filename": file.filename or safe_name,
        "status": "processing",
        "percent": 2,
        "stage": "upload",
        "message": "Video uploaded. Queuing processing pipeline...",
        "requested_clips": clip_count,
        "min_duration": min_duration,
        "max_duration": max_duration,
        "aspect_mode": aspect_mode,
        "caption_style": caption_style,
        "clips": [],
        "warning": None,
        "error": None,
    }

    def _worker() -> None:
        asyncio.run(
            _run_job(
                job_id=job_id,
                input_path=input_path,
                clip_count=clip_count,
                min_dur=min_duration,
                max_dur=max_duration,
                aspect_mode=aspect_mode,
                caption_style=caption_style,
                whisper_size=whisper_size,
                translate_to_english=translate_to_english,
                selection_mode=selection_mode,
                api_key=effective_key,
                model_id=effective_model,
            )
        )

    threading.Thread(target=_worker, daemon=True).start()

    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str) -> dict[str, Any]:
    if job_id in JOBS:
        return JOBS[job_id]
    persisted = OUTPUTS_DIR / job_id / "job.json"
    if persisted.exists():
        return json.loads(persisted.read_text(encoding="utf-8"))
    raise HTTPException(status_code=404, detail="Job not found.")


@app.get("/api/jobs/{job_id}/download-all")
async def download_all_clips(job_id: str) -> FileResponse:
    job_dir = OUTPUTS_DIR / job_id
    if not job_dir.exists():
        raise HTTPException(status_code=404, detail="Job outputs not found.")

    zip_path = job_dir / f"cliper_shorts_{job_id}.zip"
    mp4s = sorted(job_dir.glob("short_*.mp4"))
    srts = sorted(job_dir.glob("short_*.srt"))
    if not mp4s:
        raise HTTPException(status_code=400, detail="No rendered clips available yet.")

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in [*mp4s, *srts]:
            zf.write(p, arcname=p.name)

    return FileResponse(
        path=zip_path,
        media_type="application/zip",
        filename=f"cliper_shorts_{job_id}.zip",
    )

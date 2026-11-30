
import os
import uuid
import shutil
import threading
import subprocess

from pathlib import Path
from datetime import datetime, timezone

from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from pipeline import process_video


ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)

MAX_DURATION = 420
MAX_SIZE = 500 * 1024 * 1024

app = FastAPI(
    title="AI Dubbing Studio",
    version="1.0.0"
)

# Configure this for your deployed frontend domain.
# Keep the backend private or add authentication before public deployment.
ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.getenv("ALLOWED_ORIGINS", "").split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS or ["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"]
)

jobs = {}
jobs_lock = threading.Lock()


def update_job(job_id, progress, message):
    with jobs_lock:
        if job_id in jobs:
            jobs[job_id]["progress"] = progress
            jobs[job_id]["message"] = message


def get_video_duration(path):
    result = subprocess.run(
        [
            "ffprobe",
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(path)
        ],
        capture_output=True,
        text=True
    )

    if result.returncode != 0:
        raise RuntimeError("Unable to read video duration.")

    return float(result.stdout.strip())


def run_job(
    job_id,
    video_path,
    output_path,
    subtitle_path,
    source_language,
    target_language
):
    try:
        with jobs_lock:
            jobs[job_id]["state"] = "processing"
            jobs[job_id]["status"] = "Processing"

        result = process_video(
            video_path=video_path,
            output_path=output_path,
            subtitle_path=subtitle_path,
            source_language=source_language,
            target_language=target_language,
            progress_callback=lambda p, m: update_job(
                job_id, p, m
            )
        )

        with jobs_lock:
            jobs[job_id].update({
                "state": "completed",
                "status": "Completed",
                "progress": 100,
                "message": "Your dubbed video is ready.",
                "video_url": f"/api/download/{job_id}/video",
                "subtitle_url": f"/api/download/{job_id}/subtitle",
                "detected_language": result["detected_language"],
                "segments": result["segments"]
            })

    except Exception as error:
        with jobs_lock:
            jobs[job_id].update({
                "state": "failed",
                "status": "Failed",
                "progress": 0,
                "message": str(error)[:1000]
            })

        for path in (output_path, subtitle_path):
            try:
                Path(path).unlink(missing_ok=True)
            except OSError:
                pass

    finally:
        try:
            Path(video_path).unlink(missing_ok=True)
        except OSError:
            pass


@app.get("/api/health")
def health():
    return {
        "status": "online",
        "service": "AI Dubbing Studio",
        "time": datetime.now(timezone.utc).isoformat()
    }


@app.post("/api/jobs")
async def create_job(
    video: UploadFile = File(...),
    source_language: str = Form("auto"),
    target_language: str = Form("hinglish"),
    translation_style: str = Form("natural"),
    voice_strategy: str = Form("distinct")
):
    allowed_languages = {
        "auto", "en", "hi", "ko", "ja", "zh", "es"
    }

    allowed_targets = {
        "hinglish", "hi", "en"
    }

    if source_language not in allowed_languages:
        raise HTTPException(
            status_code=400,
            detail="Unsupported source language."
        )

    if target_language not in allowed_targets:
        raise HTTPException(
            status_code=400,
            detail="Unsupported target language."
        )

    if translation_style != "natural":
        raise HTTPException(
            status_code=400,
            detail="Unsupported translation style."
        )

    if voice_strategy != "distinct":
        raise HTTPException(
            status_code=400,
            detail="Unsupported voice strategy."
        )

    filename = Path(video.filename or "").name

    if not filename:
        raise HTTPException(
            status_code=400,
            detail="Please select a video."
        )

    extension = Path(filename).suffix.lower()

    if extension not in {
        ".mp4", ".mov", ".webm", ".mkv", ".avi"
    }:
        raise HTTPException(
            status_code=400,
            detail="Unsupported video format."
        )

    job_id = uuid.uuid4().hex[:12]

    video_path = DATA / f"{job_id}{extension}"
    output_path = DATA / f"{job_id}_dubbed.mp4"
    subtitle_path = DATA / f"{job_id}_subtitles.srt"

    total_size = 0

    try:
        with open(video_path, "wb") as output:
            while True:
                chunk = await video.read(1024 * 1024)

                if not chunk:
                    break

                total_size += len(chunk)

                if total_size > MAX_SIZE:
                    raise HTTPException(
                        status_code=413,
                        detail="Video exceeds the 500 MB upload limit."
                    )

                output.write(chunk)

    except Exception:
        video_path.unlink(missing_ok=True)
        raise

    finally:
        await video.close()

    try:
        duration = get_video_duration(video_path)

        if duration <= 0 or duration > MAX_DURATION:
            raise HTTPException(
                status_code=400,
                detail="Video must be between 1 second and 7 minutes."
            )

    except HTTPException:
        video_path.unlink(missing_ok=True)
        raise

    except Exception as error:
        video_path.unlink(missing_ok=True)

        raise HTTPException(
            status_code=400,
            detail=f"Invalid video: {str(error)}"
        )

    with jobs_lock:
        jobs[job_id] = {
            "job_id": job_id,
            "state": "queued",
            "status": "Queued",
            "progress": 0,
            "message": "Your video is waiting for processing.",
            "created_at": datetime.now(timezone.utc).isoformat()
        }

    worker = threading.Thread(
        target=run_job,
        args=(
            job_id,
            video_path,
            output_path,
            subtitle_path,
            source_language,
            target_language
        ),
        daemon=True
    )

    worker.start()

    return {
        "job_id": job_id,
        "state": "queued",
        "message": "Dubbing job created successfully."
    }


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)

        if not job:
            raise HTTPException(
                status_code=404,
                detail="Job not found."
            )

        return dict(job)


@app.get("/api/download/{job_id}/{file_type}")
def download_file(job_id: str, file_type: str):
    if file_type == "video":
        path = DATA / f"{job_id}_dubbed.mp4"
        filename = "dubbed_video.mp4"

    elif file_type == "subtitle":
        path = DATA / f"{job_id}_subtitles.srt"
        filename = "dubbed_subtitles.srt"

    else:
        raise HTTPException(
            status_code=400,
            detail="Invalid download type."
        )

    with jobs_lock:
        job = jobs.get(job_id)

        if not job or job["state"] != "completed":
            raise HTTPException(
                status_code=404,
                detail="File is not ready."
            )

    if not path.exists():
        raise HTTPException(
            status_code=404,
            detail="Download file not found."
        )

    media_type = (
        "video/mp4"
        if file_type == "video"
        else "application/x-subrip"
    )

    return FileResponse(
        path=str(path),
        filename=filename,
        media_type=media_type
    )


# Serve the frontend when it is hosted alongside this backend.
for filename in ("index.html", "style.css", "app.js"):
    path = ROOT / filename

    if path.exists():
        app.mount(
            f"/static-{filename}",
            StaticFiles(directory=str(ROOT)),
            name=f"static-{filename}"
        )


@app.get("/")
def home():
    path = ROOT / "index.html"

    if not path.exists():
        return {
            "service": "AI Dubbing Studio",
            "message": "Backend online. Frontend not installed."
        }

    return FileResponse(path)


import os
import uuid
import subprocess
from pathlib import Path
from threading import Lock

from fastapi import FastAPI, UploadFile, File, Form, BackgroundTasks, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from pipeline import process_video

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
DATA.mkdir(parents=True, exist_ok=True)

MAX_SIZE = 500 * 1024 * 1024
MAX_DURATION = 420

JOBS = {}
JOBS_LOCK = Lock()

app = FastAPI(title="AI Dubbing Studio")

origins = [
    item.strip()
    for item in os.getenv("ALLOWED_ORIGINS", "*").split(",")
    if item.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


def update_job(job_id, **values):
    with JOBS_LOCK:
        if job_id in JOBS:
            JOBS[job_id].update(values)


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
        text=True,
        check=True
    )

    return float(result.stdout.strip())


def run_job(
    job_id,
    input_path,
    output_path,
    subtitle_path,
    source_language,
    target_language,
    gemini_api_key
):
    try:
        update_job(
            job_id,
            status="processing",
            progress=5,
            message="Starting transcription..."
        )

        def progress_callback(progress, message):
            update_job(
                job_id,
                progress=progress,
                message=message
            )

        process_video(
            video_path=str(input_path),
            output_path=str(output_path),
            subtitle_path=str(subtitle_path),
            source_language=source_language,
            target_language=target_language,
            gemini_api_key=gemini_api_key,
            progress_callback=progress_callback
        )

        if not output_path.exists() or not subtitle_path.exists():
            raise RuntimeError("The output files were not created.")

        update_job(
            job_id,
            status="completed",
            progress=100,
            message="Your dubbed video is ready.",
            video_url=f"/api/download/{job_id}/video",
            subtitle_url=f"/api/download/{job_id}/subtitle"
        )

    except Exception as error:
        update_job(
            job_id,
            status="failed",
            progress=0,
            message=str(error)[:500]
        )

    finally:
        try:
            input_path.unlink(missing_ok=True)
        except Exception:
            pass


@app.get("/")
async def home():
    return FileResponse(ROOT / "index.html")


@app.get("/style.css")
async def style():
    return FileResponse(ROOT / "style.css", media_type="text/css")


@app.get("/app.js")
async def javascript():
    return FileResponse(ROOT / "app.js", media_type="application/javascript")


@app.post("/api/jobs")
async def create_job(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    source_language: str = Form("auto"),
    target_language: str = Form("hinglish"),
    translation_style: str = Form("natural"),
    voice_strategy: str = Form("distinct"),
    gemini_api_key: str = Form(...)
):
    api_key = gemini_api_key.strip()

    if not api_key:
        raise HTTPException(
            status_code=400,
            detail="Gemini API key is required."
        )

    if len(api_key) > 500:
        raise HTTPException(
            status_code=400,
            detail="Invalid API key."
        )

    if target_language not in ("hinglish", "hi", "en"):
        raise HTTPException(
            status_code=400,
            detail="Unsupported target language."
        )

    if source_language not in ("auto", "en", "hi", "ko", "ja", "zh", "es"):
        raise HTTPException(
            status_code=400,
            detail="Unsupported source language."
        )

    job_id = uuid.uuid4().hex

    input_path = DATA / f"{job_id}_input"
    output_path = DATA / f"{job_id}_dubbed.mp4"
    subtitle_path = DATA / f"{job_id}_subtitles.srt"

    size = 0

    try:
        with input_path.open("wb") as destination:
            while True:
                chunk = await file.read(1024 * 1024)

                if not chunk:
                    break

                size += len(chunk)

                if size > MAX_SIZE:
                    raise HTTPException(
                        status_code=413,
                        detail="Video exceeds the 500 MB limit."
                    )

                destination.write(chunk)

        if size == 0:
            raise HTTPException(
                status_code=400,
                detail="The uploaded video is empty."
            )

        try:
            duration = get_video_duration(input_path)
        except Exception:
            raise HTTPException(
                status_code=400,
                detail="Unable to read this video. Check that it is valid."
            )

        if duration <= 0 or duration > MAX_DURATION:
            raise HTTPException(
                status_code=400,
                detail="Video must be 7 minutes or shorter."
            )

        with JOBS_LOCK:
            JOBS[job_id] = {
                "status": "queued",
                "progress": 0,
                "message": "Your video has been uploaded."
            }

        background_tasks.add_task(
            run_job,
            job_id,
            input_path,
            output_path,
            subtitle_path,
            source_language,
            target_language,
            api_key
        )

        return {
            "job_id": job_id,
            "status": "queued",
            "message": "Video uploaded successfully."
        }

    except Exception:
        input_path.unlink(missing_ok=True)
        raise

    finally:
        await file.close()


@app.get("/api/jobs/{job_id}")
async def job_status(job_id: str):
    with JOBS_LOCK:
        job = JOBS.get(job_id)

        if not job:
            raise HTTPException(
                status_code=404,
                detail="Job not found."
            )

        return {
            "job_id": job_id,
            **job
        }


@app.get("/api/download/{job_id}/{file_type}")
async def download_file(job_id: str, file_type: str):
    with JOBS_LOCK:
        job = JOBS.get(job_id)

    if not job or job.get("status") != "completed":
        raise HTTPException(
            status_code=404,
            detail="Completed file not found."
        )

    if file_type == "video":
        path = DATA / f"{job_id}_dubbed.mp4"
        filename = "dubbed_video.mp4"
        media_type = "video/mp4"

    elif file_type == "subtitle":
        path = DATA / f"{job_id}_subtitles.srt"
        filename = "subtitles.srt"
        media_type = "application/x-subrip"

    else:
        raise HTTPException(
            status_code=400,
            detail="Invalid download type."
        )

    if not path.exists():
        raise HTTPException(
            status_code=404,
            detail="File no longer exists."
        )

    return FileResponse(
        path,
        filename=filename,
        media_type=media_type
    )


app.mount(
    "/data",
    StaticFiles(directory=str(DATA)),
    name="data"
)

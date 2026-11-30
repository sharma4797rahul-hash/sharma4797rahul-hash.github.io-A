
import os
import re
import json
import uuid
import asyncio
import subprocess
from pathlib import Path

import edge_tts
from faster_whisper import WhisperModel
from google import genai


ROOT = Path(__file__).resolve().parent

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "base")

whisper = None
gemini = None

VOICE_POOL = [
    "en-IN-NeerjaNeural",
    "en-IN-PrabhatNeural",
    "en-US-AriaNeural",
    "en-US-GuyNeural"
]


def command(args):
    result = subprocess.run(
        args,
        capture_output=True,
        text=True
    )

    if result.returncode != 0:
        raise RuntimeError(result.stderr[-2500:])

    return result.stdout


def get_whisper():
    global whisper

    if whisper is None:
        whisper = WhisperModel(
            WHISPER_MODEL,
            device="cpu",
            compute_type="int8"
        )

    return whisper


def get_gemini():
    global gemini

    if not GEMINI_API_KEY:
        raise RuntimeError("Gemini API key is missing.")

    if gemini is None:
        gemini = genai.Client(api_key=GEMINI_API_KEY)

    return gemini


def extract_audio(video, audio):
    command([
        "ffmpeg", "-y",
        "-i", str(video),
        "-vn",
        "-ac", "1",
        "-ar", "16000",
        str(audio)
    ])


def transcribe(audio, language):
    model = get_whisper()

    options = {
        "beam_size": 3,
        "vad_filter": True
    }

    if language != "auto":
        options["language"] = language

    segments, info = model.transcribe(
        str(audio),
        **options
    )

    result = []

    for segment in segments:
        text = segment.text.strip()

        if text:
            result.append({
                "start": float(segment.start),
                "end": float(segment.end),
                "text": text
            })

    return result, info.language


def translate(segments, target):
    client = get_gemini()

    languages = {
        "hinglish": "Natural everyday Indian Hinglish. Mix Hindi and English naturally.",
        "hi": "Natural conversational Hindi in Devanagari.",
        "en": "Natural conversational English."
    }

    target_name = languages.get(target, languages["hinglish"])
    translated = []

    for start in range(0, len(segments), 15):
        batch = segments[start:start + 15]

        prompt = f"""
Translate these dialogue lines into {target_name}.

Rules:
1. Preserve the meaning.
2. Make the dialogue natural when spoken.
3. Do not add explanations.
4. Do not invent dialogue.
5. Keep character names.
6. Keep each line reasonably concise.
7. Return only a JSON array of objects with a "text" field.

Dialogue:
{json.dumps([x["text"] for x in batch], ensure_ascii=False)}
"""

        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt
        )

        raw = response.text.strip()
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)

        try:
            items = json.loads(raw)
        except Exception as exc:
            raise RuntimeError("Gemini returned invalid JSON.") from exc

        if not isinstance(items, list) or len(items) != len(batch):
            raise RuntimeError("Incorrect translation response.")

        for original, item in zip(batch, items):
            text = str(item.get("text", "")).strip()

            if not text:
                raise RuntimeError("An empty translation was returned.")

            translated.append({
                "start": original["start"],
                "end": original["end"],
                "text": text
            })

    return translated


async def generate_voice(text, voice, output):
    speaker = edge_tts.Communicate(
        text=text,
        voice=voice,
        rate="+0%"
    )

    await speaker.save(str(output))


def generate_all_voices(segments, job_id):
    generated = []

    async def worker():
        for index, segment in enumerate(segments):
            voice = VOICE_POOL[index % len(VOICE_POOL)]

            output = ROOT / f"{job_id}_voice_{index}.mp3"

            await generate_voice(
                segment["text"],
                voice,
                output
            )

            generated.append({
                **segment,
                "voice_file": output,
                "voice": voice
            })

    asyncio.run(worker())

    return generated


def write_srt(segments, output):
    def timestamp(seconds):
        milliseconds = int(seconds * 1000)

        hours = milliseconds // 3600000
        minutes = (milliseconds % 3600000) // 60000
        seconds_part = (milliseconds % 60000) // 1000
        ms = milliseconds % 1000

        return (
            f"{hours:02}:{minutes:02}:"
            f"{seconds_part:02},{ms:03}"
        )

    with open(output, "w", encoding="utf-8") as file:
        for index, segment in enumerate(segments, 1):
            file.write(f"{index}\n")
            file.write(
                f"{timestamp(segment['start'])} --> "
                f"{timestamp(segment['end'])}\n"
            )
            file.write(segment["text"] + "\n\n")


def render_video(video, segments, output, duration):
    if not segments:
        raise RuntimeError("No speech was detected.")

    inputs = ["-i", str(video)]

    for segment in segments:
        inputs += ["-i", str(segment["voice_file"])]

    filters = [
        "[0:a]volume=0.20[original]"
    ]

    mix_inputs = ["[original]"]

    for index, segment in enumerate(segments):
        delay = max(0, int(segment["start"] * 1000))

        filters.append(
            f"[{index + 1}:a]"
            f"adelay={delay}|{delay},"
            f"volume=1.0,"
            f"apad,"
            f"atrim=duration={duration}"
            f"[voice{index}]"
        )

        mix_inputs.append(f"[voice{index}]")

    filters.append(
        "".join(mix_inputs)
        + f"amix=inputs={len(mix_inputs)}:"
        + "duration=first:normalize=0,"
        + "alimiter=limit=0.95[outaudio]"
    )

    command([
        "ffmpeg", "-y",
        *inputs,
        "-filter_complex", ";".join(filters),
        "-map", "0:v:0",
        "-map", "[outaudio]",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "24",
        "-c:a", "aac",
        "-b:a", "160k",
        "-t", str(duration),
        "-movflags", "+faststart",
        str(output)
    ])


def get_duration(video):
    result = command([
        "ffprobe",
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(video)
    ])

    return float(result.strip())


def cleanup(job_id):
    for file in ROOT.glob(f"{job_id}_*"):
        try:
            file.unlink()
        except OSError:
            pass


def process_video(
    video_path,
    output_path,
    subtitle_path,
    source_language="auto",
    target_language="hinglish",
    progress_callback=None
):
    job_id = uuid.uuid4().hex[:12]

    def progress(percent, message):
        if progress_callback:
            progress_callback(percent, message)

    audio_path = ROOT / f"{job_id}_source.wav"

    try:
        progress(5, "Extracting original audio")

        duration = get_duration(video_path)

        if duration > 420:
            raise RuntimeError("Video exceeds the 7-minute limit.")

        extract_audio(video_path, audio_path)

        progress(20, "Transcribing dialogue with Whisper")

        original, detected_language = transcribe(
            audio_path,
            source_language
        )

        if not original:
            raise RuntimeError("No dialogue was detected.")

        progress(40, "Translating dialogue with Gemini")

        translated = translate(
            original,
            target_language
        )

        progress(60, "Generating distinct AI voices")

        voices = generate_all_voices(
            translated,
            job_id
        )

        progress(80, "Creating subtitles")

        write_srt(
            translated,
            subtitle_path
        )

        progress(88, "Rendering final video")

        render_video(
            video_path,
            voices,
            output_path,
            duration
        )

        progress(100, "Dubbing completed")

        return {
            "detected_language": detected_language,
            "segments": len(translated),
            "duration": duration
        }

    finally:
        cleanup(job_id)

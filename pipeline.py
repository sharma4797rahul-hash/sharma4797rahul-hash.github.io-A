
import os
import re
import json
import asyncio
import tempfile
import subprocess
from pathlib import Path

import edge_tts
from faster_whisper import WhisperModel
from google import genai
from google.genai import types


GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
WHISPER_MODEL_NAME = os.getenv("WHISPER_MODEL", "base")

_whisper_model = None


def get_whisper_model():
    global _whisper_model

    if _whisper_model is None:
        _whisper_model = WhisperModel(
            WHISPER_MODEL_NAME,
            device="cpu",
            compute_type="int8"
        )

    return _whisper_model


def report(callback, percent, message):
    if callback:
        callback(percent, message)


def run_command(command):
    result = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True
    )

    if result.returncode != 0:
        raise RuntimeError(
            result.stderr[-2500:] or "A media processing command failed."
        )

    return result


def get_duration(path):
    result = run_command([
        "ffprobe",
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(path)
    ])

    return float(result.stdout.strip())


def has_audio(path):
    result = run_command([
        "ffprobe",
        "-v", "error",
        "-select_streams", "a",
        "-show_entries", "stream=index",
        "-of", "csv=p=0",
        str(path)
    ])

    return bool(result.stdout.strip())


def format_timestamp(seconds):
    seconds = max(0, seconds)

    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    whole_seconds = int(seconds % 60)
    milliseconds = int((seconds - int(seconds)) * 1000)

    return (
        f"{hours:02}:"
        f"{minutes:02}:"
        f"{whole_seconds:02},"
        f"{milliseconds:03}"
    )


def write_srt(segments, translations, output_path):
    with open(output_path, "w", encoding="utf-8") as file:
        for index, (segment, translation) in enumerate(
            zip(segments, translations),
            start=1
        ):
            start = format_timestamp(segment["start"])
            end = format_timestamp(segment["end"])

            text = translation.strip()
            text = text.replace("-->", "->")

            file.write(
                f"{index}\n"
                f"{start} --> {end}\n"
                f"{text}\n\n"
            )


def translate_segments(client, segments, target_language):
    language_names = {
        "hinglish": "natural conversational Hinglish, mixing Hindi and English naturally",
        "hi": "natural conversational Hindi",
        "en": "natural conversational English"
    }

    target_description = language_names.get(
        target_language,
        "natural conversational Hinglish"
    )

    all_translations = []

    for start in range(0, len(segments), 20):
        batch = segments[start:start + 20]

        source_texts = [
            segment["text"].strip()
            for segment in batch
        ]

        prompt = f"""
You are a professional video dubbing translator.

Translate the following dialogue into {target_description}.

Rules:
- Preserve the original meaning and intent.
- Make the dialogue sound natural when spoken aloud.
- Keep each translation reasonably close to the original length.
- Do not add explanations, notes, speaker labels or extra dialogue.
- Keep names and important terminology accurate.
- Return a JSON array of strings.
- The array must contain exactly {len(source_texts)} translated strings.
- Preserve the original order.

Original dialogue:
{json.dumps(source_texts, ensure_ascii=False)}
"""

        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.2
            )
        )

        if not response.text:
            raise RuntimeError("Gemini returned an empty translation.")

        try:
            translated = json.loads(response.text)
        except json.JSONDecodeError:
            cleaned = re.sub(
                r"^```(?:json)?|```$",
                "",
                response.text.strip(),
                flags=re.MULTILINE
            )
            translated = json.loads(cleaned)

        if not isinstance(translated, list):
            raise RuntimeError("Gemini returned an invalid translation.")

        if len(translated) != len(batch):
            raise RuntimeError(
                "Gemini returned an unexpected number of translations."
            )

        for item in translated:
            if not isinstance(item, str) or not item.strip():
                raise RuntimeError("A translated dialogue segment is empty.")

        all_translations.extend(
            item.strip() for item in translated
        )

    return all_translations


def choose_voice(index, target_language):
    if target_language == "hi":
        voices = [
            "hi-IN-SwaraNeural",
            "hi-IN-MadhurNeural"
        ]

    elif target_language == "en":
        voices = [
            "en-IN-NeerjaNeural",
            "en-IN-PrabhatNeural"
        ]

    else:
        voices = [
            "en-IN-NeerjaNeural",
            "en-IN-PrabhatNeural"
        ]

    return voices[index % len(voices)]


async def generate_voice_files(translations, target_language, folder):
    semaphore = asyncio.Semaphore(4)
    paths = [None] * len(translations)

    async def generate_one(index, text):
        async with semaphore:
            voice = choose_voice(index, target_language)
            output = folder / f"voice_{index:04}.mp3"

            communicate = edge_tts.Communicate(
                text=text,
                voice=voice
            )

            await communicate.save(str(output))
            paths[index] = output

    await asyncio.gather(
        *[
            generate_one(index, text)
            for index, text in enumerate(translations)
        ]
    )

    return paths


def create_final_video(
    video_path,
    output_path,
    voice_paths,
    segments,
    duration,
    original_has_audio
):
    command = [
        "ffmpeg",
        "-y",
        "-i", str(video_path)
    ]

    if not original_has_audio:
        command.extend([
            "-f", "lavfi",
            "-t", str(duration),
            "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"
        ])

    for voice_path in voice_paths:
        command.extend([
            "-i", str(voice_path)
        ])

    if original_has_audio:
        original_audio_input = "[0:a]"
        voice_start_index = 1
    else:
        original_audio_input = "[1:a]"
        voice_start_index = 2

    filters = [
        f"{original_audio_input}volume=0.20[original]"
    ]

    voice_labels = ["[original]"]

    for index, segment in enumerate(segments):
        input_index = voice_start_index + index
        delay = max(0, int(segment["start"] * 1000))

        label = f"voice{index}"

        filters.append(
            f"[{input_index}:a]"
            f"aresample=44100,"
            f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"adelay={delay}|{delay}"
            f"[{label}]"
        )

        voice_labels.append(f"[{label}]")

    filters.append(
        "".join(voice_labels)
        + f"amix=inputs={len(voice_labels)}:"
        + "duration=longest:"
        + "dropout_transition=0:"
        + "normalize=0[aout]"
    )

    command.extend([
        "-filter_complex", ";".join(filters),
        "-map", "0:v:0",
        "-map", "[aout]",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "23",
        "-c:a", "aac",
        "-b:a", "160k",
        "-t", str(duration),
        "-movflags", "+faststart",
        str(output_path)
    ])

    run_command(command)


def process_video(
    video_path,
    output_path,
    subtitle_path,
    source_language="auto",
    target_language="hinglish",
    gemini_api_key=None,
    progress_callback=None
):
    if not gemini_api_key or not gemini_api_key.strip():
        raise RuntimeError("A Gemini API key is required.")

    video_path = Path(video_path)
    output_path = Path(output_path)
    subtitle_path = Path(subtitle_path)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    subtitle_path.parent.mkdir(parents=True, exist_ok=True)

    client = genai.Client(api_key=gemini_api_key.strip())

    duration = get_duration(video_path)
    original_has_audio = has_audio(video_path)

    if duration > 420:
        raise RuntimeError("Videos longer than 7 minutes are not supported.")

    with tempfile.TemporaryDirectory(
        prefix="dubbing_",
        dir=str(output_path.parent)
    ) as temporary_folder:

        work_folder = Path(temporary_folder)

        report(
            progress_callback,
            8,
            "Loading the speech recognition model..."
        )

        model = get_whisper_model()

        report(
            progress_callback,
            15,
            "Transcribing the original dialogue..."
        )

        language = None if source_language == "auto" else source_language

        detected_segments, information = model.transcribe(
            str(video_path),
            language=language,
            beam_size=5,
            vad_filter=True
        )

        segments = []

        for item in detected_segments:
            text = item.text.strip()

            if not text:
                continue

            segments.append({
                "start": max(0, float(item.start)),
                "end": min(duration, float(item.end)),
                "text": text
            })

        if not segments:
            raise RuntimeError(
                "No recognizable dialogue was found in this video."
            )

        report(
            progress_callback,
            35,
            "Translating dialogue with Gemini..."
        )

        translations = translate_segments(
            client,
            segments,
            target_language
        )

        report(
            progress_callback,
            55,
            "Generating synthetic voices..."
        )

        voice_paths = asyncio.run(
            generate_voice_files(
                translations,
                target_language,
                work_folder
            )
        )

        if not voice_paths or any(
            not path or not path.exists()
            for path in voice_paths
        ):
            raise RuntimeError("Voice generation did not complete.")

        report(
            progress_callback,
            78,
            "Creating subtitles..."
        )

        write_srt(
            segments,
            translations,
            subtitle_path
        )

        report(
            progress_callback,
            85,
            "Combining voices and original audio..."
        )

        create_final_video(
            video_path,
            output_path,
            voice_paths,
            segments,
            duration,
            original_has_audio
        )

        report(
            progress_callback,
            98,
            "Finalizing your dubbed video..."
        )

    return {
        "video": str(output_path),
        "subtitle": str(subtitle_path),
        "segments": len(segments),
        "detected_language": information.language
    }

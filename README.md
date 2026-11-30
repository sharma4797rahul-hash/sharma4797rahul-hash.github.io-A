
# AI Dubbing Studio

A personal cloud-based AI video dubbing application.

## Features

- Video upload (maximum 7 minutes)
- Whisper speech transcription
- Gemini AI translation
- Natural Hinglish translation
- Distinct synthetic AI voices
- SRT subtitle generation
- MP4 video export
- Cloud processing architecture

## Project Structure

All files are stored in the root directory.

- index.html
- style.css
- app.js
- server.py
- pipeline.py
- requirements.txt
- Dockerfile
- docker-compose.yml
- .env.example
- .gitignore
- README.md

## Requirements

- Docker
- FFmpeg
- Google AI Studio API key

## Configuration

Create a `.env` file based on `.env.example`.

Add your Gemini API key:

GEMINI_API_KEY=your_api_key

Never publish your real API key.

## Start

Run:

docker compose up --build

Open:

http://localhost:8000

## Important

This is an experimental personal-use prototype.

- Processing requires remote CPU and memory.
- Free cloud providers may have usage limits.
- Speaker assignment is approximate.
- Original dialogue is not separated from background music.
- Voice generation requires an internet connection.
- Job status is currently stored in memory.
- Public deployment requires authentication and persistent storage.

No lip-sync is included.

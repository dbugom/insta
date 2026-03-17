# Telegram Video Downloader Bot

## Overview
A Telegram bot that downloads videos/audio from 15+ platforms and sends them directly in chat. Uses a Local Telegram Bot API Server for uploads up to 2GB.

## Tech Stack
- **Python 3.13** with `python-telegram-bot` v21.6 (async)
- **yt-dlp** for downloading from all platforms
- **ffmpeg** for remuxing/re-encoding (H.264, AAC, faststart)
- **psutil** for server monitoring
- **Local Telegram Bot API Server** (C++ binary) for 2GB upload limit

## Project Structure
```
bot.py             — All bot logic: handlers, download, remux, admin status
requirements.txt   — Python dependencies
.env               — Bot token, admin ID, local API URL (gitignored)
.env.example       — Template for .env
.gitignore         — Ignores .env, venv/, __pycache__/, usage.txt, bot-api-data/
usage.txt          — Per-request usage log (gitignored)
```

## Key Architecture Decisions
- **Single-file bot** (`bot.py`) — everything in one file for simplicity
- **URLs stored in `pending_urls` dict** keyed by chat_id, not in callback_data (64-byte limit)
- **Stream copy remux first**, fallback to full re-encode — preserves original quality/size
- **128p special path**: downloads worst available stream via `wv+wa`, then ffmpeg scales to 128p with aggressive compression (CRF 40, 80kbps maxrate, mono 32kbps audio)
- **Local Bot API Server** at `http://localhost:8081/bot` — removes 50MB upload limit

## Supported Platforms
YouTube, Instagram, Twitter/X, TikTok, Facebook, Reddit, Vimeo, Dailymotion, SoundCloud, Twitch clips, Pinterest, LinkedIn, Snapchat

## Quality Options
- **Best** — highest available, stream copy remux
- **1080p / 720p / 480p / 360p** — height-capped download, stream copy remux
- **128p** — worst stream download + ffmpeg scale-down + heavy compression (~2-4MB for 20min video)

## Running
1. Install: `pip install -r requirements.txt`
2. Install ffmpeg: `sudo apt install -y ffmpeg`
3. Create `.env` with `TELEGRAM_BOT_TOKEN`, `ADMIN_ID`, `LOCAL_API_URL`
4. Start local API server (see below)
5. Run: `python bot.py`

## Local Telegram Bot API Server
Built from source at `/home/kitchen/telegram-bot-api/build/`. Run with:
```
/home/kitchen/telegram-bot-api/build/telegram-bot-api --api-id=API_ID --api-hash=API_HASH --local 2>&1 &
```
Data stored in `bot-api-data/` (gitignored).

## Admin Commands
- `/status` — server resources, active downloads, usage stats (ADMIN_ID only)

## Important Notes
- Telegram mobile requires H.264 video + width/height/duration metadata for inline playback
- `-movflags +faststart` is required for streaming compatibility
- yt-dlp `preferedformat` is intentionally spelled that way (not `prefformat`)
- The `tiktok-no-watermark` feature lives on a separate branch

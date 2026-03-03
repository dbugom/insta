import os
import re
import subprocess
import tempfile
import logging

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    filters,
    ContextTypes,
)
import yt_dlp

load_dotenv()

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

TELEGRAM_MAX_SIZE = 50 * 1024 * 1024  # 50 MB

URL_PATTERNS = [
    re.compile(r"https?://(?:www\.)?youtube\.com/watch\?v=[\w-]+"),
    re.compile(r"https?://youtu\.be/[\w-]+"),
    re.compile(r"https?://(?:www\.)?youtube\.com/shorts/[\w-]+"),
    re.compile(r"https?://(?:www\.)?instagram\.com/reel/[\w-]+"),
    re.compile(r"https?://(?:www\.)?instagram\.com/p/[\w-]+"),
    re.compile(r"https?://(?:www\.)?twitter\.com/\w+/status/\d+"),
    re.compile(r"https?://(?:www\.)?x\.com/\w+/status/\d+"),
]

# Store pending URLs per chat (callback_data has a 64-byte limit)
pending_urls: dict[int, str] = {}


def extract_url(text: str) -> str | None:
    for pattern in URL_PATTERNS:
        match = pattern.search(text)
        if match:
            return match.group(0)
    return None


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Hey! Send me a link from YouTube, Instagram, or Twitter/X "
        "and I'll let you choose to download it as video or audio.\n\n"
        "Supported links:\n"
        "- YouTube (videos & shorts)\n"
        "- Instagram (reels & posts)\n"
        "- Twitter / X (videos)"
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Paste a link and pick Video (MP4) or Audio (MP3).\n\n"
        "Examples:\n"
        "  youtube.com/watch?v=...\n"
        "  youtu.be/...\n"
        "  instagram.com/reel/...\n"
        "  x.com/.../status/...\n\n"
        "Files must be under 50 MB (Telegram limit)."
    )


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = update.message.text or ""
    url = extract_url(text)

    if not url:
        return

    chat_id = update.effective_chat.id
    pending_urls[chat_id] = url

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("Video (MP4)", callback_data="mp4"),
            InlineKeyboardButton("Audio (MP3)", callback_data="mp3"),
        ]
    ])
    await update.message.reply_text("Choose format:", reply_markup=keyboard)


async def handle_choice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()

    chat_id = update.effective_chat.id
    fmt = query.data  # "mp4" or "mp3"
    url = pending_urls.pop(chat_id, None)

    if not url:
        await query.edit_message_text("Link expired. Please send the link again.")
        return

    status_msg = await query.edit_message_text("Downloading...")

    try:
        file_path, info = await download(url, fmt)
    except FileTooLargeError as e:
        await status_msg.edit_text(str(e))
        return
    except Exception as e:
        logger.error("Download failed for %s: %s", url, e)
        await status_msg.edit_text(f"Download failed: {e}")
        return

    try:
        await status_msg.edit_text("Uploading...")
        with open(file_path, "rb") as f:
            if fmt == "mp3":
                await query.message.reply_audio(
                    audio=f,
                    read_timeout=120,
                    write_timeout=120,
                )
            else:
                basename = os.path.basename(file_path)
                await query.message.reply_video(
                    video=f,
                    filename=basename,
                    width=info.get("width") or None,
                    height=info.get("height") or None,
                    duration=info.get("duration") and int(info["duration"]),
                    read_timeout=120,
                    write_timeout=120,
                    supports_streaming=True,
                )
        await status_msg.delete()
    except Exception as e:
        logger.error("Send failed: %s", e)
        await status_msg.edit_text(f"Failed to send: {e}")
    finally:
        if os.path.exists(file_path):
            os.remove(file_path)


class FileTooLargeError(Exception):
    pass


def remux_for_telegram(input_path: str, tmp_dir: str) -> str:
    """Re-encode video to H.264/AAC mp4 with faststart for Telegram mobile."""
    output_path = os.path.join(tmp_dir, "telegram_ready.mp4")
    cmd = [
        "ffmpeg", "-y", "-i", input_path,
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "23",
        "-c:a", "aac",
        "-b:a", "128k",
        "-movflags", "+faststart",
        "-pix_fmt", "yuv420p",
        output_path,
    ]
    logger.info("Re-encoding for Telegram mobile: %s", " ".join(cmd))
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        logger.warning("FFmpeg re-encode failed, using original: %s", result.stderr[-500:])
        return input_path
    os.remove(input_path)
    return output_path


async def download(url: str, fmt: str) -> tuple[str, dict]:
    tmp_dir = tempfile.mkdtemp()
    output_template = os.path.join(tmp_dir, "%(id)s.%(ext)s")

    if fmt == "mp3":
        ydl_opts = {
            "format": "bestaudio/best",
            "outtmpl": output_template,
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": 30,
            "postprocessors": [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }],
        }
    else:
        ydl_opts = {
            "format": (
                "bv[vcodec^=avc1][ext=mp4]+ba[acodec^=mp4a][ext=m4a]/"
                "bv[vcodec^=avc1]+ba[acodec^=mp4a]/"
                "bv*[ext=mp4]+ba[ext=m4a]/"
                "bv*+ba/b"
            ),
            "merge_output_format": "mp4",
            "outtmpl": output_template,
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": 30,
        }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            filename = ydl.prepare_filename(info)

            # extension may change after postprocessing
            if not os.path.exists(filename):
                base, _ = os.path.splitext(filename)
                expected_ext = ".mp3" if fmt == "mp3" else ".mp4"
                filename = base + expected_ext

            if not os.path.exists(filename):
                files = os.listdir(tmp_dir)
                if not files:
                    raise RuntimeError("No file was downloaded")
                filename = os.path.join(tmp_dir, files[0])

            logger.info("Downloaded file: %s (%d bytes)", filename, os.path.getsize(filename))

            # Re-encode to H.264+AAC with faststart for Telegram mobile
            if fmt != "mp3":
                filename = remux_for_telegram(filename, tmp_dir)

            size = os.path.getsize(filename)
            if size > TELEGRAM_MAX_SIZE:
                os.remove(filename)
                raise FileTooLargeError(
                    f"File is {size / 1024 / 1024:.1f} MB, exceeds 50 MB limit. Try a shorter one."
                )

            return filename, info

    except FileTooLargeError:
        raise
    except Exception as e:
        for f in os.listdir(tmp_dir):
            os.remove(os.path.join(tmp_dir, f))
        os.rmdir(tmp_dir)
        raise RuntimeError(f"Download error: {e}") from e


def main() -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN in .env")

    app = Application.builder().token(token).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CallbackQueryHandler(handle_choice))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    logger.info("Bot started")
    app.run_polling()


if __name__ == "__main__":
    main()

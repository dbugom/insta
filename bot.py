import os
import re
import subprocess
import tempfile
import logging
from datetime import datetime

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

# Broad URL pattern — let yt-dlp decide if it's supported
URL_PATTERN = re.compile(
    r"https?://(?:www\.)?"
    r"(?:youtube\.com/watch\S+|youtu\.be/\S+"
    r"|youtube\.com/shorts/\S+"
    r"|instagram\.com/(?:reel|p|tv)/\S+"
    r"|twitter\.com/\w+/status/\d+"
    r"|x\.com/\w+/status/\d+"
    r"|tiktok\.com/\S+"
    r"|vm\.tiktok\.com/\S+"
    r"|facebook\.com/\S+/videos/\S+"
    r"|fb\.watch/\S+"
    r"|reddit\.com/r/\S+/comments/\S+"
    r"|v\.redd\.it/\S+"
    r"|vimeo\.com/\d+"
    r"|dailymotion\.com/video/\S+"
    r"|soundcloud\.com/\S+"
    r"|twitch\.tv/\S+/clip/\S+"
    r"|clips\.twitch\.tv/\S+"
    r"|pinterest\.\w+/pin/\S+"
    r"|linkedin\.com/posts/\S+"
    r"|snapchat\.com/\S+)"
)

# Store pending data per chat
pending_urls: dict[int, str] = {}

USAGE_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "usage.txt")


def log_usage(user, url: str, fmt: str, quality: str | None) -> None:
    """Append a usage record to usage.txt."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    user_id = user.id
    username = user.username or "none"
    name = (user.first_name or "") + (" " + user.last_name if user.last_name else "")
    quality_str = quality or "best" if fmt == "mp4" else "n/a"
    line = f"{timestamp} | ID:{user_id} | @{username} | {name} | {fmt} | {quality_str} | {url}\n"
    with open(USAGE_LOG, "a") as f:
        f.write(line)


def extract_url(text: str) -> str | None:
    match = URL_PATTERN.search(text)
    if match:
        return match.group(0)
    return None


PLATFORM_NAMES = {
    "youtube.com": "YouTube", "youtu.be": "YouTube",
    "instagram.com": "Instagram",
    "twitter.com": "Twitter/X", "x.com": "Twitter/X",
    "tiktok.com": "TikTok", "vm.tiktok.com": "TikTok",
    "facebook.com": "Facebook", "fb.watch": "Facebook",
    "reddit.com": "Reddit", "v.redd.it": "Reddit",
    "vimeo.com": "Vimeo",
    "dailymotion.com": "Dailymotion",
    "soundcloud.com": "SoundCloud",
    "twitch.tv": "Twitch", "clips.twitch.tv": "Twitch",
    "pinterest": "Pinterest",
    "linkedin.com": "LinkedIn",
    "snapchat.com": "Snapchat",
}


def detect_platform(url: str) -> str:
    for domain, name in PLATFORM_NAMES.items():
        if domain in url:
            return name
    return "Unknown"


def is_tiktok(url: str) -> bool:
    return "tiktok.com" in url


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Hey! Send me a video link and I'll download it for you.\n\n"
        "Supported platforms:\n"
        "- YouTube (videos, shorts)\n"
        "- Instagram (reels, posts, TV)\n"
        "- Twitter / X\n"
        "- TikTok\n"
        "- Facebook\n"
        "- Reddit\n"
        "- Vimeo\n"
        "- Dailymotion\n"
        "- SoundCloud\n"
        "- Twitch clips\n"
        "- Pinterest, LinkedIn, Snapchat\n\n"
        "Just paste a link!"
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Paste a link → pick format → pick quality → done!\n\n"
        "Format options:\n"
        "  Video (MP4) — with quality selection\n"
        "  Audio (MP3)\n"
        "  No Watermark — TikTok only\n\n"
        "Quality options (video):\n"
        "  Best / 1080p / 720p / 480p / 360p / 128p\n\n"
        "Supports: YouTube, Instagram, Twitter/X, TikTok, "
        "Facebook, Reddit, Vimeo, Dailymotion, SoundCloud, "
        "Twitch, Pinterest, LinkedIn, Snapchat"
    )


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = update.message.text or ""
    url = extract_url(text)

    if not url:
        return

    chat_id = update.effective_chat.id
    pending_urls[chat_id] = url
    platform = detect_platform(url)

    buttons = [
        [
            InlineKeyboardButton("Video (MP4)", callback_data="video"),
            InlineKeyboardButton("Audio (MP3)", callback_data="mp3"),
        ]
    ]
    if is_tiktok(url):
        buttons.append([
            InlineKeyboardButton("Video - No Watermark", callback_data="tiktok_nw"),
        ])

    keyboard = InlineKeyboardMarkup(buttons)
    await update.message.reply_text(
        f"Detected: {platform}\nChoose format:",
        reply_markup=keyboard,
    )


async def handle_choice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()

    chat_id = update.effective_chat.id
    data = query.data

    # Step 1: format choice → show quality buttons for video
    if data == "video":
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("Best", callback_data="q_best"),
                InlineKeyboardButton("1080p", callback_data="q_1080"),
            ],
            [
                InlineKeyboardButton("720p", callback_data="q_720"),
                InlineKeyboardButton("480p", callback_data="q_480"),
            ],
            [
                InlineKeyboardButton("360p", callback_data="q_360"),
                InlineKeyboardButton("128p", callback_data="q_128"),
            ],
        ])
        await query.edit_message_text("Choose quality:", reply_markup=keyboard)
        return

    # TikTok no watermark
    if data == "tiktok_nw":
        url = pending_urls.pop(chat_id, None)
        if not url:
            await query.edit_message_text("Link expired. Please send the link again.")
            return
        log_usage(query.from_user, url, "mp4", "no-watermark")
        status_msg = await query.edit_message_text("Downloading (no watermark)...")
        try:
            file_path, info = await download_tiktok_no_watermark(url)
        except Exception as e:
            logger.error("TikTok no-watermark download failed for %s: %s", url, e)
            await status_msg.edit_text(f"Download failed: {e}")
            return
        try:
            await status_msg.edit_text("Uploading...")
            with open(file_path, "rb") as f:
                await query.message.reply_video(
                    video=f,
                    filename=os.path.basename(file_path),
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
        return

    # Step 2: quality choice or mp3
    if data == "mp3":
        fmt = "mp3"
        quality = None
    elif data.startswith("q_"):
        fmt = "mp4"
        quality = data[2:]  # "best", "1080", "720", "480", "360"
    else:
        return

    url = pending_urls.pop(chat_id, None)
    if not url:
        await query.edit_message_text("Link expired. Please send the link again.")
        return

    log_usage(query.from_user, url, fmt, quality)

    quality_label = f" ({quality}p)" if quality and quality != "best" else ""
    status_msg = await query.edit_message_text(f"Downloading{quality_label}...")

    try:
        file_path, info = await download(url, fmt, quality)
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
    logger.info("Re-encoding for Telegram mobile")
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        logger.warning("FFmpeg re-encode failed, using original: %s", result.stderr[-500:])
        return input_path
    os.remove(input_path)
    return output_path


async def download_tiktok_no_watermark(url: str) -> tuple[str, dict]:
    """Download TikTok video preferring non-watermarked source."""
    tmp_dir = tempfile.mkdtemp()
    output_template = os.path.join(tmp_dir, "%(id)s.%(ext)s")

    # yt-dlp TikTok extractor provides multiple formats:
    #   - "download_addr" variants have watermark
    #   - "play_addr" / "h264_540p" etc. are clean (no watermark)
    # format_sort prioritizes by source, preferring non-watermarked
    ydl_opts = {
        "format": (
            "bv*[format_id!*=download]+ba/"
            "bv*+ba/b"
        ),
        "format_sort": ["res", "vcodec:h264"],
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

            if not os.path.exists(filename):
                base, _ = os.path.splitext(filename)
                filename = base + ".mp4"

            if not os.path.exists(filename):
                files = os.listdir(tmp_dir)
                if not files:
                    raise RuntimeError("No file was downloaded")
                filename = os.path.join(tmp_dir, files[0])

            logger.info("TikTok no-watermark: %s (%d bytes)", filename, os.path.getsize(filename))
            filename = remux_for_telegram(filename, tmp_dir)

            return filename, info

    except Exception as e:
        for f in os.listdir(tmp_dir):
            os.remove(os.path.join(tmp_dir, f))
        os.rmdir(tmp_dir)
        raise RuntimeError(f"Download error: {e}") from e


def build_format_string(quality: str | None) -> str:
    """Build yt-dlp format string for the requested quality."""
    if not quality or quality == "best":
        return (
            "bv[vcodec^=avc1]+ba[acodec^=mp4a]/"
            "bv*[ext=mp4]+ba[ext=m4a]/"
            "bv*+ba/b"
        )

    # height-based quality selection, falling back to best available
    h = quality  # "1080", "720", "480", "360"
    return (
        f"bv[height<={h}][vcodec^=avc1]+ba[acodec^=mp4a]/"
        f"bv[height<={h}]+ba/"
        f"bv*[height<={h}]+ba/"
        f"bv*+ba/b"
    )


async def download(url: str, fmt: str, quality: str | None = None) -> tuple[str, dict]:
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
            "format": build_format_string(quality),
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

            return filename, info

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

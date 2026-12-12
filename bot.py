
import os
import re
import json
import time
import asyncio
import zipfile
import urllib.request
import urllib.parse
import base64
import shutil
from pathlib import Path, PurePosixPath
from threading import Thread
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, ContextTypes, filters
)

# ==================================================
# CONFIGURATION
# ==================================================

BOT_TOKEN = os.environ["BOT_TOKEN"]
ALLOWED_USER_ID = int(os.environ["ALLOWED_USER_ID"])
ARIA2_SECRET = os.environ["ARIA2_SECRET"]

ARIA2_RPC_URL = os.getenv(
    "ARIA2_RPC_URL",
    "http://127.0.0.1:6800/jsonrpc"
)

PORT = int(os.getenv("PORT", "3000"))

# Must be the SAME shared directory used by Aria2.
DOWNLOAD_DIR = Path(os.getenv(
    "DOWNLOAD_DIR",
    "/storage/emulated/0/homedroid/downloads/complete"
)).resolve()

MAX_ZIP_UNPACKED_BYTES = 50 * 1024 * 1024 * 1024
MAX_ZIP_FILES = 10000

active_monitors = {}
last_progress_edit = {}


# ==================================================
# ARIA2 RPC
# ==================================================

def rpc_sync(method, params=None):
    payload = {
        "jsonrpc": "2.0",
        "id": "homedroid-telegram",
        "method": method,
        "params": [f"token:{ARIA2_SECRET}"] + (params or [])
    }

    request = urllib.request.Request(
        ARIA2_RPC_URL,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.loads(response.read())

    if "error" in result:
        raise RuntimeError(result["error"].get("message", "Aria2 RPC error"))

    return result.get("result")


async def rpc(method, params=None):
    return await asyncio.to_thread(rpc_sync, method, params)


# ==================================================
# HELPERS
# ==================================================

def allowed(update):
    return (
        update.effective_user is not None
        and update.effective_user.id == ALLOWED_USER_ID
    )


def size_text(value):
    value = float(value or 0)

    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024:
            return f"{value:.2f} {unit}"
        value /= 1024

    return f"{value:.2f} PB"


def safe_name(name):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name)
    return name[:180] or "download"


def get_filename(item):
    files = item.get("files", [])

    if files:
        return Path(files[0].get("path", "")).name or "Unknown file"

    return item.get("gid", "Unknown")


def progress_text(item):
    total = int(item.get("totalLength", 0))
    done = int(item.get("completedLength", 0))
    speed = int(item.get("downloadSpeed", 0))

    percent = done * 100 / total if total else 0
    remaining = max(total - done, 0)

    eta = (
        f"{remaining / speed / 60:.1f} min"
        if speed > 0 and remaining > 0
        else "Calculating..."
    )

    bar_length = 12
    filled = int(bar_length * percent / 100)
    bar = "█" * filled + "░" * (bar_length - filled)

    return (
        f"📥 <b>HOMEDROID DOWNLOADER</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📄 <b>{get_filename(item)}</b>\n\n"
        f"<code>{bar}</code> <b>{percent:.1f}%</b>\n\n"
        f"📦 <b>Downloaded:</b> {size_text(done)} / {size_text(total)}\n"
        f"🚀 <b>Speed:</b> {size_text(speed)}/s\n"
        f"⏳ <b>ETA:</b> {eta}\n"
        f"🔖 <b>GID:</b> <code>{item['gid']}</code>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"⚙️ Engine: Aria2"
    )


def controls(gid, paused=False):
    buttons = []

    if paused:
        buttons.append(
            InlineKeyboardButton("▶ Resume", callback_data=f"resume:{gid}")
        )
    else:
        buttons.append(
            InlineKeyboardButton("⏸ Pause", callback_data=f"pause:{gid}")
        )

    buttons.append(
        InlineKeyboardButton("✖ Cancel", callback_data=f"cancel:{gid}")
    )

    return InlineKeyboardMarkup([buttons])


# ==================================================
# SAFE ZIP EXTRACTION
# ==================================================

def extract_zip_safely(zip_path):
    zip_path = Path(zip_path).resolve()

    if not zip_path.is_file():
        raise FileNotFoundError(
            "ZIP file is not accessible inside the Bot container. "
            "A shared download folder is required."
        )

    if not zipfile.is_zipfile(zip_path):
        raise ValueError("Downloaded file is not a valid ZIP archive.")

    destination = zip_path.parent / safe_name(zip_path.stem)
    destination.mkdir(parents=True, exist_ok=True)

    total_size = 0
    entries = []

    with zipfile.ZipFile(zip_path, "r") as archive:
        infos = archive.infolist()

        if len(infos) > MAX_ZIP_FILES:
            raise ValueError("ZIP contains too many files.")

        for info in infos:
            name = info.filename.replace("\\", "/")
            relative = PurePosixPath(name)

            if (
                relative.is_absolute()
                or ".." in relative.parts
                or not relative.parts
                or ":" in relative.parts[0]
            ):
                raise ValueError("Unsafe path detected inside ZIP.")

            # Reject symbolic links.
            unix_mode = (info.external_attr >> 16) & 0o170000

            if unix_mode == 0o120000:
                raise ValueError("ZIP symbolic links are not allowed.")

            total_size += info.file_size

            if total_size > MAX_ZIP_UNPACKED_BYTES:
                raise ValueError("ZIP extraction size limit exceeded.")

            entries.append((info, relative))

        for info, relative in entries:
            target = (destination / Path(*relative.parts)).resolve()

            if not target.is_relative_to(destination.resolve()):
                raise ValueError("Unsafe ZIP extraction path.")

            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue

            target.parent.mkdir(parents=True, exist_ok=True)

            with archive.open(info) as source:
                with open(target, "wb") as output:
                    shutil.copyfileobj(source, output)

    # Delete original ZIP only after every file was extracted successfully.
    zip_path.unlink()

    return destination, len(entries), total_size


async def extract_completed_files(item):
    results = []

    for file_info in item.get("files", []):
        file_path = Path(file_info.get("path", ""))

        if file_path.suffix.lower() != ".zip":
            continue

        try:
            destination, count, total = await asyncio.to_thread(
                extract_zip_safely, file_path
            )

            results.append(
                f"✅ <b>Extracted:</b> {destination.name}\n"
                f"📁 Files: {count}\n"
                f"📦 Extracted size: {size_text(total)}\n"
                f"🗑 Original ZIP deleted."
            )

        except Exception as error:
            results.append(
                f"⚠️ <b>Extraction failed:</b> {file_path.name}\n"
                f"ZIP kept safely.\n"
                f"<code>{str(error)[:500]}</code>"
            )

    return results


# ==================================================
# DOWNLOAD MONITOR
# ==================================================

async def monitor_download(application, chat_id, gid, message_id, started):
    while True:
        try:
            item = await rpc("aria2.tellStatus", [gid])

            status = item.get("status", "unknown")

            if status in ("active", "waiting", "paused"):
                text = progress_text(item)

                try:
                    await application.bot.edit_message_text(
                        chat_id=chat_id,
                        message_id=message_id,
                        text=text,
                        parse_mode=ParseMode.HTML,
                        reply_markup=controls(
                            gid, paused=(status == "paused")
                        )
                    )
                except Exception:
                    pass

                await asyncio.sleep(8)
                continue

            if status == "complete":
                elapsed = int(time.time() - started)

                text = (
                    f"🎉 <b>DOWNLOAD COMPLETED</b>\n"
                    f"━━━━━━━━━━━━━━━━━━\n"
                    f"📄 <b>{get_filename(item)}</b>\n"
                    f"📦 Size: {size_text(item.get('totalLength'))}\n"
                    f"⏱ Time: {elapsed // 60}m {elapsed % 60}s\n"
                    f"🔖 GID: <code>{gid}</code>\n"
                    f"━━━━━━━━━━━━━━━━━━"
                )

                await application.bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=message_id,
                    text=text,
                    parse_mode=ParseMode.HTML
                )

                extraction_results = await extract_completed_files(item)

                for result in extraction_results:
                    await application.bot.send_message(
                        chat_id=chat_id,
                        text=result,
                        parse_mode=ParseMode.HTML
                    )

                return

            if status == "error":
                reason = item.get("errorMessage", "Unknown error")
                await application.bot.send_message(
                    chat_id=chat_id,
                    text=f"❌ <b>Download failed</b>\n{reason[:700]}",
                    parse_mode=ParseMode.HTML
                )
                return

            if status == "removed":
                await application.bot.send_message(
                    chat_id=chat_id,
                    text=f"🗑 Download removed.\nGID: <code>{gid}</code>",
                    parse_mode=ParseMode.HTML
                )
                return

            return

        except Exception as error:
            await application.bot.send_message(
                chat_id=chat_id,
                text=f"⚠️ Monitor error: {str(error)[:500]}"
            )
            return


def start_monitor(application, chat_id, gid, message_id):
    old = active_monitors.get(gid)

    if old and not old.done():
        old.cancel()

    task = asyncio.create_task(
        monitor_download(
            application, chat_id, gid, message_id, time.time()
        )
    )

    active_monitors[gid] = task


# ==================================================
# COMMANDS
# ==================================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return

    text = (
        "🚀 <b>HOMEDROID DOWNLOADER</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "Your personal Aria2 download manager.\n\n"
        "📥 Send HTTP/HTTPS links\n"
        "🧲 Send Magnet links\n"
        "🌱 Send direct .torrent URLs\n"
        "📦 ZIP files are automatically extracted\n\n"
        "<b>Commands</b>\n"
        "/status - Active downloads\n"
        "/list - Active and waiting\n"
        "/done - Completed downloads\n"
        "/pause GID - Pause\n"
        "/resume GID - Resume\n"
        "/cancel GID - Cancel\n\n"
        "🔐 Private access enabled."
    )

    await update.message.reply_text(text, parse_mode=ParseMode.HTML)


async def add_download(update, context, link):
    if link.startswith("magnet:?"):
        gid = await rpc("aria2.addUri", [[link]])

    elif link.startswith(("http://", "https://")):
        parsed = urllib.parse.urlparse(link)
        path = urllib.parse.unquote(parsed.path).lower()

        if path.endswith(".torrent"):
            def fetch_torrent():
                request = urllib.request.Request(
                    link,
                    headers={"User-Agent": "HomeDroid-Aria2-Bot/1.0"}
                )
                with urllib.request.urlopen(request, timeout=60) as response:
                    return response.read()

            torrent_data = await asyncio.to_thread(fetch_torrent)
            encoded = base64.b64encode(torrent_data).decode("ascii")

            gid = await rpc(
                "aria2.addTorrent",
                [encoded, [], {}]
            )
        else:
            gid = await rpc("aria2.addUri", [[link]])

    else:
        raise ValueError("Unsupported link. Send HTTP, HTTPS or Magnet.")

    message = await update.message.reply_text(
        f"📥 <b>DOWNLOAD ADDED</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🔖 GID: <code>{gid}</code>\n"
        f"⏳ Preparing download...",
        parse_mode=ParseMode.HTML
    )

    start_monitor(
        context.application,
        update.effective_chat.id,
        gid,
        message.message_id
    )


async def receive_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return

    link = update.message.text.strip()

    try:
        await add_download(update, context, link)

    except Exception as error:
        await update.message.reply_text(
            f"❌ <b>Could not add download</b>\n{str(error)[:700]}",
            parse_mode=ParseMode.HTML
        )


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return

    try:
        items = await rpc("aria2.tellActive")

        if not items:
            await update.message.reply_text("📭 No active downloads.")
            return

        for item in items:
            await update.message.reply_text(
                progress_text(item),
                parse_mode=ParseMode.HTML,
                reply_markup=controls(item["gid"])
            )

    except Exception as error:
        await update.message.reply_text(f"RPC error: {error}")


async def list_downloads(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return

    try:
        active = await rpc("aria2.tellActive")
        waiting = await rpc("aria2.tellWaiting", [0, 100])

        items = active + waiting

        if not items:
            await update.message.reply_text("📭 No active or waiting downloads.")
            return

        for item in items:
            await update.message.reply_text(
                progress_text(item),
                parse_mode=ParseMode.HTML,
                reply_markup=controls(
                    item["gid"],
                    paused=item.get("status") == "paused"
                )
            )

    except Exception as error:
        await update.message.reply_text(f"Error: {error}")


async def done(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return

    try:
        items = await rpc("aria2.tellStopped", [0, 20])

        if not items:
            await update.message.reply_text("No completed downloads found.")
            return

        for item in items:
            if item.get("status") != "complete":
                continue

            await update.message.reply_text(
                f"✅ <b>COMPLETED</b>\n"
                f"📄 {get_filename(item)}\n"
                f"📦 {size_text(item.get('totalLength'))}\n"
                f"🔖 <code>{item['gid']}</code>",
                parse_mode=ParseMode.HTML
            )

    except Exception as error:
        await update.message.reply_text(f"Error: {error}")


# ==================================================
# BUTTONS AND ACTIONS
# ==================================================

async def perform_action(update, gid, action):
    if action == "pause":
        return await rpc("aria2.pause", [gid])

    if action == "resume":
        return await rpc("aria2.unpause", [gid])

    if action == "cancel":
        return await rpc("aria2.forceRemove", [gid])

    raise ValueError("Unknown action")


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query

    if query.from_user.id != ALLOWED_USER_ID:
        await query.answer("Not authorized.", show_alert=True)
        return

    await query.answer()

    try:
        action, gid = query.data.split(":", 1)
        result = await perform_action(update, gid, action)

        await query.message.reply_text(
            f"✅ {action.title()} result: {result}"
        )

    except Exception as error:
        await query.message.reply_text(f"❌ {error}")


async def action_command(update, context, action):
    if not allowed(update):
        return

    if not context.args:
        await update.message.reply_text(
            f"Usage: /{action} GID"
        )
        return

    gid = context.args[0]

    try:
        result = await perform_action(update, gid, action)
        await update.message.reply_text(
            f"✅ {action.title()} result: {result}"
        )

    except Exception as error:
        await update.message.reply_text(f"❌ {error}")


async def pause(update, context):
    await action_command(update, context, "pause")


async def resume(update, context):
    await action_command(update, context, "resume")


async def cancel(update, context):
    await action_command(update, context, "cancel")


# ==================================================
# HEALTH SERVER
# ==================================================

class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/", "/health"):
            body = b"HomeDroid Telegram Aria2 Bot is running"

            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404)

    def log_message(self, *args):
        pass


# ==================================================
# MAIN
# ==================================================

async def main():
    server = ThreadingHTTPServer(
        ("0.0.0.0", PORT), HealthHandler
    )

    Thread(target=server.serve_forever, daemon=True).start()

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("status", status))
    app.add_handler(CommandHandler("list", list_downloads))
    app.add_handler(CommandHandler("done", done))
    app.add_handler(CommandHandler("pause", pause))
    app.add_handler(CommandHandler("resume", resume))
    app.add_handler(CommandHandler("cancel", cancel))

    app.add_handler(CallbackQueryHandler(button_handler))

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            receive_link
        )
    )

    await app.initialize()
    await app.start()
    await app.updater.start_polling()

    print("HomeDroid Telegram Aria2 Bot started.")
    print(f"Health server listening on port {PORT}")
    print(f"Aria2 RPC: {ARIA2_RPC_URL}")
    print(f"Download directory: {DOWNLOAD_DIR}")

    try:
        await asyncio.Event().wait()
    finally:
        await app.updater.stop()
        await app.stop()
        await app.shutdown()
        server.shutdown()


if __name__ == "__main__":
    asyncio.run(main())


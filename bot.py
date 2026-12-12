

import os
import json
import asyncio
import urllib.request
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

BOT_TOKEN = os.environ["BOT_TOKEN"]
ALLOWED_USER_ID = int(os.environ["ALLOWED_USER_ID"])
ARIA2_SECRET = os.environ["ARIA2_SECRET"]
ARIA2_RPC_URL = os.getenv(
    "ARIA2_RPC_URL", "http://127.0.0.1:6800/jsonrpc"
)


def rpc_sync(method, params=None):
    payload = {
        "jsonrpc": "2.0",
        "id": "telegram",
        "method": method,
        "params": [f"token:{ARIA2_SECRET}"] + (params or []),
    }

    request = urllib.request.Request(
        ARIA2_RPC_URL,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.loads(response.read())

    if "error" in result:
        raise RuntimeError(result["error"].get("message", "Aria2 error"))

    return result.get("result")


async def aria2(method, params=None):
    return await asyncio.to_thread(rpc_sync, method, params)


def authorized(update):
    return (
        update.effective_user is not None
        and update.effective_user.id == ALLOWED_USER_ID
    )


def format_size(value):
    size = float(value or 0)
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} PB"


def download_name(item):
    files = item.get("files", [])
    if files:
        return os.path.basename(files[0].get("path", "")) or "Unknown file"
    return item.get("gid", "Unknown")


def progress_text(item):
    total = int(item.get("totalLength", 0))
    done = int(item.get("completedLength", 0))
    speed = int(item.get("downloadSpeed", 0))
    percent = done * 100 / total if total else 0

    remaining = total - done
    eta = (
        f"{remaining / speed / 60:.1f} min"
        if speed > 0 and remaining > 0
        else "Calculating..."
    )

    return (
        f"File: {download_name(item)}\n"
        f"GID: {item['gid']}\n"
        f"Progress: {percent:.1f}%\n"
        f"Downloaded: {format_size(done)} / {format_size(total)}\n"
        f"Speed: {format_size(speed)}/s\n"
        f"ETA: {eta}\n"
        f"Status: {item.get('status', 'unknown')}"
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not authorized(update):
        return

    await update.message.reply_text(
        "Aria2 Bot is ready!\n\n"
        "Send an HTTP/HTTPS link, Magnet link or .torrent URL.\n\n"
        "/status - Active download progress\n"
        "/list - Active and waiting downloads\n"
        "/done - Completed downloads\n"
        "/pause GID - Pause download\n"
        "/resume GID - Resume download\n"
        "/cancel GID - Remove download"
    )


async def receive_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not authorized(update):
        return

    link = update.message.text.strip()

    try:
        if link.startswith("magnet:?"):
            gid = await aria2("aria2.addUri", [[link]])

        elif link.startswith(("http://", "https://")):
            path = urllib.parse.urlparse(link).path.lower()

            if path.endswith(".torrent"):
                def get_torrent():
                    req = urllib.request.Request(
                        link,
                        headers={"User-Agent": "HomeDroid-Aria2-Bot/1.0"},
                    )
                    with urllib.request.urlopen(req, timeout=60) as response:
                        return response.read()

                data = await asyncio.to_thread(get_torrent)
                import base64
                encoded = base64.b64encode(data).decode("ascii")
                gid = await aria2("aria2.addTorrent", [encoded, [], {}])
            else:
                gid = await aria2("aria2.addUri", [[link]])

        else:
            await update.message.reply_text(
                "Send a valid HTTP/HTTPS URL or Magnet link."
            )
            return

        await update.message.reply_text(f"Download added!\nGID: {gid}")

    except Exception as error:
        await update.message.reply_text(f"Error: {error}")


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not authorized(update):
        return

    try:
        downloads = await aria2("aria2.tellActive")

        if not downloads:
            await update.message.reply_text("No active downloads.")
            return

        for item in downloads:
            await update.message.reply_text(progress_text(item))

    except Exception as error:
        await update.message.reply_text(f"Error: {error}")


async def list_downloads(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not authorized(update):
        return

    try:
        active = await aria2("aria2.tellActive")
        waiting = await aria2("aria2.tellWaiting", [0, 100])

        if not active and not waiting:
            await update.message.reply_text("No active or waiting downloads.")
            return

        for item in active:
            await update.message.reply_text(
                "ACTIVE\n\n" + progress_text(item)
            )

        for item in waiting:
            await update.message.reply_text(
                f"WAITING\nFile: {download_name(item)}\n"
                f"GID: {item['gid']}\n"
                f"Status: {item.get('status')}"
            )

    except Exception as error:
        await update.message.reply_text(f"Error: {error}")


async def done(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not authorized(update):
        return

    try:
        completed = await aria2("aria2.tellStopped", [0, 20])

        if not completed:
            await update.message.reply_text("No completed downloads found.")
            return

        for item in completed:
            total = int(item.get("totalLength", 0))
            await update.message.reply_text(
                f"File: {download_name(item)}\n"
                f"GID: {item['gid']}\n"
                f"Size: {format_size(total)}\n"
                f"Status: {item.get('status')}"
            )

    except Exception as error:
        await update.message.reply_text(f"Error: {error}")


async def download_action(update, context, method):
    if not authorized(update):
        return

    if not context.args:
        await update.message.reply_text("Usage: command GID")
        return

    try:
        result = await aria2(method, [context.args[0]])
        await update.message.reply_text(f"Result: {result}")

    except Exception as error:
        await update.message.reply_text(f"Error: {error}")


async def pause(update, context):
    await download_action(update, context, "aria2.pause")


async def resume(update, context):
    await download_action(update, context, "aria2.unpause")


async def cancel(update, context):
    await download_action(update, context, "aria2.forceRemove")


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/", "/health"):
            body = b"Telegram Aria2 Bot is running"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404)

    def log_message(self, *args):
        pass


async def main():
    port = int(os.getenv("PORT", "3000"))
    server = ThreadingHTTPServer(("0.0.0.0", port), HealthHandler)
    Thread(target=server.serve_forever, daemon=True).start()

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("status", status))
    app.add_handler(CommandHandler("list", list_downloads))
    app.add_handler(CommandHandler("done", done))
    app.add_handler(CommandHandler("pause", pause))
    app.add_handler(CommandHandler("resume", resume))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, receive_link)
    )

    await app.initialize()
    await app.start()
    await app.updater.start_polling()

    print("Telegram Aria2 Bot started")

    try:
        await asyncio.Event().wait()
    finally:
        await app.updater.stop()
        await app.stop()
        await app.shutdown()
        server.shutdown()


if __name__ == "__main__":
    asyncio.run(main())

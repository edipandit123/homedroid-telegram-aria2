

import os
import json
import base64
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


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not authorized(update):
        return

    await update.message.reply_text(
        "Aria2 Bot is ready!\n\n"
        "Send an authorized HTTP/HTTPS link, Magnet link "
        "or .torrent URL.\n\n"
        "/status - Active downloads\n"
        "/pause GID - Pause\n"
        "/resume GID - Resume\n"
        "/cancel GID - Remove"
    )


def download_torrent_file(url):
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "HomeDroid-Aria2-Bot/1.0"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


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
                torrent_data = await asyncio.to_thread(
                    download_torrent_file, link
                )
                encoded = base64.b64encode(torrent_data).decode("ascii")
                gid = await aria2("aria2.addTorrent", [encoded, [], {}])
            else:
                gid = await aria2("aria2.addUri", [[link]])

        else:
            await update.message.reply_text(
                "Send a valid HTTP/HTTPS URL or Magnet link."
            )
            return

        await update.message.reply_text(
            f"Download added!\nGID: {gid}"
        )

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
            total = int(item.get("totalLength", 0))
            done = int(item.get("completedLength", 0))
            speed = int(item.get("downloadSpeed", 0))
            percent = done * 100 / total if total else 0

            await update.message.reply_text(
                f"GID: {item['gid']}\n"
                f"Progress: {percent:.1f}%\n"
                f"Speed: {speed / 1024:.1f} KB/s\n"
                f"Status: {item.get('status')}"
            )

    except Exception as error:
        await update.message.reply_text(f"Error: {error}")


async def download_action(update, context, method):
    if not authorized(update):
        return

    if not context.args:
        await update.message.reply_text("Provide a download GID.")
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
    app.add_handler(CommandHandler("pause", pause))
    app.add_handler(CommandHandler("resume", resume))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, receive_link)
    )

    print(f"Health server listening on port {port}")

    await app.initialize()
    await app.start()
    await app.updater.start_polling()

    print("Telegram bot started")

    try:
        await asyncio.Event().wait()
    finally:
        await app.updater.stop()
        await app.stop()
        await app.shutdown()
        server.shutdown()


if __name__ == "__main__":
    asyncio.run(main())

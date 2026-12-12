
import os
import asyncio
import base64
import aiohttp

from aiohttp import web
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

async def aria2(method, params=None):
    params = params or []
    payload = {
        "jsonrpc": "2.0",
        "id": "telegram",
        "method": method,
        "params": [f"token:{ARIA2_SECRET}"] + params,
    }

    timeout = aiohttp.ClientTimeout(total=30)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(ARIA2_RPC_URL, json=payload) as response:
            data = await response.json()

            if "error" in data:
                raise Exception(data["error"].get("message", "Aria2 error"))

            return data.get("result")


def authorized(update):
    return (
        update.effective_user is not None
        and update.effective_user.id == ALLOWED_USER_ID
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not authorized(update):
        return

    await update.message.reply_text(
        "Welcome! Send an authorized HTTP/HTTPS URL or magnet link.\n\n"
        "Commands:\n"
        "/status - Active downloads\n"
        "/pause GID - Pause download\n"
        "/resume GID - Resume download\n"
        "/cancel GID - Remove download"
    )


async def receive_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not authorized(update):
        return

    link = update.message.text.strip()

    try:
        if link.startswith(("http://", "https://", "magnet:?")):
            gid = await aria2("aria2.addUri", [[link]])
            await update.message.reply_text(
                f"Download added successfully!\nGID: {gid}"
            )
        else:
            await update.message.reply_text(
                "Please send a valid HTTP, HTTPS or Magnet link."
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
            percent = (done / total * 100) if total else 0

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
        await update.message.reply_text("Please provide a download GID.")
        return

    try:
        gid = context.args[0]
        result = await aria2(method, [gid])
        await update.message.reply_text(f"Result: {result}")

    except Exception as error:
        await update.message.reply_text(f"Error: {error}")


async def pause(update, context):
    await download_action(update, context, "aria2.pause")


async def resume(update, context):
    await download_action(update, context, "aria2.unpause")


async def cancel(update, context):
    await download_action(update, context, "aria2.forceRemove")


async def health(request):
    return web.Response(text="Telegram Aria2 Bot is running")


async def main():
    bot = Application.builder().token(BOT_TOKEN).build()

    bot.add_handler(CommandHandler("start", start))
    bot.add_handler(CommandHandler("status", status))
    bot.add_handler(CommandHandler("pause", pause))
    bot.add_handler(CommandHandler("resume", resume))
    bot.add_handler(CommandHandler("cancel", cancel))
    bot.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, receive_link)
    )

    await bot.initialize()
    await bot.start()
    await bot.updater.start_polling()

    server = web.Application()
    server.router.add_get("/", health)
    server.router.add_get("/health", health)

    runner = web.AppRunner(server)
    await runner.setup()

    port = int(os.getenv("PORT", "3000"))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()

    print(f"Bot running. Health port: {port}")

    try:
        await asyncio.Event().wait()
    finally:
        await bot.updater.stop()
        await bot.stop()
        await bot.shutdown()
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())

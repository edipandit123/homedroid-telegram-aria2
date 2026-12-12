# HomeDroid Telegram Aria2 Bot

A lightweight Telegram bot for managing downloads through an Aria2
instance running on HomeDroid. Send a direct download URL or a supported
torrent link to Telegram and manage the download without opening the
Aria2 web interface.

> **Project status:** Built for a personal HomeDroid setup. Your Aria2
> service and this bot must be able to communicate over the configured
> RPC endpoint. File access for optional ZIP extraction depends on the
> download folder being mounted and accessible to the bot process.

## Features

-   Add downloads from HTTP and HTTPS URLs.
-   Add magnet links.
-   Add `.torrent` files through a direct URL.
-   Check active downloads and completed downloads.
-   Pause, resume, and cancel downloads.
-   View download status from Telegram.
-   Optional ZIP auto-extraction after a download completes.
-   Restrict bot commands to an allowed Telegram user ID.
-   Lightweight Python deployment; no Docker Compose required.

## How it works

``` text
Telegram
   |
   v
Python Telegram Bot
   |
   | JSON-RPC
   v
Aria2 service on HomeDroid
   |
   v
/media/downloads
```

The bot sends download tasks to Aria2 using its JSON-RPC interface.
Aria2 performs the actual download and saves files in its configured
download directory.

## Requirements

-   HomeDroid or another host capable of running the bot and Aria2.
-   Python 3.9 or newer.
-   An Aria2 instance with JSON-RPC enabled.
-   A Telegram bot token created through
    [@BotFather](https://t.me/BotFather).
-   Your numeric Telegram user ID.
-   A shared download directory if you want the bot to inspect or
    extract downloaded files.

## Configuration

Create the following environment variables in your deployment settings.
Do not put real tokens or passwords in `bot.py`, `README.md`, GitHub
commits, screenshots, or public issues.

  ------------------------------------------------------------------------
  Variable                                  Required Description
  --------------------- ---------------------------- ---------------------
  `BOT_TOKEN`                                    Yes Telegram bot token
                                                     from BotFather

  `ALLOWED_USER_ID`                              Yes Numeric Telegram user
                                                     ID allowed to control
                                                     the bot

  `ARIA2_SECRET`                               Yes\* Aria2 RPC secret

  `ARIA2_RPC_URL`                                Yes Aria2 JSON-RPC
                                                     endpoint

  `PORT`                                 Recommended Health-check HTTP
                                                     server port; use
                                                     `3000` for the
                                                     HomeDroid deployment
                                                     described here

  `DOWNLOAD_DIR`                  For ZIP extraction Directory containing
                                                     completed downloads
                                                     as seen by the bot
                                                     process; use
                                                     `/media/downloads`
                                                     only if that path is
                                                     actually mounted and
                                                     accessible inside the
                                                     bot deployment
  ------------------------------------------------------------------------

Example values (replace placeholders in your deployment settings):

``` env
BOT_TOKEN=YOUR_TELEGRAM_BOT_TOKEN
ALLOWED_USER_ID=YOUR_NUMERIC_TELEGRAM_USER_ID
ARIA2_SECRET=YOUR_ARIA2_RPC_SECRET
ARIA2_RPC_URL=http://127.0.0.1:6800/jsonrpc
PORT=3000
DOWNLOAD_DIR=/media/downloads
```

`ARIA2_SECRET` is required when Aria2 RPC authentication is enabled. The
RPC URL above assumes the bot can reach Aria2 at `127.0.0.1:6800` from
its runtime. If HomeDroid runs the bot and Aria2 in separate containers
or services, use the internal service address provided by HomeDroid
instead.

### Important: download folder access

Aria2 may save files to `/media/downloads`, while the bot runs in a
separate deployment environment. The same path string does **not**
guarantee that both services can see the same files.

For normal download management, the bot only needs RPC connectivity. For
ZIP extraction, the bot must also have read/write access to the actual
shared download directory. Confirm the HomeDroid volume or storage mount
before enabling extraction.

## Deploy on HomeDroid

1.  Push this repository to GitHub.

2.  In HomeDroid, create a Git deployment for this repository.

3.  Select the `main` branch and the Python runtime.

4.  Set the start command to:

    ``` bash
    python bot.py
    ```

5.  Leave the build command empty if HomeDroid automatically installs
    packages listed in `requirements.txt`. If your HomeDroid version
    requires a build command, follow its Python deployment instructions.

6.  Add the environment variables listed above in the deployment's
    environment settings.

7.  Deploy the application and check its logs for startup errors.

8.  Open your Telegram bot and send `/start`.

Keep the GitHub repository free of secrets. Store credentials only in
HomeDroid's environment-variable settings.

## Telegram commands

  Command         Purpose
  --------------- --------------------------------------------
  `/start`        Start the bot and show its welcome message
  `/status`       Show current active downloads
  `/list`         List active and waiting downloads
  `/done`         Show completed downloads
  `/pause GID`    Pause a download
  `/resume GID`   Resume a paused download
  `/cancel GID`   Cancel a download

Replace `GID` with the download ID shown by the bot.

You can also send a supported HTTP/HTTPS URL or magnet link as a
Telegram message. A direct `.torrent` URL is supported when its URL path
is recognized as a `.torrent` file.

## Aria2 RPC settings

The bot uses Aria2 JSON-RPC:

``` text
http://127.0.0.1:6800/jsonrpc
```

The RPC secret must match the secret configured in Aria2. Do not expose
the Aria2 RPC port publicly. Keep it reachable only by trusted local
services or a protected private network.

> Some other applications use Aria2's XML-RPC endpoint (often `/rpc`).
> This bot uses the JSON-RPC endpoint (`/jsonrpc`).

## ZIP extraction

If ZIP auto-extraction is enabled in the version of `bot.py` you deploy:

-   Extraction is attempted after a ZIP download completes.
-   The archive is deleted only after extraction succeeds.
-   If extraction fails, the original ZIP is retained.
-   The bot must be able to access the same download directory as Aria2.

Do not assume this feature is working until you test it with a small ZIP
file and confirm the extracted files appear in the intended folder.

## Troubleshooting

### Bot starts but cannot connect to Aria2

-   Confirm Aria2 is running.
-   Check `ARIA2_RPC_URL`.
-   Confirm the RPC secret matches `ARIA2_SECRET`.
-   Check whether HomeDroid services use separate network namespaces;
    `127.0.0.1` may refer only to the bot container.

### Downloads work, but ZIP extraction fails

-   Confirm `DOWNLOAD_DIR` is the path visible inside the bot
    deployment.
-   Confirm the bot has permission to read, create, and delete files in
    that directory.
-   Confirm the Aria2 download directory is mounted into the bot
    deployment.
-   Review the deployment logs for extraction errors.

### Bot does not respond in Telegram

-   Confirm `BOT_TOKEN` is correct and the deployment is running.
-   Confirm `ALLOWED_USER_ID` is your numeric Telegram user ID.
-   Check the deployment logs for Python errors.

## Security

-   Never commit bot tokens, RPC secrets, or other credentials.
-   Use a private GitHub repository if you do not want to publish your
    source code.
-   Keep Aria2 RPC protected by a strong secret.
-   Do not expose the RPC port directly to the public internet.
-   Keep `ALLOWED_USER_ID` restricted to the intended Telegram account.
-   Only download files that you are authorized to access and store.

## Dependencies

The deployment uses the packages listed in
[`requirements.txt`](requirements.txt). The current minimal dependency
is:

``` text
python-telegram-bot==21.10
```

The bot uses Python's standard library for its HTTP JSON-RPC requests
and health-check server.

## License

Choose and add a license before distributing or accepting contributions.
Until a license is added, the repository's source code is not
automatically licensed for reuse.

## Contributing

Issues and pull requests are welcome. Before opening an issue, remove
all tokens, passwords, private URLs, personal identifiers, and other
sensitive information from logs and screenshots.

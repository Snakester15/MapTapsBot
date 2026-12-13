# MapTapsBot

A Discord bot for tracking [MapTap](https://maptap.gg) daily scores, leaderboards, rank movements, and perfect 100s, packaged for **Alpine Linux + OpenRC** with a Python `venv`.

---

## Features
- Automatically detects shared `maptap.gg` score posts and records final scores + perfect 100 guesses into SQLite (`maptap.db`).
- Adds a `🗺️` reaction to recorded scores — reacting back DMs the player their live rank movement.
- Posts a full Weekly Leaderboard every **Monday at 02:00 UTC**.
- Supports DM-by-default replies (with optional `here` suffix to post publicly).
- Admin tools for exporting `.csv` backups, syncing historical messages, checking bot version, and receiving unhandled error tracebacks via DM.

---

## 1. Discord Developer Portal Setup

1. Go to the [Discord Developer Portal](https://discord.com/developers/applications) and create (or open) your application.
2. Under **Bot**:
   - Click **Reset Token** and save the token securely for setup.
   - Under **Privileged Gateway Intents**, enable **Message Content Intent** (required to read `maptap.gg` scores and `!` commands).
3. Under **OAuth2 -> URL Generator**:
   - Select scope: `bot`
   - Recommended Bot Permissions:
     - `View Channels`
     - `Send Messages`
     - `Read Message History`
     - `Add Reactions`
4. Invite the bot to your Discord server using the generated URL.

---

## 2. Alpine Linux Installation

### Install System Prerequisites
Run as `root`:
```sh
apk update
apk add python3 py3-pip git sqlite
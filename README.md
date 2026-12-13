# MapTapsBot

A Discord bot for tracking [MapTap](https://maptap.gg) daily scores, leaderboards, rank movements, and perfect 100s, built for **Alpine Linux + OpenRC** with a Python `venv`. Made 99.9% with different flavors of Gemini AI and then reviewed and tweaked. I also have no idea how to use this website, I'm just wingin' it.

> *"I do things not because they are easy, but because I thought they were going to be easy."*

---

## How to Use the Bot

### Recording Scores & Live Rank Updates
- Play the daily game at <https://maptap.gg> and paste your shared result into your Discord channel.
- The bot automatically detects posts containing `maptap.gg` and `Final score:`, validates all 5 round guesses (`1×, 1×, 2×, 3×, 3×` weighting), and saves your final score, unweighted guess average, and perfect 100s.
- Once recorded, the bot reacts to your message with `🗺️`. **Tap the `🗺️` reaction** to have your Live Rank Updates DM'd to you.
- Every **Monday at 02:00 UTC**, the bot automatically posts a full Weekly Leaderboard with rank movements in your configured channel.

### Commands
All commands are sent to you via **Direct Message** by default to keep channels clean. Add `here` after any command to post it publicly in the channel instead (for example: `!leaderboard here`).

- `!maphelp` — Displays the list of commands.
- `!weeklyboard` — Shows the full leaderboard with everyone's rank movement since Monday.
- `!leaderboard` — Shows the Top 5 players across all categories.
- `!boardavg` — Ranks everyone by unweighted Average Guess Score (minimum 5 games, active within the last 30 days).
- `!boardtotal` — Ranks everyone by Total Score.
- `!boardperfect` — Ranks everyone by Most Perfect 100s.
- `!rank` — Shows your personal rank and stats in every category.
- `!export` *(Admins only)* — DMs you a `.csv` spreadsheet export of the database.
- `!sync [number]` *(Admins only)* — Scans the last `[number]` messages (default `1000`) in the channel to import older scores and backfill guess data.
- `!version` *(Admins only)* — Displays the running bot version and database summary.

---

## 1. Discord Developer Portal Setup

1. Go to the [Discord Developer Portal](https://discord.com/developers/applications) and create (or open) your application.
2. Open the **Bot** tab:
   - Click **Reset Token** and save your bot token for setup.
   - Under **Privileged Gateway Intents**, enable **Message Content Intent** (required to read MapTap score posts and commands).
3. Open **OAuth2 -> URL Generator**:
   - Under **Scopes**, check `bot`.
   - Under **Bot Permissions**, check:
     - `View Channels`
     - `Send Messages`
     - `Read Message History`
     - `Add Reactions`
4. Open the generated URL in your browser to invite the bot to your Discord server.

---

## 2. Installing on Alpine Linux (OpenRC)

### Install Prerequisites
Run as `root`:
```sh
apk update
apk add python3 py3-pip git sqlite
```

### Download the Bot
```sh
git clone https://github.com/Snakester15/MapTapsBot.git /root/maptapsbot
cd /root/maptapsbot
```

### Run the Setup Script
```sh
chmod +x setup.sh
./setup.sh
```

The installer will walk you through:
1. Creating the Python virtual environment (`venv/`) and installing `requirements.txt`.
2. Entering your **Discord Bot Token**, **Command Prefix** (default `!`), **Admin Discord User ID**, **Error DM preference**, and **Weekly Leaderboard Channel ID**.
3. Saving `config.json` with restricted permissions (`chmod 600`).
4. Installing the `maptapsbot` OpenRC service to start on boot and starting the bot.

---

## 3. Managing & Updating the Bot

### OpenRC Service Commands
```sh
rc-service maptapsbot start
rc-service maptapsbot stop
rc-service maptapsbot restart
rc-service maptapsbot status
```

View logs:
```sh
tail -f /var/log/maptapsbot.log
```

### Updating to a New Version
To check for a newer release, download it, update Python dependencies, and restart the bot automatically:
```sh
cd /root/maptapsbot
./update.sh
```

---

## 4. `config.json` Reference

Created automatically by `./setup.sh` (you can edit it manually anytime and run `rc-service maptapsbot restart`):

```json
{
    "token": "EXAMPLE_ID.example.discord-bot-token",
    "prefix": "!",
    "db_file": "maptap.db",
    "daily_channel_id": 1501065284067397662,
    "error_dm_ids": [
        123456789012345678
    ],
    "admin_ids": [
        123456789012345678
    ]
}
```

| Field | Type | Description |
| :--- | :--- | :--- |
| `token` | string | Discord bot token from the Developer Portal. |
| `prefix` | string | Command prefix (defaults to `!`). |
| `db_file` | string | SQLite database filename stored in the bot folder. |
| `daily_channel_id` | int | Channel ID where the weekly Monday 02:00 UTC leaderboard is posted. |
| `error_dm_ids` | list[int] | Discord User IDs that receive error tracebacks via DM. |
| `admin_ids` | list[int] | Discord User IDs allowed to run admin commands (works in DMs and alongside server Administrators). |

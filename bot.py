import csv
import datetime
import io
import json
import os
import re
import sqlite3
import sys
import traceback
from typing import Any, Dict, List, Optional, Tuple, Union

import discord
from discord.ext import commands, tasks


# --- PATHS, VERSION & CONFIGURATION ---
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VERSION_FILE = os.path.join(BASE_DIR, "VERSION")
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")


def load_version() -> str:
    try:
        with open(VERSION_FILE, "r", encoding="utf-8") as f:
            ver = f.read().strip()
            return ver if ver else "1.6.0"
    except OSError:
        return "1.6.0"


def load_config() -> Dict[str, Any]:
    if not os.path.exists(CONFIG_FILE):
        print(f"ERROR: Missing configuration file at {CONFIG_FILE}. Run ./setup.sh first.", file=sys.stderr)
        sys.exit(1)
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        data: Dict[str, Any] = json.load(f)
    return data


BOT_VERSION: str = load_version()
config: Dict[str, Any] = load_config()

TOKEN: str = str(config["token"])
PREFIX: str = str(config.get("prefix") or "!")
DB_FILE: str = os.path.join(BASE_DIR, str(config.get("db_file") or "maptap.db"))
DAILY_CHANNEL_ID: int = int(config.get("daily_channel_id", 1501065284067397662))
ERROR_DM_IDS: List[int] = [int(uid) for uid in config.get("error_dm_ids", [])]
ADMIN_IDS: List[int] = [int(uid) for uid in config.get("admin_ids", [])]


# --- BOT & DATABASE SETUP ---
intents = discord.Intents.default()
intents.message_content = True
intents.reactions = True
bot = commands.Bot(command_prefix=PREFIX, intents=intents)

conn = sqlite3.connect(DB_FILE)
c = conn.cursor()
c.execute(
    """CREATE TABLE IF NOT EXISTS scores
       (message_id INTEGER PRIMARY KEY, user_id INTEGER, username TEXT, score INTEGER, perfect_100s INTEGER, date_played TEXT)"""
)
conn.commit()
existing_cols = {row[1] for row in c.execute("PRAGMA table_info(scores)").fetchall()}
if "guess_sum" not in existing_cols:
    c.execute("ALTER TABLE scores ADD COLUMN guess_sum INTEGER")
if "guesses" not in existing_cols:
    c.execute("ALTER TABLE scores ADD COLUMN guesses TEXT")
conn.commit()
recent_snapshots: Dict[int, Dict[str, Any]] = {}


# --- PERMISSION CHECKS ---
def is_bot_admin():
    async def predicate(ctx: commands.Context) -> bool:
        if ctx.author.id in ADMIN_IDS:
            return True
        if isinstance(ctx.author, discord.Member) and ctx.author.guild_permissions.administrator:
            return True
        return False

    return commands.check(predicate)


# --- ERROR REPORTING ---
async def send_error_dm(context_label: str, tb_text: str) -> None:
    if not ERROR_DM_IDS:
        return

    header = f"⚠️ **MapTap Bot Error** (`v{BOT_VERSION}`)\n**Context:** `{context_label}`\n```py\n"
    footer = "\n```"
    max_tb_len = 1950 - len(header) - len(footer)
    if len(tb_text) > max_tb_len:
        tb_snippet = "...(truncated)\n" + tb_text[-(max_tb_len - 16):]
    else:
        tb_snippet = tb_text

    payload = f"{header}{tb_snippet}{footer}"

    for uid in ERROR_DM_IDS:
        try:
            user = bot.get_user(uid) or await bot.fetch_user(uid)
            await user.send(payload)
        except Exception as dm_err:
            print(f"Failed to send error DM to {uid}: {dm_err}", file=sys.stderr)


# --- HELPER FUNCTIONS ---
def chunk_message(text: str, limit: int = 1950) -> List[str]:
    chunks: List[str] = []
    current_chunk: List[str] = []
    current_length = 0

    for line in text.split("\n"):
        if current_length + len(line) + 1 > limit:
            if current_chunk:
                chunks.append("\n".join(current_chunk))
            current_chunk = [line]
            current_length = len(line) + 1
        else:
            current_chunk.append(line)
            current_length += len(line) + 1

    if current_chunk:
        chunks.append("\n".join(current_chunk))

    return chunks


async def send_response(ctx: commands.Context, text: str, location_arg: Optional[str]) -> None:
    """Handles routing the message to either a DM or the Channel, safely chunking and silencing pings."""
    chunks = chunk_message(text)

    if location_arg and location_arg.lower().strip() == "h":
        for chunk in chunks:
            await ctx.send(chunk, allowed_mentions=discord.AllowedMentions.none())
    else:
        try:
            for chunk in chunks:
                await ctx.author.send(chunk)
        except discord.Forbidden:
            await ctx.send(
                f"{ctx.author.mention} I couldn't DM you because your privacy settings restrict it! Here is your requested info:",
                allowed_mentions=discord.AllowedMentions(users=[ctx.author]),
            )
            for chunk in chunks:
                await ctx.send(chunk, allowed_mentions=discord.AllowedMentions.none())


def get_last_monday_cutoff() -> str:
    """Calculates the date of the most recent Sunday to find what ranks were at exactly Monday 2:00 AM UTC."""
    now = datetime.datetime.now(datetime.timezone.utc)
    days_since_monday = now.weekday()
    most_recent_monday = now - datetime.timedelta(days=days_since_monday)
    most_recent_monday = most_recent_monday.replace(hour=2, minute=0, second=0, microsecond=0)

    if now < most_recent_monday:
        most_recent_monday -= datetime.timedelta(days=7)

    return (most_recent_monday - datetime.timedelta(days=1)).strftime("%Y-%m-%d")

def parse_maptap_message(content: str):
    """Returns (score, perfect_100s, guess_sum, guesses_str) from a MapTap share post, or None."""
    if "maptap.gg" not in content or "Final score:" not in content:
        return None

    match = re.search(r"Final score:\s*(\d+)", content)
    if not match:
        return None

    score = int(match.group(1))
    prefix = content.split("Final score:", 1)[0]
    cleaned_prefix = re.sub(r"<a?:[a-zA-Z0-9_]+:\d+>", " ", prefix)
    cleaned_prefix = re.sub(r"<[@#][!&]?\d+>", " ", cleaned_prefix)
    nums = [int(n) for n in re.findall(r"\b\d+\b", cleaned_prefix)]

    # Validate the 5 round guesses against MapTap's 1x, 1x, 2x, 3x, 3x formula
    valid_guesses = None
    if len(nums) >= 5:
        for start in range(len(nums) - 5, -1, -1):
            cand = nums[start:start + 5]
            if all(0 <= g <= 100 for g in cand):
                weighted = cand[0] + cand[1] + 2 * cand[2] + 3 * cand[3] + 3 * cand[4]
                if weighted == score:
                    valid_guesses = cand
                    break

    if valid_guesses is not None:
        perfect_100s = valid_guesses.count(100)
        guess_sum = sum(valid_guesses)
        guesses_str = ",".join(str(g) for g in valid_guesses)
    else:
        fallback = [g for g in nums[-5:] if 0 <= g <= 100]
        perfect_100s = fallback.count(100)
        guess_sum = sum(fallback) if len(fallback) == 5 else None
        guesses_str = ",".join(str(g) for g in fallback) if len(fallback) == 5 else None

    return score, perfect_100s, guess_sum, guesses_str

def get_user_stats(before_date=None):
    if before_date:
        c.execute("""
            SELECT user_id, username, SUM(score), AVG(score), SUM(perfect_100s), COUNT(score), MAX(date_played), AVG(guess_sum), MAX(score)
            FROM scores
            WHERE date_played <= ?
            GROUP BY user_id
        """, (before_date,))
    else:
        c.execute("""
            SELECT user_id, username, SUM(score), AVG(score), SUM(perfect_100s), COUNT(score), MAX(date_played), AVG(guess_sum), MAX(score)
            FROM scores
            GROUP BY user_id
        """)

    results = c.fetchall()
    stats = []
    today = datetime.datetime.now(datetime.timezone.utc).date()

    for r in results:
        last_played_str = r[6]
        if last_played_str:
            last_played_date = datetime.datetime.strptime(last_played_str, '%Y-%m-%d').date()
            days_ago = max(0, (today - last_played_date).days)
        else:
            days_ago = 0

        avg_final = r[3]
        avg_guess = (r[7] / 5.0) if r[7] is not None else (avg_final / 10.0)

        stats.append({
            'user_id': r[0],
            'username': r[1],
            'total_score': r[2],
            'avg_final': avg_final,
            'avg_guess': avg_guess,
            'perfects': r[4] or 0,
            'games': r[5],
            'days_ago': days_ago,
            'best_score': r[8] or 0
        })
    return stats

def get_activity_text(u: Dict[str, Any]) -> str:
    label = "game" if u["games"] == 1 else "games"
    return f"*( {u['games']} {label} )*"

def get_detailed_activity_text(u: Dict[str, Any]) -> str:
    label = "game" if u["games"] == 1 else "games"
    if u["days_ago"] == 0:
        days_str = "today"
    elif u["days_ago"] == 1:
        days_str = "1 day ago"
    else:
        days_str = f"{u['days_ago']} days ago"
    return f"*( {u['games']} {label}, played {days_str} )*"

def generate_board_with_movement(
    stats_before: List[Dict[str, Any]],
    stats_after: List[Dict[str, Any]],
    target_user_id: Optional[int] = None,
    full_board: bool = False,
) -> str:
    def parse_ranks(stats: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
        avg_eligible = [u for u in stats if u["games"] >= 5 and u["days_ago"] <= 30]
        by_total = sorted(stats, key=lambda x: x["total_score"], reverse=True)
        by_avg_final = sorted(avg_eligible, key=lambda x: x["avg_final"], reverse=True)
        by_avg_guess = sorted(avg_eligible, key=lambda x: x["avg_guess"], reverse=True)
        by_perfects = sorted(stats, key=lambda x: x["perfects"], reverse=True)
        by_best = sorted(stats, key=lambda x: x["best_score"], reverse=True)

        return {
            "best": by_best,
            "perfects": by_perfects,
            "total": by_total,
            "avg_final": by_avg_final,
            "avg_guess": by_avg_guess
        }

    old_data = parse_ranks(stats_before)
    new_data = parse_ranks(stats_after)

    if full_board:
        output_lines = ["🗺️ **Weekly MapTap Leaderboard** 🗺️", "🔗 Play today's map at <https://maptap.gg>\n"]
    else:
        output_lines = ["📈 Live Rank Updates 📈\n"]

    categories = [
        ("🔥 Highest Single-Game Score", "best", "best_score", False),
        ("💯 Most Perfect 100s", "perfects", "perfects", False),
        ("🏆 Highest Total Score", "total", "total_score", False),
        ("📊 Best Average Final Score (Min 5 games, active last 30 days)", "avg_final", "avg_final", True),
        ("🎯 Best Average Guess Score (Min 5 games, active last 30 days)", "avg_guess", "avg_guess", True),   
    ]

    def get_idx(uid: Optional[int], lst: List[Dict[str, Any]]) -> Optional[int]:
        if uid is None:
            return None
        for idx, user in enumerate(lst):
            if user["user_id"] == uid:
                return idx
        return None

    for title, cat_key, val_key, is_float in categories:
        new_list = new_data[cat_key]
        old_list = old_data[cat_key]

        output_lines.append(title)

        if not new_list:
            output_lines.append("*No players qualify yet.*\n")
            continue

        if full_board:
            start_idx = 0
            end_idx = len(new_list) - 1
        else:
            target_new_idx = get_idx(target_user_id, new_list)
            if target_new_idx is None:
                output_lines.append("*(Unranked — requires 5 games played)*\n")
                continue
            start_idx = max(0, target_new_idx - 1)
            end_idx = min(len(new_list) - 1, target_new_idx + 1)

        for i in range(start_idx, end_idx + 1):
            u = new_list[i]
            u_old_idx = get_idx(u["user_id"], old_list)

            emoji = " :heavy_minus_sign:"
            if u_old_idx is None:
                emoji = " :new:"
            elif i < u_old_idx:
                emoji = " :arrow_up_small:"
            elif i > u_old_idx:
                emoji = " :small_red_triangle_down:"

            val = u[val_key]
            val_str = f"{val:.1f}" if is_float else str(val)
            activity = f" {get_activity_text(u)}" if full_board else ""

            line = f"{i + 1}. <@{u['user_id']}> — `{val_str}`{emoji}{activity}"
            output_lines.append(line)

        output_lines.append("")

    return "\n".join(output_lines).strip()


def generate_top_5_message() -> str:
    stats = get_user_stats()
    if not stats:
        return "No MapTap scores recorded yet!"
    avg_eligible = [u for u in stats if u["games"] >= 5 and u["days_ago"] <= 30]

    by_total = sorted(stats, key=lambda x: x["total_score"], reverse=True)
    by_avg_final = sorted(avg_eligible, key=lambda x: x["avg_final"], reverse=True)
    by_avg_guess = sorted(avg_eligible, key=lambda x: x["avg_guess"], reverse=True)
    by_perfects = sorted(stats, key=lambda x: x["perfects"], reverse=True)
    c.execute("""
        SELECT user_id, score, date_played
        FROM scores
        ORDER BY score DESC, date_played ASC
        LIMIT 5
    """)
    top_single_games = c.fetchall()

    msg = "🗺️ MapTap Top 5 Leaderboards 🗺️\n"
    msg += "🔗 Play today's map at <https://maptap.gg>\n\n"

    msg += "🔥 Highest Single-Game Scores\n"
    for i, (uid, best_score, date_played) in enumerate(top_single_games, 1):
        msg += f"{i}. <@{uid}> — `{best_score}` *( {date_played} )*\n"

    msg += "\n💯 Most Perfect 100s\n"
    for i, u in enumerate(by_perfects[:5], 1):
        msg += f"{i}. <@{u['user_id']}> — `{u['perfects']}` {get_activity_text(u)}\n"

    msg += "\n🏆 Highest Total Score\n"
    for i, u in enumerate(by_total[:5], 1):
        msg += f"{i}. <@{u['user_id']}> — `{u['total_score']}` {get_activity_text(u)}\n"

    msg += "\n📊 Best Average Final Score (Min 5 games, active last 30 days)\n"
    if not by_avg_final:
        msg += "*No players qualify yet.*\n"
    for i, u in enumerate(by_avg_final[:5], 1):
        msg += f"{i}. <@{u['user_id']}> — `{u['avg_final']:.1f}` {get_activity_text(u)}\n"

    msg += "\n🎯 Best Average Guess Score (Min 5 games, active last 30 days)\n"
    if not by_avg_guess:
        msg += "*No players qualify yet.*\n"
    for i, u in enumerate(by_avg_guess[:5], 1):
        msg += f"{i}. <@{u['user_id']}> — `{u['avg_guess']:.1f}` {get_activity_text(u)}\n"
        
    return msg


# --- WEEKLY TASK ---
post_time = datetime.time(hour=2, minute=0, tzinfo=datetime.timezone.utc)


@tasks.loop(time=post_time)
async def weekly_leaderboard() -> None:
    if datetime.datetime.now(datetime.timezone.utc).weekday() != 0:
        return

    channel = bot.get_channel(DAILY_CHANNEL_ID)
    if isinstance(channel, discord.abc.Messageable):
        last_sunday_str = get_last_monday_cutoff()
        last_sunday_date = datetime.datetime.strptime(last_sunday_str, "%Y-%m-%d").date()
        prev_sunday_str = (last_sunday_date - datetime.timedelta(days=7)).strftime("%Y-%m-%d")

        stats_start = get_user_stats(before_date=prev_sunday_str)
        stats_end = get_user_stats(before_date=last_sunday_str)

        full_msg = generate_board_with_movement(stats_start, stats_end, full_board=True)

        for chunk in chunk_message(full_msg):
            await channel.send(chunk, allowed_mentions=discord.AllowedMentions.none())



# --- EVENTS ---
@bot.event
async def on_ready() -> None:
    if bot.user is not None:
        print(f"Logged in as {bot.user} (v{BOT_VERSION})")
    if not weekly_leaderboard.is_running():
        weekly_leaderboard.start()


@bot.event
async def on_reaction_add(reaction: discord.Reaction, user: Union[discord.User, discord.Member]) -> None:
    if user.bot:
        return

    msg_id = reaction.message.id

    if msg_id in recent_snapshots and str(reaction.emoji) == "🗺️":
        data = recent_snapshots[msg_id]

        if user.id == data["user_id"]:
            del recent_snapshots[msg_id]

            rank_snippet = generate_board_with_movement(
                data["before"], data["after"], target_user_id=data["user_id"], full_board=False
            )

            try:
                await user.send(f"Here are your Live Rank Updates for your recent MapTap score!\n\n{rank_snippet}")
            except discord.Forbidden:
                if isinstance(reaction.message.channel, discord.abc.Messageable):
                    await reaction.message.channel.send(
                        f"❌ {user.mention}, I tried to DM your Live Rank Updates, but your privacy settings blocked me!",
                        delete_after=10.0,
                    )


@bot.event
async def on_message(message: discord.Message) -> None:
    if bot.user is not None and message.author == bot.user:
        return

    parsed = parse_maptap_message(message.content)
    if parsed:
        score, perfect_100s, guess_sum, guesses_str = parsed
        user_id = message.author.id
        username = getattr(message.author, 'nick', None) or message.author.display_name
        msg_id = message.id
        date_played = message.created_at.strftime('%Y-%m-%d')

        stats_before = get_user_stats()

        try:
            c.execute(
                "INSERT INTO scores (message_id, user_id, username, score, perfect_100s, date_played, guess_sum, guesses) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (msg_id, user_id, username, score, perfect_100s, date_played, guess_sum, guesses_str)
            )
            c.execute("UPDATE scores SET username = ? WHERE user_id = ?", (username, user_id))
            conn.commit()

            stats_after = get_user_stats()

            await message.add_reaction('🗺️')

            if len(recent_snapshots) > 100:
                recent_snapshots.pop(next(iter(recent_snapshots)))

            recent_snapshots[message.id] = {
                'user_id': user_id,
                'before': stats_before,
                'after': stats_after
            }

        except sqlite3.IntegrityError:
            pass

    await bot.process_commands(message)


@bot.event
async def on_command_error(ctx: commands.Context, error: commands.CommandError) -> None:
    if isinstance(error, commands.CommandNotFound):
        return

    if isinstance(error, commands.CheckFailure):
        await ctx.send("❌ You do not have permission to use this command.")
        return

    if isinstance(error, (commands.BadArgument, commands.MissingRequiredArgument)):
        await ctx.send(f"❌ Invalid or missing argument. Check `{PREFIX}maphelp` for usage.")
        return

    original = getattr(error, "original", error)
    tb_text = "".join(traceback.format_exception(type(original), original, original.__traceback__))
    print(f"Unhandled error in command '{ctx.command}':\n{tb_text}", file=sys.stderr)

    try:
        await ctx.send("⚠️ An unexpected error occurred while running that command. The bot admins have been notified.")
    except Exception:
        pass

    await send_error_dm(f"Command: {PREFIX}{ctx.command} (user {ctx.author.id})", tb_text)


@bot.event
async def on_error(event_method: str, *args: Any, **kwargs: Any) -> None:
    tb_text = traceback.format_exc()
    print(f"Unhandled error in event '{event_method}':\n{tb_text}", file=sys.stderr)
    await send_error_dm(f"Event: {event_method}", tb_text)


# --- COMMANDS ---
@bot.command(name="maphelp")
async def maphelp(ctx: commands.Context, *, location: Optional[str] = None) -> None:
    help_text = f"""**🗺️ MapTap Tracker Commands 🗺️**
*Note: All commands are sent via Direct Message by default. Type `h` (here) after any command to display it in the channel (e.g., `{PREFIX}leaderboard h`)*

`{PREFIX}weeklyboard` - Shows the full board with everyone's rank movements since Monday.
`{PREFIX}leaderboard` - Shows the Top 5 players across all categories.
`{PREFIX}boardavg` - Shows everyone ranked by Average Guess Score.
`{PREFIX}boardhigh` - Shows the top 15 single-game scores.
`{PREFIX}boardtotal` - Shows everyone ranked by Total Overall Score.
`{PREFIX}boardperfect` - Shows everyone ranked by Most Perfect 100s.
`{PREFIX}rank` - Shows your personal rank and stats in every category.
`{PREFIX}export` - (Admins only) DMs you a `.csv` database file spreadsheet of all data.
`{PREFIX}sync [number]` - (Admins only) Scans channel history for old scores.
`{PREFIX}version` - (Admins only) Displays bot version and database info.
`{PREFIX}maphelp` - Displays this list of commands.

*Tip: After submitting a score, tap the bot's 🗺️ reaction to get your Live Rank Updates DM'd to you!*
"""
    await send_response(ctx, help_text, location)


@bot.command(name="version")
@is_bot_admin()
async def version_cmd(ctx: commands.Context, *, location: Optional[str] = None) -> None:
    c.execute("SELECT COUNT(*), COUNT(DISTINCT user_id) FROM scores")
    row = c.fetchone()
    total_scores = int(row[0] or 0) if row else 0
    total_players = int(row[1] or 0) if row else 0
    sqlite_ver = sqlite3.sqlite_version

    msg = (
        f"🗺️ **MapTap Tracker Status**\n"
        f"• **Bot Version:** `v{BOT_VERSION}`\n"
        f"• **SQLite Version:** `{sqlite_ver}`\n"
        f"• **Database:** `{os.path.basename(DB_FILE)}` ({total_scores} scores across {total_players} players)"
    )
    await send_response(ctx, msg, location)


@bot.command(name="export")
@is_bot_admin()
async def export_db(ctx: commands.Context) -> None:
    c.execute("SELECT message_id, user_id, username, score, perfect_100s, guess_sum, guesses, date_played FROM scores")
    rows = c.fetchall()

    if not rows:
        await ctx.send("The database is currently empty. Nothing to export!")
        return

    csv_buffer = io.StringIO()
    csv_writer = csv.writer(csv_buffer)

    csv_writer.writerow(['Message ID', 'User ID', 'Nickname', 'Final Score', 'Perfect 100s', 'Guess Sum', 'Guesses', 'Date Played'])
    csv_writer.writerows(rows)

    csv_buffer.seek(0)

    discord_file = discord.File(
        fp=io.BytesIO(csv_buffer.getvalue().encode("utf-8")),
        filename="maptap_database_export.csv",
    )

    try:
        await ctx.author.send(
            "Here is your requested full `.csv` spreadsheet export of the MapTap database structure:",
            file=discord_file,
        )
        if ctx.guild is not None:
            await ctx.send(
                f"📬 {ctx.author.mention}, the database spreadsheet has been securely exported and delivered to your DMs!"
            )
    except discord.Forbidden:
        await ctx.send(
            f"❌ {ctx.author.mention}, I tried to DM your file but your privacy settings blocked me. Please temporarily open your Direct Messages to allow this download."
        )


@bot.command(name="weeklyboard")
async def weeklyboard(ctx: commands.Context, *, location: Optional[str] = None) -> None:
    cutoff_date = get_last_monday_cutoff()
    stats_now = get_user_stats()
    stats_last_week = get_user_stats(before_date=cutoff_date)

    msg = generate_board_with_movement(stats_last_week, stats_now, full_board=True)
    await send_response(ctx, msg, location)


@bot.command(name="leaderboard")
async def leaderboard(ctx: commands.Context, *, location: Optional[str] = None) -> None:
    msg = generate_top_5_message()
    await send_response(ctx, msg, location)


@bot.command(name="boardavg")
async def boardavg(ctx: commands.Context, *, location: Optional[str] = None) -> None:
    stats = get_user_stats()
    if not stats:
        await send_response(ctx, "No scores yet!", location)
        return

    avg_eligible = [u for u in stats if u["games"] >= 5 and u["days_ago"] <= 30]
    avg_eligible.sort(key=lambda x: x["avg_guess"], reverse=True)

    msg = "🗺️ Leaderboard: Average Guess Score 🗺️ (Min 5 games, active last 30 days)\n\n"
    if not avg_eligible:
        msg += "*No players qualify yet.*\n"

    for i, u in enumerate(avg_eligible, 1):
        msg += f"{i}. <@{u['user_id']}> — `{u['avg_guess']:.1f}` {get_detailed_activity_text(u)}\n"

    await send_response(ctx, msg, location)

@bot.command(name="boardhigh")
async def boardhigh(ctx: commands.Context, *, location: Optional[str] = None) -> None:
    c.execute("""
        SELECT user_id, score, date_played
        FROM scores
        ORDER BY score DESC, date_played ASC
        LIMIT 15
    """)
    rows = c.fetchall()
    if not rows:
        await send_response(ctx, "No scores yet!", location)
        return

    msg = "🔥 Leaderboard: Highest Single-Game Scores 🔥\n\n"
    for i, (uid, best_score, date_played) in enumerate(rows, 1):
        msg += f"{i}. <@{uid}> — `{best_score}` *( {date_played} )*\n"

    await send_response(ctx, msg, location)

@bot.command(name="boardtotal")
async def boardtotal(ctx: commands.Context, *, location: Optional[str] = None) -> None:
    stats = get_user_stats()
    if not stats:
        await send_response(ctx, "No scores yet!", location)
        return

    stats.sort(key=lambda x: x["total_score"], reverse=True)
    msg = "🗺️ Leaderboard: Total Score 🗺️\n\n"
    for i, u in enumerate(stats, 1):
        msg += f"{i}. <@{u['user_id']}> — `{u['total_score']}` {get_detailed_activity_text(u)}\n"

    await send_response(ctx, msg, location)


@bot.command(name="boardperfect")
async def boardperfect(ctx: commands.Context, *, location: Optional[str] = None) -> None:
    stats = get_user_stats()
    if not stats:
        await send_response(ctx, "No scores yet!", location)
        return

    stats.sort(key=lambda x: x["perfects"], reverse=True)
    msg = "🗺️ Leaderboard: Perfect 100s 🗺️\n\n"
    for i, u in enumerate(stats, 1):
        msg += f"{i}. <@{u['user_id']}> — `{u['perfects']}` 💯 {get_detailed_activity_text(u)}\n"

    await send_response(ctx, msg, location)


@bot.command(name="rank")
async def rank(ctx: commands.Context, *, location: Optional[str] = None) -> None:
    stats = get_user_stats()
    if not stats:
        await send_response(ctx, "No scores yet!", location)
        return

    user_id = ctx.author.id
    avg_eligible = [u for u in stats if u["games"] >= 5 and u["days_ago"] <= 30]

    by_total = sorted(stats, key=lambda x: x["total_score"], reverse=True)
    by_avg_final = sorted(avg_eligible, key=lambda x: x["avg_final"], reverse=True)
    by_avg_guess = sorted(avg_eligible, key=lambda x: x["avg_guess"], reverse=True)
    by_perfects = sorted(stats, key=lambda x: x["perfects"], reverse=True)
    by_best = sorted(stats, key=lambda x: x["best_score"], reverse=True)

    def get_rank(sorted_list: List[Dict[str, Any]]) -> Tuple[Optional[int], Optional[Dict[str, Any]]]:
        for i, u in enumerate(sorted_list, 1):
            if u["user_id"] == user_id:
                return i, u
        return None, None

    rank_total, u_data = get_rank(by_total)

    if rank_total is None or u_data is None:
        await send_response(ctx, f"{ctx.author.mention}, you haven't recorded any MapTap scores yet!", location)
        return

    rank_avg_final, _ = get_rank(by_avg_final)
    rank_avg_guess, _ = get_rank(by_avg_guess)
    rank_perfects, _ = get_rank(by_perfects)
    rank_best, _ = get_rank(by_best)

    total_players = len(stats)
    total_eligible = len(avg_eligible)

    def format_avg_rank(rank_num: Optional[int], val: float) -> str:
        if rank_num is not None:
            return f"Rank #{rank_num} of {total_eligible} `({val:.1f})`"
        return f"*(Unranked - Need 5 games & active within 30 days. Currently at {u_data['games']} games)* `({val:.1f})`"

    msg = f"👤 <@{u_data['user_id']}>'s MapTap Profile {get_activity_text(u_data)}\n\n"
    msg += f"Total Score: Rank #{rank_total} of {total_players} `({u_data['total_score']} pts)`\n"
    msg += f"Avg Final Score: {format_avg_rank(rank_avg_final, u_data['avg_final'])}\n"
    msg += f"Avg Guess Score: {format_avg_rank(rank_avg_guess, u_data['avg_guess'])}\n"
    msg += f"Perfect 100s: Rank #{rank_perfects} of {total_players} `({u_data['perfects']} 💯)`\n"
    msg += f"Best Single Game: Rank #{rank_best} of {total_players} `({u_data['best_score']} pts)`\n"

    await send_response(ctx, msg, location)


@bot.command(name="sync")
@is_bot_admin()
async def sync_history(ctx, limit: int = 1000):
    await ctx.send(f"Scanning the last **{limit}** messages... This might take a moment.")
    added = 0
    updated = 0
    async for message in ctx.channel.history(limit=limit):
        if bot.user is not None and message.author == bot.user:
            continue

        parsed = parse_maptap_message(message.content)
        if parsed:
            score, perfect_100s, guess_sum, guesses_str = parsed
            user_id = message.author.id
            username = getattr(message.author, 'nick', None) or message.author.display_name
            msg_id = message.id
            date_played = message.created_at.strftime('%Y-%m-%d')

            try:
                c.execute(
                    "INSERT INTO scores (message_id, user_id, username, score, perfect_100s, date_played, guess_sum, guesses) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (msg_id, user_id, username, score, perfect_100s, date_played, guess_sum, guesses_str)
                )
                c.execute("UPDATE scores SET username = ? WHERE user_id = ?", (username, user_id))
                added += 1
            except sqlite3.IntegrityError:
                if guess_sum is not None:
                    c.execute(
                        "UPDATE scores SET guess_sum = ?, guesses = ?, perfect_100s = ? WHERE message_id = ? AND guess_sum IS NULL",
                        (guess_sum, guesses_str, perfect_100s, msg_id)
                    )
                    if c.rowcount > 0:
                        updated += 1

    conn.commit()
    await ctx.send(f"**Sync Complete!** Added **{added}** new scores and backfilled **{updated}** existing scores with guess data.")

if __name__ == "__main__":
    bot.run(TOKEN)
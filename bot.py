import discord
import sqlite3
import re
import datetime
import csv
import io
from discord.ext import commands, tasks

# --- CONFIGURATION ---
DAILY_CHANNEL_ID = 1501065284067397662

intents = discord.Intents.default()
intents.message_content = True
intents.reactions = True 
bot = commands.Bot(command_prefix='!', intents=intents)

conn = sqlite3.connect('maptap.db')
c = conn.cursor()
c.execute('''CREATE TABLE IF NOT EXISTS scores
             (message_id INTEGER PRIMARY KEY, user_id INTEGER, username TEXT, score INTEGER, perfect_100s INTEGER, date_played TEXT)''')
conn.commit()

recent_snapshots = {}


# --- HELPER FUNCTIONS ---
async def send_response(ctx, text, location_arg):
    """Handles routing the message to either a DM or the Channel, safely chunking and silencing pings."""
    chunks = []
    current_chunk = []
    current_length = 0
    
    for line in text.split('\n'):
        if current_length + len(line) + 1 > 1950: 
            chunks.append('\n'.join(current_chunk))
            current_chunk = [line]
            current_length = len(line) + 1
        else:
            current_chunk.append(line)
            current_length += len(line) + 1
            
    if current_chunk:
        chunks.append('\n'.join(current_chunk))

    if location_arg and location_arg.lower().strip() == "here":
        for chunk in chunks:
            await ctx.send(chunk, allowed_mentions=discord.AllowedMentions.none())
    else:
        try:
            for chunk in chunks:
                await ctx.author.send(chunk)
        except discord.Forbidden:
            await ctx.send(f"{ctx.author.mention} I couldn't DM you because your privacy settings restrict it! Here is your requested info:", 
                           allowed_mentions=discord.AllowedMentions(users=[ctx.author]))
            for chunk in chunks:
                await ctx.send(chunk, allowed_mentions=discord.AllowedMentions.none())

def get_last_monday_cutoff():
    """Calculates the date of the most recent Sunday to find what ranks were at exactly Monday 2:00 AM UTC."""
    now = datetime.datetime.now(datetime.timezone.utc)
    days_since_monday = now.weekday()
    most_recent_monday = now - datetime.timedelta(days=days_since_monday)
    most_recent_monday = most_recent_monday.replace(hour=2, minute=0, second=0, microsecond=0)
    
    if now < most_recent_monday:
        most_recent_monday -= datetime.timedelta(days=7)
        
    return (most_recent_monday - datetime.timedelta(days=1)).strftime('%Y-%m-%d')

def get_user_stats(before_date=None):
    if before_date:
        c.execute("""
            SELECT user_id, username, SUM(score), AVG(score), SUM(perfect_100s), COUNT(score), MAX(date_played)
            FROM scores 
            WHERE date_played <= ?
            GROUP BY user_id
        """, (before_date,))
    else:
        c.execute("""
            SELECT user_id, username, SUM(score), AVG(score), SUM(perfect_100s), COUNT(score), MAX(date_played)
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

        stats.append({
            'user_id': r[0],
            'username': r[1],
            'total_score': r[2],
            'avg_final': r[3],
            'avg_guess': r[3] / 10,  
            'perfects': r[4] or 0,
            'games': r[5],
            'days_ago': days_ago
        })
    return stats

def get_activity_text(u):
    days_str = "today" if u['days_ago'] == 0 else f"{u['days_ago']} days ago"
    return f"*( {u['games']} games, played {days_str} )*"

def generate_board_with_movement(stats_before, stats_after, target_user_id=None, full_board=False):
    def parse_ranks(stats):
        avg_eligible = [u for u in stats if u['games'] >= 5 and u['days_ago'] <= 30]
        by_total = sorted(stats, key=lambda x: x['total_score'], reverse=True)
        by_avg_final = sorted(avg_eligible, key=lambda x: x['avg_final'], reverse=True)
        by_avg_guess = sorted(avg_eligible, key=lambda x: x['avg_guess'], reverse=True)
        by_perfects = sorted(stats, key=lambda x: x['perfects'], reverse=True)
        
        return {
            'total': by_total,
            'avg_final': by_avg_final,
            'avg_guess': by_avg_guess,
            'perfects': by_perfects
        }

    old_data = parse_ranks(stats_before)
    new_data = parse_ranks(stats_after)
    
    if full_board:
        output_lines = ["🗺️ **Weekly MapTap Leaderboard** 🗺️", "🔗 Play today's map at <https://maptap.gg>\n"]
    else:
        output_lines = ["📈 Live Rank Updates 📈\n"]
    
    categories = [
        ("🏆 Highest Total Score", "total", "total_score", False),
        ("📊 Best Average Final Score (Min 5 games, active last 30 days)", "avg_final", "avg_final", True),
        ("🎯 Best Average Guess Score (Min 5 games, active last 30 days)", "avg_guess", "avg_guess", True),
        ("💯 Most Perfect 100s", "perfects", "perfects", False)
    ]
    
    def get_idx(uid, lst):
        for idx, user in enumerate(lst):
            if user['user_id'] == uid: return idx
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
            u_old_idx = get_idx(u['user_id'], old_list)
            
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
            
            line = f"{i+1}. <@{u['user_id']}> — `{val_str}`{emoji}{activity}"
            output_lines.append(line)
        
        output_lines.append("") 
                
    return "\n".join(output_lines).strip()

def generate_top_5_message():
    stats = get_user_stats()
    if not stats: return "No MapTap scores recorded yet!"
    avg_eligible = [u for u in stats if u['games'] >= 5 and u['days_ago'] <= 30]

    by_total = sorted(stats, key=lambda x: x['total_score'], reverse=True)
    by_avg_final = sorted(avg_eligible, key=lambda x: x['avg_final'], reverse=True)
    by_avg_guess = sorted(avg_eligible, key=lambda x: x['avg_guess'], reverse=True)
    by_perfects = sorted(stats, key=lambda x: x['perfects'], reverse=True)

    msg = "🗺️ MapTap Top 5 Leaderboards 🗺️\n"
    msg += "🔗 Play today's map at <https://maptap.gg>\n\n"
    
    msg += "🏆 Highest Total Score\n"
    for i, u in enumerate(by_total[:5], 1): msg += f"{i}. <@{u['user_id']}> — `{u['total_score']}` {get_activity_text(u)}\n"
        
    msg += "\n📊 Best Average Final Score (Min 5 games, active last 30 days)\n"
    if not by_avg_final: msg += "*No players qualify yet.*\n"
    for i, u in enumerate(by_avg_final[:5], 1): msg += f"{i}. <@{u['user_id']}> — `{u['avg_final']:.1f}` {get_activity_text(u)}\n"
        
    msg += "\n🎯 Best Average Guess Score (Min 5 games, active last 30 days)\n"
    if not by_avg_guess: msg += "*No players qualify yet.*\n"
    for i, u in enumerate(by_avg_guess[:5], 1): msg += f"{i}. <@{u['user_id']}> — `{u['avg_guess']:.1f}` {get_activity_text(u)}\n"
        
    msg += "\n💯 Most Perfect 100s\n"
    for i, u in enumerate(by_perfects[:5], 1): msg += f"{i}. <@{u['user_id']}> — `{u['perfects']}` {get_activity_text(u)}\n"

    return msg


# --- WEEKLY TASK ---
post_time = datetime.time(hour=2, minute=0, tzinfo=datetime.timezone.utc)

@tasks.loop(time=post_time)
async def weekly_leaderboard():
    if datetime.datetime.now(datetime.timezone.utc).weekday() != 0:
        return
        
    channel = bot.get_channel(DAILY_CHANNEL_ID)
    if channel:
        last_sunday_str = get_last_monday_cutoff()
        last_sunday_date = datetime.datetime.strptime(last_sunday_str, '%Y-%m-%d').date()
        prev_sunday_str = (last_sunday_date - datetime.timedelta(days=7)).strftime('%Y-%m-%d')
        
        stats_start = get_user_stats(before_date=prev_sunday_str)
        stats_end = get_user_stats(before_date=last_sunday_str)
        
        full_msg = generate_board_with_movement(stats_start, stats_end, full_board=True)
        
        chunks = []
        current_chunk = []
        current_length = 0
        for line in full_msg.split('\n'):
            if current_length + len(line) + 1 > 1950:
                chunks.append('\n'.join(current_chunk))
                current_chunk = [line]
                current_length = len(line) + 1
            else:
                current_chunk.append(line)
                current_length += len(line) + 1
        if current_chunk:
            chunks.append('\n'.join(current_chunk))
            
        for chunk in chunks:
            await channel.send(chunk, allowed_mentions=discord.AllowedMentions.none())

@weekly_leaderboard.before_loop
async def before_weekly_leaderboard():
    await bot.wait_until_ready()


# --- EVENTS ---
@bot.event
async def on_ready():
    print(f'Logged in as {bot.user}')
    if not weekly_leaderboard.is_running():
        weekly_leaderboard.start()

@bot.event
async def on_reaction_add(reaction, user):
    if user.bot: return
        
    msg_id = reaction.message.id
    
    if msg_id in recent_snapshots and str(reaction.emoji) == '🗺️':
        data = recent_snapshots[msg_id]
        
        if user.id == data['user_id']:
            del recent_snapshots[msg_id]
            
            rank_snippet = generate_board_with_movement(data['before'], data['after'], target_user_id=data['user_id'], full_board=False)
            
            try:
                await user.send(f"Here are your Live Rank Updates for your recent MapTap score!\n\n{rank_snippet}")
            except discord.Forbidden:
                await reaction.message.channel.send(
                    f"❌ {user.mention}, I tried to DM your Live Rank Updates, but your privacy settings blocked me!", 
                    delete_after=10.0
                )

@bot.event
async def on_message(message):
    if message.author == bot.user: return

    if "maptap.gg" in message.content and "Final score:" in message.content:
        match = re.search(r'Final score:\s*(\d+)', message.content)
        if match:
            score = int(match.group(1))
            user_id = message.author.id
            username = getattr(message.author, 'nick', None) or message.author.display_name
            msg_id = message.id
            date_played = message.created_at.strftime('%Y-%m-%d')
            
            prefix = message.content.split("Final score:")[0]
            guesses = re.findall(r'\b\d+\b', prefix)
            perfect_100s = guesses.count("100")
            
            stats_before = get_user_stats()
            
            try:
                c.execute("INSERT INTO scores (message_id, user_id, username, score, perfect_100s, date_played) VALUES (?, ?, ?, ?, ?, ?)", 
                          (msg_id, user_id, username, score, perfect_100s, date_played))
                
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


# --- COMMANDS ---
@bot.command(name="maphelp")
async def maphelp(ctx, *, location: str = None):
    help_text = """**🗺️ MapTap Tracker Commands 🗺️**
*Note: All commands are sent via Direct Message by default. Type `here` after any command to display it in the channel (e.g., `!leaderboard here`)*

`!weeklyboard` - Shows the full board with everyone's rank movements since Monday.
`!leaderboard` - Shows the Top 5 players across all categories.
`!boardavg` - Shows everyone ranked by Average Guess Score.
`!boardtotal` - Shows everyone ranked by Total Overall Score.
`!boardperfect` - Shows everyone ranked by Most Perfect 100s.
`!rank` - Shows your personal rank and stats in every category.
`!export` - (Admins only) DMs you a `.csv` database file spreadsheet of all data.
`!sync [number]` - (Admins only) Scans channel history for old scores.
`!maphelp` - Displays this list of commands.

*Tip: After submitting a score, tap the bot's 🗺️ reaction to get your Live Rank Updates DM'd to you!*
"""
    await send_response(ctx, help_text, location)

@bot.command(name="export")
@commands.has_permissions(administrator=True)
async def export_db(ctx):
    c.execute("SELECT message_id, user_id, username, score, perfect_100s, date_played FROM scores")
    rows = c.fetchall()
    
    if not rows:
        return await ctx.send("The database is currently empty. Nothing to export!")
        
    csv_buffer = io.StringIO()
    csv_writer = csv.writer(csv_buffer)
    
    csv_writer.writerow(['Message ID', 'User ID', 'Nickname', 'Final Score', 'Perfect 100s', 'Date Played'])
    csv_writer.writerows(rows)
    
    csv_buffer.seek(0)
    
    discord_file = discord.File(fp=io.BytesIO(csv_buffer.getvalue().encode('utf-8')), filename="maptap_database_export.csv")
    
    try:
        await ctx.author.send("Here is your requested full `.csv` spreadsheet export of the MapTap database structure:", file=discord_file)
        await ctx.send(f"📬 {ctx.author.mention}, the database spreadsheet has been securely exported and delivered to your DMs!")
    except discord.Forbidden:
        await ctx.send(f"❌ {ctx.author.mention}, I tried to DM your file but your privacy settings blocked me. Please temporarily open your Direct Messages to allow this download.")

@bot.command(name="weeklyboard")
async def weeklyboard(ctx, *, location: str = None):
    cutoff_date = get_last_monday_cutoff()
    stats_now = get_user_stats()
    stats_last_week = get_user_stats(before_date=cutoff_date)
    
    msg = generate_board_with_movement(stats_last_week, stats_now, full_board=True)
    await send_response(ctx, msg, location)

@bot.command(name="leaderboard")
async def leaderboard(ctx, *, location: str = None):
    msg = generate_top_5_message()
    await send_response(ctx, msg, location)

@bot.command(name="boardavg")
async def boardavg(ctx, *, location: str = None):
    stats = get_user_stats()
    if not stats: 
        return await send_response(ctx, "No scores yet!", location)
    
    avg_eligible = [u for u in stats if u['games'] >= 5 and u['days_ago'] <= 30]
    avg_eligible.sort(key=lambda x: x['avg_guess'], reverse=True)
    
    msg = "🗺️ Leaderboard: Average Guess Score 🗺️ (Min 5 games, active last 30 days)\n\n"
    if not avg_eligible: msg += "*No players qualify yet.*\n"
    
    for i, u in enumerate(avg_eligible, 1):
        msg += f"{i}. <@{u['user_id']}> — `{u['avg_guess']:.1f}` {get_activity_text(u)}\n"
        
    await send_response(ctx, msg, location)

@bot.command(name="boardtotal")
async def boardtotal(ctx, *, location: str = None):
    stats = get_user_stats()
    if not stats: 
        return await send_response(ctx, "No scores yet!", location)
    
    stats.sort(key=lambda x: x['total_score'], reverse=True)
    msg = "🗺️ Leaderboard: Total Score 🗺️\n\n"
    for i, u in enumerate(stats, 1):
        msg += f"{i}. <@{u['user_id']}> — `{u['total_score']}` {get_activity_text(u)}\n"
        
    await send_response(ctx, msg, location)

@bot.command(name="boardperfect")
async def boardperfect(ctx, *, location: str = None):
    stats = get_user_stats()
    if not stats: 
        return await send_response(ctx, "No scores yet!", location)
    
    stats.sort(key=lambda x: x['perfects'], reverse=True)
    msg = "🗺️ Leaderboard: Perfect 100s 🗺️\n\n"
    for i, u in enumerate(stats, 1):
        msg += f"{i}. <@{u['user_id']}> — `{u['perfects']}` 💯 {get_activity_text(u)}\n"
        
    await send_response(ctx, msg, location)

@bot.command(name="rank")
async def rank(ctx, *, location: str = None):
    stats = get_user_stats()
    if not stats: 
        return await send_response(ctx, "No scores yet!", location)
    
    user_id = ctx.author.id
    avg_eligible = [u for u in stats if u['games'] >= 5 and u['days_ago'] <= 30]
    
    by_total = sorted(stats, key=lambda x: x['total_score'], reverse=True)
    by_avg_final = sorted(avg_eligible, key=lambda x: x['avg_final'], reverse=True)
    by_avg_guess = sorted(avg_eligible, key=lambda x: x['avg_guess'], reverse=True)
    by_perfects = sorted(stats, key=lambda x: x['perfects'], reverse=True)
    
    def get_rank(sorted_list):
        for i, u in enumerate(sorted_list, 1):
            if u['user_id'] == user_id: return i, u
        return None, None
        
    rank_total, u_data = get_rank(by_total)
    
    if not rank_total:
        return await send_response(ctx, f"{ctx.author.mention}, you haven't recorded any MapTap scores yet!", location)
        
    rank_avg_final, _ = get_rank(by_avg_final)
    rank_avg_guess, _ = get_rank(by_avg_guess)
    rank_perfects, _ = get_rank(by_perfects)
    
    total_players = len(stats)
    total_eligible = len(avg_eligible)
    
    def format_avg_rank(rank, val):
        if rank:
            return f"Rank #{rank} of {total_eligible} `({val:.1f})`"
        else:
            return f"*(Unranked - Need 5 games & active within 30 days. Currently at {u_data['games']} games)* `({val:.1f})`"
    
    msg = f"👤 <@{u_data['user_id']}>'s MapTap Profile {get_activity_text(u_data)}\n\n"
    msg += f"Total Score: Rank #{rank_total} of {total_players} `({u_data['total_score']} pts)`\n"
    msg += f"Avg Final Score: {format_avg_rank(rank_avg_final, u_data['avg_final'])}\n"
    msg += f"Avg Guess Score: {format_avg_rank(rank_avg_guess, u_data['avg_guess'])}\n"
    msg += f"Perfect 100s: Rank #{rank_perfects} of {total_players} `({u_data['perfects']} 💯)`\n"
    
    await send_response(ctx, msg, location)

@bot.command(name="sync")
@commands.has_permissions(administrator=True)
async def sync_history(ctx, limit: int = 1000):
    await ctx.send(f"Scanning the last **{limit}** messages... This might take a moment.")
    count = 0
    async for message in ctx.channel.history(limit=limit):
        if message.author == bot.user: continue
            
        if "maptap.gg" in message.content and "Final score:" in message.content:
            match = re.search(r'Final score:\s*(\d+)', message.content)
            if match:
                score = int(match.group(1))
                user_id = message.author.id
                username = getattr(message.author, 'nick', None) or message.author.display_name
                msg_id = message.id
                date_played = message.created_at.strftime('%Y-%m-%d')
                
                prefix = message.content.split("Final score:")[0]
                guesses = re.findall(r'\b\d+\b', prefix)
                perfect_100s = guesses.count("100")
                
                try:
                    c.execute("INSERT INTO scores (message_id, user_id, username, score, perfect_100s, date_played) VALUES (?, ?, ?, ?, ?, ?)", 
                              (msg_id, user_id, username, score, perfect_100s, date_played))
                    
                    c.execute("UPDATE scores SET username = ? WHERE user_id = ?", (username, user_id))
                    count += 1
                except sqlite3.IntegrityError:
                    pass 

    conn.commit()
    await ctx.send(f"**Sync Complete!** Found and saved **{count}** MapTap scores.")

bot.run('MTUxODc5MDMzNzUsfgisjdfg;lksdjfg;lskdfjg;sl')

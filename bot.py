import os
import asyncio
import logging
import random
import io
import discord
import aiohttp
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv
import yt_dlp
import spotipy
from spotipy.oauth2 import SpotifyClientCredentials
from keep_alive import keep_alive

# ==========================================
# 1. SETUP & CONFIGURATION
# ==========================================
load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
SPOTIFY_CLIENT_ID = os.getenv("SPOTIFY_CLIENT_ID")
SPOTIFY_CLIENT_SECRET = os.getenv("SPOTIFY_CLIENT_SECRET")

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

sp = None
if SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET:
    sp = spotipy.Spotify(auth_manager=SpotifyClientCredentials(
        client_id=SPOTIFY_CLIENT_ID,
        client_secret=SPOTIFY_CLIENT_SECRET
    ))

YTDL_OPTIONS = {
    'format': 'bestaudio/best', 
    'noplaylist': True, 
    'quiet': True, 
    'default_search': 'ytsearch',
    'extractor_args': {'youtube': {'player_client': ['android', 'web']}},
    'force-ipv4': True,
    'cachedir': False
}
FFMPEG_OPTIONS = {'before_options': '-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5', 'options': '-vn'}
ytdl = yt_dlp.YoutubeDL(YTDL_OPTIONS)

def format_duration(seconds: int) -> str:
    if not seconds: return "00:00"
    m, s = divmod(seconds, 60)
    h, m = divmod(m, 60)
    if h > 0: return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"

# ==========================================
# 2. IMAGE GENERATION (THE CUSTOM CARD)
# ==========================================
async def generate_music_card(thumbnail_url, title, author, duration_str):
    async with aiohttp.ClientSession() as session:
        async with session.get(thumbnail_url) as resp:
            if resp.status != 200:
                return None
            image_data = await resp.read()

    img = Image.open(io.BytesIO(image_data)).convert("RGBA")
    img = img.resize((800, 250))
    # Removed blur to speed up load time and show clear image
    
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 140))
    img = Image.alpha_composite(img, overlay)
    draw = ImageDraw.Draw(img)

    try:
        font_title = ImageFont.truetype("font.ttf", 40)
        font_small = ImageFont.truetype("font.ttf", 20)
    except IOError:
        font_title = ImageFont.load_default()
        font_small = ImageFont.load_default()

    draw.text((400, 70), author, fill=(200, 200, 200, 255), font=font_small, anchor="mm")
    draw.text((400, 115), title[:30] + ("..." if len(title) > 30 else ""), fill=(255, 255, 255, 255), font=font_title, anchor="mm")
    draw.text((400, 155), "Playing Source : Youtube", fill=(150, 150, 150, 255), font=font_small, anchor="mm")

    bar_x_start = 150
    bar_x_end = 650
    bar_y = 210
    
    draw.line((bar_x_start, bar_y, bar_x_end, bar_y), fill=(100, 100, 100, 255), width=4)
    current_x = bar_x_start + 25 
    draw.line((bar_x_start, bar_y, current_x, bar_y), fill=(255, 255, 255, 255), width=4)
    draw.ellipse((current_x - 6, bar_y - 6, current_x + 6, bar_y + 6), fill=(255, 255, 255, 255))

    draw.text((bar_x_start - 10, bar_y), "00:00", fill=(200, 200, 200, 255), font=font_small, anchor="rm")
    draw.text((bar_x_end + 10, bar_y), duration_str, fill=(200, 200, 200, 255), font=font_small, anchor="lm")

    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    buffer.seek(0)
    return discord.File(buffer, filename="music_card.png")

# ==========================================
# 3. DARK THEME UI BUTTONS
# ==========================================
class PremiumUI(discord.ui.View):
    def __init__(self, bot, guild_id):
        super().__init__(timeout=None)
        self.bot = bot
        self.guild_id = guild_id

    @discord.ui.button(emoji="🔁", style=discord.ButtonStyle.secondary, row=0)
    async def btn_loop(self, interaction: discord.Interaction, button: discord.ui.Button):
        mode = self.bot.loop_mode.get(self.guild_id, 0)
        new_mode = 2 if mode != 2 else 0
        self.bot.loop_mode[self.guild_id] = new_mode
        msg = "🔁 **Queue Loop Enabled**" if new_mode == 2 else "🔁 **Loop Disabled**"
        await interaction.response.send_message(msg, ephemeral=True)

    @discord.ui.button(emoji="⏪", style=discord.ButtonStyle.secondary, row=0)
    async def btn_rewind(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("⏪ Rewind feature coming soon (requires FFmpeg seek support).", ephemeral=True)

    @discord.ui.button(emoji="▶️", style=discord.ButtonStyle.secondary, row=0)
    async def btn_playpause(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = interaction.guild.voice_client
        if vc and vc.is_playing(): 
            vc.pause()
            await interaction.response.send_message("⏸️ **Paused**", ephemeral=True)
        elif vc and vc.is_paused(): 
            vc.resume()
            await interaction.response.send_message("▶️ **Resumed**", ephemeral=True)
        else:
            await interaction.response.defer()

    @discord.ui.button(emoji="⏩", style=discord.ButtonStyle.secondary, row=0)
    async def btn_skip(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = interaction.guild.voice_client
        if vc and vc.is_playing(): 
            vc.stop()
            await interaction.response.send_message("⏩ **Skipped**", ephemeral=True)
        else:
            await interaction.response.defer()

    @discord.ui.button(emoji="⏹️", style=discord.ButtonStyle.secondary, row=0)
    async def btn_stop(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = interaction.guild.voice_client
        if vc: 
            self.bot.queues[self.guild_id].clear()
            self.bot.loop_mode[self.guild_id] = 0
            await vc.disconnect()
            await interaction.response.send_message("⏹️ **Stopped and Disconnected**", ephemeral=True)
        else:
            await interaction.response.defer()

    @discord.ui.button(emoji="🔂", style=discord.ButtonStyle.secondary, row=1)
    async def btn_loop_track(self, interaction: discord.Interaction, button: discord.ui.Button):
        mode = self.bot.loop_mode.get(self.guild_id, 0)
        new_mode = 1 if mode != 1 else 0
        self.bot.loop_mode[self.guild_id] = new_mode
        msg = "🔂 **Track Loop Enabled**" if new_mode == 1 else "🔂 **Loop Disabled**"
        await interaction.response.send_message(msg, ephemeral=True)

    @discord.ui.button(emoji="🔄", style=discord.ButtonStyle.secondary, row=1)
    async def btn_refresh(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("🔄 **Player Refreshed**", ephemeral=True)

    @discord.ui.button(emoji="🔀", style=discord.ButtonStyle.secondary, row=1)
    async def btn_shuffle(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.guild_id in self.bot.queues and len(self.bot.queues[self.guild_id]) > 1:
            random.shuffle(self.bot.queues[self.guild_id])
            await interaction.response.send_message("🔀 **Queue Shuffled**", ephemeral=True)
        else:
            await interaction.response.send_message("❌ **Not enough songs to shuffle.**", ephemeral=True)

    @discord.ui.button(emoji="❤️", label="Anand Fav", style=discord.ButtonStyle.danger, row=1)
    async def btn_fav(self, interaction: discord.Interaction, button: discord.ui.Button):
        import os, json
        owner_id = int(os.getenv('OWNER_ID', 0))
        if interaction.user.id != owner_id:
            return await interaction.response.send_message("❌ **Ye button sirf Bot Owner (Anand) ke liye hai!**", ephemeral=True)
            
        current_info = self.bot.current_song_info.get(self.guild_id)
        if not current_info:
            return await interaction.response.send_message("❌ **Koi gaana nahi chal raha.**", ephemeral=True)
            
        fav_file = "anand_fav.json"
        fav_songs = []
        if os.path.exists(fav_file):
            with open(fav_file, "r") as f:
                try: fav_songs = json.load(f)
                except: pass
                
        song_query = f"{current_info['title']} {current_info['author']} audio"
        if song_query not in fav_songs:
            fav_songs.append(song_query)
            with open(fav_file, "w") as f:
                json.dump(fav_songs, f)
            await interaction.response.send_message(f"❤️ **'{current_info['title']}' added to Anand's Fav Playlist!**", ephemeral=True)
        else:
            await interaction.response.send_message("⚠️ **Ye gaana pehle se hi fav playlist me hai!**", ephemeral=True)

# ==========================================
# 4. BOT LOGIC & SETUP
# ==========================================
AUTOPLAY_SONGS = [
    # Bollywood & Hindi
    "Tum Hi Ho Arijit Singh audio", "Channa Mereya Arijit Singh audio", 
    "Kabira Yeh Jawaani Hai Deewani audio", "Khairiyat Chhichhore audio",
    "Shayad Love Aaj Kal audio", "Raabta Arijit Singh audio",
    "Tera Ban Jaunga Kabir Singh audio", "Kal Ho Naa Ho title track audio",
    "Kun Faya Kun Rockstar audio", "Zara Zara Bombay Theme audio",
    # Punjabi
    "Excuses AP Dhillon audio", "Brown Munde AP Dhillon audio",
    "G.O.A.T Diljit Dosanjh audio", "Lover Diljit Dosanjh audio",
    "We Rollin Shubh audio", "No Love Shubh audio",
    "295 Sidhu Moose Wala audio", "Same Beef Sidhu Moose Wala audio",
    # Haryanvi
    "52 Gaj Ka Daman audio", "Gypsy Pranjal Dahiya audio",
    "Bahu Kale Ki audio", "Kala Chashma audio",
    # 90s Bollywood
    "Dheere Dheere Se Meri Zindagi audio", "Chura Ke Dil Mera audio",
    "Tujhe Dekha Toh Ye Jaana Sanam audio", "Kuch Kuch Hota Hai title track audio",
    "Ek Ladki Ko Dekha Toh Aisa Laga audio", "Pehla Nasha audio",
    # Hollywood
    "Shape of You Ed Sheeran audio", "Blinding Lights The Weeknd audio",
    "Starboy The Weeknd audio", "Levitating Dua Lipa audio",
    "Despacito audio", "Believer Imagine Dragons audio",
    "Perfect Ed Sheeran audio", "Let Me Down Slowly audio"
]

class PremiumMusicBot(commands.Bot):
    def __init__(self):
        # INTENTS FIXED HERE
        intents = discord.Intents.default()
        intents.message_content = True 
        super().__init__(command_prefix="!", intents=intents)
        self.queues = {}
        self.stay_247 = {} # 24/7 System restored
        self.autoplay = {} # Autoplay system
        self.loop_mode = {} # 0: Off, 1: Track, 2: Queue
        self.volumes = {} 
        self.filters = {} 
        self.current_song_info = {} # To store currently playing song data


    async def on_ready(self):
        logging.info(f"Logged in as {self.user} | Premium Bot Online!")
        await self.change_presence(activity=discord.Activity(type=discord.ActivityType.listening, name="/play | 24/7 Active"))
        try:
            synced = await self.tree.sync()
            logging.info(f"Auto-synced {len(synced)} commands.")
        except Exception as e:
            logging.error(f"Failed to auto-sync commands: {e}")

    async def on_voice_state_update(self, member, before, after):
        # Auto-leave logic for 24/7 mode
        if before.channel is not None and not member.bot:
            vc = member.guild.voice_client
            if vc and len(vc.channel.members) == 1:
                if not self.stay_247.get(member.guild.id, False):
                    await asyncio.sleep(60)
                    if vc and len(vc.channel.members) == 1:
                        await vc.disconnect()

bot = PremiumMusicBot()

async def play_next(guild_id, interaction: discord.Interaction):
    vc = interaction.guild.voice_client
    if not vc: return

    if not bot.queues.get(guild_id):
        if bot.autoplay.get(guild_id, False):
            bot.queues[guild_id] = [random.choice(AUTOPLAY_SONGS)]
        else:
            return

    query = bot.queues[guild_id].pop(0)
    
    try:
        loop = asyncio.get_event_loop()
        data = await loop.run_in_executor(None, lambda: ytdl.extract_info(query, download=False))
        if 'entries' in data: data = data['entries'][0]

        # Base options
        ffmpeg_opts = FFMPEG_OPTIONS.copy()
        
        # Apply Filters
        current_filter = bot.filters.get(guild_id, None)
        if current_filter == "bassboost":
            ffmpeg_opts['options'] = '-vn -af bass=g=20'
        elif current_filter == "nightcore":
            ffmpeg_opts['options'] = '-vn -af asetrate=44100*1.25,aresample=44100'
        elif current_filter == "vaporwave":
            ffmpeg_opts['options'] = '-vn -af asetrate=44100*0.8,aresample=44100'
        elif current_filter == "8d":
            ffmpeg_opts['options'] = '-vn -af apulsator=hz=0.09'
        else:
            ffmpeg_opts['options'] = '-vn'

        source = discord.FFmpegPCMAudio(data['url'], **ffmpeg_opts)
        
        # Apply Volume
        volume = bot.volumes.get(guild_id, 1.0)
        source = discord.PCMVolumeTransformer(source, volume=volume)

        # Handle Looping
        l_mode = bot.loop_mode.get(guild_id, 0)
        if l_mode == 1: # Loop Track
            bot.queues[guild_id].insert(0, query)
        elif l_mode == 2: # Loop Queue
            bot.queues[guild_id].append(query)

        vc.play(source, after=lambda e: bot.loop.create_task(play_next(guild_id, interaction)))

        title = data.get('title', 'Unknown Title')
        author = data.get('uploader', 'Unknown Artist')
        duration_str = format_duration(data.get('duration', 0))
        thumbnail = data.get('thumbnail')
            
        # Store for /nowplaying
        bot.current_song_info[guild_id] = {
            'title': title, 'author': author, 'duration': duration_str, 
            'thumbnail': thumbnail, 'url': data.get('webpage_url')
        }

        embed = discord.Embed(color=0x181818)
        short_title = title[:45] + ("..." if len(title) > 45 else "")
        embed.add_field(name="💿 Now Playing", value=f"[{short_title}]({data.get('webpage_url')})", inline=True)
        embed.add_field(name="🔴 Author", value=author, inline=True)
        embed.add_field(name="⏱️ Duration", value=duration_str, inline=True)
        
        card_file = await generate_music_card(thumbnail, title, author, duration_str)
        if card_file:
            embed.set_image(url=f"attachment://{card_file.filename}")
        
        embed.set_footer(text=f"Requested by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        await interaction.channel.send(embed=embed, file=card_file, view=PremiumUI(bot, guild_id))

    except Exception as e:
        logging.error(f"Error: {e}")
        await play_next(guild_id, interaction)

# ==========================================
# 5. SLASH COMMANDS
# ==========================================
@bot.tree.command(name="play", description="Play a song with premium UI")
async def play(interaction: discord.Interaction, query: str):
    await interaction.response.defer()
    if not interaction.user.voice: return await interaction.followup.send("❌ Join VC first!")
    
    vc = interaction.guild.voice_client
    if not vc: vc = await interaction.user.voice.channel.connect()

    guild_id = interaction.guild.id
    if guild_id not in bot.queues: bot.queues[guild_id] = []
    
    search_query = query
    
    # 🔴 SPOTIFY CHECK SYSTEM 🔴
    if "spotify.com" in query:
        if not sp:
            return await interaction.followup.send("❌ **Error:** Spotify API load nahi hui! Apni .env file check karo.")
        try:
            if "track" in query:
                track = sp.track(query)
                search_query = f"{track['name']} {track['artists'][0]['name']} audio"
            elif "playlist" in query:
                tracks = sp.playlist_items(query, limit=10)['items']
                for item in tracks:
                    t_name = f"{item['track']['name']} {item['track']['artists'][0]['name']} audio"
                    bot.queues[guild_id].append(t_name)
                
                await interaction.followup.send(f"✅ Added {len(tracks)} Spotify tracks.")
                if not vc.is_playing(): await play_next(guild_id, interaction)
                return
            else:
                return await interaction.followup.send("❌ **Error:** Bot abhi sirf Spotify Track ya Playlist support karta hai, Album nahi.")
        except Exception as e:
            return await interaction.followup.send(f"❌ **Spotify Error:** {e}")

    # Agar spotify nahi hai ya query convert ho gayi hai
    bot.queues[guild_id].append(search_query)
    
    if not vc.is_playing():
        try:
            await interaction.delete_original_response()
        except:
            pass
        await play_next(guild_id, interaction)
    else:
        await interaction.followup.send("📝 Added to queue.")

@bot.tree.command(name="247", description="Toggle 24/7 VC mode")
async def toggle_247(interaction: discord.Interaction):
    # Ye line error ko roki gi 3 second aage ka time dekar
    await interaction.response.defer() 
    
    guild_id = interaction.guild.id
    current_status = bot.stay_247.get(guild_id, False)
    bot.stay_247[guild_id] = not current_status
    
    if bot.stay_247[guild_id]:
        if interaction.user.voice and not interaction.guild.voice_client:
            await interaction.user.voice.channel.connect()
        await interaction.followup.send("🟢 **24/7 Mode Enabled!**") 
    else:
        await interaction.followup.send("🔴 **24/7 Mode Disabled!**")

@bot.tree.command(name="autoplay", description="Toggle auto-playing random songs")
async def toggle_autoplay(interaction: discord.Interaction):
    guild_id = interaction.guild.id
    current = bot.autoplay.get(guild_id, False)
    bot.autoplay[guild_id] = not current
    
    if bot.autoplay[guild_id]:
        await interaction.response.send_message("♾️ **Autoplay Enabled!** (Bollywood, Punjabi, Haryanvi, 90s, Hollywood)")
        vc = interaction.guild.voice_client
        if vc and not vc.is_playing() and not bot.queues.get(guild_id):
            await play_next(guild_id, interaction)
    else:
        await interaction.response.send_message("🛑 **Autoplay Disabled!**")

@bot.tree.command(name="stop", description="Stop music and disconnect")
async def stop(interaction: discord.Interaction):
    vc = interaction.guild.voice_client
    if vc:
        bot.queues[interaction.guild.id] = []
        await vc.disconnect()
        await interaction.response.send_message("⏹️ Disconnected and cleared queue.")
    else:
        await interaction.response.send_message("I am not in a voice channel.", ephemeral=True)

@bot.tree.command(name="ping", description="Check bot latency")
async def ping(interaction: discord.Interaction):
    latency = round(bot.latency * 1000)
    await interaction.response.send_message(f"🏓 Pong! Latency: **{latency}ms**")

@bot.tree.command(name="queue", description="Show upcoming songs in the queue")
async def show_queue(interaction: discord.Interaction):
    guild_id = interaction.guild.id
    if guild_id not in bot.queues or not bot.queues[guild_id]:
        return await interaction.response.send_message("The queue is empty.", ephemeral=True)
    
    q_list = bot.queues[guild_id][:10]
    q_str = "\n".join([f"{i+1}. {song}" for i, song in enumerate(q_list)])
    if len(bot.queues[guild_id]) > 10:
        q_str += f"\n\n...and {len(bot.queues[guild_id]) - 10} more."
        
    embed = discord.Embed(title="📜 Current Queue", description=q_str, color=0x181818)
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="skip", description="Skip the current song")
async def skip_cmd(interaction: discord.Interaction):
    vc = interaction.guild.voice_client
    if vc and vc.is_playing():
        vc.stop()
        await interaction.response.send_message("⏩ **Skipped**")
    else:
        await interaction.response.send_message("Nothing is playing right now.", ephemeral=True)

@bot.tree.command(name="volume", description="Set the bot volume (1-200)")
async def set_volume(interaction: discord.Interaction, vol: int):
    if vol < 1 or vol > 200:
        return await interaction.response.send_message("Volume must be between 1 and 200.", ephemeral=True)
    
    guild_id = interaction.guild.id
    bot.volumes[guild_id] = vol / 100.0
    
    vc = interaction.guild.voice_client
    if vc and vc.source and hasattr(vc.source, 'volume'):
        vc.source.volume = bot.volumes[guild_id]
        
    await interaction.response.send_message(f"🔊 **Volume set to {vol}%**")

@bot.tree.command(name="filter", description="Apply an audio filter")
@app_commands.choices(filter_name=[
    app_commands.Choice(name="None (Normal)", value="none"),
    app_commands.Choice(name="Bassboost 🎧", value="bassboost"),
    app_commands.Choice(name="Nightcore 🌙", value="nightcore"),
    app_commands.Choice(name="Vaporwave 🌊", value="vaporwave"),
    app_commands.Choice(name="8D Audio 🎧", value="8d")
])
async def set_filter(interaction: discord.Interaction, filter_name: app_commands.Choice[str]):
    guild_id = interaction.guild.id
    if filter_name.value == "none":
        bot.filters[guild_id] = None
    else:
        bot.filters[guild_id] = filter_name.value
        
    await interaction.response.send_message(f"🎛️ **Filter set to:** {filter_name.name} (Will apply on the next song)")

@bot.tree.command(name="anand_playlist_play", description="Play Anand's favorite songs playlist (Owner Only)")
async def anand_playlist_play(interaction: discord.Interaction):
    import os, json
    owner_id = int(os.getenv('OWNER_ID', 0))
    if interaction.user.id != owner_id:
        return await interaction.response.send_message("❌ **Ye command sirf Bot Owner (Anand) ke liye hai!**", ephemeral=True)
        
    fav_file = "anand_fav.json"
    if not os.path.exists(fav_file):
        return await interaction.response.send_message("❌ **Anand's Fav Playlist khali hai! Koi gaana add nahi kiya gaya.**", ephemeral=True)
        
    with open(fav_file, "r") as f:
        try: fav_songs = json.load(f)
        except: fav_songs = []
        
    if not fav_songs:
        return await interaction.response.send_message("❌ **Anand's Fav Playlist khali hai!**", ephemeral=True)

    await interaction.response.defer()
    if not interaction.user.voice: 
        return await interaction.followup.send("❌ Join VC first!")
    
    vc = interaction.guild.voice_client
    if not vc: vc = await interaction.user.voice.channel.connect()

    guild_id = interaction.guild.id
    if guild_id not in bot.queues: bot.queues[guild_id] = []
    
    for song in fav_songs:
        bot.queues[guild_id].append(song)
        
    await interaction.followup.send(f"🎵 **Added {len(fav_songs)} songs from Anand's Fav Playlist to the queue!**")
    
    if not vc.is_playing() and not vc.is_paused():
        bot.loop.create_task(play_next(guild_id, interaction))

@bot.tree.command(name="nowplaying", description="Show the currently playing song")
async def now_playing(interaction: discord.Interaction):
    guild_id = interaction.guild.id
    info = bot.current_song_info.get(guild_id)
    if not info or not interaction.guild.voice_client:
        return await interaction.response.send_message("Nothing is playing right now.", ephemeral=True)
        
    await interaction.response.defer()
    card_file = await generate_music_card(info['thumbnail'], info['title'], info['author'], info['duration'])
    
    embed = discord.Embed(color=0x181818)
    short_title = info['title'][:45] + ("..." if len(info['title']) > 45 else "")
    embed.add_field(name="💿 Now Playing", value=f"[{short_title}]({info['url']})", inline=True)
    embed.add_field(name="🔴 Author", value=info['author'], inline=True)
    embed.add_field(name="⏱️ Duration", value=info['duration'], inline=True)
    if card_file:
        embed.set_image(url=f"attachment://{card_file.filename}")
        
    await interaction.followup.send(embed=embed, file=card_file, view=PremiumUI(bot, guild_id))

# ==========================================
# 6. INSTANT SYNC COMMAND
# ==========================================
@bot.command()
@commands.is_owner()
async def sync(ctx):
    await bot.tree.sync()
    await ctx.send("✅ Slash commands synced successfully!")

keep_alive()
bot.run(DISCORD_TOKEN)
#!/usr/bin/python3
import discord
from discord.ext import commands
from dotenv import load_dotenv
import datetime
import time
import game
import os
import db
import map_render
import asyncio
import json
import aiohttp
import random
from typing import Literal
import csv
import io

# Configuration scripts
from config import MY_GUILD, GUILD_ID, GAME_ADMIN, GAME_MOD
import shops
import islands as islands_mod
from fruits import FRUITS, get_fruit_by_id, fruit_autocomplete
from npcs import load_npcs

load_dotenv()

# Create bot instance
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
bot = commands.Bot(command_prefix="!", intents=intents)

# Import commands
from kit_commands import moves_cmd
from battle_commands import battle_cmd, forfeit_cmd, cannons_cmd, engage_cmd
bot.tree.add_command(engage_cmd)
bot.tree.add_command(cannons_cmd)
bot.tree.add_command(moves_cmd)
bot.tree.add_command(battle_cmd)
bot.tree.add_command(forfeit_cmd)
from profile_commands import profile_group
bot.tree.add_command(profile_group)
from imu_commands import imu_group
bot.tree.add_command(imu_group)
import app_emojis
from slots_commands import slots_cmd
bot.tree.add_command(slots_cmd)
from fish_commands import fish_cmd
bot.tree.add_command(fish_cmd)
from trade_commands import sell_cmd
bot.tree.add_command(sell_cmd)
import blackjack_commands
bot.tree.add_command(blackjack_commands.blackjack_cmd)
from inventory_commands import inventory_cmd, eat_cmd
bot.tree.add_command(inventory_cmd)
bot.tree.add_command(eat_cmd)
from crew_commands import crew_group, crew_name_autocomplete as _crew_name_autocomplete, \
    all_ships_autocomplete as _all_ships_autocomplete
bot.tree.add_command(crew_group)
from bounty_commands import bounty_group
bot.tree.add_command(bounty_group)
from travel_commands import map_cmd, setup_travel_task
bot.tree.add_command(map_cmd)
from spyglass import spyglass_cmd, load_islands, prerender_all_flags, invalidate_flag_cache
import banners
bot.tree.add_command(spyglass_cmd)
from cook_commands import cook_group, cookbook_cmd
from npc_hub_commands import npcs_cmd, npc_line, refresh_image as refresh_npc_image
bot.tree.add_command(cook_group)
bot.tree.add_command(cookbook_cmd)
bot.tree.add_command(npcs_cmd)
from doctor_commands import doctor_group
bot.tree.add_command(doctor_group)

from shipwright_commands import repair_cmd
bot.tree.add_command(repair_cmd)
from marine_commands import marine_group
bot.tree.add_command(marine_group)

# Battles don't survive restarts (embed buttons die with the process),
# so clear any leftovers once per process start — not in on_ready, which
# re-fires on gateway reconnects and would wipe live battles.
_cleared = db.clear_all_battles()
if _cleared:
    print(f"[battles] cleared {_cleared} stale battle(s) from previous run")


# Blackjack tables don't survive restarts either: refund any bets left on them.
_refunded = blackjack_commands.refund_all()
if _refunded:
    print(f"[blackjack] refunded bets from {_refunded} table(s) from previous run")


# ── Global slash-command error handler ────────────────────────────────────────
ERROR_LOG_CHANNEL_ID = 1519738308756901928


@bot.tree.error
async def on_app_command_error(
    interaction: discord.Interaction,
    error: discord.app_commands.AppCommandError,
):
    import traceback
    # full traceback to console
    traceback.print_exception(type(error), error, error.__traceback__)

    # concise message to the user who ran the command
    try:
        msg = "Something went wrong with that command. Try again, or let a GM know."
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
    except Exception:
        pass  # interaction token may have expired — nothing we can do

    # concise summary to the log channel — no full paths or frame internals
    try:
        channel = bot.get_channel(ERROR_LOG_CHANNEL_ID)
        if channel:
            cmd  = interaction.command.qualified_name if interaction.command else "unknown"
            user = getattr(interaction.user, "display_name", "unknown")
            # unwrap CommandInvokeError to get the real exception
            exc  = getattr(error, "original", error)
            etype = type(exc).__name__
            emsg  = str(exc)[:200] or "(no message)"
            # last frame only, with the bare filename instead of the absolute path
            frames = traceback.extract_tb(exc.__traceback__)
            where  = ""
            if frames:
                f = frames[-1]
                where = f" at `{os.path.basename(f.filename)}:{f.lineno}` in `{f.name}()`"
            await channel.send(
                f"⚠ Error in `/{cmd}` (by {user}): `{etype}: {emsg}`{where}"
            )
    except Exception:
        pass

@bot.event
async def on_ready():
    setup_travel_task(bot)
    load_npcs()
    load_islands()
    game.set_calm_belt_bounds()
    game.ensure_whirlpools(force=True)   # fresh whirlpool field each bootup
    asyncio.create_task(prerender_all_flags())
    bot.add_view(RolePicker())
    bot.add_view(JobPicker())
    bot.add_view(FruitPicker())
    bot.add_view(GameRolesView())
    bot.add_view(ServerRolesView())
    from crew_commands import CrewEditButton
    bot.add_dynamic_items(CrewEditButton)   # crew card Edit buttons keep working after a restart
    await app_emojis.load(bot)
    print(f"Loaded {len(app_emojis.EMOJIS)} app emojis")
    bot.tree.clear_commands(guild=None)
    await bot.tree.sync()
    synced = await bot.tree.sync(guild=MY_GUILD)
    print(f"Synced {len(synced)} commands: {[c.name for c in synced]}")
    print(f"Logged in as {bot.user}")


_MUSIC_WORDS = {"crescendo", "diminuendo", "presto", "allegro", "yohohoho"}

PLARP_ROLE   = "PLARP"
PLARP_CHANCE = 0.005 / 100    # 0.005% per message, 1 in 20,000


def _plarp_embed(member: discord.Member) -> discord.Embed:
    return discord.Embed(
        description=f"# 🪙 {member.mention} HAS FOUND THE PLARP TOKEN",
        color=discord.Color.gold(),
    )


async def _maybe_award_plarp(message: discord.Message):
    """Moves the one-of-a-kind PLARP role to the message author."""
    role = discord.utils.get(message.guild.roles, name=PLARP_ROLE)
    if not role or role in message.author.roles:
        return
    for holder in role.members:
        await holder.remove_roles(role)
    await message.author.add_roles(role)
    await message.channel.send(embed=_plarp_embed(message.author))


NORO_NORO_PHRASE   = "noro noro beam"
NORO_NORO_FRUIT_ID = "noro"
NORO_NORO_SLOWMODE = 3    # seconds of slowmode while it's active
NORO_NORO_DURATION = 10   # seconds before slowmode reverts


async def _noro_noro_slowmode(channel: discord.abc.GuildChannel):
    """Set a brief slowmode, then revert to whatever it was before. Silent — no message, no log."""
    original_delay = channel.slowmode_delay
    try:
        await channel.edit(slowmode_delay=NORO_NORO_SLOWMODE)
        await asyncio.sleep(NORO_NORO_DURATION)
        await channel.edit(slowmode_delay=original_delay)
    except discord.Forbidden:
        pass


HIE_HIE_PHRASE   = "ice age"
HIE_HIE_FRUIT_ID = "hie"
HIE_HIE_DURATION = 10   # seconds of Discord timeout ("mute")


async def _resolve_tagged_or_replied_target(message: discord.Message):
    """First user tagged in the message, else whoever they replied to."""
    for m in message.mentions:
        if m.id != message.author.id:
            return m

    if message.reference:
        ref = message.reference.resolved
        if ref is None:
            try:
                ref = await message.channel.fetch_message(message.reference.message_id)
            except (discord.NotFound, discord.HTTPException):
                return None
        if isinstance(ref, discord.Message) and ref.author.id != message.author.id:
            return message.guild.get_member(ref.author.id)

    return None


async def _apply_ice_age_timeout(member: discord.Member):
    """Discord-timeout (mute) the target for HIE_HIE_DURATION. Silent — no message, no log."""
    try:
        await member.timeout(datetime.timedelta(seconds=HIE_HIE_DURATION), reason="Ice Age")
    except discord.Forbidden:
        pass


FIRE_FIST_PHRASE       = "fire fist"
FIRE_FIST_FRUIT_ID     = "mera"
FIRE_FIST_DURATION     = 10   # seconds the burn effect stays armed on the target
FIRE_FIST_DELETE_DELAY = 1    # seconds before deleting the burned message + Merry's flame reply

# (channel_id, target_id) -> expiry timestamp (time.monotonic()). While an
# entry is live, any message the target posts in that channel gets burned.
_fire_fist_targets: dict = {}


def _fire_fist_is_armed(channel_id: int, author_id: int) -> bool:
    expiry = _fire_fist_targets.get((channel_id, author_id))
    return expiry is not None and time.monotonic() < expiry


async def _arm_fire_fist(channel_id: int, target_id: int):
    """Arm the burn effect on a target for FIRE_FIST_DURATION, then disarm —
    unless a later trigger has since re-armed the same key with a new expiry."""
    key    = (channel_id, target_id)
    expiry = time.monotonic() + FIRE_FIST_DURATION
    _fire_fist_targets[key] = expiry
    await asyncio.sleep(FIRE_FIST_DURATION)
    if _fire_fist_targets.get(key) == expiry:
        _fire_fist_targets.pop(key, None)


async def _burn_message(message: discord.Message):
    """Merry drops a flame emoji, then both messages burn away 1s later."""
    try:
        flame_msg = await message.channel.send("🔥")
    except discord.Forbidden:
        return
    await asyncio.sleep(FIRE_FIST_DELETE_DELAY)
    for m in (message, flame_msg):
        try:
            await m.delete()
        except (discord.Forbidden, discord.NotFound):
            pass


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return
    if message.guild and random.random() < PLARP_CHANCE:
        asyncio.create_task(_maybe_award_plarp(message))
    lowered = message.content.lower()
    if message.guild and ("deeznuts" in lowered or "deez nuts" in lowered) \
            and any(r.name == "Dictator" for r in message.author.roles):
        await message.reply("heh... good one lord slimu...")
    if "who has the hakos" in lowered:
        rows = db.db.execute("SELECT id FROM players WHERE inventory LIKE '%hakos%'").fetchall()
        if rows:
            await message.reply(" ".join(f"<@{r['id']}>" for r in rows))
        else:
            await message.reply("Nobody has the hakos.")
    words = set(message.content.lower().split())
    if words & _MUSIC_WORDS:
        await message.channel.send("🎵")

    if NORO_NORO_PHRASE in message.content.lower():
        fruit_id = db.get_player_fruit(str(message.author.id))
        if (fruit_id or "").strip().lower() == NORO_NORO_FRUIT_ID:
            asyncio.create_task(_noro_noro_slowmode(message.channel))

    if message.guild and HIE_HIE_PHRASE in message.content.lower():
        fruit_id = db.get_player_fruit(str(message.author.id))
        if (fruit_id or "").strip().lower() == HIE_HIE_FRUIT_ID:
            target = await _resolve_tagged_or_replied_target(message)
            if target is not None:
                asyncio.create_task(_apply_ice_age_timeout(target))

    if message.guild:
        if _fire_fist_is_armed(message.channel.id, message.author.id):
            asyncio.create_task(_burn_message(message))

        if FIRE_FIST_PHRASE in message.content.lower():
            fruit_id = db.get_player_fruit(str(message.author.id))
            if (fruit_id or "").strip().lower() == FIRE_FIST_FRUIT_ID:
                target = await _resolve_tagged_or_replied_target(message)
                if target is not None:
                    asyncio.create_task(_arm_fire_fist(message.channel.id, target.id))

    await bot.process_commands(message)


# ── Permission helpers ────────────────────────────────────────────────────────

def is_admin(interaction: discord.Interaction) -> bool:
    return any(r.name == GAME_ADMIN for r in interaction.user.roles)

def is_gm(interaction: discord.Interaction) -> bool:
    return any(r.name in (GAME_ADMIN, GAME_MOD) for r in interaction.user.roles)


# ── Help ──────────────────────────────────────────────────────────────────────

HELP_PAGES = {
    "Starting": {
        "title": "⛵ Starting Out",
        "description": "How to enter the game.",
        "fields": [
            ("Choose Your Allegiance", "Pick Pirate or Marine from the role picker to register. You'll be placed at a starting island and can begin playing immediately."),
            ("Crew Up", "Join a crew with `/join <crew>` or wait for a captain to invite you. Solo players can still sail and fight."),
            ("Build Your Kit", "Before you can fight, add at least one move with `/moves`."),
        ]
    },

    "Travel": {
        "title": "🗺️ Travel",
        "description": "Navigating the Grand Line.",
        "fields": [
            ("/map",              "View your current area and move — steers the ship if you're aboard (captain only), walks on foot otherwise. 🧭 (captain only) sets the log or eternal pose, 🚶/⛵ steps ashore or reboards, and Auto (captain only) moves one step toward the pose."),
            ("/shop",             "Open the shop on your current tile."),
            ("On Sea",            "/spyglass — Scout nearby islands and ships."),
        ]
    },

    "Battle": {
        "title": "⚔️ Battle",
        "description": "Fighting other players and NPCs.",
        "fields": [
            ("/moves",            "View your moves and add, edit or delete them. Up to 4 moves."),
            ("/battle @player",   "Challenge a player to a duel. Both sides need a kit."),
            ("/engage <npc>",     "Fight an NPC on your current tile."),
            ("/cannons <target>", "Fire your ship's cannons at an enemy crew (captain only, must be in range)."),
            ("/forfeit",          "Concede your current battle."),
            ("/use",              "Use a consumable item (potion, etc.) outside of battle."),
        ]
    },

    "Flair": {
        "title": "🪪 Flair",
        "description": "Profile and crew customization.",
        "fields": [
            ("/profile show",     "View your own or another player's character profile."),
            ("/profile set",      "Set your character's name, backstory, image, and other details."),
            ("/crew list",        "List all crews and their bounties."),
            ("/crew details",     "View a crew's card. The captain's Edit button sets the description, ship name, jolly roger and banner."),
        ]
    },

    "Inventory": {
        "title": "🎒 Inventory & Economy",
        "description": "Items, money, and consumables.",
        "fields": [
            ("/inventory",        "View everything in your inventory."),
            ("/eat",              "Eat your currently held Devil Fruit."),
            ("/use",              "Use a consumable item (heals HP)."),
            ("/purse",            "Check your current berry balance."),
            ("/zelle @player",    "Transfer berry to another player."),
            ("/sell @player item price", "Offer an item to another player; they Accept or Decline."),
            ("/join <crew>",      "Request to join a crew."),
            ("/leave",            "Leave your current crew."),
        ]
    },

    "Jobs": {
        "title": "💼 Jobs",
        "description": "Specialized roles with their own command sets. Use `/help <job>` for details on each.\n\n`Cook` · `Doctor` · `Shipwright` · `Marine`",
        "fields": [],
    },

    "Cook": {
        "title": "🍳 Cook",
        "description": "Cooks can prepare meals that buff or restore their crew.",
        "fields": [
            ("/cook serve <dish>",           "Serve a dish to your crew. Uses up its ingredients from your inventory."),
            ("/cook feed @player",           "Feed a dish to one person, using up its ingredients. Only you see it."),
            ("/cookbook",                    "Your recipes. Mix up to 3 ingredients; cook a dish to find out what it does."),
        ]
    },

    "Doctor": {
        "title": "⚕️ Doctor",
        "description": "Doctors can patch up crewmates mid-adventure.",
        "fields": [
            ("/doctor treat @player", "Heal someone one step, using medicine from your inventory: a bandage heals up to 30%, then a salve to 70%, then burn ointment to full."),
        ]
    },

    "Shipwright": {
        "title": "🔨 Shipwright",
        "description": "Shipwrights keep the crew's ship afloat.",
        "fields": [
            ("/repair", "Repair your crew's ship. Needs a mallet and uses up nails."),
        ]
    },

    "Marine": {
        "title": "⚓ Marine",
        "description": "Marine officers have access to law-enforcement commands.",
        "fields": [
            ("/marine sail",              "Commission your Marine battleship."),
            ("/marine arrest @player",    "Arrest a defeated player (0 HP required)."),
            ("/marine release @player",   "Release your prisoner at your current location."),
            ("/marine prisoners",         "List your current prisoners."),
        ]
    },

    "Devil Fruits": {
        "title": "<:smile_fruit:1493852186663456918> Devil Fruits",
        "description": "Devil fruit commands.",
        "fields": [
            ("/search <name>", "Find an entry in the devil fruit encyclopedia."),
        ]
    },
}

_HELP_TOPICS = Literal[
    "Starting", "Travel", "Battle", "Flair", "Inventory",
    "Jobs", "Cook", "Doctor", "Shipwright", "Marine", "Devil Fruits"
]

@bot.tree.command(name="help", description="Help topics", guild=MY_GUILD)
@discord.app_commands.describe(topic="What do you need help with?")
async def help_command(
    interaction: discord.Interaction,
    topic: _HELP_TOPICS = None
):
    if topic is None:
        embed = discord.Embed(
            title="📖 Guide to Bot Commands",
            description="Use `/help <topic>` to find bot commands for any of the listed topics. Want to know how the game works? Use the `/info` command!",
            color=0x3a7ebf,
        )
        # Overview: skip individual job pages — they're grouped under Jobs
        _skip = {"Cook", "Doctor", "Shipwright", "Marine"}
        for key, page in HELP_PAGES.items():
            if key in _skip:
                continue
            embed.add_field(name=page["title"], value=page["description"], inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)
        return

    page = HELP_PAGES[topic]
    embed = discord.Embed(title=page["title"], description=page.get("description"), color=0x3a7ebf)
    for name, value in page["fields"]:
        embed.add_field(name=name, value=value, inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)


INFO_PAGES = {
    "Kit": {
        "title": "How to build your kit",
        "blurb": "Spend 10 points across Power / Accuracy / Speed per move.",
        "description": (
            "Your kit is your moveset — build up to four moves that represent your character!\n\n"
            "Every stat starts at a base of **1** and can go up to **6**. You spend **up to 10 "
            "points** across the three (that's the cap — spend fewer if you like). "
            "Keywords are optional riders on top."
        ),
        "fields": [
            ("Power",    "Bigger hits. 1 = ×0.70 damage … 6 = ×1.20."),
            ("Accuracy", "Chance to land. 1 = 55% to hit … 6 = 95%."),
            ("Speed",    "Weave out of hits, cut a target's evasion, and strike first. "
                         "1 = 0% evade … 6 = 35% evade."),
            ("Keywords", "`RISKY` (20% recoil) · `SLASH` / `PIERCE` (attack type, needs a weapon)"),
        ],
    },
    "Defenses": {
        "title": "🛡️ Defenses — Devil Fruit Body Types",
        "blurb": "Devil fruit body types and how they resist each attack.",
        "description": (
            "Each fruit gives a **body type** that reacts differently to the "
            "three attack types: slash, blunt, pierce. Numbers are damage "
            "multipliers (`✕` = immune). Pick your moves to match your opponent."
        ),
        "fields": [
            ("Passive — always reduce incoming damage", (
                "```\n"
                "          Sla  Blu  Pie\n"
                "none        1    1    1\n"
                "sponge      2    ✕    1\n"
                "armor     0.7  0.6  1.5\n"
                "logia       ✕    ✕    ✕\n"
                "```\n"
                "`sponge` (Beri Beri) shrugs off blunt · `logia` (Gasu Gasu) "
                "is intangible until hit with Haki · `armor` (Buki Buki) hates pierce."
            )),
            ("On block — only when they block", (
                "```\n"
                "          Sla  Blu  Pie\n"
                "shell     0.6 0.45    2\n"
                "buffer    0.5  0.8  0.5\n"
                "```\n"
                "`shell` (Bari Bari) turtles up but shatters to pierce · "
                "`buffer` (Awa Awa) softens most blocked hits."
            )),
            ("Accuracy — harder to hit", (
                "```\n"
                "          Sla  Blu  Pie\n"
                "deflect   0.7  0.5  0.5\n"
                "big       0.8  0.5  0.9\n"
                "```\n"
                "`deflect` (Buku Buku) and `big` (Deka Deka) lower your attack's "
                "hit chance instead of reducing damage."
            )),
            ("Escape", (
                "`escape` (Bara Bara) fighters flee far more easily (1.8× escape "
                "chance). `big` types are slow to run (0.7×)."
            )),
            ("Elements", (
                "On top of body type, each fruit has an **element** (Fire, Ice, "
                "Electric, etc.) that follows the standard 18-type chart for super "
                "effective / not very effective hits."
            )),
        ],
    },
    "Factions": {
        "title": "⚑ Factions",
        "blurb": "The three factions of the Grand Line.",
        "description": "The three factions of the Grand Line.",
        "fields": [
            ("Pirate",         "Sail, fight, plunder, and find your way to the One Piece."),
            ("Marine",         "Represent justice."),
            ("Bounty Hunter",  "Collect bounties on wanted persons."),
        ]
    },
}


@bot.tree.command(name="info", description="Game information and references", guild=MY_GUILD)
@discord.app_commands.describe(topic="What do you want to know about?")
async def info_command(
    interaction: discord.Interaction,
    topic: Literal["Factions", "Kit", "Defenses"] = None
):
    if topic is None:
        embed = discord.Embed(
            title="📖 Game Info",
            description="Use `/info <topic>` to learn about the world. More topics coming soon!",
            color=0x3a7ebf,
        )
        for key, page in INFO_PAGES.items():
            embed.add_field(name=f"`{key}`", value=page.get("blurb", ""), inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)
        return

    page = INFO_PAGES[topic]
    embed = discord.Embed(title=page["title"], description=page.get("description"), color=0x3a7ebf)
    for name, value in page["fields"]:
        embed.add_field(name=name, value=value, inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)


# ── Player commands ───────────────────────────────────────────────────────────

@bot.tree.command(name="purse", description="Check how much money you have", guild=MY_GUILD)
async def purse_cmd(interaction: discord.Interaction):
    uid   = str(interaction.user.id)
    berry = db.get_berry(uid)
    if not berry:
        await interaction.response.send_message("You are broke.", ephemeral=True)
    else:
        await interaction.response.send_message(f"You have ฿**{berry}**.", ephemeral=True)


@bot.tree.command(name="stats", description="Check your battle stats", guild=MY_GUILD)
async def stats_cmd(interaction: discord.Interaction):
    uid    = str(interaction.user.id)
    player = db.get_player(uid)
    if not player:
        await interaction.response.send_message("You're not registered yet.", ephemeral=True)
        return
    hp, max_hp = db.get_player_hp(uid)
    rows = [
        ("HP",  f"{hp}/{max_hp}"),
        ("ATK", f"{player['atk'] or 10}/{game.STAT_MAX}"),
        ("DEF", f"{player['defense'] or 10}/{game.STAT_MAX}"),
        ("SPD", f"{player['spd'] or 10}/{game.STAT_MAX}"),
    ]
    body = "\n".join(f"{label:<4}{value}" for label, value in rows)
    embed = discord.Embed(
        title=f"{interaction.user.display_name}'s Stats",
        description=f"```\n{body}\n```",
        color=0x2b6cb0,
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


# ── Crew join / leave ─────────────────────────────────────────────────────────

class JoinRequestView(discord.ui.LayoutView):
    def __init__(self, captain: discord.Member, applicant: discord.Member, crew_id: str, crew_name: str):
        super().__init__(timeout=300)
        self.applicant = applicant
        self.crew_id   = crew_id
        self.crew_name = crew_name
        accept  = discord.ui.Button(label="Accept", style=discord.ButtonStyle.success)
        decline = discord.ui.Button(label="Decline", style=discord.ButtonStyle.danger)
        accept.callback  = lambda i: self._resolve(i, accepted=True)
        decline.callback = lambda i: self._resolve(i, accepted=False)
        self.add_item(discord.ui.Container(
            discord.ui.TextDisplay(f"{captain.mention}\n{applicant.mention} wants to join {crew_name}"),
            discord.ui.ActionRow(accept, decline),
        ))

    async def _resolve(self, interaction: discord.Interaction, accepted: bool):
        crew = db.get_crew(self.crew_id)
        if not crew or str(interaction.user.id) != crew["captain_id"]:
            await interaction.response.send_message(
                "Only the captain can respond to this.", ephemeral=True
            )
            return
        self.stop()
        if accepted:
            game.join_crew(str(self.applicant.id), self.crew_id)
            role = interaction.guild.get_role(int(self.crew_id))
            if role:
                await self.applicant.add_roles(role)
            text = f"✓ {self.applicant.mention} has joined **{self.crew_name}**!"
        else:
            text = f"✗ {self.applicant.mention}'s request to join **{self.crew_name}** was denied."
        done = discord.ui.LayoutView(timeout=None)
        done.add_item(discord.ui.Container(discord.ui.TextDisplay(text)))
        await interaction.response.edit_message(view=done, allowed_mentions=discord.AllowedMentions.none())


@bot.tree.command(name="join", description="Request to join a crew", guild=MY_GUILD)
@discord.app_commands.describe(crew="Name of the crew you want to join")
@discord.app_commands.autocomplete(crew=_crew_name_autocomplete)
async def join_cmd(interaction: discord.Interaction, crew:str):
    await interaction.response.defer()
    uid = str(interaction.user.id)

    if not db.get_player(uid):
        await interaction.followup.send("You need to register first — pick your allegiance from the role picker.")
        return

    player = db.get_player(uid)
    if player["crew_id"]:
        current = db.get_crew(player["crew_id"])
        name = current["name"] if current else "a crew"
        await interaction.followup.send(f"You are already in **{name}**. Use `/leave` first.")
        return

    crew_row = db.get_crew(crew)
    if not crew_row:
        await interaction.followup.send(f"No crew named **{crew}** found.")
        return

    crew_id    = crew_row["id"]
    crew_name  = crew_row["name"]
    captain_id = crew_row["captain_id"]

    if not captain_id:
        await interaction.followup.send(
            f"**{crew_name}** has no captain set — ask an admin to fix this."
        )
        return

    try:
        captain = await interaction.guild.fetch_member(int(captain_id))
    except discord.NotFound:
        await interaction.followup.send("Could not find the captain in this server.")
        return

    view = JoinRequestView(captain=captain, applicant=interaction.user, crew_id=crew_id, crew_name=crew_name)
    await interaction.followup.send(view=view, allowed_mentions=discord.AllowedMentions(users=[captain]))


async def leave_confirm_autocomplete(interaction: discord.Interaction, current: str):
    try:
        player = db.get_player(str(interaction.user.id))
        if not player or not player["crew_id"]:
            return [discord.app_commands.Choice(name="You are not in a crew.", value="no")]
        crew = db.get_crew(player["crew_id"])
        name = crew["name"] if crew else "your crew"
        return [discord.app_commands.Choice(
            name=f"⚠ This will remove you from {name} — select to confirm",
            value="yes",
        )]
    except (discord.NotFound, Exception):
        return []


@bot.tree.command(name="leave", description="Leave your current crew", guild=MY_GUILD)
@discord.app_commands.describe(confirm="Confirm you want to leave")
@discord.app_commands.autocomplete(confirm=leave_confirm_autocomplete)
async def leave_cmd(interaction: discord.Interaction, confirm: str):
    if confirm != "yes":
        await interaction.response.send_message("Cancelled.", ephemeral=True)
        return

    uid    = str(interaction.user.id)
    player = db.get_player(uid)

    if not player:
        await interaction.response.send_message("You are not registered yet.")
        return
    if not player["crew_id"]:
        await interaction.response.send_message("You are not in a crew.")
        return

    crew      = db.get_crew(player["crew_id"])
    crew_name = crew["name"] if crew else "your crew"
    role      = interaction.guild.get_role(int(player["crew_id"]))
    if role and role in interaction.user.roles:
        await interaction.user.remove_roles(role)
    game.leave_crew(uid)
    await interaction.response.send_message(
        f"{interaction.user.mention} has left **{crew_name}**."
    )




@bot.tree.command(name="zelle", description="Transfer berry to another player", guild=MY_GUILD)
@discord.app_commands.describe(target="Who to send berry to", amount="How much to send")
async def zelle(interaction: discord.Interaction, target: discord.Member, amount: int):
    uid = str(interaction.user.id)
 
    if amount <= 0:
        await interaction.response.send_message("Amount must be greater than 0.", ephemeral=True)
        return
 
    if target.id == interaction.user.id:
        await interaction.response.send_message("You can't send berry to yourself.", ephemeral=True)
        return
 
    if not db.get_player(uid):
        await interaction.response.send_message("You are not registered yet.", ephemeral=True)
        return
 
    if not db.get_player(str(target.id)):
        await interaction.response.send_message(
            f"**{target.display_name}** is not registered.", ephemeral=True
        )
        return
 
    success = db.remove_berry(uid, amount)
    if not success:
        await interaction.response.send_message("You don't have enough berry.", ephemeral=True)
        return
 
    db.add_berry(str(target.id), amount)
    await interaction.response.send_message(
        f"{interaction.user.mention} sent ฿**{amount:,}** to {target.mention}."
    )















 


# ── /use command ──────────────────────────────────────────────────────────────

async def _use_autocomplete(interaction: discord.Interaction, current: str):
    try:
        uid   = str(interaction.user.id)
        items = db.get_inventory(uid)
        cur   = current.lower()
        choices = []
        for item in items:
            kws = [k.lower() for k in item.get("keywords", [])]
            if "consumable" not in kws:
                continue
            name = item["name"]
            if cur in name.lower():
                choices.append(discord.app_commands.Choice(name=name, value=name))
        return choices[:25]
    except (discord.NotFound, Exception):
        return []


@bot.tree.command(name="use", description="Use a consumable item from your inventory", guild=MY_GUILD)
@discord.app_commands.describe(item="The item to use")
@discord.app_commands.autocomplete(item=_use_autocomplete)
async def use_cmd(interaction: discord.Interaction, item: str):
    from items import get_consumable_effect
    uid    = str(interaction.user.id)
    player = db.get_player(uid)
    if not player:
        await interaction.response.send_message(
            "Pick your allegiance from the role picker first.", ephemeral=True
        )
        return

    items    = db.get_inventory(uid)
    inv_item = next((i for i in items if i["name"].lower() == item.lower()), None)
    if not inv_item:
        await interaction.response.send_message(
            f"You don't have **{item}**.", ephemeral=True
        )
        return

    heal = get_consumable_effect(inv_item)
    if heal is None:
        await interaction.response.send_message(
            f"**{item}** can't be used directly.", ephemeral=True
        )
        return

    hp, max_hp = db.get_player_hp(uid)
    if hp >= max_hp:
        await interaction.response.send_message(
            f"You're already at full HP ({hp}/{max_hp}).", ephemeral=True
        )
        return

    new_hp, max_hp, healed = db.heal_player(uid, heal)
    db.remove_inventory_item(uid, inv_item["name"], qty=1)

    await interaction.response.send_message(
        f"🧪 You used **{inv_item['name']}** and restored **{healed} HP**. "
        f"({hp} → {new_hp}/{max_hp})",
        ephemeral=True,
    )



# ── /search command ───────────────────────────────────────────────────────────
 
@bot.tree.command(name="search", description="Look up a devil fruit", guild=MY_GUILD)
@discord.app_commands.describe(fruit="Start typing a fruit name")
@discord.app_commands.autocomplete(fruit=fruit_autocomplete)
async def search_cmd(interaction: discord.Interaction, fruit: str):
    row = get_fruit_by_id(fruit)
 
    if not row:
        await interaction.response.send_message(
            "Fruit not found. Try selecting from the autocomplete list.",
            ephemeral=True,
        )
        return
 
    eng     = (row.get("eng") or "Unknown").strip()
    jap     = (row.get("jap") or "").strip()
    ability = (row.get("ability") or "No description available.").strip()
    url     = (row.get("url") or "").strip()
    cat     = (row.get("cat") or "").strip()

    CAT_MAP = {
    "1": "Paramecia",
    "2": "Zoan",
    "3": "Logia",
    "4": "Mythical Zoan",
    "5": "Ancient Zoan",
    "6": "Special Paramecia",
    }

    category = CAT_MAP.get(cat, "Unknown")
        
 
    embed = discord.Embed(
        title=jap,
        description=f"*{eng}*" if jap else "",
        color=0x1a3f6b,
    )
    embed.add_field(name="Ability", value=ability, inline=True)
    embed.add_field(name="Category",value=category, inline=True)
    embed.set_thumbnail(url=url)
 
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="df", description="See what devil fruit you've eaten", guild=MY_GUILD)
async def df_cmd(interaction: discord.Interaction):
    uid = str(interaction.user.id)
    if not db.get_player(uid):
        await interaction.response.send_message("You're not registered.", ephemeral=True)
        return
    fruit_id = db.get_player_fruit(uid)
    if not fruit_id:
        await interaction.response.send_message(
            "You haven't eaten a devil fruit.", ephemeral=True
        )
        return
    row = get_fruit_by_id(fruit_id)
    if not row:
        await interaction.response.send_message(
            f"You've eaten `{fruit_id}`, but that fruit has no data on record.", ephemeral=True
        )
        return

    jap = (row.get("jap") or "").strip()
    eng = (row.get("eng") or "").strip()
    t1  = row.get("type1") or "Normal"
    t2  = row.get("type2") or "none"
    await interaction.response.send_message(
        f"You've eaten the **{jap}** ({eng}).\n"
        f"Type: `{t1}` / Defense modifier: `{t2}`",
        ephemeral=True,
    )




# ── /gm command group — usable by Admin and Mod ───────────────────────────────

gm_group = discord.app_commands.Group(
    name="gm",
    description="Game master commands",
    guild_ids=[MY_GUILD.id],
)

def is_gm(interaction: discord.Interaction) -> bool:
    return any(r.name in (GAME_ADMIN, GAME_MOD) for r in interaction.user.roles)

@gm_group.command(name="teleport", description="Teleport a player to a hex (solo at destination)")
@discord.app_commands.describe(
    target="The player to move",
    q="Hex q coordinate",
    r="Hex r coordinate",
)
async def gm_teleport(interaction: discord.Interaction, target: discord.Member, q: int, r: int):
    if not is_gm(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
 
    uid = str(target.id)
    if not db.get_player(uid):
        await interaction.response.send_message(
            f"**{target.display_name}** is not registered.", ephemeral=True
        )
        return

    # Players can't be dropped in open water — destination must be land
    from map_render import _cache, _load_map
    _load_map()
    terrain = _cache["hex_lookup"].get((q, r), "sea")
    if terrain != "island":
        await interaction.response.send_message(
            "Can't teleport a player into open sea — destination must be an island tile.",
            ephemeral=True,
        )
        return

    db.update_player_position(uid, q, r)
    db.set_following(uid, None)   # detach from ship/captain at new location
    await interaction.response.send_message(
        f"Teleported **{target.display_name}** to `q={q}, r={r}`."
    )

@gm_group.command(name="moveship", description="Teleport a crew's ship to a hex")
@discord.app_commands.describe(
    crew="Crew name",
    q="Hex q coordinate",
    r="Hex r coordinate",
)
@discord.app_commands.autocomplete(crew=_all_ships_autocomplete)
async def gm_moveship(interaction: discord.Interaction, crew: str, q: int, r: int):
    if not is_gm(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
 
    crew_row = db.get_crew(crew)
    if not crew_row:
        await interaction.response.send_message("Crew not found.", ephemeral=True)
        return

    if not game.is_passable(q, r):
        await interaction.response.send_message(
            "Can't move a ship there — that tile is an island, Red Line, Calm Belt, or blocked.",
            ephemeral=True,
        )
        return

    db.move_crew(crew, q, r)
    fq, fr, swept = game.check_ship_whirlpool(crew, q, r)
    if swept:
        await interaction.response.send_message(
            f"Moved **{crew_row['name']}**'s ship to `q={q}, r={r}` — "
            f"🌀 a whirlpool there swept it to `q={fq}, r={fr}`!"
        )
    else:
        await interaction.response.send_message(
            f"Moved **{crew_row['name']}**'s ship to `q={q}, r={r}`."
        )


# ── /gm addrolls — give extra rolls to a crew ─────────────────────────────────


@gm_group.command(name="addrolls", description="Add rolls to a crew (or all crews)")
@discord.app_commands.describe(
    amount="Number of rolls to add",
    crew="Specific crew (leave empty to add to all crews)",
    cap="Cap at max (12) — default True, set False to allow over max",
)
@discord.app_commands.autocomplete(crew=_crew_name_autocomplete)
async def gm_addrolls(
    interaction: discord.Interaction,
    amount: int,
    crew: str = None,
    cap: bool = True,
):
    if not is_gm(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
 
    if crew:
        crew_row = db.get_crew(crew)
        if not crew_row:
            await interaction.response.send_message("Crew not found.", ephemeral=True)
            return
        current  = crew_row["roll"] or 0
        new_roll = min(game.ROLL_MAX, current + amount) if cap else current + amount
        db.set_crew_roll(crew, new_roll)
        cap_note = f" (capped at {game.ROLL_MAX})" if cap and new_roll == game.ROLL_MAX else ""
        await interaction.response.send_message(
            f"Added **{amount}** rolls to **{crew_row['name']}** — "
            f"now at **{new_roll}**{cap_note}."
        )
    else:
        crews   = db.get_all_crews()
        updated = 0
        for c in crews:
            current  = c["roll"] or 0
            new_roll = min(game.ROLL_MAX, current + amount) if cap else current + amount
            db.set_crew_roll(c["id"], new_roll)
            updated += 1
        cap_note = f" (capped at {game.ROLL_MAX})" if cap else ""
        await interaction.response.send_message(
            f"Added **{amount}** rolls to all **{updated}** crews{cap_note}."
        )


# ── /gm addwalk — give extra walk rolls to a player (or everyone) ─────────────


@gm_group.command(name="addwalk", description="Add walk rolls to a player (or all players)")
@discord.app_commands.describe(
    amount="Number of walk rolls to add",
    target="Specific player (leave empty to add to all players)",
    cap="Cap at max (4) — default True, set False to allow over max",
)
async def gm_addwalk(
    interaction: discord.Interaction,
    amount: int,
    target: discord.Member = None,
    cap: bool = True,
):
    if not is_gm(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return

    walk_cap = game.WALK_ROLL_MAX if cap else amount + 10 ** 9

    if target:
        uid = str(target.id)
        player = db.get_player(uid)
        if not player:
            await interaction.response.send_message(
                f"**{target.display_name}** is not registered.", ephemeral=True
            )
            return
        db.add_walk_rolls(uid, amount, walk_cap)
        new_roll = db.get_player(uid)["walk_roll"]
        cap_note = f" (capped at {game.WALK_ROLL_MAX})" if cap and new_roll == game.WALK_ROLL_MAX else ""
        await interaction.response.send_message(
            f"Added **{amount}** walk rolls to **{target.display_name}** — "
            f"now at **{new_roll}**{cap_note}."
        )
    else:
        players = db.get_all_players()
        for p in players:
            db.add_walk_rolls(p["id"], amount, walk_cap)
        cap_note = f" (capped at {game.WALK_ROLL_MAX})" if cap else ""
        await interaction.response.send_message(
            f"Added **{amount}** walk rolls to all **{len(players)}** players{cap_note}."
        )


@gm_group.command(name="crew", description="Create a new crew")
@discord.app_commands.describe(name="Name of the crew", captain="The crew's captain", color="Hex color (e.g. ff0000)")
async def gm_crew(interaction: discord.Interaction, name: str, captain: discord.Member, color: str):
    if not is_gm(interaction):
        await interaction.response.send_message("You don't have permission to use this.", ephemeral=True)
        return
    await interaction.response.defer()
    color = color.strip().lstrip("#")
    if len(color) != 6:
        await interaction.followup.send("Invalid color — use a 6 digit hex like `ff0000`.", ephemeral=True)
        return
    try:
        color_int = int(color, 16)
    except ValueError:
        await interaction.followup.send("Invalid color — use a 6 digit hex like `ff0000`.", ephemeral=True)
        return
    if db.get_crew_by_name(name):
        await interaction.followup.send(f"A crew named **{name}** already exists.", ephemeral=True)
        return
    if discord.utils.find(lambda r: r.name.lower() == name.lower(), interaction.guild.roles):
        await interaction.followup.send(f"A role named **{name}** already exists.", ephemeral=True)
        return
    captain_player = db.get_player(str(captain.id))
    if captain_player and captain_player["crew_id"]:
        existing = db.get_crew(captain_player["crew_id"])
        existing_name = existing["name"] if existing else "a crew"
        await interaction.followup.send(
            f"**{captain.display_name}** is already in **{existing_name}**.", ephemeral=True
        )
        return
        
    # create the role normally first
    role = await interaction.guild.create_role(
        name=name, color=discord.Color(color_int), mentionable=True
    )
    
    # find an anchor role to position below
    # replace "Civilian" with whatever your lowest non-crew role is
    anchor = discord.utils.get(interaction.guild.roles, name="crewanchordontdelete")
    if anchor:
        try:
            await role.edit(position=anchor.position - 1)
        except discord.HTTPException:
            pass  # if it fails the role still works, just sits at bottom
            
    db.upsert_crew(str(role.id), name, captain_id=str(captain.id))
    db.set_player_crew(str(captain.id), str(role.id))
    island, q, r = game.random_start()
    game.start_crew(str(role.id), island, q, r)
    await captain.add_roles(role)
    captain_role = _captain_role(interaction.guild)
    if captain_role:
        await captain.add_roles(captain_role)
    await interaction.followup.send(
        f"Crew **{name}** created with color `#{color}`! Captain: {captain.mention}\n"
        f"Their ship starts near **{island}**."
    )


def _captain_role(guild):
    """The server's Captain role (any capitalization), or None."""
    return discord.utils.find(lambda r: r.name.lower() == "captain", guild.roles)


@gm_group.command(name="disband", description="Disband a crew")
@discord.app_commands.describe(name="Name of the crew to disband")
async def gm_disband(interaction: discord.Interaction, name: str):
    if not is_gm(interaction):
        await interaction.response.send_message("You don't have permission to use this.", ephemeral=True)
        return
    await interaction.response.defer()
    crew = db.get_crew_by_name(name)
    if not crew:
        await interaction.followup.send(f"No crew named **{name}** found.", ephemeral=True)
        return
    role = interaction.guild.get_role(int(crew["id"]))
    if role:
        await role.delete()
    captain_role = _captain_role(interaction.guild)
    captain = interaction.guild.get_member(int(crew["captain_id"])) if crew["captain_id"] else None
    if captain_role and captain and captain_role in captain.roles:
        await captain.remove_roles(captain_role)
    for p in db.get_crew_members(crew["id"]):
        game.leave_crew(p["id"])
    db.delete_crew(crew["id"])
    banners.delete_crew_images(crew["id"], crew["jolly_roger_url"])
    invalidate_flag_cache(crew["jolly_roger_url"])
    await interaction.followup.send(f"Crew **{crew['name']}** has been disbanded.")

# ── /gm repair — restore a crew's ship HP ─────────────────────────────────────
 
@gm_group.command(name="repair", description="Repair a crew's ship")
@discord.app_commands.describe(
    crew="Crew whose ship to repair",
    amount="HP to restore (leave empty for full repair)",
)
@discord.app_commands.autocomplete(crew=_crew_name_autocomplete)
async def gm_repair(
    interaction: discord.Interaction,
    crew: str,
    amount: int = None,
):
    if not is_gm(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
 
    crew_row = db.get_crew(crew)
    if not crew_row:
        await interaction.response.send_message("Crew not found.", ephemeral=True)
        return
 
    new_hp   = db.repair_ship(crew, amount)
    max_hp   = crew_row["ship_max_hp"] or 500
    note     = f"+{amount} HP" if amount else "fully repaired"
    await interaction.response.send_message(
        f"🔧 **{crew_row['name']}**'s ship {note}. "
        f"HP: **{new_hp}/{max_hp}**"
    )

@gm_group.command(name="rename", description="Rename a crew (also renames its role)")
@discord.app_commands.describe(crew="Crew to rename", name="New crew name")
@discord.app_commands.autocomplete(crew=_crew_name_autocomplete)
async def gm_rename(interaction: discord.Interaction, crew: str, name: str):
    if not is_gm(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    crew_row = db.get_crew(crew) or db.get_crew_by_name(crew)
    if not crew_row:
        await interaction.response.send_message("Crew not found.", ephemeral=True)
        return
    name = name.strip()[:100]
    if not name:
        await interaction.response.send_message("The new name can't be empty.", ephemeral=True)
        return
    other = db.get_crew_by_name(name)
    if other and other["id"] != crew_row["id"]:
        await interaction.response.send_message(f"A crew named **{name}** already exists.", ephemeral=True)
        return
    clash = discord.utils.find(lambda r: r.name.lower() == name.lower() and str(r.id) != str(crew_row["id"]),
                               interaction.guild.roles)
    if clash:
        await interaction.response.send_message(f"A role named **{name}** already exists.", ephemeral=True)
        return

    old  = crew_row["name"]
    role = interaction.guild.get_role(int(crew_row["id"])) if str(crew_row["id"]).isdigit() else None
    note = ""
    if role:
        try:
            await role.edit(name=name)
        except discord.HTTPException:
            note = "\n-# Couldn't rename the role (the bot's role may be below it), so only the database changed."
    else:
        note = "\n-# The crew's role wasn't found, so only the database changed."
    db.upsert_crew(crew_row["id"], name)
    await interaction.response.send_message(f"✏️ **{old}** is now **{name}**.{note}")


@gm_group.command(name="register", description="Manually register a player (backup for the role picker)")
@discord.app_commands.describe(target="The player to register")
async def gm_register(interaction: discord.Interaction, target: discord.Member):
    if not is_gm(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    uid = str(target.id)
    if db.get_player(uid):
        await interaction.response.send_message(
            f"**{target.display_name}** is already registered.", ephemeral=True
        )
        return
    db.upsert_player(uid, target.name)
    db.update_player_position(uid, *game.random_start()[1:])
    await interaction.response.send_message(
        f"Registered **{target.display_name}** into the game."
    )


@gm_group.command(name="remove", description="Remove a player from the game and take away their game roles")
@discord.app_commands.describe(target="The player to remove")
async def gm_remove(interaction: discord.Interaction, target: discord.Member):
    if not is_gm(interaction):
        await interaction.response.send_message("You don't have permission to use this.", ephemeral=True)
        return
    await interaction.response.defer()
    uid = str(target.id)

    # game roles: allegiance, Captain, any crew role, any job role
    crew_ids  = {str(c["id"]) for c in db.get_all_crews()}
    game_role = set(ALLEGIANCE_ROLES) | set(JOB_ROLES)
    strip = [r for r in target.roles
             if r.name in game_role or r.name.lower() == "captain" or str(r.id) in crew_ids]
    removed_roles = []
    for r in strip:
        try:
            await target.remove_roles(r)
            removed_roles.append(r.name)
        except discord.HTTPException:
            pass

    was_registered = bool(db.get_player(uid))
    if was_registered:
        db.delete_player(uid)

    lines = [f"**{target.display_name}** has been removed from the game." if was_registered
             else f"**{target.display_name}** wasn't registered."]
    lines.append("Roles removed: " + (", ".join(removed_roles) if removed_roles else "none"))
    if len(removed_roles) < len(strip):
        lines.append("-# Some roles couldn't be removed (the bot's role may be below them).")
    await interaction.followup.send("\n".join(lines))


@gm_group.command(name="position", description="Check a player's raw hex coordinates")
@discord.app_commands.describe(target="The player")
async def gm_position(interaction: discord.Interaction, target: discord.Member):
    if not is_gm(interaction):
        await interaction.response.send_message("You don't have permission to use this.", ephemeral=True)
        return
    uid = str(target.id)
    if not db.get_player(uid):
        await interaction.response.send_message(
            f"**{target.display_name}** is not registered.", ephemeral=True
        )
        return
    pos = db.get_player_position(uid)
    if not pos:
        await interaction.response.send_message(
            f"**{target.display_name}** has no position on record.", ephemeral=True
        )
        return
    q, r = pos
    await interaction.response.send_message(
        f"**{target.display_name}** is at **q={q}, r={r}**.", ephemeral=True
    )

@gm_group.command(name="setberry", description="Set a player's berry amount")
@discord.app_commands.describe(target="The player", amount="Amount of berry to set")
async def gm_setberry(interaction: discord.Interaction, target: discord.Member, amount: int):
    if not is_gm(interaction):
        await interaction.response.send_message("You don't have permission to use this.", ephemeral=True)
        return
    uid = str(target.id)
    if not db.get_player(uid):
        await interaction.response.send_message(
            f"**{target.display_name}** is not registered.", ephemeral=True
        )
        return
    db.set_berry(uid, amount)
    await interaction.response.send_message(
        f"Set **{target.display_name}**'s berry to ฿{amount}."
    )

# ── /gm givefruit ─────────────────────────────────────────────────────────────
 
@gm_group.command(name="givefruit", description="Give an uneaten Devil Fruit to a player")
@discord.app_commands.describe(target="The player", fruit="Devil fruit name")
@discord.app_commands.autocomplete(fruit=fruit_autocomplete)
async def gm_givefruit(interaction: discord.Interaction, target: discord.Member, fruit: str):
    if not is_gm(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
 
    uid = str(target.id)
    if not db.get_player(uid):
        await interaction.response.send_message(
            f"**{target.display_name}** is not registered.", ephemeral=True
        )
        return
 
    if db.get_held_fruit(uid):
        await interaction.response.send_message(
            f"**{target.display_name}** already has a fruit in their held slot. "
            "Use `/gm takefruit` first.", ephemeral=True
        )
        return
 
    row = get_fruit_by_id(fruit)
    if not row:
        await interaction.response.send_message(
            "Fruit not found — select from the autocomplete list.", ephemeral=True
        )
        return
 
    db.set_held_fruit(uid, fruit)
    jap = (row.get("jap") or "").strip()
    eng = (row.get("eng") or "").strip()
    await interaction.response.send_message(
        f"Gave **{target.display_name}** the **{jap}** ({eng}). "
        f"They can use `/eat` to eat it or hold onto it."
    )
 
 
# ── /gm giveitem ──────────────────────────────────────────────────────────────

async def _giveitem_autocomplete(interaction: discord.Interaction, current: str):
    """Item names from data/items.csv."""
    try:
        cur = current.lower()
        return [
            discord.app_commands.Choice(name=n, value=n)
            for n in _all_items()
            if cur in n.lower()
        ][:25]
    except (discord.NotFound, Exception):
        return []

@gm_group.command(name="giveitem", description="Add an item to a player's inventory")
@discord.app_commands.describe(
    target="The player",
    name="Item name (must be in data/items.csv)",
    qty="Quantity (default 1)",
    keywords="Space-separated tags — leave blank for named items (auto-filled)",
)
@discord.app_commands.autocomplete(name=_giveitem_autocomplete)
async def gm_giveitem(
    interaction: discord.Interaction,
    target: discord.Member,
    name: str,
    qty: int = 1,
    keywords: str = "",
):
    from items import NAMED_ITEMS
    if not is_gm(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return

    uid = str(target.id)
    if not db.get_player(uid):
        await interaction.response.send_message(
            f"**{target.display_name}** is not registered.", ephemeral=True
        )
        return

    if qty < 1:
        await interaction.response.send_message("Quantity must be at least 1.", ephemeral=True)
        return

    # only items listed in data/items.csv can be given; use the list's spelling
    listed = {n.lower(): n for n in _all_items()}
    if name.strip().lower() not in listed:
        await interaction.response.send_message(
            f"**{name}** isn't in the items list (data/items.csv). Pick one from the suggestions.", ephemeral=True)
        return
    name = listed[name.strip().lower()]

    # Auto-fill keywords from registry if this is a named item and none were provided
    definition = NAMED_ITEMS.get(name)
    if definition and not keywords:
        kw_list = definition.get("keywords", [])
    else:
        kw_list = [k for k in keywords.split() if k] if keywords else []

    db.add_inventory_item(uid, name, qty=qty, keywords=kw_list)

    kw_str = ", ".join(kw_list) if kw_list else "no tags"
    await interaction.response.send_message(
        f"Added **{name}** ×{qty} ({kw_str}) to **{target.display_name}**'s inventory."
    )
 
 
# ── /gm take ─────────────────────────────────────────────────────────────────
 
async def _take_autocomplete(interaction: discord.Interaction, current: str):
    try:
        target = interaction.namespace.target
        if not target:
            return []
        uid     = str(target.id)
        choices = []
        held    = db.get_held_fruit(uid)
        if held:
            row  = get_fruit_by_id(held)
            name = (row.get("jap") or held) if row else held
            choices.append(discord.app_commands.Choice(
                name=f"[Fruit] {name}", value="__held_fruit__"
            ))
        for item in db.get_inventory(uid):
            if current.lower() in item["name"].lower():
                choices.append(discord.app_commands.Choice(
                    name=f"{item['name']} ×{item['qty']}", value=item["name"]
                ))
        return choices[:25]
    except (discord.NotFound, Exception):
        return []
 
 
@gm_group.command(name="take", description="Remove an item or fruit from a player")
@discord.app_commands.describe(
    target="The player",
    item="What to take",
    qty="Quantity to remove (items only, default 1)",
)
@discord.app_commands.autocomplete(item=_take_autocomplete)
async def gm_take(
    interaction: discord.Interaction,
    target: discord.Member,
    item: str,
    qty: int = 1,
):
    if not is_gm(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
 
    uid = str(target.id)
    if not db.get_player(uid):
        await interaction.response.send_message(
            f"**{target.display_name}** is not registered.", ephemeral=True
        )
        return
 
    if item == "__held_fruit__":
        held = db.get_held_fruit(uid)
        if not held:
            await interaction.response.send_message(
                f"**{target.display_name}** has no held fruit.", ephemeral=True
            )
            return
        row  = get_fruit_by_id(held)
        name = (row.get("jap") or held) if row else held
        db.clear_held_fruit(uid)
        await interaction.response.send_message(
            f"Took the **{name}** from **{target.display_name}**."
        )
    else:
        success, remaining = db.remove_inventory_item(uid, item, qty=qty)
        if not success:
            await interaction.response.send_message(
                f"**{target.display_name}** doesn't have **{item}**.", ephemeral=True
            )
            return
        leftover = f" ({remaining} remaining)" if remaining > 0 else ""
        await interaction.response.send_message(
            f"Took **{item}** ×{qty} from **{target.display_name}**{leftover}."
        )



@gm_group.command(name="removefruit", description="Remove a player's eaten Devil Fruit")
@discord.app_commands.describe(target="The player whose eaten fruit to remove")
async def gm_removefruit(interaction: discord.Interaction, target: discord.Member):
    if not is_gm(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return

    uid = str(target.id)
    if not db.get_player(uid):
        await interaction.response.send_message(
            f"**{target.display_name}** is not registered.", ephemeral=True
        )
        return

    current = db.get_player_fruit(uid)
    if not current:
        await interaction.response.send_message(
            f"**{target.display_name}** has no eaten fruit.", ephemeral=True
        )
        return

    row  = get_fruit_by_id(current)
    name = (row.get("jap") or current) if row else current
    db.set_player_fruit(uid, None)
    await interaction.response.send_message(
        f"Removed **{name}** from **{target.display_name}**."
    )


@gm_group.command(name="help", description="List all GM commands")
async def gm_help(interaction: discord.Interaction):
    embed = discord.Embed(
        title="⚙️ Helper commands",
        color=0x2d6a9f,
    )
    commands_list = [
        ("/gm teleport",  "Teleport a player to a hex — they go solo at the destination (target, q, r)"),
        ("/gm moveship",  "Teleport a crew's entire ship to a hex (crew, q, r)"),
        ("/gm addrolls",  "Add rolls to a crew for events (crew, amount, optional cap)"),
        ("/gm addwalk",   "Add walk rolls to a player for events (target, amount, optional cap)"),
        ("/gm crew",      "Create a new crew (name, captain, color)"),
        ("/gm rename",    "Rename a crew and its role (crew, name)"),
        ("/gm disband",   "Disband a crew by name"),
        ("/gm register",  "Manually register a player — backup if the role picker fails (target)"),
        ("/gm remove",    "Remove a player from the game"),
        ("/gm position",  "Check a player's raw hex coordinates (target)"),
        ("/gm setberry",  "Set a player's berry (target, amount)"),
        ("/gm setstats",  "Set a player's battle stats — ATK, DEF, SPD, block and dodge names"),
        ("/gm setfruit",  "Set a player's eaten fruit and apply its type (target, fruit)"),
        ("/gm givefruit", "Give an uneaten fruit to a player's held slot (target, fruit)"),
        ("/gm giveitem",  "Add an item to a player's inventory (target, name, qty, keywords)"),
        ("/gm take",         "Remove a held fruit or item from a player (target, item)"),
        ("/gm removefruit",  "Remove a player's eaten Devil Fruit (target)"),
        ("/gm help",         "Show this message"),
    ]
    for name, desc in commands_list:
        embed.add_field(name=name, value=desc, inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)

class SetStatsModal(discord.ui.Modal, title="Set Fighter Stats"):

    atk = discord.ui.TextInput(
        label="ATK",
        placeholder="Attack power (integer)",
        max_length=4,
        required=False,
    )
    defense = discord.ui.TextInput(
        label="DEF",
        placeholder="Defense (integer)",
        max_length=4,
        required=False,
    )
    spd = discord.ui.TextInput(
        label="SPD",
        placeholder="Speed (integer)",
        max_length=4,
        required=False,
    )
    hp = discord.ui.TextInput(
        label="HP",
        placeholder="Hit points (integer)",
        max_length=6,
        required=False,
    )
    block_name = discord.ui.TextInput(
        label="Block technique name",
        placeholder="e.g. Iron Body  (leave blank to clear)",
        max_length=64,
        required=False,
    )

    def __init__(self, player_row, target: discord.Member):
        super().__init__()
        self.target = target
        if player_row["atk"]:
            self.atk.default      = str(player_row["atk"])
        if player_row["defense"]:
            self.defense.default  = str(player_row["defense"])
        if player_row["spd"]:
            self.spd.default      = str(player_row["spd"])
        if player_row["hp"]:
            self.hp.default       = str(player_row["hp"])
        if player_row["block_name"]:
            self.block_name.default = player_row["block_name"]

    async def on_submit(self, interaction: discord.Interaction):
        uid    = str(self.target.id)
        errors = []
        kwargs = {}

        for field, key in [(self.atk, "atk"), (self.defense, "defense"), (self.spd, "spd"), (self.hp, "hp")]:
            val = str(field).strip()
            if val:
                try:
                    kwargs[key] = int(val)
                except ValueError:
                    errors.append(f"{field.label} must be a whole number")

        if errors:
            await interaction.response.send_message(
                "Fix these errors:\n" + "\n".join(f"· {e}" for e in errors),
                ephemeral=True,
            )
            return

        block = str(self.block_name).strip() or None

        db.set_fighter_stats(
            uid,
            atk        = kwargs.get("atk"),
            defense    = kwargs.get("defense"),
            spd        = kwargs.get("spd"),
            hp         = kwargs.get("hp"),
            block_name = block,
        )

        lines = []
        if "atk"     in kwargs: lines.append(f"ATK → **{kwargs['atk']}**")
        if "defense" in kwargs: lines.append(f"DEF → **{kwargs['defense']}**")
        if "spd"     in kwargs: lines.append(f"SPD → **{kwargs['spd']}**")
        if "hp"      in kwargs: lines.append(f"HP → **{kwargs['hp']}**")
        if block is not None: lines.append(f"Block → **{block or 'cleared'}**")

        await interaction.response.send_message(
            f"Updated **{self.target.display_name}**:\n" + "\n".join(lines),
            ephemeral=False,
        )
 

@gm_group.command(name="setstats", description="Set a player's battle stats")
@discord.app_commands.describe(target="The player to update")
async def gm_setstats(interaction: discord.Interaction, target: discord.Member):
    if not is_gm(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    uid    = str(target.id)
    player = db.get_player(uid)
    if not player:
        await interaction.response.send_message(
            f"**{target.display_name}** is not registered.", ephemeral=True
        )
        return
    await interaction.response.send_modal(SetStatsModal(player, target))
 
 
@gm_group.command(name="setfruit", description="Assign a devil fruit to a player")
@discord.app_commands.describe(target="The player", fruit="Devil fruit name")
@discord.app_commands.autocomplete(fruit=fruit_autocomplete)
async def gm_setfruit(interaction: discord.Interaction, target: discord.Member, fruit: str):
    if not is_gm(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    uid    = str(target.id)
    player = db.get_player(uid)
    if not player:
        await interaction.response.send_message(
            f"**{target.display_name}** is not registered.", ephemeral=True
        )
        return
    row = get_fruit_by_id(fruit)
    if not row:
        await interaction.response.send_message(
            "Fruit not found — select from the autocomplete list.", ephemeral=True
        )
        return
    db.set_player_fruit(uid, fruit)
    jap = (row.get("jap") or "").strip()
    eng = (row.get("eng") or "").strip()
    t1  = row.get("type1") or "Normal"
    t2  = row.get("type2") or "none"
    await interaction.response.send_message(
        f"Gave **{target.display_name}** the **{jap}** ({eng}).\n"
        f"Type: `{t1}` / Defense modifier: `{t2}`",
        ephemeral=False,
    )


bot.tree.add_command(gm_group)


# ── /admin command group — Admin only ─────────────────────────────────────────

admin_group = discord.app_commands.Group(
    name="admin",
    description="Admin-only commands",
    guild_ids=[MY_GUILD.id],
)

# /test — admin-only working space for things still being built
test_group = discord.app_commands.Group(
    name="test",
    description="Admin-only test commands",
    guild_ids=[MY_GUILD.id],
)


@admin_group.command(name="rolepicker", description="Post the game roles and server roles pickers")
async def admin_rolepicker(interaction: discord.Interaction):
    if not is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    await interaction.channel.send(view=GameRolesView())
    await interaction.channel.send(view=ServerRolesView())
    await interaction.followup.send("Posted!", ephemeral=True)


@test_group.command(name="translate", description="Render text in the Poneglyph script (test)")
@discord.app_commands.describe(text="Text to render")
async def admin_translate(interaction: discord.Interaction, text: str):
    if not is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return

    import io
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.truetype("data/Poneglyph.ttf", 96)

    tmp  = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    bbox = tmp.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]

    pad = 20
    img  = Image.new("RGB", (tw + pad * 2, th + pad * 2), "black")
    draw = ImageDraw.Draw(img)
    draw.text((pad - bbox[0], pad - bbox[1]), text, font=font, fill="white")

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)

    await interaction.response.send_message(
        file=discord.File(buf, filename="poneglyph.png")
    )


@admin_group.command(name="legacymoves", description="List moves that can't be recalculated (missing keyword metadata)")
async def admin_legacymoves(interaction: discord.Interaction):
    if not is_admin(interaction):
        await interaction.response.send_message("Admin only.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)

    players = db.db.execute("SELECT id, name FROM players").fetchall()
    lines = []
    for row in players:
        pid  = row["id"]
        name = row["name"] or pid
        moves = db.get_player_moves(pid)
        for m in moves:
            if not m.get("_keywords"):
                lines.append(f"**{name}** (`{pid[:6]}…`) — `{m.get('name','?')}` power={m.get('power','?')}")

    if not lines:
        await interaction.followup.send("No legacy moves found.", ephemeral=True)
        return

    await interaction.followup.send(
        f"**{len(lines)} legacy move(s):**\n" + "\n".join(lines),
        ephemeral=True,
    )


@admin_group.command(name="recalcmoves", description="Update all player moves to the current format and weapon rules")
async def admin_recalcmoves(interaction: discord.Interaction):
    if not is_admin(interaction):
        await interaction.response.send_message("Admin only.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)

    from kit_commands import legacy_to_pool, build_pool_move, to_battle_dict, weapon_keywords

    players = db.db.execute("SELECT id FROM players").fetchall()
    total_moves = 0
    total_players = 0
    skipped = 0
    downgraded = 0

    for row in players:
        pid = row["id"]
        moves = db.get_player_moves(pid)
        if not moves:
            continue
        unlocked = weapon_keywords(pid)
        updated = []
        player_changed = False
        for m in moves:
            name = m.get("name", "Move")
            # best-effort remap of any old move (keyword build or stats) to the pool model
            p, a, s, kws, _ = legacy_to_pool(m)
            # SLASH/PIERCE without the matching weapon becomes a blunt move
            allowed = [k for k in kws if k not in ("SLASH", "PIERCE") or k in unlocked]
            if len(allowed) < len(kws):
                downgraded += 1
            result = build_pool_move(name, p, a, s, allowed, unlocked)
            if result["errors"]:
                updated.append(m)
                skipped += 1
                continue
            new = to_battle_dict(result)
            updated.append(new)
            if new != m:
                total_moves += 1
                player_changed = True
        if player_changed:
            db.set_player_moves(pid, updated)
            total_players += 1

    await interaction.followup.send(
        f"Recalculated **{total_moves}** moves across **{total_players}** players."
        + (f" {downgraded} slash/pierce moves became blunt (no matching weapon)." if downgraded else "")
        + (f" Skipped {skipped} unconvertible moves." if skipped else ""),
        ephemeral=True,
    )


class ResetConfirmView(discord.ui.View):
    def __init__(self, requester_id: int):
        super().__init__(timeout=30)
        self.requester_id = requester_id

    @discord.ui.button(label="Reset Everything", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message("Only the person who ran this can confirm it.", ephemeral=True)
            return
        self.stop()
        for child in self.children:
            child.disabled = True
        await interaction.response.defer()

        deleted, failed = [], []
        for crew in db.get_all_crews():
            if not crew["id"].isdigit():
                continue  # not a real Discord role (e.g. "battleship:<officer_id>")
            role = interaction.guild.get_role(int(crew["id"]))
            if not role:
                continue
            try:
                await role.delete()
                deleted.append(role.name)
            except discord.Forbidden:
                failed.append(f"{role.name} (missing permission or role is above the bot's own role)")
            except discord.HTTPException as e:
                failed.append(f"{role.name} ({e})")

        strip_roles = {}
        for rname in ALLEGIANCE_ROLES + JOB_ROLES:
            role = discord.utils.get(interaction.guild.roles, name=rname)
            if role:
                strip_roles[rname] = role

        counts = {rname: 0 for rname in strip_roles}
        async for member in interaction.guild.fetch_members(limit=None):
            to_remove = [role for rname, role in strip_roles.items() if role in member.roles]
            if not to_remove:
                continue
            try:
                await member.remove_roles(*to_remove)
                for role in to_remove:
                    counts[role.name] += 1
            except discord.HTTPException as e:
                failed.append(f"{', '.join(r.name for r in to_remove)} on {member.display_name} ({e})")

        stripped = [f"{rname} ({n})" for rname, n in counts.items() if n]

        db.reset_all()

        lines = ["💥 Everything has been reset. All players, crews, and battles are gone."]
        lines.append(f"Deleted {len(deleted)} crew role(s)." if deleted else "No crew roles found to delete.")
        lines.append("Stripped: " + ", ".join(stripped) if stripped else "No allegiance/job roles to strip.")
        if failed:
            lines.append("⚠️ Failed: " + ", ".join(failed))
        await interaction.edit_original_response(content="\n".join(lines), view=self)

    async def on_error(self, interaction: discord.Interaction, error: Exception, item):
        await interaction.followup.send(f"Reset hit an error: `{error}`", ephemeral=True)
        raise error

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message("Only the person who ran this can cancel it.", ephemeral=True)
            return
        self.stop()
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(content="Reset cancelled.", view=self)


@admin_group.command(name="players", description="Show player info: everyone, or every field for one player")
@discord.app_commands.describe(user="Leave empty to list every player")
async def admin_players(interaction: discord.Interaction, user: discord.User = None):
    if not is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    if user:
        row = db.get_player(str(user.id))
        if not row:
            await interaction.response.send_message(f"{user.display_name} has no player.", ephemeral=True)
            return
        text = "\n".join(f"{k}: {row[k]}" for k in row.keys())
    else:
        rows = db.db.execute(
            "SELECT p.*, c.name AS crew_name FROM players p LEFT JOIN crews c ON c.id = p.crew_id ORDER BY p.name"
        ).fetchall()
        if not rows:
            await interaction.response.send_message("No players.", ephemeral=True)
            return
        text = "\n".join(
            f"{r['name']} ({r['id']}) | {r['role']} | crew: {r['crew_name'] or '-'} | "
            f"฿{r['berry']:,} | bounty ฿{r['bounty']:,} | HP {r['hp']}/{r['max_hp']} | "
            f"ATK {r['atk']} DEF {r['defense']} SPD {r['spd']} | at ({r['q']}, {r['r']})"
            for r in rows
        )
    if len(text) <= 1900:
        await interaction.response.send_message(f"```\n{text}\n```", ephemeral=True)
    else:
        await interaction.response.send_message(
            file=discord.File(io.BytesIO(text.encode()), filename="players.txt"), ephemeral=True
        )


DIAL_SHOP_IMAGE = "https://i.postimg.cc/Xj55WBbQ/image.png"


def _shop_items(category, category2=None):
    """Items of one category from data/items.csv as (id, name, price, keywords). Rows without a price are skipped.
    If category2 is given, only rows with that category2 ("" means blank)."""
    out = []
    with open("data/items.csv", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            price = (row.get("price") or "").replace("$", "").replace(",", "").strip()
            if row.get("category") == category and price.isdigit() \
                    and (category2 is None or (row.get("category2") or "") == category2):
                kw = [row["effect"]] if row.get("effect") else []
                out.append((row["name"], row["name"], int(price), kw))
    return out


async def _buy_item(interaction: discord.Interaction, name, price, kw):
    """Takes the price from the clicker's berries and adds one of the item to their inventory."""
    pid = str(interaction.user.id)
    label = name.title().replace(" Of ", " of ")
    if not db.get_player(pid):
        await interaction.response.send_message("You don't have a player yet.", ephemeral=True)
        return
    if not db.remove_berry(pid, price):
        await interaction.response.send_message(
            f"Not enough berries. {label} costs ฿{price:,}, you have ฿{db.get_berry(pid):,}.",
            ephemeral=True)
        return
    db.add_inventory_item(pid, name, 1, kw)
    await interaction.response.send_message(
        f"Bought **{label}** for ฿{price:,}. You have ฿{db.get_berry(pid):,} left.", ephemeral=True)


def _buy_callback(name, price, kw):
    async def callback(interaction: discord.Interaction):
        await _buy_item(interaction, name, price, kw)
    return callback


class ShopView(discord.ui.LayoutView):
    def __init__(self, title, sections, image=None):
        """sections: list of (heading or None, items)."""
        super().__init__(timeout=None)
        box = discord.ui.Container()
        if image:
            box.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem(image)))
        box.add_item(discord.ui.TextDisplay(title))
        for heading, items in sections:
            if heading:
                box.add_item(discord.ui.TextDisplay(heading))
            for i in range(0, len(items), 5):
                row = discord.ui.ActionRow()
                for item_id, name, price, kw in items[i:i + 5]:
                    btn = discord.ui.Button(label=f"{name.title()} · ฿{price:,}", custom_id=f"shop:{heading}:{item_id}")
                    btn.callback = _buy_callback(name, price, kw)
                    row.add_item(btn)
                box.add_item(row)
        self.add_item(box)



@test_group.command(name="shop", description="Test shop: buy weapons from items.csv")
async def admin_shop(interaction: discord.Interaction):
    if not is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    await interaction.response.send_message(view=ShopView("## Weapon Shop", [(None, _shop_items("weapon"))]))


@test_group.command(name="dialshop", description="Test shop: buy dials from items.csv")
async def admin_dialshop(interaction: discord.Interaction):
    if not is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    await interaction.response.send_message(view=_dial_view(), ephemeral=True)


SPECIAL_DIALS = ["reject dial"]


def _all_items():
    """Every item from data/items.csv and data/fish.csv as {name: (category, category2, price or None, keywords)}.
    Fish get category "fish"."""
    out = {}
    with open("data/items.csv", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if not row.get("name"):
                continue
            price = (row.get("price") or "").replace("$", "").replace(",", "").strip()
            kw = [row["effect"]] if row.get("effect") else []
            out[row["name"]] = (row.get("category") or "", row.get("category2") or "",
                                int(price) if price.isdigit() else None, kw)
    from fish_commands import load_fish
    for fish in load_fish():
        out.setdefault(fish["name"], ("fish", "", fish["price"], []))
    return out


class DropdownShopView(discord.ui.LayoutView):
    """A boxed shop: image, title, then one dropdown per section. sections: [(placeholder, [item names])]."""
    def __init__(self, title, image, sections, colour=None, timeout=None, prices=None):
        """prices: {item: price} for anything this shop sells at its own price."""
        super().__init__(timeout=timeout)
        self.items = _all_items()
        for n, price in (prices or {}).items():
            cat, cat2, _, kw = self.items[n]
            self.items[n] = (cat, cat2, price, kw)
        box = discord.ui.Container(accent_colour=colour)
        if image:
            box.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem(image)))
        box.add_item(discord.ui.TextDisplay(title))
        for placeholder, names in sections:
            options = []
            for n in names:
                price = self.items[n][2]
                tag = f"฿{price:,}" if price is not None else "not for sale"
                options.append(discord.SelectOption(label=f"{n.title().replace(' Of ', ' of ')} · {tag}", value=n))
            if options:
                select = discord.ui.Select(placeholder=placeholder, options=options)
                select.callback = self._picked
                box.add_item(discord.ui.ActionRow(select))
        self.add_item(box)

    async def _picked(self, interaction: discord.Interaction):
        name = interaction.data["values"][0]
        _, _, price, kw = self.items[name]
        if price is None:
            await interaction.response.send_message(f"{name.title()} isn't for sale yet.", ephemeral=True)
            return
        await _buy_item(interaction, name, price, kw)


def _shop_view(shop, timeout=None):
    """A shop from data/shops.json."""
    return DropdownShopView(shop["title"], shop.get("image"),
                            [(d["placeholder"], d["items"]) for d in shop["dropdowns"]],
                            colour=int(shop["colour"].lstrip("#"), 16), timeout=timeout,
                            prices=shop.get("prices"))


@bot.tree.command(name="shop", description="Open the shop on your current tile", guild=MY_GUILD)
async def shop_cmd(interaction: discord.Interaction):
    uid = str(interaction.user.id)
    if not db.get_player(uid):
        await interaction.response.send_message("Register first — pick your allegiance from the role picker.", ephemeral=True)
        return
    found = shops.get_shops_at(*game.get_position(uid))
    for shop_id in ("weapons", "medicine", "food"):
        if db.get_setting(f"{shop_id}_anywhere", True):
            found.append(shops.load_shops()[shop_id])
    if not found:
        await interaction.response.send_message("There's no shop on this tile.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    for shop in found:
        await interaction.followup.send(view=_shop_view(shop, timeout=600), ephemeral=True)


def _dial_view():
    items = _all_items()
    dials = [n for n, (cat, _, price, _) in items.items() if cat == "dial" and n not in SPECIAL_DIALS and price is not None]
    return DropdownShopView(
        "## Welcome to the\n# DIAL SHOP ON LOVELY STREET", DIAL_SHOP_IMAGE, [
            ("Utility", [n for n in dials if items[n][1] == ""]),
            ("Weapon",  [n for n in dials if items[n][1] == "weapon"]),
            ("Special", [n for n in SPECIAL_DIALS if n in items]),
        ], colour=0x87CEEB)   # sky blue


@test_group.command(name="milkstand", description="Test shop: buy milk from items.csv")
async def admin_milkstand(interaction: discord.Interaction):
    if not is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    await interaction.response.send_message(view=_shop_view(shops.load_shops()["milkstand"]), ephemeral=True)


BACKUP_CHANNEL_ID = 1519738308756901928
BACKUP_EXTRA      = ["data/banners", "data/flags", "data/test_crewinfo.json"]


def _make_backup():
    """Zip a safe copy of the database (SQLite's backup API, fine while the
    bot is running) plus the stored crew images. Returns the zip bytes."""
    import sqlite3, tempfile, zipfile
    with tempfile.TemporaryDirectory() as tmp:
        copy_path = os.path.join(tmp, "grandline.db")
        copy = sqlite3.connect(copy_path)
        db.db.backup(copy)
        copy.close()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(copy_path, "grandline.db")
            for path in BACKUP_EXTRA:
                if os.path.isfile(path):
                    z.write(path, path)
                elif os.path.isdir(path):
                    for name in sorted(os.listdir(path)):
                        z.write(os.path.join(path, name), os.path.join(path, name))
    return buf.getvalue()


@admin_group.command(name="backup", description="Post a backup of the game database and crew images to the backup channel")
async def admin_backup(interaction: discord.Interaction):
    if not is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    channel = bot.get_channel(BACKUP_CHANNEL_ID)
    if channel is None:
        await interaction.followup.send("I can't see the backup channel.", ephemeral=True)
        return
    data  = await asyncio.get_event_loop().run_in_executor(None, _make_backup)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d_%H%M")
    name  = f"grandline_backup_{stamp}.zip"
    try:
        msg = await channel.send(
            f"🗄️ Backup by {interaction.user.mention} · {len(data) / 1024:,.0f} KB",
            file=discord.File(io.BytesIO(data), filename=name),
            allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException as e:
        await interaction.followup.send(f"Couldn't post the backup ({len(data) / 1024:,.0f} KB): {e}", ephemeral=True)
        return
    await interaction.followup.send(f"Backup posted: {msg.jump_url}", ephemeral=True)


@admin_group.command(name="fixcaptain", description="Give the Captain role to every crew captain and remove it from everyone else")
async def admin_fixcaptain(interaction: discord.Interaction):
    if not is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    role = _captain_role(interaction.guild)
    if not role:
        await interaction.followup.send("There's no Captain role on this server.", ephemeral=True)
        return
    # player crews only; marine battleships also have a captain_id but aren't crews
    captain_ids = {str(c["captain_id"]) for c in db.get_all_crews()
                   if c["captain_id"] and not str(c["id"]).startswith("battleship:")}
    added, removed = [], []
    for cid in captain_ids:
        member = interaction.guild.get_member(int(cid))
        if member and role not in member.roles:
            await member.add_roles(role)
            added.append(member.display_name)
    for member in list(role.members):
        if str(member.id) not in captain_ids:
            await member.remove_roles(role)
            removed.append(member.display_name)
    lines = [f"Captain role checked for {len(captain_ids)} crew captains."]
    if added:
        lines.append("Given to: " + ", ".join(added))
    if removed:
        lines.append("Removed from: " + ", ".join(removed))
    if not added and not removed:
        lines.append("Everything was already correct.")
    await interaction.followup.send("\n".join(lines), ephemeral=True)


WELCOME_CHANNEL_ID = 1493648587928895730   # #loguetown
WELCOME_IMAGE = "https://c.tenor.com/wm5FP4rnArgAAAAC/tenor.gif"


def _welcome_view(member):
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(
        discord.ui.TextDisplay(f"## Welcome {member.mention}!! Have fun and enjoy plarping༄"),
        discord.ui.TextDisplay(
            "---> Channels for your journey\n"
            "<#1507980360246366388>: General chat\n"
            "<#1487680810135064727>: Pick your roles!\n"
            "<#1521200304090255401>: Learn how to play the game!"
        ),
        discord.ui.MediaGallery(discord.MediaGalleryItem(WELCOME_IMAGE)),
    ))
    return view


@bot.event
async def on_member_join(member: discord.Member):
    channel = member.guild.get_channel(WELCOME_CHANNEL_ID)
    if channel:
        await channel.send(view=_welcome_view(member))


@test_group.command(name="welcome", description="Send the welcome message to #loguetown with you as the new member")
async def admin_testwelcome(interaction: discord.Interaction):
    if not is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    channel = interaction.guild.get_channel(WELCOME_CHANNEL_ID)
    if not channel:
        await interaction.response.send_message("Can't find the welcome channel.", ephemeral=True)
        return
    await channel.send(view=_welcome_view(interaction.user))
    await interaction.response.send_message(f"Sent to {channel.mention}.", ephemeral=True)


# (setting key, label, default) per category, shown in /admin settings
SETTINGS = {
    "Battle":    [("proximity_battle", "Proximity battle", False)],
    "Minigames": [("blackjack_open", "Blackjack", True),
                  ("slots_open",     "Slots",     True)],
    "Shops":     [("weapons_anywhere",  "Weapon shop on every tile",   True),
                  ("medicine_anywhere", "Medicine shop on every tile", True),
                  ("food_anywhere",     "Food shop on every tile",     True)],
}
SETTING_DEFAULTS = {key: default for items in SETTINGS.values() for key, _, default in items}


class SettingsView(discord.ui.LayoutView):
    def __init__(self):
        super().__init__(timeout=600)
        self._build()

    def _build(self):
        self.clear_items()
        box = discord.ui.Container()
        for category, items in SETTINGS.items():
            box.add_item(discord.ui.TextDisplay(f"## {category}"))
            for key, label, default in items:
                on  = db.get_setting(key, default)
                btn = discord.ui.Button(label="Disable" if on else "Enable",
                                        style=discord.ButtonStyle.danger if on else discord.ButtonStyle.success)
                btn.callback = self._toggle(key)
                box.add_item(discord.ui.Section(discord.ui.TextDisplay(label), accessory=btn))
        self.add_item(box)

    def _toggle(self, key):
        async def cb(interaction: discord.Interaction):
            if not is_admin(interaction):
                await interaction.response.send_message("No permission.", ephemeral=True)
                return
            db.set_setting(key, not db.get_setting(key, SETTING_DEFAULTS[key]))
            self._build()
            await interaction.response.edit_message(view=self)
        return cb


@admin_group.command(name="settings", description="Turn game settings on and off")
async def admin_settings(interaction: discord.Interaction):
    if not is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    await interaction.response.send_message(view=SettingsView(), ephemeral=True)


# ── /admin npcs — turn NPCs on an island on and off ────────────────────────────

NPCS_PER_PAGE = 10


class NpcAdminView(discord.ui.LayoutView):
    """NPCs placed on one island, each with an Enable/Disable button. A disabled NPC
    doesn't appear on its tile and can't be engaged."""

    def __init__(self, island, entries):
        super().__init__(timeout=600)
        self.island  = island
        self.entries = entries   # [(npc_id, q, r)]
        self.page    = 0
        self._build()

    def _build(self):
        from npcs import get_npc_by_id
        self.clear_items()
        pages = max(1, -(-len(self.entries) // NPCS_PER_PAGE))
        self.page = min(self.page, pages - 1)
        box = discord.ui.Container()
        box.add_item(discord.ui.TextDisplay(f"## NPCs · {self.island}"))
        box.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        if not self.entries:
            box.add_item(discord.ui.TextDisplay("*No NPCs are placed on this island.*"))
        start = self.page * NPCS_PER_PAGE
        for npc_id, q, r in self.entries[start:start + NPCS_PER_PAGE]:
            row  = get_npc_by_id(npc_id)
            if not row:
                box.add_item(discord.ui.TextDisplay(f"`{npc_id}` · `{q},{r}` · *not in npcs.csv*"))
                continue
            text = f"**{row['name']}** · `{q},{r}`"
            if db.is_npc_defeated(npc_id):
                text += " · *defeated*"
            on  = not db.is_npc_disabled(npc_id)
            btn = discord.ui.Button(label="Disable" if on else "Enable",
                                    style=discord.ButtonStyle.danger if on else discord.ButtonStyle.success)
            btn.callback = self._toggle(npc_id)
            box.add_item(discord.ui.Section(discord.ui.TextDisplay(text), accessory=btn))
        if pages > 1:
            prev = discord.ui.Button(label="◀", style=discord.ButtonStyle.secondary, disabled=self.page == 0)
            nxt  = discord.ui.Button(label="▶", style=discord.ButtonStyle.secondary, disabled=self.page >= pages - 1)
            prev.callback = self._turn(-1)
            nxt.callback  = self._turn(1)
            box.add_item(discord.ui.ActionRow(prev, nxt))
            box.add_item(discord.ui.TextDisplay(f"-# Page {self.page + 1} of {pages}"))
        self.add_item(box)

    def _toggle(self, npc_id):
        async def cb(interaction: discord.Interaction):
            if not is_admin(interaction):
                await interaction.response.send_message("No permission.", ephemeral=True)
                return
            db.set_npc_disabled(npc_id, not db.is_npc_disabled(npc_id))
            self._build()
            await interaction.response.edit_message(view=self)
        return cb

    def _turn(self, step):
        async def cb(interaction: discord.Interaction):
            self.page += step
            self._build()
            await interaction.response.edit_message(view=self)
        return cb


async def _island_autocomplete(interaction: discord.Interaction, current: str):
    return [discord.app_commands.Choice(name=n, value=n)
            for n in map_render.island_names() if current.lower() in n.lower()][:25]


class ResetShipView(discord.ui.View):
    """Approve or cancel sending a crew's ship to a starting point."""
    def __init__(self, crew_row, start):
        super().__init__(timeout=60)
        self.crew_row = crew_row
        self.start    = start

    @discord.ui.button(label="Approve", style=discord.ButtonStyle.danger)
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        island, q, r = self.start
        game.start_crew(self.crew_row["id"], island, q, r)
        await interaction.response.edit_message(
            content=f"**{self.crew_row['name']}**'s ship is now at `q={q}, r={r}`, near **{island}**.", view=None)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="Cancelled. The ship hasn't moved.", view=None)


@admin_group.command(name="resetship", description="Send a crew's ship back to a random starting point")
@discord.app_commands.describe(crew="Crew name")
@discord.app_commands.autocomplete(crew=_crew_name_autocomplete)
async def admin_resetship(interaction: discord.Interaction, crew: str):
    if not is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    crew_row = db.get_crew(crew) or db.get_crew_by_name(crew)
    if not crew_row:
        await interaction.response.send_message("Crew not found.", ephemeral=True)
        return
    start = game.random_start()
    await interaction.response.send_message(
        f"Move **{crew_row['name']}**'s ship from `q={crew_row['q']}, r={crew_row['r']}` to "
        f"`q={start[1]}, r={start[2]}`, near **{start[0]}**?\n"
        "Everyone in the crew goes back aboard, and their log pose will point to that island.",
        view=ResetShipView(crew_row, start), ephemeral=True)


@admin_group.command(name="clearoldrecipes", description="Erase every cookbook recipe from before ingredients existed")
async def admin_clearoldrecipes(interaction: discord.Interaction):
    if not is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    gone = db.delete_old_recipes()
    await interaction.response.send_message(f"Erased {gone} old recipe{'s' if gone != 1 else ''}.", ephemeral=True)


@admin_group.command(name="logs", description="List every log pose route")
async def admin_logs(interaction: discord.Interaction):
    if not is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    await interaction.response.send_message(
        "\n".join(f"{i}. {' → '.join(route)}" for i, route in enumerate(islands_mod.get_routes(), 1)) or "No routes.",
        ephemeral=True)


@admin_group.command(name="npcs", description="Turn an island's NPCs on and off, or list a player's own NPCs")
@discord.app_commands.describe(island="Island to list NPCs for", user="Player whose /npcs NPCs to list")
@discord.app_commands.autocomplete(island=_island_autocomplete)
async def admin_npcs(interaction: discord.Interaction, island: str = None, user: discord.Member = None):
    if not is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    if user:
        await interaction.response.defer(ephemeral=True)
        made = db.get_custom_npcs(user.id)
        for n in made:
            await refresh_npc_image(interaction.client, n)
        box  = discord.ui.Container(discord.ui.TextDisplay(f"## {user.mention}'s NPCs"),
                                    discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        for n in made:
            if (n.get("image") or "").startswith(("http://", "https://")):
                box.add_item(discord.ui.Section(discord.ui.TextDisplay(npc_line(n)),
                                                accessory=discord.ui.Thumbnail(n["image"])))
            else:
                box.add_item(discord.ui.TextDisplay(npc_line(n)))
        if not made:
            box.add_item(discord.ui.TextDisplay("No NPCs."))
        view = discord.ui.LayoutView()
        view.add_item(box)
        await interaction.followup.send(view=view, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        return
    if not island:
        await interaction.response.send_message("Pick an island or a user.", ephemeral=True)
        return
    entries = map_render.npcs_on_island(island)
    if entries is None:
        await interaction.response.send_message(f"No island named **{island}**.", ephemeral=True)
        return
    name = next((n for n in map_render.island_names() if n.lower() == island.lower()), island)
    await interaction.response.send_message(view=NpcAdminView(name, entries), ephemeral=True)


@admin_group.command(name="patch", description="Restore a player's crew, Captain and Pirate roles from the database")
@discord.app_commands.describe(user="Player whose roles to fix")
async def admin_patch(interaction: discord.Interaction, user: discord.Member):
    if not is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    uid    = str(user.id)
    player = db.get_player(uid)
    if not player:
        await interaction.followup.send(f"{user.mention} isn't in the game database.", ephemeral=True)
        return

    guild = interaction.guild
    crews = {str(c["id"]): c for c in db.get_all_crews() if not str(c["id"]).startswith("battleship:")}
    crew  = crews.get(str(player["crew_id"])) if player["crew_id"] else None
    added, removed, notes = [], [], []

    # crew role: the one matching their crew in the database, and no other crew's role
    if player["crew_id"] and not crew:
        notes.append("Their saved crew no longer exists.")
    want = guild.get_role(int(crew["id"])) if crew and str(crew["id"]).isdigit() else None
    if crew and not want:
        notes.append(f"The **{crew['name']}** role is missing from the server.")
    for role in user.roles:
        if str(role.id) in crews and role != want:
            await user.remove_roles(role)
            removed.append(role.name)
    if want and want not in user.roles:
        await user.add_roles(want)
        added.append(want.name)

    # Captain role: only if they captain their crew
    captain_role = _captain_role(guild)
    is_captain   = bool(crew) and str(crew["captain_id"]) == uid
    if captain_role:
        if is_captain and captain_role not in user.roles:
            await user.add_roles(captain_role)
            added.append(captain_role.name)
        elif not is_captain and captain_role in user.roles:
            await user.remove_roles(captain_role)
            removed.append(captain_role.name)

    # allegiance: being in a crew means they're a pirate
    if crew:
        pirate = discord.utils.get(guild.roles, name="Pirate")
        marine = discord.utils.get(guild.roles, name="Marine")
        if marine and marine in user.roles:
            notes.append("They're in a crew but have the Marine role, so I left their allegiance alone.")
        elif pirate and pirate not in user.roles:
            await user.add_roles(pirate)
            added.append(pirate.name)

    lines = [f"Patched {user.mention} — crew: **{crew['name'] if crew else 'none'}**"
             + (" (captain)" if is_captain else "")]
    if added:
        lines.append("Added: " + ", ".join(added))
    if removed:
        lines.append("Removed: " + ", ".join(removed))
    if not added and not removed:
        lines.append("Roles already matched the database.")
    lines += notes
    lines.append("-# Job roles aren't saved in the database, so those have to be re-picked."
                 + ("" if crew else " So does allegiance for players without a crew."))
    await interaction.followup.send("\n".join(lines), ephemeral=True)


@admin_group.command(name="reset", description="DANGER: wipe all players, crews, and battles")
async def admin_reset(interaction: discord.Interaction):
    if not is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    await interaction.response.send_message(
        "⚠️ This will **permanently delete every player, crew, and battle**. Are you sure?",
        view=ResetConfirmView(interaction.user.id),
        ephemeral=True,
    )


@admin_group.command(name="help", description="List all admin commands")
async def admin_help(interaction: discord.Interaction):
    embed = discord.Embed(
        title="🔒 Admin Commands",
        color=0x8b0000,
    )
    commands_list = [
        ("/admin rolepicker",   "Used only to refresh the rolepicker."),
        ("/admin recalcmoves",  "Update all player moves to the current format and weapon rules."),
        ("/admin legacymoves",  "List moves that can't be recalculated (missing keyword metadata)."),
        ("/admin players",      "Show all players, or every field for one player."),
        ("/admin backup",       "Post a backup of the database and crew images to the backup channel."),
        ("/admin resetship",      "Send a crew's ship to a random starting point, after you approve it."),
        ("/admin clearoldrecipes", "Erase every recipe from before ingredients existed."),
        ("/admin logs",         "List every log pose route."),
        ("/admin npcs",         "Turn the NPCs on an island on and off, or list a player's own NPCs."),
        ("/admin fixcaptain",   "Give the Captain role to crew captains and remove it from everyone else."),
        ("/admin patch",        "Restore a player's crew, Captain and Pirate roles from the database."),
        ("/admin settings",     "Turn game settings on and off."),
        ("/admin reset",        "DANGER: wipe all players, crews, and battles."),
        ("/admin help",         "Show this message"),
        ("/test …",             "Test commands: shop, dialshop, milkstand, welcome, translate, crewinfo."),
    ]
    for name, desc in commands_list:
        embed.add_field(name=name, value=desc, inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)


# /test crewinfo — working space for the crew card. Name, description and flag link are
# saved to data/test_crewinfo.json so they survive restarts; the banner is data/banners/test.jpg.
CREWINFO_CREW_ID = "test"
CREWINFO_FILE    = "data/test_crewinfo.json"
CREWINFO = {
    "name":        "Rocks Pirates",
    "description": "The most notorious crew of their era.",
    "flag_url":    None,
    # sample members; None = bounty not known
    "members": [
        ("Rocks D. Xebec",   None),
        ('"Cool Headed" Kou Luminore', 5_046_000_000),   # longest name on the server
        ("Kaido",            4_611_100_000),
        ("Charlotte Linlin", 4_388_000_000),
        ("Shiki",            None),
    ],
}


def _is_link(u):
    return bool(u) and u.startswith(("http://", "https://"))


def _load_crewinfo():
    try:
        with open(CREWINFO_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        for key in ("name", "description", "flag_url"):
            if key in saved:
                CREWINFO[key] = saved[key]
    except (OSError, ValueError):
        pass   # nothing saved yet


def _save_crewinfo():
    os.makedirs(os.path.dirname(CREWINFO_FILE), exist_ok=True)
    with open(CREWINFO_FILE, "w", encoding="utf-8") as f:
        json.dump({k: CREWINFO[k] for k in ("name", "description", "flag_url")}, f)


_load_crewinfo()


def _crewinfo_view(banner_file=None):
    """Crew card: banner on top, then one box with name/description/total bounty beside the flag,
    and below it the member list with the Edit button beside it.
    banner_file: attachment name of the stored banner, or None for no banner."""
    c = CREWINFO
    text = f"## {c['name']}"
    if c["description"]:
        text += f"\n{c['description']}"
    total = sum(b for _, b in c["members"] if b)
    text += f"\n-# 💰 Total bounty ฿{total:,}"
    members = "**Members**\n" + "\n".join(
        f"- {n} (฿{b:,})" if b is not None else f"- {n} (bounty unknown)" for n, b in c["members"])

    edit = discord.ui.Button(label="Edit", style=discord.ButtonStyle.secondary)

    async def _edit(interaction: discord.Interaction):
        await interaction.response.send_modal(CrewInfoModal())
    edit.callback = _edit

    info = discord.ui.Container()
    if _is_link(c["flag_url"]):
        info.add_item(discord.ui.Section(discord.ui.TextDisplay(text), accessory=discord.ui.Thumbnail(c["flag_url"])))
    else:
        info.add_item(discord.ui.TextDisplay(text))
    # Edit sits beside the member list
    info.add_item(discord.ui.Section(discord.ui.TextDisplay(members), accessory=edit))

    view = discord.ui.LayoutView()
    if banner_file:
        # banner sits above the box, not inside it (no inner border)
        view.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{banner_file}")))
    view.add_item(info)
    return view


def _crewinfo_message():
    """(view, files) for the current crew card."""
    import banners
    path = banners.banner_path(CREWINFO_CREW_ID)
    if path:
        return _crewinfo_view("banner.jpg"), [discord.File(path, filename="banner.jpg")]
    return _crewinfo_view(), []


class CrewInfoModal(discord.ui.Modal):
    """Edit the crew card. The banner can be an uploaded image or a link; either way it's
    cropped to a 5:1 strip and stored."""
    def __init__(self):
        super().__init__(title="Edit crew")
        c = CREWINFO
        self.name_input = discord.ui.TextInput(label="Crew name", default=c["name"], max_length=60)
        self.desc_input = discord.ui.TextInput(label="Description", style=discord.TextStyle.paragraph,
                                               default=c["description"] or "", max_length=300, required=False)
        self.flag_input = discord.ui.TextInput(label="Jolly Roger image link", default=c["flag_url"] or "",
                                               max_length=500, required=False)
        self.banner_upload = discord.ui.FileUpload(required=False, max_values=1)
        self.banner_link   = discord.ui.TextInput(label="…or a banner image link", required=False, max_length=500,
                                                  placeholder="Leave both empty to keep the current banner")
        self.add_item(self.name_input)
        self.add_item(self.desc_input)
        self.add_item(self.flag_input)
        self.add_item(discord.ui.Label(text="Banner: upload an image", component=self.banner_upload))
        self.add_item(self.banner_link)

    async def on_submit(self, interaction: discord.Interaction):
        import banners
        CREWINFO["name"]        = str(self.name_input.value).strip() or CREWINFO["name"]
        CREWINFO["description"] = str(self.desc_input.value).strip() or None
        CREWINFO["flag_url"]    = str(self.flag_input.value).strip() or None
        _save_crewinfo()

        upload = self.banner_upload.values[0] if self.banner_upload.values else None
        link   = str(self.banner_link.value).strip()
        problem = None
        try:
            if upload:
                banners.save_banner(CREWINFO_CREW_ID, await upload.read())
            elif link:
                if not _is_link(link):
                    problem = "The banner link needs to start with http:// or https://."
                else:
                    data, problem = await banners.download_image(link)
                    if data:
                        banners.save_banner(CREWINFO_CREW_ID, data)
        except Exception as e:
            problem = f"Couldn't read that banner image ({type(e).__name__}), so the old banner was kept."

        view, files = _crewinfo_message()
        await interaction.response.edit_message(view=view, attachments=files)
        if problem:
            await interaction.followup.send(problem, ephemeral=True)


@test_group.command(name="battle", description="Sandbox battle against Mr. 1 (nothing is saved)")
async def test_battle(interaction: discord.Interaction):
    if not is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    from battle_commands import start_test_battle
    await start_test_battle(interaction)


MOCKUP_IMAGES = ["img/boat.png", "img/maptest.png", "img/rocks.png",
                 "img/ship_bg.png", "img/spyglass.png", "img/spyglass1.png"]


from battle_commands import SizedThumbnail   # small thumbnails (Discord preview "size" field)


def _battle_mockup_view(pic_a, pic_b):
    """Components V2 mockup of the battle screen — layout only, buttons do nothing.
    Each fighter has a small thumbnail beside them; pic_a/pic_b are attachment names."""
    from battle import hp_bar
    fighters = [("Tester", 100, 100, pic_a), ("Mr. 1", 170, 200, pic_b)]
    log = ("Tester threw a punch!\n"
           "→ Mr. 1 took **30** damage.\n"
           "Mr. 1 takes a defensive stance.")

    async def _noop(interaction: discord.Interaction):
        await interaction.response.send_message("Layout test — buttons don't do anything yet.", ephemeral=True)

    def _btn(label, style):
        b = discord.ui.Button(label=label, style=style)
        b.callback = _noop
        return b

    small = discord.SeparatorSpacing.small
    box = discord.ui.Container(
        discord.ui.TextDisplay("## ⚔️ Tester vs Mr. 1\n-# Turn 1"),
        discord.ui.Separator(spacing=small),
        *[discord.ui.Section(discord.ui.TextDisplay(f"**{n}**\n`{hp_bar(hp, mx)}` {hp}/{mx} HP"),
                             accessory=SizedThumbnail(f"attachment://{pic}"))
          for n, hp, mx, pic in fighters],
        discord.ui.Separator(spacing=small),
        discord.ui.TextDisplay(log),
        discord.ui.Separator(spacing=small),
        discord.ui.ActionRow(_btn("Attack", discord.ButtonStyle.danger),
                             _btn("Block", discord.ButtonStyle.secondary),
                             _btn("Dodge", discord.ButtonStyle.secondary),
                             _btn("Escape", discord.ButtonStyle.secondary)),
        discord.ui.ActionRow(_btn("Charge ⚡", discord.ButtonStyle.primary),
                             _btn("Special", discord.ButtonStyle.primary)),
    )
    view = discord.ui.LayoutView(timeout=600)
    view.add_item(box)
    return view


@test_group.command(name="battleembed", description="Workshop the battle screen as Components V2 (mockup)")
async def test_battleembed(interaction: discord.Interaction):
    if not is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    # two random pictures from the bot's img/ folder, sent along as attachments
    paths = random.sample(MOCKUP_IMAGES, 2)
    names = [os.path.basename(p) for p in paths]
    await interaction.response.send_message(view=_battle_mockup_view(*names),
                                            files=[discord.File(p, filename=n) for p, n in zip(paths, names)])


@test_group.command(name="crewinfo", description="Working space for the crew card layout")
async def test_crewinfo(interaction: discord.Interaction):
    if not is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return
    view, files = _crewinfo_message()
    await interaction.response.send_message(view=view, files=files, ephemeral=True)


bot.tree.add_command(admin_group)
bot.tree.add_command(test_group)


# ── Role picker ───────────────────────────────────────────────────────────────

ALLEGIANCE_ROLES = ["Pirate", "Marine"]
JOB_ROLES        = ["Doctor", "Cook", "Navigator", "Helmsman", "Musician", "Shipwright"]
GAMES_PING_ROLE  = "game ping"    # server role for "Get pinged for server games"
SPOILER_ROLE     = "spoilers"     # server role for the One Piece spoiler channel
NEWS_ROLE        = "op news"      # server role for "Get pinged for One Piece news"

ALLEGIANCE_EMOJI = {"Pirate": "🏴‍☠️", "Marine": "⚓"}
JOB_EMOJI        = {"Doctor": "🩺", "Cook": "🍳", "Navigator": "🧭", "Helmsman": "🎡", "Musician": "🎵", "Shipwright": "🔨"}


class GameRolesView(discord.ui.LayoutView):
    """Persistent: allegiance and job dropdowns plus the fruit roll button."""
    def __init__(self):
        super().__init__(timeout=None)
        allegiance = discord.ui.Select(custom_id="pick_allegiance", placeholder="Pick a side…", options=[
            discord.SelectOption(label=r, value=r, emoji=ALLEGIANCE_EMOJI[r]) for r in ALLEGIANCE_ROLES])
        allegiance.callback = lambda i: _assign_allegiance(i, i.data["values"][0])
        job = discord.ui.Select(custom_id="pick_job", placeholder="Pick a job…", options=[
            discord.SelectOption(label=r, value=r, emoji=JOB_EMOJI[r]) for r in JOB_ROLES])
        job.callback = lambda i: _assign_job(i, i.data["values"][0])
        fruit = discord.ui.Button(label="Roll a fruit!", emoji="🍎", style=discord.ButtonStyle.secondary,
                                  custom_id="fruit_grab")
        fruit.callback = _roll_fruit
        self.add_item(discord.ui.Container(
            discord.ui.TextDisplay("# Game Roles"),
            discord.ui.TextDisplay("## Choose your allegiance"),
            discord.ui.ActionRow(allegiance),
            discord.ui.TextDisplay("## Choose your job"),
            discord.ui.ActionRow(job),
            discord.ui.TextDisplay("## Grab a devil fruit\nYou can reroll after an hour."),
            discord.ui.ActionRow(fruit),
            accent_colour=0xFFFFFF,
        ))


class ServerRolesView(discord.ui.LayoutView):
    """Persistent: buttons that toggle optional server roles."""
    def __init__(self):
        super().__init__(timeout=None)
        games = discord.ui.Button(emoji="🎮", label="Get pinged for server games",
                                  style=discord.ButtonStyle.secondary, custom_id="srv_games")
        games.callback = lambda i: _toggle_role(i, GAMES_PING_ROLE)
        news = discord.ui.Button(emoji="📰", label="Get pinged for One Piece news",
                                 style=discord.ButtonStyle.secondary, custom_id="srv_news")
        news.callback = lambda i: _toggle_role(i, NEWS_ROLE)
        spoilers = discord.ui.Button(emoji="⚠️", label="Access the One Piece spoiler channel",
                                     style=discord.ButtonStyle.secondary, custom_id="srv_spoilers")
        spoilers.callback = lambda i: _toggle_role(i, SPOILER_ROLE)
        self.add_item(discord.ui.Container(
            discord.ui.TextDisplay("# Additional Server Roles"),
            discord.ui.ActionRow(games),
            discord.ui.ActionRow(news),
            discord.ui.ActionRow(spoilers),
            accent_colour=0x010101,   # black (Discord treats 0 as "no colour")
        ))


async def _toggle_role(interaction: discord.Interaction, role_name: str):
    """Gives the role, or takes it away if they already have it."""
    if not role_name:
        await interaction.response.send_message("This role isn't set up yet.", ephemeral=True)
        return
    role = discord.utils.get(interaction.guild.roles, name=role_name)
    if not role:
        await interaction.response.send_message(f"Role '{role_name}' doesn't exist on this server.", ephemeral=True)
        return
    if role in interaction.user.roles:
        await interaction.user.remove_roles(role)
        await interaction.response.send_message(f"Removed the **{role_name}** role.", ephemeral=True)
    else:
        await interaction.user.add_roles(role)
        await interaction.response.send_message(f"You now have the **{role_name}** role.", ephemeral=True)


class RolePicker(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="🏴‍☠️ Pirate", style=discord.ButtonStyle.secondary, custom_id="role_pirate")
    async def pirate(self, interaction: discord.Interaction, button: discord.ui.Button):
        await _assign_allegiance(interaction, "Pirate")

    @discord.ui.button(label="⚓ Marine", style=discord.ButtonStyle.secondary, custom_id="role_marine")
    async def marine(self, interaction: discord.Interaction, button: discord.ui.Button):
        await _assign_allegiance(interaction, "Marine")


class JobPicker(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="🩺 Doctor",    style=discord.ButtonStyle.secondary, custom_id="job_doctor")
    async def doctor(self, interaction: discord.Interaction, button: discord.ui.Button):
        await _assign_job(interaction, "Doctor")

    @discord.ui.button(label="🍳 Cook",      style=discord.ButtonStyle.secondary, custom_id="job_cook")
    async def cook(self, interaction: discord.Interaction, button: discord.ui.Button):
        await _assign_job(interaction, "Cook")

    @discord.ui.button(label="🧭 Navigator", style=discord.ButtonStyle.secondary, custom_id="job_navigator")
    async def navigator(self, interaction: discord.Interaction, button: discord.ui.Button):
        await _assign_job(interaction, "Navigator")

    @discord.ui.button(label="🎡 Helmsman",  style=discord.ButtonStyle.secondary, custom_id="job_helmsman")
    async def helmsman(self, interaction: discord.Interaction, button: discord.ui.Button):
        await _assign_job(interaction, "Helmsman")

    @discord.ui.button(label="🎵 Musician",  style=discord.ButtonStyle.secondary, custom_id="job_musician")
    async def musician(self, interaction: discord.Interaction, button: discord.ui.Button):
        await _assign_job(interaction, "Musician")


class FruitPicker(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="🍎 Grab a Fruit",
                       style=discord.ButtonStyle.secondary, custom_id="fruit_grab")
    async def grab(self, interaction: discord.Interaction, button: discord.ui.Button):
        await _roll_fruit(interaction)


async def _roll_fruit(interaction: discord.Interaction):
    import random
    from fruits import FRUITS, get_fruit_by_id

    uid = str(interaction.user.id)
    if not db.get_player(uid):
        await interaction.response.send_message(
            "Pick your allegiance from the role picker first.", ephemeral=True
        )
        return

    # Once a fruit has been eaten, that's permanent — no more rolling.
    if db.get_player_fruit(uid):
        await interaction.response.send_message(
            "You have already eaten a fruit.", ephemeral=True
        )
        return

    # Otherwise allow one roll per hour.
    import time
    ROLL_COOLDOWN = 3600  # seconds
    elapsed = time.time() - (db.get_last_fruit_roll(uid) or 0)
    if elapsed < ROLL_COOLDOWN:
        remaining = int(ROLL_COOLDOWN - elapsed)
        mins, secs = divmod(remaining, 60)
        wait = f"{mins}m {secs}s" if mins else f"{secs}s"
        await interaction.response.send_message(
            f"You can roll again in {wait}.", ephemeral=True
        )
        return

    # roll a fruit that nobody else holds or has eaten
    taken     = db.get_taken_fruit_ids()
    available = [f for f in FRUITS if f.get("id") and f["id"] not in taken]
    if not available:
        await interaction.response.send_message(
            "There are no Devil Fruits left to grab.", ephemeral=True
        )
        return

    choice = random.choice(available)
    db.set_held_fruit(uid, choice["id"])
    db.set_last_fruit_roll(uid)   # start the 1-hour cooldown

    jap = (choice.get("jap") or "").strip()
    eng = (choice.get("eng") or "").strip()
    name = jap or eng or choice["id"]
    await interaction.response.send_message(
        f"You grabbed the **{name}** ({eng})! Use `/eat` to eat it.",
        ephemeral=True,
    )


async def _assign_allegiance(interaction: discord.Interaction, role_name: str):
    registered = bool(db.get_player(str(interaction.user.id)))
    for rname in ALLEGIANCE_ROLES:
        existing = discord.utils.get(interaction.guild.roles, name=rname)
        if existing and existing in interaction.user.roles:
            if registered:
                await interaction.response.send_message(
                    f"You already have the **{rname}** role.", ephemeral=True
                )
                return
            # not in the game (e.g. removed by a GM): drop the leftover role so they can pick again
            await interaction.user.remove_roles(existing)
    role = discord.utils.get(interaction.guild.roles, name=role_name)
    if not role:
        await interaction.response.send_message(
            f"Role '{role_name}' doesn't exist on this server.", ephemeral=True
        )
        return
    await interaction.user.add_roles(role)
    # registering an allegiance enters the player into the game
    db.upsert_player(str(interaction.user.id), interaction.user.name)
    if not registered:
        db.update_player_position(str(interaction.user.id), *game.random_start()[1:])
    await interaction.response.send_message(
        f"You are now a **{role_name}**! Welcome to the Grand Line.", ephemeral=True
    )


async def _assign_job(interaction: discord.Interaction, role_name: str):
    for rname in JOB_ROLES:
        existing = discord.utils.get(interaction.guild.roles, name=rname)
        if existing and existing in interaction.user.roles:
            await interaction.response.send_message(
                f"You already have the **{rname}** role.", ephemeral=True
            )
            return
    role = discord.utils.get(interaction.guild.roles, name=role_name)
    if not role:
        await interaction.response.send_message(
            f"Role '{role_name}' doesn't exist on this server.", ephemeral=True
        )
        return
    await interaction.user.add_roles(role)
    await interaction.response.send_message(f"You are now a **{role_name}**!", ephemeral=True)














if __name__ == "__main__":
    bot.run(os.getenv("DISCORD_TOKEN"))





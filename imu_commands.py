# ═══════════════════════════════════════════════════════════════════════════════
#  imu_commands.py  ·  /imu command tree
# ═══════════════════════════════════════════════════════════════════════════════

import asyncio
import struct
import zlib

import discord
from config import GUILD_ID

SUMMONED_ROLE = "SUMMONED"
THRONE_ROOM   = 1579330377577799741
SUMMON_IMAGE  = "https://static0.polygonimages.com/wordpress/wp-content/uploads/2026/04/imu-on-the-throne-in-one-piece.jpg?w=1600&h=900&fit=crop"
THRONE_HOOK   = "Throne"            # internal webhook name, never shown in posts
THRONE_AVATAR = "https://images2.alphacoders.com/134/1347372.png"


def _black_png(size: int = 128) -> bytes:
    """A solid black PNG, built by hand so no image library is needed."""
    row  = b"\x00" + b"\x00\x00\x00" * size
    data = zlib.compress(row * size)

    def chunk(tag: bytes, body: bytes) -> bytes:
        crc = zlib.crc32(tag + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", crc)

    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", data) + chunk(b"IEND", b"")


async def _throne_webhook(channel: discord.TextChannel) -> discord.Webhook:
    for hook in await channel.webhooks():
        if hook.name == THRONE_HOOK and hook.user and hook.user.id == channel.guild.me.id:
            return hook
    return await channel.create_webhook(name=THRONE_HOOK, avatar=_black_png())


async def _throne_send(channel, content: str, embed=discord.utils.MISSING):
    """Posts as the nameless figure. Threads post through their parent's webhook."""
    thread = channel if isinstance(channel, discord.Thread) else discord.utils.MISSING
    hook   = await _throne_webhook(channel.parent if isinstance(channel, discord.Thread) else channel)
    return await hook.send(content, username=".", avatar_url=THRONE_AVATAR, thread=thread, embed=embed)


DICTATOR_ROLE = "Dictator"
SUMMON_ROLES  = {DICTATOR_ROLE, "beep"}   # roles that may use /imu summon and /imu wipe


def _is_dictator(interaction: discord.Interaction) -> bool:
    return any(r.name == DICTATOR_ROLE for r in interaction.user.roles)


imu_group = discord.app_commands.Group(
    name="imu",
    description="Powers of the Empty Throne",
    guild_ids=[GUILD_ID],
)


@imu_group.command(name="summon", description="Summon a user to the Throne Room")
@discord.app_commands.describe(target="Who to summon")
async def imu_summon(interaction: discord.Interaction, target: discord.Member):
    if not any(r.name in SUMMON_ROLES for r in interaction.user.roles):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return

    role = discord.utils.get(interaction.guild.roles, name=SUMMONED_ROLE)
    if not role:
        await interaction.response.send_message(f"No role named **{SUMMONED_ROLE}** exists.", ephemeral=True)
        return
    if role in target.roles:
        await interaction.response.send_message(f"{target.display_name} is already summoned.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)
    await target.add_roles(role)
    await _throne_send(interaction.channel, f"# {target.mention} has been summoned to the Throne Room")
    await asyncio.sleep(5)   # give Discord time to show them the channel before the ping
    room = interaction.guild.get_channel(THRONE_ROOM)
    await _throne_send(room, target.mention, embed=discord.Embed().set_image(url=SUMMON_IMAGE))
    await interaction.followup.send(f"Summoned {target.mention}.", ephemeral=True)


@imu_group.command(name="wipe", description="Remove a user from the Throne Room")
@discord.app_commands.describe(target="Who to send away")
async def imu_wipe(interaction: discord.Interaction, target: discord.Member):
    if not any(r.name in SUMMON_ROLES for r in interaction.user.roles):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return

    role = discord.utils.get(interaction.guild.roles, name=SUMMONED_ROLE)
    if not role:
        await interaction.response.send_message(f"No role named **{SUMMONED_ROLE}** exists.", ephemeral=True)
        return
    if role not in target.roles:
        await interaction.response.send_message(f"{target.display_name} isn't summoned.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)
    await target.remove_roles(role)
    await _throne_send(interaction.channel, f"# {target.name} is removed from the Throne Room")
    await interaction.followup.send(f"Wiped {target.mention}.", ephemeral=True)


@imu_group.command(name="possess", description="Speak through someone else")
@discord.app_commands.describe(target="Who to speak through", message="What they say")
async def imu_possess(interaction: discord.Interaction, target: discord.Member, message: str):
    if not _is_dictator(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)
    hook = await _throne_webhook(interaction.channel)
    await hook.send(
        message,
        username=f"👁 {target.display_name}"[:80],
        avatar_url=target.display_avatar.url,
        allowed_mentions=discord.AllowedMentions.none(),
    )
    await interaction.followup.send(f"Spoke through {target.mention}.", ephemeral=True)

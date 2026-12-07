# ═══════════════════════════════════════════════════════════════════════════════
#  imu_commands.py  ·  /imu command tree
# ═══════════════════════════════════════════════════════════════════════════════

import struct
import zlib

import discord
from config import GUILD_ID, GAME_ADMIN

SUMMONED_ROLE = "SUMMONED"
THRONE_HOOK   = "Throne"            # internal webhook name, never shown in posts
BLANK_NAMES   = ("ㅤ", "⠀")  # invisible display names, in order of preference


def _black_png(size: int = 128) -> bytes:
    """A solid black PNG, built by hand so no image library is needed."""
    row  = b"\x00" + b"\x00\x00\x00" * size
    data = zlib.compress(row * size)

    def chunk(tag: bytes, body: bytes) -> bytes:
        crc = zlib.crc32(tag + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", crc)

    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", data) + chunk(b"IEND", b"")


def _throne_room(guild: discord.Guild, role: discord.Role):
    """The channel that explicitly grants the SUMMONED role View Channel."""
    for channel in guild.text_channels:
        if channel.overwrites_for(role).view_channel:
            return channel
    return None


async def _throne_webhook(channel: discord.TextChannel) -> discord.Webhook:
    for hook in await channel.webhooks():
        if hook.name == THRONE_HOOK and hook.user and hook.user.id == channel.guild.me.id:
            return hook
    return await channel.create_webhook(name=THRONE_HOOK, avatar=_black_png())


async def _throne_send(channel: discord.TextChannel, content: str):
    """Posts as the nameless black figure."""
    hook = await _throne_webhook(channel)
    for name in BLANK_NAMES:
        try:
            return await hook.send(content, username=name)
        except discord.HTTPException:
            continue
    return await hook.send(content, username=".")


def _is_admin(interaction: discord.Interaction) -> bool:
    return any(r.name == GAME_ADMIN for r in interaction.user.roles)


imu_group = discord.app_commands.Group(
    name="imu",
    description="Powers of the Empty Throne",
    guild_ids=[GUILD_ID],
)


@imu_group.command(name="summon", description="Summon a user to the Throne Room")
@discord.app_commands.describe(target="Who to summon")
async def imu_summon(interaction: discord.Interaction, target: discord.Member):
    if not _is_admin(interaction):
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

    room = _throne_room(interaction.guild, role)
    if not room:
        await interaction.followup.send(
            f"Gave {target.mention} the role, but couldn't find a channel that grants "
            f"**{SUMMONED_ROLE}** View Channel, so nothing was announced.",
            ephemeral=True,
        )
        return

    await _throne_send(room, f"# {target.mention} has been summoned to the Throne Room")
    await interaction.followup.send(f"Summoned {target.mention} to {room.mention}.", ephemeral=True)

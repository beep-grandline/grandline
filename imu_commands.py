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


_hook_cache: dict[int, discord.Webhook] = {}


async def _throne_webhook(channel: discord.TextChannel) -> discord.Webhook:
    """One reusable webhook per channel; name and avatar are overridden per message."""
    if channel.id in _hook_cache:
        return _hook_cache[channel.id]
    for hook in await channel.webhooks():
        if hook.name == THRONE_HOOK and hook.user and hook.user.id == channel.guild.me.id:
            break
    else:
        hook = await channel.create_webhook(name=THRONE_HOOK, avatar=_black_png())
    _hook_cache[channel.id] = hook
    return hook


async def _hook_send(channel, content: str, names, avatar_url=discord.utils.MISSING, **kwargs):
    """Posts through the channel's webhook, trying each display name until Discord accepts one.
    Threads post through their parent's webhook."""
    is_thread = isinstance(channel, discord.Thread)
    hook      = await _throne_webhook(channel.parent if is_thread else channel)
    thread    = channel if is_thread else discord.utils.MISSING
    for name in names:
        try:
            return await hook.send(content, username=name, avatar_url=avatar_url, thread=thread, **kwargs)
        except discord.NotFound:
            # webhook was deleted by hand; forget it and rebuild once
            _hook_cache.pop(hook.channel_id, None)
            return await _hook_send(channel, content, names, avatar_url, **kwargs)
        except discord.HTTPException:
            continue
    raise RuntimeError("Discord rejected every display name tried.")


async def _throne_send(channel, content: str):
    """Posts as the nameless black figure."""
    return await _hook_send(channel, content, BLANK_NAMES + (".",))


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
    await _throne_send(interaction.channel, f"# {target.mention} has been summoned to the Throne Room")
    await interaction.followup.send(f"Summoned {target.mention}.", ephemeral=True)


@imu_group.command(name="wipe", description="Remove a user from the Throne Room")
@discord.app_commands.describe(target="Who to send away")
async def imu_wipe(interaction: discord.Interaction, target: discord.Member):
    if not _is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return

    role = discord.utils.get(interaction.guild.roles, name=SUMMONED_ROLE)
    if not role:
        await interaction.response.send_message(f"No role named **{SUMMONED_ROLE}** exists.", ephemeral=True)
        return
    if role not in target.roles:
        await interaction.response.send_message(f"{target.display_name} isn't summoned.", ephemeral=True)
        return

    await target.remove_roles(role)
    await interaction.response.send_message(f"Wiped {target.mention}.", ephemeral=True)


@imu_group.command(name="possess", description="Speak through someone else")
@discord.app_commands.describe(target="Who to speak through", message="What they say")
async def imu_possess(interaction: discord.Interaction, target: discord.Member, message: str):
    if not _is_admin(interaction):
        await interaction.response.send_message("No permission.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)
    try:
        await _hook_send(
            interaction.channel,
            message,
            (f"👁 {target.display_name}"[:80], f"👁 {target.name}"[:80]),
            avatar_url=target.display_avatar.url,
            allowed_mentions=discord.AllowedMentions.none(),
        )
    except RuntimeError:
        await interaction.followup.send(f"Discord wouldn't accept {target.display_name}'s name for a webhook.", ephemeral=True)
        return
    await interaction.followup.send(f"Spoke through {target.mention}.", ephemeral=True)

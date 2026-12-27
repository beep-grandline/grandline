# ═══════════════════════════════════════════════════════════════════════════════
#  bounty_commands.py  ·  /bounty check, set, log, list — for bounty managers
# ═══════════════════════════════════════════════════════════════════════════════

import discord
import db
from config import GUILD_ID

BOUNTY_ROLES = {"Bountyman", "Fleet Admiral", "Aide", "Admin"}   # may use /bounty
SET_ROLES    = {"Bountyman", "Fleet Admiral", "Admin"}           # may use /bounty set
PER_PAGE     = 10
BOUNTY_CHANNEL_ID = 1583913454853562461   # every /bounty set is also posted here
NO_PINGS     = discord.AllowedMentions.none()


def _has_role(interaction, names):
    return any(r.name in names for r in getattr(interaction.user, "roles", []))


async def _allowed(interaction, names):
    if _has_role(interaction, names):
        return True
    await interaction.response.send_message("You don't have permission to use this.", ephemeral=True)
    return False


class PagedView(discord.ui.LayoutView):
    """A box with a heading, numbered or plain lines, and ◀ ▶ buttons. Only the person who ran it can turn pages.
    page_bodies: ready-made text for each page, instead of splitting `lines` PER_PAGE at a time."""
    def __init__(self, owner_id, heading, lines, numbered=False, page_bodies=None):
        super().__init__(timeout=600)
        self.owner_id = owner_id
        self.heading  = heading
        self.lines    = lines
        self.numbered = numbered
        self.bodies   = page_bodies
        self.pages    = len(page_bodies) if page_bodies else max(1, -(-len(lines) // PER_PAGE))
        self.page     = 0
        self._build()

    def _build(self):
        self.clear_items()
        if self.bodies:
            body = self.bodies[self.page]
        else:
            start = self.page * PER_PAGE
            chunk = self.lines[start:start + PER_PAGE]
            if self.numbered:
                chunk = [f"{start + i + 1}. {line}" for i, line in enumerate(chunk)]
            body = "\n".join(chunk) or "Nothing here yet."
        prev = discord.ui.Button(label="◀", style=discord.ButtonStyle.secondary, disabled=self.page == 0)
        nxt  = discord.ui.Button(label="▶", style=discord.ButtonStyle.secondary, disabled=self.page >= self.pages - 1)
        prev.callback = lambda i: self._turn(i, -1)
        nxt.callback  = lambda i: self._turn(i, 1)
        self.add_item(discord.ui.Container(
            discord.ui.TextDisplay(f"## {self.heading} (page {self.page + 1} of {self.pages})"),
            discord.ui.TextDisplay(body),
            discord.ui.ActionRow(prev, nxt),
        ))

    async def _turn(self, interaction, step):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Run the command yourself to turn pages.", ephemeral=True)
            return
        self.page = max(0, min(self.pages - 1, self.page + step))
        self._build()
        await interaction.response.edit_message(view=self, allowed_mentions=NO_PINGS)


bounty_group = discord.app_commands.Group(
    name="bounty",
    description="Bounty manager commands",
    guild_ids=[GUILD_ID],
)


@bounty_group.command(name="check", description="Show a player's bounty")
@discord.app_commands.describe(user="Player to check")
async def bounty_check(interaction: discord.Interaction, user: discord.Member):
    if not await _allowed(interaction, BOUNTY_ROLES):
        return
    row = db.get_player(str(user.id))
    if not row:
        await interaction.response.send_message(f"{user.mention} isn't in the game.", ephemeral=True)
        return
    await interaction.response.send_message(
        f"{user.mention}'s bounty: **฿{row['bounty'] or 0:,}**", ephemeral=True)


@bounty_group.command(name="set", description="Set a player's bounty")
@discord.app_commands.describe(user="Player whose bounty to set", amount="New bounty in berries")
async def bounty_set(interaction: discord.Interaction, user: discord.Member,
                     amount: discord.app_commands.Range[int, 0]):
    if not await _allowed(interaction, SET_ROLES):
        return
    old = db.set_bounty(str(user.id), amount, str(interaction.user.id))
    if old is None:
        await interaction.response.send_message(f"{user.mention} isn't in the game.", ephemeral=True)
        return
    text = f"{user.mention}'s bounty: ฿{old:,} → **฿{amount:,}**"
    await interaction.response.send_message(text, ephemeral=True)
    channel = interaction.client.get_channel(BOUNTY_CHANNEL_ID)
    if channel:
        await channel.send(f"{text} (by {interaction.user.mention})", allowed_mentions=NO_PINGS)


@bounty_group.command(name="log", description="Every bounty change, newest first")
async def bounty_log(interaction: discord.Interaction):
    if not await _allowed(interaction, BOUNTY_ROLES):
        return
    lines = [
        f"<t:{int(r['ts'])}:d> <@{r['player_id']}>: ฿{r['old_bounty'] or 0:,} → ฿{r['new_bounty'] or 0:,} (by <@{r['set_by']}>)"
        for r in db.get_bounty_log()
    ]
    await interaction.response.send_message(
        view=PagedView(interaction.user.id, "Bounty log", lines), allowed_mentions=NO_PINGS, ephemeral=True)


@bounty_group.command(name="list", description="Every player's bounty, highest first")
async def bounty_list(interaction: discord.Interaction):
    if not await _allowed(interaction, BOUNTY_ROLES):
        return
    def _is_marine(pid):
        member = interaction.guild.get_member(int(pid)) if str(pid).isdigit() else None
        return bool(member) and any(r.name == "Marine" for r in member.roles)
    # marines don't have bounties; they're in /marine list instead
    lines = [
        f"<@{r['id']}> ({r['crew_name'] or 'no crew'}) - ฿{r['bounty'] or 0:,}"
        for r in db.get_bounty_list() if not _is_marine(r["id"])
    ]
    await interaction.response.send_message(
        view=PagedView(interaction.user.id, "Bounty list", lines, numbered=True), allowed_mentions=NO_PINGS,
        ephemeral=True)

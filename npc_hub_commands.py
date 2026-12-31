# ═══════════════════════════════════════════════════════════════════════════════
#  npc_hub_commands.py  ·  /npcs — a player's own NPCs (name, image, stats)
#  Each NPC can Speak: the bot posts the line through a webhook with the NPC's
#  name and picture. Only the "plarpitect" role can use it for now.
#  Register in bot.py:
#      from npc_hub_commands import npcs_cmd
#      bot.tree.add_command(npcs_cmd)
# ═══════════════════════════════════════════════════════════════════════════════

import discord
import db
from config import GUILD_ID

NPC_ROLE     = "plarpitect"
MAX_NPCS     = 5
WEBHOOK_NAME = "Grand Line NPCs"
NO_PINGS     = discord.AllowedMentions.none()

_webhooks = {}   # channel id -> webhook the bot posts NPC lines through


def _allowed(member):
    return any(r.name == NPC_ROLE for r in getattr(member, "roles", []))


def _is_url(s):
    return (s or "").startswith(("http://", "https://"))


def _stats_text(n):
    if n.get("atk") is None:
        return ""
    return f"ATK {n['atk']} · DEF {n['def']} · SPD {n['spd']} · HP {n['hp']}"


def npc_line(n):
    """Name in bold, stats underneath when set."""
    stats = _stats_text(n)
    return f"**{n['name']}**" + (f"\n-# {stats}" if stats else "")


def _parse_stats(raw):
    """'45/65/40/150' -> (45, 65, 40, 150). Blank -> None. Anything else -> False."""
    raw = raw.strip()
    if not raw:
        return None
    parts = raw.replace(" ", "").split("/")
    if len(parts) != 4 or not all(p.isdigit() for p in parts):
        return False
    return tuple(int(p) for p in parts)


async def _webhook_for(channel, bot_user):
    """One webhook per channel, reused. Threads post through their parent's webhook."""
    parent = channel.parent if isinstance(channel, discord.Thread) else channel
    wh = _webhooks.get(parent.id)
    if wh is None:
        wh = next((w for w in await parent.webhooks() if w.name == WEBHOOK_NAME and w.user == bot_user), None)
        if wh is None:
            wh = await parent.create_webhook(name=WEBHOOK_NAME)
        _webhooks[parent.id] = wh
    return wh


class NpcModal(discord.ui.Modal):
    """Create an NPC, or edit one when `npc` is given. Refreshes the box on submit."""
    def __init__(self, box, npc=None):
        super().__init__(title=f"Edit: {npc['name'][:40]}" if npc else "New NPC")
        self.box = box
        self.npc = npc
        n = npc or {}
        stats = "/".join(str(n[k]) for k in ("atk", "def", "spd", "hp")) if n.get("atk") is not None else ""
        self.name_input  = discord.ui.TextInput(label="Name", default=n.get("name", ""), max_length=80)
        self.image_input = discord.ui.TextInput(label="Image URL (optional)", default=n.get("image") or "",
                                                max_length=500, required=False)
        self.stats_input = discord.ui.TextInput(label="Stats: atk/def/spd/hp (optional)", default=stats,
                                                placeholder="45/65/40/150", max_length=40, required=False)
        self.add_item(self.name_input)
        self.add_item(self.image_input)
        self.add_item(self.stats_input)

    async def on_submit(self, interaction: discord.Interaction):
        name  = str(self.name_input.value).strip()
        image = str(self.image_input.value).strip()
        stats = _parse_stats(str(self.stats_input.value))
        if stats is False:
            await interaction.response.send_message(
                "Stats must be four numbers like `45/65/40/150` (atk/def/spd/hp), or left blank.", ephemeral=True)
            return
        if image and not _is_url(image):
            await interaction.response.send_message("The image must be a link starting with http.", ephemeral=True)
            return
        if self.npc:
            db.update_custom_npc(self.npc["id"], name, image, stats)
        else:
            if len(db.get_custom_npcs(self.box.uid)) >= MAX_NPCS:
                await interaction.response.send_message(f"You can have at most {MAX_NPCS} NPCs.", ephemeral=True)
                return
            db.add_custom_npc(self.box.uid, name, image, stats)
        self.box.build()
        await interaction.response.edit_message(view=self.box, allowed_mentions=NO_PINGS)


class SpeakModal(discord.ui.Modal):
    def __init__(self, npc):
        super().__init__(title=f"Speak as {npc['name'][:35]}")
        self.npc = npc
        self.text = discord.ui.TextInput(label="Message", style=discord.TextStyle.paragraph, max_length=2000)
        self.add_item(self.text)

    async def on_submit(self, interaction: discord.Interaction):
        channel = interaction.channel
        try:
            wh = await _webhook_for(channel, interaction.client.user)
            kwargs = {"thread": channel} if isinstance(channel, discord.Thread) else {}
            await wh.send(str(self.text.value), username=self.npc["name"][:80],
                          avatar_url=self.npc["image"] if _is_url(self.npc.get("image")) else None,
                          allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True),
                          **kwargs)
        except discord.Forbidden:
            await interaction.response.send_message(
                "I need the **Manage Webhooks** permission in this channel to speak as NPCs.", ephemeral=True)
            return
        except discord.HTTPException as e:
            _webhooks.pop(getattr(channel, "parent_id", None) or channel.id, None)
            await interaction.response.send_message(f"Couldn't post that: {e.text or e}", ephemeral=True)
            return
        await interaction.response.defer()


class NpcHubView(discord.ui.LayoutView):
    def __init__(self, member):
        super().__init__(timeout=600)
        self.member = member
        self.uid    = str(member.id)
        self.build()

    def build(self):
        self.clear_items()
        npcs = db.get_custom_npcs(self.uid)
        box = discord.ui.Container(
            discord.ui.TextDisplay(f"## {self.member.mention}'s NPCs"),
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        )
        for n in npcs:
            if _is_url(n.get("image")):
                box.add_item(discord.ui.Section(discord.ui.TextDisplay(npc_line(n)),
                                                accessory=discord.ui.Thumbnail(n["image"])))
            else:
                box.add_item(discord.ui.TextDisplay(npc_line(n)))
            speak = discord.ui.Button(label="Speak", style=discord.ButtonStyle.primary)
            edit  = discord.ui.Button(label="Edit", style=discord.ButtonStyle.secondary)
            dele  = discord.ui.Button(label="Delete", style=discord.ButtonStyle.danger)
            speak.callback = self._speak_cb(n["id"])
            edit.callback  = self._edit_cb(n["id"])
            dele.callback  = self._delete_cb(n["id"])
            box.add_item(discord.ui.ActionRow(speak, edit, dele))
        if len(npcs) < MAX_NPCS:
            add = discord.ui.Button(label="+ New NPC", style=discord.ButtonStyle.success)
            add.callback = self._add
            box.add_item(discord.ui.ActionRow(add))
        self.add_item(box)

    async def _get(self, interaction, npc_id):
        """The NPC if it still exists and belongs to the box's owner, else replies and returns None."""
        n = db.get_custom_npc(npc_id)
        if not n or n["owner_id"] != self.uid:
            await interaction.response.send_message("That NPC doesn't exist anymore.", ephemeral=True)
            return None
        return n

    async def _add(self, interaction):
        await interaction.response.send_modal(NpcModal(self))

    def _speak_cb(self, npc_id):
        async def cb(interaction):
            n = await self._get(interaction, npc_id)
            if n:
                await interaction.response.send_modal(SpeakModal(n))
        return cb

    def _edit_cb(self, npc_id):
        async def cb(interaction):
            n = await self._get(interaction, npc_id)
            if n:
                await interaction.response.send_modal(NpcModal(self, n))
        return cb

    def _delete_cb(self, npc_id):
        async def cb(interaction):
            if await self._get(interaction, npc_id):
                db.delete_custom_npc(npc_id)
                self.build()
                await interaction.response.edit_message(view=self, allowed_mentions=NO_PINGS)
        return cb


@discord.app_commands.command(name="npcs", description="Your NPCs: create them, edit them and speak as them")
@discord.app_commands.guilds(GUILD_ID)
async def npcs_cmd(interaction: discord.Interaction):
    if not _allowed(interaction.user):
        await interaction.response.send_message(f"Only the **{NPC_ROLE}** role can use this.", ephemeral=True)
        return
    await interaction.response.send_message(view=NpcHubView(interaction.user), ephemeral=True,
                                            allowed_mentions=NO_PINGS)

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
from battle_commands import start_custom_npc_battle
from config import GUILD_ID
from kit_commands import KitView

NPC_ROLE     = "plarpitect"
MAX_NPCS     = 5
NPCS_PER_PAGE = 3   # a box holds at most 40 components
WEBHOOK_NAME = "Grand Line NPCs"
# Uploaded pictures are posted here so they have a Discord link the webhook can use as
# an avatar. Those links expire, so the bot re-reads the message for a fresh one.
NPC_IMAGE_CHANNEL_ID = 1519738308756901928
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


async def refresh_image(client, n):
    """For an uploaded picture, fetch its message for a fresh (unexpired) link and save it."""
    if not n.get("image_ref"):
        return
    try:
        ch_id, msg_id = (int(x) for x in n["image_ref"].split(":"))
        ch  = client.get_channel(ch_id) or await client.fetch_channel(ch_id)
        msg = await ch.fetch_message(msg_id)
        n["image"] = msg.attachments[0].url
        db.set_custom_npc_image(n["id"], n["image"], n["image_ref"])
    except Exception as e:
        print(f"[npcs] couldn't refresh the picture for NPC {n['id']}: {e}")


async def _store_upload(client, upload, name, owner):
    """Posts the uploaded picture to the image channel. Returns (link, 'channel:message')."""
    ch  = client.get_channel(NPC_IMAGE_CHANNEL_ID) or await client.fetch_channel(NPC_IMAGE_CHANNEL_ID)
    msg = await ch.send(f"NPC picture · **{name}** · by {owner.mention}", file=await upload.to_file(),
                        allowed_mentions=NO_PINGS)
    return msg.attachments[0].url, f"{ch.id}:{msg.id}"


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
        link  = "" if n.get("image_ref") else (n.get("image") or "")   # uploaded pictures don't show a link
        self.name_input  = discord.ui.TextInput(label="Name", default=n.get("name", ""), max_length=80)
        self.upload      = discord.ui.FileUpload(required=False, max_values=1)
        self.image_input = discord.ui.TextInput(label="Image URL (optional)", default=link,
                                                max_length=500, required=False)
        self.stats_input = discord.ui.TextInput(label="Stats: atk/def/spd/hp (optional)", default=stats,
                                                placeholder="45/65/40/150", max_length=40, required=False)
        self.add_item(self.name_input)
        self.add_item(discord.ui.Label(text="Picture: upload an image (optional)",
                                       description="Replaces the current picture. Or use a link below.",
                                       component=self.upload))
        self.add_item(self.image_input)
        defenses = " / ".join((n.get("block_name") or "", n.get("dodge_name") or "")).strip()
        self.def_input   = discord.ui.TextInput(label="Block / dodge names (optional)",
                                                default="" if defenses == "/" else defenses,
                                                placeholder="Tin Plate Armor / Belly Bounce",
                                                max_length=100, required=False)
        self.add_item(self.stats_input)
        self.add_item(self.def_input)

    async def on_submit(self, interaction: discord.Interaction):
        name  = str(self.name_input.value).strip()
        image = str(self.image_input.value).strip()
        stats = _parse_stats(str(self.stats_input.value))
        if stats is False:
            await interaction.response.send_message(
                "Stats must be four numbers like `45/65/40/150` (atk/def/spd/hp), or left blank.", ephemeral=True)
            return
        upload = self.upload.values[0] if self.upload.values else None
        if upload and not (upload.content_type or "").startswith("image/"):
            await interaction.response.send_message("The upload must be an image.", ephemeral=True)
            return
        if image and not _is_url(image):
            await interaction.response.send_message("The image must be a link starting with http.", ephemeral=True)
            return
        if not self.npc and len(db.get_custom_npcs(self.box.uid)) >= MAX_NPCS:
            await interaction.response.send_message(f"You can have at most {MAX_NPCS} NPCs.", ephemeral=True)
            return
        await interaction.response.defer()   # posting an upload can take longer than 3 seconds
        if self.npc:
            npc_id = self.npc["id"]
            db.update_custom_npc(npc_id, name, stats)
        else:
            npc_id = db.add_custom_npc(self.box.uid, name, None, stats)
            self.box.page = MAX_NPCS   # build() clamps this to the last page, where the new NPC is
        block, _, dodge = str(self.def_input.value).partition("/")
        db.set_custom_npc_defenses(npc_id, block.strip() or None, dodge.strip() or None)
        # picture: an upload wins over a link; on edit, leaving both empty keeps an uploaded picture
        if upload:
            try:
                db.set_custom_npc_image(npc_id, *await _store_upload(interaction.client, upload, name,
                                                                     interaction.user))
            except Exception as e:
                await interaction.followup.send(f"Couldn't save that picture ({type(e).__name__}).", ephemeral=True)
        elif image or not (self.npc and self.npc.get("image_ref")):
            db.set_custom_npc_image(npc_id, image or None, None)
        self.box.build()
        await interaction.edit_original_response(view=self.box, allowed_mentions=NO_PINGS)


class SpeakModal(discord.ui.Modal):
    def __init__(self, npc):
        super().__init__(title=f"Speak as {npc['name'][:35]}")
        self.npc = npc
        self.text = discord.ui.TextInput(label="Message", style=discord.TextStyle.paragraph, max_length=2000)
        self.add_item(self.text)

    async def on_submit(self, interaction: discord.Interaction):
        channel = interaction.channel
        await interaction.response.defer()
        await refresh_image(interaction.client, self.npc)
        try:
            wh = await _webhook_for(channel, interaction.client.user)
            kwargs = {"thread": channel} if isinstance(channel, discord.Thread) else {}
            await wh.send(str(self.text.value), username=self.npc["name"][:80],
                          avatar_url=self.npc["image"] if _is_url(self.npc.get("image")) else None,
                          allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True),
                          **kwargs)
        except discord.Forbidden:
            await interaction.followup.send(
                "I need the **Manage Webhooks** permission in this channel to speak as NPCs.", ephemeral=True)
        except discord.HTTPException as e:
            _webhooks.pop(getattr(channel, "parent_id", None) or channel.id, None)
            await interaction.followup.send(f"Couldn't post that: {e.text or e}", ephemeral=True)


class NpcKitView(KitView):
    """The /moves box, but for one of your NPCs. All keywords are allowed."""
    def __init__(self, member, npc):
        self.npc = npc
        super().__init__(member)

    def heading(self):
        return f"{self.npc['name']}'s moves"

    def load_moves(self):
        return db.get_custom_npc_moves(self.npc["id"])

    def save_moves(self, moves):
        db.set_custom_npc_moves(self.npc["id"], moves)

    def unlocked(self):
        return None   # None skips the weapon check


class FightPicker(discord.ui.View):
    """Pick who the NPC fights; the battle is posted in the current channel."""
    def __init__(self, npc):
        super().__init__(timeout=120)
        self.npc = npc

    @discord.ui.select(cls=discord.ui.UserSelect, placeholder="Choose a player...")
    async def pick(self, interaction: discord.Interaction, select: discord.ui.UserSelect):
        await interaction.response.defer()
        await refresh_image(interaction.client, self.npc)
        problem = await start_custom_npc_battle(interaction.channel, self.npc, select.values[0])
        if problem:
            await interaction.followup.send(problem, ephemeral=True)
            return
        await interaction.edit_original_response(
            content=f"⚔️ **{self.npc['name']}** attacks {select.values[0].mention}! You play {self.npc['name']}.",
            view=None)


class NpcHubView(discord.ui.LayoutView):
    def __init__(self, member):
        super().__init__(timeout=600)
        self.member = member
        self.uid    = str(member.id)
        self.page   = 0
        self.build()

    def build(self):
        self.clear_items()
        npcs  = db.get_custom_npcs(self.uid)
        pages = max(1, -(-len(npcs) // NPCS_PER_PAGE))
        self.page = min(self.page, pages - 1)
        start = self.page * NPCS_PER_PAGE
        box = discord.ui.Container(
            discord.ui.TextDisplay(f"## {self.member.mention}'s NPCs"),
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        )
        for n in npcs[start:start + NPCS_PER_PAGE]:
            if _is_url(n.get("image")):
                box.add_item(discord.ui.Section(discord.ui.TextDisplay(npc_line(n)),
                                                accessory=discord.ui.Thumbnail(n["image"])))
            else:
                box.add_item(discord.ui.TextDisplay(npc_line(n)))
            speak = discord.ui.Button(label="Speak", style=discord.ButtonStyle.primary)
            moves = discord.ui.Button(label="Moves", style=discord.ButtonStyle.secondary)
            fight = discord.ui.Button(label="Fight", style=discord.ButtonStyle.primary)
            edit  = discord.ui.Button(label="Edit", style=discord.ButtonStyle.secondary)
            dele  = discord.ui.Button(label="Delete", style=discord.ButtonStyle.danger)
            speak.callback = self._speak_cb(n["id"])
            moves.callback = self._moves_cb(n["id"])
            fight.callback = self._fight_cb(n["id"])
            edit.callback  = self._edit_cb(n["id"])
            dele.callback  = self._delete_cb(n["id"])
            box.add_item(discord.ui.ActionRow(speak, fight, moves, edit, dele))
        row = discord.ui.ActionRow()
        if len(npcs) < MAX_NPCS:
            add = discord.ui.Button(label="+ New NPC", style=discord.ButtonStyle.success)
            add.callback = self._add
            row.add_item(add)
        if pages > 1:
            prev = discord.ui.Button(label="◀", style=discord.ButtonStyle.secondary, disabled=self.page == 0)
            nxt  = discord.ui.Button(label="▶", style=discord.ButtonStyle.secondary, disabled=self.page >= pages - 1)
            prev.callback = lambda i: self._turn(i, -1)
            nxt.callback  = lambda i: self._turn(i, 1)
            row.add_item(prev)
            row.add_item(nxt)
        if row.children:
            box.add_item(row)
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

    async def _turn(self, interaction, step):
        self.page += step
        self.build()
        await interaction.response.edit_message(view=self, allowed_mentions=NO_PINGS)

    def _moves_cb(self, npc_id):
        async def cb(interaction):
            n = await self._get(interaction, npc_id)
            if n:
                view = NpcKitView(self.member, n)
                await interaction.response.send_message(view=view, ephemeral=True, allowed_mentions=NO_PINGS)
                view.origin  = interaction
                view.message = await interaction.original_response()
        return cb

    def _fight_cb(self, npc_id):
        async def cb(interaction):
            n = await self._get(interaction, npc_id)
            if n:
                await interaction.response.send_message(f"Who does **{n['name']}** fight?", view=FightPicker(n),
                                                        ephemeral=True)
        return cb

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


@discord.app_commands.command(name="npcs", description="Your NPCs: create them, speak as them and fight as them")
@discord.app_commands.guilds(GUILD_ID)
async def npcs_cmd(interaction: discord.Interaction):
    if not _allowed(interaction.user):
        await interaction.response.send_message(f"Only the **{NPC_ROLE}** role can use this.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    for n in db.get_custom_npcs(interaction.user.id):
        await refresh_image(interaction.client, n)
    await interaction.followup.send(view=NpcHubView(interaction.user), ephemeral=True, allowed_mentions=NO_PINGS)

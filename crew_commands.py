# ═══════════════════════════════════════════════════════════════════════════════
#  crew_commands.py  ·  /crew list and /crew details (crew card with the captain's Edit form)
#  Add to bot.py:
#      from crew_commands import crew_group
#      bot.tree.add_command(crew_group)
#
#  Add to db.py migrations list:
#      "ALTER TABLE crews ADD COLUMN description    TEXT",
#      "ALTER TABLE crews ADD COLUMN jolly_roger_url TEXT",
#      "ALTER TABLE crews ADD COLUMN ship_name       TEXT",
#      "ALTER TABLE crews ADD COLUMN ship_url        TEXT",
#      "ALTER TABLE crews ADD COLUMN motto           TEXT",
#
#  Add to db.py (paste alongside other crew functions):
#      def set_crew_details(crew_id, description=None, jolly_roger_url=None,
#                           ship_name=None, ship_url=None, motto=None):
#          fields = []; values = []
#          for col, val in [("description", description),
#                           ("jolly_roger_url", jolly_roger_url),
#                           ("ship_name", ship_name),
#                           ("ship_url", ship_url),
#                           ("motto", motto)]:
#              if val is not None:
#                  fields.append(f"{col}=?"); values.append(val)
#          if not fields: return
#          values.append(crew_id)
#          db.execute(f"UPDATE crews SET {', '.join(fields)} WHERE id=?", values)
#          db.commit()
# ═══════════════════════════════════════════════════════════════════════════════

import discord
import banners
import db
from config import GUILD_ID
from spyglass import invalidate_flag_cache


# ── Display helper ────────────────────────────────────────────────────────────

def _is_url(u):
    return bool(u) and u.startswith(("http://", "https://"))


CAPTAIN_ICON = "🏴‍☠️"   # no pirate hat emoji exists; swap for a custom emoji if one is uploaded
JOB_ICONS    = {"Doctor": "🩺", "Cook": "🍳", "Navigator": "🧭", "Helmsman": "🎡", "Musician": "🎵", "Shipwright": "🔨"}
NO_JOB_ICON  = "👤"


class CrewEditButton(discord.ui.DynamicItem[discord.ui.Button], template=r"crewedit:(?P<crew>.+)"):
    """The crew card's Edit button. Its custom id carries the crew id, so it keeps working
    after the bot restarts (registered with bot.add_dynamic_items)."""
    def __init__(self, crew_id: str):
        super().__init__(discord.ui.Button(label="Edit", style=discord.ButtonStyle.secondary,
                                           custom_id=f"crewedit:{crew_id}"))
        self.crew_id = crew_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["crew"])

    async def callback(self, interaction: discord.Interaction):
        crew = db.get_crew(self.crew_id)
        if not crew or str(crew["captain_id"]) != str(interaction.user.id):
            await interaction.response.send_message("Only the captain can edit the crew.", ephemeral=True)
            return
        await interaction.response.send_modal(CrewCardModal(crew))


def _crew_card(crew_row, guild: discord.Guild):
    """(view, files) for a crew card: one box with the name and description
    beside the jolly roger, the member list (captain first, each with a role icon), total
    bounty, and the ship line with the Edit button (captain only) beside it.
    The side bar takes the crew role's color."""
    members = db.get_crew_members(crew_row["id"])
    role    = guild.get_role(int(crew_row["id"])) if crew_row["id"].isdigit() else None
    color   = role.color.value if role and role.color.value else None
    captain = str(crew_row["captain_id"] or "")

    text = f"# {crew_row['name']}"
    if crew_row["description"]:
        text += f"\n{crew_row['description']}"

    lines = []
    for m in sorted(members, key=lambda m: m["id"] != captain):   # captain first
        member = guild.get_member(int(m["id"])) if m["id"].isdigit() else None
        name   = member.display_name if member else (m["name"] or m["id"])
        if m["id"] == captain:
            icon = CAPTAIN_ICON
        else:
            roles = {r.name for r in member.roles} if member else set()
            icon  = next((JOB_ICONS[j] for j in JOB_ICONS if j in roles), NO_JOB_ICON)
        lines.append(f"- {name} ({icon} ฿{m['bounty'] or 0:,})")
    roster = "**Members**\n" + ("\n".join(lines) or "*None*")
    total  = sum(m["bounty"] or 0 for m in members)

    edit = CrewEditButton(crew_row["id"])

    view  = discord.ui.LayoutView(timeout=None)
    files = []
    box   = discord.ui.Container(accent_colour=color)
    flag_file = banners.local_flag_path(crew_row["jolly_roger_url"])
    if flag_file:
        files.append(discord.File(flag_file, filename="flag.png"))
        flag = "attachment://flag.png"
    else:
        flag = crew_row["jolly_roger_url"] if _is_url(crew_row["jolly_roger_url"]) else None
    # title, description, members and total bounty in one block, so the flag sits beside all of it
    body = f"{text}\n\n{roster}\n\n**Total bounty:** ฿{total:,}"
    if flag:
        box.add_item(discord.ui.Section(discord.ui.TextDisplay(body), accessory=discord.ui.Thumbnail(flag)))
    else:
        box.add_item(discord.ui.TextDisplay(body))
    # ship line is the last line, with Edit beside it
    box.add_item(discord.ui.Section(
        discord.ui.TextDisplay(f"**Ship:** {crew_row['ship_name'] or '*none*'}"), accessory=edit))
    # banner goes last, at the bottom of the card
    path = banners.banner_path(crew_row["id"])
    if path:
        box.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem("attachment://banner.jpg")))
        files.append(discord.File(path, filename="banner.jpg"))

    view.add_item(box)
    return view, files


class CrewCardModal(discord.ui.Modal):
    """Captain's crew editor (Discord forms hold at most 5 fields). The banner can be an
    uploaded image or a link; either way it's cropped to a 5:1 strip and stored in
    data/banners/<crew_id>.jpg."""
    def __init__(self, crew_row):
        super().__init__(title="Edit crew")
        self.crew_id = crew_row["id"]
        self.desc_input = discord.ui.TextInput(label="Description", style=discord.TextStyle.paragraph,
                                               default=crew_row["description"] or "", max_length=300, required=False)
        self.ship_input = discord.ui.TextInput(label="Ship name", default=crew_row["ship_name"] or "",
                                               max_length=64, required=False)
        self.flag_upload = discord.ui.FileUpload(required=False, max_values=1)
        self.banner_upload = discord.ui.FileUpload(required=False, max_values=1)
        self.banner_link   = discord.ui.TextInput(label="…or a banner image link", required=False, max_length=500,
                                                  placeholder="Leave both empty to keep the current banner")
        self.add_item(self.desc_input)
        self.add_item(self.ship_input)
        self.add_item(discord.ui.Label(text="Jolly Roger: upload an image",
                                       description="Leave empty to keep the current flag",
                                       component=self.flag_upload))
        self.add_item(discord.ui.Label(text="Banner: upload an image", component=self.banner_upload))
        self.add_item(self.banner_link)

    async def on_submit(self, interaction: discord.Interaction):
        crew = db.get_crew(self.crew_id)
        if not crew:
            await interaction.response.send_message("This crew doesn't exist anymore.", ephemeral=True)
            return
        # reading uploads and downloading links can take longer than Discord's 3 seconds
        await interaction.response.defer()
        problems = []

        # description and ship name (empty clears them)
        db.db.execute("UPDATE crews SET description=?, ship_name=? WHERE id=?",
                      (str(self.desc_input.value).strip() or None, str(self.ship_input.value).strip() or None,
                       crew["id"]))
        db.db.commit()

        # jolly roger: an uploaded image replaces the flag; empty keeps the current one
        flag_up = self.flag_upload.values[0] if self.flag_upload.values else None
        if flag_up:
            try:
                invalidate_flag_cache(crew["jolly_roger_url"] or "")   # drop the old spyglass render
                db.db.execute("UPDATE crews SET jolly_roger_url=? WHERE id=?",
                              (banners.save_flag(crew["id"], await flag_up.read()), crew["id"]))
                db.db.commit()
            except Exception as e:
                problems.append(f"Couldn't read that Jolly Roger image ({type(e).__name__}), so the old flag was kept.")

        # banner: upload wins over link; both empty keeps the current one
        upload = self.banner_upload.values[0] if self.banner_upload.values else None
        link   = str(self.banner_link.value).strip()
        try:
            if upload:
                banners.save_banner(crew["id"], await upload.read())
            elif link:
                if not _is_url(link):
                    problems.append("The banner link needs to start with http:// or https://.")
                else:
                    data, problem = await banners.download_image(link)
                    if data:
                        banners.save_banner(crew["id"], data)
                    else:
                        problems.append(problem)
        except Exception as e:
            problems.append(f"Couldn't read that banner image ({type(e).__name__}), so the old banner was kept.")

        view, files = _crew_card(db.get_crew(crew["id"]), interaction.guild)
        await interaction.edit_original_response(view=view, attachments=files,
                                                 allowed_mentions=discord.AllowedMentions.none())
        if problems:
            await interaction.followup.send("\n".join(problems), ephemeral=True)


# ── Crew command group ────────────────────────────────────────────────────────

# ── Crew autocomplete (shared) ────────────────────────────────────────────────
# Use on any command option that picks a crew:
#     @discord.app_commands.autocomplete(crew=crew_name_autocomplete)
# The choice's value is the crew id; look it up with db.get_crew(value).

async def crew_name_autocomplete(interaction: discord.Interaction, current: str):
    """Player crews matching what's typed (no marine battleships). Value is the crew id."""
    try:
        crews = db.get_all_crews()
        return [
            discord.app_commands.Choice(name=c["name"], value=c["id"])
            for c in crews
            if current.lower() in c["name"].lower()
            and (c["ship_type"] if "ship_type" in c.keys() else None) != "battleship"
        ][:25]
    except (discord.NotFound, Exception):
        return []


async def all_ships_autocomplete(interaction: discord.Interaction, current: str):
    """Like crew_name_autocomplete but includes marine battleships."""
    try:
        crews = db.get_all_crews()
        return [
            discord.app_commands.Choice(name=c["name"], value=c["id"])
            for c in crews
            if current.lower() in c["name"].lower()
        ][:25]
    except (discord.NotFound, Exception):
        return []


crew_group = discord.app_commands.Group(
    name="crew",
    description="Crew information and management",
    guild_ids=[GUILD_ID],
)


@crew_group.command(name="list", description="List all crews and their bounties")
async def crew_list(interaction: discord.Interaction):
    crews = [c for c in db.get_all_crews() if not c["id"].startswith("battleship:")]
    # total bounty = members' current bounties added up (same as the crew card)
    totals = {c["id"]: sum(m["bounty"] or 0 for m in db.get_crew_members(c["id"])) for c in crews}
    crews.sort(key=lambda c: totals[c["id"]], reverse=True)
    lines = [f"**{c['name']}** · ฿{totals[c['id']]:,}" for c in crews]
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(
        discord.ui.TextDisplay("## Crews"),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay("\n".join(lines)[:4000] or "*No crews yet.*"),
    ))
    await interaction.response.send_message(view=view)


@crew_group.command(name="details", description="View a crew's details")
@discord.app_commands.describe(name="Crew name (leave empty for your own crew)")
@discord.app_commands.autocomplete(name=crew_name_autocomplete)
async def crew_details(interaction: discord.Interaction, name: str = None):
    if name:
        # autocomplete sends the crew id; a typed name still works
        crew = db.get_crew(name) or db.get_crew_by_name(name)
        if not crew:
            await interaction.response.send_message(
                f"No crew named **{name}** found.", ephemeral=True
            )
            return
    else:
        uid    = str(interaction.user.id)
        player = db.get_player(uid)
        if not player or not player["crew_id"]:
            await interaction.response.send_message(
                "You're not in a crew. Pass a crew name to look one up.", ephemeral=True
            )
            return
        crew = db.get_crew(player["crew_id"])
        if not crew:
            await interaction.response.send_message(
                "Couldn't find your crew.", ephemeral=True
            )
            return

    view, files = _crew_card(crew, interaction.guild)
    await interaction.response.send_message(view=view, files=files,
                                            allowed_mentions=discord.AllowedMentions.none())

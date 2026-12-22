# ═══════════════════════════════════════════════════════════════════════════════
#  crew_commands.py  ·  /crew set, /crew list and /crew details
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
import db
from config import GUILD_ID
from spyglass import invalidate_flag_cache


# ── Modal ─────────────────────────────────────────────────────────────────────

class CrewDetailsModal(discord.ui.Modal, title="Crew Details"):

    description = discord.ui.TextInput(
        label="Description",
        style=discord.TextStyle.paragraph,
        placeholder="Tell us about your crew...",
        max_length=300,
        required=False,
    )

    jolly_roger = discord.ui.TextInput(
        label="Jolly Roger URL",
        placeholder="https://  (image link for your crew's flag)",
        max_length=200,
        required=False,
    )

    ship_name = discord.ui.TextInput(
        label="Ship Name",
        placeholder="e.g. Thousand Sunny, Moby Dick...",
        max_length=64,
        required=False,
    )

    ship_url = discord.ui.TextInput(
        label="Ship Image URL",
        placeholder="https://  (image link for your ship)",
        max_length=200,
        required=False,
    )

    motto = discord.ui.TextInput(
        label="Motto",
        placeholder="Your crew's motto or any other detail...",
        max_length=100,
        required=False,
    )

    def __init__(self, crew_row):
        super().__init__()
        self.crew_id = crew_row["id"]
        if crew_row["description"]:
            self.description.default    = crew_row["description"]
        if crew_row["jolly_roger_url"]:
            self.jolly_roger.default    = crew_row["jolly_roger_url"]
        if crew_row["ship_name"]:
            self.ship_name.default      = crew_row["ship_name"]
        if crew_row["ship_url"]:
            self.ship_url.default       = crew_row["ship_url"]
        if crew_row["motto"]:
            self.motto.default          = crew_row["motto"]

    async def on_submit(self, interaction: discord.Interaction):
        old_crew = db.get_crew(self.crew_id)
        new_jr   = str(self.jolly_roger).strip() or None

        # if jolly roger URL changed, drop the cached render
        if old_crew and old_crew["jolly_roger_url"] != new_jr:
            invalidate_flag_cache(old_crew["jolly_roger_url"] or "")

        db.set_crew_details(
            self.crew_id,
            description     = str(self.description).strip()  or None,
            jolly_roger_url = new_jr,
            ship_name       = str(self.ship_name).strip()     or None,
            ship_url        = str(self.ship_url).strip()       or None,
            motto           = str(self.motto).strip()          or None,
        )
        await interaction.response.send_message(
            "Crew details updated!", ephemeral=True
        )


# ── Display helper ────────────────────────────────────────────────────────────

def _is_url(u):
    return bool(u) and u.startswith(("http://", "https://"))


def _crew_view(crew_row, guild: discord.Guild) -> discord.ui.LayoutView:
    """Crew card: flag beside the name and motto, info lines, crewmates, ship picture at the bottom.
    The side bar takes the crew role's color."""
    members = db.get_crew_members(crew_row["id"])
    role    = guild.get_role(int(crew_row["id"])) if crew_row["id"].isdigit() else None
    color   = role.color.value if role and role.color.value else 0x1a3f6b
    small   = discord.SeparatorSpacing.small

    top = [f"# {crew_row['name']}"]
    if crew_row["motto"]:
        top.append(f'*"{crew_row["motto"]}"*')
    top.append(crew_row["description"] or "*No description set.*")
    header = "\n".join(top)

    box = discord.ui.Container(accent_colour=color)
    if _is_url(crew_row["jolly_roger_url"]):
        box.add_item(discord.ui.Section(discord.ui.TextDisplay(header),
                                        accessory=discord.ui.Thumbnail(crew_row["jolly_roger_url"])))
    else:
        box.add_item(discord.ui.TextDisplay(header))
    box.add_item(discord.ui.Separator(spacing=small))

    info = []
    if crew_row["captain_id"]:
        info.append(f"**Captain:** <@{crew_row['captain_id']}>")
    info.append(f"**Bounty:** ฿{crew_row['bounty'] or 0:,}")
    if crew_row["ship_name"]:
        info.append(f"**Ship:** {crew_row['ship_name']}")
    box.add_item(discord.ui.TextDisplay("\n".join(info)))
    box.add_item(discord.ui.Separator(spacing=small))

    mates = " · ".join(f"<@{m['id']}>" for m in members) or "*None*"
    box.add_item(discord.ui.TextDisplay(f"**Crewmates ({len(members)})**\n{mates}"))

    if _is_url(crew_row["ship_url"]):
        box.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem(crew_row["ship_url"])))

    view = discord.ui.LayoutView()
    view.add_item(box)
    return view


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


@crew_group.command(name="set", description="Set your crew's details (captain only)")
async def crew_set(interaction: discord.Interaction):
    uid    = str(interaction.user.id)
    player = db.get_player(uid)

    if not player or not player["crew_id"]:
        await interaction.response.send_message(
            "You're not in a crew.", ephemeral=True
        )
        return

    crew = db.get_crew(player["crew_id"])
    if not crew or crew["captain_id"] != uid:
        await interaction.response.send_message(
            "Only the captain can edit crew details.", ephemeral=True
        )
        return

    await interaction.response.send_modal(CrewDetailsModal(crew))


@crew_group.command(name="list", description="List all crews and their bounties")
async def crew_list(interaction: discord.Interaction):
    crews = [c for c in db.get_all_crews() if not c["id"].startswith("battleship:")]
    crews.sort(key=lambda c: c["bounty"] or 0, reverse=True)
    lines = [f"**{c['name']}** · ฿{c['bounty'] or 0:,}" for c in crews]
    embed = discord.Embed(
        title="Crews",
        description="\n".join(lines)[:4096] or "*No crews yet.*",
        color=0x1a3f6b,
    )
    await interaction.response.send_message(embed=embed)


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

    await interaction.response.send_message(view=_crew_view(crew, interaction.guild),
                                            allowed_mentions=discord.AllowedMentions.none())

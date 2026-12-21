# ═══════════════════════════════════════════════════════════════════════════════
#  profile_commands.py  ·  /profile set and /profile show
#  Add to bot.py:
#      from profile_commands import profile_group
#      bot.tree.add_command(profile_group)
#
#  Add to db.py migrations list:
#      "ALTER TABLE players ADD COLUMN char_name     TEXT",
#      "ALTER TABLE players ADD COLUMN fighting_style TEXT",
#      "ALTER TABLE players ADD COLUMN summary        TEXT",
# ═══════════════════════════════════════════════════════════════════════════════

import discord
import db
from config import GUILD_ID


# ── Modal ─────────────────────────────────────────────────────────────────────

class ProfileModal(discord.ui.Modal, title="Set Your Profile"):

    char_name = discord.ui.TextInput(
        label="Character Name",
        placeholder="What's your character's name?",
        max_length=32,
        required=True,
    )

    epithet = discord.ui.TextInput(
        label="Epithet",
        placeholder='e.g. Pirate King, Hawk-Eye, Dark King...',
        max_length=48,
        required=False,
    )

    fighting_style = discord.ui.TextInput(
        label="Fighting Style",
        placeholder="e.g. Santoryu, Black Leg Style, Rokushiki...",
        max_length=64,
        required=False,
    )

    summary = discord.ui.TextInput(
        label="Summary",
        style=discord.TextStyle.paragraph,
        placeholder="A short description of your character...",
        max_length=150,
        required=False,
    )

    async def on_submit(self, interaction: discord.Interaction):
        uid = str(interaction.user.id)
        db.set_profile(
            uid,
            char_name     = str(self.char_name).strip(),
            epithet       = str(self.epithet).strip() or None,
            fighting_style= str(self.fighting_style).strip() or None,
            summary       = str(self.summary).strip() or None,
        )

        await interaction.response.send_message(
            view=_profile_view(interaction.user, db.get_player(uid)), ephemeral=True
        )


# ── Display helper ────────────────────────────────────────────────────────────

# Marine ranks, highest first. A marine's rank is the first of these roles they have.
MARINE_RANKS = ["Fleet Admiral", "Admiral", "Vice Admiral", "Rear Admiral", "Commodore", "Commander"]
JOBS         = ["Doctor", "Cook", "Navigator", "Helmsman", "Musician"]


def _profile_view(member: discord.Member, player_row) -> discord.ui.LayoutView:
    role_names = {r.name for r in getattr(member, "roles", [])}
    name    = player_row["char_name"] or member.display_name
    epithet = player_row["epithet"]
    heading = f'# {name} "{epithet}"' if epithet else f"# {name}"

    crew = db.get_crew(player_row["crew_id"]) if player_row["crew_id"] else None
    job  = next((j for j in JOBS if j in role_names), "None")
    if "Marine" in role_names:
        third = f"**Rank:** {next((r for r in MARINE_RANKS if r in role_names), 'Unranked')}"
    else:
        third = f"**Bounty:** ฿{player_row['bounty'] or 0:,}"

    lines = []
    if player_row["summary"]:
        lines.append(f"*{player_row['summary']}*")
    lines.append(f"**Crew:** {crew['name'] if crew else 'No crew'}")
    lines.append(third)
    lines.append(f"**Job:** {job}")
    if player_row["fighting_style"]:
        lines.append(f"**Fighting Style:** {player_row['fighting_style']}")

    view = discord.ui.LayoutView()
    view.add_item(discord.ui.Container(discord.ui.Section(
        discord.ui.TextDisplay(heading),
        discord.ui.TextDisplay("\n".join(lines)),
        accessory=discord.ui.Thumbnail(member.display_avatar.url),
    )))
    return view


# ── Profile command group ─────────────────────────────────────────────────────

profile_group = discord.app_commands.Group(
    name="profile",
    description="View and edit your character profile",
    guild_ids=[GUILD_ID],
)


@profile_group.command(name="set", description="Set your character profile")
async def profile_set(interaction: discord.Interaction):
    uid = str(interaction.user.id)
    if not db.get_player(uid):
        await interaction.response.send_message(
            "Register first — pick your allegiance from the role picker.", ephemeral=True
        )
        return

    player = db.get_player(uid)
    modal  = ProfileModal()

    # pre-fill with existing values so the user only edits what they want
    if player["char_name"]:
        modal.char_name.default = player["char_name"]
    if player["epithet"]:
        modal.epithet.default = player["epithet"]
    if player["fighting_style"]:
        modal.fighting_style.default = player["fighting_style"]
    if player["summary"]:
        modal.summary.default = player["summary"]

    await interaction.response.send_modal(modal)


@profile_group.command(name="show", description="View a player's profile")
@discord.app_commands.describe(target="Player to look up (leave empty for your own)")
async def profile_show(interaction: discord.Interaction, target: discord.Member = None):
    member = target or interaction.user
    uid    = str(member.id)
    player = db.get_player(uid)

    if not player:
        name = "You are" if not target else f"{member.display_name} is"
        await interaction.response.send_message(
            f"{name} not registered yet.", ephemeral=True
        )
        return

    await interaction.response.send_message(view=_profile_view(member, player), ephemeral=True)

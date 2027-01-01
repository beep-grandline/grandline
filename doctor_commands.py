# ═══════════════════════════════════════════════════════════════════════════════
#  doctor_commands.py  ·  /doctor treat — crew medical care, uses up medicine
#  Add to bot.py:
#      from doctor_commands import doctor_group
#      bot.tree.add_command(doctor_group)
# ═══════════════════════════════════════════════════════════════════════════════

import discord
import db
from config import GUILD_ID

BANDAGE_FRACTION = 0.40   # share of max HP a bandage restores


def _is_doctor(member: discord.Member) -> bool:
    return any(role.name.lower() == "doctor" for role in getattr(member, "roles", []))


def _treatment(hp, max_hp):
    """(medicine used up, HP restored) for someone in this condition."""
    if hp <= 0:                 # knocked out: needs everything
        return ["adrenaline shot", "bandage", "salve"], max_hp
    if hp <= max_hp / 2:        # badly hurt
        return ["bandage"], round(max_hp * BANDAGE_FRACTION)
    return ["salve"], max_hp    # lightly hurt


doctor_group = discord.app_commands.Group(
    name="doctor",
    description="Treat your crewmates",
    guild_ids=[GUILD_ID],
)


@doctor_group.command(name="treat", description="Heal someone with the medicine their condition needs")
@discord.app_commands.describe(target="Who to treat")
async def doctor_treat(interaction: discord.Interaction, target: discord.Member):
    uid, tid = str(interaction.user.id), str(target.id)
    hp, max_hp = db.get_player_hp(tid)
    needed, amount = _treatment(hp, max_hp)
    have    = {i["name"].lower() for i in db.get_inventory(uid)}
    missing = [m for m in needed if m not in have]
    error   = None
    if not db.get_player(uid):
        error = "Register first — pick your allegiance from the role picker."
    elif not _is_doctor(interaction.user):
        error = "Only a **Doctor** can do that."
    elif not db.get_player(tid):
        error = f"{target.display_name} isn't registered yet."
    elif db.get_battle_by_player(tid):
        error = f"{target.display_name} is in a battle. Treat them once it's over."
    elif hp >= max_hp:
        error = f"{target.display_name} is already at full HP."
    elif missing:
        error = (f"{target.display_name} is at {hp}/{max_hp} HP and needs: **{', '.join(needed)}**.\n"
                 f"You're missing: **{', '.join(missing)}**.")
    if error:
        await interaction.response.send_message(error, ephemeral=True)
        return

    for medicine in needed:
        db.remove_inventory_item(uid, medicine)
    new_hp, max_hp, _ = db.heal_player(tid, amount)
    await interaction.response.send_message(
        f"🩺 {interaction.user.mention} treated {target.mention} with {', '.join(needed)} ({new_hp}/{max_hp} HP)")

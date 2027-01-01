# ═══════════════════════════════════════════════════════════════════════════════
#  doctor_commands.py  ·  /doctor treat — crew medical care, uses up medicine
#  Add to bot.py:
#      from doctor_commands import doctor_group
#      bot.tree.add_command(doctor_group)
# ═══════════════════════════════════════════════════════════════════════════════

import discord
import db
from config import GUILD_ID

# One step per treatment: each medicine heals up to this share of max HP.
STEPS = [(0.30, "bandage"), (0.70, "salve"), (1.00, "burn ointment")]


def _is_doctor(member: discord.Member) -> bool:
    return any(role.name.lower() == "doctor" for role in getattr(member, "roles", []))


def _treatment(hp, max_hp):
    """(medicine, HP it heals them up to) for the next step someone needs."""
    for upto, medicine in STEPS:
        goal = round(max_hp * upto)
        if hp < goal:
            return medicine, goal
    return None, max_hp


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
    medicine, goal = _treatment(hp, max_hp)
    have    = {i["name"].lower() for i in db.get_inventory(uid)}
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
    elif medicine not in have:
        error = f"{target.display_name} is at {hp}/{max_hp} HP and needs **{medicine}**, which you don't have."
    if error:
        await interaction.response.send_message(error, ephemeral=True)
        return

    db.remove_inventory_item(uid, medicine)
    new_hp, max_hp, _ = db.heal_player(tid, goal - hp)
    await interaction.response.send_message(
        f"🩺 {interaction.user.mention} treated {target.mention} with {medicine} ({new_hp}/{max_hp} HP)")

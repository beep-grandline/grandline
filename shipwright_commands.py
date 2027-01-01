# ═══════════════════════════════════════════════════════════════════════════════
#  shipwright_commands.py  ·  /repair — Shipwrights fix their crew's ship
#  Uses up nails; needs a mallet, which is kept.
# ═══════════════════════════════════════════════════════════════════════════════

import discord
import db
from config import GUILD_ID

HP_PER_NAIL = 50   # the shop sells nails one at a time


@discord.app_commands.command(name="repair", description="Repair your crew's ship (Shipwright only, needs a mallet and nails)")
@discord.app_commands.guilds(GUILD_ID)
async def repair_cmd(interaction: discord.Interaction):
    uid    = str(interaction.user.id)
    player = db.get_player(uid)
    items  = {i["name"].lower(): i["qty"] for i in db.get_inventory(uid)}
    nails  = items.get("nails", 0)
    error  = None
    if not any(r.name == "Shipwright" for r in interaction.user.roles):
        error = "Only a **Shipwright** can do that."
    elif not player or not player["crew_id"]:
        error = "You need to be in a crew."
    elif not items.get("mallet") or not nails:
        error = "You need a **mallet** and some **nails** to repair the ship."
    else:
        hp, max_hp = db.get_ship_hp(player["crew_id"])
        if hp >= max_hp:
            error = "Your ship is already at full HP."
    if error:
        await interaction.response.send_message(error, ephemeral=True)
        return

    used = min(nails, -(-(max_hp - hp) // HP_PER_NAIL))   # rounded up
    db.remove_inventory_item(uid, "nails", used)
    new_hp = db.repair_ship(player["crew_id"], used * HP_PER_NAIL)
    await interaction.response.send_message(
        f"🔨 {interaction.user.mention} repaired the ship with {used} nail{'s' if used != 1 else ''} ({new_hp}/{max_hp} HP)")

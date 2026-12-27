# ═══════════════════════════════════════════════════════════════════════════════
#  fish_commands.py  ·  /fish — cast a line from a ship or a coastal tile
#  Fish come from data/fish.csv; caught fish go into the inventory.
# ═══════════════════════════════════════════════════════════════════════════════

import asyncio
import csv
import random

import discord
import db
import game
from config import GUILD_ID

FISH_FILE = "data/fish.csv"

# Behind the scenes a cast rolls a wait of 0..CAST_ROLL_MAX seconds. A wait over
# BITE_WINDOW means nothing bit: the player hears back after BITE_WINDOW with no fish.
# With 100 and 60, 40% of casts come back empty.
CAST_ROLL_MAX = 100
BITE_WINDOW   = 60

# When something bites: chance it's junk instead of a fish.
DUD_CHANCE = 0.15
DUDS = ["an old boot", "a soggy piece of driftwood", "a clump of seaweed", "a rusty tin can",
        "a broken bottle", "a tangle of old fishing line"]

# Odds of each rarity when a fish bites (weights, not percentages).
RARITY_WEIGHTS = {"common": 55, "uncommon": 28, "rare": 12, "epic": 4, "legendary": 1}

_casting = set()   # player ids with a line in the water


def load_fish():
    """Rows of data/fish.csv as dicts: name, size, water, rarity, price (int or None)."""
    with open(FISH_FILE, newline="", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if (r.get("name") or "").strip()]
    for r in rows:
        p = (r.get("price") or "").replace(",", "").strip()
        r["price"] = int(p) if p.isdigit() else None
    return rows


def _fishing_spot(player):
    """'ship' if aboard the crew's ship, 'coast' if standing on an island tile next to the
    sea, otherwise None."""
    if player["following_id"] == "ship" and player["crew_id"]:
        return "ship"
    try:
        from map_render import _cache, _load_map
        _load_map()
        hex_lookup = _cache["hex_lookup"]
    except Exception:
        return None
    q, r = game.get_position(str(player["id"]))
    if hex_lookup.get((q, r)) != "island":
        return None
    if any(hex_lookup.get(n) != "island" for n in game.adjacent_hexes(q, r)):
        return "coast"
    return None


def _roll_fish(spot):
    """Picks a fish. From a ship only saltwater fish bite; from the coast anything can."""
    pool = [f for f in load_fish() if spot == "coast" or "salt" in f["water"]]
    weights = [RARITY_WEIGHTS.get(f["rarity"], 1) / sum(1 for g in pool if g["rarity"] == f["rarity"])
               for f in pool]
    return random.choices(pool, weights=weights, k=1)[0]


@discord.app_commands.command(name="fish", description="Cast a line from your ship or the coast")
@discord.app_commands.guilds(GUILD_ID)
async def fish_cmd(interaction: discord.Interaction):
    uid    = str(interaction.user.id)
    player = db.get_player(uid)
    if not player:
        await interaction.response.send_message("Register first — pick your allegiance from the role picker.", ephemeral=True)
        return
    if uid in _casting:
        await interaction.response.send_message("You already have a line in the water.", ephemeral=True)
        return
    spot = _fishing_spot(player)
    if not spot:
        await interaction.response.send_message(
            "You need to be on a ship or standing on the coast to fish.", ephemeral=True)
        return

    _casting.add(uid)
    try:
        await interaction.response.send_message("🎣 You cast your line and wait...", ephemeral=True)
        roll = random.uniform(0, CAST_ROLL_MAX)
        await asyncio.sleep(min(roll, BITE_WINDOW))

        if roll > BITE_WINDOW:
            await interaction.followup.send("🎣 Nothing's biting. You reel in an empty line.", ephemeral=True)
        elif random.random() < DUD_CHANCE:
            await interaction.followup.send(f"🎣 Something tugs! ...you reel in {random.choice(DUDS)}.", ephemeral=True)
        else:
            fish = _roll_fish(spot)
            db.add_inventory_item(uid, fish["name"], 1, [])
            stars = {"rare": " ✨", "epic": " 🌟", "legendary": " 🏆"}.get(fish["rarity"], "")
            await interaction.followup.send(
                f"🎣 You caught a **{fish['size']} {fish['name']}**!{stars}\n-# {fish['rarity'].title()} · added to your inventory",
                ephemeral=True)
    finally:
        _casting.discard(uid)

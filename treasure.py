# ═══════════════════════════════════════════════════════════════════════════════
#  treasure.py  ·  random berries found while exploring
#  Normal islands: a small chance on every step walked.
#  Unknown islands: a big chance on stepping ashore, one try per player,
#  per island, per day (boarding is free, so it would be farmable otherwise).
# ═══════════════════════════════════════════════════════════════════════════════

import datetime
import random
import time
import db
import map_render

STEP_CHANCE     = 0.05
UNKNOWN_CHANCE  = 0.50
CHEST_BERRIES   = (500, 3_000)
BIG_CHEST       = 25_000
LUCKY_MAX       = 0.75   # best odds a lucky meal can give (it doubles the chance)
BIG_CHEST_ODDS  = 0.02   # share of finds that are the big chest


def search(player_id, q, r, ashore=False):
    """Rolls for treasure on a land tile. Pays the player and returns the message, or None.
    ashore: True when they just stepped off the ship, False for a walking step."""
    map_render._load_map()
    island  = map_render._cache["island_names"].get((q, r))
    unknown = bool(island) and island.startswith("Unknown")
    if not island or unknown != ashore:
        return None
    if unknown and not db.claim_treasure_try(player_id, island, datetime.date.today().isoformat()):
        return None
    chance = UNKNOWN_CHANCE if unknown else STEP_CHANCE
    if (db.get_player(player_id)["luck_until"] or 0) > time.time():   # lucky meal
        chance = min(LUCKY_MAX, chance * 2)
    if random.random() >= chance:
        return None

    big    = random.random() < BIG_CHEST_ODDS
    amount = BIG_CHEST if big else random.randint(*CHEST_BERRIES)
    db.add_berry(player_id, amount)
    return f"💰 You found a {'huge ' if big else ''}chest with ฿{amount:,}!"

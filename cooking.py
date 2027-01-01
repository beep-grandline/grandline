# ═══════════════════════════════════════════════════════════════════════════════
#  cooking.py  ·  what a mix of ingredient categories does when it's cooked
#  A mix is a sorted list of 1–3 categories, e.g. ["Meat", "Meat", "Seasoning"].
#  An ingredient's category is category2 in data/items.csv; everything in
#  data/fish.csv is Fish.
# ═══════════════════════════════════════════════════════════════════════════════

import csv
import random
import time
import db
import game

CATEGORIES = ["Meat", "Fish", "Dairy", "Grain", "Produce", "Fungus", "Seasoning", "Sweet"]
MIX_SIZE   = 3

# Effects: stats = multipliers for the next battle, regen = hours of faster HP recovery,
# walk = walking moves, heal = HP right away, luck = hours of better treasure odds.
# The key is the mix, sorted.
RECIPES = {
    ("Grain", "Meat", "Produce"):       {"stats": {"atk": 1.10, "defense": 1.10, "spd": 1.10}},
    ("Meat", "Meat", "Seasoning"):      {"stats": {"atk": 1.20}},
    ("Meat", "Seasoning", "Seasoning"): {"stats": {"atk": 1.30, "defense": 0.85}},
    ("Dairy", "Dairy", "Grain"):        {"stats": {"defense": 1.20}},
    ("Grain", "Sweet", "Sweet"):        {"stats": {"spd": 1.20}},
    ("Dairy", "Fish", "Fish"):          {"regen": 8},
    ("Fish", "Grain", "Grain"):         {"walk": 4},
    ("Dairy", "Produce", "Sweet"):      {"heal": 15},
    ("Dairy", "Fungus", "Grain"):       {"luck": 4},
    ("Fungus", "Fungus", "Sweet"):      {"random": True},
}

# Any other mix: a small effect from its main category (ties go to the first in CATEGORIES).
SMALL = {
    "Meat":      {"stats": {"atk": 1.05}},
    "Fish":      {"regen": 2},
    "Dairy":     {"stats": {"defense": 1.05}},
    "Grain":     {"walk": 1},
    "Produce":   {"heal": 5},
    "Fungus":    {"luck": 1},
    "Seasoning": {"stats": {"atk": 1.08, "defense": 0.95}},
    "Sweet":     {"stats": {"spd": 1.05}},
}

# What the random mix can turn into, each equally likely.
RANDOM_EFFECTS = [
    {"stats": {"atk": 1.25, "defense": 1.25, "spd": 1.25}},
    {"heal": 30},
    {"walk": 4},
    {"stats": {"atk": 0.80, "defense": 0.80, "spd": 0.80}},
    {"stats": {"spd": 0.80}},
]

STAT_NAMES = {"atk": "attack", "defense": "defense", "spd": "speed"}


def effect_of(mix):
    mix = sorted(mix)
    return RECIPES.get(tuple(mix)) or SMALL[max(CATEGORIES, key=mix.count)]


def describe(effect):
    """Short text for an effect, e.g. "+20% attack next battle"."""
    if effect.get("random"):
        return "Random: could be great, could be awful"
    if "stats" in effect:
        mults = effect["stats"]
        if len(mults) == 3:
            return f"{round((mults['atk'] - 1) * 100):+d}% to all stats next battle"
        return ", ".join(f"{round((m - 1) * 100):+d}% {STAT_NAMES[s]}" for s, m in mults.items()) + " next battle"
    if "regen" in effect:
        return f"{game.HP_REGEN_BOOSTED} HP an hour for {effect['regen']} hours"
    if "walk" in effect:
        return f"+{effect['walk']} walking move{'s' if effect['walk'] != 1 else ''}"
    if "heal" in effect:
        return f"Restores {effect['heal']} HP (not at 0 HP)"
    return f"Better treasure odds for {effect['luck']} hour{'s' if effect['luck'] != 1 else ''}"


def apply(uid, mix):
    """Give a player the mix's effect. Returns what happened."""
    effect = effect_of(mix)
    if effect.get("random"):
        effect = random.choice(RANDOM_EFFECTS)
    if "stats" in effect:
        db.set_meal_buff(uid, effect["stats"])   # replaces any earlier meal's boost
    elif "regen" in effect:
        db.set_recovery_until(uid, time.time() + effect["regen"] * 3600)
    elif "walk" in effect:
        db.add_walk_rolls(uid, effect["walk"], game.WALK_ROLL_OVERFILL)
    elif "luck" in effect:
        db.set_luck_until(uid, time.time() + effect["luck"] * 3600)
    elif db.get_player_hp(uid)[0] <= 0:
        return "No effect at 0 HP. Only a Doctor can help now."
    else:
        db.heal_player(uid, effect["heal"])
    return describe(effect)


# ── Ingredients ───────────────────────────────────────────────────────────────

def ingredients():
    """{item name in lowercase: (category, price)} for everything that can be cooked."""
    from fish_commands import load_fish
    out = {f["name"].lower(): ("Fish", f["price"] or 0) for f in load_fish()}
    with open("data/items.csv", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            name, cat = (row["name"] or "").lower(), (row["category2"] or "").title()
            if cat in CATEGORIES and name not in out:
                price = (row["price"] or "").replace("$", "").replace(",", "")
                out[name] = (cat, int(price) if price.isdigit() else 0)
    return out


def take_ingredients(uid, mix):
    """Uses up one item per category in the mix, cheapest first.
    Returns (items used, missing categories); nothing is used if anything is missing."""
    known = ingredients()
    stock = sorted((known[i["name"].lower()][1], i["name"], known[i["name"].lower()][0], i["qty"])
                   for i in db.get_inventory(uid) if i["name"].lower() in known)
    used, missing = [], []
    for cat in CATEGORIES:
        need = mix.count(cat)
        have = [name for _, name, c, qty in stock if c == cat for _ in range(min(qty, need))]
        used    += have[:need]
        missing += [cat] * (need - len(have[:need]))
    if missing:
        return [], missing
    for name in used:
        db.remove_inventory_item(uid, name)
    return used, []


def mix_text(mix):
    """["Meat", "Meat", "Seasoning"] -> "2 Meat + 1 Seasoning"."""
    return " + ".join(f"{mix.count(c)} {c}" for c in CATEGORIES if c in mix)

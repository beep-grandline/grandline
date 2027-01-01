# ═══════════════════════════════════════════════════════════════════════════════
#  shops.py  ·  which shop is on which tile
#  What a shop sells: data/shops.json (prices come from data/items.csv).
#  Where it is: map.json tile meta `"shops": ["milkstand"]`, same idea as `npcs`.
# ═══════════════════════════════════════════════════════════════════════════════

import json


def load_shops():
    """{shop id: shop}"""
    with open("data/shops.json", encoding="utf-8") as f:
        return json.load(f)


def get_shops_at(q, r):
    """The shops placed on tile (q, r)."""
    from map_render import get_tile_meta   # lazy import avoids circular load
    ids = (get_tile_meta(q, r) or {}).get("shops", [])
    if not ids:
        return []
    shops = load_shops()
    return [shops[i] for i in ids if i in shops]

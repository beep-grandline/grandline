# ═══════════════════════════════════════════════════════════════════════════════
#  map_faces.py  ·  small round profile pictures for players standing on land
# ═══════════════════════════════════════════════════════════════════════════════

import asyncio
import io
from PIL import Image, ImageDraw, ImageOps
import db
import game
import map_render

FACE_PX      = 64
OWN_BORDER   = "#F0D060"   # the player looking at the map
OTHER_BORDER = "#202020"

_faces: dict = {}   # player id -> (avatar key, picture); replaced when their avatar changes


def _round(picture: Image.Image, border: str) -> Image.Image:
    """The picture cropped to a circle with a border, smooth at the edges."""
    big  = FACE_PX * 4
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, big - 1, big - 1), fill=255)
    face = picture.resize((big, big)).convert("RGBA")
    ImageDraw.Draw(face).ellipse((0, 0, big - 1, big - 1), outline=border, width=big // 11)
    face.putalpha(mask)
    return face.resize((FACE_PX, FACE_PX), Image.LANCZOS)


async def _picture(member):
    """A member's avatar, downloaded once per avatar. None if it can't be loaded."""
    asset  = member.display_avatar
    cached = _faces.get(member.id)
    if cached and cached[0] == asset.key:
        return cached[1]
    try:
        data = await asyncio.wait_for(asset.replace(size=64, format="png").read(), 1.5)
        picture = ImageOps.fit(Image.open(io.BytesIO(data)).convert("RGB"), (FACE_PX, FACE_PX))
    except Exception:
        return None
    _faces[member.id] = (asset.key, picture)
    return picture


async def faces_near(uid: str, guild, view_radius) -> list:
    """[(q, r, picture or None, is_self)] for every player on land in view, the viewer last
    so they're drawn on top."""
    map_render._load_map()
    land   = map_render._cache["hex_lookup"]
    pq, pr = game.get_position(uid)
    found  = []
    for p in db.get_all_players():
        q, r = game.get_position(p["id"])
        if land.get((q, r)) != "island" or game._hex_dist(q, r, pq, pr) > view_radius + 1:
            continue
        member = guild.get_member(int(p["id"])) if guild and str(p["id"]).isdigit() else None
        if member or p["id"] == uid:   # skip players who left the server
            found.append((q, r, member, p["id"] == uid))
    found.sort(key=lambda f: f[3])
    async def load(member, me):
        picture = await _picture(member) if member else None
        return picture and _round(picture, OWN_BORDER if me else OTHER_BORDER)
    pictures = await asyncio.gather(*(load(member, me) for _, _, member, me in found))
    return [(q, r, picture, me) for (q, r, _, me), picture in zip(found, pictures)]

# ═══════════════════════════════════════════════════════════════════════════════
#  banners.py  ·  crew banners: crop an uploaded image to a 5:1 strip, shrink it,
#  and keep it on disk in data/banners/<crew_id>.jpg
# ═══════════════════════════════════════════════════════════════════════════════

import io
import os

from PIL import Image

BANNER_DIR    = "data/banners"
BANNER_SIZE   = (400, 80)     # 5:1, small enough to stay around 10–20 KB
BANNER_RATIO  = BANNER_SIZE[0] / BANNER_SIZE[1]
BANNER_QUALITY = 80


def banner_path(crew_id):
    """Path of the crew's stored banner, or None if it has none."""
    path = os.path.join(BANNER_DIR, f"{crew_id}.jpg")
    return path if os.path.exists(path) else None


def save_banner(crew_id, data: bytes) -> str:
    """Center-crops the image to 5:1, shrinks it and saves it as a JPEG. Returns the path.
    Animated images keep only their first frame."""
    img = Image.open(io.BytesIO(data))
    img.seek(0)
    img = img.convert("RGB")
    w, h = img.size
    if w / h > BANNER_RATIO:           # too wide: trim the sides
        new_w = int(h * BANNER_RATIO)
        left  = (w - new_w) // 2
        img   = img.crop((left, 0, left + new_w, h))
    else:                              # too tall: trim top and bottom
        new_h = int(w / BANNER_RATIO)
        top   = (h - new_h) // 2
        img   = img.crop((0, top, w, top + new_h))
    img = img.resize(BANNER_SIZE, Image.LANCZOS)
    os.makedirs(BANNER_DIR, exist_ok=True)
    path = os.path.join(BANNER_DIR, f"{crew_id}.jpg")
    img.save(path, "JPEG", quality=BANNER_QUALITY, optimize=True)
    return path

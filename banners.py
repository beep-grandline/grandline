# ═══════════════════════════════════════════════════════════════════════════════
#  banners.py  ·  crew banners: crop an uploaded image to a 5:1 strip, resize it,
#  and keep it on disk in data/banners/<crew_id>.jpg
# ═══════════════════════════════════════════════════════════════════════════════

import io
import os

import aiohttp

from PIL import Image

BANNER_DIR    = "data/banners"
FLAG_DIR      = "data/flags"
FLAG_MAX      = 512           # longest side of a stored jolly roger
FLAG_PREFIX   = "file:"       # jolly_roger_url value for an uploaded flag: "file:data/flags/<id>.png"
BANNER_SIZE   = (1200, 240)   # 5:1. Discord stretches banners to the box width (and 2x on
                              # high-res screens), so a small file looks blurry; ~60–120 KB
BANNER_RATIO  = BANNER_SIZE[0] / BANNER_SIZE[1]
BANNER_QUALITY = 90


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


async def download_image(url):
    """Fetches an image link. Returns (bytes, None) or (None, reason)."""
    # many image hosts refuse requests that don't look like a browser
    headers = {"User-Agent": "Mozilla/5.0 (compatible; GrandLineBot/1.0)", "Accept": "image/*,*/*"}
    try:
        async with aiohttp.ClientSession(headers=headers) as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=20)) as resp:
                if resp.status != 200:
                    return None, f"The banner link returned an error (HTTP {resp.status}), so the old banner was kept."
                if (resp.content_length or 0) > 10_000_000:
                    return None, "That banner image is over 10 MB, so the old banner was kept."
                kind = resp.headers.get("Content-Type", "")
                data = await resp.read()   # the whole body
    except Exception as e:
        return None, f"Couldn't download the banner link ({type(e).__name__}), so the old banner was kept."
    if not kind.startswith("image/"):
        return None, (f"That link is a web page ({kind or 'unknown type'}), not an image. "
                      "Right-click the image and copy its image address instead.")
    return data, None


def save_flag(crew_id, data: bytes) -> str:
    """Stores an uploaded jolly roger as a PNG (keeps transparency), shrunk to at most
    FLAG_MAX on its longest side. Returns the value to save as the crew's jolly_roger_url."""
    img = Image.open(io.BytesIO(data))
    img.seek(0)
    img = img.convert("RGBA")
    img.thumbnail((FLAG_MAX, FLAG_MAX), Image.LANCZOS)
    os.makedirs(FLAG_DIR, exist_ok=True)
    path = os.path.join(FLAG_DIR, f"{crew_id}.png")
    img.save(path, "PNG", optimize=True)
    return FLAG_PREFIX + path


def delete_crew_images(crew_id, jolly_roger_url=None):
    """Remove a crew's stored banner and uploaded flag (on disband)."""
    for path in (banner_path(crew_id), local_flag_path(jolly_roger_url)):
        if path:
            os.remove(path)


def local_flag_path(jolly_roger_url):
    """File path of an uploaded flag, or None if the crew's flag is a web link / unset / missing."""
    if jolly_roger_url and jolly_roger_url.startswith(FLAG_PREFIX):
        path = jolly_roger_url[len(FLAG_PREFIX):]
        return path if os.path.exists(path) else None
    return None

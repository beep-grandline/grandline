# ═══════════════════════════════════════════════════════════════════════════════
#  kit_commands.py  ·  /moves — your kit as one box with edit/delete/add buttons
#  Add to bot.py:
#      from kit_commands import moves_cmd
#      bot.tree.add_command(moves_cmd)
# ═══════════════════════════════════════════════════════════════════════════════

import discord
import db
from config import GUILD_ID

# ── Pool stat system ──────────────────────────────────────────────────────────
# Each move spends POOL_TOTAL points across Power / Accuracy / Speed, each stat
# between STAT_MIN and STAT_MAX. Keywords are separate riders, not stat points.
# Score → battle effect (kept in sync with battle.py's mapping):
#   Power    p → damage ×(0.7 + 0.1·(p−1))    → 0.70 .. 1.20
#   Accuracy a → hit chance 55 + 8·(a−1) %     → 55 .. 95
#   Speed    s → evasion 7·(s−1)% + pierce 3·(s−1)% + initiative

POOL_TOTAL = 10
STAT_MIN   = 1
STAT_MAX   = 6
MAX_MOVES  = 4


def dmg_mult(power):     return round(0.7 + 0.1 * (power - 1), 2)   # 0.70 .. 1.20
def hit_pct(accuracy):   return 55 + 8 * (accuracy - 1)            # 55 .. 95
def evasion_pct(speed):  return max(0, 7 * (speed - 1))            # 0 .. 35
def pierce_pct(speed):   return max(0, 3 * (speed - 1))            # 0 .. 15


KEYWORDS = {
    "RISKY":  {"desc": "You take 20% of the damage you deal as recoil.",   "recoil": 0.20},
    "SLASH":  {"desc": "Makes this a slash attack (needs a bladed weapon).",   "attack_type": "slash"},
    "PIERCE": {"desc": "Makes this a pierce attack (needs a piercing weapon).", "attack_type": "pierce"},
}


# Weapons (inventory item names) that unlock SLASH / PIERCE moves.
SLASH_WEAPONS  = {"sword", "naginata", "scythe", "axe", "knife"}
PIERCE_WEAPONS = {"spear", "pistol", "shotgun", "rifle"}


def weapon_keywords(player_id):
    """The weapon keywords this player's inventory unlocks: a set holding SLASH and/or PIERCE."""
    names = {i["name"].lower() for i in db.get_inventory(player_id)}
    out = set()
    if names & SLASH_WEAPONS:
        out.add("SLASH")
    if names & PIERCE_WEAPONS:
        out.add("PIERCE")
    return out


def build_pool_move(name, power, accuracy, speed, keywords, unlocked=None):
    """
    Build a move from three pool scores + keyword list.
    unlocked: set of weapon keywords the player may use (from weapon_keywords);
    None skips the weapon check (NPCs).
    Returns a result dict: name, stats, keywords, errors, warnings.
    """
    errors   = []
    warnings = []

    for label, v in (("Power", power), ("Accuracy", accuracy), ("Speed", speed)):
        if not isinstance(v, int) or not (STAT_MIN <= v <= STAT_MAX):
            errors.append(f"{label} must be a whole number from {STAT_MIN} to {STAT_MAX}.")

    nums  = [v for v in (power, accuracy, speed) if isinstance(v, int)]
    total = sum(nums)
    if not errors and total > POOL_TOTAL:
        errors.append(
            f"You can spend at most {POOL_TOTAL} points across the three stats — "
            f"yours total {total}."
        )

    kws         = []
    attack_type = "blunt"
    recoil      = 0.0
    for raw in keywords:
        k = raw.strip().upper()
        if not k:
            continue
        if k not in KEYWORDS:
            errors.append(f"Unknown keyword `{k}`.")
            continue
        if k in kws:
            continue
        if unlocked is not None and k == "SLASH" and k not in unlocked:
            errors.append("`SLASH` needs a bladed weapon in your inventory (sword, naginata, scythe, axe or knife).")
            continue
        if unlocked is not None and k == "PIERCE" and k not in unlocked:
            errors.append("`PIERCE` needs a piercing weapon in your inventory (spear, pistol, shotgun or rifle).")
            continue
        kws.append(k)
        e = KEYWORDS[k]
        if "attack_type" in e:
            attack_type = e["attack_type"]
        if "recoil" in e:
            recoil = e["recoil"]

    if len([k for k in kws if k in ("SLASH", "PIERCE")]) > 1:
        errors.append("Pick only one of `SLASH` or `PIERCE`.")

    stats = {
        "power": power, "accuracy": accuracy, "speed": speed,
        "attack_type": attack_type, "recoil": recoil,
    }
    return {"name": name, "stats": stats, "keywords": kws,
            "errors": errors, "warnings": warnings}


def to_battle_dict(result):
    """Convert a build result into the move dict battle.py consumes."""
    s = result["stats"]
    return {
        "name":        result["name"],
        "attack_type": s["attack_type"],
        "power":       s["power"],       # 1..6 pool score
        "accuracy":    s["accuracy"],    # 1..6 pool score
        "speed":       s["speed"],       # 1..6 pool score
        "recoil":      s["recoil"],
        # dormant fields kept so the engine's optional paths never KeyError
        "hits":        1,
        "hp_cost":     0,
        "burn":        False,
        "hot":         False,
        "_keywords":   result["keywords"],
        "_pool":       {"power": s["power"], "accuracy": s["accuracy"], "speed": s["speed"]},
    }


# ── Legacy conversion ─────────────────────────────────────────────────────────
# Best-effort remap of pre-pool moves (old keyword/slot builds, or NPC CSV tags)
# into the pool model. Used by /admin recalcmoves and the NPC move builder.

_OLD_POWER_ADJ = {"CRUSHER": 3, "HEAVY": 2, "MEDIUM": 1, "LIGHT": 0, "CHIP": -1, "SLUGGISH": -1}
_OLD_ACC_ADJ   = {"PRECISE": 2, "SHARPEYE": 1, "INACCURATE": -2}
_OLD_SPD_ADJ   = {"BURST": 2, "QUICK": 1, "SLOW": -1, "SLUGGISH": -2}


def _distribute_pool(rp, ra, rs):
    """Turn three raw affinities into integer scores in [STAT_MIN, STAT_MAX] summing to POOL_TOTAL."""
    raws  = [max(0.01, rp), max(0.01, ra), max(0.01, rs)]
    tot   = sum(raws)
    rem   = POOL_TOTAL - 3 * STAT_MIN
    alloc = [r / tot * rem for r in raws]
    base  = [int(a) for a in alloc]
    scores = [STAT_MIN + b for b in base]
    left  = rem - sum(base)
    order = sorted(range(3), key=lambda i: alloc[i] - base[i], reverse=True)
    for i in range(left):
        scores[order[i]] += 1
    # clamp to STAT_MAX, spilling overflow to stats with room (keeps the total)
    for i in range(3):
        if scores[i] > STAT_MAX:
            over = scores[i] - STAT_MAX
            scores[i] = STAT_MAX
            for j in range(3):
                if over <= 0:
                    break
                room = STAT_MAX - scores[j]
                if room > 0:
                    take = min(over, room)
                    scores[j] += take
                    over -= take
    return scores[0], scores[1], scores[2]


def legacy_to_pool(old_move):
    """Return (power, accuracy, speed, keywords, attack_type) for a pre-pool move."""
    attack_type = old_move.get("attack_type", "blunt")

    # already a pool move — keep its scores, just normalise keywords
    pool = old_move.get("_pool")
    if pool:
        power    = pool.get("power", 3)
        accuracy = pool.get("accuracy", 3)
        speed    = pool.get("speed", 4)
    else:
        disp = old_move.get("_display") or {}
        kws  = [k.upper() for k in old_move.get("_keywords", [])]
        if disp:
            rp = disp.get("power", 3)                       # 1..10
            ra = (disp.get("accuracy", 75) - 40) / 12.0     # ~45..100 → ~0.4..5
            rs = disp.get("speed", 0) + 3                   # tier -2..2 → 1..5
        else:
            rp = 3 + sum(_OLD_POWER_ADJ.get(k, 0) for k in kws)
            ra = 3 + sum(_OLD_ACC_ADJ.get(k, 0)   for k in kws)
            rs = 3 + sum(_OLD_SPD_ADJ.get(k, 0)   for k in kws)
        power, accuracy, speed = _distribute_pool(rp, ra, rs)

    new_kws = []
    if attack_type == "slash":
        new_kws.append("SLASH")
    elif attack_type == "pierce":
        new_kws.append("PIERCE")
    old_kws = [k.upper() for k in old_move.get("_keywords", [])]
    if old_move.get("recoil", 0) or "RISKY" in old_kws:
        new_kws.append("RISKY")
    return power, accuracy, speed, new_kws, attack_type


# ── Discord display helpers ───────────────────────────────────────────────────

def _parse_int(raw):
    try:
        return int(str(raw).strip())
    except (ValueError, TypeError):
        return None


class KitAddModal(discord.ui.Modal):
    """Add a move, or edit `replace_name` in place. Saves straight away and refreshes the
    /moves box; if the move isn't valid, replies privately with the problems and a button
    to reopen this form with what was typed."""
    def __init__(self, box, name: str = "", power: str = "", accuracy: str = "",
                 speed: str = "", keywords: str = "", replace_name: str = None):
        super().__init__(title="Edit Move" if replace_name else "Build a Move")
        self.box          = box
        self.uid          = box.uid
        self.replace_name = replace_name

        self.name_input  = discord.ui.TextInput(label="Move name", default=name, max_length=50)
        self.power_input = discord.ui.TextInput(label="Power (1-6)", default=power, max_length=1, placeholder="e.g. 5")
        self.acc_input   = discord.ui.TextInput(label="Accuracy (1-6)", default=accuracy, max_length=1, placeholder="e.g. 4")
        self.speed_input = discord.ui.TextInput(label="Speed (1-6)  ·  10 pts total max", default=speed,
                                                max_length=1, placeholder="e.g. 1")
        self.kw_input    = discord.ui.TextInput(label="Keywords (optional)", placeholder="RISKY  ·  SLASH  ·  PIERCE",
                                                default=keywords, max_length=100, required=False)
        for item in (self.name_input, self.power_input, self.acc_input, self.speed_input, self.kw_input):
            self.add_item(item)

    def _raws(self):
        return (str(self.name_input.value), str(self.power_input.value), str(self.acc_input.value),
                str(self.speed_input.value), str(self.kw_input.value))

    async def on_submit(self, interaction: discord.Interaction):
        name_raw, p_raw, a_raw, s_raw, kw_raw = self._raws()
        name   = name_raw.strip()[:50] or "Unnamed"
        result = build_pool_move(name, _parse_int(p_raw), _parse_int(a_raw), _parse_int(s_raw),
                                 [k.upper() for k in kw_raw.split()], weapon_keywords(self.uid))
        moves  = db.get_player_moves(self.uid)
        errors = list(result["errors"])
        others = [m for m in moves if not self.replace_name or m["name"].lower() != self.replace_name.lower()]
        if any(m["name"].lower() == name.lower() for m in others):
            errors.append(f"You already have a move called **{name}**.")
        if not self.replace_name and len(moves) >= MAX_MOVES:
            errors.append(f"Your kit is full ({MAX_MOVES}/{MAX_MOVES}).")

        if errors:
            await interaction.response.send_message(
                "**Can't save that move:**\n• " + "\n• ".join(errors),
                view=RetryView(self.box, self._raws(), self.replace_name), ephemeral=True)
            return

        move = to_battle_dict(result)
        if self.replace_name:
            idx = next((i for i, m in enumerate(moves) if m["name"].lower() == self.replace_name.lower()), None)
            if idx is None:
                moves.append(move)
            else:
                moves[idx] = move
            db.set_player_moves(self.uid, moves)
        else:
            db.add_player_move(self.uid, move)

        self.box.build()
        if interaction.message and self.box.message and interaction.message.id == self.box.message.id:
            await interaction.response.edit_message(view=self.box, allowed_mentions=discord.AllowedMentions.none())
        else:
            # submitted from a retry message: close it and refresh the /moves box
            await interaction.response.edit_message(content=f"Saved **{name}**.", view=None)
            await self.box.refresh()


class RetryView(discord.ui.View):
    """Shown after an invalid move: reopens the form with what was typed."""
    def __init__(self, box, raws, replace_name):
        super().__init__(timeout=600)
        self.box, self.raws, self.replace_name = box, raws, replace_name

    @discord.ui.button(label="Edit", style=discord.ButtonStyle.primary)
    async def edit(self, interaction: discord.Interaction, button: discord.ui.Button):
        name, power, acc, speed, kws = self.raws
        await interaction.response.send_modal(KitAddModal(
            self.box, name, power, acc, speed, kws, replace_name=self.replace_name))


# ── Kit box (Components V2) — /moves ──────────────────────────────────────────

def _compact_move(m):
    """One-line summary of a stored move."""
    pool = m.get("_pool") or {}
    kws  = " ".join(k for k in m.get("_keywords", []) if k not in ("SLASH", "PIERCE"))
    line = (f"**{m['name']}** · {m.get('attack_type', 'blunt')} · "
            f"P{pool.get('power', '?')} A{pool.get('accuracy', '?')} S{pool.get('speed', '?')}")
    return f"{line} · {kws}" if kws else line


class KitView(discord.ui.LayoutView):
    def __init__(self, member):
        super().__init__(timeout=600)
        self.member  = member
        self.uid     = str(member.id)
        self.origin  = None   # the /moves interaction, set after sending
        self.message = None
        self.build()

    async def refresh(self):
        """Redraw the box from outside a button press on it."""
        self.build()
        if self.origin:
            await self.origin.edit_original_response(view=self, allowed_mentions=discord.AllowedMentions.none())

    def build(self):
        self.clear_items()
        moves = db.get_player_moves(self.uid)
        small = discord.SeparatorSpacing.small
        box = discord.ui.Container(
            discord.ui.TextDisplay(f"## {self.member.mention}'s kit"),
            discord.ui.Separator(spacing=small),
        )
        for m in moves:
            edit = discord.ui.Button(label="Edit", style=discord.ButtonStyle.secondary)
            dele = discord.ui.Button(label="Delete", style=discord.ButtonStyle.danger)
            edit.callback = self._edit_cb(m["name"])
            dele.callback = self._delete_cb(m["name"])
            box.add_item(discord.ui.TextDisplay(_compact_move(m)))
            box.add_item(discord.ui.ActionRow(edit, dele))
            box.add_item(discord.ui.Separator(spacing=small))
        if len(moves) < MAX_MOVES:
            add = discord.ui.Button(label="+ Add a move", style=discord.ButtonStyle.success)
            add.callback = self._add
            box.add_item(discord.ui.ActionRow(add))
        self.add_item(box)

    async def _mine(self, interaction):
        if str(interaction.user.id) != self.uid:
            await interaction.response.send_message("This isn't your kit.", ephemeral=True)
            return False
        return True

    async def _add(self, interaction):
        if await self._mine(interaction):
            await interaction.response.send_modal(KitAddModal(self))

    def _edit_cb(self, name):
        async def cb(interaction):
            if not await self._mine(interaction):
                return
            m = next((x for x in db.get_player_moves(self.uid) if x["name"] == name), None)
            if not m:
                await interaction.response.send_message(f"**{name}** isn't in your kit anymore.", ephemeral=True)
                return
            pool = m.get("_pool") or {}
            await interaction.response.send_modal(KitAddModal(
                self, name=m["name"], power=str(pool.get("power", "")),
                accuracy=str(pool.get("accuracy", "")), speed=str(pool.get("speed", "")),
                keywords=" ".join(m.get("_keywords", [])), replace_name=m["name"],
            ))
        return cb

    def _delete_cb(self, name):
        async def cb(interaction):
            if not await self._mine(interaction):
                return
            db.remove_player_move(self.uid, name)
            self.build()
            await interaction.response.edit_message(view=self, allowed_mentions=discord.AllowedMentions.none())
        return cb


@discord.app_commands.command(name="moves", description="View and edit your moves")
@discord.app_commands.guilds(GUILD_ID)
async def moves_cmd(interaction: discord.Interaction):
    if not db.get_player(str(interaction.user.id)):
        await interaction.response.send_message("Register first — pick your allegiance from the role picker.", ephemeral=True)
        return
    view = KitView(interaction.user)
    await interaction.response.send_message(view=view, ephemeral=True,
                                            allowed_mentions=discord.AllowedMentions.none())
    view.origin  = interaction
    view.message = await interaction.original_response()

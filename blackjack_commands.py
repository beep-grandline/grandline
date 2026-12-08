# ═══════════════════════════════════════════════════════════════════════════════
#  blackjack_commands.py  ·  /blackjack start, /blackjack join — multiplayer table
# ═══════════════════════════════════════════════════════════════════════════════

import asyncio
import json
import secrets

import discord
import db
import app_emojis
from config import GUILD_ID

MAX_SEATS    = 4
DECKS        = 6
RESHUFFLE_AT = 0.75   # reshuffle once this much of the shoe has been dealt
BET_WINDOW   = 30     # seconds before the first deal
TURN_TIME    = 30     # seconds per turn before auto-stand
NEXT_ROUND   = 15     # seconds between rounds
MAX_IDLE     = 2      # close after this many rounds in a row with no bets
RANKS = ["a", "2", "3", "4", "5", "6", "7", "8", "9", "10", "j", "q", "k"]
SUITS = "dchs"

TABLES   = {}     # channel_id -> table state (also saved to the DB)
MESSAGES = {}     # channel_id -> current table message
LOCKS    = {}     # channel_id -> asyncio.Lock
_tasks   = set()  # keeps timer tasks alive


# ── Storage ───────────────────────────────────────────────────────────────────

def _save(t):
    db.db.execute("INSERT OR REPLACE INTO blackjack_tables VALUES (?, ?)", (t["cid"], json.dumps(t)))
    db.db.commit()


def refund_all():
    """Run once at startup: refund every bet still on a table from the last run."""
    db.db.execute("CREATE TABLE IF NOT EXISTS blackjack_tables (channel_id TEXT PRIMARY KEY, state TEXT NOT NULL)")
    rows = db.db.execute("SELECT state FROM blackjack_tables").fetchall()
    for row in rows:
        for s in json.loads(row["state"])["seats"]:
            if s["staked"]:
                db.add_berry(s["uid"], s["staked"])
    db.db.execute("DELETE FROM blackjack_tables")
    db.db.commit()
    return len(rows)


def _lock(cid):
    return LOCKS.setdefault(cid, asyncio.Lock())


def _schedule(t, delay, fn):
    """Run fn(t) after delay, unless the table has moved on since (step changed)."""
    t["step"] += 1
    step = t["step"]

    async def run():
        await asyncio.sleep(delay)
        async with _lock(t["cid"]):
            if TABLES.get(t["cid"]) is t and t["step"] == step:
                await fn(t)

    task = asyncio.create_task(run())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


# ── Cards ─────────────────────────────────────────────────────────────────────

def _new_shoe():
    shoe = [r + s for r in RANKS for s in SUITS] * DECKS
    secrets.SystemRandom().shuffle(shoe)
    return shoe


def _rank(card):
    return card[:-1]


def _total(cards):
    """Returns (total, soft). Soft means an ace is still counting as 11."""
    total = sum(11 if _rank(c) == "a" else 10 if _rank(c) in ("10", "j", "q", "k") else int(_rank(c)) for c in cards)
    aces  = sum(_rank(c) == "a" for c in cards)
    while total > 21 and aces:
        total -= 10
        aces  -= 1
    return total, aces > 0


def _is_bj(cards):
    return len(cards) == 2 and _total(cards)[0] == 21


def _show_total(cards):
    total, soft = _total(cards)
    if _is_bj(cards):
        return "Blackjack"
    if total > 21:
        return "Bust"
    return f"soft {total}" if soft else str(total)


def _cards(cards):
    return " ".join(app_emojis.card(_rank(c), c[-1]) for c in cards)


# ── Display ───────────────────────────────────────────────────────────────────

def _embed(t):
    lines = []
    if t["phase"] == "betting":
        for s in t["seats"]:
            lines.append(f"**{s['name']}** — ฿{s['next_bet']:,}")
    else:
        if t["phase"] == "playing":
            hole = app_emojis.EMOJIS.get("joker", "🃏")
            lines += [f"**Dealer** — {_show_total(t['dealer'][:1])}", f"# {_cards(t['dealer'][:1])} {hole}"]
            seats = t["seats"]
        else:
            lines += [f"**Dealer** — {_show_total(t['dealer'])}", f"# {_cards(t['dealer'])}"]
            seats = t["played"]
        for s in seats:
            if not s["hands"]:
                lines.append(f"**{s['name']}** — waiting")
                continue
            for h in s["hands"]:
                status = _show_total(h["cards"])
                if "result" in h:
                    status += f" · {h['result']} · ฿{s['balance']:,}"
                lines += [f"**{s['name']}** — {status}", f"# {_cards(h['cards'])}"]
    if t.get("closed"):
        lines.append("Table closed.")
    elif t["phase"] in ("betting", "results"):
        lines.append("Use `/blackjack join` to join the table.")
    return discord.Embed(title=f"🎰 Blackjack — Round {max(t['round'], 1)}", description="\n".join(lines))


BUTTONS = {
    "betting": [("Deal Now", discord.ButtonStyle.success, "deal"), ("Leave", discord.ButtonStyle.secondary, "leave")],
    "playing": [("Hit", discord.ButtonStyle.primary, "hit"), ("Stand", discord.ButtonStyle.secondary, "stand")],
    "results": [("Join", discord.ButtonStyle.success, "join"), ("Bet Again", discord.ButtonStyle.primary, "again"),
                ("Change Bet", discord.ButtonStyle.secondary, "change"), ("Leave", discord.ButtonStyle.secondary, "leave")],
}


def _view(t):
    if t.get("closed"):
        return None
    view = discord.ui.View(timeout=None)
    for label, style, action in BUTTONS[t["phase"]]:
        button = discord.ui.Button(label=label, style=style)
        button.callback = _callback(t["cid"], action)
        view.add_item(button)
    return view


def _callback(cid, action):
    async def callback(interaction):
        await _press(interaction, cid, action)
    return callback


async def _render(t, new=False):
    content = None
    if t["phase"] == "playing" and t["turn"] is not None and not t.get("closed"):
        content = f"<@{t['seats'][t['turn']]['uid']}>"
    old = MESSAGES[t["cid"]]
    if new:
        await old.edit(view=None)
        MESSAGES[t["cid"]] = await old.channel.send(content=content, embed=_embed(t), view=_view(t))
    else:
        await old.edit(content=content, embed=_embed(t), view=_view(t))


# ── Game flow (always called with the table lock held) ────────────────────────

def _seat(t, uid):
    return next((s for s in t["seats"] if s["uid"] == uid), None)


async def _start_round(t):
    players = [s for s in t["seats"] if s["next_bet"]]
    if not players:
        t["idle"] += 1
        if t["idle"] >= MAX_IDLE:
            await _close(t)
            return
        _schedule(t, NEXT_ROUND, _start_round)
        _save(t)
        return

    t["idle"] = 0
    if len(t["shoe"]) <= DECKS * 52 * (1 - RESHUFFLE_AT):
        t["shoe"] = _new_shoe()
    t["round"] += 1
    for s in t["seats"]:
        s["hands"] = [{"cards": [], "bet": s["next_bet"], "done": False}] if s["next_bet"] else []
        s["current_hand"] = 0
        s["next_bet"] = 0

    t["dealer"] = []
    for _ in range(2):
        for s in players:
            s["hands"][0]["cards"].append(t["shoe"].pop())
        t["dealer"].append(t["shoe"].pop())
    t["phase"] = "playing"

    # dealer peeks with an ace or 10 showing; a dealer blackjack ends the round
    if _rank(t["dealer"][0]) in ("a", "10", "j", "q", "k") and _is_bj(t["dealer"]):
        for s in players:
            s["hands"][0]["done"] = True
    for s in players:
        if _is_bj(s["hands"][0]["cards"]):
            s["hands"][0]["done"] = True

    await _next_turn(t, new=t["round"] > 1)


async def _next_turn(t, new=False):
    """Gives the turn to the first unfinished hand in seat order, or ends the round."""
    for i, s in enumerate(t["seats"]):
        for j, h in enumerate(s["hands"]):
            if not h["done"]:
                t["turn"] = i
                s["current_hand"] = j
                _schedule(t, TURN_TIME, _auto_stand)
                _save(t)
                await _render(t, new)
                return

    t["turn"] = None
    live = any(_total(h["cards"])[0] <= 21 and not _is_bj(h["cards"]) for s in t["seats"] for h in s["hands"])
    while live and _total(t["dealer"])[0] < 17:   # stands on soft 17
        t["dealer"].append(t["shoe"].pop())
    _settle(t)
    _schedule(t, NEXT_ROUND, _start_round)
    _save(t)
    await _render(t, new)


def _settle(t):
    """Pays every hand exactly once. The only place payouts happen."""
    if t["phase"] != "playing":
        return
    t["phase"] = "results"
    d_total = _total(t["dealer"])[0]
    d_bj    = _is_bj(t["dealer"])
    for s in t["seats"]:
        for h in s["hands"]:
            p_total = _total(h["cards"])[0]
            p_bj    = _is_bj(h["cards"])
            bet     = h["bet"]
            if p_bj and d_bj:
                pay, result = bet, "Push"
            elif p_bj:
                pay, result = bet + bet * 3 // 2, f"Win +฿{bet * 3 // 2:,}"
            elif p_total > 21 or d_bj or (d_total <= 21 and d_total > p_total):
                pay, result = 0, f"Lose -฿{bet:,}"
            elif d_total > 21 or p_total > d_total:
                pay, result = bet * 2, f"Win +฿{bet:,}"
            else:
                pay, result = bet, "Push"
            if pay:
                db.add_berry(s["uid"], pay)
            s["staked"] -= bet
            h["result"] = result
        if s["hands"]:
            s["balance"] = db.get_berry(s["uid"]) or 0
    t["played"] = [{"name": s["name"], "hands": s["hands"], "balance": s.get("balance", 0)}
                   for s in t["seats"] if s["hands"]]
    _save(t)


async def _auto_stand(t):
    s = t["seats"][t["turn"]]
    s["hands"][s["current_hand"]]["done"] = True
    await _next_turn(t)


async def _close(t):
    for s in t["seats"]:
        if s["staked"]:
            db.add_berry(s["uid"], s["staked"])
            s["staked"] = 0
    t["closed"] = True
    TABLES.pop(t["cid"], None)
    db.db.execute("DELETE FROM blackjack_tables WHERE channel_id=?", (t["cid"],))
    db.db.commit()
    await _render(t)


async def _join(t, user, bet):
    uid = str(user.id)
    if _seat(t, uid):
        return "You're already at the table."
    if len(t["seats"]) >= MAX_SEATS:
        return "The table is full."
    if bet <= 0:
        return "Bet at least ฿1."
    if not db.remove_berry(uid, bet):
        return "You don't have enough berries."
    t["seats"].append({"uid": uid, "name": user.display_name, "bet": bet, "next_bet": bet,
                       "staked": bet, "hands": [], "current_hand": 0})
    _save(t)
    await _render(t)
    if t["phase"] == "playing":
        return f"You're seated with ฿{bet:,}. You'll be dealt in next round."
    return f"You joined the table with ฿{bet:,}."


def _change_bet(t, seat, bet):
    if t["phase"] == "playing":
        return "You can change your bet after this round."
    if bet <= 0:
        return "Bet at least ฿1."
    if (db.get_berry(seat["uid"]) or 0) + seat["next_bet"] < bet:
        return "You don't have enough berries."
    if seat["next_bet"]:
        db.add_berry(seat["uid"], seat["next_bet"])
        seat["staked"] -= seat["next_bet"]
    db.remove_berry(seat["uid"], bet)
    seat["bet"] = seat["next_bet"] = bet
    seat["staked"] += bet
    _save(t)
    return f"Bet ฿{bet:,} placed for next round."


# ── Buttons ───────────────────────────────────────────────────────────────────

class BetModal(discord.ui.Modal, title="Blackjack"):
    amount = discord.ui.TextInput(label="Bet", placeholder="e.g. 500", max_length=12)

    def __init__(self, cid, action):
        super().__init__()
        self.cid, self.action = cid, action

    async def on_submit(self, interaction: discord.Interaction):
        try:
            bet = int(str(self.amount).replace(",", "").strip())
        except ValueError:
            await interaction.response.send_message("Enter a number.", ephemeral=True)
            return
        async with _lock(self.cid):
            t = TABLES.get(self.cid)
            if not t:
                msg = "This table is closed."
            elif self.action == "join":
                msg = await _join(t, interaction.user, bet)
            else:
                seat = _seat(t, str(interaction.user.id))
                msg = _change_bet(t, seat, bet) if seat else "You're not at this table."
        await interaction.response.send_message(msg, ephemeral=True)


async def _press(interaction: discord.Interaction, cid, action):
    uid = str(interaction.user.id)
    t   = TABLES.get(cid)
    if not t:
        await interaction.response.send_message("This table is closed.", ephemeral=True)
        return

    if action in ("join", "change"):
        seated = _seat(t, uid) is not None
        if action == "join" and seated:
            await interaction.response.send_message("You're already at the table.", ephemeral=True)
        elif action == "change" and not seated:
            await interaction.response.send_message("You're not at this table. Use `/blackjack join` to join.", ephemeral=True)
        else:
            await interaction.response.send_modal(BetModal(cid, action))
        return

    async with _lock(cid):
        if TABLES.get(cid) is not t:
            await interaction.response.send_message("This table is closed.", ephemeral=True)
            return

        if action in ("hit", "stand"):
            if t["phase"] != "playing" or t["turn"] is None or t["seats"][t["turn"]]["uid"] != uid:
                await interaction.response.send_message("Not your turn.", ephemeral=True)
                return
            await interaction.response.defer()
            s = t["seats"][t["turn"]]
            h = s["hands"][s["current_hand"]]
            if action == "hit":
                h["cards"].append(t["shoe"].pop())
                if _total(h["cards"])[0] >= 21:
                    h["done"] = True
            else:
                h["done"] = True
            await _next_turn(t)
            return

        seat = _seat(t, uid)
        if not seat:
            await interaction.response.send_message("You're not at this table. Use `/blackjack join` to join.", ephemeral=True)
            return

        if action == "deal":
            if t["phase"] != "betting":
                await interaction.response.send_message("Already dealt.", ephemeral=True)
            elif seat is not t["seats"][0]:
                await interaction.response.send_message("Only the host can deal.", ephemeral=True)
            else:
                await interaction.response.defer()
                await _start_round(t)

        elif action == "leave":
            if t["phase"] == "playing":
                await interaction.response.send_message("You can leave after this round.", ephemeral=True)
                return
            if seat["staked"]:
                db.add_berry(uid, seat["staked"])
            t["seats"].remove(seat)
            await interaction.response.send_message("You left the table.", ephemeral=True)
            if t["seats"]:
                _save(t)
                await _render(t)
            else:
                await _close(t)

        elif action == "again":
            if t["phase"] != "results":
                await interaction.response.send_message("Wait for the round to finish.", ephemeral=True)
            elif seat["next_bet"]:
                await interaction.response.send_message("Your bet is already in.", ephemeral=True)
            elif not db.remove_berry(uid, seat["bet"]):
                await interaction.response.send_message("You don't have enough berries.", ephemeral=True)
            else:
                seat["next_bet"] = seat["bet"]
                seat["staked"] += seat["bet"]
                _save(t)
                await interaction.response.send_message(f"Bet ฿{seat['bet']:,} placed for next round.", ephemeral=True)


# ── Commands ──────────────────────────────────────────────────────────────────

blackjack_group = discord.app_commands.Group(
    name="blackjack",
    description="Multiplayer blackjack",
    guild_ids=[GUILD_ID],
)


@blackjack_group.command(name="start", description="Open a blackjack table in this channel")
@discord.app_commands.describe(bet="How many berries to bet")
async def blackjack_start(interaction: discord.Interaction, bet: int):
    cid = str(interaction.channel_id)
    uid = str(interaction.user.id)
    async with _lock(cid):
        if cid in TABLES:
            await interaction.response.send_message("There's already a table here. Use `/blackjack join` to join.", ephemeral=True)
            return
        if bet <= 0:
            await interaction.response.send_message("Bet at least ฿1.", ephemeral=True)
            return
        if not db.remove_berry(uid, bet):
            await interaction.response.send_message("You don't have enough berries.", ephemeral=True)
            return
        t = {
            "cid": cid, "round": 0, "phase": "betting", "step": 0, "idle": 0, "turn": None,
            "shoe": _new_shoe(), "dealer": [], "played": [],
            "seats": [{"uid": uid, "name": interaction.user.display_name, "bet": bet, "next_bet": bet,
                       "staked": bet, "hands": [], "current_hand": 0}],
        }
        TABLES[cid] = t
        _save(t)
        await interaction.response.send_message(embed=_embed(t), view=_view(t))
        sent = await interaction.original_response()
        MESSAGES[cid] = await interaction.channel.fetch_message(sent.id)   # bot-owned message: no 15 min edit limit
        _schedule(t, BET_WINDOW, _start_round)


@blackjack_group.command(name="join", description="Join the blackjack table in this channel")
@discord.app_commands.describe(bet="How many berries to bet")
async def blackjack_join(interaction: discord.Interaction, bet: int):
    cid = str(interaction.channel_id)
    async with _lock(cid):
        t = TABLES.get(cid)
        if not t:
            await interaction.response.send_message("No table here. Use `/blackjack start` to open one.", ephemeral=True)
            return
        msg = await _join(t, interaction.user, bet)
    await interaction.response.send_message(msg, ephemeral=True)

# ═══════════════════════════════════════════════════════════════════════════════
#  slots_commands.py  ·  /slots — let-it-ride slot machine
# ═══════════════════════════════════════════════════════════════════════════════

import random

import discord
import db
from config import GUILD_ID

FRUITS = ["🍋", "🍊", "🍇", "🍉"]
SYMBOLS = ["🍒", *FRUITS, "🔔", "⚓", "7️⃣", "👑"]
NAMES = {"🍒": "Cherries", "🍋": "Lemons", "🍊": "Oranges", "🍇": "Grapes", "🍉": "Watermelons",
         "🔔": "Bells", "⚓": "Anchors", "7️⃣": "Sevens", "👑": "Crowns"}

# (outcome, chance %, multiplier). Chances total 100. Return rate ~94.8%.
OUTCOMES = [
    ("crown",       0.2,  50),
    ("seven",       0.5,  20),
    ("anchor",      1,    6),
    ("bell",        2,    3),
    ("fruit",       5,    2),
    ("cherry3",     3,    1.5),
    ("pair",        30,   1.1),
    ("one_cherry",  38.3, 0.4),
    ("nothing",     20,   0),
]


def _spin():
    """Picks an outcome, then draws reels that show it. Returns (reels, message, multiplier)."""
    name, _, mult = random.choices(OUTCOMES, weights=[o[1] for o in OUTCOMES])[0]
    plain = [s for s in SYMBOLS if s != "🍒"]

    if name == "crown":
        return ["👑"] * 3, "# 👑 JACKPOT! 👑", mult
    if name == "seven":
        return ["7️⃣"] * 3, "## LUCKY SEVENS!", mult
    if name == "anchor":
        return ["⚓"] * 3, "## TRIPLE ANCHORS!", mult
    if name == "bell":
        return ["🔔"] * 3, "**DING DING DING!**", mult
    if name == "fruit":
        f = random.choice(FRUITS)
        return [f] * 3, f"**Three {NAMES[f]}!**", mult
    if name == "cherry3":
        return ["🍒"] * 3, "**Cherry triple!**", mult
    if name == "pair":
        s = random.choice(SYMBOLS)
        reels = [s, s, random.choice([x for x in SYMBOLS if x != s])]
        random.shuffle(reels)
        return reels, f"A pair of {NAMES[s]}.", mult
    if name == "one_cherry":
        reels = ["🍒", *random.sample(plain, 2)]
        random.shuffle(reels)
        return reels, "A lone cherry.", mult
    return random.sample(plain, 3), "Nothing.", mult


def _embed(reels, message, old_pot, new_pot, bet, spin):
    lines = [f"# {' | '.join(reels)}", message, f"Pot: ฿{old_pot:,} → ฿{new_pot:,}"]
    embed = discord.Embed(description="\n".join(lines), color=discord.Color.gold())
    return embed.set_footer(text=f"Bet ฿{bet:,} · Spin {spin}")


class SlotsView(discord.ui.View):
    def __init__(self, uid: str, pot: int, bet: int):
        super().__init__(timeout=300)
        self.uid, self.pot, self.bet = uid, pot, bet
        self.spin = 1
        self.done = False
        self.message = None

    def _finish(self):
        """Ends the game and pays the pot into the player's purse."""
        self.done = True
        self.stop()
        db.add_berry(self.uid, self.pot)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if str(interaction.user.id) != self.uid:
            await interaction.response.send_message("This isn't your machine.", ephemeral=True)
            return False
        return not self.done

    @discord.ui.button(label="Let it ride", emoji="🎲", style=discord.ButtonStyle.success)
    async def ride(self, interaction: discord.Interaction, button: discord.ui.Button):
        reels, message, mult = _spin()
        old_pot, self.pot = self.pot, round(self.pot * mult)
        self.spin += 1
        if self.pot == 0:
            self.done = True
            self.stop()
            await interaction.response.edit_message(embed=_embed(reels, message, old_pot, 0, self.bet, self.spin), view=None)
            return
        await interaction.response.edit_message(embed=_embed(reels, message, old_pot, self.pot, self.bet, self.spin), view=self)

    @discord.ui.button(label="Cash out", emoji="💰", style=discord.ButtonStyle.secondary)
    async def cash_out(self, interaction: discord.Interaction, button: discord.ui.Button):
        self._finish()
        await interaction.response.edit_message(view=None)

    async def on_timeout(self):
        if self.done:
            return
        self._finish()
        if self.message:
            try:
                await self.message.edit(view=None)
            except discord.HTTPException:
                pass


@discord.app_commands.command(name="slots", description="Bet berries on the slot machine")
@discord.app_commands.describe(bet="How many berries to bet")
@discord.app_commands.guilds(GUILD_ID)
async def slots_cmd(interaction: discord.Interaction, bet: int):
    uid = str(interaction.user.id)
    if not db.get_setting("slots_open", True):
        await interaction.response.send_message("Slots are closed right now.", ephemeral=True)
        return
    if bet <= 0:
        await interaction.response.send_message("Bet at least ฿1.", ephemeral=True)
        return
    if (db.get_berry(uid) or 0) < bet or not db.remove_berry(uid, bet):
        await interaction.response.send_message("You don't have enough berries.", ephemeral=True)
        return

    reels, message, mult = _spin()
    pot = round(bet * mult)
    embed = _embed(reels, message, bet, pot, bet, 1)
    if pot == 0:
        await interaction.response.send_message(interaction.user.mention, embed=embed)
        return
    view = SlotsView(uid, pot, bet)
    await interaction.response.send_message(interaction.user.mention, embed=embed, view=view)
    view.message = await interaction.original_response()

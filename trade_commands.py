# ═══════════════════════════════════════════════════════════════════════════════
#  trade_commands.py  ·  /sell — offer an item to another player for a price
#
#  Nothing is held while an offer is open: on Accept the bot re-checks that the
#  seller still has the item and the buyer can pay, then swaps both in one go.
#  So an expired offer, or a bot restart, leaves nothing behind.
# ═══════════════════════════════════════════════════════════════════════════════

import asyncio

import discord
import db
from config import GUILD_ID

OFFER_TIMEOUT = 600   # seconds an offer stays open
NO_PINGS = discord.AllowedMentions(users=[])


def _find(items, name):
    return next((i for i in items if i["name"].lower() == name.lower()), None)


class OfferView(discord.ui.View):
    def __init__(self, seller: discord.Member, buyer: discord.Member, item: str, qty: int, price: int):
        super().__init__(timeout=OFFER_TIMEOUT)
        self.seller, self.buyer = seller, buyer
        self.item, self.qty, self.price = item, qty, price
        self.lock    = asyncio.Lock()
        self.message = None

    def _deal(self):
        return f"**{self.qty}× {self.item}** for **฿{self.price:,}**"

    async def _close(self, interaction, text):
        self.stop()
        await interaction.response.edit_message(content=text, view=None, allowed_mentions=NO_PINGS)

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success)
    async def accept(self, interaction: discord.Interaction, button):
        if interaction.user.id != self.buyer.id:
            await interaction.response.send_message("This offer isn't for you.", ephemeral=True)
            return
        async with self.lock:
            if self.is_finished():
                await interaction.response.send_message("This offer is already closed.", ephemeral=True)
                return
            sid, bid = str(self.seller.id), str(self.buyer.id)
            held = _find(db.get_inventory(sid), self.item)
            if not held or held["qty"] < self.qty:
                await self._close(interaction, f"❌ {self.seller.mention} no longer has {self.qty}× {self.item}. Offer cancelled.")
                return
            if not db.remove_berry(bid, self.price):
                await interaction.response.send_message(f"You need ฿{self.price:,} for this.", ephemeral=True)
                return
            db.remove_inventory_item(sid, held["name"], self.qty)
            db.add_inventory_item(bid, held["name"], self.qty, held.get("keywords") or [])
            db.add_berry(sid, self.price)
            await self._close(interaction, f"🤝 {self.buyer.mention} bought {self._deal()} from {self.seller.mention}.")

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger)
    async def decline(self, interaction: discord.Interaction, button):
        if interaction.user.id == self.buyer.id:
            text = f"✖️ {self.buyer.mention} declined {self.seller.mention}'s offer of {self._deal()}."
        elif interaction.user.id == self.seller.id:
            text = f"✖️ {self.seller.mention} withdrew the offer of {self._deal()}."
        else:
            await interaction.response.send_message("This offer isn't for you.", ephemeral=True)
            return
        async with self.lock:
            if self.is_finished():
                await interaction.response.send_message("This offer is already closed.", ephemeral=True)
                return
            await self._close(interaction, text)

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(
                    content=f"⌛ {self.seller.mention}'s offer of {self._deal()} to {self.buyer.mention} expired.",
                    view=None, allowed_mentions=NO_PINGS)
            except discord.HTTPException:
                pass


async def _own_items_autocomplete(interaction: discord.Interaction, current: str):
    items = db.get_inventory(str(interaction.user.id))
    return [discord.app_commands.Choice(name=f"{i['name']} (x{i['qty']})"[:100], value=i["name"])
            for i in items if current.lower() in i["name"].lower()][:25]


@discord.app_commands.command(name="sell", description="Offer an item from your inventory to another player")
@discord.app_commands.guilds(GUILD_ID)
@discord.app_commands.describe(buyer="Who you're offering it to", item="Item from your inventory",
                               price="Price in berries", qty="How many (default 1)")
@discord.app_commands.autocomplete(item=_own_items_autocomplete)
async def sell_cmd(interaction: discord.Interaction, buyer: discord.Member, item: str, price: int, qty: int = 1):
    sid, bid = str(interaction.user.id), str(buyer.id)
    if buyer.id == interaction.user.id or buyer.bot:
        await interaction.response.send_message("Pick another player to sell to.", ephemeral=True)
        return
    if price < 0 or qty < 1:
        await interaction.response.send_message("Price can't be negative and quantity must be at least 1.", ephemeral=True)
        return
    if not db.get_player(sid):
        await interaction.response.send_message("You are not registered yet.", ephemeral=True)
        return
    if not db.get_player(bid):
        await interaction.response.send_message(f"**{buyer.display_name}** is not registered.", ephemeral=True)
        return
    held = _find(db.get_inventory(sid), item)
    if not held or held["qty"] < qty:
        have = held["qty"] if held else 0
        await interaction.response.send_message(f"You don't have {qty}× {item} (you have {have}).", ephemeral=True)
        return

    view = OfferView(interaction.user, buyer, held["name"], qty, price)
    await interaction.response.send_message(
        f"{buyer.mention}, {interaction.user.mention} offers you {view._deal()}.",
        view=view, allowed_mentions=discord.AllowedMentions(users=[buyer]))
    view.message = await interaction.original_response()

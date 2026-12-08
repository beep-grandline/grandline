# Emojis uploaded to the bot in the Developer Portal, loaded by name on startup.
# Cards are named rank + suit, lowercase: "ad" (ace of diamonds), "10c", "qh".

EMOJIS = {}


async def load(bot):
    EMOJIS.clear()
    for e in await bot.fetch_application_emojis():
        EMOJIS[e.name] = str(e)


def card(rank, suit):
    """card("a", "d") -> ace of diamonds emoji."""
    return EMOJIS[f"{rank}{suit}".lower()]

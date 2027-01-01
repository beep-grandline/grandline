# ═══════════════════════════════════════════════════════════════════════════════
#  cook_commands.py  ·  /cookbook (recipe box) + /cook serve, /cook feed
#  Add to bot.py:
#      from cook_commands import cook_group, cookbook_cmd
#      bot.tree.add_command(cook_group)
#      bot.tree.add_command(cookbook_cmd)
# ═══════════════════════════════════════════════════════════════════════════════

import discord
import cooking
import db
from config import GUILD_ID

SERVE_WINDOW_SECONDS = 3600  # crew has 1 hour to eat


def _is_cook(member: discord.Member) -> bool:
    return any(role.name.lower() == "cook" for role in getattr(member, "roles", []))


async def _cook(interaction, uid, dish):
    """Checks the dish and uses up its ingredients. Returns (recipe, items used), or None
    after telling the cook what's wrong."""
    recipe = next((r for r in db.get_recipes(uid) if r["name"].lower() == dish.lower()), None)
    if not recipe:
        error = "That dish isn't in your cookbook. Add it with `/cookbook`."
    elif not recipe.get("mix"):
        error = f"**{recipe['name']}** is an old recipe. Edit it in `/cookbook` to choose its ingredients."
    else:
        used, missing = cooking.take_ingredients(uid, recipe["mix"])
        if not missing:
            db.add_known_mix(uid, recipe["mix"])
            return recipe, used
        error = (f"**{recipe['name']}** takes {cooking.mix_text(recipe['mix'])}. "
                 f"You're missing: **{cooking.mix_text(missing)}**.")
    await interaction.response.send_message(error, ephemeral=True)
    return None


# ── Groups ────────────────────────────────────────────────────────────────────

cook_group = discord.app_commands.Group(
    name="cook",
    description="Cook meals for your crew",
    guild_ids=[GUILD_ID],
)



def _cooked_note(recipe, used):
    """Private note for the cook: what was used, and the (now known) effect."""
    return f"Used: {', '.join(used)}.\nEffect: {cooking.describe(cooking.effect_of(recipe['mix']))}"


# ── Shared autocomplete ───────────────────────────────────────────────────────

async def _recipe_autocomplete(interaction: discord.Interaction, current: str):
    try:
        recipes = db.get_recipes(str(interaction.user.id))
        return [
            discord.app_commands.Choice(name=r["name"][:100], value=r["name"][:100])
            for r in recipes
            if current.lower() in r["name"].lower()
        ][:25]
    except Exception:
        return []


# (cookbook box is at the bottom of this file — /cookbook)


# ── /cook serve ───────────────────────────────────────────────────────────────

class ServeView(discord.ui.View):
    def __init__(self, cook_id: str, crew_id: str, recipe: dict):
        super().__init__(timeout=SERVE_WINDOW_SECONDS)
        self.cook_id = cook_id
        self.crew_id = crew_id
        self.recipe  = recipe
        self.eaten   = set()
        self.message = None

    async def on_timeout(self):
        for child in self.children:
            child.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass

    @discord.ui.button(label="Eat", emoji="🍴", style=discord.ButtonStyle.success)
    async def eat(self, interaction: discord.Interaction, button: discord.ui.Button):
        uid    = str(interaction.user.id)
        player = db.get_player(uid)
        if not player:
            await interaction.response.send_message("Register first — pick your allegiance from the role picker.", ephemeral=True)
            return
        if not player["crew_id"] or player["crew_id"] != self.crew_id:
            await interaction.response.send_message(
                "This meal is for the cook's crew only.", ephemeral=True
            )
            return
        if uid in self.eaten:
            await interaction.response.send_message("You've already had your share!", ephemeral=True)
            return

        if db.get_battle_by_player(uid):
            await interaction.response.send_message("Finish your battle first, then come eat.", ephemeral=True)
            return

        note = cooking.apply(uid, self.recipe["mix"])
        self.eaten.add(uid)
        await interaction.response.send_message(
            f"You eat **{self.recipe['name']}**.\n{note}", ephemeral=True
        )


@cook_group.command(name="serve", description="Serve one of your dishes to the crew")
@discord.app_commands.describe(dish="A recipe from your cookbook")
@discord.app_commands.autocomplete(dish=_recipe_autocomplete)
async def cook_serve(interaction: discord.Interaction, dish: str):
    try:
        uid    = str(interaction.user.id)
        player = db.get_player(uid)
        if not player:
            await interaction.response.send_message("Register first — pick your allegiance from the role picker.", ephemeral=True)
            return
        if not _is_cook(interaction.user):
            await interaction.response.send_message("Only a **Cook** can serve meals.", ephemeral=True)
            return
        if not player["crew_id"]:
            await interaction.response.send_message("You need to be in a crew to serve a meal.", ephemeral=True)
            return

        cooked = await _cook(interaction, uid, dish)
        if not cooked:
            return
        recipe, used = cooked

        # the crew isn't told the mix or the effect here; eating it reveals the effect
        embed = discord.Embed(title=f"🍽️ {recipe['name']}", description=recipe.get("description", ""),
                              color=0xd98e32)
        if recipe.get("url"):
            embed.set_image(url=recipe["url"])
        embed.set_footer(text=f"Prepared by {interaction.user.display_name}")

        view = ServeView(cook_id=uid, crew_id=player["crew_id"], recipe=recipe)
        await interaction.response.send_message(embed=embed, view=view)
        view.message = await interaction.original_response()
        await interaction.followup.send(_cooked_note(recipe, used), ephemeral=True)
    except discord.NotFound:
        pass


# ── /cook feed ────────────────────────────────────────────────────────────────

@cook_group.command(name="feed", description="Feed a dish to one person (only you see it)")
@discord.app_commands.describe(dish="A recipe from your cookbook", target="Who to feed")
@discord.app_commands.autocomplete(dish=_recipe_autocomplete)
async def cook_feed(interaction: discord.Interaction, dish: str, target: discord.Member):
    try:
        uid = str(interaction.user.id)
        player = db.get_player(uid)
        if not player:
            await interaction.response.send_message("Register first — pick your allegiance from the role picker.", ephemeral=True)
            return
        if not _is_cook(interaction.user):
            await interaction.response.send_message("Only a **Cook** can serve meals.", ephemeral=True)
            return

        tid = str(target.id)
        if not db.get_player(tid):
            await interaction.response.send_message(
                f"{target.display_name} isn't registered yet.", ephemeral=True
            )
            return

        if db.get_battle_by_player(tid):
            await interaction.response.send_message(
                f"{target.display_name} is in a battle. Feed them once it's over.", ephemeral=True)
            return

        cooked = await _cook(interaction, uid, dish)
        if not cooked:
            return
        recipe, used = cooked

        # fed straight away; only the cook sees what happened
        note = cooking.apply(tid, recipe["mix"])
        await interaction.response.send_message(
            f"🍽️ You fed {target.mention} **{recipe['name']}**.\n{note}\nUsed: {', '.join(used)}.",
            ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
        )
    except discord.NotFound:
        pass



# ── /cookbook — recipe box (Components V2) ────────────────────────────────────

MAX_RECIPES      = 25
RECIPES_PER_PAGE = 4    # a box holds at most 40 components; 4 recipes keeps well under


def _recipe_text(r, known):
    """known: the mixes this cook has already made."""
    mix  = r.get("mix")
    text = f"**{r['name']}**"
    if r.get("description"):
        text += f"\n*{r['description']}*"
    if not mix:
        return text + "\n-# Old recipe: edit it to choose its ingredients"
    effect = cooking.describe(cooking.effect_of(mix)) if mix in known else "???"
    return text + f"\n-# {cooking.mix_text(mix)} · Effect: {effect}"


class RecipeModal(discord.ui.Modal):
    """Add a recipe, or edit one when `recipe` is given. Refreshes the cookbook box on submit."""
    def __init__(self, box, recipe=None):
        super().__init__(title=f"Edit: {recipe['name'][:40]}" if recipe else "Add a recipe")
        self.box    = box
        self.recipe = recipe
        r   = recipe or {}
        mix = r.get("mix") or []

        self.name_input = discord.ui.TextInput(label="Name", default=r.get("name", ""), max_length=80)
        # a dropdown can't pick the same option twice, so each category is listed ×1, ×2 and ×3
        self.mix_select = discord.ui.Select(
            placeholder="Pick up to 3 ingredients", min_values=1, max_values=cooking.MIX_SIZE,
            options=[discord.SelectOption(label=c if n == 1 else f"{c} ×{n}", value=f"{c}:{n}", default=mix.count(c) == n)
                     for c in cooking.CATEGORIES for n in range(1, cooking.MIX_SIZE + 1)])
        self.desc_input = discord.ui.TextInput(label="Description", style=discord.TextStyle.paragraph,
                                               default=r.get("description", ""), max_length=300)
        self.url_input  = discord.ui.TextInput(label="Image URL (optional)", default=r.get("url", ""),
                                               max_length=500, required=False)
        self.add_item(self.name_input)
        self.add_item(discord.ui.Label(text="Ingredients", description="Up to 3 in total. Try different mixes!",
                                       component=self.mix_select))
        self.add_item(self.desc_input)
        self.add_item(self.url_input)

    async def on_submit(self, interaction: discord.Interaction):
        uid     = self.box.uid
        name    = str(self.name_input.value).strip()[:80]
        mix     = sorted(c for v in self.mix_select.values for c in [v.split(":")[0]] * int(v.split(":")[1]))
        recipes = db.get_recipes(uid)
        old     = self.recipe["name"].lower() if self.recipe else None
        if len(mix) > cooking.MIX_SIZE:
            await interaction.response.send_message(
                f"That's {len(mix)} ingredients ({cooking.mix_text(mix)}). A dish takes up to {cooking.MIX_SIZE}.",
                ephemeral=True)
            return
        if any(r["name"].lower() == name.lower() and r["name"].lower() != old for r in recipes):
            await interaction.response.send_message(f"You already have a recipe called **{name}**.", ephemeral=True)
            return
        fields = {
            "name":        name,
            "mix":         mix,
            "description": str(self.desc_input.value)[:300],
            "url":         str(self.url_input.value).strip(),
        }
        if self.recipe:
            db.update_recipe(uid, self.recipe["name"], fields)
        else:
            if len(recipes) >= MAX_RECIPES:
                await interaction.response.send_message(f"Your cookbook is full ({MAX_RECIPES} recipes).", ephemeral=True)
                return
            db.add_recipe(uid, fields)
            self.box.page = (len(recipes)) // RECIPES_PER_PAGE   # jump to the page with the new recipe
        self.box.build()
        await interaction.response.edit_message(view=self.box, allowed_mentions=discord.AllowedMentions.none())


class CookbookView(discord.ui.LayoutView):
    def __init__(self, member):
        super().__init__(timeout=600)
        self.member = member
        self.uid    = str(member.id)
        self.page   = 0
        self.build()

    def build(self):
        self.clear_items()
        recipes = db.get_recipes(self.uid)
        known   = db.get_known_mixes(self.uid)
        pages   = max(1, -(-len(recipes) // RECIPES_PER_PAGE))
        self.page = min(self.page, pages - 1)
        small   = discord.SeparatorSpacing.small
        box = discord.ui.Container(
            discord.ui.TextDisplay(f"## {self.member.mention}'s cookbook"),
            discord.ui.Separator(spacing=small),
        )
        start = self.page * RECIPES_PER_PAGE
        for r in recipes[start:start + RECIPES_PER_PAGE]:
            url = r.get("url") or ""
            if url.startswith(("http://", "https://")):
                box.add_item(discord.ui.Section(discord.ui.TextDisplay(_recipe_text(r, known)),
                                                accessory=discord.ui.Thumbnail(url)))
            else:
                box.add_item(discord.ui.TextDisplay(_recipe_text(r, known)))
            edit = discord.ui.Button(label="Edit", style=discord.ButtonStyle.secondary)
            dele = discord.ui.Button(label="Delete", style=discord.ButtonStyle.danger)
            edit.callback = self._edit_cb(r["name"])
            dele.callback = self._delete_cb(r["name"])
            box.add_item(discord.ui.ActionRow(edit, dele))
            box.add_item(discord.ui.Separator(spacing=small))

        row = discord.ui.ActionRow()
        if len(recipes) < MAX_RECIPES:
            add = discord.ui.Button(label="+ Add a recipe", style=discord.ButtonStyle.success)
            add.callback = self._add
            row.add_item(add)
        if pages > 1:
            prev = discord.ui.Button(label="◀", style=discord.ButtonStyle.secondary, disabled=self.page == 0)
            nxt  = discord.ui.Button(label="▶", style=discord.ButtonStyle.secondary, disabled=self.page >= pages - 1)
            prev.callback = lambda i: self._turn(i, -1)
            nxt.callback  = lambda i: self._turn(i, 1)
            row.add_item(prev)
            row.add_item(nxt)
        if row.children:
            box.add_item(row)
        self.add_item(box)

    async def _mine(self, interaction):
        if str(interaction.user.id) != self.uid:
            await interaction.response.send_message("This isn't your cookbook.", ephemeral=True)
            return False
        return True

    async def _add(self, interaction):
        if not await self._mine(interaction):
            return
        if not _is_cook(interaction.user):
            await interaction.response.send_message("Only a **Cook** can create recipes.", ephemeral=True)
            return
        await interaction.response.send_modal(RecipeModal(self))

    async def _turn(self, interaction, step):
        if await self._mine(interaction):
            self.page += step
            self.build()
            await interaction.response.edit_message(view=self, allowed_mentions=discord.AllowedMentions.none())

    def _edit_cb(self, name):
        async def cb(interaction):
            if not await self._mine(interaction):
                return
            recipe = next((r for r in db.get_recipes(self.uid) if r["name"] == name), None)
            if not recipe:
                await interaction.response.send_message(f"**{name}** isn't in your cookbook anymore.", ephemeral=True)
                return
            await interaction.response.send_modal(RecipeModal(self, recipe))
        return cb

    def _delete_cb(self, name):
        async def cb(interaction):
            if not await self._mine(interaction):
                return
            db.delete_recipe(self.uid, name)
            self.build()
            await interaction.response.edit_message(view=self, allowed_mentions=discord.AllowedMentions.none())
        return cb


@discord.app_commands.command(name="cookbook", description="View and edit your recipes")
@discord.app_commands.guilds(GUILD_ID)
async def cookbook_cmd(interaction: discord.Interaction):
    if not db.get_player(str(interaction.user.id)):
        await interaction.response.send_message("Register first — pick your allegiance from the role picker.", ephemeral=True)
        return
    await interaction.response.send_message(view=CookbookView(interaction.user), ephemeral=True,
                                            allowed_mentions=discord.AllowedMentions.none())

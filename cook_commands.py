# ═══════════════════════════════════════════════════════════════════════════════
#  cook_commands.py  ·  /cookbook (recipe box) + /cook serve, /cook feed
#  Add to bot.py:
#      from cook_commands import cook_group, cookbook_cmd
#      bot.tree.add_command(cook_group)
#      bot.tree.add_command(cookbook_cmd)
# ═══════════════════════════════════════════════════════════════════════════════

import time

import discord
import db
import game
from config import GUILD_ID

MEAL_TYPES     = ["stamina", "hearty", "recovery"]
EXTRA_KEYWORDS = ["poison", "spicy"]   # no mechanical effect yet

MEAL_TYPE_BLURB = {
    "stamina":  "restores stamina for travel on foot",
    "hearty":   "+10% to all stats for the next battle",
    "recovery": "speeds up natural recovery for a few hours",
}

SERVE_WINDOW_SECONDS = 3600  # crew has 1 hour to eat


def _is_cook(member: discord.Member) -> bool:
    return any(role.name.lower() == "cook" for role in getattr(member, "roles", []))


def _apply_meal_effect(uid: str, meal_type: str) -> str:
    """Apply a meal's effect to a player and return a short note string."""
    if meal_type == "stamina":
        db.add_walk_rolls(uid, game.STAMINA_MEAL_ROLLS, game.WALK_ROLL_OVERFILL)
        return f"💨 Stamina restored — up to {game.WALK_ROLL_OVERFILL} walk moves banked."
    if meal_type == "hearty":
        db.set_hearty_buff(uid, 1)
        return "💪 +10% to all stats in the next battle."
    if meal_type == "recovery":
        db.set_recovery_until(uid, time.time() + game.RECOVERY_MEAL_HOURS * 3600)
        return f"❤️ Recovery boosted for the next {game.RECOVERY_MEAL_HOURS} hours."
    return "...it tasted like nothing."


# ── Groups ────────────────────────────────────────────────────────────────────

cook_group = discord.app_commands.Group(
    name="cook",
    description="Cook meals for your crew",
    guild_ids=[GUILD_ID],
)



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

        note = _apply_meal_effect(uid, self.recipe["type"])
        self.eaten.add(uid)
        await interaction.response.send_message(
            f"You eat **{self.recipe['name']}**. {note}", ephemeral=True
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

        recipe = next(
            (r for r in db.get_recipes(uid) if r["name"].lower() == dish.lower()), None
        )
        if not recipe:
            await interaction.response.send_message(
                "That dish isn't in your cookbook. Add it with `/cookbook`.", ephemeral=True
            )
            return

        kw    = " · ".join(k.upper() for k in recipe.get("keywords", []))
        embed = discord.Embed(
            title=f"🍽️ {recipe['name']}  ·  `{kw}`",
            description=(
                f"{recipe.get('description', '')}\n\n"
                f"*{MEAL_TYPE_BLURB.get(recipe['type'], '')}*"
            ),
            color=0xd98e32,
        )
        if recipe.get("url"):
            embed.set_image(url=recipe["url"])
        embed.set_footer(text=f"Prepared by {interaction.user.display_name}")

        view = ServeView(cook_id=uid, crew_id=player["crew_id"], recipe=recipe)
        await interaction.response.send_message(embed=embed, view=view)
        view.message = await interaction.original_response()
    except discord.NotFound:
        pass


# ── /cook feed ────────────────────────────────────────────────────────────────

class FeedView(discord.ui.View):
    def __init__(self, cook_id: str, target_id: str, recipe: dict, full_embed: discord.Embed):
        super().__init__(timeout=300)
        self.cook_id    = cook_id
        self.target_id  = target_id
        self.recipe     = recipe
        self.full_embed = full_embed

    @discord.ui.button(label="Eat 🍽️", style=discord.ButtonStyle.success)
    async def eat(self, interaction: discord.Interaction, button: discord.ui.Button):
        if str(interaction.user.id) != self.target_id:
            await interaction.response.send_message("That's not for you.", ephemeral=True)
            return

        note = _apply_meal_effect(self.target_id, self.recipe["type"])

        # full recipe embed + effect note, ephemeral to the eater
        result_embed = discord.Embed.from_dict(self.full_embed.to_dict())
        result_embed.add_field(name="Effect", value=note, inline=False)
        await interaction.response.send_message(embed=result_embed, ephemeral=True)

        # disable the button on the public message
        button.disabled = True
        button.label = "Eaten"
        await interaction.message.edit(view=self)
        self.stop()


@cook_group.command(name="feed", description="Serve a dish directly to one person")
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

        recipe = next(
            (r for r in db.get_recipes(uid) if r["name"].lower() == dish.lower()), None
        )
        if not recipe:
            await interaction.response.send_message(
                "That dish isn't in your cookbook. Add it with `/cookbook`.", ephemeral=True
            )
            return

        kw = " · ".join(k.upper() for k in recipe.get("keywords", []))

        # full embed stored in the view for sending ephemerally on eat
        full_embed = discord.Embed(
            title=f"🍽️ {recipe['name']}  ·  `{kw}`",
            description=(
                f"{recipe.get('description', '')}\n\n"
                f"*{MEAL_TYPE_BLURB.get(recipe['type'], '')}*"
            ),
            color=0xd98e32,
        )
        if recipe.get("url"):
            full_embed.set_image(url=recipe["url"])
        full_embed.set_footer(text=f"Prepared by {interaction.user.display_name}")

        view = FeedView(cook_id=uid, target_id=tid, recipe=recipe, full_embed=full_embed)
        await interaction.response.send_message(
            f"{interaction.user.display_name} wants to feed {target.mention} **{recipe['name']}**",
            view=view,
        )
    except discord.NotFound:
        pass



# ── /cookbook — recipe box (Components V2) ────────────────────────────────────

MAX_RECIPES      = 25
RECIPES_PER_PAGE = 4    # a box holds at most 40 components; 4 recipes keeps well under


def _recipe_text(r):
    kw   = ", ".join(k.upper() for k in r.get("keywords", []))
    text = f"**{r['name']}** · {kw}"
    if r.get("description"):
        text += f"\n*{r['description']}*"
    return text


class RecipeModal(discord.ui.Modal):
    """Add a recipe, or edit one when `recipe` is given. Refreshes the cookbook box on submit."""
    def __init__(self, box, recipe=None):
        super().__init__(title=f"Edit: {recipe['name'][:40]}" if recipe else "Add a recipe")
        self.box    = box
        self.recipe = recipe
        r     = recipe or {}
        extra = next((k for k in r.get("keywords", []) if k in EXTRA_KEYWORDS), None)

        self.name_input = discord.ui.TextInput(label="Name", default=r.get("name", ""), max_length=80)
        self.type_select = discord.ui.Select(options=[
            discord.SelectOption(label=t.title(), value=t, description=MEAL_TYPE_BLURB[t], default=t == r.get("type"))
            for t in MEAL_TYPES])
        self.extra_select = discord.ui.Select(required=False, min_values=0, options=[
            discord.SelectOption(label=k.title(), value=k, default=k == extra) for k in EXTRA_KEYWORDS])
        self.desc_input = discord.ui.TextInput(label="Description", style=discord.TextStyle.paragraph,
                                               default=r.get("description", ""), max_length=300)
        self.url_input  = discord.ui.TextInput(label="Image URL (optional)", default=r.get("url", ""),
                                               max_length=500, required=False)
        self.add_item(self.name_input)
        self.add_item(discord.ui.Label(text="Meal type", component=self.type_select))
        self.add_item(discord.ui.Label(text="Extra keyword (optional)", component=self.extra_select))
        self.add_item(self.desc_input)
        self.add_item(self.url_input)

    async def on_submit(self, interaction: discord.Interaction):
        uid     = self.box.uid
        name    = str(self.name_input.value).strip()[:80]
        mtype   = self.type_select.values[0]
        extra   = self.extra_select.values[0] if self.extra_select.values else None
        recipes = db.get_recipes(uid)
        old     = self.recipe["name"].lower() if self.recipe else None
        if any(r["name"].lower() == name.lower() and r["name"].lower() != old for r in recipes):
            await interaction.response.send_message(f"You already have a recipe called **{name}**.", ephemeral=True)
            return
        fields = {
            "name":        name,
            "type":        mtype,
            "keywords":    [mtype] + ([extra] if extra else []),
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
                box.add_item(discord.ui.Section(discord.ui.TextDisplay(_recipe_text(r)),
                                                accessory=discord.ui.Thumbnail(url)))
            else:
                box.add_item(discord.ui.TextDisplay(_recipe_text(r)))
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

# ═══════════════════════════════════════════════════════════════════════════════
#  travel_commands.py  ·  /map travel hub + roll regen background task
#  Add to bot.py:
#      from travel_commands import map_cmd, setup_travel_task
#      bot.tree.add_command(map_cmd)
#      # inside on_ready:
#      setup_travel_task(bot)
# ═══════════════════════════════════════════════════════════════════════════════

import asyncio
import random
import discord
from discord.ext import tasks
import db
import game
import map_faces
import map_render
import treasure
import islands as islands_mod
from config import GUILD_ID
from npcs import get_npcs_at

# ── Roll regen task ───────────────────────────────────────────────────────────

@tasks.loop(minutes=game.ROLL_REGEN_MINUTES)
async def _roll_regen():
    updated = game.hourly_regen()
    if updated:
        print(f"[rolls] +{game.ROLL_REGEN_AMOUNT} roll to {updated} crew(s); walk rolls and HP regenerated")


def setup_travel_task(bot):
    """Call this inside on_ready to start the roll regen loop."""
    if not _roll_regen.is_running():
        _roll_regen.start()


# ── Helpers ───────────────────────────────────────────────────────────────────

def _tile_alert(q: int, r: int, uid: str) -> str:
    """Returns an alert string if there are NPCs or players on the tile."""
    from npcs import get_npcs_at, should_npc_initiate
    lines   = []
    player  = db.get_player(uid)
    npcs    = get_npcs_at(q, r)
    players = game.get_players_at(q, r, exclude_uid=uid)

    for npc in npcs:
        if int(npc.get("initiate") or 0) == 2 and db.get_player_hp(uid)[0] > 0:   # leaves you alone at 0 HP
            lines.append(f"⚔️ **{npc['name']}** attacks!")
        elif player and should_npc_initiate(npc, player) and db.get_player_hp(uid)[0] > 0:
            lines.append(f"⚔️ **{npc['name']}** is hostile! Use `/engage` to fight.")
        else:
            lines.append(f"⚠️ **{npc['name']}** is here.")

    from shops import get_shops_at
    for shop in get_shops_at(q, r):
        lines.append(f"🛒 **{shop['name']}** is here. Use `/shop` to buy.")

    my_crew = player["crew_id"] if player else None
    for p in players:
        if my_crew and p["crew_id"] == my_crew:
            continue   # crewmates never trigger the warning
        lines.append(f"⚠️ <@{p['id']}> is here.")

    return "\n".join(lines)


# ── Ambushes (initiate 2 NPCs) ────────────────────────────────────────────────
# Stepping onto a tile with an initiate-2 NPC starts the fight straight away, and the
# player can't move until it ends. Only moving onto the tile triggers it, so staying
# put after an escape doesn't start another one.

def _ambush_lock(uid):
    """Name of the aggressive NPC this player is fighting, or None."""
    from npcs import get_npc_by_id
    row = db.get_battle_by_player(uid)
    if not row:
        return None
    other = row["fighter_b_id"] if row["fighter_a_id"] == uid else row["fighter_a_id"]
    if str(other).startswith("npc:"):
        npc = get_npc_by_id(str(other)[4:])
        if npc and int(npc.get("initiate") or 0) == 2:
            return npc["name"]
    return None


async def _locked(interaction: discord.Interaction, uid) -> bool:
    name = _ambush_lock(uid)
    if name:
        await interaction.response.send_message(f"You're fighting **{name}**! Finish the battle first.", ephemeral=True)
    return bool(name)


async def _ambush(interaction: discord.Interaction, uid, q, r):
    """Start a fight with an initiate-2 NPC on (q, r), picked at random if several are there."""
    from npcs import get_npcs_at
    from battle_commands import start_npc_ambush
    hostile = [npc for npc in get_npcs_at(q, r) if int(npc.get("initiate") or 0) == 2]
    if hostile:
        await start_npc_ambush(interaction.channel, interaction.user, random.choice(hostile))


# ── Tile dialogue ──────────────────────────────────────────────────────────────

class DialogueView(discord.ui.View):
    """
    Minimal click-through dialogue. Shows one box at a time in a bare embed
    (just the text) with left/right buttons to page between boxes.
    """
    def __init__(self, uid: str, boxes: list):
        super().__init__(timeout=300)
        self.uid   = str(uid)
        self.boxes = boxes
        self.idx   = 0
        self._sync()

    def embed(self) -> discord.Embed:
        return discord.Embed(description=self.boxes[self.idx], color=0x2b2d31)

    def _sync(self):
        self.prev_btn.disabled = self.idx <= 0
        self.next_btn.disabled = self.idx >= len(self.boxes) - 1

    async def _guard(self, interaction) -> bool:
        if str(interaction.user.id) != self.uid:
            await interaction.response.send_message("This isn't your dialogue.", ephemeral=True)
            return False
        return True

    @discord.ui.button(emoji="⬅️", style=discord.ButtonStyle.secondary)
    async def prev_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._guard(interaction):
            return
        if self.idx > 0:
            self.idx -= 1
        self._sync()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(emoji="➡️", style=discord.ButtonStyle.secondary)
    async def next_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._guard(interaction):
            return
        if self.idx < len(self.boxes) - 1:
            self.idx += 1
        self._sync()
        await interaction.response.edit_message(embed=self.embed(), view=self)


# /map render distances. MAP_VIEW_RADIUS is the zoom level — a
# little under 6 tiles radius outside the center, not 7. MAP_COLLECT_RADIUS
# is wider so hexes just past the visible edge still get their near corners
# collected, instead of the corners of the viewport clipping mid-hex.
MAP_VIEW_RADIUS    = 5.5
MAP_COLLECT_RADIUS = 10

AUTO_STEP_SECONDS  = 5   # auto-sail spends one roll this often


def _roll_bar(current, max_rolls=game.ROLL_MAX, width=12):
    filled = round((current / max_rolls) * width)
    return "█" * filled + "░" * (width - filled)


def _status_embed(player, crew, q, r):
    fid   = player["following_id"]
    if fid == "ship":   mode = "Aboard ship"
    elif fid:           mode = "Following captain"
    else:               mode = "Solo"

    embed = discord.Embed(title="📍 Position", color=0x1a3f6b)
    embed.add_field(name="Coordinates", value=f"`q={q}, r={r}`",   inline=True)
    embed.add_field(name="Mode",        value=mode,                 inline=True)

    if crew:
        rolls = crew["roll"] or 0
        embed.add_field(
            name="Ship Rolls",
            value=f"`{_roll_bar(rolls)}` {rolls}/{game.ROLL_MAX}",
            inline=False,
        )
        log_pose = (crew["log_pose"] if crew["log_pose"] else game.DEFAULT_LOG_POSE)
        embed.add_field(name="Log Pose", value=log_pose.title(), inline=True)

    return embed


MOVE_FAILURE = {
    "no_rolls":          "The ship has no rolls left. Wait for them to recharge.",
    "impassable":        "Can't move there.",
    "ship_disabled":     "Your ship is disabled — it needs repairs before you can sail.",
    "invalid_direction": "Invalid direction.",
    "crew_not_found":    "Crew not found.",
    "island_not_found":  "Log pose island not found on the map.",
    "already_there":     "You're already at your log pose destination.",
    "no_path":           "No navigable path toward the log pose from here.",
    "not_found":         "Player not found.",
    "no_walking_on_sea": "You can't walk on open sea. Stay on land.",
    "no_walk_rolls":     "You're out of stamina. Rest a while — or get the cook to make a stamina meal.",
    "captured":          "You are under arrest and cannot move.",
}


def _is_captain(interaction: discord.Interaction, crew) -> bool:
    return crew and str(crew["captain_id"]) == str(interaction.user.id)

MARINE_ALLEGIANCE    = "Marine"
MARINE_OFFICER_ROLES = {"Fleet Admiral", "Admiral", "Vice Admiral"}


def _is_marine(member) -> bool:
    names = {r.name for r in getattr(member, "roles", [])}
    return MARINE_ALLEGIANCE in names or bool(names & MARINE_OFFICER_ROLES)


def _log_target(crew) -> str:
    """Where the log points: the next island on the route if the ship is docked at an
    island (next to or on its land), otherwise the destination it's already set to."""
    map_render._load_map()
    names = map_render._cache["island_names"]
    q, r  = crew["q"] or 0, crew["r"] or 0
    current = crew["log_pose"] or game.DEFAULT_LOG_POSE
    docked  = [names.get((q + dq, r + dr)) for dq, dr in [(0, 0), *game.HEX_DIRECTIONS.values()]]
    # the current destination first, for spots that touch two islands
    for name in sorted(filter(None, docked), key=lambda n: n.lower() != current.lower()):
        island = islands_mod.get_island(name)
        if island and island["next"]:
            return island["next"]
    return current


def _pose_options(uid: str, crew) -> list:
    """Dropdown options for the compass button: the next island along the
    current log pose chain, plus any Eternal Poses in the player's
    inventory."""
    next_island = _log_target(crew)

    options = [discord.SelectOption(label=f"Log Pose → {next_island}", value="log")]

    items = db.get_inventory(uid)
    for item in items:
        kws  = item.get("keywords", [])
        name = item.get("name", "")
        if name.lower().startswith("eternal pose: "):   # the items.csv ones, e.g. "Eternal Pose: Drum"
            dest = name[len("eternal pose: "):]
        elif "Eternal Pose" in name or any(k.lower() == "eternal" for k in kws):
            dest = next((k for k in kws if k.lower() != "eternal"), None)
        else:
            continue
        if not dest:
            continue
        options.append(discord.SelectOption(label=f"Eternal Pose → {dest}", value=f"eternal:{dest}"))

    return options[:25]


def _set_pose(crew, destination: str) -> str:
    """Applies a pose-dropdown selection and returns the confirmation text."""
    if destination == "log":
        next_island = _log_target(crew)
        db.set_log_pose(crew["id"], next_island, pose_type="log")
        return "🧭 You are now following the log pose."

    island = destination[8:]  # strip "eternal:"
    if not islands_mod.get_island(island):
        return f"**{island}** isn't a known island."
    db.set_log_pose(crew["id"], island, pose_type="eternal")
    return f"🧭 Eternal Pose activated — destination locked to **{island}**."


class PoseSelect(discord.ui.Select):
    def __init__(self, uid: str, crew):
        super().__init__(placeholder="Set the log...", options=_pose_options(uid, crew))
        self.uid = uid

    async def callback(self, interaction: discord.Interaction):
        player = db.get_player(self.uid)
        crew   = db.get_crew(player["crew_id"]) if player and player["crew_id"] else None
        if not crew:
            await interaction.response.edit_message(content="Crew not found.", view=None)
            return
        msg = _set_pose(crew, self.values[0])
        await interaction.response.edit_message(content=msg, view=None)


class PoseSelectView(discord.ui.View):
    def __init__(self, uid: str, crew):
        super().__init__(timeout=120)
        self.add_item(PoseSelect(uid, crew))


def _map_roles(interaction: discord.Interaction, crew):
    """Which overlay layers this viewer's roles unlock. Perks are additive,
    not a single exclusive "view" anymore — a Navigator who's also Helmsman
    sees topography AND roll in the same image."""
    member       = interaction.user
    uid          = str(member.id)
    is_navigator = any(r.name == "Navigator" for r in getattr(member, "roles", []))
    is_helmsman  = any(r.name == "Helmsman"  for r in getattr(member, "roles", []))
    is_captain   = bool(crew) and str(crew["captain_id"]) == uid
    return is_navigator, is_helmsman, is_captain


def _map_status_text(player, crew) -> str:
    # No coordinates here — players are meant to be blind to their exact
    # position, just their icon + rolls/stamina remaining.
    if player["following_id"] == "ship" and crew:
        rolls = crew["roll"] or 0
        return f"⛵ `{_roll_bar(rolls)}` {rolls}/{game.ROLL_MAX} rolls"
    rolls = player["walk_roll"] if player["walk_roll"] is not None else game.WALK_ROLL_MAX
    return f"🚶 `{_roll_bar(rolls, max_rolls=game.WALK_ROLL_MAX)}` {rolls}/{game.WALK_ROLL_MAX} walk moves"


class MapView(discord.ui.LayoutView):
    """
    Unified /map component — replaces the old separate /travel walk
    and /travel helm button panels, and now also /travel disembark and
    /travel reboard. Movement mode (steer the ship vs. walk on foot) is
    resolved fresh from the player's current following_id on every button
    press rather than fixed at open time, since it can change out from
    under a long-lived ephemeral message (solo, rejoin, etc. are still
    separate commands the player can run in between).

    Disembark/reboard are no longer separate commands — any D-pad
    direction that would otherwise be a dead-end move (steering the ship
    onto an island tile, or walking onto the sea tile the ship sits on)
    doubles as a boarding shortcut instead. _refresh_buttons() labels those
    directions with an extra 🚶/⛵ emoji next to the arrow so it's visible
    before pressing, and _compute_board_actions() is re-checked fresh on
    every press (not cached), same reasoning as the movement-mode check.

    Overlay layers (topography / roll) are fixed per-viewer at open time —
    they're role perks, not movement state, so they don't need re-checking
    every press.
    """

    def __init__(self, uid: str, show_topography: bool, show_roll: bool, guild=None):
        super().__init__(timeout=300)
        self.guild           = guild
        self.uid             = uid
        self.show_topography = show_topography
        self.show_roll       = show_roll
        self.heading         = "f"   # updated on each successful ship move
        self.auto_task       = None  # running auto-sail loop, if any
        self._nav_buttons    = {}    # direction -> Button, for label refresh

        self.gallery = discord.ui.MediaGallery(discord.MediaGalleryItem(media="attachment://map.png"))
        self.status  = discord.ui.TextDisplay("​")   # placeholder, set via set_status()

        container = discord.ui.Container(accent_colour=0x1a3f6b)
        container.add_item(self.gallery)
        container.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        container.add_item(self.status)
        container.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))

        # Three rows: two hex directions each, then an extra-actions column.
        #   ↖️ ↗️  🧭
        #   ⬅️ ➡️  🚶/⛵
        #   ↙️ ↘️  Auto (captain) / Rejoin (crewmate)
        self.board_button = discord.ui.Button(emoji="🚶", style=discord.ButtonStyle.secondary)
        self.board_button.callback = self._board_pressed
        # Captains (and solo players) get Auto; crewmates get Rejoin in its place.
        player = db.get_player(uid)
        crew   = db.get_crew(player["crew_id"]) if player and player["crew_id"] else None
        if crew and str(crew["captain_id"]) != uid:
            auto = discord.ui.Button(label="Rejoin", style=discord.ButtonStyle.secondary)
            auto.callback = self._rejoin
        else:
            auto = discord.ui.Button(label="Auto", style=discord.ButtonStyle.secondary)
            auto.callback = self._auto
            self.auto_button = auto

        container.add_item(discord.ui.ActionRow(
            self._nav_button("↖️", "bl"), self._nav_button("↗️", "fl"), self._compass_button()))
        container.add_item(discord.ui.ActionRow(
            self._nav_button("⬅️", "b"), self._nav_button("➡️", "f"), self.board_button))
        container.add_item(discord.ui.ActionRow(
            self._nav_button("↙️", "br"), self._nav_button("↘️", "fr"), auto))
        self.add_item(container)
        self._refresh_buttons()

    def _compass_button(self) -> discord.ui.Button:
        button = discord.ui.Button(emoji="🧭", style=discord.ButtonStyle.secondary)

        async def _callback(interaction: discord.Interaction):
            await self._open_pose(interaction)

        button.callback = _callback
        return button

    async def _open_pose(self, interaction: discord.Interaction):
        player = db.get_player(self.uid)
        crew   = db.get_crew(player["crew_id"]) if player and player["crew_id"] else None
        if not crew or str(crew["captain_id"]) != self.uid:
            await interaction.response.send_message("Only the captain can set the log.", ephemeral=True)
            return
        await interaction.response.send_message(
            "🧭 Choose a destination:", view=PoseSelectView(self.uid, crew), ephemeral=True
        )

    def _nav_button(self, emoji: str, direction: str) -> discord.ui.Button:
        button = discord.ui.Button(emoji=emoji, style=discord.ButtonStyle.secondary)

        async def _callback(interaction: discord.Interaction, direction=direction):
            await self._move(interaction, direction)

        button.callback = _callback
        self._nav_buttons[direction] = button
        return button

    def set_status(self, text: str):
        self.status.content = text

    def _compute_board_actions(self, player) -> dict:
        """Which D-pad directions (if any) are boarding shortcuts right
        now: "disembark" — aboard the ship, this direction points at an
        island tile; "reboard" — on foot, this direction points at the
        crew's ship tile. Recomputed fresh each time, never cached, since
        the ship and player can both move between presses."""
        actions = {}
        if not player or not player["crew_id"]:
            return actions

        map_render._load_map()
        hex_lookup = map_render._cache["hex_lookup"]
        crew = db.get_crew(player["crew_id"])
        if not crew:
            return actions
        sq, sr = crew["q"] or 0, crew["r"] or 0

        if player["following_id"] == "ship":
            for direction, (dq, dr) in game.HEX_DIRECTIONS.items():
                if hex_lookup.get((sq + dq, sr + dr)) == "island":
                    actions[direction] = "disembark"
        else:
            pq, pr = game.get_position(self.uid)
            for direction, (dq, dr) in game.HEX_DIRECTIONS.items():
                if (pq + dq, pr + dr) == (sq, sr):
                    actions[direction] = "reboard"

        return actions

    def _refresh_buttons(self):
        """The 🚶/⛵ button: 🚶 steps ashore when an island is next to the ship,
        ⛵ reboards when the ship is next to you; greyed out otherwise."""
        player  = db.get_player(self.uid)
        actions = self._compute_board_actions(player) if player else {}
        on_ship = bool(player) and player["following_id"] == "ship"
        self.board_button.emoji    = "🚶" if on_ship else "⛵"
        self.board_button.disabled = not actions
        auto = getattr(self, "auto_button", None)
        if auto:
            sailing = bool(self.auto_task) and not self.auto_task.done()
            auto.label = "Stop" if sailing else "Auto"
            auto.style = discord.ButtonStyle.danger if sailing else discord.ButtonStyle.secondary
            auto.disabled = not on_ship   # sailing only: greyed out while ashore

    async def _board_pressed(self, interaction: discord.Interaction):
        if await _locked(interaction, self.uid):
            return
        player  = db.get_player(self.uid)
        actions = self._compute_board_actions(player) if player else {}
        if not actions:
            await interaction.response.send_message("There's nowhere to board or disembark here.", ephemeral=True)
            return
        direction, action = next(iter(actions.items()))
        await self._board(interaction, player, direction, action)

    async def _rejoin(self, interaction: discord.Interaction):
        """Teleport back to the captain's position (crewmates) — the old /travel rejoin."""
        if await _locked(interaction, self.uid):
            return
        uid    = self.uid
        player = db.get_player(uid)
        crew   = db.get_crew(player["crew_id"]) if player and player["crew_id"] else None
        if not crew:
            await interaction.response.send_message("You're not in a crew.", ephemeral=True)
            return
        if player["following_id"] == "ship":
            await interaction.response.send_message("You're already on the ship.", ephemeral=True)
            return
        cq, cr = game.get_position(str(crew["captain_id"]))
        db.update_player_position(uid, cq, cr)
        db.set_following(uid, str(crew["captain_id"]))
        self.set_status(_map_status_text(db.get_player(uid), crew))
        self._refresh_buttons()
        await self._rerender(interaction)
        await interaction.followup.send("You rejoined the captain.", ephemeral=True)

    async def _auto(self, interaction: discord.Interaction):
        """Auto-sail toward the log pose (captain only): one roll every
        AUTO_STEP_SECONDS until rolls run out or land is straight ahead.
        Pressing it again while sailing stops it."""
        if self.auto_task and not self.auto_task.done():
            self.auto_task.cancel()
            self.auto_task = None
            self._refresh_buttons()
            await interaction.response.edit_message(view=self)
            return
        if await _locked(interaction, self.uid):
            return
        uid    = self.uid
        player = db.get_player(uid)
        if not player or not player["crew_id"]:
            await interaction.response.send_message("You need to be in a crew.", ephemeral=True)
            return
        crew = db.get_crew(player["crew_id"])
        if not crew or str(crew["captain_id"]) != uid:
            await interaction.response.send_message("Only the captain can navigate.", ephemeral=True)
            return
        if player["following_id"] != "ship":   # e.g. pressed on an older map message
            await interaction.response.send_message("You need to be on the ship to use Auto.", ephemeral=True)
            return
        self.auto_task = asyncio.create_task(self._auto_loop(interaction, player["crew_id"]))
        self._refresh_buttons()
        await interaction.response.edit_message(view=self)

    async def _auto_loop(self, interaction: discord.Interaction, crew_id):
        stop = None
        try:
            while True:
                land = game.land_ahead(crew_id)
                if land:
                    stop = f"⚓ Land ahead: **{land}**. The ship stops."
                    break
                new_q, new_r, ok, reason = game.step_toward_log_pose(crew_id)
                if not ok:
                    stop = MOVE_FAILURE.get(reason, reason)
                    break
                new_q, new_r, swept = game.check_ship_whirlpool(crew_id, new_q, new_r)
                if reason in game.HEX_DIRECTIONS:
                    self.heading = reason
                rolls = db.get_crew(crew_id)["roll"] or 0
                self.set_status(f"⛵ `{_roll_bar(rolls)}` {rolls}/{game.ROLL_MAX} rolls")
                await interaction.edit_original_response(attachments=[await self._render_file()], view=self)
                if swept:
                    stop = f"🌀 A whirlpool swallows the ship and spits it out at `q={new_q}, r={new_r}`!"
                    break
                alert = _tile_alert(new_q, new_r, self.uid)
                if alert:
                    await interaction.followup.send(alert, ephemeral=True)
                await asyncio.sleep(AUTO_STEP_SECONDS)
        except asyncio.CancelledError:
            return
        except discord.HTTPException:
            return   # message gone or token expired
        self.auto_task = None
        self._refresh_buttons()
        try:
            await interaction.edit_original_response(view=self)
            if stop:
                await interaction.followup.send(stop, ephemeral=True)
        except discord.HTTPException:
            pass

    def _stop_auto(self):
        if self.auto_task and not self.auto_task.done():
            self.auto_task.cancel()
        self.auto_task = None

    async def on_timeout(self):
        self._stop_auto()

    async def _board(self, interaction: discord.Interaction, player, direction: str, action: str):
        """Execute a disembark/reboard shortcut in place of normal
        movement — free (no roll cost), matching the old dedicated
        commands this replaces."""
        self._stop_auto()
        uid  = self.uid
        crew = db.get_crew(player["crew_id"]) if player["crew_id"] else None
        if not crew:
            await interaction.response.send_message("Crew not found.", ephemeral=True)
            return
        sq, sr = crew["q"] or 0, crew["r"] or 0

        if action == "disembark":
            dq, dr = game.HEX_DIRECTIONS[direction]
            lq, lr = sq + dq, sr + dr
            db.update_player_position(uid, lq, lr)
            is_captain = str(crew["captain_id"]) == uid
            db.set_following(uid, None if is_captain else str(crew["captain_id"]))
            p     = db.get_player(uid)
            rolls = p["walk_roll"] if p and p["walk_roll"] is not None else 0
            self.set_status(f"🚶 `{_roll_bar(rolls, max_rolls=game.WALK_ROLL_MAX)}` {rolls}/{game.WALK_ROLL_MAX} walk moves")
            moved_q, moved_r = lq, lr
            confirm = "You stepped ashore." if is_captain else "You stepped ashore, following the captain."
        else:
            db.update_player_position(uid, sq, sr)
            db.set_following(uid, "ship")
            rolls = crew["roll"] or 0
            self.set_status(f"⛵ `{_roll_bar(rolls)}` {rolls}/{game.ROLL_MAX} rolls")
            moved_q, moved_r = sq, sr
            confirm = "You're back on the ship."

        self._refresh_buttons()
        await self._rerender(interaction)
        await interaction.followup.send(confirm, ephemeral=True)

        alert = _tile_alert(moved_q, moved_r, uid)
        if alert:
            await interaction.followup.send(alert, ephemeral=True)

        if action == "disembark":
            found = treasure.search(uid, moved_q, moved_r, ashore=True)
            if found:
                await interaction.followup.send(found, ephemeral=True)
            boxes = map_render.get_dialogue(moved_q, moved_r)
            if boxes:
                dview = DialogueView(uid, boxes)
                await interaction.followup.send(embed=dview.embed(), view=dview, ephemeral=True)
            await _ambush(interaction, uid, moved_q, moved_r)

    async def _rerender(self, interaction: discord.Interaction):
        """Re-render the map image at the player's new position and edit
        it into the same component in place — this is the only thing that
        ever edits onto the component; every alert below goes ephemeral."""
        await interaction.response.edit_message(attachments=[await self._render_file()], view=self)

    async def _render_file(self):
        loop  = asyncio.get_event_loop()
        faces = await map_faces.faces_near(self.uid, self.guild, MAP_VIEW_RADIUS)
        buf   = await loop.run_in_executor(
            None, lambda: map_render.render_map(
                self.uid, MAP_COLLECT_RADIUS, MAP_VIEW_RADIUS,
                self.show_topography, self.show_roll, self.show_topography,
                heading=self.heading, faces=faces,
            )
        )
        return discord.File(buf, filename="map.png")

    async def _move(self, interaction: discord.Interaction, direction: str):
        self._stop_auto()   # steering by hand takes over from auto-sail
        if await _locked(interaction, self.uid):
            return
        uid    = self.uid
        player = db.get_player(uid)
        if not player:
            await interaction.response.send_message("Register first.", ephemeral=True)
            return

        swept       = False
        moved_q     = moved_r = None
        was_on_ship = player["following_id"] == "ship"

        if was_on_ship:
            crew = db.get_crew(player["crew_id"]) if player["crew_id"] else None
            if not crew:
                await interaction.response.send_message("Crew not found.", ephemeral=True)
                return
            if str(crew["captain_id"]) != uid:
                await interaction.response.send_message("Only the captain can steer.", ephemeral=True)
                return
            new_q, new_r, ok, reason = game.move_ship(player["crew_id"], direction)
            if not ok:
                await interaction.response.send_message(MOVE_FAILURE.get(reason, reason), ephemeral=True)
                return
            new_q, new_r, swept = game.check_ship_whirlpool(player["crew_id"], new_q, new_r)
            crew  = db.get_crew(player["crew_id"])
            rolls = crew["roll"] or 0
            self.heading = direction
            self.set_status(f"⛵ `{_roll_bar(rolls)}` {rolls}/{game.ROLL_MAX} rolls")
            moved_q, moved_r = new_q, new_r

        elif player["following_id"] and player["following_id"] != uid:
            await interaction.response.send_message(
                "You're following the captain and can't move independently.", ephemeral=True
            )
            return

        else:
            new_q, new_r, ok, reason = game.move_player(uid, direction)
            if not ok:
                await interaction.response.send_message(MOVE_FAILURE.get(reason, reason), ephemeral=True)
                return
            p     = db.get_player(uid)
            rolls = p["walk_roll"] if p and p["walk_roll"] is not None else 0
            self.set_status(f"🚶 `{_roll_bar(rolls, max_rolls=game.WALK_ROLL_MAX)}` {rolls}/{game.WALK_ROLL_MAX} walk moves")
            moved_q, moved_r = new_q, new_r

        self._refresh_buttons()
        await self._rerender(interaction)

        # Extra alerts — ephemeral only, never edited onto the component.
        if swept:
            await interaction.followup.send(
                f"🌀 A whirlpool swallows you and spits you out at `q={moved_q}, r={moved_r}`!",
                ephemeral=True,
            )
        alert = _tile_alert(moved_q, moved_r, uid)
        if alert:
            await interaction.followup.send(alert, ephemeral=True)

        if not was_on_ship:
            found = treasure.search(uid, moved_q, moved_r)
            if found:
                await interaction.followup.send(found, ephemeral=True)
            boxes = map_render.get_dialogue(moved_q, moved_r)
            if boxes:
                dview = DialogueView(uid, boxes)
                await interaction.followup.send(embed=dview.embed(), view=dview, ephemeral=True)
            await _ambush(interaction, uid, moved_q, moved_r)


@discord.app_commands.command(name="map", description="View your current area and move")
@discord.app_commands.guilds(GUILD_ID)
async def map_cmd(interaction: discord.Interaction):
    uid    = str(interaction.user.id)
    player = db.get_player(uid)
    if not player:
        await interaction.response.send_message(
            "Register first — pick your allegiance from the role picker.", ephemeral=True
        )
        return

    crew = db.get_crew(player["crew_id"]) if player["crew_id"] else None
    is_navigator, is_helmsman, is_captain = _map_roles(interaction, crew)
    show_topography = is_navigator
    show_roll       = is_captain or is_helmsman

    await interaction.response.defer(ephemeral=True)
    loop  = asyncio.get_event_loop()
    faces = await map_faces.faces_near(uid, interaction.guild, MAP_VIEW_RADIUS)
    buf   = await loop.run_in_executor(
        None, lambda: map_render.render_map(
            uid, MAP_COLLECT_RADIUS, MAP_VIEW_RADIUS, show_topography, show_roll, show_topography,
            faces=faces,
        )
    )
    if not buf:
        await interaction.followup.send(
            "You are not registered yet. Use `/register` first.", ephemeral=True
        )
        return

    view = MapView(uid=uid, show_topography=show_topography, show_roll=show_roll, guild=interaction.guild)
    view.set_status(_map_status_text(player, crew))
    file = discord.File(buf, filename="map.png")
    await interaction.followup.send(file=file, view=view, ephemeral=True)

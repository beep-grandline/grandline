# ═══════════════════════════════════════════════════════════════════════════════
#  battle.py  ·  Pure battle logic for the Discord bot.
#  No print statements. No Discord imports. No DB calls.
#  All state is a plain JSON-serialisable dict.
# ═══════════════════════════════════════════════════════════════════════════════

import random

# Counter damage on a successful block, as a fraction of the hit that was blocked.
COUNTER_HIT_FRACTION = 0.5
# Block chance at equal ATK/DEF, and its limits. Scales with (DEF / ATK) ** 0.5.
BLOCK_BASE_CHANCE = 0.50
BLOCK_MIN_CHANCE  = 0.25
BLOCK_MAX_CHANCE  = 0.85
# Phoenix fruit users heal this much HP at the end of every turn.
PHOENIX_REGEN = 20
# A successful dodge powers up your next attack by this much.
DODGE_BONUS_MULT = 1.5

# Damage scaling.
#  DAMAGE_SCALE      — global flat multiplier on all damage (tune to slow/speed fights).
#  ATK_DEF_EXPONENT  — dampens the atk/defense ratio so stat gaps matter but don't
#                      nuke. 1.0 = raw linear ratio (old behaviour); 0.5 = square-root
#                      dampening (a 8× atk advantage becomes ~2.8×, not 8×).
DAMAGE_SCALE     = 1.0
CRIT_MULT        = 2.0   # damage multiplier on a critical hit
SUPER_CRIT_MULT  = 3.0   # damage multiplier on a super critical hit
CRIT_CHANCE      = 1 / 15
SUPER_CRIT_CHANCE = 1 / 30
CRIT_MULTS = {0: 1.0, 1: CRIT_MULT, 2: SUPER_CRIT_MULT}

def _roll_crit():
    """0 = normal, 1 = critical, 2 = super critical."""
    r = random.random()
    if r < SUPER_CRIT_CHANCE:
        return 2
    if r < SUPER_CRIT_CHANCE + CRIT_CHANCE:
        return 1
    return 0
ATK_DEF_EXPONENT = 0.5

# ── Pool-stat move model ──────────────────────────────────────────────────────
# Moves carry three 1-6 pool scores (power / accuracy / speed). These map to
# battle effects here; keep in sync with kit_commands.
#   MOVE_DMG_BASE — damage of a power-1 move at equal atk/def. Fight-length knob.
MOVE_DMG_BASE = 16

def _move_dmg_mult(power):   return 0.7 + 0.1 * (max(1, min(6, power)) - 1)   # 0.70 .. 1.20
def _move_hit_pct(accuracy): return 55 + 8 * (max(1, min(6, accuracy)) - 1)   # 55 .. 95
def _move_evasion(speed):    return max(0, 7 * (max(1, min(6, speed)) - 1))    # 0 .. 35
def _move_pierce(speed):     return max(0, 3 * (max(1, min(6, speed)) - 1))    # 0 .. 15

# ── Type Chart 1: Elemental (Pokemon gen 6) ───────────────────────────────────

ELEMENTAL_CHART = {
    "Normal":   {"Rock": 0.5, "Steel": 0.5, "Ghost": 0},
    "Fire":     {"Fire": 0.5, "Water": 0.5, "Rock": 0.5, "Dragon": 0.5,
                 "Grass": 2, "Ice": 2, "Bug": 2, "Steel": 2},
    "Water":    {"Water": 0.5, "Grass": 0.5, "Dragon": 0.5,
                 "Fire": 2, "Ground": 2, "Rock": 2},
    "Grass":    {"Fire": 0.5, "Grass": 0.5, "Poison": 0.5, "Flying": 0.5,
                 "Bug": 0.5, "Dragon": 0.5, "Steel": 0.5,
                 "Water": 2, "Ground": 2, "Rock": 2},
    "Electric": {"Grass": 0.5, "Electric": 0.5, "Dragon": 0.5, "Ground": 0,
                 "Water": 2, "Flying": 2},
    "Ice":      {"Water": 0.5, "Ice": 0.5, "Fire": 0.5, "Steel": 0.5,
                 "Grass": 2, "Ground": 2, "Flying": 2, "Dragon": 2},
    "Fighting": {"Poison": 0.5, "Flying": 0.5, "Psychic": 0.5,
                 "Bug": 0.5, "Fairy": 0.5, "Ghost": 0,
                 "Normal": 2, "Ice": 2, "Rock": 2, "Dark": 2, "Steel": 2},
    "Poison":   {"Poison": 0.5, "Ground": 0.5, "Rock": 0.5,
                 "Ghost": 0.5, "Steel": 0,
                 "Grass": 2, "Fairy": 2},
    "Ground":   {"Grass": 0.5, "Bug": 0.5, "Flying": 0,
                 "Fire": 2, "Electric": 2, "Poison": 2, "Rock": 2, "Steel": 2},
    "Flying":   {"Electric": 0.5, "Rock": 0.5, "Steel": 0.5,
                 "Grass": 2, "Fighting": 2, "Bug": 2},
    "Psychic":  {"Psychic": 0.5, "Steel": 0.5, "Dark": 0,
                 "Fighting": 2, "Poison": 2},
    "Bug":      {"Fire": 0.5, "Fighting": 0.5, "Flying": 0.5,
                 "Ghost": 0.5, "Steel": 0.5, "Fairy": 0.5,
                 "Grass": 2, "Psychic": 2, "Dark": 2},
    "Rock":     {"Fighting": 0.5, "Ground": 0.5, "Steel": 0.5,
                 "Fire": 2, "Ice": 2, "Flying": 2, "Bug": 2},
    "Ghost":    {"Normal": 0, "Dark": 0.5, "Ghost": 2, "Psychic": 2},
    "Dragon":   {"Steel": 0.5, "Fairy": 0, "Dragon": 2},
    "Dark":     {"Fighting": 0.5, "Dark": 0.5, "Fairy": 0.5,
                 "Ghost": 2, "Psychic": 2},
    "Steel":    {"Fire": 0.5, "Water": 0.5, "Electric": 0.5, "Steel": 0.5,
                 "Ice": 2, "Rock": 2, "Fairy": 2},
    "Fairy":    {"Fire": 0.5, "Poison": 0.5, "Steel": 0.5,
                 "Fighting": 2, "Dragon": 2, "Dark": 2},
}

# ── Type Chart 2: Physical defense ───────────────────────────────────────────

PHYSICAL_CHART = {
    "none":    {"slash": 1.0,  "blunt": 1.0,  "pierce": 1.0},
    "sponge":  {"slash": 2.0,  "blunt": 0.0,  "pierce": 1.0},
    "armor":   {"slash": 0.7,  "blunt": 0.6,  "pierce": 1.5},
    "logia":   {"slash": 0.0,  "blunt": 0.0,  "pierce": 0.0},
    "shell":   {"slash": 0.6,  "blunt": 0.45, "pierce": 2.0},
    "buffer":  {"slash": 0.5,  "blunt": 0.8,  "pierce": 0.5},
    "deflect": {"slash": 0.7,  "blunt": 0.5,  "pierce": 0.5},
    "escape":  {"slash": 1.0,  "blunt": 1.0,  "pierce": 1.0},
    "big":     {"slash": 0.8,  "blunt": 0.5,  "pierce": 0.9},
}

ACCURACY_MOD_TYPES = {"deflect", "big"}
BLOCK_ONLY_TYPES   = {"shell", "buffer"}
PASSIVE_DMG_TYPES  = {"none", "sponge", "armor", "logia"}

ESCAPE_MODIFIERS = {
    "escape": 1.8,
    "none":   1.0,
    "sponge": 1.0,
    "armor":  0.9,
    "logia":  0.9,
    "shell":  0.8,
    "buffer": 1.0,
    "deflect":1.0,
    "big":    0.7,
}

# ── Type modifier helpers ─────────────────────────────────────────────────────

def _elemental_mod(move_element, defender_type1):
    if not move_element or not defender_type1:
        return 1.0
    return ELEMENTAL_CHART.get(move_element, {}).get(defender_type1, 1.0)

HAKI_LOGIA_MOD = 0.5  # temporary: Haki role bypasses logia immunity at this fraction

def _passive_physical_mod(attack_type, defender_type2, haki=False):
    if defender_type2 == "logia" and haki:
        return HAKI_LOGIA_MOD
    if defender_type2 not in PASSIVE_DMG_TYPES:
        return 1.0
    return PHYSICAL_CHART.get(defender_type2, {}).get(attack_type, 1.0)

def _block_physical_mod(attack_type, defender_type2):
    if defender_type2 not in BLOCK_ONLY_TYPES:
        return 1.0
    return PHYSICAL_CHART.get(defender_type2, {}).get(attack_type, 1.0)

def _accuracy_mod(attack_type, defender_type2):
    if defender_type2 not in ACCURACY_MOD_TYPES:
        return 1.0
    return PHYSICAL_CHART.get(defender_type2, {}).get(attack_type, 1.0)

# ── Transform-gated fruit modifiers ───────────────────────────────────────────
# A Zoan user only projects their fruit's battle modifiers (elemental type,
# defensive passive, fruit-specific tricks like Bari blocks) while transformed.
# In base/human form they fight as if they had no fruit. Non-Zoan users are
# always "base" but keep their modifiers — hence the is_zoan gate.

def _modifiers_active(fighter):
    if fighter.get("is_zoan") and fighter.get("transform", "base") == "base":
        return False
    return True

def _eff_type1(fighter):
    return fighter.get("type1", "Normal") if _modifiers_active(fighter) else "Normal"

def _eff_type2(fighter):
    return fighter.get("type2", "none") if _modifiers_active(fighter) else "none"

def _eff_fruit_id(fighter):
    return fighter.get("fruit_id", "") if _modifiers_active(fighter) else ""

# Transform stat boosts. Only reachable by Zoan users (non-Zoan are locked to
# "base"). Hybrid trades on a balanced beast-and-man build (power + speed);
# full beast form sacrifices the human's agility for raw mass (power + defense).
TRANSFORM_STAT_MULT = {
    "base":   {"atk": 1.0,  "defense": 1.0,  "spd": 1.0},
    "hybrid": {"atk": 1.5,  "defense": 1.0,  "spd": 1.5},
    "full":   {"atk": 1.5,  "defense": 1.5,  "spd": 1.0},
}

def _stat_mult(fighter, stat):
    table = TRANSFORM_STAT_MULT.get(fighter.get("transform", "base"), TRANSFORM_STAT_MULT["base"])
    return table.get(stat, 1.0)

def _eff_atk(fighter):
    return fighter["atk"] * _stat_mult(fighter, "atk")

def _eff_def(fighter):
    return max(1, fighter["defense"] * _stat_mult(fighter, "defense"))

def _eff_spd(fighter):
    return fighter["spd"] * _stat_mult(fighter, "spd")

# ── Rolls ─────────────────────────────────────────────────────────────────────

def _roll_dodge(defender, attacker, move):
    move_spd           = move.get("spd", 5)
    def_spd            = _eff_spd(defender)
    attacker_effective = _eff_spd(attacker) + move_spd
    chance             = def_spd / (def_spd + attacker_effective)
    return random.random() < chance, round(chance * 100)

def _roll_block(defender, attacker):
    if _eff_fruit_id(defender) == "bari":  # Bari Bari — blocks never fail
        return True, 100
    ratio  = _eff_def(defender) / max(_eff_atk(attacker), 1)
    chance = max(BLOCK_MIN_CHANCE, min(BLOCK_MAX_CHANCE, BLOCK_BASE_CHANCE * ratio ** 0.5))
    return random.random() < chance, round(chance * 100)

def _roll_escape(escaper, pursuer):
    esc_spd, pur_spd = _eff_spd(escaper), _eff_spd(pursuer)
    speed_ratio = esc_spd / (esc_spd + pur_spd)
    escape_mod  = ESCAPE_MODIFIERS.get(_eff_type2(escaper), 1.0)
    chance      = min(0.99, speed_ratio * escape_mod)
    return random.random() < chance, round(chance * 100)

# ── Damage calculation ────────────────────────────────────────────────────────

def _raw_damage(attacker, defender, move):
    """A move's unblocked damage with no rolls. Used to size block counters."""
    ratio = _eff_atk(attacker) / max(_eff_def(defender), 1)
    base  = MOVE_DMG_BASE * _move_dmg_mult(move.get("power", 3)) * (ratio ** ATK_DEF_EXPONENT) * DAMAGE_SCALE
    e_mod = _elemental_mod(move.get("element", _eff_type1(attacker)), _eff_type1(defender))
    p_mod = _passive_physical_mod(move.get("attack_type", "blunt"), _eff_type2(defender), haki=attacker.get("haki", False))
    return base * e_mod * p_mod

def _calculate_damage(attacker, defender, move, is_blocking=False, allow_crit=True, always_hit=False):
    attack_type = move.get("attack_type", "blunt")

    base_acc      = _move_hit_pct(move.get("accuracy", 3))
    acc_mod       = _accuracy_mod(attack_type, _eff_type2(defender))
    effective_acc = base_acc * acc_mod
    hit           = always_hit or random.uniform(0, 100) <= effective_acc
    if not hit:
        return 0, False, False, 1.0, 1.0

    ratio = _eff_atk(attacker) / max(_eff_def(defender), 1)
    base  = MOVE_DMG_BASE * _move_dmg_mult(move.get("power", 3)) * (ratio ** ATK_DEF_EXPONENT) * DAMAGE_SCALE
    base *= random.uniform(0.85, 1.15)

    crit = _roll_crit() if allow_crit else 0
    base *= CRIT_MULTS[crit]

    hot           = move.get("hot", False)
    move_element  = move.get("element", _eff_type1(attacker))
    e_mod         = _elemental_mod(move_element, _eff_type1(defender))
    haki          = attacker.get("haki", False)
    defender_type2 = _eff_type2(defender)
    # HOT bypasses armor passive resistance
    if hot and defender_type2 == "armor":
        p_mod_passive = 1.0
    else:
        p_mod_passive = _passive_physical_mod(attack_type, defender_type2, haki=haki)
    p_mod_block   = _block_physical_mod(attack_type, defender_type2) if is_blocking else 1.0
    flat_block    = 0.0 if is_blocking and defender_type2 not in BLOCK_ONLY_TYPES else 1.0
    total_p_mod   = p_mod_passive * p_mod_block * flat_block

    if e_mod == 0 or total_p_mod == 0 or abs(total_p_mod) < 1e-9:
        return 0, True, False, e_mod, total_p_mod

    final = max(1, round(base * e_mod * total_p_mod))
    # HOT adds flat bonus damage when target is blocking
    if hot and is_blocking and final > 0:
        final += 2
    return final, True, crit, e_mod, total_p_mod

# ── Helpers ───────────────────────────────────────────────────────────────────

def _effectiveness_label(e_mod, p_mod):
    combined = e_mod * p_mod
    if combined == 0:    return "→ No effect!"
    if combined >= 2.0:  return "→ Super effective!"
    if combined <= 0.5:  return "→ Not very effective..."
    return ""

# Placeholder "move" submitted by fighters with an empty kit. Always does nothing.
FLAIL_MOVE = "__flail__"
FLAIL_LINES = [
    "{name} throws a flimsy punch!",
    "{name} tries to kick, but fails spectacularly.",
    "{name} hasn't trained yet, womp womp.",
]

def _find_move(fighter, move_name):
    for m in fighter.get("moves", []):
        if m["name"].lower() == move_name.lower():
            return m
    return None

# ── Special abilities ─────────────────────────────────────────────────────────

SPECIAL_MOVES = {
    "paw_warn": {
        "name":        "✋ Nikyu Nikyu",
        "attack_type": "blunt",
        "power":       0,
        "accuracy":    100,
        "speed":       0,
        "tracking":    5,
        "hits":        1,
        "hp_cost":     0,
        "recoil":      0.0,
        "special":     "paw_warn",
    },
}

FRUIT_SPECIALS = {
    "paw": ["paw_warn"],
}


def _handle_paw_warn(actor, target, lines):
    """Phase 1: telegraph the teleport. Target has one turn to escape."""
    target["paw_incoming"]    = True
    target["paw_warning_by"]  = str(actor.get("id", ""))
    lines.append(f"✋ {actor['name']} gently places a glowing paw on {target['name']}...")
    lines.append("→ *Block and dodge are useless. Only escape can save you now.*")


def _handle_paw_teleport(actor, target, lines):
    """
    Sends target to a random island tile.
    Tries named island origins first, falls back to any hex with terrain 'island'.
    """
    try:
        from map_render import _cache, _load_map
        _load_map()

        # prefer named island origins — skip any with None coords
        origins = _cache.get("origins", {})
        valid   = [
            (name, q, r)
            for name, coords in origins.items()
            if coords is not None
            for q, r in [coords]
        ]

        # fall back to any island hex if no named origins
        if not valid:
            valid = [
                (f"({q},{r})", q, r)
                for (q, r), terrain in _cache.get("hex_lookup", {}).items()
                if terrain == "island"
            ]
    except Exception:
        valid = []

    if not valid:
        lines.append(f"✋ {actor['name']} reaches out — but nowhere to send them!")
        return

    island, q, r = random.choice(valid)
    target["teleport_to"] = {"q": q, "r": r, "island": island, "by": actor["id"]}
    lines.append(f"✋ {actor['name']} places their Nikyu Nikyu paw on {target['name']}!")
    lines.append(f"→ {target['name']} is sent flying toward **{island}**!")


# ── Impact Dial ───────────────────────────────────────────────────────────────
# Special (needs an "impact dial" in the inventory). Catch: the opponent's hit this
# turn is absorbed into the dial instead of dealing damage. Release: the stored
# damage is dealt back to the opponent.

def _impact_catch(catcher, dmg, lines):
    catcher["impact_stored"] = catcher.get("impact_stored", 0) + dmg
    lines.append(f"→ 🐚 {catcher['name']} catches the blow in their Impact Dial! "
                 f"(**{catcher['impact_stored']}** damage stored)")


# ── Action resolution ─────────────────────────────────────────────────────────

def _resolve_action(actor, target, action, move_name, opp_action):
    """
    Resolves actor's chosen action against target.
    Mutates actor["hp"] and target["hp"] in place.
    Returns list of log line strings.
    """
    lines = []

    if action == "attack":
        if move_name == FLAIL_MOVE:
            actor.pop("charging", None)
            actor.pop("dodge_bonus", None)
            lines.append(random.choice(FLAIL_LINES).format(name=actor["name"]))
            return lines

        move = _find_move(actor, move_name) if move_name else None
        if not move:
            lines.append(f"{actor['name']} tried to use an unknown move!")
            return lines

        attack_type = move.get("attack_type", "blunt")
        hits        = move.get("hits", 1)

        # special ability — handle before normal damage
        special = move.get("special")
        if special:
            lines.append(f"{actor['name']} used **{move['name']}**!")
            # dodge still applies
            if opp_action == "dodge":
                ok, pct = _roll_dodge(target, actor, move)
                if ok:
                    lines.append(f"{target['name']} evades!")
                    target["priority_next_turn"] = True
                    target["dodge_bonus"] = True
                    return lines
                else:
                    lines.append(f"{target['name']} couldn't evade!")
            if special == "paw_warn":
                _handle_paw_warn(actor, target, lines)
            elif special == "paw_teleport":
                _handle_paw_teleport(actor, target, lines)
            return lines

        # consume charge — applies regardless of hit, miss, or dodge
        charge_mult = 2.0 if actor.pop("charging", False) else 1.0
        dodge_mult  = DODGE_BONUS_MULT if actor.pop("dodge_bonus", False) else 1.0
        atk_mult    = charge_mult * dodge_mult
        atk_tag     = (" ⚡ Charged!" if charge_mult > 1.0 else "") + (" 💨 Follow-up!" if dodge_mult > 1.0 else "")

        # hp cost on use — triggers regardless of hit/miss/dodge
        hp_cost = move.get("hp_cost", 0)
        if hp_cost > 0:
            actor["hp"] = max(0, actor["hp"] - hp_cost)
            lines.append(f"{actor['name']} exerts themselves! (-{hp_cost} HP)")

        # dodge check — a successful dodge beats the whole move
        if opp_action == "dodge":
            ok, pct = _roll_dodge(target, actor, move)
            if ok:
                lines.append(f"{target['name']} dodges {actor['name']}'s {move['name']}!")
                target["priority_next_turn"] = True
                target["dodge_bonus"] = True
                return lines
            else:
                lines.append(f"{target['name']} tried to dodge but couldn't!")

        lines.append(f"{actor['name']} used **{move['name']}**!")

        if hits == 1:
            # passive evasion — a fast defender weaves out of the way of an
            # incoming attack. Only when they aren't already blocking/dodging
            # (those actions have their own dedicated rolls). Speed on the
            # attacking move pierces through some of that evasion.
            if opp_action not in ("block", "dodge"):
                ev = _move_evasion(target.get("_turn_speed", 1)) - _move_pierce(move.get("speed", 1))
                if ev > 0 and random.uniform(0, 100) < ev:
                    lines.append(f"→ {target['name']} weaves out of the way!")
                    return lines

            # ── single hit — roll block here, only for this path ──────────────
            is_blocking = (opp_action == "block")
            if is_blocking and charge_mult > 1.0:
                lines.append(f"→ The charged attack breaks through {target['name']}'s guard!")
                is_blocking = False
            elif is_blocking:
                ok, pct = _roll_block(target, actor)
                if ok:
                    block_str = f" with {target['block']}!" if target.get("block") else "!"
                    lines.append(f"{target['name']} blocks{block_str}")
                else:
                    lines.append(f"{target['name']}'s block fails!")
                    is_blocking = False

            dmg, hit, crit, e_mod, p_mod = _calculate_damage(actor, target, move, is_blocking)

            if not hit:
                lines.append("→ Missed!")
            else:
                if crit == 2:
                    lines.append("→ **SUPER CRITICAL HIT!**")
                elif crit == 1:
                    lines.append("→ Critical hit!")
                if not (dmg == 0 and is_blocking):  # skip label when block fully negates
                    label = _effectiveness_label(e_mod, p_mod)
                    if label:
                        lines.append(label)
                if dmg == 0 and is_blocking:
                    lines.append(f"→ {target['name']} blocks the hit completely!")
                elif dmg > 0:
                    if atk_mult > 1.0:
                        dmg = max(1, round(dmg * atk_mult))
                    if target.get("_catching"):
                        _impact_catch(target, dmg, lines)
                        return lines
                    target["hp"] = max(0, target["hp"] - dmg)
                    target["_hit_this_turn"] = True
                    lines.append(f"→{atk_tag} {target['name']} took **{dmg}** damage.")
                    recoil = move.get("recoil", 0.0)
                    if recoil > 0:
                        recoil_dmg = max(1, round(dmg * recoil))
                        actor["hp"] = max(0, actor["hp"] - recoil_dmg)
                        lines.append(f"→ {actor['name']} takes {recoil_dmg} recoil damage!")
                    # burn on hit
                    if move.get("burn") and random.random() < 0.30:
                        existing = [e for e in target.get("status_effects", []) if e["type"] == "burn"]
                        if existing:
                            existing[0]["turns_left"] = 2  # refresh
                        else:
                            target.setdefault("status_effects", []).append(
                                {"type": "burn", "damage": 8, "turns_left": 2}
                            )
                        lines.append(f"🔥 {target['name']} is set on fire!")
                elif dmg == 0:
                    label2 = _effectiveness_label(e_mod, p_mod)
                    if not label2:
                        lines.append("→ No effect!")

                # counter fires whenever block succeeded, even on full block
                if is_blocking:
                    counter_dmg = max(1, round(_raw_damage(actor, target, move) * COUNTER_HIT_FRACTION))
                    actor["hp"] = max(0, actor["hp"] - counter_dmg)
                    lines.append(f"→ {target['name']} counters! **{counter_dmg}** damage.")

        else:
            # ── multi-hit (multi / flurry / barrage) ──────────────────────────
            # Scale varies by tier. Damage is computed ONCE for the whole
            # sequence (scaled power × connect ratio) so the max(1,...) floor
            # doesn't inflate every tiny sub-hit. Accuracy rolls are still
            # per-hit so partial connects are meaningful.
            if hits >= 20:       # BARRAGE
                scale, acc_penalty = 3.5, 0.60
            elif hits >= 5:      # FLURRY
                scale, acc_penalty = 1.8, 0.80
            else:                # MULTI
                scale, acc_penalty = 1.3, 0.90

            # per-hit chance: the move's hit % (from its 1-6 accuracy score) times the tier penalty
            effective_acc = _move_hit_pct(move.get("accuracy", 3)) * acc_penalty

            hit_count    = 0
            blocked_full = 0
            any_blocked  = False

            # Roll block once for the whole sequence.
            block_active = False
            if opp_action == "block" and charge_mult > 1.0:
                lines.append(f"→ The charged attack breaks through {target['name']}'s guard!")
            elif opp_action == "block":
                b_ok, b_pct = _roll_block(target, actor)
                block_str = f" with {target['block']}!" if target.get("block") else "!"
                if b_ok:
                    lines.append(f"{target['name']} blocks{block_str}")
                    block_active = True
                    any_blocked  = True
                else:
                    lines.append(f"{target['name']}'s block fails!")

            # Per-hit accuracy rolls only — count connects.
            for _ in range(hits):
                if random.uniform(0, 100) <= effective_acc:
                    if block_active:
                        blocked_full += 1
                    else:
                        hit_count += 1

            landed = hit_count + blocked_full

            # Crit chance once for the sequence (treat barrage as one attack).
            got_crit = _roll_crit()

            # Single damage roll for the whole sequence, scaled by connect ratio.
            # This avoids the max(1,...) floor inflating every individual sub-hit.
            total_dmg = 0
            if hit_count > 0:
                connect_ratio = hit_count / hits
                seq_move = dict(move)
                seq_move["power"] = move["power"] * scale * connect_ratio
                dmg, did_hit, _, e_mod, p_mod = _calculate_damage(
                    actor, target, seq_move, is_blocking=False, allow_crit=False, always_hit=True
                )
                if did_hit:
                    total_dmg = round(dmg * CRIT_MULTS[got_crit])

            if got_crit == 2 and hit_count > 0:
                lines.append("→ **SUPER CRITICAL HIT in the barrage!**")
            elif got_crit == 1 and hit_count > 0:
                lines.append("→ Critical hit in the barrage!")

            if total_dmg == 0 and not any_blocked:
                lines.append("→ All hits missed!")
            else:
                if total_dmg > 0:
                    if atk_mult > 1.0:
                        total_dmg = max(1, round(total_dmg * atk_mult))
                    if target.get("_catching"):
                        _impact_catch(target, total_dmg, lines)
                        return lines
                    target["hp"] = max(0, target["hp"] - total_dmg)
                    target["_hit_this_turn"] = True
                summary = f"→{atk_tag} {landed}/{hits} connected"
                if blocked_full:
                    summary += f", {blocked_full} blocked"
                if total_dmg > 0:
                    summary += f" — **{total_dmg}** total damage"
                lines.append(summary)

                if total_dmg > 0:
                    recoil = move.get("recoil", 0.0)
                    if recoil > 0:
                        recoil_dmg = max(1, round(total_dmg * recoil))
                        actor["hp"] = max(0, actor["hp"] - recoil_dmg)
                        lines.append(f"→ {actor['name']} takes {recoil_dmg} recoil damage!")

                # counter fires if any hit was blocked (consistent with single-hit)
                if any_blocked:
                    blocked_move = dict(move)
                    blocked_move["power"] = move["power"] * scale * blocked_full / hits
                    counter_dmg = max(1, round(_raw_damage(actor, target, blocked_move) * COUNTER_HIT_FRACTION))
                    actor["hp"] = max(0, actor["hp"] - counter_dmg)
                    lines.append(f"→ {target['name']} counters! **{counter_dmg}** damage.")

    elif action == "block":
        if opp_action != "attack":
            lines.append(f"{actor['name']} takes a defensive stance.")

    elif action == "dodge":
        if opp_action != "attack":
            lines.append(f"{actor['name']} attempts to dodge.")

    elif action == "impact":
        if move_name == "release":
            stored = actor.pop("impact_stored", 0)
            if stored <= 0:
                lines.append(f"🐚 {actor['name']} presses the Impact Dial... but it's empty.")
            else:
                target["hp"] = max(0, target["hp"] - stored)
                target["_hit_this_turn"] = True
                lines.append(f"🐚💥 {actor['name']} slams the Impact Dial into {target['name']}! "
                             f"**{stored}** damage released!")
        elif opp_action != "attack":
            lines.append(f"🐚 {actor['name']} holds up an Impact Dial, but nothing comes their way.")

    elif action == "charge":
        actor["charging"] = True
        lines.append(f"⚡ {actor['name']} is charging up — next attack hits twice as hard and breaks guard!")

    elif action == "transform":
        target_form = move_name  # transform reuses the move slot for the target form
        actor["transform"] = target_form
        name   = actor["name"]
        animal = (actor.get("animal") or "beast")
        if target_form == "base":
            lines.append(f"{name} transforms into a human!")
        elif target_form == "hybrid":
            lines.append(f"{name} transforms into their **hybrid-{animal}** form!")
        else:
            article = "an" if animal[:1].lower() in "aeiou" else "a"
            lines.append(f"{name} transforms into {article} **{animal}**!")

    elif action == "escape":
        ok, pct = _roll_escape(actor, target)
        if ok:
            lines.append(f"{actor['name']} escapes the fight!")
            actor["escaped"] = True
        else:
            lines.append(f"{actor['name']} tries to escape but fails!")

    return lines

# ── Public API ────────────────────────────────────────────────────────────────

def create_battle(a_data, b_data):
    """
    Build an initial battle state from two fighter data dicts.
    a_data / b_data keys: id, name, hp, atk, defense, spd, moves,
                          type1, type2, block (optional), dodge (optional)
    Returns a JSON-serialisable state dict.
    """
    def _init(data):
        return {
            "id":       str(data["id"]),
            "name":     data["name"],
            "hp":       data["hp"],
            "max_hp":   data.get("max_hp") or data["hp"],
            "atk":      data.get("atk", 10),
            "defense":  data.get("defense", 10),
            "spd":      data.get("spd", 10),
            "moves":    data.get("moves", []),
            "type1":    data.get("type1", "Normal"),
            "type2":    data.get("type2", "none"),
            "block":    data.get("block"),
            "dodge":    data.get("dodge"),
            "haki":           data.get("haki", False),
            "fruit_id":       data.get("fruit_id", ""),
            "animal":         data.get("animal", ""),
            "is_zoan":        data.get("is_zoan", False),
            "impact_dial":    data.get("impact_dial", False),
            "avatar":         data.get("avatar"),   # thumbnail on the battle screen (None = no picture)
            "transform":      "base",
            "status_effects": [],
            "escaped":        False,
            "charging":       False,
        }

    return {
        "turn":     0,
        "fighters": {"a": _init(a_data), "b": _init(b_data)},
        "status":   "active",   # "active" | "finished"
        "winner":   None,       # None | "a" | "b" | "draw"
        "log":      [],
    }


def resolve_turn(state, action_a, action_b):
    """
    Resolve one turn of combat.

    action_a / action_b:
        ["attack", "Move Name"] | ["block", None] | ["dodge", None] | ["escape", None]

    Mutates state in place and returns (state, log_lines).
    log_lines is a list of strings ready to join into a Discord message.
    """
    # normalise — JSON round-trips turn tuples into lists
    act_a, move_a = action_a[0], action_a[1]
    act_b, move_b = action_b[0], action_b[1]

    fa = state["fighters"]["a"]
    fb = state["fighters"]["b"]

    state["turn"] += 1
    log = [f"**── Turn {state['turn']} ──**"]
    fa.pop("_hit_this_turn", None)
    fb.pop("_hit_this_turn", None)

    # This turn's move speed drives evasion + initiative. Only an attacking
    # fighter projects their move's speed; blockers/dodgers/etc. weave at 1.
    def _this_turn_speed(fighter, act, move_name):
        if act == "attack" and move_name:
            m = _find_move(fighter, move_name)
            if m:
                return m.get("speed", 1)
        return 1
    fa["_turn_speed"] = _this_turn_speed(fa, act_a, move_a)
    fb["_turn_speed"] = _this_turn_speed(fb, act_b, move_b)
    # an Impact Dial catch absorbs whatever hits this fighter this turn
    fa["_catching"] = act_a == "impact" and move_a == "catch"
    fb["_catching"] = act_b == "impact" and move_b == "catch"

    # ── Phase 2 paw check ─────────────────────────────────────────────────────
    # If a fighter has paw_incoming, the teleport fires this turn.
    # Only a successful escape can prevent it.
    for victim, attacker, victim_action in [
        (fa, fb, act_a), (fb, fa, act_b)
    ]:
        if not victim.pop("paw_incoming", False):
            continue
        by = victim.pop("paw_warning_by", "")

        if victim_action == "escape":
            ok, pct = _roll_escape(victim, attacker)
            if ok:
                log.append(f"💨 {victim['name']} breaks free just in time!")
                victim["escaped"] = True
            else:
                log.append(f"✋ {victim['name']} couldn't escape!")
                _handle_paw_teleport(attacker, victim, log)
        else:
            log.append(f"✋ Block and dodge are useless. {victim['name']} is helpless...")
            _handle_paw_teleport(attacker, victim, log)

        state["log"] = log
        return state, log
    # ── end paw check ─────────────────────────────────────────────────────────

    # dodge priority flip — successful dodge last turn grants initiative
    a_priority = fa.pop("priority_next_turn", False)
    b_priority = fb.pop("priority_next_turn", False)

    if a_priority and not b_priority:
        log.append(f"⚡ {fa['name']} moves first from last turn's dodge!")
        a_goes_first = True
    elif b_priority and not a_priority:
        log.append(f"⚡ {fb['name']} moves first from last turn's dodge!")
        a_goes_first = False
    else:
        # move speed (1-6 pool score) is a strong initiative tier on top of raw spd
        pri_move_a = (_find_move(fa, move_a) or {}).get("speed", 0) if act_a == "attack" else 0
        pri_move_b = (_find_move(fb, move_b) or {}).get("speed", 0) if act_b == "attack" else 0
        total_a = _eff_spd(fa) + pri_move_a * 4
        total_b = _eff_spd(fb) + pri_move_b * 4
        a_goes_first = total_a >= total_b

    if a_goes_first:
        first,  second  = fa, fb
        act_f,  move_f  = act_a, move_a
        act_s,  move_s  = act_b, move_b
        opp_f,  opp_s   = act_b, act_a
    else:
        first,  second  = fb, fa
        act_f,  move_f  = act_b, move_b
        act_s,  move_s  = act_a, move_a
        opp_f,  opp_s   = act_a, act_b

    log += _resolve_action(first, second, act_f, move_f, opp_f)

    if second["hp"] > 0 and not second.get("escaped"):
        log += _resolve_action(second, first, act_s, move_s, opp_s)
    elif not second.get("escaped"):
        log.append(f"{second['name']} was knocked out before they could act!")

    fa.pop("_catching", None)
    fb.pop("_catching", None)

    # getting hit on the turn you charge breaks the charge
    for fighter, act in ((fa, act_a), (fb, act_b)):
        if act == "charge" and fighter.pop("_hit_this_turn", False) and fighter.pop("charging", False):
            log.append(f"💥 {fighter['name']}'s charge is broken!")

    # ── burn DoT ─────────────────────────────────────────────────────────────
    for fighter in (fa, fb):
        effects = fighter.get("status_effects", [])
        remaining = []
        for eff in effects:
            if eff["type"] == "burn":
                dmg = eff["damage"]
                fighter["hp"] = max(0, fighter["hp"] - dmg)
                log.append(f"🔥 {fighter['name']} is burning! (-{dmg} HP)")
                eff["turns_left"] -= 1
                if eff["turns_left"] > 0:
                    remaining.append(eff)
            else:
                remaining.append(eff)
        fighter["status_effects"] = remaining

    # Phoenix fruit: flat regen every turn (doesn't revive a knocked-out fighter)
    for fighter in (fa, fb):
        if fighter.get("fruit_id") == "phnx" and 0 < fighter["hp"] < fighter["max_hp"]:
            heal = min(PHOENIX_REGEN, fighter["max_hp"] - fighter["hp"])
            fighter["hp"] += heal
            log.append(f"🔥 {fighter['name']} regenerates in blue flames! (+{heal} HP)")

    # end conditions
    a_escaped = fa.get("escaped")
    b_escaped = fb.get("escaped")
    a_down    = fa["hp"] <= 0 or a_escaped
    b_down    = fb["hp"] <= 0 or b_escaped

    if a_down and b_down:
        state["status"]     = "finished"
        state["winner"]     = "draw"
        state["end_reason"] = "draw"
        log.append("Both fighters are down — it's a draw!")
    elif a_down:
        state["status"]     = "finished"
        state["winner"]     = "b"
        state["end_reason"] = "escape" if a_escaped else "hp"
    elif b_down:
        state["status"]     = "finished"
        state["winner"]     = "a"
        state["end_reason"] = "escape" if b_escaped else "hp"

    state["log"] = log
    return state, log


# ── Display helpers ───────────────────────────────────────────────────────────

def hp_bar(hp, max_hp, width=12):
    filled = min(width, round((hp / max_hp) * width)) if max_hp > 0 else 0
    if hp > 0:
        filled = max(1, filled)   # only empty at exactly 0 HP
    return "█" * max(0, filled) + "░" * (width - max(0, filled))


def status_block(state):
    """
    Returns a list of two strings, one per fighter, for embedding in Discord.
    e.g. "[████████░░░░] 213/320 HP   Luffy"
    """
    lines = []
    for side in ("a", "b"):
        f      = state["fighters"][side]
        name   = f["name"][:20]
        bar    = hp_bar(f["hp"], f["max_hp"])
        burned = any(e["type"] == "burn" for e in f.get("status_effects", []))
        suffix = " 🔥" if burned else ""
        hp_txt = f"{f['hp']}/{f['max_hp']} HP"
        lines.append(f"`[{bar}] {hp_txt:<12} {name}`{suffix}")
    return lines


def move_list(fighter_state):
    """Returns list of move name strings for a fighter. Used to build Discord select menus."""
    return [m["name"] for m in fighter_state.get("moves", [])]


def is_finished(state):
    return state["status"] == "finished"

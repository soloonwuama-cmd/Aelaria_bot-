"""Core Aelaria game rules, formulas, parsers, and reference data."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

RUNES: dict[str, int] = {
    "fire": 5,
    "earth": 3,
    "water": 2,
    "air": 1,
    "speed": 1,
    "distance": 1,
    "light": 10,
    "magic": 10,
    "darkness": 10,
    "void": 10,
}

RUNE_ALIASES: dict[str, str] = {
    "dark": "darkness",
    "motion": "speed",
    "wind": "air",
}

SCHOOLS: dict[str, dict[str, str | int]] = {
    "body": {
        "base_cost": 5,
        "description": "Anything to do with the body (e.g., magic punch, physical enhancement).",
        "amsirahc": "Red mana",
    },
    "evokation": {
        "base_cost": 6,
        "description": "Attack and offensive energy spells (e.g., firebolt, fireball).",
        "amsirahc": "Black mana",
    },
    "transmutation": {
        "base_cost": 8,
        "description": "Turning materials or substances into other things.",
        "amsirahc": "Lack of Presence",
    },
    "scrying": {
        "base_cost": 11,
        "description": "Any form of magical information gathering (4 levels; exempt from turbulence).",
        "amsirahc": "Lack of Focus",
    },
    "utility": {
        "base_cost": 12,
        "description": "Fly, invisibility, shield, unlock, and spells not in another school.",
        "amsirahc": "Blue mana",
    },
    "mind": {
        "base_cost": 16,
        "description": "Indirect (cheap) and direct (expensive takeover) mental magic.",
        "amsirahc": "Lack of Will",
    },
    "conjuration": {
        "base_cost": 25,
        "description": "Summoning/creating something where nothing was before (e.g., conjure skeleton).",
        "amsirahc": "Green mana",
    },
    "enchantment": {
        "base_cost": 28,
        "description": "Enchanting items with spells (Lvl 0 charges, Lvl 1 embedded magic).",
        "amsirahc": "White/Light mana",
    },
}

SCHOOL_ALIASES: dict[str, str] = {
    "evocation": "evokation",
    "evok": "evokation",
    "evo": "evokation",
    "trans": "transmutation",
    "scry": "scrying",
    "conj": "conjuration",
    "ench": "enchantment",
    "util": "utility",
}

GEMS: dict[str, int] = {
    "Jade": 50,
    "Emerald": 60,
    "Sapphire": 70,
    "Amethyst": 80,
    "Ruby": 90,
    "Diamond": 100,
}

NETWORKS: dict[str, str] = {
    "Manarians": "Utility / Scrying",
    "Salg": "Mind",
    "Builders": "Conjuration / Enchantment",
    "Faeries": "Transmutation",
    "Barbarians": "Evokation / Body",
}

MOMENTUM_STEPS: list[int] = [
    1, 2, 3, 4, 10, 18, 25, 33, 42, 52, 108, 212, 317, 458, 610, 810,
    1628, 2438, 2681, 3000, 6000, 12000, 24000, 48000,
]

MANA_POOLS: dict[str, dict[str, object]] = {
    "blue": {"label": "Blue Mana", "multiplier": 1, "unrefined_col": "blue_mana", "refined_col": "blue_refined", "cap_col": "blue_cap"},
    "light": {"label": "Light Mana", "multiplier": 10, "unrefined_col": "light_mana", "refined_col": "light_refined", "cap_col": "light_cap"},
    "black": {"label": "Black/Dark Mana", "multiplier": 5, "unrefined_col": "black_mana", "refined_col": "black_refined", "cap_col": "black_cap"},
    "red": {"label": "Red Mana", "multiplier": 1, "unrefined_col": "red_mana", "refined_col": "red_refined", "cap_col": "red_cap"},
    "green": {"label": "Green Mana", "multiplier": 1, "unrefined_col": "green_mana", "refined_col": "green_refined", "cap_col": "green_cap"},
}

MUNDANE_SKILLS = ("strength", "dexterity", "charisma", "wisdom", "intelligence")
MAG2_SKILLS = ("elcsum", "yetirex", "amsirahc", "modsy", "ecnegiletni")

SHIELD_FIELDS: dict[str, tuple[str, str | None]] = {
    "normal": ("shield", "shield_tier"),
    "physical": ("shield", "shield_tier"),
    "shield": ("shield", "shield_tier"),
    "light": ("light_shield", None),
    "mental": ("mental_shield", "mental_shield_tier"),
    "thought": ("mental_shield", "mental_shield_tier"),
    "ethereal": ("ethereal_shield", "ethereal_shield_tier"),
}

RULEBOOK_TOPICS: dict[str, tuple[str, str]] = {
    "bft": (
        "Brute Force Triangle",
        "**Brute Force**: Anything using mana (e.g., `firebolt 11mana`).\n"
        "**Drain**: Funnel drain drains incoming brute force; Touch drain takes `1` mana/sec exponentially (`I drain`).\n"
        "**Tap**: Stops a drain (`I tap`).",
    ),
    "adorn": (
        "Adorning (Mana Regeneration)",
        "Magically sleeping to regenerate `2^(hours - 1)` mana (`1h=1, 2h=2, 3h=4, ... 8h=128`).\n"
        "**Wake-up Cost**: Spells cost **10x** mana for `minutes = mana_gained / 10` upon waking.",
    ),
    "manarians": (
        "Manarians & Currency",
        "Mana is the currency of Aelaria (`I shake hands to give 5 mana`). Manarians enforce magical balance: "
        "good balance means they may work for you; bad balance means they take from you.",
    ),
    "mana": (
        "Mana Rules & Overcasting",
        "**0 Mana Rule**: At `0` mana, you cannot cast ANY magic, even free magic.\n"
        "**Over-Cap**: Up to `+50` over cap causes mana sweating; `> +50` causes throwing up mana (costs 1 action); "
        "**10x cap** causes explosion and death!\n"
        "**Overcasting**: Spending more mana than you have uses your blood (HP) and can kill you.",
    ),
    "light": (
        "Light Mana",
        "**~10x** as powerful as Blue Mana. Politely asks to enter & spread. At 100% you become a **Star** "
        "(no adorning; gain light mana from light/sun, cap by destroying darkness). Taking from others causes light mana to evacuate (or cease to exist as a Star).",
    ),
    "dark": (
        "Dark / Black Mana",
        "**5x** as powerful as Blue Mana. Acts like an addictive infection that spreads through your system. "
        "At 100% you become a **Shadow** (physical form consumed, no adorning; regen from darkness, gain cap by spreading darkness; can only take).",
    ),
    "scry": (
        "Scrying & Third Eye",
        "**Third Eye**: Free scrying available to everyone; enables night vision.\n"
        "**Levels 1-4**: Lvl 1 above third eye; Lvl 2 sacrifices Focus; Lvl 3 uses refined mana + more Focus; Lvl 4 causes comatose astral projection.\n"
        "Scrying is exempt from spell control turbulence.",
    ),
    "speed": (
        "Speed Magic",
        "Costs `1 mana per speed` + `1 endurance per 10 speed`. Cannot use V/S components.\n"
        "To act safely faster than `10` seconds (or tip `>9`), also spend `1 mana/sec` for mental reaction.",
    ),
    "fmb": (
        "First Move Bidding (FMB)",
        "Determines combat turn order. Players bid mana (`FMB <amount>`); highest mana bid acts first.",
    ),
    "shield": (
        "Shields & Antimagic Fields",
        "**Personal Shield**: `1 mana/dmg` (24h or until adorning). Field: `1 mana/dmg/ft` (Lvl1 `1s/int`, Lvl2 `1m/int`, Lvl3 `1h/int`).\n"
        "**Tiers**: `0` beginner, `1` lleheles (counters piercing), `2` llehensed (countered only by manipulations).\n"
        "**Thought Shield**: `1 mana/pt` against mental interference.\n"
        "**Antimagic Field**: `1 mana/effect/ft`; breaks after `int * mana_cost` mana.",
    ),
    "manipulate": (
        "Manipulating Magic",
        "**Reflect**: Free, doubles spell speed (can cause reflect wars).\n"
        "**Deflect**: Costs `1/5` of the deflected spell's mana.\n"
        "**Dispel**: Requires exact source coordinates; costs equal to the target spell's mana.",
    ),
    "presence": (
        "Presence",
        "Starts at `20` automatically. Expand by paying `mana = presence` daily (increases spell reach; visible to others).\n"
        "Also your passive mental defense. Dropping to `0` disables spellcasting; regains `20` in 1 hour.",
    ),
    "gems": (
        "Gems (Mana Conductive)",
        "Jade `50` | Emerald `60` | Sapphire `70` | Amethyst `80` | Ruby `90` | Diamond `100`.",
    ),
    "components": (
        "Verbal & Somatic Components",
        "Verbal (`V`) or Somatic (`S`) multiplies spell effect by **2x**; both (`V&S`) multiply by **4x**.\n"
        "If your component is interrupted/silenced, the spell fails and mana is lost.",
    ),
    "boam": (
        "BOAM & Intellect",
        "Repeat all 10 symbols to unlock the Book of Aelarian Magic. Gives `1 Intellect/minute` (requires full HP, full Endurance, and `Intellect <= Intelligence`).\n"
        "Spend Intellect equal to a spell's rune sum to learn it, or raise Magic School magnitudes.",
    ),
    "enchant": (
        "Prepare Spell & Enchanting",
        "**Prepare Spell**: `1 Will` + spell mana cost.\n"
        "**Lvl 0 Enchanting**: Attach charges to items (no V/S components).\n"
        "**Lvl 1 Embed Magic**: `mana * days` + `1 Will` inside antimagic casing or gem.",
    ),
    "momentum": (
        "Spell Momentum",
        "Cast 1 different spell per second around the rune circle (min `5` mana/spell). Gains follow the step curve: "
        "`1, 2, 3, 4, 10, 18, 25, 33, 42, 52, 108... 48,000`. Using the Magic symbol produces a pulse of **POWER**.",
    ),
    "kigamic": (
        "Kigamic Fields (1000+ Cap)",
        "Formula: `magic + magic + magic`. Multiplies spell effect by **10x**! Instant self-explosion if you lack sufficient Spell Control.",
    ),
    "control": (
        "Spell Control & NLP",
        "Required for spells with `>= 100 effect` (Scrying, Shielding, and Deception are exempt).\n"
        "**Mana Brakes**: `give + magic + take`.\n"
        "**NLP Overages**: Strength drains Endurance, Dexterity drains movement, Charisma increases visibility, Wisdom leaks mana (half now, half later), Intelligence is positive only if `Wisdom > Intelligence`.",
    ),
    "power": (
        "POWER & ENERGY",
        "**POWER** (`take + magic + give`, `10,000` effect via Kigamic inside self): Passive spell priority; active **10x** next spell; fuels Supercharging (`1 POWER/hr`).\n"
        "**ENERGY** (`magic + change(fire) + Energy(magic)`, `10,000` effect held externally e.g. ring): Powers conjurations & external machines.",
    ),
    "mag2": (
        "Magnitude 2 Skills",
        "Unlocked via Supercharging (`magic+magic+magic+body`, `1 Will + 100 mana/sec` or `1 POWER/hr`) and bought with Presence:\n"
        "**Elcsum**: Need `1` per `1000` effect to avoid passing out.\n"
        "**Yetirex**: Ethereal movement `1 ft/sec` per point.\n"
        "**Amsirahc**: Amplifies schools under specific conditions (must adorn equal to last effect before reuse).\n"
        "**Modsy**: Ethereal sight / FLOW.\n"
        "**Ecnegiletni**: Deep spellcasting & Magical Network invite.",
    ),
    "networks": (
        "Magical Networks",
        "**Manarians**: Utility / Scrying\n**Salg**: Mind\n**Builders**: Conjuration / Enchantment\n**Faeries**: Transmutation\n**Barbarians**: Evokation / Body",
    ),
    "stun": (
        "3 Types of Stun",
        "**Physical (Paralyze)**: `10 mana`, takes effect over 10s, paralyzes whole body.\n"
        "**Mental (Sleep)**: AoE, `1 mana/sec/sq ft`.\n"
        "**Magical (STUN)**: `1 mana/sec`.",
    ),
    "traits": (
        "Traits & Mundane Training",
        "Start with `5` mundane points. Training increases capacity by `+1/day` and takes `target_level` hours (degrades `1/day` if unmaintained).\n"
        "**Traits (Tattoos)**: Cost `10 mana cap` per skill point; cannot effectively train a skill you hold a trait for.",
    ),
}


def normalize_school(name: str) -> str | None:
    """Resolve user input into one of the 8 canonical school names."""
    key = name.strip().lower().rstrip("*")
    if key in SCHOOLS:
        return key
    return SCHOOL_ALIASES.get(key)


def normalize_rune(name: str) -> str | None:
    """Resolve user input into a canonical rune name."""
    key = name.strip().lower()
    if key in RUNES:
        return key
    return RUNE_ALIASES.get(key)


def school_upgrade_cost(school: str, current_mag: int | None) -> int:
    """Exact sheet formula: base if N/A (None), else (mag + 1) * base + base."""
    canonical = normalize_school(school)
    if canonical is None:
        raise ValueError(f"Unknown magic school: {school}")
    base = int(SCHOOLS[canonical]["base_cost"])
    if current_mag is None:
        return base
    return (current_mag + 1) * base + base


def adorn_from_hours(hours: int) -> dict[str, float | int]:
    """Calculate mana gained and wake-up penalty from adorning hours."""
    if hours <= 0:
        return {"hours": 0, "mana": 0, "wakeup_minutes": 0.0, "wakeup_hours": 0.0}
    mana = 2 ** (hours - 1)
    wakeup_minutes = mana / 10
    return {
        "hours": hours,
        "mana": mana,
        "wakeup_minutes": wakeup_minutes,
        "wakeup_hours": round(wakeup_minutes / 60, 4),
    }


def adorn_from_mana(desired_mana: int) -> dict[str, float | int]:
    """Calculate minimum adorning hours needed to reach at least desired_mana."""
    if desired_mana <= 0:
        return {"hours": 0, "mana": 0, "wakeup_minutes": 0.0, "wakeup_hours": 0.0}
    hours = math.ceil(1 + math.log2(desired_mana))
    result = adorn_from_hours(hours)
    result["desired"] = desired_mana
    return result


def momentum_calc(desired_mana: int) -> dict[str, int]:
    """Match Parsival sheet Extra Tools Spell Momentum calculator."""
    if desired_mana <= 0:
        return {"desired": 0, "mana_gained": 0, "steps": 0, "spell_control": 0}
    gained = MOMENTUM_STEPS[-1]
    steps = len(MOMENTUM_STEPS)
    for idx, val in enumerate(MOMENTUM_STEPS, start=1):
        if desired_mana <= val:
            gained = val
            steps = idx
            break
    spell_control = gained * 2 if gained * 2 < 100 else gained
    return {
        "desired": desired_mana,
        "mana_gained": gained,
        "steps": steps,
        "spell_control": spell_control,
    }


_MANA_TOKEN_RE = re.compile(
    r"^\s*([+-]?\d+)\s*(mc|lm|dm|bm|rm|gm|m|mana|blue|light|black|dark|red|green|cap)?\s*$",
    re.IGNORECASE,
)

_SUFFIX_TO_POOL: dict[str, str] = {
    "": "blue",
    "m": "blue",
    "mana": "blue",
    "blue": "blue",
    "lm": "light",
    "light": "light",
    "dm": "black",
    "bm": "black",
    "dark": "black",
    "black": "black",
    "rm": "red",
    "red": "red",
    "gm": "green",
    "green": "green",
    "mc": "cap",
    "cap": "cap",
}


def parse_mana_token(token: str) -> tuple[int, str]:
    """Parse tokens like '60m', '5lm', '30dm', '100mc', '10mana' into (amount, pool)."""
    match = _MANA_TOKEN_RE.match(token)
    if not match:
        raise ValueError(
            f"Could not parse mana value `{token}`. Examples: `60m`, `5lm`, `30dm`, `100mc`."
        )
    amount = int(match.group(1))
    suffix = (match.group(2) or "").lower()
    return amount, _SUFFIX_TO_POOL[suffix]


@dataclass
class CastCalculation:
    raw_mana: int
    pool: str
    pool_label: str
    pool_multiplier: int
    component_multiplier: int
    kigamic_multiplier: int
    power_multiplier: int
    total_effect: int
    needs_spell_control: bool
    elcsum_required: int


def calculate_cast_effect(
    amount: int,
    pool: str = "blue",
    components: str = "",
    kigamic: bool = False,
    power: bool = False,
    exempt_turbulence: bool = False,
) -> CastCalculation:
    """Compute effective spell power and spell control / elcsum thresholds."""
    if pool not in MANA_POOLS:
        raise ValueError(f"Invalid cast mana pool `{pool}`.")
    pool_info = MANA_POOLS[pool]
    pool_mult = int(pool_info["multiplier"])

    comp_norm = components.lower().replace("&", "").replace("+", "")
    has_v = "v" in comp_norm
    has_s = "s" in comp_norm
    comp_mult = (2 if has_v else 1) * (2 if has_s else 1)

    kigamic_mult = 10 if kigamic else 1
    power_mult = 10 if power else 1

    total = amount * pool_mult * comp_mult * kigamic_mult * power_mult
    return CastCalculation(
        raw_mana=amount,
        pool=pool,
        pool_label=str(pool_info["label"]),
        pool_multiplier=pool_mult,
        component_multiplier=comp_mult,
        kigamic_multiplier=kigamic_mult,
        power_multiplier=power_mult,
        total_effect=total,
        needs_spell_control=(total >= 100 and not exempt_turbulence),
        elcsum_required=total // 1000,
    )

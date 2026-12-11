"""Shared helpers for Aelaria Discord bot cogs."""

from __future__ import annotations

from typing import Any

import discord
from discord.ext import commands

import database as db
from aelaria_rules import MANA_POOLS, SCHOOLS, normalize_school, school_upgrade_cost
from google_sheets import SYNCABLE_FIELDS, SheetError, push_character_to_sheet

FIELD_ALIASES: dict[str, str] = {
    "str": "strength",
    "dex": "dexterity",
    "cha": "charisma",
    "wis": "wisdom",
    "int": "intelligence",
    "blue": "blue_mana",
    "mana": "blue_mana",
    "mc": "blue_cap",
    "cap": "blue_cap",
    "mana_cap": "blue_cap",
    "light": "light_mana",
    "dark": "black_mana",
    "black": "black_mana",
    "red": "red_mana",
    "green": "green_mana",
    "end": "endurance",
    "end_max": "endurance_max",
    "mag": "magnitude",
    "spec": "specialized_school",
    "sh": "shield",
    "light_sh": "light_shield",
    "mental_sh": "mental_shield",
    "thought": "mental_shield",
    "ethereal_sh": "ethereal_shield",
    "mental": "mental_points",
}


def resolve_field_name(raw_field: str) -> str:
    """Resolve user-entered field alias or school alias to a canonical database column name."""
    raw_key = raw_field.strip().lower()
    norm_school = normalize_school(raw_key)
    return FIELD_ALIASES.get(raw_key, norm_school or raw_key)


async def update_and_sync(
    discord_user_id: int | str,
    char_id: int | None = None,
    **fields: Any,
) -> tuple[dict[str, Any] | None, str | None]:
    """Update a character in SQLite and auto-sync changed fields to Google Sheets if enabled."""
    updated = db.update_character(discord_user_id, char_id=char_id, **fields)
    if not updated:
        return None, None

    sync_fields = set(fields.keys()) & set(SYNCABLE_FIELDS)
    if not sync_fields or not int(updated.get("sheet_auto_sync") or 0) or not (updated.get("sheet_url") or "").strip():
        return updated, None

    try:
        await push_character_to_sheet(updated, fields_filter=sync_fields)
        updated = db.update_character(
            discord_user_id,
            char_id=updated["id"],
            sheet_last_synced_at=db._now_iso(),
        )
        return updated, None
    except SheetError as exc:
        return updated, f"Google Sheet auto-sync warning: {exc}"
    except Exception as exc:
        return updated, f"Google Sheet auto-sync warning: {exc}"


async def require_character(
    ctx: commands.Context,
    member: discord.Member | None = None,
    name: str | None = None,
) -> dict[str, Any] | None:
    """Fetch active/named character for ctx.author (or member), or reply with setup prompt."""
    target = member or ctx.author
    char = db.get_character(target.id, name=name)
    if not char:
        if name:
            await ctx.send(f"Character `{name}` not found for **{target.display_name}**.")
        elif target == ctx.author:
            await ctx.send("Sheet not found. Use `!initchar [name]` to create one.")
        else:
            await ctx.send(f"No character sheet found for **{target.display_name}**.")
        return None
    return char


def split_entries(raw: str) -> list[str]:
    """Split semicolon- or comma-separated list fields into trimmed entries."""
    if not raw or raw.strip().lower() == "none":
        return []
    sep = ";" if ";" in raw else ","
    return [part.strip() for part in raw.split(sep) if part.strip()]


def add_entry(existing: str, item: str) -> str:
    """Append an entry cleanly using '; ' delimiter."""
    entries = split_entries(existing)
    entries.append(item.strip())
    return "; ".join(entries)


def remove_entry(existing: str, query: str) -> tuple[str, str | None]:
    """Remove first matching entry (case-insensitive substring or exact). Returns (new_str, removed)."""
    entries = split_entries(existing)
    q = query.strip().lower()
    for idx, entry in enumerate(entries):
        if entry.lower() == q or q in entry.lower():
            removed = entries.pop(idx)
            return "; ".join(entries), removed
    return existing, None


def adjust_mana_pool(
    char: dict[str, Any],
    pool: str,
    delta: int,
    allow_overcast: bool = True,
) -> tuple[dict[str, Any], list[str], str | None]:
    """Apply a delta to a mana pool or mana cap, enforcing Aelaria mana rules.

    Returns (updates_dict, warnings, error_message).
    """
    warnings: list[str] = []
    updates: dict[str, Any] = {}

    if pool == "cap":
        new_cap = max(0, int(char["blue_cap"]) + delta)
        updates["blue_cap"] = new_cap
        return updates, warnings, None

    if pool not in MANA_POOLS:
        return {}, [], f"Unknown mana pool `{pool}`."

    info = MANA_POOLS[pool]
    mana_col = str(info["unrefined_col"])
    cap_col = str(info["cap_col"])
    label = str(info["label"])
    current = int(char[mana_col])
    cap = int(char[cap_col])

    # 0 mana rule when spending
    if delta < 0 and current <= 0:
        return {}, [], f"**0 Mana Rule**: You have `0` {label} and cannot cast or spend magic!"

    new_val = current + delta
    if new_val < 0:
        shortfall = abs(new_val)
        if not allow_overcast:
            return {}, [], f"Not enough {label}: have `{current}`, need `{abs(delta)}`."
        new_hp = int(char["hp"]) - shortfall
        updates[mana_col] = 0
        updates["hp"] = new_hp
        warnings.append(
            f"**OVERCASTING**: Spent `{shortfall}` from blood/HP! HP is now `{new_hp}/{char['hp_max']}`."
        )
        if new_hp <= 0:
            warnings.append("**CRITICAL**: HP dropped to `0` or below from overcasting!")
        new_val = 0
    else:
        updates[mana_col] = new_val

    # Over-cap checks (skip if cap is 0 e.g. uninitialized alt pool unless > 0)
    if delta > 0 and cap > 0 and new_val > cap:
        over = new_val - cap
        if new_val >= cap * 10:
            warnings.append(
                f"**EXPLOSION RISK (10x Cap)**: `{new_val}/{cap}` {label} — rulebook says you explode and die!"
            )
        elif over > 50:
            warnings.append(
                f"**Over-Cap (+{over})**: Throwing up mana (costs 1 action until <= 50 over cap)."
            )
        else:
            warnings.append(
                f"**Over-Cap (+{over})**: Sweating mana (until back within cap `{cap}`)."
            )

    if pool == "black" and delta > 0:
        warnings.append("Dark mana is infectious (5x Blue power); 100% turns you into a Shadow.")
    elif pool == "light" and delta > 0:
        warnings.append("Light mana (10x Blue power): taking from others causes it to evacuate.")

    return updates, warnings, None


def compute_capacities(char: dict[str, Any]) -> dict[str, int]:
    """Derive spreadsheet formula capacities from character stats."""
    intelligence = int(char["intelligence"])
    magnitude = float(char["magnitude"])
    will = int(char["will"])
    return {
        "intellect_max": intelligence,
        "focus_max": int(magnitude * 5 + 15),
        "mental_points_max": intelligence * will,
    }


def build_sheet_embed(char: dict[str, Any], owner: discord.abc.User | None = None) -> discord.Embed:
    """Build a structured Discord Embed representing the full Aelaria character sheet."""
    caps = compute_capacities(char)
    spec = (char.get("specialized_school") or "").strip().lower()
    net = f" | Network: **{char['network']}**" if char.get("network") else ""

    embed = discord.Embed(
        title=f"{char['name']}'s Character Sheet",
        description=f"Magnitude **{char['magnitude']:g}**{net}",
        color=discord.Color.blue(),
    )
    if owner:
        embed.set_author(name=owner.display_name, icon_url=owner.display_avatar.url)

    # Vitals & Shields
    shields = [
        f"Shield: **{char['shield']}** (T{char['shield_tier']})",
        f"Light: **{char['light_shield']}**",
        f"Mental: **{char['mental_shield']}** (T{char['mental_shield_tier']})",
        f"Ethereal: **{char['ethereal_shield']}** (T{char['ethereal_shield_tier']})",
    ]
    embed.add_field(
        name="Vitals & Shields",
        value=(
            f"HP: **{char['hp']}/{char['hp_max']}** | Endurance: **{char['endurance']}/{char['endurance_max']}**\n"
            + " | ".join(shields)
        ),
        inline=False,
    )

    # Mana Pools
    mana_lines = []
    for key, info in MANA_POOLS.items():
        u = int(char[str(info["unrefined_col"])])
        r = int(char[str(info["refined_col"])])
        c = int(char[str(info["cap_col"])])
        if key == "blue" or u or r or c:
            ref_str = f" (Refined: {r})" if r else ""
            mana_lines.append(f"**{info['label']}**: {u}/{c}{ref_str}")
    embed.add_field(name="Mana Pools", value="\n".join(mana_lines), inline=True)

    # Units & Capacities
    embed.add_field(
        name="Units & Capacity",
        value=(
            f"Will: **{char['will']}/{char['will_max']}**\n"
            f"Presence: **{char['presence']}**\n"
            f"Intellect: **{char['intellect']}/{caps['intellect_max']}**\n"
            f"Focus: **{char['focus']}/{caps['focus_max']}**\n"
            f"Power: **{char['power']}/{char['power_max']}**\n"
            f"Mental Pts: **{char['mental_points']}/{caps['mental_points_max']}**"
        ),
        inline=True,
    )

    # Mundane & Mag 2 Skills
    mundane = (
        f"STR **{char['strength']}** | DEX **{char['dexterity']}** | CHA **{char['charisma']}** | "
        f"WIS **{char['wisdom']}** | INT **{char['intelligence']}**"
    )
    mag2_vals = [
        f"{s.title()}: **{char[s]}**"
        for s in ("elcsum", "yetirex", "amsirahc", "modsy", "ecnegiletni")
        if int(char[s]) > 0
    ]
    mag2_str = "\nMag-2: " + " | ".join(mag2_vals) if mag2_vals else ""
    embed.add_field(name="Skills", value=mundane + mag2_str, inline=False)

    # Schools of Magic
    school_lines = []
    for school in SCHOOLS:
        mag = char.get(school)
        star = "*" if school == spec else ""
        mag_str = "N/A" if mag is None else str(mag)
        next_cost = school_upgrade_cost(school, mag)
        school_lines.append(f"`{school.title()}{star}`: **{mag_str}** (next: {next_cost} Int)")
    mid = len(school_lines) // 2
    embed.add_field(name="Magic Schools (1/2)", value="\n".join(school_lines[:mid]), inline=True)
    embed.add_field(name="Magic Schools (2/2)", value="\n".join(school_lines[mid:]), inline=True)

    # Traits, Items, Spells, Notes
    traits = char.get("traits") or "None"
    items = char.get("items") or "None"
    spells = char.get("spells") or "None"
    notes = char.get("notes") or ""
    details = f"**Traits**: {traits}\n**Items**: {items}\n**Spells**: {spells}"
    if notes:
        details += f"\n**Notes**: {notes}"
    embed.add_field(name="Details & Gear", value=details[:1024], inline=False)

    footer_parts = []
    if char.get("last_active_at"):
        footer_parts.append(f"Last updated: {char['last_active_at']}")
    if (char.get("sheet_url") or "").strip():
        sync_label = "Auto-Sync ON" if int(char.get("sheet_auto_sync") or 0) else "Linked"
        footer_parts.append(f"Google Sheet: {sync_label}")
    if footer_parts:
        embed.set_footer(text=" | ".join(footer_parts))
    return embed

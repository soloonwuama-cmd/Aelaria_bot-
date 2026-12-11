"""Character creation, sheet display, and editing commands."""

from __future__ import annotations

import discord
from discord.ext import commands

import database as db
from aelaria_rules import MUNDANE_SKILLS, SCHOOLS, normalize_school
from cogs.helpers import (
    FIELD_ALIASES,
    add_entry,
    build_sheet_embed,
    compute_capacities,
    remove_entry,
    require_character,
    resolve_field_name,
    split_entries,
    update_and_sync,
)
from google_sheets import INTERNAL_SHEET_FIELDS

INT_FIELDS = {
    col
    for col, dtype in db.CHARACTER_FIELDS
    if "INTEGER" in dtype and col not in set(SCHOOLS) and col not in INTERNAL_SHEET_FIELDS
}
FLOAT_FIELDS = {"magnitude"}
SCHOOL_FIELDS = set(SCHOOLS)


class CharacterCog(commands.Cog, name="Character Sheet"):
    """Create, view, and edit your Aelaria character sheet."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.command(name="initchar", aliases=["createchar"])
    async def initchar_cmd(self, ctx: commands.Context, *, name: str = "") -> None:
        """Create a new blank Aelaria character sheet and set it as your active character."""
        char_name = name.strip() or ctx.author.display_name
        existing = db.get_character(ctx.author.id, name=char_name)
        if existing:
            await ctx.send(
                f"You already have a character named **{existing['name']}**. "
                f"Pass a new name like `!initchar <new_name>` to add another, or run `!switch {existing['name']}`."
            )
            return

        char = db.create_default_character(ctx.author.id, char_name)
        embed = build_sheet_embed(char, ctx.author)
        await ctx.send(
            content=(
                f"Created & activated character sheet **{char_name}**! "
                "Allocate your 5 mundane points with `!assign <str> <dex> <cha> <wis> <int>`, "
                "pick a specialization with `!spec <school>`, or list all characters with `!chars`."
            ),
            embed=embed,
        )

    @commands.command(name="chars", aliases=["roster", "characters"])
    async def chars_cmd(
        self, ctx: commands.Context, member: discord.Member | None = None
    ) -> None:
        """List all saved characters for you (or @member)."""
        target = member or ctx.author
        chars = db.list_characters(target.id)
        if not chars:
            await ctx.send(
                f"No saved characters found for **{target.display_name}**. Use `!initchar [name]` to create one."
            )
            return
        lines = []
        for c in chars:
            active_tag = " **[ACTIVE]**" if c["is_active"] else ""
            lines.append(
                f"• **{c['name']}**{active_tag} — Mag `{c['magnitude']:g}` | "
                f"HP `{c['hp']}/{c['hp_max']}` | Blue `{c['blue_mana']}/{c['blue_cap']}`"
            )
        embed = discord.Embed(
            title=f"{target.display_name}'s Character Roster ({len(chars)})",
            description="\n".join(lines) + "\n\nUse `!switch <name>` to change your active character.",
            color=discord.Color.blue(),
        )
        await ctx.send(embed=embed)

    @commands.command(name="switch", aliases=["use", "select"])
    async def switch_cmd(self, ctx: commands.Context, *, name: str) -> None:
        """Switch your active character sheet (e.g., !switch Parsival)."""
        char = db.switch_character(ctx.author.id, name)
        if not char:
            chars = db.list_characters(ctx.author.id)
            names = ", ".join(f"`{c['name']}`" for c in chars) or "None"
            await ctx.send(
                f"No character matching `{name}` found. Your roster: {names}."
            )
            return
        await ctx.send(
            f"Switched active character to **{char['name']}** "
            f"(HP `{char['hp']}/{char['hp_max']}`, Blue `{char['blue_mana']}/{char['blue_cap']}`)."
        )

    @commands.command(name="sheet", aliases=["char", "stats"])
    async def sheet_cmd(
        self,
        ctx: commands.Context,
        member: discord.Member | None = None,
        *,
        name: str = "",
    ) -> None:
        """Display your active sheet, a named sheet (!sheet Kael), or another player's (@user)."""
        target = member or ctx.author
        char = await require_character(ctx, target, name=name.strip() or None)
        if not char:
            return
        await ctx.send(embed=build_sheet_embed(char, target))

    @commands.command(name="assign")
    async def assign_cmd(
        self,
        ctx: commands.Context,
        strength: int,
        dexterity: int,
        charisma: int,
        wisdom: int,
        intelligence: int,
    ) -> None:
        """Set all 5 mundane skills at once: !assign <str> <dex> <cha> <wis> <int>."""
        char = await require_character(ctx)
        if not char:
            return
        vals = (strength, dexterity, charisma, wisdom, intelligence)
        if any(v < 0 for v in vals):
            await ctx.send("Skill values cannot be negative.")
            return
        updated, sync_warn = await update_and_sync(
            ctx.author.id,
            strength=strength,
            dexterity=dexterity,
            charisma=charisma,
            wisdom=wisdom,
            intelligence=intelligence,
        )
        total = sum(vals)
        note = " (Note: fresh characters start with 5 points total.)" if total != 5 else ""
        caps = compute_capacities(updated)  # type: ignore[arg-type]
        warn_suffix = f"\n{sync_warn}" if sync_warn else ""
        await ctx.send(
            f"Updated mundane skills for **{char['name']}**: "
            f"STR `{strength}`, DEX `{dexterity}`, CHA `{charisma}`, WIS `{wisdom}`, INT `{intelligence}` "
            f"(Total `{total}`, Intellect Cap `{caps['intellect_max']}`).{note}{warn_suffix}"
        )

    @commands.command(name="spec")
    async def spec_cmd(self, ctx: commands.Context, school: str) -> None:
        """Set your specialized school of magic and unlock it at Magnitude 0."""
        char = await require_character(ctx)
        if not char:
            return
        canonical = normalize_school(school)
        if not canonical:
            await ctx.send(
                f"Unknown school `{school}`. Valid schools: {', '.join(s.title() for s in SCHOOLS)}."
            )
            return
        updates: dict[str, object] = {"specialized_school": canonical}
        if char.get(canonical) is None:
            updates[canonical] = 0
        _, sync_warn = await update_and_sync(ctx.author.id, **updates)
        warn_suffix = f"\n{sync_warn}" if sync_warn else ""
        await ctx.send(
            f"**{char['name']}** is now specialized in **{canonical.title()}*** "
            f"(Magnitude `{updates.get(canonical, char[canonical])}`).{warn_suffix}"
        )

    @commands.command(name="set", aliases=["edit"])
    async def set_cmd(self, ctx: commands.Context, field: str, *, value: str) -> None:
        """Edit any character sheet field directly or with +N/-N (e.g., !set blue_cap +100)."""
        char = await require_character(ctx)
        if not char:
            return

        col = resolve_field_name(field)

        if col not in db.VALID_CHARACTER_COLUMNS or col in INTERNAL_SHEET_FIELDS:
            await ctx.send(
                f"Unknown field `{field}`. Examples: `name`, `hp`, `end`, `blue`, `blue_cap`, "
                "`light`, `black`, `str`, `dex`, `cha`, `wis`, `int`, `will`, `presence`, `intellect`, "
                "`focus`, `power`, `shield`, `evokation`, `network`, `items`, `spells`, `notes`."
            )
            return

        clean_val = value.strip()
        if col in SCHOOL_FIELDS:
            if clean_val.lower() in {"none", "n/a", "na", "null"}:
                parsed: object = None
            else:
                try:
                    if clean_val.startswith(("+", "-")) and char[col] is not None:
                        parsed = int(char[col]) + int(clean_val)
                    else:
                        parsed = int(clean_val)
                except ValueError:
                    await ctx.send(f"`{col}` must be an integer or `N/A`.")
                    return
        elif col in INT_FIELDS:
            try:
                if clean_val.startswith(("+", "-")):
                    parsed = int(char[col]) + int(clean_val)
                else:
                    parsed = int(clean_val)
            except ValueError:
                await ctx.send(f"`{col}` must be an integer.")
                return
        elif col in FLOAT_FIELDS:
            try:
                if clean_val.startswith(("+", "-")):
                    parsed = float(char[col]) + float(clean_val)
                else:
                    parsed = float(clean_val)
            except ValueError:
                await ctx.send(f"`{col}` must be a number.")
                return
        elif col == "specialized_school":
            norm = normalize_school(clean_val)
            parsed = norm or clean_val
        else:
            parsed = clean_val

        updates: dict[str, object] = {col: parsed}
        if col == "name" and isinstance(parsed, str):
            conflict = db.get_character(ctx.author.id, name=parsed)
            if conflict and conflict["id"] != char["id"]:
                await ctx.send(f"You already have another character named `{parsed}`.")
                return
        if col == "magnitude" and isinstance(parsed, (int, float)):
            updates["focus_max"] = int(parsed * 5 + 15)

        updated, sync_warn = await update_and_sync(ctx.author.id, **updates)
        warn_suffix = f"\n{sync_warn}" if sync_warn else ""
        await ctx.send(
            f"Updated **{col}** on **{updated['name']}** to `{updated[col]}`.{warn_suffix}"  # type: ignore[index]
        )

    @commands.command(name="item", aliases=["items"])
    async def item_cmd(
        self, ctx: commands.Context, action: str = "list", *, text: str = ""
    ) -> None:
        """Manage inventory items: !item list | !item add <item> | !item remove <name>."""
        char = await require_character(ctx)
        if not char:
            return
        act = action.strip().lower()
        if act == "list":
            entries = split_entries(char["items"])
            await ctx.send(f"**{char['name']}'s Items**: " + (", ".join(entries) if entries else "None"))
            return
        if act == "add" and text.strip():
            new_items = add_entry(char["items"], text)
            _, sync_warn = await update_and_sync(ctx.author.id, items=new_items)
            warn_suffix = f"\n{sync_warn}" if sync_warn else ""
            await ctx.send(f"Added `{text.strip()}` to **{char['name']}**'s items.{warn_suffix}")
            return
        if act in {"remove", "del", "drop"} and text.strip():
            new_items, removed = remove_entry(char["items"], text)
            if removed is None:
                await ctx.send(f"Could not find item matching `{text.strip()}`.")
                return
            _, sync_warn = await update_and_sync(ctx.author.id, items=new_items)
            warn_suffix = f"\n{sync_warn}" if sync_warn else ""
            await ctx.send(f"Removed `{removed}` from **{char['name']}**'s items.{warn_suffix}")
            return
        await ctx.send("Usage: `!item list`, `!item add <item>`, or `!item remove <name>`.")

    @commands.command(name="spell", aliases=["spells"])
    async def spell_cmd(
        self, ctx: commands.Context, action: str = "list", *, text: str = ""
    ) -> None:
        """Manage known spells: !spell list | !spell add <spell> | !spell remove <name>."""
        char = await require_character(ctx)
        if not char:
            return
        act = action.strip().lower()
        if act == "list":
            entries = split_entries(char["spells"])
            await ctx.send(f"**{char['name']}'s Spells**: " + (", ".join(entries) if entries else "None"))
            return
        if act == "add" and text.strip():
            new_spells = add_entry(char["spells"], text)
            _, sync_warn = await update_and_sync(ctx.author.id, spells=new_spells)
            warn_suffix = f"\n{sync_warn}" if sync_warn else ""
            await ctx.send(f"Added `{text.strip()}` to **{char['name']}**'s known spells.{warn_suffix}")
            return
        if act in {"remove", "del"} and text.strip():
            new_spells, removed = remove_entry(char["spells"], text)
            if removed is None:
                await ctx.send(f"Could not find spell matching `{text.strip()}`.")
                return
            _, sync_warn = await update_and_sync(ctx.author.id, spells=new_spells)
            warn_suffix = f"\n{sync_warn}" if sync_warn else ""
            await ctx.send(f"Removed `{removed}` from **{char['name']}**'s spells.{warn_suffix}")
            return
        await ctx.send("Usage: `!spell list`, `!spell add <spell>`, or `!spell remove <name>`.")

    @commands.command(name="trait", aliases=["traits", "tattoo"])
    async def trait_cmd(
        self,
        ctx: commands.Context,
        action: str = "list",
        skill: str = "",
        points: int = 0,
        mode: str = "",
    ) -> None:
        """Manage tattoo traits: !trait list | !trait add <skill> <points> [buy] | !trait remove <name>."""
        char = await require_character(ctx)
        if not char:
            return
        act = action.strip().lower()
        if act == "list":
            entries = split_entries(char["traits"])
            await ctx.send(
                f"**{char['name']}'s Traits**: " + (", ".join(entries) if entries else "None")
            )
            return
        if act == "add" and skill:
            norm = FIELD_ALIASES.get(skill.lower(), skill.lower())
            if norm not in MUNDANE_SKILLS or points <= 0:
                await ctx.send(
                    "Usage: `!trait add <strength|dexterity|charisma|wisdom|intelligence> <points> [buy]`"
                )
                return
            updates: dict[str, object] = {
                norm: int(char[norm]) + points,
                "traits": add_entry(char["traits"], f"{norm.title()} +{points}"),
            }
            mc_note = ""
            if mode.lower() == "buy":
                cost = points * 10
                updates["blue_cap"] = max(0, int(char["blue_cap"]) - cost)
                mc_note = f" (spent `{cost}` mana cap; new cap `{updates['blue_cap']}`)"
            _, sync_warn = await update_and_sync(ctx.author.id, **updates)
            warn_suffix = f"\n{sync_warn}" if sync_warn else ""
            await ctx.send(
                f"Applied **{norm.title()} +{points}** trait to **{char['name']}**{mc_note}. "
                f"Reminder: you cannot effectively train a skill you hold a trait for.{warn_suffix}"
            )
            return
        if act in {"remove", "del"} and skill:
            new_traits, removed = remove_entry(char["traits"], skill)
            if removed is None:
                await ctx.send(f"No trait matching `{skill}` found.")
                return
            _, sync_warn = await update_and_sync(ctx.author.id, traits=new_traits)
            warn_suffix = f"\n{sync_warn}" if sync_warn else ""
            await ctx.send(
                f"Removed trait `{removed}` from list (use `!set` if you also need to adjust the skill value).{warn_suffix}"
            )
            return
        await ctx.send("Usage: `!trait list`, `!trait add <skill> <points> [buy]`, or `!trait remove <name>`.")

    @commands.command(name="note", aliases=["notes"])
    async def note_cmd(
        self, ctx: commands.Context, action: str = "view", *, text: str = ""
    ) -> None:
        """View or update character notes: !note view | !note add <text> | !note set <text> | !note clear."""
        char = await require_character(ctx)
        if not char:
            return
        act = action.strip().lower()
        if act == "view":
            await ctx.send(f"**{char['name']}'s Notes**: {char['notes'] or 'None'}")
            return
        if act == "clear":
            _, sync_warn = await update_and_sync(ctx.author.id, notes="")
            warn_suffix = f"\n{sync_warn}" if sync_warn else ""
            await ctx.send(f"Cleared notes for **{char['name']}**.{warn_suffix}")
            return
        if act == "set":
            _, sync_warn = await update_and_sync(ctx.author.id, notes=text.strip())
            warn_suffix = f"\n{sync_warn}" if sync_warn else ""
            await ctx.send(f"Set notes for **{char['name']}**.{warn_suffix}")
            return
        if act == "add" and text.strip():
            _, sync_warn = await update_and_sync(ctx.author.id, notes=add_entry(char["notes"], text))
            warn_suffix = f"\n{sync_warn}" if sync_warn else ""
            await ctx.send(f"Added note to **{char['name']}**.{warn_suffix}")
            return
        # Treat `!note some text` as add
        combined = f"{action} {text}".strip()
        _, sync_warn = await update_and_sync(ctx.author.id, notes=add_entry(char["notes"], combined))
        warn_suffix = f"\n{sync_warn}" if sync_warn else ""
        await ctx.send(f"Added note to **{char['name']}**.{warn_suffix}")

    @commands.command(name="delchar")
    async def delchar_cmd(self, ctx: commands.Context, *, args: str = "") -> None:
        """Delete active or named character sheet (!delchar confirm | !delchar <name> confirm)."""
        tokens = args.strip().split()
        if not tokens or tokens[-1].lower() != "confirm":
            char = await require_character(ctx)
            if char:
                await ctx.send(
                    f"This will permanently delete **{char['name']}**. Run `!delchar confirm` "
                    f"(or `!delchar <name> confirm`) to proceed."
                )
            return
        target_name = " ".join(tokens[:-1]).strip() or None
        deleted_name = db.delete_character(ctx.author.id, name=target_name)
        if not deleted_name:
            await ctx.send("Character sheet not found.")
            return
        next_char = db.get_character(ctx.author.id)
        extra = f" Active character is now **{next_char['name']}**." if next_char else ""
        await ctx.send(f"Deleted character sheet **{deleted_name}**.{extra}")


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(CharacterCog(bot))

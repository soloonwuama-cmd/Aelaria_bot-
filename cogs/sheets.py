"""Google Sheets linking, importing, editing, mapping, and auto-sync commands."""

from __future__ import annotations

import json
import re
from typing import Any

import discord
from discord.ext import commands

import database as db
from aelaria_rules import normalize_school
from cogs.helpers import build_sheet_embed, require_character, resolve_field_name
from google_sheets import (
    FLOAT_FIELDS,
    INT_FIELDS,
    SCHOOL_FIELDS,
    SYNCABLE_FIELDS,
    SheetError,
    detect_cell_map,
    edit_sheet_cell,
    extract_character_updates,
    fetch_sheet_snapshot,
    get_service_account_email,
    is_write_configured,
    load_saved_cell_map,
    merge_cell_maps,
    parse_sheet_url,
    push_character_to_sheet,
    split_cell_spec,
)

_CELL_TARGET_RE = re.compile(r"^(?:[^!]+!)?[A-Za-z]{1,3}[1-9]\d*(?::(?:cur|max))?$", re.IGNORECASE)
_LOOKS_LIKE_SHEET_RE = re.compile(r"(docs\.google\.com/spreadsheets|/spreadsheets/d/|^[a-zA-Z0-9_-]{25,}$)")


def _parse_typed_field_value(char: dict[str, Any], col: str, raw_val: str) -> object:
    clean_val = raw_val.strip()
    if col in SCHOOL_FIELDS:
        if clean_val.lower() in {"none", "n/a", "na", "null"}:
            return None
        if clean_val.startswith(("+", "-")) and char.get(col) is not None:
            return int(char[col]) + int(clean_val)
        return int(clean_val)
    if col in INT_FIELDS:
        if clean_val.startswith(("+", "-")):
            return int(char.get(col) or 0) + int(clean_val)
        return int(clean_val)
    if col in FLOAT_FIELDS:
        if clean_val.startswith(("+", "-")):
            return float(char.get(col) or 0) + float(clean_val)
        return float(clean_val)
    if col == "specialized_school":
        return normalize_school(clean_val) or clean_val
    return clean_val


class SheetsCog(commands.Cog, name="Google Sheets"):
    """Link, import, edit, and sync character sheets with public Google Sheets."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.command(name="linksheet", aliases=["sheetlink", "gsheet", "connectsheet"])
    async def linksheet_cmd(
        self, ctx: commands.Context, url_or_action: str = "", *, tab: str = ""
    ) -> None:
        """Link a public Google Sheet URL to your character (!linksheet <url> [tab] | !linksheet clear)."""
        arg = url_or_action.strip()
        if not arg:
            char = await require_character(ctx)
            if not char:
                return
            url = (char.get("sheet_url") or "").strip()
            if not url:
                email = get_service_account_email()
                edit_note = (
                    f"For editing/pushing, set sheet access to **Anyone with the link can edit** "
                    f"(or share with `{email}`)."
                    if email
                    else "Reading public view links works immediately. Set `GOOGLE_SERVICE_ACCOUNT_JSON` / `_FILE` in `.env` to enable editing."
                )
                await ctx.send(
                    f"**{char['name']}** has no Google Sheet linked.\n"
                    f"Link one with `!linksheet <google_sheet_url> [tab_name]`.\n{edit_note}"
                )
                return

            sync_on = "ON" if int(char.get("sheet_auto_sync") or 0) else "OFF"
            tab_str = char.get("sheet_tab") or "(default / url gid)"
            custom_map = load_saved_cell_map(char)
            last_sync = char.get("sheet_last_synced_at") or "Never"
            email = get_service_account_email()
            embed = discord.Embed(
                title=f"Google Sheet Link — {char['name']}",
                description=url,
                color=discord.Color.green(),
            )
            embed.add_field(name="Tab", value=tab_str, inline=True)
            embed.add_field(name="Auto-Sync", value=sync_on, inline=True)
            embed.add_field(name="Last Synced", value=last_sync, inline=True)
            embed.add_field(name="Custom Cell Overrides", value=str(len(custom_map)), inline=True)
            embed.add_field(
                name="Bot Editing Configured",
                value=f"Yes (`{email}`)" if email else "No (read-only until Service Account set)",
                inline=False,
            )
            await ctx.send(embed=embed)
            return

        if arg.lower() in {"clear", "unlink", "remove"}:
            char = await require_character(ctx)
            if not char:
                return
            db.update_character(
                ctx.author.id,
                sheet_url="",
                sheet_tab="",
                sheet_auto_sync=0,
                sheet_cell_map="",
            )
            await ctx.send(f"Unlinked Google Sheet from **{char['name']}**.")
            return

        try:
            ref = parse_sheet_url(arg)
            snapshot = await fetch_sheet_snapshot(ref.canonical_url, tab=tab.strip())
        except SheetError as exc:
            await ctx.send(str(exc))
            return

        auto_map, detected_spec = detect_cell_map(snapshot.values)
        char = db.get_character(ctx.author.id)

        if not char:
            # First-time user linking a sheet directly: import and create their character!
            updates, warnings = extract_character_updates(snapshot.values, auto_map, detected_spec)
            char_name = str(updates.get("name") or snapshot.title or ctx.author.display_name).strip()
            char = db.create_default_character(ctx.author.id, char_name)
            updates.pop("name", None)
            updates["sheet_url"] = ref.canonical_url
            updates["sheet_tab"] = tab.strip()
            updates["sheet_last_synced_at"] = db._now_iso()
            char = db.update_character(ctx.author.id, char_id=char["id"], **updates)  # type: ignore[assignment]

            warn_text = ("\n" + "\n".join(f"• {w}" for w in warnings[:5])) if warnings else ""
            await ctx.send(
                content=(
                    f"Linked Google Sheet (`{snapshot.tab_title}`) and imported **{char_name}** "
                    f"({len(auto_map)} fields detected)!{warn_text}\n"
                    "Use `!pushsheet` to write updates back, or `!autosync on` to sync automatically."
                ),
                embed=build_sheet_embed(char, ctx.author),  # type: ignore[arg-type]
            )
            return

        db.update_character(
            ctx.author.id,
            char_id=char["id"],
            sheet_url=ref.canonical_url,
            sheet_tab=tab.strip(),
        )
        is_blank = not any(any(cell.strip() for cell in row) for row in snapshot.values)
        email = get_service_account_email()
        hint = (
            "The sheet appears blank — run `!pushsheet` to write a full Aelaria sheet template onto it!"
            if is_blank
            else (
                f"Detected **{len(auto_map)}** field(s). Run `!pullsheet` to import stats from the sheet, "
                "`!pushsheet` to write bot stats to it, or `!sheetmap` to inspect/adjust cell mappings."
            )
        )
        share_tip = (
            f"\nMake sure the sheet is **Anyone with the link can edit** (or shared with `{email}`) for edits."
            if email
            else "\nNote: Bot editing requires a Google Service Account (`GOOGLE_SERVICE_ACCOUNT_JSON` / `_FILE`)."
        )
        await ctx.send(
            f"Linked **{char['name']}** to Google Sheet tab `{snapshot.tab_title}`.\n{hint}{share_tip}"
        )

    @commands.command(name="unlinksheet")
    async def unlinksheet_cmd(self, ctx: commands.Context) -> None:
        """Unlink the Google Sheet from your active character."""
        char = await require_character(ctx)
        if not char:
            return
        db.update_character(
            ctx.author.id,
            char_id=char["id"],
            sheet_url="",
            sheet_tab="",
            sheet_auto_sync=0,
            sheet_cell_map="",
        )
        await ctx.send(f"Unlinked Google Sheet from **{char['name']}**.")

    @commands.command(name="pullsheet", aliases=["importsheet", "sheetpull", "syncfromsheet"])
    async def pullsheet_cmd(
        self, ctx: commands.Context, url_or_tab: str = "", *, extra_tab: str = ""
    ) -> None:
        """Import stats from your linked Google Sheet (or pass a public sheet URL)."""
        char = db.get_character(ctx.author.id)
        arg = url_or_tab.strip()

        sheet_url = ""
        tab = ""
        if arg and _LOOKS_LIKE_SHEET_RE.search(arg):
            sheet_url = arg
            tab = extra_tab.strip()
        elif arg and char and (char.get("sheet_url") or "").strip():
            sheet_url = str(char["sheet_url"])
            tab = f"{arg} {extra_tab}".strip()
        elif arg:
            # User might have passed a malformed URL with no existing sheet
            sheet_url = arg
            tab = extra_tab.strip()
        elif char and (char.get("sheet_url") or "").strip():
            sheet_url = str(char["sheet_url"])
            tab = str(char.get("sheet_tab") or "")
        else:
            await ctx.send(
                "No Google Sheet linked. Pass a public sheet URL like `!pullsheet <url>` or run `!linksheet <url>` first."
            )
            return

        try:
            ref = parse_sheet_url(sheet_url)
            snapshot = await fetch_sheet_snapshot(ref.canonical_url, tab=tab)
        except SheetError as exc:
            await ctx.send(str(exc))
            return

        auto_map, detected_spec = detect_cell_map(snapshot.values)
        custom_map = load_saved_cell_map(char) if char else {}
        effective_map = merge_cell_maps(auto_map, custom_map)
        if not effective_map:
            await ctx.send(
                "Could not detect any Aelaria fields on that Google Sheet. "
                "Use `!sheetmap <field> <cell>` to map cells, or `!pushsheet init` to write a template."
            )
            return

        updates, warnings = extract_character_updates(snapshot.values, effective_map, detected_spec)
        if not updates:
            await ctx.send(
                f"Detected {len(effective_map)} mapped cell(s), but all of them were empty or unreadable."
            )
            return

        if not char:
            char_name = str(updates.get("name") or snapshot.title or ctx.author.display_name).strip()
            char = db.create_default_character(ctx.author.id, char_name)
            updates.pop("name", None)
            updates["sheet_url"] = ref.canonical_url
            updates["sheet_tab"] = tab
            updates["sheet_last_synced_at"] = db._now_iso()
            updated = db.update_character(ctx.author.id, char_id=char["id"], **updates)
            warn_text = ("\n" + "\n".join(f"• {w}" for w in warnings[:5])) if warnings else ""
            await ctx.send(
                content=(
                    f"Imported new character **{char_name}** from Google Sheet (`{snapshot.tab_title}`) "
                    f"— {len(updates)} fields loaded.{warn_text}"
                ),
                embed=build_sheet_embed(updated, ctx.author),  # type: ignore[arg-type]
            )
            return

        # Handle possible name collision when pulling into an existing character
        if "name" in updates:
            new_name = str(updates["name"]).strip()
            if new_name and new_name.lower() != str(char["name"]).lower():
                conflict = db.get_character(ctx.author.id, name=new_name)
                if conflict and conflict["id"] != char["id"]:
                    updates.pop("name")
                    warnings.append(
                        f"Kept character name `{char['name']}` (you already have another character named `{new_name}`)."
                    )

        changed_count = sum(1 for k, v in updates.items() if char.get(k) != v)
        updates["sheet_url"] = ref.canonical_url
        if tab:
            updates["sheet_tab"] = tab
        updates["sheet_last_synced_at"] = db._now_iso()
        updated = db.update_character(ctx.author.id, char_id=char["id"], **updates)

        warn_text = ("\n" + "\n".join(f"• {w}" for w in warnings[:5])) if warnings else ""
        await ctx.send(
            content=(
                f"Pulled from Google Sheet (`{snapshot.tab_title}`) into **{updated['name']}** "  # type: ignore[index]
                f"(`{changed_count}` changed field(s), `{len(effective_map)}` mapped).{warn_text}"
            ),
            embed=build_sheet_embed(updated, ctx.author),  # type: ignore[arg-type]
        )

    @commands.command(name="pushsheet", aliases=["exportsheet", "sheetpush", "synctosheet"])
    async def pushsheet_cmd(self, ctx: commands.Context, mode: str = "") -> None:
        """Write your character's stats to the linked Google Sheet (!pushsheet [init])."""
        char = await require_character(ctx)
        if not char:
            return
        if not (char.get("sheet_url") or "").strip():
            await ctx.send("No Google Sheet linked. Run `!linksheet <url>` first.")
            return
        if not is_write_configured():
            await ctx.send(
                "Bot Google Sheet editing is not configured yet (`GOOGLE_SERVICE_ACCOUNT_JSON` / "
                "`GOOGLE_SERVICE_ACCOUNT_FILE` missing)."
            )
            return

        init_template = mode.strip().lower() in {"init", "template", "setup", "reset"}
        try:
            res = await push_character_to_sheet(char, init_template=init_template)
        except SheetError as exc:
            await ctx.send(str(exc))
            return

        db.update_character(ctx.author.id, char_id=char["id"], sheet_last_synced_at=db._now_iso())
        formula_note = ""
        if res["skipped_formulas"]:
            formula_note = (
                f"\nPreserved `{len(res['skipped_formulas'])}` formula cell(s): "
                + ", ".join(res["skipped_formulas"][:5])
            )
        if res["initialized_template"]:
            await ctx.send(
                f"Initialized Aelaria sheet template and wrote **{char['name']}** "
                f"to `{res['tab_title']}` ({res['updated_count']} fields).{formula_note}"
            )
        else:
            await ctx.send(
                f"Pushed **{char['name']}** to Google Sheet `{res['tab_title']}` "
                f"(`{res['updated_count']}` cell(s) updated).{formula_note}"
            )

    @commands.command(name="editsheet", aliases=["sheetedit", "setcell"])
    async def editsheet_cmd(self, ctx: commands.Context, target: str, *, value: str) -> None:
        """Edit a field or cell directly on your linked Google Sheet (!editsheet hp 8 | !editsheet B5 42)."""
        char = await require_character(ctx)
        if not char:
            return
        sheet_url = (char.get("sheet_url") or "").strip()
        if not sheet_url:
            await ctx.send("No Google Sheet linked. Run `!linksheet <url>` first.")
            return
        if not is_write_configured():
            await ctx.send(
                "Bot Google Sheet editing is not configured yet (`GOOGLE_SERVICE_ACCOUNT_JSON` / "
                "`GOOGLE_SERVICE_ACCOUNT_FILE` missing)."
            )
            return

        clean_target = target.strip()
        if _CELL_TARGET_RE.match(clean_target):
            try:
                edited_ref = await edit_sheet_cell(
                    sheet_url, str(char.get("sheet_tab") or ""), clean_target, value.strip()
                )
            except SheetError as exc:
                await ctx.send(str(exc))
                return
            db.update_character(ctx.author.id, char_id=char["id"], sheet_last_synced_at=db._now_iso())
            await ctx.send(f"Updated Google Sheet cell `{edited_ref}` -> `{value.strip()}`.")
            return

        col = resolve_field_name(clean_target)
        if col not in SYNCABLE_FIELDS:
            await ctx.send(
                f"Unknown field or cell `{target}`. Pass a cell like `B5` or a character field like `hp`, `blue_mana`, `str`."
            )
            return

        try:
            parsed = _parse_typed_field_value(char, col, value)
        except ValueError:
            await ctx.send(f"Invalid value `{value.strip()}` for `{col}`.")
            return

        updates: dict[str, Any] = {col: parsed}
        if col == "magnitude" and isinstance(parsed, (int, float)):
            updates["focus_max"] = int(parsed * 5 + 15)

        updated = db.update_character(ctx.author.id, char_id=char["id"], **updates)
        try:
            res = await push_character_to_sheet(updated, fields_filter=set(updates.keys()))  # type: ignore[arg-type]
        except SheetError as exc:
            await ctx.send(f"Updated **{col}** locally to `{updated[col]}`, but Google Sheet push failed: {exc}")  # type: ignore[index]
            return

        db.update_character(ctx.author.id, char_id=char["id"], sheet_last_synced_at=db._now_iso())
        if res["updated_count"] == 0:
            await ctx.send(
                f"Updated **{col}** locally to `{updated[col]}`, but `{col}` is not mapped (or is a formula) on `{res['tab_title']}`. "  # type: ignore[index]
                "Use `!sheetmap <field> <cell>` to map it."
            )
            return
        await ctx.send(
            f"Updated **{col}** on **{updated['name']}** and Google Sheet `{res['tab_title']}` -> `{updated[col]}`."  # type: ignore[index]
        )

    @commands.command(name="autosync", aliases=["sheetsync"])
    async def autosync_cmd(self, ctx: commands.Context, mode: str = "") -> None:
        """Toggle or check automatic Google Sheet syncing on stat changes (!autosync on|off)."""
        char = await require_character(ctx)
        if not char:
            return
        current = bool(int(char.get("sheet_auto_sync") or 0))
        act = mode.strip().lower()
        if not act:
            state_str = "ON" if current else "OFF"
            await ctx.send(
                f"Auto-sync for **{char['name']}** is currently **{state_str}**. "
                "Use `!autosync on` or `!autosync off`."
            )
            return

        if act in {"on", "enable", "enabled", "true", "1"}:
            new_state = 1
        elif act in {"off", "disable", "disabled", "false", "0"}:
            new_state = 0
        elif act == "toggle":
            new_state = 0 if current else 1
        else:
            await ctx.send("Usage: `!autosync on`, `!autosync off`, or `!autosync toggle`.")
            return

        if new_state == 1 and not (char.get("sheet_url") or "").strip():
            await ctx.send("Link a Google Sheet first with `!linksheet <url>`.")
            return

        db.update_character(ctx.author.id, char_id=char["id"], sheet_auto_sync=new_state)
        if new_state == 1 and not is_write_configured():
            await ctx.send(
                f"Enabled auto-sync for **{char['name']}**, but bot editing is not configured yet "
                "(`GOOGLE_SERVICE_ACCOUNT_JSON` / `GOOGLE_SERVICE_ACCOUNT_FILE` missing)."
            )
            return
        label = "ON" if new_state else "OFF"
        await ctx.send(f"Google Sheet auto-sync for **{char['name']}** is now **{label}**.")

    @commands.command(name="sheetmap", aliases=["mapcell", "cellmap"])
    async def sheetmap_cmd(
        self, ctx: commands.Context, arg1: str = "", arg2: str = ""
    ) -> None:
        """Inspect or customize field-to-cell mappings (!sheetmap | !sheetmap <field> <cell> | !sheetmap clear)."""
        char = await require_character(ctx)
        if not char:
            return
        custom_map = load_saved_cell_map(char)
        act = arg1.strip().lower()

        if act in {"clear", "reset"}:
            db.update_character(ctx.author.id, char_id=char["id"], sheet_cell_map="")
            await ctx.send(f"Cleared custom cell mappings for **{char['name']}** (auto-detection still active).")
            return

        if act in {"remove", "del", "delete"}:
            if not arg2.strip():
                await ctx.send("Usage: `!sheetmap remove <field>`")
                return
            col = resolve_field_name(arg2)
            if col not in custom_map:
                await ctx.send(f"No custom mapping found for `{arg2}`.")
                return
            custom_map.pop(col)
            db.update_character(
                ctx.author.id,
                char_id=char["id"],
                sheet_cell_map=json.dumps(custom_map) if custom_map else "",
            )
            await ctx.send(f"Removed custom mapping for `{col}`.")
            return

        if arg1.strip():
            if not arg2.strip():
                await ctx.send("Usage: `!sheetmap <field> <cell>` (e.g. `!sheetmap blue_mana D12` or `!sheetmap hp B5:cur`).")
                return
            col = resolve_field_name(arg1)
            if col not in SYNCABLE_FIELDS:
                await ctx.send(f"Unknown character field `{arg1}`.")
                return
            try:
                a1, part = split_cell_spec(arg2)
            except SheetError as exc:
                await ctx.send(str(exc))
                return
            spec = f"{a1}:{part}" if part else a1
            custom_map[col] = spec
            db.update_character(
                ctx.author.id,
                char_id=char["id"],
                sheet_cell_map=json.dumps(custom_map),
            )
            await ctx.send(f"Mapped **{col}** -> `{spec}` on **{char['name']}**.")
            return

        # Display effective mapping
        auto_map: dict[str, str] = {}
        tab_title = char.get("sheet_tab") or "Sheet"
        sheet_url = (char.get("sheet_url") or "").strip()
        if sheet_url:
            try:
                snap = await fetch_sheet_snapshot(sheet_url, tab=str(char.get("sheet_tab") or ""))
                auto_map, _ = detect_cell_map(snap.values)
                tab_title = snap.tab_title
            except SheetError as exc:
                await ctx.send(f"Could not read linked sheet for auto-detection: {exc}")
                return

        merged = merge_cell_maps(auto_map, custom_map)
        if not merged:
            await ctx.send(
                "No field mappings detected or configured yet. "
                "Link a sheet with `!linksheet <url>` or map manually with `!sheetmap <field> <cell>`."
            )
            return

        lines = []
        for field in SYNCABLE_FIELDS:
            if field in merged:
                tag = " *(custom)*" if field in custom_map else ""
                lines.append(f"`{field}` -> `{merged[field]}`{tag}")
        embed = discord.Embed(
            title=f"Cell Mapping — {char['name']} ({tab_title})",
            description="\n".join(lines)[:4000],
            color=discord.Color.blue(),
        )
        embed.set_footer(text="Customize with !sheetmap <field> <cell> | Clear with !sheetmap clear")
        await ctx.send(embed=embed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(SheetsCog(bot))

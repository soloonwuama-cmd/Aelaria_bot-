"""Custom chat message macros cog for Aelaria Discord bot."""

from __future__ import annotations

import discord
from discord.ext import commands

import database as db


class MacrosCog(commands.Cog, name="Macros"):
    """Save and trigger custom chat message macros."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.command(name="setmacro")
    async def set_macro_cmd(self, ctx: commands.Context, name: str, *, text: str) -> None:
        """Save a reusable chat macro. Example: !setmacro powercard I make a POWER card 1000mana kigamic 10,000 mana brakes"""
        clean_name = name.strip().lower()
        if not clean_name:
            await ctx.send("Please provide a valid macro name.")
            return
        db.set_macro(ctx.author.id, clean_name, text.strip())
        await ctx.send(f"Saved macro `!m {clean_name}` -> `{text.strip()}`")

    @commands.command(name="m")
    async def run_macro_cmd(
        self, ctx: commands.Context, name: str, *, extra: str = ""
    ) -> None:
        """Expand and post a saved macro in chat. Optional extra text replaces {arg} or appends."""
        macro_text = db.get_macro(ctx.author.id, name.strip().lower())
        if macro_text is None:
            await ctx.send(
                f"Macro `{name}` not found. Use `!setmacro {name} <text>` to create it."
            )
            return

        if "{arg}" in macro_text:
            rendered = macro_text.replace("{arg}", extra.strip())
        elif extra.strip():
            rendered = f"{macro_text} {extra.strip()}"
        else:
            rendered = macro_text

        await ctx.send(f"**[{ctx.author.display_name}]** {rendered}")

    @commands.command(name="macros")
    async def list_macros_cmd(self, ctx: commands.Context) -> None:
        """List all of your saved chat macros."""
        rows = db.list_macros(ctx.author.id)
        if not rows:
            await ctx.send(
                "You have no saved macros yet. Create one with `!setmacro <name> <message>`."
            )
            return
        embed = discord.Embed(
            title=f"{ctx.author.display_name}'s Macros",
            color=discord.Color.teal(),
        )
        lines = [f"`!m {name}` — {text}" for name, text in rows]
        embed.description = "\n".join(lines)[:4000]
        await ctx.send(embed=embed)

    @commands.command(name="delmacro")
    async def del_macro_cmd(self, ctx: commands.Context, name: str) -> None:
        """Delete one of your saved macros."""
        deleted = db.delete_macro(ctx.author.id, name.strip().lower())
        if not deleted:
            await ctx.send(f"Macro `{name}` was not found.")
            return
        await ctx.send(f"Deleted macro `{name.strip().lower()}`.")


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(MacrosCog(bot))

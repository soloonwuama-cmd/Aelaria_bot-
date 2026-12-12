"""Main entrypoint for the Aelaria World Discord bot."""

from __future__ import annotations

import os
from pathlib import Path

import discord
from discord.ext import commands

from database import init_db

EXTENSIONS = (
    "cogs.character",
    "cogs.gameplay",
    "cogs.reference",
    "cogs.macros",
    "cogs.sheets",
)


def load_env(env_path: Path) -> None:
    """Load key=value pairs from a local .env file into os.environ."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


class AelariaBot(commands.Bot):
    """Discord bot for managing Aelaria character sheets, combat metrics, rules, and macros."""

    async def setup_hook(self) -> None:
        init_db()
        for ext in EXTENSIONS:
            await self.load_extension(ext)


intents = discord.Intents.default()
intents.message_content = True

bot = AelariaBot(command_prefix="!", intents=intents)


@bot.event
async def on_ready() -> None:
    print(f"Logged in as {bot.user} (ID: {bot.user.id if bot.user else 'unknown'})")


@bot.event
async def on_command_error(ctx: commands.Context, error: commands.CommandError) -> None:
    """Send helpful feedback when arguments are missing or malformed."""
    if isinstance(error, commands.CommandNotFound):
        return
    if isinstance(error, commands.MissingRequiredArgument):
        await ctx.send(
            f"Missing argument `{error.param.name}`. Run `!help {ctx.command}` for usage."
        )
        return
    if isinstance(error, commands.BadArgument):
        await ctx.send(f"Invalid argument: {error} (run `!help {ctx.command}` for usage).")
        return
    if isinstance(error, commands.CommandInvokeError):
        await ctx.send(f"Command error: {error.original}")
        raise error.original
    await ctx.send(f"Error: {error}")


@bot.command(name="ping")
async def ping_cmd(ctx: commands.Context) -> None:
    """Check bot latency."""
    await ctx.send(f"Pong! ({round(bot.latency * 1000)} ms)")


@bot.command(name="aelaria", aliases=["guide", "quickstart"])
async def aelaria_cmd(ctx: commands.Context) -> None:
    """Show quickstart command guide for the Aelaria bot."""
    embed = discord.Embed(
        title="Aelaria World Bot — Quickstart",
        description="Manage character sheets, combat metrics, rule lookups, macros, and Google Sheets.",
        color=discord.Color.blue(),
    )
    embed.add_field(
        name="Character Sheet",
        value=(
            "`!initchar [name]` • `!chars` • `!switch <name>` • `!assign str dex cha wis int`\n"
            "`!spec <school>` • `!sheet [@user] [name]` • `!set <field> <value>` (supports `+N`/`-N`)\n"
            "`!item` • `!spell` • `!trait` • `!note`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Google Sheets Sync",
        value=(
            "`!linksheet <url> [tab]` • `!pullsheet [url]` • `!pushsheet [init]`\n"
            "`!editsheet <field|cell> <value>` • `!autosync <on|off>` • `!sheetmap [field] [cell]`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Gameplay & Combat",
        value=(
            "`!spend 60m` / `!gain 100mc` / `!mana +5lm` • `!shield 170m` / `!shield damage 40`\n"
            "`!cast <spell> <mana> [v|s|v&s|kigamic|power]` • `!speed <amt>` • `!drain <amt>`\n"
            "`!heal <hp>` • `!rest <hrs>` • `!adorn <hrs>` • `!boam <read|upgrade|cost>` • `!train <skill>` • `!fmb`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Rules & Macros",
        value=(
            "`!rule [topic]` • `!rune [runes...]` • `!schools [name]` • `!momentum <mana>`\n"
            "`!gems` • `!networks` • `!quest [text]` • `!day [skip N]`\n"
            "`!setmacro <name> <text>` • `!m <name>` • `!macros` • `!delmacro <name>`"
        ),
        inline=False,
    )
    await ctx.send(embed=embed)


def main() -> None:
    load_env(Path(__file__).parent / ".env")
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise RuntimeError(
            "Missing DISCORD_TOKEN. Set it in the platform environment variables "
            "(Railway/Heroku/etc.) or in a local .env file."
        )
    bot.run(os.getenv("DISCORD_TOKEN"))


if __name__ == "__main__":
    main()

"""Rulebook lookups, rune/momentum calculators, and channel quest/day tracking."""

from __future__ import annotations

import discord
from discord.ext import commands

import database as db
from aelaria_rules import (
    GEMS,
    NETWORKS,
    RULEBOOK_TOPICS,
    RUNES,
    SCHOOLS,
    adorn_from_hours,
    momentum_calc,
    normalize_rune,
    normalize_school,
    school_upgrade_cost,
)


class ReferenceCog(commands.Cog, name="Rulebook & Tools"):
    """Rulebook lookups, rune/momentum math, and campaign quest tracking."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.command(name="rule", aliases=["rules"])
    async def rule_cmd(self, ctx: commands.Context, topic: str = "") -> None:
        """Look up an Aelaria rulebook topic. Omit topic to see all topics."""
        key = topic.strip().lower()
        if not key:
            topics_list = ", ".join(f"`{k}`" for k in sorted(RULEBOOK_TOPICS))
            embed = discord.Embed(
                title="Aelaria Core Rules v1 — Topics",
                description=f"Use `!rule <topic>` to read any section:\n{topics_list}",
                color=discord.Color.gold(),
            )
            await ctx.send(embed=embed)
            return

        if key in RULEBOOK_TOPICS:
            title, body = RULEBOOK_TOPICS[key]
            await ctx.send(embed=discord.Embed(title=title, description=body, color=discord.Color.gold()))
            return

        matches = [k for k in RULEBOOK_TOPICS if key in k or key in RULEBOOK_TOPICS[k][0].lower()]
        if len(matches) == 1:
            title, body = RULEBOOK_TOPICS[matches[0]]
            await ctx.send(embed=discord.Embed(title=title, description=body, color=discord.Color.gold()))
            return
        if matches:
            await ctx.send("Multiple matches: " + ", ".join(f"`{m}`" for m in matches))
            return
        await ctx.send(f"Topic `{topic}` not found. Run `!rule` to list available topics.")

    @commands.command(name="rune", aliases=["runes"])
    async def rune_cmd(self, ctx: commands.Context, *rune_names: str) -> None:
        """List all 10 runes or sum Intellect cost to learn a spell (e.g., !rune fire magic speed air)."""
        if not rune_names:
            lines = [f"**{name.title()}**: `{cost}`" for name, cost in RUNES.items()]
            embed = discord.Embed(
                title="10 Magic Symbols (Mana Rune Conversions)",
                description="\n".join(lines) + "\n\nTip: Pass runes to calculate spell learning cost, e.g. `!rune fire magic speed air`.",
                color=discord.Color.purple(),
            )
            await ctx.send(embed=embed)
            return

        total = 0
        breakdown = []
        unknown = []
        for raw in rune_names:
            norm = normalize_rune(raw)
            if norm is None:
                unknown.append(raw)
            else:
                cost = RUNES[norm]
                total += cost
                breakdown.append(f"{norm.title()} ({cost})")

        if unknown:
            await ctx.send(
                f"Unknown rune(s): `{', '.join(unknown)}`. Valid runes: {', '.join(RUNES.keys())}."
            )
            return

        await ctx.send(
            f"**Spell Learning Cost**: {' + '.join(breakdown)} = **{total} Intellect**"
        )

    @commands.command(name="schools", aliases=["school"])
    async def schools_cmd(self, ctx: commands.Context, name: str = "") -> None:
        """List all 8 magic schools or inspect upgrade costs & Amsirahc trigger for one."""
        if not name:
            lines = []
            for s, info in SCHOOLS.items():
                lines.append(
                    f"**{s.title()}** (base `{info['base_cost']}`, Amsirahc: *{info['amsirahc']}*): {info['description']}"
                )
            embed = discord.Embed(
                title="8 Schools of Magic",
                description="\n".join(lines),
                color=discord.Color.purple(),
            )
            await ctx.send(embed=embed)
            return

        canonical = normalize_school(name)
        if not canonical:
            await ctx.send(f"Unknown school `{name}`.")
            return
        info = SCHOOLS[canonical]
        costs = [
            f"Unlock (N/A→0): `{school_upgrade_cost(canonical, None)}`",
            f"0→1: `{school_upgrade_cost(canonical, 0)}`",
            f"1→2: `{school_upgrade_cost(canonical, 1)}`",
            f"2→3: `{school_upgrade_cost(canonical, 2)}`",
        ]
        embed = discord.Embed(
            title=f"School of {canonical.title()}",
            description=(
                f"{info['description']}\n\n"
                f"**Amsirahc Amplifier**: {info['amsirahc']}\n"
                f"**Intellect Upgrade Costs**: " + " | ".join(costs)
            ),
            color=discord.Color.purple(),
        )
        await ctx.send(embed=embed)

    @commands.command(name="gems")
    async def gems_cmd(self, ctx: commands.Context) -> None:
        """Show mana-conductive gem values."""
        lines = [f"**{gem}**: `{val}`" for gem, val in GEMS.items()]
        await ctx.send(
            embed=discord.Embed(title="Gems", description="\n".join(lines), color=discord.Color.green())
        )

    @commands.command(name="networks")
    async def networks_cmd(self, ctx: commands.Context) -> None:
        """Show Magnitude 2 Magical Networks."""
        lines = [f"**{net}**: {schools}" for net, schools in NETWORKS.items()]
        await ctx.send(
            embed=discord.Embed(
                title="Magical Networks", description="\n".join(lines), color=discord.Color.dark_purple()
            )
        )

    @commands.command(name="momentum")
    async def momentum_cmd(self, ctx: commands.Context, desired_mana: int) -> None:
        """Calculate Spell Momentum steps and required Spell Control."""
        if desired_mana < 0:
            await ctx.send("Desired mana must be 0 or greater.")
            return
        res = momentum_calc(desired_mana)
        warn = (
            "\nWarning: Reaching step 10+ without sufficient Spell Control can damage or kill you!"
            if res["steps"] >= 10
            else ""
        )
        await ctx.send(
            f"**Spell Momentum Calculator** (Target: `{desired_mana}`)\n"
            f"• Total Mana Gained: **{res['mana_gained']}**\n"
            f"• Steps Required: **{res['steps']}** (min 5 mana/spell, 1/sec around rune circle)\n"
            f"• Spell Control Reference: **{res['spell_control']}**{warn}"
        )

    @commands.command(name="quest")
    async def quest_cmd(self, ctx: commands.Context, *, new_quest: str = "") -> None:
        """View or update the channel's active main quest."""
        if not new_quest:
            state = db.get_channel_state(ctx.channel.id)
            quest_text = state["main_quest"] or "No main quest set yet."
            await ctx.send(f"**Day {state['day_count']} | Main Quest**: {quest_text}")
            return
        state = db.update_channel_state(ctx.channel.id, main_quest=new_quest.strip())
        await ctx.send(f"Updated **Main Quest** (Day {state['day_count']}): {state['main_quest']}")

    @commands.command(name="day")
    async def day_cmd(self, ctx: commands.Context, action: str = "", amount: int = 1) -> None:
        """Track in-game days in this channel (e.g., !day, !day skip 1)."""
        state = db.get_channel_state(ctx.channel.id)
        if action.lower() in {"skip", "next", "add"}:
            new_day = max(1, int(state["day_count"]) + amount)
            state = db.update_channel_state(ctx.channel.id, day_count=new_day)
            await ctx.send(f"POOF! Advanced to **Day {state['day_count']}**.")
            return
        if action.isdigit():
            state = db.update_channel_state(ctx.channel.id, day_count=int(action))
            await ctx.send(f"Set channel clock to **Day {state['day_count']}**.")
            return
        quest = state["main_quest"] or "None set"
        await ctx.send(f"**Day {state['day_count']}** | Main Quest: {quest}")


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ReferenceCog(bot))

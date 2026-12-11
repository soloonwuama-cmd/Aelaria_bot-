"""Gameplay actions, combat resources, adorning, BOAM, training, and FMB cog."""

from __future__ import annotations

import discord
from discord.ext import commands

import database as db
from aelaria_rules import (
    MANA_POOLS,
    MUNDANE_SKILLS,
    SHIELD_FIELDS,
    adorn_from_hours,
    adorn_from_mana,
    calculate_cast_effect,
    normalize_school,
    parse_mana_token,
    school_upgrade_cost,
)
from cogs.helpers import (
    adjust_mana_pool,
    compute_capacities,
    require_character,
    update_and_sync,
)


class GameplayCog(commands.Cog, name="Gameplay & Combat"):
    """Live gameplay actions: casting, shields, mana, adorning, BOAM, training, and FMB."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.command(name="mana")
    async def mana_cmd(self, ctx: commands.Context, token: str = "") -> None:
        """View mana pools or adjust mana/cap (e.g., !mana -50m, !mana +100mc, !mana +5lm)."""
        char = await require_character(ctx)
        if not char:
            return
        if not token:
            lines = [
                f"**{info['label']}**: `{char[str(info['unrefined_col'])]}/{char[str(info['cap_col'])]}`"
                for key, info in MANA_POOLS.items()
                if key == "blue" or char[str(info["unrefined_col"])] or char[str(info["cap_col"])]
            ]
            await ctx.send(f"**{char['name']}'s Mana**\n" + "\n".join(lines))
            return

        try:
            amount, pool = parse_mana_token(token)
        except ValueError as exc:
            await ctx.send(str(exc))
            return

        updates, warnings, err = adjust_mana_pool(char, pool, amount)
        if err:
            await ctx.send(err)
            return
        updated, sync_warn = await update_and_sync(ctx.author.id, **updates)
        msg = _format_mana_delta_msg(updated, pool, amount)  # type: ignore[arg-type]
        if warnings:
            msg += "\n" + "\n".join(warnings)
        if sync_warn:
            msg += f"\n{sync_warn}"
        await ctx.send(msg)

    @commands.command(name="spend")
    async def spend_cmd(self, ctx: commands.Context, token: str) -> None:
        """Spend mana from a pool (e.g., !spend 60m, !spend 5lm, !spend 30dm)."""
        char = await require_character(ctx)
        if not char:
            return
        try:
            amount, pool = parse_mana_token(token)
        except ValueError as exc:
            await ctx.send(str(exc))
            return
        updates, warnings, err = adjust_mana_pool(char, pool, -abs(amount))
        if err:
            await ctx.send(err)
            return
        updated, sync_warn = await update_and_sync(ctx.author.id, **updates)
        msg = _format_mana_delta_msg(updated, pool, -abs(amount))  # type: ignore[arg-type]
        if warnings:
            msg += "\n" + "\n".join(warnings)
        if sync_warn:
            msg += f"\n{sync_warn}"
        await ctx.send(msg)

    @commands.command(name="gain")
    async def gain_cmd(self, ctx: commands.Context, token: str) -> None:
        """Gain mana or mana cap (e.g., !gain 100mc, !gain 50m, !gain 5lm)."""
        char = await require_character(ctx)
        if not char:
            return
        try:
            amount, pool = parse_mana_token(token)
        except ValueError as exc:
            await ctx.send(str(exc))
            return
        updates, warnings, err = adjust_mana_pool(char, pool, abs(amount))
        if err:
            await ctx.send(err)
            return
        updated, sync_warn = await update_and_sync(ctx.author.id, **updates)
        msg = _format_mana_delta_msg(updated, pool, abs(amount))  # type: ignore[arg-type]
        if warnings:
            msg += "\n" + "\n".join(warnings)
        if sync_warn:
            msg += f"\n{sync_warn}"
        await ctx.send(msg)

    @commands.command(name="shield", aliases=["sh"])
    async def shield_cmd(
        self,
        ctx: commands.Context,
        arg: str = "",
        shield_type: str = "",
        tier: int | None = None,
    ) -> None:
        """Manage shields: !shield 170m | !shield 7lm | !shield 60m mental | !shield damage 40 | !shield clear."""
        char = await require_character(ctx)
        if not char:
            return

        if not arg:
            await ctx.send(
                f"**{char['name']}'s Shields**: "
                f"Shield `{char['shield']}` (T{char['shield_tier']}) | "
                f"Light `{char['light_shield']}` | "
                f"Mental `{char['mental_shield']}` (T{char['mental_shield_tier']}) | "
                f"Ethereal `{char['ethereal_shield']}` (T{char['ethereal_shield_tier']})"
            )
            return

        cmd = arg.strip().lower()
        if cmd == "clear":
            updates = {"shield": 0, "light_shield": 0, "mental_shield": 0, "ethereal_shield": 0}
            _, sync_warn = await update_and_sync(ctx.author.id, **updates)
            warn_suffix = f"\n{sync_warn}" if sync_warn else ""
            await ctx.send(f"Cleared all shields on **{char['name']}**.{warn_suffix}")
            return

        if cmd in {"damage", "dmg", "hit"}:
            try:
                dmg = int(shield_type)
            except ValueError:
                await ctx.send("Usage: `!shield damage <amount>`")
                return
            if dmg <= 0:
                await ctx.send("Damage must be positive.")
                return
            rem = dmg
            s_norm = int(char["shield"])
            s_light = int(char["light_shield"])
            s_eth = int(char["ethereal_shield"])
            hp = int(char["hp"])

            used_norm = min(s_norm, rem)
            s_norm -= used_norm
            rem -= used_norm

            # Light shield absorbs 10x per point of light shield
            if rem > 0 and s_light > 0:
                light_pts_needed = (rem + 9) // 10
                used_light = min(s_light, light_pts_needed)
                s_light -= used_light
                rem = max(0, rem - used_light * 10)

            used_eth = min(s_eth, rem)
            s_eth -= used_eth
            rem -= used_eth

            hp -= rem
            _, sync_warn = await update_and_sync(
                ctx.author.id,
                shield=s_norm,
                light_shield=s_light,
                ethereal_shield=s_eth,
                hp=hp,
            )
            warn_suffix = f"\n{sync_warn}" if sync_warn else ""
            await ctx.send(
                f"**{char['name']}** took `{dmg}` damage -> "
                f"Shield `{s_norm}` | Light `{s_light}` | Ethereal `{s_eth}` | "
                f"HP `{hp}/{char['hp_max']}`{warn_suffix}"
            )
            return

        try:
            amount, pool = parse_mana_token(arg)
        except ValueError as exc:
            await ctx.send(str(exc))
            return
        if amount <= 0 or pool == "cap":
            await ctx.send("Provide a positive mana amount like `60m` or `7lm`.")
            return

        if not shield_type:
            target_key = "light" if pool == "light" else "normal"
        else:
            target_key = shield_type.strip().lower()
        if target_key not in SHIELD_FIELDS:
            await ctx.send("Valid shield types: `normal`, `light`, `mental`, `ethereal`.")
            return

        updates, warnings, err = adjust_mana_pool(char, pool, -amount)
        if err:
            await ctx.send(err)
            return

        col, tier_col = SHIELD_FIELDS[target_key]
        new_shield = int(char[col]) + amount
        updates[col] = new_shield
        if tier is not None and tier_col:
            updates[tier_col] = tier

        updated, sync_warn = await update_and_sync(ctx.author.id, **updates)
        equiv_note = f" (~{amount * 10} physical dmg capacity)" if target_key == "light" else ""
        msg = f"**{updated['name']}** cast **{amount}{pool[0]}m {target_key} shield** -> `{col}` is now **{new_shield}**{equiv_note}."  # type: ignore[index]
        if warnings:
            msg += "\n" + "\n".join(warnings)
        if sync_warn:
            msg += f"\n{sync_warn}"
        await ctx.send(msg)

    @commands.command(name="cast")
    async def cast_cmd(
        self, ctx: commands.Context, spell_name: str, mana_token: str, *flags: str
    ) -> None:
        """Cast a spell, spend mana, and calculate effective power & control rules.

        Examples: !cast firebolt 8m | !cast scry 4m v&s | !cast fireball 60m kigamic
        """
        char = await require_character(ctx)
        if not char:
            return
        try:
            amount, pool = parse_mana_token(mana_token)
        except ValueError as exc:
            await ctx.send(str(exc))
            return
        if amount <= 0 or pool == "cap":
            await ctx.send("Provide a positive mana amount to cast with (e.g., `8m`, `30dm`, `5lm`).")
            return

        lower_flags = {f.lower() for f in flags}
        kigamic = any(f in lower_flags for f in ("kigamic", "kig", "k"))
        power_flag = any(f in lower_flags for f in ("power", "pwr"))
        comp_parts = []
        for f in lower_flags:
            if f in {"v", "s", "v&s", "vs", "v+s"}:
                comp_parts.append(f)
        components = "".join(comp_parts)

        exempt = any(
            kw in spell_name.lower()
            for kw in ("scry", "shield", "deception", "antimagic")
        )
        calc = calculate_cast_effect(
            amount,
            pool=pool,
            components=components,
            kigamic=kigamic,
            power=power_flag,
            exempt_turbulence=exempt,
        )

        updates, warnings, err = adjust_mana_pool(char, pool, -amount)
        if err:
            await ctx.send(err)
            return

        if power_flag and int(char["power"]) > 0:
            updates["power"] = int(char["power"]) - 1

        updated, sync_warn = await update_and_sync(ctx.author.id, **updates)

        mult_parts = []
        if calc.pool_multiplier > 1:
            mult_parts.append(f"{calc.pool_label} x{calc.pool_multiplier}")
        if calc.component_multiplier > 1:
            mult_parts.append(f"Components x{calc.component_multiplier}")
        if calc.kigamic_multiplier > 1:
            mult_parts.append("Kigamic x10")
        if calc.power_multiplier > 1:
            mult_parts.append("POWER x10")
        mult_str = f" ({', '.join(mult_parts)})" if mult_parts else ""

        notes = list(warnings)
        if calc.needs_spell_control:
            notes.append(
                f"**Spell Control Needed**: `{calc.total_effect}` effect (>= 100) requires mana brakes / NLP / business."
            )
        if calc.elcsum_required > int(updated["elcsum"]):  # type: ignore[index]
            notes.append(
                f"**Heavy Spell Warning**: `{calc.total_effect}` effect needs `{calc.elcsum_required}` Elcsum "
                f"(you have `{updated['elcsum']}` — risk of passing out magically)."  # type: ignore[index]
            )
        if sync_warn:
            notes.append(sync_warn)

        mana_col = str(MANA_POOLS[pool]["unrefined_col"])
        cap_col = str(MANA_POOLS[pool]["cap_col"])
        reply = (
            f"**{updated['name']}** casts **{spell_name}** with `{amount}` {calc.pool_label}{mult_str}\n"  # type: ignore[index]
            f"• Total Effect: **{calc.total_effect}** | Remaining {calc.pool_label}: `{updated[mana_col]}/{updated[cap_col]}`"  # type: ignore[index]
        )
        if notes:
            reply += "\n" + "\n".join(notes)
        await ctx.send(reply)

    @commands.command(name="speed", aliases=["spd"])
    async def speed_cmd(self, ctx: commands.Context, amount: int) -> None:
        """Cast Speed magic: costs 1 mana/speed + 1 endurance per 10 speed."""
        char = await require_character(ctx)
        if not char:
            return
        if amount <= 0:
            await ctx.send("Speed amount must be positive.")
            return
        end_cost = amount // 10
        updates, warnings, err = adjust_mana_pool(char, "blue", -amount)
        if err:
            await ctx.send(err)
            return
        new_end = max(0, int(char["endurance"]) - end_cost)
        updates["endurance"] = new_end
        updated, sync_warn = await update_and_sync(ctx.author.id, **updates)

        extra = []
        if amount > 9:
            extra.append(
                f"**Safety Tip**: Going faster than 9-10 speed without spending `{amount}` mental mana to react risks going brain-dead!"
            )
        extra.extend(warnings)
        if sync_warn:
            extra.append(sync_warn)
        msg = (
            f"**{updated['name']}** casts **Speed {amount}** "  # type: ignore[index]
            f"(`-{amount}` Blue Mana -> `{updated['blue_mana']}/{updated['blue_cap']}`, "  # type: ignore[index]
            f"`-{end_cost}` Endurance -> `{new_end}/{updated['endurance_max']}`)."  # type: ignore[index]
        )
        if extra:
            msg += "\n" + "\n".join(extra)
        await ctx.send(msg)

    @commands.command(name="drain")
    async def drain_cmd(self, ctx: commands.Context, token: str, target_cap: int | None = None) -> None:
        """Absorb drained mana (e.g., !drain 50m) or full-drain cap gain (!drain full 100)."""
        char = await require_character(ctx)
        if not char:
            return
        if token.lower() == "full":
            if target_cap is None or target_cap <= 0:
                await ctx.send("Usage: `!drain full <target_mana_cap>`")
                return
            updates, warnings, _ = adjust_mana_pool(char, "cap", target_cap)
            updated, sync_warn = await update_and_sync(ctx.author.id, **updates)
            warn_suffix = f"\n{sync_warn}" if sync_warn else ""
            await ctx.send(
                f"**{updated['name']}** gained `+{target_cap}` Blue Mana Cap from full drain -> `{updated['blue_cap']}`.{warn_suffix}"  # type: ignore[index]
            )
            return

        try:
            amount, pool = parse_mana_token(token)
        except ValueError as exc:
            await ctx.send(str(exc))
            return
        updates, warnings, err = adjust_mana_pool(char, pool, abs(amount))
        if err:
            await ctx.send(err)
            return
        updated, sync_warn = await update_and_sync(ctx.author.id, **updates)
        msg = _format_mana_delta_msg(updated, pool, abs(amount))  # type: ignore[arg-type]
        if warnings:
            msg += "\n" + "\n".join(warnings)
        if sync_warn:
            msg += f"\n{sync_warn}"
        await ctx.send(msg)

    @commands.command(name="heal")
    async def heal_cmd(self, ctx: commands.Context, hp_amount: int) -> None:
        """Heal HP at 1 blue mana per 1 HP."""
        char = await require_character(ctx)
        if not char:
            return
        if hp_amount <= 0:
            await ctx.send("Heal amount must be positive.")
            return
        missing = max(0, int(char["hp_max"]) - int(char["hp"]))
        actual_heal = min(hp_amount, missing) if missing > 0 else 0
        if actual_heal == 0:
            await ctx.send(f"**{char['name']}** is already at full HP (`{char['hp']}/{char['hp_max']}`).")
            return
        updates, warnings, err = adjust_mana_pool(char, "blue", -actual_heal)
        if err:
            await ctx.send(err)
            return
        updates["hp"] = int(char["hp"]) + actual_heal
        updated, sync_warn = await update_and_sync(ctx.author.id, **updates)
        msg = (
            f"**{updated['name']}** healed `+{actual_heal}` HP -> `{updated['hp']}/{updated['hp_max']}` "  # type: ignore[index]
            f"(spent `{actual_heal}` Blue Mana -> `{updated['blue_mana']}/{updated['blue_cap']}`)."  # type: ignore[index]
        )
        if warnings:
            msg += "\n" + "\n".join(warnings)
        if sync_warn:
            msg += f"\n{sync_warn}"
        await ctx.send(msg)

    @commands.command(name="rest", aliases=["sleep"])
    async def rest_cmd(self, ctx: commands.Context, hours: int) -> None:
        """Mundane sleep: restores 1 HP and 1 Endurance per hour."""
        char = await require_character(ctx)
        if not char:
            return
        if hours <= 0:
            await ctx.send("Hours must be positive.")
            return
        new_hp = min(int(char["hp_max"]), int(char["hp"]) + hours)
        new_end = min(int(char["endurance_max"]), int(char["endurance"]) + hours)
        updated, sync_warn = await update_and_sync(ctx.author.id, hp=new_hp, endurance=new_end)
        warn_suffix = f"\n{sync_warn}" if sync_warn else ""
        await ctx.send(
            f"**{updated['name']}** slept for `{hours}h` -> "  # type: ignore[index]
            f"HP `{updated['hp']}/{updated['hp_max']}` | Endurance `{updated['endurance']}/{updated['endurance_max']}`.{warn_suffix}"  # type: ignore[index]
        )

    @commands.command(name="adorn")
    async def adorn_cmd(self, ctx: commands.Context, arg1: str = "8", arg2: str = "") -> None:
        """Adorning calculator & mana recovery: !adorn <hours> | !adorn apply <hours> | !adorn target <mana>."""
        sub = arg1.strip().lower()
        if sub == "target":
            try:
                desired = int(arg2)
            except ValueError:
                await ctx.send("Usage: `!adorn target <desired_mana>`")
                return
            res = adorn_from_mana(desired)
            await ctx.send(
                f"To gain at least `{desired}` mana:\n"
                f"• Adorn **{res['hours']} hour(s)** -> gains **{res['mana']} mana**\n"
                f"• Wake-up cost (10x spell cost): **{res['wakeup_minutes']:g} min** (`{res['wakeup_hours']}h`)"
            )
            return

        apply_mode = sub == "apply" or arg2.strip().lower() == "apply"
        hours_str = arg2 if sub == "apply" else arg1
        try:
            hours = int(hours_str)
        except ValueError:
            await ctx.send("Usage: `!adorn <hours>`, `!adorn apply <hours>`, or `!adorn target <mana>`")
            return
        if hours <= 0:
            await ctx.send("Adorning hours must be positive.")
            return

        res = adorn_from_hours(hours)
        mana_gained = int(res["mana"])
        if not apply_mode:
            await ctx.send(
                f"**Adorning ({hours}h)**: Gains **{mana_gained} mana** | "
                f"Wake-up penalty (10x spell cost): **{res['wakeup_minutes']:g} min**.\n"
                f"Run `!adorn apply {hours}` to add this to your sheet."
            )
            return

        char = await require_character(ctx)
        if not char:
            return
        updates, warnings, _ = adjust_mana_pool(char, "blue", mana_gained)
        # Personal shields expire on adorning
        updates["shield"] = 0
        updated, sync_warn = await update_and_sync(ctx.author.id, **updates)
        msg = (
            f"**{updated['name']}** adorned for `{hours}h` (+`{mana_gained}` Blue Mana -> "  # type: ignore[index]
            f"`{updated['blue_mana']}/{updated['blue_cap']}`). Personal shield expired.\n"  # type: ignore[index]
            f"Wake-up penalty (10x cost): **{res['wakeup_minutes']:g} min**."
        )
        if warnings:
            msg += "\n" + "\n".join(warnings)
        if sync_warn:
            msg += f"\n{sync_warn}"
        await ctx.send(msg)

    @commands.command(name="boam")
    async def boam_cmd(self, ctx: commands.Context, action: str = "", target: str = "") -> None:
        """Read BOAM for Intellect or upgrade magic schools: !boam read <min> | !boam upgrade <school> | !boam cost <school>."""
        char = await require_character(ctx)
        if not char:
            return
        act = action.strip().lower()
        caps = compute_capacities(char)

        if act == "read":
            try:
                minutes = int(target)
            except ValueError:
                await ctx.send("Usage: `!boam read <minutes>`")
                return
            if minutes <= 0:
                await ctx.send("Minutes must be positive.")
                return
            if int(char["hp"]) < int(char["hp_max"]) or int(char["endurance"]) < int(char["endurance_max"]):
                await ctx.send(
                    f"Cannot gain Intellect from BOAM unless at **full HP** (`{char['hp']}/{char['hp_max']}`) "
                    f"and **full Endurance** (`{char['endurance']}/{char['endurance_max']}`)."
                )
                return
            current_int = int(char["intellect"])
            cap = caps["intellect_max"]
            if current_int >= cap:
                await ctx.send(f"Intellect is already at capacity (`{current_int}/{cap}` matching Intelligence).")
                return
            new_int = min(cap, current_int + minutes)
            gained = new_int - current_int
            _, sync_warn = await update_and_sync(ctx.author.id, intellect=new_int)
            warn_suffix = f"\n{sync_warn}" if sync_warn else ""
            await ctx.send(
                f"**{char['name']}** read the BOAM for `{gained} min` -> Intellect is now **{new_int}/{cap}**.{warn_suffix}"
            )
            return

        if act in {"upgrade", "up", "train", "cost"}:
            if not target:
                await ctx.send("Specify a magic school (e.g., `!boam upgrade evokation`).")
                return
            school = normalize_school(target)
            if not school:
                await ctx.send(f"Unknown magic school `{target}`.")
                return
            current_mag = char[school]
            cost = school_upgrade_cost(school, current_mag)
            next_mag = 0 if current_mag is None else int(current_mag) + 1
            if act == "cost":
                curr_str = "N/A" if current_mag is None else str(current_mag)
                await ctx.send(
                    f"**{school.title()}** (`{curr_str}` -> `{next_mag}`) costs **{cost} Intellect**."
                )
                return
            if int(char["intellect"]) < cost:
                await ctx.send(
                    f"Not enough Intellect to upgrade **{school.title()}**: "
                    f"need `{cost}`, you have `{char['intellect']}/{caps['intellect_max']}`."
                )
                return
            new_intellect = int(char["intellect"]) - cost
            _, sync_warn = await update_and_sync(ctx.author.id, **{school: next_mag, "intellect": new_intellect})
            warn_suffix = f"\n{sync_warn}" if sync_warn else ""
            await ctx.send(
                f"**{char['name']}** upgraded **{school.title()}** to Magnitude **{next_mag}** "
                f"(spent `{cost}` Intellect -> `{new_intellect}/{caps['intellect_max']}` left).{warn_suffix}"
            )
            return

        await ctx.send(
            "Usage: `!boam read <minutes>`, `!boam cost <school>`, or `!boam upgrade <school>`."
        )

    @commands.command(name="train")
    async def train_cmd(self, ctx: commands.Context, skill: str, apply: str = "") -> None:
        """Check mundane skill training hours or apply +1 training (!train strength [apply])."""
        char = await require_character(ctx)
        if not char:
            return
        alias_map = {"str": "strength", "dex": "dexterity", "cha": "charisma", "wis": "wisdom", "int": "intelligence"}
        norm = alias_map.get(skill.strip().lower(), skill.strip().lower())
        if norm not in MUNDANE_SKILLS:
            await ctx.send(f"Valid mundane skills: {', '.join(MUNDANE_SKILLS)}.")
            return
        current = int(char[norm])
        target_level = current + 1
        hours_needed = target_level
        has_trait = norm in (char.get("traits") or "").lower()
        trait_warn = (
            f"\nWarning: You have a **{norm.title()}** trait recorded — you cannot effectively train a skill you hold a trait for!"
            if has_trait
            else ""
        )
        if apply.strip().lower() != "apply":
            await ctx.send(
                f"Training **{norm.title()}** `{current} -> {target_level}` takes **{hours_needed} hour(s)** (once per day).{trait_warn}\n"
                f"Run `!train {norm} apply` once training completes."
            )
            return
        updated, sync_warn = await update_and_sync(ctx.author.id, **{norm: target_level})
        warn_suffix = f"\n{sync_warn}" if sync_warn else ""
        await ctx.send(
            f"**{updated['name']}** trained **{norm.title()}** (`{hours_needed}h`) -> **{target_level}**!{trait_warn}{warn_suffix}"  # type: ignore[index]
        )

    @commands.command(name="fmb")
    async def fmb_cmd(self, ctx: commands.Context, arg: str = "", pay: str = "") -> None:
        """First Move Bidding: !fmb <bid> | !fmb (view) | !fmb resolve [pay] | !fmb clear."""
        cmd = arg.strip().lower()
        if not cmd:
            bids = db.get_fmb_bids(ctx.channel.id)
            if not bids:
                await ctx.send("No FMB bids in this channel yet. Players can bid with `!fmb <mana>`.")
                return
            lines = [f"{i}. **{b['display_name']}** — `{b['bid']}m`" for i, b in enumerate(bids, start=1)]
            await ctx.send("**Current FMB Bids (Turn Order)**:\n" + "\n".join(lines))
            return

        if cmd == "clear":
            count = db.clear_fmb_bids(ctx.channel.id)
            await ctx.send(f"Cleared `{count}` FMB bid(s) in this channel.")
            return

        if cmd == "resolve":
            bids = db.get_fmb_bids(ctx.channel.id)
            if not bids:
                await ctx.send("No FMB bids to resolve.")
                return
            pay_mode = pay.strip().lower() == "pay"
            lines = []
            for i, b in enumerate(bids, start=1):
                note = ""
                if pay_mode and int(b["bid"]) > 0:
                    c = db.get_character(b["discord_user_id"])
                    if c:
                        updates, _, err = adjust_mana_pool(c, "blue", -int(b["bid"]), allow_overcast=False)
                        if err:
                            note = f" ({err})"
                        else:
                            _, sync_warn = await update_and_sync(b["discord_user_id"], **updates)
                            note = f" (paid {b['bid']}m)" + (f" [{sync_warn}]" if sync_warn else "")
                lines.append(f"{i}. **{b['display_name']}** — `{b['bid']}m`{note}")
            db.clear_fmb_bids(ctx.channel.id)
            await ctx.send("**FMB Resolved — Turn Order**:\n" + "\n".join(lines))
            return

        try:
            bid_val = int(cmd.rstrip("m"))
        except ValueError:
            await ctx.send("Usage: `!fmb <mana_bid>`, `!fmb`, `!fmb resolve [pay]`, or `!fmb clear`.")
            return
        if bid_val < 0:
            await ctx.send("FMB bid cannot be negative.")
            return
        char = db.get_character(ctx.author.id)
        display = char["name"] if char else ctx.author.display_name
        db.upsert_fmb_bid(ctx.channel.id, ctx.author.id, display, bid_val)
        await ctx.send(f"**{display}** bid `{bid_val}m` for FMB! Run `!fmb` to view order or `!fmb resolve [pay]`.")


def _format_mana_delta_msg(char: dict[str, object], pool: str, delta: int) -> str:
    sign = f"+{delta}" if delta >= 0 else str(delta)
    if pool == "cap":
        return f"**{char['name']}** Blue Mana Cap `{sign}` -> **{char['blue_cap']}**"
    info = MANA_POOLS[pool]
    mana_col = str(info["unrefined_col"])
    cap_col = str(info["cap_col"])
    return (
        f"**{char['name']}** {info['label']} `{sign}` -> "
        f"**{char[mana_col]}/{char[cap_col]}**"
    )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(GameplayCog(bot))

"""Comprehensive automated tests for Aelaria rules, database, cogs, Google Sheets, and bot startup."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import database as db
from aelaria_rules import (
    RUNES,
    adorn_from_hours,
    adorn_from_mana,
    calculate_cast_effect,
    momentum_calc,
    normalize_rune,
    parse_mana_token,
    school_upgrade_cost,
)
from bot import AelariaBot, intents
from cogs.helpers import adjust_mana_pool, build_sheet_embed, update_and_sync
from google_sheets import (
    SheetError,
    build_batch_cell_updates,
    build_template_rows,
    detect_cell_map,
    extract_character_updates,
    merge_cell_maps,
    parse_sheet_url,
    split_cell_spec,
)


class AelariaRulesTests(unittest.TestCase):
    def test_school_upgrade_costs(self) -> None:
        self.assertEqual(school_upgrade_cost("evokation", None), 6)
        self.assertEqual(school_upgrade_cost("evokation", 0), 12)
        self.assertEqual(school_upgrade_cost("evokation", 1), 18)
        self.assertEqual(school_upgrade_cost("evokation", 2), 24)
        self.assertEqual(school_upgrade_cost("body", 1), 15)
        self.assertEqual(school_upgrade_cost("scrying*", 1), 33)
        self.assertEqual(school_upgrade_cost("enchantment", 1), 84)

    def test_adorn_and_momentum(self) -> None:
        self.assertEqual(adorn_from_hours(1)["mana"], 1)
        self.assertEqual(adorn_from_hours(8)["mana"], 128)
        self.assertEqual(adorn_from_mana(100)["hours"], 8)
        self.assertEqual(adorn_from_hours(5)["wakeup_minutes"], 1.6)
        m = momentum_calc(100)
        self.assertEqual(m["mana_gained"], 108)
        self.assertEqual(m["steps"], 11)

    def test_rune_and_cast_math(self) -> None:
        lightning = sum(RUNES[normalize_rune(r)] for r in ("fire", "magic", "motion", "air"))  # type: ignore[index]
        self.assertEqual(lightning, 17)
        self.assertEqual(parse_mana_token("60m"), (60, "blue"))
        self.assertEqual(parse_mana_token("5lm"), (5, "light"))
        self.assertEqual(parse_mana_token("30dm"), (30, "black"))
        self.assertEqual(parse_mana_token("100mc"), (100, "cap"))

        scry = calculate_cast_effect(4, "blue", components="v&s", exempt_turbulence=True)
        self.assertEqual(scry.total_effect, 16)
        self.assertFalse(scry.needs_spell_control)

        pwr_card = calculate_cast_effect(1000, "blue", kigamic=True)
        self.assertEqual(pwr_card.total_effect, 10000)
        self.assertTrue(pwr_card.needs_spell_control)
        self.assertEqual(pwr_card.elcsum_required, 10)

        light_cast = calculate_cast_effect(5, "light")
        self.assertEqual(light_cast.total_effect, 50)


class GoogleSheetsTests(unittest.TestCase):
    def test_url_parsing_and_a1_specs(self) -> None:
        ref1 = parse_sheet_url("https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz123456/edit#gid=9876")
        self.assertEqual(ref1.spreadsheet_id, "1AbCdEfGhIjKlMnOpQrStUvWxYz123456")
        self.assertEqual(ref1.gid, 9876)

        ref2 = parse_sheet_url("<https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz123456/view?usp=sharing>")
        self.assertEqual(ref2.spreadsheet_id, "1AbCdEfGhIjKlMnOpQrStUvWxYz123456")
        self.assertIsNone(ref2.gid)

        with self.assertRaises(SheetError):
            parse_sheet_url("https://example.com/not-a-sheet")

        self.assertEqual(split_cell_spec("b12"), ("B12", None))
        self.assertEqual(split_cell_spec("AA5:cur"), ("AA5", "cur"))

    def test_template_roundtrip_and_formula_preservation(self) -> None:
        sample_char = {
            "name": "Parsival",
            "magnitude": 2.0,
            "network": "Manarians",
            "specialized_school": "scrying",
            "hp": 12,
            "hp_max": 14,
            "endurance": 10,
            "endurance_max": 12,
            "shield": 50,
            "shield_tier": 1,
            "light_shield": 2,
            "mental_shield": 15,
            "mental_shield_tier": 1,
            "ethereal_shield": 0,
            "ethereal_shield_tier": 0,
            "blue_mana": 180,
            "blue_refined": 10,
            "blue_cap": 300,
            "light_mana": 5,
            "light_refined": 0,
            "light_cap": 10,
            "black_mana": 0,
            "black_refined": 0,
            "black_cap": 0,
            "red_mana": 0,
            "red_refined": 0,
            "red_cap": 0,
            "green_mana": 0,
            "green_refined": 0,
            "green_cap": 0,
            "will": 2,
            "will_max": 2,
            "presence": 25,
            "intellect": 4,
            "focus": 20,
            "focus_max": 25,
            "power": 1,
            "power_max": 2,
            "mental_points": 4,
            "scry_orbs": 3,
            "strength": 1,
            "dexterity": 2,
            "charisma": 1,
            "wisdom": 3,
            "intelligence": 5,
            "elcsum": 2,
            "yetirex": 1,
            "amsirahc": 0,
            "modsy": 1,
            "ecnegiletni": 0,
            "body": 0,
            "evokation": 1,
            "transmutation": None,
            "scrying": 2,
            "utility": 1,
            "mind": None,
            "conjuration": None,
            "enchantment": 0,
            "traits": "Wisdom +1",
            "items": "BOAM; Jade Ring",
            "spells": "Firebolt; Scry",
            "notes": "Test note",
        }
        rows = build_template_rows(sample_char)
        formulas_grid = [[str(c) for c in row] for row in rows]
        values_grid = [
            ["25" if str(c) == "=D1*5+15" else str(c) for c in row]
            for row in rows
        ]

        cell_map, _ = detect_cell_map(values_grid)
        extracted, warnings = extract_character_updates(values_grid, cell_map)
        self.assertEqual(warnings, [])
        self.assertEqual(extracted["name"], "Parsival")
        self.assertEqual(extracted["blue_mana"], 180)
        self.assertEqual(extracted["blue_cap"], 300)
        self.assertEqual(extracted["focus_max"], 25)
        self.assertEqual(extracted["scrying"], 2)
        self.assertIsNone(extracted["transmutation"])
        self.assertEqual(extracted["items"], "BOAM; Jade Ring")

        # Push should skip C8 because it contains a formula
        batch, skipped = build_batch_cell_updates(
            sample_char,
            cell_map,
            values_grid=values_grid,
            formulas_grid=formulas_grid,
        )
        self.assertTrue(any("focus_max" in s for s in skipped))
        self.assertFalse(any(item["range"] == "C8" for item in batch))

    def test_custom_sheet_formats_slash_cells_and_overrides(self) -> None:
        custom_grid = [
            ["Name", "Kael", "", "Magnitude", "1.5"],
            ["HP", "8/10", "", "Endurance", "7", "/", "10"],
            ["Evokation*", "1", "", "Body", "N/A"],
            ["Mana Pool", "Current", "Refined", "Cap"],
            ["Blue", "1,250", "5", "1,500"],
        ]
        auto_map, detected_spec = detect_cell_map(custom_grid)
        self.assertEqual(detected_spec, "evokation")
        self.assertEqual(auto_map["hp"], "B2:cur")
        self.assertEqual(auto_map["hp_max"], "B2:max")
        self.assertEqual(auto_map["endurance"], "E2")
        self.assertEqual(auto_map["endurance_max"], "G2")
        self.assertEqual(auto_map["blue_mana"], "B5")
        self.assertEqual(auto_map["blue_cap"], "D5")

        merged = merge_cell_maps(auto_map, {"notes": "A10"})
        self.assertEqual(merged["notes"], "A10")

        extracted, warnings = extract_character_updates(custom_grid, auto_map, detected_spec)
        self.assertEqual(warnings, [])
        self.assertEqual(extracted["hp"], 8)
        self.assertEqual(extracted["hp_max"], 10)
        self.assertEqual(extracted["endurance"], 7)
        self.assertEqual(extracted["endurance_max"], 10)
        self.assertEqual(extracted["blue_mana"], 1250)
        self.assertEqual(extracted["blue_cap"], 1500)
        self.assertEqual(extracted["specialized_school"], "evokation")
        self.assertIsNone(extracted["body"])

        # Filtered auto-sync on hp updates combined B2 slash cell cleanly
        batch, _ = build_batch_cell_updates(
            {"hp": 5, "hp_max": 10, "blue_mana": 100},
            auto_map,
            values_grid=custom_grid,
            fields_filter={"hp"},
        )
        self.assertEqual(batch, [{"range": "B2", "values": [["5/10"]]}])

    def test_horizontal_header_table_detection(self) -> None:
        table_grid = [
            ["Name", "Magnitude", "HP", "HP Max", "Blue Mana", "Blue Cap"],
            ["Aria", "2", "14", "14", "250", "300"],
        ]
        cell_map, _ = detect_cell_map(table_grid)
        extracted, warnings = extract_character_updates(table_grid, cell_map)
        self.assertEqual(warnings, [])
        self.assertEqual(extracted["name"], "Aria")
        self.assertEqual(extracted["magnitude"], 2.0)
        self.assertEqual(extracted["hp"], 14)
        self.assertEqual(extracted["blue_cap"], 300)


class DatabaseAndBotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.orig_db = db.DB_PATH
        db.DB_PATH = Path(self.tmp_dir.name) / "test_aelaria.db"
        db.init_db()

    def tearDown(self) -> None:
        db.DB_PATH = self.orig_db
        self.tmp_dir.cleanup()

    def test_character_lifecycle_and_mana_rules(self) -> None:
        char = db.create_default_character("999", "Parsival")
        self.assertEqual(char["name"], "Parsival")
        self.assertEqual(char["blue_mana"], 100)
        self.assertEqual(char["sheet_auto_sync"], 0)

        # Save Google Sheet metadata
        updated_sheet = db.update_character(
            "999",
            sheet_url="https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz123456/edit",
            sheet_auto_sync=1,
            sheet_cell_map=json.dumps({"blue_mana": "B20"}),
        )
        self.assertEqual(updated_sheet["sheet_auto_sync"], 1)  # type: ignore[index]

        # Auto-sync helper calls push_character_to_sheet and preserves SQLite on error
        with patch("cogs.helpers.push_character_to_sheet", new_callable=AsyncMock) as mock_push:
            mock_push.return_value = {"updated_count": 1, "tab_title": "Sheet1", "skipped_formulas": []}
            synced, warn = asyncio.run(update_and_sync("999", blue_mana=75))
            self.assertIsNone(warn)
            self.assertEqual(synced["blue_mana"], 75)  # type: ignore[index]
            mock_push.assert_awaited_once()
            self.assertEqual(mock_push.call_args.kwargs["fields_filter"], {"blue_mana"})

        with patch(
            "cogs.helpers.push_character_to_sheet",
            new_callable=AsyncMock,
            side_effect=SheetError("Permission denied"),
        ):
            synced, warn = asyncio.run(update_and_sync("999", blue_mana=60))
            self.assertEqual(synced["blue_mana"], 60)  # type: ignore[index]
            self.assertIn("Permission denied", warn or "")

        # Spend 60m
        updates, warns, err = adjust_mana_pool(synced, "blue", -60)  # type: ignore[arg-type]
        self.assertIsNone(err)
        self.assertEqual(warns, [])
        char = db.update_character("999", **updates)  # type: ignore[assignment]
        self.assertEqual(char["blue_mana"], 0)
        char = db.update_character("999", blue_mana=40)  # type: ignore[assignment]

        # Overcast 50m (uses 10 HP)
        updates, warns, err = adjust_mana_pool(char, "blue", -50, allow_overcast=True)
        self.assertIsNone(err)
        self.assertTrue(any("OVERCASTING" in w for w in warns))
        char = db.update_character("999", **updates)  # type: ignore[assignment]
        self.assertEqual(char["blue_mana"], 0)
        self.assertEqual(char["hp"], 0)

        # 0 mana rule blocks next cast
        _, _, err = adjust_mana_pool(char, "blue", -5)
        self.assertIsNotNone(err)
        self.assertIn("0 Mana Rule", err)

        # Overcap warning
        updates, warns, err = adjust_mana_pool(char, "blue", 170)
        self.assertTrue(any("Throwing up mana" in w for w in warns))
        char = db.update_character("999", **updates)  # type: ignore[assignment]

        # Embed renders cleanly including Google Sheet footer
        embed = build_sheet_embed(char)
        self.assertIn("Parsival", embed.title)
        self.assertIn("Auto-Sync ON", embed.footer.text or "")

        # Multi-character roster on same Discord User ID
        char2 = db.create_default_character("999", "Kael")
        self.assertEqual(char2["name"], "Kael")
        self.assertEqual(char2["is_active"], 1)
        roster = db.list_characters("999")
        self.assertEqual(len(roster), 2)
        self.assertEqual((db.get_character("999") or {})["name"], "Kael")

        # Updating active character only affects Kael, not Parsival
        db.update_character("999", blue_cap=500)
        self.assertEqual((db.get_character("999", name="Kael") or {})["blue_cap"], 500)
        self.assertEqual((db.get_character("999", name="Parsival") or {})["blue_cap"], 100)

        # Switch back to Parsival
        switched = db.switch_character("999", "Par")
        self.assertIsNotNone(switched)
        self.assertEqual(switched["name"], "Parsival")  # type: ignore[index]
        self.assertEqual((db.get_character("999") or {})["name"], "Parsival")

        # Delete Kael, then Parsival
        self.assertEqual(db.delete_character("999", name="Kael"), "Kael")
        self.assertEqual(db.delete_character("999"), "Parsival")
        self.assertIsNone(db.get_character("999"))

    def test_macros_fmb_and_quest(self) -> None:
        db.set_macro("1", "powercard", "I make a POWER card 1000mana kigamic 10,000 mana brakes")
        self.assertIn("POWER card", db.get_macro("1", "powercard") or "")
        self.assertEqual(len(db.list_macros("1")), 1)
        self.assertTrue(db.delete_macro("1", "powercard"))

        db.upsert_fmb_bid("chan1", "u1", "kidfury2007", 8)
        db.upsert_fmb_bid("chan1", "u2", "NOIZE", 2)
        bids = db.get_fmb_bids("chan1")
        self.assertEqual([b["display_name"] for b in bids], ["kidfury2007", "NOIZE"])
        self.assertEqual(db.clear_fmb_bids("chan1"), 2)

        state = db.update_channel_state("chan1", main_quest="Help Demetri", day_count=3)
        self.assertEqual(state["main_quest"], "Help Demetri")
        self.assertEqual(state["day_count"], 3)

    def test_bot_loads_all_extensions(self) -> None:
        async def check_load() -> list[str]:
            b = AelariaBot(command_prefix="!", intents=intents)
            await b.setup_hook()
            names = sorted(b.all_commands.keys())
            await b.close()
            return names

        cmds = asyncio.run(check_load())
        for expected in (
            "initchar",
            "chars",
            "switch",
            "sheet",
            "set",
            "cast",
            "shield",
            "adorn",
            "boam",
            "fmb",
            "rule",
            "rune",
            "setmacro",
            "m",
            "linksheet",
            "unlinksheet",
            "pullsheet",
            "pushsheet",
            "editsheet",
            "autosync",
            "sheetmap",
        ):
            self.assertIn(expected, cmds)


if __name__ == "__main__":
    unittest.main(verbosity=2)

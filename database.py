"""SQLite persistence layer for Aelaria characters, macros, FMB bids, and quest state."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from aelaria_rules import SCHOOLS


def get_db_path() -> Path:
    """Resolve DB path from env (preferred on servers) or local default.

    Evaluated at call time so AELARIA_DB_PATH from .env / platform env is respected
    even when this module is imported before load_env() runs.
    """
    return Path(os.getenv("AELARIA_DB_PATH") or (Path(__file__).parent / "aelaria.db"))


# Kept for tests and external references; prefer get_db_path() at runtime.
DB_PATH = get_db_path()

CHARACTER_FIELDS: list[tuple[str, str]] = [
    ("id", "INTEGER PRIMARY KEY AUTOINCREMENT"),
    ("discord_user_id", "TEXT NOT NULL"),
    ("name", "TEXT NOT NULL"),
    ("magnitude", "REAL NOT NULL DEFAULT 1.0"),
    ("is_active", "INTEGER NOT NULL DEFAULT 1"),
    ("last_active_at", "TEXT DEFAULT ''"),
    ("network", "TEXT DEFAULT ''"),
    ("hp", "INTEGER NOT NULL DEFAULT 10"),
    ("hp_max", "INTEGER NOT NULL DEFAULT 10"),
    ("endurance", "INTEGER NOT NULL DEFAULT 10"),
    ("endurance_max", "INTEGER NOT NULL DEFAULT 10"),
    ("shield", "INTEGER NOT NULL DEFAULT 0"),
    ("shield_tier", "INTEGER NOT NULL DEFAULT 0"),
    ("light_shield", "INTEGER NOT NULL DEFAULT 0"),
    ("mental_shield", "INTEGER NOT NULL DEFAULT 0"),
    ("mental_shield_tier", "INTEGER NOT NULL DEFAULT 0"),
    ("ethereal_shield", "INTEGER NOT NULL DEFAULT 0"),
    ("ethereal_shield_tier", "INTEGER NOT NULL DEFAULT 0"),
    ("blue_mana", "INTEGER NOT NULL DEFAULT 100"),
    ("blue_refined", "INTEGER NOT NULL DEFAULT 0"),
    ("blue_cap", "INTEGER NOT NULL DEFAULT 100"),
    ("light_mana", "INTEGER NOT NULL DEFAULT 0"),
    ("light_refined", "INTEGER NOT NULL DEFAULT 0"),
    ("light_cap", "INTEGER NOT NULL DEFAULT 0"),
    ("black_mana", "INTEGER NOT NULL DEFAULT 0"),
    ("black_refined", "INTEGER NOT NULL DEFAULT 0"),
    ("black_cap", "INTEGER NOT NULL DEFAULT 0"),
    ("red_mana", "INTEGER NOT NULL DEFAULT 0"),
    ("red_refined", "INTEGER NOT NULL DEFAULT 0"),
    ("red_cap", "INTEGER NOT NULL DEFAULT 0"),
    ("green_mana", "INTEGER NOT NULL DEFAULT 0"),
    ("green_refined", "INTEGER NOT NULL DEFAULT 0"),
    ("green_cap", "INTEGER NOT NULL DEFAULT 0"),
    ("will", "INTEGER NOT NULL DEFAULT 1"),
    ("will_max", "INTEGER NOT NULL DEFAULT 1"),
    ("presence", "INTEGER NOT NULL DEFAULT 20"),
    ("intellect", "INTEGER NOT NULL DEFAULT 0"),
    ("focus", "INTEGER NOT NULL DEFAULT 15"),
    ("focus_max", "INTEGER NOT NULL DEFAULT 20"),
    ("power", "INTEGER NOT NULL DEFAULT 0"),
    ("power_max", "INTEGER NOT NULL DEFAULT 2"),
    ("mental_points", "INTEGER NOT NULL DEFAULT 0"),
    ("specialized_school", "TEXT DEFAULT ''"),
    ("evokation", "INTEGER"),
    ("transmutation", "INTEGER"),
    ("body", "INTEGER"),
    ("mind", "INTEGER"),
    ("scrying", "INTEGER"),
    ("conjuration", "INTEGER"),
    ("enchantment", "INTEGER"),
    ("utility", "INTEGER"),
    ("strength", "INTEGER NOT NULL DEFAULT 0"),
    ("dexterity", "INTEGER NOT NULL DEFAULT 0"),
    ("charisma", "INTEGER NOT NULL DEFAULT 0"),
    ("wisdom", "INTEGER NOT NULL DEFAULT 0"),
    ("intelligence", "INTEGER NOT NULL DEFAULT 0"),
    ("elcsum", "INTEGER NOT NULL DEFAULT 0"),
    ("yetirex", "INTEGER NOT NULL DEFAULT 0"),
    ("amsirahc", "INTEGER NOT NULL DEFAULT 0"),
    ("modsy", "INTEGER NOT NULL DEFAULT 0"),
    ("ecnegiletni", "INTEGER NOT NULL DEFAULT 0"),
    ("scry_orbs", "INTEGER NOT NULL DEFAULT 0"),
    ("traits", "TEXT DEFAULT ''"),
    ("items", "TEXT DEFAULT ''"),
    ("spells", "TEXT DEFAULT ''"),
    ("notes", "TEXT DEFAULT ''"),
    ("sheet_url", "TEXT DEFAULT ''"),
    ("sheet_tab", "TEXT DEFAULT ''"),
    ("sheet_auto_sync", "INTEGER NOT NULL DEFAULT 0"),
    ("sheet_cell_map", "TEXT DEFAULT ''"),
    ("sheet_last_synced_at", "TEXT DEFAULT ''"),
]

VALID_CHARACTER_COLUMNS = {name for name, _ in CHARACTER_FIELDS}


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    """Open SQLite connection with dictionary-like row access and auto-close."""
    path = get_db_path()
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _create_characters_table(cursor: sqlite3.Cursor) -> None:
    col_defs = ",\n                ".join(f"{name} {dtype}" for name, dtype in CHARACTER_FIELDS)
    cursor.execute(
        f"""
        CREATE TABLE IF NOT EXISTS characters (
            {col_defs},
            UNIQUE(discord_user_id, name COLLATE NOCASE)
        )
        """
    )


def init_db() -> None:
    """Create tables and migrate older single-character schemas to multi-character.

    Resolves DB path after env vars are available (call load_env before setup_hook).
    """
    global DB_PATH
    DB_PATH = get_db_path()
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='characters'"
        )
        exists = cursor.fetchone() is not None

        if not exists:
            _create_characters_table(cursor)
        else:
            cursor.execute("PRAGMA table_info(characters)")
            existing_cols = {row["name"] for row in cursor.fetchall()}
            if "id" not in existing_cols:
                # Migrate legacy single-character table (discord_user_id PK -> id PK)
                cursor.execute("ALTER TABLE characters RENAME TO characters_legacy")
                _create_characters_table(cursor)
                shared_cols = [
                    name
                    for name, _ in CHARACTER_FIELDS
                    if name != "id" and name in existing_cols
                ]
                col_list = ", ".join(shared_cols)
                cursor.execute(
                    f"INSERT INTO characters ({col_list}) SELECT {col_list} FROM characters_legacy"
                )
                cursor.execute("DROP TABLE characters_legacy")
            else:
                for name, dtype in CHARACTER_FIELDS:
                    if name not in existing_cols and "PRIMARY KEY" not in dtype:
                        clean_type = dtype.replace("NOT NULL", "").strip()
                        cursor.execute(
                            f"ALTER TABLE characters ADD COLUMN {name} {clean_type}"
                        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS macros (
                discord_user_id TEXT NOT NULL,
                macro_name TEXT NOT NULL,
                macro_text TEXT NOT NULL,
                PRIMARY KEY (discord_user_id, macro_name)
            )
            """
        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS fmb_bids (
                channel_id TEXT NOT NULL,
                discord_user_id TEXT NOT NULL,
                display_name TEXT NOT NULL,
                bid INTEGER NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (channel_id, discord_user_id)
            )
            """
        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS channel_state (
                channel_id TEXT PRIMARY KEY,
                main_quest TEXT DEFAULT '',
                day_count INTEGER NOT NULL DEFAULT 1,
                notes TEXT DEFAULT ''
            )
            """
        )


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def create_default_character(
    discord_user_id: int | str,
    name: str,
    mundane_points: tuple[int, int, int, int, int] = (1, 1, 1, 1, 1),
    starting_mana_cap: int = 100,
) -> dict[str, Any]:
    """Create a fresh Aelaria character and set it as the user's active character."""
    if get_character(discord_user_id, name=name) is not None:
        raise ValueError(f"You already have a character named `{name}`.")

    strength, dexterity, charisma, wisdom, intelligence = mundane_points
    data: dict[str, Any] = {
        "discord_user_id": str(discord_user_id),
        "name": name,
        "magnitude": 1.0,
        "is_active": 1,
        "last_active_at": _now_iso(),
        "network": "",
        "hp": 10,
        "hp_max": 10,
        "endurance": 10,
        "endurance_max": 10,
        "shield": 0,
        "shield_tier": 0,
        "light_shield": 0,
        "mental_shield": 0,
        "mental_shield_tier": 0,
        "ethereal_shield": 0,
        "ethereal_shield_tier": 0,
        "blue_mana": starting_mana_cap,
        "blue_refined": 0,
        "blue_cap": starting_mana_cap,
        "light_mana": 0,
        "light_refined": 0,
        "light_cap": 0,
        "black_mana": 0,
        "black_refined": 0,
        "black_cap": 0,
        "red_mana": 0,
        "red_refined": 0,
        "red_cap": 0,
        "green_mana": 0,
        "green_refined": 0,
        "green_cap": 0,
        "will": 1,
        "will_max": 1,
        "presence": 20,
        "intellect": 0,
        "focus": 15,
        "focus_max": 20,
        "power": 0,
        "power_max": 2,
        "mental_points": 0,
        "specialized_school": "",
        "evokation": None,
        "transmutation": None,
        "body": None,
        "mind": None,
        "scrying": None,
        "conjuration": None,
        "enchantment": None,
        "utility": None,
        "strength": strength,
        "dexterity": dexterity,
        "charisma": charisma,
        "wisdom": wisdom,
        "intelligence": intelligence,
        "elcsum": 0,
        "yetirex": 0,
        "amsirahc": 0,
        "modsy": 0,
        "ecnegiletni": 0,
        "scry_orbs": 0,
        "traits": "",
        "items": "BOAM",
        "spells": "",
        "notes": "",
        "sheet_url": "",
        "sheet_tab": "",
        "sheet_auto_sync": 0,
        "sheet_cell_map": "",
        "sheet_last_synced_at": "",
    }
    with get_connection() as conn:
        conn.execute(
            "UPDATE characters SET is_active = 0 WHERE discord_user_id = ?",
            (str(discord_user_id),),
        )
    save_character(data)
    return get_character(discord_user_id, name=name)  # type: ignore[return-value]


def save_character(char_data: dict[str, Any]) -> None:
    """Insert or update a character record keyed on (discord_user_id, name)."""
    filtered = {
        k: v
        for k, v in char_data.items()
        if k in VALID_CHARACTER_COLUMNS and k != "id"
    }
    if "discord_user_id" not in filtered or "name" not in filtered:
        raise ValueError("Character record must include discord_user_id and name.")
    filtered["discord_user_id"] = str(filtered["discord_user_id"])
    filtered.setdefault("last_active_at", _now_iso())

    cols = list(filtered.keys())
    placeholders = ", ".join(["?"] * len(cols))
    col_names = ", ".join(cols)
    updates = ", ".join(
        f"{c} = excluded.{c}"
        for c in cols
        if c not in {"discord_user_id", "name"}
    )
    sql = (
        f"INSERT INTO characters ({col_names}) VALUES ({placeholders}) "
        f"ON CONFLICT(discord_user_id, name) DO UPDATE SET {updates}"
    )
    with get_connection() as conn:
        conn.execute(sql, [filtered[c] for c in cols])


def get_character(
    discord_user_id: int | str, name: str | None = None
) -> dict[str, Any] | None:
    """Fetch either a named character or the user's active character."""
    with get_connection() as conn:
        if name:
            row = conn.execute(
                "SELECT * FROM characters WHERE discord_user_id = ? AND LOWER(name) = LOWER(?)",
                (str(discord_user_id), name.strip()),
            ).fetchone()
            return dict(row) if row else None

        row = conn.execute(
            "SELECT * FROM characters WHERE discord_user_id = ? ORDER BY is_active DESC, id DESC LIMIT 1",
            (str(discord_user_id),),
        ).fetchone()
        return dict(row) if row else None


def list_characters(discord_user_id: int | str) -> list[dict[str, Any]]:
    """List all saved characters belonging to a Discord user."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM characters WHERE discord_user_id = ? ORDER BY is_active DESC, name COLLATE NOCASE",
            (str(discord_user_id),),
        ).fetchall()
        return [dict(r) for r in rows]


def switch_character(discord_user_id: int | str, name: str) -> dict[str, Any] | None:
    """Set the named character as active for this Discord user."""
    target = get_character(discord_user_id, name=name)
    if target is None:
        # Allow unambiguous partial prefix match if exact match fails
        matches = [
            c
            for c in list_characters(discord_user_id)
            if c["name"].lower().startswith(name.strip().lower())
        ]
        if len(matches) == 1:
            target = matches[0]
        else:
            return None

    with get_connection() as conn:
        conn.execute(
            "UPDATE characters SET is_active = 0 WHERE discord_user_id = ?",
            (str(discord_user_id),),
        )
        conn.execute(
            "UPDATE characters SET is_active = 1, last_active_at = ? WHERE id = ?",
            (_now_iso(), target["id"]),
        )
    return get_character(discord_user_id, name=target["name"])


def update_character(
    discord_user_id: int | str,
    char_id: int | None = None,
    **fields: Any,
) -> dict[str, Any] | None:
    """Update validated columns on a character (defaults to user's active character)."""
    invalid = [
        k for k in fields if k not in VALID_CHARACTER_COLUMNS or k in {"id", "discord_user_id"}
    ]
    if invalid:
        raise ValueError(f"Invalid character field(s): {', '.join(invalid)}")

    target = get_character(discord_user_id) if char_id is None else None
    target_id = char_id if char_id is not None else (target["id"] if target else None)
    if target_id is None:
        return None
    if not fields:
        with get_connection() as conn:
            row = conn.execute("SELECT * FROM characters WHERE id = ?", (target_id,)).fetchone()
            return dict(row) if row else None

    fields["last_active_at"] = _now_iso()
    assignments = ", ".join(f"{col} = ?" for col in fields)
    values = list(fields.values()) + [target_id, str(discord_user_id)]
    with get_connection() as conn:
        conn.execute(
            f"UPDATE characters SET {assignments} WHERE id = ? AND discord_user_id = ?",
            values,
        )
        row = conn.execute("SELECT * FROM characters WHERE id = ?", (target_id,)).fetchone()
        return dict(row) if row else None


def delete_character(discord_user_id: int | str, name: str | None = None) -> str | None:
    """Delete a named character (or active character). Returns deleted name or None."""
    target = get_character(discord_user_id, name=name)
    if not target:
        return None

    with get_connection() as conn:
        conn.execute("DELETE FROM characters WHERE id = ?", (target["id"],))
        remaining = conn.execute(
            "SELECT id, is_active FROM characters WHERE discord_user_id = ? ORDER BY is_active DESC, id DESC",
            (str(discord_user_id),),
        ).fetchall()
        if remaining and not any(r["is_active"] == 1 for r in remaining):
            conn.execute(
                "UPDATE characters SET is_active = 1 WHERE id = ?",
                (remaining[0]["id"],),
            )
    return str(target["name"])


# --- Macros ---

def set_macro(discord_user_id: int | str, name: str, text: str) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO macros (discord_user_id, macro_name, macro_text)
            VALUES (?, ?, ?)
            ON CONFLICT(discord_user_id, macro_name) DO UPDATE SET macro_text = excluded.macro_text
            """,
            (str(discord_user_id), name.lower(), text),
        )


def get_macro(discord_user_id: int | str, name: str) -> str | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT macro_text FROM macros WHERE discord_user_id = ? AND macro_name = ?",
            (str(discord_user_id), name.lower()),
        ).fetchone()
        return str(row["macro_text"]) if row else None


def list_macros(discord_user_id: int | str) -> list[tuple[str, str]]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT macro_name, macro_text FROM macros WHERE discord_user_id = ? ORDER BY macro_name",
            (str(discord_user_id),),
        ).fetchall()
        return [(str(r["macro_name"]), str(r["macro_text"])) for r in rows]


def delete_macro(discord_user_id: int | str, name: str) -> bool:
    with get_connection() as conn:
        cur = conn.execute(
            "DELETE FROM macros WHERE discord_user_id = ? AND macro_name = ?",
            (str(discord_user_id), name.lower()),
        )
        return cur.rowcount > 0


# --- FMB (First Move Bidding) ---

def upsert_fmb_bid(channel_id: int | str, discord_user_id: int | str, display_name: str, bid: int) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO fmb_bids (channel_id, discord_user_id, display_name, bid, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(channel_id, discord_user_id) DO UPDATE SET
                display_name = excluded.display_name,
                bid = excluded.bid,
                updated_at = excluded.updated_at
            """,
            (str(channel_id), str(discord_user_id), display_name, bid, _now_iso()),
        )


def get_fmb_bids(channel_id: int | str) -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM fmb_bids WHERE channel_id = ? ORDER BY bid DESC, updated_at ASC",
            (str(channel_id),),
        ).fetchall()
        return [dict(r) for r in rows]


def clear_fmb_bids(channel_id: int | str) -> int:
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM fmb_bids WHERE channel_id = ?", (str(channel_id),))
        return cur.rowcount


# --- Channel Quest & Day Tracking ---

def get_channel_state(channel_id: int | str) -> dict[str, Any]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM channel_state WHERE channel_id = ?",
            (str(channel_id),),
        ).fetchone()
        if row:
            return dict(row)
        return {"channel_id": str(channel_id), "main_quest": "", "day_count": 1, "notes": ""}


def update_channel_state(channel_id: int | str, **fields: Any) -> dict[str, Any]:
    current = get_channel_state(channel_id)
    current.update(fields)
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO channel_state (channel_id, main_quest, day_count, notes)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(channel_id) DO UPDATE SET
                main_quest = excluded.main_quest,
                day_count = excluded.day_count,
                notes = excluded.notes
            """,
            (str(channel_id), current["main_quest"], int(current["day_count"]), current["notes"]),
        )
    return get_channel_state(channel_id)

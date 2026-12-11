"""Google Sheets integration: URL parsing, public reading, Service Account writing, and smart field mapping."""

from __future__ import annotations

import asyncio
import base64
import csv
import io
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import aiohttp
import gspread
from google.oauth2.service_account import Credentials

import database as db
from aelaria_rules import MAG2_SKILLS, MUNDANE_SKILLS, SCHOOLS, normalize_school

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

_SPREADSHEET_ID_RE = re.compile(r"/spreadsheets/d/([a-zA-Z0-9_-]+)")
_RAW_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{20,}$")
_A1_RE = re.compile(r"^([A-Za-z]{1,3})([1-9]\d*)(?::(cur|max))?$", re.IGNORECASE)
_SLASH_NUM_RE = re.compile(r"^\s*(-?\d+)\s*/\s*(\d+)\s*$")

INT_FIELDS: set[str] = {
    col
    for col, dtype in db.CHARACTER_FIELDS
    if "INTEGER" in dtype and col not in set(SCHOOLS) and col != "sheet_auto_sync"
}
FLOAT_FIELDS: set[str] = {"magnitude"}
SCHOOL_FIELDS: set[str] = set(SCHOOLS)
STRING_FIELDS: set[str] = {"name", "network", "specialized_school", "traits", "items", "spells", "notes"}

INTERNAL_SHEET_FIELDS: set[str] = {
    "id",
    "discord_user_id",
    "is_active",
    "last_active_at",
    "sheet_url",
    "sheet_tab",
    "sheet_auto_sync",
    "sheet_cell_map",
    "sheet_last_synced_at",
}

SYNCABLE_FIELDS: list[str] = [
    col for col, _ in db.CHARACTER_FIELDS if col not in INTERNAL_SHEET_FIELDS
]

PAIRED_MAX_FIELDS: dict[str, str] = {
    "hp": "hp_max",
    "endurance": "endurance_max",
    "will": "will_max",
    "focus": "focus_max",
    "power": "power_max",
    "blue_mana": "blue_cap",
    "light_mana": "light_cap",
    "black_mana": "black_cap",
    "red_mana": "red_cap",
    "green_mana": "green_cap",
}

LABEL_TO_FIELD: dict[str, str] = {
    "name": "name",
    "character name": "name",
    "char name": "name",
    "character": "name",
    "magnitude": "magnitude",
    "mag": "magnitude",
    "network": "network",
    "magical network": "network",
    "hp": "hp",
    "health": "hp",
    "hit points": "hp",
    "current hp": "hp",
    "hp max": "hp_max",
    "max hp": "hp_max",
    "maximum hp": "hp_max",
    "endurance": "endurance",
    "end": "endurance",
    "current endurance": "endurance",
    "stamina": "endurance",
    "endurance max": "endurance_max",
    "max endurance": "endurance_max",
    "end max": "endurance_max",
    "shield": "shield",
    "normal shield": "shield",
    "physical shield": "shield",
    "shield tier": "shield_tier",
    "light shield": "light_shield",
    "mental shield": "mental_shield",
    "thought shield": "mental_shield",
    "mental shield tier": "mental_shield_tier",
    "thought shield tier": "mental_shield_tier",
    "ethereal shield": "ethereal_shield",
    "ethereal shield tier": "ethereal_shield_tier",
    "blue mana": "blue_mana",
    "blue": "blue_mana",
    "mana": "blue_mana",
    "blue unrefined": "blue_mana",
    "blue refined": "blue_refined",
    "refined blue": "blue_refined",
    "refined blue mana": "blue_refined",
    "refined mana": "blue_refined",
    "blue cap": "blue_cap",
    "blue mana cap": "blue_cap",
    "mana cap": "blue_cap",
    "mc": "blue_cap",
    "light mana": "light_mana",
    "light": "light_mana",
    "light refined": "light_refined",
    "refined light": "light_refined",
    "light cap": "light_cap",
    "light mana cap": "light_cap",
    "black mana": "black_mana",
    "dark mana": "black_mana",
    "black": "black_mana",
    "dark": "black_mana",
    "black refined": "black_refined",
    "dark refined": "black_refined",
    "black cap": "black_cap",
    "dark cap": "black_cap",
    "black mana cap": "black_cap",
    "dark mana cap": "black_cap",
    "red mana": "red_mana",
    "red": "red_mana",
    "red refined": "red_refined",
    "refined red": "red_refined",
    "red cap": "red_cap",
    "red mana cap": "red_cap",
    "green mana": "green_mana",
    "green": "green_mana",
    "green refined": "green_refined",
    "refined green": "green_refined",
    "green cap": "green_cap",
    "green mana cap": "green_cap",
    "will": "will",
    "willpower": "will",
    "will max": "will_max",
    "max will": "will_max",
    "presence": "presence",
    "intellect": "intellect",
    "focus": "focus",
    "focus max": "focus_max",
    "max focus": "focus_max",
    "power": "power",
    "power max": "power_max",
    "max power": "power_max",
    "mental points": "mental_points",
    "mental pts": "mental_points",
    "specialized school": "specialized_school",
    "specialization": "specialized_school",
    "spec": "specialized_school",
    "evokation": "evokation",
    "evocation": "evokation",
    "transmutation": "transmutation",
    "body": "body",
    "mind": "mind",
    "scrying": "scrying",
    "conjuration": "conjuration",
    "enchantment": "enchantment",
    "utility": "utility",
    "strength": "strength",
    "str": "strength",
    "dexterity": "dexterity",
    "dex": "dexterity",
    "charisma": "charisma",
    "cha": "charisma",
    "wisdom": "wisdom",
    "wis": "wisdom",
    "intelligence": "intelligence",
    "int": "intelligence",
    "elcsum": "elcsum",
    "yetirex": "yetirex",
    "amsirahc": "amsirahc",
    "modsy": "modsy",
    "ecnegiletni": "ecnegiletni",
    "scry orbs": "scry_orbs",
    "scrying orbs": "scry_orbs",
    "traits": "traits",
    "tattoos": "traits",
    "items": "items",
    "inventory": "items",
    "gear": "items",
    "equipment": "items",
    "spells": "spells",
    "known spells": "spells",
    "notes": "notes",
    "character notes": "notes",
}

_POOL_ROW_LABELS: dict[str, str] = {
    "blue": "blue",
    "blue mana": "blue",
    "light": "light",
    "light mana": "light",
    "black": "black",
    "black mana": "black",
    "dark": "black",
    "dark mana": "black",
    "red": "red",
    "red mana": "red",
    "green": "green",
    "green mana": "green",
}

_SHIELD_ROW_LABELS: dict[str, tuple[str, str | None]] = {
    "shield": ("shield", "shield_tier"),
    "normal": ("shield", "shield_tier"),
    "normal shield": ("shield", "shield_tier"),
    "physical": ("shield", "shield_tier"),
    "physical shield": ("shield", "shield_tier"),
    "light": ("light_shield", None),
    "light shield": ("light_shield", None),
    "mental": ("mental_shield", "mental_shield_tier"),
    "mental shield": ("mental_shield", "mental_shield_tier"),
    "thought": ("mental_shield", "mental_shield_tier"),
    "thought shield": ("mental_shield", "mental_shield_tier"),
    "ethereal": ("ethereal_shield", "ethereal_shield_tier"),
    "ethereal shield": ("ethereal_shield", "ethereal_shield_tier"),
}


class SheetError(Exception):
    """User-facing error raised for Google Sheet access, parsing, or editing failures."""


@dataclass
class SheetRef:
    spreadsheet_id: str
    gid: int | None = None
    canonical_url: str = ""


@dataclass
class SheetSnapshot:
    spreadsheet_id: str
    title: str
    tab_title: str
    gid: int | None
    values: list[list[str]]
    formulas: list[list[str]] | None
    used_service_account: bool


def parse_sheet_url(raw: str) -> SheetRef:
    """Extract spreadsheet ID and optional gid from a Google Sheets URL or raw ID."""
    text = raw.strip().strip("<>")
    if not text:
        raise SheetError("Please provide a Google Sheets link.")

    gid: int | None = None
    match = _SPREADSHEET_ID_RE.search(text)
    if match:
        spreadsheet_id = match.group(1)
        parsed = urlparse(text)
        query_gid = parse_qs(parsed.query).get("gid")
        if query_gid and query_gid[0].isdigit():
            gid = int(query_gid[0])
        elif parsed.fragment:
            frag_gid = parse_qs(parsed.fragment).get("gid")
            if frag_gid and frag_gid[0].isdigit():
                gid = int(frag_gid[0])
            else:
                m_gid = re.search(r"gid=(\d+)", parsed.fragment)
                if m_gid:
                    gid = int(m_gid.group(1))
    elif _RAW_ID_RE.match(text):
        spreadsheet_id = text
    else:
        raise SheetError(
            "Invalid Google Sheets link. Paste a URL like "
            "`https://docs.google.com/spreadsheets/d/<id>/edit`."
        )

    canonical = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
    if gid is not None:
        canonical += f"#gid={gid}"
    return SheetRef(spreadsheet_id=spreadsheet_id, gid=gid, canonical_url=canonical)


def col_idx_to_letters(col_idx: int) -> str:
    """Convert 0-indexed column index to Excel/Sheets column letters (0 -> A, 25 -> Z, 26 -> AA)."""
    n = col_idx + 1
    chars: list[str] = []
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(ord("A") + rem))
    return "".join(reversed(chars))


def letters_to_col_idx(letters: str) -> int:
    """Convert column letters (e.g. 'A', 'AA') to 0-indexed column integer."""
    idx = 0
    for ch in letters.upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def to_a1(row_idx: int, col_idx: int) -> str:
    """Convert 0-indexed (row, col) to A1 notation like 'B5'."""
    return f"{col_idx_to_letters(col_idx)}{row_idx + 1}"


def split_cell_spec(spec: str) -> tuple[str, str | None]:
    """Parse 'B5', 'B5:cur', or 'B5:max' into ('B5', part_or_None)."""
    m = _A1_RE.match(spec.strip())
    if not m:
        raise SheetError(
            f"Invalid cell reference `{spec}`. Examples: `B5`, `D12`, `B5:cur`, `B5:max`."
        )
    col_letters = m.group(1).upper()
    row_num = m.group(2)
    part = m.group(3).lower() if m.group(3) else None
    return f"{col_letters}{row_num}", part


def from_a1(a1: str) -> tuple[int, int]:
    """Convert A1 notation (ignoring optional :cur/:max) to 0-indexed (row, col)."""
    cell, _ = split_cell_spec(a1)
    m = _A1_RE.match(cell)
    assert m is not None
    return int(m.group(2)) - 1, letters_to_col_idx(m.group(1))


def load_service_account_info() -> dict[str, Any] | None:
    """Load Google Service Account JSON from environment variables or local key files."""
    raw_json = (os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON") or "").strip()
    if raw_json:
        if raw_json.startswith("{"):
            return json.loads(raw_json)
        maybe_path = Path(raw_json)
        if maybe_path.exists():
            return json.loads(maybe_path.read_text(encoding="utf-8"))
        try:
            decoded = base64.b64decode(raw_json).decode("utf-8")
            if decoded.strip().startswith("{"):
                return json.loads(decoded)
        except Exception:
            pass
        raise SheetError("`GOOGLE_SERVICE_ACCOUNT_JSON` is set but is not valid JSON or base64 JSON.")

    for env_key in ("GOOGLE_SERVICE_ACCOUNT_FILE", "GOOGLE_APPLICATION_CREDENTIALS"):
        path_str = (os.getenv(env_key) or "").strip()
        if path_str:
            p = Path(path_str)
            if not p.is_absolute():
                p = Path(__file__).parent / p
            if not p.exists():
                raise SheetError(f"`{env_key}` points to missing file: `{p}`")
            return json.loads(p.read_text(encoding="utf-8"))

    base_dir = Path(__file__).parent
    for fname in ("service_account.json", "google_service_account.json", "google_credentials.json"):
        candidate = base_dir / fname
        if candidate.exists():
            return json.loads(candidate.read_text(encoding="utf-8"))

    return None


def get_service_account_email() -> str | None:
    """Return the configured service account email, if any."""
    try:
        info = load_service_account_info()
    except SheetError:
        return None
    if not info:
        return None
    return str(info.get("client_email") or "") or None


def is_write_configured() -> bool:
    """Return True if Google Service Account credentials are available for editing sheets."""
    try:
        return load_service_account_info() is not None
    except SheetError:
        return False


def _get_gspread_client() -> gspread.Client:
    info = load_service_account_info()
    if not info:
        raise SheetError(
            "Google Sheet editing is not configured on this bot yet. "
            "Set `GOOGLE_SERVICE_ACCOUNT_JSON` or `GOOGLE_SERVICE_ACCOUNT_FILE` (see `.env.example`)."
        )
    creds = Credentials.from_service_account_info(info, scopes=SCOPES)
    return gspread.authorize(creds)


def _select_worksheet(ss: gspread.Spreadsheet, tab: str = "", gid: int | None = None) -> gspread.Worksheet:
    if tab.strip():
        clean_tab = tab.strip()
        try:
            return ss.worksheet(clean_tab)
        except gspread.WorksheetNotFound:
            for ws in ss.worksheets():
                if ws.title.strip().lower() == clean_tab.lower():
                    return ws
            available = ", ".join(f"`{ws.title}`" for ws in ss.worksheets())
            raise SheetError(f"Worksheet tab `{clean_tab}` not found. Available tabs: {available}")
    if gid is not None:
        try:
            return ss.get_worksheet_by_id(gid)
        except gspread.WorksheetNotFound:
            pass
    return ss.sheet1


def _translate_gspread_error(exc: Exception) -> SheetError:
    text = str(exc)
    email = get_service_account_email()
    share_hint = (
        f"Make sure the sheet is set to **Anyone with the link can edit** (or shared with `{email}` as Editor)."
        if email
        else "Make sure the sheet is shared publicly."
    )
    if "403" in text or "PERMISSION_DENIED" in text or "does not have permission" in text.lower():
        return SheetError(f"Permission denied accessing that Google Sheet. {share_hint}")
    if "404" in text or "NOT_FOUND" in text:
        return SheetError("Google Sheet not found. Double-check the URL.")
    return SheetError(f"Google Sheets API error: {text}")


def _read_sheet_sync(ref: SheetRef, tab: str = "") -> SheetSnapshot:
    gc = _get_gspread_client()
    try:
        ss = gc.open_by_key(ref.spreadsheet_id)
        ws = _select_worksheet(ss, tab=tab, gid=ref.gid)
        values = ws.get_all_values(value_render_option="FORMATTED_VALUE")
        formulas = ws.get_all_values(value_render_option="FORMULA")
        return SheetSnapshot(
            spreadsheet_id=ref.spreadsheet_id,
            title=ss.title,
            tab_title=ws.title,
            gid=ws.id,
            values=values,
            formulas=formulas,
            used_service_account=True,
        )
    except SheetError:
        raise
    except Exception as exc:
        raise _translate_gspread_error(exc) from exc


async def _read_public_csv(ref: SheetRef, tab: str = "") -> SheetSnapshot:
    if tab.strip():
        url = (
            f"https://docs.google.com/spreadsheets/d/{ref.spreadsheet_id}"
            f"/gviz/tq?tqx=out:csv&sheet={quote(tab.strip())}"
        )
    else:
        url = f"https://docs.google.com/spreadsheets/d/{ref.spreadsheet_id}/export?format=csv"
        if ref.gid is not None:
            url += f"&gid={ref.gid}"

    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(url, allow_redirects=True) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            body = await resp.text()
            if resp.status == 404:
                raise SheetError("Google Sheet not found. Check that the link is valid.")
            if resp.status in (401, 403) or "text/html" in ctype or body.lstrip().startswith("<!DOCTYPE html"):
                raise SheetError(
                    "Could not read that Google Sheet. Make sure link sharing is set to "
                    "**Anyone with the link can view**."
                )
            if resp.status >= 400:
                raise SheetError(f"Failed to fetch Google Sheet (HTTP {resp.status}).")

    rows = list(csv.reader(io.StringIO(body)))
    return SheetSnapshot(
        spreadsheet_id=ref.spreadsheet_id,
        title="",
        tab_title=tab.strip() or (f"gid:{ref.gid}" if ref.gid is not None else "Sheet1"),
        gid=ref.gid,
        values=rows,
        formulas=None,
        used_service_account=False,
    )


async def fetch_sheet_snapshot(sheet_url: str, tab: str = "") -> SheetSnapshot:
    """Read a Google Sheet via Service Account if configured, otherwise via public CSV link."""
    ref = parse_sheet_url(sheet_url)
    if is_write_configured():
        return await asyncio.to_thread(_read_sheet_sync, ref, tab)
    return await _read_public_csv(ref, tab)


def _normalize_label(raw: str) -> str:
    cleaned = raw.strip().rstrip(":").rstrip("*").strip().lower()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned


def _get_cell(grid: list[list[str]], r: int, c: int) -> str:
    if r < 0 or c < 0 or r >= len(grid):
        return ""
    row = grid[r]
    if c >= len(row):
        return ""
    return row[c].strip()


def _claim_mapping(
    cell_map: dict[str, str],
    claimed_cells: set[tuple[int, int]],
    field: str,
    r: int,
    c: int,
    suffix: str | None = None,
    overwrite: bool = False,
) -> None:
    if not overwrite and field in cell_map:
        return
    a1 = to_a1(r, c)
    cell_map[field] = f"{a1}:{suffix}" if suffix else a1
    claimed_cells.add((r, c))


def _detect_mana_table(
    grid: list[list[str]], cell_map: dict[str, str], claimed_cells: set[tuple[int, int]]
) -> None:
    for r, row in enumerate(grid):
        cur_col = ref_col = cap_col = label_col = None
        for c, cell in enumerate(row):
            norm = _normalize_label(cell)
            if norm in {"mana pool", "mana pools", "pool", "type", "color"} and label_col is None:
                label_col = c
            elif norm == "mana" and label_col is None:
                label_col = c
            elif norm in {"current", "cur", "unrefined", "amount", "value"} or (
                norm in {"mana", "unrefined mana"} and label_col is not None
            ):
                cur_col = c
            elif norm in {"refined", "ref"}:
                ref_col = c
            elif norm in {"cap", "max", "maximum", "mana cap"}:
                cap_col = c
        if sum(x is not None for x in (cur_col, ref_col, cap_col)) < 2:
            continue

        start_col = (
            label_col
            if label_col is not None
            else max(0, min(x for x in (cur_col, ref_col, cap_col) if x is not None) - 1)
        )
        for rr in range(r + 1, min(len(grid), r + 10)):
            lbl = _normalize_label(_get_cell(grid, rr, start_col))
            pool = _POOL_ROW_LABELS.get(lbl)
            if not pool:
                if not lbl and rr > r + 1:
                    break
                continue
            if cur_col is not None:
                _claim_mapping(cell_map, claimed_cells, f"{pool}_mana", rr, cur_col)
            if ref_col is not None:
                _claim_mapping(cell_map, claimed_cells, f"{pool}_refined", rr, ref_col)
            if cap_col is not None:
                _claim_mapping(cell_map, claimed_cells, f"{pool}_cap", rr, cap_col)


def _detect_vitals_and_shield_tables(
    grid: list[list[str]], cell_map: dict[str, str], claimed_cells: set[tuple[int, int]]
) -> None:
    for r, row in enumerate(grid):
        cur_col = max_col = tier_col = label_col = None
        for c, cell in enumerate(row):
            norm = _normalize_label(cell)
            if norm in {"vitals", "vitals & units", "stat", "resource", "shields", "shield"} and label_col is None:
                label_col = c
            elif norm in {"current", "cur", "value", "amount"}:
                cur_col = c
            elif norm in {"max", "maximum", "cap"}:
                max_col = c
            elif norm == "tier":
                tier_col = c

        if cur_col is not None and max_col is not None:
            lbl_c = label_col if label_col is not None else max(0, min(cur_col, max_col) - 1)
            for rr in range(r + 1, min(len(grid), r + 12)):
                lbl = _normalize_label(_get_cell(grid, rr, lbl_c))
                field = LABEL_TO_FIELD.get(lbl)
                if field in PAIRED_MAX_FIELDS:
                    _claim_mapping(cell_map, claimed_cells, field, rr, cur_col)
                    _claim_mapping(cell_map, claimed_cells, PAIRED_MAX_FIELDS[field], rr, max_col)
                elif not lbl:
                    break

        if cur_col is not None and tier_col is not None:
            lbl_c = label_col if label_col is not None else max(0, min(cur_col, tier_col) - 1)
            for rr in range(r + 1, min(len(grid), r + 8)):
                lbl = _normalize_label(_get_cell(grid, rr, lbl_c))
                shield_pair = _SHIELD_ROW_LABELS.get(lbl)
                if shield_pair:
                    val_field, tier_field = shield_pair
                    _claim_mapping(cell_map, claimed_cells, val_field, rr, cur_col)
                    if tier_field:
                        _claim_mapping(cell_map, claimed_cells, tier_field, rr, tier_col)
                elif not lbl:
                    break


def _detect_horizontal_header_row(
    grid: list[list[str]], cell_map: dict[str, str], claimed_cells: set[tuple[int, int]]
) -> None:
    for r in range(len(grid) - 1):
        row = grid[r]
        matched: dict[int, str] = {}
        for c, cell in enumerate(row):
            field = LABEL_TO_FIELD.get(_normalize_label(cell))
            if field:
                matched[c] = field
        if len(matched) >= 5:
            for c, field in matched.items():
                _claim_mapping(cell_map, claimed_cells, field, r + 1, c)
            break


def detect_cell_map(grid: list[list[str]]) -> tuple[dict[str, str], str | None]:
    """Auto-detect character field cell coordinates from a Google Sheet grid.

    Returns (field_to_cell_map, detected_specialized_school).
    """
    cell_map: dict[str, str] = {}
    claimed_cells: set[tuple[int, int]] = set()
    detected_spec: str | None = None

    _detect_horizontal_header_row(grid, cell_map, claimed_cells)
    _detect_mana_table(grid, cell_map, claimed_cells)
    _detect_vitals_and_shield_tables(grid, cell_map, claimed_cells)

    for r, row in enumerate(grid):
        for c, raw_cell in enumerate(row):
            if (r, c) in claimed_cells:
                continue
            stripped = raw_cell.strip()
            if not stripped:
                continue
            norm = _normalize_label(stripped)
            field = LABEL_TO_FIELD.get(norm)
            if not field:
                continue

            if field in SCHOOL_FIELDS and "*" in stripped:
                detected_spec = field

            if field in cell_map:
                continue

            right1 = _get_cell(grid, r, c + 1)
            right2 = _get_cell(grid, r, c + 2)
            below1 = _get_cell(grid, r + 1, c)
            below_right1 = _get_cell(grid, r + 1, c + 1)
            right1_is_label = _normalize_label(right1) in LABEL_TO_FIELD
            right2_is_label = _normalize_label(right2) in LABEL_TO_FIELD
            below1_is_label = _normalize_label(below1) in LABEL_TO_FIELD
            below_right1_is_label = _normalize_label(below_right1) in LABEL_TO_FIELD

            if field in STRING_FIELDS and right1:
                if field == "specialized_school" and normalize_school(right1) is not None:
                    right1_is_label = False
                elif not (below1 and not below1_is_label and below_right1 and not below_right1_is_label):
                    right1_is_label = False

            target_rc: tuple[int, int] | None = None
            if right1 and not right1_is_label:
                target_rc = (r, c + 1)
            elif not right1 and right2 and not right2_is_label:
                if below1 and not below1_is_label and right2_is_label:
                    target_rc = (r + 1, c)
                elif below1 and not below1_is_label:
                    target_rc = (r + 1, c)
                else:
                    target_rc = (r, c + 2)
            elif below1 and not below1_is_label and right1_is_label:
                target_rc = (r + 1, c)
            elif not right1 and not right1_is_label:
                if below1 and not below1_is_label:
                    row_labels = sum(
                        1 for cell in row if _normalize_label(cell) in LABEL_TO_FIELD
                    )
                    if row_labels >= 3 and c > 0:
                        target_rc = (r + 1, c)
                    else:
                        target_rc = (r, c + 1)
                else:
                    target_rc = (r, c + 1)
            elif not below1 and not below1_is_label:
                target_rc = (r + 1, c)

            if target_rc is None:
                continue

            tr, tc = target_rc
            val_text = _get_cell(grid, tr, tc)

            if field in PAIRED_MAX_FIELDS:
                slash_m = _SLASH_NUM_RE.match(val_text)
                if slash_m:
                    _claim_mapping(cell_map, claimed_cells, field, tr, tc, suffix="cur")
                    _claim_mapping(
                        cell_map, claimed_cells, PAIRED_MAX_FIELDS[field], tr, tc, suffix="max"
                    )
                    continue
                if _get_cell(grid, tr, tc + 1) == "/" and _get_cell(grid, tr, tc + 2):
                    _claim_mapping(cell_map, claimed_cells, field, tr, tc)
                    _claim_mapping(cell_map, claimed_cells, PAIRED_MAX_FIELDS[field], tr, tc + 2)
                    continue

            _claim_mapping(cell_map, claimed_cells, field, tr, tc)

    return cell_map, detected_spec


def load_saved_cell_map(char: dict[str, Any]) -> dict[str, str]:
    raw = (char.get("sheet_cell_map") or "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return {str(k): str(v) for k, v in parsed.items() if str(k) in SYNCABLE_FIELDS}
    except json.JSONDecodeError:
        pass
    return {}


def merge_cell_maps(
    auto_map: dict[str, str], custom_map: dict[str, str]
) -> dict[str, str]:
    merged = dict(auto_map)
    merged.update(custom_map)
    return merged


def _parse_int(raw: str) -> int:
    cleaned = raw.strip().replace(",", "")
    if cleaned.endswith("*"):
        cleaned = cleaned[:-1].strip()
    if re.fullmatch(r"[+-]?\d+\.0+", cleaned):
        return int(float(cleaned))
    return int(cleaned)


def extract_character_updates(
    grid: list[list[str]],
    cell_map: dict[str, str],
    detected_spec: str | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Read mapped cells from grid and coerce into valid character column values."""
    updates: dict[str, Any] = {}
    warnings: list[str] = []

    for field, spec in cell_map.items():
        if field not in SYNCABLE_FIELDS:
            continue
        try:
            a1, part = split_cell_spec(spec)
            r, c = from_a1(a1)
        except SheetError as exc:
            warnings.append(str(exc))
            continue

        raw = _get_cell(grid, r, c)
        if not raw:
            continue

        slash_m = _SLASH_NUM_RE.match(raw)
        if slash_m:
            if part == "max":
                raw = slash_m.group(2)
            elif part == "cur" or field in PAIRED_MAX_FIELDS:
                raw = slash_m.group(1)
                if part is None and PAIRED_MAX_FIELDS[field] not in cell_map:
                    updates[PAIRED_MAX_FIELDS[field]] = int(slash_m.group(2))

        if field in SCHOOL_FIELDS:
            if raw.lower() in {"none", "n/a", "na", "null", "-"}:
                updates[field] = None
            else:
                if "*" in raw:
                    detected_spec = field
                try:
                    updates[field] = _parse_int(raw)
                except ValueError:
                    warnings.append(f"Skipped `{field}` ({a1}): `{raw}` is not an integer or `N/A`.")
        elif field in INT_FIELDS:
            try:
                updates[field] = _parse_int(raw)
            except ValueError:
                warnings.append(f"Skipped `{field}` ({a1}): `{raw}` is not an integer.")
        elif field in FLOAT_FIELDS:
            try:
                updates[field] = float(raw.replace(",", ""))
            except ValueError:
                warnings.append(f"Skipped `{field}` ({a1}): `{raw}` is not a number.")
        elif field == "specialized_school":
            norm = normalize_school(raw)
            updates[field] = norm or raw
        else:
            updates[field] = raw

    if detected_spec and not updates.get("specialized_school"):
        updates["specialized_school"] = detected_spec

    if "magnitude" in updates and "focus_max" not in updates:
        updates["focus_max"] = int(float(updates["magnitude"]) * 5 + 15)

    return updates, warnings


def _format_cell_value(field: str, value: Any) -> Any:
    if field in SCHOOL_FIELDS:
        return "N/A" if value is None else int(value)
    if value is None:
        return ""
    if field in FLOAT_FIELDS:
        num = float(value)
        return int(num) if num.is_integer() else num
    if field in INT_FIELDS:
        return int(value)
    return str(value)


def build_batch_cell_updates(
    char: dict[str, Any],
    cell_map: dict[str, str],
    values_grid: list[list[str]],
    formulas_grid: list[list[str]] | None = None,
    fields_filter: set[str] | None = None,
    force_overwrite_formulas: bool = False,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Build gspread batch_update payload preserving formulas and slash-paired cells."""
    by_cell: dict[str, list[tuple[str, str | None]]] = {}
    parsed_specs: dict[str, tuple[str, str | None]] = {}
    for field, spec in cell_map.items():
        if field in SYNCABLE_FIELDS:
            parsed_specs[field] = split_cell_spec(spec)

    for field, (a1, part) in parsed_specs.items():
        if fields_filter is not None and field not in fields_filter:
            partner = PAIRED_MAX_FIELDS.get(field) or next(
                (k for k, v in PAIRED_MAX_FIELDS.items() if v == field), None
            )
            same_cell_partner = (
                partner is not None
                and partner in fields_filter
                and partner in parsed_specs
                and parsed_specs[partner][0] == a1
            )
            if not same_cell_partner:
                continue
        by_cell.setdefault(a1, []).append((field, part))

    updates: list[dict[str, Any]] = []
    skipped_formulas: list[str] = []

    for a1, entries in by_cell.items():
        r, c = from_a1(a1)
        if not force_overwrite_formulas and formulas_grid is not None:
            formula_val = _get_cell(formulas_grid, r, c)
            if formula_val.startswith("="):
                skipped_formulas.append(f"{entries[0][0]} ({a1})")
                continue

        existing_val = _get_cell(values_grid, r, c)
        existing_slash = _SLASH_NUM_RE.match(existing_val)

        if len(entries) == 2 or any(part is not None for _, part in entries) or (
            len(entries) == 1 and existing_slash and entries[0][0] in PAIRED_MAX_FIELDS
        ):
            cur_field = next((f for f, p in entries if p == "cur" or f in PAIRED_MAX_FIELDS), entries[0][0])
            max_field = next(
                (f for f, p in entries if p == "max" or f not in PAIRED_MAX_FIELDS),
                PAIRED_MAX_FIELDS.get(cur_field, cur_field),
            )
            cur_val = _format_cell_value(cur_field, char.get(cur_field, 0))
            max_val = _format_cell_value(max_field, char.get(max_field, 0))
            cell_value: Any = f"{cur_val}/{max_val}"
        else:
            field, _ = entries[0]
            cell_value = _format_cell_value(field, char.get(field))

        updates.append({"range": a1, "values": [[cell_value]]})

    return updates, skipped_formulas


def build_template_rows(char: dict[str, Any]) -> list[list[Any]]:
    """Build a clean, formula-aware Aelaria character sheet grid for blank Google Sheets."""
    rows: list[list[Any]] = [
        ["Character Name", char.get("name", ""), "Magnitude", _format_cell_value("magnitude", char.get("magnitude", 1.0))],
        ["Network", char.get("network", ""), "Specialized School", char.get("specialized_school", "")],
        [],
        ["Vitals & Units", "Current", "Max", ""],
        ["HP", int(char.get("hp", 10)), int(char.get("hp_max", 10)), ""],
        ["Endurance", int(char.get("endurance", 10)), int(char.get("endurance_max", 10)), ""],
        ["Will", int(char.get("will", 1)), int(char.get("will_max", 1)), ""],
        ["Focus", int(char.get("focus", 15)), "=D1*5+15", ""],
        ["Power", int(char.get("power", 0)), int(char.get("power_max", 2)), ""],
        ["Presence", int(char.get("presence", 20)), "Intellect", int(char.get("intellect", 0))],
        ["Mental Points", int(char.get("mental_points", 0)), "Scry Orbs", int(char.get("scry_orbs", 0))],
        [],
        ["Shields", "Value", "Tier", ""],
        ["Shield", int(char.get("shield", 0)), int(char.get("shield_tier", 0)), ""],
        ["Light Shield", int(char.get("light_shield", 0)), "", ""],
        ["Mental Shield", int(char.get("mental_shield", 0)), int(char.get("mental_shield_tier", 0)), ""],
        ["Ethereal Shield", int(char.get("ethereal_shield", 0)), int(char.get("ethereal_shield_tier", 0)), ""],
        [],
        ["Mana Pools", "Current", "Refined", "Cap"],
        ["Blue", int(char.get("blue_mana", 100)), int(char.get("blue_refined", 0)), int(char.get("blue_cap", 100))],
        ["Light", int(char.get("light_mana", 0)), int(char.get("light_refined", 0)), int(char.get("light_cap", 0))],
        ["Black", int(char.get("black_mana", 0)), int(char.get("black_refined", 0)), int(char.get("black_cap", 0))],
        ["Red", int(char.get("red_mana", 0)), int(char.get("red_refined", 0)), int(char.get("red_cap", 0))],
        ["Green", int(char.get("green_mana", 0)), int(char.get("green_refined", 0)), int(char.get("green_cap", 0))],
        [],
        ["Mundane Skills", "Level", "Mag-2 Skills", "Level"],
    ]
    for m_skill, m2_skill in zip(MUNDANE_SKILLS, MAG2_SKILLS):
        rows.append([
            m_skill.title(),
            int(char.get(m_skill, 0)),
            m2_skill.title(),
            int(char.get(m2_skill, 0)),
        ])
    rows.append([])
    rows.append(["Magic Schools", "Magnitude", "", ""])
    for school in SCHOOLS:
        rows.append([school.title(), _format_cell_value(school, char.get(school)), "", ""])
    rows.append([])
    rows.append(["Traits", char.get("traits", "")])
    rows.append(["Items", char.get("items", "")])
    rows.append(["Spells", char.get("spells", "")])
    rows.append(["Notes", char.get("notes", "")])
    return rows


def _push_character_sync(
    char: dict[str, Any],
    fields_filter: set[str] | None = None,
    init_template: bool = False,
) -> dict[str, Any]:
    sheet_url = (char.get("sheet_url") or "").strip()
    if not sheet_url:
        raise SheetError("No Google Sheet linked to this character.")
    ref = parse_sheet_url(sheet_url)
    tab = (char.get("sheet_tab") or "").strip()

    gc = _get_gspread_client()
    try:
        ss = gc.open_by_key(ref.spreadsheet_id)
        ws = _select_worksheet(ss, tab=tab, gid=ref.gid)
        values = ws.get_all_values(value_render_option="FORMATTED_VALUE")
        formulas = ws.get_all_values(value_render_option="FORMULA")

        is_blank = not any(any(cell.strip() for cell in row) for row in values)
        if init_template or is_blank:
            template_rows = build_template_rows(char)
            ws.update(range_name="A1", values=template_rows, value_input_option="USER_ENTERED")
            str_grid = [[str(c) for c in row] for row in template_rows]
            auto_map, _ = detect_cell_map(str_grid)
            return {
                "tab_title": ws.title,
                "updated_count": len(auto_map),
                "skipped_formulas": ["focus_max (C8 formula)"],
                "initialized_template": True,
                "detected_map": auto_map,
            }

        auto_map, _ = detect_cell_map(values)
        custom_map = load_saved_cell_map(char)
        effective_map = merge_cell_maps(auto_map, custom_map)
        if not effective_map:
            raise SheetError(
                "Could not auto-detect any Aelaria fields on that sheet. "
                "Use `!sheetmap <field> <cell>` to map cells, or `!pushsheet init` to write a template layout."
            )

        batch, skipped_formulas = build_batch_cell_updates(
            char,
            effective_map,
            values_grid=values,
            formulas_grid=formulas,
            fields_filter=fields_filter,
        )
        if batch:
            ws.batch_update(batch, value_input_option="USER_ENTERED")

        return {
            "tab_title": ws.title,
            "updated_count": len(batch),
            "skipped_formulas": skipped_formulas,
            "initialized_template": False,
            "detected_map": auto_map,
        }
    except SheetError:
        raise
    except Exception as exc:
        raise _translate_gspread_error(exc) from exc


async def push_character_to_sheet(
    char: dict[str, Any],
    fields_filter: set[str] | None = None,
    init_template: bool = False,
) -> dict[str, Any]:
    """Asynchronously push character stats to the linked Google Sheet."""
    return await asyncio.to_thread(_push_character_sync, char, fields_filter, init_template)


def _edit_raw_cell_sync(sheet_url: str, tab: str, a1_range: str, value: Any) -> str:
    ref = parse_sheet_url(sheet_url)
    gc = _get_gspread_client()
    try:
        ss = gc.open_by_key(ref.spreadsheet_id)
        if "!" in a1_range:
            tab_part, cell_part = a1_range.split("!", 1)
            ws = _select_worksheet(ss, tab=tab_part.strip().strip("'\""), gid=ref.gid)
        else:
            cell_part = a1_range
            ws = _select_worksheet(ss, tab=tab, gid=ref.gid)
        clean_cell, _ = split_cell_spec(cell_part)
        ws.update(range_name=clean_cell, values=[[value]], value_input_option="USER_ENTERED")
        return f"{ws.title}!{clean_cell}"
    except SheetError:
        raise
    except Exception as exc:
        raise _translate_gspread_error(exc) from exc


async def edit_sheet_cell(sheet_url: str, tab: str, a1_range: str, value: Any) -> str:
    """Edit a single cell on a linked Google Sheet."""
    return await asyncio.to_thread(_edit_raw_cell_sync, sheet_url, tab, a1_range, value)

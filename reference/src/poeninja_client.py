"""Simple client for Poe.Ninja item overviews.

This module provides a minimal, robust wrapper around Poe.Ninja's public endpoints used
by the prototype. It focuses on the 'itemoverview' endpoints which commonly return a
`lines` array and optional sparkline data.
"""
from typing import List, Dict, Any
import requests
import time

from . import db
from pathlib import Path
import re

# Default categories embedded in code so the application does not depend on an
# external `categories.md` file at runtime. These are used as the canonical
# set of categories shown in the UI unless you later decide to load a custom
# file from disk.
DEFAULT_CATEGORIES: Dict[str, str] = {
    "Fragment": "https://poe.ninja/api/data/currencyoverview?league=LEAGUE-NAME&type=Fragment",
    "Oils": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=Oil",
    "Incubators": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=Incubator",
    "Scarabs": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=Scarab",
    "Fossils": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=Fossil",
    "Resonators": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=Resonator",
    "Essences": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=Essence",
    "Divination Cards": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=DivinationCard",
    "Skill Gems": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=SkillGem",
    "Unique Maps": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=UniqueMap",
    "Maps": "https://poe.ninja/api/data/itemoverview?type=Map&league=LEAGUE-NAME",
    "Unique Jewels": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=UniqueJewel",
    "Unique Flasks": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=UniqueFlask",
    "Unique Weapons": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=UniqueWeapon",
    "Unique Armours": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=UniqueArmour",
    "Unique Accessories": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=UniqueAccessory",
    "Beasts": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=Beast",
    "Vials": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=Vial",
    "Delirium Orbs": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=DeliriumOrb",
    "Omens": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=Omen",
    "Unique Relics": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=UniqueRelic",
    "Cluster Jewels": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=ClusterJewel",
    "Blighted Maps": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=BlightedMap",
    "Blight Ravaged Maps": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=BlightRavagedMap",
    "Invitations": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=Invitation",
    "Allflame Embers": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=AllflameEmber",
}


def load_category_templates() -> Dict[str, str]:
    """Read `categories.md` from the project root and return a mapping
    of display name -> API URL template.

    The file format is expected to contain lines where the category name is
    followed by an URL containing the literal `LEAGUE-NAME` placeholder.
    The loader is defensive: it skips invalid lines and entries named
    exactly 'category' or URLs equal to 'API'.
    """
    # Embedded fallback in case categories.md is missing (installed package, wrong CWD, etc.)
    DEFAULT_CATEGORIES: Dict[str, str] = {
        "Fragment": "https://poe.ninja/api/data/currencyoverview?league=LEAGUE-NAME&type=Fragment",
        "Oils": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=Oil",
        "Incubators": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=Incubator",
        "Scarabs": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=Scarab",
        "Fossils": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=Fossil",
        "Resonators": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=Resonator",
        "Essences": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=Essence",
        "Divination Cards": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=DivinationCard",
        "Skill Gems": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=SkillGem",
        "Unique Maps": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=UniqueMap",
        "Maps": "https://poe.ninja/api/data/itemoverview?type=Map&league=LEAGUE-NAME",
        "Unique Jewels": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=UniqueJewel",
        "Unique Flasks": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=UniqueFlask",
        "Unique Weapons": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=UniqueWeapon",
        "Unique Armours": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=UniqueArmour",
        "Unique Accessories": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=UniqueAccessory",
        "Beasts": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=Beast",
        "Vials": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=Vial",
        "Delirium Orbs": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=DeliriumOrb",
        "Omens": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=Omen",
        "Unique Relics": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=UniqueRelic",
        "Cluster Jewels": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=ClusterJewel",
        "Blighted Maps": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=BlightedMap",
        "Blight Ravaged Maps": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=BlightRavagedMap",
    "Invitations": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=Invitation",
        "Allflame Embers": "https://poe.ninja/api/data/itemoverview?league=LEAGUE-NAME&type=AllflameEmber",
    }

    # Return the embedded default categories. The application no longer
    # depends on an external `categories.md` file for the canonical list.
    try:
        return DEFAULT_CATEGORIES.copy()
    except Exception:
        # defensive fallback
        return dict(DEFAULT_CATEGORIES)


def resolve_category_url(template: str, league: str) -> str:
    """Return the final URL with LEAGUE-NAME replaced by the provided league."""
    if not template:
        return ""
    return template.replace("LEAGUE-NAME", league)


class PoeNinjaClient:
    BASE = "https://poe.ninja/api/data/itemoverview"
    CURRENCY_BASE = "https://poe.ninja/api/data/currencyoverview"
    EXCHANGE_BASE = "https://poe.ninja/poe1/api/economy/exchange/current/overview"

    def __init__(self, league: str | None = None):
        """Create a client for a given league (default: "Sanctum").

        You can change the league in the GUI; this is just a sensible default.
        """
        # If no league provided, attempt to detect the current league from poe.ninja
        if league is None:
            try:
                league = self.discover_current_league()
            except Exception:
                league = "Keepers"
        self.league = league

    @staticmethod
    def discover_current_league() -> str:
        """Attempt to detect the "Current League" shown on poe.ninja's site.

        This scrapes the public homepage and looks for the "Current Leagues"
        section, returning the first league listed. If detection fails, returns
        a sensible default ('Keepers').
        """
        try:
            r = requests.get("https://poe.ninja/", timeout=10)
            r.raise_for_status()
            html = r.text
            # Try to find a 'Current Leagues' block with a following <ul> of links
            import re

            m = re.search(r"Current Leagues[\s\S]{0,4000}?<ul[^>]*>([\s\S]*?)</ul>", html, re.IGNORECASE)
            if m:
                ul = m.group(1)
                # extract anchor texts
                names = re.findall(r"<a[^>]*>([^<]+)</a>", ul)
                if names:
                    # return the first non-empty cleaned name
                    for n in names:
                        nn = n.strip()
                        if nn:
                            return nn

            # fallback: search for any occurrence of 'Current Leagues' and nearby text
            m2 = re.search(r"Current Leagues[\s\S]{0,200}?(?:<|\:)([A-Za-z0-9 _-]+)", html, re.IGNORECASE)
            if m2:
                return m2.group(1).strip()
        except Exception:
            pass
        return "Keepers"

    def fetch_overview(self, item_type: str = "Currency") -> List[Dict[str, Any]]:
        """Fetch overview data for the given item_type.

        item_type examples: Currency, UniqueWeapon, UniqueArmour, UniqueAccessory,
        UniqueJewels, SkillGem, etc. Returns a list of normalized item dicts with keys:
        - name
        - chaosValue (may be None)
        - sparkline (list of numeric points) or None
        - raw (original API object)
        """
        params = {"league": self.league, "language": "en"}
        # Support a special token format for currency templates such as
        # 'Currency::Fragment' which indicates the currencyoverview endpoint
        # should be used with type=Fragment. The plain 'Currency' token uses
        # the exchange overview endpoint.
        stored_type = item_type
        if isinstance(item_type, str) and item_type.startswith("Currency::"):
            # e.g. 'Currency::Fragment' -> call currencyoverview with type=Fragment
            _, suffix = item_type.split("::", 1)
            params['type'] = suffix
            url = self.CURRENCY_BASE
            stored_type = suffix
        elif item_type == "Currency":
            # generic currency overview (exchange endpoint)
            url = self.EXCHANGE_BASE
            stored_type = 'Currency'
        else:
            params['type'] = item_type
            url = self.BASE

        resp = requests.get(url, params=params, timeout=20)
        resp.raise_for_status()
        data = resp.json()

        # The exchange overview uses 'lines' plus an 'items' mapping. Normalize
        # into the common shape: name, chaosValue, sparkline, raw
        lines = data.get("lines") or []
        items_map = {}
        raw_items = data.get("items") or {}
        if isinstance(raw_items, dict):
            items_map = raw_items
        elif isinstance(raw_items, list):
            for it in raw_items:
                if isinstance(it, dict):
                    key = it.get("id") or it.get("name")
                    if key:
                        items_map[key] = it

        items: List[Dict[str, Any]] = []
        for line in lines:
            if item_type == "Currency":
                # exchange overview line format (example keys): id, primaryValue, sparkline
                lid = line.get("id")
                name = None
                if lid and lid in items_map and isinstance(items_map.get(lid), dict):
                    name = items_map.get(lid).get("name") or items_map.get(lid).get("text")
                if not name and isinstance(lid, str):
                    # fallback: convert slug-like id to a readable name
                    name = lid.replace("-", " ").replace("_", " ").title()
                    if name.lower() == "chaos":
                        name = "Chaos Orb"

                chaos = line.get("primaryValue")
                spark = None
                sp = line.get("sparkline") or {}
                if isinstance(sp, dict):
                    spark = sp.get("data")
                elif isinstance(sp, list):
                    spark = sp

                # icon may be provided on the line or in the items_map
                icon = None
                if isinstance(line, dict):
                    icon = line.get("icon") or line.get("image")
                if not icon and lid and lid in items_map and isinstance(items_map.get(lid), dict):
                    icon = items_map.get(lid).get("icon") or items_map.get(lid).get("image")
                # For BaseType-like endpoints, include the item's level (if present)
                try:
                    itype_norm = (item_type or "").lower()
                    is_base_type = False
                    if "basetype" in itype_norm.replace(" ", "") or "base type" in itype_norm:
                        is_base_type = True
                except Exception:
                    is_base_type = False

                if is_base_type:
                    item_level = None
                    # Check common keys where item level may appear
                    for k in ("itemLevel", "level", "ilvl", "baseItemLevel", "item_level"):
                        try:
                            v = None
                            if isinstance(line, dict):
                                v = line.get(k)
                            if v is None and lid and lid in items_map and isinstance(items_map.get(lid), dict):
                                v = items_map.get(lid).get(k)
                            if v is not None:
                                try:
                                    item_level = int(v)
                                    break
                                except Exception:
                                    # sometimes level may be string with extra text
                                    try:
                                        item_level = int(str(v).strip())
                                        break
                                    except Exception:
                                        continue
                        except Exception:
                            continue
                    try:
                        if item_level is not None and name:
                            name = f"{name}({item_level})"
                    except Exception:
                        pass

                items.append({"name": name, "chaosValue": chaos, "sparkline": spark, "icon": icon, "raw": line, "type": stored_type})
            else:
                # previous normalization for other overview endpoints
                name = (
                    line.get("currencyTypeName")
                    or line.get("name")
                    or line.get("type")
                    or line.get("inventoryId")
                )
                chaos = line.get("chaosValue") or line.get("value") or line.get("chaosEquivalent")
                # Sparkline variations: sometimes it's {'data': [...]}, sometimes a list
                spark = None
                if "sparkline" in line:
                    s = line.get("sparkline")
                    if isinstance(s, dict) and "data" in s:
                        spark = s.get("data")
                    elif isinstance(s, list):
                        spark = s
                elif "sparkLine" in line:
                    s = line.get("sparkLine")
                    if isinstance(s, dict) and "data" in s:
                        spark = s.get("data")
                    elif isinstance(s, list):
                        spark = s

                # try to extract icon if present
                icon = None
                if isinstance(line, dict):
                    icon = line.get("icon") or line.get("image")
                items.append({"name": name, "chaosValue": chaos, "sparkline": spark, "icon": icon, "raw": line, "type": stored_type})

        # persist latest chaos values into DB with a single consistent timestamp
        try:
            db.init_db()
            conn = db.open_conn()
            now = int(time.time())
            for it in items:
                try:
                    if it.get("chaosValue") is not None:
                        # use consistent integer timestamp for the whole snapshot
                        # store under the logical type (e.g. 'Fragment' rather than 'Currency::Fragment')
                        db.insert_price_point(it.get("name"), float(it.get("chaosValue")), now, stored_type)
                    # persist sparkline mapped to daily timestamps so the UI can
                    # later render a full-league chart even if DB snapshots are sparse
                    sp = it.get("sparkline")
                    if sp and isinstance(sp, list):
                        try:
                            day = 24 * 3600
                            n = len(sp)
                            mapped = [(now - (n - 1 - i) * day, float(v)) for i, v in enumerate(sp)]
                            db.save_sparkline(it.get("name"), item_type, mapped)
                        except Exception:
                            pass
                except Exception:
                    # don't let DB errors break fetch; just continue
                    continue
            try:
                conn.close()
            except Exception:
                pass
        except Exception:
            # ignore DB initialization errors for now
            pass

        return items


if __name__ == "__main__":
    # Quick manual test (does a single fetch). Change league/type as needed.
    client = PoeNinjaClient(league="Sanctum")
    try:
        items = client.fetch_overview("Currency")
        print(f"Fetched {len(items)} items. Example:")
        if items:
            print(items[0])
    except Exception as e:
        print("Error fetching from poe.ninja:", e)

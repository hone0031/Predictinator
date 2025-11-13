"""Minimal poe.ninja client used by the CLI.

This implementation focuses on fetching an overview and returning a normalized
list of items with keys: name, chaosValue, sparkline, type, raw.
It deliberately avoids any icon processing.
"""
from typing import List, Dict, Any
import requests
import time


class PoeNinjaClient:
    def __init__(self, league: str | None = None):
        self.league = league or "Keepers"

    def _fetch(self, url: str, params: dict) -> dict:
        r = requests.get(url, params=params, timeout=20)
        r.raise_for_status()
        return r.json()

    def fetch_overview(self, item_type: str = "Currency") -> List[Dict[str, Any]]:
        """Fetch an overview and normalize lines into simple dicts.

        For Currency we use the exchange/overview endpoint; otherwise the
        itemoverview endpoint. This method keeps the normalization simple and
        omits icon handling.
        """
        params = {"league": self.league, "language": "en"}
        if item_type == "Currency":
            url = "https://poe.ninja/poe1/api/economy/exchange/current/overview"
        else:
            url = "https://poe.ninja/api/data/itemoverview"
            params["type"] = item_type

        data = self._fetch(url, params)
        lines = data.get("lines") or []
        items = []
        for line in lines:
            if not isinstance(line, dict):
                continue
            # best-effort normalization
            name = line.get("name") or line.get("currencyTypeName") or line.get("id")
            chaos = line.get("chaosValue") or line.get("primaryValue") or line.get("value")
            spark = None
            if "sparkline" in line:
                s = line.get("sparkline")
                if isinstance(s, dict):
                    spark = s.get("data")
                elif isinstance(s, list):
                    spark = s
            items.append({"name": name, "chaosValue": chaos, "sparkline": spark, "type": item_type, "raw": line})

        # attempt to persist snapshot timestamp conventions are handled in caller
        return items


if __name__ == "__main__":
    c = PoeNinjaClient()
    try:
        out = c.fetch_overview("Currency")
        print("Fetched", len(out))
        if out:
            print(out[0])
    except Exception as e:
        print("Fetch failed:", e)

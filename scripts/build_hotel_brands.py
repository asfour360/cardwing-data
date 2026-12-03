#!/usr/bin/env python3
"""Builds hotels/brands.json (the one file the app reads, 1.6+) from hotels/brands/<program id>.json.

Run after editing any hotels/brands/*.json:  python3 scripts/build_hotel_brands.py
Each source file: {"id", "name", "updated", "source": [official brand/portfolio page URLs],
"brands": [{"name", "nameFR"?, "website"?, "match"?}]}.
`match`: the words a booking uses when the page title has a generic tail ("Element Hotels" -> ["Element"]);
the app matches these (whole words) instead of the name. Official pages only, never Wikipedia.
validate.py fails when hotels/brands.json is not what this script would write.
"""

import glob
import json
import os
import sys

FORMAT = "cardwing-hotel-brands"   # HotelBrands.format (Sources/CardwingCore/TripBookings.swift)


def combined(data_dir):
    programs, updated = [], []
    for path in sorted(glob.glob(os.path.join(data_dir, "hotels", "brands", "*.json"))):
        with open(path, encoding="utf-8") as f:
            src = json.load(f)
        updated.append(src.get("updated", ""))
        brands = [{k: b[k] for k in ("name", "nameFR", "website", "match") if b.get(k)} for b in src.get("brands", [])]
        programs.append({"id": src["id"], "name": src["name"], "brands": brands})
    return {"format": FORMAT, "version": 1, "updated": max(updated, default=""), "programs": programs}


def text(data):
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def main():
    data_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = os.path.join(data_dir, "hotels", "brands.json")
    with open(out, "w", encoding="utf-8") as f:
        f.write(text(combined(data_dir)))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

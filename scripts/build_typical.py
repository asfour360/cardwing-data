#!/usr/bin/env python3
"""Build app/security-typical.json from the samples scripts/sample_waits.py collected.

    python3 scripts/build_typical.py [--samples CSV] [--out app/security-typical.json] [--days]

For each airport, checkpoint, day type and local hour, it takes the general-lane samples and
writes the 25th to 75th percentile, rounded out to 5 minutes (low down, high up; at least 5
apart), for example [10, 20]. A cell with fewer than --min-samples samples (default 6) is null:
the app then shows no typical value for that hour. Nothing is ever filled in by hand.

Day types: wkd (Mon-Fri), sat, sun. With --days (after 8+ weeks of samples), each weekday gets
its own row under "days" instead of sharing wkd.

The hour is local to the airport: the time zones are listed in AIRPORT_TZ below (add a line for a
new airport, or pass --tz CODE=Area/City). Airports or checkpoints not in app/security-waits.json
are left out. Run scripts/validate.py afterwards, then commit the JSON (never the CSV).
"""

import argparse
import csv
import datetime as dt
import json
import math
import os
import sys
from collections import defaultdict
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
DEFAULT_SAMPLES = os.path.expanduser("~/cardwing-wait-samples/samples.csv")

AIRPORT_TZ = {
    "YYZ": "America/Toronto", "YTZ": "America/Toronto", "YHM": "America/Toronto", "YOW": "America/Toronto",
    "YUL": "America/Toronto", "YQB": "America/Toronto", "YHZ": "America/Halifax", "YYT": "America/St_Johns",
    "YWG": "America/Winnipeg", "YQR": "America/Regina", "YXE": "America/Regina", "YYC": "America/Edmonton",
    "YEG": "America/Edmonton", "YVR": "America/Vancouver", "YYJ": "America/Vancouver", "YXX": "America/Vancouver",
    "YLW": "America/Vancouver",
    "SFO": "America/Los_Angeles", "PDX": "America/Los_Angeles", "MSP": "America/Chicago", "DTW": "America/Detroit",
    "BWI": "America/New_York",
}
DAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]   # datetime.weekday() order


def percentile(values, p):
    """Linear interpolation between closest ranks (like numpy's default)."""
    s = sorted(values)
    k = (len(s) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def cell(samples):
    lows = [a for a, _ in samples]
    highs = [b for _, b in samples]
    lo = int(math.floor(percentile(lows, 0.25) / 5) * 5)
    hi = int(math.ceil(percentile(highs, 0.75) / 5) * 5)
    hi = max(hi, lo + 5)
    lo, hi = max(lo, 0), min(hi, 240)
    return [lo, hi] if lo <= hi else None


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build app/security-typical.json from samples.")
    ap.add_argument("--samples", default=DEFAULT_SAMPLES)
    ap.add_argument("--config", default=os.path.join(REPO, "app", "security-waits.json"))
    ap.add_argument("--out", default=os.path.join(REPO, "app", "security-typical.json"))
    ap.add_argument("--min-samples", type=int, default=6)
    ap.add_argument("--days", action="store_true", help="one row per weekday (needs 8+ weeks of samples)")
    ap.add_argument("--tz", action="append", default=[], help="CODE=Area/City for an airport not in AIRPORT_TZ")
    args = ap.parse_args(argv)

    zones = dict(AIRPORT_TZ)
    for item in args.tz:
        code, _, zone = item.partition("=")
        zones[code.upper()] = zone
    config = json.load(open(args.config, encoding="utf-8"))
    keys = {a["code"]: {c["key"] for c in a.get("checkpoints", []) if not c.get("hidden")}
            for a in config.get("airports", []) if isinstance(a, dict) and "code" in a}

    groups = defaultdict(list)   # (airport, checkpoint, daykey, hour) -> [(lo, hi)]
    skipped = defaultdict(int)
    with open(args.samples, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            code, key = row["airport"], row["checkpoint"]
            if row["lane"] != "general":
                continue        # typical values are for the general line only
            if key not in keys.get(code, ()):
                skipped[(code, key)] += 1
                continue
            zone = zones.get(code)
            if not zone:
                skipped[(code, "(no time zone)")] += 1
                continue
            when = dt.datetime.strptime(row["as_of_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
            local = when.astimezone(ZoneInfo(zone))
            wd = local.weekday()
            day = DAY_KEYS[wd] if args.days else ("wkd" if wd < 5 else DAY_KEYS[wd])
            groups[(code, key, day, local.hour)].append((int(row["lo"]), int(row["hi"])))

    airports = {}
    filled = 0
    for (code, key, day, hour), samples in groups.items():
        if len(samples) < args.min_samples:
            continue
        c = cell(samples)
        if c is None:
            continue
        a = airports.setdefault(code, {"tz": zones[code], "checkpoints": {}})
        week = a["checkpoints"].setdefault(key, {})
        target = week.setdefault("days", {}) if args.days else week
        target.setdefault(day, [None] * 24)[hour] = c
        filled += 1

    out = {
        "format": "cardwing-security-typical",
        "version": 1,
        "updated": dt.date.today().isoformat(),
        "note": ("Typical security waits by airport, checkpoint and local hour (app 1.6 and later). Built by scripts/build_typical.py "
                 "from samples taken by scripts/sample_waits.py; never hand-entered. A null cell has too few samples. "
                 "Schema: app/security-typical.schema.json."),
        "airports": {code: airports[code] for code in sorted(airports)},
    }
    text = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
    if len(text.encode("utf-8")) > 200_000:
        print("ERROR: over 200 KB, the app would ignore it. Use fewer airports or wkd/sat/sun rows.", file=sys.stderr)
        return 1
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    print(f"{filled} cells in {len(airports)} airports -> {args.out} ({len(text):,} bytes)")
    for (code, key), n in sorted(skipped.items()):
        print(f"  skipped {n} samples: {code} {key} (not in app/security-waits.json)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

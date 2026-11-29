#!/usr/bin/env python3
"""Build app/security-levels.json ("Usually busy") from TSA's hourly checkpoint throughput.

Runs on the developer's machine only. The app never reads TSA data itself: it downloads the
small JSON this script writes.

    # 1. Get the CSVs (one file per airport, TSA FOIA throughput already turned into CSV):
    python3 scripts/build_levels.py download [--dir ~/cardwing-tsa-throughput] [--airports ATL,DEN,...]
    # 2. Build the table:
    python3 scripts/build_levels.py build [--dir ~/cardwing-tsa-throughput] [--weeks 52] [--out app/security-levels.json]
    # 3. Check it, then commit the JSON (never the CSVs):
    python3 scripts/validate.py
    # Self test on the small committed fixture (real rows, cut down):
    python3 scripts/build_levels.py selftest

Source: TSA FOIA Electronic Reading Room, "TSA Throughput" (hourly passengers screened per
checkpoint, every US airport, published weekly as PDF; US government work, public domain):
https://www.tsa.gov/foia/readingroom . The PDFs are turned into CSV by github.com/mikelor/tsathroughput
(MIT licence): data/processed/tsa/throughput/TsaThroughput.<IATA>.csv, columns
`Date,Hour,<IATA checkpoint name>...`. The hour is the airport's local wall-clock hour (as TSA prints
it). Newer weeks than that repo has must be turned into CSV from TSA's PDFs the same way.

Method (per checkpoint, never across airports, so small and large airports both work):
1. Window: the last --weeks weeks (default 52) up to the newest date in the files.
2. A checkpoint is kept when it is a public passenger checkpoint (names with Employee, FIS, Private,
   Suites, Hotel, Crew, Cargo, Temp, IAF are left out) and it has data on at least half of the days of the
   window's last 8 weeks.
3. Hour-of-week cell (Monday 00:00 ... Sunday 23:00, local): the median passengers screened that hour,
   over the window's dates on which the checkpoint reported (a blank hour on such a date counts as 0).
   A cell with fewer than --min-weeks dates, or a median of 0, has no level ("." = usually closed).
4. Levels from percentiles of that checkpoint's own open cells: below the 40th percentile = quiet (q),
   from the 75th percentile up = busy (b), else moderate (m).

Terminal: taken from the checkpoint's own TSA name only ("JFK Terminal 4 Main" -> "Terminal 4",
"LAS Term 1 - AB" -> "Terminal 1", "MSP T2 CP1" -> "Terminal 2"); else none. Nothing is hand-entered.
"""

import argparse
import datetime as dt
import csv
import json
import math
import os
import re
import statistics
import sys
import tempfile
import urllib.request
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
DEFAULT_DIR = os.path.expanduser("~/cardwing-tsa-throughput")
FIXTURE_DIR = os.path.join(HERE, "fixtures", "tsa-throughput")
RAW_URL = "https://raw.githubusercontent.com/mikelor/tsathroughput/main/data/processed/tsa/throughput/TsaThroughput.{code}.csv"
FORMAT = "cardwing-security-levels"
MAX_BYTES = 300_000          # SecurityLevelTable.maxBytes in the app
HOURS = 168

# Airport -> IANA time zone (the app turns "now" into the airport's local hour with it).
# Cross-checked with the OpenFlights airports.dat tz column on 2026-11-28.
AIRPORT_TZ = {
    "ATL": "America/New_York", "AUS": "America/Chicago", "BNA": "America/Chicago", "BOS": "America/New_York",
    "BUF": "America/New_York", "BWI": "America/New_York", "CHS": "America/New_York", "CLE": "America/New_York",
    "CLT": "America/New_York", "CMH": "America/New_York", "COS": "America/Denver", "CVG": "America/New_York",
    "DAL": "America/Chicago", "DCA": "America/New_York", "DEN": "America/Denver", "DFW": "America/Chicago",
    "DTW": "America/Detroit", "EWR": "America/New_York", "FLL": "America/New_York", "GSP": "America/New_York",
    "HNL": "Pacific/Honolulu", "HOU": "America/Chicago", "IAD": "America/New_York", "IAH": "America/Chicago",
    "JAX": "America/New_York", "JFK": "America/New_York", "LAS": "America/Los_Angeles", "LAX": "America/Los_Angeles",
    "LGA": "America/New_York", "MCO": "America/New_York", "MDW": "America/Chicago", "MIA": "America/New_York",
    "MSP": "America/Chicago", "MSY": "America/Chicago", "OAK": "America/Los_Angeles", "ONT": "America/Los_Angeles",
    "ORD": "America/Chicago", "PDX": "America/Los_Angeles", "PHL": "America/New_York", "PHX": "America/Phoenix",
    "PIT": "America/New_York", "PVD": "America/New_York", "RDU": "America/New_York", "SAN": "America/Los_Angeles",
    "SEA": "America/Los_Angeles", "SFO": "America/Los_Angeles", "SJC": "America/Los_Angeles", "SLC": "America/Denver",
    "SMF": "America/Los_Angeles", "SNA": "America/Los_Angeles", "STL": "America/Chicago", "SYR": "America/New_York",
    "TPA": "America/New_York", "XNA": "America/Chicago",
}
# Not public passenger lines (staff, re-screening of arriving international connections, private suites).
# Capitals only: FIS = Federal Inspection Services, IAF = International Arrivals Facility (re-screening of
# arriving international connections, "PDXFIS", "Terminal 4 FIS CP", "SEA SCP IAF").
EXCLUDE_CASE = re.compile(r"FIS|\bIAF\b")
TERMINAL = [re.compile(r"\bTerm(?:inal)?\.?\s*(\d+(?:\.\d)?)", re.IGNORECASE), re.compile(r"\bT(\d)\b")]


def excluded(name):
    plain = EXCLUDE_CASE.sub("", name)
    return bool(EXCLUDE_CASE.search(name)) or bool(re.search(r"employee|private|suites|hotel|crew|cargo|\btemp\b", plain, re.IGNORECASE))


def terminal_of(name):
    for rx in TERMINAL:
        m = rx.search(name)
        if m:
            return f"Terminal {m.group(1)}"
    return None


def display_name(code, column):
    name = column[len(code) + 1:] if column.startswith(code + " ") else column
    return re.sub(r"\s+", " ", name).strip()


def percentile(values, p):
    s = sorted(values)
    k = (len(s) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def read_csv(path):
    """-> (columns, {date: {hour: [values]}}) with None for blanks."""
    with open(path, newline="", encoding="utf-8") as f:
        rows = csv.reader(f)
        header = next(rows)
        if header[:2] != ["Date", "Hour"]:
            raise ValueError(f"{path}: header must start with Date,Hour")
        data = {}
        for row in rows:
            if len(row) < 2:
                continue
            try:
                day = dt.date.fromisoformat(row[0])
                hour = int(row[1].split(":")[0])
            except ValueError:
                continue
            if not 0 <= hour <= 23:
                continue
            vals = []
            for x in row[2:len(header)]:
                try:
                    v = float(x) if x.strip() else None
                except ValueError:
                    v = None
                vals.append(v if v is None or v >= 0 else None)
            vals += [None] * (len(header) - 2 - len(vals))
            slot = data.setdefault(day, {})
            if hour in slot:   # a repeated hour (DST fall-back or a duplicate row): add them up
                slot[hour] = [None if a is None and b is None else (a or 0) + (b or 0) for a, b in zip(slot[hour], vals)]
            else:
                slot[hour] = vals
        return header[2:], data


def levels_for(column_index, data, start, end, min_weeks):
    """168-char string of q/m/b/. for one checkpoint, or None when it should be left out."""
    days = [d for d in data if start <= d <= end]
    reported = [d for d in days if any((data[d][h][column_index] or 0) > 0 for h in data[d])]
    if not reported:
        return None, 0
    last8 = end - dt.timedelta(weeks=8)
    recent_days = sum(1 for d in days if d > last8)
    recent_rep = sum(1 for d in reported if d > last8)
    if recent_days == 0 or recent_rep * 2 < recent_days:
        return None, len(reported)
    cells = defaultdict(list)
    for d in reported:
        for h in range(24):
            v = data[d].get(h, [None] * (column_index + 1))[column_index]
            cells[d.weekday() * 24 + h].append(v or 0.0)
    medians = [None] * HOURS
    for i in range(HOURS):
        vs = cells.get(i, [])
        if len(vs) >= min_weeks:
            m = statistics.median(vs)
            medians[i] = m if m > 0 else None
    open_cells = [m for m in medians if m is not None]
    if len(open_cells) < 12:
        return None, len(reported)
    quiet_below, busy_from = percentile(open_cells, 0.40), percentile(open_cells, 0.75)
    out = []
    for m in medians:
        if m is None:
            out.append(".")
        elif m >= busy_from:
            out.append("b")
        elif m < quiet_below:
            out.append("q")
        else:
            out.append("m")
    return "".join(out), len(reported)


def build(src_dir, airports, weeks, min_weeks, generated_on, via):
    files = {}
    for code in airports:
        path = os.path.join(src_dir, f"TsaThroughput.{code}.csv")
        if os.path.exists(path):
            files[code] = read_csv(path)
    if not files:
        raise SystemExit(f"No TsaThroughput.<IATA>.csv files in {src_dir}. Run `download` first.")
    end = max(max(d for d in data) for _, data in files.values() if data)
    start = end - dt.timedelta(weeks=weeks) + dt.timedelta(days=1)
    out_airports, report = {}, []
    for code in sorted(files):
        columns, data = files[code]
        cps = []
        for i, column in enumerate(columns):
            if not column.startswith(code + " ") and code not in column:
                continue
            if excluded(column):
                report.append(f"  {code}: left out (not a public line) {column}")
                continue
            week, n = levels_for(i, data, start, end, min_weeks)
            if week is None:
                report.append(f"  {code}: left out (too little recent data, {n} days) {column}")
                continue
            cp = {"key": column, "name": display_name(code, column)}
            t = terminal_of(display_name(code, column))
            if t:
                cp["terminal"] = t
            cp["week"] = week
            cps.append(cp)
        if cps:
            out_airports[code] = {"tz": AIRPORT_TZ[code], "checkpoints": sorted(cps, key=lambda c: c["name"].lower())}
    doc = {
        "format": FORMAT,
        "version": 1,
        "updated": generated_on,
        "note": ("\"Usually busy\" levels by airport, TSA checkpoint and local hour of the week (app 1.6 and later), for "
                 "US airports. A level, never minutes. Built by scripts/build_levels.py from TSA's public hourly checkpoint "
                 "throughput; never hand-entered. week: 168 letters, Monday 00:00 to Sunday 23:00 local time; "
                 "q = quiet, m = moderate, b = busy, . = usually closed or too little data."),
        "generatedFrom": {
            "source": "TSA FOIA Electronic Reading Room, TSA Throughput (hourly passengers screened per checkpoint), "
                      "US government work: https://www.tsa.gov/foia/readingroom",
            "via": via,
            "window": {"from": start.isoformat(), "to": end.isoformat(), "weeks": weeks},
            "generatedOn": generated_on,
            "method": ("Per checkpoint: median passengers per hour-of-week over the window; levels from that checkpoint's own "
                       f"percentiles (quiet < P40, busy >= P75); a cell needs {min_weeks}+ reporting weeks."),
        },
        "airports": out_airports,
    }
    return doc, report


def write(doc, out):
    text = json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
    size = len(text.encode("utf-8"))
    if size > MAX_BYTES:
        raise SystemExit(f"ERROR: {size:,} bytes, over {MAX_BYTES:,}: the app would ignore it. Use fewer airports.")
    with open(out, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    n = sum(len(a["checkpoints"]) for a in doc["airports"].values())
    print(f"{len(doc['airports'])} airports, {n} checkpoints -> {out} ({size:,} bytes)")


def cmd_download(args):
    os.makedirs(args.dir, exist_ok=True)
    for code in args.airports:
        url = RAW_URL.format(code=code)
        path = os.path.join(args.dir, f"TsaThroughput.{code}.csv")
        try:
            with urllib.request.urlopen(url, timeout=60) as r, open(path + ".part", "wb") as f:
                f.write(r.read())
            os.replace(path + ".part", path)
            print(f"{code}: ok")
        except Exception as e:  # noqa: BLE001 (report and go on)
            print(f"{code}: FAILED {e}", file=sys.stderr)
    return 0


def cmd_build(args):
    doc, report = build(args.dir, args.airports, args.weeks, args.min_weeks, args.date, args.via)
    write(doc, args.out)
    for line in report:
        print(line, file=sys.stderr)
    return 0


def cmd_selftest(_args):
    """Build from the committed fixture (real DCA rows, 3 weeks) and check the result."""
    doc, _ = build(FIXTURE_DIR, ["DCA"], weeks=3, min_weeks=3, generated_on="2026-11-28", via="fixture")
    cps = doc["airports"]["DCA"]["checkpoints"]
    assert [c["key"] for c in cps] == ["DCA Concourse A", "DCA North Checkpoint", "DCA South Checkpoint"], cps
    for c in cps:
        assert len(c["week"]) == HOURS and set(c["week"]) <= set("qmb."), c
        assert "b" in c["week"] and "q" in c["week"], c
        assert c["week"][2] == ".", "02:00 Monday is closed at DCA"
    assert terminal_of("Terminal 4 Main") == "Terminal 4" and terminal_of("T2 CP1") == "Terminal 2"
    assert terminal_of("Term 1 - AB") == "Terminal 1" and terminal_of("T South Checkpoint") is None
    assert excluded("SFO Employee Security Checkpoint F") and excluded("PDX PDXFIS") and excluded("JFK Terminal 4 FIS CP") and excluded("SEA SCP IAF")
    assert not excluded("DEN A Bridge") and not excluded("LAX Terminal 5 - Passenger")
    with tempfile.TemporaryDirectory() as tmp:
        write(doc, os.path.join(tmp, "out.json"))
    print("selftest OK")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("download", "build", "selftest"):
        p = sub.add_parser(name)
        p.add_argument("--dir", default=DEFAULT_DIR, help="folder of TsaThroughput.<IATA>.csv files (never in the repo)")
        p.add_argument("--airports", default=",".join(sorted(AIRPORT_TZ)), help="comma-separated IATA codes")
        p.add_argument("--weeks", type=int, default=52)
        p.add_argument("--min-weeks", type=int, default=8)
        p.add_argument("--out", default=os.path.join(REPO, "app", "security-levels.json"))
        p.add_argument("--date", default=dt.date.today().isoformat(), help="the `updated` date")
        p.add_argument("--via", default="github.com/mikelor/tsathroughput (MIT licence), data/processed/tsa/throughput")
    args = ap.parse_args(argv)
    if hasattr(args, "airports"):
        args.airports = [c.strip().upper() for c in args.airports.split(",") if c.strip()]
        unknown = [c for c in args.airports if c not in AIRPORT_TZ]
        if unknown:
            raise SystemExit(f"No time zone for {', '.join(unknown)}: add it to AIRPORT_TZ.")
    return {"download": cmd_download, "build": cmd_build, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())

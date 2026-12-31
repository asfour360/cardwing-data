#!/usr/bin/env python3
"""How often each U.S. domestic flight lands 15 minutes late or more, for the Worker's "15+ min late" row.

Source: U.S. Bureau of Transportation Statistics, Marketing Carrier On-Time Performance (public domain):
https://transtats.bts.gov/PREZIP/ . Download the newest 3 months' zips by hand, then:

    python3 scripts/build_flight_history.py aug.zip sep.zip oct.zip

Writes flights/late/<airline>.txt: "# 2026-08 2026-10", then "1234 ATLLAX 12 40" (12 of 40 flights late).
A cancelled or diverted flight is not counted. Fewer than 10 flights: left out. Needs only Python 3.
"""
import collections, csv, io, pathlib, sys, zipfile

OUT = pathlib.Path(__file__).resolve().parent.parent / "flights" / "late"

def main(paths):
    late, all_, months = collections.Counter(), collections.Counter(), set()
    for path in paths:
        with zipfile.ZipFile(path) as z:
            name = next(n for n in z.namelist() if n.endswith(".csv"))
            for r in csv.DictReader(io.TextIOWrapper(z.open(name), "latin-1")):
                months.add(f"{r['Year']}-{int(r['Month']):02d}")
                if r["Cancelled"] != "0.00" or r["Diverted"] != "0.00" or r["ArrDel15"] == "":
                    continue
                number = r["Flight_Number_Marketing_Airline"].lstrip("0")
                key = (r["Marketing_Airline_Network"], int(number), r["Origin"] + r["Dest"])
                all_[key] += 1
                late[key] += r["ArrDel15"] == "1.00"
    OUT.mkdir(parents=True, exist_ok=True)
    head = f"# {min(months)} {max(months)}\n"
    files = collections.defaultdict(list)
    for (airline, number, route), n in sorted(all_.items()):
        if n >= 10:
            files[airline].append(f"{number} {route} {late[(airline, number, route)]} {n}\n")
    for airline, lines in files.items():
        (OUT / f"{airline}.txt").write_text(head + "".join(lines))
        print(airline, len(lines), "flights", (OUT / f"{airline}.txt").stat().st_size // 1024, "KB")
    print(head.strip(), sum(all_.values()), "flights counted,", round(100 * sum(late.values()) / sum(all_.values()), 1), "% late")

if __name__ == "__main__":
    main(sys.argv[1:]) if len(sys.argv) > 1 else sys.exit(__doc__)

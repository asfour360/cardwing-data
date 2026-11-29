#!/usr/bin/env python3
"""Collect security wait samples on the developer's Mac, to build app/security-typical.json.

Run it every 10 minutes for 3-4 weeks (then about 1 week each quarter). It reads the same pages
as the app (app/security-waits.json: switches, airports, URL templates, parser kinds), with the
same readers ported to Python, and appends one CSV row per checkpoint lane. The CSV is NOT
committed: it stays on the Mac. When enough samples exist, run scripts/build_typical.py.

    python3 scripts/sample_waits.py once                 # one pass (for launchd)
    python3 scripts/sample_waits.py loop --every 600     # keep going in a Terminal window
    python3 scripts/sample_waits.py selftest DIR         # check the readers on saved pages
    python3 scripts/sample_waits.py launchd              # print a launchd plist to copy

Options: --config PATH (default app/security-waits.json next to this script), --out CSV
(default ~/cardwing-wait-samples/samples.csv). Python 3.9+ standard library only.

Load: one plain GET per enabled airport per pass (25 today), 1 second apart, the same Safari
user agent as the app. No keys, no logins. A page that fails, is blocked or has changed is
skipped for that pass and reported on stderr. A copy whose own stamp is older than the
config's staleAfterSeconds (BWI's home page often is) is not recorded: old values would make
the typical table wrong.

CSV columns: as_of_utc (the page's own stamp, else fetch time minus the HTTP Age), airport,
checkpoint, lane, lo, hi, source_updated_utc
(lo/hi in minutes: a range "5-10" is 5,10; "Less than 5" is 0,5; "8 mins" is 8,8; closed and
not-available rows are not written).
"""

import argparse
import csv
import datetime as dt
import html as htmllib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CONFIG = os.path.join(os.path.dirname(HERE), "app", "security-waits.json")
DEFAULT_OUT = os.path.expanduser("~/cardwing-wait-samples/samples.csv")
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")
# RemoteURLPolicy.securityWaitDomains in the app: never fetch anything else.
ALLOWED = ("catsa-acsta.gc.ca", "flysfo.com", "mspairport.com", "metroairport.com", "flypdx.com", "bwiairport.com",
           "phl.org", "flyreagan.com", "flydulles.com", "clevelandairport.com", "flyjacksonville.com")
MAX_BYTES = 1_500_000
MAX_MINUTES = 240
COLUMNS = ["as_of_utc", "airport", "checkpoint", "lane", "lo", "hi", "source_updated_utc"]


class Blocked(Exception):
    pass


class StructureChanged(Exception):
    pass


# ---------------------------------------------------------------------------------------------
# Values (WaitValue.parse in SecurityWaits.swift)
# ---------------------------------------------------------------------------------------------

def parse_value(raw):
    """('range', lo, hi) | ('upTo', n) | ('minutes', n) | ('closed',) | ('unavailable',) | None."""
    t = raw.replace(" ", " ").replace(" ", " ")
    for d in ("–", "—", "−"):
        t = t.replace(d, "-")
    t = " ".join(t.lower().split())
    if not t:
        return None
    for w in ("not available", "non disponible", "unavailable", "n/a", "no data", "indisponible"):
        if t == w or t.startswith(w):
            return ("unavailable",)
    if t in ("closed", "fermé", "ferme") or t.startswith("closed"):
        return ("closed",)
    for unit in (" minutes", " minute", " mins", " min", "minutes", "minute", "mins", "min", " m", "m"):
        if t.endswith(unit):
            t = t[: -len(unit)].strip()
            break

    def number(s):
        s = s.strip()
        if not s or not all(c.isdigit() or c == "-" for c in s) or not s.isascii():
            return None
        try:
            return int(s)
        except ValueError:
            return None

    def ok(n):
        return 0 <= n <= MAX_MINUTES

    for prefix in ("less than ", "under ", "moins de ", "< ", "<"):
        if t.startswith(prefix):
            n = number(t[len(prefix):])
            return ("upTo", n) if n is not None and ok(n) else None
    n = number(t)
    if n is not None:
        return ("minutes", n) if ok(n) else None
    if not t.startswith("-") and "-" in t:
        a, b = t.split("-", 1)
        lo, hi = number(a), number(b)
        if lo is not None and hi is not None:
            return ("range", lo, hi) if ok(lo) and ok(hi) and lo <= hi else None
    return None


def bounds(v):
    """(lo, hi) minutes for a value with a time, else None."""
    if v[0] == "range":
        return v[1], v[2]
    if v[0] == "upTo":
        return 0, v[1]
    if v[0] == "minutes":
        return v[1], v[1]
    return None


# ---------------------------------------------------------------------------------------------
# Readers (SecurityWaitParsers.swift)
# ---------------------------------------------------------------------------------------------

def text_of(fragment):
    plain = htmllib.unescape(re.sub(r"<[^>]+>", " ", fragment)).replace(" ", " ")
    return " ".join(plain.split())


def check_blocked(body):
    head = body[:64000].lower()
    for mark in ("cf-chl", "<title>just a moment", "<title>access denied", "cf-mitigated", "challenge-platform"):
        if mark in head:
            raise Blocked(mark)


def add(rows, key, lane, value_text):
    key = key.strip()
    v = parse_value(value_text)
    if not key or v is None:
        return
    for r in rows:
        if r[0] == key:
            r[1].setdefault(lane, v)
            return
    rows.append((key, {lane: v}))


def elements(tag, html):
    return [(m.group(1), m.group(2)) for m in re.finditer(r"<%s(?=[\s>])([^>]*)>(.*?)</%s>" % (tag, tag), html, re.S | re.I)]


def parse_catsa(body, now):
    i = body.find('id="block-catsawaittimes"')
    if i < 0:
        raise StructureChanged("no block")
    m = re.search(r"<tbody.*?</tbody>", body[i:], re.S)
    if not m:
        raise StructureChanged("no tbody")
    rows, count = [], 0
    for _, tr in elements("tr", m.group(0)):
        cells = elements("td", tr)
        name = next((c for a, c in cells if "views-field-field-wt-checkpoint-name" in a), None)
        wait = next((c for a, c in cells if "views-field-field-wait-time-seconds" in a), None)
        if name is None or wait is None:
            continue
        count += 1
        add(rows, text_of(name), "general", text_of(wait))
    if not count:
        raise StructureChanged("0 rows")
    return rows, None


def lane_for_header(h):
    h = h.lower()
    if "precheck" in h or "pre check" in h or "tsa pre" in h:
        return "precheck"
    if "clear" in h:
        return "clear"
    if "priority" in h:
        return "priority"
    if "general" in h or "standard" in h:
        return "general"
    return None


def recent_date(month, day, hour, minute, zone, now):
    tz = ZoneInfo(zone)
    local_now = now.astimezone(tz)
    for year in (local_now.year, local_now.year - 1):
        try:
            d = dt.datetime(year, month, day, hour, minute, tzinfo=tz)
        except ValueError:
            continue
        if d <= now + dt.timedelta(minutes=10):
            return d
    return None


def recent_time(hour, minute, zone, now):
    tz = ZoneInfo(zone)
    local_now = now.astimezone(tz)
    d = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return d if d <= now + dt.timedelta(minutes=10) else d - dt.timedelta(days=1)


def clock(text):
    m = re.fullmatch(r"(\d{1,2}):(\d{2})(am|pm)", text.lower().replace(".", "").replace(" ", ""))
    if not m or not 1 <= int(m.group(1)) <= 12:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if m.group(3) == "am":
        return (0 if h == 12 else h), mi
    return (12 if h == 12 else h + 12), mi


MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def parse_sfo(body, now):
    i = body.find("flysfo-checkpoints-table")
    j = body.find("</table>", i) if i >= 0 else -1
    if i < 0 or j < 0:
        raise StructureChanged("no table")
    table = body[i:j]
    headers = [lane_for_header(text_of(c)) for _, c in elements("th", table)]
    if len(headers) < 2 or "general" not in headers:
        raise StructureChanged("headers")
    m = re.search(r"<tbody.*?</tbody>", table, re.S)
    rows, count = [], 0
    for _, tr in elements("tr", m.group(0) if m else table):
        cells = [text_of(c) for _, c in elements("td", tr)]
        if len(cells) != len(headers) or not cells[0]:
            continue
        count += 1
        for k in range(1, len(headers)):
            if headers[k]:
                add(rows, cells[0], headers[k], cells[k])
    if not count:
        raise StructureChanged("0 rows")
    stamp = None
    s = re.search(r'flysfo-checkpoints-updated[^>]*>(.*?)</div>', body[j:j + 600], re.S)
    if s:
        t = text_of(s.group(1))
        mm = re.search(r":\s*([A-Za-z]{3})[a-z]*\s+(\d{1,2})\s+at\s+(.+)$", t)
        if mm and mm.group(1).lower() in MONTHS and clock(mm.group(3)):
            h, mi = clock(mm.group(3))
            stamp = recent_date(MONTHS.index(mm.group(1).lower()) + 1, int(mm.group(2)), h, mi, "America/Los_Angeles", now)
    return rows, stamp


def parse_msp(body, now):
    starts = [m.start() for m in re.finditer(r'<div class="security-wait-time(?: |")', body)]
    if not starts:
        raise StructureChanged("no blocks")
    st = body.find("security-wait-times-block__timestamp")
    st_tag = body.rfind("<", 0, st) if st >= 0 else -1
    rows, count = [], 0

    def field(marker, block):
        i = block.find(marker)
        if i < 0:
            return None
        gt = block.find(">", i)
        rest = block[gt + 1:]
        stops = [x for x in (rest.find('class="security-wait-time'), rest.find('class="centering')) if x >= 0]
        stop = min(stops) if stops else len(rest)
        cut = rest.rfind("<", 0, stop)
        t = text_of(rest[: cut if cut >= 0 else stop])
        return t or None

    for n, s in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else (max(st_tag, s) if st_tag >= 0 else len(body))
        block = body[s:end]
        name = field('security-wait-time__checkpoint-name"', block)
        tm = field('security-wait-time__time"', block)
        if not name or not tm:
            continue
        msg = (field('security-wait-time__message"', block) or "").lower()
        count += 1
        add(rows, name, "precheck" if "precheck" in msg else "clear" if "clear" in msg else "general", tm)
    if not count:
        raise StructureChanged("0 rows")
    stamp = None
    if st >= 0:
        m = re.search(r">\s*Updated\s+(\d{1,2})/(\d{1,2})/(\d{4})\s+([^<]+?)\s*<", body[st:st + 300])
        if m and clock(m.group(4)):
            h, mi = clock(m.group(4))
            stamp = dt.datetime(int(m.group(3)), int(m.group(1)), int(m.group(2)), h, mi, tzinfo=ZoneInfo("America/Chicago"))
    return rows, stamp


def parse_dtw(body, now):
    try:
        data = json.loads(body)
    except ValueError:
        raise StructureChanged("not JSON")
    if not isinstance(data, list) or not data:
        raise StructureChanged("empty")
    rows = []
    for r in data:
        if isinstance(r, dict) and isinstance(r.get("Name"), str) and isinstance(r.get("WaitTime"), (int, str)) \
                and not isinstance(r.get("WaitTime"), bool):
            add(rows, r["Name"], "general", str(r["WaitTime"]))
    return rows, None


def parse_pdx(body, now):
    try:
        data = json.loads(body)
    except ValueError:
        raise StructureChanged("not JSON")
    counters = data.get("WaitTimes") if isinstance(data, dict) else None
    if not isinstance(counters, list) or not counters:
        raise StructureChanged("empty")
    rows, count = [], 0
    for c in counters:
        name = c.get("CounterName") if isinstance(c, dict) else None
        if not isinstance(name, str):
            continue
        low = name.lower()
        if low.endswith("general"):
            lane, cut = "general", 7
        elif low.endswith("precheck"):
            lane, cut = "precheck", 8
        else:
            continue
        cp = name[:-cut]
        if not cp:
            continue
        count += 1
        closed = data.get(cp + "CheckpointClosed") is True
        add(rows, cp, lane, "Closed" if closed else str(c.get("DisplayText", "")))
    if not count:
        raise StructureChanged("0 rows")
    return rows, None


BWI_LANES = {"general": "general", "priority": "priority", "tsa_pre": "precheck", "clear": "clear"}


def parse_bwi(body, now):
    i = body.find('<table class="hud_security_table')
    j = body.find("</table>", i) if i >= 0 else -1
    if i < 0 or j < 0:
        raise StructureChanged("no table")
    rows, count = [], 0
    for attrs, inner in elements("td", body[i:j]):
        m = re.search(r"js-security-([^\"\s]+)", attrs)
        if not m or "-" not in m.group(1):
            continue
        row, lane = m.group(1).split("-", 1)
        if not row or lane not in BWI_LANES:
            continue
        count += 1
        add(rows, row.upper(), BWI_LANES[lane], text_of(inner))
    if not count:
        raise StructureChanged("0 rows")
    stamp = None
    k = body.rfind('class="js-security-update">', 0, i)
    if k >= 0:
        c = clock(body[k + len('class="js-security-update">'):].split("<", 1)[0])
        if c:
            stamp = recent_time(c[0], c[1], "America/New_York", now)
    return rows, stamp


def us_value(raw):
    """WaitPage.usValue: "No wait" is 0 minutes, "Opens 4am" is closed, else parse_value."""
    t = " ".join(raw.split()).lower()
    if t == "no wait":
        return ("minutes", 0)
    if t.startswith("opens") or t.startswith("open at"):
        return ("closed",)
    return parse_value(raw)


def add_value(rows, key, lane, v):
    key = key.strip()
    if not key or v is None:
        return
    for r in rows:
        if r[0] == key:
            r[1].setdefault(lane, v)
            return
    rows.append((key, {lane: v}))


def _num(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def parse_phl(body, now):
    try:
        data = json.loads(body)
    except ValueError:
        raise StructureChanged("not JSON")
    content = data.get("content") if isinstance(data, dict) else None
    rows_in = content.get("rows") if isinstance(content, dict) else None
    if not isinstance(rows_in, list):
        raise StructureChanged("no rows")
    names = ["".join(c for c in str((c or {}).get("name", "")).lower() if c.isalpha()) for c in content.get("columns") or []
             if isinstance(c, dict)]
    zi = names.index("zoneid") if "zoneid" in names else 0
    wi = names.index("waittime") if "waittime" in names else 1
    ri = names.index("waittimerange") if "waittimerange" in names else 2
    rows, count = [], 0
    for r in rows_in:
        if not isinstance(r, list) or zi >= len(r):
            continue
        z = _num(r[zi])
        if z is None or z < 0 or z != int(z):
            continue
        count += 1
        rng = r[ri] if ri < len(r) and isinstance(r[ri], dict) else {}
        w = r[wi] if wi < len(r) else None
        lo, hi = _num(rng.get("lower_bound")), _num(rng.get("upper_bound"))
        if lo is not None and hi is not None:
            v = None
            if 0 <= lo <= hi <= MAX_MINUTES:
                l, h = int(lo // 1), -int(-hi // 1)
                v = ("minutes", h) if l == h else ("range", l, h)
        elif _num(w) is not None:
            v = ("minutes", -int(-w // 1)) if 0 <= w <= MAX_MINUTES else None
        elif isinstance(w, str):
            v = us_value(w)
        else:
            v = ("unavailable",)
        add_value(rows, str(int(z)), "general", v)
    if not count:
        raise StructureChanged("0 rows")
    return rows, None


def _flag(x):
    if isinstance(x, bool):
        return x
    if _num(x) is not None:
        return True if x == 1 else False if x == 0 else None
    if isinstance(x, str):
        t = x.strip().lower()
        return True if t in ("1", "true", "yes") else False if t in ("0", "false", "no", "") else None
    return None


def _text(x):
    if isinstance(x, str):
        return x
    if isinstance(x, bool):
        return "true" if x else "false"
    if _num(x) is not None:
        return str(int(x)) if x == int(x) else str(x)
    return None


def parse_mwaa(body, now):
    try:
        data = json.loads(body)
    except ValueError:
        raise StructureChanged("not JSON")
    res = (data.get("response") or {}).get("res") if isinstance(data, dict) and isinstance(data.get("response"), dict) else None
    if isinstance(res, dict):
        items = [res[k] for k in sorted(res)]
    elif isinstance(res, list):
        items = res
    else:
        raise StructureChanged("no res")
    rows = []
    for r in items:
        if not isinstance(r, dict):
            continue
        key = text_of(_text(r.get("location")) or "")
        if len(key) > 80 or not any(c.isalnum() for c in key):
            continue
        if _flag(r.get("isDisabled")) is True:
            add_value(rows, key, "general", ("closed",))
        elif _text(r.get("waittime")) is not None:
            add_value(rows, key, "general", us_value(_text(r["waittime"])))
        if _flag(r.get("pre_disabled")) is not True and _text(r.get("pre")) is not None:
            add_value(rows, key, "precheck", us_value(_text(r["pre"])))
    return rows, None


LEVELS = {"low": "low", "short": "low", "med": "medium", "medium": "medium", "moderate": "medium", "high": "high", "long": "high"}


def parse_cle(body, now):
    try:
        data = json.loads(body)
    except ValueError:
        raise StructureChanged("not JSON")
    fields = None
    for e in data if isinstance(data, list) else [data]:
        f = e.get("field_json") if isinstance(e, dict) else None
        if isinstance(f, str):
            try:
                f = json.loads(f)
            except ValueError:
                f = None
        if isinstance(f, dict):
            fields = f
            break
    if fields is None:
        raise StructureChanged("no field_json")
    rows, count = [], 0
    for k in sorted(fields):
        if k.lower().endswith("pre") or not isinstance(fields[k], str):
            continue
        count += 1
        t = fields[k].strip().lower()
        add_value(rows, k, "general", ("level", LEVELS[t]) if t in LEVELS else parse_value(fields[k]))
        pre = _flag(fields.get(k + "pre"))
        if pre is not None:
            add_value(rows, k, "precheck", ("open",) if pre else ("closed",))
    if not count:
        raise StructureChanged("0 rows")
    return rows, None


def parse_jax(body, now):
    i = body.find('class="checkpoint-container"')
    if i < 0:
        raise StructureChanged("no container")
    block = body[i + len('class="checkpoint-container"'):][:20000]
    m = re.search(r'<span class="checkpoint">(.*?)</span>', block, re.S)
    key = (text_of(m.group(1)) if m else "") or "Checkpoint"
    rows, count = [], 0
    parts = block.split('<div class="label')[1:]
    for part in parts:
        gt, close = part.find(">"), part.find("</div>")
        if gt < 0 or close < 0:
            break
        lane = lane_for_header(text_of(part[gt + 1:close]))
        v = re.search(r'<span class="bold[^>]*>(.*?)</span>', part[close:], re.S)
        if not v or lane is None:
            continue
        count += 1
        add_value(rows, key, lane, us_value(text_of(v.group(1))))
    if not count:
        raise StructureChanged("0 rows")
    stamp = None
    m = re.search(r"<h6>\s*as of (\d{1,2})/(\d{1,2})/(\d{4}) (\d{1,2}):(\d{2})(?::\d{2})?\s*([AaPp][Mm])", block)
    if m:
        h = int(m.group(4)) % 12 + (12 if m.group(6).lower() == "pm" else 0)
        stamp = dt.datetime(int(m.group(3)), int(m.group(1)), int(m.group(2)), h, int(m.group(5)), tzinfo=ZoneInfo("America/New_York"))
    return rows, stamp


PARSERS = {"catsaTable": parse_catsa, "sfoTable": parse_sfo, "mspBlocks": parse_msp,
           "dtwJSON": parse_dtw, "pdxJSON": parse_pdx, "bwiTable": parse_bwi,
           "phlJSON": parse_phl, "mwaaJSON": parse_mwaa, "cleLevels": parse_cle, "jaxHTML": parse_jax}


def map_feed(rows, feed_keys):
    """SecurityWaitConfig.Airport.mapFeed: feed row -> checkpoint (and lane); unlisted rows dropped."""
    if not feed_keys:
        return rows
    out = []
    for key, lanes in rows:
        t = feed_keys.get(key)
        if not isinstance(t, dict) or not isinstance(t.get("checkpoint"), str):
            continue
        if t.get("lane"):
            v = lanes.get("general") or next(iter(lanes.values()), None)
            lanes = {t["lane"]: v} if v is not None else {}
        if lanes:
            for k, l in lanes.items():
                add_value(out, t["checkpoint"].strip(), k, l)
    return out


def parse(kind, body, now):
    check_blocked(body)
    return PARSERS[kind](body, now)


# ---------------------------------------------------------------------------------------------
# Config and fetching
# ---------------------------------------------------------------------------------------------

def host_ok(url):
    m = re.match(r"https://([^/:?#]+)(/|$)", url)
    if not m:
        return False
    host = m.group(1).lower()
    return any(host == d or host.endswith("." + d) for d in ALLOWED)


def targets(config):
    """[(airport, kind, url, feedKeys)] for everything the app would fetch now."""
    if config.get("format") != "cardwing-security-waits" or config.get("enabled") is not True:
        return []
    countries = config.get("countries") or {}
    sources = config.get("sources") or {}
    out = []
    for a in config.get("airports") or []:
        src = sources.get(a.get("source"))
        if not src or src.get("enabled") is False or countries.get(a.get("country")) is not True:
            continue
        if src.get("kind") not in PARSERS:
            continue
        url = src.get("urlTemplate", "")
        if "{slug}" in url:
            slug = a.get("slug") or ""
            if not re.fullmatch(r"[a-z0-9-]{1,100}", slug):
                continue
            url = url.replace("{slug}", slug)
        if host_ok(url):
            out.append((a["code"], src["kind"], url, a.get("feedKeys") or {}))
    return out


class SameHostRedirects(urllib.request.HTTPRedirectHandler):
    """Refuse a redirect before it is followed unless it stays on the same, allowed host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old_host = urllib.parse.urlsplit(req.full_url).hostname
        new_host = urllib.parse.urlsplit(newurl).hostname
        if not new_host or new_host != old_host or not host_ok(newurl):
            raise urllib.error.HTTPError(newurl, code, f"redirect to another host refused: {newurl}", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


OPENER = urllib.request.build_opener(SameHostRedirects)


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
                                               "Accept-Language": "en-US,en;q=0.9", "Cache-Control": "no-cache"})
    with OPENER.open(req, timeout=15) as r:
        final = r.geturl()
        if not host_ok(final):
            raise urllib.error.URLError(f"redirected off the allowed sites: {final}")
        body = r.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise urllib.error.URLError("over 1.5 MB")
        age = r.headers.get("Age")
        return body.decode("utf-8", "replace"), int(age) if age and age.strip().isdigit() else 0


def one_pass(config, out_path, pause=1.0):
    stale_after = config.get("staleAfterSeconds", 900)
    stale_after = stale_after if isinstance(stale_after, int) else 900
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    new_file = not os.path.exists(out_path)
    written = 0
    with open(out_path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(COLUMNS)
        for n, (code, kind, url, feed_keys) in enumerate(targets(config)):
            if n:
                time.sleep(pause)
            now = dt.datetime.now(dt.timezone.utc)
            try:
                body, age = fetch(url)
                rows, stamp = parse(kind, body, now)
                rows = map_feed(rows, feed_keys)
            except (Blocked, StructureChanged) as e:
                print(f"{code}: {type(e).__name__} ({e})", file=sys.stderr)
                continue
            except Exception as e:      # network, HTTP error, timeout
                print(f"{code}: fetch failed ({e})", file=sys.stderr)
                continue
            as_of = stamp or (now - dt.timedelta(seconds=age))
            if (now - as_of).total_seconds() > stale_after:
                print(f"{code}: copy is {(now - as_of).total_seconds() / 60:.0f} min old, skipped", file=sys.stderr)
                continue
            for key, lanes in rows:
                for lane, v in lanes.items():
                    b = bounds(v)
                    if b is None:
                        continue
                    w.writerow([as_of.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), code, key, lane, b[0], b[1],
                                stamp.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if stamp else ""])
                    written += 1
    return written


# ---------------------------------------------------------------------------------------------
# Self-test on saved pages (cardwing app repo: Tests/CardwingCoreTests/Fixtures/SecurityWaits)
# ---------------------------------------------------------------------------------------------

def selftest(directory):
    failures = 0
    catsa = json.load(open(os.path.join(directory, "catsa", "parsed-expected.json"), encoding="utf-8"))
    now = dt.datetime(2026, 11, 28, 20, 28, 43, tzinfo=dt.timezone.utc)
    for name, rows in catsa["airports"].items():
        got, _ = parse("catsaTable", open(os.path.join(directory, "catsa", name + ".html"), encoding="utf-8").read(), now)
        want = [(r["checkpoint"], {"general": parse_value(r["wait"])}) for r in rows]
        if got != want:
            failures += 1
            print(f"FAIL catsa {name}: {got} != {want}")
    us = json.load(open(os.path.join(directory, "us", "parsed-expected.json"), encoding="utf-8"))

    def page(f):
        return open(os.path.join(directory, "us", f), encoding="utf-8").read()

    checks = []
    got, stamp = parse("sfoTable", page("SFO.html"), now)
    checks.append(("SFO", got, [(r["checkpoint"], {"general": parse_value(r["general"]), "precheck": parse_value(r["precheck"])}) for r in us["SFO"]]))
    checks.append(("SFO stamp", stamp and stamp.astimezone(dt.timezone.utc).isoformat(), "2026-11-28T20:21:00+00:00"))
    got, stamp = parse("mspBlocks", page("MSP.html"), now)
    checks.append(("MSP", got, [(r["checkpoint"], {("precheck" if "PreCheck" in r["lane"] else "general"): parse_value(r["time"])}) for r in us["MSP"]["rows"]]))
    checks.append(("MSP stamp", stamp and stamp.astimezone(dt.timezone.utc).isoformat(), "2026-11-28T20:20:00+00:00"))
    got, _ = parse("dtwJSON", page("DTW.json"), now)
    checks.append(("DTW", got, [(r["Name"], {"general": ("minutes", r["WaitTime"])}) for r in us["DTW"]]))
    got, _ = parse("pdxJSON", page("PDX.json"), now)
    checks.append(("PDX", got, [(k, {"general": parse_value(us["PDX"][k + "General"]), "precheck": parse_value(us["PDX"][k + "Precheck"])}) for k in ("North", "South")]))
    got, stamp = parse("bwiTable", page("BWI.html"), now)
    want = {}
    for r in us["BWI"]:
        want.setdefault(r["row"].upper(), {})[BWI_LANES[r["lane"]]] = parse_value(r["value"])
    checks.append(("BWI", got, list(want.items())))
    checks.append(("BWI stamp", stamp and stamp.astimezone(dt.timezone.utc).isoformat(), "2026-11-28T06:36:00+00:00"))
    # The US feeds added later (us-new: night copies plus SYNTHETIC daytime pages), the same
    # results as SecurityWaitUSFeedParserTests.
    nd = os.path.join(directory, "us-new")
    if os.path.isdir(nd):
        def new(f):
            return open(os.path.join(nd, f), encoding="utf-8").read()
        n2 = dt.datetime(2026, 11, 29, 4, 5, tzinfo=dt.timezone.utc)
        got, _ = parse("phlJSON", new("PHL-synthetic-open.json"), n2)
        checks.append(("PHL synthetic", dict(got).get("3971"), {"general": ("range", 10, 18)}))
        checks.append(("PHL synthetic 4126", dict(got).get("4126"), {"general": ("range", 2, 5)}))
        checks.append(("PHL synthetic 4377", dict(got).get("4377"), {"general": ("minutes", 23)}))
        checks.append(("PHL synthetic 4386", dict(got).get("4386"), {"general": ("unavailable",)}))
        checks.append(("PHL mapped", map_feed(got, {"3971": {"checkpoint": "D/E", "lane": "general"},
                                                    "4126": {"checkpoint": "D/E", "lane": "precheck"}}),
                       [("D/E", {"general": ("range", 10, 18), "precheck": ("range", 2, 5)})]))
        got, _ = parse("phlJSON", new("PHL.json"), n2)
        checks.append(("PHL night", len(got), 23))
        got, _ = parse("mwaaJSON", new("DCA.json"), n2)
        checks.append(("DCA night", got, [("Terminal 1", {"general": ("closed",)}),
                                          ("Terminal 2 South", {"general": ("closed",), "precheck": ("closed",)}),
                                          ("Terminal 2 North", {"general": ("closed",), "precheck": ("closed",)})]))
        checks.append(("IAD night", parse("mwaaJSON", new("IAD.json"), n2)[0], []))
        got, _ = parse("mwaaJSON", new("DCA-synthetic-open.json"), n2)
        checks.append(("DCA synthetic", got, [("Terminal 1", {"general": ("minutes", 12)}),
                                              ("Terminal 2 South", {"general": ("minutes", 25), "precheck": ("minutes", 6)}),
                                              ("Terminal 2 North", {"general": ("closed",), "precheck": ("closed",)})]))
        got, _ = parse("mwaaJSON", new("IAD-synthetic-open.json"), n2)
        checks.append(("IAD synthetic", got, [("East Security", {"general": ("minutes", 18), "precheck": ("minutes", 4)}),
                                              ("West Security", {"general": ("minutes", 0)})]))
        got, _ = parse("cleLevels", new("CLE.json"), n2)
        checks.append(("CLE night", got, [("a", {"general": ("level", "low"), "precheck": ("closed",)}),
                                          ("b", {"general": ("level", "low"), "precheck": ("open",)}),
                                          ("c", {"general": ("level", "low"), "precheck": ("closed",)})]))
        got, _ = parse("cleLevels", new("CLE-synthetic-open.json"), n2)
        checks.append(("CLE synthetic", got, [("a", {"general": ("level", "medium"), "precheck": ("open",)}),
                                              ("b", {"general": ("level", "high"), "precheck": ("closed",)}),
                                              ("c", {"general": ("closed",), "precheck": ("closed",)})]))
        got, stamp = parse("jaxHTML", new("JAX.html"), n2)
        checks.append(("JAX night", got, [("Checkpoint", {"general": ("minutes", 0), "precheck": ("minutes", 0)})]))
        checks.append(("JAX stamp", stamp and stamp.astimezone(dt.timezone.utc).isoformat(), "2026-11-29T04:05:00+00:00"))
        got, stamp = parse("jaxHTML", new("JAX-synthetic-open.html"), n2)
        checks.append(("JAX synthetic", got, [("Checkpoint", {"general": ("minutes", 12), "precheck": ("minutes", 5)})]))
        checks.append(("JAX synthetic stamp", stamp and stamp.astimezone(dt.timezone.utc).isoformat(), "2026-11-28T19:15:00+00:00"))
    for name, a, b in checks:
        if a != b:
            failures += 1
            print(f"FAIL {name}: {a} != {b}")
    for kind in PARSERS:
        try:
            parse(kind, "<html><head><title>Just a moment...</title></head></html>", now)
            failures += 1
            print(f"FAIL {kind}: challenge page not blocked")
        except Blocked:
            pass
    print("selftest:", "OK" if not failures else f"{failures} failure(s)")
    return 1 if failures else 0


LAUNCHD = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.cardwing.sample-waits</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>{script}</string>
    <string>once</string>
  </array>
  <key>StartInterval</key><integer>600</integer>
  <key>StandardErrorPath</key><string>{log}</string>
</dict>
</plist>
<!-- Save as ~/Library/LaunchAgents/com.cardwing.sample-waits.plist, then:
     launchctl load ~/Library/LaunchAgents/com.cardwing.sample-waits.plist
     Stop: launchctl unload ~/Library/LaunchAgents/com.cardwing.sample-waits.plist -->
"""


def main(argv=None):
    ap = argparse.ArgumentParser(description="Collect security wait samples for app/security-typical.json.")
    ap.add_argument("command", choices=["once", "loop", "selftest", "launchd"])
    ap.add_argument("dir", nargs="?", help="selftest: the saved pages folder")
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--every", type=int, default=600, help="loop: seconds between passes (at least 300)")
    args = ap.parse_args(argv)
    if args.command == "selftest":
        if not args.dir:
            ap.error("selftest needs the saved pages folder")
        return selftest(args.dir)
    if args.command == "launchd":
        print(LAUNCHD.format(script=os.path.abspath(__file__), log=os.path.join(os.path.dirname(args.out), "sample_waits.log")))
        return 0
    config = json.load(open(args.config, encoding="utf-8"))
    if args.command == "once":
        print(f"{one_pass(config, args.out)} rows -> {args.out}")
        return 0
    every = max(args.every, 300)
    while True:
        started = time.time()
        print(f"{dt.datetime.now():%Y-%m-%d %H:%M} {one_pass(config, args.out)} rows -> {args.out}", flush=True)
        time.sleep(max(0, every - (time.time() - started)))


if __name__ == "__main__":
    sys.exit(main())

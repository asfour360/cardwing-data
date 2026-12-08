# scripts/validate.py

Checks the four files the app downloads before you push them:
`cards/corrections.json`, `lounges/corrections.json`, `status/benefits.json`, `app/data.json`.

## Run it before every "push data"

```
python3 scripts/validate.py
```

- Needs only Python 3. No packages to install.
- It looks for the app repo at `../cardwing-app` (next to this repo). Use `--app-repo PATH` if it is somewhere else.
  Without the app repo it still runs, but skips a few checks (it prints a WARN for each one).
- It compares with `origin/main` for the "pick diff". Use `--base <ref>` to compare with something else.
  Run `git fetch` first so `origin/main` is the version people have now.
- `--quiet` hides the INFO lines.

## How to read the result

- **ERROR**: the app would ignore the file, drop a section or entry, show something wrong,
  or a Free/Pro rule is broken. Fix it before you push. The script exits with 1.
- **WARN**: a person should look at it. You can still push.
- Lines that start with **PICKS** list cards and programs whose change moves a Free user's
  3 picks (a card's `programIDs` or status grants changed, or a program became or stopped
  being `cashback`). Check each one is meant.
- The **notice** banner text is always printed: check it does not promise a Pro feature to Free users.

## What it checks

- All files: valid JSON, no duplicate keys, size limit, `format`, `version: 1`, `updated` (yyyy-MM-dd;
  WARN if the content changed but `updated` did not).
- Free/Pro guard: no key like `pro`, `isPro`, `premium`, `locked`, `plan`, `free`, `entitlement`, `paywall`
  anywhere. Only `profile.badges[].proOnly: true` is allowed.
- Cards: `catalogVersion` not older than the app's card list; every card, benefit, status and earn rule
  has its required fields with the right types; known categories, reset types, benefit and program kinds;
  `credit` benefits have a positive `capMinor`; a `unit` (count-only) credit has a known unit (`esim`), kind `credit`,
  `capMinor` = `passCount` > 0 and no dollar value (no `valueMinor`, `monthOverrides` or `$` in `valueNote`), with a WARN
  that builds older than `unit` read its `capMinor` as money; an earn rule's `offWhenActivated` names the `activationID` of
  another earn rule of the same card, with a WARN that builds older than the field ignore it; no duplicate ids; amounts and dates in range; programs known;
  links are HTTPS and on the app's card allowlist; status rank = (tier number) x 10, 0 for the base tier;
  `french` keys are used (WARN if not) and Canadian text has French (WARN).
- Lounges: 3-letter airport codes (WARN if the app's list doesn't have it), known networks, names not empty,
  HTTPS links on the lounge allowlist, hours that look like hours (WARN), ratings.
- Status benefits: `updated` not older than the copy in the app (else the app ignores the file);
  1-12 tiers, 1-20 benefits, `keys` match benefits, `benefitsFR` present with one line per English line;
  tier names match the app's tier list, in order.
- App data: every section with the app's own rules. A section that the app drops whole for one bad entry
  is reported as ERROR on that entry. Status match `dest`/`tier` names must be the app's tier at that rank;
  countries only `US`/`CA`; all links on the right allowlist.
- Sign-up offers (`offers/signup-offers.json`, app 1.6+): every offer's card is in the app's card list (or `cards/corrections.json`),
  open for applications and of the offer's `country`; program known; bonus and spend amounts, spend currency = the card's;
  `url` and `sourceURL` HTTPS on the app's bank site list (a news site is an ERROR); dates valid; bonus rules well formed.
  WARN for an ended offer, one not confirmed for `maxAgeDays`, or an unknown key. Card and program checks need the app repo.

The lists (categories, networks, allowlists, built-in tiers, card fields) are copied from the app's Swift code.
When the app repo is found, the script reads them from the Swift files and prints a WARN if its copy is out of date:
then update the copy at the top of `validate.py` so GitHub Actions uses the new values too.

## GitHub Actions

`.github/workflows/validate.yml` runs the script on every push and pull request (without the app repo).

## Security wait times (app 1.6+)

`validate.py` also checks `app/security-waits.json` (switches, sources on the app's built-in site list, parser kinds,
airports, checkpoints, lanes, programs, buffers) and `app/security-typical.json` (24 cells per row, cells `[lo, hi]`
in multiples of 5 from 0 to 240, known time zones, keys that match the config).

### Collect samples (on the Mac, 3–4 weeks, then about 1 week each quarter)

```
python3 scripts/sample_waits.py selftest <app repo>/Tests/CardwingCoreTests/Fixtures/SecurityWaits   # readers OK?
python3 scripts/sample_waits.py once                  # one pass: 25 plain GETs, 1 s apart
python3 scripts/sample_waits.py launchd > ~/Library/LaunchAgents/com.cardwing.sample-waits.plist
launchctl load ~/Library/LaunchAgents/com.cardwing.sample-waits.plist     # every 10 minutes
```

- Samples go to `~/cardwing-wait-samples/samples.csv` (not in this repo; never commit it).
- It reads `app/security-waits.json` and skips what is switched off, exactly like the app.
- A page that is blocked, changed or older than `staleAfterSeconds` is skipped and noted in `sample_waits.log`.
- It applies each airport's `feedKeys` (PHL zones, CLE letters) like the app. CLE levels and "open" have no minutes, so they are not written.
- The readers are a Python copy of the app's (`Sources/CardwingCore/SecurityWaitParsers.swift`). When one changes, change both and run `selftest`.

### Build the table

```
python3 scripts/build_typical.py            # wkd/sat/sun x 24 hours
python3 scripts/build_typical.py --days     # one row per weekday, after 8+ weeks
python3 scripts/validate.py
```

Each cell is the 25th–75th percentile of the general line, rounded out to 5 minutes; fewer than 6 samples = null.

### "Usually busy" levels (`app/security-levels.json`, app 1.6+)

A level (quiet / moderate / busy), never minutes, per US airport, TSA checkpoint and local hour of the week, for
airports with no live feed (and as the last fallback elsewhere). Built from TSA's public hourly checkpoint
throughput (TSA FOIA Electronic Reading Room, US government work), as turned into CSV by
github.com/mikelor/tsathroughput (MIT licence). Runs on the developer's machine only:

```
python3 scripts/build_levels.py selftest          # on the small committed fixture (3 real weeks of DCA rows)
python3 scripts/build_levels.py download          # TsaThroughput.<IATA>.csv -> ~/cardwing-tsa-throughput (never commit)
python3 scripts/build_levels.py build --via "github.com/mikelor/tsathroughput (MIT licence), commit <sha>, ..."
python3 scripts/validate.py
```

- Levels use each checkpoint's own percentiles (quiet below P40, busy from P75 of its open hours), so small and large
  airports both work. A cell needs 8+ reporting weeks; "." = usually closed or too little data.
- Staff, FIS/IAF re-screening, private/suites lines and checkpoints with too little recent data are left out.
- A terminal is written only when TSA's own checkpoint name says it ("Terminal 4", "Term 1", "T2"); nothing is hand-entered.
- Time zones are in `AIRPORT_TZ` at the top of the script (add a line for a new airport).
- `generatedFrom` records the source, the commit, the date window and the method. `validate.py` warns when the newest
  TSA week is over 400 days old: the MIT repo ends in May 2025, newer weeks must be turned into CSV from TSA's PDFs.

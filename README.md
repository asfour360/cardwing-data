# cardwing-data

Lounge, card and other data fixes for the **Cardwing** iPhone app, published here so they reach everyone without an App Store update.

Cardwing downloads [`lounges/corrections.json`](lounges/corrections.json) at most once a day, keeps the last valid copy on the iPhone, and from the next time it starts applies it to every lounge it shows, whether the lounge came from the list built into the app, a table in the app (Air Canada, United, Chase, Capital One, Escape) or the network's own website (Priority Pass, Centurion, Admirals Club, Plaza Premium). From Cardwing 1.3 (3). A file that doesn't pass the app's checks is ignored, and the app keeps what it had.

## `lounges/corrections.json`

The tables below only describe the format, and the airport codes in them are placeholders. The file itself is the only thing the app reads, and right now it's empty: no lounge is changed.

| Key | What it does |
|---|---|
| `format`, `version` | Always `"cardwing-lounge-corrections"` and `1`. |
| `updated` | Date of the last change, `yyyy-MM-dd`. |
| `remove` | Lounges to hide, each given as `{ "airport": "<3-letter code>", "provider": "<network>", "name": "<lounge name>" }`, the name as shown in the app (case, dashes and a trailing airport code like "— ABC" don't matter). |
| `change` | Fix fields on one lounge, found the same way. Optional: `newName`, `terminal`, `location`, `hours`, `officialURL`, `description`, `restrictions`, `amenities`, `photoURLs`. |
| `add` | New lounges, in the same format as the app's built-in lounge list. |
| `replaceAirports` | `{ "<3-letter code>": [ … ] }`: replaces every lounge of the networks listed for that airport. |

Rules the app checks: 3-letter uppercase airport codes, a known network name, HTTPS links only, non-empty names.

## `cards/corrections.json`

Right now this file is empty: no card is changed.

Cardwing downloads this at most once a day (or straight away with Settings › Check for updates) and applies it right away, on top of the card list built into the app.

| Key | What it does |
|---|---|
| `format`, `version` | Always `"cardwing-card-corrections"` and `1`. |
| `updated` | Date of the last change, `yyyy-MM-dd`. |
| `catalogVersion` | The app's built-in card list version this file was written for (`1.7.71` in Cardwing 1.3 (3)). An app whose built-in list is newer ignores the whole file, so an old fix never undoes a newer app update. |
| `cards` | Whole card entries, in the same format as the app's built-in card list. One with an existing `id` replaces that card (fee, benefits, earn rates…); a new `id` adds a card. Keep benefit `id`s the same so people's tracked credits carry over. |
| `removeCards` | Card `id`s to take out of the card list. Anyone who already has the card in their wallet keeps it. |
| `programs` | Rewards programs, replaced or added by `id`. |
| `french` | `{ "English text": "French text" }` for new or changed text on Canadian cards. |
| `loungeAccessSince16` | Cardwing 1.6 and later. `{ "<card id>": [ <lounge grant>, … ] }`: lounge access added to a card, in the same format as a card's `loungeAccess`. Use it for a network 1.5 doesn't know (`Southwest Icon Lounge`): 1.5 drops a whole card whose own `loungeAccess` names one, and ignores this key. |

Rules the app checks: the right format, every card's rewards programs known, no duplicate ids, valid fees. If the result isn't a valid card list the file is ignored.

## `app/data.json`

Right now this file is empty: nothing is changed. Fixes for Cardwing's smaller tables (from Cardwing 1.3 (3)). The app downloads it at most once a day (or with Settings › Check for updates) and uses it from the next time it starts. Every section is optional and stands alone: a missing or empty section, or one with a bad entry, leaves that table exactly as built into the app.

| Section | What it does |
|---|---|
| `transferPartners` | `{ "<source program id>": [ { "id", "name", "category", "from", "to", "unit", "programID"? } ] }`. The Points page shows exactly this partner list for each source program listed (e.g. `amex-mr-can`). `programID` is only needed for a partner id the app doesn't know yet. |
| `storeChains` | `[ { "name": "<shown name>", "match": ["<store name>", …], "category": "<card category>", "countries": ["CA", "US"] } ]`, checked before the built-in chains (e.g. `loblawsGroup`, `groceries`, `gas`). Every app version matches each `match` (lower case) as a part of an Apple Maps place name, so a `match` must not appear inside other place names (no `esso`: "espresso"). `name` (1.6+) is what Best Card search shows and finds; `countries` is for people only. One unknown `category` empties the whole section in every version. |
| `nearbyPlaceTypes` | `{ "<MKPointOfInterestCategory raw value>": "<card category>" }` (1.6+; older versions ignore it): the Apple Maps place types Near You and store alerts search, e.g. `"MKPOICategoryMovieTheater": "entertainment"`. Raw values the app doesn't know and unknown categories are ignored; none left means the app's built-in list. |
| `princeOfTravelSources`, `princeOfTravelPartners` | Prince of Travel's program codes -> the app's programs and transfer partners, added to the built-in names. |
| `pointsGuySources`, `frequentMilerSources`, `partnerNames` | Names The Points Guy and Frequent Miler use -> the app's programs and partners, checked first. |
| `statusMatchRules` | When present, the whole list of status match offers (`source`, `minRank`, `destProgram`, `destRank`, `dest`, `instant`, `detail`, `countries`?). |
| `statusMatchCards` | `[ { "name", "aliases"?, "grants": [ { "program", "rank", "tier", "note"? } ], "mqd"?, "country"?, "note"? } ]`: a card on the Status matches page and the statuses it gives. Replaces the built-in card with the same name, or adds it. |
| `statusProgramNames` | `{ "<status match program id>": "<name>" }`: the name shown on the Status matches page (e.g. `"bw": "WorldHotels Rewards"` after a merger). |
| `pointValueNames` | `[ { "name": "<name on the point values page>", "ids": ["<program id>"] } ]`: extra names to read, for a program renamed on that page. |
| `statusTiers` | `{ "<program id>": ["<lowest tier>", …] }`: the tier names for each program listed. |
| `retiredCards` | `{ "<closed card id>": "<replacement card id>" }`. Used only when the replacement card is in the app's card list. |
| `homeCities` | Points deals departure cities `{ "city", "airports" }`: replaces the city with the same name, or adds it. |
| `nearbyCities` | `{ "<city>": ["<nearby city>", …] }` for each city listed. |
| `bestUses` | When present, the whole "Best uses of your points" list (same fields as the app's built-in list: `id`, `programID`, `partnerID`?, `programName`, `kind` `flight`/`hotel`, `cabin` for flights, `points` **or** `rule`+`ruleFR`, `title`/`titleFR`, `unit`/`unitFR`, `why`/`whyFR`, `tip`/`tipFR`, `sourceName`, `sourceURL`, `checked`). One bad entry and the built-in list is used. |
| `pointValues` | `{ "USD": { "<program id>": <cents> }, "CAD": { … }, "checked": "yyyy-MM-dd", "sources": { "USD": { "<program id>": "TPG 2026-12" }, "CAD": { … }, "urls": { "<source>": "https://…" } } }`: cents per point, used over the live Points Guy values and the built-in ones (0.05-10 cents; programs the app doesn't know are ignored). Only gaps are filled: US programs from The Points Guy's monthly valuations, Canadian programs (CAD) from Prince of Travel's valuations. `sources` is for people: the app ignores it. |
| `sources` | Websites the app reads, by key: `princeOfTravel`, `pointsGuyBonuses`, `frequentMiler`, `flytrippers`, `flyingBluePromos`, `pointValues`. `{ "enabled": false }` stops reading one (its old results go away; point values keep the last ones); `{ "url": "https://…" }` reads it at a new address (same page layout). |
| `liveLounges` | `{ "<network>": false }` (e.g. `"Priority Pass"`): stop reading that network's own website and show the app's built-in list for it, plus the lounge fixes. |
| `liveLounges16` | The same switch for Cardwing 1.6 and later, read before `liveLounges`. 1.6 ignores a `DragonPass` entry in `liveLounges` (that one is for 1.5, which can't read the new dragonpass.com); to stop 1.6 reading DragonPass, use `{ "DragonPass": false }` here. 1.5 ignores this section. |
| `flightStatus` | Cardwing 1.6 and later (Pro). `{ "enabled": true, "google": { "url", "urlFR"? }, "airlines": { "<IATA code>": { "url", "urlFR"? } } }`: what a trip flight's "Check flight status" opens in an in-app Safari sheet (the airline's own page when listed, else or also a Google search) and the leave-by alert's action (airline page, else Google). Links may hold `{flight}` (airline code + number, e.g. `AC123`; required in `google`) and `{date}` (`YYYY-MM-DD`). Only the airlines' own sites built into the app and google.com, www.google.com, www.google.ca are accepted. Either part may be missing. `"enabled": false` hides every button. 1.5 ignores this section. |
| `airportStatus` | Cardwing 1.6 and later. `{ "enabled": true, "url": "https://nasstatus.faa.gov/api/airport-status-information", "cacheSeconds": 300, "source": "FAA" }`: airport delays. When a trip page or an airport's lounges page opens, the phone itself reads the FAA's public airport status file at `url` (a plain GET, nothing about the user is sent) and shows a banner when that airport has an event. `"enabled": false` (or no section) turns it off for everyone: nothing is fetched or shown. `url` must be https on `nasstatus.faa.gov` or `www.fly.faa.gov` (built into the app), with no query. `url` is a plain address (no `?`, `#`, `{}`, `%` or `..`). `cacheSeconds` (60-3600): how long a phone reuses one download; keep it at or under `staleSeconds`. `staleSeconds` (120-7200, optional, default 900): a file older than this is not shown. `source`: the name shown as the source. 1.5 ignores this section. |
| `biltStatusMatches` | Cardwing 1.6 and later. The whole list of partner statuses a Bilt tier gives: `{ "benefitKey", "minTier", "programID", "level", "startsOn"?, "endsBefore"?, "needsSwitch" }`. `benefitKey` is the `partners.` key of the benefit in `status/benefits.json` (its switch); `level` the exact tier name; `needsSwitch: true` when the person must say a condition is met. One bad row, or an empty list, and the built-in list is used; nobody loses a status they have. To end a match, give it `endsBefore` and leave the row in. Never take a row out (`validate.py` stops it): the program's other rows then decide, so a person loses the status or drops to a lower level at once, or keeps it for good when no other row names the program. |
| `statusTierColors` | Cardwing 1.6 and later. `{ "<program id>": { "<tier name>": { "light": "RRGGBB", "dark": "RRGGBB" } } }`: a status tier's colour, over the app's own. White words stand on it: a colour under 5.6:1 against white is ignored. |
| `aeroplanLoungesWorldwideFrom` | Cardwing 1.6 and later. The day (`yyyy-MM-dd`) premium Aeroplan cards open Maple Leaf Lounges worldwide. The cards' own texts and dates are in `cards/corrections.json`: move them too. |

## `status/benefits.json`

What each status tier gives, shown when someone taps a status on Cardwing's Status page (from Cardwing 1.3 (3)). The app ships a copy and uses this file when it's newer (by `updated`), checked at most once a day. Changes show straight away.

| Key | What it does |
|---|---|
| `format`, `version`, `updated` | `"cardwing-status-benefits"`, `1`, and the date of the last change. Bump `updated` with every change. |
| `programs` | `{ "<program id>": { "sourceName", "sourceURL" (HTTPS), "checked", "note"?, "noteFR"?, "tiers": [ … ] } }`, keyed by the app's program id (`delta`, `hilton`…). |
| `tiers` | Lowest first: `{ "name", "nameFR"?, "qualify"?, "qualifyFR"?, "benefits": [ … ], "benefitsFR": [ … ], "keys": [ … ] }`. `keys` has one key per benefit, `topic.name`: topic is `earn`, `upgrades`, `seats`, `bags`, `lounge`, `stay`, `partners` or `other` (its row on the Compare screen). A higher tier's benefit with the same key replaces the lower one (e.g. `earn`: 50% replaces 25%); different keys add up. Use the app's tier names (e.g. `Hilton Honors Gold`) so the person's tier is marked. `benefitsFR` must have one line per English line. |

The data here is public lounge and card information (lounge names, locations and hours; card fees, benefits and earn rates) from the networks' and issuers' own sites. No app code, user data or keys are kept in this repository.

## `airports/map.json` (Cardwing 1.6 and later)

The airport maps: prayer and quiet rooms, the rooms' and lounges' pins, and the list of replaced gate files. A file of its own, so builds before 1.6 never download or read it. The app has a copy built in, checks this one at most once a day and uses it when its `updated` is not older. A bad row is skipped alone; a list that is missing, unreadable or under half of the built-in one leaves the built-in list in use. At most 500 KB.

| Key | What it does |
|---|---|
| `format`, `version`, `updated` | Always `"cardwing-airport-map"`, `1`, and the date of the last change. |
| `roomsChecked` | The day the rooms were last checked (the pop-up shows its month). |
| `rooms` | `{ "airport", "kind", "name", "terminal", "place"?, "side"?, "hours"?, "features"?, "confirmed"?, "url"? }`. `kind`: `multiFaith`, `prayer`, `chapel`, `reflection`, `meditation`, `quiet`, `sensory`. `side`: `after` or `before` security. `confirmed: false`: only a guide lists it. `url` must be on the app's built-in list of airport sites (`airportPageDomains`); a new site needs an app update, and until then the room shows without its page. |
| `roomPins` | A room on the airport's map: `airport`, `kind` (`prayer`, `quiet`, `sensory`), `name`, `side`? and a place (below). |
| `loungePins` | A lounge on the airport's map: `airport`, `label` (short name), `listings` (its names in the lounge list, each a text or `{ "name", "terminal" }`) and a place. It shows only while a lounge with one of those names is listed. A lounge renamed with `newName` in `lounges/corrections.json` keeps its pin. |
| place | `near` (the gate as signed) or `area` (words), and exactly one of: `gates` (one, or several: halfway between them), `spot` (a `places` name in the gate file), `building` (a `terminals` name), or `lat` and `lon` (within 5 km of the airport's gates). |
| `gateFiles` | `{ "<airport>": <revision> }`: replaces or adds that airport's gates with `airports/gates/<airport>-<revision>.json`. Only listed airports are downloaded, each revision once. |

A gate file has the app's own shape: `{ "airport", "source": "OpenStreetMap", "license": "ODbL", "gates": [ { "ref", "lat", "lon", "concourse"? } ], "terminals"?: [ { "name", "lat", "lon" } ], "places"?: [ … ] }`, at most 100 KB. These files are a derived database of OpenStreetMap data, © OpenStreetMap contributors, under the [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). Start from the app's file (`Resources/GateMaps/<airport>.json`), never remove a published revision, and use a new number for every change. A pin whose gate, spot or building the new file lacks is left off the map.

## `app/notices.json` (Cardwing 1.6 and later)

The notice box at the top of the Wallet. A file of its own, so builds before 1.6 never download or read it. The app reads it when it opens or comes back to the front, at most every 10 minutes. `"notices": []` = no box. A file with the wrong `format` or `version`, or that isn't valid JSON, is ignored whole and the app keeps the last good copy; one bad notice is skipped alone.

| Key | What it does |
|---|---|
| `format`, `version`, `updated` | Always `"cardwing-notices"`, `1`, and the date of the last change. |
| `notices` | The list, at most 20, shown one at a time in this order. |
| `id` | Never used twice. A notice someone closed stays closed for that `id`; a new `id` shows again. |
| `title`, `titleFR` | Up to 80 characters. |
| `body`, `bodyFR` | What is happening, up to 400 characters. |
| `action`, `actionFR` | Optional. Shown under "What You Need to Do", up to 400 characters. |
| `details`, `detailsFR` | Optional. `[ { "heading", "text" } ]`, up to 12 parts of 3,000 characters, behind Read More. The same number in both languages. |
| `button` | Optional: `update`, `terms`, `privacy` or `subscription`. The addresses are in the app. |
| `until` | The last day it shows, `yyyy-MM-dd`. |
| `minAppVersion`, `maxAppVersion` | Optional, both included. |

No links, e-mail or web addresses in any text: that notice is skipped.

## `app/security-waits.json` (Cardwing 1.6 and later)

Airport security wait times: the switches, sources and airports. A file of its own, so builds before 1.6 never download or read it (nothing was added to `app/data.json`). The app downloads it at most every 30 minutes. A file with the wrong `format` or `version` is ignored whole: nothing is fetched.

| Key | What it does |
|---|---|
| `format`, `version`, `updated` | Always `"cardwing-security-waits"`, `1`, and the date of the last change. |
| `enabled` | Master switch. Missing or `false` = no security waits anywhere. |
| `countries` | `{ "CA": true, "US": true }`. Only `true` turns a country on. Off = nothing fetched or shown there (not even typical values). |
| `staleAfterSeconds` | A live value older than this (by the page's own stamp, else the HTTP `Age`) is never shown. Default 900, kept to 120–3600. |
| `typicalURL` | Where the typical table is (this repo only). |
| `sources` | `{ "<id>": { "kind", "urlTemplate", "ttlSeconds", "enabled" } }`. `kind` must be a reader built into the app (`catsaTable`, `sfoTable`, `mspBlocks`, `dtwJSON`, `pdxJSON`, `bwiTable`, `phlJSON`, `mwaaJSON` for DCA and IAD, `cleLevels`, `jaxHTML`), at most 16 sources; an unknown kind drops the source and its airports. `urlTemplate` may contain `{slug}` and must be on the app's built-in site list (`catsa-acsta.gc.ca`, `flysfo.com`, `mspairport.com`, `metroairport.com`, `flypdx.com`, `bwiairport.com`, `phl.org`, `flyreagan.com`, `flydulles.com`, `clevelandairport.com`, `flyjacksonville.com`). `ttlSeconds` 60–600 (default 180): how long a fetched page is reused while a screen is open. `"enabled": false` stops fetching that source (typical values still show). |
| `airports` | `[ { "code", "country", "source", "slug"?, "checkpoints", "lanes"?, "feedKeys"? } ]`, at most 60. `checkpoints[]`: `key` (the source's exact checkpoint name), `terminal` (the lounge list spelling, e.g. `Terminal 1`; left out = the whole airport), `scopes` (`domestic`, `transborder`, `international`; left out = every flight), `hidden` (never shown), `catsaPlus` (`true`: a CATSA Plus line, a lane design open to everyone; the app can say "CATSA Plus line"; not a program). `lanes[]`: faster lanes that exist but have no time from the source (CATSA's `nexus`, the Verified Traveller lane), with optional `terminals` and `scopes`: shown as "available", never as a number. `feedKeys`: for a feed whose rows are not checkpoints (PHL zone ids, CLE letters), `{ "<feed row>": { "checkpoint": "<key>", "lane"?: "<lane>" } }`; with it, rows not listed are ignored. CLE gives a level only (low/med/high): the app shows "Short / Medium / Long line" and no "Be at security by". |
| `programLanes` | `{ "<program>": { "<country>": ["<lane>"] } }`: the lanes a program the person confirmed in Settings opens (e.g. NEXUS opens the PreCheck lane in the US; Global Entry opens PreCheck in the US and the Verified Traveller (`nexus`) lane in Canada). Programs: `nexus`, `precheck`, `clear`, `globalEntry`. |
| `programHints` | `[ { "program", "country"?, "words" } ]`: words in a card's trusted-traveler credit title that suggest a program. A hint only: a lane shows only once the person confirms the program. |
| `beAtSecurity.bufferMinutes` | `{ "domestic", "transborder", "international" }`: minutes before departure to be through security. "Be at security by" = departure − buffer − wait. Approved: 60 / 90 / 90. |
| `beAtSecurity.loungeMinimumMinutes` | With a lounge the person can use at the departure airport (the Trips page's lounge rule), the buffer is at least this many minutes (120), and the app says "with lounge time". Missing = no lounge rule. Must be a whole number: a string drops the whole `beAtSecurity` section in the app. |
| `levels` | `{"enabled": true, "url": "…/app/security-levels.json"}`: the "Usually busy" table. `enabled: false` turns it off; missing = on. The URL must be in this repo. |

To turn a broken source off without an app update: set its `enabled` to `false` (or its country to `false`, or `enabled` at the top to `false`), run `scripts/validate.py`, push.

## `app/security-typical.json` (Cardwing 1.6 and later)

Typical waits by airport, checkpoint and local hour, shown when no live value can be read. Built by `scripts/build_typical.py` from weeks of samples taken by `scripts/sample_waits.py` on the developer's Mac (see `scripts/README.md`). Never hand-entered: an airport with no entry shows nothing. Schema: [`app/security-typical.schema.json`](app/security-typical.schema.json). Downloaded at most once a day, at most 200 KB.

## `app/security-levels.json` (Cardwing 1.6 and later)

"Usually busy" levels (quiet / moderate / busy, never minutes) by US airport, TSA checkpoint and local hour of the week. Built by `scripts/build_levels.py` from TSA's public hourly checkpoint throughput (TSA FOIA reading room, via github.com/mikelor/tsathroughput, MIT); `generatedFrom` says which weeks. Never hand-entered. Turned off with `levels.enabled: false` in `app/security-waits.json` (the master and US switches also apply). Downloaded at most once a day, at most 300 KB. See `scripts/README.md`.

## `offers/signup-offers.json` (Cardwing 1.6 and later)

Sign-up offers for "Next Cards for You" (bottom of the Profile page). A file of its own, so builds before 1.6 never download or read it (nothing was added to `app/data.json`). The app only downloads it, at most once a day, and keeps the last valid copy; every match with the person's wallet is made on the iPhone and nothing is sent anywhere. A file with the wrong `format` or `version` is ignored whole. No file, no current offer or no connection on a new install = no section.

| Key | What it does |
|---|---|
| `format`, `version`, `updated` | Always `"cardwing-signup-offers"`, `1`, and the date of the last change. |
| `enabled` | The off switch: `false` hides the section for everyone. Missing = on. |
| `maxAgeDays` | An offer whose `checkedOn` is older than this is hidden (default 45, kept to 7–365). An offer nobody confirms goes away by itself. |
| `disclosure` | Optional `{ "en": "…", "fr": "…" }` (both needed, max 300 characters): replaces the app's own referral-link disclosure sentence. Missing = the app's text. |
| `offers` | The list below, at most 300. An offer that can't be read is skipped alone. Empty = no section. |

Each offer:

| Key | What it does |
|---|---|
| `id` | Unique, e.g. `<card id>-2026-12`. |
| `cardID` | The card's id in the app's card list (or `cards/corrections.json`). The name, art, annual fee and benefits come from there; do not repeat them here. |
| `country` | `"US"` or `"CA"`. Must be the card's own country. |
| `bonus` | `{ "unit": "points" or "miles", "amount": 60000, "programID": "<one of the card's program ids>" }`, or `{ "unit": "cash", "amountMinor": 20000 }` (cents, in the card's currency). |
| `spend` | `{ "minor": 400000, "currency": "USD", "months": 3 }`: spending needed in cents (0 = none), in the card's currency, and the months to do it (1–24). |
| `firstYearFeeWaived` | `true` when the first year's fee is waived. Missing = `false`. |
| `url` | The bank's own page for the offer (HTTPS, on the app's built-in bank site list). Opened when there is no referral link for the card. |
| `sourceURL` | The official page the offer was confirmed on (same rule). Never a news site. |
| `checkedOn` | The day the offer was last confirmed on the bank's page, `yyyy-MM-dd`. Never a future day (the offer is skipped). |
| `startsOn`, `endsBefore` | Optional. Hidden before `startsOn` and from `endsBefore` on. |
| `noteKey` | Optional key of a short note built into the app; an unknown key shows nothing. |
| `useReferral` | Optional. `false` = always open `url`, never the referral link (for when the referral gives a different offer). Missing = `true`; a value that is not `true`/`false` reads as `false`. |
| `bonusRestrictions` | Optional, at most 6. Bonus rules that may block the offer, shown as warnings: `{ "kind": "heldCard", "cards": ["<card id>", …], "months": 48 }` (warns only someone who has one of these cards, or closed one in the last `months`; no `months` = ever), `{ "kind": "newCardLimit", "count": 5, "months": 24 }` (always shown), `{ "kind": "note", "en": "…", "fr": "…" }` (always shown, both languages needed). |

"Apply" opens the referral link listed for that same card id in `app/data.json` `referralLinks` when there is one (a family member's link is never used here, so the page is always the offered card's); otherwise `url`. Cards in `cardSuggestions.excludedCards` are never suggested. Links are never kept here twice.

To add an offer: confirm it on the bank's own page, add the entry with today's `checkedOn`, bump `updated`, run `scripts/validate.py`, push. To turn the section off: `"enabled": false`.

#!/usr/bin/env python3
"""Check the data files the Cardwing app downloads, before every "push data".

Run from anywhere:  python3 scripts/validate.py [--app-repo PATH] [--base REF] [--data-dir PATH]

Prints ERROR lines (the app would ignore or drop something, or a Free/Pro rule is broken) and
WARN lines (a person should look). Exits 1 when there is at least one ERROR, else 0.

Python 3 standard library only. The rules mirror the app's Swift code (paths below are in the
app repo). When the app repo is found (--app-repo, default ../cardwing-app next to this repo),
the lists (enums, URL allowlists, struct fields, built-in tiers) are read from the Swift source
and the bundled data; otherwise the copies in this file are used and the checks that need
bundled data are skipped with a WARN.
"""

import argparse
import datetime
import json
import math
import os
import re
import subprocess
import sys
from urllib.parse import urlsplit, unquote

FILES = {
    "cards": "cards/corrections.json",
    "lounges": "lounges/corrections.json",
    "status": "status/benefits.json",
    "app": "app/data.json",
    "waits": "app/security-waits.json",      # app 1.6+: security wait times (older builds never read it)
    "typical": "app/security-typical.json",  # app 1.6+: typical security waits
    "levels": "app/security-levels.json",    # app 1.6+: "Usually busy" levels (TSA throughput, US)
    "hotelbrands": "hotels/brands.json",     # app 1.6+: hotel brands (built by scripts/build_hotel_brands.py)
    "offers": "offers/signup-offers.json",   # app 1.6+: sign-up offers for "Next Cards for You"
    "notices": "app/notices.json",           # app 1.6+: the notice box at the top of the Wallet
    "airportmap": "airports/map.json",       # app 1.6+: airport map rooms, pins and the list of replaced gate files
}
FORMATS = {  # the `format` id each file must have (Sources/CardwingCore/*.swift `static let format`)
    "cards": "cardwing-card-corrections",      # CardCorrections.swift
    "lounges": "cardwing-lounge-corrections",  # LoungeCorrections.swift
    "status": "cardwing-status-benefits",      # StatusBenefits.swift
    "app": "cardwing-app-data",                # RemoteAppData.swift
    "waits": "cardwing-security-waits",        # SecurityWaitConfig.swift
    "hotelbrands": "cardwing-hotel-brands",    # TripBookings.swift (HotelBrands)
    "typical": "cardwing-security-typical",    # SecurityWaitConfig.swift (SecurityTypicalTable)
    "levels": "cardwing-security-levels",      # SecurityLevels.swift (SecurityLevelTable)
    "offers": "cardwing-signup-offers",        # NextCards.swift (SignupOffers)
    "notices": "cardwing-notices",             # RemoteAppData.swift (NoticeFeed)
    "airportmap": "cardwing-airport-map",      # GateMaps.swift (AirportMapData)
}
MAX_BYTES = {"cards": 5_000_000, "lounges": 2_000_000, "status": 2_000_000, "app": 2_000_000,
             "waits": 200_000, "typical": 200_000,  # SecurityWaitConfig.maxBytes, SecurityTypicalTable.maxBytes
             "levels": 300_000,                    # SecurityLevelTable.maxBytes
             "hotelbrands": 500_000,               # HotelBrands.maxBytes
             "offers": 300_000,                    # SignupOffers.maxBytes
             "notices": 200_000,                   # RemoteAppData.NoticeFeed.maxBytes
             "airportmap": 500_000}                # AirportMapData.maxBytes
MAX_GATE_FILE_BYTES = 100_000  # GateMap.maxReplacementBytes
MAX_AMOUNT_MINOR = 10_000_000_000  # Catalog.maxAmountMinor, Models.swift
MAX_INTERVAL_YEARS = 50  # Catalog.maxIntervalYears, Models.swift
MAX_PASS_COUNT = 100_000_000  # Catalog.maxPassCount, Models.swift

# ---------------------------------------------------------------------------------------------
# Built-in copies of the app's lists. Used when the app repo is not there (e.g. GitHub Actions).
# When it is there, the same lists are read from the Swift source and a WARN says if these differ.
# ---------------------------------------------------------------------------------------------

# Models.swift `enum Category`, `enum ResetRule`, `enum Market`, `enum LoungeProvider`;
# StatusBenefits.swift `enum Topic`; RemoteAppData.swift `enum Feature`; Models.swift `enum CreditUnit`.
ENUMS = {
    "Category": [
        "flightsDirect", "flightsPortal", "hotelsDirect", "hotelsPortal", "dining", "groceries",
        "onlineGroceries", "gas", "evCharging", "transit", "drugstores", "streaming", "entertainment",
        "utilities", "redCross", "americanAirlines", "carRentalsPortal", "attractionsPortal", "citiNightsDining",
        "telecommunications", "cableSatellite", "carRentals", "attPurchases", "selfSelect",
        "recurringPayments", "foodDelivery", "digitalGaming", "digitalMedia", "officeSupplies", "shipping",
        "professionalServices", "homeImprovement", "wholesaleClubs", "alcohol", "foreignCurrency", "onlineShopping",
        "memberships", "fitness", "furniture", "porter", "airCanada", "westJet", "britishAirways", "cathayPacific", "hyatt",
        "airFranceKLM", "usdPurchases", "costcoOnline", "costcoBusinessOnline", "insuranceServices",
        "starAlliance", "marriottPurchases", "amazonWholeFoods", "sobeysGroup", "homeHardware", "cineplex",
        "triangleStores", "loblawsGroup", "shoppersDrugMart", "joeFresh", "costcoGas", "costcoPurchases", "everything",
    ],
    "ResetRule": ["monthly", "billingMonth", "quarterly", "semiannual", "aeroplanWallet", "calendarYear",
                  "anniversary", "oneTime", "none"],
    "Market": ["US", "CAN"],
    "LoungeProvider": [
        "American Express", "Priority Pass", "DragonPass", "Plaza Premium", "Escape Lounges",
        "Executive Lounges by Swissport", "Capital One Lounges", "Chase Sapphire Lounge", "Delta Sky Club",
        "Air Canada Maple Leaf Lounge", "United Club", "Admirals Club", "Alaska Lounge", "Qantas Club", "ANA Lounges",
        "Southwest Icon Lounge",
    ],
    "Topic": ["earn", "upgrades", "seats", "bags", "lounge", "stay", "partners", "other"],
    "Feature": ["loungePair", "amexDirectory", "amexWaitlist", "weather", "issuerPages", "aiImport"],
    # Off unless set to true (app 1.6+; 1.5 ignores them).
    "OptInFeature": ["calendarScan", "loungeBusyLevels", "routeSearch", "tripShare"],
    "CreditUnit": ["esim"],
    # SecurityWaitParsers.swift / SecurityWaits.swift (app 1.6+).
    "SecurityWaitParserKind": ["catsaTable", "sfoTable", "mspBlocks", "dtwJSON", "pdxJSON", "bwiTable",
                               "phlJSON", "mwaaJSON", "cleLevels", "jaxHTML"],
    "SecurityLane": ["general", "precheck", "clear", "nexus", "priority"],
    "TrustedProgram": ["nexus", "precheck", "clear", "globalEntry"],
    "FlightScope": ["domestic", "transborder", "international"],
}
# The lounge networks app 1.5 knows (Models.swift at b10e3a9; never changes). It skips a lounge row that
# names another one, but loses a whole CARD whose `loungeAccess` does, and the whole `liveLounges` section.
PROVIDERS_15 = set(ENUMS["LoungeProvider"]) - {"Southwest Icon Lounge"}
ENUM_SOURCES = {  # where each enum lives: (file, enum declaration name)
    "Category": ("Sources/CardwingCore/Models.swift", "Category"),
    "ResetRule": ("Sources/CardwingCore/Models.swift", "ResetRule"),
    "Market": ("Sources/CardwingCore/Models.swift", "Market"),
    "LoungeProvider": ("Sources/CardwingCore/Models.swift", "LoungeProvider"),
    "Topic": ("Sources/CardwingCore/StatusBenefits.swift", "Topic"),
    "Feature": ("Sources/CardwingCore/RemoteAppData.swift", "Feature"),
    "CreditUnit": ("Sources/CardwingCore/Models.swift", "CreditUnit"),
    "SecurityWaitParserKind": ("Sources/CardwingCore/SecurityWaitParsers.swift", "SecurityWaitParserKind"),
    "SecurityLane": ("Sources/CardwingCore/SecurityWaits.swift", "SecurityLane"),
    "TrustedProgram": ("Sources/CardwingCore/SecurityWaits.swift", "TrustedProgram"),
    "FlightScope": ("Sources/CardwingCore/SecurityWaits.swift", "FlightScope"),
}
# String fields with a fixed set of values. Benefit.kind and LoyaltyProgram.kind are plain
# Strings in Models.swift; these are the values the code reads (`kind == "protection"`,
# `"credit"`, `"cashback"`, `"carRental"`...) and the bundled catalog.json uses.
BENEFIT_KINDS = {"benefit", "protection", "credit"}
# Benefit.unit (a count-only credit with no money value, "esim": "1 eSIM") is checked against the
# one allowed-units list, ENUMS["CreditUnit"]: Models.swift `enum CreditUnit`, read from the app
# repo when it is there (built-in copy otherwise). capMinor and passCount are then both the number
# of units a period gives (Catalog.validate). A new unit needs only a new CreditUnit case.
PROGRAM_KINDS = {"bank", "airline", "hotel", "cashback", "carRental", "other", "travel", "cruise"}
REWARD_KINDS = {"points", "cashback"}  # Catalog.validate(): anything else drops the whole fix set
TRACKABLE_STATUS_PERIODS = {"monthly", "quarterly", "semiannual", "calendarYear"}  # StatusBenefits.swift

# RemoteAppData.swift `enum RemoteURLPolicy` (lists at ~lines 932-1017).
URL_LISTS = {
    "trackerDomains": ["princeoftravel.com", "thepointsguy.com", "frequentmiler.com"],
    "issuerDomains": [
        "americanexpress.com", "apple.com", "avionrewards.com", "bankofamerica.com", "barclaycardus.com", "bilt.com", "biltrewards.com",
        "bluerewards.ca", "bmo.com", "bmorewards.com", "brimfinancial.com", "capitalone.ca", "capitalone.com", "chase.com",
        "cibc.com", "cibcrewards.com", "citi.com", "desjardins.com", "discover.com", "gm.com", "hometrust.ca",
        "laurentianbank.ca", "mbna.ca", "meridiancu.ca", "nbc.ca", "neofinancial.com", "pcoptimum.ca", "rbc.com",
        "rbcroyalbank.com", "rogersbank.com", "sceneplus.ca", "scotiabank.com", "simplii.com", "tangerine.ca", "td.com",
        "tdrewards.com", "thankyou.com", "usbank.com", "wealthsimple.com", "wellsfargo.com",
    ],
    "referralDomains_extra": [
        "americanexpress.com", "amex.ca", "chase.com", "referyourchasecard.com", "rbc.com", "rbcroyalbank.com", "td.com",
        "cibc.com", "scotiabank.com", "bmo.com", "nbc.ca", "capitalone.com", "capitalone.ca", "citi.com", "wellsfargo.com",
        "desjardins.com", "mbna.ca", "tangerine.ca", "neofinancial.com", "bilt.com",
    ],
    "brandDomains_extra": [
        "aa.com", "accor.com", "admtl.com", "aerlingus.com", "aexp-static.com", "aircanada.com", "airfrance.ca", "alaskaair.com",
        "amazon.ca", "ana.co.jp", "atmosrewards.com", "avis.com", "bestwestern.com", "britishairways.com", "businessinsider.com",
        "canadiantire.ca", "cathaypacific.com", "chasebenefits.com", "chasecdn.com", "choicehotels.com", "creditcardgenius.ca",
        "ctfs.com", "delta.com", "disneyrewards.com", "doordash.com", "ekstatic.net", "emirates.com", "enterprise.com", "etihadguest.com",
        "europcar.co.uk", "europcar.com", "expedia.com",
        "finnair.com", "flybreeze.com", "flyfrontier.com", "flyingblue.ca", "flyingblue.com", "flyingblue.us", "flyporter.com", "gigsky.com",
        "hertz.com", "hilton.com", "hyatt.com", "iberia.com", "ihg.com", "instacart.com", "jetblue.com", "lhw.com",
        "loganair.co.uk", "marriott.com", "mastercard.com", "morganstanley.com", "nationalcar.com", "neo.cc", "omnihotels.com",
        "pcfinancial.ca", "prioritypass.com", "qantas.com", "qatarairways.com", "radissonhotels.com", "schwab.com",
        "singaporeair.com", "sixt.com", "southwest.com", "thecenturionlounge.com", "united.com", "upgradedpoints.com", "virginatlantic.com",
        "visa.com", "visaairportcompanion.ca", "vueling.com", "westjet.com", "wyndhamhotels.com", "wyndhamrewardscreditcard.com",
    ],
    "statusMatchDomains": [
        "accor.com", "bestwestern.com", "choicehotels.com", "hilton.com", "hyatt.com", "ihg.com", "lhw.com",
        "marriott.com", "omnihotels.com", "radissonhotels.com", "sonesta.com", "worldhotels.com", "wyndhamhotels.com",
        "aa.com", "aircanada.com", "alaskaair.com", "atmosrewards.com", "britishairways.com", "cathaypacific.com",
        "delta.com", "emirates.com", "etihadguest.com", "flyingblue.com", "flyporter.com", "iberia.com", "jetblue.com",
        "qantas.com", "qatarairways.com", "singaporeair.com", "southwest.com", "united.com", "virginatlantic.com",
        "westjet.com",
        "avis.com", "enterprise.com", "europcar.co.uk", "europcar.com", "hertz.com", "nationalcar.ca", "nationalcar.com", "sixt.com",
    ],
    "cardHosts": [
        "americanexpress.mediaroom.com", "assets.ctfassets.net", "cdn.prodstatic.com", "images.ctfassets.net",
        "flyfrontier-com-frontdoor-en-chh3dufqdpdff8h9.a02.azurefd.net", "kqphqqvkrdovtyhdapud.supabase.co",
    ],
    # RemoteURLPolicy.cardLinkHosts / loungeLinkHosts: the only hosts outside the domain lists that a LINK
    # (a page the app opens) may use. The shared file hosts in cardHosts / loungeHosts are for images only.
    "cardLinkHosts": ["americanexpress.mediaroom.com", "assets.ctfassets.net"],
    "loungeLinkHosts": ["united.mediaroom.com"],
    "loungeDomains": [
        "aa.com", "aexp-static.com", "aircanada.com", "alaskaair.com", "americanexpress.com", "ana.co.jp", "capitalone.com",
        "capitalonetravel.com", "chase.com", "delta.com", "dragonpass.com", "escapelounges.com", "heathrow.com",
        "hongkongairport.com", "narita-airport.jp", "plazapremiumlounge.com", "prioritypass.com", "qantas.com",
        "southwest.com", "swissport.com", "thecenturionlounge.com", "united.com",
    ],
    "loungeHosts": [
        "united.mediaroom.com", "d3gpl2rcbhkqw8.cloudfront.net", "images.contentstack.io", "images.ctfassets.net",
        "runway-media-production.global.ssl.fastly.net", "s202.q4cdn.com", "a.storyblok.com", "mma.prnewswire.com",
        "asfour360.github.io", "content.presspage.com", "yow-website.transforms.svdcdn.com",
    ],
    # RemoteURLPolicy.securityWaitDomains (app 1.6+): the only sites a security wait source may name.
    "securityWaitDomains": [
        "catsa-acsta.gc.ca", "flysfo.com", "mspairport.com", "metroairport.com", "flypdx.com", "bwiairport.com",
        "phl.org", "flyreagan.com", "flydulles.com", "clevelandairport.com", "flyjacksonville.com",
    ],
    # RemoteURLPolicy.airportPageDomains (app 1.6+): the sites an airport room's `url` may be on.
    "airportPageDomains": [
        "abqsunport.com", "admtl.com", "atl.com", "austintexas.gov", "bwiairport.com", "clevelandairport.com",
        "cltairport.com", "cvgairport.com", "cyqm.ca", "dallas-lovefield.com", "dfwairport.com",
        "dot.alaska.gov", "fly2houston.com", "flychicago.com", "flycolumbus.com", "flydenver.com",
        "flydulles.com", "flyjacksonville.com", "flylax.com", "flymco.com", "flypdx.com", "flypittsburgh.com",
        "flyreagan.com", "flyri.com", "flystl.com", "flytulsa.com", "flyyeg.com", "flyymm.com", "halaltrip.com",
        "halifaxstanfield.ca", "ind.com", "jfkairport.com", "kansascitymomcollective.com", "kqed.org",
        "laguardiaairport.com", "lawa.org", "membervalet.com", "metroairport.com", "miami-airport.com",
        "mitchellairport.com", "mspairport.com", "necc.org", "newyorkfamily.com", "ocair.com", "panynj.gov",
        "phl.org", "portseattle.org", "san.org", "skyharbor.com", "slcairport.com", "sleepinginairports.net",
        "stjohnsairport.com", "stlouis-mo.gov", "tampaairport.com", "torontopearson.com", "upgradedpoints.com",
        "yow.ca", "yqr.ca", "yvr.ca", "ywg.ca", "yxe.ca", "yyc.com",
        "aena.es", "aia.gr", "avinor.no", "brusselsairport.be", "cdgfacile.com", "cph.dk",
        "dublinairport.com", "dus.com", "edinburghairport.com", "finavia.fi", "flughafen-zuerich.ch",
        "frankfurt-airport.com", "gatwickairport.com", "gva.ch", "heathrow.com", "lotnisko-chopina.pl",
        "manchesterairport.co.uk", "munich-airport.com", "sabihagokcen.aero", "schiphol.nl",
        "stanstedairport.com", "swedavia.com", "viennaairport.com",
    ],
    # RemoteURLPolicy.airportStatusHosts (app 1.6+): the only hosts `airportStatus.url` may name (the FAA's).
    "airportStatusHosts": ["nasstatus.faa.gov", "www.fly.faa.gov"],
}
HOST_PATH_PREFIXES = {"asfour360.github.io": "/cardwing-photos/"}  # RemoteURLPolicy.hostPathPrefixes
# RemoteURLPolicy.linkPathPrefixes: a shared host that a link may use only under one company's folder.
LINK_PATH_PREFIXES = {"assets.ctfassets.net": "/b5xlbty9p8dy/"}
# Purposes whose URL is loaded as an image, never opened as a page (RemoteURLPolicy.opensAsPage is false).
IMAGE_PURPOSES = {"loungePhoto", "programLogo", "cardImage"}

# StatusTierCatalog.swift `builtInTiers` (lowest first). app/data.json `statusTiers` replaces a program's list.
BUILTIN_TIERS = {
    "delta": ["Silver Medallion", "Gold Medallion", "Platinum Medallion", "Diamond Medallion"],
    "united": ["Premier Silver", "Premier Gold", "Premier Platinum", "Premier 1K"],
    "american": ["AAdvantage Gold", "AAdvantage Platinum", "AAdvantage Platinum Pro", "AAdvantage Executive Platinum"],
    "aeroplan": ["Aeroplan 25K", "Aeroplan 35K", "Aeroplan 50K", "Aeroplan 75K", "Aeroplan Super Elite"],
    "flying-blue": ["Flying Blue Silver", "Flying Blue Gold", "Flying Blue Platinum", "Flying Blue Ultimate"],
    "southwest": ["A-List", "A-List Preferred"],
    "jetblue": ["Mosaic 1", "Mosaic 2", "Mosaic 3", "Mosaic 4"],
    "frontier": ["Elite Silver", "Elite Gold", "Elite Platinum", "Elite Diamond"],
    "hilton": ["Hilton Honors Silver", "Hilton Honors Gold", "Hilton Honors Diamond", "Hilton Honors Diamond Reserve"],
    "marriott": ["Marriott Bonvoy Silver Elite", "Marriott Bonvoy Gold Elite", "Marriott Bonvoy Platinum Elite",
                 "Marriott Bonvoy Titanium Elite", "Marriott Bonvoy Ambassador Elite"],
    "hyatt": ["World of Hyatt Discoverist", "World of Hyatt Explorist", "World of Hyatt Globalist"],
    "ihg": ["IHG Silver Elite", "IHG Gold Elite", "IHG Platinum Elite", "IHG Diamond Elite"],
    "choice": ["Choice Privileges Gold", "Choice Privileges Platinum", "Choice Privileges Diamond", "Choice Privileges Titanium"],
    "wyndham": ["Wyndham Rewards Gold", "Wyndham Rewards Platinum", "Wyndham Rewards Diamond"],
    "hertz": ["Hertz Five Star", "Hertz President's Circle"],
    "avis": ["Avis Preferred Plus", "Avis President's Club"],
    "national": ["National Executive", "National Executive Elite"],
    "sixt": ["SIXT ONE Silver", "SIXT ONE Gold", "SIXT ONE Platinum", "SIXT ONE Diamond"],
    "enterprise": ["Enterprise Plus Silver", "Enterprise Plus Gold", "Enterprise Plus Platinum"],
    "europcar": ["Privilege Club", "Privilege Executive", "Privilege Elite", "Privilege Elite VIP"],
    "westjet": ["WestJet Silver", "WestJet Gold", "WestJet Platinum"],
    "porter": ["VIPorter Passport", "VIPorter Venture", "VIPorter Ascent", "VIPorter First"],
    "ba-avios": ["British Airways Bronze", "British Airways Silver", "British Airways Gold", "British Airways Gold Guest List"],
    "iberia-avios": ["Iberia Plata", "Iberia Oro", "Iberia Platino", "Iberia Platino Prime", "Iberia Infinita", "Iberia Infinita Prime"],
    "aerclub-avios": ["AerClub Silver", "AerClub Platinum", "AerClub Concierge"],
    "cathay": ["Cathay Silver", "Cathay Gold", "Cathay Diamond"],
    "atmos": ["Atmos Silver", "Atmos Gold", "Atmos Platinum", "Atmos Titanium"],
    "breeze": ["Breezy Rewards Member", "Breezy 1", "Breezy 2", "Breezy 3", "Breezy Club"],
    "accor": ["ALL Accor Silver", "ALL Accor Gold", "ALL Accor Platinum", "ALL Accor Diamond", "ALL Accor Limitless"],
}

# Decoded struct fields: name -> (Swift type, optional). Mirrors Models.swift, LoungeCatalog.swift,
# LoungeCorrections.swift, LoungeRatings.swift. A missing non-optional field, or a wrong type,
# makes the app skip that card / program / lounge entry without a word.
STRUCT_SOURCES = {
    "CardDefinition": "Sources/CardwingCore/Models.swift",
    "Benefit": "Sources/CardwingCore/Models.swift",
    "StatusGrant": "Sources/CardwingCore/Models.swift",
    "EarningRule": "Sources/CardwingCore/Models.swift",
    "LoungeAccessGrant": "Sources/CardwingCore/Models.swift",
    "LoyaltyProgram": "Sources/CardwingCore/Models.swift",
    "LoungeCatalogEntry": "Sources/CardwingCore/LoungeCatalog.swift",
    "Target": "Sources/CardwingCore/LoungeCorrections.swift",
    "Change": "Sources/CardwingCore/LoungeCorrections.swift",
    "LoungeRating": "Sources/CardwingCore/LoungeRatings.swift",
}
STRUCTS = {
    "CardDefinition": {
        "id": ("String", False), "name": ("String", False), "issuer": ("String", False), "market": ("Market", False),
        "annualFeeMinor": ("Int", True), "foreignTransactionFeePercent": ("Double", True), "feeNote": ("String", False),
        "upcomingFeeNote": ("String", True), "colorHex": ("String", False), "secondaryHex": ("String", False),
        "artworkAsset": ("String", True), "programIDs": ("[String]", False), "sourceURL": ("String", False),
        "checkedOn": ("String", False), "coverageNote": ("String", False), "benefits": ("[Benefit]", False),
        "statuses": ("[StatusGrant]", False), "earningRules": ("[EarningRule]", False),
        "earningDataComplete": ("Bool", True), "accountType": ("String", True), "artworkURL": ("String", True),
        "artworkPageURL": ("String", True), "artworkSearchTerms": ("String", True), "reviewURL": ("String", True),
        "catalogLevel": ("String", True), "availability": ("String", True),
        "loungeAccess": ("[LoungeAccessGrant]", True), "benefitSourceURLs": ("[String]", True),
        "statusMatchName": ("String", True),
    },
    "Benefit": {
        "id": ("String", False), "title": ("String", False), "detail": ("String", False), "capMinor": ("Int", True),
        "reset": ("ResetRule", False), "enrollmentRequired": ("Bool", False), "sourceURL": ("String", False),
        "startsOn": ("String", True), "endsBefore": ("String", True), "monthOverrides": ("[String: Int]", True),
        "intervalYears": ("Int", True), "reminderOnPeriodStart": ("Bool", True), "selectionLabel": ("String", True),
        "selectionOptions": ("[String]", True), "kind": ("String", True), "priority": ("Int", True),
        "spendMilestoneMinor": ("Int", True), "spendPeriod": ("ResetRule", True), "valueMinor": ("Int", True),
        "valueNote": ("String", True), "passCount": ("Int", True), "unit": ("String", True),
        "anniversaryYearEndsAtStatement": ("Bool", True), "estValueMinor": ("Int", True), "estValueNote": ("String", True),
        "estValueSourceURL": ("String", True), "startsAfterFirstRenewal": ("Bool", True),
    },
    "StatusGrant": {
        "id": ("String", False), "programID": ("String", False), "tier": ("String", False), "rank": ("Int", False),
        "enrollmentRequired": ("Bool", False), "condition": ("String", False), "automatic": ("Bool", False),
        "sourceURL": ("String", False),
    },
    "EarningRule": {
        "id": ("String", False), "categories": ("[Category]", False), "rate": ("Double", False),
        "rewardKind": ("String", False), "programID": ("String", False), "label": ("String", False),
        "detail": ("String", False), "countries": ("[String]", False), "startsOn": ("String", True),
        "endsBefore": ("String", True), "activationID": ("String", True), "capGroup": ("String", True),
        "capMinor": ("Int", True), "capReset": ("ResetRule", False), "sourceURL": ("String", False),
        "calculationNote": ("String", True), "offWhenActivated": ("String", True),
    },
    "LoungeAccessGrant": {
        "id": ("String", False), "provider": ("LoungeProvider", False), "title": ("String", False),
        "detail": ("String", False), "enrollmentRequired": ("Bool", False), "sourceURL": ("String", False),
        "startsOn": ("String", True), "finderURLTemplate": ("String", True),
    },
    "LoyaltyProgram": {
        "id": ("String", False), "name": ("String", False), "region": ("String", False), "kind": ("String", False),
        "unit": ("String", False), "sourceURL": ("String", False), "logoURL": ("String", True),
        "logoAsset": ("String", True), "logoPageURL": ("String", True), "logoSearchTerms": ("String", True),
        "airlineCodes": ("[String]", True), "nameFR": ("String", True),
    },
    "LoungeCatalogEntry": {
        "airportCode": ("String", False), "provider": ("LoungeProvider", False), "name": ("String", False),
        "officialURL": ("String", False), "description": ("String", False), "terminal": ("String", True),
        "location": ("String", True), "hours": ("[String]", False), "amenities": ("[String]", False),
        "restrictions": ("[String]", False), "photoURLs": ("[String]", False),
    },
    "Target": {"airport": ("String", False), "provider": ("LoungeProvider", False), "name": ("String", False)},
    "Change": {
        "airport": ("String", False), "provider": ("LoungeProvider", False), "name": ("String", False),
        "newName": ("String", True), "terminal": ("String", True), "location": ("String", True),
        "hours": ("[String]", True), "officialURL": ("String", True), "description": ("String", True),
        "restrictions": ("[String]", True), "amenities": ("[String]", True), "photoURLs": ("[String]", True),
    },
    "LoungeRating": {
        "airport": ("String", False), "provider": ("LoungeProvider", False), "name": ("String", False),
        "terminal": ("String", True), "rating": ("Double", False), "reviewCount": ("Int", True),
        "source": ("String", False), "sourceURL": ("String", True), "checked": ("String", False),
    },
}

# Free/Pro guard: keys that would let data decide who is Pro. None may appear in any file
# (free-vs-pro-gating.md item 5). Only exception: profile.badges[].proOnly == true (can only add a lock).
GATING_WORDS = {"pro", "premium", "paid", "paywall", "entitlement", "entitlements", "locked", "lock", "unlock",
                "unlocked", "plan", "plans", "free", "subscription", "subscriber"}


def gating_words(key):
    """The words of a field-like key ("isPro" -> is, pro; "pro_only" -> pro, only). Keys that are
    data, not field names (card ids like "freedom-flex-us", English text) have '-' or spaces: skipped."""
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", key):
        return set()
    words = re.findall(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])", key.replace("_", " "))
    return {w.lower() for w in words} & GATING_WORDS


# ---------------------------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------------------------

class Report:
    def __init__(self):
        self.errors = []
        self.warnings = []
        self.infos = []

    def error(self, where, msg):
        self.errors.append(f"ERROR {where}: {msg}")

    def warn(self, where, msg):
        self.warnings.append(f"WARN  {where}: {msg}")

    def info(self, where, msg):
        self.infos.append(f"INFO  {where}: {msg}")


# ---------------------------------------------------------------------------------------------
# Reading the app repo (optional)
# ---------------------------------------------------------------------------------------------

def strip_line_comments(text):
    return re.sub(r"//[^\n]*", "", text)


def swift_block(text, header_re):
    """The text of the `{ ... }` block that follows the first match of header_re, or None."""
    m = re.search(header_re, text, re.MULTILINE)
    if not m:
        return None
    start = text.find("{", m.end() - 1)
    if start < 0:
        return None
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1:i]
    return None


def swift_enum_cases(text, name):
    block = swift_block(text, r"^\s*enum " + re.escape(name) + r"\b[^{\n]*\{")
    if block is None:
        return None
    lines = block.split("\n")
    indent = None
    for line in lines:
        if line.strip():
            indent = len(line) - len(line.lstrip())
            break
    out = []
    for line in lines:
        if not line.strip() or len(line) - len(line.lstrip()) != indent:
            continue
        s = strip_line_comments(line).strip()
        if not s.startswith("case "):
            continue
        for part in s[5:].split(","):
            part = part.strip()
            if not part:
                continue
            m = re.match(r'(\w+)\s*(?:=\s*"([^"]*)")?$', part)
            if m:
                out.append(m.group(2) if m.group(2) is not None else m.group(1))
    return out


def swift_struct_fields(text, name):
    block = swift_block(text, r"^\s*struct " + re.escape(name) + r"\b[^{\n]*\{")
    if block is None:
        return None
    lines = block.split("\n")
    indent = None
    for line in lines:
        if line.strip() and not line.strip().startswith("//"):
            indent = len(line) - len(line.lstrip())
            break
    fields = {}
    for line in lines:
        if not line.strip() or len(line) - len(line.lstrip()) != indent:
            continue
        s = strip_line_comments(line).strip()
        m = re.match(r"(?:private\(set\)\s+)?(?:var|let)\s+(\w+)\s*:\s*([^={]+?)\s*(=.*)?$", s)
        if not m or s.endswith("{"):
            continue
        typ = m.group(2).strip()
        optional = typ.endswith("?")
        fields[m.group(1)] = (typ.rstrip("?").strip(), optional)
    return fields


def swift_string_set(text, name, known_names):
    """Strings and referenced lists in `static let <name>: Set<String> = ...` (RemoteURLPolicy)."""
    m = re.search(r"static let " + re.escape(name) + r"\s*:\s*Set<String>\s*=", text)
    if not m:
        return None
    rest = text[m.end():]
    end = re.search(r"\n\s*(///|static |// MARK|\}\n)", rest)
    expr = strip_line_comments(rest[:end.start()] if end else rest)
    strings = re.findall(r'"([^"]+)"', expr)
    refs = [r for r in re.findall(r"\b(\w+Domains|\w+Hosts)\b", expr) if r in known_names and r != name]
    return strings, refs


class AppRepo:
    """What the validator can learn from the app repo. Missing pieces stay None."""

    def __init__(self, path, report):
        self.path = path
        self.report = report
        self.catalog = None
        self.status_benefits = None
        self.french = None
        self.lounge_airports = None
        self.lounge_rows = None
        self.airport_map = None
        self.ok = bool(path) and os.path.isdir(os.path.join(path, "Sources", "CardwingCore"))
        if not self.ok:
            return
        self.catalog = self._json("Resources/catalog.json")
        self.status_benefits = self._json("Resources/status-benefits.json")
        self.french = self._json("Resources/catalog-fr.json")
        lounges = self._json("Resources/lounges.json")
        if isinstance(lounges, dict):
            self.lounge_rows = [e for e in lounges.get("lounges", []) if isinstance(e, dict)]
            self.lounge_airports = {e.get("airportCode") for e in lounges.get("lounges", []) if isinstance(e, dict)}
        if os.path.isfile(os.path.join(path, "Resources/GateMaps/map.json")):  # not in an app branch from before it
            self.airport_map = self._json("Resources/GateMaps/map.json")
        self._sync_bilt()
        svc = self._text("App/LoungeService.swift") or ""
        m = re.search(r"top75NorthAmericaCodes[^=]*=\s*\[(.*?)\]", svc, re.S)
        if m and self.lounge_airports is not None:
            self.lounge_airports |= set(re.findall(r'"([A-Z]{3})"', m.group(1)))
        self._sync_lists()

    def _text(self, rel):
        try:
            with open(os.path.join(self.path, rel), encoding="utf-8") as f:
                return f.read()
        except OSError:
            return None

    def _json(self, rel):
        t = self._text(rel)
        if t is None:
            self.report.warn("app repo", f"{rel} not found; checks that need it are skipped")
            return None
        try:
            return json.loads(t)
        except ValueError as e:
            self.report.warn("app repo", f"{rel} does not parse ({e}); checks that need it are skipped")
            return None

    def _sync_bilt(self):
        """BiltStatusMatches.builtIn, when this app branch has it."""
        t = self._text("Sources/CardwingCore/BiltStatusMatches.swift") or ""
        m = re.search(r"static let builtIn: \[Rule\] = \[(.*?)\n    \]", t, re.S)
        rows = re.findall(r'Rule\(benefitKey: "([^"]+)", minTier: \.(\w+), programID: "([^"]+)"', m.group(1)) if m else []
        rows = {(key, tier.capitalize(), pid) for key, tier, pid in rows}
        if rows and rows != BILT_BUILTIN:
            self.report.warn("validate.py", "BILT_BUILTIN differs from BiltStatusMatches.builtIn. Using the app's this run; update the copy")
            BILT_BUILTIN.clear()
            BILT_BUILTIN.update(rows)

    def _sync_lists(self):
        """Read enums, structs, URL lists and tiers from Swift; use them if they differ from ours."""
        stale = []
        for key, (rel, name) in ENUM_SOURCES.items():
            t = self._text(rel)
            cases = swift_enum_cases(t, name) if t else None
            if not cases:
                self.report.warn("app repo", f"could not read enum {name} from {rel}; using the copy in validate.py")
                continue
            if set(cases) != set(ENUMS[key]):
                stale.append(f"enum {name}")
                ENUMS[key] = cases
        for name, rel in STRUCT_SOURCES.items():
            t = self._text(rel)
            fields = swift_struct_fields(t, name) if t else None
            if not fields:
                self.report.warn("app repo", f"could not read struct {name} from {rel}; using the copy in validate.py")
                continue
            if fields != STRUCTS[name]:
                stale.append(f"struct {name}")
                STRUCTS[name] = fields
        rel = "Sources/CardwingCore/RemoteAppData.swift"
        t = self._text(rel)
        if t:
            names = ["trackerDomains", "issuerDomains", "referralDomains", "brandDomains", "statusMatchDomains",
                     "cardHosts", "loungeDomains", "loungeHosts", "securityWaitDomains"]
            raw = {}
            for n in names:
                got = swift_string_set(t, n, set(names))
                if got is None:
                    self.report.warn("app repo", f"could not read {n} from {rel}; using the copy in validate.py")
                    raw = None
                    break
                raw[n] = got
            if raw:
                def resolve(n, seen=()):
                    strings, refs = raw[n]
                    out = set(strings)
                    for r in refs:
                        if r not in seen:
                            out |= resolve(r, seen + (n,))
                    return out
                ours = build_url_sets()
                theirs = {n: resolve(n) for n in names}
                if any(ours[n] != theirs[n] for n in names):
                    stale.append("URL allowlists")
                    URL_SETS.clear()
                    URL_SETS.update(theirs)
                    URL_SETS["airportStatusHosts"] = set(URL_LISTS["airportStatusHosts"])
                    URL_SETS["airportPageDomains"] = set(URL_LISTS["airportPageDomains"])
                    URL_SETS["cardLinkHosts"] = set(URL_LISTS["cardLinkHosts"])
                    URL_SETS["loungeLinkHosts"] = set(URL_LISTS["loungeLinkHosts"])
                # Read on their own: an app branch from before the link/image split has no such lists
                # (then the stricter copy here is used).
                for n in ["cardLinkHosts", "loungeLinkHosts"]:
                    got = swift_string_set(t, n, set())
                    if got is not None and set(got[0]) != URL_SETS[n]:
                        stale.append(n)
                        URL_SETS[n] = set(got[0])
                # Read on its own: an app branch from before airport delays has no such list (then the copy here is used).
                got = swift_string_set(t, "airportStatusHosts", set())
                if got is not None and set(got[0]) != URL_SETS["airportStatusHosts"]:
                    stale.append("airportStatusHosts")
                    URL_SETS["airportStatusHosts"] = set(got[0])
                got = swift_string_set(t, "airportPageDomains", set())
                if got is not None and set(got[0]) != URL_SETS["airportPageDomains"]:
                    stale.append("airportPageDomains")
                    URL_SETS["airportPageDomains"] = set(got[0])
            m = re.search(r'hostPathPrefixes[^=]*=\s*\[(.*?)\]', t, re.S)
            if m:
                pairs = dict(re.findall(r'"([^"]+)"\s*:\s*"([^"]+)"', m.group(1)))
                if pairs and pairs != HOST_PATH_PREFIXES:
                    stale.append("hostPathPrefixes")
                    HOST_PATH_PREFIXES.clear()
                    HOST_PATH_PREFIXES.update(pairs)
            m = re.search(r'linkPathPrefixes[^=]*=\s*\[(.*?)\]', t, re.S)
            if m:
                pairs = dict(re.findall(r'"([^"]+)"\s*:\s*"([^"]+)"', m.group(1)))
                if pairs and pairs != LINK_PATH_PREFIXES:
                    stale.append("linkPathPrefixes")
                    LINK_PATH_PREFIXES.clear()
                    LINK_PATH_PREFIXES.update(pairs)
        rel = "Sources/CardwingCore/StatusTierCatalog.swift"
        t = self._text(rel)
        block = re.search(r"builtInTiers[^=]*=\s*\[(.*?)\n    \]", t or "", re.S)
        if block:
            tiers = {}
            for m in re.finditer(r'"([^"]+)"\s*:\s*\[([^\]]*)\]', block.group(1)):
                tiers[m.group(1)] = re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(2))
            if tiers and tiers != BUILTIN_TIERS:
                stale.append("built-in status tiers")
                BUILTIN_TIERS.clear()
                BUILTIN_TIERS.update(tiers)
        else:
            self.report.warn("app repo", f"could not read builtInTiers from {rel}; using the copy in validate.py")
        if self.catalog:
            # Benefit and program kinds the bundled card list uses are known values too.
            for c in self.catalog.get("cards", []):
                for b in c.get("benefits", []):
                    if isinstance(b.get("kind"), str):
                        BENEFIT_KINDS.add(b["kind"])
            for p in self.catalog.get("programs", []):
                if isinstance(p.get("kind"), str):
                    PROGRAM_KINDS.add(p["kind"])
        if stale:
            self.report.warn("validate.py", "its built-in copy differs from the app repo for: " + ", ".join(stale)
                             + ". Using the app's values this run; update the copy in scripts/validate.py so CI matches.")


def build_url_sets():
    L = URL_LISTS
    issuer = set(L["issuerDomains"])
    tracker = set(L["trackerDomains"])
    return {
        "trackerDomains": tracker,
        "issuerDomains": issuer,
        "referralDomains": issuer | set(L["referralDomains_extra"]),
        "brandDomains": issuer | tracker | set(L["brandDomains_extra"]),
        "statusMatchDomains": set(L["statusMatchDomains"]),
        "cardHosts": set(L["cardHosts"]),
        "cardLinkHosts": set(L["cardLinkHosts"]),
        "loungeLinkHosts": set(L["loungeLinkHosts"]),
        "loungeDomains": set(L["loungeDomains"]),
        "loungeHosts": set(L["loungeHosts"]),
        "securityWaitDomains": set(L["securityWaitDomains"]),
        "airportStatusHosts": set(L["airportStatusHosts"]),
        "airportPageDomains": set(L["airportPageDomains"]),
    }


URL_SETS = build_url_sets()


def purpose_lists(purpose):
    """RemoteURLPolicy.lists(_:) — (domains, hosts) per purpose."""
    S = URL_SETS
    return {
        # Links (pages): the domain lists plus the few link hosts. Images: plus the shared file hosts.
        "loungeLink": (S["loungeDomains"], S["loungeLinkHosts"]),
        "loungePhoto": (S["loungeDomains"], S["loungeHosts"]),
        "cardLink": (S["brandDomains"], S["cardLinkHosts"]),
        "cardImage": (S["brandDomains"], S["cardHosts"]),
        # App 1.6+: a program's logoURL may also be on Cardwing's website (cardwing-photos only, via HOST_PATH_PREFIXES).
        # Builds before 1.6 check it as cardLink and drop a website logo (the program keeps its fallback).
        "programLogo": (S["brandDomains"], set(S["cardHosts"]) | {"asfour360.github.io"}),
        "statusBenefitSource": (S["brandDomains"], set()),
        "bestUseSource": (S["brandDomains"], set()),
        "transferBonusSource": (S["trackerDomains"] | S["issuerDomains"], set()),
        "referral": (S["referralDomains"], set()),
        "statusMatchPage": (S["statusMatchDomains"], set()),
        "pageLink": (S["brandDomains"] | {"flytrippers.com"}, S["cardLinkHosts"]),
        "securityWait": (S["securityWaitDomains"], set()),
        "airportStatus": (set(), S["airportStatusHosts"]),
        "airportPage": (S["airportPageDomains"], set()),
    }[purpose]


def url_problem(text, purpose):
    """None when the link passes safeRemoteURL(_:purpose:) (RemoteAppData.swift), else why not."""
    if not isinstance(text, str):
        return "not a string"
    if text != text.strip() or any(ord(ch) <= 32 for ch in text):
        return "has spaces"
    try:
        u = urlsplit(text)
    except ValueError:
        return "not a valid URL"
    if u.scheme.lower() != "https":
        return "not HTTPS"
    if not u.hostname:
        return "no host"
    if u.username or u.password:
        return "has a user name or password"
    try:
        port = u.port
    except ValueError:
        return "bad port"
    if port not in (None, 443):
        return f"port {port}"
    host = u.hostname.lower()
    if not host.isascii():
        return "non-ASCII host"
    # RemoteURLPolicy.isPlainHost / writtenHost: letters, digits, "-" and "." only, no empty label,
    # and the host as written is the host parsed ("evil.io%2F.chase.com", "evil.io\\.chase.com" fail).
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)*", host):
        return f"host {host!r} has characters other than letters, digits, - and ."
    written = re.split(r"[/?#\\]", text.split("://", 1)[1], maxsplit=1)[0].lower()
    if written.endswith(":443"):
        written = written[:-4]
    if written != host:
        return f"host is written {written!r} but read as {host!r}"
    domains, hosts = purpose_lists(purpose)
    if not (host in hosts or any(host == d or host.endswith("." + d) for d in domains)):
        return f"host {host} is not on the {purpose} allowlist"
    prefix = HOST_PATH_PREFIXES.get(host) or (None if purpose in IMAGE_PURPOSES else LINK_PATH_PREFIXES.get(host))
    if prefix:
        # The app reads URL.path (decoded once) and then removingPercentEncoding (decoded again).
        path = unquote(u.path)
        decoded = unquote(path)
        if not path.startswith(prefix) or not decoded.startswith(prefix) or "\\" in decoded or \
                ".." in path.split("/") or ".." in decoded.split("/"):
            return f"on {host} only paths under {prefix} are allowed"
    return None


# ---------------------------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------------------------

def is_date(s):
    if not isinstance(s, str) or len(s) != 10:
        return False
    try:
        datetime.date.fromisoformat(s)
        return True
    except ValueError:
        return False


def blank(s):
    return not isinstance(s, str) or not s.strip()


def version_tuple(v):
    parts = []
    for p in str(v).split("."):
        m = re.match(r"\d+", p)
        parts.append(int(m.group()) if m else 0)
    return tuple(parts)


def norm_words(s):
    return " ".join(re.sub(r"[^a-z0-9+]+", " ", str(s).lower()).split())


def tier_matches(a, b):
    """Same rule as StatusBenefits.Program.tierIndex: equal, or one ends/starts with the other on a word."""
    a, b = norm_words(a), norm_words(b)
    if not a or not b:
        return False
    return a == b or a.endswith(" " + b) or b.endswith(" " + a) or a.startswith(b + " ") or b.startswith(a + " ")


def tier_index(tiers, name):
    """Index of `name` in `tiers` (exact first, else one unique word match), or None."""
    n = norm_words(name)
    for i, t in enumerate(tiers):
        if norm_words(t) == n:
            return i
    hits = [i for i, t in enumerate(tiers) if tier_matches(t, name)]
    return hits[0] if len(hits) == 1 else None


def type_ok(value, swift_type):
    """Does a JSON value decode as this Swift type? Returns (ok, why)."""
    t = swift_type.strip()
    if t.endswith("?"):
        if value is None:
            return True, ""
        t = t[:-1]
    if t == "String":
        return isinstance(value, str), "expected a string"
    if t == "Int":
        return (isinstance(value, int) and not isinstance(value, bool)), "expected a whole number"
    if t == "Double":
        return (isinstance(value, (int, float)) and not isinstance(value, bool)), "expected a number"
    if t == "Bool":
        return isinstance(value, bool), "expected true or false"
    if t in ENUMS:
        if not isinstance(value, str):
            return False, f"expected a {t} string"
        return value in ENUMS[t], f"unknown {t} value {value!r}"
    m = re.fullmatch(r"\[\s*(.+?)\s*:\s*(.+)\s*\]", t)
    if m:
        if not isinstance(value, dict):
            return False, "expected an object"
        for k, v in value.items():
            ok, why = type_ok(v, m.group(2))
            if not ok:
                return False, f"[{k!r}] {why}"
        return True, ""
    m = re.fullmatch(r"\[(.+)\]", t)
    if m:
        if not isinstance(value, list):
            return False, "expected a list"
        inner = m.group(1).strip()
        if inner in STRUCTS:
            return all(isinstance(v, dict) for v in value), "expected a list of objects"
        for i, v in enumerate(value):
            ok, why = type_ok(v, inner)
            if not ok:
                return False, f"[{i}] {why}"
        return True, ""
    if t in STRUCTS:
        return isinstance(value, dict), "expected an object"
    return True, ""  # a type this script doesn't model: not checked


def check_struct(obj, struct, where):
    """Problems that make the app skip this object (missing field, wrong type, unknown enum)."""
    problems = []
    if not isinstance(obj, dict):
        return [f"{where}: expected an object"]
    for field, (typ, optional) in STRUCTS[struct].items():
        if field not in obj or (obj[field] is None and not optional):
            if not optional:
                problems.append(f"{where}: missing required field `{field}`")
            continue
        ok, why = type_ok(obj[field], typ + ("?" if optional else ""))
        if not ok:
            problems.append(f"{where}.{field}: {why}")
            continue
        inner = re.fullmatch(r"\[(\w+)\]", typ)
        if inner and inner.group(1) in STRUCTS and isinstance(obj[field], list):
            for i, item in enumerate(obj[field]):
                problems += check_struct(item, inner.group(1), f"{where}.{field}[{i}]")
    return problems


def load_json_text(text, where, report):
    """Parse JSON; duplicate keys are an ERROR (which one wins is not defined)."""
    def hook(pairs):
        seen = {}
        for k, v in pairs:
            if k in seen:
                report.error(where, f"duplicate key {k!r} in one object")
            seen[k] = v
        return seen
    return json.loads(text, object_pairs_hook=hook)


def git_show(data_dir, ref, rel):
    try:
        out = subprocess.run(["git", "-C", data_dir, "show", f"{ref}:{rel}"], capture_output=True, check=True)
        return out.stdout.decode("utf-8")
    except (subprocess.CalledProcessError, OSError):
        return None


# ---------------------------------------------------------------------------------------------
# Checks common to every file
# ---------------------------------------------------------------------------------------------

def check_header(key, data, report, where):
    if data.get("format") != FORMATS[key]:
        report.error(where, f"`format` must be {FORMATS[key]!r} (is {data.get('format')!r}); the app ignores the whole file")
    if data.get("version") != 1 or isinstance(data.get("version"), bool):
        report.error(where, f"`version` must be 1 (is {data.get('version')!r}); the app ignores the whole file")
    if not is_date(data.get("updated")):
        report.error(where, f"`updated` must be a yyyy-MM-dd date (is {data.get('updated')!r}); the app ignores the whole file")
    elif data["updated"] > datetime.date.today().isoformat():
        report.warn(where, f"`updated` {data['updated']} is in the future")


def walk_keys(obj, path, out):
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.append((path, k, v))
            walk_keys(v, f"{path}.{k}", out)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            walk_keys(v, f"{path}[{i}]", out)


def check_gating_keys(key, data, report, where):
    """No key may decide Free vs Pro (free-vs-pro-gating.md item 5)."""
    found = []
    walk_keys(data, key, found)
    for path, k, v in found:
        if key == "cards" and path == "cards.french":
            continue  # English text -> French text, not field names
        if not gating_words(k):
            continue
        if k == "proOnly" and re.fullmatch(r"app\.profile\.badges\[\d+\]", path):
            if v is not True:
                report.error(where, f"{path}.proOnly is {json.dumps(v)}: only `true` is allowed (a data file may add a Pro lock, never remove one)")
            continue
        report.error(where, f"{path}: key `{k}` looks like a Free/Pro switch. Data files must never decide who is Pro; Pro checks live in app code")


# ---------------------------------------------------------------------------------------------
# cards/corrections.json
# ---------------------------------------------------------------------------------------------

CARD_LINK_FIELDS = ["sourceURL", "artworkURL", "artworkPageURL", "reviewURL"]
FR_FIELDS_CARD = ["feeNote", "coverageNote", "upcomingFeeNote"]
FR_FIELDS_BENEFIT = ["title", "detail", "valueNote", "estValueNote"]


def check_link(value, purpose, report, where, allow_empty=True):
    if value is None or (allow_empty and value == ""):
        return
    why = url_problem(value, purpose)
    if why:
        report.error(where, f"link {value!r}: {why}; the app drops it")


def rotating_rules(card):
    """The card's rotating earn rules that need activation, by activationID: the facts the issuer's
    calendar fixes (not the rate: a card can add its own standing rate on top)."""
    out = {}
    for r in card.get("earningRules") or []:
        if isinstance(r, dict) and r.get("activationID") and r.get("startsOn") and r.get("endsBefore"):
            out.setdefault(r["activationID"], set()).add((
                r.get("id"), tuple(r.get("categories") or []), r.get("startsOn"), r.get("endsBefore"),
                r.get("capGroup"), r.get("capMinor")))
    return out


def check_shared_rotation(cards, app, report):
    """Cards of one issuer and country whose rotating rules use the same activationID follow the same
    issuer calendar (Chase's 5% calendar covers Freedom and Freedom Flex): their rotating rules must be
    equal in id, categories, dates, activationID, capGroup and capMinor, and their `rotation` perk must
    have the same text. Checked over the card list each build ends up with: the bundled cards with this
    file's cards put over them."""
    W = FILES["cards"]
    merged = {}
    if app.catalog:
        for c in app.catalog.get("cards", []):
            if isinstance(c, dict):
                merged[c.get("id")] = c
    in_file = set()
    for c in cards:
        if isinstance(c, dict):
            merged[c.get("id")] = c
            in_file.add(c.get("id"))
    groups = {}
    for cid, c in merged.items():
        for activation, rules in rotating_rules(c).items():
            groups.setdefault((c.get("issuer"), c.get("market"), activation), []).append((cid, c, rules))
    for (issuer, market, activation), members in sorted(groups.items(), key=lambda kv: tuple(str(x) for x in kv[0])):
        if len(members) < 2 or not any(cid in in_file for cid, _, _ in members):
            continue
        members.sort(key=lambda m: str(m[0]))
        first_id, first_card, first_rules = members[0]
        def perk(c):
            return next(((b.get("title"), b.get("detail")) for b in c.get("benefits") or []
                         if isinstance(b, dict) and b.get("id") == "rotation"), None)
        for cid, c, rules in members[1:]:
            where = f"{W} cards ({first_id}, {cid})"
            if rules != first_rules:
                diff = sorted(str(r[0]) for r in rules ^ first_rules)
                report.error(where, f"{issuer} cards sharing activation {activation!r} must have the same rotating rules "
                                    f"(id, categories, dates, capGroup, capMinor); they differ in: {', '.join(diff)}")
            if perk(c) != perk(first_card):
                report.error(where, f"{issuer} cards sharing activation {activation!r} must have the same `rotation` perk title and text")


def check_cards(data, app, report):
    W = FILES["cards"]
    cv = data.get("catalogVersion")
    if blank(cv):
        report.error(W, "`catalogVersion` is missing or empty; the app ignores the whole file")
    elif app.catalog:
        bundled = app.catalog.get("version")
        if version_tuple(cv) < version_tuple(bundled):
            report.error(W, f"`catalogVersion` {cv} is older than the app's bundled card list {bundled}; "
                            "that app build ignores the whole file. Set it to at least " + str(bundled))
        elif version_tuple(cv) > version_tuple(bundled):
            report.info(W, f"`catalogVersion` {cv} is newer than the app repo's bundled list {bundled} (fine: it applies to older builds)")
    else:
        report.warn(W, "app repo not found: `catalogVersion` not compared with the bundled card list")

    for k, t in [("cards", list), ("removeCards", list), ("programs", list), ("french", dict)]:
        if k in data and not isinstance(data[k], t):
            report.error(W, f"`{k}` has the wrong type; the app ignores the whole file")
    cards = data.get("cards") if isinstance(data.get("cards"), list) else []
    programs = data.get("programs") if isinstance(data.get("programs"), list) else []
    remove = data.get("removeCards") if isinstance(data.get("removeCards"), list) else []
    french = data.get("french") if isinstance(data.get("french"), dict) else {}
    if len(cards) + len(remove) + len(programs) > 1000 or len(french) > 20000:
        report.error(W, "too many entries (cards + removeCards + programs > 1,000 or french > 20,000); the app ignores the whole file")
    for i, r in enumerate(remove):
        if blank(r):
            report.error(W, f"removeCards[{i}] is empty; the app ignores the whole file")

    # Programs
    file_programs = {}
    for i, p in enumerate(programs):
        where = f"{W} programs[{i}]" + (f" ({p.get('id')})" if isinstance(p, dict) else "")
        for prob in check_struct(p, "LoyaltyProgram", "program"):
            report.error(where, prob + "; the app skips this program")
        if not isinstance(p, dict):
            continue
        if p.get("kind") not in PROGRAM_KINDS:
            report.error(where, f"unknown program kind {p.get('kind')!r} (known: {', '.join(sorted(PROGRAM_KINDS))})")
        for f in ["sourceURL", "logoURL", "logoPageURL"]:
            check_link(p.get(f), "programLogo" if f == "logoURL" else "cardLink", report, f"{where}.{f}")
        if p.get("id") in file_programs:
            report.error(where, f"duplicate program id {p.get('id')!r}; the whole fix set is dropped")
        file_programs[p.get("id")] = p

    bundled_programs = {}
    if app.catalog:
        bundled_programs = {p.get("id"): p for p in app.catalog.get("programs", [])}
    known_programs = set(bundled_programs) | set(file_programs)

    english_used = set()
    seen_ids = set()
    for i, c in enumerate(cards):
        cid = c.get("id") if isinstance(c, dict) else None
        where = f"{W} cards[{i}] ({cid})"
        for prob in check_struct(c, "CardDefinition", "card"):
            report.error(where, prob + "; the app skips this card")
        if not isinstance(c, dict):
            continue
        if cid in seen_ids:
            report.error(where, f"duplicate card id {cid!r}; the whole fix set is dropped")
        seen_ids.add(cid)
        if blank(cid) or blank(c.get("name")):
            report.error(where, "empty id or name; the whole fix set is dropped")
        fee = c.get("annualFeeMinor")
        if isinstance(fee, int) and not (0 <= fee <= MAX_AMOUNT_MINOR):
            report.error(where, f"annualFeeMinor {fee} out of range; the whole fix set is dropped")
        fx = c.get("foreignTransactionFeePercent")
        if isinstance(fx, (int, float)) and not (0 <= fx <= 10):
            report.error(where, f"foreignTransactionFeePercent {fx} out of 0-10; the whole fix set is dropped")
        if not is_date(c.get("checkedOn")):
            report.warn(where, f"checkedOn {c.get('checkedOn')!r} is not a yyyy-MM-dd date")
        for f in ("colorHex", "secondaryHex"):
            if isinstance(c.get(f), str) and not re.fullmatch(r"[0-9A-Fa-f]{6}", c[f]):
                report.warn(where, f"{f} {c[f]!r} is not 6 hex digits")
        for pid in c.get("programIDs") or []:
            if app.catalog and pid not in known_programs:
                report.error(where, f"programIDs has unknown program {pid!r}; the whole fix set is dropped")
        # Links
        for f in CARD_LINK_FIELDS:
            check_link(c.get(f), "cardImage" if f == "artworkURL" else "cardLink", report, f"{where}.{f}")
        for j, u in enumerate(c.get("benefitSourceURLs") or []):
            check_link(u, "cardLink", report, f"{where}.benefitSourceURLs[{j}]")
        # Benefits
        bids = set()
        for j, b in enumerate(c.get("benefits") or []):
            if not isinstance(b, dict):
                continue
            bw = f"{where} benefit {b.get('id')}"
            if b.get("id") in bids:
                report.error(bw, "duplicate benefit id on this card; the whole fix set is dropped")
            bids.add(b.get("id"))
            kind = b.get("kind")
            if kind is not None and kind not in BENEFIT_KINDS:
                report.error(bw, f"unknown benefit kind {kind!r} (known: {', '.join(sorted(BENEFIT_KINDS))})")
            cap = b.get("capMinor")
            unit = b.get("unit")
            if unit is not None:
                # Count-only credit: Catalog.validate rejects the whole card list (so the whole fix set is
                # dropped) unless capMinor > 0 and passCount == capMinor. It has no dollar value anywhere.
                if unit not in ENUMS["CreditUnit"]:
                    report.error(bw, f"unknown unit {unit!r} (known: {', '.join(sorted(ENUMS['CreditUnit']))})")
                if kind != "credit":
                    report.error(bw, f"unit {unit!r} needs kind \"credit\" (is {kind!r})")
                if not (isinstance(cap, int) and not isinstance(cap, bool) and cap > 0) or b.get("passCount") != cap:
                    report.error(bw, f"a unit credit needs capMinor > 0 equal to passCount (the number of units; is "
                                     f"capMinor {cap!r}, passCount {b.get('passCount')!r}); the whole fix set is dropped")
                for f in ("valueMinor", "monthOverrides"):
                    if b.get(f) is not None:
                        report.error(bw, f"a unit credit has no dollar value: remove {f} ({b.get(f)!r})")
                vn = b.get("valueNote")
                if isinstance(vn, str) and re.search(r"\$|\bC\$|\bUS\$|\d\s*(dollars?|CAD|USD)\b", vn):
                    report.error(bw, f"a unit credit has no dollar value, but its valueNote names one: {vn[:60]!r}")
                report.warn(bw, f"unit {unit!r}: app builds older than the `unit` field ignore it and read capMinor {cap!r} "
                                "as money (C$0.0x credit, counted in totals). Publish only if every build this file "
                                "applies to (catalogVersion and older) knows `unit`.")
            if kind == "credit" and not (isinstance(cap, int) and not isinstance(cap, bool) and cap > 0):
                report.error(bw, f"kind \"credit\" needs a positive capMinor (is {cap!r}); without it the app shows it as a perk, not a trackable credit")
            for f in ("capMinor", "valueMinor", "spendMilestoneMinor"):
                v = b.get(f)
                if isinstance(v, int) and not (0 <= v <= MAX_AMOUNT_MINOR):
                    report.error(bw, f"{f} {v} out of range; the whole fix set is dropped")
            years = b.get("intervalYears")
            if isinstance(years, int) and not (0 <= years <= MAX_INTERVAL_YEARS):
                report.error(bw, f"intervalYears {years} is not 0-{MAX_INTERVAL_YEARS}: a huge one can crash builds without the limit at every launch; 1.6 drops the whole fix set")
            passes = b.get("passCount")
            if isinstance(passes, int) and not (0 <= passes <= MAX_PASS_COUNT):
                report.error(bw, f"passCount {passes} is not 0-{MAX_PASS_COUNT}; the whole fix set is dropped")
            mo = b.get("monthOverrides")
            if isinstance(mo, dict):
                for k, v in mo.items():
                    if not (k.isdigit() and 1 <= int(k) <= 12) or not isinstance(v, int) or not (0 <= v <= MAX_AMOUNT_MINOR):
                        report.error(bw, f"monthOverrides {k!r}: {v!r} is not month 1-12 with a valid amount; the whole fix set is dropped")
            s, e = b.get("startsOn"), b.get("endsBefore")
            for f, v in (("startsOn", s), ("endsBefore", e)):
                if v is not None and not is_date(v):
                    report.warn(bw, f"{f} {v!r} is not a yyyy-MM-dd date")
            if isinstance(s, str) and isinstance(e, str) and s >= e:
                report.error(bw, f"startsOn {s} is not before endsBefore {e}; the whole fix set is dropped")
            # A perk's display-only estimate (Benefit.estValueMinor, "Est. US$500"): never counted
            # anywhere. Only on a perk: a credit (capMinor), a counted membership value (valueMinor), a
            # count-only credit (unit) or a protection would show it nowhere. Builds older than the
            # field (card list 1.8.17 and older) ignore all three fields.
            ev = b.get("estValueMinor")
            if ev is not None:
                if not isinstance(ev, int) or isinstance(ev, bool) or ev <= 0:
                    report.error(bw, f"estValueMinor must be a positive whole number of cents (is {ev!r})")
                elif ev > MAX_AMOUNT_MINOR:
                    report.error(bw, f"estValueMinor {ev} out of range; the whole fix set is dropped")
                if cap is not None or kind == "credit":
                    report.error(bw, f"estValueMinor is display-only and never on a credit (capMinor {cap!r}, kind {kind!r}); "
                                     "it would not be shown")
                if b.get("valueMinor") is not None or unit is not None or kind == "protection":
                    report.error(bw, "estValueMinor is for perks only (not with valueMinor, unit or kind \"protection\")")
                if not isinstance(b.get("estValueNote"), str) or not b["estValueNote"].strip():
                    report.error(bw, "estValueMinor needs an estValueNote saying how it was worked out")
            elif b.get("estValueNote") is not None or b.get("estValueSourceURL") is not None:
                report.error(bw, "estValueNote/estValueSourceURL without estValueMinor")
            if b.get("estValueSourceURL") is not None:
                check_link(b.get("estValueSourceURL"), "cardLink", report, f"{bw}.estValueSourceURL", allow_empty=False)
            # A credit that starts after the card's first renewal (Benefit.startsAfterFirstRenewal).
            # Builds older than the field ignore it and count the credit from day one.
            if b.get("startsAfterFirstRenewal") is True and cap is None:
                report.error(bw, "startsAfterFirstRenewal is for credits only (needs capMinor)")
            check_link(b.get("sourceURL"), "cardLink", report, f"{bw}.sourceURL")
            if c.get("market") == "CAN":
                for f in FR_FIELDS_BENEFIT:
                    if isinstance(b.get(f), str):
                        english_used.add(b[f])
        if c.get("market") == "CAN":
            for f in FR_FIELDS_CARD:
                if isinstance(c.get(f), str):
                    english_used.add(c[f])
        # Status grants
        sids = set()
        for j, s in enumerate(c.get("statuses") or []):
            if not isinstance(s, dict):
                continue
            sw = f"{where} status {s.get('id')}"
            if s.get("id") in sids:
                report.error(sw, "duplicate status id on this card; the whole fix set is dropped")
            sids.add(s.get("id"))
            if app.catalog and s.get("programID") not in known_programs:
                report.error(sw, f"unknown status program {s.get('programID')!r}; the whole fix set is dropped")
            check_link(s.get("sourceURL"), "cardLink", report, f"{sw}.sourceURL")
            check_grant_rank(s.get("programID"), s.get("tier"), s.get("rank"), 10, report, sw)
        # Earning rules
        eids = set()
        for j, r in enumerate(c.get("earningRules") or []):
            if not isinstance(r, dict):
                continue
            rw = f"{where} earn {r.get('id')}"
            if r.get("id") in eids:
                report.error(rw, "duplicate earning rule id on this card; the whole fix set is dropped")
            eids.add(r.get("id"))
            rate = r.get("rate")
            if isinstance(rate, (int, float)) and not isinstance(rate, bool) and not (0 <= rate <= 1000):
                report.error(rw, f"rate {rate} out of 0-1000; the whole fix set is dropped")
            if isinstance(r.get("categories"), list) and not r["categories"]:
                report.error(rw, "categories is empty; the whole fix set is dropped")
            if r.get("rewardKind") not in REWARD_KINDS:
                report.error(rw, f"rewardKind must be points or cashback (is {r.get('rewardKind')!r}); the whole fix set is dropped")
            if app.catalog and r.get("programID") not in known_programs:
                report.error(rw, f"unknown programID {r.get('programID')!r}; the whole fix set is dropped")
            cap = r.get("capMinor")
            if isinstance(cap, int) and not (0 <= cap <= MAX_AMOUNT_MINOR):
                report.error(rw, f"capMinor {cap} out of range; the whole fix set is dropped")
            s, e = r.get("startsOn"), r.get("endsBefore")
            if isinstance(s, str) and isinstance(e, str) and s >= e:
                report.error(rw, f"startsOn {s} is not before endsBefore {e}; the whole fix set is dropped")
            plan = r.get("offWhenActivated")
            if plan is not None:
                # Plan switch: the rule stops counting while another rule's activation of the same card is on
                # (Neo: Gas & Grocery off on the Everywhere plan). Catalog.validate rejects the whole card list
                # (so the whole fix set is dropped) unless another rule of the card has that activationID.
                plans = {x.get("activationID") for x in c.get("earningRules") or [] if isinstance(x, dict) and x is not r}
                if r.get("activationID") == plan or plan not in plans:
                    report.error(rw, f"offWhenActivated {plan!r} must be the activationID of another earn rule of this "
                                     "card (not its own); the whole fix set is dropped")
                report.warn(rw, f"offWhenActivated {plan!r}: app builds older than the `offWhenActivated` field ignore it "
                                "and count this rule with the other plan switched on. Check the card list the file "
                                "applies to (catalogVersion and older) knows `offWhenActivated`.")
            check_link(r.get("sourceURL"), "pageLink", report, f"{rw}.sourceURL")
        # Lounge access
        lids = set()
        for j, g in enumerate(c.get("loungeAccess") or []):
            if not isinstance(g, dict):
                continue
            gw = f"{where} loungeAccess {g.get('id')}"
            if g.get("id") in lids:
                report.error(gw, "duplicate lounge grant id on this card; the whole fix set is dropped")
            lids.add(g.get("id"))
            if g.get("provider") in ENUMS["LoungeProvider"] and g["provider"] not in PROVIDERS_15:
                report.error(gw, f"app 1.5 doesn't know the network {g['provider']!r} and would drop this WHOLE CARD. "
                                 f"Take the grant out of the card and put it in `loungeAccessSince16`: {{ {cid!r}: [ ... ] }} (1.5 ignores that key)")
            check_link(g.get("sourceURL"), "cardLink", report, f"{gw}.sourceURL")
            t = g.get("finderURLTemplate")
            if isinstance(t, str):
                check_link(t.replace("{IATA}", "XXX"), "cardLink", report, f"{gw}.finderURLTemplate")

    check_shared_rotation(cards, app, report)

    # 1.6 `loungeAccessSince16`: card id -> lounge grants added to that card. 1.5 ignores the key.
    extra = data.get("loungeAccessSince16", {})
    if not isinstance(extra, dict):
        report.error(f"{W} loungeAccessSince16", "must be { card id: [ lounge grant, ... ] }; the app ignores it")
        extra = {}
    by_id = {c.get("id"): c for c in (app.catalog.get("cards", []) if app.catalog else [])}
    by_id.update({c.get("id"): c for c in cards if isinstance(c, dict)})
    for cid, grants in extra.items():
        where = f"{W} loungeAccessSince16[{cid}]"
        if not isinstance(grants, list) or not grants:
            report.error(where, "must be a list of lounge grants; the app ignores it")
            continue
        if cid not in by_id and (app.catalog or cards):
            (report.error if app.catalog else report.warn)(where, "no card has this id: the grant is never used")
        seen = {g.get("id") for g in (by_id.get(cid, {}).get("loungeAccess") or []) if isinstance(g, dict)}
        for i, g in enumerate(grants):
            for prob in check_struct(g, "LoungeAccessGrant", f"[{i}]"):
                report.error(where, prob + "; the app skips this grant")
            if not isinstance(g, dict):
                continue
            if blank(g.get("id")) or g.get("id") in seen:
                report.error(where, f"[{i}]: id {g.get('id')!r} is blank or already on this card; the app skips this grant")
            seen.add(g.get("id"))
            if g.get("startsOn") is not None and not is_date(g["startsOn"]):
                report.error(where, f"[{i}]: startsOn {g['startsOn']!r} is not a yyyy-MM-dd date")
            check_link(g.get("sourceURL"), "cardLink", report, f"{where}[{i}].sourceURL")
            if isinstance(g.get("finderURLTemplate"), str):
                check_link(g["finderURLTemplate"].replace("{IATA}", "XXX"), "cardLink", report, f"{where}[{i}].finderURLTemplate")

    if not app.catalog:
        report.warn(W, "app repo not found: card programIDs / status programs not checked against the bundled program list")

    # French table
    for k, v in french.items():
        if blank(k) or blank(v):
            report.error(W, f"french entry {k[:60]!r} has an empty English or French side")
        elif k not in english_used:
            report.warn(W, f"french key not used by any Canadian card text in this file (unused): {k[:80]!r}...")
    if app.french is not None:
        missing = [t for t in sorted(english_used) if t and t not in french and t not in app.french]
        if missing:
            report.warn(W, f"{len(missing)} Canadian card text(s) have no French (not in `french` nor bundled catalog-fr.json); "
                           "French users see English. First: " + "; ".join(repr(m[:60]) for m in missing[:3]))

    # Cash-back kind on a program that is a points program in the app
    for pid, p in file_programs.items():
        b = bundled_programs.get(pid)
        if b and isinstance(p, dict) and (p.get("kind") == "cashback") != (b.get("kind") == "cashback"):
            report.warn(W, f"PICKS program {pid!r} kind is {p.get('kind')!r} here but {b.get('kind')!r} in the app's bundled list. "
                           "A cashback program never counts as one of a Free user's 3 picks; check this is intended")
        elif not b and isinstance(p, dict) and p.get("kind") == "cashback" and app.catalog:
            report.warn(W, f"PICKS new program {pid!r} has kind cashback (never counts as a Free pick); check this is a real cash-back program")


def tiers_for(program, statustiers):
    return statustiers.get(program) if program in statustiers else BUILTIN_TIERS.get(program)


STATUS_TIERS_IN_USE = {}


def check_grant_rank(program, tier, rank, scale, report, where):
    """A status grant's rank must equal (tierIndex+1)*scale; 0 = the program's base (member) tier.

    scale 10: card status grants (StatusGrant.rank). scale 1: status match ranks (app/data.json).
    Tiers: StatusTierCatalog built-ins with app/data.json `statusTiers` replacing a program's list.
    """
    if not isinstance(rank, int) or isinstance(rank, bool) or not isinstance(tier, str):
        return
    tiers = tiers_for(program, STATUS_TIERS_IN_USE)
    if not tiers:
        return  # the app has no tier list for this program: nothing to compare with
    idx = tier_index(tiers, tier)
    if rank == 0:
        if idx is not None:
            report.error(where, f"{program} {tier!r} has rank 0 (base tier) but is tier {idx + 1} of {tiers}; rank should be {(idx + 1) * scale}")
        return
    if idx is None:
        expected = rank // scale - 1 if rank % scale == 0 else None
        hint = f" (rank {rank} is {tiers[expected]!r})" if expected is not None and 0 <= expected < len(tiers) else ""
        if expected is None or not (0 <= expected < len(tiers)):
            report.error(where, f"{program} rank {rank} is not a tier rank (tiers are {', '.join(str((i + 1) * scale) for i in range(len(tiers)))}) "
                                f"and {tier!r} is not one of {tiers}")
        else:
            report.error(where, f"{program} tier name {tier!r} does not match the app's tier at rank {rank}{hint}; "
                                "the person's tier will not be marked")
        return
    if rank != (idx + 1) * scale:
        report.error(where, f"{program} {tier!r} is tier {idx + 1} ({tiers[idx]!r}) so its rank must be {(idx + 1) * scale}, not {rank}")


# ---------------------------------------------------------------------------------------------
# lounges/corrections.json
# ---------------------------------------------------------------------------------------------

HOURS_OK = re.compile(
    r"(\d{1,2}(:\d{2})?\s*(a\.?\s?m\.?|p\.?\s?m\.?|h)?\s*[-–—to]+\s*\d{1,2}(:\d{2})?|24\s*hours|24/7|closed|open|"
    r"reopen|varies|vary|flight|departure|arrival|hours|until|noon|midnight|seasonal|temporar|call|see )",
    re.IGNORECASE,
)


def check_lounges(data, app, report):
    W = FILES["lounges"]
    airport_re = re.compile(r"[A-Z]{3}")
    whole = "; the app rejects the WHOLE lounge file"
    for k, t in [("remove", list), ("change", list), ("add", list), ("replaceAirports", dict), ("ratings", list)]:
        if k in data and not isinstance(data[k], t):
            report.error(W, f"`{k}` has the wrong type; the app ignores the whole file")
    remove = data.get("remove") if isinstance(data.get("remove"), list) else []
    change = data.get("change") if isinstance(data.get("change"), list) else []
    add = data.get("add") if isinstance(data.get("add"), list) else []
    repl = data.get("replaceAirports") if isinstance(data.get("replaceAirports"), dict) else {}
    ratings = data.get("ratings") if isinstance(data.get("ratings"), list) else []
    n_entries = len(add) + sum(len(v) for v in repl.values() if isinstance(v, list))
    if n_entries + len(remove) + len(change) > 2000 or len(ratings) > 5000 or len(repl) > 100:
        report.error(W, "too many entries (2,000 entries, 5,000 ratings, 100 replaced airports max)" + whole)
    unknown_airports = set()

    def airport(code, where):
        if not isinstance(code, str) or not airport_re.fullmatch(code):
            report.error(where, f"airport code {code!r} is not 3 upper-case letters" + whole)
        elif app.lounge_airports is not None and code not in app.lounge_airports:
            unknown_airports.add(code)

    def hours(lst, where):
        for h in lst or []:
            if isinstance(h, str) and h.strip() and not HOURS_OK.search(h):
                report.warn(where, f"hours line does not look like opening hours: {h!r}")

    def https_link(u, purpose, where):
        if u is None:
            return
        try:
            p = urlsplit(u) if isinstance(u, str) else None
        except ValueError:
            p = None
        if not p or p.scheme != "https" or not p.hostname:
            report.error(where, f"link {u!r} is not HTTPS" + whole)
            return
        why = url_problem(u, purpose)
        if why:
            report.error(where, f"link {u!r}: {why}; the app drops it")

    def entry(e, where, struct):
        probs = check_struct(e, struct, "entry")
        for p in probs:
            report.error(where, p + "; the app skips this entry (unknown network or missing field)")
        if not isinstance(e, dict):
            return
        name_field = "name"
        if struct == "Change":
            airport(e.get("airport"), where)
            if blank(e.get("name")) or ("newName" in e and e.get("newName") is not None and blank(e.get("newName"))):
                report.error(where, "empty name / newName" + whole)
            https_link(e.get("officialURL"), "loungeLink", where + ".officialURL")
            for j, u in enumerate(e.get("photoURLs") or []):
                https_link(u, "loungePhoto", f"{where}.photoURLs[{j}]")
            hours(e.get("hours"), where)
        elif struct == "Target":
            airport(e.get("airport"), where)
            if blank(e.get(name_field)):
                report.error(where, "empty name" + whole)
        else:
            airport(e.get("airportCode"), where)
            if blank(e.get("name")):
                report.error(where, "empty name" + whole)
            https_link(e.get("officialURL"), "loungeLink", where + ".officialURL")
            for j, u in enumerate(e.get("photoURLs") or []):
                https_link(u, "loungePhoto", f"{where}.photoURLs[{j}]")
            hours(e.get("hours"), where)

    for i, e in enumerate(remove):
        entry(e, f"{W} remove[{i}]", "Target")
    for i, e in enumerate(change):
        entry(e, f"{W} change[{i}] ({e.get('airport') if isinstance(e, dict) else ''} {e.get('name') if isinstance(e, dict) else ''})", "Change")
    for i, e in enumerate(add):
        entry(e, f"{W} add[{i}] ({e.get('airportCode') if isinstance(e, dict) else ''} {e.get('name') if isinstance(e, dict) else ''})", "LoungeCatalogEntry")
    for code, lst in repl.items():
        airport(code, f"{W} replaceAirports[{code!r}]")
        if not isinstance(lst, list):
            report.error(f"{W} replaceAirports[{code!r}]", "must be a list" + whole)
            continue
        for i, e in enumerate(lst):
            where = f"{W} replaceAirports[{code}][{i}]"
            entry(e, where, "LoungeCatalogEntry")
            if isinstance(e, dict) and e.get("airportCode") != code:
                report.error(where, f"airportCode {e.get('airportCode')!r} is not {code}" + whole)
    for i, r in enumerate(ratings):
        where = f"{W} ratings[{i}]"
        for p in check_struct(r, "LoungeRating", "rating"):
            report.error(where, p + "; the app skips this rating")
        if not isinstance(r, dict):
            continue
        rt = r.get("rating")
        if not (isinstance(rt, (int, float)) and 0 < rt <= 5) or blank(r.get("name")) or blank(r.get("source")) \
                or not is_date(r.get("checked")) or not airport_re.fullmatch(str(r.get("airport"))) \
                or (r.get("reviewCount") is not None and not (isinstance(r["reviewCount"], int) and r["reviewCount"] > 0)):
            report.error(where, "rating must be 0-5 with a name, source, 3-letter airport, yyyy-MM-dd checked date and positive reviewCount; the app skips it")
        if r.get("sourceURL") is not None:
            u = r["sourceURL"]
            if not isinstance(u, str) or urlsplit(u).scheme != "https":
                report.error(where, f"sourceURL {u!r} is not HTTPS; the app skips this rating")
            elif url_problem(u, "loungeLink"):
                report.warn(where, f"sourceURL {u!r}: {url_problem(u, 'loungeLink')}")
    # 1.6 `addSince16` (1.5 ignores it): the app skips a bad row on its own, so each is an ERROR here.
    rows16 = data.get("addSince16", [])
    if not isinstance(rows16, list):
        report.error(f"{W} addSince16", "must be a list; 1.6 uses its built-in Air Canada rows instead")
        rows16 = []
    seen16 = set()
    for i, e in enumerate(rows16):
        where = f"{W} addSince16[{i}] ({e.get('airportCode') if isinstance(e, dict) else ''} {e.get('name') if isinstance(e, dict) else ''})"
        skip = "; 1.6 skips this row"
        for pr in check_struct(e, "LoungeCatalogEntry", "entry"):
            report.error(where, pr + skip)
        if not isinstance(e, dict):
            continue
        code, name = e.get("airportCode"), e.get("name")
        if not isinstance(code, str) or not airport_re.fullmatch(code):
            report.error(where, f"airport code {code!r} is not 3 upper-case letters" + skip)
        if blank(name):
            report.error(where, "empty name" + skip)
        u = e.get("officialURL")
        if not isinstance(u, str) or urlsplit(u).scheme != "https" or not urlsplit(u).hostname:
            report.error(where, f"link {u!r} is not HTTPS" + skip)
        elif url_problem(u, "loungeLink"):
            report.error(where, f"link {u!r}: {url_problem(u, 'loungeLink')}; the app swaps in the network's page")
        for j, ph in enumerate(e.get("photoURLs") or []):
            if not isinstance(ph, str) or url_problem(ph, "loungePhoto"):
                report.error(f"{where}.photoURLs[{j}]", f"photo {ph!r} not allowed; the app drops it")
        if "chasePartner" in e and not isinstance(e["chasePartner"], bool):
            report.error(where, "chasePartner must be true or false; the app reads it as true")
        hours(e.get("hours"), where)
        if isinstance(code, str) and isinstance(name, str):
            # Same match as the app's nameKey: case, spacing, dashes and a trailing airport code don't count.
            k = re.sub(r"\s+", " ", re.sub(r"[-\u2013\u2014\u00b7|]", " ", name.lower())).strip()
            if k.endswith(" " + code.lower()):
                k = k[: -len(code) - 1]
            key = (code, e.get("provider"), k)
            if key in seen16:
                report.error(where, "same airport, network and name as an earlier row; the app keeps only the first")
            seen16.add(key)
    if app.lounge_airports is None:
        report.warn(W, "app repo not found: airport codes checked for format only")
    elif unknown_airports:
        report.warn(W, f"airport codes not in the app's bundled lounge list (fine for a new airport, check for typos): "
                       f"{', '.join(sorted(unknown_airports))}")


# ---------------------------------------------------------------------------------------------
# status/benefits.json
# ---------------------------------------------------------------------------------------------

def check_status(data, app, report):
    W = FILES["status"]
    if app.status_benefits:
        b = app.status_benefits.get("updated")
        if is_date(data.get("updated")) and is_date(b) and data["updated"] < b:
            report.error(W, f"`updated` {data['updated']} is older than the app's bundled status-benefits.json ({b}); "
                            "the app will IGNORE this file. Set `updated` to today")
    else:
        report.warn(W, "app repo not found: `updated` not compared with the bundled status-benefits.json")
    progs = data.get("programs")
    if not isinstance(progs, dict):
        report.error(W, "`programs` must be an object; the app ignores the whole file")
        return
    whole = "; one bad program makes the app reject the WHOLE status file"
    if len(progs) > 300:
        report.error(W, "more than 300 programs" + whole)
    for pid, p in progs.items():
        where = f"{W} programs.{pid}"
        if blank(pid) or not isinstance(p, dict):
            report.error(where, "empty id or not an object" + whole)
            continue
        for f in ("sourceName", "sourceURL", "checked"):
            if not isinstance(p.get(f), str):
                report.error(where, f"`{f}` is missing" + whole)
        u = p.get("sourceURL")
        if isinstance(u, str):
            sp = urlsplit(u)
            if sp.scheme != "https" or not sp.hostname:
                report.error(where, f"sourceURL {u!r} is not HTTPS" + whole)
            elif url_problem(u, "statusBenefitSource"):
                report.error(where, f"sourceURL {u!r}: {url_problem(u, 'statusBenefitSource')}; the app drops the link")
        if isinstance(p.get("checked"), str) and len(p["checked"]) != 10:
            report.error(where, f"checked {p['checked']!r} is not yyyy-MM-dd" + whole)
        if p.get("note") and not p.get("noteFR"):
            report.warn(where, "has `note` but no `noteFR`")
        tiers = p.get("tiers")
        if not isinstance(tiers, list) or not tiers or len(tiers) > 12:
            report.error(where, "`tiers` must have 1-12 tiers" + whole)
            continue
        names = [t.get("name") for t in tiers if isinstance(t, dict)]
        if len(set(names)) != len(names):
            report.error(where, "tier names are not unique" + whole)
        for t in tiers:
            if not isinstance(t, dict):
                report.error(where, "a tier is not an object" + whole)
                continue
            tw = f"{where} tier {t.get('name')!r}"
            ben = t.get("benefits")
            if blank(t.get("name")) or not isinstance(ben, list) or not ben or len(ben) > 20 or any(blank(x) for x in ben):
                report.error(tw, "needs a name and 1-20 non-blank benefits" + whole)
                continue
            keys = t.get("keys")
            if keys is not None:
                if not isinstance(keys, list) or len(keys) != len(ben) or any(blank(k) for k in keys):
                    report.error(tw, f"`keys` must have one non-empty key per benefit ({len(ben)})" + whole)
                else:
                    for k in keys:
                        if k.split(".")[0] not in ENUMS["Topic"]:
                            report.warn(tw, f"key {k!r}: topic is not one of {', '.join(ENUMS['Topic'])} (shown under Other)")
            fr = t.get("benefitsFR")
            if not isinstance(fr, list):
                report.error(tw, "`benefitsFR` is missing: French users see English")
            elif len(fr) != len(ben) or any(blank(x) for x in fr):
                report.error(tw, f"`benefitsFR` has {len(fr)} lines for {len(ben)} English lines (or a blank line): French users see English")
            if t.get("qualify") and not t.get("qualifyFR"):
                report.warn(tw, "has `qualify` but no `qualifyFR`")
            for c in t.get("credits") or []:
                if not isinstance(c, dict) or blank(c.get("id")) or not isinstance(c.get("amountMinor"), int) \
                        or not (1 <= c["amountMinor"] <= 10_000_000):
                    report.error(tw, f"credit {c!r}: needs an id and amountMinor 1-10,000,000; the app does not track it")
                elif c.get("period") not in TRACKABLE_STATUS_PERIODS and c.get("period") != "none":
                    report.error(tw, f"credit {c.get('id')!r}: period {c.get('period')!r} is not one of "
                                     f"{', '.join(sorted(TRACKABLE_STATUS_PERIODS))} (or none); the app does not track it")
        # Tier names vs the app's tier list (StatusTierCatalog + app/data.json statusTiers)
        app_tiers = tiers_for(pid, STATUS_TIERS_IN_USE)
        if app_tiers:
            idx = [tier_index(names, a) for a in app_tiers]
            missing = [a for a, i in zip(app_tiers, idx) if i is None]
            for a in missing:
                report.error(where, f"app tier {a!r} has no tier here with the same name; a person with that status gets no benefits shown/marked "
                                    f"(tiers here: {names})")
            found = [i for i in idx if i is not None]
            if found != sorted(found):
                report.error(where, f"tiers are not in the same order as the app's tier list {app_tiers}")
            extra = [n for j, n in enumerate(names) if j not in found and j != 0]
            if extra:
                report.info(where, f"tiers not in the app's tier list (shown, never marked as held): {extra}")


# ---------------------------------------------------------------------------------------------
# app/data.json
# ---------------------------------------------------------------------------------------------

# BiltStatusMatches.builtIn (benefitKey, minTier, programID): the matches people may already have.
BILT_BUILTIN = {("partners.flyingblue", "Platinum", "flying-blue"), ("partners.car", "Silver", "hertz"),
                ("partners.car", "Platinum", "hertz"), ("partners.car", "Platinum", "sixt")}
BILT_PUBLISHED = set()  # the same for the rows of the published app/data.json (filled in main)
BILT_KEYS = set()  # the `keys` of programs.bilt in status/benefits.json (filled in main)


def white_contrast(hex6):
    """WCAG contrast against white (TripTints.contrast)."""
    parts = [int(hex6[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in parts]
    return 1.05 / (0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2] + 0.05)


def check_app(data, app, report):
    W = FILES["app"]

    def section_error(sec, where, msg):
        report.error(f"{W} {where}", f"{msg}. One bad entry makes the app DROP THE WHOLE `{sec}` section (the built-in table is used)")

    def entry_error(where, msg):
        report.error(f"{W} {where}", f"{msg}; the app drops this entry")

    def typed(sec, t):
        v = data.get(sec)
        if v is None:
            return None
        if not isinstance(v, t):
            report.error(W, f"`{sec}` has the wrong JSON type; the app drops the whole section")
            return None
        return v

    counted = 0
    for sec in ["storeChains", "pointsGuySources", "frequentMilerSources", "partnerNames", "statusMatchRules",
                "statusMatchCards", "pointValueNames", "homeCities", "bestUses"]:
        v = data.get(sec)
        counted += len(v) if isinstance(v, list) else 0
    for sec in ["princeOfTravelSources", "princeOfTravelPartners", "statusProgramNames", "statusTiers", "retiredCards",
                "nearbyCities", "sources", "liveLounges", "liveLounges16"]:
        v = data.get(sec)
        counted += len(v) if isinstance(v, dict) else 0
    tp = data.get("transferPartners")
    if isinstance(tp, dict):
        counted += sum(len(v) for v in tp.values() if isinstance(v, list))
    if counted > 5000:
        report.error(W, f"{counted} entries in the counted sections (max 5,000); the app ignores the whole file")

    # statusTiers first: other rank checks use it.
    st = typed("statusTiers", dict) or {}
    for k, v in st.items():
        if blank(k) or not isinstance(v, list) or not v or any(blank(x) for x in v):
            section_error("statusTiers", f"statusTiers.{k}", "needs a program id and a non-empty list of non-blank tier names")
        elif len(set(v)) != len(v):
            report.warn(f"{W} statusTiers.{k}", "has a repeated tier name")

    tp = typed("transferPartners", dict) or {}
    for src, lst in tp.items():
        if blank(src) or not isinstance(lst, list):
            section_error("transferPartners", f"transferPartners.{src}", "empty source id or not a list")
            continue
        for i, p in enumerate(lst):
            if not isinstance(p, dict) or blank(p.get("id")) or blank(p.get("name")) or \
                    not all(isinstance(p.get(f), int) and not isinstance(p.get(f), bool) and 1 <= p[f] <= 100_000 for f in ("from", "to")) \
                    or blank(p.get("category")) or blank(p.get("unit")):
                section_error("transferPartners", f"transferPartners.{src}[{i}]", "needs id, name, category, unit and from/to 1-100,000")

    for i, ch in enumerate(typed("storeChains", list) or []):
        if not isinstance(ch, dict) or not isinstance(ch.get("match"), list) or not ch["match"] or any(blank(m) for m in ch["match"]) \
                or ch.get("category") not in ENUMS["Category"]:
            section_error("storeChains", f"storeChains[{i}]", "needs a non-empty match list and a known card Category")
        elif "name" in ch and blank(ch.get("name")):
            report.warn(f"{W} storeChains[{i}]", "has a blank name (1.6 search shows the match instead)")

    npt = typed("nearbyPlaceTypes", dict) or {}
    for k, v in npt.items():
        if not k.startswith("MKPOICategory") or len(k) <= len("MKPOICategory") or v not in ENUMS["Category"]:
            report.warn(f"{W} nearbyPlaceTypes.{k}", "needs an MKPOICategory raw value and a known card Category; the app ignores it")

    rules = typed("statusMatchRules", list) or []
    for i, r in enumerate(rules):
        where = f"statusMatchRules[{i}]"
        if not isinstance(r, dict):
            section_error("statusMatchRules", where, "not an object")
            continue
        req = {"source": str, "minRank": int, "destProgram": str, "destRank": int, "dest": str, "instant": bool, "detail": str}
        bad = [f for f, t in req.items() if not isinstance(r.get(f), t) or (t is int and isinstance(r.get(f), bool))]
        if bad or blank(r.get("source")) or blank(r.get("destProgram")) or blank(r.get("dest")) \
                or r.get("minRank", 0) < 0 or r.get("destRank", 0) < 0:
            section_error("statusMatchRules", where, f"missing/blank/wrong-type fields {bad or ''} or a negative rank")
            continue
        if r.get("countries") is not None:
            if not isinstance(r["countries"], list) or any(c not in ("US", "CA") for c in r["countries"]):
                section_error("statusMatchRules", where, f"countries {r['countries']!r}: only \"US\" and \"CA\" are used")
        if r.get("url") is not None:
            check_link(r["url"], "statusMatchPage", report, f"{W} {where}.url")
        check_grant_rank(r["destProgram"], r["dest"], r["destRank"], 1, report, f"{W} {where} dest")

    for i, c in enumerate(typed("statusMatchCards", list) or []):
        where = f"statusMatchCards[{i}]" + (f" ({c.get('name')})" if isinstance(c, dict) else "")
        if not isinstance(c, dict) or blank(c.get("name")) or not isinstance(c.get("grants"), list):
            section_error("statusMatchCards", where, "needs a name and a grants list")
            continue
        if c.get("country") is not None and c["country"] not in ("US", "CA"):
            section_error("statusMatchCards", where, f"country {c['country']!r} must be \"US\" or \"CA\"")
        if isinstance(c.get("mqd"), int) and c["mqd"] < 0:
            section_error("statusMatchCards", where, "mqd is negative")
        for j, g in enumerate(c["grants"]):
            gw = f"{where} grants[{j}]"
            if not isinstance(g, dict) or blank(g.get("program")) or blank(g.get("tier")) \
                    or not isinstance(g.get("rank"), int) or isinstance(g.get("rank"), bool) or g["rank"] < 0:
                section_error("statusMatchCards", gw, "needs program, tier and a rank >= 0")
                continue
            check_grant_rank(g["program"], g["tier"], g["rank"], 1, report, f"{W} {gw}")

    for i, r in enumerate(typed("partnerStatuses", list) or []):
        where = f"partnerStatuses[{i}]"
        req = {"source": str, "minRank": int, "destProgram": str, "destRank": int, "dest": str, "link": bool}
        if not isinstance(r, dict) or any(not isinstance(r.get(f), t) or (t is int and isinstance(r.get(f), bool)) for f, t in req.items()):
            entry_error(where, "needs source, minRank, destProgram, destRank, dest and link (true/false)")
            continue
        if blank(r["source"]) or blank(r["destProgram"]) or blank(r["dest"]) or r["source"] == r["destProgram"] \
                or not (1 <= r["minRank"] <= 99) or not (1 <= r["destRank"] <= 99):
            entry_error(where, "blank names, same source and dest program, or a rank outside 1-99")
            continue
        if isinstance(r.get("detail"), str) and len(r["detail"]) > 400:
            report.warn(f"{W} {where}", "detail is longer than 400 characters (cut short)")
        if r.get("url") is not None:
            check_link(r["url"], "statusMatchPage", report, f"{W} {where}.url")
        check_grant_rank(r["destProgram"], r["dest"], r["destRank"], 1, report, f"{W} {where} dest")

    for k, v in (typed("statusProgramNames", dict) or {}).items():
        if blank(k) or blank(v):
            section_error("statusProgramNames", f"statusProgramNames.{k}", "blank id or name")
    for k, v in (typed("statusMatchPrograms", dict) or {}).items():
        if blank(k) or not isinstance(v, bool):
            section_error("statusMatchPrograms", f"statusMatchPrograms.{k}", "blank id or not true/false")

    # 1.6: the Bilt partner statuses. Any bad row: the app uses its built-in list (nobody loses a status).
    if "biltStatusMatches" in data:
        rules = typed("biltStatusMatches", list)
        if not rules or len(rules) > 60:
            section_error("biltStatusMatches", "biltStatusMatches", "needs 1-60 matches (leave the key out for the built-in list; end a match with endsBefore)")
        known = {p.get("id") for p in app.catalog.get("programs", [])} if app.catalog else set(STATUS_TIERS_IN_USE)
        seen = set()
        for i, r in enumerate(rules or []):
            where = f"biltStatusMatches[{i}]"
            if not isinstance(r, dict) or not isinstance(r.get("benefitKey"), str) or not re.fullmatch(r"partners\..+", r["benefitKey"]) \
                    or r.get("minTier") not in ("Blue", "Silver", "Gold", "Platinum") or blank(r.get("programID")) or blank(r.get("level")) \
                    or not isinstance(r.get("needsSwitch"), bool):
                section_error("biltStatusMatches", where, "needs benefitKey (partners.…), minTier (Blue, Silver, Gold, Platinum), programID, level and needsSwitch (true/false)")
                continue
            for f in ("startsOn", "endsBefore"):
                if r.get(f) is not None and not is_date(r[f]):
                    section_error("biltStatusMatches", where, f"{f} {r[f]!r} is not a yyyy-MM-dd date")
            if is_date(r.get("startsOn")) and is_date(r.get("endsBefore")) and r["endsBefore"] <= r["startsOn"]:
                report.error(f"{W} {where}", f"endsBefore {r['endsBefore']} is not after startsOn {r['startsOn']}: the match never counts")
            if BILT_KEYS and r["benefitKey"] not in BILT_KEYS:
                report.error(f"{W} {where}", f"benefitKey {r['benefitKey']!r} is not a benefit of bilt in status/benefits.json: there would be no switch for it")
            if r["programID"] not in known:
                report.error(f"{W} {where}", f"programID {r['programID']!r} is not a program in the app; the match does nothing")
            elif r["level"] not in (STATUS_TIERS_IN_USE.get(r["programID"]) or [r["level"]]):
                report.error(f"{W} {where}", f"level {r['level']!r} is not one of {STATUS_TIERS_IN_USE[r['programID']]}; the match does nothing")
            key = (r["benefitKey"], r["minTier"], r["programID"])
            if key in seen:
                report.error(f"{W} {where}", "same benefitKey, minTier and programID as an earlier match")
            seen.add(key)
    else:
        seen = set(BILT_BUILTIN)  # no key: the app's built-in list
    for key, tier, pid in sorted((BILT_BUILTIN | BILT_PUBLISHED) - seen):
        report.error(f"{W} biltStatusMatches", f"the match {key} / {tier} / {pid} was taken out: people who have the status could lose it, "
                                               "drop a level or keep it for good. Leave the row in and end it with endsBefore")

    # 1.6: status tier colours, over the app's own. White words stand on them.
    colors = typed("statusTierColors", dict) or {}
    if len(colors) > 100:
        section_error("statusTierColors", "statusTierColors", "more than 100 programs")
    for pid, tiers in colors.items():
        if not isinstance(tiers, dict) or not tiers or len(tiers) > 20:
            entry_error(f"statusTierColors.{pid}", "needs 1-20 tiers: { tier name: { light, dark } }")
            continue
        names = STATUS_TIERS_IN_USE.get(pid)
        if names is None:
            report.error(f"{W} statusTierColors.{pid}", "the app has no tier list for this program id (add it to statusTiers)")
        for tier, c in tiers.items():
            where = f"statusTierColors.{pid}.{tier}"
            if names is not None and tier.lower() not in [n.lower() for n in names]:
                report.error(f"{W} {where}", f"is not one of {names}; the colour is never used")
            if not isinstance(c, dict) or any(not re.fullmatch(r"[0-9A-Fa-f]{6}", str(c.get(k))) for k in ("light", "dark")):
                entry_error(where, "needs light and dark, 6 hex digits each (no #)")
                continue
            for k in ("light", "dark"):
                if white_contrast(c[k]) < 5.6:
                    entry_error(f"{where}.{k}", f"{c[k]} is too light for white words ({white_contrast(c[k]):.1f}:1, at least 5.6:1)")

    # 1.6: the day premium Aeroplan cards open Maple Leaf Lounges worldwide.
    if "aeroplanLoungesWorldwideFrom" in data and not is_date(data["aeroplanLoungesWorldwideFrom"]):
        report.error(f"{W} aeroplanLoungesWorldwideFrom", f"{data['aeroplanLoungesWorldwideFrom']!r} is not a yyyy-MM-dd date; the app uses its built-in one")

    tt = typed("tripTints", dict) or {}
    if len(tt) > 300:
        section_error("tripTints", "tripTints", "more than 300 entries")
    for k, v in tt.items():
        if not (k == "default" or re.fullmatch(r"[A-Z]{2}", k)) or not (isinstance(v, str) and re.fullmatch(r"[0-9A-Fa-f]{6}", v)):
            section_error("tripTints", f"tripTints.{k}", "key must be \"default\" or a 2-letter upper-case country; value RRGGBB")
    for sec in ("tripPhotos", "tripPhotosTall"):
        tbl = typed(sec, dict) or {}
        if len(tbl) > 300:
            report.error(f"{W} {sec}", "more than 300 entries; the app drops the whole section")
        for k, v in tbl.items():
            # A state or province ("US-MI") from 1.6; 1.5 leaves those entries out, one by one.
            if not re.fullmatch(r"[A-Z]{2}(-[A-Z]{2})?", k):
                entry_error(f"{sec}.{k}", "key must be an upper-case country code (US) or state/province code (US-MI)")
            check_link(v, "loungePhoto", report, f"{W} {sec}.{k}", allow_empty=False)

    rl = typed("referralLinks", dict) or {}
    if len(rl) > 300:
        report.warn(f"{W} referralLinks", "more than 300 links: the app keeps the first 300 by card id")
    for k, v in rl.items():
        if not (0 < len(k) <= 120 and re.fullmatch(r"[A-Za-z0-9._-]+", k)):
            entry_error(f"referralLinks.{k}", "card id must be letters, digits, - _ . (max 120)")
        check_link(v, "referral", report, f"{W} referralLinks.{k}", allow_empty=False)
        if app.catalog is not None and k not in {c.get("id") for c in app.catalog.get("cards", [])} \
                and k not in {c.get("id") for c in CURRENT_CARD_IDS}:
            report.warn(f"{W} referralLinks.{k}", "card id is not in the bundled card list or cards/corrections.json (link never shown)")

    for i, e in enumerate(typed("loungeNetworkPartners", list) or []):
        where = f"loungeNetworkPartners[{i}]"
        if not isinstance(e, dict) or e.get("network") not in ENUMS["LoungeProvider"] or not isinstance(e.get("airlines"), list) \
                or not e["airlines"] or len(e["airlines"]) > 80 or any(not airline_code(a) for a in e["airlines"]):
            entry_error(where, "needs a known lounge network and 1-80 two-character airline codes")
    def terminal_list(v):
        return isinstance(v, list) and v and len(v) <= 12 and all(isinstance(t, str) and t.strip() and len(t.strip()) <= 80 for t in v)
    for i, e in enumerate(typed("airlineTerminals", list) or []):
        where = f"airlineTerminals[{i}]"
        # `terminals`: lounges (app 1.5+, which drops a row without it). `checkpointTerminals`:
        # the security card only (app 1.6+). A row needs one or both; a list that is there must be good.
        ok = isinstance(e, dict) and isinstance(e.get("airport"), str) and re.fullmatch(r"[A-Za-z]{3}", e["airport"].strip() or "") \
            and isinstance(e.get("airlines"), list) and e["airlines"] and len(e["airlines"]) <= 60 \
            and (e["airlines"] == ["*"] or all(airline_code(a) for a in e["airlines"])) \
            and ("terminals" in e or "checkpointTerminals" in e) \
            and all(terminal_list(e[k]) for k in ("terminals", "checkpointTerminals") if k in e)
        if not ok:
            entry_error(where, "needs a 3-letter airport, airline codes (or [\"*\"]) and 1-12 names in terminals and/or checkpointTerminals")
    seen_airside = set()
    for i, e in enumerate(typed("airsideConnectedAirports", list) or []):
        where = f"airsideConnectedAirports[{i}]"
        code = e.get("airport") if isinstance(e, dict) else None
        if not (isinstance(code, str) and re.fullmatch(r"[A-Z]{3}", code)):
            entry_error(where, "needs a 3-letter upper-case airport (app 1.6+ drops the entry)")
            continue
        if code in seen_airside:
            report.warn(f"{W} {where}", f"{code} is listed twice")
        seen_airside.add(code)
        if not isinstance(e.get("url"), str) or not e["url"].startswith("https://"):
            report.warn(f"{W} {where}", "no https url: name the airport's own page that shows the airside connection")

    ac = typed("airlineCityAirports", dict) or {}
    if len(ac) > 300:
        section_error("airlineCityAirports", "airlineCityAirports", "more than 300 rows")
    for k, row in ac.items():
        if not (k == "*" or airline_code(k)) or not isinstance(row, dict) or len(row) > 200 or \
                any(blank(c) or not (isinstance(a, str) and re.fullmatch(r"[A-Z]{3}", a)) for c, a in row.items()):
            section_error("airlineCityAirports", f"airlineCityAirports.{k}", "airline code (or *) -> city -> 3-letter airport")
    al = typed("airlines", dict) or {}
    if len(al) > 600:
        section_error("airlines", "airlines", "more than 600 entries")
    for k, v in al.items():
        if not airline_code(k) or blank(v) or len(v) > 60 or "\n" in v:
            section_error("airlines", f"airlines.{k}", "2-character airline code -> name (max 60, one line)")
    # 1.6: flight status (the app also checks its built-in airline sites and Google hosts).
    fs = typed("flightStatus", dict)
    if fs is not None:
        def link_ok(v, google):
            if not isinstance(v, dict) or not isinstance(v.get("url"), str):
                return False
            for u in (v.get("url"), v.get("urlFR")):
                if u is None:
                    continue
                if not isinstance(u, str) or not u.startswith("https://") or "wikipedia" in u.lower():
                    return False
                # The app fills only these; any other {...} drops the link (1.6: {number}, {yyyymmdd} added).
                rest = re.sub(r"\{(flight|number|date|yyyymmdd)\}", "", u)
                if "{" in rest or "}" in rest:
                    return False
                if google and (not u.startswith(("https://google.com/", "https://www.google.com/", "https://www.google.ca/")) or "{flight}" not in u):
                    return False
            return True
        if not isinstance(fs.get("enabled"), bool):
            section_error("flightStatus", "flightStatus.enabled", "true or false")
        if "google" in fs and not link_ok(fs["google"], True):
            section_error("flightStatus", "flightStatus.google", "{ url, urlFR? } on Google with {flight}")
        al = fs.get("airlines", {})
        for k, v in (al.items() if isinstance(al, dict) else []):
            if not airline_code(k) or not link_ok(v, False):
                section_error("flightStatus", f"flightStatus.airlines.{k}", "airline code -> { url (https), urlFR? }; placeholders {flight} {number} {date} {yyyymmdd} only")

    # 1.6: Live Status and Find by Route ask the owner's own Cloudflare Worker (LiveStatusSettings); 1.5 ignores the section.
    live = typed("liveStatus", dict)
    if live is not None:
        if not isinstance(live.get("enabled"), bool):
            report.error(f"{W} liveStatus.enabled", "must be true or false; anything else turns Live Status OFF")
        address = live.get("url")
        parts = urlsplit(address) if isinstance(address, str) else None
        if parts is None or parts.scheme != "https" or not re.fullmatch(r"([a-z0-9-]+\.)*cardwingapp\.com|cardwing-live\.ahmed-test95\.workers\.dev", parts.netloc) \
                or parts.path not in ("", "/") or parts.query or parts.fragment:
            report.error(f"{W} liveStatus.url", "must be https on cardwingapp.com or the Worker in RemoteURLPolicy.liveStatusDomains, with no path; the app asks nothing (Live Status and Find by Route OFF)")
    if (typed("features", dict) or {}).get("routeSearch") is True and not (live or {}).get("enabled"):
        report.warn(f"{W} features.routeSearch", "Find by Route also needs liveStatus on")

    # 1.6: airport delays (the FAA's airport status file). The app turns the feature off for a url that is
    # not https on its built-in FAA hosts, clamps the two times and ignores unknown keys; 1.5 ignores the section.
    ast = typed("airportStatus", dict)
    if ast is not None:
        where = f"{W} airportStatus"
        if not isinstance(ast.get("enabled"), bool):
            report.error(f"{where}.enabled", "must be true or false; anything else turns airport delays OFF")
        why = url_problem(ast.get("url"), "airportStatus")
        if why:
            report.error(f"{where}.url", f"{why}; the app fetches nothing (airport delays OFF)")
        elif any(ch in ast["url"] for ch in "?#{}%\\") or ".." in urlsplit(ast["url"]).path.split("/"):
            report.error(f"{where}.url", "must be a plain address: no ?query, #fragment, {placeholder}, % or .. (nothing about the user is sent); the app fetches nothing (airport delays OFF)")
        for key, low, high in (("cacheSeconds", 60, 3600), ("staleSeconds", 120, 7200)):
            v = ast.get(key)
            if v is None and key == "staleSeconds":
                continue
            if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
                report.error(f"{where}.{key}", f"must be a whole number from {low} to {high} (seconds)")
        # The values the app really uses: no staleSeconds means 900 (AirportStatus.defaultStaleSeconds).
        cache, stale = ast.get("cacheSeconds"), ast.get("staleSeconds", 900)
        if all(isinstance(v, int) and not isinstance(v, bool) for v in (cache, stale)) and stale < cache:
            report.error(f"{where}.cacheSeconds", f"is longer than staleSeconds ({stale}{'' if 'staleSeconds' in ast else ', the default'}): "
                         "a phone would keep a file it may no longer show and read the FAA's again every minute; keep cacheSeconds at or under staleSeconds")
        src = ast.get("source")
        if not isinstance(src, str) or not src.strip() or len(src) > 40 or "\n" in src:
            report.error(f"{where}.source", "must be a short name (1-40 characters, one line), e.g. \"FAA\"")
        for extra in sorted(set(ast) - {"enabled", "url", "cacheSeconds", "staleSeconds", "source"}):
            report.warn(f"{where}", f"unknown key {extra!r} (the app ignores it): a typo?")
        if ast.get("enabled") is False:
            report.warn(where, "enabled is false: airport delays are OFF for everyone")

    for i, s in enumerate(typed("pointsGuySources", list) or []):
        if not isinstance(s, dict) or any(blank(s.get(f)) for f in ("match", "id", "name")):
            section_error("pointsGuySources", f"pointsGuySources[{i}]", "needs match, id and name")
    for i, s in enumerate(typed("frequentMilerSources", list) or []):
        if not isinstance(s, dict) or any(blank(s.get(f)) for f in ("match", "id", "name")):
            section_error("frequentMilerSources", f"frequentMilerSources[{i}]", "needs match, id and name")
    for i, s in enumerate(typed("partnerNames", list) or []):
        if not isinstance(s, dict) or any(blank(s.get(f)) for f in ("match", "id")):
            section_error("partnerNames", f"partnerNames[{i}]", "needs match and id")
    for k, v in (typed("princeOfTravelSources", dict) or {}).items():
        if blank(k) or not isinstance(v, dict) or blank(v.get("id")) or blank(v.get("name")):
            section_error("princeOfTravelSources", f"princeOfTravelSources.{k}", "needs id and name")
    for k, v in (typed("princeOfTravelPartners", dict) or {}).items():
        if blank(k) or blank(v):
            section_error("princeOfTravelPartners", f"princeOfTravelPartners.{k}", "blank key or value")
    for i, s in enumerate(typed("pointValueNames", list) or []):
        if not isinstance(s, dict) or blank(s.get("name")) or not isinstance(s.get("ids"), list) or not s["ids"] or any(blank(x) for x in s["ids"]):
            section_error("pointValueNames", f"pointValueNames[{i}]", "needs a name and non-blank ids")
    for k, v in (typed("retiredCards", dict) or {}).items():
        if blank(k) or blank(v) or k == v:
            section_error("retiredCards", f"retiredCards.{k}", "blank ids or a card retired into itself")
    for i, c in enumerate(typed("homeCities", list) or []):
        if not isinstance(c, dict) or blank(c.get("city")) or not isinstance(c.get("airports"), list) or not c["airports"] \
                or any(not (isinstance(a, str) and re.fullmatch(r"[A-Z]{3}", a)) for a in c["airports"]):
            section_error("homeCities", f"homeCities[{i}]", "needs a city and 3-letter airport codes")
    for k, v in (typed("nearbyCities", dict) or {}).items():
        if blank(k) or not isinstance(v, list) or any(blank(x) for x in v):
            section_error("nearbyCities", f"nearbyCities.{k}", "blank city")
    uses = typed("bestUses", list) or []
    ids = [u.get("id") for u in uses if isinstance(u, dict)]
    if len(set(ids)) != len(ids):
        section_error("bestUses", "bestUses", "repeated id")
    for i, u in enumerate(uses):
        where = f"bestUses[{i}]"
        if not isinstance(u, dict):
            section_error("bestUses", where, "not an object")
            continue
        kind = u.get("kind")
        cabin_ok = (u.get("cabin") is None) if kind == "hotel" else (u.get("cabin") in ("economy", "premium", "business", "first"))
        need = ["id", "programID", "programName", "title", "titleFR", "why", "whyFR", "tip", "tipFR", "unit", "unitFR", "sourceName"]
        if any(blank(u.get(f)) for f in need) or kind not in ("flight", "hotel") or not cabin_ok \
                or (u.get("points") is not None) == (u.get("rule") is not None) or (u.get("rule") is None) != (u.get("ruleFR") is None) \
                or (isinstance(u.get("points"), int) and u["points"] <= 0) or not is_date(u.get("checked")) \
                or urlsplit(str(u.get("sourceURL"))).scheme != "https":
            section_error("bestUses", where, "missing EN/FR text, bad kind/cabin, points XOR rule, date or HTTPS source")
            continue
        check_link(u.get("sourceURL"), "bestUseSource", report, f"{W} {where}.sourceURL")
    src_keys = {"princeOfTravel", "pointsGuyBonuses", "frequentMiler", "flytrippers", "flyingBluePromos", "pointValues"}
    for k, v in (typed("sources", dict) or {}).items():
        if k not in src_keys or not isinstance(v, dict):
            section_error("sources", f"sources.{k}", f"unknown key (known: {', '.join(sorted(src_keys))})")
        elif v.get("url") is not None and urlsplit(str(v["url"])).scheme != "https":
            section_error("sources", f"sources.{k}", "url must be HTTPS")
    for sec in ("liveLounges", "liveLounges16"):
        for k, v in (typed(sec, dict) or {}).items():
            if k not in ENUMS["LoungeProvider"] or not isinstance(v, bool):
                section_error(sec, f"{sec}.{k}", "unknown lounge network or not true/false")
            elif sec == "liveLounges" and k not in PROVIDERS_15:
                section_error(sec, f"{sec}.{k}", "app 1.5 doesn't know this network; use liveLounges16")
    feats = typed("features", dict) or {}
    for k, v in feats.items():
        if k in ENUMS["OptInFeature"]:
            if not isinstance(v, bool):
                report.warn(f"{W} features.{k}", "only `true` turns this on; anything else leaves it off")
        elif k not in ENUMS["Feature"]:
            report.warn(f"{W} features.{k}", f"unknown switch (ignored). Known: {', '.join(ENUMS['Feature'] + ENUMS['OptInFeature'])}")
        elif v is not False:
            report.warn(f"{W} features.{k}", "only `false` does anything (switches can only turn a feature off)")
    tb = typed("transferBonuses", dict)
    if tb is not None:
        for i, b in enumerate(tb.get("bonuses") or []):
            where = f"transferBonuses.bonuses[{i}]"
            if not isinstance(b, dict) or blank(b.get("source")) or blank(b.get("destination")) \
                    or not isinstance(b.get("percent"), int) or not (1 <= b["percent"] <= 200) or not is_date(b.get("expires")):
                entry_error(where, "needs source, destination, percent 1-200 and a yyyy-MM-dd expiry")
                continue
            check_link(b.get("sourceURL"), "transferBonusSource", report, f"{W} {where}.sourceURL", allow_empty=False)
    pv = typed("pointValues", dict)
    if pv is not None:
        for cur in ("USD", "CAD"):
            for pid, cents in (pv.get(cur) or {}).items():
                if not isinstance(cents, (int, float)) or isinstance(cents, bool) or not (0.05 <= cents <= 10):
                    entry_error(f"pointValues.{cur}.{pid}", f"{cents!r} cents is outside 0.05-10")

    # Profile badges: only `proOnly: true` is allowed (checked with the gating keys).
    prof = data.get("profile")
    if prof is not None and isinstance(prof, dict):
        for i, b in enumerate(prof.get("badges") or []):
            if isinstance(b, dict) and "proOnly" not in b and not b.get("hidden"):
                report.warn(f"{W} profile.badges[{i}] ({b.get('id')})",
                            "no `proOnly`: a remote badge REPLACES the bundled one, so it is shown to Free users. "
                            "If the bundled badge is Pro-only, add \"proOnly\": true")

    if "notice" in data:
        report.error(f"{W} notice", "notices go in app/notices.json; no app version shows one from this file")


def airline_code(s):
    return isinstance(s, str) and len(s) == 2 and all(c.isascii() and (c.isupper() or c.isdigit()) for c in s) \
        and any(c.isalpha() for c in s)


NOTICE_LINK = re.compile(r"(?i)(://|\bwww\.|@|\b(mailto|tel|sms|itms[a-z-]*):|\b[a-z0-9-]+\.(com|ca|net|org|io|app|co|ly|me|info|biz|link|page|site|xyz|gg|us|fr)\b)")


NOTICE_KEYS = {"id", "title", "titleFR", "body", "bodyFR", "action", "actionFR", "details", "detailsFR",
               "button", "minAppVersion", "maxAppVersion", "until"}
NOTICE_BUTTONS = ("update", "terms", "privacy", "subscription")  # RemoteAppData.Notice.Place


def check_notices(data, report):
    """app/notices.json: the box at the top of the Wallet (RemoteAppData.NoticeFeed)."""
    W = FILES["notices"]
    notices = data.get("notices")
    if not isinstance(notices, list):
        report.error(W, "`notices` must be a list (empty = no box in the app)")
        return
    if len(notices) > 20:
        report.error(W, "more than 20 notices: the app keeps the first 20")
    seen = set()
    for i, n in enumerate(notices):
        where = f"{W} notices[{i}] ({n.get('id') if isinstance(n, dict) else '?'})"
        check_notice(n, where, report)
        if isinstance(n, dict) and isinstance(n.get("id"), str):
            if n["id"] in seen:
                report.error(where, "same `id` as another notice; the app keeps only the first")
            seen.add(n["id"])


def check_notice(n, where, report):
    if not isinstance(n, dict):
        report.error(where, "must be an object; the app skips this notice")
        return
    probs = []

    def text(obj, key, mx, name, needed=True):
        t = obj.get(key)
        if t is None and not needed:
            return
        if not isinstance(t, str) or not t.strip():
            probs.append(f"`{name}` is missing, blank or not text")
        elif len(t) > mx:
            probs.append(f"`{name}` is {len(t)} characters, over {mx}")
        elif re.search(r"\[[^\]]*\]|YYYY", t):
            report.error(where, f"`{name}` still has a blank from the template: people would see it. Fill it in now")
        elif NOTICE_LINK.search(t):
            probs.append(f"`{name}` has a link, e-mail or web address (not allowed): {NOTICE_LINK.search(t).group(0)!r}")

    text(n, "id", 64, "id")
    if isinstance(n.get("id"), str) and "\n" in n["id"]:
        probs.append("`id` has a new line")
    for key, mx in (("title", 80), ("titleFR", 80), ("body", 400), ("bodyFR", 400)):
        text(n, key, mx, key)
    for key in ("action", "actionFR"):
        text(n, key, 400, key, needed=False)
    if (n.get("action") is None) != (n.get("actionFR") is None):
        probs.append("`action` and `actionFR` go together")
    counts = []
    for key in ("details", "detailsFR"):
        rows = n.get(key)
        if rows is None:
            rows = []
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            probs.append(f"`{key}` must be a list of {{\"heading\", \"text\"}}")
            continue
        counts.append(len(rows))
        for k, row in enumerate(rows):
            text(row, "heading", 80, f"{key}[{k}].heading")
            text(row, "text", 3000, f"{key}[{k}].text")
    if len(counts) == 2 and counts[0] != counts[1]:
        probs.append(f"`details` has {counts[0]} parts and `detailsFR` {counts[1]}: they must match")
    if counts and max(counts) > 12:
        probs.append("over 12 `details` parts")
    if not is_date(n.get("until")):
        probs.append("`until` is not yyyy-MM-dd")
    elif n["until"] < datetime.date.today().isoformat():
        report.warn(where, f"`until` {n['until']} is in the past: nobody sees this notice")
    for f in ("minAppVersion", "maxAppVersion"):
        v = n.get(f)
        if v is not None and not (isinstance(v, str) and re.fullmatch(r"\d+(\.\d+){0,3}", v.strip())):
            probs.append(f"`{f}` {v!r} is not a version like 1.6 or 1.6.2")
    b = n.get("button")
    if b is not None and not isinstance(b, str):
        probs.append("`button` must be text")
    elif b is not None and b not in NOTICE_BUTTONS:
        report.warn(where, f"unknown button {b!r} (the notice shows without it). Known: {', '.join(NOTICE_BUTTONS)}")
    for extra in sorted(set(n) - NOTICE_KEYS):
        report.warn(where, f"unknown key {extra!r} (the app ignores it): a typo?")
    for p in probs:
        report.error(where, p + "; the app skips this notice")
    report.info(where, "shown to everyone, Free included: it must not promise a Pro feature. "
                       f"{n.get('title')!r} | {n.get('titleFR')!r}")


CURRENT_CARD_IDS = []


# ---------------------------------------------------------------------------------------------
# Pick diff: what changes Free users' 3 picks (compared with the last push)
# ---------------------------------------------------------------------------------------------

# ---------------------------------------------------------------------------------------------
# app/security-waits.json and app/security-typical.json (app 1.6+; SecurityWaitConfig.swift)
# ---------------------------------------------------------------------------------------------

SW_LIMITS = {"airports": 60, "checkpoints": 20, "lanes": 20, "sources": 16, "hints": 20, "feedKeys": 40}  # SecurityWaitConfig.max*
SW_TTL = (60, 600)          # SecurityWaitConfig.ttlRange (the app clamps; outside is a WARN)
SW_STALE = (120, 3600)      # SecurityWaitConfig.staleRange
SW_BUFFER = (0, 240)        # SecurityWaitConfig.bufferRange
SW_COUNTRIES = {"CA", "US"}
SW_TYPICAL_PREFIX = "https://raw.githubusercontent.com/asfour360/cardwing-data/"


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def check_security_waits(data, app, report):
    """SecurityWaitConfig.decode: lenient per source and per airport, so most problems drop one
    entry (ERROR: the airport would silently disappear) rather than the whole file."""
    W = FILES["waits"]
    kinds, lanes_known = set(ENUMS["SecurityWaitParserKind"]), set(ENUMS["SecurityLane"])
    programs, scopes_known = set(ENUMS["TrustedProgram"]), set(ENUMS["FlightScope"])

    if not isinstance(data.get("enabled"), bool):
        report.error(W, "`enabled` must be true or false (missing = off: nothing is shown)")
    elif data["enabled"] is False:
        report.info(W, "`enabled` is false: security waits are off in every app")
    countries = data.get("countries")
    if not isinstance(countries, dict):
        report.error(W, "`countries` must be an object like {\"CA\": true, \"US\": true} (a country missing is off)")
        countries = {}
    for c, on in countries.items():
        if c not in SW_COUNTRIES:
            report.error(W, f"countries.{c}: only CA and US are known; the app ignores it")
        elif not isinstance(on, bool):
            report.error(W, f"countries.{c} must be true or false")
    st = data.get("staleAfterSeconds")
    if st is not None and (not is_int(st) or not SW_STALE[0] <= st <= SW_STALE[1]):
        report.warn(W, f"staleAfterSeconds {st!r}: the app clamps it to {SW_STALE[0]}-{SW_STALE[1]}")
    tu = data.get("typicalURL")
    if tu is not None and (not isinstance(tu, str) or not tu.startswith(SW_TYPICAL_PREFIX) or "?" in tu
                           or ".." in tu[len(SW_TYPICAL_PREFIX):].split("/")):
        report.error(W, f"typicalURL must be in this repo ({SW_TYPICAL_PREFIX}...); the app uses its built-in URL instead")

    sources = data.get("sources")
    if not isinstance(sources, dict) or not sources:
        report.error(W, "`sources` must be a non-empty object")
        sources = {}
    if len(sources) > SW_LIMITS["sources"]:
        report.error(W, f"{len(sources)} sources: the app reads the first {SW_LIMITS['sources']} (by id) only")
    good_sources = {}
    for sid, src in sources.items():
        where = f"{W} sources.{sid}"
        if not re.fullmatch(r"[a-z0-9_-]{1,32}", sid):
            report.error(where, "id must be 1-32 lowercase letters, digits, - or _; the app drops it")
            continue
        if not isinstance(src, dict):
            report.error(where, "must be an object; the app drops it")
            continue
        ok = True
        if src.get("kind") not in kinds:
            report.error(where, f"kind {src.get('kind')!r} is not a reader built into the app ({', '.join(sorted(kinds))}); "
                                "the source and its airports are dropped (a new page format needs an app update)")
            ok = False
        tpl = src.get("urlTemplate")
        if not isinstance(tpl, str) or len(tpl) > 300:
            report.error(where, "urlTemplate must be a string of at most 300 characters")
            ok = False
        else:
            sample = tpl.replace("{slug}", "x")
            if "{" in sample or "}" in sample:
                report.error(where, "urlTemplate: only {slug} may be filled in")
                ok = False
            else:
                prob = url_problem(sample, "securityWait")
                if prob:
                    report.error(where, f"urlTemplate: {prob} (a new site needs an app update and a privacy policy update)")
                    ok = False
        ttl = src.get("ttlSeconds")
        if ttl is not None and (not is_int(ttl) or not SW_TTL[0] <= ttl <= SW_TTL[1]):
            report.warn(where, f"ttlSeconds {ttl!r}: the app clamps it to {SW_TTL[0]}-{SW_TTL[1]} (default 180)")
        if "enabled" in src and not isinstance(src["enabled"], bool):
            report.error(where, "enabled must be true or false; the app drops the source")
            ok = False
        if src.get("enabled") is False:
            report.info(where, "switched off: nothing is fetched for its airports (typical values still show)")
        if ok:
            good_sources[sid] = src

    airports = data.get("airports")
    if not isinstance(airports, list) or not airports:
        report.error(W, "`airports` must be a non-empty list")
        airports = []
    if len(airports) > SW_LIMITS["airports"]:
        report.error(W, f"{len(airports)} airports: the app reads the first {SW_LIMITS['airports']} only")
    seen = set()
    lounge_terminals = {}
    if app.ok:
        lounges = app._json("Resources/lounges.json")
        for e in (lounges or {}).get("lounges", []):
            if isinstance(e, dict) and isinstance(e.get("terminal"), str):
                lounge_terminals.setdefault(e.get("airportCode"), set()).add(e["terminal"])
    for i, a in enumerate(airports):
        where = f"{W} airports[{i}]"
        if not isinstance(a, dict):
            report.error(where, "must be an object; the app drops it")
            continue
        code = a.get("code")
        where = f"{W} airports[{i}] {code}"
        if not isinstance(code, str) or not re.fullmatch(r"[A-Z]{3}", code):
            report.error(where, "code must be 3 capital letters; the app drops the airport")
            continue
        if code in seen:
            report.error(where, "duplicate airport: the app uses the first one only")
            continue
        seen.add(code)
        if a.get("country") not in SW_COUNTRIES:
            report.error(where, "country must be CA or US; the app drops the airport")
        elif countries.get(a["country"]) is not True:
            report.info(where, f"country {a['country']} is off: the airport shows nothing")
        sid = a.get("source")
        src = good_sources.get(sid)
        if src is None:
            report.error(where, f"source {sid!r} is missing or dropped; the app drops the airport")
        elif "{slug}" in src["urlTemplate"]:
            slug = a.get("slug")
            if not isinstance(slug, str) or not re.fullmatch(r"[a-z0-9-]{1,100}", slug):
                report.error(where, "slug must be lowercase letters, digits and hyphens (the source's URL needs it); the app drops the airport")
        cps = a.get("checkpoints", [])
        if not isinstance(cps, list):
            report.error(where, "checkpoints must be a list; the app drops the airport")
            continue
        if len(cps) > SW_LIMITS["checkpoints"]:
            report.error(where, f"{len(cps)} checkpoints: over {SW_LIMITS['checkpoints']}, the app drops the airport")
        if not cps:
            report.warn(where, "no checkpoints: every feed row shows airport-wide and Trips show nothing")
        keys = set()
        for j, cp in enumerate(cps):
            cw = f"{where} checkpoints[{j}]"
            if not isinstance(cp, dict) or not isinstance(cp.get("key"), str) or not cp["key"].strip() or len(cp["key"].strip()) > 80:
                report.error(cw, "needs a key (the source's exact checkpoint name, 1-80 characters); the app drops it")
                continue
            if cp["key"] != cp["key"].strip():
                report.warn(cw, "key has spaces at an end: the app trims it")
            if cp["key"].strip() in keys:
                report.error(cw, f"duplicate key {cp['key']!r}: the app keeps the first")
            keys.add(cp["key"].strip())
            sc = cp.get("scopes")
            if sc is not None and (not isinstance(sc, list) or not sc or any(x not in scopes_known for x in sc)):
                report.error(cw, f"scopes must be a non-empty list of {sorted(scopes_known)}; the app drops the checkpoint")
            if "catsaPlus" in cp and not isinstance(cp["catsaPlus"], bool):
                report.error(cw, "catsaPlus must be true or false; the app drops the checkpoint")
            if "hidden" in cp and not isinstance(cp["hidden"], bool):
                report.error(cw, "hidden must be true or false; the app drops the checkpoint")
            t = cp.get("terminal")
            if t is not None:
                if not isinstance(t, str) or not t.strip() or len(t) > 80:
                    report.error(cw, "terminal must be a short string (or left out for the whole airport)")
                elif code in lounge_terminals and not any(t.lower() in lt.lower() or lt.lower() in t.lower() for lt in lounge_terminals[code]):
                    report.info(cw, f"terminal {t!r} matches no lounge terminal at {code} "
                                    f"({', '.join(sorted(lounge_terminals[code]))}): check the spelling if that terminal has lounges")
        lns = a.get("lanes", [])
        if not isinstance(lns, list):
            report.error(where, "lanes must be a list")
            lns = []
        for j, ln in enumerate(lns[:SW_LIMITS["lanes"]]):
            lw = f"{where} lanes[{j}]"
            if not isinstance(ln, dict) or ln.get("lane") not in lanes_known or ln.get("lane") == "general":
                report.error(lw, f"lane must be one of {sorted(lanes_known - {'general'})}; the app drops it")
                continue
            sc = ln.get("scopes")
            if sc is not None and (not isinstance(sc, list) or not sc or any(x not in scopes_known for x in sc)):
                report.error(lw, "scopes must be a non-empty list of known scopes; the app drops it")
            ts = ln.get("terminals")
            if ts is not None and (not isinstance(ts, list) or not all(isinstance(x, str) and x.strip() for x in ts)):
                report.error(lw, "terminals must be a list of names")
        if len(lns) > SW_LIMITS["lanes"]:
            report.error(where, f"over {SW_LIMITS['lanes']} lanes: the app reads the first {SW_LIMITS['lanes']}")
        fks = a.get("feedKeys")
        if fks is not None:
            if not isinstance(fks, dict) or not fks:
                report.error(where, "feedKeys must be a non-empty object {\"feed row\": {\"checkpoint\": key, \"lane\": lane}}")
            else:
                if len(fks) > SW_LIMITS["feedKeys"]:
                    report.error(where, f"over {SW_LIMITS['feedKeys']} feedKeys: the app reads the first {SW_LIMITS['feedKeys']} (by key)")
                for fk, target in fks.items():
                    fw = f"{where} feedKeys.{fk}"
                    if not isinstance(fk, str) or not fk.strip() or len(fk.strip()) > 80:
                        report.error(fw, "feed row name must be 1-80 characters; the app drops it")
                        continue
                    if not isinstance(target, dict) or not isinstance(target.get("checkpoint"), str) or not target["checkpoint"].strip():
                        report.error(fw, "needs {\"checkpoint\": key}; the app drops it")
                        continue
                    if "lane" in target and target["lane"] not in lanes_known:
                        report.error(fw, f"lane must be one of {sorted(lanes_known)}; the app drops it")
                    if target["checkpoint"].strip() not in keys:
                        report.error(fw, f"checkpoint {target['checkpoint']!r} is not in this airport's checkpoints; its values show airport-wide and never on Trips")

    pl = data.get("programLanes")
    if not isinstance(pl, dict) or not pl:
        report.error(W, "programLanes must say which lanes each confirmed program opens; without it no faster lane shows")
        pl = {}
    for prog, by_country in pl.items():
        where = f"{W} programLanes.{prog}"
        if prog not in programs:
            report.error(where, f"unknown program (known: {sorted(programs)}); the app ignores it")
            continue
        if not isinstance(by_country, dict):
            report.error(where, "must be an object {\"CA\": [lanes], \"US\": [lanes]}; the app ignores it")
            continue
        for c, lst in by_country.items():
            if c not in SW_COUNTRIES or not isinstance(lst, list) or any(x not in lanes_known or x == "general" for x in lst):
                report.error(f"{where}.{c}", "must be CA/US with a list of known lanes (not general); the app ignores the program")
    hints = data.get("programHints", [])
    if not isinstance(hints, list):
        report.error(W, "programHints must be a list")
        hints = []
    if len(hints) > SW_LIMITS["hints"]:
        report.error(W, f"over {SW_LIMITS['hints']} programHints: the app reads the first {SW_LIMITS['hints']}")
    for j, h in enumerate(hints):
        where = f"{W} programHints[{j}]"
        if not isinstance(h, dict) or h.get("program") not in programs:
            report.error(where, "needs a known program; the app drops it")
            continue
        if "country" in h and h["country"] not in SW_COUNTRIES:
            report.error(where, "country must be CA or US (or left out for both); the app drops it")
        w = h.get("words")
        if not isinstance(w, list) or not w or not all(isinstance(x, str) and x.strip() for x in w):
            report.error(where, "words must be a non-empty list of strings; the app drops it")
    bas = data.get("beAtSecurity")
    buf = bas.get("bufferMinutes") if isinstance(bas, dict) else None
    if not isinstance(buf, dict):
        report.error(W, "beAtSecurity.bufferMinutes is missing: \"Be at security by\" never shows")
        buf = {}
    for k, m in buf.items():
        if k not in scopes_known:
            report.error(f"{W} beAtSecurity.bufferMinutes.{k}", f"unknown scope (known: {sorted(scopes_known)}); the app ignores it")
        elif not is_int(m) or not SW_BUFFER[0] <= m <= SW_BUFFER[1]:
            report.error(f"{W} beAtSecurity.bufferMinutes.{k}", f"must be a whole number of minutes {SW_BUFFER[0]}-{SW_BUFFER[1]}; the app ignores it")
    for k in ("domestic", "international"):
        if k not in buf:
            report.warn(W, f"beAtSecurity.bufferMinutes has no {k} value: \"Be at security by\" does not show for those flights")
    lv = data.get("levels")
    if lv is not None:
        if not isinstance(lv, dict):
            report.error(f"{W} levels", "must be an object {\"enabled\": bool, \"url\": \"...\"}; the app ignores it (levels stay on)")
        else:
            if "enabled" in lv and not isinstance(lv["enabled"], bool):
                report.error(f"{W} levels.enabled", "must be true or false; the app ignores the whole levels section")
            if lv.get("enabled") is False:
                report.info(W, "levels.enabled is false: no \"Usually busy\" levels anywhere")
            u = lv.get("url")
            if u is not None and (not isinstance(u, str) or not u.startswith(SW_TYPICAL_PREFIX) or "?" in u or ".." in u):
                report.error(f"{W} levels.url", f"must be a file in {SW_TYPICAL_PREFIX}...; the app uses the default instead")
            for extra in set(lv) - {"enabled", "url"}:
                report.warn(f"{W} levels", f"unknown key {extra!r} (the app ignores it)")
    lm = bas.get("loungeMinimumMinutes") if isinstance(bas, dict) else None
    if lm is None:
        report.warn(W, "beAtSecurity.loungeMinimumMinutes is missing: no extra lounge time before a flight with lounge access")
    elif not is_int(lm):
        report.error(f"{W} beAtSecurity.loungeMinimumMinutes", "must be a whole number: otherwise the app drops the whole "
                                                               "beAtSecurity section (no \"Be at security by\" anywhere)")
    elif not SW_BUFFER[0] <= lm <= SW_BUFFER[1]:
        report.error(f"{W} beAtSecurity.loungeMinimumMinutes", f"must be {SW_BUFFER[0]}-{SW_BUFFER[1]} minutes; the app ignores it")


def check_security_typical(data, waits, report):
    """SecurityTypicalTable.decode. A bad cell is read as null (no value that hour), a bad row
    (not 24 cells) or a bad airport is ignored: all ERROR here, since nothing should be lost."""
    W = FILES["typical"]
    try:
        from zoneinfo import ZoneInfo
    except ImportError:          # Python < 3.9
        ZoneInfo = None
    configured = {}
    if isinstance(waits, dict):
        for a in waits.get("airports") or []:
            if isinstance(a, dict) and isinstance(a.get("code"), str):
                configured[a["code"]] = {c.get("key") for c in a.get("checkpoints") or [] if isinstance(c, dict)}
    airports = data.get("airports")
    if not isinstance(airports, dict):
        report.error(W, "`airports` must be an object (empty until samples exist)")
        return
    if not airports:
        report.info(W, "no typical values yet: airports show live values only (run scripts/sample_waits.py, then scripts/build_typical.py)")
    if len(airports) > SW_LIMITS["airports"]:
        report.error(W, f"{len(airports)} airports: over {SW_LIMITS['airports']}")
    for code, a in airports.items():
        where = f"{W} airports.{code}"
        if not re.fullmatch(r"[A-Z]{3}", code) or not isinstance(a, dict):
            report.error(where, "key must be 3 capital letters and the value an object; the app ignores it")
            continue
        tz = a.get("tz")
        if not isinstance(tz, str):
            report.error(where, "tz (IANA time zone) is missing; the app ignores the airport")
        elif ZoneInfo is not None:
            try:
                ZoneInfo(tz)
            except Exception:
                report.error(where, f"tz {tz!r} is not a known time zone; the app ignores the airport")
        if code not in configured:
            report.warn(where, "not in app/security-waits.json: the app never shows it")
        cps = a.get("checkpoints")
        if not isinstance(cps, dict) or not cps:
            report.error(where, "checkpoints must be a non-empty object; the app ignores the airport")
            continue
        if len(cps) > SW_LIMITS["checkpoints"]:
            report.error(where, f"{len(cps)} checkpoints: over {SW_LIMITS['checkpoints']}")
        for key, week in cps.items():
            cw = f"{where}.checkpoints[{key!r}]"
            if code in configured and key not in configured[code]:
                report.warn(cw, "not a checkpoint key of this airport in app/security-waits.json: shown airport-wide, never on Trips")
            if not isinstance(week, dict):
                report.error(cw, "must be an object with wkd/sat/sun (and optional days)")
                continue
            rows = [(k, week[k]) for k in ("wkd", "sat", "sun") if k in week]
            days = week.get("days", {})
            if not isinstance(days, dict):
                report.error(cw, "days must be an object keyed mon..sun")
                days = {}
            for d, row in days.items():
                if d not in ("mon", "tue", "wed", "thu", "fri", "sat", "sun"):
                    report.error(cw, f"days.{d}: unknown day; the app ignores it")
                else:
                    rows.append((f"days.{d}", row))
            for extra in set(week) - {"wkd", "sat", "sun", "days"}:
                report.error(cw, f"unknown key {extra!r}")
            if not rows:
                report.error(cw, "no wkd/sat/sun/days rows; the app ignores it")
            for name, row in rows:
                if not isinstance(row, list) or len(row) != 24:
                    report.error(f"{cw}.{name}", "must be a list of 24 cells (hours 0-23 local); the app ignores the row")
                    continue
                for h, cell in enumerate(row):
                    if cell is None:
                        continue
                    if not (isinstance(cell, list) and len(cell) == 2 and all(is_int(x) for x in cell)
                            and 0 <= cell[0] <= cell[1] <= 240 and cell[0] % 5 == 0 and cell[1] % 5 == 0):
                        report.error(f"{cw}.{name}[{h}]", f"{json.dumps(cell)}: a cell is [lo, hi] minutes, multiples of 5, "
                                                          "0-240, lo <= hi, or null; the app reads it as null")


SL_LIMITS = {"airports": 400, "checkpoints": 30, "text": 80}   # SecurityLevelTable.max*


def check_security_levels(data, report):
    """SecurityLevelTable.decode: lenient per airport and per checkpoint (a bad one is dropped).
    Everything that would be dropped is an ERROR here. The table must come from
    scripts/build_levels.py, so `generatedFrom` (source, window, date) is required."""
    W = FILES["levels"]
    try:
        from zoneinfo import ZoneInfo
    except ImportError:          # Python < 3.9
        ZoneInfo = None
    gf = data.get("generatedFrom")
    if not isinstance(gf, dict):
        report.error(W, "generatedFrom is missing: say which TSA data and window built it (scripts/build_levels.py writes it)")
    else:
        for k in ("source", "via", "window", "generatedOn", "method"):
            if k not in gf:
                report.error(f"{W} generatedFrom", f"{k} is missing")
        win = gf.get("window")
        if isinstance(win, dict):
            if not (is_date(win.get("from")) and is_date(win.get("to")) and win["from"] <= win["to"]):
                report.error(f"{W} generatedFrom.window", "from/to must be yyyy-MM-dd dates, from <= to")
            elif is_date(data.get("updated")):
                age = (datetime.date.fromisoformat(data["updated"]) - datetime.date.fromisoformat(win["to"])).days
                if age > 400:
                    report.warn(W, f"the newest TSA week is {age} days older than `updated` ({win['to']}): "
                                   "rebuild with newer weeks when they can be had")
        elif "window" in gf:
            report.error(f"{W} generatedFrom.window", "must be an object {from, to, weeks}")
    airports = data.get("airports")
    if not isinstance(airports, dict):
        report.error(W, "`airports` must be an object (empty when no TSA data was built)")
        return
    if not airports:
        report.info(W, "no levels yet: run scripts/build_levels.py download, then build")
    if len(airports) > SL_LIMITS["airports"]:
        report.error(W, f"{len(airports)} airports: over {SL_LIMITS['airports']} (the app reads the first ones only)")
    for code, a in airports.items():
        where = f"{W} airports.{code}"
        if not re.fullmatch(r"[A-Z]{3}", code) or not isinstance(a, dict):
            report.error(where, "key must be 3 capital letters and the value an object; the app ignores it")
            continue
        tz = a.get("tz")
        if not isinstance(tz, str):
            report.error(where, "tz (IANA time zone) is missing; the app ignores the airport")
        elif ZoneInfo is not None:
            try:
                ZoneInfo(tz)
            except Exception:
                report.error(where, f"tz {tz!r} is not a known time zone; the app ignores the airport")
        for extra in set(a) - {"tz", "checkpoints"}:
            report.error(where, f"unknown key {extra!r}")
        cps = a.get("checkpoints")
        if not isinstance(cps, list) or not cps:
            report.error(where, "checkpoints must be a non-empty list; the app ignores the airport")
            continue
        if len(cps) > SL_LIMITS["checkpoints"]:
            report.error(where, f"{len(cps)} checkpoints: over {SL_LIMITS['checkpoints']} (the app keeps the first ones)")
        seen = set()
        for i, cp in enumerate(cps):
            cw = f"{where}.checkpoints[{i}]"
            if not isinstance(cp, dict):
                report.error(cw, "must be an object {key, name, terminal?, week}")
                continue
            key = cp.get("key")
            if not isinstance(key, str) or not key.strip() or len(key.strip()) > SL_LIMITS["text"]:
                report.error(cw, f"key must be TSA's checkpoint name, 1-{SL_LIMITS['text']} characters; the app drops it")
            elif key.strip() in seen:
                report.error(cw, f"duplicate key {key!r}; the app keeps the first")
            else:
                seen.add(key.strip())
            for f in ("name", "terminal"):
                v = cp.get(f)
                if v is not None and (not isinstance(v, str) or len(v.strip()) > SL_LIMITS["text"]):
                    report.error(f"{cw}.{f}", f"must be text up to {SL_LIMITS['text']} characters")
            if not isinstance(cp.get("name"), str):
                report.warn(cw, "no name: the app shows the TSA key")
            week = cp.get("week")
            if not isinstance(week, str) or len(week) != 168 or set(week) - set("qmb."):
                report.error(f"{cw}.week", "must be 168 letters q/m/b/. (Monday 00:00 to Sunday 23:00 local); the app drops it")
            elif "b" not in week:
                report.warn(f"{cw}.week", "never busy: no peak time to show")
            for extra in set(cp) - {"key", "name", "terminal", "week"}:
                report.error(cw, f"unknown key {extra!r}")


def pick_diff(cur, base, base_ref, report):
    W = FILES["cards"]
    if base is None:
        report.warn(W, f"pick diff skipped: no base copy at {base_ref!r} (use --base <ref>)")
        return

    def cards_by_id(d):
        return {c.get("id"): c for c in (d.get("cards") or []) if isinstance(c, dict)}

    def grants(c):
        return sorted((s.get("programID"), s.get("tier"), s.get("rank"), s.get("automatic"))
                      for s in (c.get("statuses") or []) if isinstance(s, dict))

    a, b = cards_by_id(base), cards_by_id(cur)
    changes = 0
    for cid in sorted(set(a) | set(b), key=str):
        if cid not in a:
            report.warn(W, f"PICKS card {cid!r} is new in this file: programIDs {b[cid].get('programIDs')}, "
                           f"status grants {[g[:3] for g in grants(b[cid])]}. Check the Free pick count is what you expect")
            changes += 1
            continue
        if cid not in b:
            report.warn(W, f"PICKS card {cid!r} was removed from this file: the app's built-in programIDs/statuses come back for it")
            changes += 1
            continue
        pa, pb = a[cid].get("programIDs") or [], b[cid].get("programIDs") or []
        if pa != pb:
            report.warn(W, f"PICKS card {cid!r} programIDs changed {pa} -> {pb}: changes Free users' 3 picks")
            changes += 1
        ga, gb = grants(a[cid]), grants(b[cid])
        if ga != gb:
            removed = [g for g in ga if g not in gb]
            added = [g for g in gb if g not in ga]
            report.warn(W, f"PICKS card {cid!r} status grants changed: removed {removed} added {added} "
                           "(program, tier, rank, automatic): changes Free users' 3 picks")
            changes += 1
    pa = {p.get("id"): p for p in (base.get("programs") or []) if isinstance(p, dict)}
    pb = {p.get("id"): p for p in (cur.get("programs") or []) if isinstance(p, dict)}
    for pid in sorted(set(pa) | set(pb), key=str):
        ka = pa.get(pid, {}).get("kind") if pid in pa else None
        kb = pb.get(pid, {}).get("kind") if pid in pb else None
        if pid in pa and pid in pb and ka != kb and "cashback" in (ka, kb):
            report.warn(W, f"PICKS program {pid!r} kind changed {ka!r} -> {kb!r}: a cashback program never counts as a Free pick")
            changes += 1
        elif pid not in pa and kb == "cashback":
            report.warn(W, f"PICKS program {pid!r} added with kind cashback (never counts as a Free pick)")
            changes += 1
    report.info(W, f"pick diff vs {base_ref}: {changes} change(s) that affect Free picks")


def country_scope_check(cur, report):
    """A card whose `everything` rule is limited to some countries (`countries` not empty) needs an
    unscoped rule (`countries` empty = every country, RewardsEngine.rank) for `everything` or
    `foreignCurrency`; otherwise Best Card shows it abroad as "No verified earning rate" instead of its real rate."""
    W = FILES["cards"]
    for c in cur.get("cards") or []:
        if not isinstance(c, dict):
            continue
        rules = [r for r in c.get("earningRules") or [] if isinstance(r, dict)]
        scoped = [r for r in rules if "everything" in (r.get("categories") or []) and r.get("countries")]
        if scoped and not any(not r.get("countries") and set(r.get("categories") or []) & {"everything", "foreignCurrency"}
                              for r in rules):
            report.warn(f"{W} cards {c.get('id')!r}", f"`everything` rule(s) {[r.get('id') for r in scoped]} are limited to "
                        "some countries but the card has no unscoped `everything` or `foreignCurrency` rule: add one "
                        "(rate 0 when purchases elsewhere earn nothing)")


def fx_check(cur, base, base_ref, report):
    """Every card added or changed in this file since `base_ref` must state its foreign transaction fee
    (`foreignTransactionFeePercent`, a number: 0 = no fee; Models.swift `CardDefinition.foreignFee`
    reads a missing value as unknown). Confirm it on the issuer's own page before adding or changing a card.
    Cards not touched are only counted."""
    W = FILES["cards"]
    base_cards = {} if base is None else {c.get("id"): c for c in (base.get("cards") or []) if isinstance(c, dict)}
    if base is None:
        report.warn(W, f"FX check: no base copy at {base_ref!r}; every card is checked as changed")
    touched = missing_untouched = 0
    for c in cur.get("cards") or []:
        if not isinstance(c, dict):
            continue
        fee = c.get("foreignTransactionFeePercent")
        ok = isinstance(fee, (int, float)) and not isinstance(fee, bool) and 0 <= fee <= 10
        if base_cards.get(c.get("id")) != c:
            touched += 1
            if not ok:
                report.error(f"{W} cards {c.get('id')!r}", "card added or changed without `foreignTransactionFeePercent` "
                             "(a number from 0 to 10; 0 = no foreign transaction fee): confirm the fee on the issuer's page and set it")
        elif not ok:
            missing_untouched += 1
    report.info(W, f"FX check vs {base_ref}: {touched} card(s) added or changed (all must state the fee); "
                   f"{missing_untouched} untouched card(s) without a stated fee")


# ---------------------------------------------------------------------------------------------
# Hotel brands (hotels/brands.json, from hotels/brands/<id>.json)
# ---------------------------------------------------------------------------------------------

def check_hotel_brands(data, data_dir, app, report):
    W = FILES["hotelbrands"]
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    sys.dont_write_bytecode = True
    import build_hotel_brands
    try:
        expected = build_hotel_brands.combined(data_dir)
    except (ValueError, KeyError, OSError) as e:
        report.error(W, f"hotels/brands/*.json can't be read: {e}")
        return
    if data != expected:
        report.error(W, "does not match hotels/brands/*.json: run python3 scripts/build_hotel_brands.py")
    hotel_ids = None
    if app.ok and isinstance(app.catalog, dict):
        hotel_ids = {p.get("id") for p in app.catalog.get("programs", []) if isinstance(p, dict) and p.get("kind") == "hotel"}
    seen = {}
    for prog in data.get("programs", []) if isinstance(data.get("programs"), list) else []:
        pid = prog.get("id") if isinstance(prog, dict) else None
        where = f"{W} {pid!r}"
        if hotel_ids is not None and pid not in hotel_ids:
            report.error(where, "not a hotel program id in the app's catalog")
        src = os.path.join(data_dir, "hotels", "brands", f"{pid}.json")
        try:
            with open(src, encoding="utf-8") as f:
                urls = json.load(f).get("source") or []
        except (OSError, ValueError):
            urls = []
        if prog.get("brands") and not urls:
            report.error(where, "brands without `source` URLs (official brand pages only)")
        for u in urls:
            if not isinstance(u, str) or not u.startswith("https://") or "wikipedia.org" in u:
                report.error(where, f"source {u!r}: must be an official https page, never Wikipedia")
        for b in prog.get("brands", []):
            name = b.get("name") if isinstance(b, dict) else None
            if not isinstance(name, str) or not norm_words(name):
                report.error(where, f"brand without a name: {b!r}")
                continue
            match = b.get("match")
            if match is not None and (not isinstance(match, list) or not match
                                      or not all(isinstance(m, str) and norm_words(m) for m in match)):
                report.error(where, f"brand {name!r}: `match` must be a list of non-empty strings")
                match = None
            for text in (match or [name]) + ([name] if match else []):
                key = norm_words(text)
                if key in seen and seen[key] != pid:
                    report.error(where, f"{text!r} (brand {name!r}) is also under {seen[key]!r}: a brand belongs to one program")
                seen[key] = pid
            site = b.get("website")
            if site is not None and (not isinstance(site, str) or not site.startswith("https://")):
                report.error(where, f"brand {name!r}: website must be https")
    if hotel_ids is not None:
        missing = sorted(hotel_ids - {p.get("id") for p in data.get("programs", []) if isinstance(p, dict)})
        if missing:
            report.warn(W, f"no brands file for hotel program(s): {', '.join(missing)}")
    report.info(W, f"{sum(len(p.get('brands', [])) for p in data.get('programs', []))} brand(s) in {len(data.get('programs', []))} program(s)")


# ---------------------------------------------------------------------------------------------
# Airport maps (airports/map.json and airports/gates/<CODE>-<revision>.json; app 1.6+; GateMaps.swift)
# ---------------------------------------------------------------------------------------------

ROOM_KINDS = {"multiFaith", "prayer", "chapel", "reflection", "meditation", "quiet", "sensory"}  # AirportRoom.Kind
ROOM_KEYS = {"airport", "kind", "name", "terminal", "place", "side", "hours", "features", "confirmed", "url"}
PLACE_KEYS = {"airport", "near", "area", "spot", "building", "gates", "lat", "lon"}
PIN_NEAR_METERS = 5_000  # GateMap.point(own:…)


def number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def valid_place(lat, lon):
    """GateMap.validPlace."""
    return number(lat) and number(lon) and -90 <= lat <= 90 and -180 <= lon <= 180 and not (lat == 0 and lon == 0)


def meters(a, b):
    north = (a[0] - b[0]) * 111_320
    east = (a[1] - b[1]) * 111_320 * math.cos(math.radians(a[0]))
    return math.hypot(north, east)


def check_gate_file(path, code, bundled, report, where):
    """One replaced gate file: what GateMap.replacement refuses, and rows its decoder would drop. The map, or None."""
    refuse = "; the app keeps its own gates"
    try:
        with open(path, "rb") as f:
            raw = f.read()
        g = load_json_text(raw.decode("utf-8"), where, report)
    except OSError:
        report.error(where, "is listed in gateFiles but there is no such file" + refuse)
        return None
    except ValueError as e:
        report.error(where, f"not valid JSON: {e}" + refuse)
        return None
    if len(raw) > MAX_GATE_FILE_BYTES:
        report.error(where, f"is {len(raw):,} bytes, over the app's {MAX_GATE_FILE_BYTES:,} limit" + refuse)
    if not isinstance(g, dict) or g.get("airport") != code:
        report.error(where, f"`airport` must be {code!r}" + refuse)
        return None
    if g.get("source") != "OpenStreetMap" or g.get("license") != "ODbL":
        report.error(where, "`source` must be \"OpenStreetMap\" and `license` \"ODbL\": the map's credit says so" + refuse)
    points, refs = [], set()
    for sec, name in (("gates", "ref"), ("terminals", "name"), ("places", "name")):
        rows = g.get(sec, [])
        if not isinstance(rows, list):
            report.error(f"{where} {sec}", "must be a list" + refuse)
            return None
        for i, r in enumerate(rows):
            if not isinstance(r, dict) or blank(r.get(name)) or not number(r.get("lat")) or not number(r.get("lon")):
                report.error(f"{where} {sec}[{i}]", f"needs {name}, lat and lon" + refuse)
                return None
            if not valid_place(r["lat"], r["lon"]):
                report.error(f"{where} {sec}[{i}]", f"{r['lat']}, {r['lon']} is not a place on Earth; the app drops it")
                continue
            points.append((r["lat"], r["lon"]))
            if sec == "gates":
                key = re.sub(r"[^A-Z0-9]", "", r["ref"].upper())
                if key in refs or len(r["ref"]) > 8:
                    report.error(f"{where} gates[{i}]", f"gate {r['ref']!r} is there twice or longer than 8 characters")
                refs.add(key)
    if not refs:
        report.error(where, "has no gates" + refuse)
        return None
    if any(meters(points[0], p) > 15_000 for p in points):
        report.error(where, "has places more than 15 km apart: check the coordinates")
    if bundled and len(g["gates"]) * 2 < len(bundled.get("gates", [])):
        report.error(where, f"has {len(g['gates'])} gates, under half of the app's {len(bundled['gates'])}" + refuse)
    return g


def check_airport_map(data, data_dir, files, app, report):
    W = FILES["airportmap"]
    code_re = re.compile(r"[A-Z]{3}")
    if not is_date(data.get("roomsChecked")):
        report.error(W, "`roomsChecked` must be the yyyy-MM-dd day the rooms were last checked (the pop-up shows its month)")
    for extra in sorted(set(data) - {"format", "version", "updated", "note", "roomsChecked", "gateFiles", "rooms", "roomPins", "loungePins"}):
        report.warn(W, f"unknown key {extra!r} (the app ignores it): a typo?")

    own = app.airport_map or {}
    if is_date(data.get("updated")) and is_date(own.get("updated")) and data["updated"] < own["updated"]:
        report.error(W, f"`updated` {data['updated']} is older than the app's built-in file ({own['updated']}): the app ignores this whole file")

    bundled = {}

    def app_gates(code):
        if code not in bundled:
            path = os.path.join(app.path or "", "Resources", "GateMaps", f"{code}.json")
            bundled[code] = None
            if app.ok and os.path.isfile(path):
                with open(path, encoding="utf-8") as f:
                    bundled[code] = json.load(f)
        return bundled[code]

    # The replaced gate files: only the airports listed here are downloaded.
    gate_files, replaced = data.get("gateFiles", {}), {}
    if not isinstance(gate_files, dict):
        report.error(W, "`gateFiles` must be { airport: revision }; the app uses its own gates")
        gate_files = {}
    for code, rev in gate_files.items():
        if not code_re.fullmatch(code) or not isinstance(rev, int) or isinstance(rev, bool) or not 1 <= rev <= 9_999:
            report.error(f"{W} gateFiles.{code}", "needs a 3-letter upper-case airport and a revision from 1 to 9999; the app drops this entry")
            continue
        rel = f"airports/gates/{code}-{rev}.json"
        g = check_gate_file(os.path.join(data_dir, rel), code, app_gates(code), report, rel)
        if g:
            replaced[code] = g
    base = files.get("base_airportmap") or {}
    for code, rev in (base.get("gateFiles") or {}).items():
        if isinstance(rev, int) and isinstance(gate_files.get(code), int) and gate_files[code] < rev:
            report.error(f"{W} gateFiles.{code}", f"revision {gate_files[code]} is lower than the published {rev}: always use a new number")

    def rows(sec):
        v = data.get(sec)
        if not isinstance(v, list) or not v or len(v) > 3_000:
            report.error(W, f"`{sec}` must be a list of 1-3,000 rows; the app uses its built-in list")
            return []
        for old, what in ((own.get(sec), "app's built-in"), (base.get(sec), "published")):
            if isinstance(old, list) and len(v) * 2 < len(old):
                report.error(W, f"`{sec}` has {len(v)} rows, under half of the {what} {len(old)}: the app uses its built-in list instead")
        out, seen = [], set()
        for i, r in enumerate(v):
            where = f"{W} {sec}[{i}] ({r.get('airport')} {r.get('name') or r.get('label')})" if isinstance(r, dict) else f"{W} {sec}[{i}]"
            if not isinstance(r, dict) or not isinstance(r.get("airport"), str) or not code_re.fullmatch(r["airport"]):
                report.error(where, "needs a 3-letter upper-case airport; the app drops this row")
                continue
            key = json.dumps({k: x for k, x in r.items() if k not in ("url", "hours", "features", "confirmed", "side")}, sort_keys=True)
            if key in seen:
                report.error(where, "is there twice")
            seen.add(key)
            out.append((where, r))
        return out

    def texts(where, r, fields):
        for f in fields:
            if r.get(f) is not None and (blank(r[f]) or len(r[f]) > 120):
                report.error(where, f"{f} must be 1-120 characters; the app drops this row")

    rooms_at = set()
    for where, r in rows("rooms"):
        rooms_at.add(r["airport"])
        if blank(r.get("name")) or blank(r.get("terminal")):
            report.error(where, "needs a name and a terminal; the app drops this row")
        if r.get("kind") not in ROOM_KINDS:
            report.error(where, f"kind {r.get('kind')!r} is not one of {', '.join(sorted(ROOM_KINDS))} (the app shows it as quiet)")
        if r.get("side") not in (None, "after", "before"):
            report.error(where, f"side {r['side']!r} must be \"after\" or \"before\" security")
        if not isinstance(r.get("confirmed", True), bool) or not isinstance(r.get("features", []), list) \
                or any(not isinstance(x, str) for x in r.get("features", [])) or any(not isinstance(r.get(f, ""), str) for f in ("place", "hours")):
            report.error(where, "confirmed must be true/false, features a list of texts, place and hours texts; the app drops this row")
        if r.get("url") is not None:
            why = url_problem(r["url"], "airportPage")
            if why:
                report.error(where, f"url {r['url']!r}: {why}; the app shows the room without its page")
        for extra in sorted(set(r) - ROOM_KEYS):
            report.warn(where, f"unknown key {extra!r} (the app ignores it): a typo?")

    unchecked = set()

    def place(where, r):
        """The one place a pin gives, as the app reads it."""
        texts(where, r, ("near", "area"))
        if (r.get("near") is None) == (r.get("area") is None):
            report.error(where, "needs `near` (a gate as signed) or `area` (words), not both")
        gates = r.get("gates", [])
        if not isinstance(gates, list) or len(gates) > 20 or any(blank(g) for g in gates) or any(r.get(f) is not None and blank(r[f]) for f in ("spot", "building")):
            report.error(where, "gates must be a list of up to 20 gate names, spot and building names; the app drops this row")
            return
        own = "lat" in r or "lon" in r
        if own + ("spot" in r) + ("building" in r) + bool(gates) != 1:
            report.error(where, "needs exactly one place: lat and lon, or spot, or building, or gates")
            return
        if own and not valid_place(r.get("lat"), r.get("lon")):
            report.error(where, f"lat {r.get('lat')!r}, lon {r.get('lon')!r} is not a place on Earth; the app drops this row")
            return
        g = replaced.get(r["airport"]) or app_gates(r["airport"])
        if g is None:
            if app.ok:
                report.error(where, "the app has no gate file for this airport and gateFiles lists none: the pin is never shown")
            else:
                unchecked.add(r["airport"])
            return
        off = "; the pin is left off"
        if own:
            if not any(meters((x["lat"], x["lon"]), (r["lat"], r["lon"])) <= PIN_NEAR_METERS for x in g.get("gates", []) + g.get("terminals", [])):
                report.error(where, "is more than 5 km from every gate and terminal of this airport" + off)
        elif "spot" in r and r["spot"] not in {x["name"] for x in g.get("places", [])}:
            report.error(where, f"spot {r['spot']!r} is not in the airport's gate file" + off)
        elif "building" in r and r["building"] not in {x["name"] for x in g.get("terminals", [])}:
            report.error(where, f"building {r['building']!r} is not in the airport's gate file" + off)
        else:
            missing = [x for x in gates if x not in {y["ref"] for y in g.get("gates", [])}]
            if missing:
                report.error(where, f"gate(s) {', '.join(missing)} not in the airport's gate file" + off)

    for where, r in rows("roomPins"):
        if r.get("kind") not in ("prayer", "quiet", "sensory") or blank(r.get("name")):
            report.error(where, "needs a name and kind prayer, quiet or sensory; the app drops this row")
        texts(where, r, ("name",))
        if r.get("side") not in (None, "after", "before"):
            report.error(where, f"side {r['side']!r} must be \"after\" or \"before\" security")
        if r["airport"] not in rooms_at:
            report.warn(where, "no room at this airport in `rooms`")
        place(where, r)
        for extra in sorted(set(r) - PLACE_KEYS - {"kind", "name", "side"}):
            report.warn(where, f"unknown key {extra!r} (the app ignores it): a typo?")

    # The lounges a pin can name: the app's list and every name the lounge fixes give.
    names = None
    if app.lounge_rows is not None:
        fixes = files.get("lounges") or {}
        names = {(e.get("airportCode"), e.get("name")) for e in app.lounge_rows}
        for sec in (fixes.get("add") or [], fixes.get("addSince16") or [], *(fixes.get("replaceAirports") or {}).values()):
            names |= {(e.get("airportCode"), e.get("name")) for e in sec if isinstance(e, dict)}
        names |= {(c.get("airport"), c.get("newName")) for c in fixes.get("change") or [] if isinstance(c, dict)}
        names |= {(a, re.sub(r" (— Temporarily Closed|\(Temporarily Closed\))", "", n)) for a, n in names if isinstance(n, str)}
    for where, r in rows("loungePins"):
        texts(where, r, ("label",))
        if blank(r.get("label")):
            report.error(where, "needs a label; the app drops this row")
        lst = r.get("listings")
        if not isinstance(lst, list) or not lst or any(blank(x.get("name") if isinstance(x, dict) else x) for x in lst):
            report.error(where, "needs `listings`: the lounge's names in the lounge list; the app drops this row")
            lst = []
        for x in lst:
            name = x.get("name") if isinstance(x, dict) else x
            if names is not None and (r["airport"], name) not in names:
                report.warn(where, f"no lounge at this airport is called {name!r}: the pin shows only once one is")
        place(where, r)
        for extra in sorted(set(r) - PLACE_KEYS - {"label", "listings"}):
            report.warn(where, f"unknown key {extra!r} (the app ignores it): a typo?")
    if unchecked:
        report.warn(W, "app repo not found: gates, spots and buildings of the pins not checked against the app's gate files")


# ---------------------------------------------------------------------------------------------
# Sign-up offers (offers/signup-offers.json; app 1.6+; NextCards.swift)
# ---------------------------------------------------------------------------------------------

OFFER_COUNTRIES = {"US": ("US", "USD"), "CA": ("CAN", "CAD")}  # file country -> (card market, currency)
OFFER_KEYS = {"id", "cardID", "country", "bonus", "spend", "firstYearFeeWaived", "url", "sourceURL", "checkedOn",
              "startsOn", "endsBefore", "noteKey", "useReferral", "bonusRestrictions"}
OFFER_MAX = 300          # SignupOffers.maxOffers
OFFER_TEXT_MAX = 200     # SignupOffer.maxTextLength
OFFER_CLOSED = ("discontinued", "existing-cardholders", "invitation")  # CardSuggestions.isOpenForApplications


def check_signup_offers(data, files, app, report):
    W = FILES["offers"]
    today = datetime.date.today()
    if "enabled" in data and not isinstance(data["enabled"], bool):
        report.error(W, "`enabled` must be true or false")
    max_age = data.get("maxAgeDays", 45)
    if not is_int(max_age) or not 7 <= max_age <= 365:
        report.error(W, "`maxAgeDays` must be a whole number from 7 to 365")
        max_age = 45
    d = data.get("disclosure")
    if d is not None and not (isinstance(d, dict) and all(isinstance(d.get(k), str) and d[k].strip() and len(d[k]) <= 300 for k in ("en", "fr"))):
        report.error(W, "`disclosure` must be `{\"en\", \"fr\"}`, both non-empty, max 300 characters; the app shows its own text")
    offers = data.get("offers")
    if not isinstance(offers, list):
        report.error(W, "`offers` must be a list (empty = no section in the app)")
        return
    if len(offers) > OFFER_MAX:
        report.error(W, f"more than {OFFER_MAX} offers: the app keeps the first {OFFER_MAX}")

    # The card list the app has: bundled cards with cards/corrections.json on top.
    cards, programs = None, None
    if app.catalog:
        cards = {c.get("id"): c for c in app.catalog.get("cards", []) if isinstance(c, dict)}
        programs = {p.get("id") for p in app.catalog.get("programs", []) if isinstance(p, dict)}
        fixes = files.get("cards", {})
        for c in fixes.get("cards") or []:
            if isinstance(c, dict):
                cards[c.get("id")] = c
        for cid in fixes.get("removeCards") or []:
            cards.pop(cid, None)
        programs |= {p.get("id") for p in (fixes.get("programs") or []) if isinstance(p, dict)}
    elif offers:
        report.warn(W, "app repo not found: card ids, card countries and program ids not checked")

    def short_text(v):
        return isinstance(v, str) and v.strip() and len(v.strip()) <= OFFER_TEXT_MAX

    seen = set()
    live = 0
    for i, o in enumerate(offers):
        if not isinstance(o, dict):
            report.error(f"{W} offers[{i}]", "must be an object; the app skips it")
            continue
        oid = o.get("id")
        where = f"{W} offers[{i}] {oid!r}"

        skipped = []

        def bad(msg):
            skipped.append(msg)
            report.error(where, msg + "; the app skips the offer")

        if not short_text(oid):
            bad("`id` is missing")
        elif oid in seen:
            bad("`id` is used twice (the app keeps the first)")
        seen.add(oid)
        for k in sorted(set(o) - OFFER_KEYS):
            report.warn(where, f"unknown key `{k}` (the app ignores it): a typo?")

        country = o.get("country")
        market, currency = OFFER_COUNTRIES.get(country, (None, None))
        if market is None:
            bad(f"`country` must be \"US\" or \"CA\" (is {country!r})")
        card = None
        cid = o.get("cardID")
        if not short_text(cid) or not re.fullmatch(r"[A-Za-z0-9._-]{1,120}", cid):
            bad("`cardID` is missing or not a card id")
        elif cards is not None:
            card = cards.get(cid)
            if card is None:
                bad(f"card {cid!r} is not in the app's card list or cards/corrections.json")
            else:
                if market and card.get("market") != market:
                    bad(f"`country` {country!r} does not match the card's market {card.get('market')!r}")
                avail = (card.get("availability") or "").lower()
                if card.get("catalogLevel") == "directory" or avail.startswith(OFFER_CLOSED):
                    skipped.append("closed")
                    report.error(where, f"card {cid!r} is not open for applications ({card.get('availability') or 'directory only'}); the app never shows the offer")
                elif avail.startswith("launching-") and is_date(avail[10:]) and avail[10:] > today.isoformat():
                    skipped.append("not launched")
                    report.warn(where, f"card {cid!r} launches on {avail[10:]}: hidden until then")

        b = o.get("bonus")
        if not isinstance(b, dict) or b.get("unit") not in ("points", "miles", "cash"):
            bad("`bonus.unit` must be points, miles or cash")
        elif b["unit"] == "cash":
            if not is_int(b.get("amountMinor")) or not 1 <= b["amountMinor"] <= 100_000_000:
                bad("a cash bonus needs `bonus.amountMinor` (cents, in the card's currency)")
            if "amount" in b or "programID" in b:
                report.warn(where, "a cash bonus ignores `amount` and `programID`")
        else:
            if not is_int(b.get("amount")) or not 1 <= b["amount"] <= 100_000_000:
                bad("`bonus.amount` must be a whole number of points or miles")
            if blank(b.get("programID")):
                bad("a points or miles bonus needs `bonus.programID`")
            elif programs is not None and b["programID"] not in programs:
                bad(f"program {b['programID']!r} is not in the app's program list or cards/corrections.json")
            elif card is not None and b["programID"] not in (card.get("programIDs") or []):
                report.error(where, f"program {b['programID']!r} is not a program of card {cid!r} ({', '.join(card.get('programIDs') or []) or 'none'})")
            if "amountMinor" in b:
                report.warn(where, "`bonus.amountMinor` is for cash only (ignored)")

        sp = o.get("spend")
        if not isinstance(sp, dict):
            bad("`spend` is missing (`{\"minor\", \"currency\", \"months\"}`)")
        else:
            if not is_int(sp.get("minor")) or not 0 <= sp["minor"] <= 1_000_000_000:
                bad("`spend.minor` must be cents (0 = no spending needed)")
            if currency and sp.get("currency") != currency:
                bad(f"`spend.currency` must be {currency} for a {country} card (is {sp.get('currency')!r})")
            if not is_int(sp.get("months")) or not 1 <= sp["months"] <= 24:
                bad("`spend.months` must be 1 to 24")

        for k in ("url", "sourceURL"):
            why = url_problem(o.get(k), "referral")
            if why:
                bad(f"`{k}` {o.get(k)!r}: {why} (the bank's own site only, never a news site)")
        for k in ("firstYearFeeWaived", "useReferral"):
            if k in o and not isinstance(o[k], bool):
                report.error(where, f"`{k}` must be true or false (the app reads it as false)")
        if "noteKey" in o and not short_text(o["noteKey"]):
            report.error(where, "`noteKey` must be a short text")

        ended = False
        checked = o.get("checkedOn")
        if not is_date(checked):
            bad("`checkedOn` must be a yyyy-MM-dd date")
        else:
            day = datetime.date.fromisoformat(checked)
            if day > today:
                bad(f"`checkedOn` {checked} is in the future")
            elif (today - day).days > max_age:
                report.warn(where, f"`checkedOn` {checked} is more than {max_age} days ago: hidden in the app. Confirm it again or remove it")
                ended = True
        for k in ("startsOn", "endsBefore"):
            if o.get(k) is not None and not is_date(o[k]):
                bad(f"`{k}` must be a yyyy-MM-dd date")
        if is_date(o.get("startsOn")) and is_date(o.get("endsBefore")) and o["startsOn"] >= o["endsBefore"]:
            bad("`startsOn` must be before `endsBefore`")
        if is_date(o.get("endsBefore")) and o["endsBefore"] <= today.isoformat():
            report.warn(where, f"ended ({o['endsBefore']}): hidden in the app. Remove it")
            ended = True

        rules = o.get("bonusRestrictions", [])
        if not isinstance(rules, list):
            report.error(where, "`bonusRestrictions` must be a list; the app shows no warning")
            rules = []
        if len(rules) > 6:
            report.warn(where, "more than 6 `bonusRestrictions`: the app keeps the first 6")
        for j, r in enumerate(rules):
            rw = f"{where} bonusRestrictions[{j}]"
            kind = r.get("kind") if isinstance(r, dict) else None
            months = r.get("months") if isinstance(r, dict) else None
            if months is not None and (not is_int(months) or not 1 <= months <= 600):
                report.error(rw, "`months` must be 1 to 600; the app drops the rule")
            if kind == "heldCard":
                ids = r.get("cards")
                if not isinstance(ids, list) or not ids or len(ids) > 60 or not all(isinstance(x, str) for x in ids):
                    report.error(rw, "`cards` must be a list of 1 to 60 card ids; the app drops the rule")
                elif cards is not None:
                    for x in ids:
                        if x not in cards:
                            report.warn(rw, f"card {x!r} is not in the app's card list (nobody can have it: no warning)")
            elif kind == "newCardLimit":
                if not is_int(r.get("count")) or not 1 <= r["count"] <= 50 or months is None:
                    report.error(rw, "needs `count` (1 to 50) and `months`; the app drops the rule")
            elif kind == "note":
                if not short_text(r.get("en")) or not short_text(r.get("fr")):
                    report.error(rw, f"needs `en` and `fr` text (max {OFFER_TEXT_MAX}); the app drops the rule")
            else:
                report.error(rw, f"`kind` must be heldCard, newCardLimit or note (is {kind!r}); the app drops the rule")
        if is_date(o.get("startsOn")) and o["startsOn"] > today.isoformat():
            ended = True  # not started yet
        if not ended and not skipped:
            live += 1
    state = "on" if data.get("enabled", True) is True else "OFF (`enabled` is false: no section in the app)"
    report.info(W, f"{len(offers)} offer(s), {live} valid and current; section {state}")


# ---------------------------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------------------------

def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description="Validate the Cardwing data files before a push.")
    ap.add_argument("--data-dir", default=os.path.dirname(here), help="data repo folder (default: this repo)")
    ap.add_argument("--app-repo", default=None,
                    help="app repo folder (default: ../cardwing-app next to the data repo; skipped with a WARN if missing)")
    ap.add_argument("--base", default="origin/main", help="git ref to compare with for the pick diff (default origin/main)")
    ap.add_argument("--quiet", action="store_true", help="hide INFO lines")
    args = ap.parse_args(argv)

    report = Report()
    data_dir = os.path.abspath(args.data_dir)
    app_path = args.app_repo or os.path.join(os.path.dirname(data_dir), "cardwing-app")
    app = AppRepo(os.path.abspath(app_path), report)
    if not app.ok:
        report.warn("app repo", f"not found at {app_path}: running every check that does not need it "
                                "(catalogVersion, bundled programs/dates, French table and airport list are skipped)")

    files = {}
    for key, rel in FILES.items():
        path = os.path.join(data_dir, rel)
        try:
            with open(path, "rb") as f:
                raw = f.read()
        except OSError as e:
            report.error(rel, f"cannot read file: {e}")
            continue
        if len(raw) > MAX_BYTES[key]:
            report.error(rel, f"file is {len(raw):,} bytes, over the app's {MAX_BYTES[key]:,} limit; the app ignores it")
        try:
            data = load_json_text(raw.decode("utf-8"), rel, report)
        except (ValueError, UnicodeDecodeError) as e:
            report.error(rel, f"not valid JSON: {e}")
            continue
        if not isinstance(data, dict):
            report.error(rel, "top level must be an object")
            continue
        files[key] = data
        check_header(key, data, report, rel)
        check_gating_keys(key, data, report, rel)
        base_text = git_show(data_dir, args.base, rel)
        if base_text is not None:
            try:
                base = json.loads(base_text)
            except ValueError:
                base = None
            if isinstance(base, dict) and base != data and is_date(base.get("updated")) and is_date(data.get("updated")):
                if data["updated"] < base["updated"]:
                    report.warn(rel, f"`updated` {data['updated']} is older than at {args.base} ({base['updated']})")
                elif data["updated"] == base["updated"]:
                    report.warn(rel, f"content changed since {args.base} but `updated` is still {data['updated']}: bump it")
            files["base_" + key] = base if isinstance(base, dict) else None
        else:
            files["base_" + key] = None

    # Tier lists in use: built-ins with app/data.json statusTiers on top (StatusTierCatalog.published).
    STATUS_TIERS_IN_USE.clear()
    STATUS_TIERS_IN_USE.update(BUILTIN_TIERS)
    st = files.get("app", {}).get("statusTiers")
    if isinstance(st, dict):
        for k, v in st.items():
            if isinstance(v, list) and v and all(isinstance(x, str) for x in v):
                STATUS_TIERS_IN_USE[k] = v
    bilt = ((files.get("status", {}).get("programs") or {}).get("bilt") or {}).get("tiers") or []
    old = (files.get("base_app") or {}).get("biltStatusMatches")
    BILT_PUBLISHED.clear()
    BILT_PUBLISHED.update(tuple(str(r.get(f)) for f in ("benefitKey", "minTier", "programID")) for r in (old if isinstance(old, list) else []) if isinstance(r, dict))
    BILT_KEYS.clear()
    BILT_KEYS.update(k for tier in bilt if isinstance(tier, dict) for k in tier.get("keys") or [])
    CURRENT_CARD_IDS[:] = [c for c in (files.get("cards", {}).get("cards") or []) if isinstance(c, dict)]

    if "cards" in files:
        check_cards(files["cards"], app, report)
        pick_diff(files["cards"], files.get("base_cards"), args.base, report)
        fx_check(files["cards"], files.get("base_cards"), args.base, report)
        country_scope_check(files["cards"], report)
    if "lounges" in files:
        check_lounges(files["lounges"], app, report)
    if "airportmap" in files:
        check_airport_map(files["airportmap"], data_dir, files, app, report)
    if "status" in files:
        check_status(files["status"], app, report)
    if "app" in files:
        check_app(files["app"], app, report)
    if "waits" in files:
        check_security_waits(files["waits"], app, report)
    if "typical" in files:
        check_security_typical(files["typical"], files.get("waits"), report)
    if "levels" in files:
        check_security_levels(files["levels"], report)
    if "hotelbrands" in files:
        check_hotel_brands(files["hotelbrands"], data_dir, app, report)
    if "offers" in files:
        check_signup_offers(files["offers"], files, app, report)
    if "notices" in files:
        check_notices(files["notices"], report)

    for line in report.errors:
        print(line)
    for line in report.warnings:
        print(line)
    if not args.quiet:
        for line in report.infos:
            print(line)
    print(f"\n{len(report.errors)} error(s), {len(report.warnings)} warning(s). "
          + ("FAILED: fix the errors before pushing." if report.errors else "OK to push (read the warnings)."))
    return 1 if report.errors else 0


if __name__ == "__main__":
    sys.exit(main())

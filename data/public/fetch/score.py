#!/usr/bin/env python3
"""Acquisition scoring: scores the resolved entities per segment and writes acq_targets and the page's web files.

Run order (python3.9, standard library only, re-runnable):
  python3 data/public/fetch/resolve.py          # entities, links (merged=1 = part of an entity), match_stats
  python3 data/public/fetch/score.py            # this script: acq_targets + web files + index.json "acquisition"
  python3 data/public/fetch/build_db.py publish # the published .sqlite.gz and the rest of index.json

This script never resolves records itself. It reads the tables `entities` (with parent_entity_id) and `links` exactly
as resolve.py wrote them, uses only links with merged=1 (confidence >= 0.9; candidate links never feed facts or scores),
looks up each linked source record by rowid and writes only the table acq_targets. It never writes entities, links or
match_stats.

  1. Facts per entity from its linked records (a value the source does not give stays null and a signal with no data is
     left out; nothing is set to 0 in place of a missing value).
  2. Not scored: non-profits and public bodies (EXCLUSIONS). Persons and sole proprietors (a linked record a source
     flags as one, or a name that reads as a person's name) are scored like any other company and carry individual = 1
     (owner decision, 2026-12-09), so lists can be narrowed to organisations.
  3. Segments from PRIMARY activity only (SEGMENT_RULES): a secondary SAM NAICS code never puts an entity in a segment.
  4. Size band (SIZE_RULE): "platform" (too large to be an add-on, or owned by a large parent) or "add_on". Platform
     rows stay in acq_targets but are left out of the web file's lists.
  5. Score (modelled, est.): weighted sum of banded signal points (WEIGHTS, BANDS_NOTE); score = sum(score_parts).
  6. One row per company per segment in the ranked lists: separate registrations of one company are grouped and only
     the best-linked one is ranked (the others' entity ids are kept on it).
  7. Outputs: acq_targets (every scored row, in the local database; build_db.py publish decides what is published),
     data/public/web/acquisition_targets.json (top add-on rows per segment, <= 3 MB), data/public/web/sources.json (one
     object per dataset) and the "acquisition" section of data/public/index.json (build_db.py publish keeps it).

Helper source: the US Census Bureau ZCTA gazetteer (latest year listed on www2.census.gov) gives ZIP centroids for the
airport distance; it is downloaded to the cache's raw/score/ folder and deleted after reading.
"""
import argparse
import collections
import datetime as dt
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import sys
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_db  # noqa: E402
import org_signal  # noqa: E402
import resolve  # noqa: E402
from build_db import log, has_table, table_cols  # noqa: E402

UA = "ATL-public-data/1.0"
STAGE = build_db.STAGE
RAW = os.path.join(build_db.CACHE, "raw", "score")
DB_PATH = build_db.DB_PATH
PUBLIC = build_db.PUBLIC
PROV_DIR = build_db.PROV_DIR
WEB_DIR = os.path.join(PUBLIC, "web")
INDEX_PATH = build_db.INDEX_PATH
GAZ_INDEX = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/"
SCRIPT = "data/public/fetch/score.py"
WEB_MAX_BYTES = 3_000_000
WINDOW_START = "2023-10-01"          # FY2024 starts 1 Oct 2023
WINDOW_LABEL = "FY2024 to date"

SEGMENTS = [
    {"key": "mro", "label": "Aerospace MRO and components", "portco": "aa"},
    {"key": "logistics", "label": "Freight brokerage and carriers", "portco": "ar"},
    {"key": "defense", "label": "Defense engineering and services", "portco": "tr"},
    {"key": "fueling", "label": "Airport fueling and ground support", "portco": "sk"},
    {"key": "leasing", "label": "Aircraft leasing and fleet owners", "portco": "sl"},
]
LINK_DATASETS = ["faa_repair_stations", "faa_registry", "fmcsa_census", "sam_fpds_entities", "usaspending_awards",
                 "sba_loans", "gleif_lei", "state_registries"]
SIGNALS = [
    {"key": "faa_ratings", "label": "FAA repair ratings", "source": "faa_repair_stations", "est": False},
    {"key": "fleet", "label": "Aircraft owned (count; average age calculated)", "source": "faa_registry", "est": True},
    {"key": "power_units", "label": "Trucks (power units)", "source": "fmcsa_census", "est": False},
    {"key": "drivers", "label": "Drivers", "source": "fmcsa_census", "est": False},
    {"key": "awards", "label": "Federal contract obligations, %s" % WINDOW_LABEL, "source": "usaspending_awards",
     "est": False},
    {"key": "sba", "label": "SBA loans (size, recency)", "source": "sba_loans", "est": False},
    {"key": "entity_age", "label": "Years since formation; status",
     "source": "state_registries, gleif_lei, sam_fpds_entities", "est": False},
    {"key": "lei", "label": "Legal entity identifier (status)", "source": "gleif_lei", "est": False},
    {"key": "airport", "label": "Nearest jet-fuel airport (distance calculated; traffic)",
     "source": "faa_airports_fuel, bts_t100", "est": True},
    {"key": "corroboration", "label": "Public sources that agree", "source": ", ".join(LINK_DATASETS), "est": False},
    {"key": "eia_imports", "label": "Fuel imports on file, last 12 months (not scored)", "source": "eia_company_level_imports",
     "est": False},
    {"key": "exim", "label": "EXIM-financed exports (not scored)", "source": "exim_authorizations", "est": False},
    {"key": "fmcsa_activity", "label": "Carrier miles, liability cover, broker bond and authority (not scored)",
     "source": "fmcsa_safety_activity, fmcsa_all_carriers", "est": False},
    {"key": "employees_est", "label": "Employees (est.; not scored, used for size)",
     "source": "bts_carrier_stats, dol_form_5500, sbir_awards, sba_ppp", "est": True},
    {"key": "subcontracts", "label": "Federal subcontracts received: paying primes, by year, top-prime share (not scored)",
     "source": "usaspending_subawards", "est": False},
    {"key": "contract_ends", "label": "Federal prime contracts reaching their end date: count, value, soonest (not scored)",
     "source": "usaspending_contract_end_dates", "est": False},
    {"key": "headcount_trend", "label": "Benefit-plan headcount trend and ESOP (Form 5500, not scored, not used for size)",
     "source": "dol_form5500_multiyear", "est": False},
    {"key": "revenue_est", "label": "Revenue range (est.: employees x Census receipts per employee; not scored)",
     "source": "census_susb_receipts", "est": True},
]
SIGNAL_EST_NOTE = {
    "fleet": "n and jets_turboprops are counts of registry records; avg_age_yrs_calc is calculated from build years",
    "airport": "miles is a great-circle calculation from a point or ZIP centroid, not a published distance",
    "revenue_est": "employees_est x Census SUSB receipts per employee for the NAICS, the size class and the classes "
                   "either side; a range, not a reported figure",
    "employees_est": "one figure per company from the highest-ranked source on file (BTS P-1(a), Form 5500 active "
                     "participants, SBIR stated employees, PPP jobs reported); see size_rule P10",
}
# points per signal per segment (each segment sums to 100); a signal with no data scores 0 and is left out of score_parts
WEIGHTS = {
    "mro": {"faa_ratings": 30, "corroboration": 18, "entity_age": 15, "sba": 12, "awards": 8, "airport": 8, "fleet": 5,
            "lei": 4},
    "logistics": {"power_units": 30, "corroboration": 24, "sba": 15, "entity_age": 15, "drivers": 8, "awards": 4,
                  "lei": 4},
    "defense": {"awards": 40, "corroboration": 20, "entity_age": 15, "faa_ratings": 8, "lei": 8, "sba": 5, "airport": 4},
    "fueling": {"airport": 30, "corroboration": 20, "sba": 15, "entity_age": 15, "awards": 8, "faa_ratings": 4,
                "fleet": 4, "lei": 4},
    "leasing": {"fleet": 40, "corroboration": 22, "entity_age": 15, "lei": 15, "sba": 4, "awards": 4},
}
BANDS_NOTE = (
    "faa_ratings (only when the certificate lists at least one rating class): 0.4 + 0.1 per rating class held "
    "(accessory, airframe, instrument, limited, powerplant, propeller, radio) + 0.1 if the FAA file's derived "
    "accessory_capable_calc flag is set, max 1. fleet: aircraft counted (jets + turboprops for leasing, so a leasing row "
    "with no jet or turboprop gets 0 fleet points; all valid registrations otherwise) 1-50 = 1, 51-150 = 0.5, 151-250 = "
    "0.2 (over 250 aircraft, or over 150 jets and turboprops, is a platform, see size_rule). power_units (points count "
    "only the trucks on for-hire carrier records that are not marked PRIVATE PROPERTY, so a shipper's own fleet earns "
    "none, and on a broker's own census record only when it is active and a carrier record not marked shipper; the fact "
    "shows all trucks): 10-250 = 1, 251-1000 = 0.5, 1001-1500 = 0.2, 1-9 = 0.3; halved when FMCSA's own "
    "size plausibility check fails. drivers (same for-hire records): 10-300 = 1, 301-1500 = 0.5, over 1500 = 0.2, 1-9 "
    "= 0.3. awards (obligations on federal contracts first obligated %s): $1M-$100M = 1, $100k-$1M = 0.5, $100M-$500M = "
    "0.4, under $100k = 0.2, zero or net negative = 0 (the fact is still shown). sba (latest approval): within 5 years = "
    "1, 5-10 = 0.6, 10-20 = 0.3, older = 0.1; halved if any loan was charged off. entity_age (only when a formation date "
    "is on file): active and 5+ years = 1, status unknown and 5+ years = 0.7, active under 5 years = 0.4, unknown under "
    "5 = 0.3, inactive = 0. lei: issued = 1, lapsed = 0.5, else 0. airport (nearest public airport selling jet fuel; "
    "miles is a great-circle calculation from the repair station's point or the ZIP centroid, rounded to 0.1 mile, and "
    "the band uses the rounded value): 0.6 x distance band (<=5 mi 1, <=15 0.7, <=30 0.4, <=60 0.15, else 0) + 0.4 x "
    "operations band (FAA TAF FY2024 >=100k 1, >=25k 0.6, >=5k 0.3, under 5k 0.1; TAF counts at non-towered airports "
    "are FAA estimates, flagged ops_est; when TAF gives no count the operations part is left out and scores 0). "
    "corroboration (distinct public datasets with a merged record): 1 = 0, 2 = 0.5, 3 = 0.8, 4+ = 1." % WINDOW_LABEL)
SCORE_NOTE = (
    "Modelled fit score (est.): a weighted sum of points from public-record signals, each scored on a stated band that "
    "favours lower-middle-market add-ons (10-250 trucks, 1-50 aircraft, $1M-$100M federal obligations, recent SBA "
    "borrowing, active and 5+ years old, several sources agreeing). Platform-size companies and companies owned by a "
    "large parent are kept in the database but left out of these lists; weights per segment: " +
    "; ".join("%s %s" % (s, ", ".join("%s %d" % (k, v) for k, v in WEIGHTS[s].items())) for s in WEIGHTS) + ".")
FACT_NOTES = {
    "faa_ratings": "rating classes on the entity's FAA Part 145 certificate(s); absent when the certificate lists none",
    "fleet": "valid (status V) FAA registrations linked to the entity's registry owner records: n = aircraft, "
             "jets_turboprops = turbojet, turbofan and turboprop aircraft among them, years_known_n = aircraft with a "
             "year of manufacture, avg_age_yrs_calc = build year minus the mean year of manufacture (a calculation, "
             "given only when at least 60% of the aircraft have a year)",
    "power_units": "power units summed over the entity's FMCSA carrier census records (self-reported on MCS-150); "
                   "records without a figure are skipped, never counted as 0. Score points count only for-hire "
                   "records not marked PRIVATE PROPERTY (see score_bands). An entity with no carrier record but a "
                   "broker record shows the census figures of the broker's own USDOT record; those trucks earn points "
                   "only when that census record is active and is a carrier record that does not also mark a shipper "
                   "(carrier/shipper/broker code S)",
    "drivers": "total drivers summed over the same FMCSA census records (records without a figure are skipped); "
               "points count only for-hire records not marked PRIVATE PROPERTY",
    "awards": "federal contract awards (DoD, DHS, NASA; listed aerospace/defense NAICS) linked to the entity whose base "
              "obligation is dated %s or later (%s): usd = sum of the obligations to date on those awards, n = number "
              "of those awards, by_agency = the same obligations by awarding sub-agency (top 5, so by_agency never "
              "exceeds usd). Later obligations on awards that started before %s are not counted here" % (
                  WINDOW_START, WINDOW_LABEL, WINDOW_START),
    "sba": "SBA 7(a)/504 loans in the kept NAICS: count, gross approval sum (USD), latest approval date, charge-offs",
    "entity_age": "formed = a legal formation date: a domestic registration's formation date in a state registry (a "
                  "foreign qualification to do business in another state is not used), else the GLEIF legal creation "
                  "date, else the business start date the entity reported in SAM (self-reported); basis names the "
                  "dataset. status from the domestic state registration (Texas by the Comptroller's right-to-transact "
                  "code: Active only for code A; NY and OR files list active entities only), else the GLEIF entity "
                  "status, else the SAM registration status (status_basis names the source)",
    "lei": "GLEIF registration and entity status (the LEI itself is in ids)",
    "airport": "nearest public-use airport selling jet fuel (FAA NASR): miles = great-circle distance calculated from "
               "the entity's repair-station point or ZIP centroid (not a published figure), ops = FAA TAF FY2024 "
               "operations (ops_est true when TAF gives an FAA estimate for a non-towered airport; absent when TAF "
               "gives none), enplanements = CY2025, departures_12m = BTS T-100 departures performed in the latest "
               "12-month window",
    "corroboration": "number of distinct public datasets with a record merged into the entity",
}
ROW_NOTES = {
    "parent": "the corporate parent a source names for the entity (USAspending recipient parent, SAM parent UEI or "
              "GLEIF direct/ultimate accounting-consolidation parent): name, basis (dataset) and large (true when the "
              "parent is platform-size, see size_rule P4). A company with a large parent is not ranked as an add-on",
    "same_company_ids": "entity ids of other registrations of the same company in the same segment (see rule); only "
                        "the best-linked registration is ranked, and each other one has dup_of = this id in acq_targets",
}

# ---------------------------------------------------------------------------------------------- segment rules (primary)
MRO_PRIMARY = {"336411", "336412", "336413", "488190"}
DEFENSE_PRIMARY = {"336414", "336415", "336419", "336992", "332992", "332993", "332994", "334511"}
FUEL_NAICS = {"424710", "424720", "454310", "447190", "457110", "457120", "457210"}   # 2017 and 2022 fuel dealer codes
AIR_NAICS_PREFIX = ("4811", "4812", "48811", "48819")                                 # air transport and air support
GSE_PRIMARY = {"333924", "336413"}
AVIATION_WORD = re.compile(r"\b(AVIATION|AVIATIONS|AIR|AIRPORT|AIRPORTS|AIRCRAFT|AERO|AEROSPACE|AERONAUTIC\w*|JET|JETS|"
                           r"FBO|FLIGHT|HANGAR|HANGARS|AIRWAYS|AIRLINE|AIRLINES|AVFUEL|AVIONICS|HELICOPTER\w*|"
                           r"AIRFIELD|AIRMOTIVE|AIRFRAME\w*|AIRCARGO)\b")
GSE_WORD = re.compile(r"\b(GROUND SUPPORT|GSE|DEICING|DE ICING|DEICER\w*|AIRCRAFT TUGS?|TUGS?|TOWBARS?|BELT LOADERS?|"
                      r"AIRCRAFT GROUND|REFUEL\w*|HYDRANT\w*|AVIATION GROUND)\b")
FBO_NAME = re.compile(r"\b(FBO|FBOS|JET CENTER|JET CENTERS|JET CENTRE|JETCENTER|AVFUEL|INTO PLANE|INTOPLANE)\b")
FUEL_WORD = re.compile(r"\b(FUEL|FUELS|FUELING|FUELLING|FUELER|FUELERS|REFUEL\w*|PETROLEUM|AVGAS)\b")
LEASE_WORD = re.compile(r"\b(LEASING|LEASE|LEASES|LESSOR|CAPITAL|AVIATION|AIR|JET|JETS|AIRCRAFT|AERO|CHARTER|CHARTERS|"
                        r"FLIGHT|AIRWAYS|AIRLINE|AIRLINES|HELICOPTER\w*)\b")
# a leasing signal (required for the leasing segment): LEASE_FLEET_MIN or more valid registered aircraft owned, or a SAM/USAspending primary NAICS 532411 (aircraft leasing), or 522220/532490 (sales financing, other
# equipment leasing) with an aviation word in the name. A leasing word in the name alone, or a NAICS the filer reports to
# a state registry, is not a signal.
LEASE_NAICS = {"532411"}
LEASE_NAICS_AV = {"522220", "532490"}
LEASE_FLEET_MIN = 5
FED_PRIMARY = ("SAM registration primary NAICS", "USAspending recipient top NAICS")
# single-aircraft holding companies: named after a tail number (N123AB LEASE LLC) or an aircraft model (G650 LEASING
# LLC, KING AIR 350 LLC); left out of leasing unless they own LEASE_FLEET_MIN or more aircraft
TAIL_HOLDER = re.compile(r"^N ?\d{1,5}[A-Z]{0,2}\b")
MODEL_HOLDER = re.compile(
    r"^(G ?\d{3,4}[A-Z]{0,2}|G ?I{2,3}|G ?IV( SP)?|G ?V( SP)?|GULFSTREAM G ?[IV\d]+|CL ?\d{3}|C ?\d{3}[A-Z]?|"
    r"CE ?\d{3}|CJ ?\d[A-Z]?|PC ?\d{2}|KING ?AIR( [A-Z]?\d+[A-Z]?)?|BE ?\d{2,3}[A-Z]?|B ?\d{3}[A-Z]?|E ?\d{3}|"
    r"EMB ?\d{3}|CITATION \w*\d\w*|CITATION [XV]|LEAR(JET)? ?\d+|FALCON ?\d+\w*|CHALLENGER ?\d+|GLOBAL ?\d+\w*|"
    r"HAWKER ?\d+\w*|PHENOM ?\d+|PILATUS PC ?\d+|TBM ?\d+|DA ?\d{2}|SR ?\d{2}|AS ?\d{3}|EC ?\d{3}|H ?\d{3}|"
    r"AW ?\d{3}|BELL ?\d{3}|R ?\d{2})"
    r"( (LEASING|LEASE|LEASES|LLC|L L C|INC|CORP|CO|LTD|LP|HOLDINGS|HOLDING|AIRCRAFT|AVIATION|ONE|TWO|THREE|I|II|"
    r"III|IV|\d+))*$")
# primary activity that is not a leasing business even with a fleet: manufacturing (31-33) or fuel dealing
NOT_LEASING_NAICS = re.compile(r"^(31|32|33)\d*$")
# not airport fueling: aircraft fuel-cell / fuel-system repair shops and aerial-refuelling contractors (they can still be
# in mro or defense)
NOT_FUELING = re.compile(r"\b(FUEL CELLS?|FUELCELLS?|FUEL SYSTEMS?|FUEL CONTROLS?|BLADDERS?|AERIAL REFUEL\w*|"
                         r"AIR REFUEL\w*|TANKERS?|PETROLEUM HELICOPTERS?)\b")
# passenger carriers are not freight logistics, whatever authority they hold
PASSENGER_NAME = re.compile(r"\b(COACH|COACHES|MOTORCOACH\w*|BUS|BUSES|BUSSES|BUSLINES|LIMOUSINE|LIMOUSINES|LIMO|LIMOS|"
                            r"SHUTTLE|SHUTTLES|CHARTER TOURS?)\b")
PASSENGER_NAICS = re.compile(r"^(485[1-5]\d*|487110)$")
FREIGHT_NAME = re.compile(r"\b(FREIGHT|LOGISTICS|TRUCKING|TRUCK|TRUCKS|CARGO|HAULING|HAULERS?|DELIVERY|DELIVERIES|"
                          r"CARTAGE|DRAYAGE|MOVING|MOVERS|FURNITURE|AUTO TRANSPORT|CAR CARRIERS?)\b")
# FBO / jet-center chains: one company across states (TOLEDO JET CENTER in OH and FL); these leading words are too
# generic to mark one chain (REGIONAL JET CENTER in two states can be two firms)
FBO_GROUP = re.compile(r"\b(JET CENTER|JET CENTERS|JET CENTRE|JETCENTER|FBO|AVFUEL|AIR CENTER|AVIATION CENTER)\b")
FBO_GENERIC_LEAD = {"REGIONAL", "MUNICIPAL", "COUNTY", "CITY", "AIRPORT", "EXECUTIVE", "PREMIER", "PREMIUM", "PRIVATE",
                    "CORPORATE", "INTERNATIONAL", "NATIONAL", "AMERICAN", "US", "USA", "GENERAL", "NORTH", "SOUTH", "EAST",
                    "WEST", "CENTRAL", "NORTHERN", "SOUTHERN", "EASTERN", "WESTERN", "MID", "FIRST", "THE", "AIR", "JET",
                    "AVIATION", "SKY", "STAR", "EAGLE", "GLOBAL", "ELITE", "PRESTIGE", "SIGNATURE", "MILLION", "FLYING"}
# words that, after the core name of another registration in the same state, still name the same company
SAME_CO_TAIL = {"HOLDINGS", "HOLDING", "LEASING", "GROUP", "II", "III", "IV", "2", "3", "4"}
TRUST_OWNER = re.compile(r"\b(TRUST|TRUSTS|TRUSTEE|TRUSTEES|TTEE|OWNER TRUSTEE)\b")
FAA_MAKER_MIN = 50          # an AIRCRAFT name that is, word for word, an FAA registry manufacturer of this many aircraft
SEGMENT_RULES = {
    "basis": "Segments come from PRIMARY activity only. Primary NAICS = the SAM registration's primary NAICS, the "
             "USAspending recipient's top NAICS (the code with the largest obligations), the NAICS of the SBA "
             "borrower's latest loan, or the Connecticut registry NAICS. Secondary SAM NAICS codes never count. An "
             "entity can sit in more than one segment.",
    "mro": "an FAA Part 145 repair station certificate; or primary NAICS 336411, 336412, 336413 or 488190; or primary "
           "NAICS 811310 with an aviation word in the name.",
    "logistics": "an FMCSA carrier record whose primary activity is for-hire freight: authorised or exempt for-hire, "
                 "with power units on file, not marked PRIVATE PROPERTY (a shipper's own fleet that also holds for-hire "
                 "authority does not count) and not a passenger carrier; or active FMCSA broker authority, but only "
                 "when the entity is not a shipper (a shipper = it has FMCSA carrier records, none of them for-hire "
                 "freight as above, and at least one marked PRIVATE PROPERTY); or primary NAICS 484xxx, 488510 or "
                 "493xxx. Never logistics: a passenger carrier, whatever authority it holds (broker authority included), "
                 "when the entity has no for-hire freight carrier record: a name with COACH, BUS, BUSES, MOTORCOACH, "
                 "LIMOUSINE, LIMO, SHUTTLE or CHARTER TOURS (unless the name also says FREIGHT, LOGISTICS, TRUCKING, "
                 "CARGO, DELIVERY, CARTAGE, MOVING or similar); or a SAM, USAspending or SBA primary NAICS "
                 "4851xx-4855xx or 487110; or an FMCSA carrier record flagged as a passenger operator (more buses than "
                 "trucks, or passengers the only cargo). Never logistics: a shipper by primary NAICS, i.e. a SAM, "
                 "USAspending or SBA primary NAICS in 31-33 (manufacturing), 42 (wholesale), 44-45 (retail), 211 (oil "
                 "and gas extraction), 324 (refining) or 4247 (petroleum wholesale), with no 484xxx, 488510 or 493xxx "
                 "code beside it (the SAM registration's primary NAICS when there is one); its trucks haul its own goods.",
    "defense": "Department of Defense awards are at least half of the obligations on the entity's linked contract "
               "awards; or primary NAICS 336414, 336415, 336419, 336992, 332992, 332993, 332994 or 334511.",
    "fueling": "a fuel signal is required. (a) An FBO or into-plane name (FBO, JET CENTER, AVFUEL, INTO-PLANE); or (b) a "
               "fuel signal (a fuel word in the name: FUEL, FUELING, REFUEL, PETROLEUM, AVGAS; or primary NAICS "
               "424710, 424720, 454310, 447190, 457110, 457120 or 457210) together with an aviation signal (an "
               "aviation word in the name, or a primary air-transport or air-support NAICS 4811xx, 4812xx, 48811x or "
               "48819x); or (c) ground-support manufacturing (primary NAICS 333924 or 336413) with a ground-support "
               "word in the name (GROUND SUPPORT, GSE, DEICING, TUG, TOWBAR, BELT LOADER, REFUEL, HYDRANT). Primary "
               "NAICS 488190 on its own never qualifies. Never fueling: a name with FUEL CELL, FUEL SYSTEM(S), FUEL "
               "CONTROL, BLADDER (aircraft fuel-cell and fuel-system repair), AERIAL REFUELING, AIR REFUELING, TANKER "
               "(aerial-refuelling contractors) or PETROLEUM HELICOPTER(S); these can still be in mro or defense. FAA "
               "airport fuel records name no operator, so they cannot be tied to an entity; operators whose names "
               "carry none of these words are missed.",
    "leasing": "a leasing signal is required, one of: (a) %d or more valid registered aircraft owned (status V, not "
               "held by a person); (b) a SAM registration primary NAICS or USAspending recipient top NAICS of 532411 "
               "(aircraft leasing); (c) a SAM or USAspending primary NAICS of 522220 or 532490 with an aviation word in "
               "the name. A leasing, capital or finance word in the name is not a signal on its own, and neither is a "
               "NAICS the filer reports to a state registry. With (b) or (c) the entity is in leasing; with (a) only, it "
               "also needs a primary NAICS 532411 or 481xxx, or to be a registry owner (not a trust or trustee) of at "
               "least 2 valid jets or turboprops with an aviation or leasing word in the name. Never leasing without "
               "(b) or (c): a primary activity in manufacturing (31-33) or fuel dealing (424710, 424720, 454310, "
               "447190, 457110, 457120, 457210) with no 481xxx or 532411 code beside it, since an aircraft maker's or "
               "fuel distributor's own fleet is not a leasing business; the activity is the SAM registration's primary "
               "NAICS when there is one (a USAspending top NAICS follows the largest contract's product code), else "
               "the other primary sources. Never leasing with fewer than %d aircraft: a name made of a tail number (N123AB LEASE LLC) "
               "or an aircraft model (G650 LEASING LLC, KING AIR 350 LLC, PC12 LLC) and legal or leasing words only, "
               "the usual single-aircraft holding company of a private owner. Trustee registrants hide the real lessor "
               "and are left out. Never leasing: an aircraft maker, i.e. a name with AIRCRAFT MANUFACTURING/MFG/"
               "INDUSTRIES/WORKS/FACTORY/DESIGN, an AIRCRAFT name that is word for word an FAA registry manufacturer "
               "of %d or more registered aircraft (PIPER AIRCRAFT INC), or a SAM primary NAICS 3364xx, unless a 532411 "
               "or 481xxx code sits beside it; and, without (b) or (c), an MRO firm's own fleet, i.e. an entity linked "
               "to an FAA Part 145 repair station, or whose same-name registration in the same state holds one (it is in "
               "mro)." % (LEASE_FLEET_MIN, LEASE_FLEET_MIN, FAA_MAKER_MIN),
    "aviation_words": AVIATION_WORD.pattern,
}

# ---------------------------------------------------------------------------------------------- exclusions
SAM_NONTARGET_CODES = {"A8", "2U", "BZ", "A7", "M8", "1R", "G6", "G7", "G8", "HB", "1A", "ZW", "GW", "OH", "QU", "80",
                       "2R", "2F", "12", "NG", "QW", "C6", "C7", "C8", "ZR", "MG", "H6", "TW", "UD", "8B", "86",
                       "TR", "1D", "T4", "KM", "FO", "G5", "G3", "H2", "HK", "6D"}
SAM_TRIBAL_CODES = {"1B": "tribally owned firm", "05": "Alaska Native Corporation owned firm",
                    "8U": "Native Hawaiian Organization owned firm", "3I": "tribal government",
                    "XY": "federally recognised Indian tribe"}
SAM_NONTARGET_STRUCTURE = {"2A": "US government entity", "8H": "tax-exempt corporation", "CY": "foreign government",
                           "X6": "international organisation"}
USA_NONTARGET = {"nonprofit", "higher_education", "educational_institution", "government", "corporate_entity_tax_exempt",
                 "foundation", "national_government", "regional_and_state_government", "local_government",
                 "foreign_government", "international_organization", "indian_native_american_tribal_government",
                 "public_institution_of_higher_education", "private_institution_of_higher_education",
                 "minority_serving_institution_of_higher_education", "regional_organization",
                 "us_territory_or_possession", "council_of_governments", "community_development_corporation",
                 "tribally_owned_firm", "alaskan_native_corporation_owned_firm",
                 "native_hawaiian_organization_owned_firm", "ability_one_program"}
# non-profit business types: they exclude wherever a linked SAM or USAspending record carries them, even on a SAM record
# that also says for-profit
SAM_NONPROFIT_CODES = {"A8", "2U"}
USA_NONPROFIT = {"nonprofit", "foundation", "corporate_entity_tax_exempt"}
GLEIF_NONTARGET_FORM = re.compile(r"non.?profit|nonstock|non.?stock|not.?for.?profit|commercial bank|credit union|"
                                  r"savings bank|national bank|savings association|savings and loan|cooperative|"
                                  r"co-operative|state bank|trust company|foundation", re.I)
GLEIF_NONTARGET_CAT = {"RESIDENT_GOVERNMENT_ENTITY", "INTERNATIONAL_ORGANIZATION"}
REG_NONTARGET_TYPE = {"TX": {"CN", "CM"}, "CO": {"DNC", "FNC", "FCOOP"}, "CT": {"NON-STOCK", "RELIGIOUS"}}
REG_NONTARGET_TEXT = re.compile(r"NOT-FOR-PROFIT|NONPROFIT|NON-PROFIT|COOPERATIVE|BENEVOLENT|DISTRICT IMPROVEMENT")
NONTARGET_NAME = re.compile(
    r"\b(UNIVERSITY|UNIVERSITIES|COLLEGE|COLLEGES|POLYTECHNIC|INSTITUTE|ACADEMY|ACADEMIES|SCHOOL|SCHOOLS|MUSEUM|MUSEUMS|"
    r"HOSPITAL|HOSPITALS|HEALTH ?SYSTEMS?|HEALTH ?CARE SYSTEM|MEDICAL CENTER|MEDICAL CENTRE|CLINIC|CLINICS|"
    r"CREDIT UNION|COOPERATIVE|CO OP|COOP|ELECTRIC MEMBERSHIP|BANK|BANCORP|BANCORPORATION|BANCSHARES|SAVINGS|"
    r"TRUST COMPANY|FOUNDATION|ASSOCIATION|SOCIETY|CHURCH|MINISTRIES|MINISTRY|BLUE CROSS|BLUE SHIELD|SCHOOL DISTRICT|"
    r"AUTOMOBILE CLUB|AUTO CLUB|MOTOR CLUB|AAA CLUB|CIVIL AIR PATROL|TRIBAL|TRIBE|TRIBES|RANCHERIA|PUEBLO OF|"
    r"BAND OF \w+ INDIANS|FELLOWSHIP|EAA CHAPTER|EAA CHAPTERS|LIFE ?FLIGHT|LIFEFLIGHT|ANGEL ?FLIGHTS?|"
    r"WINGS OF HOPE|MERCY (AIR|FLIGHTS?|MEDICAL|MEDEVAC|HEALTH|HOSPITAL|SHIPS?|AIRLIFT|CORPS)|CARE ?FLIGHT|"
    r"(AERO|FLYING|FLYERS|FLYER|AVIATION|GLIDING|GLIDER|SOARING|SKYDIVING|PARACHUTE|BALLOON) "
    r"(CLUB|CLUBS|ASSOCIATION|SOCIETY|COUNCIL))\b|\bHEALTH$")
# MISSION and SOARING mark a non-profit only in these shapes: a bare MISSION or SOARING word also names defense
# contractors (MISSION SYSTEMS, MISSION SOLUTIONS), trucking firms and glider-repair businesses
NONPROFIT_MISSION = re.compile(
    r"\bMISSIONAR(Y|IES)\b|\bMISSION AVIATION\b|\bMISSIONS? (TO|OF|FELLOWSHIP|SOCIETY|BOARD|CHURCH|MINISTR\w*)\b|"
    r"\b(GOSPEL|RESCUE|BAPTIST|CHRISTIAN|EVANGELICAL|LUTHERAN|METHODIST|CATHOLIC|BIBLE|FAITH|JESUS|CHRIST|GODS|"
    r"MEDICAL|MERCY|WORLD|FOREIGN|HOME) MISSIONS?\b")
SOARING_NAME = re.compile(r"\bSOARING\b")
SOARING_BUSINESS = re.compile(r"\b(LLC|L L C|LP|LLP|LTD|AEROSPACE|SOLUTIONS|SERVICES|TECHNOLOGIES|SYSTEMS|ENTERPRISES|"
                              r"TRANSPORT\w*|LOGISTICS|HOLDINGS|TRUCKING|EXPRESS|INDUSTRIES|SALES|REPAIR)\b")
AUTHORITY_NAME = re.compile(
    r"\b(TRANSPORTATION|TRANSIT|TRANSPORT|PORT|PORTS|AIRPORT|AIRPORTS|AVIATION|TURNPIKE|BRIDGE|BRIDGES|TOLL|TOLLWAY|"
    r"HOUSING|PARKING|EXPRESSWAY|THRUWAY|HARBOR|HARBOUR|REGIONAL|MUNICIPAL|COUNTY|CITY|STATE|PUBLIC|DEVELOPMENT|"
    r"REDEVELOPMENT|RAIL|RAILROAD|WATER|SEWER|UTILITY|UTILITIES|POWER|SOLID WASTE|TRANSPORTATION IMPROVEMENT)\s+"
    r"AUTHORITY\b|\bAUTHORITY OF\b|\bAIRPORT COMMISSION\b|\bAIRPORT DISTRICT\b|\bPORT DISTRICT\b|\bTRANSIT DISTRICT\b")
GOV_NAME = re.compile(
    r"^(STATE|CITY|COUNTY|TOWN|TOWNSHIP|VILLAGE|BOROUGH|PORT|COMMONWEALTH|PEOPLE|GOVERNMENT|DEPARTMENT|BOARD|REGENTS|"
    r"TRUSTEES|PRESIDENT AND FELLOWS)\s+OF\b|\bSCHOOL DISTRICT\b|\bCOUNTY AIRPORT\b|"
    r"\bMUNICIPAL AIRPORT\b|\bUNITED STATES\b|\bU S GOVERNMENT\b|\bNATIONAL ACADEMY\b")
BUSINESS_FORM = re.compile(r"\b(INC|INCORPORATED|LLC|L L C|CORP|CORPORATION|CO|COMPANY|LTD|LP|LLP|PLLC)\b")
EXCLUSIONS = {
    "rule": "Not scored (no acq_targets row): non-profits and public bodies, found by any of: SAM business types "
            "(non-profit, foundation, educational, hospital, government, port/transit/airport authority, co-operative "
            "and similar codes: %s; not applied when the same SAM record is a for-profit (2X) corporation or "
            "partnership (structure 2L/2K)); SAM tribal-ownership codes (%s), applied always; SAM entity structure 2A, "
            "8H, CY or X6; USAspending business types (%s); the non-profit types (SAM A8 and 2U; USAspending nonprofit, foundation, "
            "corporate_entity_tax_exempt) exclude wherever a linked SAM or USAspending record carries them, even beside "
            "a for-profit code; GLEIF legal form (non-profit, non-stock, bank, savings, "
            "credit union, co-operative, trust company, foundation) or GLEIF category government or international "
            "organisation; state registry entity types (TX CN/CM, CO DNC/FNC/FCOOP, CT Non-Stock and Religious, "
            "NY/OR not-for-profit, co-operative, benevolent); a name with UNIVERSITY, COLLEGE, POLYTECHNIC, "
            "INSTITUTE, ACADEMY, SCHOOL, MUSEUM, HOSPITAL, HEALTH SYSTEM, MEDICAL CENTER, CLINIC, CREDIT UNION, "
            "COOPERATIVE/CO-OP, ELECTRIC MEMBERSHIP, BANK, BANCORP, BANCSHARES, SAVINGS, TRUST COMPANY, FOUNDATION, "
            "ASSOCIATION, SOCIETY, CHURCH, MINISTRY/MINISTRIES, FELLOWSHIP, BLUE CROSS/SHIELD, SCHOOL DISTRICT, "
            "AUTOMOBILE/MOTOR/AAA CLUB, AERO/FLYING/FLYERS/AVIATION/GLIDING/SOARING/SKYDIVING CLUB, ASSOCIATION, "
            "SOCIETY or COUNCIL, EAA CHAPTER, CIVIL AIR PATROL, LIFE FLIGHT, ANGEL FLIGHT, WINGS OF HOPE, MERCY "
            "AIR/FLIGHT/MEDICAL/HEALTH/HOSPITAL/SHIPS/AIRLIFT/CORPS, CARE FLIGHT (air-medical and humanitarian flying "
            "names that hospital systems and charities use; a name match whatever the legal form, so a for-profit "
            "operator with such a name is left out too; a bare MERCY is not used, as trucking firms carry it), "
            "TRIBAL/TRIBE, RANCHERIA, PUEBLO OF or BAND OF ... "
            "INDIANS (whatever the legal form; a for-profit flight school or academy is left out too); MISSION only "
            "as MISSIONARY, MISSION AVIATION, MISSION(S) TO/OF/FELLOWSHIP/SOCIETY/BOARD/CHURCH/MINISTRY or GOSPEL/"
            "RESCUE/CHRISTIAN/BAPTIST/BIBLE/MEDICAL/WORLD/FOREIGN/HOME (and similar) MISSION(S), because a bare "
            "MISSION also names defense contractors and trucking firms; SOARING unless the name carries LLC, LP, LTD "
            "or a commercial word (AEROSPACE, SOLUTIONS, SERVICES, SYSTEMS, REPAIR...); a public authority name "
            "(TRANSPORTATION, "
            "TRANSIT, PORT, AIRPORT, TURNPIKE, HOUSING, COUNTY, CITY, STATE, REGIONAL ... AUTHORITY, AUTHORITY OF, "
            "AIRPORT COMMISSION or DISTRICT); or a public-body name (STATE OF, CITY OF, COUNTY OF, COUNTY AIRPORT, "
            "MUNICIPAL AIRPORT...) with no business legal form. Also not scored: a company whose normalised name "
            "with ZIP or state matches an organisation with a US address on the U.S. government's Consolidated "
            "Screening List (a screening flag only; the list itself is not published or shown)." % (
                ", ".join(sorted(SAM_NONTARGET_CODES)), ", ".join(sorted(SAM_TRIBAL_CODES)),
                ", ".join(sorted(USA_NONTARGET))),
    "persons": "Not an exclusion: persons and sole proprietors are scored and listed like any other company, and "
               "their rows carry individual = 1 (individual_basis in acq_targets says why): an entity with a linked "
               "record that a source flags as a person or a sole proprietorship (FAA aircraft is_person or individual "
               "registrant, repair-station is_person_calc, FMCSA individual_flag or business organisation INDIVIDUAL, "
               "SAM sole_proprietor or structure 2J, USAspending sole_proprietorship, SBA business type INDIVIDUAL or "
               "is_person_name, GLEIF sole proprietor legal form), or whose name or trade name reads as a person's "
               "name (comma name, two joined person names, the shared given-name/surname screen, a trustee or family "
               "trust with no business word). Filter on individual = 0 for organisations only.",
    "public_body_parent": "Not scored: an entity whose named parent (USAspending recipient parent, SAM parent, GLEIF "
                          "parent or resolve.py's parent_entity_id) is a tribal, state, county or city authority or "
                          "development corporation (TRIBAL/TRIBE/RANCHERIA/PUEBLO OF/BAND OF ... INDIANS, a TRIBAL, "
                          "NATION, COUNTY, CITY, STATE, MUNICIPAL, PORT, ECONOMIC or COMMUNITY DEVELOPMENT "
                          "CORPORATION/AUTHORITY/ENTERPRISE/COMMISSION/DISTRICT, a public authority name, or a "
                          "public-body name with no business legal form); it is a public body's enterprise, not an "
                          "independent company.",
}
# ---------------------------------------------------------------------------------------------- size
PLATFORM_AWARDS = 500_000_000
PLATFORM_FLEET = 250
PLATFORM_JETS = 150
PLATFORM_TRUCKS = 1500
PARENT_GROUP_MIN = 10       # LEI-registered US subsidiaries consolidated by one GLEIF parent
PARENT_UEI_MIN = 5          # SAM/USAspending registrations naming one parent UEI
PARENT_CHILD_MIN = 3        # P4: a named parent that this many SAM/USAspending registrations name (by UEI) is large
PARENT_LEI_CHILD_MIN = 2    # P4: a GLEIF parent that consolidates this many LEI-registered US subsidiaries is large
# P4: a named parent whose legal name reads as a listed holding company or a foreign group parent (name marker, not a
# confirmed listing): ... GROUP, INC.; P.L.C./PLC; N.V.; S.A.; AG; SE; GMBH
LISTED_PARENT = re.compile(r"\bGROUP (INC|INCORPORATED)$|\bP ?L ?C$|\bPLC\b|\bN ?V$|\bS ?A$|\b(AG|SE)$|\bGMBH\b")
# P8: BTS T-100 traffic of the carrier whose name matches exactly (12-month window, either window on file)
BTS_PAX_MIN = 1_000_000
BTS_DEP_MIN = 10_000
BTS_FREIGHT_MIN = 100_000_000     # lb of freight a year: a large cargo carrier
BTS_DBA = re.compile(r"(?i)\bd\s*/?\s*b\s*/?\s*a\b")
BTS_FORM_LAST = {"AG", "NA", "PA", "PC", "SA", "NV", "BV"}   # legal forms that are also words: dropped only when last
# a named parent that is a public body (tribal, state, county or city authority or development corporation): the
# child is not scored
PUBLIC_PARENT = re.compile(
    r"\b(TRIBAL|TRIBE|TRIBES|RANCHERIA|PUEBLO OF|BAND OF \w+ INDIANS|INDIAN COMMUNITY|NATIVE VILLAGE OF)\b|"
    r"\b(TRIBAL|TRIBE|NATION|INDIAN|NATIVE|COUNTY|CITY|STATE|MUNICIPAL|PORT|ECONOMIC|COMMUNITY) DEVELOPMENT "
    r"(CORP|CORPORATION|AUTHORITY|ENTERPRISES?|COMMISSION|DISTRICT)\b")
# not a freight business even with for-hire authority: a primary activity in manufacturing (31-33), wholesale (42,
# 4247 fuel dealers included), retail (44-45), oil and gas extraction (211) or petroleum products (324)
NOT_LOGISTICS_NAICS = re.compile(r"^(31|32|33|42|44|45|211|324)")
LOGISTICS_NAICS = re.compile(r"^(484|488510|493)")
# an aircraft maker by name: a brand followed by AIRCRAFT and a legal form only (PIPER AIRCRAFT INC), or AIRCRAFT with
# a manufacturing word (... AIRCRAFT MANUFACTURING, ... AIRCRAFT INDUSTRIES)
AIRCRAFT_MAKER = re.compile(r"\bAIRCRAFT (MANUFACTURING|MFG|MANUFACTURERS?|INDUSTRIES|WORKS|FACTORY|DESIGNS?)\b")
FAA_MAKERS = set()          # filled by load_faa_makers(): core names of those manufacturers
FAMILY_PREFIX_MAX = 3       # a shared leading name of 2+ words that at most this many distinct names start with
DASH_SPLIT = re.compile(r"\s[-–—]\s")      # TRIUMPH ACTUATION SYSTEMS - YAKIMA: the family name is before it
DANGLING_DBA = re.compile(r"[\s,]+(DBA|D/B/A|D B A|\(DBA\))[\s,.]*$", re.I)   # 'AERO SPRAY INC DBA' -> 'AERO SPRAY INC'
WEB_PARENT_NOT_NAMED = getattr(build_db, "WEB_PARENT_PLACEHOLDER", "a parent not named here")
STEM1_MAX = 40              # a leading word shared by at most this many entity names is distinctive
STEM2_MAX = 25
ACRONYM_MAX = 25            # a short (2-3 letter) or letter-and-digit leading token shared by at most this many names
JV_KEY_MAX = 60             # a JV partner word must lead at most this many entity names
AV_SEGS = ("mro", "defense", "fueling", "leasing")
US_STATES = {"AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI", "ID", "IL", "IN", "IA", "KS", "KY",
             "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH",
             "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "PR", "GU", "VI"}
JV_NAME = re.compile(r"\b(JV\d*|JOINT VENTURES?)\b")
# Hand list (P7h): well-known large or listed parents whose subsidiaries and sites the public sources here do not tie to
# the parent (no parent UEI, LEI relationship or award total on file). (name stem, parent, segments where it applies or
# None for every segment, exact core name only). Stems are compared after legal forms are dropped and single letters are
# joined (L-3 -> L3, J.B. HUNT -> JB HUNT); a stem that is a common word is matched as the exact name only.
BRAND_HAND = [
    ("AAR", "AAR Corp", AV_SEGS, False), ("L3", "L3Harris Technologies", AV_SEGS, False),
    ("L3HARRIS", "L3Harris Technologies", None, False), ("EMBRAER", "Embraer", None, False),
    ("SIGNATURE FLIGHT", "Signature Aviation", None, False), ("SIGNATURE AVIATION", "Signature Aviation", None, False),
    ("GE AVIATION", "GE Aerospace", None, False), ("GE AEROSPACE", "GE Aerospace", None, False),
    ("GE ENGINE", "GE Aerospace", None, False), ("GE HONDA", "GE Aerospace (joint venture)", None, False),
    ("GE ON WING", "GE Aerospace", None, False), ("GE FLIGHT", "GE Aerospace", None, False),
    ("GE ENERGY", "GE Vernova", None, False), ("GE VERNOVA", "GE Vernova", None, False),
    ("BOEING", "The Boeing Company", None, False), ("TEXTRON", "Textron", None, False),
    ("CESSNA", "Textron", AV_SEGS, False), ("HONEYWELL", "Honeywell International", None, False),
    ("ROLLS ROYCE", "Rolls-Royce", None, False), ("SAFRAN", "Safran", None, False),
    ("LUFTHANSA TECHNIK", "Lufthansa Technik", None, False), ("STANDARDAERO", "StandardAero", None, False),
    ("STANDARD AERO", "StandardAero", None, False), ("TRANSDIGM", "TransDigm Group", None, False),
    ("HEICO", "HEICO", None, False), ("HOWMET", "Howmet Aerospace", None, False),
    ("GOODRICH", "RTX (Goodrich)", AV_SEGS, False), ("VSE AVIATION", "VSE Corporation", AV_SEGS, False),
    ("GENERAL DYNAMICS", "General Dynamics", None, False),
    ("UNITED LAUNCH ALLIANCE", "United Launch Alliance (a joint venture of two platform-size companies)", None,
     False),
    ("ATLANTIC AVIATION", "Atlantic Aviation (national FBO network)", AV_SEGS, False),
    ("AMERICAN AIRLINES", "American Airlines Group", None, False), ("DELTA AIR LINES", "Delta Air Lines", None, False),
    ("DELTA AIRLINES", "Delta Air Lines", None, False), ("UNITED AIRLINES", "United Airlines Holdings", None, False),
    ("FEDEX", "FedEx", None, False), ("FEDERAL EXPRESS", "FedEx", None, False), ("UPS", "United Parcel Service", None,
                                                                                 False),
    ("UNITED PARCEL SERVICE", "United Parcel Service", None, False), ("XPO", "XPO", None, False),
    ("JB HUNT", "J.B. Hunt Transport Services", None, False), ("SCHNEIDER NATIONAL", "Schneider National", None, False),
    ("SCHNEIDER LOGISTICS", "Schneider National", None, False), ("TARGET", "Target Corporation", None, True),
    ("TARGET STORES", "Target Corporation", None, False), ("WALMART", "Walmart", None, False),
    ("WAL MART", "Walmart", None, False), ("HOME DEPOT", "The Home Depot", None, False),
]
SIZE_RULE = (
    "size_band 'platform' (too large for an add-on, or not independent; kept in acq_targets, left out of the web "
    "lists) when any of: P1 federal contract obligations %s over $500M (USAspending recipient fiscal-year totals, all "
    "linked awards); P2 more than %d valid aircraft, or more than %d jets and turboprops; P3 more than 1,500 power "
    "units; P4g the entity is itself a group parent: %d or more SAM/USAspending registrations name its UEI as their "
    "parent, or it consolidates %d or more LEI-registered US subsidiaries in GLEIF; P6 other than small, in every "
    "segment: a linked USAspending recipient's business types (or the USAspending types on its SAM record) include "
    "other_than_small_business, or the SAM registration marks its primary NAICS as not small (primary_naics_small = "
    "N, the entity's own answer against the SBA size standard for that code, which counts affiliates); size_basis names "
    "which; a P6 registration seeds the P5 name-word families only when its primary NAICS is manufacturing (31-33) and "
    "the flag comes from USAspending business types; any other P6 registration seeds only the P5 same-name rule (other "
    "registrations with the same name), and a P4 large-parent finding that rests only on such a P6 does not seed the "
    "name-word families either; P4 owned by a large parent: a parent other than the entity itself is named by USAspending "
    "(recipient parent), SAM (parent UEI), GLEIF (direct or ultimate accounting-consolidation parent) or resolve.py's "
    "parent_entity_id, and that parent is large: it is itself platform-size by P1-P3, P4g or P6, or %d or more "
    "registrations name its UEI, or it consolidates %d or more US LEIs, or its name matches a platform-size company "
    "(P5 rules), or it has %d or more child registrations in the data (SAM/USAspending registrations naming its UEI) "
    "or %d or more LEI-registered US subsidiaries it consolidates in GLEIF, or its legal name carries a listed-company "
    "or foreign-group marker (GROUP, INC.; P.L.C./PLC; N.V.; S.A.; AG; SE; GMBH; a name marker, not a confirmed "
    "listing), or the entity's own records say other than small business (the SBA counts the whole group for size); "
    "size_basis reads 'P4 subsidiary of <parent>', and a parent name that does not pass the publish name screen reads "
    "'%s'; "
    "P5 name family (a modelled name match, not a confirmed ownership link) of any P1-P4 platform entity: the same "
    "name (legal form aside), or same-name registrations that together pass a P1-P3 threshold, or the same leading "
    "name word (4+ letters, not an English dictionary word, given name, surname or common business word; first word "
    "of at most %d distinct names), or the same leading two words (not both dictionary words or both business words; "
    "at most %d distinct names), or a name that starts with the full two-word name of a platform entity (e.g. FEDERAL "
    "EXPRESS); trustee registrants never seed a family. P7 brand family (a modelled name match, not a confirmed "
    "ownership link): the platform parents are every P1-P4 platform entity plus every large parent that USAspending, "
    "SAM or GLEIF names (P4), and their names also seed P5; in addition (P7a) a name whose first word is the same "
    "short or letter-and-digit brand token as a platform group parent (a platform parent that 2 or more other "
    "SAM/USAspending registrations name as parent, that consolidates 2 or more US LEIs, or that a source names as a "
    "large parent; the token is 3 letters and not an English word, or 3+ characters mixing letters and digits such as "
    "NV5 or CH2M; not a "
    "US state code, given name or surname; the first word of at most %d distinct names) is platform in the segments "
    "where that parent's registrations are scored (so AAR aerospace sites count, an unrelated AAR trucking firm "
    "does not); (P7j) a joint venture (JV, JOINT VENTURE) whose name contains the leading two words of a platform "
    "parent, or its leading word when that word is 4+ letters that are not an English word, business word or given "
    "name, or a surname that is not itself a dictionary word (JACOBS, AECOM; not BAKER), or a brand token of a group parent as in P7a, is platform (owned in part by a "
    "platform); (P7h) HAND LIST, "
    "not from the data: a name that starts with the stem of a well-known large or listed parent whose subsidiaries and "
    "sites the sources here leave unlinked (%s; the aerospace-only stems AAR, L3, CESSNA, GOODRICH, VSE AVIATION and "
    "ATLANTIC AVIATION apply in mro, defense, fueling and leasing only; TARGET matches the exact name only). Single characters "
    "that hold a digit are one word (L-3 = L3); for the hand list every run of single letters is one word (J.B. HUNT = "
    "JB HUNT). P8 BTS T-100 traffic: in mro, defense, fueling and leasing, a registration whose name (legal form aside, "
    "2+ words; exact match, no fuzzy matching) is the name of a carrier in BTS T-100 that in a 12-month window on file "
    "reports %s or more passengers, %s or more departures, or %s lb or more of freight, and that owns registered "
    "aircraft or has a primary NAICS 481xxx. P9 sibling family: registrations that name the same parent UEI "
    "(SAM/USAspending), or whose names agree up to ' - ' or ' \u2013 ' (TRIUMPH ACTUATION SYSTEMS - YAKIMA with "
    "TRIUMPH ACTUATION SYSTEMS LLC), form one family; if any member is platform by P1-P8, every member is. "
    "Otherwise 'add_on'. Known gap: other very large companies with no federal "
    "awards, no large fleet or truck count, no parent or group record and no hand-list stem cannot be detected from "
    "these sources." % (
        WINDOW_LABEL, PLATFORM_FLEET, PLATFORM_JETS, PARENT_UEI_MIN, PARENT_GROUP_MIN, PARENT_UEI_MIN,
        PARENT_GROUP_MIN, PARENT_CHILD_MIN, PARENT_LEI_CHILD_MIN, WEB_PARENT_NOT_NAMED, STEM1_MAX, STEM2_MAX,
        ACRONYM_MAX, ", ".join(sorted({s for s, _p, _sc, _x in BRAND_HAND})),
        "{:,}".format(BTS_PAX_MIN), "{:,}".format(BTS_DEP_MIN), "{:,}".format(BTS_FREIGHT_MIN)))
TIE_RULE = ("Top %d add-on-sized companies per segment by score; ties are broken by the number of independent public "
            "datasets agreeing (more first), then the lowest link confidence (higher first), then size (awards, fleet "
            "or power units for the segment, smaller first, unknown size last), then a stable hash of the entity id; "
            "never by name. One row per company per segment: registrations with the same name (legal form aside) in "
            "the same state, with a shared UEI, LEI or named parent, or with a distinctive leading name word in any "
            "state, and registrations with the same full name (legal form included) in any state when that name is "
            "not generic (three or more words, one of them not a business word or personal name, or a word that is "
            "not an English word; two plain English words such as JET AIR are generic), FBO or jet-center names that "
            "agree up to the FBO phrase (NAPLES JET CENTER HOLDINGS = NAPLES JET CENTER) in the same state, or in any "
            "state when a word before the phrase is not generic (TOLEDO JET CENTER in two states; REGIONAL JET CENTER "
            "is generic), and in the same state a name that extends another by HOLDINGS, HOLDING, LEASING, GROUP, a "
            "number (II, 2) or 'OF <place>' are one company; also one company: registrations naming the same parent "
            "(its UEI, LEI or name); in the same state, the same first two words when one is distinctive (3+ letters; "
            "not a business word, personal name, state code or generic lead word) and either not an English word or "
            "the pair starts at most %s distinct names, or the same distinctive first word that is not an English word "
            "(KALITTA AIR = KALITTA CHARTERS II); outside logistics, in any state, a shared leading name of 2+ words "
            "with a distinctive word that at most %s distinct names start with and nothing after it but business words, "
            "HOLDINGS/GROUP, II-IV or numbers (GUARDIAN FLIGHT = GUARDIAN FLIGHT HOLDINGS; RED STAR AERO HOLDINGS = RED "
            "STAR AERO SERVICES), and 'X OF <place>' names of one X of 2+ words (FREEMAN HOLDINGS OF BAKERSFIELD = "
            "FREEMAN HOLDINGS OF WEST TEXAS); a trailing DBA with no trade name after it (X INC DBA, "
            "X, D/B/A) is dropped before names are compared. Only "
            "the best-linked registration (most datasets, then highest link confidence, then score) is ranked; the "
            "others' entity ids are in same_company_ids and their acq_targets rows carry dup_of. Platform-size rows "
            "are grouped the same way. Platform-size rows and every other scored row are in the database table "
            "acq_targets. The web lists hold only rows whose name, and the name of the record their entity is "
            "anchored on, pass the publish name screen (build_db.py publish), applied before the top rows are "
            "chosen.").replace("at most %s distinct", "at most " + str(FAMILY_PREFIX_MAX) + " distinct")

RATING_COLS = [("r_accessory", "Accessory"), ("r_airframe", "Airframe"), ("r_instrument", "Instrument"),
               ("r_limited", "Limited"), ("r_powerplant", "Powerplant"), ("r_propeller", "Propeller"),
               ("r_radio", "Radio")]
TX_FOREIGN = {"CF", "CI", "CM", "CS", "CU", "CX", "AC", "AF", "PF", "PY", "PW", "SF", "TF", "TI", "HF"}
TX_RTT = {"A": ("Active (Texas right to transact: A)", True),
          "D": ("Active, eligible for termination or withdrawal (Texas right to transact: D)", None),
          "N": ("Forfeited (Texas right to transact: N)", False),
          "I": ("Franchise tax involuntarily ended (Texas right to transact: I)", False),
          "U": ("Franchise tax not established (Texas right to transact: U)", None)}
REG_INACTIVE = {"VOLUNTARILY DISSOLVED", "FORFEITED", "DISSOLVED", "ADMINISTRATIVELY DISSOLVED", "WITHDRAWN", "REVOKED",
                "MERGED", "CANCELLED", "REJECTED", "EXPIRED RESERVATION", "CONVERTED", "CONVERTED OUT", "EXPIRED",
                "JUDICIALLY DISSOLVED", "RENUNCIATED", "DISSOLVED (TERM EXPIRED)", "REMOVED", "DOMESTICATED",
                "REDOMESTICATED", "EFFECTIVENESS PREVENTED"}


# ---------------------------------------------------------------------------------------------- helpers
def jl(v):
    if v is None or v == "":
        return None
    if isinstance(v, (list, dict)):
        return v
    try:
        return json.loads(v)
    except ValueError:
        return None


def up(s):
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9 ]+", " ", (s or "").upper())).strip()


def num(v):
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def iso(v):
    if not v:
        return None
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", str(v))
    return m.group(1) if m else None


def truthy(v):
    return v not in (None, "", 0, "0", False, "false", "False", "N", "n")


def stable_hash(eid):
    return hashlib.sha1(eid.encode("utf-8")).hexdigest()


def fetch(conn, table, cols, rids):
    """{rid: dict(cols)} for the given rowids (one scan of the table)."""
    out = {}
    if not rids or not has_table(conn, table):
        return out
    have = set(table_cols(conn, table))
    use = [c for c in cols if c in have]
    q = 'SELECT rowid, %s FROM "%s"' % (", ".join('"%s"' % c for c in use), table)
    for r in conn.execute(q):
        if r[0] in rids:
            d = dict.fromkeys(cols)
            d.update(zip(use, r[1:]))
            out[r[0]] = d
    return out


# ---------------------------------------------------------------------------------------------- geography
def zcta_centroids():
    os.makedirs(RAW, exist_ok=True)
    meta = None
    try:
        idx = urllib.request.urlopen(urllib.request.Request(GAZ_INDEX, headers={"User-Agent": UA}), timeout=60).read()
        years = sorted(set(int(y) for y in re.findall(r"(\d{4})_Gazetteer/", idx.decode("utf-8", "replace"))))
        for y in reversed(years):
            url = "%s%d_Gazetteer/%d_Gaz_zcta_national.zip" % (GAZ_INDEX, y, y)
            try:
                resp = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=120)
                body = resp.read()
                lm = resp.headers.get("Last-Modified")
            except Exception as e:      # noqa: BLE001
                log("gazetteer", y, "not available:", e)
                continue
            path = os.path.join(RAW, os.path.basename(url))
            with open(path, "wb") as f:
                f.write(body)
            asof = None
            if lm:
                try:
                    asof = dt.datetime.strptime(lm, "%a, %d %b %Y %H:%M:%S GMT").date().isoformat()
                except ValueError:
                    pass
            meta = {"key": "census_zcta", "title": "Census Gazetteer ZCTA file %d (ZIP centroids)" % y,
                    "publisher": "US Census Bureau", "url": url, "file": os.path.basename(url),
                    "retrieved": dt.date.today().isoformat(), "bytes": len(body),
                    "sha256": hashlib.sha256(body).hexdigest(), "source_as_of": asof}
            break
    except Exception as e:      # noqa: BLE001
        log("gazetteer index failed:", e)
    if meta is None:
        raise SystemExit("no Census ZCTA gazetteer could be downloaded")
    cent = {}
    path = os.path.join(RAW, meta["file"])
    try:
        with zipfile.ZipFile(path) as z:
            name = [n for n in z.namelist() if n.endswith(".txt")][0]
            with z.open(name) as fh:
                lines = io.TextIOWrapper(fh, encoding="utf-8", errors="replace")
                first = lines.readline()
                sep = "|" if "|" in first else "\t"
                header = [h.strip() for h in first.split(sep)]
                for line in lines:
                    rec = dict(zip(header, [p.strip() for p in line.split(sep)]))
                    try:
                        cent[rec["GEOID"]] = (float(rec["INTPTLAT"]), float(rec["INTPTLONG"]))
                    except (KeyError, ValueError):
                        continue
    finally:
        os.remove(path)
    meta["rows"] = len(cent)
    log("ZCTA centroids:", len(cent), meta["url"])
    return cent, meta


def haversine(a, b, c, d):
    r = 3958.8
    p1, p2 = math.radians(a), math.radians(c)
    dp, dl = p2 - p1, math.radians(d - b)
    x = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(x)))


class AirportGrid:
    def __init__(self, airports):
        self.cells = collections.defaultdict(list)
        for a in airports:
            self.cells[(math.floor(a["lat"]), math.floor(a["lon"]))].append(a)

    def nearest(self, lat, lon):
        cy, cx = math.floor(lat), math.floor(lon)
        best, bd = None, 1e9
        for r in range(0, 40):
            cells = [(cy + dy, cx + dx) for dy in range(-r, r + 1) for dx in range(-r, r + 1)
                     if max(abs(dy), abs(dx)) == r]
            for c in cells:
                for a in self.cells.get(c, ()):
                    d = haversine(lat, lon, a["lat"], a["lon"])
                    if d < bd:
                        best, bd = a, d
            mile_per_deg = 69.0 * math.cos(math.radians(min(89.0, abs(lat) + r + 1)))
            if best is not None and bd <= max(0, r) * mile_per_deg:
                break
        return best, bd


def load_airports(conn):
    deps = {}
    if has_table(conn, "bts_t100__airport_year"):
        wins = [w for (w,) in conn.execute("SELECT DISTINCT window FROM bts_t100__airport_year") if w]
        latest = max(wins) if wins else None
        for code, dep in conn.execute("SELECT airport_code, departures_performed FROM bts_t100__airport_year WHERE "
                                      "window=? AND country='US'", (latest,)):
            deps[code] = dep
    out = []
    for rid, code, name, lat, lon, ops, ops_est, enpl in conn.execute(
            "SELECT rowid, faa_id, name, lat, lon, ops_total, ops_est, enplanements_cy25 FROM faa_airports_fuel__airports "
            "WHERE sells_jet_fuel=1 AND lat IS NOT NULL AND lon IS NOT NULL"):
        out.append({"code": code, "name": name, "lat": float(lat), "lon": float(lon), "ops": ops,
                    "ops_est": bool(ops_est) if ops is not None and ops_est is not None else None, "enpl": enpl,
                    "deps": deps.get(code)})
    log("jet-fuel airports:", len(out), "with T-100 departures:", sum(1 for a in out if a["deps"] is not None))
    return out


# ---------------------------------------------------------------------------------------------- bands
def band_fleet(n):
    if not n:
        return 0.0
    return 1.0 if n <= 50 else 0.5 if n <= 150 else 0.2


def band_trucks(n):
    if not n or n <= 0:
        return 0.0
    return 0.3 if n < 10 else 1.0 if n <= 250 else 0.5 if n <= 1000 else 0.2


def band_drivers(n):
    if not n or n <= 0:
        return 0.0
    return 0.3 if n < 10 else 1.0 if n <= 300 else 0.5 if n <= 1500 else 0.2


def band_awards(usd):
    if usd is None or usd <= 0:
        return 0.0
    if usd < 100_000:
        return 0.2
    if usd < 1_000_000:
        return 0.5
    if usd <= 100_000_000:
        return 1.0
    if usd <= 500_000_000:
        return 0.4
    return 0.1


def band_sba(last, chargeoffs, today):
    if not last:
        return 0.0
    yrs = (today - dt.date.fromisoformat(last[:10])).days / 365.25
    f = 1.0 if yrs <= 5 else 0.6 if yrs <= 10 else 0.3 if yrs <= 20 else 0.1
    return f * (0.5 if chargeoffs else 1.0)


def band_age(formed, active, today):
    if active is False:
        return 0.0
    yrs = (today - dt.date.fromisoformat(formed[:10])).days / 365.25
    if yrs >= 5:
        return 1.0 if active else 0.7
    return 0.4 if active else 0.3


def band_airport(miles, ops):
    prox = 1.0 if miles <= 5 else 0.7 if miles <= 15 else 0.4 if miles <= 30 else 0.15 if miles <= 60 else 0.0
    if ops is None:                 # TAF gives no count: the traffic part is left out, never the lowest band
        return 0.6 * prox
    t = 1.0 if ops >= 100_000 else 0.6 if ops >= 25_000 else 0.3 if ops >= 5_000 else 0.1
    return 0.6 * prox + 0.4 * t


def band_ratings(ratings, acc):
    return min(1.0, 0.4 + 0.1 * len(ratings) + (0.1 if acc else 0.0))


def band_lei(reg, status):
    if status == "INACTIVE":
        return 0.0
    return 1.0 if reg == "ISSUED" else 0.5 if reg == "LAPSED" else 0.0


def band_corr(n):
    return 0.0 if n <= 1 else 0.5 if n == 2 else 0.8 if n == 3 else 1.0


# ---------------------------------------------------------------------------------------------- registries
def reg_domestic(r):
    st, t = r["registry_state"], (r["type"] or "").upper()
    if st == "TX":
        return bool(t) and t not in TX_FOREIGN
    if st in ("NY", "OR"):
        return t.startswith("DOMESTIC")
    if st == "CO":
        return t.startswith("D")
    if st == "CT":
        return (r["jurisdiction"] or "").upper() == "DOMESTIC"
    return False


def reg_status(r):
    """(display status, active True/False/None) as the publisher gives it."""
    st, s = r["registry_state"], (r["status"] or "").strip()
    if st == "TX":
        return TX_RTT.get((r["tx_right_to_transact_code"] or "").strip().upper(), (None, None))
    if st in ("NY", "OR"):
        return "On the %s active-entity list" % st, True
    u = s.upper()
    if not u:
        return None, None
    if st == "CO":
        if u in ("GOOD STANDING", "EXISTS"):
            return s, True
        if u in ("DELINQUENT", "NONCOMPLIANT", "REGISTERED AGENT RESIGNED"):
            return s, None
        return s, False
    if st == "CT":
        if u == "ACTIVE":
            return s, True
        return s, (False if u in REG_INACTIVE else None)
    return s, None


def reg_nontarget(r):
    st, t = r["registry_state"], (r["type"] or "").upper()
    if t in REG_NONTARGET_TYPE.get(st, ()):
        return "%s registry entity type %s" % (st, r["type"])
    if st in ("NY", "OR") and REG_NONTARGET_TEXT.search(t):
        return "%s registry entity type %s" % (st, r["type"])
    return None


# ---------------------------------------------------------------------------------------------- persons
class PersonScreen:
    def __init__(self, conn):
        given, surnames = set(), set()
        if resolve.load_given_names:
            given, surnames = resolve.load_given_names(resolve.FAA_AIRCRAFT_STAGE)
        log("person-name screen word lists (in memory only): %d given names, %d surnames" % (len(given), len(surnames)))
        self.rd = resolve.Reader(conn, given, surnames)
        self.biz = set(resolve.BUSINESS_WORDS) | set(resolve.LEGAL)

    def basis(self, name):
        if not name:
            return None
        b = self.rd.person_name(name)
        if b:
            return b
        toks = up(name).split()
        if TRUST_OWNER.search(" ".join(toks)) or re.search(r"\b(FAMILY|REVOCABLE|IRREVOCABLE|LIVING) TRUST\b",
                                                            " ".join(toks)):
            rest = [t for t in toks if t not in ("TRUST", "TRUSTS", "TRUSTEE", "TRUSTEES", "TTEE", "TR", "AS", "OF",
                                                 "THE", "UA", "UTA", "DTD", "DATED", "FAMILY", "REVOCABLE",
                                                 "IRREVOCABLE", "LIVING", "AND", "U", "A")
                    and not t.isdigit()]
            if rest and not set(rest) & self.biz:
                return "trustee_or_family_trust"
            if rest and self.rd.person_name(" ".join(rest)):
                return "trustee_or_family_trust"
        return None


def org_ids(ent):
    x = jl(ent["ids"]) or {}
    return {"lei": ent["lei"], "uei": ent["uei"], "cage": ent["cage"], "duns": x.get("duns") if isinstance(x, dict) else None,
            "state_registration": ent["state_ids"]}


def org_sizes(facts):
    """Sizes from facts for org_signal: employees (est.), power units, aircraft, federal contracts."""
    def n(k):
        v = facts.get(k)
        return v.get("n") if isinstance(v, dict) else v
    return {"employees": n("employees_est"), "power_units": n("power_units"), "aircraft": n("fleet"), "contracts": n("awards")}


def source_person_flag(v):
    """A linked record that its source flags as a person or a sole proprietorship (basis text), else None."""
    for a in recs(v, ("faa_registry", "aircraft")):
        if truthy(a["is_person"]):
            return "faa_registry aircraft is_person"
    for o in recs(v, ("faa_registry", "owners")):
        if str(o["registrant_type"] or "") == "1":
            return "faa_registry individual registrant"
    for s in recs(v, ("faa_repair_stations", "stations")):
        if truthy(s["is_person_calc"]):
            return "faa_repair_stations is_person_calc"
    for c in recs(v, ("fmcsa_census", "carriers")):
        if truthy(c["individual_flag"]) or (c["business_org"] or "").upper() == "INDIVIDUAL":
            return "fmcsa_census carrier individual"
    for b in recs(v, ("fmcsa_census", "brokers")):
        if truthy(b["individual_flag"]) or (b["census_business_org"] or "").upper() == "INDIVIDUAL":
            return "fmcsa_census broker individual"
    for s in recs(v, ("sam_fpds_entities", "entities")):
        if truthy(s["sole_proprietor"]) or s["entity_structure"] == "2J":
            return "sam_fpds_entities sole proprietor"
        if "sole_proprietorship" in (jl(s["business_types_usaspending"]) or []):
            return "sam_fpds_entities sole proprietorship"
    for r in recs(v, ("usaspending_awards", "recipients")):
        if "sole_proprietorship" in (jl(r["business_types"]) or []):
            return "usaspending_awards sole proprietorship"
    for b in recs(v, ("sba_loans", "borrowers")):
        if (b["business_type"] or "").upper() == "INDIVIDUAL" or truthy(b["is_person_name"]):
            return "sba_loans individual borrower"
    for g in recs(v, ("gleif_lei", "entities")):
        if re.search(r"SOLE.?PROPRIET", "%s %s" % (g["legal_form_name"] or "", g["legal_form_code"] or ""), re.I):
            return "gleif_lei sole proprietor"
    return None


# ---------------------------------------------------------------------------------------------- gather
ENT_COLS = ["entity_id", "name", "dba", "city", "state", "zip5", "lat", "lon", "geo_precision", "uei", "cage",
            "dot_number", "mc_number", "faa_cert", "lei", "state_ids", "ids", "legal_form_class", "parent_entity_id",
            "parent_basis", "datasets", "n_records", "min_conf"]
SRC = {
    ("faa_repair_stations", "stations"): ["faa_cert", "lat", "lon", "accessory_capable_calc", "is_us", "is_person_calc"]
    + [c for c, _ in RATING_COLS],
    ("faa_registry", "owners"): ["name", "aircraft", "jets", "turboprops", "registrant_type"],
    ("faa_registry", "aircraft"): ["status_code", "year_mfr", "type_engine", "is_person"],
    ("fmcsa_census", "carriers"): ["power_units", "drivers", "pu_plausible", "for_hire", "exempt_for_hire",
                                   "private_property", "passenger_operator", "individual_flag", "business_org"],
    ("fmcsa_census", "brokers"): ["authority_status", "carrier_authority_active", "census_power_units",
                                  "census_drivers", "individual_flag", "census_business_org", "census_status",
                                  "census_carship"],
    ("sam_fpds_entities", "entities"): ["uei", "primary_naics", "primary_naics_small", "sam_status", "entity_start_date",
                                        "entity_structure", "business_types", "business_types_usaspending",
                                        "parent_uei", "parent_name", "sole_proprietor"],
    ("usaspending_awards", "recipients"): ["uei", "obligated_fy2024", "obligated_fy2025", "obligated_fy2026",
                                           "obligated_fy2027_to_date", "business_types", "top_naics", "parent_uei",
                                           "parent_name", "award_count"],
    ("usaspending_awards", "awards"): ["agency", "sub_agency", "obligated", "base_obligation_date"],
    ("sba_loans", "borrowers"): ["loans", "gross_approval_sum", "last_approval", "chargeoffs", "naics",
                                 "business_type", "is_person_name"],
    ("sba_loans", "loans"): ["approval_date", "naics"],
    ("gleif_lei", "entities"): ["lei", "registration_status", "entity_status", "entity_creation_date", "category",
                                "legal_form_code", "legal_form_name", "direct_parent_lei", "ultimate_parent_lei"],
    ("state_registries", "entities"): ["registry_state", "entity_id", "type", "status", "formed", "jurisdiction",
                                       "tx_right_to_transact_code", "naics"],
}
FY_KEYS = ["obligated_fy2024", "obligated_fy2025", "obligated_fy2026", "obligated_fy2027_to_date"]


def gather(conn):
    ents = {}
    for r in conn.execute("SELECT %s FROM entities" % ", ".join(ENT_COLS)):
        ents[r[0]] = dict(zip(ENT_COLS, r))
    log("entities:", len(ents))
    lk = collections.defaultdict(lambda: collections.defaultdict(list))
    rids = collections.defaultdict(set)
    n = 0
    for eid, ds, tbl, rid, method, conf in conn.execute(
            "SELECT entity_id, dataset, tbl, rid, method, confidence FROM links WHERE merged=1"):
        lk[eid][(ds, tbl)].append((rid, method, conf))
        rids[(ds, tbl)].add(rid)
        n += 1
    log("merged links:", n)
    data = {}
    for key, cols in SRC.items():
        data[key] = fetch(conn, "%s__%s" % key, cols, rids.get(key))
        log("  %s.%s: %d records" % (key[0], key[1], len(data[key])))
    return ents, lk, data


def gleif_parents(conn):
    """(parent LEI -> number of distinct consolidated US children, child LEI -> [(parent LEI, parent name, type)],
    LEI -> legal name)."""
    kids = collections.defaultdict(set)
    rel = collections.defaultdict(list)
    names = {}
    if has_table(conn, "gleif_lei__relationships"):
        for c, p, pn, t, cus in conn.execute(
                "SELECT child_lei, parent_lei, parent_name, relationship_type, child_is_us FROM gleif_lei__relationships "
                "WHERE relationship_type IN ('IS_DIRECTLY_CONSOLIDATED_BY','IS_ULTIMATELY_CONSOLIDATED_BY') AND "
                "relationship_status='ACTIVE' AND parent_lei IS NOT NULL"):
            if truthy(cus) or cus is None:
                kids[p].add(c)
            rel[c].append((p, pn, "direct" if t == "IS_DIRECTLY_CONSOLIDATED_BY" else "ultimate"))
            if pn:
                names.setdefault(p, pn)
    if has_table(conn, "gleif_lei__entities"):
        for lei, nm_ in conn.execute("SELECT lei, name FROM gleif_lei__entities"):
            if nm_:
                names[lei] = nm_
    return {p: len(v) for p, v in kids.items()}, rel, names


def parent_uei_counts(conn):
    """parent UEI -> number of distinct child UEIs naming it (SAM registrations and USAspending recipients)."""
    kids = collections.defaultdict(set)
    for t in ("sam_fpds_entities__entities", "usaspending_awards__recipients"):
        if has_table(conn, t):
            for c, p in conn.execute('SELECT uei, parent_uei FROM "%s" WHERE parent_uei IS NOT NULL AND '
                                     "parent_uei <> '' AND parent_uei <> coalesce(uei,'')" % t):
                kids[p].add(c or "?")
    return {p: len(v) for p, v in kids.items()}


# ---------------------------------------------------------------------------------------------- per entity
def build_view(ent, links, data):
    v = {"ent": ent, "links": links}
    for key in SRC:
        v[key] = [(data[key][rid], m, c) for rid, m, c in links.get(key, []) if rid in data[key]]
    v["datasets"] = sorted({ds for (ds, _t), lst in links.items() if lst})
    return v


def recs(v, key):
    return [d for d, _m, _c in v[key]]


def exclusion(v, ent_names):
    why = []
    for s in recs(v, ("sam_fpds_entities", "entities")):
        if s["entity_structure"] in SAM_NONTARGET_STRUCTURE:
            why.append("SAM entity structure %s (%s)" % (s["entity_structure"],
                                                         SAM_NONTARGET_STRUCTURE[s["entity_structure"]]))
        bt = set(jl(s["business_types"]) or [])
        forprofit = "2X" in bt and s["entity_structure"] in ("2L", "2K")
        hit = bt & SAM_NONTARGET_CODES
        if hit and (not forprofit or hit & SAM_NONPROFIT_CODES):
            why.append("SAM business type %s" % ", ".join(sorted(hit)))
        hit = bt & set(SAM_TRIBAL_CODES)
        if hit:
            why.append("SAM business type %s (%s)" % (", ".join(sorted(hit)),
                                                      ", ".join(SAM_TRIBAL_CODES[h] for h in sorted(hit))))
        ub = set(jl(s["business_types_usaspending"]) or [])
        hit = ub & USA_NONTARGET
        if hit and not (forprofit and not hit & ({"tribally_owned_firm", "alaskan_native_corporation_owned_firm",
                                                  "native_hawaiian_organization_owned_firm"} | USA_NONPROFIT)):
            why.append("USAspending business type %s" % ", ".join(sorted(hit)))
    for r in recs(v, ("usaspending_awards", "recipients")):
        hit = set(jl(r["business_types"]) or []) & USA_NONTARGET
        if hit:
            why.append("USAspending business type %s" % ", ".join(sorted(hit)))
    for g in recs(v, ("gleif_lei", "entities")):
        if g["category"] in GLEIF_NONTARGET_CAT:
            why.append("GLEIF category %s" % g["category"])
        if g["legal_form_name"] and GLEIF_NONTARGET_FORM.search(g["legal_form_name"]):
            why.append("GLEIF legal form %s" % g["legal_form_name"])
    for r in recs(v, ("state_registries", "entities")):
        w = reg_nontarget(r)
        if w:
            why.append(w)
    for nmx in ent_names:
        u = up(nmx)
        if not u:
            continue
        if NONTARGET_NAME.search(u) or NONPROFIT_MISSION.search(u) or (SOARING_NAME.search(u) and
                                                                        not SOARING_BUSINESS.search(u)):
            why.append("name marks a non-profit, club, mission, school, museum, hospital, bank, tribal body or "
                       "co-operative")
        elif AUTHORITY_NAME.search(u):
            why.append("name marks a public authority")
        elif GOV_NAME.search(u) and not BUSINESS_FORM.search(u):
            why.append("name marks a public body")
    return sorted(set(why))


def primary_naics(v):
    """[(code, where)] from primary-activity sources only."""
    out = []
    for s in recs(v, ("sam_fpds_entities", "entities")):
        if s["primary_naics"]:
            out.append((str(s["primary_naics"]), "SAM registration primary NAICS"))
    for r in recs(v, ("usaspending_awards", "recipients")):
        if r["top_naics"]:
            out.append((str(r["top_naics"]), "USAspending recipient top NAICS"))
    loans = [d for d in recs(v, ("sba_loans", "loans")) if d["approval_date"] and d["naics"]]
    if loans:
        out.append((str(max(loans, key=lambda d: d["approval_date"])["naics"]), "NAICS of the latest SBA loan"))
    else:
        for b in recs(v, ("sba_loans", "borrowers")):
            codes = jl(b["naics"]) or []
            if len(codes) == 1:
                out.append((str(codes[0]), "SBA borrower NAICS"))
    for r in recs(v, ("state_registries", "entities")):
        if r["registry_state"] == "CT" and r["naics"]:
            out.append((str(r["naics"]), "Connecticut registry NAICS"))
    return out


def recipient_fy_total(v):
    """Net federal obligations FY2024 to date over the linked USAspending recipient records (used for size only)."""
    vals = [num(r[c]) for r in recs(v, ("usaspending_awards", "recipients")) for c in FY_KEYS if num(r[c]) is not None]
    return round(sum(vals)) if vals else None


def facts_for(v, today, airport):
    facts, frac, src = {}, {}, collections.defaultdict(set)
    # FAA ratings
    st = recs(v, ("faa_repair_stations", "stations"))
    ratings = sorted({lab for s in st for c, lab in RATING_COLS if s[c]})
    if ratings:
        acc = any(s["accessory_capable_calc"] for s in st)
        facts["faa_ratings"] = ratings
        frac["faa_ratings"] = band_ratings(ratings, acc)
        src["faa_ratings"].add("faa_repair_stations")
    # fleet from linked valid aircraft
    ac = [a for a in recs(v, ("faa_registry", "aircraft")) if a["status_code"] == "V"]
    if ac:
        n = len(ac)
        jt = sum(1 for a in ac if str(a["type_engine"] or "") in ("2", "4", "5"))
        years = [int(a["year_mfr"]) for a in ac if a["year_mfr"]]
        f = {"n": n, "jets_turboprops": jt, "years_known_n": len(years)}
        if years and len(years) >= 0.6 * n:
            f["avg_age_yrs_calc"] = round(today.year - sum(years) / len(years), 1)
        facts["fleet"] = f
        frac["fleet"] = band_fleet(n) if n <= PLATFORM_FLEET else 0.0
        frac["fleet_jt"] = band_fleet(jt) if jt <= PLATFORM_JETS else 0.0
        src["fleet"].add("faa_registry")
    # trucks and drivers (carriers; brokers' census figures only when no carrier record). The facts are the published
    # totals over every linked carrier record; points count only for-hire fleets (records marked PRIVATE PROPERTY, a
    # shipper's own fleet, and records with no for-hire operation give no points). P3 size still uses the totals.
    carriers = recs(v, ("fmcsa_census", "carriers"))
    use = [(c["power_units"], c["drivers"], c["pu_plausible"], forhire_fleet(c)) for c in carriers] or \
          [(b["census_power_units"], b["census_drivers"], None, broker_census_forhire(b))
           for b in recs(v, ("fmcsa_census", "brokers"))]
    pus = [num(p) for p, _d, _x, _f in use if num(p) is not None]
    drs = [num(d) for _p, d, _x, _f in use if num(d) is not None]
    pus_fh = [num(p) for p, _d, _x, f in use if f and num(p) is not None]
    drs_fh = [num(d) for _p, d, _x, f in use if f and num(d) is not None]
    if pus and sum(pus) > 0:
        pu = int(sum(pus))
        facts["power_units"] = pu
        pu_fh = int(sum(pus_fh)) if pus_fh else 0
        implaus = any(x is not None and not x for _p, _d, x, f in use if f)
        frac["power_units"] = (band_trucks(pu_fh) if pu <= PLATFORM_TRUCKS else 0.0) * (0.5 if implaus else 1.0)
        src["power_units"].add("fmcsa_census")
    if drs and sum(drs) > 0:
        facts["drivers"] = int(sum(drs))
        frac["drivers"] = band_drivers(int(sum(drs_fh)) if drs_fh else 0)
        src["drivers"].add("fmcsa_census")
    # awards: one basis for usd, n and by_agency (linked awards first obligated in the window)
    win = [(x, num(x["obligated"])) for x in recs(v, ("usaspending_awards", "awards"))
           if num(x["obligated"]) is not None and (x["base_obligation_date"] or "")[:10] >= WINDOW_START]
    if win:
        usd = round(sum(o for _x, o in win))
        a = {"usd": usd, "n": len(win)}
        by_ag = collections.Counter()
        for x, o in win:
            by_ag[x["sub_agency"] or x["agency"] or "Agency not stated"] += o
        top = {k: round(val) for k, val in by_ag.most_common(5) if round(val) > 0}
        if top and sum(top.values()) <= usd:
            a["by_agency"] = top
        facts["awards"] = a
        frac["awards"] = band_awards(usd) if usd <= PLATFORM_AWARDS else 0.0
        src["awards"].add("usaspending_awards")
    # SBA
    bor = recs(v, ("sba_loans", "borrowers"))
    if bor:
        lasts = [b["last_approval"] for b in bor if b["last_approval"]]
        loans = [num(b["loans"]) for b in bor if num(b["loans"]) is not None]
        usds = [num(b["gross_approval_sum"]) for b in bor if num(b["gross_approval_sum"]) is not None]
        cos = [num(b["chargeoffs"]) for b in bor if num(b["chargeoffs"]) is not None]
        s = {"n": int(sum(loans)) if loans else None, "usd": round(sum(usds)) if usds else None,
             "last": max(lasts) if lasts else None}
        if cos and sum(cos) > 0:
            s["chargeoffs"] = int(sum(cos))
        s = {k: x for k, x in s.items() if x is not None}
        if s:
            facts["sba"] = s
            frac["sba"] = band_sba(s.get("last"), s.get("chargeoffs"), today)
            src["sba"].add("sba_loans")
    # entity age and status: a legal formation date first (state registry, then GLEIF), SAM's self-reported start last
    regs = recs(v, ("state_registries", "entities"))
    dom = sorted([r for r in regs if reg_domestic(r) and iso(r["formed"])], key=lambda r: iso(r["formed"]))
    gls = recs(v, ("gleif_lei", "entities"))
    glc = sorted([g for g in gls if iso(g["entity_creation_date"])], key=lambda g: iso(g["entity_creation_date"]))
    sams = sorted([s for s in recs(v, ("sam_fpds_entities", "entities")) if iso(s["entity_start_date"])],
                  key=lambda s: iso(s["entity_start_date"]))
    age = None
    if dom:
        r = dom[0]
        age = {"formed": iso(r["formed"]), "state": r["registry_state"], "basis": "state_registries"}
    elif glc:
        age = {"formed": iso(glc[0]["entity_creation_date"]), "basis": "gleif_lei"}
    elif sams:
        age = {"formed": iso(sams[0]["entity_start_date"]), "basis": "sam_fpds_entities"}
    if age:
        status, active, sbasis = None, None, None
        doms = [r for r in regs if reg_domestic(r)]
        for r in doms:
            s, a = reg_status(r)
            if s:
                status, active, sbasis = s, a, "state_registries"
                if a is not None:
                    break
        if status is None:
            g = next((g for g in gls if g["entity_status"] in ("ACTIVE", "INACTIVE")), None)
            if g:
                status, active, sbasis = g["entity_status"].title() + " (GLEIF entity status)", \
                    g["entity_status"] == "ACTIVE", "gleif_lei"
        if status is None:
            s = next((s for s in recs(v, ("sam_fpds_entities", "entities")) if s["sam_status"] in ("A", "E")), None)
            if s:
                status, active, sbasis = ("Active SAM registration", True, "sam_fpds_entities") if s["sam_status"] == "A" \
                    else ("Expired SAM registration", None, "sam_fpds_entities")
        if status:
            age["status"] = status
            age["status_basis"] = sbasis
            src["entity_age"].add(sbasis)
        facts["entity_age"] = age
        frac["entity_age"] = band_age(age["formed"], active, today)
        src["entity_age"].add(age["basis"])
    # LEI
    if gls:
        g = sorted(gls, key=lambda g: (g["registration_status"] != "ISSUED", g["entity_status"] != "ACTIVE"))[0]
        lf = {k: x for k, x in (("registration", g["registration_status"]), ("status", g["entity_status"])) if x}
        if lf:
            facts["lei"] = lf
            frac["lei"] = band_lei(g["registration_status"], g["entity_status"])
            src["lei"].add("gleif_lei")
    # airport
    if airport:
        a, miles = airport
        m = round(miles, 1)
        fa = {"code": a["code"], "name": a["name"], "miles": m, "ops": a["ops"],
              "ops_est": True if a["ops_est"] else None, "enplanements": a["enpl"], "departures_12m": a["deps"]}
        facts["airport"] = {k: x for k, x in fa.items() if x is not None}
        frac["airport"] = band_airport(m, a["ops"])
        src["airport"].add("faa_airports_fuel")
        if a["deps"] is not None:
            src["airport"].add("bts_t100")
    nds = len(v["datasets"])
    facts["corroboration"] = {"datasets": nds}
    frac["corroboration"] = band_corr(nds)
    src["corroboration"].update(v["datasets"])
    return facts, frac, src


def forhire_freight(c):
    """An FMCSA carrier whose primary activity is for-hire freight (not a shipper's own fleet, not passengers)."""
    return (truthy(c["for_hire"]) or truthy(c["exempt_for_hire"])) and not truthy(c["private_property"]) \
        and not truthy(c["passenger_operator"]) and (num(c["power_units"]) or 0) > 0


def forhire_fleet(c):
    """A carrier record whose trucks and drivers earn points: for-hire (authorised or exempt), not PRIVATE PROPERTY."""
    return (truthy(c["for_hire"]) or truthy(c["exempt_for_hire"])) and not truthy(c["private_property"])


def broker_census_forhire(b):
    """Census trucks on a broker's USDOT record earn points only when that census record is active (status A) and is a
    carrier record (code C) that does not also mark the entity as a shipper (code S: goods of its own)."""
    cs = set((b["census_carship"] or "").upper().split(";"))
    return (b["census_status"] or "").strip().upper() == "A" and "C" in cs and "S" not in cs


def is_shipper(v):
    """FMCSA carrier records, none of them for-hire freight, at least one marked PRIVATE PROPERTY (own-goods fleet)."""
    cs = recs(v, ("fmcsa_census", "carriers"))
    return bool(cs) and not any(forhire_freight(c) for c in cs) and any(truthy(c["private_property"]) for c in cs)


def segments_for(v, name_u):
    pn = primary_naics(v)

    def hits(pred):
        return sorted({"primary NAICS %s (%s)" % (c, w) for c, w in pn if pred(c)})[:3]

    aviation = bool(AVIATION_WORD.search(name_u))
    segs = {}
    b = (["FAA Part 145 repair station certificate"] if v[("faa_repair_stations", "stations")] else []) + hits(
        lambda c: c in MRO_PRIMARY or (c == "811310" and aviation))
    if b:
        segs["mro"] = b
    carriers = [c for c in recs(v, ("fmcsa_census", "carriers")) if forhire_freight(c)]
    brokers = [b_ for b_ in recs(v, ("fmcsa_census", "brokers")) if (b_["authority_status"] or "").upper() == "ACTIVE"]
    if brokers and is_shipper(v):
        brokers = []            # a shipper's own fleet with broker authority on the side is not a freight business
    b = (["FMCSA for-hire freight carrier with power units (not a private fleet)"] if carriers else []) + (
        ["active FMCSA broker authority"] if brokers else []) + hits(
        lambda c: c.startswith("484") or c == "488510" or c.startswith("493"))
    if b and not passenger_carrier(v, name_u, pn):
        segs["logistics"] = b
    aw = recs(v, ("usaspending_awards", "awards"))
    tot = sum(num(x["obligated"]) for x in aw if (num(x["obligated"]) or 0) > 0)
    dod = sum(num(x["obligated"]) for x in aw if (num(x["obligated"]) or 0) > 0 and
              x["agency"] == "Department of Defense")
    b = (["Department of Defense is %d%% of linked award obligations" % round(100 * dod / tot)]
         if tot > 0 and dod / tot >= 0.5 else []) + hits(lambda c: c in DEFENSE_PRIMARY)
    if b:
        segs["defense"] = b
    # primary activity for the shipper and maker tests: the SAM registration's primary NAICS when there is one, else
    # the USAspending top NAICS and the SBA loan NAICS (the Connecticut registry code is self-reported and not used)
    act_fed = [c for c, w in pn if w == FED_PRIMARY[0]] or [c for c, w in pn if w != "Connecticut registry NAICS"]
    if "logistics" in segs and any(NOT_LOGISTICS_NAICS.match(c) for c in act_fed) and not any(
            LOGISTICS_NAICS.match(c) for c in act_fed):
        del segs["logistics"]   # a retailer's, wholesaler's, maker's or oil company's own fleet is not a freight firm
    fuel_naics = hits(lambda c: c in FUEL_NAICS)
    air_naics = hits(lambda c: c.startswith(AIR_NAICS_PREFIX))
    fuel_name = bool(FUEL_WORD.search(name_u))
    b = []
    if FBO_NAME.search(name_u):
        b.append("FBO or into-plane operator by name")
    if fuel_name or fuel_naics:
        if aviation or air_naics:
            b += (["fuel word in the name"] if fuel_name else []) + fuel_naics + (
                ["aviation word in the name"] if aviation else []) + air_naics
    b += hits(lambda c: c in GSE_PRIMARY and bool(GSE_WORD.search(name_u)))
    if b and not NOT_FUELING.search(name_u):
        segs["fueling"] = sorted(set(b))[:4]
    owners = recs(v, ("faa_registry", "owners"))
    ac = [a for a in recs(v, ("faa_registry", "aircraft")) if a["status_code"] == "V"]
    jt = sum(1 for a in ac if str(a["type_engine"] or "") in ("2", "4", "5"))
    trustee = any(TRUST_OWNER.search(up(o["name"])) for o in owners)
    fed = [(c, w) for c, w in pn if w in FED_PRIMARY]
    naics_sig = sorted({"primary NAICS %s (%s)" % (c, w) for c, w in fed if c in LEASE_NAICS or (
        c in LEASE_NAICS_AV and aviation)})[:3]
    fleet_sig = ["%d valid registered aircraft" % len(ac)] if len(ac) >= LEASE_FLEET_MIN else []
    # with the fleet signal only: an operator or lessor by NAICS, or an aviation/leasing-named owner of 2+ jets or
    # turboprops; never a maker's or fuel distributor's fleet, never a tail-number or model holding company
    b = hits(lambda c: c == "532411" or c.startswith("481")) + (
        ["registry owner of %d jets or turboprops with an aviation or leasing name" % jt]
        if owners and jt >= 2 and not trustee and LEASE_WORD.search(name_u) else [])
    # primary activity: the SAM registration's primary NAICS when there is one (a USAspending top NAICS follows the
    # largest contract's product code, so an operator flying for the Forest Service can show 336413), else the others
    act = [c for c, w in pn if w == FED_PRIMARY[0]] or [c for c, _w in pn]
    not_lessor = any(NOT_LEASING_NAICS.match(c) or c in FUEL_NAICS for c in act) and not any(
        c.startswith("481") or c in LEASE_NAICS for c in act)
    holder = bool(TAIL_HOLDER.search(name_u) or MODEL_HOLDER.match(up(v["ent"]["name"])))
    # an aircraft maker (by name, or a SAM primary NAICS 3364xx) is never a lessor unless it reports 532411; an MRO
    # firm's own fleet (it holds an FAA repair station certificate) qualifies only through a leasing NAICS
    nm_u = up(v["ent"]["name"])
    maker = (bool(AIRCRAFT_MAKER.search(nm_u)) or ("AIRCRAFT" in nm_u and core_key(nm_u) in FAA_MAKERS) or any(
        str(s["primary_naics"] or "").startswith("3364") for s in recs(v, ("sam_fpds_entities", "entities")))) and \
        not any(c in LEASE_NAICS for c, _w in pn)
    mro_fleet = bool(v[("faa_repair_stations", "stations")])
    if maker:
        pass
    elif naics_sig and (fleet_sig or not holder):
        segs["leasing"] = sorted(set(naics_sig + fleet_sig + b))[:4]
    elif fleet_sig and b and not trustee and not not_lessor and not mro_fleet:
        segs["leasing"] = sorted(set(fleet_sig + b))[:4]
    return segs


def passenger_carrier(v, name_u, pn):
    """A passenger carrier (bus, coach, limousine, shuttle) with no for-hire freight carrier record: by name (unless the
    name also says freight, as COACH FREIGHT does), by a SAM, USAspending or SBA passenger-transport primary NAICS, or
    by FMCSA passenger-operator carrier records. A for-hire freight carrier record (not a passenger operator) keeps
    the entity in logistics."""
    cs = recs(v, ("fmcsa_census", "carriers"))
    if any(forhire_freight(c) for c in cs):
        return False
    if PASSENGER_NAME.search(name_u) and not FREIGHT_NAME.search(name_u):
        return True
    if any(PASSENGER_NAICS.match(c) for c, w in pn if w != "Connecticut registry NAICS"):
        return True
    return any(truthy(c["passenger_operator"]) for c in cs)


# ---------------------------------------------------------------------------------------------- size
STEM_SKIP = {"THE", "A", "AN"}


def load_words():
    """Lower-case English words (the system word list, if present): common words are not distinctive name stems."""
    try:
        with open("/usr/share/dict/words", encoding="utf-8", errors="replace") as f:
            return frozenset(w.strip().lower() for w in f if w.strip())
    except OSError:
        return None


def is_word(t, words):
    t = t.lower()
    return words is None or t in words or (t.endswith("s") and t[:-1] in words) or (t.endswith("es") and t[:-2] in words)


MERGED_FORMS = {"LLC", "LLP", "LLLP", "PLLC"}


def merge_letters(toks, full=False):
    """Runs of single characters joined into one token: always when the run holds a digit (L-3 -> L3) or spells a
    legal form (L.L.C. -> LLC); every run when full (J.B. HUNT -> JB HUNT, used for the hand list only, because D&G
    and DG are not the same name)."""
    out, run = [], []

    def flush():
        j = "".join(run)
        if full or re.search(r"\d", j) or j in MERGED_FORMS:
            out.append(j)
        else:
            out.extend(run)

    for t in toks:
        if len(t) == 1:
            run.append(t)
            continue
        if run:
            flush()
            run = []
        out.append(t)
    if run:
        flush()
    return out


def strip_dba(toks):
    """Drop a DBA token (DBA, (DBA), D/B/A, D B A, ', DBA') and any trade name after it: a registration filed as 'X INC
    DBA' or 'X INC (DBA) Y' is the same company as 'X INC'."""
    for i in range(1, len(toks)):
        if toks[i] == "DBA" or toks[i:i + 3] == ["D", "B", "A"]:
            return toks[:i]
    while True:
        if toks and toks[-1] == "DBA":
            toks = toks[:-1]
        elif len(toks) >= 3 and toks[-3:] == ["D", "B", "A"]:
            toks = toks[:-3]
        else:
            return toks


def name_tokens(name):
    return strip_dba([t for t in up(name).replace(" AND ", " ").split() if t])


def name_core(name, full=False):
    toks = merge_letters(name_tokens(name), full)
    while toks and toks[0] in STEM_SKIP:
        toks = toks[1:]
    return [t for t in toks if t not in resolve.LEGAL]


def core_key(name):
    return " ".join(name_core(name))


def stems(name, people=frozenset(), words=None):
    toks = name_core(name)
    out = []
    if toks and len(toks[0]) >= 4 and toks[0].isalpha() and toks[0] not in people and not is_word(toks[0], words) \
            and toks[0] not in resolve.BUSINESS_WORDS:
        out.append((1, toks[0]))
    if len(toks) >= 2 and min(len(toks[0]), len(toks[1])) >= 2 and max(len(toks[0]), len(toks[1])) >= 4 and not (
            is_word(toks[0], words) and is_word(toks[1], words)) and not (
            toks[0] in resolve.BUSINESS_WORDS and toks[1] in resolve.BUSINESS_WORDS):
        out.append((2, toks[0] + " " + toks[1]))
    return out


def platform_measures(aw, fl, pu, jt=None):
    why = []
    if aw is not None and aw > PLATFORM_AWARDS:
        why.append("P1 federal obligations %s over $500M" % WINDOW_LABEL)
    if fl is not None and fl > PLATFORM_FLEET:
        why.append("P2 more than %d aircraft" % PLATFORM_FLEET)
    elif jt is not None and jt > PLATFORM_JETS:
        why.append("P2 more than %d jets and turboprops" % PLATFORM_JETS)
    if pu is not None and pu > PLATFORM_TRUCKS:
        why.append("P3 more than 1,500 power units")
    return why


def load_faa_makers(conn):
    """Core names of FAA registry manufacturers (the registry's mfr field) with FAA_MAKER_MIN or more aircraft."""
    FAA_MAKERS.clear()
    if has_table(conn, "faa_registry__models"):
        for mfr, n in conn.execute("SELECT mfr, SUM(aircraft_all) FROM faa_registry__models GROUP BY mfr"):
            if mfr and (n or 0) >= FAA_MAKER_MIN:
                FAA_MAKERS.add(core_key(mfr))
    FAA_MAKERS.discard("")
    log("FAA registry manufacturers with %d+ aircraft: %d" % (FAA_MAKER_MIN, len(FAA_MAKERS)))


def bts_keys(name):
    """Exact-match keys of a carrier or entity name: (full key, key without the trailing legal form). Upper case,
    punctuation dropped, single letters joined (L.L.C. = LLC), legal forms normalised (CORPORATION = CORP), then the
    spaces removed (SKY WEST = SKYWEST, AIR LINES = AIRLINES). A name of fewer than two words without its legal form
    gives no key (a one-word name such as BREEZE is too short to match on)."""
    toks = [LEGAL_NORM.get(t, t) for t in merge_letters(up(name).split())]
    core = list(toks)
    while len(core) > 2 and core[-1] in resolve.LEGAL and (core[-1] not in BTS_FORM_LAST or len(core) == len(toks)):
        core = core[:-1]
    if len(core) == 2 and core[-1] in resolve.LEGAL and core[-1] not in BTS_FORM_LAST:
        core = core[:-1]
    if len(core) < 2:
        return None, None
    return "".join(toks), "".join(core)


def load_bts(conn):
    """{key: (departures, passengers, freight lb, window)} per BTS T-100 carrier name (and the name after a d/b/a), the
    largest 12-month figures on file for that carrier, for carriers at or over a P8 threshold."""
    out = {}
    if not has_table(conn, "bts_t100__carrier_year"):
        return out
    for nm_, cn, win, dep, pax, fr in conn.execute(
            "SELECT name, carrier_name, window, departures_performed, passengers, freight_lbs "
            "FROM bts_t100__carrier_year"):
        dep, pax, fr = num(dep) or 0, num(pax) or 0, num(fr) or 0
        if pax < BTS_PAX_MIN and dep < BTS_DEP_MIN and fr < BTS_FREIGHT_MIN:
            continue
        for n_ in {nm_, cn} - {None}:
            for part in BTS_DBA.split(n_):
                for k in bts_keys(part):
                    if k:
                        o = out.get(k, (0, 0, 0, win))
                        out[k] = (max(o[0], dep), max(o[1], pax), max(o[2], fr), max(o[3], win or ""))
    return out


def bts_reason(v, bts):
    """P8: the entity's name matches a large BTS T-100 carrier exactly (full name, or name without the legal form) and
    the entity is a carrier itself (registered aircraft or a primary NAICS 481xxx)."""
    if not bts:
        return None
    full, core = bts_keys(v["ent"]["name"])
    hit = (full and bts.get(full)) or (core and bts.get(core))
    if not hit:
        return None
    ac = (v["_facts"].get("fleet") or {}).get("n") or 0
    if not ac and not any(c.startswith("481") for c, _w in primary_naics(v)):
        return None
    dep, pax, fr, win = hit
    parts = []
    if pax >= BTS_PAX_MIN:
        parts.append("%s passengers" % format(int(pax), ","))
    if dep >= BTS_DEP_MIN:
        parts.append("%s departures" % format(int(dep), ","))
    if fr >= BTS_FREIGHT_MIN:
        parts.append("%s lb of freight" % format(int(fr), ","))
    return "P8 BTS T-100 traffic: the carrier with this exact name reports %s in a 12-month window (largest of the " \
           "windows on file, latest %s)" % (" and ".join(parts), win)


def manufacturing_naics(v):
    """The first SAM primary or USAspending top NAICS in manufacturing (31-33), else None."""
    codes = [str(s["primary_naics"]) for s in recs(v, ("sam_fpds_entities", "entities")) if s["primary_naics"]] + \
            [str(r["top_naics"]) for r in recs(v, ("usaspending_awards", "recipients")) if r["top_naics"]]
    return next((c for c in codes if c[:2] in ("31", "32", "33")), None)


def otsb(v):
    """Why a linked record says the entity is other than small (any segment), else None: USAspending business types
    (recipient record, or the USAspending types on the SAM record) or SAM's own not-small flag for the primary NAICS."""
    for r in recs(v, ("usaspending_awards", "recipients")):
        if "other_than_small_business" in (jl(r["business_types"]) or []):
            return "USAspending recipient business type other_than_small_business"
    for s in recs(v, ("sam_fpds_entities", "entities")):
        if "other_than_small_business" in (jl(s["business_types_usaspending"]) or []):
            return "USAspending business type other_than_small_business on the SAM registration"
    for s in recs(v, ("sam_fpds_entities", "entities")):
        if (s["primary_naics_small"] or "").strip().upper() == "N":
            return "SAM registration marks its primary NAICS %s as not small (primary_naics_small = N)" % (
                s["primary_naics"] or "(not stated)")
    return None


def acronym_token(t, people, words):
    """A short or letter-and-digit brand token (AAR, XPO, L3, L3HARRIS): distinctive though under 4 letters."""
    if not t or t.isdigit() or not re.search(r"[A-Z]", t) or t in people or t in US_STATES or \
            t in resolve.BUSINESS_WORDS or t in resolve.LEGAL or re.match(r"^\d+(ST|ND|RD|TH)$", t):
        return False
    if t.isalpha():
        return 2 <= len(t) <= 3 and not is_word(t, words)
    return 2 <= len(t) <= 10


def hand_match(names, segs):
    """P7h: the first hand-list stem that a name (or trade name) starts with, in a segment where it applies."""
    for nm_ in names:
        core = name_core(nm_ or "", full=True)
        if not core:
            continue
        for stem, parent, scope, exact in BRAND_HAND:
            st = stem.split()
            if (core == st if exact else core[:len(st)] == st) and (scope is None or segs is None or
                                                                     set(segs) & set(scope)):
                return "P7h hand list: the name %s '%s' (%s, a well-known large or listed parent on the hand list; " \
                       "name match, not a confirmed ownership link)" % ("is" if exact else "starts with", stem, parent)
    return None


class Family:
    """Name families of platform-size seeds (P5, and P7a/P7j; modelled name matches, not ownership links). Seeds are
    entity ids and, optionally, large parent names that a source names ({name: segments of the entities naming it})."""

    def __init__(self, ents, seeds, people, words, stem_n, extra=None, segs=None, first_n=None, given=frozenset(),
                 group_seeds=frozenset(), surnames=frozenset(), name_only=frozenset()):
        self.people, self.words = people, words
        self.names, self.stems, self.exact2 = {}, {}, {}
        self.short, self.jv1, self.jv2 = {}, {}, {}
        first_n = first_n or collections.Counter()
        # (name, segments, group parent): brand tokens come only from group parents (other registrations name them
        # as parent, or a source names them as a large parent), since a short token alone is rarely distinctive
        seed_names = [(ents[eid]["name"], set((segs or {}).get(eid) or ()), eid in group_seeds, eid in name_only)
                      for eid in seeds]
        seed_names += [(nm_, set(sg), True, False) for nm_, sg in (extra or {}).items()]

        def put(d, k, nm2):         # a JV seed only labels a key no other seed gives
            if k not in d or (JV_NAME.search(up(d[k])) and not JV_NAME.search(up(nm2))):
                d[k] = nm2

        for nm2, sg, grp, only_name in seed_names:
            if not nm2 or TRUST_OWNER.search(up(nm2)):
                continue
            core = name_core(nm2)
            if not core:
                continue
            self.names.setdefault(" ".join(core), nm2)
            if only_name:           # P6 (self-reported size flag): other registrations of the same name only
                continue
            for st in stems(nm2, people, words):
                if stem_n[st] <= (STEM1_MAX if st[0] == 1 else STEM2_MAX):
                    self.stems.setdefault(st, nm2)
            if len(core) == 2 and min(len(core[0]), len(core[1])) >= 3 and stem_n[(2, " ".join(core))] <= STEM2_MAX:
                self.exact2.setdefault(" ".join(core), nm2)
            t = core[0]
            if grp and len(t) >= 3 and acronym_token(t, people, words) and first_n[t] <= ACRONYM_MAX:
                ent = self.short.setdefault(t, [nm2, set()])
                ent[1] |= sg
            # joint-venture partner keys: the leading word when it is a brand token or 4+ letters that are not an
            # English word, business word or given name (a surname counts unless it is itself a dictionary word, like a
            # trade: JACOBS yes, BAKER no; those are left to the two-word key), and the leading two words
            if t not in resolve.BUSINESS_WORDS and t not in given and first_n[t] <= JV_KEY_MAX and (
                    (grp and len(t) >= 3 and acronym_token(t, people, words)) or (
                        len(t) >= 4 and t.isalpha() and (not is_word(t, words) or (
                            t in surnames and (words is None or t.lower() not in words))))):
                put(self.jv1, t, nm2)
            if len(core) >= 2 and min(len(core[0]), len(core[1])) >= 2 and not (
                    core[0] in resolve.BUSINESS_WORDS and core[1] in resolve.BUSINESS_WORDS) and not (
                    core[0] in US_STATES or core[1] in ("JV", "JOINT")):
                put(self.jv2, " ".join(core[:2]), nm2)

    def match(self, name, sums=None, segs=None):
        core = name_core(name)
        k = " ".join(core)
        if not k:
            return None
        same = self.names.get(k)
        if same:
            return "P5 same name as platform-size %s (another registration of the same company)" % same
        if sums and sums.get(k):
            return "P5 registrations named %s together pass a size threshold (%s)" % (k, sums[k][0])
        fam = next((st for st in stems(name, self.people, self.words) if st in self.stems), None)
        if fam:
            return "P5 name family '%s' (shared with platform-size %s; name match, not a confirmed ownership link)" % (
                fam[1], self.stems[fam])
        if len(core) >= 3 and " ".join(core[:2]) in self.exact2:
            return "P5 name family '%s' (the full name of platform-size %s; name match, not a confirmed ownership " \
                   "link)" % (" ".join(core[:2]), self.exact2[" ".join(core[:2])])
        sh = self.short.get(core[0])
        if sh and (segs is None or set(segs) & sh[1]):
            return "P7a brand family '%s' (shared with platform parent %s in this segment; name match, not a " \
                   "confirmed ownership link)" % (core[0], sh[0])
        if JV_NAME.search(k):
            skip = ("JV", "JOINT", "VENTURE", "VENTURES")
            parts = [(i, t) for i, t in enumerate(core) if t not in skip and not JV_NAME.match(t)]
            hits = [(" ".join(core[i:i + 2]), self.jv2.get(" ".join(core[i:i + 2]))) for i, _t in parts
                    if len(core) > i + 1 and core[i + 1] not in skip] + [(t, self.jv1.get(t)) for _i, t in parts]
            key, hit = next(((k2, h) for k2, h in hits if h), (None, None))
            if hit:
                return "P7j joint venture with platform parent %s (partner name '%s'; name match, not a confirmed " \
                       "ownership link)" % (hit, key)
        return None


# ------------------------------------------------------------------------------------------ employee estimate (P10)
# Sources ranked best first. When they disagree the shown figure is the highest-ranked source on file for the
# company, not the largest or the latest; the others are listed beside it. Every figure is an estimate (est.).
EMP_SOURCES = [
    ("bts_carrier_stats", "BTS Form 41 P-1(a) employees (full- and part-time) reported by the carrier"),
    ("dol_form_5500", "active participants in the company's single-employer benefit plans (Form 5500 / 5500-SF), "
                      "a close proxy for employees"),
    ("sbir_awards", "employees the firm stated on its latest SBIR/STTR award"),
    ("sba_ppp", "jobs reported on the company's PPP loan application (2020-21)"),
]
EMP_PLATFORM_MIN = 1000
EMP_RULE = (
    " P10 employee estimate: one employees_est per company (table size_estimates, marked est.), taken from the "
    "highest-ranked source on file for it, ranked best first: (1) BTS Form 41 P-1(a) carrier employees (exact carrier "
    "name, carriers only), (2) Form 5500 / 5500-SF active participants of the company's single-employer plans (a proxy "
    "for employees; multiemployer and multiple-employer plans are left out), (3) employees stated on the latest "
    "SBIR/STTR award, (4) jobs reported on a PPP loan (2020-21). When sources disagree the higher-ranked one is shown "
    "and the others are listed beside it; a lower-ranked figure never overrides a higher-ranked one. Matching: UEI or "
    "DOT number, else the normalised name with ZIP5, else the normalised name with state, used only when it points to "
    "a single company. A company is platform-size by P10 when its shown estimate is %s or more; P10 alone seeds no "
    "name family (P5/P7). Treasury Payroll Support Program awards carry no headcount and "
    "are not used for size." % format(EMP_PLATFORM_MIN, ","))
SIZE_RULE = SIZE_RULE + EMP_RULE


def employee_estimates(conn, ents, views_all):
    """{entity_id: {"n", "source", "year", "label", "others": [...]}} from the ranked EMP_SOURCES."""
    uniq = collections.defaultdict(set)
    for eid, e in ents.items():
        if e["uei"]:
            uniq["uei:" + e["uei"]].add(eid)
        if e["dot_number"]:
            uniq["dot:" + str(e["dot_number"])].add(eid)
        for n_ in {e["name"], e["dba"]} - {None, ""}:
            k = resolve.nm(n_)
            if not k:
                continue
            if e["zip5"]:
                uniq["nz:%s|%s" % (k, e["zip5"])].add(eid)
            if e["state"]:
                uniq["ns:%s|%s" % (k, e["state"])].add(eid)
    key2e = {k: next(iter(s)) for k, s in uniq.items() if len(s) == 1}

    def find(r, uei=None, dot=None):
        for k in (uei and "uei:" + uei, dot and "dot:" + str(dot)):
            if k and k in key2e:
                return key2e[k]
        nk = r.get("name_key") or resolve.nm(r.get("name"))
        if not nk:
            return None
        for k in ("nz:%s|%s" % (nk, r.get("zip5")) if r.get("zip5") else None,
                  "ns:%s|%s" % (nk, r.get("state")) if r.get("state") else None):
            if k and k in key2e:
                return key2e[k]
        return None

    found = collections.defaultdict(dict)       # eid -> source -> (n, year)

    def put(eid, src, n, year):
        n = num(n)
        if eid is None or not n or n <= 0:
            return
        old = found[eid].get(src)
        if not old or (year or 0, n) > (old[1] or 0, old[0]):
            found[eid][src] = (int(round(n)), year)

    def rows(t, cols):
        if not has_table(conn, t):
            log("size estimate: %s not loaded" % t)
            return []
        have = table_cols(conn, t)
        sel = ", ".join('"%s"' % c if c in have else "NULL" for c in cols)
        return [dict(zip(cols, r)) for r in conn.execute('SELECT %s FROM "%s"' % (sel, t))]

    # (1) BTS P-1(a): exact carrier-name keys, the latest full year; the entity must be a carrier itself
    bts = {}
    for r in rows("bts_carrier_stats__employees", ["name", "t100_name", "year", "partial_year", "total_employees"]):
        if truthy(r["partial_year"]) or not num(r["total_employees"]):
            continue
        for n_ in {r["name"], r["t100_name"]} - {None}:
            for k in bts_keys(n_):
                if k and (k not in bts or (r["year"] or 0) > (bts[k][1] or 0)):
                    bts[k] = (num(r["total_employees"]), r["year"])
    for eid, v in views_all.items():
        full, core = bts_keys(ents[eid]["name"] or "")
        hit = (full and bts.get(full)) or (core and bts.get(core))
        if hit and ((v["_facts"].get("fleet") or {}).get("n") or any(c.startswith("481") for c, _w in primary_naics(v))):
            put(eid, "bts_carrier_stats", hit[0], hit[1])
    # (2) Form 5500 sponsors (single-employer plans only, per fetch/dol_form_5500.py)
    for r in rows("dol_form_5500__sponsors", ["name", "name_key", "zip5", "state", "plan_year",
                                              "active_participants_eoy", "active_participants_boy"]):
        put(find(r), "dol_form_5500", r["active_participants_eoy"] or r["active_participants_boy"], r["plan_year"])
    # (3) SBIR firms
    for r in rows("sbir_awards__firms", ["name", "name_key", "zip5", "state", "uei", "number_employees",
                                         "number_employees_year"]):
        put(find(r, uei=r["uei"]), "sbir_awards", r["number_employees"], r["number_employees_year"])
    # (4) PPP borrowers
    for r in rows("sba_ppp__borrowers", ["name", "name_key", "zip5", "state", "jobs_reported_max", "year"]):
        put(find(r), "sba_ppp", r["jobs_reported_max"], r["year"])
    labels = dict(EMP_SOURCES)
    out = {}
    for eid, d in found.items():
        order = [s for s, _l in EMP_SOURCES if s in d]
        best = order[0]
        out[eid] = {"n": d[best][0], "year": d[best][1], "source": best, "label": labels[best],
                    "others": [{"source": s, "n": d[s][0], "year": d[s][1]} for s in order[1:]]}
    log("employee estimates: %d companies (%s)" % (len(out), dict(collections.Counter(x["source"] for x in out.values()))))
    return out


def screening_keys(conn):
    """Name+state and name+ZIP5 keys of organisations on the Consolidated Screening List (US addresses only). Used only
    to leave a company unscored; the list is never published."""
    keys = set()
    if not has_table(conn, "screening_list__entities"):
        log("screening flag: screening_list__entities not loaded")
        return keys
    for name, alts, state, zip5, country in conn.execute(
            "SELECT name, alt_names, state, zip5, country FROM screening_list__entities"):
        if country and str(country).upper() not in ("US", "USA", "UNITED STATES"):
            continue
        for n_ in [name] + [a for a in (jl(alts) or []) if isinstance(a, str)]:
            k = resolve.nm(n_)
            if k and len(k) >= 4:
                if zip5:
                    keys.add("%s|%s" % (k, zip5))
                if state:
                    keys.add("%s|%s" % (k, state))
    log("screening flag keys:", len(keys))
    return keys


def screening_hit(ent, keys):
    if not keys:
        return False
    for n_ in (ent["name"], ent["dba"]):
        k = resolve.nm(n_)
        if k and (("%s|%s" % (k, ent["zip5"]) in keys) or ("%s|%s" % (k, ent["state"]) in keys)):
            return True
    return False


def fmcsa_signals(conn, ents):
    """{entity_id: {...}} company-level FMCSA facts by USDOT number: recent vehicle miles, the largest liability cover
    on file, an active broker bond, and the first operating-authority grant date. Shown, not scored."""
    dot2e = collections.defaultdict(set)
    for eid, e in ents.items():
        if e["dot_number"]:
            dot2e[str(e["dot_number"])].add(eid)
    dot2e = {d: next(iter(s)) for d, s in dot2e.items() if len(s) == 1}
    out = collections.defaultdict(dict)
    if has_table(conn, "fmcsa_safety_activity__activity"):
        for dot, vmt, yr in conn.execute("SELECT dot_number, recent_vmt, recent_vmt_year FROM "
                                         "fmcsa_safety_activity__activity"):
            e = dot2e.get(str(dot))
            if e and num(vmt) and num(vmt) > 0:
                out[e]["recent_vmt"] = int(num(vmt))
                out[e]["recent_vmt_year"] = yr
    if has_table(conn, "fmcsa_safety_activity__insurance"):
        for dot, typ, cov, st in conn.execute("SELECT dot_number, type, coverage_usd, status FROM "
                                              "fmcsa_safety_activity__insurance"):
            e = dot2e.get(str(dot))
            if not e or st not in ("active", "pending", "active_or_pending_as_of_freeze"):
                continue
            if typ == "BIPD" and num(cov):
                out[e]["liability_cover_usd"] = max(out[e].get("liability_cover_usd", 0), int(num(cov)))
            elif typ in ("surety_bond", "trust_fund"):
                out[e]["broker_bond"] = True
    if has_table(conn, "fmcsa_all_carriers__carriers"):
        have = table_cols(conn, "fmcsa_all_carriers__carriers")
        cols = [c for c in ("first_authority_granted", "motus_active_authority", "auth_carrier_active") if c in have]
        if cols:
            for row in conn.execute("SELECT dot_number, %s FROM fmcsa_all_carriers__carriers" % ", ".join(cols)):
                e = dot2e.get(str(row[0]))
                if not e:
                    continue
                d = dict(zip(cols, row[1:]))
                if d.get("first_authority_granted"):
                    out[e]["authority_since"] = str(d["first_authority_granted"])[:10]
                act = jl(d.get("motus_active_authority")) or []
                if act or truthy(d.get("auth_carrier_active")):
                    out[e]["authority_active"] = True
    log("FMCSA company signals:", len(out))
    return {e: d for e, d in out.items() if d}


def buyside_facts(conn, ents, views_all, emp):
    """Facts for the diligence view, shown and never scored, never used for size bands:
      subcontracts     USAspending subawards the company received: paying primes, totals by year, top-prime share
      contract_ends    its federal prime contracts whose period of performance ends ahead: count, value, soonest date
      headcount_trend  Form 5500 active participants, first and last plan year on file, change %, ESOP flags
      revenue_est      a revenue range (est.) = employees_est x Census SUSB receipts per employee for its NAICS and size
    Company rows join by normalised name and state to a unique entity (UEI first where the row has one)."""
    ns, by_uei = collections.defaultdict(set), collections.defaultdict(set)
    for eid, e in ents.items():
        if e["uei"]:
            by_uei[e["uei"]].add(eid)
        for n_ in (e["name"], e["dba"]):
            k = resolve.nm(n_)
            if k and e["state"]:
                ns["%s|%s" % (k, e["state"])].add(eid)

    def one(name, state, uei=None):
        for s_ in (by_uei.get(uei) if uei else None, ns.get("%s|%s" % (resolve.nm(name), state)) if name and state else None):
            if s_ and len(s_) == 1:
                return next(iter(s_))
        return None
    counts = collections.Counter()

    def put(eid, key, val):
        if eid in views_all:
            views_all[eid]["_facts"][key] = val
            counts[key] += 1

    def rows(t, want):
        if not has_table(conn, t):
            return []
        have = set(table_cols(conn, t))
        cols = [c for c in want if c in have]
        return [dict(zip(cols, r)) for r in conn.execute('SELECT %s FROM "%s"' % (", ".join('"%s"' % c for c in cols), t))]

    # subcontracts received (the company is the subawardee)
    agg = collections.defaultdict(lambda: {"by_year": collections.Counter(), "primes": collections.Counter(), "n": 0})
    for r in rows("usaspending_subawards__subawards", ["name", "state", "uei", "sub_uei", "prime_name", "prime_parent_name",
                                                       "amount_usd", "action_date"]):
        e = one(r.get("name"), r.get("state"), r.get("uei") or r.get("sub_uei"))
        if not e:
            continue
        a = agg[e]
        usd = num(r.get("amount_usd")) or 0
        a["by_year"][str(r.get("action_date") or "")[:4]] += usd
        a["primes"][r.get("prime_parent_name") or r.get("prime_name") or "unknown"] += usd
        a["n"] += 1
    for e, a in agg.items():
        tot = sum(a["primes"].values())
        top = a["primes"].most_common(3)
        put(e, "subcontracts", {"n": a["n"], "total_usd": round(tot), "by_year": {y: round(v) for y, v in sorted(a["by_year"].items()) if y},
                                "top_primes": [{"name": p, "usd": round(v)} for p, v in top],
                                "top_prime_share_calc": round(top[0][1] / tot, 3) if tot > 0 and top else None})
    # prime contracts reaching their end date (revenue at risk)
    end = collections.defaultdict(lambda: {"n": 0, "usd": 0.0, "soonest": None})
    for r in rows("usaspending_contract_end_dates__contracts", ["name", "state", "uei", "recipient_uei", "amount_usd",
                                                                "pop_end_date"]):
        e = one(r.get("name"), r.get("state"), r.get("uei") or r.get("recipient_uei"))
        if not e:
            continue
        a = end[e]
        a["n"] += 1
        a["usd"] += num(r.get("amount_usd")) or 0
        d = str(r.get("pop_end_date") or "")[:10]
        if d and (not a["soonest"] or d < a["soonest"]):
            a["soonest"] = d
    for e, a in end.items():
        put(e, "contract_ends", {"n": a["n"], "obligated_usd": round(a["usd"]), "soonest": a["soonest"]})
    # Form 5500 headcount trend and ESOP
    for r in rows("dol_form5500_multiyear__trend", ["name", "state", "first_year", "last_year", "active_participants_first",
                                                    "active_participants_last", "change_pct_calc", "years_present",
                                                    "esop_any", "esop_last", "esop_standalone_any"]):
        e = one(r.get("name"), r.get("state"))
        if not e:
            continue
        put(e, "headcount_trend", {"first_year": r.get("first_year"), "last_year": r.get("last_year"),
                                   "first": r.get("active_participants_first"), "last": r.get("active_participants_last"),
                                   "change_pct_calc": r.get("change_pct_calc"), "years": r.get("years_present"),
                                   "esop": truthy(r.get("esop_any")), "esop_standalone": truthy(r.get("esop_standalone_any"))})
    # revenue range (est.) from Census SUSB receipts per employee, national, by NAICS (6 to 2 digits) and size class
    rpe = collections.defaultdict(dict)       # naics -> [(min_emp, max_emp, rpe)]
    for r in rows("census_susb_receipts__receipts", ["geo", "naics", "size_min_employees", "size_max_employees",
                                                      "size_cumulative", "receipts_per_employee_calc", "year"]):
        if r.get("geo") != "US" or not r.get("naics") or truthy(r.get("size_cumulative")) or not num(r.get("receipts_per_employee_calc")):
            continue
        lo, hi = r.get("size_min_employees"), r.get("size_max_employees")
        if lo is None:
            continue
        rpe[str(r["naics"])][(int(lo), int(hi) if hi is not None else 10 ** 9)] = (num(r["receipts_per_employee_calc"]), r.get("year"))
    for eid, em in emp.items():
        v = views_all.get(eid)
        if not v or not em.get("n"):
            continue
        n = em["n"]
        hit = None
        for code, _w in primary_naics(v):
            for k in (str(code)[:6], str(code)[:5], str(code)[:4], str(code)[:3]):
                cls = sorted(rpe.get(k, {}).items())
                i = next((j for j, ((lo, hi), _x) in enumerate(cls) if lo <= n <= hi), None)
                if i is not None:
                    hit = (k, cls, i)
                    break
            if hit:
                break
        if not hit:
            continue
        # the range is the receipts per employee of the company's size class and the classes either side of it
        k, cls, i = hit
        vals = [cls[j][1][0] for j in (i - 1, i, i + 1) if 0 <= j < len(cls)]
        put(eid, "revenue_est", {"low_usd": round(n * min(vals), -4), "high_usd": round(n * max(vals), -4), "est": True,
                                 "naics": k, "susb_year": cls[i][1][1]})
    return counts


def trade_facts(conn, ents):
    """{entity_id: {key: fact}} from the trade datasets whose rows name companies: EIA company-level imports
    (eia_imports: jet fuel and all-product barrels imported or received over the last 12 months) and EXIM-financed
    exports (exim: deals, approved USD, aircraft-related deals). Joined by the fetcher's match_key (normalised name
    and state) to a unique entity. Shown, not scored. Also returns match counts for the report."""
    ns = collections.defaultdict(set)
    for eid, e in ents.items():
        for n_ in (e["name"], e["dba"]):
            k = resolve.nm(n_)
            if k and e["state"]:
                ns["%s|%s" % (k, e["state"])].add(eid)

    def one(key):
        s_ = ns.get(key) if key else None
        return next(iter(s_)) if s_ and len(s_) == 1 else None
    out, counts = collections.defaultdict(dict), collections.Counter()
    if has_table(conn, "eia_company_level_imports__companies"):
        for r in conn.execute("SELECT match_key, role, jet_fuel_kbbl_12m, all_products_kbbl_12m, ports, last_period "
                              "FROM eia_company_level_imports__companies"):
            counts["eia_companies"] += 1
            if r[0]:
                counts["eia_key_matched"] += 1
            e = one(r[0])
            if not e:
                continue
            counts["eia_entity_matched"] += 1
            f = out[e].setdefault("eia_imports", {"jet_fuel_kbbl_12m": 0, "all_products_kbbl_12m": 0, "roles": [],
                                                  "ports": []})
            f["jet_fuel_kbbl_12m"] += int(num(r[2]) or 0)
            f["all_products_kbbl_12m"] += int(num(r[3]) or 0)
            if r[1] and r[1] not in f["roles"]:
                f["roles"].append(r[1])
            f["ports"] = sorted(set(f["ports"]) | set((jl(r[4]) or [])[:3]))[:5]
            f["latest"] = max(f.get("latest") or "", r[5] or "")
    if has_table(conn, "exim_authorizations__exporters"):
        have = set(table_cols(conn, "exim_authorizations__exporters"))
        want = [c for c in ("match_key", "deals", "approved_usd", "aircraft_deals", "aircraft_approved_usd",
                            "latest_decision") if c in have]
        for row in conn.execute("SELECT %s FROM exim_authorizations__exporters" % ", ".join(want)):
            d = dict(zip(want, row))
            counts["exim_exporters"] += 1
            if d.get("match_key"):
                counts["exim_key_matched"] += 1
            e = one(d.get("match_key"))
            if not e:
                continue
            counts["exim_entity_matched"] += 1
            f = out[e].setdefault("exim", {"deals": 0, "approved_usd": 0, "aircraft_deals": 0, "aircraft_approved_usd": 0})
            for k in ("deals", "approved_usd", "aircraft_deals", "aircraft_approved_usd"):
                f[k] += int(num(d.get(k)) or 0)
            f["latest"] = max(f.get("latest") or "", str(d.get("latest_decision") or ""))
    log("trade facts:", dict(counts))
    return dict(out), counts


class Sizer:
    """Size band per entity. Base: own size (P1-P3), group parent (P4g), other-than-small manufacturer (P6). Then
    large parents (P4). Then name families (P5) of every base or P4 platform entity."""

    def __init__(self, conn, ents, views_all, people, words, screen, segs_by=None, pub_ok=None, emp=None):
        self.ents, self.views, self.screen = ents, views_all, screen
        self.emp = emp or {}
        self.segs_by = segs_by or {}
        self.pub_ok = pub_ok or (lambda _n: True)
        given, surnames = frozenset(screen.rd.given), frozenset(screen.rd.surnames)
        self.groups, self.gl_rel, self.lei_name = gleif_parents(conn)
        self.uei_kids = parent_uei_counts(conn)
        self.uei2e, self.lei2e = {}, {}
        for eid, v in views_all.items():
            for r in recs(v, ("sam_fpds_entities", "entities")) + recs(v, ("usaspending_awards", "recipients")):
                if r["uei"]:
                    self.uei2e.setdefault(r["uei"], eid)
            for g in recs(v, ("gleif_lei", "entities")):
                if g["lei"]:
                    self.lei2e.setdefault(g["lei"], eid)
        for eid, e in ents.items():
            if e["uei"]:
                self.uei2e.setdefault(e["uei"], eid)
            if e["lei"]:
                self.lei2e.setdefault(e["lei"], eid)
        # base
        self.base, sums = {}, collections.defaultdict(lambda: [0, 0, 0, 0, 0])
        bts = self.bts = load_bts(conn)
        log("BTS T-100 carriers at a P8 threshold (name keys):", len(bts))
        for eid, v in views_all.items():
            f = v["_facts"]
            aw, fl = recipient_fy_total(v), (f.get("fleet") or {}).get("n")
            jt, pu = (f.get("fleet") or {}).get("jets_turboprops"), f.get("power_units")
            why = platform_measures(aw, fl, pu, jt)
            if set(self.segs_by.get(eid) or ()) & set(AV_SEGS):
                b8 = bts_reason(v, bts)
                if b8:
                    why.append(b8)
            for lei in {g["lei"] for g in recs(v, ("gleif_lei", "entities")) if g["lei"]}:
                if self.groups.get(lei, 0) >= PARENT_GROUP_MIN:
                    why.append("P4g consolidates %d LEI-registered US subsidiaries in GLEIF" % self.groups[lei])
            for u in {r["uei"] for r in recs(v, ("sam_fpds_entities", "entities")) + recs(
                    v, ("usaspending_awards", "recipients")) if r["uei"]}:
                if self.uei_kids.get(u, 0) >= PARENT_UEI_MIN:
                    why.append("P4g named as parent by %d SAM/USAspending registrations" % self.uei_kids[u])
            ob = otsb(v)
            if ob:
                why.append("P6 other than small business: %s" % ob)
            em = self.emp.get(eid)
            if em and em["n"] >= EMP_PLATFORM_MIN:
                why.append("P10 about %s employees (est.; %s, %s)" % (format(em["n"], ","), em["label"],
                                                                      em["year"] or "year not given"))
            self.base[eid] = sorted(set(why))
            k = core_key(ents[eid]["name"])
            if k and not TRUST_OWNER.search(up(ents[eid]["name"])):
                s = sums[k]
                s[0] += aw or 0
                s[1] += fl or 0
                s[2] += pu or 0
                s[3] += jt or 0
                s[4] += 1
        self.name_sum = {k: platform_measures(s[0], s[1], s[2], s[3]) for k, s in sums.items() if s[4] >= 2}
        self.name_sum = {k: x for k, x in self.name_sum.items() if x}
        cores = {core_key(e["name"]) for e in ents.values()} - {""}
        self.stem_n = collections.Counter(st for k in cores for st in set(stems(k, people, words)))
        self.first_n = collections.Counter(k.split()[0] for k in cores)
        # group parents: other SAM/USAspending registrations name the entity's UEI as their parent, or it consolidates
        # LEI-registered US subsidiaries in GLEIF (2 or more either way)
        self.group_eids = set()
        for eid, v in views_all.items():
            us = {r["uei"] for r in recs(v, ("sam_fpds_entities", "entities")) + recs(
                v, ("usaspending_awards", "recipients")) if r["uei"]} | ({ents[eid]["uei"]} - {None})
            ls = {g["lei"] for g in recs(v, ("gleif_lei", "entities")) if g["lei"]} | ({ents[eid]["lei"]} - {None})
            if any(self.uei_kids.get(u, 0) >= 2 for u in us) or any(self.groups.get(x, 0) >= 2 for x in ls):
                self.group_eids.add(eid)
        fam0 = Family(ents, [e for e, w in self.base.items() if w and not all(x.startswith(("P6", "P10")) for x in w)] or [],
                      people, words, self.stem_n, first_n=self.first_n, given=given, group_seeds=self.group_eids,
                      surnames=surnames)
        # large parents
        self.par, self.p4, self.p4_weak = {}, {}, set()
        for eid, v in views_all.items():
            refs = self.parents(eid)
            if not refs:
                continue
            own_otsb, out, why = otsb(v), [], []
            strong = False
            for p in refs:
                large = self.parent_large(eid, p, own_otsb, fam0)
                out.append((p, large))
                if large:
                    same = core_key(p[0] or "") == core_key(ents[eid]["name"])
                    pname = p[0] if p[0] and self.pub_ok(p[0]) else WEB_PARENT_NOT_NAMED
                    why.append("P4 %s %s (%s; parent named by %s)" % (
                        "part of the registrations under" if same else "subsidiary of", pname, large, p[1]))
                    strong = strong or not self.weak_large(p, large, own_otsb)
            self.par[eid] = out
            if why:
                self.p4[eid] = sorted(set(why))
                if not strong:
                    self.p4_weak.add(eid)
        # P10 alone (employee estimate) seeds no name family: an employer's size says nothing about other firms that
        # share a name word, and leaving it out keeps every family as it was before the estimate existed
        p4_emp = {e for e, w in self.p4.items() if all("by its employee estimate" in x for x in w)}
        seeds = [e for e in views_all if (self.base.get(e) and not all(x.startswith("P10") for x in self.base[e]))
                 or (self.p4.get(e) and e not in p4_emp)]
        # a registration that is platform only by P6 seeds name-word families only as before round 5 (a manufacturer,
        # primary NAICS 31-33, that USAspending types call other than small); any other P6 registration (SAM's own
        # not-small flag, or a non-manufacturer) seeds the same-name rule only, since a name-word family from a
        # self-reported flag spreads to unrelated firms (STATEWIDE..., COLUMBUS... trucking)
        p6_only = frozenset(e for e in seeds if (not self.p4.get(e) or e in self.p4_weak) and self.weak_p6(e))
        # large parents a source names (P4) are platform parents too, whether or not they are an entity here
        extra = collections.defaultdict(set)
        for eid, lst in self.par.items():
            own = otsb(views_all[eid])
            for p, large in lst:
                if large and p[0] and not self.screen.basis(p[0]) and not self.weak_large(p, large, own):
                    extra[p[0]] |= set(self.segs_by.get(eid) or ())
        self.family = Family(ents, seeds, people, words, self.stem_n, extra=extra, segs=self.segs_by,
                             first_n=self.first_n, given=given, group_seeds=self.group_eids, surnames=surnames,
                             name_only=p6_only)
        # sibling families (P9): registrations that name the same parent UEI, and names that agree up to ' - ' or
        # ' – ' (TRIUMPH ACTUATION SYSTEMS - YAKIMA, LLC with TRIUMPH ACTUATION SYSTEMS LLC); if one member is platform,
        # all are
        self.sibs, self.sib_keys, self._own = collections.defaultdict(set), collections.defaultdict(set), {}
        dash = {}
        for eid, e in ents.items():
            parts = DASH_SPLIT.split(e["name"] or "", 1)
            if len(parts) == 2:
                k = core_key(parts[0])
                if len(k.split()) >= 2 and any(t not in resolve.BUSINESS_WORDS for t in k.split()):
                    dash[eid] = k
        dkeys = set(dash.values())
        for eid, e in ents.items():
            k = dash.get(eid) or (core_key(e["name"]) if dkeys and core_key(e["name"]) in dkeys else None)
            if k:
                self.sibs[("dash", k)].add(eid)
        for eid, v in views_all.items():
            own = {r["uei"] for r in recs(v, ("sam_fpds_entities", "entities")) + recs(
                v, ("usaspending_awards", "recipients")) if r["uei"]} | ({ents[eid]["uei"]} - {None})
            for r in recs(v, ("sam_fpds_entities", "entities")) + recs(v, ("usaspending_awards", "recipients")):
                if r["parent_uei"] and r["parent_uei"] not in own:
                    self.sibs[("uei", r["parent_uei"])].add(eid)
        self.sibs = {k: m for k, m in self.sibs.items() if len(m) >= 2}
        for k, m in self.sibs.items():
            for eid in m:
                self.sib_keys[eid].add(k)
        log("sibling families (shared parent UEI or the name before ' - '): %d, %d registrations" % (
            len(self.sibs), len(self.sib_keys)))
        log("size seeds: base %d, P4 %d, named large parents %d; name families %d names %d stems %d exact two-word "
            "%d brand tokens %d JV words %d JV two-word keys" % (
                sum(1 for w in self.base.values() if w), len(self.p4), len(extra), len(self.family.names),
                len(self.family.stems), len(self.family.exact2), len(self.family.short), len(self.family.jv1),
                len(self.family.jv2)))

    def parents(self, eid):
        """[(parent name or None, basis dataset, parent UEI, parent LEI, parent entity id)] other than the entity."""
        v = self.views[eid]
        own_uei = {r["uei"] for r in recs(v, ("sam_fpds_entities", "entities")) + recs(
            v, ("usaspending_awards", "recipients")) if r["uei"]} | ({self.ents[eid]["uei"]} - {None})
        own_lei = {g["lei"] for g in recs(v, ("gleif_lei", "entities")) if g["lei"]} | ({self.ents[eid]["lei"]} - {None})
        out, seen = [], set()
        for key, basis in ((("usaspending_awards", "recipients"), "usaspending_awards"),
                           (("sam_fpds_entities", "entities"), "sam_fpds_entities")):
            for r in recs(v, key):
                p = r["parent_uei"]
                if p and p not in own_uei and (basis, p) not in seen:
                    seen.add((basis, p))
                    out.append((r["parent_name"], basis, p, None, self.uei2e.get(p)))
        for g in recs(v, ("gleif_lei", "entities")):
            cands = [(p, pn) for p, pn, _t in self.gl_rel.get(g["lei"], [])] + [
                (p, None) for p in (g["direct_parent_lei"], g["ultimate_parent_lei"]) if p]
            for p, pn in cands:
                if p not in own_lei and ("gleif_lei", p) not in seen:
                    seen.add(("gleif_lei", p))
                    out.append((pn or self.lei_name.get(p), "gleif_lei", None, p, self.lei2e.get(p)))
        pid = self.ents[eid]["parent_entity_id"]
        if pid and pid != eid and pid in self.ents and not any(x[4] == pid for x in out):
            out.append((self.ents[pid]["name"], "entities (%s)" % (self.ents[eid]["parent_basis"] or "resolve.py"),
                        None, None, pid))
        return out          # a parent whose name reads as a person's is kept (owner decision, 2026-12-09)

    def weak_p6(self, eid):
        """No base reason, or platform by P6 alone without the pre-round-5 P6 shape (a manufacturer that USAspending
        types call other than small): such an entity seeds only the P5 same-name rule."""
        w = self.base.get(eid) or []
        if not w:
            return True
        return all(x.startswith(("P6", "P10")) for x in w) and not (
            manufacturing_naics(self.views[eid]) and "USAspending" in next((x for x in w if x.startswith("P6")), ""))

    def weak_large(self, p, large, own_otsb):
        """A P4 'large parent' finding that rests only on a weak P6 (the parent's or the entity's own SAM not-small
        flag, or a non-manufacturer's flag): it does not make the entity a name-word family seed."""
        pid = p[4]
        if large.startswith("the parent is platform-size") and pid and self.weak_p6(pid):
            return True
        if large.startswith(("the parent has", "the parent's legal name reads",
                             "the parent is platform-size by its employee estimate")):
            return True         # a small group or a name marker: the child is platform, but no name family is seeded
        return large.startswith("the entity's own") and own_otsb and not own_otsb.startswith("USAspending")

    def parent_large(self, eid, p, own_otsb, fam):
        name, _basis, puei, plei, pid = p
        emp_only = None     # a parent platform by its employee estimate alone is the last reason tried (weak)
        if pid and pid != eid and self.base.get(pid):
            if all(x.startswith("P10") for x in self.base[pid]):
                emp_only = "the parent is platform-size by its employee estimate: %s" % self.base[pid][0]
            else:
                return "the parent is platform-size: %s" % self.base[pid][0]
        if puei and self.uei_kids.get(puei, 0) >= PARENT_UEI_MIN:
            return "%d SAM/USAspending registrations name the parent's UEI" % self.uei_kids[puei]
        if plei and self.groups.get(plei, 0) >= PARENT_GROUP_MIN:
            return "the parent consolidates %d LEI-registered US subsidiaries in GLEIF" % self.groups[plei]
        if name:
            m = fam.match(name, self.name_sum)
            if m and core_key(name) != core_key(self.ents[eid]["name"]):
                return "the parent's name matches a platform-size company: %s" % m
            m = hand_match([name], None)
            if m and core_key(name) != core_key(self.ents[eid]["name"]):
                return "the parent's name matches a hand-list parent: %s" % m
        if puei and self.uei_kids.get(puei, 0) >= PARENT_CHILD_MIN:
            return "the parent has %d child registrations in the data (SAM/USAspending registrations naming its " \
                   "UEI)" % self.uei_kids[puei]
        if plei and self.groups.get(plei, 0) >= PARENT_LEI_CHILD_MIN:
            return "the parent has %d child registrations in the data (LEI-registered US subsidiaries it " \
                   "consolidates in GLEIF, an accounting consolidation)" % self.groups[plei]
        if name and core_key(name) != core_key(self.ents[eid]["name"]) and LISTED_PARENT.search(up(name)):
            return "the parent's legal name reads as a listed holding company or a foreign group parent (GROUP, " \
                   "INC.; PLC; N.V.; S.A.; AG; SE; GMBH; a name marker, not a confirmed listing)"
        if own_otsb:
            return "the entity's own records say other than small (%s), and the SBA counts the whole group for " \
                   "size" % own_otsb
        return emp_only

    def own_size(self, eid, segs=None):
        """Size reasons of the entity itself (P1-P8), without the sibling rule."""
        why = list(self.base.get(eid) or []) + list(self.p4.get(eid) or [])
        if not why:
            m = self.family.match(self.ents[eid]["name"], self.name_sum, segs)
            if m:
                why.append(m)
        if not why:
            m = hand_match([self.ents[eid]["name"], self.ents[eid]["dba"]], segs)
            if m:
                why.append(m)
        return sorted(set(why))

    def size(self, eid, segs=None):
        why = self.own_size(eid, segs)
        if not why:
            for k in sorted(self.sib_keys.get(eid, ())):
                for m in sorted(self.sibs[k]):
                    if m == eid:
                        continue
                    if m not in self._own:
                        self._own[m] = self.own_size(m, list(self.segs_by.get(m) or ()) or None)
                    if self._own[m]:
                        nm_ = self.ents[m]["name"]
                        why.append("P9 sibling of platform-size %s (%s; %s)" % (
                            nm_ if nm_ and self.pub_ok(nm_) else "a registration not named here",
                            "both name the same parent UEI" if k[0] == "uei" else "the same name before ' - '",
                            self._own[m][0]))
                        break
                if why:
                    break
        return sorted(set(why))


# ---------------------------------------------------------------------------------------------- provenance / sources
PERSONAL = re.compile(r"\b(him|his|her|hers|he|she)\b", re.I)
WHO_DOES = re.compile(r"(^|[.;:] )[A-Z][a-z]+ (gets|would need|needs|has to|must|can|will|should|signs|asks)\b")
ASK_WHO = re.compile(r"\bask [A-Z][a-z]+\b")


TRADE_FRAME = ("US shipment-level (bill of lading) data is public by law only for ocean vessel manifests and is sold "
               "(by Customs and by resellers), not published; no free bulk copy exists, so no source here names a US "
               "importer per shipment.")


def clean_gaps(gaps):
    """Gap text as the provenance file gives it, minus any sentence about a named person's own account or a local
    path; identical gaps are listed once. No gap text is written here."""
    out = []
    for g in gaps or []:
        keep = [s for s in build_db.sentences(str(g)) if not (PERSONAL.search(s) or WHO_DOES.search(s)
                                                                or ASK_WHO.search(s) or "/Users/" in s)]
        t = " ".join(keep).strip()
        if t and t not in out:
            out.append(t)
    return out


def dataset_meta():
    out = {}
    for e in build_db.dataset_entries():
        key = e["key"]
        path = os.path.join(PROV_DIR, "%s.json" % key)
        try:
            p = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
        except ValueError as ex:
            log("provenance %s unreadable (%s); its gaps and row counts are left out" % (key, ex))
            p = {}
        rows_kept = 0
        for t in (p.get("tables") or {}).values():
            if isinstance(t, dict) and isinstance(t.get("rows_kept"), int):
                rows_kept += t["rows_kept"]
        e = dict(e)
        e["provenance"] = "data/public/provenance/%s.json" % key
        e["rows_kept"] = rows_kept or None
        e["gaps"] = clean_gaps(p.get("gaps"))
        if key == "ca_cbsa_border_wait_times":
            e["gaps"] = ["Not published in the portal: CBSA's site terms ask for prior written permission before commercial "
                         "redistribution, so these rows are staged locally only."] + e["gaps"]
        if key.startswith(("census_port_hs6", "eia_company_level", "exim_authorizations", "uk_hmrc", "ca_importers")):
            e["gaps"] = [TRADE_FRAME] + [g for g in e["gaps"] if g != TRADE_FRAME]
        out[key] = e
    return out


# Owner decision 2026-12-09: registrant records are published as released, individuals flagged. Datasets move over
# as each is re-fetched; until then sources.json says plainly that its fetch still screens them, so the site never
# claims the screen is gone where it is not.
INDIVIDUALS_BY_DESIGN = {"screening_list": "Exclusion list: individual entries are left out by design.",
                         "faa_quarterly_enforcement": "Enforcement cases: individuals are left out by design."}
INDIVIDUALS_MASKED = {
    "faa_registry": "Individual registrants are included and flagged, but their street, street2 and other names are "
                    "still masked from the last fetch: the FAA registry download refused this client, so it is not yet "
                    "re-fetched.",
    "usaspending_awards": "Sole-proprietor recipients are included and flagged; their street is still blanked at "
                          "fetch until the re-fetch.",
}


INDIVIDUALS_INCLUDED = {"fmcsa_authority_history", "usaspending_subawards", "leads", "sba_ppp", "sba_loans",
                        "dol_form_5500", "dol_form5500_multiyear", "fmcsa_all_carriers", "faa_registry_changes",
                        "state_fuel_licences", "fmcsa_census", "gleif_lei"}
NO_REGISTRANTS = {"bts_carrier_stats", "bts_supply_chain_freight_indicators", "bts_t100", "bts_tsi_freight",
                  "ca_cbsa_border_wait_times", "cbp_border_wait_times", "census_business_patterns",
                  "census_port_hs6_exports_monthly", "census_port_hs6_imports_monthly", "census_susb_receipts",
                  "eia_jet_fuel", "fed_h15_rates", "freight_flows", "imf_portwatch_daily_ports", "stb_ep724_rail_service",
                  "faa_cy_all_cargo_airports", "faa_airports_fuel"}


def individuals_status(k):
    """(status, text) for one dataset: included / masked / screened / by_design / none."""
    if k in INDIVIDUALS_BY_DESIGN:
        return "by_design", INDIVIDUALS_BY_DESIGN[k]
    try:
        with open(os.path.join(PROV_DIR, k + ".json")) as fh:
            prov = json.load(fh)
    except (OSError, ValueError):
        prov = {}
    if k in INDIVIDUALS_MASKED:
        return "masked", INDIVIDUALS_MASKED[k]
    gaps = prov.get("gaps") or []
    marked = any(isinstance(g, str) and g.startswith("Includes sole proprietors") for g in gaps)
    refetched = (marked or "individual_rows" in prov) and not (prov.get("person_rows_dropped") or 0)
    if k in INDIVIDUALS_INCLUDED or refetched:
        return "included", "Includes sole proprietors and individual registrants as published, flagged individual=1."
    if k in NO_REGISTRANTS:
        return "none", "Statistics, airports or airlines: no registrant screen applies."
    if k == "state_registries":
        return "none", "No person screen at fetch: entity records as published (agent and officer names are not requested)."
    dropped = prov.get("person_rows_dropped") or 0
    if isinstance(dropped, dict):
        dropped = sum(v for v in dropped.values() if isinstance(v, (int, float)))
    return "screened", ("Its fetch still applies the person screen (%s rows left out on the last run); individuals come "
                        "back, flagged, when it is re-fetched." % format(int(dropped), ","))


def sources_json(meta):
    """web/sources.json in the shape agreed with the page (one object per dataset)."""
    out = []
    for k in sorted(meta):
        st, txt = individuals_status(k)
        out.append({"dataset": k, "title": meta[k]["title"], "publisher": meta[k]["publisher"],
                    "source_url": meta[k]["url"], "retrieved": meta[k]["retrieved"],
                    "source_as_of": meta[k]["source_as_of"], "refresh": meta[k].get("refresh"),
                    "licence_short": meta[k].get("licence_short"), "rows_kept": meta[k].get("rows_kept"),
                    "individuals": st, "individuals_note": txt,
                    "provenance": meta[k]["provenance"], "gaps": meta[k]["gaps"]})
    return out


def web_sources(meta):
    keys = []
    for s in SIGNALS:
        for k in s["source"].split(", "):
            if k not in keys:
                keys.append(k)
    out = []
    for k in keys:
        m = meta.get(k)
        if not m:
            continue
        d = {"key": k, "title": m["title"], "publisher": m["publisher"], "url": m["url"], "retrieved": m["retrieved"],
             "as_of": m["source_as_of"] or m["retrieved"]}
        if m.get("source_as_of_label"):
            d["as_of_label"] = m["source_as_of_label"]
        urls = []
        for s in m.get("sources") or []:
            if s.get("url") and re.match(r"^https?://", s["url"]) and s["url"] not in [u["url"] for u in urls]:
                urls.append({"url": s["url"], "as_of": s.get("source_as_of")})
        if len(urls) > 1:
            d["files"] = urls
        out.append(d)
    return out


# ---------------------------------------------------------------------------------------------- checks
def empty_values(o):
    if isinstance(o, dict):
        return (not o) or any(empty_values(x) for x in o.values() if x is not None)
    if isinstance(o, list):
        return not o
    return False


def run_checks(conn, targets, web_rows, web_bytes, screen, top_n, people=frozenset(), words=None, shippers=frozenset(),
               otsb_ids=frozenset()):
    bad_sum = sum(1 for t in targets if abs(round(sum(t["score_parts"].values()), 1) - t["score"]) > 0.05)
    bad_range = sum(1 for t in targets if not (0 <= t["score"] <= 100))
    weight_ok = all(sum(w.values()) == 100 for w in WEIGHTS.values())
    fact_src = {"faa_ratings": "faa_repair_stations", "fleet": "faa_registry", "power_units": "fmcsa_census",
                "drivers": "fmcsa_census", "awards": "usaspending_awards", "sba": "sba_loans", "lei": "gleif_lei"}
    untraced = 0
    for t in targets:
        ls = set(t["_datasets"])
        for k, val in t["facts"].items():
            if k in fact_src and fact_src[k] not in ls:
                untraced += 1
            if k == "entity_age" and (val.get("basis") not in ls or (val.get("status_basis") and
                                                                     val["status_basis"] not in ls)):
                untraced += 1
    empties = sum(1 for t in targets if empty_values(t["facts"]))
    zero_for_missing = sum(1 for t in targets for k in ("power_units", "drivers") if t["facts"].get(k) == 0)
    by_ag_over = sum(1 for t in targets if (t["facts"].get("awards") or {}).get("by_agency") and
                     sum(t["facts"]["awards"]["by_agency"].values()) > t["facts"]["awards"]["usd"])
    # a count, not a failure: persons and sole proprietors are listed with individual = 1 (owner decision, 2026-12-09)
    individual_web = sum(1 for r in web_rows if r.get("individual"))
    person_parent_web = sum(1 for r in web_rows if r.get("parent") and r["parent"].get("name") and
                            screen.basis(r["parent"]["name"]))
    platform_web = sum(1 for r in web_rows if r.get("size_band") == "platform")
    row_keys = {"id", "name", "city", "state", "zip5", "segment", "score", "score_parts", "sources", "facts", "ids",
                "links", "min_conf"}
    missing_keys = sum(1 for r in web_rows if not row_keys <= set(r))
    linked_bad = conn.execute("SELECT count(*) FROM links WHERE merged=1 AND confidence < 0.9").fetchone()[0]
    per_seg = collections.Counter(r["segment"] for r in web_rows)
    dup_web = sum(n - 1 for n in collections.Counter((r["segment"], r["id"]) for r in web_rows).values() if n > 1)
    same_name = collections.Counter((r["segment"], core_key(r["name"]), r["state"]) for r in web_rows)
    same_full = collections.Counter((r["segment"], full_key(r["name"])) for r in web_rows
                                    if distinctive_full(r["name"], people, words))
    nonprofit = sum(1 for r in web_rows if NONTARGET_NAME.search(up(r["name"])) or NONPROFIT_MISSION.search(
        up(r["name"])))
    new_checks = {
        "web_same_full_name_any_state_extra_rows": sum(n - 1 for n in same_full.values() if n > 1),
        "web_rows_matching_hand_list": sum(1 for r in web_rows if hand_match([r["name"]], [r["segment"]])),
        "web_logistics_rows_from_shippers": sum(1 for r in web_rows if r["segment"] == "logistics" and
                                                r["id"] in shippers),
        "web_fueling_rows_with_fuel_cell_or_aerial_refuelling_names": sum(
            1 for r in web_rows if r["segment"] == "fueling" and NOT_FUELING.search(up(r["name"]))),
        "web_rows_with_nonprofit_name": nonprofit,
        "web_rows_other_than_small": sum(1 for r in web_rows if r["id"] in otsb_ids),
        "web_leasing_rows_without_leasing_signal": sum(
            1 for r in web_rows if r["segment"] == "leasing" and not any(
                re.match(r"^\d+ valid registered aircraft$", x) and int(x.split()[0]) >= LEASE_FLEET_MIN or
                re.match(r"^primary NAICS (532411|522220|532490) \((SAM|USAspending)", x) for x in r["basis"])),
        "web_leasing_tail_or_model_holders_under_5_aircraft": sum(
            1 for r in web_rows if r["segment"] == "leasing" and (r["facts"].get("fleet") or {}).get("n", 0) <
            LEASE_FLEET_MIN and (TAIL_HOLDER.search(up(r["name"])) or MODEL_HOLDER.match(up(r["name"])))),
        "web_logistics_rows_with_passenger_name": sum(1 for r in web_rows if r["segment"] == "logistics" and
                                                      PASSENGER_NAME.search(up(r["name"]))),
        "web_rows_with_trailing_dba_repeating_a_listed_name": sum(
            1 for r in web_rows if re.search(r"\b(DBA|D B A)$", up(r["name"])) and
            sum(1 for q in web_rows if q["segment"] == r["segment"] and core_key(q["name"]) == core_key(r["name"])) > 1),
        "web_same_core_name_any_state_extra_rows": sum(
            n - 1 for n in collections.Counter((r["segment"], core_key(r["name"])) for r in web_rows).values() if n > 1)}
    out = {"score_equals_sum_of_parts_failures": bad_sum, "score_out_of_range": bad_range,
           "weights_sum_to_100": weight_ok, "facts_without_linked_source": untraced,
           "facts_with_empty_list_or_object": empties, "zero_used_for_missing_count": zero_for_missing,
           "awards_by_agency_over_usd": by_ag_over,
           "airport_facts_with_miles_est_key": sum(1 for t in targets if "miles_est" in (t["facts"].get("airport") or {})),
           "web_individual_rows": individual_web, "web_parent_names_reading_as_a_person": person_parent_web,
           "platform_rows_in_web_file": platform_web,
           "web_rows_missing_contract_keys": missing_keys, "web_rows_per_segment": dict(per_seg),
           "web_rows_per_segment_target": top_n, "web_duplicate_entity_rows": dup_web,
           "web_same_name_same_state_extra_rows": sum(n - 1 for n in same_name.values() if n > 1),
           "web_file_bytes": web_bytes, "web_file_within_3mb": web_bytes <= WEB_MAX_BYTES,
           "merged_links_below_0_9_used": linked_bad,
           "targets_without_segment_basis": sum(1 for t in targets if not t["basis"])}
    out.update(new_checks)
    log("checks", out)
    return out


# ---------------------------------------------------------------------------------------------- dedupe and rank
LEGAL_NORM = {"INCORPORATED": "INC", "CORPORATION": "CORP", "COMPANY": "CO", "LIMITED": "LTD", "LLC": "LLC"}


def full_key(name):
    """The whole normalised name, legal form included (INC = INCORPORATED, CORP = CORPORATION, CO = COMPANY, LTD =
    LIMITED; L.L.C. = LLC; a leading THE and a trailing DBA dropped)."""
    toks = merge_letters(name_tokens(name))
    while toks and toks[0] in STEM_SKIP:
        toks = toks[1:]
    return " ".join(LEGAL_NORM.get(t, t) for t in toks)


def distinctive_full(name, people, words):
    """Not a generic name: three or more words besides the legal form, one of them neither a business word nor a
    given name or surname; or a word of 3+ letters that is not an English word, business word or personal name."""
    core = name_core(name)
    if len(core) >= 3:
        return any(t not in resolve.BUSINESS_WORDS and t not in people for t in core)
    return any(len(t) >= 3 and not is_word(t, words) and t not in resolve.BUSINESS_WORDS and t not in people
               for t in core) or bool(stems(name, people, words))


def prefix_counts(ents):
    """Leading-word prefix (2+ words) -> number of distinct entity core names that start with it."""
    out = collections.Counter()
    for k in {core_key(e["name"]) for e in ents.values()} - {""}:
        ws = k.split()
        for n in range(2, len(ws) + 1):
            out[" ".join(ws[:n])] += 1
    return out


def company_groups(lst, people, words, prefix_n=None, cross_state=True):
    """Union registrations in one segment that are one company: same core name (legal form aside) and the same state,
    a shared UEI, LEI or named parent, or a distinctive name (P5 stem); or the same full name, legal form included, in
    any state when the name is not generic (three or more words, or a word that is not an English word). Returns
    {entity id: group id}."""
    parent = {}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x, y):
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[ry] = rx

    def ids(t):
        out = {("p", p.get("uei") or p.get("lei")) for p in t["_parents"]} | {
            (k, t["ids"].get(k)) for k in ("uei", "lei")} | {
            ("pn", core_key(p["name"])) for p in t["_parents"] if p.get("name")}
        return {x for x in out if x[1]}

    by_name = collections.defaultdict(list)
    for t in lst:
        parent[t["id"]] = t["id"]
        k = core_key(t["name"])
        if k:
            by_name[k].append(t)
    for k, ts in by_name.items():
        if len(ts) < 2:
            continue
        distinctive = bool(stems(ts[0]["name"], people, words))
        fulls = {t["id"]: full_key(t["name"]) for t in ts}
        dfull = {f: distinctive_full(f, people, words) for f in set(fulls.values())}
        for i, a in enumerate(ts):
            for b in ts[i + 1:]:
                same_full = fulls[a["id"]] == fulls[b["id"]] and dfull[fulls[a["id"]]]
                if distinctive or same_full or (a["state"] and a["state"] == b["state"]) or (ids(a) & ids(b)):
                    union(a["id"], b["id"])
    # one family whatever the names: a shared UEI or LEI, a shared named parent (its UEI, LEI or name)
    by_id = collections.defaultdict(list)
    for t in lst:
        for x in ids(t):
            by_id[x].append(t["id"])
    for x, ms in by_id.items():
        for m in ms[1:]:
            union(ms[0], m)
    # shared leading words (family names): (a) the same state and the same first two words, one of them distinctive (3+
    # letters; not a business word, personal name, state code or generic lead word) and either not an English word or
    # the pair rare (at most FAMILY_PREFIX_MAX distinct names start with it), or the same distinctive first word that
    # is not an English word (KALITTA AIR = KALITTA CHARTERS II); (b) any state: a shared leading name of 2+ words with
    # a distinctive word, at most FAMILY_PREFIX_MAX distinct names starting with it, and nothing after it but business
    # words, HOLDINGS/GROUP/II-IV or numbers (GUARDIAN FLIGHT = GUARDIAN FLIGHT HOLDINGS; RED STAR AERO HOLDINGS = RED
    # STAR AERO SERVICES); (c) any state: 'X OF <place>' registrations of one X of 2+ words with a word that is not a
    # business word (FREEMAN HOLDINGS OF BAKERSFIELD = FREEMAN HOLDINGS OF WEST TEXAS). (b) and (c) apply across
    # states only when cross_state (not in logistics, where plain names such as LIBERTY TRUCKING recur across states)
    prefix_n = prefix_n or collections.Counter()

    def distinct(t, allow_people=False):
        return len(t) >= 3 and t.isalpha() and t not in resolve.BUSINESS_WORDS and t not in US_STATES and \
            t not in FBO_GENERIC_LEAD and (allow_people or t not in people)

    def plain_tail(ws):
        return all(w in resolve.BUSINESS_WORDS or w in SAME_CO_TAIL or w.isdigit() for w in ws)

    cores = {t["id"]: name_core(t["name"]) for t in lst}
    by_two, by_first, by_of = collections.defaultdict(list), collections.defaultdict(list), collections.defaultdict(list)
    for t in lst:
        c = cores[t["id"]]
        if len(c) >= 2:
            by_two[tuple(c[:2])].append(t)
        if c and len(c[0]) >= 4 and distinct(c[0]) and not is_word(c[0], words):
            by_first[c[0]].append(t)
        if "OF" in c[2:]:
            i = c.index("OF", 2)
            if len(c) - i - 1 <= 3 and any(distinct(w, True) for w in c[:i]):
                by_of[" ".join(c[:i])].append(t)
    for _k, ts in by_first.items():
        for i, a in enumerate(ts):
            for b in ts[i + 1:]:
                if a["state"] and a["state"] == b["state"]:
                    union(a["id"], b["id"])
    for _k, ts in by_of.items():
        for b in ts[1:]:
            if cross_state or (ts[0]["state"] and ts[0]["state"] == b["state"]):
                union(ts[0]["id"], b["id"])
    for two, ts in by_two.items():
        if len(ts) < 2 or not any(distinct(w) for w in two):
            continue
        pair_ok = prefix_n[" ".join(two)] <= FAMILY_PREFIX_MAX or any(distinct(w) and not is_word(w, words)
                                                                       for w in two)
        for i, a in enumerate(ts):
            ca = cores[a["id"]]
            for b in ts[i + 1:]:
                cb = cores[b["id"]]
                if pair_ok and a["state"] and a["state"] == b["state"]:
                    union(a["id"], b["id"])
                    continue
                n = 0
                while n < min(len(ca), len(cb)) and ca[n] == cb[n]:
                    n += 1
                pref = ca[:n]
                if cross_state and any(distinct(w) for w in pref) and prefix_n[" ".join(pref)] <= \
                        FAMILY_PREFIX_MAX and plain_tail(ca[n:]) and plain_tail(cb[n:]):
                    union(a["id"], b["id"])
    # FBO / jet-center chains: the name up to the FBO phrase (NAPLES JET CENTER HOLDINGS = NAPLES JET CENTER), in the
    # same state, or in any state when a leading word is not generic (TOLEDO JET CENTER in OH and FL)
    by_fbo = collections.defaultdict(list)
    for t in lst:
        k = core_key(t["name"])
        m = FBO_GROUP.search(k)
        if m and m.start() > 0:
            by_fbo[k[:m.end()]].append(t)
    for k, ts in by_fbo.items():
        lead = k[:FBO_GROUP.search(k).start()].split()
        anywhere = any(w not in FBO_GENERIC_LEAD and w not in resolve.BUSINESS_WORDS and not w.isdigit() and len(w) >= 3
                       for w in lead)
        for i, a in enumerate(ts):
            for b in ts[i + 1:]:
                if anywhere or (a["state"] and a["state"] == b["state"]):
                    union(a["id"], b["id"])
    # same state, one name extends another by a holding, leasing or numbering word, or by 'OF <place>' (KALITTA
    # CHARTERS II = KALITTA CHARTERS; REGIONAL JET CENTER OF HARRISON = REGIONAL JET CENTER)
    by_state = {}
    for t in lst:
        if t["state"]:
            by_state.setdefault((t["state"], core_key(t["name"])), t)
    for t in lst:
        core = name_core(t["name"])
        for n in range(len(core) - 1, 1, -1):
            tail = core[n:]
            if not (all(w in SAME_CO_TAIL for w in tail) or (tail[0] == "OF" and len(tail) <= 3)):
                continue
            other = by_state.get((t["state"], " ".join(core[:n])))
            if other is not None and other["id"] != t["id"]:
                union(t["id"], other["id"])
                break
    return {x: find(x) for x in parent}


def publish_name_test():
    """The name test build_db.py publish applies (is_publishable_name from namescreen.py or build_db.py; else build_db's
    NameScreen judge), so the web file lists only rows that publish keeps."""
    for mod in ("namescreen", "build_db"):
        try:
            f = getattr(__import__(mod), "is_publishable_name")
            log("publish name screen: %s.is_publishable_name" % mod)
            return lambda n: bool(n) and bool(f(n))
        except (ImportError, AttributeError):
            continue
    sc = build_db.name_screen()
    log("publish name screen: build_db.NameScreen.judge (fallback)")
    return lambda n: bool(n) and sc.is_business_name(n)


def anchor_names(conn, views, eids):
    """{entity id: name of the record the entity is anchored on}: publish leaves an entity out of the database when that
    record's name does not pass the screen."""
    out, cols = {}, {}
    for eid in eids:
        for (ds, tbl), lst in views[eid][0]["links"].items():
            for rid, m, _c in lst:
                t = "%s__%s" % (ds, tbl)
                if t not in cols:
                    cols[t] = has_table(conn, t) and "name" in table_cols(conn, t)
                if m == "anchor" and cols[t]:
                    r = conn.execute('SELECT name FROM "%s__%s" WHERE rowid=?' % (ds, tbl), (rid,)).fetchone()
                    out.setdefault(eid, r[0] if r else None)
    return out


def best_linked_key(t):
    return (-len(t["_datasets"]), -t["min_conf"], -t["score"], stable_hash(t["id"]))


# ---------------------------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--top", type=int, default=500, help="add-on companies per segment in the web file (max)")
    ap.add_argument("--built", default=dt.date.today().isoformat())
    ap.add_argument("--db", default=DB_PATH, help="local database (default: the stage database)")
    ap.add_argument("--web-dir", default=WEB_DIR, help="folder for acquisition_targets.json and sources.json")
    ap.add_argument("--index", default=INDEX_PATH, help="index.json to update ('-' to skip)")
    args = ap.parse_args()
    today = dt.date.fromisoformat(args.built)
    web_targets = os.path.join(args.web_dir, "acquisition_targets.json")
    web_sources_path = os.path.join(args.web_dir, "sources.json")

    conn = sqlite3.connect(args.db)
    conn.execute("PRAGMA journal_mode=OFF")
    conn.execute("PRAGMA synchronous=OFF")
    if not has_table(conn, "entities") or "merged" not in table_cols(conn, "links"):
        sys.exit("entities/links (with merged) not found: run resolve.py first")
    screen = PersonScreen(conn)
    ents, lk, data = gather(conn)
    scr_keys = screening_keys(conn)
    fm_sig = fmcsa_signals(conn, ents)
    tr_facts, tr_counts = trade_facts(conn, ents)
    cent, zmeta = zcta_centroids()
    grid = AirportGrid(load_airports(conn))
    near = {}

    # pass 1: facts for every entity; non-targets are not scored; persons are scored and flagged individual
    views_all, views = {}, {}
    excl_n, person_n = collections.Counter(), collections.Counter()
    indiv = {}                        # entity id -> why it reads as a person (scored, flagged individual = 1)
    org_clear, org_n = {}, collections.Counter()   # entity id -> organisation signal that cleared its flag
    for eid, ent in ents.items():
        v = build_view(ent, lk.get(eid, {}), data)
        names = [x for x in (ent["name"], ent["dba"]) if x]
        lat = lon = None
        st = [s for s in recs(v, ("faa_repair_stations", "stations")) if s["lat"] is not None and s["is_us"]]
        if st:
            lat, lon = float(st[0]["lat"]), float(st[0]["lon"])
        elif ent["lat"] is not None:
            lat, lon = float(ent["lat"]), float(ent["lon"])
        elif ent["zip5"] and ent["zip5"] in cent:
            lat, lon = cent[ent["zip5"]]
        airport = None
        if lat is not None:
            k = (round(lat, 4), round(lon, 4))
            if k not in near:
                near[k] = grid.nearest(lat, lon)
            if near[k][0] is not None:
                airport = near[k]
        facts, frac, src = facts_for(v, today, airport)
        if eid in fm_sig:
            facts["fmcsa_activity"] = fm_sig[eid]
        for k_, v_ in (tr_facts.get(eid) or {}).items():
            facts[k_] = v_
        v["_facts"] = facts
        views_all[eid] = v
        pb = source_person_flag(v)
        for x in names:
            pb = pb or screen.basis(x)
        if pb:
            ow = org_signal.org_signal(ent["name"], ent["dba"], pb, org_ids(ent), org_sizes(facts))
            if ow:
                org_clear[eid] = ow
                org_n[ow.split(" ")[0] if not ow.startswith("company") else "company-form word"] += 1
                pb = None
        if pb:
            person_n[pb] += 1
            indiv[eid] = pb
        why = exclusion(v, names)
        if not why and screening_hit(ent, scr_keys):
            why = ["screening flag"]
        if why:
            excl_n[why[0].split(" ")[0] if not why[0].startswith("name") else why[0]] += 1
            continue
        views[eid] = (v, facts, frac, src)
    log("persons scored and flagged individual:", dict(person_n), "excluded:", sum(excl_n.values()))
    log("individual flags cleared by an organisation signal:", len(org_clear), dict(org_n))
    # keep entities in step: an entity whose flag a size fact cleared here is cleared there too
    conn.executemany("UPDATE entities SET individual=0, org_signal=? WHERE entity_id=? AND individual=1",
                     [(w, e) for e, w in org_clear.items()])
    conn.commit()

    people = frozenset(screen.rd.given) | frozenset(screen.rd.surnames)
    words = load_words()
    segs_by = {}
    load_faa_makers(conn)
    for eid, (v, _f, _fr, _s) in views.items():
        segs = segments_for(v, up(v["ent"]["name"]) + " " + up(v["ent"]["dba"]))
        if segs:
            segs_by[eid] = segs
    # an MRO firm's own fleet when the repair station sits on another registration of the same company (same core
    # name, same state): leasing on aircraft alone is dropped, as for a registration with its own station
    stn = {(core_key(v["ent"]["name"]), v["ent"]["state"]) for v in views_all.values()
           if v[("faa_repair_stations", "stations")]}
    n_mro = 0
    for eid, segs in list(segs_by.items()):
        lb = segs.get("leasing")
        if lb and not any(c in str(b) for b in lb for c in ("532411", "522220", "532490")) and \
                (core_key(ents[eid]["name"]), ents[eid]["state"]) in stn:
            del segs["leasing"]
            n_mro += 1
            if not segs:
                del segs_by[eid]
    log("leasing dropped: aircraft-only fleet of a registration whose same-name, same-state twin holds a repair "
        "station:", n_mro)
    pub_ok = publish_name_test()      # counts only (checks); nothing is left out or renamed by it
    emp = employee_estimates(conn, ents, views_all)
    for eid, em in emp.items():
        views_all[eid]["_facts"]["employees_est"] = {"n": em["n"], "est": True, "source": em["source"],
                                                     "year": em["year"]}
    bs_counts = buyside_facts(conn, ents, views_all, emp)
    log("buy-side facts:", dict(bs_counts))
    sizer = Sizer(conn, ents, views_all, people, words, screen, segs_by, None, emp)

    # pass 2: segments, size, scores
    targets = []
    for eid, (v, facts, frac, src) in views.items():
        ent = v["ent"]
        segs = segs_by.get(eid)
        if not segs:
            continue
        pub_par = next((p[0] for p, _l in sizer.par.get(eid, []) if p[0] and (
            PUBLIC_PARENT.search(up(p[0])) or AUTHORITY_NAME.search(up(p[0])) or (
                GOV_NAME.search(up(p[0])) and not BUSINESS_FORM.search(up(p[0]))))), None)
        if pub_par:
            excl_n["named parent is a public body (tribal, state, county or city authority or development "
                   "corporation)"] += 1
            continue
        size_why = sizer.size(eid, list(segs))
        size_band = "platform" if size_why else "add_on"
        par_out = []
        for p, large in sizer.par.get(eid, []):
            par_out.append({"name": p[0], "basis": p[1], "large": bool(large), "uei": p[2], "lei": p[3]})
        parent_fact = None
        order = ["usaspending_awards", "sam_fpds_entities", "gleif_lei"]
        named = [x for x in par_out if x["name"] and core_key(x["name"]) != core_key(ent["name"])]
        if named:
            best = sorted(named, key=lambda x: (not x["large"], order.index(x["basis"]) if x["basis"] in order
                                                else len(order)))[0]
            parent_fact = {"name": best["name"], "basis": best["basis"].split(" ")[0], "large": best["large"]}
        ids = {"uei": ent["uei"], "cage": ent["cage"], "dot_number": ent["dot_number"], "mc_number": ent["mc_number"],
               "faa_cert": ent["faa_cert"], "lei": ent["lei"],
               "n_numbers": len(v[("faa_registry", "aircraft")]) or None,
               "sba_loans": len(v[("sba_loans", "loans")]) or None}
        sids = jl(ent["state_ids"])
        if sids:
            ids["state_ids"] = sids
        ids = {k: x for k, x in ids.items() if x}
        grp = collections.OrderedDict()
        for (ds, _tbl), lst in v["links"].items():
            for _rid, m, c in lst:
                g = grp.setdefault((ds, m), {"source": ds, "method": m, "confidence": 1.0, "n": 0})
                g["confidence"] = round(min(g["confidence"], c), 2)
                g["n"] += 1
        links_out = sorted(grp.values(), key=lambda g: (-g["confidence"], g["source"], g["method"]))
        sources = set(v["datasets"])
        for k, s in src.items():
            if k in facts and k != "corroboration":
                sources |= s
        min_conf = round(min([g["confidence"] for g in links_out] or [ent["min_conf"] or 1.0]), 2)
        aw = (facts.get("awards") or {}).get("usd")
        fl = (facts.get("fleet") or {}).get("n")
        pu_ = facts.get("power_units")
        for seg, basis in segs.items():
            parts = {}
            for sig, w in WEIGHTS[seg].items():
                f = frac.get("fleet_jt" if (sig == "fleet" and seg == "leasing") else sig, 0.0)
                pts = round(w * f, 1)
                if pts > 0:
                    parts[sig] = pts
            score = round(sum(parts.values()), 1)
            size_key = {"defense": (aw, fl, pu_), "leasing": (fl, aw, pu_), "logistics": (pu_, aw, fl)}.get(
                seg, (aw, fl, pu_))
            t = {"id": eid, "name": DANGLING_DBA.sub("", ent["name"] or "") or ent["name"], "city": ent["city"], "state": ent["state"], "zip5": ent["zip5"],
                 "segment": seg, "score": score, "individual": 1 if eid in indiv else 0,
                 "_individual_basis": indiv.get(eid), "score_parts": parts, "sources": sorted(sources), "facts": facts,
                 "ids": ids, "links": links_out, "min_conf": min_conf, "size_band": size_band, "size_basis": size_why,
                 "basis": basis, "_datasets": v["datasets"], "_parents": par_out,
                 "_tie": (-score, -len(v["datasets"]), -min_conf,
                          tuple((0, x) if x is not None else (1, 0) for x in size_key), stable_hash(eid))}
            if parent_fact:
                t["parent"] = parent_fact
            targets.append(t)
    log("targets (entity x segment):", len(targets))

    # rank: one row per company per segment among add-ons (platform rows are grouped the same way, among themselves,
    # so their other registrations also carry dup_of; they are never ranked)
    prefix_n = prefix_counts(ents)
    by_seg = collections.defaultdict(list)
    for t in targets:
        by_seg[t["segment"]].append(t)
    dup_n, plat_dup_n = collections.Counter(), collections.Counter()
    for seg, lst in by_seg.items():
        for band, ctr in (("add_on", dup_n), ("platform", plat_dup_n)):
            rows = [t for t in lst if t["size_band"] == band]
            gid = company_groups(rows, people, words, prefix_n, cross_state=seg != "logistics")
            members = collections.defaultdict(list)
            for t in rows:
                members[gid[t["id"]]].append(t)
            for g, ms in members.items():
                ms.sort(key=best_linked_key)
                keep = ms[0]
                if len(ms) > 1:
                    keep["same_company_ids"] = [m["id"] for m in ms[1:]]
                    for m in ms[1:]:
                        m["_dup_of"] = keep["id"]
                        ctr[seg] += 1
        lst.sort(key=lambda t: t["_tie"])
        i = 0
        for t in lst:
            if t["size_band"] == "add_on" and not t.get("_dup_of"):
                i += 1
                t["_rank"] = i
            else:
                t["_rank"] = None
    log("same-company registrations not ranked:", dict(dup_n))
    log("platform registrations grouped under another registration:", dict(plat_dup_n))

    # acq_targets: every scored row
    conn.execute("DROP TABLE IF EXISTS acq_targets")
    conn.execute("CREATE TABLE acq_targets (entity_id TEXT, segment TEXT, score REAL, score_est INTEGER, "
                 "rank_in_segment INTEGER, size_band TEXT, size_basis TEXT, name TEXT, city TEXT, state TEXT, "
                 "zip5 TEXT, score_parts TEXT, facts TEXT, basis TEXT, min_conf REAL, n_datasets INTEGER, sources TEXT, "
                 "ids TEXT, links TEXT, parent TEXT, same_company_ids TEXT, dup_of TEXT, individual INTEGER, "
                 "individual_basis TEXT)")
    conn.executemany("INSERT INTO acq_targets VALUES (?,?,?,1,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
        (t["id"], t["segment"], t["score"], t["_rank"], t["size_band"], json.dumps(t["size_basis"]) if t["size_basis"]
         else None, t["name"], t["city"], t["state"], t["zip5"], json.dumps(t["score_parts"], separators=(",", ":")),
         json.dumps(t["facts"], ensure_ascii=False, separators=(",", ":")), json.dumps(t["basis"]), t["min_conf"],
         len(t["_datasets"]), json.dumps(t["sources"]), json.dumps(t["ids"]), json.dumps(t["links"]),
         json.dumps(t["parent"], ensure_ascii=False) if t.get("parent") else None,
         json.dumps(t["same_company_ids"]) if t.get("same_company_ids") else None, t.get("_dup_of"),
         t["individual"], t["_individual_basis"])
        for t in targets])
    conn.execute("CREATE INDEX IF NOT EXISTS ix_acq_seg ON acq_targets(segment, score)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_acq_entity ON acq_targets(entity_id)")
    # marks "scored since the last resolve" for build_db publish (resolve.py recreates _resolve_meta)
    conn.execute("INSERT OR REPLACE INTO _resolve_meta VALUES ('acq_targets_scored_after_resolve', 'true')")
    # one employee estimate per scored company (excluded entities are not scored, so never listed)
    conn.execute("DROP TABLE IF EXISTS size_estimates")
    conn.execute("CREATE TABLE size_estimates (entity_id TEXT PRIMARY KEY, employees_est INTEGER, est INTEGER, "
                 "source TEXT, source_year INTEGER, basis TEXT, platform_by_employees INTEGER, other_sources TEXT)")
    conn.executemany("INSERT INTO size_estimates VALUES (?,?,1,?,?,?,?,?)", [
        (eid, em["n"], em["source"], num(em["year"]), em["label"], int(em["n"] >= EMP_PLATFORM_MIN),
         json.dumps(em["others"], separators=(",", ":")) if em["others"] else None)
        for eid, em in sorted(emp.items()) if eid in views])
    conn.commit()

    # web file
    meta = dataset_meta()
    wsrc = web_sources(meta)
    counts = {s["key"]: {"scored": len(by_seg.get(s["key"], [])),
                         "platform": sum(1 for t in by_seg.get(s["key"], []) if t["size_band"] == "platform"),
                         "add_on_companies": sum(1 for t in by_seg.get(s["key"], []) if t["_rank"]),
                         "same_company_registrations": dup_n.get(s["key"], 0)}
              for s in SEGMENTS}
    top_n = args.top
    # every ranked add-on row with a score is listable (owner decision, 2026-12-09: rows whose name reads as a person's
    # are listed with individual = 1, and parent names are shown as published)
    def web_row(t):
        return {k: x for k, x in t.items() if not k.startswith("_") and k != "size_basis"}

    while True:
        rows_out, cut = [], {}
        for seg in SEGMENTS:
            adds = []
            for t in by_seg.get(seg["key"], []):
                if not (t["_rank"] and t["score"] > 0):
                    continue
                if len(adds) > top_n and t["score"] < adds[top_n - 1]["score"]:
                    break
                adds.append(t)
            for t in adds[:top_n]:
                rows_out.append(web_row(t))
            if len(adds) > top_n:
                last, nxt = adds[top_n - 1], adds[top_n]
                tied = [t for t in adds if t["score"] == last["score"]]
                listed = {t["id"] for t in adds[:top_n]}
                cut[seg["key"]] = {"last_score": last["score"], "next_score": nxt["score"],
                                   "tied_at_cut": last["score"] == nxt["score"],
                                   "rows_at_cut_score": len(tied),
                                   "rows_at_cut_score_listed": sum(1 for t in tied if t["id"] in listed)}
        web = collections.OrderedDict([
            ("built", args.built), ("title", "Acquisition targets from public records"), ("score_note", SCORE_NOTE),
            ("score_bands", BANDS_NOTE), ("weights", WEIGHTS), ("fact_notes", FACT_NOTES), ("row_notes", ROW_NOTES),
            ("segment_rules", SEGMENT_RULES), ("size_rule", SIZE_RULE), ("exclusions", EXCLUSIONS),
            ("rule", TIE_RULE % top_n), ("segments", SEGMENTS), ("signals", SIGNALS),
            ("signal_est_notes", SIGNAL_EST_NOTE), ("sources", wsrc), ("counts", counts), ("cut", cut),
            ("rows", rows_out)])
        txt = json.dumps(web, ensure_ascii=False, separators=(",", ":"))
        if len(txt.encode()) <= WEB_MAX_BYTES or top_n <= 100:
            break
        top_n -= 25
    os.makedirs(args.web_dir, exist_ok=True)
    with open(web_targets, "w", encoding="utf-8") as f:
        f.write(txt)
    log("web file:", web_targets, len(txt.encode()), "bytes,", len(rows_out), "rows, top", top_n)
    with open(web_sources_path, "w", encoding="utf-8") as f:
        json.dump(sources_json(meta), f, ensure_ascii=False, indent=1)
        f.write("\n")
    log("sources file:", web_sources_path, len(meta), "datasets")

    shippers = {eid for eid, (v, _f, _fr, _s) in views.items() if eid in segs_by and is_shipper(v)}
    otsb_ids = {eid for eid, (v, _f, _fr, _s) in views.items() if eid in segs_by and otsb(v)}
    checks = run_checks(conn, targets, rows_out, len(txt.encode()), screen, top_n, people, words, shippers, otsb_ids)
    # counts, not failures (owner decision, 2026-12-09): names the publish allow-list does not read as a business
    checks["web_rows_name_not_read_as_a_business"] = sum(1 for r in rows_out if not pub_ok(r["name"]))
    checks["web_parent_names_not_read_as_a_business"] = sum(
        1 for r in rows_out if r.get("parent") and r["parent"].get("name") not in (None, WEB_PARENT_NOT_NAMED) and
        not pub_ok(r["parent"]["name"]))
    checks["acq_targets_individual_rows"] = sum(1 for t in targets if t["individual"])
    checks["web_rows_with_bts_t100_carrier_name"] = sum(
        1 for r in rows_out if (bts_keys(r["name"])[0] in sizer.bts or bts_keys(r["name"])[1] in sizer.bts))
    checks["web_rows_with_named_parent_marked_large"] = sum(1 for r in rows_out if (r.get("parent") or {}).get("large"))
    log("extra checks", {k: checks[k] for k in list(checks)[-5:]})
    fp = resolve.acq_fingerprint(conn)
    conn.close()

    # index.json: only the "acquisition" section (build_db.py publish keeps it while acq_targets is current)
    if args.index != "-":
        idx = json.load(open(args.index, encoding="utf-8"), object_pairs_hook=collections.OrderedDict) \
            if os.path.exists(args.index) else collections.OrderedDict()
        idx["acquisition"] = collections.OrderedDict([
            ("built", args.built), ("script", SCRIPT),
            ("reads", "entities (with parent_entity_id) and links with merged=1 from resolve.py, as they are; "
                      "no re-resolution; writes only acq_targets"),
            ("table", "acq_targets in the local database: every scored row, one per entity x segment (score_est = 1: "
                      "the score is modelled). rank_in_segment ranks add-on companies only (platform rows and other "
                      "registrations of a ranked company, see dup_of, have none). build_db.py publish decides which "
                      "rows and columns are published; see published_db_tables"),
            ("score_note", SCORE_NOTE), ("weights", WEIGHTS), ("bands", BANDS_NOTE), ("fact_notes", FACT_NOTES),
            ("row_notes", ROW_NOTES), ("segment_rules", SEGMENT_RULES), ("size_rule", SIZE_RULE),
            ("exclusions", EXCLUSIONS), ("rank_rule", TIE_RULE % top_n),
            ("not_scored", {"excluded_by_first_reason": dict(excl_n)}),
            ("individual", {"rule": "persons and sole proprietors are scored; their rows carry individual = 1",
                            "entities_by_basis": dict(person_n),
                            "acq_targets_rows": sum(1 for t in targets if t["individual"]),
                            "web_rows": sum(1 for r in rows_out if r.get("individual"))}),
            ("counts", counts), ("web_file", {"file": "data/public/web/acquisition_targets.json", "top_n": top_n,
                                              "rows": len(rows_out), "bytes": len(txt.encode()), "cut": cut}),
            ("helper_sources", [zmeta]), ("checks", checks), ("acq_targets_fingerprint", fp)])
        with open(args.index + ".tmp", "w", encoding="utf-8") as f:
            json.dump(idx, f, ensure_ascii=False, indent=1)
            f.write("\n")
        os.replace(args.index + ".tmp", args.index)
    print(json.dumps({"targets": len(targets), "web_rows": len(rows_out), "web_bytes": len(txt.encode()),
                      "counts": counts, "checks": checks, "individual_entities": dict(person_n),
                      "not_scored": {"excluded": sum(excl_n.values())}},
                     indent=1))


if __name__ == "__main__":
    main()

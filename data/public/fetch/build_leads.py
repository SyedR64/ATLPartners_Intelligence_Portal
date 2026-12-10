#!/usr/bin/env python3
"""Buyer leads for the portfolio companies, built from public-record stage files.

Two ideas only:
  ACCOUNTS  organisations that could buy from a portfolio company, with something that sizes them;
  TRIGGERS  a dated public event that says an account may need something now.

Reads ~/ATL/public-data-cache/stage/<dataset>/<table>.jsonl.gz written by the round-6 fetchers, and writes:
  stage/leads/accounts.jsonl.gz, stage/leads/triggers.jsonl.gz   (loaded into the leads file by build_db.py)
  data/public/web/leads_<co>.json                                (one view per company; accounts and triggers)
  data/public/provenance/leads.json, data/public/research/leads.md

Rules: organisations only (rows whose name does not pass build_db.trade_name_ok are dropped); a company never sees
itself or a portfolio sibling as a lead; no contact people; compliance and case tables (names ending _diligence) never
feed a lead row. A lead is a public record, not a customer: the "why" text says what the record shows, nothing more.
Run after the fetchers and before build_db.py load. Python 3.9 standard library.
"""
import argparse
import collections
import datetime as dt
import gzip
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_db  # noqa: E402
import org_signal  # noqa: E402

HOME = os.path.expanduser("~")
STAGE = os.path.join(HOME, "ATL", "public-data-cache", "stage")
PUBLIC = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
WEB = os.path.join(PUBLIC, "web")
PROV = os.path.join(PUBLIC, "provenance")
MAX_ROWS = 1500          # per company and kind in the web file
DRIVE_MILES = 150        # "within driving distance" of a portfolio plant

COMPANIES = {
    "aa": "Aero Accessories", "pv": "Precise Aerospace & Defense", "vl": "Valence Surface Technologies",
    "tr": "Trident Solutions", "sk": "SkyMark + Rampmaster", "ar": "Arrive Logistics",
    "rk": "Global Critical Logistics (Rock-It)",
}
# the portfolio itself and its known add-ons: never a lead for any company
SIBLINGS = re.compile(r"\b(AERO ACCESSORIES|ARRIVE LOGISTICS|TRIDENT SOLUTIONS|SKYMARK|RAMPMASTER|SKY LEASING|"
                      r"PRECISE AEROSPACE (&|AND) DEFENSE|PRECISE METAL PRODUCTS|VALENCE SURFACE|VAL[AE]NCE (SURFACE|EVERETT|LOS ANGELES)|"
                      r"CAMETOID|FOUNTAIN PLATING|COAST PLATING|H ?& ?W GLOBAL|B ?& ?M PAINTING|CIL METAL FINISHING|CIL ELECTROPLATING|"
                      r"FORESIGHT FINISHING|GLOBAL CRITICAL LOGISTICS|"
                      r"ROCK-?IT (CARGO|COMPANY|GLOBAL)|PILOT FREIGHT)\b", re.I)


def stage(ds, tbl):
    p = os.path.join(STAGE, ds, tbl + ".jsonl.gz")
    if not os.path.exists(p):
        return []
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def prov(ds):
    p = os.path.join(PROV, ds + ".json")
    return json.load(open(p)) if os.path.exists(p) else {}


def as_of(ds):
    return str(prov(ds).get("source_as_of") or "")[:10] or None


def title(ds):
    return prov(ds).get("title") or ds


def g(r, *keys):
    for k in keys:
        v = r.get(k)
        if v not in (None, ""):
            return v
    return None


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def money(v):
    v = num(v)
    if v is None:
        return None
    for d, s in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= d:
            return "$%.1f%s" % (v / d, s)
    return "$%.0f" % v


def miles(a, b):
    (la1, lo1), (la2, lo2) = a, b
    p = math.pi / 180
    h = (math.sin((la2 - la1) * p / 2) ** 2 + math.cos(la1 * p) * math.cos(la2 * p) * math.sin((lo2 - lo1) * p / 2) ** 2)
    return 7917.5 * math.asin(math.sqrt(h))


def iso(v):
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", str(v or ""))
    return m.group(1) if m else None


class Leads:
    def __init__(self, today):
        self.today = today
        self.rows = collections.defaultdict(list)     # co -> rows
        self.dropped = collections.Counter()
        self.flagged = collections.Counter()
        self.count_fit = collections.Counter()
        # the portfolio's own plants (EPA fetcher's portfolio_sites) are never leads either
        self.own = {re.sub(r"[^A-Z0-9]", "", str(r.get("name") or "").upper())
                    for r in stage("epa_echo_facilities", "portfolio_sites")} - {""}
        self.sc = build_db.name_screen()

    def add(self, co, kind, ds, name, why, size=None, size_value=None, trigger_date=None, trigger=None, city=None,
            state=None, key=None, org=False, individual=None, sort=None):
        name = (name or "").strip()
        if not name:
            return
        if SIBLINGS.search(name) or re.sub(r"[^A-Z0-9]", "", name.upper()) in self.own:
            self.dropped["portfolio_sibling"] += 1
            return
        # Flag, do not drop: a name that reads as a person (a sole proprietor trading under their own name) stays,
        # marked individual=1, so a user can narrow to organisations. Federal buyers and manufacturers pass org=True.
        if individual is None:
            individual = 0 if org else int(self.is_individual(name))
        individual = int(bool(individual))
        if individual and org_signal.org_signal(name):     # a company-form word or business DBA clears the flag
            individual = 0
            self.flagged["cleared_by_org_signal"] += 1
        self.flagged[individual] += 1
        self.rows[co].append({"portco": co, "kind": kind, "name": name, "individual": individual, "why": why, "size": size,
                              "size_value": size_value, "trigger_date": iso(trigger_date), "trigger": trigger,
                              "city": city, "state": state, "source": title(ds), "source_dataset": ds,
                              "as_of": as_of(ds), "key": key or name.upper(),
                              "_sort": sort if sort is not None else (size_value or 0,)})


    FILLER = {"CO", "AND", "THE", "OF", "DBA", "JR", "SR", "II", "III", "IV", "ESQ"}

    def is_individual(self, name):
        """A name made only of given names and surnames (JOHN GARCIA, GARCIA J, JOHN GARCIA & CO): a person trading
        under their own name. Any other word (AVIATION, FOODS, MUSEUM, HOLDINGS ...) makes it an organisation. Errs
        toward organisation, so the flag is precise rather than complete."""
        # a standalone number of two or more digits (PHILLIP 66, MCDONNELL DOUGLAS B-98) is a brand or a plant, not part
        # of a person's name; this is the leads name test only (no source here declares a sole proprietor). Single digits
        # and ordinals stay out: FAA owners such as "RIDGEWAY BEATA 1" and "SCHUMMER WALTER A 3RD" are people.
        if re.search(r"(?<![A-Z0-9])\d{2,}(?![A-Z0-9])", str(name).upper()):
            return False
        raw = re.findall(r"[A-Z]+", str(name).upper())
        toks = [w for w in raw if len(w) > 1 and w not in self.FILLER]
        # a person has a first name or an initial: two surnames (PRATT & WHITNEY) read as a firm
        first = any(len(w) == 1 for w in raw) or any(self.sc._hard_given(w) for w in toks)
        return bool(toks) and first and all(self.sc._name_word(w) for w in toks)


# ---------------------------------------------------------------------------------------------------- recipes
# Each recipe reads stage tables and adds rows. Column names follow the round-6 brief (name, city, state, *_date,
# amount_usd ...); g() tolerates the few that differ.

def subaward_primes(L, co, prime_naics, why, psc=None):
    """Primes (and tier-1s that report subawards) paying suppliers on federal awards in the given NAICS (the award's
    NAICS; subawards carry no NAICS of their own). The prime is the account, sized by what it paid suppliers."""
    agg = collections.defaultdict(lambda: {"usd": 0.0, "subs": set(), "last": ""})
    for r in stage("usaspending_subawards", "subawards"):
        if not str(r.get("prime_naics") or "").startswith(prime_naics):
            continue
        if psc and not str(r.get("prime_psc") or "").startswith(psc):
            continue
        p = r.get("prime_parent_name") or r.get("prime_name")
        if not p:
            continue
        a = agg[p]
        a["usd"] += num(r.get("amount_usd")) or 0
        a["subs"].add(r.get("sub_uei") or r.get("name") or "")
        a["last"] = max(a["last"], iso(r.get("action_date")) or "")
    for p, a in agg.items():
        L.add(co, "account", "usaspending_subawards", p, why,
              "%s paid to %d supplier%s" % (money(a["usd"]), len(a["subs"]), "" if len(a["subs"]) == 1 else "s"),
              round(a["usd"]), a["last"] or None, "Latest subaward reported")


PLATER = re.compile(r"PLATING|PLATERS?\b|ANODIZ|METAL FINISH|FINISHING|COATINGS?\b|METAL TREAT|PASSIVAT|ELECTROPOLISH|"
                    r"POWDER COAT", re.I)


def subaward_platers(L):
    """Valence: who pays a competing plating or finishing shop on federal aerospace work (account), and each such
    subaward in the last 12 months (trigger)."""
    year_ago = (dt.date.fromisoformat(L.today) - dt.timedelta(days=365)).isoformat()
    agg = collections.defaultdict(lambda: {"usd": 0.0, "shops": set(), "last": ""})
    for r in stage("usaspending_subawards", "subawards"):
        if not PLATER.search(str(r.get("name") or "")) or re.search(r"OPTIC|THIN FILM", str(r.get("name") or ""), re.I):
            continue
        # a payment to Valence's own plants (Fountain Plating, CIL, Cametoid...) is an existing customer, not a lead
        if SIBLINGS.search(str(r.get("name") or "")) or str(r.get("name") or "").upper() in L.own:
            L.dropped["paid_a_valence_plant"] += 1
            continue
        p = r.get("prime_parent_name") or r.get("prime_name")
        if not p:
            continue
        a = agg[p]
        a["usd"] += num(r.get("amount_usd")) or 0
        a["shops"].add(r.get("name"))
        d = iso(r.get("action_date")) or ""
        a["last"] = max(a["last"], d)
        if d >= year_ago:
            L.add("vl", "trigger", "usaspending_subawards", p, "Paid a plating or finishing shop on a federal contract",
                  money(r.get("amount_usd")), num(r.get("amount_usd")), d, "Subaward to %s" % r.get("name"),
                  r.get("city"), r.get("state"), key="%s|%s|%s" % (p, r.get("name"), d))
    for p, a in agg.items():
        L.add("vl", "account", "usaspending_subawards", p, "Pays plating or finishing shops on federal aerospace work",
              "%s to %d finishing shop%s" % (money(a["usd"]), len(a["shops"]), "" if len(a["shops"]) == 1 else "s"),
              round(a["usd"]), a["last"] or None, "Latest subaward to a finishing shop", sort=(5, a["usd"]))


def new_production(L):
    """Valence triggers: federal aerospace production contracts that started in the last 90 days (the holder will
    need finishing capacity)."""
    cut = (dt.date.fromisoformat(L.today) - dt.timedelta(days=90)).isoformat()
    for r in stage("usaspending_contract_end_dates", "contracts"):
        if not str(r.get("naics") or "").startswith(("336411", "336412", "336413", "336414", "336415")):
            continue
        st = iso(r.get("start_date")) or ""
        if st < cut or st > L.today or (num(r.get("amount_usd")) or 0) < 1e6:
            continue
        if str(r.get("psc") or "").startswith(("J", "K", "R", "U", "69")):  # repair, services, training: not production
            continue
        L.add("vl", "trigger", "usaspending_contract_end_dates", r.get("name"),
              "New federal aerospace production contract", money(r.get("amount_usd")), num(r.get("amount_usd")), st,
              "Contract started: %s" % (r.get("psc_desc") or r.get("naics_desc") or "").capitalize(),
              r.get("city"), r.get("state"), key=r.get("award_key"))


def end_dates(L, co, naics_prefixes, why_fmt):
    """Federal prime contracts whose period of performance ends ahead: the buying office is the organisation."""
    for r in stage("usaspending_contract_end_dates", "contracts"):
        n = str(g(r, "naics") or "")
        end = iso(g(r, "pop_end_date"))
        if (naics_prefixes and not n.startswith(naics_prefixes)) or not end or end < L.today:
            continue
        buyer = " · ".join(x for x in (g(r, "agency"), g(r, "sub_agency")) if x)
        L.add(co, "trigger", "usaspending_contract_end_dates", buyer,
              why_fmt.format(holder=g(r, "name") or "a contractor"), money(g(r, "amount_usd")), num(g(r, "amount_usd")),
              end, "Contract period ends (possible recompete): %s" % (g(r, "psc_desc", "naics_desc") or "").capitalize(),
              g(r, "city"), g(r, "state"), key=g(r, "award_key"), org=True)


# Which company a federal notice fits, by product/service code (PSC) and NAICS. Disjoint by design, so the same notice
# shows for two companies only when its codes truly fit both (e.g. a plating repair of an aircraft accessory).
AA_PSC = ("16", "29", "48", "6610", "6615", "6620", "J015", "J016", "J028", "J029", "J048", "J066")   # accessories, engine
PV_PSC = ("1560", "2840", "47", "53", "3020", "3040")                       # structures, machined parts, fittings, hardware
TR_PSC = ("A", "R4", "R7", "D3", "58", "59", "70", "7")                     # R&D, engineering/IT services, electronics
SK_PSC = ("49", "23")                                                       # fuel servicing equipment, refuel trucks
# finishing work only: "PLATE" alone is a part (nut plate, retaining plate), so it does not count
PLATING = re.compile(r"\bPLATING\b|\bPLATED\b|ANODIZ|PASSIVAT|CADMIUM|CHROME PLAT|ELECTROLESS|CONVERSION COAT|"
                     r"PAINT(ING)? STRIP|METAL FINISH|SURFACE (TREAT|FINISH)", re.I)
REFUEL = re.compile(r"REFUEL|INTO.?PLANE|HYDRANT|FUEL(ING)? (TRUCK|SERVIC|SYSTEM)|R-?11\b|TANK TRUCK", re.I)


def notice_fit(r):
    psc, naics, title = str(r.get("psc") or ""), str(r.get("naics") or ""), str(r.get("title") or "")
    fit = set()
    if psc.startswith(AA_PSC):
        fit.add("aa")
    if psc.startswith(PV_PSC) or (naics.startswith(("332710", "332721", "332722")) and not psc.startswith("J")):
        fit.add("pv")
    if (psc.startswith(TR_PSC) or naics.startswith(("5413", "5415", "5417"))) and not fit:
        fit.add("tr")
    if naics.startswith("33281") or PLATING.search(title):
        fit.add("vl")
    if REFUEL.search(title) or (psc.startswith(SK_PSC) and r.get("segment_hint") == "fuel"):
        fit.add("sk")
    return fit


SAM_WHY = {"aa": "Federal buyer of aircraft accessories, engine accessories or their repair",
           "pv": "Federal buyer of machined or structural aircraft parts and hardware",
           "tr": "Federal buyer of engineering, R&D, IT or electronics",
           "vl": "Federal buyer of plating, coating or finishing work",
           "sk": "Federal buyer of refuelers, fuel servicing equipment or fueling services"}


def sam_notices(L):
    """Open SAM.gov notices, each routed to the companies whose products its codes fit (notice_fit)."""
    for r in stage("sam_opps_notice_types", "notices"):
        nt = g(r, "notice_type") or "Notice"
        if nt == "Award Notice" or r.get("active") is False:
            continue
        # open notices only: a response deadline still ahead, or (no deadline) posted in the last 90 days
        dl, posted = iso(g(r, "response_deadline_date")), iso(g(r, "posted_date")) or ""
        if dl and dl < L.today:
            continue
        if not dl and posted < (dt.date.fromisoformat(L.today) - dt.timedelta(days=90)).isoformat():
            continue
        buyer = " · ".join(x for x in (g(r, "sub_tier", "department"), g(r, "office")) if x)
        for co in sorted(notice_fit(r)):
            L.count_fit[co] += 1
            L.add(co, "trigger", "sam_opps_notice_types", buyer, SAM_WHY[co], None, None,  # buyer is a federal office
                  dl or posted, "%s%s: %s" % (nt, " (responses due)" if dl else " (posted)", (g(r, "title") or "")[:120]),
                  g(r, "place_city", "pop_city"), g(r, "place_state", "pop_state"),
                  key="%s|%s" % (buyer, g(r, "title")), org=True)


GEN_SIZE = {"LQG": (3, "Large-quantity hazardous-waste generator"), "SQG": (2, "Small-quantity hazardous-waste generator"),
            "VSQG": (1, "Very-small-quantity hazardous-waste generator")}


def plants(company_re):
    """Active portfolio plants from the EPA portfolio_sites table: [(lat, lon, label)] one per city."""
    out, seen = [], set()
    for r in stage("epa_echo_facilities", "portfolio_sites"):
        if not re.search(company_re, str(r.get("company") or ""), re.I) or r.get("active") is False:
            continue
        la, lo = num(r.get("lat")), num(r.get("lon"))
        city = "%s, %s" % (str(r.get("city") or "").title(), r.get("state") or "")
        if la is None or lo is None or city in seen:
            continue
        seen.add(city)
        out.append((la, lo, city))
    return out


def near_plants(L, co, company_label, naics_prefixes, why, centres):
    """Facilities in EPA ECHO whose NAICS list fits, within DRIVE_MILES of a plant. The size signal is what EPA records
    show about the plant's scale (RCRA generator class, TRI reporting, major-source status); distance goes in why."""
    gens = {r["handler_id"]: r.get("generator_size") for r in stage("epa_rcra_generators", "handlers") if r.get("handler_id")}
    for r in stage("epa_echo_facilities", "facilities"):
        codes = [str(c) for c in (r.get("naics_list") or [r.get("naics")]) if c]
        if not any(c.startswith(naics_prefixes) for c in codes) or r.get("active") is False:
            continue
        la, lo = num(r.get("lat")), num(r.get("lon"))
        if la is None or lo is None or not centres:
            continue
        d, plant = min((miles((la, lo), (c[0], c[1])), c[2]) for c in centres)
        if d > DRIVE_MILES:
            continue
        rank, bits = 0, []
        g_ = max((gens.get(h) for h in (r.get("rcra_ids") or []) if gens.get(h) in GEN_SIZE),
                 key=lambda x: GEN_SIZE[x][0], default=None)
        if g_:
            rank += GEN_SIZE[g_][0]
            bits.append(GEN_SIZE[g_][1])
        if r.get("tri_ids") or r.get("tri_reporter"):
            rank += 1
            bits.append("reports to TRI")
        if r.get("major_flag"):
            rank += 1
            bits.append("major air or water source")
        dist = "under 1 mile" if d < 1 else "%d mile%s" % (round(d), "" if round(d) == 1 else "s")
        L.add(co, "account", "epa_echo_facilities", r.get("name"), "%s, %s from %s (%s)" % (why, dist, company_label, plant),
              ("; ".join(bits)[:1].upper() + "; ".join(bits)[1:]) if bits else None, None, None, None, r.get("city"), r.get("state"),
              key=r.get("registry_id"), sort=(rank, -d),
              # TRI reporting applies only to plants with 10 or more full-time employees: an organisation signal
              org=bool(r.get("tri_ids") or r.get("tri_reporter")) or None)


def recipes(L):
    sam_notices(L)
    # Aero Accessories: operators adding aircraft (accounts); ADs, repair/parts notices, SDR part makers (triggers)
    # Operators adding crewed turbine aircraft (jets, turboprops, turbine helicopters): Aero Accessories repairs their
    # accessories. The registry files drones under rotorcraft, so helicopters count only when the model is a crewed
    # turbine type; trust and bank registrants hold title for others and are left out.
    heli = re.compile(r"\bBELL\b|AIRBUS HELICOPTERS|EUROCOPTER|SIKORSKY|AGUSTA|LEONARDO|\bMD HELICOPTERS|\bHUGHES 369|"
                      r"KAMAN|BOEING .*(CH-47|AH-64)", re.I)
    for r in stage("faa_registry_changes", "adds"):
        if re.search(r"\bTRUSTEE|\bTRUST\b|\bBANK\b", str(r.get("name")), re.I):
            continue
        fixed = int(num(r.get("jets_added_12m")) or 0) + int(num(r.get("turboprops_added_12m")) or 0)
        rotor = sum(int(n) for model, n in re.findall(r"([^;]+?)\s*\((\d+)\)", str(r.get("models_added") or ""))
                    if heli.search(model))
        turb = fixed + min(rotor, int(num(r.get("rotorcraft_added_12m")) or 0))
        if not turb:
            continue
        L.add("aa", "account", "faa_registry_changes", r.get("name"),
              "Added crewed turbine aircraft in the last 12 months (certificates include 7-year renewals)",
              "%d turbine aircraft added, %s on the registry" % (turb, r.get("fleet_now") or "?"), turb,
              r.get("latest_added_date"), "Latest aircraft certificate", r.get("city"), r.get("state"))
    for r in stage("fedreg_airworthiness_directives", "ads"):
        L.add("aa", "trigger", "fedreg_airworthiness_directives", r.get("name"),
              "New airworthiness directive on its %s: inspection and repair work for operators" % (r.get("product") or "products").lower(), None, None,
              g(r, "effective_date", "publication_date"), "AD effective", key=r.get("document_number"), org=True)
    # Precise: primes paying machine shops; aerospace makers; recompetes; parts notices
    subaward_primes(L, "pv", ("336411", "336412", "336413", "336414", "336415", "332710", "3329"),
                    "Buys machined and sheet-metal aerospace parts from suppliers on federal work")
    end_dates(L, "pv", ("3364", "3329", "3327"), "Prime contract held by {holder} reaches its end date")
    # Valence: aerospace makers and machine shops near its plants (platers left out: they compete)
    near_plants(L, "vl", "Valence", ("3364", "332710"), "Aerospace maker or machine shop", plants(r"VALENCE"))
    subaward_platers(L)
    new_production(L)
    # Trident: prime teams, recompetes, sources sought/RFI, SBIR topics
    subaward_primes(L, "tr", ("5413", "5415", "5417", "3345", "3364"),
                    "Runs defense or aerospace subcontract teams on federal work")
    end_dates(L, "tr", ("5413", "5417", "3364", "3345"), "Prime contract held by {holder} reaches its end date")
    for r in stage("dod_sbir_topics", "topics"):
        L.add("tr", "trigger", "dod_sbir_topics", "DoD %s" % (r.get("component") or ""),
              "SBIR/STTR topic: %s" % (r.get("title") or "")[:100], None, None, g(r, "close_date"), "Topic closes")
    # SkyMark + Rampmaster: into-plane fuelers by airport, fuel-farm grants, refueler buyers, fuel notices
    for r in stage("dla_into_plane", "contracts"):
        who = g(r, "operator", "name")
        L.add("sk", "account", "dla_into_plane", who, "Into-plane fueler at %s" % (g(r, "icao") or "an airport"),
              ("%s gal estimated on contract" % format(int(num(r.get("gallons")) or 0), ",")) if num(r.get("gallons")) else None,
              num(r.get("gallons")), g(r, "end_date"), "DLA into-plane contract period ends", r.get("city"),
              r.get("state"), key="%s|%s" % (who, g(r, "icao")))
    for r in stage("faa_aip_grants_fy2026", "grants"):
        if not r.get("fuel_farm"):
            continue
        L.add("sk", "trigger", "faa_aip_grants_fy2026", r.get("name"), "Airport grant for fuel-farm work",
              money(r.get("amount_usd")), num(r.get("amount_usd")), g(r, "grant_date") or as_of("faa_aip_grants_fy2026"),
              "AIP grant (FY2026)", r.get("city"), r.get("state"))
    for r in stage("usaspending_refueler_awards", "awards") or stage("usaspending_refueler_awards", "contracts"):
        L.add("sk", "trigger", "usaspending_refueler_awards", g(r, "agency", "sub_agency"),
              "Federal buyer of refuelers or fuel equipment", money(r.get("amount_usd")), num(r.get("amount_usd")),
              g(r, "pop_end_date", "start_date"), "Refueler or fuel-equipment contract", r.get("city"), r.get("state"))
    # Arrive: shippers (meat/poultry plants, manufacturing plants weighted to Texas and border states); FTZ and JETI
    border = {"TX", "NM", "AZ", "CA"}
    for r in stage("usda_fsis_establishments", "establishments"):
        L.add("ar", "account", "usda_fsis_establishments", r.get("name"), "Meat, poultry or egg plant (shipper)",
              r.get("size"), 2 if r.get("state") in border else 1, None, None, r.get("city"), r.get("state"))
    for r in stage("epa_tri_facilities", "facilities"):
        if r.get("state") in border:
            L.add("ar", "account", "epa_tri_facilities", r.get("name"), "Manufacturing plant in a border-lane state",
                  None, None, None, None, r.get("city"), r.get("state"))
    for r in stage("fedreg_ftz_notices", "notices"):
        if r.get("negative"):
            continue
        L.add("ar", "trigger", "fedreg_ftz_notices", r.get("name"), "Foreign-trade zone production or subzone notice",
              None, None, g(r, "publication_date"), (r.get("activity") or "FTZ notice")[:100], r.get("city"), r.get("state"))
    for r in stage("texas_jeti_agreements", "agreements"):
        L.add("ar", "trigger", "texas_jeti_agreements", r.get("name"), "Texas JETI incentive agreement (new project)",
              money(g(r, "investment_usd")), num(g(r, "investment_usd")), as_of("texas_jeti_agreements"),
              "Listed as a current agreement", r.get("city"), r.get("state") or "TX")
    # Arrive: newly authorised for-hire carriers (capacity to onboard), newest 600 grants in the last 90 days
    cut = (dt.date.fromisoformat(L.today) - dt.timedelta(days=90)).isoformat()
    new = [r for r in stage("fmcsa_authority_history", "events") if r.get("action") == "granted" and r.get("name")
           and r.get("for_hire_freight_carrier") and (iso(r.get("action_date")) or "") >= cut]
    new.sort(key=lambda r: r.get("action_date") or "", reverse=True)
    for r in new[:600]:
        pu = int(num(r.get("power_units")) or 0)
        L.add("ar", "trigger", "fmcsa_authority_history", r.get("name"), "Newly authorised for-hire carrier (capacity)",
              ("%d power unit%s" % (pu, "" if pu == 1 else "s")) if pu else None, pu, r.get("action_date"),
              "Operating authority granted", r.get("city"), r.get("state"), key=str(r.get("dot_number")),
              individual=r.get("individual"))
    # Trident: US satellite operators (GCAT), sized by objects launched in five years
    for r in stage("gcat_satcat", "operators"):
        n = int(num(r.get("objects_5y")) or 0)
        if not n:
            continue
        L.add("tr", "account", "gcat_satcat", r.get("name"), "Operates US spacecraft launched since 2021",
              "%d objects launched in 5 years" % n, n, r.get("latest_launch_date"), "Latest launch")
    # Rock-It (fine art only): museums with revenue above $10M; State Department loan-exhibition notices
    for r in stage("irs_eo_museums", "orgs"):
        L.add("rk", "account", "irs_eo_museums", r.get("name"), "Museum (fine art and collections)",
              "%s revenue" % money(r.get("revenue_usd")), num(r.get("revenue_usd")), None, None, r.get("city"), r.get("state"))
    for r in stage("fedreg_cso_exhibitions", "notices"):
        L.add("rk", "trigger", "fedreg_cso_exhibitions", r.get("name") or r.get("venue"),
              "Imported loan exhibition: %s" % (r.get("exhibition") or r.get("title") or "")[:90], None, None,
              g(r, "open_date", "publication_date"), "Exhibition notice (State Department)", r.get("city"), r.get("state"))


# ---------------------------------------------------------------------------------------------------- output
WEB_COLS = ["name", "individual", "kind", "why", "size", "trigger_date", "trigger", "city", "state", "source", "as_of"]


def dedupe(rows):
    best = {}
    for r in rows:
        k = (r["kind"], r["key"], r["trigger_date"] or "")
        if k not in best or r["_sort"] > best[k]["_sort"]:
            best[k] = r
    return list(best.values())


def order(rows, today):
    acc = sorted((r for r in rows if r["kind"] == "account"), key=lambda r: r["_sort"], reverse=True)[:MAX_ROWS]
    up = sorted((r for r in rows if r["kind"] == "trigger" and (r["trigger_date"] or "") >= today), key=lambda r: r["trigger_date"])
    year_ago = (dt.date.fromisoformat(today) - dt.timedelta(days=365)).isoformat()
    past = sorted((r for r in rows if r["kind"] == "trigger" and year_ago <= (r["trigger_date"] or "") < today),
                  key=lambda r: r["trigger_date"] or "", reverse=True)
    return acc, (up + past)[:MAX_ROWS]


def diligence(today):
    """data/public/web/diligence_records.json: public compliance and case records matched to acquisition targets, for
    the firm-only Diligence records view. Reads the flagged tables (names ending _diligence) and the local acq_targets
    table that score.py writes, so run it after score.py. Matching is by normalised name and state to one target only.
    These rows never feed a lead list or page copy."""
    import sqlite3
    import resolve
    conn = sqlite3.connect(build_db.DB_PATH)
    keyed = collections.defaultdict(set)
    names = {}
    for eid, name, state in conn.execute("SELECT DISTINCT entity_id, name, state FROM acq_targets WHERE dup_of IS NULL"):
        k = resolve.nm(name)
        if k and state:
            keyed["%s|%s" % (k, state)].add(eid)
            names[eid] = name

    def one(name, state):
        s_ = keyed.get("%s|%s" % (resolve.nm(name), state)) if name and state else None
        return next(iter(s_)) if s_ and len(s_) == 1 else None
    out, counts = [], collections.Counter()
    # EPA ECHO compliance history (facility rows that show any inspection, action, penalty or noncompliance)
    fac = {r["registry_id"]: r for r in stage("epa_echo_facilities", "facilities")}
    for r in stage("epa_echo_facilities", "facilities_diligence"):
        insp, inf, frm = (int(num(r.get(k)) or 0) for k in ("inspection_count", "informal_action_count", "formal_action_count"))
        pen, ncq = num(r.get("total_penalties_usd")) or 0, int(num(r.get("quarters_with_noncompliance")) or 0)
        if not (insp or inf or frm or pen or ncq):
            continue
        counts["epa_rows_with_history"] += 1
        e = one(r.get("name"), r.get("state"))
        if not e:
            continue
        counts["epa_matched"] += 1
        bits = [insp and "%d inspection%s" % (insp, "" if insp == 1 else "s"),
                inf and "%d informal action%s" % (inf, "" if inf == 1 else "s"),
                frm and "%d formal action%s" % (frm, "" if frm == 1 else "s"),
                pen and "%s in penalties" % money(pen),
                ncq and "noncompliant in %d of the last 12 quarters" % ncq]
        last = max([iso(r.get(k)) or "" for k in ("last_inspection_date", "last_informal_action_date",
                                                   "last_formal_action_date", "last_penalty_date")])
        f = fac.get(r.get("registry_id")) or {}
        out.append({"target": names[e], "entity_id": e, "record": "EPA compliance history",
                    "detail": "; ".join(b for b in bits if b) + (" (%s)" % f.get("city").title() if f.get("city") else ""),
                    "last_date": last or None, "match": "facility name and state", "source": title("epa_echo_facilities"),
                    "as_of": as_of("epa_echo_facilities")})
    # FAA enforcement cases closed each quarter (company respondents only)
    by_name = collections.defaultdict(set)
    for k, ids in keyed.items():
        by_name[k.split("|")[0]] |= ids
    for r in stage("faa_quarterly_enforcement", "cases_diligence"):
        ids = by_name.get(resolve.nm(r.get("name")))
        e = next(iter(ids)) if ids and len(ids) == 1 else None
        counts["faa_rows"] += 1
        if not e:
            continue
        counts["faa_matched"] += 1
        out.append({"target": names[e], "entity_id": e, "record": "FAA enforcement case",
                    "detail": "; ".join(str(x) for x in (r.get("entity_type_label"), (r.get("action") or "").capitalize(),
                                                         money(r.get("sanction_amount_usd"))) if x),
                    "last_date": iso(r.get("known_date") or r.get("quarter_end_date")), "match": "name (one target only)",
                    "source": title("faa_quarterly_enforcement"), "as_of": as_of("faa_quarterly_enforcement")})
    out.sort(key=lambda r: (r["target"], r["last_date"] or ""))
    cols = ["target", "record", "detail", "last_date", "match", "source", "as_of"]
    asofs = [r["as_of"] for r in out if r["as_of"]]
    web = {"dataset": "leads", "title": "Diligence records matched to acquisition targets", "source_url": "",
           "retrieved": today, "source_as_of": max(asofs) if asofs else None,
           "note": "Public compliance and case records (EPA ECHO compliance history; FAA quarterly enforcement cases) "
                   "matched to acquisition targets by name and state, one target per record. For diligence only; "
                   "not used in scores, lead lists or page copy. A match is a lead to check, not a finding.",
           "cols": cols, "rows": [[r.get(c) for c in cols] for r in out]}
    with open(os.path.join(WEB, "diligence_records.json"), "w", encoding="utf-8") as f:
        json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
    print(json.dumps({"diligence": dict(counts), "rows": len(out), "targets": len({r["entity_id"] for r in out})}))


def selftest():
    """Sibling exclusion, the individual flag, dedupe and ordering, on made-up rows."""
    L = Leads("2026-12-09")
    for n in ("Valence Surface Technologies LLC", "SkyMark Refuelers", "Rampmaster Inc", "Precise Aerospace & Defense",
              "Rock-It Cargo USA", "Pilot Freight Services"):
        L.add("sk", "account", "dla_into_plane", n, "x")
    L.add("sk", "account", "dla_into_plane", "Precise Aerospace Inc", "x")   # an unrelated company: kept
    assert [r["name"] for r in L.rows["sk"]] == ["Precise Aerospace Inc"] and L.dropped["portfolio_sibling"] == 6, L.dropped
    L.rows["sk"].clear()
    L.add("sk", "account", "dla_into_plane", "Example Aviation Services LLC", "x", size_value=5)
    L.add("sk", "account", "dla_into_plane", "JOHN GARCIA", "x", size_value=9)
    L.add("sk", "trigger", "sam_opps_notice_types", "DEPT OF THE NAVY · NAVSUP", "x", trigger_date="2027-01-05", org=True, key="a")
    L.add("sk", "trigger", "sam_opps_notice_types", "DEPT OF THE NAVY · NAVSUP", "x", trigger_date="2026-12-20", org=True, key="b")
    L.add("sk", "trigger", "sam_opps_notice_types", "DEPT OF THE NAVY · NAVSUP", "x", trigger_date="2026-01-01", org=True, key="c")
    flags = {r["name"]: r["individual"] for r in L.rows["sk"]}
    assert flags["JOHN GARCIA"] == 1 and flags["Example Aviation Services LLC"] == 0 and flags["DEPT OF THE NAVY · NAVSUP"] == 0, flags
    acc, trg = order(dedupe(L.rows["sk"]), "2026-12-09")
    assert [r["name"] for r in acc] == ["JOHN GARCIA", "Example Aviation Services LLC"]
    assert [r["trigger_date"] for r in trg] == ["2026-12-20", "2027-01-05", "2026-01-01"], trg
    print("build_leads selftest: ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--today", default=dt.date.today().isoformat())
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--diligence", action="store_true", help="write diligence_records.json (run after score.py)")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.diligence:
        return diligence(a.today)
    L = Leads(a.today)
    recipes(L)
    os.makedirs(os.path.join(STAGE, "leads"), exist_ok=True)
    out_acc, out_trg, report = [], [], {}
    newest = []
    for co in COMPANIES:
        acc, trg = order(dedupe(L.rows[co]), a.today)
        out_acc += acc
        out_trg += trg
        rows = acc + trg
        srcs = sorted({r["source_dataset"] for r in rows})
        asofs = [r["as_of"] for r in rows if r["as_of"]]
        newest += asofs
        note = ("Accounts are organisations that could buy from %s, sized where the record allows; triggers are dated "
                "public events. Sources: %s. Public records only: a lead is not a customer, and no contact people are "
                "listed. Rows are snapshots as of each source's date, rebuilt when the sources are refreshed."
                % (COMPANIES[co], "; ".join(title(s) for s in srcs) or "none yet"))
        if co == "rk":
            note = "Fine art only: museums and imported loan exhibitions. " + note
        web = {"dataset": "leads", "title": "Buyer leads: %s" % COMPANIES[co], "source_url": "",
               "retrieved": a.today, "source_as_of": max(asofs) if asofs else None, "note": note,
               "cols": WEB_COLS, "rows": [[r.get(c) for c in WEB_COLS] for r in rows]}
        with open(os.path.join(WEB, "leads_%s.json" % co), "w", encoding="utf-8") as f:
            json.dump(web, f, ensure_ascii=False, separators=(",", ":"))
        report[co] = {"accounts": len(acc), "triggers": len(trg), "dated_triggers": sum(1 for r in trg if r["trigger_date"]),
                      "examples": [r["name"] for r in acc[:3]], "sources": srcs}
    for tbl, rows in (("accounts", out_acc), ("triggers", out_trg)):
        with gzip.open(os.path.join(STAGE, "leads", tbl + ".jsonl.gz"), "wt", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps({k: v for k, v in r.items() if k not in ("key", "_sort")}, ensure_ascii=False) + "\n")
    fields = {c: c for c in ["portco", "kind", "name", "individual", "why", "size", "size_value", "trigger_date", "trigger", "city",
                             "state", "source", "source_dataset", "as_of"]}
    pv = {"dataset": "leads", "title": "Buyer leads for the portfolio companies (built from the public records listed)",
          "publisher": "ATL public-data layer (derived)", "source_url": "", "licence": "Derived from public records; see each source.",
          "refresh": "Rebuilt by build_leads.py after the source fetchers run.",
          "source_as_of": max(newest) if newest else None,
          "sources": [{"url": "", "source_as_of": max(newest) if newest else None}],
          "tables": {"accounts": {"rows_kept": len(out_acc), "fields": fields},
                     "triggers": {"rows_kept": len(out_trg), "fields": fields}},
          "gaps": ["Derived: each row's own source and as-of date are in the row. Accounts are public records of "
                   "organisations that could buy; they are not customers and no relationship is implied.",
                   "No contact people. Enrich organisation names in a contact tool.",
                   "Portfolio companies and their known add-ons are excluded from every list.",
                   "Includes sole proprietors and individual registrants as published, flagged individual=1."],
          "person_rule": "No row is dropped for its name. Names that read as a person (sole proprietors trading under "
                         "their own name) are kept as published and flagged individual=1; lead rows carry no street, "
                         "phone or contact person.",
          "dropped": dict(L.dropped), "flagged_individual": L.flagged[1], "report": report, "script": "data/public/fetch/build_leads.py"}
    with open(os.path.join(PROV, "leads.json"), "w", encoding="utf-8") as f:
        json.dump(pv, f, ensure_ascii=False, indent=1)
    print(json.dumps({"report": report, "dropped": dict(L.dropped), "flagged_individual": L.flagged[1]}, indent=1))


if __name__ == "__main__":
    main()

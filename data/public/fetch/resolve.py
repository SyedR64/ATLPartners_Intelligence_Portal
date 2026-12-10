#!/usr/bin/env python3
"""Entity resolution for the ATL public-data layer: one row per business in `entities`, every source record that joins
it (and every candidate that does NOT) in `links`, and per-pair statistics in `match_stats`.

Run:  python3 data/public/fetch/resolve.py [--rebuild]      (python3.9, standard library only, re-runnable)
Then: python3 data/public/fetch/score.py, then python3 data/public/fetch/build_db.py publish.

Input: the local database <cache>/stage/atl_public.sqlite (loaded first from the stage files by
build_db.load_stage). Output tables in the same database: entities, links, match_stats, _resolve_meta.

Records
  * core records (each can found an entity): FAA Part 145 repair stations (US), FMCSA carriers and brokers, SAM
    entities, USAspending recipients, FAA registry owners (not government), SBA borrower groups.
  * attach records (join an entity but never found one): GLEIF LEI records and state business registrations.
  * child records follow their parent and are listed in the LOCAL links table only: aircraft -> FAA owner group
    (name key + state), awards -> USAspending recipient (UEI, else recipient hash), loans -> SBA borrower (borrower_id).
  * Persons are read like any other record (owner decision, 2026-12-09: registrant records are published as the
    publisher releases them). A record any source marks as a person, individual or sole proprietor (FAA repair-station
    is_person_calc, FMCSA individual_flag, SAM sole_proprietor / structure 2J / is_person, USAspending is_person or
    sole-proprietorship business type, SBA business_type INDIVIDUAL or is_person_name, GLEIF SOLE_PROPRIETOR, FAA
    individual registrant), any core or registry record whose name reads as a person's name under the shared
    person-name screen in sam_fpds_entities.py (no business word; a middle initial or common given names), is written
    'LAST, FIRST' or joins two people's names with & or AND, and a record whose plain name (two to four words, no legal
    form, no business word) equals, in the same state, the name of a row a source flags as a person, carries that
    basis. It joins and founds entities as usual. An entity gets individual = 1 (individual_basis says why) when every
    record merged into it reads as a person, else 0. Rows that read as or belong to a person (their awards, loans,
    aircraft) are listed in the local table _person_rows, which build_db.py publish uses only to set the published
    individual column; nothing is left out because of it.

Merging (union-find; an entity is a connected group of merged records)
  * Only links of confidence >= 0.9 merge, and only on:
      - a shared hard identifier: UEI, CAGE, USDOT number, MC docket, FAA certificate, LEI, state entity id (GLEIF
        registration-authority id = state registry id) at 1.0 (a shared DUNS is not on this list: it is a
        candidate link at 0.85, evidence 'review: same DUNS', and two different DUNS still block a merge);
      - the exact normalised name + ZIP5 (0.9), or exact normalised name + city + state (0.9), and in both cases the
        same legal-form class when both records state one. Names are normalised (ASCII, upper case, & -> AND,
        punctuation out, leading THE and trailing legal forms out) but the legal form is kept as a separate class and
        must agree. The classes are LLC, CORP (Inc, Corp, Co), LP (partnerships) and LTD (a foreign or 'limited'
        company: names ending LTD, LIMITED, CO LTD, PLC, GMBH, SA, BV, AG, PTY LTD and the like), so 'X LTD' and
        'X INC' or 'X LLC' never merge on name. The form a name states always wins. When the name states none, the
        source's own form field is a hint: FAA registrant type, FMCSA business_org (Corporation means corporation, LLC
        or Ltd; Partnership means partnership, LLC or Ltd), SBA business type (same), GLEIF legal form (and a
        non-US GLEIF jurisdiction means LTD), and the state registry entity type.
  * A state registry record joined only by the GLEIF registration-authority id (method stateid) is a 0.75
    candidate, not a merge, when the registry record is inactive (dissolved, forfeited, withdrawn, merged,
    converted out ...) or when its entity type (LLC, corporation, partnership) contradicts the GLEIF legal form.
  * Never merged: two groups that carry different values of the same hard identifier type (UEI, USDOT, FAA
    certificate, LEI, DUNS, or two registry records of one state). Such a link is kept as a candidate (merged=0,
    confidence 0.6, evidence 'conflict: ...'). DUNS that FMCSA stored as numbers lost their leading zeros: 7 and 8
    digit values are padded to 9; shorter values are not used and are counted. When SAM, USAspending or GLEIF
    parent data says one owns the other the two stay separate entities and the child gets parent_entity_id.
  * Place evidence for a GLEIF record is its headquarters address only. Its legal address is often a registered
    agent's office (Wilmington or Dover DE ...) and is never used for a name join; a GLEIF record with no US
    headquarters address joins by identifier only.
  * Legal suffix: besides the form class, each name's suffix words are kept (INC, CORP, CO, LLC, LTD ..., with
    INCORPORATED = INC, CORPORATION = CORP, COMPANY = CO, LIMITED = LTD, L.L.C. = LC = LLC). No name join (name +
    ZIP5, name + city + state, or the headquarters rule below) merges two records whose names both state a suffix
    and the suffixes differ, even at the same ZIP5 or street: 'X INC' vs 'X CORP' or 'X COMPANY' can be a parent
    and its subsidiary, or two corporations. Such a pair is a 0.75 candidate ('review: legal suffixes differ ...').
    A name that states no suffix may still join. A GLEIF record joins a SAM or USAspending registration on city +
    state only when the whole name, suffix included, is identical (or a ZIP5 or street is shared). When one record
    matches several groups, those whose record carries the same suffix are preferred and the suffix-blind ones are
    left as candidates ('review: another record matches with the same legal suffix'); among same-suffix matches
    that cannot both be joined, the one with the same ZIP5 and street wins ('review: another record matches with
    the same legal suffix, ZIP5 and street'). A name with no suffix does not bridge: when a group holds a record of
    the same name whose suffix or form differs from the joining record's, that group is left a candidate ('review:
    the group holds a record with this name whose legal suffix or form differs'), and a record with no suffix that
    matches two groups whose names state different suffixes joins neither ('review: matches several groups that
    cannot be merged'). Within a name + ZIP5 (or name + city + state) group, the pairs with
    the same suffix, ZIP5 and street are joined first, so a weaker match met earlier cannot take their place.
  * A name join (0.9) is also refused, and kept as a 0.75 'review: ...' candidate, when:
      - the GLEIF record is registered outside the US (its jurisdiction is not US-..);
      - a state registry record contradicts the company's other records: it is inactive (dissolved, forfeited,
        withdrawn, merged, converted out ...) while the other records are active (an FAA repair station on the
        current list counts as active); or it is inactive and nothing in its own group is flagged active, so only
        a name would link it (SBA borrowers and lapsed GLEIF records carry no active flag); or it is a domestic
        registration in a state that none of the other records names (headquarters address, registry or GLEIF
        jurisdiction state); or it is a domestic registration formed more than two years after the SAM business
        start date;
      - a company-level record (GLEIF LEI, FAA owner group, FMCSA carrier or broker, state registration) would join
        one SAM / USAspending registration of a company that has two or more registrations under the same
        normalised name, and that registration is not flagged as the headquarters (its UEI is the parent UEI of a
        SAM or USAspending record, its own included). The test is waived when the two records have the same full
        name (suffix included), ZIP5 and street and no other registration under the name shares them: that is the
        record's own registration. Otherwise such a record joins the flagged headquarters registration instead when
        that one is in the same state (method name+state+hq, 0.9) and the suffix rules above allow it, unless the
        headquarters registration's full name differs from the record's while a registration with the record's
        full name sits at its ZIP: then neither join is made and both are candidates.
      - the GLEIF record is inactive: its entity status is INACTIVE or its LEI is RETIRED or ANNULLED (the evidence
        says so, and says when GLEIF names a successor record, which is preferred). Such a record still joins on a
        shared identifier.
  * Same-name GLEIF records: when two or more active US GLEIF records with the same full name (legal suffix
    included) have their headquarters in a state of a company's records with that name, only one may join that
    company by name, chosen before the name joins by the evidence, in order: (1) the GLEIF creation date equals the
    company's SAM business start date or the formation date of its domestic, active state registry record; (2) the
    GLEIF legal-jurisdiction state equals that registry record's state (else the SAM registration's state); (3) the
    same street and ZIP5 as a record of the company (then the same ZIP5); (4) registration ISSUED or LAPSED over
    DUPLICATE, RETIRED or ANNULLED; (5) entity ACTIVE over INACTIVE. A record GLEIF names as another competitor's
    successor wins over it first. Each loser is a 0.75 candidate for that company ('review: a same-name record with
    closer evidence was preferred (...)'); when the best are tied on all five, every competitor is a candidate and
    none joins by name.
  * A record that would join two or more groups that cannot be merged with each other joins none of them; it is a
    candidate for each (0.75, 'review: ...'). So is a name match whose legal forms differ (0.75).
  * Candidate links below 0.9 never merge and never feed facts or scores: distinctive name + state (0.75, 'review'),
    trade name (DBA) + ZIP5 (0.6, method dba+zip5, evidence 'review'; 11 of 15 checked were different companies).
  * Each merged record's confidence is the weakest join on its strongest path from the entity's anchor record. Its
    link method and evidence describe the join that attached the record itself (the last edge of that path, e.g.
    stateid with the GLEIF record that carries the registry id); when a weaker join lies further up the path, the
    evidence says so ('the path to the anchor record passes a weaker name+zip5 join (0.90)').

Entity columns for scoring: the identifiers (uei, cage, dot_number, mc_number, faa_cert, lei, state_ids, ids; state_ids
lists only the ids of state registry records merged into the entity, never a GLEIF record's registration-authority id
on its own),
datasets (the sources), min_conf, parent_entity_id / parent_basis, and the raw parent fields: parent_uei and
parent_uei_name (from SAM, else USAspending, when the parent is another UEI), parent_uei_basis, is_hq (1 when the
entity's UEI is named as a parent UEI by any SAM or USAspending record, its own included), gleif_direct_parent_lei
and gleif_ultimate_parent_lei.
"""
import argparse
import collections
import hashlib
import heapq
import json
import os
import re
import sys
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_db  # noqa: E402
from build_db import log, has_table, table_cols  # noqa: E402

try:                                   # shared person-name screen (word lists are counted in memory, nothing stored)
    import sam_fpds_entities as _sam
    person_name_basis = _sam.person_name_basis
    load_given_names = _sam.load_given_names
    BUSINESS_WORDS = set(_sam.BUSINESS_WORDS)
except Exception as _e:                # noqa: BLE001
    log("person-name screen import failed (%s); only source person flags are used" % _e)
    person_name_basis = None
    load_given_names = None
    BUSINESS_WORDS = set()

FAA_AIRCRAFT_STAGE = os.path.join(build_db.STAGE, "faa_registry", "aircraft.jsonl.gz")

PRIORITY = {("sam_fpds_entities", "entities"): 1, ("faa_repair_stations", "stations"): 2,
            ("fmcsa_census", "carriers"): 3, ("fmcsa_census", "brokers"): 4, ("usaspending_awards", "recipients"): 5,
            ("faa_registry", "owners"): 6, ("sba_loans", "borrowers"): 7, ("gleif_lei", "entities"): 8,
            ("state_registries", "entities"): 9}
US_STATES = set("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY "
                "NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR VI GU AS MP".split())
ID_CONF = {"uei": 1.0, "faa_cert": 1.0, "dot": 1.0, "lei": 1.0, "stateid": 1.0, "mc": 1.0, "cage": 1.0, "duns": 0.95}
ID_ORDER = ["uei", "faa_cert", "dot", "lei", "stateid", "mc", "cage"]          # merge rounds; DUNS is candidate-only
CONF_DUNS = 0.85
CONFLICT_TYPES = ("uei", "dot", "faa_cert", "lei", "duns")      # + one registry record per state ("stateid:XX")
CONF_NAME = 0.9
CONF_FORM_DIFF = 0.75
CONF_AMBIGUOUS = 0.75
CONF_NAME_STATE = 0.75
CONF_CONFLICT = 0.6
CONF_DBA = 0.6
CONF_REVIEW = 0.75                 # registry contradiction, foreign GLEIF record, company-level record vs one site
REG_LATE_DAYS = 730                # a domestic registration formed this long after the SAM start is another company
CORP_LEVEL = {("gleif_lei", "entities"), ("faa_registry", "owners"), ("fmcsa_census", "carriers"),
              ("fmcsa_census", "brokers"), ("state_registries", "entities")}
SITE_UEI = {("sam_fpds_entities", "entities"), ("usaspending_awards", "recipients")}
STATE_NAMES = {"ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR", "CALIFORNIA": "CA",
               "COLORADO": "CO", "CONNECTICUT": "CT", "DELAWARE": "DE", "DISTRICT OF COLUMBIA": "DC", "FLORIDA": "FL",
               "GEORGIA": "GA", "HAWAII": "HI", "IDAHO": "ID", "ILLINOIS": "IL", "INDIANA": "IN", "IOWA": "IA",
               "KANSAS": "KS", "KENTUCKY": "KY", "LOUISIANA": "LA", "MAINE": "ME", "MARYLAND": "MD",
               "MASSACHUSETTS": "MA", "MICHIGAN": "MI", "MINNESOTA": "MN", "MISSISSIPPI": "MS", "MISSOURI": "MO",
               "MONTANA": "MT", "NEBRASKA": "NE", "NEVADA": "NV", "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ",
               "NEW MEXICO": "NM", "NEW YORK": "NY", "NORTH CAROLINA": "NC", "NORTH DAKOTA": "ND", "OHIO": "OH",
               "OKLAHOMA": "OK", "OREGON": "OR", "PENNSYLVANIA": "PA", "RHODE ISLAND": "RI", "SOUTH CAROLINA": "SC",
               "SOUTH DAKOTA": "SD", "TENNESSEE": "TN", "TEXAS": "TX", "UTAH": "UT", "VERMONT": "VT",
               "VIRGINIA": "VA", "WASHINGTON": "WA", "WEST VIRGINIA": "WV", "WISCONSIN": "WI", "WYOMING": "WY",
               "PUERTO RICO": "PR"}
# FAA registrant types (owner groups): 2 partnership, 3 corporation, 7 LLC, 8 non-citizen corporation
FAA_TYPE_FORMS = {"2": "LP", "3": "CORP", "7": "LLC", "8": "CORP"}
FAA_TYPE_WORDS = {"PARTNERSHIP": "LP", "CORPORATION": "CORP", "LLC": "LLC", "NON-CITIZEN CORPORATION": "CORP"}
# FMCSA and SBA only offer corporation / partnership: an LLC or a 'Ltd' picks either
ORG_FORMS = {"CORPORATION": frozenset(("CORP", "LLC", "LTD")), "PARTNERSHIP": frozenset(("LP", "LLC", "LTD"))}
# GLEIF registration authorities whose entity ids are the ids in our state registries
RA_STATE = {"RA000628": ("NY", "entity_id"), "RA000599": ("CO", "entity_id"), "RA000600": ("CT", "entity_id"),
            "RA000637": ("TX", "sos_file_number"), "RA000631": ("OR", "entity_id")}
REG_INACTIVE = {"VOLUNTARILY DISSOLVED", "FORFEITED", "DISSOLVED", "ADMINISTRATIVELY DISSOLVED", "WITHDRAWN", "REVOKED",
                "MERGED", "CANCELLED", "REJECTED", "EXPIRED RESERVATION", "CONVERTED", "EXPIRED",
                "JUDICIALLY DISSOLVED", "RENUNCIATED", "RESERVED", "DISSOLVED (TERM EXPIRED)", "F", "W", "D", "C", "X",
                "CONVERTED OUT", "MERGED OUT", "REMOVED", "EFFECTIVENESS PREVENTED", "TERMINATED", "INACTIVE"}
# any other status that says the record has ended (e.g. 'Dissolved - ...', 'Merged Out', 'Converted-Out')
REG_INACTIVE_RE = re.compile(r"DISSOLV|FORFEIT|WITHDRAW|REVOK|CANCEL|MERGED|CONVERTED|EXPIRED|TERMINAT|RENOUNC|"
                             r"RENUNCIAT|INACTIVE|REMOVED")


def reg_inactive(status):
    s = str(status or "").strip().upper()
    return bool(s) and (s in REG_INACTIVE or bool(REG_INACTIVE_RE.search(s)))


# a GLEIF record whose legal entity has ceased (entity status INACTIVE) or whose LEI is retired or annulled joins by
# name only as a candidate, as an inactive state registry record does
GLEIF_ENDED_REG = {"RETIRED", "ANNULLED"}
# registration statuses, best first, for choosing among same-name GLEIF records (ISSUED or LAPSED over DUPLICATE,
# RETIRED or ANNULLED)
GLEIF_REG_RANK = {"ISSUED": 2, "LAPSED": 2, "PENDING_TRANSFER": 1, "PENDING_ARCHIVAL": 1}


def gleif_inactive(entity_status, registration_status):
    e = str(entity_status or "").strip().upper()
    g = str(registration_status or "").strip().upper()
    return e == "INACTIVE" or g in GLEIF_ENDED_REG
REG_FOREIGN_TYPES = {"CF", "CI", "PF", "FPC", "FLLC", "FLP", "FNC", "FO", "FLLLP"}
TYPE_CLASS = {"CL": "LLC", "CI": "LLC", "DLLC": "LLC", "FLLC": "LLC", "LLC": "LLC",
              "CT": "CORP", "CF": "CORP", "DPC": "CORP", "FPC": "CORP", "DPC-PBC": "CORP", "STOCK": "CORP",
              "B CORP": "CORP", "PL": "LP", "PF": "LP", "DLP": "LP", "FLP": "LP", "DLLP": "LP", "DLLLP": "LP",
              "FLLLP": "LP", "LLP": "LP", "LIMITED PARTNERSHIP": "LP"}


# ------------------------------------------------------------------------------------------------ names and keys
LEGAL = {"INC", "INCORPORATED", "LLC", "LC", "CORP", "CORPORATION", "CO", "COMPANY", "LTD", "LIMITED", "LP", "LLP",
         "PLLC", "PC", "PA", "NA", "LLLP", "PLC", "SA", "AG", "GMBH", "BV", "NV", "SRL", "SARL", "ULC", "PTY", "LTDA"}
COMMA_NAME = re.compile(r"^[A-Z][A-Z'\-]+, ?[A-Z][A-Z'\-]+(?: [A-Z][A-Z'\-]*\.?)?$")
DBA_SPLIT = re.compile(r"\s+(?:D\s*/?\s*B\s*/?\s*A|DBA|F\s*/?\s*K\s*/?\s*A|A\s*/?\s*K\s*/?\s*A|T\s*/\s*A)\s+", re.I)


def _ascii_upper(s):
    return unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().upper()


def _tokens(s):
    s = _ascii_upper(s).replace("&", " AND ").replace("'", "")
    s = re.sub(r"[^A-Z0-9]+", " ", s).strip()
    for a, b in ((r"\bL L C\b", "LLC"), (r"\bL L L P\b", "LLLP"), (r"\bL L P\b", "LLP"), (r"\bL P\b", "LP"),
                 (r"\bP C\b", "PC"), (r"\bP L L C\b", "PLLC"), (r"\bN A\b", "NA"), (r"\bI N C\b", "INC"),
                 (r"\bL C\b", "LC")):
        s = re.sub(a, b, s)
    return s.split()


def nm(name):
    """Normalised matching name: ASCII, upper case, & -> AND, punctuation out, leading THE and trailing legal forms out."""
    if not name:
        return None
    toks = _tokens(name)
    if len(toks) > 1 and toks[0] == "THE":
        toks = toks[1:]
    while len(toks) > 1 and (toks[-1] in LEGAL or (len(toks[-1]) >= 4 and ("CORPORATION".startswith(toks[-1]) or
                                                                           "INCORPORATED".startswith(toks[-1])))):
        toks.pop()
    return " ".join(toks) or None


SFX_CANON = {"INCORPORATED": "INC", "CORPORATION": "CORP", "COMPANY": "CO", "LIMITED": "LTD", "LC": "LLC"}


def suffix_of(name):
    """The legal-suffix words nm() strips from a name, in canonical spelling (INC, CORP, CO, LLC, LTD ...): 'PERATON
    CORP.' -> ('CORP',), 'MATRIX SERVICE COMPANY' -> ('CO',), 'X CO INC' -> ('CO', 'INC'); () when the name has none.
    nm(name) plus suffix_of(name) is the whole normalised name."""
    if not name:
        return ()
    toks = _tokens(DBA_SPLIT.split(str(name))[0])
    if len(toks) > 1 and toks[0] == "THE":
        toks = toks[1:]
    out = []
    while len(toks) > 1 and (toks[-1] in LEGAL or (len(toks[-1]) >= 4 and ("CORPORATION".startswith(toks[-1]) or
                                                                           "INCORPORATED".startswith(toks[-1])))):
        t = toks.pop()
        if t not in LEGAL:
            t = "CORPORATION" if "CORPORATION".startswith(t) else "INCORPORATED"
        out.append(SFX_CANON.get(t, t))
    return tuple(reversed(out))


def suffix_quality(a, b):
    """'same' (identical legal suffix, or both names state none), 'unstated' (one name states none) or 'differs'."""
    if a == b:
        return "same"
    if not a or not b:
        return "unstated"
    return "differs"


DIRECTIONS = {"N", "S", "E", "W", "NE", "NW", "SE", "SW", "NORTH", "SOUTH", "EAST", "WEST", "NORTHEAST", "NORTHWEST",
              "SOUTHEAST", "SOUTHWEST"}


def street_key(street):
    """(house number, first street-name word) of a street line, for street agreement: '1875 Explorer Street, 2nd
    Floor' and '1875 EXPLORER ST 2ND FLOOR' both give ('1875', 'EXPLORER'). None when there is no house number."""
    if not street:
        return None
    toks = _tokens(street)
    if len(toks) < 2 or not re.match(r"^\d+[A-Z]?$", toks[0]):
        return None
    rest = [t for t in toks[1:] if t not in DIRECTIONS]
    if not rest:
        return None
    return re.sub(r"\D", "", toks[0]), rest[0]


LLC_TAIL =re.compile(r"(?:\bLIMITED LIABILITY COMPANY|\bLIMITED LIABILITY CO|\bLLC|\bPLLC|\bLC)$")
LP_TAIL = re.compile(r"(?:\bLIMITED LIABILITY LIMITED PARTNERSHIP|\bLIMITED LIABILITY PARTNERSHIP|"
                     r"\bLIMITED PARTNERSHIP|\bLLLP|\bLLP|\bLP)$")
CORP_TAIL = re.compile(r"(?:\bINC|\bINCORPORATED|\bCORP|\bCORPORATION|\bCO|\bCOMPANY|\bPC|\bPA|\bNA)$")
# a foreign or 'limited' company; checked after LLC and LP (LIMITED LIABILITY COMPANY, LIMITED PARTNERSHIP)
LTD_TAIL = re.compile(r"(?:\bLTD|\bLIMITED|\bPLC|\bGMBH|\bSA|\bBV|\bNV|\bPTY|\bLTDA|\bSARL|\bSRL|\bULC|"
                      r"\bSA DE CV|\bS DE RL DE CV|\bSDN BHD|\bBHD)$")
# AG is also short for 'agriculture' in US names ('X VALLEY AG'): only 'A.G.', ', AG' or AKTIENGESELLSCHAFT count
AG_TAIL = re.compile(r"(?:,\s*AG|\bA\.\s?G\.?|\bAKTIENGESELLSCHAFT)\s*$", re.I)


def legal_class(name):
    """Legal-form class stated in a name: 'LLC', 'LP', 'LTD' (foreign or 'limited' company: LTD, LIMITED, CO LTD,
    PLC, GMBH, SA, BV, AG, PTY LTD ...) or 'CORP'; None when the name states no form."""
    if not name:
        return None
    first = DBA_SPLIT.split(str(name))[0]
    toks = _tokens(first)
    if not toks or len(toks) < 2:
        return None
    s = " ".join(toks)
    if LLC_TAIL.search(s):
        return "LLC"
    if LP_TAIL.search(s):
        return "LP"
    if LTD_TAIL.search(s) or AG_TAIL.search(first.strip()):
        return "LTD"
    if CORP_TAIL.search(s):
        return "CORP"
    t = toks[-1]
    if len(t) >= 4 and ("CORPORATION".startswith(t) or "INCORPORATED".startswith(t)):
        return "CORP"
    return None


def class_from_text(txt):
    """Legal-form class from a registry type code or a GLEIF legal-form name."""
    if not txt:
        return None
    u = str(txt).strip().upper()
    if u in TYPE_CLASS:
        return TYPE_CLASS[u]
    if "NOT-FOR-PROFIT" in u or "NONPROFIT" in u or "NON-PROFIT" in u or "NONSTOCK" in u or "NON-STOCK" in u:
        return None
    if "LIMITED LIABILITY COMPANY" in u or re.search(r"\bLLC\b", u):
        return "LLC"
    if "PARTNERSHIP" in u:
        return "LP"
    if "CORPORATION" in u or u in ("STOCK",):
        return "CORP"
    if re.search(r"\bLIMITED\b|\bPLC\b|\bGMBH\b|AKTIENGESELLSCHAFT|\bLTD\b", u):
        return "LTD"
    return None


def form_set(name, hint=None):
    """Legal-form classes a record allows: the class its name states (always wins), else the classes its source's
    own form field allows (a set, a registry or GLEIF form text, or None), else the empty set (no information)."""
    c = legal_class(name)
    if c:
        return frozenset((c,))
    if isinstance(hint, (set, frozenset)):
        return frozenset(hint)
    c = class_from_text(hint)
    return frozenset((c,)) if c else frozenset()


def faa_forms(code, types_txt):
    """Forms an FAA owner group allows, from the registrant types of its aircraft ('Corporation 1205, LLC 2')."""
    out = set()
    for part in str(types_txt or "").split(","):
        w = re.sub(r"\s*\d+\s*$", "", part.strip()).upper()
        if w in FAA_TYPE_WORDS:
            out.add(FAA_TYPE_WORDS[w])
    if not out and FAA_TYPE_FORMS.get(str(code or "")):
        out.add(FAA_TYPE_FORMS[str(code)])
    return frozenset(out) or None


def reason_key(why):
    """Short category of a refusal reason, for statistics."""
    w = why or ""
    for k, label in (("GLEIF registration-authority id links it", "registry record inactive (stateid)"),
                     ("the GLEIF record is inactive", "inactive GLEIF record"),
                     ("closer evidence was preferred", "same-name GLEIF record with closer evidence preferred"),
                     ("evidence does not single one out", "same-name GLEIF records tie on evidence"),
                     ("contradicts the GLEIF legal form", "registry type contradicts GLEIF legal form (stateid)"),
                     ("legal form differs", "legal form differs"), ("inactive", "registry record inactive"),
                     ("years after the SAM", "registry formed after SAM start"),
                     ("a state none of", "domestic registration in another state"),
                     ("outside the US", "foreign GLEIF record"), ("company-level record", "company-level record, not HQ"),
                     ("legal suffixes differ", "legal suffixes differ"),
                     ("suffix or form differs", "group holds a differing suffix or form"),
                     ("agree only without the legal suffix", "GLEIF vs SAM name without suffix, place differs"),
                     ("closer match than the headquarters", "same-name same-ZIP registration preferred over HQ"),
                     ("legal suffix, ZIP5 and street", "same suffix, ZIP5 and street match preferred"),
                     ("matches with the same legal suffix", "same-suffix match preferred")):
        if k in w:
            return label
    return w


def iso_date(v):
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", str(v or ""))
    return m.group(0) if m else None


def days_between(a, b):
    """b - a in days for two ISO dates (None if either is missing)."""
    import datetime as _dt
    try:
        return (_dt.date.fromisoformat(b) - _dt.date.fromisoformat(a)).days
    except (TypeError, ValueError):
        return None


def name_variants(name, dba=None):
    """(primary normalised name, set of alternate normalised names from 'X DBA Y' and the published DBA)."""
    alts, prim = set(), None
    if name:
        parts = DBA_SPLIT.split(str(name))
        prim = nm(parts[0])
        for p in parts[1:]:
            n = nm(p)
            if n:
                alts.add(n)
    if dba:
        for d in re.split(r"\s*[;|]\s*", str(dba)):
            n = nm(d)
            if n:
                alts.add(n)
    alts.discard(prim)
    return prim, alts


def distinctive(n):
    return bool(n) and len(n) >= 8 and len(n.split()) >= 2


def faa_name_key(name):
    """Same key as faa_registry.py name_key (owner grouping)."""
    s = (name or "").upper().replace("&", " AND ")
    s = re.sub(r"[^A-Z0-9]+", " ", s).strip()
    s = re.sub(r"\bL L C\b", "LLC", s)
    s = re.sub(r"\bN A\b", "NA", s)
    toks = s.split()
    rep = {"CORPORATION": "CORP", "INCORPORATED": "INC", "COMPANY": "CO", "LIMITED": "LTD"}
    toks = [rep.get(t, t) for t in toks]
    if len(toks) > 1 and len(toks[-1]) >= 3 and "CORPORATION".startswith(toks[-1]):
        toks[-1] = "CORP"
    if toks and toks[0] == "THE":
        toks = toks[1:]
    return " ".join(toks)


def ztxt(v):
    if v is None:
        return None
    d = re.sub(r"\D", "", str(v))
    if len(d) < 3:
        return None
    z = d[:5].zfill(5) if len(d) <= 5 else d[:5]
    return None if z == "00000" else z


def city_key(c):
    return re.sub(r"[^A-Z0-9]+", " ", (c or "").upper()).strip() or None


def us_state(s):
    s = (s or "").strip().upper()
    return s if s in US_STATES else None


DUNS_SHORT = collections.Counter()      # source table -> DUNS values too short to use (fewer than 7 digits)


def duns9(v, src=None):
    """Nine-digit DUNS. FMCSA stores DUNS as numbers, so leading zeros are lost: 7 and 8 digit values are padded to 9.
    Shorter values cannot be told apart from typing errors; they are not used and are counted in DUNS_SHORT."""
    if v is None or v == "":
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    d = re.sub(r"\D", "", str(v))
    if not d or not d.strip("0"):
        return None
    if len(d) < 7:
        DUNS_SHORT[src or "?"] += 1
        return None
    if len(d) > 9 or len(set(d.zfill(9))) == 1:
        return None
    return d.zfill(9)


def dot_id(v):
    d = re.sub(r"\D", "", str(v or "")).lstrip("0")
    return d or None


def mc_id(v):
    s = re.sub(r"[^A-Z0-9]", "", str(v or "").upper())
    m = re.match(r"^(MC|FF|MX)?0*(\d+)$", s)
    if not m or m.group(2) == "":
        return None
    return (m.group(1) or "MC") + m.group(2)


def clean_id(v, n=None):
    s = re.sub(r"[^A-Z0-9]", "", str(v or "").upper())
    if not s or not s.strip("0"):
        return None
    if n and len(s) != n:
        return None
    return s


def jl(v):
    if v is None or isinstance(v, (list, dict)):
        return v
    try:
        return json.loads(v)
    except (ValueError, TypeError):
        return None


def rows(conn, t, want):
    """Yield dicts of the wanted columns (missing ones are None), plus _rid (rowid)."""
    if not has_table(conn, t):
        log("table missing, skipped:", t)
        return
    have = set(table_cols(conn, t))
    use = [c for c in want if c in have]
    q = 'SELECT rowid, %s FROM "%s"' % (", ".join('"%s"' % c for c in use), t)
    for r in conn.execute(q):
        d = dict.fromkeys(want)
        d["_rid"] = r[0]
        for i, c in enumerate(use):
            d[c] = r[i + 1]
        yield d


# ------------------------------------------------------------------------------------------------ records
class Rec:
    __slots__ = ("i", "ds", "tbl", "rid", "name", "dba", "nm", "alts", "form", "sfx", "street", "skey", "city", "state",
                 "zip5", "places", "ids", "core", "prio", "sortkey", "extra")

    def __init__(self, i, ds, tbl, rid, name, dba, street, city, state, z, ids, core, form_hint=None, places=None,
                 sortkey=0, extra=None):
        self.i, self.ds, self.tbl, self.rid = i, ds, tbl, rid
        self.name, self.dba = name, dba
        self.nm, self.alts = name_variants(name, dba)
        self.form = form_set(name, form_hint)          # frozenset of allowed legal-form classes (empty: unknown)
        self.sfx = suffix_of(name)                     # legal-suffix words as written (canonical spelling)
        self.street, self.city, self.state, self.zip5 = street, city, state, z
        self.skey = street_key(street)
        # places used for name joins; an empty list (a GLEIF record with no US headquarters address) joins by id only
        self.places = places if places is not None else [(city_key(city), state, z)]
        self.ids = [(t, v) for t, v in ids if v]
        self.core = core
        self.prio = PRIORITY.get((ds, tbl), 10)
        self.sortkey = sortkey
        self.extra = extra or {}

    def order(self):
        return (self.prio, self.sortkey, self.rid)


class Reader:
    def __init__(self, conn, given, surnames):
        self.conn, self.given, self.surnames = conn, given, surnames
        self.recs = []
        self.persons = collections.Counter()       # (dataset.table, basis) -> rows read that read as a person
        self.person_rows = []                      # (dataset, tbl, rid, basis): flagged individual at publish
        self.person_uei, self.person_hash, self.person_bid, self.person_owner = set(), set(), set(), set()
        self.person_keys = set()
        self.person_key_set = set()
        self.skipped = collections.Counter()

    def person_name(self, name, country=None):
        if not name:
            return None
        part = DBA_SPLIT.split(str(name))[0]
        toks = set(_tokens(part))
        if COMMA_NAME.match(part.strip().upper()) and not toks & (BUSINESS_WORDS | LEGAL):
            return "comma_name"
        if self.joint_person_name(part):
            return "joint_person_names"
        if person_name_basis is None:
            return None
        return person_name_basis(part, self.given, self.surnames, country)

    def joint_person_name(self, name):
        """'A B SMITH AND C D SMITH', 'E F LEE & G H LEE': two or more people's names joined by & or AND
        (each part two to four words, no business word or legal form; at least one part reads as a person)."""
        parts = re.split(r"\s+(?:&|AND)\s+", _ascii_upper(re.sub(r"\([^)]*\)", " ", str(name))))
        if len(parts) < 2:
            return False
        signal = False
        for p in parts:
            toks = [t for t in _tokens(p) if t not in ("SR", "JR", "II", "III", "IV")]
            if not 2 <= len(toks) <= 4 or set(toks) & (BUSINESS_WORDS | LEGAL) or not all(t.isalpha() for t in toks):
                return False
            if toks[0] in self.given or any(len(t) == 1 for t in toks[1:]) or (
                    person_name_basis and person_name_basis(p, self.given, self.surnames, None)):
                signal = True
        return signal

    def plain_name(self, name):
        """A name with no legal form and no business word, of two to four words: it can be a person's name."""
        toks = _tokens(DBA_SPLIT.split(str(name or ""))[0])
        return 2 <= len(toks) <= 4 and not set(toks) & (BUSINESS_WORDS | LEGAL) and all(t.isalpha() for t in toks) \
            and legal_class(name) is None

    def person_keys_from_flags(self):
        """(normalised name, state) of every row a source flags as a person, for the cross-source screen."""
        keys = set(self.person_keys)
        for d in rows(self.conn, "faa_registry__aircraft", ["name", "state", "is_person", "registrant_type"]):
            if (d["is_person"] or d["registrant_type"] == "1") and d["name"]:
                keys.add((nm(d["name"]), d["state"]))
        return keys

    def propagate(self):
        """Mark records whose plain name (no legal form, no business word) equals, in the same state, the name of a
        row that any source flags as a person or sole proprietor: the same person seen through another source. The
        record stays in (it carries the basis; see the entity's individual column)."""
        keys = self.person_keys_from_flags()
        for r in self.recs:
            if r.extra.get("person"):
                continue
            if r.nm and r.state and (r.nm, r.state) in keys and self.plain_name(r.name):
                r.extra["person"] = "same_name_as_a_person_row"
                self.persons[("%s.%s" % (r.ds, r.tbl), "same_name_as_a_person_row")] += 1
                self.person_rows.append((r.ds, r.tbl, r.rid, "same_name_as_a_person_row"))
                if r.extra.get("uei"):
                    self.person_uei.add(r.extra["uei"])
                for h in r.extra.get("hashes") or []:
                    self.person_hash.add(h)
                if r.extra.get("borrower_id"):
                    self.person_bid.add(r.extra["borrower_id"])
                if r.extra.get("name_key"):
                    self.person_owner.add((r.extra["name_key"], r.state))
        self.person_key_set = keys

    def add(self, ds, tbl, d, name, dba, street, city, state, z, ids, core, person=None, **kw):
        r = Rec(len(self.recs), ds, tbl, d["_rid"], name, dba, street, city, state, z, ids, core, **kw)
        if person:
            r.extra["person"] = person
        self.recs.append(r)

    def screen(self, key, d, name=None):
        """The person basis of a record whose name reads as a person's name (counted and listed), else None."""
        pb = self.person_name(d["name"] if name is None else name)
        return self.person(key, "name_screen_" + pb, d) if pb else None

    def person(self, key, basis, d):
        """Counts and lists a record that reads as a person (it is still read); returns the basis."""
        self.persons[(key, basis)] += 1
        ds, tbl = key.split(".")
        self.person_rows.append((ds, tbl, d["_rid"], basis))
        if d.get("name") and d.get("state"):
            self.person_keys.add((nm(d["name"]), d["state"]))
        if d.get("uei"):
            self.person_uei.add(clean_id(d["uei"], 12))
        for h in jl(d.get("recipient_hashes")) or []:
            self.person_hash.add(h)
        if d.get("borrower_id"):
            self.person_bid.add(d["borrower_id"])
        if d.get("name_key"):
            self.person_owner.add((d["name_key"], d.get("state")))
        return basis

    def person_children(self):
        """Rows that belong to a person read above, or carry a person's name themselves: awards and expiring awards of
        person recipients, loans of person borrowers, aircraft of owners the name screen caught, FPDS cross-checks.
        They are listed in _person_rows (publish sets individual = 1 on them); nothing is left out."""
        out = collections.Counter()
        for t in ("awards", "expiring_awards"):
            for d in rows(self.conn, "usaspending_awards__" + t, ["uei", "recipient_hash", "name"]):
                u = clean_id(d["uei"], 12) if d["uei"] else None
                if (u and u in self.person_uei) or (d["recipient_hash"] in self.person_hash):
                    b = "recipient_is_person"
                else:
                    pb = self.person_name(d["name"])
                    b = ("name_screen_" + pb) if pb else None
                if b:
                    self.person_rows.append(("usaspending_awards", t, d["_rid"], b))
                    out["usaspending_awards.%s|%s" % (t, b)] += 1
        for d in rows(self.conn, "sba_loans__loans", ["borrower_id", "business_type", "is_person_name"]):
            if (d["business_type"] or "").upper() == "INDIVIDUAL":
                b = "business_type_individual"
            elif d["is_person_name"]:
                b = "is_person_name"
            elif d["borrower_id"] in self.person_bid:
                b = "borrower_is_person"
            else:
                continue
            self.person_rows.append(("sba_loans", "loans", d["_rid"], b))
            out["sba_loans.loans|" + b] += 1
        if self.person_owner:
            for d in rows(self.conn, "faa_registry__aircraft", ["name", "state", "is_person"]):
                if not d["is_person"] and (faa_name_key(d["name"]), d["state"]) in self.person_owner:
                    self.person_rows.append(("faa_registry", "aircraft", d["_rid"], "owner_name_screen"))
                    out["faa_registry.aircraft|owner_name_screen"] += 1
        for d in rows(self.conn, "sam_fpds_entities__fpds_xcheck", ["uei"]):
            if clean_id(d["uei"], 12) in self.person_uei:
                self.person_rows.append(("sam_fpds_entities", "fpds_xcheck", d["_rid"], "uei_is_person"))
                out["sam_fpds_entities.fpds_xcheck|uei_is_person"] += 1
        return out

    def read(self):
        self.stations()
        self.carriers()
        self.brokers()
        self.sam()
        self.recipients()
        self.owners()
        self.borrowers()
        self.gleif()
        self.registries()
        self.propagate()
        return self.recs

    def stations(self):
        k = "faa_repair_stations.stations"
        for d in rows(self.conn, "faa_repair_stations__stations",
                      ["faa_cert", "name", "dba", "street", "city", "state", "zip5", "is_us", "lat", "lon",
                       "geo_precision", "is_person_calc"]):
            pb = self.person(k, "is_person_calc", d) if d["is_person_calc"] else self.screen(k, d)
            if not d["is_us"] or not us_state(d["state"]):
                self.skipped[k + " not US"] += 1
                continue
            self.add("faa_repair_stations", "stations", d, d["name"], d["dba"], d["street"], d["city"],
                     us_state(d["state"]), ztxt(d["zip5"]), [("faa_cert", clean_id(d["faa_cert"]))], True,
                     # a station on the current FAA list is an operating certificate holder: active
                     extra={"lat": d["lat"], "lon": d["lon"], "geo": d["geo_precision"], "active": True}, person=pb)

    def carriers(self):
        k = "fmcsa_census.carriers"
        for d in rows(self.conn, "fmcsa_census__carriers", ["dot_number", "mc_number", "dockets", "duns", "name", "dba",
                                                            "street", "city", "state", "zip5", "country",
                                                            "individual_flag", "business_org", "status"]):
            pb = self.person(k, "individual_flag", d) if d["individual_flag"] else self.screen(k, d)
            if (d["country"] or "US") != "US" or not us_state(d["state"]):
                self.skipped[k + " not US"] += 1
                continue
            ids = [("dot", dot_id(d["dot_number"]))]
            mcs = {mc_id(d["mc_number"])}
            for dk in jl(d["dockets"]) or []:
                if isinstance(dk, dict):
                    mcs.add(mc_id(dk.get("docket")))
            ids += [("mc", m) for m in sorted(x for x in mcs if x)]
            ids.append(("duns", duns9(d["duns"], k)))
            self.add("fmcsa_census", "carriers", d, d["name"], d["dba"], d["street"], d["city"], us_state(d["state"]),
                     ztxt(d["zip5"]), ids, True, form_hint=ORG_FORMS.get(str(d["business_org"] or "").upper()),
                     extra={"active": (str(d["status"] or "A").upper() == "A") or None}, person=pb)

    def brokers(self):
        k = "fmcsa_census.brokers"
        for d in rows(self.conn, "fmcsa_census__brokers", ["dot_number", "mc_number", "mc_numbers", "name", "dba",
                                                           "street", "city", "state", "zip5", "country",
                                                           "individual_flag", "census_business_org"]):
            pb = self.person(k, "individual_flag", d) if d["individual_flag"] else self.screen(k, d)
            if (d["country"] or "US") != "US" or not us_state(d["state"]):
                self.skipped[k + " not US"] += 1
                continue
            ids = [("dot", dot_id(d["dot_number"]))]
            mcs = {mc_id(m) for m in (jl(d["mc_numbers"]) or [])} | {mc_id(d["mc_number"])}
            ids += [("mc", m) for m in sorted(x for x in mcs if x)]
            self.add("fmcsa_census", "brokers", d, d["name"], d["dba"], d["street"], d["city"], us_state(d["state"]),
                     ztxt(d["zip5"]), ids, True,
                     form_hint=ORG_FORMS.get(str(d["census_business_org"] or "").upper()), extra={"active": True},
                     person=pb)

    def sam(self):
        k = "sam_fpds_entities.entities"
        for d in rows(self.conn, "sam_fpds_entities__entities", ["uei", "cage", "cages", "name", "dba", "street", "city",
                                                                 "state", "zip5", "country", "sole_proprietor",
                                                                 "is_person", "entity_structure", "parent_uei",
                                                                 "parent_name", "business_types_usaspending",
                                                                 "entity_start_date", "sam_status"]):
            bt = " ".join(str(x) for x in (jl(d["business_types_usaspending"]) or [])).lower()
            if d["is_person"]:
                pb = self.person(k, "is_person", d)
            elif d["sole_proprietor"] or d["entity_structure"] == "2J":
                pb = self.person(k, "sole_proprietor", d)
            elif "sole_proprietor" in bt or "sole proprietor" in bt:
                pb = self.person(k, "usaspending_sole_proprietorship", d)
            else:
                pb = self.screen(k, d)
            if (d["country"] or "USA") not in ("USA", "US") or not us_state(d["state"]):
                self.skipped[k + " not US"] += 1
                continue
            ids = [("uei", clean_id(d["uei"], 12))]
            cages = set(jl(d["cages"]) or []) | ({d["cage"]} if d["cage"] else set())
            ids += [("cage", c) for c in sorted(clean_id(c, 5) for c in cages if clean_id(c, 5))]
            self.add("sam_fpds_entities", "entities", d, d["name"], d["dba"], d["street"], d["city"],
                     us_state(d["state"]), ztxt(d["zip5"]), ids, True,
                     extra={"uei": clean_id(d["uei"], 12), "parent_uei": clean_id(d["parent_uei"], 12),
                            "parent_name": d["parent_name"], "sam_start": iso_date(d["entity_start_date"]),
                            "active": True if d["sam_status"] == "A" else None}, person=pb)

    def recipients(self):
        k = "usaspending_awards.recipients"
        for d in rows(self.conn, "usaspending_awards__recipients", ["recipient_key", "uei", "name", "recipient_hashes",
                                                                    "duns", "street", "city", "state", "zip5",
                                                                    "country", "redacted_name", "business_types",
                                                                    "is_person", "parent_uei", "parent_name"]):
            bt = [str(x).lower() for x in (jl(d["business_types"]) or [])]
            if d["redacted_name"]:
                pb = self.person(k, "redacted_name", d)
            elif d["is_person"]:
                pb = self.person(k, "is_person", d)
            elif any("sole_proprietor" in b or "sole proprietor" in b or b in ("individual", "individuals") for b in bt):
                pb = self.person(k, "sole_proprietorship", d)
            else:
                pb = self.screen(k, d)
            if (d["country"] or "USA") not in ("USA", "US") or not us_state(d["state"]):
                self.skipped[k + " not US"] += 1
                continue
            ids = [("uei", clean_id(d["uei"], 12)), ("duns", duns9(d["duns"], k))]
            self.add("usaspending_awards", "recipients", d, d["name"], None, d["street"], d["city"],
                     us_state(d["state"]), ztxt(d["zip5"]), ids, True,
                     extra={"hashes": jl(d["recipient_hashes"]) or [], "uei": clean_id(d["uei"], 12),
                            "parent_uei": clean_id(d["parent_uei"], 12), "parent_name": d["parent_name"],
                            "active": True}, person=pb)

    def owners(self):
        k = "faa_registry.owners"
        for d in rows(self.conn, "faa_registry__owners", ["name", "name_key", "state", "city", "zip5", "country",
                                                          "registrant_type", "registrant_types"]):
            pb = self.person(k, "registrant_type_individual", d) if d["registrant_type"] == "1" else self.screen(k, d)
            if d["registrant_type"] == "5":
                self.skipped[k + " government"] += 1
                continue
            if (d["country"] or "US") != "US" or not us_state(d["state"]):
                self.skipped[k + " not US"] += 1
                continue
            self.add("faa_registry", "owners", d, d["name"], None, None, d["city"], us_state(d["state"]),
                     ztxt(d["zip5"]), [], True, form_hint=faa_forms(d["registrant_type"], d["registrant_types"]),
                     extra={"name_key": d["name_key"], "active": True}, person=pb)

    def borrowers(self):
        k = "sba_loans.borrowers"
        for d in rows(self.conn, "sba_loans__borrowers", ["borrower_id", "name", "street", "city", "state", "zip5",
                                                          "business_type", "is_person_name"]):
            if (d["business_type"] or "").upper() == "INDIVIDUAL":
                pb = self.person(k, "business_type_individual", d)
            elif d["is_person_name"]:
                pb = self.person(k, "is_person_name", d)
            else:
                pb = self.screen(k, d)
            if not us_state(d["state"]):
                self.skipped[k + " not US"] += 1
                continue
            # SBA's business_type (CORPORATION / PARTNERSHIP) lumps LLCs in with both: a weak hint (ORG_FORMS)
            self.add("sba_loans", "borrowers", d, d["name"], None, d["street"], d["city"], us_state(d["state"]),
                     ztxt(d["zip5"]), [], True, form_hint=ORG_FORMS.get(str(d["business_type"] or "").upper()),
                     extra={"borrower_id": d["borrower_id"]}, person=pb)

    def gleif(self):
        k = "gleif_lei.entities"
        for d in rows(self.conn, "gleif_lei__entities", ["lei", "name", "dba", "other_names", "city", "state", "zip5",
                                                         "country", "legal_city", "legal_state", "legal_zip5",
                                                         "hq_street", "hq_city", "hq_state", "hq_zip5", "category",
                                                         "legal_form_name", "reg_authority_id", "reg_entity_id",
                                                         "direct_parent_lei", "ultimate_parent_lei",
                                                         "entity_status", "jurisdiction", "registration_status",
                                                         "entity_creation_date", "successor_lei"]):
            pb = self.person(k, "category_sole_proprietor", d) if d["category"] == "SOLE_PROPRIETOR" else None
            if d["category"] == "FUND":
                self.skipped[k + " fund"] += 1
                continue
            # Place evidence for name joins is the headquarters address only. The legal address is very often a
            # registered agent's office (Wilmington or Dover DE ...), which says nothing about where the company is.
            places = []
            s = us_state(d["hq_state"])
            if s:
                places.append((city_key(d["hq_city"]), s, ztxt(d["hq_zip5"])))
            if not places and not us_state(d["legal_state"]):
                self.skipped[k + " not US"] += 1
                continue
            if not places:
                self.skipped[k + " US legal address only (joins by identifier only)"] += 1
            alt_names = []
            for o in jl(d["other_names"]) or []:
                if isinstance(o, dict) and o.get("type") == "TRADING_OR_OPERATING_NAME" and o.get("name"):
                    alt_names.append(o["name"])
            dba = "; ".join([x for x in [d["dba"]] if x] + alt_names) or None
            ids = [("lei", clean_id(d["lei"], 20))]
            ra = RA_STATE.get(d["reg_authority_id"] or "")
            if ra and d["reg_entity_id"]:
                ids.append(("stateid:" + ra[0], clean_id(d["reg_entity_id"])))
            c0, s0, z0 = places[0] if places else (None, None, None)
            jur = str(d["jurisdiction"] or "").strip().upper()
            foreign = jur[:2] if jur and not jur.startswith("US") else None
            hint = d["legal_form_name"]
            if foreign and not class_from_text(hint):
                hint = frozenset(("LTD",))
            self.add("gleif_lei", "entities", d, d["name"], dba, d["hq_street"] if places else None, c0, s0, z0, ids,
                     False,
                     form_hint=hint, places=places,
                     sortkey=0 if (d["entity_status"] or "ACTIVE") == "ACTIVE" else 1,
                     extra={"direct_parent_lei": clean_id(d["direct_parent_lei"], 20),
                            "ultimate_parent_lei": clean_id(d["ultimate_parent_lei"], 20),
                            "foreign_jurisdiction": foreign,
                            "jur_state": us_state(jur[3:5]) if jur.startswith("US-") else None,
                            "lf_class": class_from_text(d["legal_form_name"]),
                            "active": True if (d["entity_status"] or "") == "ACTIVE" else None,
                            "lei": clean_id(d["lei"], 20),
                            "created": iso_date(d["entity_creation_date"]),
                            "reg_status": str(d["registration_status"] or "").strip().upper() or None,
                            "ent_status": str(d["entity_status"] or "").strip().upper() or None,
                            "successor": clean_id(d["successor_lei"], 20),
                            "gl_inactive": gleif_inactive(d["entity_status"], d["registration_status"])}, person=pb)

    def registries(self):
        k = "state_registries.entities"
        for d in rows(self.conn, "state_registries__entities", ["registry_state", "entity_id", "sos_file_number",
                                                                "name", "type", "status", "city", "state", "zip5",
                                                                "lat", "lon", "formed", "jurisdiction"]):
            raw = d["name"] or ""
            name = re.sub(r",\s*Dissolved\b.*$", "", raw, flags=re.I)
            pb = self.screen(k, d, name)
            s = us_state(d["state"])
            if not s or not d["registry_state"]:
                self.skipped[k + " no US state"] += 1
                continue
            rs = d["registry_state"]
            idcol = "sos_file_number" if rs == "TX" else "entity_id"
            sid = clean_id(d[idcol])
            if not sid and d["entity_id"]:          # TX rows without an SOS file number: taxpayer id, still one per state
                sid = "T" + clean_id(d["entity_id"])
            ids = [("stateid:" + rs, sid)]
            inactive = reg_inactive(d["status"]) or raw != name
            typ = str(d["type"] or "").upper()
            jur = str(d["jurisdiction"] or "").strip().upper()
            home = STATE_NAMES.get(jur) or us_state(jur) or (rs if jur == "DOMESTIC" else None)
            foreign = typ in REG_FOREIGN_TYPES or "FOREIGN" in typ or jur == "FOREIGN" or bool(home and home != rs)
            # a domestic formation: not foreign, not an assumed business name, and (when the registry says so) formed here
            domestic = not foreign and "ASSUMED" not in typ and (home in (None, rs))
            self.add("state_registries", "entities", d, name, None, None, d["city"], s, ztxt(d["zip5"]), ids, False,
                     form_hint=d["type"], sortkey=(2 if inactive else 0) + (1 if foreign else 0),
                     extra={"lat": d["lat"], "lon": d["lon"], "geo": "registry" if d["lat"] is not None else None,
                            "reg_state": rs, "home": home if foreign else rs, "domestic": domestic,
                            "inactive": inactive, "status": raw[len(name):].strip(" ,") if raw != name else d["status"],
                            "formed": iso_date(d["formed"]), "active": None if inactive else True,
                            "type_class": class_from_text(d["type"])}, person=pb)


# ------------------------------------------------------------------------------------------------ constrained union-find
class CUF:
    """Union-find that refuses to merge two groups holding different values of one hard identifier type, or (for name
    joins) groups whose legal-form classes do not overlap, a foreign GLEIF record, a state registry record that
    contradicts the other group, or a company-level record and one non-headquarters registration of a company with
    several (see the module doc)."""

    def __init__(self, recs, hq_ueis=frozenset(), family=None):
        n = len(recs)
        self.recs = recs
        self.hq_ueis = hq_ueis
        self.family = family or {}              # normalised name -> {uei: forms}
        self.p = list(range(n))
        self.ids = [None] * n
        self.forms = [None] * n
        self.prof = [None] * n
        for r in recs:
            d = {}
            for t, v in r.ids:
                if t in CONFLICT_TYPES or t.startswith("stateid:"):
                    d.setdefault(t, set()).add(v)
            self.ids[r.i] = d
            self.forms[r.i] = set(r.form)
            x = r.extra
            key = (r.ds, r.tbl)
            states = {st for _c, st, _z in r.places if st}
            if key == ("state_registries", "entities"):
                states |= {v for v in (x.get("reg_state"), x.get("home")) if v}
            if x.get("jur_state"):
                states.add(x["jur_state"])
            self.prof[r.i] = {
                "regs": [r.i] if key == ("state_registries", "entities") else [],
                "active": bool(x.get("active")) and key != ("state_registries", "entities"),
                "reg_active": bool(x.get("active")) and key == ("state_registries", "entities"),
                "states": states,
                "sam_start": x.get("sam_start"),
                "corp": key in CORP_LEVEL,
                "hq": bool(x.get("uei")) and key in SITE_UEI and x["uei"] in hq_ueis,
                "foreign": x.get("foreign_jurisdiction"),
                "bar": [],          # (target record, evidence): groups this GLEIF record must not join by name
            }

    def find(self, x):
        p = self.p
        while p[x] != x:
            p[x] = p[p[x]]
            x = p[x]
        return x

    def family_n(self, key_nm, forms):
        fam = self.family.get(key_nm) or {}
        return sum(1 for f in fam.values() if not f or not forms or not f.isdisjoint(forms))

    def reg_conflict(self, r, other, mine):
        """Why registry record r (in a group with profile `mine`) cannot join a group with profile `other` on a name
        match (None if it can)."""
        x = self.recs[r].extra
        if x.get("inactive") and (other["active"] or other["reg_active"]):
            return "review: registry record in %s is inactive (%s) while the company's other records are active" % (
                x.get("reg_state"), x.get("status") or "inactive")
        if x.get("inactive") and not (mine["active"] or mine["reg_active"]):
            # nothing on the registry record's side says the company still exists (SBA borrowers and lapsed GLEIF
            # records carry no active flag): a dissolved, forfeited, converted-out or merged record is not attached
            # on a name match alone
            return ("review: registry record in %s is inactive (%s) and only a name links it to this company" %
                    (x.get("reg_state"), x.get("status") or "inactive"))
        if x.get("domestic"):
            if x.get("reg_state") not in other["states"]:
                return ("review: domestic registration in %s, a state none of the company's other records names" %
                        x.get("reg_state"))
            gap = days_between(other["sam_start"], x.get("formed"))
            if gap is not None and gap > REG_LATE_DAYS:
                return ("review: domestic registration in %s formed %s, %.0f years after the SAM business start (%s)" %
                        (x.get("reg_state"), x.get("formed"), gap / 365.25, other["sam_start"]))
        return None

    def conflict(self, a, b, use_form, key_nm=None, corp_check=True, corp_exempt=False):
        """Why groups of records a and b cannot merge (None if they can). corp_exempt: the two records carry the same
        full name (legal suffix included), ZIP and street, so the company-level test does not apply."""
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return None
        ia, ib = self.ids[ra], self.ids[rb]
        if len(ia) > len(ib):
            ia, ib = ib, ia
        for t, v in ia.items():
            w = ib.get(t)
            if w and v.isdisjoint(w):
                return "different " + ("registry record in " + t.split(":")[1] if t.startswith("stateid:") else t)
        if not use_form:
            return None
        fa, fb = self.forms[ra], self.forms[rb]
        if fa and fb and fa.isdisjoint(fb):
            return "legal form differs"
        pa, pb = self.prof[ra], self.prof[rb]
        for p in (pa, pb):
            if p["foreign"]:
                return "review: the GLEIF record is registered outside the US (%s)" % p["foreign"]
        # a GLEIF record that lost to a same-name GLEIF record with closer evidence for this group (gleif_competition)
        for mine, other_root in ((pa, rb), (pb, ra)):
            for t, ev in mine["bar"]:
                if self.find(t) == other_root:
                    return ev
        for mine, other in ((pa, pb), (pb, pa)):
            for r in mine["regs"]:
                why = self.reg_conflict(r, other, mine)
                if why:
                    return why
        if corp_check and key_nm and not corp_exempt:
            ua, ub = self.ids[ra].get("uei"), self.ids[rb].get("uei")
            site = None
            if ua and not ub and pb["corp"]:
                site, corp_forms = pa, fb
            elif ub and not ua and pa["corp"]:
                site, corp_forms = pb, fa
            if site is not None and not site["hq"]:
                n = self.family_n(key_nm, corp_forms)
                if n >= 2:
                    return ("review: company-level record; the company has %d SAM or USAspending registrations under "
                            "this name and this one is not flagged as its headquarters" % n)
        return None

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if ra > rb:
            ra, rb = rb, ra
        self.p[rb] = ra
        for t, v in self.ids[rb].items():
            self.ids[ra].setdefault(t, set()).update(v)
        fa, fb = self.forms[ra], self.forms[rb]
        both = fa & fb if fa and fb else set()
        self.forms[ra] = both if both else (fa | fb)
        pa, pb = self.prof[ra], self.prof[rb]
        pa["regs"] += pb["regs"]
        pa["active"] = pa["active"] or pb["active"]
        pa["reg_active"] = pa["reg_active"] or pb["reg_active"]
        pa["states"] |= pb["states"]
        if pb["sam_start"] and (not pa["sam_start"] or pb["sam_start"] < pa["sam_start"]):
            pa["sam_start"] = pb["sam_start"]
        pa["corp"] = pa["corp"] or pb["corp"]
        pa["hq"] = pa["hq"] or pb["hq"]
        pa["foreign"] = pa["foreign"] or pb["foreign"]
        pa["bar"] = pa["bar"] + pb["bar"]
        self.ids[rb] = self.forms[rb] = self.prof[rb] = None


class Resolver:
    def __init__(self, recs, hq_ueis=frozenset()):
        self.recs = recs
        family = collections.defaultdict(dict)          # normalised name -> {uei: legal-form classes}
        for r in recs:
            u = r.extra.get("uei")
            if u and r.nm and (r.ds, r.tbl) in SITE_UEI:
                family[r.nm].setdefault(u, set()).update(r.form)
        self.hq_ueis = hq_ueis
        self.uf = CUF(recs, hq_ueis, family)
        self.family = family
        self.edges = collections.defaultdict(list)      # i -> [(j, conf, method)]
        self.accepted = []                              # (i, j, conf, method)
        self.cands = []                                 # (record i, matched record j, conf, method, evidence)
        self.stats = collections.Counter()
        self.corp_blocked = []                          # (company-level record, normalised name) refused vs a site
        self.lei_rec = {r.extra["lei"]: r.i for r in recs if r.ds == "gleif_lei" and r.extra.get("lei")}
        self.gleif_bar = []                             # (GLEIF record, target record, evidence) from gleif_competition

    def place_agree(self, i, j):
        """(the two records share a ZIP5, street agreement: True, False or None when either has no street)."""
        ri, rj = self.recs[i], self.recs[j]
        zi = {z for _c, _s, z in ri.places if z}
        zj = {z for _c, _s, z in rj.places if z}
        st = None if not (ri.skey and rj.skey) else ri.skey == rj.skey
        return bool(zi & zj), st

    def name_pair_refusal(self, i, j):
        """Why two records whose normalised names match cannot be joined at 0.9 (name + ZIP5, name + city + state, or
        name + state for the headquarters rule); None if they can. The legal suffixes must not differ when both names
        state one, whatever the place (INC vs CORP or COMPANY can be a parent and its subsidiary, or two
        corporations). On a place weaker than the ZIP (city and state, or state) without a shared street, a GLEIF
        record joins a SAM or USAspending registration only when the whole name, legal suffix included, is
        identical. A GLEIF record that is inactive (entity INACTIVE, or its LEI retired or annulled) is never joined by
        name."""
        ri, rj = self.recs[i], self.recs[j]
        for r in (ri, rj):
            x = r.extra
            if r.ds == "gleif_lei" and x.get("gl_inactive"):
                st_txt = ", ".join(v for v in ("entity " + x["ent_status"] if x.get("ent_status") else None,
                                               "registration " + x["reg_status"] if x.get("reg_status") else None)
                                   if v)
                why = "review: the GLEIF record is inactive (%s); only a name links it" % (st_txt or "inactive")
                if x.get("successor"):
                    why += ("; GLEIF names a successor record, which is preferred" if x["successor"] in self.lei_rec
                            else "; GLEIF names a successor record that is not in the data")
                return why
        same_zip, st = self.place_agree(i, j)
        q = suffix_quality(ri.sfx, rj.sfx)
        if q == "differs":
            place = ("same ZIP5 and street" if same_zip and st else "same ZIP5, another street" if same_zip and st is
                     False else "same ZIP5" if same_zip else "same street, another ZIP5" if st else
                     "the ZIP and street differ")
            return "review: legal suffixes differ (%s vs %s); %s" % (" ".join(rj.sfx), " ".join(ri.sfx), place)
        if same_zip or st:
            return None
        pair = {(ri.ds, ri.tbl), (rj.ds, rj.tbl)}
        if ("gleif_lei", "entities") in pair and pair & SITE_UEI and q != "same":
            return ("review: the GLEIF and SAM or USAspending names agree only without the legal suffix, at another "
                    "ZIP and street")
        return None

    def strong_pair(self, i, j):
        """Same full name (legal suffix included), same ZIP5 and the same street: the same registration."""
        ri, rj = self.recs[i], self.recs[j]
        same_zip, st = self.place_agree(i, j)
        return same_zip and st is True and ri.sfx == rj.sfx

    def stateid_refusal(self, i, j):
        """Why a state registry record cannot merge with a record that carries its state id (the GLEIF
        registration-authority entity id); None if it can. An inactive registry record (dissolved, forfeited,
        merged, converted out ...) is not attached on the id, nor is one whose entity type contradicts the GLEIF
        legal form (an LLC on the registry, a corporation in GLEIF)."""
        ri, rj = self.recs[i], self.recs[j]
        regs = [r for r in (ri, rj) if (r.ds, r.tbl) == ("state_registries", "entities")]
        if not regs:
            return None
        for r in regs:
            x = r.extra
            if x.get("inactive"):
                return ("review: registry record in %s is inactive (%s); only the GLEIF registration-authority id "
                        "links it" % (x.get("reg_state"), x.get("status") or "inactive"))
        gl = [r for r in (ri, rj) if r.ds == "gleif_lei"]
        if len(regs) == 1 and gl:
            a, b = regs[0].extra.get("type_class"), gl[0].extra.get("lf_class")
            if a and b and a != b:
                return ("review: the registry entity type in %s (%s) contradicts the GLEIF legal form (%s)" %
                        (regs[0].extra.get("reg_state"), a, b))
        return None

    def _join(self, j, earlier, conf, method, use_form, key_nm=None):
        """Join record j to the groups of the earlier records of its key group (see module doc)."""
        uf, recs = self.uf, self.recs
        rj = uf.find(j)
        reps = collections.OrderedDict()                # group root -> (rank, earlier record): best pair per group
        rank = {"same": 2, "unstated": 1, "differs": 0}
        blocked = set()             # groups holding a record whose legal form or legal suffix differs from j's
        for i in earlier:
            ri = uf.find(i)
            if ri == rj:
                continue
            if use_form and recs[i].form and recs[j].form and recs[i].form.isdisjoint(recs[j].form):
                self.cands.append((j, i, CONF_FORM_DIFF, method, "review: legal form differs (%s vs %s)" %
                                   ("/".join(sorted(recs[j].form)), "/".join(sorted(recs[i].form)))))
                self.stats[method + " form_differs"] += 1
                blocked.add(ri)
                continue
            if method == "stateid":
                why = self.stateid_refusal(i, j)
                if why:
                    self.cands.append((j, i, CONF_REVIEW, method, why))
                    self.stats[method + " refused (" + reason_key(why) + ")"] += 1
                    continue
            if use_form:
                why = self.name_pair_refusal(i, j)
                if why:
                    self.cands.append((j, i, CONF_REVIEW, method, why))
                    self.stats[method + " refused (" + reason_key(why) + ")"] += 1
                    if "legal suffixes differ" in why:
                        blocked.add(ri)
                    continue
                q = rank[suffix_quality(recs[i].sfx, recs[j].sfx)] + (1 if self.strong_pair(i, j) else 0)
            else:
                q = 0
            if ri not in reps or q > reps[ri][0]:
                reps[ri] = (q, i)
        # a record with the same name but no stated suffix (or form) must not bridge j into a group that holds a
        # record whose suffix or form differs from j's ('X INC' + 'X' + 'X CORP'): that group stays a candidate
        for ri in [r for r in reps if r in blocked]:
            self.cands.append((j, reps.pop(ri)[1], CONF_REVIEW, method, "review: the group holds a record with this "
                                                                        "name whose legal suffix or form differs"))
            self.stats[method + " refused (group holds a differing suffix or form)"] += 1
        if not reps:
            return
        if use_form and len(reps) >= 2:
            # prefer the groups whose record carries the same legal suffix; a weaker (suffix-blind) target is left a
            # candidate instead of being merged in as well
            top = max(q for q, _ in reps.values())
            if top >= rank["same"]:
                for ri in [r for r, (q, _) in reps.items() if q < rank["same"]]:
                    i = reps.pop(ri)[1]
                    self.cands.append((j, i, CONF_REVIEW, method, "review: another record matches with the same "
                                                                  "legal suffix; this one only without it"))
                    self.stats[method + " refused (same-suffix match preferred)"] += 1
            # the one group whose record has the same suffix, ZIP5 and street is the record's own registration: a
            # same-suffix group that cannot be merged with it is left a candidate instead of making the join ambiguous
            top = max(q for q, _ in reps.values())
            best = [r for r, (q, _) in reps.items() if q == top]
            if top > rank["same"] and len(best) == 1:
                bi = reps[best[0]][1]
                for ri in [r for r in reps if r != best[0]]:
                    i = reps[ri][1]
                    if uf.conflict(bi, i, use_form, key_nm, corp_check=False):
                        reps.pop(ri)
                        self.cands.append((j, i, CONF_REVIEW, method, "review: another record matches with the same "
                                                                      "legal suffix, ZIP5 and street; this one is a "
                                                                      "weaker match"))
                        self.stats[method + " refused (same suffix, ZIP5 and street match preferred)"] += 1
        # the company-level test is waived for a record with the same full name, ZIP and street as exactly one
        # registration (several registrations at that street: the test and the headquarters rule decide)
        strong = {i for _q, i in reps.values() if use_form and self.strong_pair(i, j)}
        if len(strong) != 1:
            strong = set()
        ok, refused = [], []
        for ri, (_q, i) in reps.items():
            why = uf.conflict(j, i, use_form, key_nm, corp_exempt=i in strong)
            (refused if why else ok).append((i, why))
        if len(ok) >= 2:
            amb = False
            for x in range(len(ok)):
                for y in range(x + 1, len(ok)):
                    # the company-level test is left to the joins below, which run one at a time; two targets whose
                    # names state different legal suffixes cannot both be joined through j (j states none)
                    a, b = ok[x][0], ok[y][0]
                    if uf.conflict(a, b, use_form, key_nm, corp_check=False) or (
                            use_form and suffix_quality(recs[a].sfx, recs[b].sfx) == "differs"):
                        amb = True
                        break
                if amb:
                    break
            if amb:
                for i, _ in ok:
                    self.cands.append((j, i, CONF_AMBIGUOUS, method,
                                       "review: matches several groups that cannot be merged"))
                self.stats[method + " ambiguous"] += 1
                ok = []
        for i, _ in ok:
            why = uf.conflict(j, i, use_form, key_nm, corp_exempt=i in strong)
            if why:
                refused.append((i, why))
                continue
            self.merge(i, j, conf, method)
        for i, why in refused:
            self.refuse(j, i, method, why, key_nm)

    def merge(self, i, j, conf, method):
        self.uf.union(j, i)
        self.edges[i].append((j, conf, method))
        self.edges[j].append((i, conf, method))
        self.accepted.append((i, j, conf, method))
        self.stats[method] += 1

    def refuse(self, j, i, method, why, key_nm=None):
        if why == "legal form differs":
            self.cands.append((j, i, CONF_FORM_DIFF, method, "review: legal form differs"))
        elif why.startswith("review:"):
            self.cands.append((j, i, CONF_REVIEW, method, why))
            if "company-level record" in why:
                corp = j if (self.recs[j].ds, self.recs[j].tbl) in CORP_LEVEL else i
                self.corp_blocked.append((corp, key_nm, i if corp == j else j))
        else:
            self.cands.append((j, i, CONF_CONFLICT, method, "conflict: " + why))
        self.stats[method + " refused (" + reason_key(why) + ")"] += 1

    def run_group(self, members, conf, method, use_form, key_nm=None):
        members = sorted(set(members), key=lambda i: self.recs[i].order())
        if use_form and len(members) > 2:
            # first the pairs with the same full name, ZIP5 and street (the same registration), so a weaker match met
            # earlier in the order cannot take their place
            for x in range(1, len(members)):
                strong = [i for i in members[:x] if self.strong_pair(i, members[x])]
                if strong:
                    # only the merges are kept here; refusals are recorded once, by the full pass below
                    n_c, n_b, n_a, st = len(self.cands), len(self.corp_blocked), len(self.accepted), self.stats.copy()
                    self._join(members[x], strong, conf, method, use_form, key_nm)
                    del self.cands[n_c:], self.corp_blocked[n_b:]
                    st[method] += len(self.accepted) - n_a
                    self.stats = st
        for x in range(1, len(members)):
            self._join(members[x], members[:x], conf, method, use_form, key_nm)

    def identifiers(self):
        by_id = collections.defaultdict(lambda: collections.defaultdict(list))
        for r in self.recs:
            for t, v in set(r.ids):
                by_id["stateid" if t.startswith("stateid:") else t][(t, v)].append(r.i)
        for typ in ID_ORDER:
            for (t, v) in sorted(by_id[typ]):
                lst = by_id[typ][(t, v)]
                base = typ
                if len(lst) < 2:
                    continue
                per_src = collections.Counter((self.recs[i].ds, self.recs[i].tbl) for i in lst)
                if max(per_src.values()) > 5:
                    self.stats["placeholder id skipped " + base] += 1
                    continue
                self.run_group(lst, ID_CONF[base], base, use_form=False)
        self.by_duns = by_id["duns"]

    def names(self):
        by_nz = collections.defaultdict(list)
        by_ncs = collections.defaultdict(list)
        for r in self.recs:
            if not r.nm:
                continue
            for city, st, z in r.places:
                if z:
                    by_nz[(r.nm, z)].append(r.i)
                if city and st:
                    by_ncs[(r.nm, city, st)].append(r.i)
        for key in sorted(by_nz):
            if len(by_nz[key]) > 1:
                self.run_group(by_nz[key], CONF_NAME, "name+zip5", use_form=True, key_nm=key[0])
        for key in sorted(by_ncs):
            if len(by_ncs[key]) > 1:
                self.run_group(by_ncs[key], CONF_NAME, "name+city+state", use_form=True, key_nm=key[0])
        self.by_nz = by_nz

    def gleif_competition(self):
        """Two or more GLEIF records with the same full name (legal suffix included) that could each join one company
        by name compete for it; only the one with the closest evidence may join. Run after the identifier rounds and
        before the name joins. A competitor is an active, US GLEIF record whose headquarters state is a state of a
        record of the company with the same name (and the same or no stated suffix). The evidence, in order:
          1. the GLEIF creation date equals the company's SAM business start date or the formation date of a domestic,
             active state registry record of the company (in its group, or with its name at one of its ZIP5s or
             cities);
          2. the GLEIF legal-jurisdiction state equals the company's state of incorporation (that registry record's
             state), or the SAM registration's state when no registry record says;
          3. the same street and ZIP5 as a record of the company (then the same ZIP5);
          4. registration ISSUED or LAPSED over DUPLICATE, RETIRED or ANNULLED;
          5. entity ACTIVE over INACTIVE.
        A record that GLEIF names as another competitor's successor wins over it first. The losers (and every
        competitor when the best are tied on all five) are candidates only: 'review: a same-name record with closer
        evidence was preferred (...)'. Inactive GLEIF records are left out: they never join by name."""
        uf, recs = self.uf, self.recs
        clusters = collections.defaultdict(list)        # (normalised name, suffix) -> GLEIF records
        for r in recs:
            x = r.extra
            if (r.ds == "gleif_lei" and r.nm and r.places and not x.get("gl_inactive") and
                    not x.get("foreign_jurisdiction")):
                clusters[(r.nm, r.sfx)].append(r.i)
        clusters = {k: v for k, v in clusters.items() if len(v) >= 2}
        if not clusters:
            return
        names = {k[0] for k in clusters}
        by_nm = collections.defaultdict(list)           # name -> non-GLEIF records with it
        for r in recs:
            if r.nm in names and r.ds != "gleif_lei":
                by_nm[r.nm].append(r.i)
        core_roots = {uf.find(r.i) for r in recs if r.core}
        n_groups = 0
        for (nm, sfx), gl in sorted(clusters.items()):
            gstates = {g: {st for _c, st, _z in recs[g].places if st} for g in gl}
            targets = collections.defaultdict(list)     # company group root -> its records with this name
            regs = []                                   # registry records with this name (evidence only)
            for t in by_nm.get(nm, []):
                rt = recs[t]
                if suffix_quality(rt.sfx, sfx) == "differs":
                    continue
                if (rt.ds, rt.tbl) == ("state_registries", "entities"):
                    regs.append(t)
                rr = uf.find(t)
                if rr in core_roots:
                    targets[rr].append(t)
            for root, trecs in targets.items():
                tst = {st for t in trecs for _c, st, _z in recs[t].places if st}
                comp = [g for g in gl if gstates[g] & tst]
                if len(comp) < 2:
                    continue
                n_groups += 1
                self._compete(comp, root, trecs, regs)
        self.stats["gleif same-name competitions"] += n_groups

    def _compete(self, comp, root, trecs, regs):
        uf, recs = self.uf, self.recs
        tz = {z for t in trecs for _c, _s, z in recs[t].places if z}
        tcity = {(c, s) for t in trecs for c, s, _z in recs[t].places if c and s}
        sam_dates = {recs[t].extra.get("sam_start") for t in trecs if recs[t].ds == "sam_fpds_entities"}
        sam_dates = (sam_dates | {uf.prof[root]["sam_start"]}) - {None}
        sam_states = {recs[t].state for t in trecs if recs[t].ds == "sam_fpds_entities" and recs[t].state}
        # domestic, active registry records of the company: in its group, or with its name at one of its places
        reg_ev = []
        for t in regs:
            x = recs[t].extra
            if x.get("inactive") or not x.get("domestic"):
                continue
            pl = recs[t].places
            if uf.find(t) == root or any(z and z in tz for _c, _s, z in pl) or any((c, s) in tcity for c, s, _z in pl):
                reg_ev.append(t)
        reg_dates = {recs[t].extra.get("formed") for t in reg_ev} - {None}
        inc_states = {recs[t].extra.get("reg_state") for t in reg_ev} - {None}
        inc_basis = "the company's state of incorporation (state registry)"
        if not inc_states:
            inc_states, inc_basis = sam_states, "the SAM registration's state"

        def score(g):
            x = recs[g].extra
            d = x.get("created")
            date_eq = 1 if d and (d in sam_dates or d in reg_dates) else 0
            jur_eq = 1 if x.get("jur_state") and x["jur_state"] in inc_states else 0
            place = 0
            for t in trecs:
                zip_ok, st = self.place_agree(g, t)
                place = max(place, 2 if zip_ok and st else 1 if zip_ok else 0)
            return (date_eq, jur_eq, place, GLEIF_REG_RANK.get(x.get("reg_status") or "", 0),
                    1 if x.get("ent_status") == "ACTIVE" else 0)

        def why(w, g):
            xw, xg = recs[w].extra, recs[g].extra
            if xg.get("successor") and xg["successor"] == xw.get("lei"):
                return "GLEIF names the other record as this one's successor"
            sw, sg = score(w), score(g)
            if sw[0] != sg[0]:
                basis = "SAM business start date" if xw["created"] in sam_dates else "state registry formation date"
                return "the other record's creation date (%s) equals the company's %s; this one's is %s" % (
                    xw["created"], basis, xg.get("created") or "not given")
            if sw[1] != sg[1]:
                return "the other record's legal jurisdiction (%s) is %s; this one's is %s" % (
                    xw["jur_state"], inc_basis, xg.get("jur_state") or "not a US state")
            if sw[2] != sg[2]:
                return ("the other record has the same street and ZIP5 as the company's record" if sw[2] == 2 else
                        "the other record has the same ZIP5 as the company's record")
            if sw[3] != sg[3]:
                return "registration %s over %s" % (xw.get("reg_status"), xg.get("reg_status") or "not given")
            return "entity %s over %s" % (xw.get("ent_status"), xg.get("ent_status") or "not given")

        # GLEIF's own successor pointers first: a record whose successor competes here loses to it
        leis = {recs[g].extra.get("lei"): g for g in comp}
        losers = {}
        for g in comp:
            w = leis.get(recs[g].extra.get("successor"))
            if w is not None and w != g:
                losers[g] = w
        rest = [g for g in comp if g not in losers]
        # a competitor already in the company's group (joined by an identifier) is the company's record
        inside = [g for g in rest if uf.find(g) == root]
        if inside:
            winners = inside[:1]
        else:
            top = max(score(g) for g in rest)
            winners = [g for g in rest if score(g) == top]
        if len(winners) == 1:
            w = winners[0]
            for g in rest:
                if g != w:
                    losers[g] = w
            for g, w in losers.items():
                r_ = why(w, g) if not inside or recs[g].extra.get("successor") == recs[w].extra.get("lei") else \
                    "it already shares an identifier with the company's records"
                self._bar(g, root, trecs, "review: a same-name record with closer evidence was preferred (%s)" % r_)
        else:
            for g, w in losers.items():
                self._bar(g, root, trecs, "review: a same-name record with closer evidence was preferred (%s)" %
                          why(w, g))
            for g in rest:
                self._bar(g, root, trecs, "review: %d same-name GLEIF records compete for this company and the "
                                          "evidence does not single one out" % len(rest))

    def _bar(self, g, root, trecs, ev):
        """GLEIF record g must not join the group of trecs by name; it is a candidate for it with evidence ev."""
        uf, recs = self.uf, self.recs
        t = trecs[0]
        rg = uf.find(g)
        uf.prof[rg]["bar"].append((t, ev))
        self.gleif_bar.append((g, t, ev))
        # the candidate link against the company, with the method the name join would have used
        meth, best = "name+state", None
        for x in trecs:
            zip_ok, _st = self.place_agree(g, x)
            if zip_ok:
                meth, best = "name+zip5", x
                break
            if {(c, s) for c, s, _z in recs[g].places if c and s} & {(c, s) for c, s, _z in recs[x].places if c and s}:
                meth, best = "name+city+state", x
        self.cands.append((g, best if best is not None else t, CONF_REVIEW, meth, ev))
        self.stats[meth + " refused (" + reason_key(ev) + ")"] += 1

    def hq_attach(self):
        """A company-level record that was refused against a non-headquarters registration joins the registration
        flagged as the headquarters when there is exactly one such group under its name in one of its states."""
        uf, recs = self.uf, self.recs
        hq_by_nm = collections.defaultdict(list)
        for r in recs:
            u = r.extra.get("uei")
            if u and u in self.hq_ueis and (r.ds, r.tbl) in SITE_UEI and r.nm:
                hq_by_nm[r.nm].append(r.i)
        sites = collections.defaultdict(list)           # (company-level record, name) -> sites it was refused against
        for c, key_nm, site in self.corp_blocked:
            sites[(c, key_nm)].append(site)
        seen = set()
        for c, key_nm, _site in self.corp_blocked:
            rc = uf.find(c)
            if (rc, key_nm) in seen or uf.ids[rc].get("uei"):
                continue
            seen.add((rc, key_nm))
            states = {st for _c, st, _z in recs[c].places if st}
            groups = collections.OrderedDict()
            for h in hq_by_nm.get(key_nm, []):
                if recs[h].state in states and uf.find(h) != rc:
                    groups.setdefault(uf.find(h), h)
            if len(groups) != 1:
                self.stats["name+state+hq none or several" if groups else "name+state+hq no hq in state"] += 1
                continue
            h = next(iter(groups.values()))
            rh = uf.find(h)
            # a registration with the same full name at the same ZIP was refused only by the company-level rule while
            # the headquarters registration's full name differs (INC vs CORP: possibly another corporation): that
            # registration is the closer match, so the record is not moved onto the headquarters (a state-only match)
            closer = [s for s in sites[(c, key_nm)] if uf.find(s) != rh and recs[s].sfx == recs[c].sfx and
                      self.place_agree(c, s)[0]] if recs[h].sfx != recs[c].sfx else []
            if closer:
                self.refuse(c, h, "name+state+hq", "review: a registration with the same full name at the same ZIP "
                                                   "is a closer match than the headquarters registration")
                continue
            if recs[c].form and recs[h].form and recs[c].form.isdisjoint(recs[h].form):
                self.refuse(c, h, "name+state+hq", "legal form differs")
                continue
            why = self.name_pair_refusal(h, c) or uf.conflict(c, h, True, key_nm, corp_check=False)
            if why:
                self.refuse(c, h, "name+state+hq", why)
                continue
            self.merge(h, c, CONF_NAME, "name+state+hq")

    def candidates(self):
        """Links that never merge: shared DUNS (0.85), distinctive name + state (0.75) and trade name + ZIP5 (0.6)."""
        uf, recs = self.uf, self.recs
        for key, lst in sorted(self.by_duns.items()):
            lst = sorted(set(lst), key=lambda i: recs[i].order())
            if len(lst) < 2 or len(lst) > 5:
                continue
            for x in range(1, len(lst)):
                seen = set()
                for i in lst[:x]:
                    ri = uf.find(i)
                    if ri == uf.find(lst[x]) or ri in seen:
                        continue
                    seen.add(ri)
                    why = uf.conflict(lst[x], i, False)
                    self.cands.append((lst[x], i, CONF_DUNS, "duns",
                                       "review: same DUNS" + ("; conflict: " + why if why else "")))
                    self.stats["duns candidate"] += 1
        by_ns = collections.defaultdict(list)
        for r in recs:
            if distinctive(r.nm):
                for _, st, _z in r.places:
                    if st:
                        by_ns[(r.nm, st)].append(r.i)
        for key, lst in by_ns.items():
            lst = sorted(set(lst), key=lambda i: recs[i].order())
            if len(lst) < 2 or len(lst) > 25:
                continue
            for x in range(1, len(lst)):
                j = lst[x]
                seen = set()
                for i in lst[:x]:
                    ri = uf.find(i)
                    if ri == uf.find(j) or ri in seen:
                        continue
                    seen.add(ri)
                    self.cands.append((j, i, CONF_NAME_STATE, "name+state", "review: same name in the same state"))
                    self.stats["name+state candidate"] += 1
                    if len(seen) >= 3:
                        break
        by_az = collections.defaultdict(list)
        for r in recs:
            for a in r.alts:
                for _c, _s, z in r.places:
                    if z:
                        by_az[(a, z)].append(r.i)
        for key, lst in by_az.items():
            others = sorted(set(self.by_nz.get(key, []) + lst), key=lambda i: recs[i].order())
            for j in lst:
                seen = set()
                for i in others:
                    ri = uf.find(i)
                    if i == j or ri == uf.find(j) or ri in seen:
                        continue
                    seen.add(ri)
                    self.cands.append((j, i, CONF_DBA, "dba+zip5", "review"))
                    self.stats["dba+zip5 candidate"] += 1
                    if len(seen) >= 3:
                        break


def widest_paths(recs, uf, edges):
    """Components; for each, the anchor (best core record) and, for each member, its strongest path from the anchor:
    conf = the weakest join on that path (the record's confidence), meth = the join that attached the record itself
    (the last edge of the path), via = (the record it joined, that edge's confidence), weak = the method of the weakest
    join on the path."""
    comps = collections.defaultdict(list)
    for r in recs:
        comps[uf.find(r.i)].append(r.i)
    conf = [0.0] * len(recs)
    meth = [None] * len(recs)
    via = [None] * len(recs)
    weak = [None] * len(recs)
    anchor_of = {}
    for root, members in comps.items():
        core = [i for i in members if recs[i].core]
        if not core:
            continue
        a = min(core, key=lambda i: recs[i].order())
        anchor_of[root] = a
        conf[a], meth[a] = 1.0, "anchor"
        if len(members) == 1:
            continue
        best = {a: 1.0}
        heap = [(-1.0, a)]
        done = set()
        while heap:
            c, i = heapq.heappop(heap)
            c = -c
            if i in done:
                continue
            done.add(i)
            for j, ec, m in edges.get(i, ()):
                nc = min(c, ec)
                if j not in done and (nc > best.get(j, -1) or (nc == best.get(j) and via[j] and ec > via[j][1])):
                    best[j] = nc
                    meth[j] = m
                    via[j] = (i, ec)
                    weak[j] = m if (ec <= c or weak[i] is None) else weak[i]
                    heapq.heappush(heap, (-nc, j))
        for i, c in best.items():
            conf[i] = c
    return comps, anchor_of, conf, meth, via, weak


ID_LABEL = {"uei": "UEI", "faa_cert": "FAA certificate", "dot": "USDOT number", "lei": "LEI", "mc": "MC docket",
            "cage": "CAGE code", "stateid": "state registry id"}


def link_evidence(recs, i, conf, meth, via, weak):
    """Plain description of the join that attached record i (the direct edge), and of the weakest hop on its path
    when that is weaker than the direct edge."""
    m = meth[i]
    if m == "anchor":
        return "anchor record"
    p, ec = via[i]
    r, o = recs[i], recs[p]
    other = "%s.%s" % (o.ds, o.tbl)
    if m in ID_LABEL:
        lab = ID_LABEL[m]
        if m == "stateid":
            st = sorted({t.split(":")[1] for t, v in r.ids if t.startswith("stateid:") and (t, v) in set(o.ids)})
            lab = "state registry id, %s" % (", ".join(st) or "?")
        txt = "shared identifier (%s) with a %s record" % (lab, other)
        if m == "stateid" and "gleif_lei" in (r.ds, o.ds):
            txt += " (the GLEIF registration-authority entity id)"
    else:
        forms = "legal forms differ" if r.form and o.form and r.form.isdisjoint(o.form) else \
            "legal forms agree where stated"
        q = suffix_quality(r.sfx, o.sfx)
        sfx = {"same": "same legal suffix" if r.sfx else "neither name states a legal suffix",
               "unstated": "one name states no legal suffix",
               "differs": "legal suffixes differ (%s vs %s)" % (" ".join(r.sfx), " ".join(o.sfx))}[q]
        zi = {z for _c, _s, z in r.places if z} & {z for _c, _s, z in o.places if z}
        street = r.skey and o.skey and r.skey == o.skey
        if m == "name+zip5":
            txt = "same normalised name and ZIP5 as a %s record; %s; %s" % (other, forms, sfx)
        elif m == "name+city+state":
            txt = "same normalised name, city and state as a %s record; %s; %s" % (other, forms, sfx)
        elif m == "name+state+hq":
            txt = ("same normalised name and state as the %s registration flagged as headquarters; %s; %s" %
                   (other, forms, sfx))
        else:
            txt = "%s with a %s record" % (m, other)
        if m != "name+zip5" and zi:
            txt += "; same ZIP5"
        if street:
            txt += "; same street"
    if round(conf[i], 2) < round(ec, 2):
        txt += "; the path to the anchor record passes a weaker %s join (%.2f)" % (weak[i], conf[i])
    return txt


ID_KEY_ORDER = ["uei", "faa_cert", "dot", "mc", "cage"]


def entity_id_for(recs, members):
    keys = []
    for i in members:
        for typ, v in recs[i].ids:
            if typ in ID_KEY_ORDER:
                keys.append("%d|%s:%s" % (ID_KEY_ORDER.index(typ), typ, v))
    if keys:
        k = sorted(keys)[0].split("|", 1)[1]
    else:
        r = min((recs[i] for i in members if recs[i].core), key=lambda r: (r.prio, r.nm or "", r.zip5 or ""))
        k = "name:%s|%s|%s" % (r.nm, r.state, r.zip5)
    return "e_" + hashlib.sha1(k.encode()).hexdigest()[:14]


def band(c):
    if c >= 0.99:
        return "1.00"
    if c >= 0.95:
        return "0.95-0.99"
    if c >= 0.9:
        return "0.90-0.94"
    if c >= 0.75:
        return "0.75-0.89"
    if c >= 0.6:
        return "0.60-0.74"
    return "<0.60"


# ------------------------------------------------------------------------------------------------ children
def child_links(conn, recs, members_eid, conf, meth):
    """Aircraft, awards and loans that follow a merged parent record: [(eid, ds, tbl, rid, method, conf)]."""
    owner_idx, rec_by_uei, rec_by_hash, borrower_idx = {}, {}, {}, {}
    for r in recs:
        if r.i not in members_eid:
            continue
        if r.ds == "faa_registry":
            owner_idx[(r.extra["name_key"], r.state)] = r.i
        elif r.ds == "usaspending_awards":
            if r.extra.get("uei"):
                rec_by_uei[r.extra["uei"]] = r.i
            for h in r.extra.get("hashes") or []:
                rec_by_hash[h] = r.i
        elif r.ds == "sba_loans" and r.extra.get("borrower_id"):
            borrower_idx[r.extra["borrower_id"]] = r.i
    out = []
    n = collections.Counter()
    for d in rows(conn, "faa_registry__aircraft", ["name", "state", "status_code"]):
        if d["status_code"] != "V" or not d["name"]:
            continue
        i = owner_idx.get((faa_name_key(d["name"]), d["state"]))
        if i is not None:
            out.append((members_eid[i], "faa_registry", "aircraft", d["_rid"], "child:owner_group", conf[i]))
            n["aircraft"] += 1
    for d in rows(conn, "usaspending_awards__awards", ["uei", "recipient_hash"]):
        i = rec_by_uei.get(clean_id(d["uei"], 12)) if d["uei"] else None
        if i is None:
            i = rec_by_hash.get(d["recipient_hash"])
        if i is not None:
            out.append((members_eid[i], "usaspending_awards", "awards", d["_rid"], "child:recipient", conf[i]))
            n["awards"] += 1
    for d in rows(conn, "sba_loans__loans", ["borrower_id"]):
        i = borrower_idx.get(d["borrower_id"])
        if i is not None:
            out.append((members_eid[i], "sba_loans", "loans", d["_rid"], "child:borrower", conf[i]))
            n["loans"] += 1
    log("child records following a merged parent:", dict(n))
    return out, n


def headquarters_ueis(conn):
    """UEIs that SAM or USAspending parent data names as a parent (a registration whose parent UEI is its own UEI is
    its company's headquarters registration)."""
    out = set()
    for t in ("sam_fpds_entities__entities", "usaspending_awards__recipients"):
        if has_table(conn, t) and "parent_uei" in table_cols(conn, t):
            for (p,) in conn.execute('SELECT DISTINCT parent_uei FROM "%s" WHERE parent_uei IS NOT NULL' % t):
                u = clean_id(p, 12)
                if u:
                    out.add(u)
    return out


def link_bands(link_iter):
    """{'merged 1.00': n, ..., 'candidate 0.75-0.89': n} from link rows (entity, ds, tbl, rid, method, conf, merged...)."""
    out = collections.Counter()
    for row in link_iter:
        out["%s %s" % ("merged" if row[6] else "candidate", band(row[5]))] += 1
    return dict(sorted(out.items()))


def rule_checks(recs, comps, eid_of_root, rs):
    """Counts that must be 0 after the round-2, round-3 and round-4 rules. Only a record's own name joins count; a record that
    joined by a shared identifier (for example a registry record and the GLEIF record that names its state id) is
    exempt."""
    accepted = rs.accepted
    name_m = ("name+zip5", "name+city+state", "name+state+hq")
    joined = collections.defaultdict(set)
    for a, b, _cf, m in accepted:
        joined[a].add(m)
        joined[b].add(m)
    c = collections.Counter()
    for root in eid_of_root:
        members = comps[root]
        forms = [recs[i].form for i in members if len(recs[i].form) == 1 and
                 (joined[i] & set(name_m) or not joined[i] - set(name_m))]
        cls = set().union(*forms) if forms else set()
        if "LTD" in cls and cls & {"CORP", "LLC"}:
            c["entities_joining_ltd_with_inc_or_llc_by_name"] += 1
        p = {"active": False}
        for i in members:
            x = recs[i].extra
            if (recs[i].ds, recs[i].tbl) != ("state_registries", "entities") and x.get("active"):
                p["active"] = True
        for i in members:
            r, x = recs[i], recs[i].extra
            if not joined[i] & set(name_m) or joined[i] - set(name_m):
                continue
            if r.ds == "gleif_lei" and x.get("foreign_jurisdiction"):
                c["foreign_gleif_records_merged_by_name"] += 1
            if r.ds == "gleif_lei" and x.get("gl_inactive"):
                c["inactive_gleif_records_merged_by_name"] += 1
            if r.ds == "state_registries" and x.get("inactive") and p["active"]:
                c["inactive_registry_records_merged_by_name_into_active_entities"] += 1
            if r.ds == "state_registries" and x.get("inactive"):
                c["inactive_registry_records_merged_by_name"] += 1
        duns = set()
        for i in members:
            duns |= {v for t, v in recs[i].ids if t == "duns"}
        if len(duns) > 1:
            c["entities_with_2plus_duns_padded"] += 1
    for a, b, _cf, m in accepted:
        # a GLEIF record and a SAM or USAspending registration whose names agree only without the suffix need a
        # shared ZIP or street on a city + state (or state) join
        if m in ("name+city+state", "name+state+hq") and rs.name_pair_refusal(a, b):
            c["name_joins_without_zip_or_street_and_suffix_mismatch"] += 1
        # no name join merges two names that both state a legal suffix and the suffixes differ, whatever the place
        if m in name_m and suffix_quality(recs[a].sfx, recs[b].sfx) == "differs":
            c["name_joins_with_differing_legal_suffix"] += 1
        # a registry record joined by the GLEIF registration-authority id must be active and of the GLEIF legal form
        if m == "stateid" and rs.stateid_refusal(a, b):
            c["stateid_joins_of_inactive_or_contradicting_registry_records"] += 1
    # a GLEIF record that lost to a same-name GLEIF record with closer evidence must not be in that company by name
    for g, t, _ev in rs.gleif_bar:
        if rs.uf.find(g) == rs.uf.find(t) and joined[g] and not joined[g] - set(name_m):
            c["gleif_records_merged_by_name_against_a_closer_same_name_record"] += 1
    # a chain of name joins (records linked only through name joins) must not carry two different stated suffixes:
    # 'X INC' -- 'X' -- 'X CORP' would merge INC and CORP through a name that states none
    adj = collections.defaultdict(list)
    for a, b, _cf, m in accepted:
        if m in name_m:
            adj[a].append(b)
            adj[b].append(a)
    seen = set()
    for start in adj:
        if start in seen:
            continue
        comp, stack = [], [start]
        seen.add(start)
        while stack:
            x = stack.pop()
            comp.append(x)
            for y in adj[x]:
                if y not in seen:
                    seen.add(y)
                    stack.append(y)
        if len({recs[x].sfx for x in comp} - {()}) >= 2:
            c["name_join_chains_with_two_stated_suffixes"] += 1
    for k in ("entities_joining_ltd_with_inc_or_llc_by_name", "foreign_gleif_records_merged_by_name",
              "inactive_gleif_records_merged_by_name",
              "gleif_records_merged_by_name_against_a_closer_same_name_record",
              "name_join_chains_with_two_stated_suffixes",
              "inactive_registry_records_merged_by_name_into_active_entities", "inactive_registry_records_merged_by_name",
              "name_joins_without_zip_or_street_and_suffix_mismatch", "name_joins_with_differing_legal_suffix",
              "stateid_joins_of_inactive_or_contradicting_registry_records", "entities_with_2plus_duns_padded"):
        c.setdefault(k, 0)
    return dict(c)


def moved_records(conn, link_rows, recs, rs):
    """Source records (not child rows) whose entity changed against the links table now in the database: a record
    moved when it is no longer merged or its entity's anchor record is another record. Grouped by the rule that
    refused its old join."""
    def anchors(link_iter):
        anc, eid_of = {}, {}
        for eid, ds, tbl, rid, m in link_iter:
            eid_of[(ds, tbl, rid)] = eid
            if m == "anchor":
                anc[eid] = (ds, tbl, rid)
        return {k: anc.get(e) for k, e in eid_of.items()}
    old = anchors(conn.execute("SELECT entity_id, dataset, tbl, rid, method FROM links WHERE merged=1 AND "
                               "method NOT LIKE 'child:%'"))
    new = anchors((eid, ds, tbl, rid, m) for eid, ds, tbl, rid, m, c, mg, ev, re_ in link_rows
                  if mg and not m.startswith("child:"))
    why = collections.defaultdict(set)
    for j, i, c, m, ev in rs.cands:
        for x in (j, i):
            why[(recs[x].ds, recs[x].tbl, recs[x].rid)].add(reason_key(ev.split("conflict: ", 1)[-1]))
    hq = {(recs[i].ds, recs[i].tbl, recs[i].rid) for a, b, cf, m in rs.accepted if m == "name+state+hq" for i in (a, b)}
    out, by_tbl = collections.Counter(), collections.Counter()
    for k, anc in old.items():
        if k in new and new[k] == anc:
            continue
        rs_ = why.get(k, set())
        lab = next((x for x in ("company-level record, not HQ", "foreign GLEIF record", "legal form differs",
                                "registry record inactive", "domestic registration in another state",
                                "registry formed after SAM start", "legal suffixes differ",
                                "group holds a differing suffix or form",
                                "registry record inactive (stateid)",
                                "registry type contradicts GLEIF legal form (stateid)",
                                "same suffix, ZIP5 and street match preferred",
                                "GLEIF vs SAM name without suffix, place differs",
                                "same-name same-ZIP registration preferred over HQ", "same-suffix match preferred",
                                "inactive GLEIF record", "same-name GLEIF record with closer evidence preferred",
                                "same-name GLEIF records tie on evidence",
                                "different duns") if x in rs_), None)
        if k in hq:
            lab = "joined the headquarters registration (name+state+hq)"
        out[lab or ("now a candidate or unlinked" if k not in new else "its entity's anchor changed")] += 1
        by_tbl["%s.%s" % k[:2]] += 1
    return {"records_whose_entity_changed": sum(out.values()), "by_reason": dict(out), "by_table": dict(by_tbl),
            "records_newly_merged": sum(1 for k in new if k not in old)}


def acq_fingerprint(conn):
    if not has_table(conn, "acq_targets"):
        return None
    c, s, m = conn.execute("SELECT count(*), total(score), max(rowid) FROM acq_targets").fetchone()
    return "%d|%.4f|%s" % (c, s, m)


# ------------------------------------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--rebuild", action="store_true", help="reload every stage table into the local database")
    ap.add_argument("--check-only", action="store_true",
                    help="resolve the tables already in the local database and print the counts and the changes "
                         "against the current entities and links; load nothing and write nothing")
    args = ap.parse_args()

    conn = build_db.open_db()
    if args.check_only:
        log("check only: stage files are not loaded and no table is written")
    else:
        loaded = build_db.load_stage(conn, args.rebuild)
        log("source tables:", len(loaded))
    if load_given_names:
        given, surnames = load_given_names(FAA_AIRCRAFT_STAGE)
    else:
        given, surnames = set(), set()
    log("person-name screen word lists (in memory only): %d given names, %d surnames" % (len(given), len(surnames)))

    rd = Reader(conn, given, surnames)
    recs = rd.read()
    log("records:", len(recs), dict(collections.Counter("%s.%s" % (r.ds, r.tbl) for r in recs)))
    log("records that read as a person (read and flagged, not left out):", sum(rd.persons.values()))

    hq_ueis = headquarters_ueis(conn)
    log("UEIs flagged as a parent or headquarters by SAM or USAspending parent data:", len(hq_ueis))
    rs = Resolver(recs, hq_ueis)
    rs.identifiers()
    log("after identifiers", dict(rs.stats))
    rs.gleif_competition()
    rs.names()
    rs.hq_attach()
    rs.candidates()
    log("join stats", dict(rs.stats))
    uf = rs.uf
    comps, anchor_of, conf, meth, via, weak = widest_paths(recs, uf, rs.edges)
    log("groups:", len(comps), "entities (groups with a core record):", len(anchor_of))

    # entity ids
    eid_of_root = {}
    used = set()
    for root in sorted(anchor_of, key=lambda r: recs[anchor_of[r]].order()):
        members = comps[root]
        eid = entity_id_for(recs, members)
        if eid in used:
            a = recs[anchor_of[root]]
            eid = "e_" + hashlib.sha1(("%s|%s|%s|%s" % (eid, a.ds, a.tbl, a.rid)).encode()).hexdigest()[:14]
        used.add(eid)
        eid_of_root[root] = eid
    members_eid = {}
    for root, eid in eid_of_root.items():
        for i in comps[root]:
            members_eid[i] = eid
    uei_eid, lei_eid = {}, {}
    for i, eid in members_eid.items():
        for t, v in recs[i].ids:
            if t == "uei":
                uei_eid[v] = eid
            elif t == "lei":
                lei_eid[v] = eid

    pchild = rd.person_children()
    log("child rows that belong to or name a person (flagged individual at publish, not left out):", dict(pchild))

    # entity rows
    ent_rows = []
    link_rows = []
    parent_n = collections.Counter()
    ind_n = collections.Counter()
    org_n = collections.Counter()
    for root, eid in eid_of_root.items():
        members = comps[root]
        mrecs = [recs[i] for i in members]
        core = [r for r in mrecs if r.core]
        top = min(core, key=lambda r: (r.prio, -conf[r.i], r.sortkey, r.rid))
        z = top.zip5 or next((r.zip5 for r in sorted(core, key=lambda r: r.order()) if r.zip5), None)
        ids = collections.OrderedDict()
        for r in sorted(mrecs, key=lambda r: r.order()):
            for t, v in r.ids:
                lst = ids.setdefault(t, [])
                if v not in lst:
                    lst.append(v)
        # state registry ids only from the registry records merged into the entity: a GLEIF record's
        # registration-authority id can point at a registry record that is only a candidate (merged away, inactive)
        reg_ids = collections.OrderedDict()
        for r in sorted(mrecs, key=lambda r: r.order()):
            if (r.ds, r.tbl) == ("state_registries", "entities"):
                for t, v in r.ids:
                    if t.startswith("stateid:"):
                        reg_ids.setdefault(t, v)
        state_ids = [{"state": t.split(":")[1], "id": v} for t, v in reg_ids.items()]
        lat = lon = geo = None
        for r in sorted(mrecs, key=lambda r: r.order()):
            if r.extra.get("lat") is not None and r.extra.get("lon") is not None:
                lat, lon, geo = float(r.extra["lat"]), float(r.extra["lon"]), r.extra.get("geo") or "source"
                break
        forms = sorted({c for r in mrecs if len(r.form) == 1 for c in r.form})
        own_ueis = set(ids.get("uei") or [])
        puei = pname = pubasis = None
        for r in sorted(mrecs, key=lambda r: (0 if r.ds == "sam_fpds_entities" else 1, r.order())):
            pu = r.extra.get("parent_uei")
            if (r.ds, r.tbl) in SITE_UEI and pu and pu not in own_ueis:
                puei, pubasis = pu, r.ds
                pname = r.extra.get("parent_name")
                break
        is_hq = 1 if own_ueis & hq_ueis else 0
        gdp = gup = None
        for r in sorted(mrecs, key=lambda r: r.order()):
            if r.ds == "gleif_lei":
                gdp, gup = r.extra.get("direct_parent_lei"), r.extra.get("ultimate_parent_lei")
                break
        parent, pbasis = None, None
        pcands = []
        for r in sorted(mrecs, key=lambda r: r.order()):
            if r.ds == "gleif_lei":
                pcands.append((0, "gleif_direct_parent", lei_eid.get(r.extra.get("direct_parent_lei"))))
                pcands.append((3, "gleif_ultimate_parent", lei_eid.get(r.extra.get("ultimate_parent_lei"))))
            elif r.ds == "sam_fpds_entities":
                pcands.append((1, "sam_parent_uei", uei_eid.get(r.extra.get("parent_uei"))))
            elif r.ds == "usaspending_awards":
                pcands.append((2, "usaspending_parent_uei", uei_eid.get(r.extra.get("parent_uei"))))
        for _, b, pe in sorted(pcands, key=lambda x: x[0]):
            if pe and pe != eid:
                parent, pbasis = pe, b
                break
        if parent:
            parent_n[pbasis] += 1
        min_conf = round(min(conf[i] for i in members), 2)
        # individual: every merged record reads as a person (none is an organisation); the basis is the anchor's,
        # else the first such record's
        pers = [r for r in sorted(mrecs, key=lambda r: (r is not top, r.order())) if r.extra.get("person")]
        indiv = 1 if len(pers) == len(mrecs) else 0
        ind_basis = "%s.%s:%s" % (pers[0].ds, pers[0].tbl, pers[0].extra["person"]) if indiv else None
        # a clear organisation signal (company-form word, business DBA, or for name-test flags an LEI, UEI, CAGE,
        # DUNS or state business registration) clears the flag; the row stays, individual_basis says what read as a
        # person and org_signal says what cleared it
        org_why = None
        if indiv:
            import org_signal as _osig
            org_why = _osig.org_signal(top.name, top.dba, ind_basis, {
                "lei": ids.get("lei"), "uei": ids.get("uei"), "cage": ids.get("cage"), "duns": ids.get("duns"),
                "state_registration": state_ids})
            if org_why:
                indiv = 0
                org_n[org_why.split(" ")[0] if not org_why.startswith("company") else "company-form word"] += 1
        ind_n[indiv] += 1
        ent_rows.append((eid, top.name, top.dba, top.street, top.city, top.state, z, lat, lon, geo,
                         (ids.get("uei") or [None])[0], (ids.get("cage") or [None])[0], (ids.get("dot") or [None])[0],
                         (ids.get("mc") or [None])[0], (ids.get("faa_cert") or [None])[0],
                         (ids.get("lei") or [None])[0], json.dumps(state_ids) if state_ids else None,
                         # identifiers not already in their own column: DUNS, and second values (MC dockets, CAGEs)
                         json.dumps({t: v for t, v in ids.items() if not t.startswith("stateid:") and
                                     (t not in ("uei", "cage", "dot", "mc", "faa_cert", "lei") or len(v) > 1)},
                                    sort_keys=True) if any(not t.startswith("stateid:") and
                                                           (t not in ("uei", "cage", "dot", "mc", "faa_cert", "lei") or
                                                            len(v) > 1) for t, v in ids.items()) else None,
                         "|".join(forms) or None, parent, pbasis, "%s.%s" % (top.ds, top.tbl),
                         json.dumps(sorted({r.ds for r in mrecs})), len(mrecs), min_conf,
                         puei, pname, pubasis, is_hq, gdp if gdp != (ids.get("lei") or [None])[0] else None,
                         gup if gup != (ids.get("lei") or [None])[0] else None, indiv, ind_basis, org_why))
        for r in mrecs:
            link_rows.append((eid, r.ds, r.tbl, r.rid, meth[r.i], round(conf[r.i], 2), 1,
                              link_evidence(recs, r.i, conf, meth, via, weak), eid))
    log("entities:", len(ent_rows), "with parent_entity_id:", dict(parent_n), "individual=1:", ind_n[1],
        "flags cleared by an organisation signal:", sum(org_n.values()), dict(org_n))

    # candidate links (never merged)
    cbest = {}
    for j, i, c, m, ev in rs.cands:
        ri, rj = uf.find(i), uf.find(j)
        if ri == rj:
            continue
        # a candidate is listed against the entity of the matched record; if the matched record is not in an entity,
        # the record and the matched record swap (one of them must be in an entity)
        if ri in eid_of_root:
            tgt, rec = eid_of_root[ri], recs[j]
            rec_eid = eid_of_root.get(rj)
        elif rj in eid_of_root:
            tgt, rec = eid_of_root[rj], recs[i]
            rec_eid = None
        else:
            continue
        key = (tgt, rec.ds, rec.tbl, rec.rid)
        if key not in cbest or c > cbest[key][0]:
            cbest[key] = (c, m, ev, rec_eid, recs[i], recs[j])
    cand_n = collections.Counter()
    for (tgt, ds, tbl, rid), (c, m, ev, rec_eid, ri, rj) in cbest.items():
        link_rows.append((tgt, ds, tbl, rid, m, c, 0, ev, rec_eid))
        cand_n[m] += 1
    log("candidate links (merged=0):", dict(cand_n))

    # match stats per pair
    ms = collections.Counter()
    for i, j, c, m in rs.accepted:
        a, b = sorted(["%s.%s" % (recs[i].ds, recs[i].tbl), "%s.%s" % (recs[j].ds, recs[j].tbl)])
        ms[(a, b, m, band(c), 1)] += 1
    for (tgt, ds, tbl, rid), (c, m, ev, rec_eid, ri, rj) in cbest.items():
        a, b = sorted(["%s.%s" % (ri.ds, ri.tbl), "%s.%s" % (rj.ds, rj.tbl)])
        ms[(a, b, m, band(c), 0)] += 1

    kids, kid_n = child_links(conn, recs, members_eid, conf, meth)
    for eid, ds, tbl, rid, m, c in kids:
        link_rows.append((eid, ds, tbl, rid, m, round(c, 2), 1, "follows its parent record", eid))
        parent_tbl = {"aircraft": "faa_registry.owners", "awards": "usaspending_awards.recipients",
                      "loans": "sba_loans.borrowers"}[tbl]
        ms[("%s.%s" % (ds, tbl), parent_tbl, m, band(c), 1)] += 1

    new_checks = rule_checks(recs, comps, eid_of_root, rs)
    summary = {"entities": len(ent_rows), "links_by_band": link_bands(link_rows),
               "candidates_by_method": dict(cand_n), "duns_too_short": dict(DUNS_SHORT),
               "refusals": {k: v for k, v in sorted(rs.stats.items()) if "refused" in k or "hq" in k},
               "rule_checks": new_checks}
    if has_table(conn, "entities") and has_table(conn, "links"):
        summary["before"] = {"entities": conn.execute("SELECT count(*) FROM entities").fetchone()[0],
                             "links_by_band": link_bands(conn.execute(
                                 "SELECT entity_id, dataset, tbl, rid, method, confidence, merged FROM links")),
                             "candidates_by_method": dict(conn.execute(
                                 "SELECT method, count(*) FROM links WHERE merged=0 GROUP BY method").fetchall())}
        summary["moved"] = moved_records(conn, link_rows, recs, rs)
    log("summary", json.dumps(summary, indent=1, sort_keys=True))
    if args.check_only:
        conn.close()
        print(json.dumps(summary, indent=1, sort_keys=True))
        return

    # write
    for t in ("entities", "links", "match_stats", "_resolve_meta", "_person_rows"):
        conn.execute('DROP TABLE IF EXISTS "%s"' % t)
    conn.execute("CREATE TABLE entities (entity_id TEXT PRIMARY KEY, name TEXT, dba TEXT, street TEXT, city TEXT, "
                 "state TEXT, zip5 TEXT, lat REAL, lon REAL, geo_precision TEXT, uei TEXT, cage TEXT, dot_number TEXT, "
                 "mc_number TEXT, faa_cert TEXT, lei TEXT, state_ids TEXT, ids TEXT, legal_form_class TEXT, "
                 "parent_entity_id TEXT, parent_basis TEXT, anchor_source TEXT, datasets TEXT, n_records INTEGER, "
                 "min_conf REAL, parent_uei TEXT, parent_uei_name TEXT, parent_uei_basis TEXT, is_hq INTEGER, "
                 "gleif_direct_parent_lei TEXT, gleif_ultimate_parent_lei TEXT, individual INTEGER, "
                 "individual_basis TEXT, org_signal TEXT)")
    conn.executemany("INSERT INTO entities VALUES (%s)" % ",".join("?" * 34), ent_rows)
    conn.execute("CREATE TABLE links (entity_id TEXT, dataset TEXT, tbl TEXT, rid INTEGER, method TEXT, "
                 "confidence REAL, merged INTEGER, evidence TEXT, record_entity_id TEXT)")
    conn.executemany("INSERT INTO links VALUES (?,?,?,?,?,?,?,?,?)", link_rows)
    conn.execute("CREATE TABLE match_stats (dataset_a TEXT, dataset_b TEXT, method TEXT, band TEXT, merged INTEGER, "
                 "links INTEGER)")
    conn.executemany("INSERT INTO match_stats VALUES (?,?,?,?,?,?)",
                     [(a, b, m, bd, mg, n) for (a, b, m, bd, mg), n in sorted(ms.items())])
    conn.execute("CREATE TABLE _person_rows (dataset TEXT, tbl TEXT, rid INTEGER, basis TEXT)")
    conn.executemany("INSERT INTO _person_rows VALUES (?,?,?,?)", rd.person_rows)
    conn.execute("CREATE INDEX ix_person_rows ON _person_rows(dataset, tbl, rid)")
    conn.execute("DROP TABLE IF EXISTS _person_dba")      # no longer written: trade names stay as published
    for sql in ("CREATE INDEX ix_links_entity ON links(entity_id)",
                "CREATE INDEX ix_links_src ON links(dataset, tbl, rid)",
                "CREATE INDEX ix_entities_name ON entities(name)", "CREATE INDEX ix_entities_uei ON entities(uei)",
                "CREATE INDEX ix_entities_parent ON entities(parent_entity_id)"):
        conn.execute(sql)

    # checks
    checks = {}
    checks["links_below_0.9_merged"] = conn.execute(
        "SELECT count(*) FROM links WHERE merged=1 AND confidence < 0.9").fetchone()[0]
    checks["dba_zip5_merged"] = conn.execute(
        "SELECT count(*) FROM links WHERE merged=1 AND method='dba+zip5'").fetchone()[0]
    for t in ("uei", "dot", "faa_cert", "lei", "duns"):
        n = 0
        for (ids,) in conn.execute("SELECT ids FROM entities WHERE ids IS NOT NULL"):
            if len(json.loads(ids).get(t) or []) > 1:
                n += 1
        checks["entities_with_2plus_" + t] = n
    n = 0
    for (s,) in conn.execute("SELECT state_ids FROM entities WHERE state_ids IS NOT NULL"):
        st = [x["state"] for x in json.loads(s)]
        if len(st) != len(set(st)):
            n += 1
    checks["entities_with_2plus_registry_records_in_one_state"] = n
    people = 0
    for sql in ("SELECT count(*) FROM links l JOIN faa_registry__aircraft a ON l.dataset='faa_registry' AND "
                "l.tbl='aircraft' AND a.rowid=l.rid WHERE a.is_person=1",
                "SELECT count(*) FROM links l JOIN fmcsa_census__carriers c ON l.dataset='fmcsa_census' AND "
                "l.tbl='carriers' AND c.rowid=l.rid WHERE c.individual_flag=1",
                "SELECT count(*) FROM links l JOIN fmcsa_census__brokers c ON l.dataset='fmcsa_census' AND "
                "l.tbl='brokers' AND c.rowid=l.rid WHERE c.individual_flag=1",
                "SELECT count(*) FROM links l JOIN sba_loans__borrowers b ON l.dataset='sba_loans' AND "
                "l.tbl='borrowers' AND b.rowid=l.rid WHERE upper(b.business_type)='INDIVIDUAL' OR b.is_person_name=1",
                "SELECT count(*) FROM links l JOIN sam_fpds_entities__entities s ON l.dataset='sam_fpds_entities' AND "
                "l.tbl='entities' AND s.rowid=l.rid WHERE s.sole_proprietor=1",
                "SELECT count(*) FROM links l JOIN faa_repair_stations__stations s ON "
                "l.dataset='faa_repair_stations' AND s.rowid=l.rid WHERE s.is_person_calc=1",
                "SELECT count(*) FROM links l JOIN gleif_lei__entities g ON l.dataset='gleif_lei' AND "
                "l.tbl='entities' AND g.rowid=l.rid WHERE g.category='SOLE_PROPRIETOR'"):
        try:
            people += conn.execute(sql).fetchone()[0]
        except Exception as e:      # noqa: BLE001
            log("check skipped:", e)
    checks["person_records_in_links"] = people         # a count, not a failure: persons are read since 2026-12-09
    checks["entities_individual"] = ind_n[1]
    checks.update(new_checks)
    log("checks", checks)

    meta = {"script": "data/public/fetch/resolve.py",
            "rules": __doc__.split("Merging (union-find; an entity is a connected group of merged records)")[1].strip(),
            "records_read": dict(collections.Counter("%s.%s" % (r.ds, r.tbl) for r in recs)),
            "person_rows_flagged": {"%s|%s" % k: v for k, v in sorted(rd.persons.items())},
            "person_child_rows": dict(pchild),
            "skipped_rows": dict(rd.skipped),
            "join_stats": dict(rs.stats),
            "entities": len(ent_rows),
            "entities_with_parent": dict(parent_n),
            "candidate_links": dict(cand_n),
            "child_links": dict(kid_n),
            "merged_records_by_band": dict(collections.Counter(band(conf[i]) for i in members_eid)),
            "attach_records_merged": dict(collections.Counter("%s.%s" % (recs[i].ds, recs[i].tbl)
                                                                for i in members_eid if not recs[i].core)),
            "checks": checks,
            "duns_too_short_not_used": dict(DUNS_SHORT),
            "hq_flagged_ueis": len(hq_ueis),
            "change_vs_previous_run": {k: summary[k] for k in ("before", "moved") if k in summary},
            "acq_targets_fingerprint_at_resolve": acq_fingerprint(conn)}
    conn.execute("CREATE TABLE _resolve_meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.executemany("INSERT INTO _resolve_meta VALUES (?,?)", [(k, json.dumps(v)) for k, v in meta.items()])
    conn.commit()
    conn.close()
    print(json.dumps({k: meta[k] for k in ("entities", "candidate_links", "child_links", "entities_with_parent",
                                            "merged_records_by_band", "attach_records_merged", "checks")}, indent=1))


if __name__ == "__main__":
    main()

"""Organisation signals that clear an individual flag (flagged, never dropped).

A row is flagged individual = 1 either because its source declares it a person or sole proprietor (SBA business type
INDIVIDUAL, FMCSA census individual flag, FAA registrant type 1, SAM structure 2J / sole proprietor, GLEIF
sole-proprietor legal form) or because its name reads as a person's name (the name test). The name test misreads some
companies ("PILOT FLYING J", "General Atomics", "FRITZ WINTER"), so a flag is cleared when the row carries a clear
organisation signal:

- always: a company-form word in the name or DBA (INC, LLC, CORP, LTD, LP, GMBH ...); more than a handful (over 5)
  of employees, power units, aircraft or federal contracts;
- name-test flags only: an LEI or a state business registration (a corporate filing).

Guard (owner-operators and individual aircraft owners are who the flag is for): one or two trucks, one aircraft, a
small contract, a UEI, CAGE or DUNS, or a DBA that is a trade name without a company-form word never clears a flag.
A source's own sole-proprietor declaration is overridden only by a company-form word or by size.

Nothing is dropped: clearing a flag only sets individual = 0 and records why in org_signal.
"""
import re

import resolve

FORM = set(resolve.LEGAL) | {"INCORPORATED", "CORPORATION", "COMPANY", "LIMITED", "SPA", "SAS", "KK", "OY", "AB",
                             "AS", "ASA", "SE", "PTE", "BHD", "SDN", "SRO", "SPZOO", "LLLP", "PLLC"}
# organisation types no person's name carries (a museum, club or church is never a sole proprietor's own name)
ORG_TYPE = {"MUSEUM", "ASSOCIATION", "ASSN", "FOUNDATION", "SOCIETY", "CLUB", "CHURCH", "UNIVERSITY", "COLLEGE",
            "INSTITUTE", "AUTHORITY", "COOPERATIVE", "COOP", "FEDERATION", "SCHOOL", "HOSPITAL",
            # government bodies; SHERIFF and COUNTY alone are left out: SHERIFF is also a surname ("SHERIFF CHRISTOPHER J")
            # and sole proprietors trade as "Orange County Electronics Service"; COUNTY counts only as "COUNTY OF"
            "DEPT", "DEPARTMENT", "COMMISSION", "DISTRICT"}
GOV_PHRASE = re.compile(r"\b(?:CITY|COUNTY|TOWN|VILLAGE|STATE|TOWNSHIP|BOROUGH) OF\b")
# foreign company forms, written as one word; the ones that read like initials or a word count only as the last token
FOREIGN = {"SRL", "SARL", "NV", "BV", "PLC", "PTY", "AG", "GMBH", "SPA", "SAS", "KK", "OY", "AB", "SA", "SL", "DOO", "DOOEL"}
FORM |= ORG_TYPE | FOREIGN
# the same forms written with dots (S.P.A., S.R.L., N.V., A.G., K.K.), counted only as the whole last token of the name,
# so dotted initials inside a person's name do not trip them
DOTTED_END = re.compile(r"(?:^|[\s,])((?:[A-Z]\.){2,5}[A-Z]?)\s*$")
DOTTED_FORMS = FOREIGN | {"LP", "LLP", "LLC", "PC", "PA", "LC"}
# letters that are also initials: counted only when written as one word or with dots (LP, L.P.), not "L P"
SPLIT_INITIALS = {"LP": r"\bL\.P\b", "LLP": r"\bL\.L\.P\b", "PC": r"\bP\.C\b", "PA": r"\bP\.A\b",
                  "LC": r"\bL\.C\b", "NA": r"\bN\.A\b"}
# "CO" and "NA" are too often initials or a state code inside a person's name to count on their own
FORM_WEAK = {"CO", "NA", "PA", "AS", "AB", "SA", "SE", "PC", "LC", "AG", "NV", "BV", "SL", "OY", "KK"}
BUSINESS = set(getattr(resolve, "BUSINESS_WORDS", ()))
# bases that are a source's own declaration (not the name test)
DECLARED = re.compile(r"business_type_individual|individual_flag|registrant_type_individual|registrant_type|"
                      r"sole.?propriet|:is_person$|carrier individual|broker individual|individual registrant|"
                      r"individual borrower|entity_structure|2J", re.I)
HANDFUL = 5
SIZE_KEYS = ("employees", "power_units", "aircraft", "contracts")


def tokens(s):
    return resolve._tokens(s) if s else []


def form_word(s):
    """The company-form word in s, else None. A weak form (CO, NA, PA ...) counts only as the last token."""
    t = tokens(s)
    if not t:
        return None
    raw = str(s).upper()

    def written(w):      # LP as one word or dotted (LP, L.P.), never two separate initials (L P)
        return w not in SPLIT_INITIALS or re.search(r"\b%s\b" % w, raw) or re.search(SPLIT_INITIALS[w], raw)
    m = DOTTED_END.search(raw.rstrip(" ."+chr(39)) + ("." if raw.rstrip().endswith(".") else ""))
    if m and m.group(1).replace(".", "") in DOTTED_FORMS:
        return m.group(1).replace(".", "")
    if GOV_PHRASE.search(raw):
        return GOV_PHRASE.search(raw).group(0)
    for w in t:
        if w in FORM and w not in FORM_WEAK and written(w):
            return w
    if t[-1] in FORM and written(t[-1]):
        return t[-1]
    return None


def business_dba(dba, name=None):
    """True when the DBA is a business name: it carries a business or company-form word and is not just the name."""
    if not dba:
        return False
    t = set(tokens(dba))
    if name and t == set(tokens(name)):
        return False
    return bool(t & (BUSINESS | FORM - FORM_WEAK))


def declared(basis):
    return bool(basis and DECLARED.search(str(basis)))


def org_signal(name=None, dba=None, basis=None, ids=None, sizes=None):
    """Why this flagged row reads as an organisation (short text), else None.

    ids: dict with any of lei, uei, cage, duns, state_registration (truthy = present).
    sizes: dict with any of employees, power_units, aircraft, contracts (numbers)."""
    w = form_word(name) or form_word(dba)
    if w:
        return "company-form word %s" % w
    for k in SIZE_KEYS:
        v = (sizes or {}).get(k)
        try:
            if v is not None and float(v) > HANDFUL:
                return "%s %s" % (k.replace("_", " "), int(float(v)))
        except (TypeError, ValueError):
            pass
    if not declared(basis):
        for k in ("lei", "state_registration"):
            if (ids or {}).get(k):
                return k.upper() if k != "state_registration" else "state business registration"
    return None

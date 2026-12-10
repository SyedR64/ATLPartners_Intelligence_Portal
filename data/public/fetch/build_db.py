#!/usr/bin/env python3
"""Builds the ATL public-data database: loads the staged tables, and writes the published copy and index.json.

Run (python3.9, standard library only, re-runnable), in this order:
  python3 data/public/fetch/build_db.py load [--rebuild]   # <cache>/stage/<ds>/*.jsonl.gz -> <cache>/stage/atl_public.sqlite
  python3 data/public/fetch/resolve.py                    # entities, links, match_stats (calls `load` itself)
  python3 data/public/fetch/score.py ...                  # acq_targets (scoring; reads entities and links)
  python3 data/public/fetch/build_db.py publish            # data/public/atl_public.sqlite.gz + data/public/index.json,
                                                           # and screens the name columns of data/public/web/*.json
  python3 data/public/fetch/build_db.py selftest           # the name allow-list's tests (publish runs them first)
  python3 data/public/fetch/build_db.py screen [db]        # read-only counts of what the allow-list would change
  python3 data/public/fetch/build_db.py wordlist           # rebuilds fetch/common_words.txt (only when the rule changes)
(<cache> is the public-data-cache folder next to the repository checkouts, outside git.)

load     Every staged table <cache>/stage/<ds>/<table>.jsonl.gz becomes <ds>__<table> in the local database (rowid =
         line number in the stage file; lists and objects as JSON text; booleans as 0/1). A table is reloaded only when
         its stage file changed (or with --rebuild). The local database keeps every staged row and is never published.
publish  Writes a slimmer copy for the site and Ask. Owner decision, 2026-12-09: registrant records are published as
         the publisher releases them, sole proprietors and individual registrants included (name, registered address,
         phone). Nothing is dropped, blanked or masked because a name reads as a person: rows a source marks as a person,
         individual or sole proprietor, and rows resolve.py lists in _person_rows, carry individual = 1 (tables that
         lack the column get it), so lists can be narrowed to organisations. Compliance and enforcement tables
         (names ending _diligence, faa_quarterly_enforcement, screening_list) still leave individuals out. The name
         allow-list (NameScreen) now only counts: every published name, trade name, name list and street is read and
         the counts per reason go to index.json (privacy), with an independent audit; neither stops the run. E-mail
         addresses are still stripped from every text value. The web files (data/public/web/*.json) are read the same
         way: no row is dropped, HTML entities in names are decoded, and a file keyed by faa_cert, dot_number, uei or
         lei gets an individual column from the published rows. The large registrant tables (REGISTRY_TABLES) go to a
         sixth file, atl_registry.sqlite.gz, loaded on first use; entities, links and acq_targets stay in the main file.
         acq_targets goes in with compact columns (dup_of and individual included) at the first cut of ACQ_LADDER that
         fits. The copy is
         gzipped to data/public/atl_public.sqlite.gz (at most 47 MB as one file; the run aborts above that) and
         data/public/index.json is written: one entry per dataset with a real ISO as-of date per source URL (the
         publisher's wording is kept in source_as_of_label), a licence_short made of whole sentences, every table with
         its row count and columns, exactly what the published copy omits, the privacy counts per table and per web
         file, the audit, and the match statistics.
"""
import argparse
import collections
import datetime as dt
import glob
import gzip
import hashlib
import html
import json
import os
import re
import sqlite3
import sys
import time
import unicodedata
import zlib

HOME = os.path.expanduser("~")
CACHE = os.path.join(HOME, "ATL", "public-data-cache")
STAGE = os.path.join(CACHE, "stage")
DB_PATH = os.path.join(STAGE, "atl_public.sqlite")
PUBLISH_PATH = os.path.join(STAGE, "atl_public_publish.sqlite")
PUBLIC = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
PROV_DIR = os.path.join(PUBLIC, "provenance")
WEB_DIR = os.path.join(PUBLIC, "web")
COMMON_WORDS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "common_words.txt")
INDEX_PATH = os.path.join(PUBLIC, "index.json")
GZ_PATH = os.path.join(PUBLIC, "atl_public.sqlite.gz")
GZ_MAX_BYTES = 47_000_000     # publish aborts above this: GitHub warns at 50 MB; our limit is 48 MB, kept with 1 MB margin
GZ_SLACK = 150_000            # room kept when the acq_targets cut is picked from size estimates
SCRIPT = "data/public/fetch/build_db.py"

T0 = time.time()


def log(*a):
    print("[%6.1fs]" % (time.time() - T0), *a, file=sys.stderr, flush=True)


# ------------------------------------------------------------------------------------------------ load
def stage_files():
    out = []
    for f in sorted(glob.glob(os.path.join(STAGE, "*", "*.jsonl.gz"))):
        ds = os.path.basename(os.path.dirname(f))
        tbl = os.path.basename(f)[:-len(".jsonl.gz")]
        out.append((ds, tbl, f))
    return out


def table_cols(conn, t):
    return [r[1] for r in conn.execute('PRAGMA table_info("%s")' % t)]


def has_table(conn, t):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone() is not None


def to_sql(v):
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (list, dict)):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    return v


INDEX_COLS = ("uei", "cage", "dot_number", "mc_number", "faa_cert", "lei", "n_number", "faa_id", "airport_code", "zip5",
              "name_key", "recipient_key", "award_key", "entity_id", "child_lei", "parent_lei", "borrower_id")


def load_stage(conn, rebuild=False):
    """Load changed stage files into the local database; returns [(ds, tbl, table, rows)]."""
    conn.execute("CREATE TABLE IF NOT EXISTS _loads (tbl TEXT PRIMARY KEY, file TEXT, bytes INTEGER, mtime REAL, "
                 "rows INTEGER, loaded TEXT)")
    loaded = []
    for ds, tbl, f in stage_files():
        t = "%s__%s" % (ds, tbl)
        st = os.stat(f)
        prev = conn.execute("SELECT bytes, mtime, rows FROM _loads WHERE tbl=?", (t,)).fetchone()
        if not rebuild and prev and prev[0] == st.st_size and abs(prev[1] - st.st_mtime) < 1 and has_table(conn, t):
            loaded.append((ds, tbl, t, prev[2]))
            continue
        log("loading", t, "(%.1f MB gz)" % (st.st_size / 1e6))
        conn.execute('DROP TABLE IF EXISTS "%s"' % t)
        cols, n, batch, ins = [], 0, [], None
        with gzip.open(f, "rt", encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                d = json.loads(line)
                if not cols:
                    cols = list(d.keys())
                    conn.execute('CREATE TABLE "%s" (%s)' % (t, ", ".join('"%s"' % c for c in cols)))
                new = [k for k in d if k not in cols]
                if new:
                    if batch:
                        conn.executemany(ins, batch)
                        batch = []
                    for k in new:
                        conn.execute('ALTER TABLE "%s" ADD COLUMN "%s"' % (t, k))
                        cols.append(k)
                    ins = None
                if ins is None:
                    ins = 'INSERT INTO "%s" (rowid, %s) VALUES (?, %s)' % (
                        t, ", ".join('"%s"' % c for c in cols), ", ".join("?" * len(cols)))
                n += 1
                batch.append([n] + [to_sql(d.get(c)) for c in cols])
                if len(batch) >= 5000:
                    conn.executemany(ins, batch)
                    batch = []
        if batch:
            conn.executemany(ins, batch)
        for c in cols:
            if c in INDEX_COLS:
                conn.execute('CREATE INDEX "ix_%s_%s" ON "%s" ("%s")' % (t, c, t, c))
        conn.execute("INSERT OR REPLACE INTO _loads VALUES (?,?,?,?,?,?)",
                     (t, os.path.relpath(f, CACHE), st.st_size, st.st_mtime, n, dt.date.today().isoformat()))
        conn.commit()
        loaded.append((ds, tbl, t, n))
    have = {x[2] for x in loaded}
    for (t,) in conn.execute("SELECT tbl FROM _loads").fetchall():
        if t not in have:
            conn.execute('DROP TABLE IF EXISTS "%s"' % t)
            conn.execute("DELETE FROM _loads WHERE tbl=?", (t,))
    conn.commit()
    return loaded


def open_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=OFF")
    conn.execute("PRAGMA synchronous=OFF")
    return conn


# ------------------------------------------------------------------------------------------------ word lists
# Word lists for the publish-time name allow-list (NameScreen, below) and its audit. Given names and surnames are
# counted in memory from the FAA registry stage file and never stored.
SCREEN_BUSINESS = set("""
INC INCORPORATED LLC LLLP LLP LP LTD LIMITED CORP CORPORATION CO COMPANY COMPANIES CIE PLLC PC PA PLC GMBH AG SA NV BV
SRL SPA AB AS OY KK PTY ULC LC LTDA SAS SARL SL SE KG OHG EV DOO SRO NA FSB SOCIEDAD SOCIETE
TRUST TRUSTEE TRUSTEES FOUNDATION ASSOCIATION ASSOC ASSOCIATES ASSOCIATED GROUP GRP HOLDINGS HOLDING PARTNERS
PARTNERSHIP VENTURES VENTURE ENTERPRISES ENTERPRISE INDUSTRIES INDUSTRY INDUSTRIAL INTERNATIONAL INTL GLOBAL WORLDWIDE
NATIONAL NATIONWIDE AMERICA AMERICAN AMERICAS USA US UNITED FEDERAL GOVERNMENT SERVICES SERVICE SVC SVCS SOLUTIONS
SYSTEMS SYSTEM TECHNOLOGIES TECHNOLOGY TECH TECHNICAL ENGINEERING ENGINEERS ENGINEERED CONSULTING CONSULTANTS CONSULTANT
MANAGEMENT MANUFACTURING MANUFACTURERS MFG PRODUCTS PRODUCT SUPPLY SUPPLIES SALES DISTRIBUTION DISTRIBUTORS DISTRIBUTING
LOGISTICS LOGISTIC TRANSPORT TRANSPORTATION TRANSPORTS TRUCKING TRUCKLINES FREIGHT EXPRESS CARGO SHIPPING DELIVERY
COURIER COURIERS MOVING MOVERS STORAGE WAREHOUSE WAREHOUSING CARRIER CARRIERS LINES LINE TRANSIT HAULING HAULERS
DISPATCH BROKERAGE BROKERS BROKER AVIATION AVIONICS AERO AEROSPACE AERONAUTICS AERONAUTICAL AIR AIRCRAFT AIRLINE
AIRLINES AIRWAYS AIRPORT AIRPARK JET JETS FLIGHT FLYING HANGAR HELICOPTERS HELICOPTER ROTORCRAFT DEFENSE DEFENCE
SECURITY ELECTRIC ELECTRICAL ELECTRONICS ELECTRONIC MECHANICAL MACHINE MACHINING MACHINES MACHINERY TOOL TOOLS
TOOLING PRECISION METALS METAL STEEL ALUMINUM IRON WIRE FABRICATION FABRICATORS FABRICATING CONSTRUCTION CONTRACTORS
CONTRACTOR CONTRACTING BUILDERS BUILDING DESIGN DESIGNS LABS LAB LABORATORY LABORATORIES RESEARCH SCIENCES SCIENCE
SCIENTIFIC ANALYTICS DATA SOFTWARE NETWORKS NETWORK COMMUNICATIONS TELECOM MEDIA MARINE MARITIME ENERGY POWER OIL GAS
FUEL FUELS PETROLEUM PROPANE MEDICAL HEALTH HEALTHCARE CLINIC HOSPITAL PHARMACY DENTAL UNIVERSITY COLLEGE INSTITUTE
SCHOOL ACADEMY CENTER CENTRE CHURCH MINISTRIES MINISTRY COUNTY CITY STATE DEPARTMENT AUTHORITY DISTRICT COMMISSION
COUNCIL BOARD AGENCY OFFICE BUREAU COOPERATIVE COOP CLUB SOCIETY LEAGUE INSTRUMENTS INSTRUMENT CONTROLS DYNAMICS OPTICS
PHOTONICS ROBOTICS AUTOMATION DEVICES COMPONENTS PARTS EQUIPMENT RENTAL RENTALS LEASING LEASE CAPITAL FINANCIAL
FINANCE BANK BANCORP INVESTMENTS INVESTORS INSURANCE REALTY PROPERTIES PROPERTY LAND DEVELOPMENT RESOURCES SUPPORT
OPERATIONS STRATEGIES STRATEGIC ADVISORS ADVISORY ANALYSIS TRAINING EDUCATION LEARNING STUDIOS STUDIO PRODUCTIONS WORKS
SHOP SHOPS STORE STORES MART MARKET MARKETS FARM FARMS RANCH DAIRY CATTLE ORCHARDS NURSERY MOTORS MOTOR AUTO AUTOS
AUTOMOTIVE TIRE TIRES TRUCK TRUCKS TRAILER TRAILERS TOWING EXCAVATING EXCAVATION PAVING CONCRETE PLUMBING HEATING
COOLING ROOFING PAINTING LANDSCAPING CLEANING JANITORIAL MAINTENANCE REPAIR REPAIRS WELDING CASTINGS FOUNDRY FORGE
FORGING PLATING COATINGS FINISHING PLASTICS CHEMICAL CHEMICALS PACKAGING PRINTING PRESS GRAPHICS SIGNS MARKETING
ADVERTISING STAFFING PERSONNEL RECYCLING SALVAGE WASTE ENVIRONMENTAL SAFETY FIRE ALARM LUMBER HARDWARE MILLS MILL
FOODS FOOD BAKERY RESTAURANT CAFE GRILL HOTEL HOTELS INN MOTEL SPACE SATELLITE MISSILE MUNITIONS ARMS ARMOR TACTICAL
OUTFITTERS CORPS PROJECT PROJECTS JV JOINT CHARITIES CHARITY ARCHITECTS ARCHITECTURE OBSERVATORY PSC GCE SONS BROTHERS
BROS DAUGHTERS FAMILY ESTATES HOMES HOME LAW LEGAL ACCOUNTING TAX MOBILE PRO PROS ELITE PREMIER SUPERIOR QUALITY
EXPRESSWAY WORLD UNLIMITED SPECIALTIES SPECIALTY SPECIALISTS CUSTOM CONTRACT CONTRACTS GENERAL ALLIANCE NORTHERN
SOUTHERN EASTERN WESTERN CENTRAL PACIFIC ATLANTIC GULF MOUNTAIN VALLEY COAST COASTAL REGIONAL METRO NORTH SOUTH EAST
WEST CNC FACTORY WATER DIESEL PUMP PUMPS BALLOON BALLOONS READY MIX PROFESSIONAL PROFESSIONALS ASOCIADOS INGENIEROS
INDUSTRIE INDUSTRIES FILS SAL LDA CSP SMPC SHPK SPRL BVBA OOO ZAO PT TBK SDN BHD APS OU SIA UAB KFT AD EOOD OOD SCA
SCS SNC CV VOF EIRELI SC SCC SRLS UG KGAA DANMARK DEUTSCHLAND NORGE SVERIGE SUOMI FRANCE ITALIA ESPANA NEDERLAND UK
CANADA MEXICO JAPAN KOREA CHINA INDIA AUSTRALIA SON MEMORIAL FUND POLICE SHERIFF DIVISION TOWN VILLAGE PARISH
TOWNSHIP BOROUGH
""".split())
SCREEN_BUSINESS |= set("""MICROWAVE MAID MAIDS HAULAGE INTEL VENTS MOVES CONSOLIDATION FLORAL FLORIST MOULDING MOLDING TOURS
TOUR GRAIN FLEET POULTRY SHIP WINE WINES CRANES PULLEY PINNACLE HARVEST XPRESS TITAN GUARD COLONY ELECTRO PURE HAPPY
UNIVERSITY COLLEGE CA INVERSIONES SUMINISTROS SERVICIOS COMERCIAL INTERMODAL TEMP""".split())
SCREEN_SUFFIXES = {"JR", "SR", "II", "III", "IV", "MD", "DDS", "DVM", "PHD", "DR", "MR", "MRS", "MS", "MISS", "ESQ",
                   "CPA", "PE", "RN"}
# Words that turn up in the FAA registrant name fields but are not given names.
NOT_GIVEN = {"OF", "THE", "AND", "PENDING", "REPORTED", "SALE", "DECEASED", "ESTATE", "DBA", "AKA", "FKA", "TR", "ETAL",
             "ET", "AL", "UNKNOWN", "NONE", "REGISTRATION", "EXPIRED", "CANCELLED", "REVOKED", "LIVING", "REVOCABLE",
             "IRREVOCABLE", "TRUSTEE", "TRUST", "LA", "LE", "LES", "DE", "DA", "DI", "DU", "EL", "VAN", "VON", "ST"}
SHORT_GIVEN = {"AL", "ED", "JO", "BO"}      # the only two-letter words accepted as given names
# Given names that are also ordinary words or places; alone they do not make a name personal.
WORDLIKE_GIVEN = set("""
AMBER ANGEL APRIL AUGUST AUSTIN AUTUMN BILL BISHOP CHARLOTTE DIXIE RED WAY BLAZE BLUE BRANDY BROOK BROOKE CANDY CAROLINA CHANCE CHASE CHERRY
CHRISTIAN CLAY CLIFF COLE CRYSTAL DAKOTA DALE DALLAS DAWN DEAN DENVER DESTINY DIAMOND DOLLAR DUKE EARL EASTON FAITH
FIELD FORD FOREST FRANKLIN GAY GEM GEORGIA GLEN GOLD GRACE GRANT HARMONY HAZEL HEATH HOPE HOUSTON HUNTER IVY JADE
JASMINE JEWEL JORDAN JOY JUNE JUSTICE KING LANE LANCE LIBERTY LILY MAJOR MARSHALL MASON MAX MAY MERCEDES MERCY MILES
MONTANA NEVADA NORMAN OCEAN PARIS PARK PEARL PRINCE RAY REED RIVER ROCK ROCKY ROSE ROYAL RUBY SAGE SKY SKYLER STAR
STERLING STONE STORM SUMMER SUNNY TANNER TRINITY TUCKER TYLER VIRGINIA VICTORY WARD WOOD WOODY YOUNG QUEST VEGAS
CODA WORTH INDY LOCH SHY VIAL BUENO
""".split())
# Common given names that the FAA registrant counts can miss (added to the counted list; plain first names only).
EXTRA_GIVEN = set("""
AARON ABDUL ADRIAN AHMED AISHA ALEJANDRO ALI ALICIA ALMA AMIT ANA ANDRES ANH ANIL ARMANDO ARTURO BAO BEATRIZ BLANCA
CARLOS CARMEN CESAR CHEN CLAUDIA CRISTINA DIEGO DMITRI DONG DUC EDUARDO EFRAIN ELENA ELIAS EMMANUEL ENRIQUE ERNESTO
ESTEBAN FABIAN FARID FATIMA FERNANDO FRANCISCO GABRIEL GERARDO GUADALUPE GUILLERMO GUSTAVO HAMID HASSAN HECTOR HUGO
HUNG HUY IBRAHIM IGOR IRINA ISABEL ISMAEL IVAN JAVIER JESUS JORGE JOSE JUAN JULIO KHALID KIM KUMAR LAKSHMI LEI LIN
LORENA LUCIA LUIS MAHMOUD MANUEL MARCO MARIA MARIANA MARICELA MARIO MARISOL MIGUEL MINH MOHAMMED MOHAMMAD MUHAMMAD
NAM NGOC NGUYEN OLGA OMAR ORLANDO OSCAR PABLO PEDRO PRIYA RAFAEL RAJ RAJESH RAMIRO RAMON RAUL REYNALDO RICARDO ROBERTO
RODOLFO ROGELIO ROSA RUBEN SALVADOR SANJAY SANTIAGO SERGEI SERGIO SUNIL TAREK THANH TUAN VICTOR VIKRAM VLADIMIR WEI
XAVIER YAN YOLANDA YUSUF ZHANG ADRIANA ALBERTO ALEJANDRA ALFREDO AMADO ANGELICA ANTONIO ARACELI BENITO CAMILA
CATALINA CONSUELO DANIELA DOLORES ELISA EMILIO ESPERANZA EUGENIO FAUSTO FELIPE GILBERTO GLORIA GONZALO GRACIELA HUMBERTO
IGNACIO INES JACINTO JAIME JOAQUIN LETICIA LORENZO LUCIANO MARCELA MARCELINO MAURICIO MERCEDES NICOLAS NORMA OCTAVIO
PATRICIA RAQUEL REFUGIO ROCIO RODRIGO ROSARIO SILVIA SOCORRO TERESA VERONICA VICENTE ADEL AMIR ANKIT ARJUN DEEPAK
GANESH HARISH KAVITA MANISH NAVEEN PRAKASH RAHUL RAVI SURESH VIJAY ANDRZEJ BOGDAN DARIUSZ DRAGAN GORAN JANUSZ MILAN
NIKOLA PIOTR TOMASZ ZORAN DANIELE FABIO GIUSEPPE LUCA MASSIMO PAOLO STEFANO HUONG LAN LINH MAI THU TRANG HIROSHI
KENJI TAKESHI YUKI JUN MIN SEUNG YOUNG
""".split())
# Firms named after people whose names carry no business word; a name that starts with one of these is a firm.
KNOWN_FIRMS = tuple(tuple(f.split()) for f in (
    "JOHN DEERE", "DOUGLAS AIRCRAFT", "MCDONNELL DOUGLAS", "MARTIN MARIETTA", "LOCKHEED MARTIN", "HARLEY DAVIDSON",
    "MORGAN STANLEY", "PARKER HANNIFIN", "ROLLS ROYCE", "PRATT WHITNEY", "ALLEN BRADLEY", "BOOZ ALLEN", "BAKER HUGHES",
    "DELOITTE TOUCHE", "ERNST YOUNG", "GRANT THORNTON", "CHARLES SCHWAB", "EDWARD JONES", "WALT DISNEY", "HOWARD HUGHES",
    "PETER KIEWIT", "NORTHROP GRUMMAN", "CURTISS WRIGHT", "HAMILTON SUNDSTRAND", "STANLEY BLACK", "ROCKWELL COLLINS",
    "BELL TEXTRON", "PIPER SANDLER", "RAYMOND JAMES", "WELLS FARGO", "JOHNSON MATTHEY", "MARSH MCLENNAN",
    "ARTHUR ANDERSEN", "BOOZ ALLEN HAMILTON", "DOUGLAS DYNAMICS", "RUSSELL STOVER", "GRUMMAN", "HUGHES", "J B HUNT",
    "C H ROBINSON", "A O SMITH", "J M SMUCKER", "W R GRACE", "A G EDWARDS", "R R DONNELLEY", "H B FULLER",
    "S C JOHNSON", "J C PENNEY", "T ROWE PRICE", "L L BEAN", "A T KEARNEY", "C R BARD", "E W SCRIPPS",
    "W W GRAINGER", "J P MORGAN", "R J REYNOLDS", "H J HEINZ", "B F GOODRICH", "E I DU PONT", "J R SIMPLOT"))
SCREEN_STREET_WORDS = set("""
PO BOX POB PMB RR HC RT RTE ROUTE ROAD RD HWY HIGHWAY STREET ST AVENUE AVE BLVD BOULEVARD DRIVE DR LANE LN WAY COURT CT
PLACE PL PLAZA SQUARE SUITE STE UNIT APT APARTMENT BLDG BUILDING FLOOR FL ROOM RM HANGAR TERMINAL GATE PIER DOCK BAY
LOT SPACE TRAILER TOWER WING DEPT FM CR SR US INTERSTATE PARKWAY PKWY CIRCLE CIR TRAIL TRL PIKE TURNPIKE EXPRESSWAY
ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT NINE TEN NORTH SOUTH EAST WEST RURAL STAR GENERAL DELIVERY HOUSE HEIGHTS PARK
CENTRE COURT ESTATE MANOR HALL GARDENS GARDEN VILLAGE VIEW VIEWS FIELD AIRFIELD ISLAND BEACH SPRINGS FALLS HILLS HILL
SAN SANTA SANTO SAINT FORT PORT MOUNT MT LAKE NEW LOS LAS LA LE EL DEL DE DI DA DU VAN VON COND CONDOMINIO CENTRO
RUE VIA VIALE CALLE AVENIDA AV AVDA CARRERA CRA CARR CARRETERA STRASSE STR VEI VEJ VAG WEG LAAN PLEIN STRAAT PLATZ
ALLEE CHEMIN CORSO PIAZZA LARGO RUA ESTRADA PRAZA CALZADA CAMINO PASEO COLONIA COL BO BARRIO URB URBANIZACION SECTOR
MAH MAHALLESI SK SOKAK SOKAGI CAD CADDESI BULVARI ULICA UL PROSPEKT KM LOTE MANZANA EDIF EDIFICIO BLOCK BLOK NAVE
POLIGONO ZONA PARQUE QUINTA FRACC FRACCIONAMIENTO ESQ ESQUINA ENTRE NUM NO NR NRO NUMERO RRUGA RONDA PASEO
AEROPUERTO AEROPORT AEROPORTO AEROPORTUL FLUGHAFEN LUCHTHAVEN INTERNACIONAL INTERNATIONAL
""".split())

STREET_SUFFIXES = ("STRASSE", "STRAAT", "STR", "WEG", "GASSE", "VEJ", "VEIEN", "GATAN", "GATA", "VAGEN", "LAAN",
                   "PLEIN", "PLATZ", "BULVAR", "CADDESI", "SOKAK", "ULICA")


def _street_word(w):
    return w in SCREEN_STREET_WORDS or (len(w) > 5 and w.endswith(STREET_SUFFIXES))


SCREEN_DBA = re.compile(r"[\s,;]+(?:D\s*[/.]?\s*B\s*[/.]?\s*A|F\s*[/.]?\s*K\s*[/.]?\s*A|A\s*[/.]?\s*K\s*[/.]?\s*A|T\s*/\s*A|"
                        r"DOING\s+BUSINESS\s+AS|TRADING\s+AS)\.?(?=[\s,:;]|$)")
SCREEN_DBA_I = re.compile(SCREEN_DBA.pattern, re.I)
CARE_OF = re.compile(r"(?:^|(?<=[\s,;(\-/]))(?:C\s*/\s*[O0]|C\\O|CARE\s+OF|ATTN|ATTENTION|ATT:|ATTN\.)(?![A-Z])[:.]?\s*",
                     re.I)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def _ascii(s):
    """ASCII text with HTML entities decoded (&amp; -> &, &#39; -> '), case kept."""
    return unicodedata.normalize("NFKD", html.unescape(str(s))).encode("ascii", "ignore").decode()


def _fold(s):
    return _ascii(s).upper()


def _hyphen_join(s):
    """Letters joined by a hyphen become one word (JACKSON-SHAW -> JACKSONSHAW, TSOF-S -> TSOFS)."""
    return re.sub(r"(?<=[A-Za-z])-(?=[A-Za-z])", "", s)


def _words(s):
    """Upper-case ASCII words. Dotted and slashed legal forms are closed up first (P.C. -> PC, L.L.C. -> LLC,
    A/S -> AS), hyphen-joined words become one word, and other dots are spaces."""
    s = re.sub(r"\b([A-Z])/([A-Z])\b", r"\1\2", _fold(s))
    s = re.sub(r"\b((?:[A-Z]{1,2}\.)+[A-Z]{1,2}\.?)(?=[\s,;)]|$)", lambda m: m.group(1).replace(".", ""), s)
    s = re.sub(r"(?<=[A-Z0-9])-(?=[A-Z0-9])", "", s).replace("'", "").replace(".", " ")
    return [t for t in re.split(r"[^A-Z0-9]+", s) if t]


def load_name_lists(faa_aircraft_path=None, min_given=2, min_surname=3):
    """(given names, surnames, loose given names) counted in memory from the FAA registry stage table. Individual
    registrants (registrant type 1) are published as 'SURNAME GIVEN MIDDLE'. A word is a given name when it is the
    second or third word at least min_given times and not four times more often the first word (the surname); the
    loose list drops that last condition (the publish audit uses it, so it does not share the screen's list). A
    surname is a first word at least min_surname times. Words of business names never count: legal, industry and
    government words, and trade words (in at least 3 names of corporations, LLCs, partnerships or government owners
    and at least five times as often there as in names of individuals or co-owners, e.g. MUSEUM, EAGLE, SILVER).
    Nothing is stored."""
    path = faa_aircraft_path or os.path.join(STAGE, "faa_registry", "aircraft.jsonl.gz")
    first, last = collections.Counter(), collections.Counter()
    ind, corp = collections.Counter(), collections.Counter()
    if os.path.exists(path):
        with gzip.open(path, "rt", encoding="utf-8") as g:
            for line in g:
                r = json.loads(line)
                rt = r.get("registrant_type")
                toks = [t for t in re.split(r"[^A-Z]+", (r.get("name") or "").upper()) if t]
                if rt in ("2", "3", "5", "7", "8"):
                    corp.update(set(toks))
                    continue
                ind.update(set(toks))
                if rt != "1" or len(toks) < 2:
                    continue
                last[toks[0]] += 1
                for t in toks[1:3]:
                    if len(t) > 1:
                        first[t] += 1
    trade = {k for k, v in corp.items() if v >= 3 and v >= 5 * ind.get(k, 0)}
    bad = SCREEN_BUSINESS | SCREEN_SUFFIXES | NOT_GIVEN | LEGAL_FORMS | LEGAL_FORMS_LAST | INDUSTRY_WORDS | GOV_WORDS \
        | trade

    def ok(g):
        return g not in bad and (len(g) > 2 or g in SHORT_GIVEN)
    given = {k for k, v in first.items() if v >= min_given and v * 4 >= last.get(k, 0)} | EXTRA_GIVEN
    loose = {k for k, v in first.items() if v >= min_given} | EXTRA_GIVEN | WORDLIKE_GIVEN
    surnames = {k for k, v in last.items() if v >= min_surname and k not in bad and len(k) > 1}
    return {g for g in given if ok(g)}, surnames, {g for g in loose if ok(g)}


# ------------------------------------------------------------------------------------------------ name allow-list
# The publish-time privacy rule. A name is published only when is_business_name() says it reads as a business:
#   1. it has a legal-form word (LLC, INC, CORP, CO, COMPANY, LTD, LP, LLP, PLLC, PC, PLC, GMBH, N.A., BANK, ...),
#      unless its only legal form is '& CO' / 'AND COMPANY' after a given name and a non-dictionary word (a person's
#      full name followed by '& CO.'), or
#   2. it has an industry word (TRUCKING, AVIATION, SERVICES, ...), no other word of it is a given name, the other
#      words are not a 'LAST FIRST [M]' or 'SURNAME X' shape, it carries no JR/SR suffix after a name, AND every word
#      that is not an industry or business word, AND/&/OF/THE, a US state name or code, a compass word or a number is
#      a common English word (common_words.txt) or a 2-4 letter all-caps acronym without dots that is not a given
#      name or surname; single letters and dotted initials (J., R.D., J.B.) reject the name, and so do SONS,
#      DAUGHTERS, BROTHERS or BROS after a word that is not a common word, or
#   3. its own source codes it as a government body or public institution and it has an industry or government word.
# Only the legal name counts: text after DBA/AKA/FKA/T/A, after C/O or ATTN, and in brackets is ignored. Everything
# else is not published (the row is dropped; a trade name or other name column is blanked). A 'FIRST LAST LLC' is a
# legal entity and stays; 'FIRST LAST', 'FIRST LAST DBA X', 'FIRST LAST TRUCKING' and 'FIRST LAST & CO.' do not.
# Trade names (dba columns) are never legal entities: they pass only by rule 2 (a legal form in them is ignored).
# Multi-party names (role labels such as (EPC) and (OC), C/O, AND, &, /, comma parts) are split first and every part is
# judged (NameScreen.parties, person_part): one person-shaped part drops the whole row. is_publishable_name() and
# is_publishable_dba() (below) expose the screen to score.py.
LEGAL_FORMS = set("""
LLC LLLP LLP LP INC INCORPORATED CORP CORPORATION CORPORATIONS CO COMPANY COMPANIES LTD LIMITED PLLC PC PLC GMBH
BANK BANCORP BANCSHARES ASSOCIATION PARTNERSHIP LC SARL LTDA PTY BHD SDN KFT OOO BVBA SPRL EIRELI ULC
KGAA SOCIEDAD SOCIETE SOCIETA AKTIENGESELLSCHAFT AKTIEBOLAG AKTIESELSKAB GESELLSCHAFT LTEE LIMITEE LIMITADA LDA
SIRKETI PJSC OJSC CJSC OYJ
""".split())
# Spaced or dotted legal forms that the word split does not close up: L L C, L.L.P, P L L C, S.A. DE C.V.,
# S. DE R.L., SP. Z O.O., CREDIT UNION, ANONIM SIRKETI.
LEGAL_FORM_RE = re.compile(
    r"(?<![A-Z])(?:P\W{0,2})?L\W{0,2}L\W{0,2}[CP](?![A-Z])|(?<![A-Z])L\W{0,2}L\W{0,2}L\W{0,2}P(?![A-Z])"
    r"|\bS\W{0,2}A\W{0,2}(?:P\W{0,2}I\W{0,2})?(?:B\W{0,2})?DE\s+C\W{0,2}V\b|\bS\W{0,2}DE\s+R\W{0,2}L\b"
    r"|\bSP\W{0,2}Z\s+O\W{0,2}O\b"
    r"|\bCREDIT\s+UNION\b|\bANONIM\s+SIRKETI\b", re.I)
# Short legal forms count only as the last word, after a word longer than one letter, and when no word is a given name
# ('BANK OF X N.A.', 'X AG', 'X S.A.', 'X S.R.L.'); elsewhere they are too easily initials.
LEGAL_FORMS_LAST = {"NA", "AG", "SA", "BV", "NV", "AB", "AS", "OY", "KG", "SRL", "SPA", "SAS", "SAU", "SRO", "LDA",
                    "PTE", "PVT", "JSC"}
INDUSTRY_WORDS = set("""
TRUCKING TRUCKLINES TRUCKLINE TRUCK TRUCKS TRANSPORT TRANSPORTS TRANSPORTATION TRANSIT LOGISTICS LOGISTIC FREIGHT
FREIGHTWAYS FREIGHTLINES EXPRESS XPRESS CARRIER CARRIERS HAULING HAULERS HAULER HAULAGE CARGO SHIPPING DELIVERY
DELIVERIES COURIER COURIERS MOVING MOVERS DISPATCH DISPATCHING BROKERAGE BROKERS BROKER INTERMODAL DRAYAGE TOWING
TRAILER TRAILERS FLEET LINES TANKERS TANKER BUS BUSES COACH COACHES LIMOUSINE AMBULANCE
AVIATION AVIONICS AERO AERONAUTICS AERONAUTICAL AEROSPACE AIR AIRCRAFT AIRLINE AIRLINES AIRWAYS AIRPORT AIRPARK
AIRMOTIVE AIRFRAME AIRFRAMES JET JETS JETCENTER FLIGHT FLIGHTS FLYING HELICOPTER HELICOPTERS ROTORCRAFT ROTOR ROTORS
HANGAR HANGARS CHARTER CHARTERS PROPELLER PROPELLERS TURBINE TURBINES ENGINES SPACE SATELLITE SATELLITES MISSILE
MUNITIONS ORDNANCE
SERVICES SERVICE SVC SVCS SYSTEMS SYSTEM ENTERPRISES ENTERPRISE INDUSTRIES INDUSTRY INDUSTRIAL GROUP HOLDINGS HOLDING
SOLUTIONS TECHNOLOGIES TECHNOLOGY TECH TECHNICAL ENGINEERING ENGINEERS ENGINEERED MANUFACTURING MANUFACTURERS
MANUFACTURER MFG SUPPLY SUPPLIES SUPPLIER SUPPLIERS FUEL FUELS PETROLEUM OIL GAS PROPANE ENERGY POWER LEASING LEASE
RENTAL RENTALS CAPITAL FINANCIAL FINANCE FUNDING INVESTMENTS INVESTORS INSURANCE INTERNATIONAL INTL GLOBAL WORLDWIDE
VENTURES VENTURE PARTNERS ASSOCIATES CONSULTING CONSULTANTS MANAGEMENT PRODUCTS PRODUCTION PRODUCTIONS DISTRIBUTION
DISTRIBUTORS DISTRIBUTOR DISTRIBUTING SALES TRADING IMPORTS EXPORTS IMPORT EXPORT DEFENSE DEFENCE SECURITY ELECTRIC
ELECTRICAL ELECTRONICS ELECTRONIC MECHANICAL MACHINE MACHINES MACHINING MACHINERY TOOL TOOLS TOOLING PRECISION
METALS METAL STEEL ALUMINUM FABRICATION FABRICATORS FABRICATING CONSTRUCTION CONSTRUCTORS CONTRACTORS CONTRACTOR
CONTRACTING BUILDERS BUILDING LABS LAB LABORATORY LABORATORIES RESEARCH SCIENCES SCIENCE SCIENTIFIC ANALYTICS
SOFTWARE NETWORKS NETWORK COMMUNICATIONS TELECOM MARINE MARITIME COMPONENTS PARTS EQUIPMENT INSTRUMENTS INSTRUMENT
CONTROLS DYNAMICS OPTICS PHOTONICS ROBOTICS AUTOMATION DEVICES REPAIR REPAIRS MAINTENANCE OVERHAUL WELDING EXCAVATING
EXCAVATION PAVING CONCRETE ASPHALT AGGREGATES PLUMBING ROOFING LANDSCAPING CLEANING JANITORIAL STAFFING RECYCLING
ENVIRONMENTAL WASTE DISPOSAL SANITATION WAREHOUSE WAREHOUSING STORAGE FARMS FARM FARMING RANCH RANCHES DAIRY
NURSERY NURSERIES MOTORS AUTOMOTIVE PRODUCE FOODS FOOD BEVERAGE BEVERAGES BAKERY PACKAGING PRINTING PLASTICS
CHEMICAL CHEMICALS COATINGS MILLS MILL LUMBER TIMBER LOGGING MINING MATERIALS FUND FUNDS PROPERTIES REALTY
DEVELOPMENT RESOURCES SUPPORT OPERATIONS UTILITIES UTILITY TELEPHONE CABLE WIRELESS MEDICAL HEALTH HEALTHCARE
HOSPITAL CLINIC PHARMACY PHARMACEUTICALS PHARMACEUTICAL UNIVERSITY COLLEGE INSTITUTE LABORATORIO SERVICIOS
INGENIERIA TRANSPORTES CONSTRUCCIONES COMERCIAL INDUSTRIAS DISTRIBUIDORA INVERSIONES SUMINISTROS SOLUCIONES
TECNOLOGIA MUSEUM MUSEUMS JV
""".split())
# Government and institution words: they count only for rows their source codes as a government body or institution.
GOV_WORDS = set("""
CITY COUNTY STATE STATES TOWN TOWNSHIP VILLAGE BOROUGH PARISH DEPARTMENT DEPT AUTHORITY DISTRICT COMMISSION COUNCIL
BOARD AGENCY BUREAU OFFICE GOVERNMENT GOVT FEDERAL NATIONAL UNITED REPUBLIC COMMONWEALTH MINISTRY POLICE SHERIFF
FIRE PORT SCHOOL SCHOOLS ACADEMY INSTITUTE UNIVERSITY COLLEGE HOSPITAL TRIBE TRIBAL NATION PUEBLO RESERVATION
ADMINISTRATION GUARD ARMY NAVY CORPS COMMAND CENTER CENTRE
""".split())
NAME_STOP = {"OF", "THE", "AND", "DE", "DEL", "LA", "LAS", "LOS", "EL", "LE", "LES", "DU", "DA", "DI", "DOS", "DAS", "Y",
             "ET", "FOR", "AT", "IN", "ON", "TO", "BY", "N"}
PERSON_SUFFIX = {"JR", "SR", "ESQ", "PHD", "DDS", "DVM", "CPA"}
# The multi-party rule (NameScreen.parties / person_part). A name value that joins parties is split and every part is
# judged; one person-shaped part drops the whole row. Separators: a bracketed role label ((EPC), (OC), (OC/CB),
# (co-borrower), (guarantor)); a bare EPC or OC used as a role (before FOR or TO, after a comma, 'AS AN' or 'THE', or
# written in lower case); C/O, ATTN or CARE OF; AND, & or / between two parts of two or more words each when the right
# part does not start with an industry or business word (ACME TRUCKING AND EXCAVATING LLC is one party); a comma
# followed by a part that is not only a legal form (', INC.'). Other bracketed text becomes a part of its own.
PARTY_LABEL = re.compile(r"\s*(?:EPC|OC|CB|CO[\s-]*BORROWERS?|GUARANTORS?|BORROWERS?|OPERATING\s+CO(?:MPANY)?|"
                         r"ELIGIBLE\s+PASSIVE\s+CO(?:MPANY)?)(?:\s*[/,&]\s*(?:EPC|OC|CB|CO[\s-]*BORROWERS?|GUARANTORS?))*"
                         r"\s*", re.I)
TAIL_ROLE_WORDS = {"SOLE", "MBR", "MEMBER", "MANAGING", "MGR", "MANAGER", "OWNER", "PRES", "PRESIDENT", "CEO",
                   "PROPRIETOR", "PROP", "PARTNER", "GP", "AGENT", "REGISTERED", "TRUSTEE"}
PARTY_BARE = re.compile(r"(?<![A-Za-z0-9])(?:EPC|OC)(?![A-Za-z0-9])", re.I)
PARTY_SOFT = re.compile(r"(\s+(?:AND|&)\s+|(?<!\d)\s*/\s*(?!\d))", re.I)
# Words that do not make a separate party (a joint venture of two firms is one name).
PARTY_NOT_WORDS = {"JV", "JOINT", "VENTURE", "II", "III", "IV"}
PARTY_EDGE = {"TO", "FOR", "AND", "&", "AS", "AN", "A", "WITH", "THE", "BY", "OF"}
# Professional and personal suffixes after a person's name ('ACME INC, FIRST LAST P.E.'); PA and other legal forms are
# not here.
PLACE_WORDS = {"SAN", "SANTA", "SANTO", "SAINT", "ST", "FORT", "FT", "PORT", "MOUNT", "MT", "LAKE", "NEW", "LOS",
               "LAS", "EL", "DEL", "EAU", "CITY", "COUNTY", "VALLEY", "BEACH", "SPRINGS", "FALLS", "HILLS", "ISLAND", "BAY"}
PROF_SUFFIX = {"PE", "CPA", "ESQ", "MD", "DDS", "DMD", "DVM", "PHD", "RN", "AIA", "JR", "SR", "II", "III", "PLS", "RA",
               "LPN", "NP", "OD", "PMP", "LS", "PLS", "AICP", "LEED", "AP"}
# CO-PARTNERS / CO PARTNERS / COPARTNERS: CO there is not a legal form; it is read as PARTNERS (an industry word).
COPARTNERS_RE = re.compile(r"\bCO\s*-?\s*PARTNERS?\b", re.I)
# The dictionary rule of the industry-word path (NameScreen.dictionary_check). Every word of the name that is not one of
# these must be a common English word (fetch/common_words.txt, plural -S/-ES/-IES forms included) or a 2-4 letter
# all-caps acronym written without dots that is not a given name or surname.
CONNECTIVES = {"AND", "&", "OF", "THE"}
KIN_WORDS = {"SONS", "SON", "DAUGHTERS", "DAUGHTER", "BROTHERS", "BROTHER", "BROS"}
US_STATE_CODES = set("""AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC
ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR GU VI AS MP""".split())
US_STATE_WORDS = set("""ALABAMA ALASKA ARIZONA ARKANSAS CALIFORNIA COLORADO CONNECTICUT DELAWARE FLORIDA GEORGIA HAWAII
IDAHO ILLINOIS INDIANA IOWA KANSAS KENTUCKY LOUISIANA MAINE MARYLAND MASSACHUSETTS MICHIGAN MINNESOTA MISSISSIPPI
MISSOURI MONTANA NEBRASKA NEVADA NEW HAMPSHIRE JERSEY MEXICO YORK NORTH CAROLINA DAKOTA OHIO OKLAHOMA OREGON
PENNSYLVANIA RHODE ISLAND SOUTH TENNESSEE TEXAS UTAH VERMONT VIRGINIA WASHINGTON WEST WISCONSIN WYOMING DISTRICT
COLUMBIA PUERTO RICO GUAM""".split())
COMPASS_WORDS = set("""NORTH SOUTH EAST WEST NORTHERN SOUTHERN EASTERN WESTERN NORTHEAST NORTHWEST SOUTHEAST SOUTHWEST
NORTHEASTERN NORTHWESTERN SOUTHEASTERN SOUTHWESTERN MIDWEST MIDWESTERN CENTRAL""".split())
DOTTED_OK = {"US", "USA", "ST", "MT", "FT", "DC"}     # U.S., U.S.A., ST. (saint), MT., FT., D.C. are not initials
# The industry and business words of this file (4+ letters; kin words are judged by their neighbour instead).
BUSINESS_VOCAB = {w for w in INDUSTRY_WORDS | SCREEN_BUSINESS | GOV_WORDS if len(w) >= 4} - KIN_WORDS
COMMON_WORDS_MAX_LEN = 13          # longer words are left out of the list to keep the file under 2 MB


def build_common_words(given, words_path="/usr/share/dict/words", proper_path="/usr/share/dict/propernames"):
    """The common-word list behind the dictionary rule: the lowercase-only entries of the system word list (2 to
    COMMON_WORDS_MAX_LEN letters, letters only), minus every word that is also a capitalised entry of the proper-names
    list and minus every given name of the screen's list that is not an ordinary word (WORDLIKE_GIVEN, such as BLUE or
    ROCK, stays when the word list has it in lowercase). Returns the sorted lowercase words."""
    proper = {w.strip().lower() for w in open(proper_path, encoding="utf-8", errors="ignore") if w.strip()[:1].isupper()}
    hard = {g.lower() for g in given if g not in WORDLIKE_GIVEN}
    out = set()
    for w in open(words_path, encoding="utf-8", errors="ignore"):
        w = w.strip()
        if w and w == w.lower() and w.isalpha() and w.isascii() and 2 <= len(w) <= COMMON_WORDS_MAX_LEN:
            out.add(w)
    return sorted(out - proper - hard)


def load_common_words(path=COMMON_WORDS_PATH):
    """The committed common-word list as an upper-case set (the build does not read the system word list)."""
    if not os.path.exists(path):
        sys.exit("%s is missing; run `python3 data/public/fetch/build_db.py wordlist` once" % os.path.basename(path))
    with open(path, encoding="utf-8") as f:
        return {w.strip().upper() for w in f if w.strip()}


class NameScreen:
    """The publish-time allow-list: judge() says whether a name reads as a business (and why), clean_street() keeps a
    street from its number on. given / surnames are counted from the FAA registry (load_name_lists); words is the
    common-word list (load_common_words)."""

    def __init__(self, given, surnames, loose=None, words=None):
        self.given, self.surnames = set(given), set(surnames)
        self.loose = set(loose) if loose is not None else set(given) | set(WORDLIKE_GIVEN)
        self.words = set(words) if words is not None else set()

    def _hard_given(self, w):
        return w in self.given and w not in WORDLIKE_GIVEN

    def _name_word(self, w):
        return w in self.given or w in self.surnames or w in WORDLIKE_GIVEN

    def _strong(self, w):
        """A given name or surname that is not also an ordinary word (BLUE, SKY, ROCK ... are not)."""
        return (w in self.given or w in self.surnames) and w not in WORDLIKE_GIVEN

    def is_word(self, w):
        """A common English word: in the list, or a plural (-S, -ES, -IES) of a listed word."""
        if w in self.words:
            return True
        if len(w) >= 4:
            if w.endswith("IES") and w[:-3] + "Y" in self.words:
                return True
            if w.endswith("ES") and w[:-2] in self.words:
                return True
            if w.endswith("S") and w[:-1] in self.words:
                return True
        return False

    def _namish(self, w):
        names = self.given | self.loose | self.surnames
        return w in names or (len(w) > 2 and w.endswith("S") and w[:-1] in names)

    @staticmethod
    def legal_part(name):
        """The legal name: no bracketed text, nothing after DBA/AKA/FKA/T/A or after C/O or ATTN."""
        s = re.sub(r"\([^)]*\)?", " ", _fold(name))
        s = SCREEN_DBA.split(" " + s + " ")[0]
        m = CARE_OF.search(s)
        if m:
            s = s[:m.start()]
        return re.sub(r"\s+", " ", s).strip(" ,;-/&")

    @staticmethod
    def legal_part_cased(name):
        """legal_part() with the letter case kept (acronyms are judged on how the source writes them)."""
        s = re.sub(r"\([^)]*\)?", " ", _ascii(name))
        s = SCREEN_DBA_I.split(" " + s + " ")[0]
        m = CARE_OF.search(s)
        if m:
            s = s[:m.start()]
        return re.sub(r"\s+", " ", s).strip(" ,;-/&")

    @staticmethod
    def strict_tokens(cased):
        """[(WORD, kind, all_caps)] for the dictionary rule. kind: 'amp' (&), 'num' (has a digit: 123, 1ST, A1 from
        A-1), 'dotted' (initials written with dots: J., R.D., J.B.; legal forms such as INC., CO., L.L.C., S.A. and
        U.S., ST. are words), 'word'. A possessive 'S is cut (JOE'S -> JOE)."""
        s = re.sub(r"(?<=[A-Za-z0-9])-(?=[0-9])|(?<=[0-9])-(?=[A-Za-z])", "", cased).replace("&", " & ")
        out = []
        for raw in re.split(r"[\s,;:/()\[\]\"+\-_*#!?=|]+", s):
            raw = raw.strip("'`")
            if not raw:
                continue
            if raw == "&":
                out.append(("&", "amp", True))
                continue
            raw = re.sub(r"'[Ss]$", "", raw).replace("'", "")
            if not raw.strip("."):
                continue
            parts = [raw]
            if "." in raw:
                letters = raw.replace(".", "")
                up = letters.upper()
                if up in LEGAL_FORMS or up in LEGAL_FORMS_LAST or up in DOTTED_OK or up in ("LLC", "LLP", "LLLP", "PLLC"):
                    parts = [letters]
                elif re.fullmatch(r"(?:[A-Za-z]{1,2}\.)+[A-Za-z]{0,2}\.?", raw):
                    out.append((up, "dotted", letters == up))
                    continue
                else:
                    parts = [x for x in raw.split(".") if x]
            for x in parts:
                out.append((x.upper(), "num" if re.search(r"\d", x) else "word", x == x.upper()))
        return out

    def _plain_ok(self, w):
        """A word that needs no further test: a business word, a US state, a compass word, U.S./ST., or a common word."""
        return (w in BUSINESS_VOCAB or w in US_STATE_CODES or w in US_STATE_WORDS or w in COMPASS_WORDS
                or w in DOTTED_OK or self.is_word(w))

    def dictionary_check(self, cased):
        """The dictionary rule on the (legal part of the) name: (True, None) or (False, reason). Reasons: initials (a
        single letter or dotted initials), kin_word_after_a_name (SONS, DAUGHTERS, BROTHERS, BROS after a word that is
        not a common word, an acronym included), non_dictionary_word. Legal-form words count as connectives here."""
        toks = self.strict_tokens(cased)
        prev = None
        for w, kind, caps in toks:
            if kind == "amp" or w in CONNECTIVES:
                continue
            if kind == "num" or w in LEGAL_FORMS or w in LEGAL_FORMS_LAST or w in ("LLC", "LLP", "LLLP", "PLLC"):
                prev = (w, kind, caps)
                continue
            if kind == "dotted" or len(w) == 1:
                return False, "initials"
            if w in KIN_WORDS:
                if prev is not None and not (prev[1] == "word" and self._plain_ok(prev[0])):
                    return False, "kin_word_after_a_name"
                prev = (w, kind, caps)
                continue
            prev = (w, kind, caps)
            if self._plain_ok(w):
                continue
            if 2 <= len(w) <= 4 and caps and w.isalpha() and not self._namish(w):
                continue                        # an acronym such as ABC or JB
            return False, "non_dictionary_word"
        return True, None

    def person_and_co(self, cased):
        """True for a person's full name followed by '& CO' / 'AND COMPANY' as its only legal form: two to four words
        before it, none a common word or a number, at least one a given name and one not an initial."""
        toks = self.strict_tokens(cased)
        legal = [i for i, t in enumerate(toks) if t[0] in LEGAL_FORMS or t[0] in LEGAL_FORMS_LAST
                 or t[0] in ("LLC", "LLP", "LLLP", "PLLC")]
        if not legal or any(toks[i][0] not in ("CO", "COMPANY") for i in legal) or LEGAL_FORM_RE.search(cased):
            return False
        j = legal[0]
        if j < 2 or toks[j - 1][0] not in ("&", "AND"):
            return False
        pre = [t for t in toks[:j - 1] if t[1] != "amp" and t[0] not in CONNECTIVES]
        if not 2 <= len(pre) <= 4 or any(t[1] == "num" for t in pre):
            return False
        initial = [t[1] == "dotted" or len(t[0]) == 1 for t in pre]
        if any(not ini and self.is_word(t[0]) for t, ini in zip(pre, initial)):
            return False
        return any(not ini and (t[0] in self.given or t[0] in self.loose) for t, ini in zip(pre, initial)) \
            and not all(initial)

    def _party_words(self, s, with_legal=False):
        """Words that make a party: legal forms, professional suffixes and connectives left out (unless with_legal);
        a piece made only of initials counts as no words (A B & C LLC is one name)."""
        toks = [t for t in self.strict_tokens(_hyphen_join(s)) if t[1] != "amp" and t[0] not in CONNECTIVES
                and t[0] not in PARTY_NOT_WORDS]
        if not with_legal:
            toks = [t for t in toks if not (t[0] in LEGAL_FORMS or t[0] in LEGAL_FORMS_LAST or t[0] in PROF_SUFFIX
                                            or t[0] in ("LLC", "LLP", "LLLP", "PLLC"))]
        if all(self._initial_like(t) for t in toks):
            return 0
        return len(toks)

    def _initial_like(self, t):
        """An initial (J, J.) or a 2-3 letter all-caps acronym that is no common word and no name (LH, EG)."""
        w = t[0]
        return t[1] == "dotted" or (len(w) == 1 and w.isalpha()) or (
            t[1] == "word" and t[2] and w.isalpha() and len(w) <= 3 and not self.is_word(w) and not self._namish(w)
            and w not in LEGAL_FORMS and w not in LEGAL_FORMS_LAST and w not in BUSINESS_VOCAB and w not in INDUSTRY_WORDS
            and w not in ("LLC", "LLP", "INC"))

    def _legal_only(self, s):
        """True for a comma part that is only legal forms, professional suffixes or connectives (', INC.', ', P.E.')."""
        toks = [t for t in self.strict_tokens(s) if t[1] != "amp" and t[0] not in CONNECTIVES]
        return not toks or all(t[0] in LEGAL_FORMS or t[0] in LEGAL_FORMS_LAST or t[0] in PROF_SUFFIX
                               or t[0] in ("LLC", "LLP", "LLLP", "PLLC") for t in toks) \
            or bool(re.fullmatch(r"[\s.,]*(?:%s)[\s.,]*" % LEGAL_FORM_RE.pattern, s, re.I)) \
            or re.sub(r"[^A-Za-z]", "", s).upper() in LEGAL_FORMS | {"LLC", "LLP", "PLLC", "LC", "INC", "NA"}

    @staticmethod
    def _trim(p):
        toks = p.split()
        while toks and toks[0].strip(",;:-.").upper() in PARTY_EDGE:
            toks.pop(0)
        while toks and toks[-1].strip(",;:-").upper() in PARTY_EDGE:
            toks.pop()
        return " ".join(toks).strip(" ,;:-/&")

    def parties(self, name):
        """[(part, kind)] for a name value that joins parties; [] when it is one party with no comma tail. kind: 'hard'
        (split at a role label, a bare EPC/OC role, C/O or ATTN), 'soft' (split at AND, & or /), 'tail' (a part after a
        comma that is not only a legal form or suffix), 'bracket' (other bracketed text). The leading part of a value is
        listed only when the value has two or more hard or soft parts. Text after DBA/AKA/FKA/T/A is not read."""
        s = SCREEN_DBA_I.split(" " + _ascii(name) + " ")[0]
        extra = []

        def bracket(m):
            inner = m.group(1)
            if PARTY_LABEL.fullmatch(inner):
                return " \x00 "
            if inner.strip():
                extra.append(inner.strip())
            return " "
        s = re.sub(r"\(([^)]*)\)?", bracket, s)
        s = CARE_OF.sub(" \x00 ", s)
        s = s.replace(";", " \x00 ")               # 'ACME INC; FIRST LAST; FIRST LAST' lists parties
        for m in reversed(list(PARTY_BARE.finditer(s))):
            before, after, tok = s[:m.start()].rstrip(), s[m.end():], m.group(0)
            if tok.islower() or re.match(r"\s+(?:FOR|TO)\b", after, re.I) or before.endswith(",") \
                    or re.search(r"\b(?:AS\s+AN|THE)$", before, re.I):
                s = s[:m.start()] + " \x00 " + s[m.end():]
        hard_pieces = [h for h in s.split("\x00") if re.search(r"[A-Za-z]", h)]
        heads, tails = [], []
        for hard in hard_pieces:
            pieces = PARTY_SOFT.split(hard)
            groups, cur, cur_slash = [], pieces[0], False
            for i in range(1, len(pieces), 2):
                sep, right = pieces[i], pieces[i + 1]
                lch = pieces[i - 1].split(",")
                while len(lch) > 1 and self._legal_only(lch[-1]):
                    lch[-2:] = [lch[-2] + "," + lch[-1]]
                left = lch[-1]
                rfirst = right.split(",")[0]
                rw = [w for w in _words(rfirst) if w not in CONNECTIVES]
                slash = "/" in sep
                lt = [t for t in self.strict_tokens(left) if t[1] != "amp"]
                rt = [t for t in self.strict_tokens(rfirst) if t[1] != "amp" and t[0] not in CONNECTIVES]
                if lt and rt and (self._initial_like(lt[-1]) and self._initial_like(rt[0])
                                  or (slash and (self._initial_like(lt[-1]) or self._initial_like(rt[0])))):
                    cur = cur + sep + right                 # an initials group: L & W, I/O, E/JOLIET
                    continue
                left_legal = any(t[0] in LEGAL_FORMS or t[0] in ("LLC", "LLP", "LLLP", "PLLC")
                                 for t in self.strict_tokens(cur)) or bool(LEGAL_FORM_RE.search(cur))
                left_biz = any(w in BUSINESS_VOCAB or w in INDUSTRY_WORDS for w in _words(left))
                if self._party_words(left) >= (1 if left_legal else 2) and self._party_words(rfirst, slash) >= 2 and rw \
                        and not (rw[0] in BUSINESS_VOCAB or rw[0] in INDUSTRY_WORDS or rw[0] in KIN_WORDS
                                 or rw[0] in LEGAL_FORMS) and (left_legal or not left_biz):
                    groups.append((cur, cur_slash or slash))
                    cur, cur_slash = right, slash
                else:
                    cur = cur + sep + right
            groups.append((cur, cur_slash))
            for g, at_slash in groups:
                chunks = g.split(",")
                merged = [chunks[0]]
                for ch in chunks[1:]:
                    if self._legal_only(ch):
                        merged[-1] = merged[-1] + "," + ch
                    else:
                        merged.append(ch)
                heads.append(("hard" if len(hard_pieces) > 1 or at_slash else "soft", merged[0]))
                tails.extend(("tail", ch) for ch in merged[1:])
        out = (heads if len(heads) > 1 else []) + tails + [("bracket", x) for x in extra]
        return [(p, k) for p, k in ((self._trim(p), k) for k, p in out) if re.search(r"[A-Za-z]", p)]

    def _nameish(self, w):
        """A given name or surname, or a word in no word list (words longer than the list's limit count as words)."""
        return self._name_word(w) or (not self._plain_ok(w) and len(w) <= COMMON_WORDS_MAX_LEN)

    def _full_name(self, toks, kind, whole):
        """A person's name in one sub-part (toks from strict_tokens): a given name with other words that are all names,
        words in no word list or initials (FIRST LAST, FIRST L.); initials with words that are all names or words in no
        word list (F. LAST); a 'SURNAME GIVEN'-shaped pair of names, one of them in no word list. For a part split off at
        a role label or at AND, & or / (kind hard or soft): also a lone given name. Lone initials count when they are
        the whole part (whole). Common words that are not names (PUMPING, SAWS, RIGGING) make a business fragment.
        (A part split off at a role label with no business word at all is a person: person_part checks that first.)"""
        initials = [t for t in toks if t[1] == "dotted" or (len(t[0]) == 1 and t[0].isalpha())]
        others = [t for t in toks if t not in initials and t[1] != "num"]
        biz = [t for t in others if t[0] in BUSINESS_VOCAB or t[0] in INDUSTRY_WORDS or t[0] in LEGAL_FORMS
               or t[0] in LEGAL_FORMS_LAST or t[0] in GOV_WORDS or t[0] in PROF_SUFFIX]
        plain = [t[0] for t in others if t not in biz]
        hard = [w for w in plain if self._hard_given(w)]
        namish = all(self._nameish(w) for w in plain)
        if hard and (len(plain) >= 2 or initials) and namish:
            return True
        if initials and plain and namish:
            return True
        names = [w for w in plain if len(w) > 1]
        if len(names) >= 2 and not biz and all(self._name_word(w) for w in names) \
                and any(self._strong(w) and not self.is_word(w) for w in names):
            return True
        if biz:
            return False
        if kind in ("hard", "soft") and ((hard and len(plain) == 1)
                                         or (whole and initials and not others and len(initials) >= 2)):
            return True
        return False

    def person_part(self, part, kind="hard"):
        """True when one part of a multi-party name reads as a natural person (a part split off at a slash, FIRST LAST /
        ACME LLC, is read like one split off at a role label). The part is read in sub-parts (split at
        AND and &, so 'FIRST & FIRST LAST' is read as 'FIRST' and 'FIRST LAST'); a sub-part that passes the screen on
        its own, has a possessive (JOE'S ...), a place word (SAN, SAINT, FORT, LAKE ...) or starts with a known firm is
        not a person; any other is judged by _full_name. A trailing professional suffix (P.E., CPA, ESQ, MD ...) is
        dropped first, and the sub-part is then read even if it passed. A part split off at a role label (kind hard)
        that fails the screen, has no business, legal-form, government or place word and whose words are all names or
        words in no word list (or a given name with at most one other common word, three words at most) is a person
        as a whole."""
        if kind == "hard" and not self.judge(part, parts=False)[0] and not re.search(r"[A-Za-z]'S\b", part, re.I):
            ws = [t[0] for t in self.strict_tokens(_hyphen_join(part)) if t[1] != "amp" and t[0] not in CONNECTIVES]
            if ws and not any(w in BUSINESS_VOCAB or w in INDUSTRY_WORDS or w in LEGAL_FORMS or w in LEGAL_FORMS_LAST
                              or w in GOV_WORDS or w in PLACE_WORDS or w in ("LLC", "LLP", "LLLP", "PLLC") for w in ws) \
                    and not LEGAL_FORM_RE.search(part) and not any(self._legal_only(c) for c in part.split(",")[1:]) \
                    and (all(self._nameish(w) for w in ws if len(w) > 1)
                         or (any(self._hard_given(w) for w in ws) and len(ws) <= 3
                             and sum(not self._nameish(w) for w in ws if len(w) > 1) <= 1)):
                return True                     # a party named at a role label (EPC, OC, C/O) with no business word
        subs = [x for x in re.split(r"\s*&\s*|\s+AND\s+", part, flags=re.I) if re.search(r"[A-Za-z]", x)]
        for sub in subs:
            if re.search(r"[A-Za-z]'S\b", sub, re.I):
                continue
            toks = [t for t in self.strict_tokens(_hyphen_join(sub)) if t[1] != "amp" and t[0] not in CONNECTIVES]
            suffix = False
            while len(toks) > 1 and toks[-1][0] in PROF_SUFFIX:
                toks.pop()
                suffix = True
            ws = [t[0] for t in toks]
            if not ws or any(tuple(ws[:len(f)]) == f for f in KNOWN_FIRMS) or any(w in PLACE_WORDS for w in ws):
                continue
            if not suffix and self.judge(sub, parts=False)[0]:
                continue
            if self._full_name(toks, kind, len(subs) == 1):
                return True
        return False

    def multi_party_person(self, name):
        """True when a part of the name (parties()) reads as a person (person_part), or the name ends with a
        professional suffix after a person's name with no comma ('ACME ENGINEERING INC FIRST LAST PE')."""
        if any(self.person_part(p, k) for p, k in self.parties(name)):
            return True
        toks = [t for t in self.strict_tokens(self.legal_part_cased(name)) if t[1] != "amp"]
        legal_at = [i for i, t in enumerate(toks) if t[0] in LEGAL_FORMS or t[0] in ("LLC", "LLP", "LLLP", "PLLC")]
        if legal_at:                            # text after the last legal form: 'ACME LLC  FIRST LAST SOLE MBR'
            tail = [t for t in toks[legal_at[-1] + 1:] if t[0] not in TAIL_ROLE_WORDS and t[0] not in CONNECTIVES
                    and t[0] not in PROF_SUFFIX and t[1] != "num"]
            if tail and not any(t[0] in BUSINESS_VOCAB or t[0] in INDUSTRY_WORDS or t[0] in PLACE_WORDS
                                or t[0] in US_STATE_WORDS or t[0] in COMPASS_WORDS or t[0] in GOV_WORDS
                                for t in tail) \
                    and self._full_name(tail, "hard", True):
                return True
        if len(toks) >= 3 and toks[-1][0] in PROF_SUFFIX and toks[-1][0] not in ("II", "III"):
            k = len(toks) - 1
            while k > 0 and toks[k - 1][0] in PROF_SUFFIX:
                k -= 1
            j = k
            while j > 0 and not (toks[j - 1][0] in BUSINESS_VOCAB or toks[j - 1][0] in INDUSTRY_WORDS
                                 or toks[j - 1][0] in LEGAL_FORMS or toks[j - 1][0] in LEGAL_FORMS_LAST):
                j -= 1
            if 0 < j < k and self._full_name(toks[j:k], "tail", True):
                return True
        return False

    def dba_initials_word(self, cased):
        """The strict trade-name shape 'XX SURNAME INDUSTRY': one or more 1-3 letter initials or acronyms at the start
        (MJ, CJ, S.A., J.), then exactly one word that is a given name or surname (also when it is a common word, such
        as a surname that is also a word) or a word in no word list, then an industry or business word. Initials-only
        trade names such as JB TRUCKING, and acronyms before a plain word (AAA INTERSTATE TRANSPORTATION), do not
        match."""
        toks = [t for t in self.strict_tokens(_hyphen_join(re.sub(r"\s+-\s*|\s*-\s+", "-", cased)))
                if t[1] != "amp" and t[0] not in CONNECTIVES]
        i = 0
        while i < len(toks) and (toks[i][1] == "dotted" or (toks[i][0].isalpha() and len(toks[i][0]) <= 3 and toks[i][2]
                                                            and not self.is_word(toks[i][0])
                                                            and toks[i][0] not in DOTTED_OK)):
            i += 1
        if i == 0 or i + 1 >= len(toks):
            return False
        w, nxt = toks[i][0], toks[i + 1][0]
        return (toks[i][1] == "word" and w.isalpha() and len(w) >= 2 and w not in BUSINESS_VOCAB
                and w not in INDUSTRY_WORDS and (self._name_word(w) or not self._plain_ok(w))
                and w not in US_STATE_WORDS and w not in COMPASS_WORDS
                and nxt not in PARTY_NOT_WORDS and (nxt in INDUSTRY_WORDS or nxt in BUSINESS_VOCAB))

    def judge(self, name, gov=False, strict=False, parts=True):
        """(True, basis) when the name reads as a business, else (False, reason). basis: legal_form, known_firm,
        industry_word, government_body (trade_name with strict). reason: empty, no_business_word, given_name,
        personal_suffix, person_shape, initials_and_name, person_and_co, initials, kin_word_after_a_name,
        non_dictionary_word, multi_party_person, person_partnership, initials_word_industry (strict only). gov: the
        record's own source codes it as a government body or public institution. strict: a trade name (dba): a legal
        form does not make it pass, and the government path does not apply. parts: apply the multi-party rule (off when
        person_part judges one part on its own)."""
        if name is None or not str(name).strip():
            return False, "empty"
        name = COPARTNERS_RE.sub("PARTNERS", str(name))
        if parts and self.multi_party_person(name):
            return False, "multi_party_person"
        legal = self.legal_part(name)
        toks = _words(legal.replace("-", " "))
        if not toks:
            return False, "empty"
        rest = [t for t in toks if t not in INDUSTRY_WORDS and t not in GOV_WORDS and t not in NAME_STOP
                and t not in LEGAL_FORMS]
        hard = [t for t in rest if self._hard_given(t)]
        if not strict:
            if any(t in LEGAL_FORMS for t in toks) or LEGAL_FORM_RE.search(legal):
                if self.person_and_co(self.legal_part_cased(name)):
                    return False, "person_and_co"
                if not LEGAL_FORM_RE.search(legal) and {t for t in toks if t in LEGAL_FORMS} == {"PARTNERSHIP"} \
                        and self.person_part(re.sub(r"\b(?:GENERAL\s+|LIMITED\s+)?PARTNERSHIP\b", " ",
                                                    self.legal_part_cased(name), flags=re.I), "soft"):
                    return False, "person_partnership"
                return True, "legal_form"
            if len(toks) >= 2 and toks[-1] in LEGAL_FORMS_LAST and len(toks[-2]) > 1 and not hard:
                return True, "legal_form"
        if any(tuple(toks[:len(f)]) == f for f in KNOWN_FIRMS):
            return True, "known_firm"
        has_ind = any(t in INDUSTRY_WORDS for t in toks)
        has_gov = gov and not strict and any(t in GOV_WORDS for t in toks)
        if not has_ind and not has_gov:
            return False, "no_business_word"
        rest = [t for t in rest if t not in LEGAL_FORMS_LAST]
        names = [t for t in rest if len(t) > 1 and t.isalpha() and t not in PERSON_SUFFIX]
        if any(t in PERSON_SUFFIX for t in rest) and names:
            return False, "personal_suffix"
        if has_gov:
            return True, "government_body"
        if hard:
            return False, "given_name"
        namey = names and all(self._name_word(t) for t in names) and any(self._strong(t) for t in names)
        if namey and len(names) >= 2:
            return False, "person_shape"
        if namey and any(len(t) == 1 and t.isalpha() for t in rest) and len(rest) <= 4:
            return False, "initials_and_name"
        ok, why = self.dictionary_check(self.legal_part_cased(name))
        if not ok:
            return False, why
        if strict and self.dba_initials_word(self.legal_part_cased(name)):
            return False, "initials_word_industry"
        return True, ("trade_name" if strict else "industry_word")

    def is_business_name(self, name, gov=False, strict=False):
        return self.judge(name, gov, strict)[0]

    def is_trade_name(self, name):
        """A dba / trade name passes only by the industry-word and dictionary rule (strict judge)."""
        return self.judge(name, strict=True)[0]

    def clean_street(self, value):
        """(new value, action). Keeps the street from its first street number on (1810, 12A, N1234, PO BOX 5, RR 2,
        HC 1, ONE ..., HWY 10, SUITE 200), drops everything before it, then cuts a C/O, ATTN, ATTENTION or CARE OF part
        and everything after it, and a later comma part that reads as a person's name. action: None (unchanged), 'cut'
        or 'blanked' (no number, or nothing with a letter left)."""
        if value is None or not str(value).strip():
            return value, None
        s = re.sub(r"\s+", " ", str(value)).strip()
        m = STREET_START.search(s)
        if not m:
            return None, "blanked"
        out = s[m.start():]
        c = CARE_OF.search(out)
        if c:
            out = out[:c.start()]
        segs = [x.strip() for x in re.split(r"[,;]", out)]
        keep = [segs[0]] + [x for x in segs[1:] if x and not self._tail_is_name(x)]
        out = ", ".join(x for x in keep if x).strip(" ,;-/#&")
        if not re.search(r"[A-Za-z]", out):
            return None, "blanked"
        return (value, None) if out == s else (out, "cut")

    def _tail_is_name(self, seg):
        """A later part of a street (after the number) with no digit and no street word that reads as a person's name."""
        w = _words(seg)
        if not w or re.search(r"\d", seg) or any(_street_word(x) for x in w) or self.is_business_name(seg):
            return False
        names = [x for x in w if len(x) > 1 and x not in NAME_STOP]
        return any(self._hard_given(x) for x in names) or (bool(names) and all(self._name_word(x) for x in names))


_NUM_WORDS = "ONE|TWO|THREE|FOUR|FIVE|SIX|SEVEN|EIGHT|NINE|TEN|ELEVEN|TWELVE|TWENTY|THIRTY|FORTY|FIFTY|HUNDRED"
STREET_START = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"[A-Za-z]{1,2}\d+[A-Za-z]?(?![A-Za-z0-9])"                         # N1234, W6390, E12
    r"|\d+[A-Za-z]{0,3}(?![A-Za-z])"                                    # 1810, 12A, 1ST, 12-14
    r"|(?:P\s*\.?\s*O\s*\.?|POST\s+OFFICE)\s*BOX\b|(?:POB|PMB|BOX|RR|R\.R\.|HC|HCR|RFD)\s*#?\s*(?=\d)"
    r"|GENERAL\s+DELIVERY\b"
    r"|(?:%s)\b" % _NUM_WORDS +                                         # ONE WORLD TRADE CENTER
    r"|(?:(?:STATE|COUNTY|US|FARM\s+TO\s+MARKET|RANCH\s+TO\s+MARKET)\s+)?"
    r"(?:HWY|HIGHWAY|ROUTE|RT|RTE|ROAD|RD|FM|RM|CR|SR|US|IH|INTERSTATE|SH|CTH|STH|KM|CARR|CARRETERA|CALLE|CARRERA|CRA"
    r"|AVENIDA|AV|AVE|RUA|VIA)\.?\s*-?\s*#?\s*(?=\d)"
    r"|(?:SUITE|STE|BLDG|BUILDING|HANGAR|HANGER|UNIT|APT|FLOOR|FL|ROOM|RM|LOT|SPACE|SPC|DOCK|GATE|PIER|TERMINAL|BAY"
    r"|DEPT)\.?\s*#?\s*(?=\d)"
    r")", re.I)

_SCREEN = None


def name_screen():
    """The shared allow-list with word lists counted from the local FAA stage file (cached per process)."""
    global _SCREEN
    if _SCREEN is None:
        g, s, loose = load_name_lists()
        _SCREEN = NameScreen(g, s, loose, load_common_words())
        log("name allow-list: %d given names, %d surnames, %d audit given names (in memory only), %d common words"
            % (len(g), len(s), len(loose), len(_SCREEN.words)))
    return _SCREEN


def is_publishable_name(name, gov=False):
    """True when publish would keep a row with this name: the allow-list (NameScreen.judge) with the multi-party rule,
    the same test apply_screens, residual_check and the web-file screen use. gov: the record's own source codes it as
    a government body or public institution. score.py imports this so the web list it writes holds only rows publish
    keeps. Empty names are not publishable."""
    return name_screen().is_business_name(name, gov)


def is_publishable_dba(dba):
    """True when publish would keep this trade name (dba) as it is: the strict trade-name rule (a legal form does not
    count; the industry-word, dictionary and 'XX SURNAME INDUSTRY' rules apply). False means publish blanks it; an
    empty value is False (nothing to publish)."""
    return name_screen().is_trade_name(dba)


def selftest():
    """Checks the allow-list and the street rule on placeholder strings (FIRSTNAME, SURNAME, FIRST, LAST, made-up
    surnames such as ZORBLAX and QUENTRAX that are in no dictionary, and common given names such as JOSE, MARIA, JOHN;
    no real person) and on firms that must survive. Raises AssertionError on the first failure; returns the number of
    cases."""
    sc = NameScreen({"FIRSTNAME", "SECONDNAME", "FIRST", "JOSE", "MARIA", "JOHN", "JUAN", "CARLOS", "DOUGLAS"},
                    {"SURNAME", "LAST", "OTHERNAME", "GARCIA", "ZORBLAX", "QUENTRAX"},
                    words={"ACME", "BLUE", "SKY", "ROCK", "EAGLE", "STAR", "MAIN", "OAK", "PILOT", "RIVER"})
    person = ["FIRSTNAME SECONDNAME X. Y.", "JUAN CARLOS R. G.", "A & B SURNAME", "FIRST LAST JR", "FIRST LAST",
              "First Last", "LAST FIRST", "LAST, FIRST", "LAST FIRST M", "JOSE MARIA R. G. JR", "FIRST J. LAST",
              "F. LAST", "A B LAST", "JOSE & MARIA SURNAME", "FIRST LAST AND FIRST OTHERNAME", "MARIA X.",
              "FIRST LAST DBA ACME TRUCKING LLC", "FIRST LAST D/B/A ACME AVIATION INC", "FIRST LAST TRUCKING",
              "JOSE MARIA TRANSPORT", "LAST J TRUCKING", "LAST OTHERNAME TRUCKING", "FIRST LAST JR EXPRESS",
              "SURNAME JR LOGISTICS", "FIRST LAST C/O ACME INC", "FIRST LAST (ACME TRUCKING LLC)",
              "JUAN S.A.", "JOHN SURNAME N.A.", "LAST FIRST TRUST", "ACME", "SURNAME", "", None,
              # round 4: the dictionary rule (made-up surnames that no word list has)
              "ZORBLAX TRUCKING", "JOSE QUENTRAX TRANSPORT", "J. B. TRUCKING", "J.B. TRUCKING", "X. Y. TRANSPORT",
              "R.D. Q. TRANSPORT", "R. V. 4 TRANSPORTATION", "J.B. Q. Transport", "J.D. Q. Machine & Manufacturing",
              "Firstname Q. TRUCKING", "FIRSTNAME ZORBLAX TRUCKING", "Zorblax Quentrax TRUCKING", "QUENTRAX AVIONICS",
              "FIRST S. & SONS TRUCKING", "Q.R. Z. & SONS TRUCKING", "ZORBLAX & SONS TRUCKING", "JB & SONS TRUCKING",
              "ZORBLAX BROTHERS TRUCKING", "QUENTRAX BROS TRANSPORT", "A & B TRUCKING", "SURNAME TRUCKING",
              "FIRST LAST & CO", "JOSE QUENTRAX & CO.", "Jose Quentrax and Company", "JOSE Q. ZORBLAX & CO",
              "ZORBLAX LOGISTICS DBA ACME TRUCKING", "Zorb TRUCKING", "J Zorblax LOGISTICS", "JOSE'S TRUCKING",
              "FIRSTNAME DBA WESTERN AVIATION", "Quentrax &amp; Sons Trucking"]
    firm = ["ACME TRUCKING LLC", "BOEING CO", "JOHN DEERE CAPITAL CORP", "SIGNATURE FLIGHT SUPPORT LLC",
            "MOUNTAIN AVIATION INC", "SOUTHWEST AIRLINES CO", "FIRST LAST LLC", "FIRST LAST L.L.C.", "FIRST LAST, INC.",
            "Acme Logistics, Inc.", "ACME TRUCKING", "J B HUNT TRANSPORT", "BANK OF ACME N.A.", "ACME BANK", "ACME AG",
            "ACME HOLDINGS S.A.", "ACME AIR CHARTER", "JR TRUCKING", "ACME SERVICES DBA FIRST LAST", "ACME TRUST COMPANY",
            "123 EXPRESS", "ACME (USA) INC", "ACME GMBH", "BLUE SKY AVIATION", "ACME ENTERPRISES",
            # round 4: survivors of the dictionary rule
            "WESTERN AVIATION", "BLUE SKY TRUCKING", "ABC TRUCKING", "JB TRUCKING", "BLUE SKIES TRUCKING",
            "EAGLES EXPRESS", "4 STAR TRANSPORT", "A-1 TRUCKING", "TEXAS AVIATION", "NORTH STAR AVIATION",
            "NEW MEXICO AIR CHARTER", "U.S. AVIATION SERVICES", "ACME & SONS TRUCKING", "ROCK RIVER BROS TRUCKING",
            "AMERICAN AVIATION", "ZORBLAX TRUCKING LLC", "JOSE QUENTRAX TRUCKING LLC", "ZORBLAX & CO",
            "ACME & CO", "JOSE QUENTRAX & CO., INC.", "ACME TRUCKING &amp; EXCAVATING", "Blue Sky Aviation",
            "PILOT TRUCKING DBA ZORBLAX"]
    for n in person:
        assert not sc.is_business_name(n), "should not be published: %r -> %s" % (n, sc.judge(n))
    for n in firm:
        assert sc.is_business_name(n), "should stay a firm: %r -> %s" % (n, sc.judge(n))
    # trade names (dba): never a legal entity, so only the industry-word and dictionary rule counts
    trade_no = ["FIRST LAST LLC", "ACME LLC", "ZORBLAX TRUCKING INC", "JOSE QUENTRAX TRUCKING LLC", "B Q. TRUCKING",
                "JL Q. TRUCKING", "QUENTRAX & SONS TRUCKING LLC", "TRANSPORT F G.", "FIRSTNAME ZORBLAX", None]
    trade_ok = ["ACME TRUCKING LLC", "BLUE SKY AVIATION INC", "ABC LOGISTICS", "ACME TRUCKING", "J B HUNT TRANSPORT"]
    for n in trade_no:
        assert not sc.is_trade_name(n), "trade name should be blanked: %r -> %s" % (n, sc.judge(n, strict=True))
    for n in trade_ok:
        assert sc.is_trade_name(n), "trade name should stay: %r -> %s" % (n, sc.judge(n, strict=True))
    gov = [("DOUGLAS COUNTY", True), ("COUNTY OF ACME", True), ("FIRST LAST JR COUNTY", False), ("FIRST LAST", False)]
    for n, want in gov:
        assert sc.is_business_name(n, gov=True) == want, "government body %r -> %s" % (n, sc.judge(n, True))
    assert not sc.is_business_name("DOUGLAS COUNTY"), "a government word counts only for source-coded bodies"
    for n, want in (("Sikorsky Aircraft", True), ("AIRBUS HELICOPTERS", True), ("EXXONMOBIL REFINING & SUPPLY", True),
                    ("JOHN GARCIA", False), ("GARCIA J", False), ("MARIA GARCIA", False), ("FIRSTNAME SURNAME", False),
                    ("JOHN GARCIA & CO", False)):
        assert trade_name_ok(n, sc) == want, "trade name %r -> %s" % (n, sc.judge(n))
    streets = [("LAST, FIRST, 1810 AVENUE C", "1810 AVENUE C"), ("FIRST X., 1820 E. Big Beaver Rd.", "1820 E. Big Beaver Rd."),
               ("FIRST LAST 12A MAIN ST", "12A MAIN ST"), ("C/O FIRST LAST, 10 MAIN ST", "10 MAIN ST"),
               ("ATTN: FIRST LAST PO BOX 5", "PO BOX 5"), ("ATTN FIRST LAST P.O. BOX 55", "P.O. BOX 55"),
               ("10 MAIN ST C/O FIRST LAST", "10 MAIN ST"), ("10 MAIN ST, ATTN: TAX DEPT", "10 MAIN ST"),
               ("10 MAIN ST, CARE OF FIRST LAST", "10 MAIN ST"), ("10 MAIN ST, ATTENTION FIRST", "10 MAIN ST"),
               ("10 MAIN ST, FIRST LAST", "10 MAIN ST"), ("10 MAIN ST, SUITE 5", "10 MAIN ST, SUITE 5"),
               ("N1234 COUNTY ROAD K", "N1234 COUNTY ROAD K"), ("W6390 OAK DR", "W6390 OAK DR"),
               ("ONE WORLD TRADE CENTER", "ONE WORLD TRADE CENTER"), ("RR 2 BOX 10", "RR 2 BOX 10"),
               ("HC 1 BOX 7", "HC 1 BOX 7"), ("FIRST LAST HWY 10 E", "HWY 10 E"), ("SUITE 200, 10 MAIN ST", "SUITE 200, 10 MAIN ST"),
               ("FIRST LAST", None), ("C/O FIRST LAST", None), ("AIRPORT ROAD", None), ("1810", None),
               ("LAST FIRST M 1810 AVENUE C", "1810 AVENUE C"), ("A & B SURNAME, 37 208TH STREET", "37 208TH STREET"),
               ("# 1 OAK RD", "1 OAK RD"), ("10 MAIN ST", "10 MAIN ST"), ("PO BOX 5", "PO BOX 5")]
    for raw, want in streets:
        got = sc.clean_street(raw)[0]
        assert got == want, "street %r -> %r, want %r" % (raw, got, want)
    assert sc.clean_street("10 MAIN ST") == ("10 MAIN ST", None)
    # the audit's adjacency count catches the round-4 shapes when they have no legal form
    aud = audit_counts(["FIRSTNAME ZORBLAX TRUCKING", "X. Y. TRANSPORT", "ZORBLAX TRUCKING LLC", "BLUE SKY TRUCKING",
                        "ABC TRUCKING"], "name", sc)
    assert aud["non_dictionary_word_next_to_industry_word"] == 1 and aud["initials_next_to_industry_word"] == 1 \
        and aud["legal_entity_with_non_dictionary_word_next_to_industry_word"] == 1 \
        and aud["acronym_next_to_industry_word"] == 1, "audit adjacency counts: %s" % dict(aud)
    # round 5: multi-party values (role labels, AND, &, /, comma tails, C/O), CO-PARTNERS, professional suffixes,
    # person partnerships and the strict 'XX SURNAME INDUSTRY' trade-name shape (placeholders and made-up surnames)
    multi_no = ["FIRST LAST (EPC) ACME TRUCKING, LLC (OC)",
                "Firstname Zorblax and Secondname Quentrax (EPC) to Acme Trucking, Inc. (OC)",
                "FIRSTNAME & MARIA ZORBLAX (EPC) ACME STORAGE, LLC (OC)", "Zorblax Quentrax (EPC) Acme Transport Inc.",
                "ACME HOLDINGS LLC as an EPC for Jose", "FIRST L. LAST EPC FOR ACME, LLC",
                "Acme Holdings, LLC epc Jose Zorblax", "ACME PUMP COMPANY, INC. AND JOHN ZORBLAX",
                "ACME TRUCKING LLC & JOSE Q. ZORBLAX", "ACME 14 CORPORATION INC/CARLOS QUENTRAX",
                "JOHN Q. ZORBLAX AND ZORBLAX TRANSPORTATION LTD. (CO-BORROWER)",
                "ACME REPAIR LLC, JUAN ZORBLAX, MARIA ZORBLAX", "ACME TRUCKING, INC. AND JUAN Q. ZORBLAX",
                "FIRST J. LAST AND JOHN D. LAST CO-PARTNERS", "JOSE ZORBLAX CO-PARTNERS", "JOSE ZORBLAX CO PARTNERS",
                "ACME PROJECT MANAGEMENT, INCORPORATED, DOUGLAS L. ZORBLAX P.E.", "ACME ENGINEERING INC JOHN ZORBLAX PE",
                "ACME SERVICES LLC, JOHN ZORBLAX CPA", "ACME LLC C/O JOSE ZORBLAX", "JOSE & MARIA QUENTRAX PARTNERSHIP",
                "Jose Quentrax General Partnership", "ACME LLC AND J. ZORBLAX", "ZORBLAX QUENTRAX AND ACME TRUCKING LLC", "HELENA ZORBLAX/ QUENTRAX LLC",
                "ACME Trans Inc; Jose Zorblax; Maria Zorblax", "Z. & Sons Auto Transport LLC  Jose Zorblax SOLE MBR",
                "ZORBLAX & SONS INC J. Q.", "ACME LLC; JOSE ZORBLAX"]
    multi_ok = ["ACME TRUCKING AND EXCAVATING LLC", "ZORBLAX TRUCKING AND EXCAVATING LLC", "ACME & SONS LLC",
                "ACME LLC (EPC) AND BLUE SKY TRUCKING, LLC (OC)", "A B & C LOGISTICS LLC", "ZORBLAX ROCK & QUENTRAX INC",
                "ACME AVIATION, INC., A JOINT VENTURE", "ACME CO-PARTNERS", "ACME (USA) INC", "ACME I/O LLC",
                "ACME 24/7 LOGISTICS LLC", "ACME LLC AND BLUE SKY CAPITAL CORP", "JOSE'S PUMPING & WELL SERVICES LLC",
                "OC TRUCKING LLC", "ACME EPC LLC", "ACME EPC AND SPECIAL SERVICES LLC", "ZORBLAX FAMILY PARTNERSHIP",
                "ACME L & W BUS LINES INC", "ACME, ZORBLAX & QUENTRAX, INC.", "ACME AIR INC, - SAN JOSE",
                "ACME SUPERCONDUCTORS (SAINT JOHN) LIMITED", "FIRST L. LAST, P.E., INC.", "ACME BANK, N.A.",
                "ACME ROCK SAND AND GRAVEL LLC", "FIRST LAST LLC", "ACME RIVER & EAGLE TRUCKING INC",
                "Acme Holdings, LLC epc Acme Trucking, Inc.", "ACME INC OF TEXAS", "ACME LLC; BLUE SKY TRUCKING LLC",
                "ACME TRUCKING INC 2"]
    for n in multi_no:
        assert not sc.is_business_name(n), "multi-party, should not be published: %r -> %s" % (n, sc.judge(n))
    for n in multi_ok:
        assert sc.is_business_name(n), "multi-party, should stay: %r -> %s %s" % (n, sc.judge(n), sc.parties(n))
    dba_no = ["MJ ZORBLAX LOGISTICS", "CJ QUENTRAX TRANSPORTATION", "S.A. QUENTRAX BROKERS", "WW ZORBLAX & ASSOCIATES",
              "JK LAST TRANSPORT", "ACME LLC AND JOSE ZORBLAX"]
    dba_ok = ["JB TRUCKING", "ABC LOGISTICS", "AAA EAGLE TRUCKING", "ACME TRUCKING",
              "ABC JV LOGISTICS"]
    for n in dba_no:
        assert not sc.is_trade_name(n), "trade name should be blanked: %r -> %s" % (n, sc.judge(n, strict=True))
    for n in dba_ok:
        assert sc.is_trade_name(n), "trade name should stay: %r -> %s" % (n, sc.judge(n, strict=True))
    aud = audit_counts(["ACME LLC AND JOSE ZORBLAX", "ACME TRUCKING AND EXCAVATING LLC", "ACME LLC (EPC) ACME INC (OC)"],
                       "name", sc)
    assert aud["multi_party_values"] == 2 and aud["multi_party_part_reads_like_a_person"] == 1, \
        "audit multi-party counts: %s" % dict(aud)
    return len(person) + len(firm) + len(trade_no) + len(trade_ok) + len(gov) + 1 + len(streets) + 2 \
        + len(multi_no) + len(multi_ok) + len(dba_no) + len(dba_ok) + 1


def audit_adjacent(v, sc):
    """The audit's own reading of a name (raw text, DBA part included): which kinds of word stand next to an industry
    word (AND, &, OF, THE skipped). 'initials' (a single letter or dotted initials), 'acronym' (a 2-4 letter all-caps
    word in no word list), 'non_dictionary_word' (any other word that is not a common word, a business word, a US
    state, a compass word or a number). Returns a set."""
    biz = SCREEN_BUSINESS | LEGAL_FORMS | LEGAL_FORMS_LAST | INDUSTRY_WORDS | GOV_WORDS
    toks = []
    raw = re.sub(r"(?i)(?<![A-Z0-9])(?:D\s*/\s*B\s*/\s*A|D\.B\.A\.?|A\s*/\s*K\s*/\s*A|F\s*/\s*K\s*/\s*A|T\s*/\s*A|C\s*/\s*O|"
                 r"DBA|AKA|FKA|ATTN)(?![A-Z0-9])", " ", _ascii(v))
    for x in re.split(r"[\s,;:/()\"]+", raw.replace("&", " & ")):
        if not re.search(r"[A-Za-z0-9]", x):
            continue
        x = re.sub(r"'[Ss]$", "", x.strip("'`")).replace("'", "")
        if not x.strip("."):
            continue
        w = x.replace(".", "").upper()
        dotted = bool(re.fullmatch(r"(?:[A-Za-z]{1,2}\.)+[A-Za-z]{0,2}\.?", x)) and w not in biz and w not in DOTTED_OK
        toks.append((w, dotted, x.replace(".", "") == w))
    toks = [t for t in toks if t[0] not in CONNECTIVES]
    cats = set()
    for i, (w, _, _) in enumerate(toks):
        if w not in INDUSTRY_WORDS:
            continue
        for j in (i - 1, i + 1):
            if not 0 <= j < len(toks):
                continue
            n, dotted, caps = toks[j]
            if n in INDUSTRY_WORDS or re.search(r"\d", n):
                continue
            if dotted or len(n) == 1:
                cats.add("initials")
            elif not n.isalpha() or n in biz or n in US_STATE_CODES or n in US_STATE_WORDS or n in COMPASS_WORDS \
                    or n in DOTTED_OK or sc.is_word(n):
                continue
            else:
                cats.add("acronym" if len(n) <= 4 and caps else "non_dictionary_word")
    return cats


def audit_part_person(part, sc):
    """The audit's own reading of one part of a multi-party value (NameScreen.parties splits the value the same way
    the screen does; this test is not the screen's): with professional suffixes (P.E., CPA, ...) dropped, the words
    that are not legal, business or government words are mostly loose-list given names or surnames with at least one
    given name (two or more such words), or initials stand next to such a word. A part with a business word counts only
    when all its other words are given names or surnames and one is a given name."""
    biz = SCREEN_BUSINESS | LEGAL_FORMS | LEGAL_FORMS_LAST | INDUSTRY_WORDS | GOV_WORDS
    toks = [t for t in _words(_hyphen_join(str(part))) if t.isalpha()]
    while len(toks) > 1 and toks[-1] in PROF_SUFFIX:
        toks.pop()
    core = [t for t in toks if len(t) > 1 and t not in NAME_STOP and t not in biz and t not in PROF_SUFFIX]
    inits = [t for t in toks if len(t) == 1]
    namey = [t for t in core if t in sc.loose or t in sc.surnames]
    given = any(t in sc.loose for t in core)
    if any(t in biz for t in toks):
        return len(core) >= 2 and len(namey) == len(core) and given
    return bool(core) and ((len(core) >= 2 and 2 * len(namey) >= len(core) and given) or bool(inits and namey))


def audit_counts(values, kind, sc):
    """Independent check on published values (not the allow-list's own rules): kind 'name' (and 'trade_name') counts
    values with no legal, business or government word whose words are mostly given names or surnames (loose FAA
    counts), or are initials plus such a word; it also counts, for information, names whose only non-legal words are
    given names or surnames ('FIRST LAST LLC', allowed as legal entities) and names that start with a firm on the
    known-firm list (KNOWN_FIRMS: firms named after their founders, allowed on purpose). It counts names with initials or
    a word in no word list next to an industry word (audit_adjacent): without a legal form (and for every trade name)
    under initials_next_to_industry_word, non_dictionary_word_next_to_industry_word and acronym_next_to_industry_word
    (2-4 letter all-caps words, which the screen allows); with a legal form, for information, under
    legal_entity_with_initials_next_to_industry_word and legal_entity_with_non_dictionary_word_next_to_industry_word.
    Values that join parties (NameScreen.parties: role labels such as (EPC) and (OC), C/O, AND, &, /, comma tails) are
    split and each part is read by audit_part_person: multi_party_values counts them, and
    multi_party_part_reads_like_a_person counts those with a part that reads like a person.
    kind 'street' counts values that do not start with a street number, still hold C/O or ATTN, or have a part with no
    digit and no street word that is mostly given names."""
    biz = SCREEN_BUSINESS | LEGAL_FORMS | LEGAL_FORMS_LAST | INDUSTRY_WORDS | GOV_WORDS
    out = collections.Counter()
    for v in values:
        if v is None or not str(v).strip():
            continue
        out["values_read"] += 1
        if kind in ("name", "trade_name"):
            parts = sc.parties(v)
            if parts:
                out["multi_party_values"] += 1
                if any(audit_part_person(p, sc) for p, _ in parts):
                    out["multi_party_part_reads_like_a_person"] += 1
            toks = [t for t in _words(str(v).replace("-", " ")) if t.isalpha()]
            longw = [t for t in toks if len(t) > 1 and t not in NAME_STOP]
            namey = [t for t in longw if t in sc.loose or t in sc.surnames]
            if any(tuple(toks[:len(f)]) == f for f in KNOWN_FIRMS):
                out["known_firm_named_after_people"] += 1
                continue
            legal = kind == "name" and (bool(LEGAL_FORM_RE.search(_fold(v))) or any(t in LEGAL_FORMS for t in toks)
                                        or (len(toks) >= 2 and toks[-1] in LEGAL_FORMS_LAST))
            for cat in sorted(audit_adjacent(v, sc)):
                if not legal:
                    out["%s_next_to_industry_word" % cat] += 1
                elif cat != "acronym":
                    out["legal_entity_with_%s_next_to_industry_word" % cat] += 1
            if LEGAL_FORM_RE.search(_fold(v)):
                toks = toks + ["LLC"]
            if any(t in biz for t in toks):
                core = [t for t in longw if t not in biz]
                if len(core) >= 2 and all(t in sc.loose or t in sc.surnames for t in core) \
                        and any(t in sc.loose for t in core) and any(t in LEGAL_FORMS or t in LEGAL_FORMS_LAST for t in toks):
                    out["legal_entity_named_like_a_person"] += 1
                continue
            if longw and (2 * len(namey) >= len(longw) or (any(len(t) == 1 for t in toks) and namey)):
                out["person_like_no_business_word"] += 1
        else:
            s = str(v)
            if not STREET_START.match(s.strip()):
                out["not_starting_with_a_number"] += 1
            if CARE_OF.search(s):
                out["care_of_or_attention_left"] += 1
            for seg in re.split(r"[,;]", s):
                w = [t for t in _words(seg) if len(t) > 1 and t not in NAME_STOP]
                if w and not re.search(r"\d", seg) and not any(_street_word(t) or t in biz for t in w) \
                        and 2 * sum(1 for t in w if t in sc.loose or t in sc.surnames) >= len(w) \
                        and any(t in sc.loose for t in w):
                    out["part_reads_like_a_person"] += 1
                    break
    return out


# ------------------------------------------------------------------------------------------------ publish
# Rows a source marks as a person, individual or sole proprietor. resolve.py adds the rows its person-name screen
# caught (and rows that belong to a person, such as that person's awards and loans) to the local table _person_rows.
# Since the owner decision of 2026-12-09 these only set the published individual column (1 = person or sole
# proprietor); no row is left out because of them.
PERSON_FLAGS = {
    "faa_registry__aircraft": ["coalesce(is_person,0)=1", "registrant_type='1'"],
    "faa_registry__owners": ["registrant_type='1'"],
    "faa_repair_stations__stations": ["coalesce(is_person_calc,0)=1"],
    "fmcsa_census__carriers": ["coalesce(individual_flag,0)=1"],
    "fmcsa_census__brokers": ["coalesce(individual_flag,0)=1"],
    "sam_fpds_entities__entities": ["coalesce(sole_proprietor,0)=1", "entity_structure='2J'", "coalesce(is_person,0)=1"],
    "usaspending_awards__recipients": ["coalesce(is_person,0)=1", "coalesce(redacted_name,0)=1"],
    "usaspending_awards__awards": ["coalesce(is_person,0)=1", "coalesce(recipient_is_person,0)=1"],
    "usaspending_awards__expiring_awards": ["coalesce(is_person,0)=1", "coalesce(recipient_is_person,0)=1"],
    "sba_loans__loans": ["upper(coalesce(business_type,''))='INDIVIDUAL'", "coalesce(is_person_name,0)=1"],
    "sba_loans__borrowers": ["upper(coalesce(business_type,''))='INDIVIDUAL'", "coalesce(is_person_name,0)=1"],
    "gleif_lei__entities": ["category='SOLE_PROPRIETOR'"],
    "gleif_lei__keyword_hits": ["category='SOLE_PROPRIETOR'"],
}
CHILD_TABLES = ("aircraft", "awards", "loans")
REG_INACTIVE_SQL = ("'VOLUNTARILY DISSOLVED','FORFEITED','DISSOLVED','ADMINISTRATIVELY DISSOLVED','WITHDRAWN','REVOKED',"
                    "'MERGED','CANCELLED','REJECTED','EXPIRED RESERVATION','CONVERTED','EXPIRED','JUDICIALLY DISSOLVED',"
                    "'RENUNCIATED','RESERVED','F','W','D','C','X'")
AWARD_MIN = 100000
AWARD_MIN_FY = 2021
LOAN_MIN_FY = 2010

# table -> rule. where: SQL on the local table (alias s); drop: columns left out; expr: column -> SQL expression;
# omit: the table is not published at all. Every rule's text goes into index.json published_db_omits.
PUBLISH_RULES = {
    "dol_form5500_multiyear__trend": {"drop": ["ein"], "text": "dol_form5500_multiyear__trend: ein left out (identifiers of this kind are not published); the trend joins to companies by name and state."},
    "fmcsa_authority_history__events_diligence": {"where": "coalesce(s.individual, 0) = 0", "text": "fmcsa_authority_history__events_diligence: rows flagged individual are left out of this compliance table (their authority events stay in fmcsa_authority_history__events)."},
    "faa_registry_changes__snapshot_index": {"omit": True, "text": "faa_registry_changes__snapshot_index: kept locally for the week-on-week comparison; not needed to answer questions."},
    "usaspending_contract_end_dates__contracts": {"drop": ["recipient_hash", "naics_desc", "psc_desc", "days_to_end", "award_key"], "text": "usaspending_contract_end_dates__contracts: recipient_hash, award_key, the NAICS and PSC descriptions and days_to_end are left out for size (award_id, naics and psc stay; days_to_end is pop_end_date minus the as-of date)."},
    "irs_eo_museums__orgs": {"drop": ["ein"], "text": "irs_eo_museums__orgs: ein left out (identifiers of this kind are not published)."},
    "dol_form5500_multiyear__sponsor_years": {"omit": True, "text": "dol_form5500_multiyear__sponsor_years: kept locally; the trend table carries the first and last year per sponsor."},
    "ca_cbsa_border_wait_times__snapshot": {"omit": True, "text": "ca_cbsa_border_wait_times__snapshot: left out. CBSA site terms ask for prior written permission before commercial redistribution; staged locally only, not published until that permission is on file."},
    "faa_registry__aircraft": dict(
        where="s.status_code='V' AND coalesce(s.registrant_type,'') <> '5' AND s.rowid NOT IN (SELECT rid FROM "
              "src.links WHERE tbl='aircraft' AND entity_id IN (SELECT entity_id FROM pub_drop_entity))",
        drop=["is_person", "person_basis", "serial", "mfr_mdl_code", "other_names", "kit_mfr",
              "kit_model", "mode_s_hex", "region", "certification", "last_action_date", "airworthiness_date"],
        text="faa_registry__aircraft: only valid registrations (status V) not registered to a government body; "
             "aircraft of individuals and co-owners are published with the registered name and address as the FAA "
             "releases them, and individual = 1 (it replaces is_person and person_basis). Aircraft with any status "
             "other than V are left out (model counts for every aircraft are in faa_registry__models), and so are "
             "aircraft of owners left out under entities below; for size, serial, mfr_mdl_code, other_names, kit_mfr, "
             "kit_model, mode_s_hex, region, certification, last_action_date and airworthiness_date are dropped."),
    "usaspending_awards__awards": dict(
        where="(s.award_key IN (SELECT award_key FROM src.usaspending_awards__expiring_awards) OR "
              "(s.obligated >= %d AND coalesce(s.start_fy, 0) >= %d))" % (AWARD_MIN, AWARD_MIN_FY),
        drop=["name", "state", "country", "parent_uei", "award_id", "idv_piid", "description", "naics_desc", "psc_desc", "street", "city", "zip5", "pop_city", "pop_zip5",
              "pop_country", "recipient_hash", "funding_agency", "funding_sub_agency", "last_modified", "parent_name",
              "cage", "office"],
        text="usaspending_awards__awards: only awards with at least $100,000 obligated that started in fiscal year "
             "2021 or later (plus every award listed in expiring_awards); recipient totals in "
             "usaspending_awards__recipients cover every award. The recipient's name, state, country and parent_uei are dropped (they are in usaspending_awards__recipients; join on uei). award_id and idv_piid are dropped as they are part of "
             "award_key (CONT_AWD_<award_id>_<agency>_<idv_piid>_<agency>). The raw award description, the recipient address (it is in recipients), place-of-performance city, ZIP and country, "
             "recipient_hash, funding agency and sub-agency, last_modified, parent_name and the always-empty cage "
             "and office columns are dropped; naics_desc and psc_desc move to the lookup tables "
             "usaspending_awards__naics_desc and usaspending_awards__psc_desc."),
    "usaspending_awards__expiring_awards": dict(
        keep=["award_key", "base_and_all_options", "potential_end_date", "funding_office", "extent_competed",
              "set_aside", "number_of_offers_received", "solicitation_identifier", "solicitation_procedures",
              "contract_pricing", "multi_year_contract", "dod_acquisition_program", "business_categories",
              "detail_enriched", "rank_by_obligated"],
        text="usaspending_awards__expiring_awards: only award_key plus the columns not already in "
             "usaspending_awards__awards (join on award_key); the raw description is dropped."),
    "gleif_lei__entities": dict(
        where="s.lei IN (SELECT lei FROM pub_keep_lei)",
        drop=["name_norm", "legal_postal_raw", "legal_region_raw", "hq_postal_raw", "hq_region_raw", "managing_lou",
              "conformity", "validation_sources"],
        text="gleif_lei__entities: only LEI records that are part of an entity or a candidate link, keyword hits, and "
             "the direct and ultimate parents of those (the full US file stays in the local database); raw postal and "
             "region strings, name_norm, managing_lou, conformity and validation_sources are dropped."),
    "gleif_lei__relationships": dict(
        where="s.child_lei IN (SELECT lei FROM pub_keep_lei)",
        text="gleif_lei__relationships: only relationships whose child LEI is published."),
    "state_registries__entities": dict(
        where="s.rowid IN (SELECT rid FROM src.links WHERE dataset='state_registries' AND tbl='entities')",
        text="state_registries__entities: only registrations that are part of an entity or a candidate link; the full "
             "NY, CO, OR, CT and TX keyword-filtered files stay in the local database."),
    "sam_fpds_entities__entities": dict(
        drop=["naics", "url"],
        expr={"cages": "CASE WHEN json_array_length(s.cages) > 1 THEN s.cages END",
              "street": "CASE WHEN s.evs_source='D&B' THEN NULL ELSE s.street END"},
        text="sam_fpds_entities__entities: the street of records whose address came from Dun & Bradstreet "
             "(evs_source D&B) is left out, as D&B's licence bars bulk reuse of its name-and-address data; the full "
             "naics list and url are dropped (primary_naics is kept), and cages is given only when there is more than one CAGE code (otherwise it equals cage)."),
    "sba_loans__loans": dict(
        where="coalesce(s.approval_fy, 0) >= %d" % LOAN_MIN_FY,
        drop=["name", "street", "city", "zip5", "source_file", "lender_location_id"],
        text="sba_loans__loans: only loans approved in fiscal year 2010 or later (sba_loans__borrowers keeps each "
             "borrower's totals and first and last approval over every year); the borrower's name, street, city and "
             "ZIP are dropped (they are in sba_loans__borrowers; join on borrower_id), and so are source_file and "
             "lender_location_id."),
    "sba_loans__borrowers": dict(
        where="s.rowid NOT IN (SELECT rid FROM src.links WHERE dataset='sba_loans' AND tbl='borrowers' AND entity_id "
              "IN (SELECT entity_id FROM pub_drop_entity))", text=None),
    "usaspending_awards__recipients": dict(
        drop=["recipient_hashes"],
        text="usaspending_awards__recipients: recipient_hashes is dropped (the published awards carry no "
             "recipient_hash)."),
    "fmcsa_census__carriers": dict(
        drop=["postal_code", "dockets"],
        text="fmcsa_census__carriers: dockets (the raw docket list; mc_number keeps the MC docket and the local "
             "database keeps every docket) and postal_code (a copy of zip5) are dropped."),
    "fmcsa_census__brokers": dict(drop=["postal_code"], text=None),
    "entities": dict(
        drop=["street"], order="s.anchor_source, s.state, s.city, s.name, s.entity_id",
        where="s.entity_id NOT IN (SELECT entity_id FROM pub_drop_entity)",
        text="entities: entities whose only record is an FAA registry owner of a single aircraft (mostly one-aircraft "
             "holding companies), and entities whose only record is an SBA borrower whose last loan was approved "
             "before fiscal year 2010, are left out with their owner or borrower row, their aircraft and their "
             "links; they stay in the local database. The entity street is dropped (it is the street of the "
             "entity's anchor record, which is in that record's table; join through links)."),
    "faa_registry__owners": dict(
        where="s.rowid NOT IN (SELECT rid FROM src.links WHERE dataset='faa_registry' AND tbl='owners' AND entity_id "
              "IN (SELECT entity_id FROM pub_drop_entity))", text=None),
    "links": dict(
        where="s.tbl NOT IN ('aircraft', 'awards', 'loans') AND s.entity_id NOT IN (SELECT entity_id FROM "
              "pub_drop_entity) AND coalesce(s.record_entity_id,'') NOT IN (SELECT entity_id FROM pub_drop_entity)",
        expr={"record_entity_id": "CASE WHEN s.merged=1 THEN NULL ELSE s.record_entity_id END"},
        text="links: child records (aircraft, awards, SBA loans) are not listed one by one; each follows its parent "
             "record with the parent's confidence (aircraft by faa_registry__owners name_key and state, awards by "
             "recipient UEI, loans by borrower_id); record_entity_id is given for candidate links only (for a "
             "merged link it equals entity_id)."),
    "_loads": dict(omit=True, text=None),
    "_person_rows": dict(omit=True, text=None),
    "_resolve_meta": dict(omit=True, text=None),
    "_person_dba": dict(omit=True, text=None),
    # round 2 sources: row-level files stay in the local database; only company-level or small tables are published
    "size_estimates": dict(
        where="s.entity_id IN (SELECT entity_id FROM src.acq_targets) AND s.entity_id NOT IN (SELECT entity_id FROM "
              "pub_drop_entity)",
        drop=["basis"],
        text="size_estimates: one employee estimate (est.) per company in acq_targets, with its source and year; source "
             "bts_carrier_stats = BTS P-1(a) employees, dol_form_5500 = active participants of single-employer plans, "
             "sbir_awards = employees stated on the latest SBIR award, sba_ppp = jobs reported on a PPP loan (2020-21). "
             "The ranking is in acquisition.size_rule (P10); the local database also lists other scored companies."),
    "faa_airport_5010__airports": dict(
        where="s.use='PU'",
        text="faa_airport_5010__airports: public-use facilities only (private-use strips stay in the local database)."),
    "census_business_patterns__susb_state": dict(omit=True, text="census_business_patterns__susb_state: stays in the "
        "local database (QCEW state and county employment by NAICS is published)."),
    "eia_jet_fuel__prime_supplier_jet": dict(
        where="s.frequency='annual'",
        text="eia_jet_fuel__prime_supplier_jet: annual series only (monthly series stay in the local database)."),
    "census_business_patterns__cbp_county": dict(omit=True, text="census_business_patterns__cbp_county: county "
        "detail stays in the local database (state-level SUSB and QCEW are published)."),
    "dol_form_5500__plans": dict(omit=True, text="dol_form_5500__plans: plan-level filings stay in the local database."),
    "dol_form_5500__sponsors": dict(omit=True, text="dol_form_5500__sponsors: sponsor rows stay in the local "
        "database; each matched company's active-participant count is published in size_estimates."),
    "faa_part135_operators__aircraft": dict(omit=True, text="faa_part135_operators__aircraft: aircraft on each "
        "certificate stay in the local database (operator counts are in faa_part135_operators__operators)."),
    "freight_flows__faf_state_mode": dict(omit=True, text="freight_flows__faf_state_mode: state-to-state pairs stay "
        "in the local database (state totals are published)."),
    "gleif_relationships_global__parents": dict(omit=True, text="gleif_relationships_global__parents: the global "
        "parent list stays in the local database (parent_names is published)."),
    "gleif_relationships_global__us_children": dict(omit=True, text="gleif_relationships_global__us_children: stays "
        "in the local database."),
    "sam_opportunities__awards": dict(omit=True, text="sam_opportunities__awards: award notices (awardee names) stay "
        "in the local database."),
    "sam_opportunities__notices": dict(
        where="coalesce(s.active,'') IN ('Yes','yes','1','true','True') AND coalesce(s.response_deadline,'') >= "
              "date('now')",
        drop=["source_file", "kept_by", "awardee_name", "awardee_city", "awardee_state", "awardee_zip5",
              "awardee_country"],
        text="sam_opportunities__notices: only active notices whose response deadline has not passed (open bids in "
             "the five sectors); awardee columns, source_file and kept_by are dropped."),
    "sba_ppp__loans": dict(omit=True, text="sba_ppp__loans: loan rows stay in the local database."),
    "sba_ppp__borrowers": dict(omit=True, text="sba_ppp__borrowers: borrower rows stay in the local database; each "
        "matched company's jobs reported is published in size_estimates."),
    "sbir_awards__awards": dict(omit=True, text="sbir_awards__awards: award rows stay in the local database."),
    "sbir_awards__firms": dict(omit=True, text="sbir_awards__firms: firm rows stay in the local database; each "
        "matched firm's stated employees is published in size_estimates."),
    "state_fuel_licences__licences": dict(omit=True, text="state_fuel_licences__licences: licence rows stay in the "
        "local database (one row per holder is published in state_fuel_licences__holders)."),
    "state_registries_ext__entities": dict(omit=True, text="state_registries_ext__entities: the IA, PA and VA "
        "keyword-filtered files stay in the local database until they are linked to entities."),
    "screening_list__entities": dict(omit=True, text="screening_list__entities: used only to leave matching "
        "companies unscored; never published."),
    "fmcsa_safety_activity__insurance": dict(omit=True, text="fmcsa_safety_activity__insurance: filing rows stay in "
        "the local database; each carrier's largest liability cover and broker bond are in acq_targets facts and "
        "fmcsa_safety_activity__activity."),
    "fmcsa_safety_activity__activity": dict(omit=True, text="fmcsa_safety_activity__activity: stays in the local "
        "database; each target carrier's recent vehicle miles are in acq_targets facts (fmcsa_activity)."),
    "fmcsa_all_carriers__carriers": dict(omit=True, text="fmcsa_all_carriers__carriers: stays in the local database; "
        "each target carrier's first authority grant and active authority are in acq_targets facts (fmcsa_activity)."),
    "treasury_psp__recipients": dict(omit=True, text="treasury_psp__recipients: agreement rows stay in the local "
        "database (one row per company is published in treasury_psp__companies)."),
}
# Lower-value columns left out only to keep the gz at or under GZ_MAX_BYTES (each stays in the local database).
SIZE_DROPS = collections.OrderedDict([
    ("usaspending_awards__awards", ["pop_start"]),
    ("usaspending_awards__expiring_awards", ["rank_by_obligated"]),
    ("faa_registry__aircraft", ["cert_issue_date", "expiration_date"]),
    ("sam_fpds_entities__entities", ["registered_updated", "street"]),
    ("sba_loans__loans", ["sba_district_office", "congressional_district", "lender_city"]),
])
SIZE_DROPS_TEXT = ("Size: to keep the file at or under 47 MB, these lower-value columns are left out (the local database "
                   "keeps them): usaspending_awards__awards.pop_start (the period-of-performance start; "
                   "base_obligation_date and start_fy stay), usaspending_awards__expiring_awards.rank_by_obligated "
                   "(re-rank on obligated if needed), faa_registry__aircraft.cert_issue_date and expiration_date, "
                   "sam_fpds_entities__entities.registered_updated and street (city, state and ZIP stay), and sba_loans__loans.sba_district_office, "
                   "congressional_district and lender_city. entities rows are stored ordered by anchor source, state, "
                   "city and name (this packs better); entity_id is the key, the rowid has no meaning.")
# Tables and columns the name allow-list reads (see NameScreen). Since the owner decision of 2026-12-09 it only counts:
# names, other name columns (NAME_BLANK_COLS and every column with 'dba' in its name), name lists and streets are read
# and counted, and nothing is dropped, blanked or cut. Airline names (BTS T-100, certificated air carriers), airport
# names and lookup tables are not read.
SCREEN_SKIP = ("bts_t100__", "bts_carrier_stats__", "faa_airport_5010__", "eia_jet_fuel__", "freight_flows__",
               "census_business_patterns__", "size_estimates", "faa_airports_fuel__", "faa_registry__models", "usaspending_awards__naics_desc",
               "usaspending_awards__psc_desc", "match_stats", "resolution_meta", "acq_targets", "links")
NAME_BLANK_COLS = ("parent_name", "child_name", "vendor_name_fpds", "ultimate_parent_name_fpds", "name_usaspending",
                   "parent_uei_name", "ultimate_parent_name", "direct_parent_name")
# Key columns that tie a web-file row to a published table row: a web file keyed by one of them gets an individual
# column (1 when a published row with that key has individual = 1).
WEB_KEY_COLS = ("faa_cert", "dot_number", "uei", "lei")
NAME_LIST_COLS = ("name_variants", "other_names")
# Rows the source itself codes as a government body or public institution (rule 3 of the allow-list), as SQL on the
# local table (alias s). entities take the code from their merged source records.
GOV_CODED = {
    "faa_registry__owners": "s.registrant_types LIKE '%Government%'",
    "faa_registry__aircraft": "s.registrant_type = '5'",
    "fmcsa_census__carriers": "(s.classdef LIKE '%GOVERNMENT%' OR s.classdef LIKE '%INDIAN TRIBE%')",
    "sam_fpds_entities__entities": "(s.entity_structure IN ('2A','CY') OR EXISTS (SELECT 1 FROM json_each("
                                   "CASE WHEN json_valid(s.business_types) THEN s.business_types ELSE '[]' END) j "
                                   "WHERE j.value IN ('2R','2F','12','3I','C6','C7','C8','M8','1R','G6','G7','G8',"
                                   "'HB','1A')))",
    "usaspending_awards__recipients": "(s.business_types LIKE '%government%' OR s.business_types LIKE '%higher_education%'"
                                      " OR s.business_types LIKE '%educational_institution%' OR s.business_types LIKE "
                                      "'%hospital%')",
    "gleif_lei__entities": "s.category IN ('RESIDENT_GOVERNMENT_ENTITY','INTERNATIONAL_ORGANIZATION')",
    "gleif_lei__keyword_hits": "s.category IN ('RESIDENT_GOVERNMENT_ENTITY','INTERNATIONAL_ORGANIZATION')",
}


def is_street_col(c):
    return ("street" in c or "address" in c) and not c.endswith(("_basis", "_kind"))


def is_dba_col(c):
    return "dba" in c


# acq_targets in the gz: compact columns (name, city, state and zip5 are in entities; join on entity_id) and the first
# cut of this ladder that keeps the gz within GZ_MAX_BYTES. (label, where, score threshold or None, facts rank limit:
# None = facts on every row, N = facts only on add-on rows ranked N or better in their segment, 0 = no facts column).
ACQ_KEEP = ["entity_id", "segment", "score", "score_est", "rank_in_segment", "size_band", "size_basis", "score_parts",
            "facts", "basis", "min_conf", "n_datasets", "dup_of", "individual"]
ACQ_LADDER = [
    ("rows scoring 25 or more, facts on every row", "s.score >= 25", 25, None),
    ("rows scoring 25 or more, facts on add-on rows ranked 2,000 or better in their segment", "s.score >= 25", 25, 2000),
    ("rows scoring 25 or more, facts on add-on rows ranked 1,000 or better in their segment", "s.score >= 25", 25, 1000),
    ("rows scoring 25 or more, facts on add-on rows ranked 500 or better in their segment", "s.score >= 25", 25, 500),
    ("rows scoring 25 or more, without the facts column", "s.score >= 25", 25, 0),
    ("rows scoring 40 or more, without the facts column", "s.score >= 40", 40, 0),
    ("add-on rows ranked 500 or better in their segment, without the facts column", "s.rank_in_segment <= 500", None, 0),
]


def resolve_meta(conn):
    if not has_table(conn, "_resolve_meta"):
        return {}
    return {k: json.loads(v) for k, v in conn.execute("SELECT key, value FROM _resolve_meta")}


def acq_is_stale(conn, meta):
    if not has_table(conn, "acq_targets"):
        return True
    # score.py marks _resolve_meta after it writes acq_targets; resolve.py recreates _resolve_meta, so the marker means
    # "scored since the last resolve" (the fingerprint alone misreads a rescore that leaves every score unchanged)
    if meta.get("acq_targets_scored_after_resolve"):
        return False
    c, s, m = conn.execute("SELECT count(*), total(score), max(rowid) FROM acq_targets").fetchone()
    return "%d|%.4f|%s" % (c, s, m) == meta.get("acq_targets_fingerprint_at_resolve")


def gz_size(path):
    """Bytes the file takes gzipped at level 9 (counted while streaming; nothing is written)."""
    z, n = zlib.compressobj(9, zlib.DEFLATED, 31), 0
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            n += len(z.compress(b))
    return n + len(z.flush())


def file_has(path, needles):
    """Which of the byte strings occur in the file (streamed with overlap)."""
    found, tail, k = set(), b"", max(len(x) for x in needles)
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            buf = tail + b
            found |= {x for x in needles if x in buf}
            tail = buf[-k:]
    return found


def _rows(conn, sql, args=()):
    return conn.execute(sql, args).fetchall()


def _delete_rowids(pub, t, rids):
    if not rids:
        return 0
    pub.execute("DELETE FROM temp.scr_ids")
    pub.executemany("INSERT INTO temp.scr_ids VALUES (?)", [(r,) for r in rids])
    return pub.execute('DELETE FROM "%s" WHERE rowid IN (SELECT rid FROM temp.scr_ids)' % t).rowcount


def _gov_rowids(pub, t):
    """rowids of table t (local database attached as src) that the source codes as a government body (GOV_CODED)."""
    expr = GOV_CODED.get(t)
    if not expr:
        return set()
    return {r for (r,) in _rows(pub, 'SELECT s.rowid FROM src."%s" s WHERE %s' % (t, expr))}


def _json_list(v):
    if isinstance(v, str) and v.startswith("["):
        try:
            x = json.loads(v)
            return x if isinstance(x, list) else None
        except ValueError:
            return None
    return None


def _item_name(x):
    """The name in a name-list entry: the entry itself, or its 'name' field (GLEIF other_names are {name, type})."""
    if isinstance(x, dict):
        x = x.get("name")
    return x if isinstance(x, str) else None


def _list_names(v):
    """Every name in a name-list value (JSON list of strings or {name, ...} objects, or one plain string)."""
    lst = _json_list(v)
    return [n for n in (_item_name(x) for x in (lst if lst is not None else [v])) if n]


def apply_screens(pub, sc):
    """Run the name allow-list on the published copy (before VACUUM) as a count only (owner decision, 2026-12-09:
    nothing is dropped, blanked or cut because a name reads as a person). Counts, per table and reason, the names that
    read or do not read as a business, the trade names, other names and name-list entries that do not, and the streets
    that do not start at a street number. Strips e-mail addresses from any text (kept: contact e-mails are not part of
    the registrant record the decision covers). Returns counts (no names)."""
    C = collections.Counter
    st = {"judged": C(), "reasons": C(), "names_not_read_as_a_business": C(), "dba_not_read_as_a_trade_name": C(),
          "other_names_not_read_as_a_business": C(), "list_entries_not_read_as_a_business": C(),
          "streets_not_starting_at_a_number": C(), "emails_removed": C(), "gov_coded_rows": C()}
    tables = [r[0] for r in _rows(pub, "SELECT name FROM main.sqlite_master WHERE type='table' ORDER BY name")]
    gov_recs = set()                             # (dataset, tbl, rowid) coded as a government body by its source
    for t in [t for t in tables if t != "entities"] + [t for t in tables if t == "entities"]:
        cols = table_cols(pub, t)
        if t.startswith(SCREEN_SKIP) or "name" not in cols:
            continue
        ds, _, tb = t.partition("__")
        if t == "entities":
            gov_ent = {e for (e, d, b, r) in _rows(pub, "SELECT entity_id, dataset, tbl, rid FROM links WHERE merged=1")
                       if (d, b, r) in gov_recs}
            st["gov_coded_rows"][t] = len(gov_ent)
            rows = ((e in gov_ent, n) for (e, n) in _rows(pub, "SELECT entity_id, name FROM entities"))
        else:
            gov = _gov_rowids(pub, t)
            gov_recs |= {(ds, tb, r) for r in gov}
            st["gov_coded_rows"][t] = len(gov)
            rows = ((r in gov, n) for (r, n) in _rows(pub, 'SELECT rowid, name FROM "%s"' % t))
        for g, name in rows:
            ok, why = sc.judge(name, g)
            st["judged"][t] += 1
            st["reasons"]["%s|%s" % (t, why)] += 1
            if not ok:
                st["names_not_read_as_a_business"][t] += 1
    for t in tables:
        if t.startswith(SCREEN_SKIP):
            continue
        for c in table_cols(pub, t):
            if c != "name" and (is_dba_col(c) or c in NAME_BLANK_COLS):
                test = sc.is_trade_name if is_dba_col(c) else sc.is_business_name
                n = sum(1 for (v,) in _rows(pub, 'SELECT "%s" FROM "%s" WHERE "%s" IS NOT NULL' % (c, t, c))
                        if str(v).strip() and not test(v))
                st["dba_not_read_as_a_trade_name" if is_dba_col(c) else "other_names_not_read_as_a_business"][
                    "%s.%s" % (t, c)] += n
            elif c in NAME_LIST_COLS:
                st["list_entries_not_read_as_a_business"]["%s.%s" % (t, c)] += sum(
                    1 for (v,) in _rows(pub, 'SELECT "%s" FROM "%s" WHERE "%s" IS NOT NULL' % (c, t, c))
                    for x in _list_names(v) if not sc.is_business_name(x))
            elif is_street_col(c):
                st["streets_not_starting_at_a_number"]["%s.%s" % (t, c)] += sum(
                    1 for (v,) in _rows(pub, 'SELECT "%s" FROM "%s" WHERE "%s" IS NOT NULL' % (c, t, c))
                    for x in _list_names(v) if isinstance(x, str) and sc.clean_street(x)[1])
    # e-mail addresses anywhere (personal contact data, not part of the registrant record; none is published)
    for t in tables:
        for c in table_cols(pub, t):
            upd = []
            for r, v in _rows(pub, 'SELECT rowid, "%s" FROM "%s" WHERE typeof("%s")=\'text\' AND "%s" LIKE \'%%@%%.%%\''
                              % (c, t, c, c)):
                n = len(EMAIL_RE.findall(v))
                if n:
                    st["emails_removed"]["%s.%s" % (t, c)] += n
                    y = re.sub(r"\s{2,}", " ", EMAIL_RE.sub("", v)).strip(" ,;-")
                    upd.append((y or None, r))
            pub.executemany('UPDATE "%s" SET "%s"=? WHERE rowid=?' % (t, c), upd)
    pub.commit()
    return st


def residual_check(pub, sc):
    """Re-reads the published copy: every name must pass the allow-list (with the government rule, which is the widest),
    every trade name and other name column must pass it, and every street must already start at its number. Returns
    {table.column: count} of values that do not: a report since 2026-12-09 (nothing is blanked, so it is not a gate)."""
    out = collections.Counter()
    for (t,) in _rows(pub, "SELECT name FROM main.sqlite_master WHERE type='table'"):
        if t.startswith(SCREEN_SKIP):
            continue
        for c in table_cols(pub, t):
            vals = (v for (v,) in _rows(pub, 'SELECT "%s" FROM "%s" WHERE "%s" IS NOT NULL' % (c, t, c)))
            if c == "name":
                out["%s.%s" % (t, c)] += sum(1 for v in vals if not sc.is_business_name(v, gov=True))
            elif is_dba_col(c):
                out["%s.%s" % (t, c)] += sum(1 for v in vals if not sc.is_trade_name(v))
            elif c in NAME_BLANK_COLS:
                out["%s.%s" % (t, c)] += sum(1 for v in vals if not sc.is_business_name(v))
            elif c in NAME_LIST_COLS:
                out["%s.%s" % (t, c)] += sum(1 for v in vals for x in _list_names(v) if not sc.is_business_name(x))
            elif is_street_col(c):
                out["%s.%s" % (t, c)] += sum(1 for v in vals for x in _list_names(v) if sc.clean_street(x)[1])
    return {k: v for k, v in out.items() if v}


AUDIT_EXTRA_NAME_COLS = ("carrier_name", "lender_name")
AUDIT_KEYS = ("person_like_no_business_word", "multi_party_part_reads_like_a_person", "multi_party_values",
              "initials_next_to_industry_word",
              "non_dictionary_word_next_to_industry_word", "acronym_next_to_industry_word",
              "legal_entity_with_initials_next_to_industry_word",
              "legal_entity_with_non_dictionary_word_next_to_industry_word", "legal_entity_named_like_a_person",
              "known_firm_named_after_people", "not_starting_with_a_number", "care_of_or_attention_left",
              "part_reads_like_a_person")


def privacy_audit(pub, sc):
    """The independent audit of the published copy (audit_counts): every value of every name, trade name, other name,
    name list and street column is read (not a sample). Returns {table.column: {kind, counts}}."""
    res = collections.OrderedDict()
    for (t,) in _rows(pub, "SELECT name FROM main.sqlite_master WHERE type='table' ORDER BY name"):
        if t.startswith(("faa_airports_fuel__", "faa_registry__models", "usaspending_awards__naics_desc",
                         "usaspending_awards__psc_desc", "match_stats", "resolution_meta", "links")):
            continue
        for c in table_cols(pub, t):
            if is_dba_col(c):
                kind = "trade_name"
            elif c == "name" or c in NAME_BLANK_COLS or c in NAME_LIST_COLS or c in AUDIT_EXTRA_NAME_COLS:
                kind = "name"
            elif is_street_col(c):
                kind = "street"
            else:
                continue
            vals = []
            for (v,) in _rows(pub, 'SELECT "%s" FROM "%s" WHERE "%s" IS NOT NULL' % (c, t, c)):
                vals.extend(_list_names(v))
            cnt = audit_counts(vals, kind, sc)
            if cnt.get("values_read"):
                res["%s.%s" % (t, c)] = {"kind": kind, **dict(sorted(cnt.items()))}
    return res


def acq_select(pub, step, entities_db="main"):
    label, where, thr, frank = step
    have = [r[1] for r in _rows(pub, "PRAGMA src.table_info(acq_targets)")]
    cols = [c for c in ACQ_KEEP if c in have and not (frank == 0 and c == "facts")]
    sel = ["CASE WHEN s.rank_in_segment <= %d THEN s.facts END" % frank if (c == "facts" and frank) else 's."%s"' % c
           for c in cols]
    sql = ("SELECT %s FROM src.acq_targets s WHERE %s AND s.entity_id IN (SELECT entity_id FROM %s.entities) "
           "ORDER BY s.segment, s.rank_in_segment IS NULL, s.rank_in_segment, s.score DESC, s.entity_id"
           % (", ".join(sel), where, entities_db))
    return cols, sql


ACQ_NAME_RE = re.compile(r"(owned by|part of the registrations under|same name as platform-size|shared with "
                         r"platform-size|the full name of platform-size|shared with platform parent|joint venture with "
                         r"platform parent) (.+?)(?= \(|;|\)|$)")


def acq_finish(conn, sc, entities_db="main"):
    """Publish-time fix on the published acq_targets: dup_of is cleared when the entity it points to is not published.
    Parent and platform names in size_basis are kept as scored (owner decision, 2026-12-09). Returns counts."""
    n = collections.Counter()
    cols = table_cols(conn, "acq_targets")
    if "dup_of" in cols:
        n["dup_of_cleared"] = conn.execute(
            "UPDATE acq_targets SET dup_of=NULL WHERE dup_of IS NOT NULL AND dup_of NOT IN (SELECT entity_id FROM "
            "%s.entities)" % entities_db).rowcount
    conn.commit()
    return n


def acq_probe_size(work_dir, pub_path, step, sc):
    """gz bytes of a database holding only this cut of acq_targets (an estimate of what it adds to the gz)."""
    probe = os.path.join(work_dir, "acq_probe.sqlite")
    if os.path.exists(probe):
        os.remove(probe)
    c = sqlite3.connect(probe)
    c.execute("ATTACH DATABASE ? AS src", (DB_PATH,))
    c.execute("ATTACH DATABASE ? AS p", (pub_path,))
    cols, sql = acq_select(c, step, "p")
    c.execute("CREATE TABLE acq_targets (%s)" % ", ".join('"%s"' % x for x in cols))
    c.execute("INSERT INTO acq_targets %s" % sql)
    c.commit()
    acq_finish(c, sc, "p")
    n = c.execute("SELECT count(*) FROM acq_targets").fetchone()[0]
    c.execute("DETACH DATABASE src")
    c.execute("DETACH DATABASE p")
    c.execute("VACUUM")
    c.close()
    z = gz_size(probe)
    os.remove(probe)
    return n, z


def acq_fingerprint_pub(pub):
    """rows|total score|sha256 (first 16 hex) of the sorted 'entity_id|segment|score' lines of the published table."""
    h = hashlib.sha256()
    for e, sg, sc in _rows(pub, "SELECT entity_id, segment, score FROM acq_targets ORDER BY entity_id, segment"):
        h.update(("%s|%s|%.4f\n" % (e, sg, sc or 0)).encode())
    c, s = pub.execute("SELECT count(*), total(score) FROM acq_targets").fetchone()
    return "%d|%.4f|%s" % (c, s, h.hexdigest()[:16])


def write_gz(src_path, gz_path):
    h, tmp = hashlib.sha256(), gz_path + ".tmp"
    with open(src_path, "rb") as fin, open(tmp, "wb") as raw:
        with gzip.GzipFile(filename="atl_public.sqlite", mode="wb", compresslevel=9, fileobj=raw, mtime=0) as gz:
            for b in iter(lambda: fin.read(1 << 20), b""):
                gz.write(b)
    with open(tmp, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return tmp, os.path.getsize(tmp), h.hexdigest()


# ------------------------------------------------------------------------------------------------ web files
# The web files (data/public/web/*.json) carry names, trade names and streets too, so publish gives them the same screen
# as the database. Airline names (bts_t100), airport names (faa_airports_fuel), the per-state counts (state_registries)
# and the Sources drawer list (sources.json) hold no business or person names and are not screened.
WEB_SKIP_FILES = ("bts_t100.json", "faa_airports_fuel.json", "faa_airport_5010.json", "bts_carrier_stats.json",
                  "eia_jet_fuel.json", "freight_flows.json", "census_business_patterns.json", "sources.json", "state_registries.json",
                  "census_port_hs6_imports_monthly.json", "census_port_hs6_exports_monthly.json", "cbp_border_wait_times.json",
                  "bts_supply_chain_freight_indicators.json", "imf_portwatch_daily_ports.json",
                  "stb_ep724_rail_service.json", "bts_tsi_freight.json", "faa_cy_all_cargo_airports.json")
WEB_PARENT_PLACEHOLDER = "a parent not named here"
WEB_NOTE_RE = re.compile(r"\s*(At publish, the name screen.*?see privacy_screen\)\.|Registrant records are listed as "
                         r"the publisher releases them.*?see privacy_screen\.)", re.S)
WEB_RULE_TEXT = ("build_db.py publish reads this file like the database (owner decision, 2026-12-09: registrant "
                 "records are published as the publisher releases them): no row is dropped and no name or street is "
                 "blanked or cut; HTML entities in names (&amp;, &#39;) are decoded; a file keyed by faa_cert, "
                 "dot_number, uei or lei gets an individual column (1 when the published database row with that key "
                 "is a person or sole proprietor). The counts are what the name allow-list would not read as a "
                 "business; they are a report, not a filter.")
WEB_COUNT_KEYS = ("names_not_read_as_a_business", "trade_names_not_read_as_a_trade_name",
                  "other_names_not_read_as_a_business", "streets_not_starting_at_a_number", "html_entities_decoded",
                  "rows_flagged_individual")


def _web_tables(d):
    """(container, cols key, rows key) for every columnar table in a web file (top level, '<x>_cols'/'<x>_rows' pairs,
    and {cols, rows} objects one or two levels down)."""
    out = []
    if isinstance(d.get("cols"), list) and isinstance(d.get("rows"), list):
        out.append((d, "cols", "rows"))
    for k, v in list(d.items()):
        if k.endswith("_cols") and isinstance(v, list) and isinstance(d.get(k[:-5] + "_rows"), list):
            out.append((d, k, k[:-5] + "_rows"))
        if isinstance(v, dict):
            if isinstance(v.get("cols"), list) and isinstance(v.get("rows"), list):
                out.append((v, "cols", "rows"))
            for vv in v.values():
                if isinstance(vv, dict) and isinstance(vv.get("cols"), list) and isinstance(vv.get("rows"), list):
                    out.append((vv, "cols", "rows"))
    return out


def _web_role(c):
    if c == "name":
        return "name"
    if is_dba_col(c):
        return "dba"
    if c in NAME_BLANK_COLS:
        return "other"
    if is_street_col(c):
        return "street"
    return None


def _web_decode(v, st):
    if isinstance(v, str):
        u = html.unescape(v)
        if u != v:
            st["html_entities_decoded"] += 1
            return u
    return v


def _web_count_cols(row, roles, sc, st):
    """Counts trade names, other names and streets in one row that the allow-list does not accept (nothing changes)."""
    for i, role in roles:
        v = row[i]
        if not isinstance(v, str) or not v.strip() or role == "name":
            continue
        if role == "dba" and not sc.is_trade_name(v):
            st["trade_names_not_read_as_a_trade_name"] += 1
        elif role == "other" and not sc.is_business_name(v):
            st["other_names_not_read_as_a_business"] += 1
        elif role == "street" and sc.clean_street(v)[1]:
            st["streets_not_starting_at_a_number"] += 1


def screen_web_file(d, fname, sc, indiv_keys, gov_keys):
    """Reads one parsed web file in place: decodes HTML entities in names, counts what the allow-list would not accept,
    and adds an individual column where a key column ties rows to published rows. Returns (counts, per-segment counts of
    individual rows for acquisition)."""
    st, seg_ind = collections.Counter(), collections.Counter()
    if fname == "acquisition_targets.json":
        for r in d.get("rows") or []:
            st["rows_before"] += 1
            if not isinstance(r, dict):
                continue
            r["name"] = _web_decode(r.get("name"), st)
            if not sc.is_business_name(r.get("name")):
                st["names_not_read_as_a_business"] += 1
            if r.get("individual"):
                st["rows_flagged_individual"] += 1
                seg_ind[r.get("segment")] += 1
            par = r.get("parent")
            if isinstance(par, dict) and isinstance(par.get("name"), str):
                par["name"] = _web_decode(par["name"], st)
                if par["name"] != WEB_PARENT_PLACEHOLDER and not sc.is_business_name(par["name"]):
                    st["other_names_not_read_as_a_business"] += 1
        st["rows_after"] = len(d.get("rows") or [])
        return st, seg_ind
    for cont, ck, rk in _web_tables(d):
        cols = cont[ck]
        roles = [(i, _web_role(c)) for i, c in enumerate(cols) if _web_role(c)]
        keyi = [(i, c) for i, c in enumerate(cols) if c in WEB_KEY_COLS]
        add_ind = bool(keyi) and "individual" not in cols and "name" in cols
        if not roles and not add_ind:
            continue
        namei = cols.index("name") if "name" in cols else None
        indi = cols.index("individual") if "individual" in cols else None
        rows = []
        for row in cont[rk]:
            st["rows_before"] += 1
            if not isinstance(row, list) or len(row) != len(cols):
                rows.append(row)
                continue
            row = list(row)
            for i, role in roles:
                if role != "street":
                    row[i] = _web_decode(row[i], st)
            kv = [(c, str(row[i])) for i, c in keyi if row[i] is not None]
            if namei is not None and isinstance(row[namei], str) and not (
                    trade_name_ok(row[namei], sc) if lenient_web(fname) else
                    sc.is_business_name(row[namei], gov=any(v in gov_keys.get(c, ()) for c, v in kv))):
                st["names_not_read_as_a_business"] += 1
            _web_count_cols(row, roles, sc, st)
            if add_ind:
                row.append(1 if any(v in indiv_keys.get(c, ()) for c, v in kv) else 0)
            if (row[indi] if indi is not None else row[-1] if add_ind else 0):
                st["rows_flagged_individual"] += 1
            rows.append(row)
        if add_ind:
            cont[ck] = cols + ["individual"]
        cont[rk] = rows
        st["rows_after"] += len(rows)
    return st, seg_ind


def web_values(d, fname):
    """(column label, kind, values) of every screened name, trade name, other name and street in a web file, plus the
    unscreened lender names (read by the audit for information)."""
    out = collections.defaultdict(list)
    if fname == "acquisition_targets.json":
        for r in d.get("rows") or []:
            if isinstance(r, dict):
                out[("rows.name", "name")].append(r.get("name"))
                par = r.get("parent")
                if isinstance(par, dict) and par.get("name") != WEB_PARENT_PLACEHOLDER:
                    out[("rows.parent.name", "other")].append(par.get("name"))
        return out
    for cont, ck, rk in _web_tables(d):
        cols = cont[ck]
        for i, c in enumerate(cols):
            role = _web_role(c) or ("lender" if c == "lender_name" else None)
            if role:
                out[("%s.%s" % (rk, c), role)].extend(r[i] for r in cont[rk] if isinstance(r, list) and len(r) == len(cols))
    return out


def web_residual(d, fname, sc, gov_keys):
    """Values in a web file that the allow-list does not accept: a report since 2026-12-09 (not a gate)."""
    bad = collections.Counter()
    gov_names = set()
    flagged = flagged_web(d)
    if fname != "acquisition_targets.json":
        for cont, ck, rk in _web_tables(d):
            cols = cont[ck]
            if "name" in cols:
                ni = cols.index("name")
                for r in cont[rk]:
                    if isinstance(r, list) and any(c in WEB_KEY_COLS and r[i] is not None and str(r[i]) in gov_keys.get(c, ())
                                                   for i, c in enumerate(cols)):
                        gov_names.add(r[ni])
    for (col, role), vals in web_values(d, fname).items():
        for v in vals:
            if v is None or (isinstance(v, str) and not v.strip()):
                if role == "name":
                    bad[col] += 1
                continue
            if role == "name" and not flagged and not (trade_name_ok(v, sc) if lenient_web(fname) else
                                       sc.is_business_name(v, gov=v in gov_names)):
                bad[col] += 1
            elif role == "dba" and not sc.is_trade_name(v):
                bad[col] += 1
            elif role == "other" and not sc.is_business_name(v):
                bad[col] += 1
            elif role == "street" and sc.clean_street(v)[1]:
                bad[col] += 1
    return {"%s:%s" % (fname, k): v for k, v in bad.items() if v}


def web_audit(d, fname, sc):
    res = collections.OrderedDict()
    for (col, role), vals in sorted(web_values(d, fname).items()):
        kind = "street" if role == "street" else "trade_name" if role == "dba" else "name"
        cnt = audit_counts([v for v in vals if isinstance(v, str)], kind, sc)
        if cnt.get("values_read"):
            res[col] = {"kind": kind, **dict(sorted(cnt.items()))}
    return res


def screen_web_files(sc, indiv_keys, gov_keys, built, web_dir=WEB_DIR):
    """Reads every web file (except WEB_SKIP_FILES) in memory. Returns {file: {"text", "report"}}; nothing is written
    here (publish writes them after the gz and index.json are ready)."""
    out = collections.OrderedDict()
    for path in sorted(glob.glob(os.path.join(web_dir, "*.json"))):
        fname = os.path.basename(path)
        if fname in WEB_SKIP_FILES:
            continue
        raw = open(path, "rb").read()
        d = json.loads(raw)
        if not isinstance(d, dict):
            continue
        st, seg_ind = screen_web_file(d, fname, sc, indiv_keys, gov_keys)
        counts = collections.OrderedDict((k, st.get(k, 0)) for k in WEB_COUNT_KEYS)
        ps = collections.OrderedDict([("built", built), ("rule", WEB_RULE_TEXT), ("rows_listed", st.get("rows_after", 0)),
                                      ("counts_this_publish", counts)])
        if fname == "acquisition_targets.json":
            ps["individual_rows_by_segment"] = dict(sorted((k, v) for k, v in seg_ind.items() if v))
        d["privacy_screen"] = ps
        sentence = (" Registrant records are listed as the publisher releases them (owner decision, 2026-12-09)%s; see "
                    "privacy_screen." % (", and %s flagged individual (a person or sole proprietor)"
                                          % _plural(counts["rows_flagged_individual"], "row is", "rows are")
                                          if counts["rows_flagged_individual"] else ""))
        tk = "note" if isinstance(d.get("note"), str) else "rule" if isinstance(d.get("rule"), str) else None
        if tk:
            d[tk] = WEB_NOTE_RE.sub("", d[tk]).rstrip() + sentence
        m = re.match(rb"[\[{]\n( +)", raw)
        asc = re.search(rb"\\u[0-9a-fA-F]{4}", raw) is not None
        text = (json.dumps(d, indent=len(m.group(1)), ensure_ascii=asc) if m else
                json.dumps(d, separators=(",", ":"), ensure_ascii=asc)) + ("\n" if raw.endswith(b"\n") else "")
        rep = collections.OrderedDict([("rows_before", st.get("rows_before", 0)), ("rows_after", st.get("rows_after", 0))])
        rep.update(counts)
        if fname == "acquisition_targets.json":
            rep["individual_rows_by_segment"] = ps["individual_rows_by_segment"]
        rep["bytes"] = len(text.encode("utf-8"))
        rep["not_accepted_by_the_allow_list"] = web_residual(d, fname, sc, gov_keys)
        rep["audit"] = web_audit(d, fname, sc)
        out[fname] = {"text": text, "report": rep, "path": path}
    return out


# ------------------------------------------------------------------------------------------------ trade file
# Trade, port and freight-context datasets go in a second, smaller file (atl_trade.sqlite.gz) so the main file stays
# under its limit and the backend's first load stays fast. The backend downloads and ATTACHes it only when a query
# names one of its tables. Company-level facts from EIA and EXIM that resolve to companies are in acq_targets facts.
TRADE_DATASETS = ("census_port_hs6_imports_monthly", "census_port_hs6_exports_monthly", "eia_company_level_imports",
                  "exim_authorizations", "cbp_border_wait_times", "ca_cbsa_border_wait_times",
                  "bts_supply_chain_freight_indicators", "imf_portwatch_daily_ports", "stb_ep724_rail_service",
                  "bts_tsi_freight", "faa_cy_all_cargo_airports", "uk_hmrc_traders", "ca_importers_database")
# Lead and trigger tables for the portfolio companies' buyer-lead views, plus the flagged diligence tables (names ending
# _diligence), go in a third file, atl_leads.sqlite.gz, loaded the same way. Its own build step, build_leads.py, writes the
# per-company lead tables (dataset "leads") from the stage files of the datasets below.
LEADS_DATASETS = ("leads", "usaspending_contract_end_dates", "usaspending_refueler_awards",
                  "sam_opps_notice_types", "dla_into_plane", "faa_aip_grants_fy2026", "epa_echo_facilities",
                  "epa_rcra_generators", "epa_tri_facilities", "fedreg_airworthiness_directives", "fedreg_cso_exhibitions",
                  "fedreg_ftz_notices", "faa_sdr", "faa_registry_changes", "faa_quarterly_enforcement",
                  "usda_fsis_establishments", "texas_jeti_agreements", "fmcsa_authority_history", "irs_eo_museums",
                  "dod_sbir_topics", "gcat_satcat", "dol_form5500_multiyear", "census_susb_receipts", "fed_h15_rates",
                  "epa_rcra_generators", "epa_tri_facilities", "usaspending_contracts_delta")
# FMCSA authority events (160k rows) get their own lazily loaded file so the leads file stays small
CARRIER_DATASETS = ("fmcsa_authority_history",)
LEADS_DATASETS = tuple(d for d in LEADS_DATASETS if d not in CARRIER_DATASETS)
SUBAWARD_DATASETS = ("usaspending_subawards",)
EXTRA_DBS = {"trade": TRADE_DATASETS, "leads": LEADS_DATASETS, "carriers": CARRIER_DATASETS,
             "subawards": SUBAWARD_DATASETS}
TRADE_GZ_PATH = os.path.join(PUBLIC, "atl_trade.sqlite.gz")
TRADE_GZ_MAX_BYTES = 15_000_000
EXTRA_GZ_MAX_BYTES = {"trade": 15_000_000, "leads": 30_000_000, "carriers": 15_000_000, "subawards": 20_000_000,
                      "registry": 30_000_000}
# The large registrant tables (owner decision, 2026-12-09: published with individuals and their registered addresses)
# go in a sixth file, atl_registry.sqlite.gz, loaded on first use, so the main file stays at or under GZ_MAX_BYTES.
# Unlike the files above they are chosen by table, not dataset, and they are built inside publish() with the main
# file's rules (PUBLISH_RULES, SIZE_DROPS, the individual column), then moved out before the main gz is measured.
# entities, links and acq_targets stay in the main file, and so does usaspending_awards__recipients (moved back to keep
# the registry file about 3 MB under its limit; the main file has more room).
REGISTRY_TABLES = ("fmcsa_census__carriers", "fmcsa_census__brokers", "sba_loans__loans", "sba_loans__borrowers",
                   "sam_fpds_entities__entities", "faa_registry__aircraft", "faa_registry__owners")
ALL_EXTRA_DBS = tuple(EXTRA_DBS) + ("registry",)
TRADE_NAME_COLS = ("name", "importer", "receiver", "exporter", "company", "trader", "operator", "prime_name", "parent_name",
                   "dba", "vendor")
TRADE_NAMED = ("eia_company_level_imports", "exim_authorizations", "uk_hmrc_traders", "ca_importers_database")


def flagged_web(d):
    """Web files that carry an "individual" column flag person-shaped names instead of dropping them (the lead files)."""
    try:
        return any("individual" in (cont[ck] or []) for cont, ck, rk in _web_tables(d))
    except Exception:   # noqa: BLE001
        return False


def lenient_web(fname):
    """Web files whose company names take trade_name_ok (company lists already person-screened by their fetchers)."""
    return fname[:-5] in TRADE_NAMED or fname[:-5] in LEADS_DATASETS or fname[:-5] in CARRIER_DATASETS or fname.startswith("leads_")


def extra_db_of(t):
    if t in REGISTRY_TABLES:
        return "registry"
    ds = t.partition("__")[0]
    return next((db for db, dss in EXTRA_DBS.items() if ds in dss), None)


def is_trade_table(t):
    return extra_db_of(t) is not None


TRADE_PERSON_REASONS = ("empty", "given_name", "personal_suffix", "person_shape", "initials_and_name", "person_and_co",
                        "initials", "kin_word_after_a_name", "multi_party_person", "person_partnership")


def trade_name_ok(name, sc=None):
    """The screen for company names in the trade datasets (EIA importers, EXIM exporters, HMRC and Canadian trader
    lists), whose fetchers already drop names that read as a person. A name passes the allow-list, or fails it only
    for having no business word or a word not in the dictionary (Sikorsky Aircraft, ExxonMobil, Airbus Helicopters)
    and is not made only of given names and surnames. Every person-shaped reason still drops the row."""
    sc = sc or name_screen()
    ok, why = sc.judge(name)
    if ok:
        return True
    if why in TRADE_PERSON_REASONS:
        return False
    words = [w for w in re.findall(r"[A-Z]+", str(name).upper()) if len(w) > 1]
    return bool(words) and not all(sc._name_word(w) for w in words)


def publish_trade(index_path=INDEX_PATH, gz_path=TRADE_GZ_PATH):
    return publish_extra("trade", index_path, gz_path)


def publish_extra(db, index_path=INDEX_PATH, gz_path=None):
    """Writes atl_<db>.sqlite.gz from that file's tables in the local database (PUBLISH_RULES apply), counts the
    company names the allow-list does not read as a business (nothing is dropped or blanked since 2026-12-09), and
    adds <db>_db and the tables (marked "db": db) to index.json. Returns the index entry, or None when there are no
    tables."""
    src = sqlite3.connect(DB_PATH)
    gz_path = gz_path or os.path.join(PUBLIC, "atl_%s.sqlite.gz" % db)
    tabs = [t for (t,) in src.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name") if extra_db_of(t) == db]
    src.close()
    if not tabs:
        log("%s file: no tables in the local database; skipped" % db)
        return None
    path = os.path.join(STAGE, "atl_%s_publish.sqlite" % db)
    if os.path.exists(path):
        os.remove(path)
    pub = sqlite3.connect(path)
    pub.execute("ATTACH DATABASE ? AS src", (DB_PATH,))
    tables, dropped, blanked = [], collections.Counter(), collections.Counter()
    for t in tabs:
        rule = PUBLISH_RULES.get(t, {})
        if rule.get("omit"):
            continue
        cols = [r[1] for r in pub.execute('PRAGMA src.table_info("%s")' % t)]
        keep = [c for c in (rule.get("keep") or cols) if c in cols and c not in rule.get("drop", [])]
        where = ("WHERE " + rule["where"]) if rule.get("where") else ""
        pub.execute('CREATE TABLE "%s" (%s)' % (t, ", ".join('"%s"' % c for c in keep)))
        pub.execute('INSERT INTO "%s" (rowid, %s) SELECT s.rowid, %s FROM src."%s" s %s' % (
            t, ", ".join('"%s"' % c for c in keep), ", ".join('s."%s"' % c for c in keep), t, where))
        n_c, _by, _ex = clear_org_flags(pub, t)
        if n_c:
            log("org signals %-40s cleared %6d  e.g. %s" % (t, n_c, "; ".join("%s (%s)" % (e[0], e[1]) for e in _ex[:2])))
        ncols = [] if (t.partition("__")[0] not in TRADE_NAMED or db != "trade") else [
            c for c in keep if c in TRADE_NAME_COLS or (c.endswith("_name") and c.startswith(("importer", "receiver", "exporter", "company", "trader")))]
        primary = next((c for c in ("name", "exporter", "importer", "trader", "company") if c in ncols), None)
        for c in ncols:     # counted only (owner decision, 2026-12-09): the row and its names stay as published
            bad = sum(1 for (rid, v) in pub.execute('SELECT rowid, "%s" FROM "%s"' % (c, t))
                      if v and not str(v).upper().startswith("UNKNOWN PROCESSOR") and not trade_name_ok(v))
            dropped[t] += bad if c == primary else 0
            blanked[t] += 0 if c == primary else bad
        tables.append(t)
    pub.commit()
    pub.execute("DETACH DATABASE src")
    pub.execute("VACUUM")
    pub.close()
    return write_extra(db, path, tables, index_path, gz_path,
                       {t: {"names_not_read_as_a_business": dropped[t],
                            "other_names_not_read_as_a_business": blanked[t]} for t in tables})


def write_extra(db, path, tables, index_path, gz_path, extra_cols=None):
    """Gzips one extra file (built at path), checks its size and content, and adds <db>_db and its tables (marked
    "db": db) to index.json. Returns the index entry."""
    old = json.load(open(index_path)) if os.path.exists(index_path) else {}
    old_about = {x.get("name"): x.get("about") for x in old.get("tables") or []}
    pub = sqlite3.connect(path)
    entries = []
    for t in tables:
        n = pub.execute('SELECT count(*) FROM "%s"' % t).fetchone()[0]
        entries.append({"name": t, "rows": n, "db": db, "about": TABLE_ABOUT.get(t) or old_about.get(t),
                        "columns": table_cols(pub, t), **((extra_cols or {}).get(t) or {})})
    pub.close()
    tmp, gzb, sha = write_gz(path, gz_path)
    if gzb > EXTRA_GZ_MAX_BYTES[db]:
        os.remove(tmp)
        sys.exit("%s gz is %.2f MB, over the %.0f MB limit" % (db, gzb / 1e6, EXTRA_GZ_MAX_BYTES[db] / 1e6))
    if file_has(path, [b"/Users/", HOME.encode(), b"public-data-cache/"]):
        os.remove(tmp)
        sys.exit("the %s file contains a local path; nothing was written" % db)
    os.replace(tmp, gz_path)
    ix = old
    ix["%s_db" % db] = {"file": "data/public/atl_%s.sqlite.gz" % db, "bytes": gzb, "sha256": sha,
                         "sqlite_bytes": os.path.getsize(path), "limit_bytes": EXTRA_GZ_MAX_BYTES[db],
                         "note": "Extra file, loaded by the backend only when a query names one of its tables."}
    ix["tables"] = [x for x in ix.get("tables") or [] if x.get("db") != db] + entries
    with open(index_path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(ix, f, ensure_ascii=False, indent=1)
    os.replace(index_path + ".tmp", index_path)
    log("%s file: %d tables, %d rows, gz %.2f MB" % (db, len(entries), sum(e["rows"] for e in entries), gzb / 1e6))
    return ix["%s_db" % db]


def publish(built, out_dir=None, without_acq=False):
    n_tests = selftest()
    log("name allow-list self-test: %d cases pass" % n_tests)
    gz_path = os.path.join(out_dir, "atl_public.sqlite.gz") if out_dir else GZ_PATH
    index_path = os.path.join(out_dir, "index.json") if out_dir else INDEX_PATH
    work = out_dir or STAGE
    pub_path = os.path.join(work, "atl_public_publish.sqlite")
    src = sqlite3.connect(DB_PATH)
    meta = resolve_meta(src)
    if not meta or "merged" not in table_cols(src, "links"):
        sys.exit("links has no 'merged' column or _resolve_meta is missing: the local database was not resolved by "
                 "resolve.py (or score.py overwrote it). Run resolve.py, then score.py, then publish.")
    stale_acq = acq_is_stale(src, meta)
    if stale_acq and not without_acq:
        sys.exit("acq_targets is missing or was scored before the current entity resolution. Run score.py first "
                 "(or pass --without-acq to publish without it).")
    tables = [r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    src.close()
    if os.path.exists(pub_path):
        os.remove(pub_path)
    sc = name_screen()
    pub = sqlite3.connect(pub_path)
    pub.execute("PRAGMA journal_mode=OFF")
    pub.execute("PRAGMA synchronous=OFF")
    pub.execute("ATTACH DATABASE ? AS src", (DB_PATH,))

    # helper sets (temp tables, not published)
    pub.execute("CREATE TEMP TABLE pub_keep_lei (lei TEXT PRIMARY KEY)")
    pub.execute("INSERT OR IGNORE INTO pub_keep_lei SELECT g.lei FROM src.links l JOIN src.gleif_lei__entities g "
                "ON g.rowid=l.rid WHERE l.dataset='gleif_lei' AND l.tbl='entities'")
    pub.execute("INSERT OR IGNORE INTO pub_keep_lei SELECT lei FROM src.gleif_lei__keyword_hits WHERE lei IS NOT NULL")
    for col in ("direct_parent_lei", "ultimate_parent_lei"):
        pub.execute("INSERT OR IGNORE INTO pub_keep_lei SELECT g.%s FROM src.gleif_lei__entities g "
                    "WHERE g.lei IN (SELECT lei FROM pub_keep_lei) AND g.%s IS NOT NULL" % (col, col))
    pub.execute("CREATE TEMP TABLE pub_drop_entity (entity_id TEXT PRIMARY KEY)")
    pub.execute("INSERT INTO pub_drop_entity SELECT e.entity_id FROM src.entities e JOIN src.links l ON "
                "l.entity_id=e.entity_id AND l.merged=1 AND l.dataset='faa_registry' AND l.tbl='owners' "
                "JOIN src.faa_registry__owners o ON o.rowid=l.rid WHERE e.datasets='[\"faa_registry\"]' "
                "GROUP BY e.entity_id HAVING sum(coalesce(o.aircraft,0)) <= 1")
    pub.execute("INSERT OR IGNORE INTO pub_drop_entity SELECT e.entity_id FROM src.entities e JOIN src.links l ON "
                "l.entity_id=e.entity_id AND l.merged=1 AND l.dataset='sba_loans' AND l.tbl='borrowers' "
                "JOIN src.sba_loans__borrowers b ON b.rowid=l.rid WHERE e.datasets='[\"sba_loans\"]' "
                "GROUP BY e.entity_id HAVING max(b.last_approval) < '%d-10-01'" % (LOAN_MIN_FY - 1))

    report = collections.OrderedDict()
    omit_texts = []
    # tables with rows resolve.py read as a person (their published copy gets an individual column)
    pr_tables = {"%s__%s" % r for r in pub.execute("SELECT DISTINCT dataset, tbl FROM src._person_rows")} if pub.execute(
        "SELECT 1 FROM src.sqlite_master WHERE name='_person_rows'").fetchone() else set()
    for t in tables:
        rule = PUBLISH_RULES.get(t, {})
        if rule.get("omit") or t == "acq_targets" or extra_db_of(t) not in (None, "registry"):
            if rule.get("omit") and rule.get("text"):
                omit_texts.append(rule["text"])
            continue
        cols = [r[1] for r in pub.execute('PRAGMA src.table_info("%s")' % t)]
        drop = list(rule.get("drop", [])) + SIZE_DROPS.get(t, [])
        keep = [c for c in (rule.get("keep") or cols) if c in cols and c not in drop]
        exprs = dict(rule.get("expr", {}))
        # individual (owner decision, 2026-12-09): 1 when a source flag or resolve.py reads the row as a person or
        # sole proprietor; the row is published either way
        psql = person_sql_pub(pub, t) if (t in PERSON_FLAGS or t in pr_tables) and "individual" not in cols else None
        out_cols = keep + (["individual"] if psql else [])
        sel = ", ".join([exprs.get(c, 's."%s"' % c) for c in keep] +
                        (["CASE WHEN %s THEN 1 ELSE 0 END" % psql] if psql else []))
        where = [rule["where"]] if rule.get("where") else []
        wsql = ("WHERE " + " AND ".join(where)) if where else ""
        pub.execute('CREATE TABLE "%s" (%s)' % (t, ", ".join('"%s"' % c for c in out_cols)))
        if rule.get("order"):
            pub.execute('INSERT INTO "%s" (%s) SELECT %s FROM src."%s" s %s ORDER BY %s' % (
                t, ", ".join('"%s"' % c for c in out_cols), sel, t, wsql, rule["order"]))
        else:
            pub.execute('INSERT INTO "%s" (rowid, %s) SELECT s.rowid, %s FROM src."%s" s %s' % (
                t, ", ".join('"%s"' % c for c in out_cols), sel, t, wsql))
        n_local = pub.execute('SELECT count(*) FROM src."%s"' % t).fetchone()[0]
        n_ind = pub.execute('SELECT count(*) FROM main."%s" WHERE individual=1' % t).fetchone()[0] \
            if "individual" in out_cols else 0
        report[t] = {"rows_local": n_local, "rows_published": None, "individual_rows": n_ind,
                     "columns_dropped": [c for c in cols if c not in keep]}
        if rule.get("text"):
            omit_texts.append(rule["text"])
        pub.commit()
        log("copied %-42s (%d local rows, %d flagged individual)" % (t, n_local, n_ind))

    # organisation signals clear individual flags (flagged, never dropped; org_signal.py)
    org_total, org_by = 0, collections.Counter()
    for t in list(report):
        n_c, by, ex = clear_org_flags(pub, t)
        if n_c:
            report[t]["individual_cleared_by_org_signal"] = n_c
            report[t]["individual_rows"] = pub.execute('SELECT count(*) FROM main."%s" WHERE individual=1' % t).fetchone()[0]
            org_total += n_c
            org_by.update(by)
            log("org signals %-40s cleared %6d, still flagged %6d  e.g. %s" % (t, n_c, report[t]["individual_rows"],
                                                                               "; ".join("%s (%s)" % (e[0], e[1]) for e in ex[:2])))
    pub.commit()
    log("individual flags cleared by an organisation signal at publish:", org_total, dict(org_by))

    # lookup tables for award descriptions
    for code, desc in (("naics", "naics_desc"), ("psc", "psc_desc")):
        lt = "usaspending_awards__%s" % desc
        pub.execute('CREATE TABLE "%s" ("%s", "%s")' % (lt, code, desc))
        pub.execute('INSERT INTO "%s" SELECT "%s", max("%s") FROM src.usaspending_awards__awards WHERE "%s" IS NOT NULL '
                    'GROUP BY "%s"' % (lt, code, desc, code, code))
        report[lt] = {"rows_local": None, "rows_published": None, "individual_rows": 0, "columns_dropped": []}
    # resolution notes without any record-level data
    pub.execute("CREATE TABLE resolution_meta (key TEXT PRIMARY KEY, value TEXT)")
    pub.executemany("INSERT INTO resolution_meta VALUES (?, ?)",
                    [(k, json.dumps(meta[k])) for k in ("rules", "join_stats", "checks", "merged_records_by_band",
                                                        "candidate_links", "entities_with_parent") if k in meta])
    report["resolution_meta"] = {"rows_local": None, "rows_published": None, "individual_rows": 0,
                                 "columns_dropped": []}
    pub.commit()

    # the name allow-list on every published name, trade name and street: counts only (owner decision, 2026-12-09)
    scr = apply_screens(pub, sc)
    for t, n in sorted(scr["names_not_read_as_a_business"].items()):
        log("allow-list: %-40s %6d names not read as a business (published; counted only)" % (t, n))
    scr["audit"] = privacy_audit(pub, sc)
    for k in AUDIT_KEYS:
        log("audit: %-62s %d" % (k, sum(v.get(k, 0) for v in scr["audit"].values())))
    # the web files: read the same way; a file keyed to published rows gets their individual flag
    indiv_keys = collections.defaultdict(set)
    for (t,) in _rows(pub, "SELECT name FROM main.sqlite_master WHERE type='table'"):
        tc = table_cols(pub, t)
        if "individual" in tc:
            for c in WEB_KEY_COLS:
                if c in tc:
                    indiv_keys[c] |= {str(v) for (v,) in _rows(pub, 'SELECT DISTINCT "%s" FROM main."%s" WHERE '
                                                                     'individual=1 AND "%s" IS NOT NULL' % (c, t, c))}
    web = screen_web_files(sc, indiv_keys, {}, built)
    for f, w in web.items():
        lim = 3_000_000 if f == "acquisition_targets.json" else 2_000_000
        if w["report"]["bytes"] > lim:
            sys.exit("web/%s would be %d bytes, over its %d-byte limit; nothing was written" % (f, w["report"]["bytes"],
                                                                                              lim))
        r = w["report"]
        log("web/%-26s %5d rows, %d flagged individual, %d names not read as a business (counted only), %d HTML "
            "entities decoded" % (f, r["rows_after"], r["rows_flagged_individual"], r["names_not_read_as_a_business"],
                                  r["html_entities_decoded"]))
    scr["web"] = web
    # the registry file: the large registrant tables move out of the main copy (built above with the same rules)
    reg_path = os.path.join(work, "atl_registry_publish.sqlite")
    reg_gz_path = os.path.join(out_dir, "atl_registry.sqlite.gz") if out_dir else os.path.join(PUBLIC, "atl_registry.sqlite.gz")
    if os.path.exists(reg_path):
        os.remove(reg_path)
    pub.commit()
    pub.execute("ATTACH DATABASE ? AS reg", (reg_path,))
    reg_tables, reg_rows = [], {}
    for t in REGISTRY_TABLES:
        if not has_table(pub, t):
            continue
        tc = ", ".join('"%s"' % c for c in table_cols(pub, t))
        pub.execute('CREATE TABLE reg."%s" (%s)' % (t, tc))
        pub.execute('INSERT INTO reg."%s" (rowid, %s) SELECT rowid, %s FROM main."%s" ORDER BY rowid' % (t, tc, tc, t))
        reg_rows[t] = pub.execute('SELECT count(*) FROM reg."%s"' % t).fetchone()[0]
        pub.execute('DROP TABLE main."%s"' % t)
        reg_tables.append(t)
        pub.commit()
    pub.execute("DETACH DATABASE reg")
    reg_gz = gz_size(reg_path)
    log("registry file: %d tables, %d rows, about %.2f MB gzipped (limit %.0f MB)" % (
        len(reg_tables), sum(reg_rows.values()), reg_gz / 1e6, EXTRA_GZ_MAX_BYTES["registry"] / 1e6))
    if reg_gz > EXTRA_GZ_MAX_BYTES["registry"]:
        sys.exit("the registry file would be %.2f MB gzipped, over its %.0f MB limit; split REGISTRY_TABLES (nothing was "
                 "written)" % (reg_gz / 1e6, EXTRA_GZ_MAX_BYTES["registry"] / 1e6))
    pub.execute("DETACH DATABASE src")
    pub.commit()
    pub.execute("VACUUM")
    pub.close()

    # acq_targets: the first cut on the ladder that keeps the gz within the limit
    base_gz = gz_size(pub_path)
    log("published copy without acq_targets: %.2f MB gzipped" % (base_gz / 1e6))
    if base_gz > GZ_MAX_BYTES:
        sys.exit("the published copy is %.2f MB gzipped before acq_targets, over the %.0f MB limit; tighten "
                 "PUBLISH_RULES or SIZE_DROPS" % (base_gz / 1e6, GZ_MAX_BYTES / 1e6))
    tried, chosen, final = [], None, None
    if not stale_acq:
        for i, step in enumerate(ACQ_LADDER):
            n, z = acq_probe_size(work, pub_path, step, sc)
            fits = base_gz + z + GZ_SLACK <= GZ_MAX_BYTES
            tried.append({"cut": step[0], "rows": n, "acq_gz_bytes_est": z, "fits_estimate": fits})
            log("acq_targets cut %d: %s -> %d rows, about %.2f MB gzipped%s" % (
                i, step[0], n, z / 1e6, "" if fits else " (too big)"))
            if not fits:
                continue
            pub = sqlite3.connect(pub_path)
            pub.execute("ATTACH DATABASE ? AS src", (DB_PATH,))
            cols, sql = acq_select(pub, step)
            pub.execute("CREATE TABLE acq_targets (%s)" % ", ".join('"%s"' % x for x in cols))
            pub.execute("INSERT INTO acq_targets %s" % sql)
            pub.commit()
            acq_fix = acq_finish(pub, sc)
            pub.execute("DETACH DATABASE src")
            pub.execute("VACUUM")
            pub.close()
            tmp, gzb, sha = write_gz(pub_path, gz_path)
            if gzb <= GZ_MAX_BYTES:
                chosen, final = step, (tmp, gzb, sha)
                tried[-1]["gz_bytes"] = gzb
                break
            log("cut %d gives %.2f MB, over the limit; trying the next cut" % (i, gzb / 1e6))
            tried[-1]["gz_bytes"] = gzb
            os.remove(tmp)
            pub = sqlite3.connect(pub_path)
            pub.execute("DROP TABLE acq_targets")
            pub.execute("VACUUM")
            pub.close()
        if chosen is None:
            sys.exit("no acq_targets cut fits: the published copy is %.2f MB gzipped without acq_targets and every cut "
                     "takes it over %.0f MB. Nothing was written." % (base_gz / 1e6, GZ_MAX_BYTES / 1e6))
    else:
        final = write_gz(pub_path, gz_path)
        omit_texts.append("acq_targets: left out of this build (published with --without-acq). The table in the local "
                          "database was scored before the current entity resolution; run score.py, then publish.")
        if final[1] > GZ_MAX_BYTES:
            os.remove(final[0])
            sys.exit("published gz is %.2f MB, over the %.0f MB limit" % (final[1] / 1e6, GZ_MAX_BYTES / 1e6))
    tmp, gz_bytes, sha = final
    bad = file_has(pub_path, [b"/Users/", HOME.encode(), b"public-data-cache/"])
    if bad:
        os.remove(tmp)
        sys.exit("the published copy contains a local path (%s); nothing was written" % ", ".join(
            "a home-folder path" if x in (b"/Users/", HOME.encode()) else "a cache path" for x in sorted(bad)))
    sq_bytes = os.path.getsize(pub_path)
    log("sqlite %.1f MB, gz %.2f MB (limit %.0f MB)" % (sq_bytes / 1e6, gz_bytes / 1e6, GZ_MAX_BYTES / 1e6))

    pub = sqlite3.connect(pub_path)
    acq = None
    if chosen:
        acq = {"step": chosen, "fingerprint": acq_fingerprint_pub(pub), "tried": tried, "fixes": dict(acq_fix),
               "columns": table_cols(pub, "acq_targets"),
               "rows": pub.execute("SELECT count(*) FROM acq_targets").fetchone()[0],
               "facts_rows": pub.execute("SELECT count(*) FROM acq_targets WHERE facts IS NOT NULL").fetchone()[0]
               if "facts" in table_cols(pub, "acq_targets") else 0}
        src = sqlite3.connect(DB_PATH)
        acq["rows_local"] = src.execute("SELECT count(*) FROM acq_targets").fetchone()[0]
        acq["rows_in_cut_local"] = src.execute("SELECT count(*) FROM acq_targets s WHERE %s" % chosen[1]).fetchone()[0]
        acq["local_columns"] = table_cols(src, "acq_targets")
        src.close()
        acq["rows_in_cut_entity_not_published"] = acq["rows_in_cut_local"] - acq["rows"]
        acq["individual_rows"] = pub.execute("SELECT count(*) FROM acq_targets WHERE individual=1").fetchone()[0] \
            if "individual" in acq["columns"] else 0
    for t in report:
        report[t]["rows_published"] = reg_rows[t] if t in reg_rows else \
            pub.execute('SELECT count(*) FROM "%s"' % t).fetchone()[0]
        if t in reg_rows:
            report[t]["file"] = "data/public/atl_registry.sqlite.gz"
    if chosen:
        report["acq_targets"] = {"rows_local": acq["rows_local"], "rows_published": acq["rows"],
                                 "individual_rows": acq["individual_rows"],
                                 "columns_dropped": [c for c in acq["local_columns"] if c not in acq["columns"]]}
    pub.close()
    omit_texts.append("No indexes are shipped, to keep the file small; create them after download if needed "
                      "(for example CREATE INDEX ON links(entity_id)). Postal_code duplicates of zip5 in the FMCSA "
                      "tables are dropped.")
    omit_texts.append(SIZE_DROPS_TEXT)
    db = {"file": "data/public/atl_public.sqlite.gz", "bytes": gz_bytes, "sha256": sha, "sqlite_bytes": sq_bytes,
          "limit_bytes": GZ_MAX_BYTES}
    write_index(built, db, report, omit_texts, meta, stale_acq, scr, acq, base_gz, pub_path, index_path, n_tests)
    write_extra("registry", reg_path, reg_tables, index_path, reg_gz_path,
                {t: {"rows_local": report[t]["rows_local"], "individual_rows": report[t]["individual_rows"]}
                 for t in reg_tables})
    os.replace(tmp, gz_path)
    log("wrote", os.path.relpath(gz_path, os.path.dirname(PUBLIC)) if not out_dir else gz_path)
    web_out = os.path.join(out_dir, "web") if out_dir else WEB_DIR
    os.makedirs(web_out, exist_ok=True)
    for f, w in scr["web"].items():
        dest = os.path.join(web_out, f)
        with open(dest + ".tmp", "w", encoding="utf-8") as fh:
            fh.write(w["text"])
        os.replace(dest + ".tmp", dest)
    log("wrote %d web files to %s" % (len(scr["web"]), "data/public/web" if not out_dir else web_out))
    if not out_dir:
        for db in EXTRA_DBS:
            publish_extra(db, index_path)


# Organisation signals clear an individual flag at publish (flagged, never dropped; see org_signal.py). Columns read
# per table when present; a cleared row keeps individual_basis and gains org_signal (why it was cleared).
ORG_NAME_COLS = ("name", "legal_name", "legal_business_name", "owner", "awardee", "recipient_name", "borrower_name",
                 "company", "company_name", "trader", "trader_name", "importer", "importer_name", "exporter",
                 "exporter_name", "operator", "operator_name", "applicant", "applicant_name", "carrier_name", "vendor",
                 "holder", "holder_name", "sponsor", "sponsor_name", "manufacturer", "registrant", "parent_name")
ORG_DBA_COLS = ("dba", "dba_name", "trade_name", "doing_business_as", "alt_name")
ORG_ID_COLS = {"lei": ("lei", "lei_code"), "uei": ("uei", "recipient_uei", "awardee_uei", "uei_sam", "sub_uei"),
               "cage": ("cage", "cage_code"), "duns": ("duns", "duns_number")}
ORG_SIZE_COLS = {"employees": ("employees", "employee_count", "number_of_employees", "jobs_reported", "jobs"),
                 "power_units": ("power_units", "nbr_power_unit", "total_power_units", "census_power_units"),
                 "aircraft": ("aircraft_count", "n_aircraft", "fleet_size"),
                 "contracts": ("n_awards", "award_count", "contracts")}
# dataset-level size facts: TRI reporting applies only to facilities with 10 or more full-time employees
ORG_TABLE_SIZE = {"epa_tri_facilities__": ("employees", 10)}
_ORG_KEYS = {}


def _org_key(s):
    """The whole name as tokens (form words kept), so JOHN SMITH never matches JOHN SMITH INC."""
    import org_signal as _o
    return " ".join(_o.tokens(s)) or None


def org_entity_keys(pub, schema="src"):
    """Name and DBA keys of registered organisations (cached per publish): entities not flagged individual whose
    legal name carries a company-form word (its name and DBA count), or that carry an LEI. An entity registered under a
    person's own name with only a UEI does not count (sole proprietors register in SAM under their own names)."""
    import org_signal as _o
    if schema in _ORG_KEYS:
        return _ORG_KEYS[schema]
    keys = set()
    if pub.execute("SELECT 1 FROM %s.sqlite_master WHERE name='entities'" % schema).fetchone():
        for n, d, lei in pub.execute("SELECT name, dba, lei FROM %s.entities WHERE coalesce(individual,0)=0" % schema):
            if not (lei or _o.form_word(n)):
                continue
            for x in (n, d):
                k = _org_key(x) if x else None
                if k and " " in k:          # one-word keys (SMITH, JOHNSON) are too often a surname alone
                    keys.add(k)
    _ORG_KEYS[schema] = keys
    return keys


def clear_org_flags(pub, t, schema="main", src="src"):
    """Sets individual = 0 (and org_signal) on rows of the published table t that carry a clear organisation signal.
    Returns (rows cleared, Counter by signal, up to 6 examples)."""
    import org_signal as _o
    cols = [r[1] for r in pub.execute('PRAGMA %s.table_info("%s")' % (schema, t))]
    if "individual" not in cols:
        return 0, collections.Counter(), []
    if "org_signal" not in cols:
        pub.execute('ALTER TABLE %s."%s" ADD COLUMN org_signal TEXT' % (schema, t))
    name_c = [c for c in ORG_NAME_COLS if c in cols]
    dba_c = [c for c in ORG_DBA_COLS if c in cols]
    id_c = {k: [c for c in v if c in cols] for k, v in ORG_ID_COLS.items()}
    size_c = {k: [c for c in v if c in cols] for k, v in ORG_SIZE_COLS.items()}
    tsize = next((v for p, v in ORG_TABLE_SIZE.items() if t.startswith(p)), None)
    basis_c = "individual_basis" if "individual_basis" in cols else None
    ds, _, tbl = t.partition("__")
    linked = {}
    if tbl and pub.execute("SELECT 1 FROM %s.sqlite_master WHERE name='links'" % src).fetchone():
        # a link counts only when the entity itself shows an organisation signal (an org_signal, an LEI or a
        # company-form word in its legal name), not merely because one of its records carries no person flag
        linked = {rid: (0 if (osig or lei or _o.form_word(n)) else 1) for rid, osig, lei, n in pub.execute(
            "SELECT l.rid, e.org_signal, e.lei, e.name FROM %s.links l JOIN %s.entities e ON e.entity_id=l.entity_id "
            "WHERE l.dataset=? AND l.tbl=? AND l.merged=1 AND coalesce(e.individual,0)=0" % (src, src), (ds, tbl))}
    want = ["rowid"] + sorted(set(name_c + dba_c + sum(id_c.values(), []) + sum(size_c.values(), []) +
                                  ([basis_c] if basis_c else [])))
    out, n_by, ex = [], collections.Counter(), []
    for row in pub.execute('SELECT %s FROM %s."%s" WHERE individual=1' % (", ".join('"%s"' % c for c in want), schema, t)):
        r = dict(zip(want, row))
        name = next((r[c] for c in name_c if r.get(c)), None)
        dba = next((r[c] for c in dba_c if r.get(c)), None)
        basis = r.get(basis_c) if basis_c else None
        sizes = {k: next((r[c] for c in v if r.get(c) not in (None, "")), None) for k, v in size_c.items()}
        if tsize:
            sizes[tsize[0]] = max(float(sizes.get(tsize[0]) or 0), tsize[1])
        ids = {k: next((r[c] for c in v if r.get(c)), None) for k, v in id_c.items()}
        why = _o.org_signal(name, dba, basis, ids, sizes)
        if not why and linked.get(r["rowid"]) == 0:
            why = "linked to an organisation entity"
        # (a name match to a registered organisation is not used: common trade names such as B&B TRUCKING match an
        # unrelated LLC, which would clear an owner-operator's flag)
        if why:
            out.append((why, r["rowid"]))
            n_by[why.split(" ")[0] if not why.startswith(("company", "name of", "linked")) else
                 " ".join(why.split(" ")[:2])] += 1
            if len(ex) < 6:
                ex.append((name, why, basis))
    if out:
        pub.executemany('UPDATE %s."%s" SET individual=0, org_signal=? WHERE rowid=?' % (schema, t), out)
    return len(out), n_by, ex


def person_sql_pub(pub, t):
    """person_sql for a connection that has the local database attached as src."""
    cols = set(r[1] for r in pub.execute('PRAGMA src.table_info("%s")' % t))
    preds = []
    for p in PERSON_FLAGS.get(t, []):
        used = set(re.findall(r"\b([a-z_]+)\b(?=\s*(?:=|,|\)|<>))", p))
        if used <= cols:
            preds.append(re.sub(r"\b(%s)\b" % "|".join(sorted(used, key=len, reverse=True)), r"s.\1", p))
    ds, _, tbl = t.partition("__")
    if tbl and pub.execute("SELECT 1 FROM src.sqlite_master WHERE name='_person_rows'").fetchone():
        preds.append("s.rowid IN (SELECT rid FROM src._person_rows WHERE dataset='%s' AND tbl='%s')" % (ds, tbl))
    return " OR ".join("(%s)" % p for p in preds) if preds else None


# ------------------------------------------------------------------------------------------------ index.json
MONTHS = {m: i + 1 for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                          "september", "october", "november", "december"])}
# Whole-sentence licence summaries for provenance files that carry no licence_short (shortened from their licence text).
LICENCE_SHORT = {
    "bts_t100": "US government work. TranStats pages carry no licence text, and Data.gov describes the related BTS "
                "T-100 data as free of US copyright and open to unrestricted public use.",
    "faa_registry": "No licence is stated by the FAA; this is a US federal public record, free to download without a "
                    "key or login. Under 49 U.S.C. 44114(b) private owners can ask for their names and addresses to "
                    "be withheld from public display.",
    "fmcsa_census": "No licence text is published. The data.transportation.gov metadata lists the rights as public, "
                    "and FMCSA data is US federal government work (public domain under 17 U.S.C. 105).",
    "gleif_lei": "LEI data is free of charge under the Creative Commons CC0 1.0 public domain dedication. No "
                 "attribution is required; GLEIF is cited anyway.",
    "sam_fpds_entities": "SAM.gov public entity data is public information released under FOIA. Records whose address "
                         "source is Dun & Bradstreet carry D&B's limited licence (attribution, no bulk reuse of its "
                         "name-and-address data), so their street is left out. FPDS and USAspending data are US federal "
                         "data with no key and no stated attribution requirement.",
    "state_registries": "New York: no licence is named; data.ny.gov use is governed by the OPEN-NY Terms of Use. "
                        "Colorado, Connecticut and Texas: Public Domain, per each portal's licence field. Oregon: no "
                        "licence is stated and the terms are not confirmed.",
    "usaspending_awards": "CC0-1.0, per the usaspending-api repository. Federal spending data is published under the "
                          "DATA Act with no key and no stated attribution requirement.",
}
ABBREV = re.compile(r"(?:\b(?:U\.S|e\.g|i\.e|No|Inc|Co|Corp|Ltd|St|vs|etc|approx)|\b[A-Z])\.$")
TABLE_ABOUT = {
    'imf_portwatch_daily_ports__daily': 'IMF PortWatch, US ports, daily for 90 days (satellite AIS estimates): port calls by vessel type and import/export tonnes by cargo type; port_name, locode',
    'stb_ep724_rail_service__weekly': 'STB EP 724 Class I railroad service data, weekly: railroad, metric (train speed, terminal dwell, cars online), variable, system_level, week, value, unit',
    'faa_cy_all_cargo_airports__airports': 'FAA all-cargo airports, calendar year 2025: rank, airport (locid, name, city, state), service level, hub, landed weight in pounds this year and prior year',
    'cbp_border_wait_times__snapshot': 'CBP land border wait times, dated snapshot (not live): per port and crossing, commercial (cv_) and passenger (pv_) lanes open, delay minutes and status, feed time',
    'ca_cbsa_border_wait_times__snapshot': 'CBSA Canada-U.S. crossing wait times, dated snapshot (not live): commercial and traveller delay minutes, Canada-bound and US-bound, update time',
    'bts_supply_chain_freight_indicators__indicators': 'BTS supply chain and freight indicators, long form: series, group, indicator, date, value, unit, frequency (ports, trucking, rail, air cargo, prices)',
    'bts_tsi_freight__tsi': 'BTS Transportation Services Index, freight and components, monthly: series, date, value, unit, seasonally_adjusted (index, 2000 = 100)',
    'uk_hmrc_traders__traders': 'HMRC UK trader lists, aerospace codes (HS 88, 8411) only; reference, not US companies: company, town, postcode district, region, import or export, codes, month',
    'ca_importers_database__importers': 'Canadian Importers Database (2024), aerospace codes (HS 88, 8411) only; reference, not US companies: company, city, province, FSA, HS codes, products',
    'exim_authorizations__authorizations': 'EXIM Bank authorizations to 2026-06-30: US exporter, city, state, buyer country, program, product, decision, approved and shipped USD, aircraft_related flag',
    'exim_authorizations__exporters': 'EXIM-financed US exporters, one row per name and state: deals, approved USD, aircraft-related deals and USD, latest decision, match_key',
    'census_port_hs6_imports_monthly__aero_hs6': 'Census imports by port of unlading and origin country, HS chapter 88 and heading 8411 at HS6: month and year-to-date value (USD) and weight (kg) by air, vessel and container',
    'census_port_hs6_imports_monthly__aero_port': 'Census aerospace (HS 88, 8411) imports per port and HS6, countries summed; month and year-to-date value and weight by mode',
    'census_port_hs6_imports_monthly__port_mode': 'Census all-goods imports per port: value and weight by air, vessel and container (month and YTD) with HS 88 and 8411 subtotals',
    'census_port_hs6_exports_monthly__aero_hs6': 'Census exports by port and destination country, HS chapter 88 and heading 8411 at HS6: month and year-to-date value (USD) and weight (kg) by air, vessel and container',
    'census_port_hs6_exports_monthly__aero_port': 'Census aerospace (HS 88, 8411) exports per port and HS6, countries summed; month and year-to-date value and weight by mode',
    'census_port_hs6_exports_monthly__port_mode': 'Census all-goods exports per port: value and weight by air, vessel and container (month and YTD) with HS 88 and 8411 subtotals',
    'eia_company_level_imports__imports': 'EIA-814 company-level petroleum imports, monthly rows: importer, receiver and state, product (jet_fuel flag), port, origin country, thousand barrels',
    'eia_company_level_imports__companies': 'EIA-814 importers and receivers, one row per company: jet fuel and all-product thousand barrels over 12 months, ports, products, match_key',
    "acq_targets": "scored targets, one row per company per segment: score (est.), size_band, size_basis, facts JSON "
                   "(fleet, awards, employees_est; fmcsa_activity: recent_vmt, liability_cover_usd, broker_bond, "
                   "authority_since, authority_active)",
    "size_estimates": "one employee estimate (est.) per company in acq_targets: employees_est, source (bts_carrier_stats, "
                      "dol_form_5500, sbir_awards or sba_ppp), source_year, other_sources; join on entity_id",
    "bts_carrier_stats__employees": "BTS Form 41 P-1(a): airline employees (full-time, part-time, FTE) per carrier and year",
    "bts_carrier_stats__operating_revenue": "BTS Form 41 P-1.2: airline operating revenue per carrier and year (USD)",
    "bts_carrier_stats__fleet_age": "BTS Form 41 B-43: airline fleet count and average aircraft age per carrier",
    "census_business_patterns__qcew": "BLS QCEW: establishments, employment and average pay by NAICS, state and year",
    "eia_jet_fuel__prime_supplier_jet": "EIA prime supplier jet fuel sales by state, annual (thousand bbl/day)",
    "eia_jet_fuel__seds_jet": "EIA SEDS jet fuel consumption and expenditure by state and year",
    "faa_airport_5010__airports": "FAA 5010 public-use airports: fuel grades, repair, storage, services, NPIAS role, ATCT",
    "faa_part135_operators__operators": "FAA Part 121/135 certificate holders: aircraft counts by type (jets, turboprops, "
                                        "helicopters), top types, registry-owned aircraft",
    "fmc_oti__oti_applicants": "FMC licensed ocean transportation intermediaries (freight forwarders, NVOCCs) from "
                               "Federal Register notices; match joins to entities by name",
    "freight_flows__faf_state_totals": "FAF5 freight tons and value in, out and within each state by mode and year",
    "freight_flows__border_crossings": "BTS border crossings: inbound trucks and containers per border state and year",
    "gleif_relationships_global__parent_names": "GLEIF parent companies of US subsidiaries: country, US and worldwide "
                                                "child counts",
    "sam_opportunities__notices": "SAM.gov open contract opportunities (response deadline not passed): title, agency, "
                                  "NAICS, PSC, set-aside, place of performance, link",
    "state_fuel_licences__holders": "TX, WA and MO motor and aviation fuel licence holders, one row per company: states "
                                    "and licence types, aviation flag",
    "treasury_psp__companies": "Treasury Payroll Support Program recipients (airlines and airline contractors): "
                               "PSP1-3 awards in USD",
    "entities": "one row per business after entity resolution: best name and address from the highest-priority "
                "source record, its hard identifiers (uei, cage, dot_number, mc_number, faa_cert, lei, state_ids; "
                "ids holds DUNS and any second MC number or CAGE code), legal_form_class, parent_entity_id (from SAM, USAspending or GLEIF parent data; "
                "a parent is never merged into its child), datasets, n_records and min_conf (the weakest merged link)",
    "links": "every source record that is part of an entity (merged=1, confidence >= 0.9) and every candidate that is "
             "NOT (merged=0, confidence < 0.9, evidence 'review' or 'conflict: ...'); candidates never feed facts or "
             "scores. record_entity_id is the entity the candidate record itself belongs to, if any",
    "match_stats": "link counts per pair of source tables, method, confidence band and merged (1) or candidate (0)",
    "resolution_meta": "the resolution rules as text, join counts and the integrity checks of this build (no record data)",
    "usaspending_awards__naics_desc": "NAICS code -> description, as given on the awards",
    "usaspending_awards__psc_desc": "PSC code -> description, as given on the awards",
    'leads__accounts': 'Buyer leads, accounts: organisations that could buy from a portfolio company (portco: aa, pv, vl, tr, sk, ar, rk), with why, size signal, city, state, source and as_of. individual=1 marks a name that reads as a person (sole proprietor). Public records, not customers',
    'leads__triggers': 'Buyer leads, triggers: dated public events (open federal notices, contract end dates, airworthiness directives, grants, exhibitions) per portfolio company (portco), with trigger_date, trigger, organisation, source and as_of',
    'sam_opps_notice_types__notices': 'SAM.gov contract opportunities, last 18 months, active notices: notice_type, posted_date, response_deadline_date, title, department, sub_tier, office, naics, psc, set_aside, place of performance, segment_hint (aero_parts, electronics, fuel, freight, processing, other); award notices carry awardee name and award_amount_usd',
    'dla_into_plane__contracts': 'DLA Energy into-plane fuel contracts at US airports: icao, faa_lid, airport, city, state, operator (the into-plane fueler), name (fuel vendor), contract start_date and end_date, product, gallons (estimated quantity for the whole contract period, turbine-fuel lines only)',
    'faa_aip_grants_fy2026__grants': 'FAA Airport Improvement Program grants, FY2026: sponsor (name), airport (faa_lid, icao, city, state), grant_date, amount_usd and funding buckets, description, fuel_farm and equipment flags',
    'usaspending_refueler_awards__awards': 'USAspending federal awards for refuelers and aviation fuel equipment: agency, recipient, amount_usd, dates, product description',
    'epa_echo_facilities__facilities': 'EPA ECHO facilities in aerospace, machining, finishing and related NAICS: name, city, state, lat, lon, naics, program flags (air, water, RCRA, TRI). Account map for Valence and Precise',
    'epa_echo_facilities__facilities_diligence': 'DILIGENCE ONLY. EPA ECHO compliance history per facility: inspections, informal and formal actions, penalties, quarters with noncompliance. Not used in lead lists or scores',
    'epa_echo_facilities__portfolio_sites': 'Portfolio company plants located in EPA ECHO (company, name, city, state, lat, lon): used to measure distance and to keep portfolio plants out of lead lists',
    'fedreg_airworthiness_directives__ads': 'Federal Register airworthiness directives: publication_date, effective_date, name (type certificate holder), product, ad_number, abstract',
    'fedreg_cso_exhibitions__notices': 'Federal Register State Department notices of imported objects of cultural significance (loan exhibitions): exhibition, venues and dates',
    'usda_fsis_establishments__establishments': 'USDA FSIS meat, poultry and egg establishments: name, city, state, activities, size',
    'texas_jeti_agreements__agreements': 'Texas JETI (Jobs, Energy, Technology and Innovation) current agreements: company, county, project, investment and jobs where listed',
    'dol_form5500_multiyear__trend': 'Form 5500 single-employer plan sponsors, plan years 2019-2024: name, city, state, naics, active participants first and last year, change_pct_calc, ESOP flags (esop_any, esop_standalone_any)',
    'dol_form5500_multiyear__sponsor_years': 'Form 5500 plan sponsors by plan year: active and total participants, plan counts and ESOP codes per year',
    'census_susb_receipts__receipts': 'Census Statistics of US Businesses 2022: firms, establishments, employment, payroll_usd, receipts_usd and receipts_per_employee_calc by NAICS and enterprise size class, national and by state',
    'fed_h15_rates__rates': 'Federal Reserve H.15: daily 3-month, 2-year and 10-year Treasury yields and effective fed funds rate (percent)',
    'usaspending_subawards__subawards': 'USAspending federal subaward reports (FFATA/FSRS) under prime contracts in aerospace, defense, electronics and metal-finishing NAICS, FY2022 on (separate subawards file): prime_name, prime_uei, prime_parent_name, prime_naics, prime_psc, agency, sub_agency, name (sub-awardee), individual (1 = name reads as a person or sole proprietor), sub_uei, city, state, amount_usd (reported, not paid), action_date, fiscal_year, description',
    'usaspending_subawards__pairs': 'One row per prime x sub-awardee from the subaward reports: prime_name, prime_parent_name, name, individual, sub_uei, city, state, n reports, total_usd, usd_fyNNNN per fiscal year, first_date, last_date, prime_awards, prime_naics_top, agencies',
    'usaspending_contract_end_dates__contracts': 'USAspending federal prime contracts in aerospace, defense, electronics and metal NAICS whose period of performance ends between 90 days ago and 24 months ahead: name (holder), recipient_uei, city, state, agency, sub_agency, naics, psc, amount_usd, start_date, pop_end_date',
    'fmcsa_authority_history__events': 'FMCSA operating-authority events (Motus), 2025-06 to 2026-12: dot_number, mc_number, name, dba, individual (1 = sole proprietor or person-shaped name), street, city, state, zip5, phone, authority_type, action (granted, reinstated, application_pending ...), action_date, power_units, drivers. Includes sole proprietors as published',
    'fmcsa_authority_history__events_diligence': 'DILIGENCE ONLY. FMCSA authority suspensions, revocations and out-of-service events for organisations (individual rows left out)',
    'faa_quarterly_enforcement__cases_diligence': 'DILIGENCE ONLY. FAA quarterly enforcement case reports, Q3 2025 to Q2 2026, organisations only: name, entity type, known_date, action, sanction, sanction_amount_usd, report_quarter',
    'faa_registry_changes__adds': 'FAA registry, business registrants with aircraft certificates issued or acted on in the 12 months to the as-of date: aircraft_added_12m (includes 7-year renewals), by class (jets, turboprops, pistons, rotorcraft), fleet_now, models_added, latest_added_date',
    'faa_registry_changes__snapshot_index': 'FAA registry snapshot per business registrant: valid aircraft count and a hash of its N-numbers, for week-on-week change detection',
    'faa_sdr__reports': 'FAA Service Difficulty Reports 2025-2026 for accessory, instrument and avionics chapters: difficulty date, ATA chapter, aircraft make/model, part maker (name, often an FAA code), part name and number, condition. No operator or tail number',
    'fedreg_ftz_notices__notices': 'Federal Register foreign-trade zone notices, 5 years: company (name), activity, ftz_number, subzone, city, state, action, negative flag (denials, withdrawals)',
    'epa_rcra_generators__handlers': 'EPA RCRAInfo hazardous-waste handlers in aerospace, machining and finishing NAICS: name, city, state, lat, lon, naics, generator_size (LQG, SQG, VSQG)',
    'epa_rcra_generators__handlers_diligence': 'DILIGENCE ONLY. RCRAInfo violation and enforcement counts and dates per handler',
    'epa_tri_facilities__facilities': 'EPA Toxics Release Inventory 2024 plants in aerospace, machining and finishing NAICS: name, parent_name, city, state, lat, lon, naics, chemicals_reported',
    'epa_tri_facilities__facilities_diligence': 'DILIGENCE ONLY. TRI release and production-waste totals (pounds) per plant',
    'irs_eo_museums__orgs': 'IRS exempt organisations: museums and performing-arts organisations with revenue over $10M: name, city, state, ntee_cd, revenue_usd, income_usd, asset_usd, tax_period',
    'gcat_satcat__objects': 'GCAT (J. McDowell, CC-BY) US payloads launched since 2021-12 plus older active ones: owner and manufacturer codes, launch date, orbit, bus, mass',
    'gcat_satcat__operators': 'GCAT US spacecraft operators: name, owner_code, objects launched in 5 years, active objects, latest launch, top manufacturers, buses, orbits',
}
# Which file each table lives in (owner decision, 2026-12-09: the large registrant tables, persons included, moved to
# the registry file so the main file stays at or under GZ_MAX_BYTES).
REGISTRY_NOTE = (" Lives in atl_registry.sqlite.gz (the registry file, loaded on first use). Registrant records as the "
                 "publisher releases them; individual = 1 marks a person or sole proprietor.")
for _t, _a in (
        ("fmcsa_census__carriers", "FMCSA motor carrier census (active interstate for-hire carriers >= 10 power units): "
                                   "carriers, with name, dba, address, phone, fleet and authority"),
        ("fmcsa_census__brokers", "FMCSA active broker authority: brokers, with name, dba, address and phone"),
        ("sba_loans__loans", "SBA 7(a) & 504 FOIA loans (aerospace, MRO and logistics NAICS), FY2010 on: amounts, lender, "
                             "program, status; borrower name and address are in sba_loans__borrowers (join on borrower_id)"),
        ("sba_loans__borrowers", "SBA 7(a) & 504 borrowers, one row per borrower: name, address, loan totals, first and "
                                 "last approval"),
        ("sam_fpds_entities__entities", "SAM.gov public entity registrations with FPDS and USAspending cross-checks: UEI, "
                                        "CAGE, name, dba, address (D&B-sourced streets left out), NAICS, structure"),
        ("faa_registry__aircraft", "FAA Releasable Aircraft Registry: valid registrations (status V) with the registered "
                                   "owner's name and address, model, engine, year"),
        ("faa_registry__owners", "FAA Releasable Aircraft Registry: one row per owner name and state, with aircraft counts "
                                 "by class and top models")):
    TABLE_ABOUT[_t] = _a + "." + REGISTRY_NOTE
TABLE_ABOUT["usaspending_awards__recipients"] = (
    "USAspending.gov prime contract recipients (DoD, DHS, NASA; aerospace and defense NAICS, FY2024 to date): UEI, "
    "name, address, award totals. In the main file, atl_public.sqlite.gz; registrant records as the publisher releases "
    "them, individual = 1 marks a person or sole proprietor")
for _t in ("entities", "links", "acq_targets"):
    TABLE_ABOUT[_t] = TABLE_ABOUT[_t] + ". In the main file, atl_public.sqlite.gz" + (
        "; individual = 1 when every merged record reads as a person or sole proprietor" if _t == "entities" else
        "; individual = 1 when the scored entity reads as a person or sole proprietor" if _t == "acq_targets" else "")


def iso_as_of(v):
    """(ISO date or reduced-precision ISO 'YYYY-MM', publisher's wording when it differs)."""
    if v is None or str(v).strip() == "":
        return None, None
    s = str(v).strip()
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
    if m:
        return m.group(1), (None if s == m.group(1) else s)
    m = re.search(r"\b(%s)\s+(\d{4})\b" % "|".join(MONTHS), s, re.I)
    if m:
        return "%s-%02d" % (m.group(2), MONTHS[m.group(1).lower()]), s
    m = re.match(r"^(\d{4})-(\d{2})$", s)
    if m:
        return s, None
    if re.match(r"^\d{4}$", s):      # a data year (reduced-precision ISO 8601)
        return s, None
    return None, s


def sentences(text):
    out, cur = [], ""
    for tok in re.split(r"(\s+)", text.strip()):
        cur += tok
        if tok.endswith(".") and not ABBREV.search(cur) and cur.strip():
            out.append(cur.strip())
            cur = ""
    if cur.strip():
        out.append(cur.strip())
    return out


def as_sentence(s):
    s = re.sub(r"\s+", " ", s.strip())
    if not s:
        return None
    s = s[0].upper() + s[1:]
    return s if s.endswith((".", "!", "?")) else s + "."


def licence_short(key, prov):
    if prov.get("licence_short"):
        return as_sentence(prov["licence_short"])
    if key in LICENCE_SHORT:
        return LICENCE_SHORT[key]
    lic = prov.get("licence") or ""
    if isinstance(lic, dict):
        lic = lic.get("licence_short") or lic.get("text") or json.dumps(lic)
    out = ""
    for snt in sentences(str(lic)):
        out = (out + " " + snt).strip()
        if len(out) >= 120:
            break
    return as_sentence(out) if out else None


def dataset_entries():
    out = []
    for p in sorted(glob.glob(os.path.join(PROV_DIR, "*.json"))):
        prov = json.load(open(p))
        key = prov.get("dataset") or os.path.basename(p)[:-5]
        srcs = [s for s in prov.get("sources") or [] if isinstance(s, dict)]
        primary_url = prov.get("source_url") or (srcs[0].get("url") if srcs else None)
        prim = next((s for s in srcs if s.get("url") == primary_url), srcs[0] if srcs else {})
        as_of, label = iso_as_of(prim.get("source_as_of"))
        if as_of is None:     # the dataset's own as-of, else the newest dated source
            as_of, label = iso_as_of(prov.get("source_as_of"))
        if as_of is None:
            dated = sorted(a_ for a_ in (iso_as_of(s.get("source_as_of"))[0] for s in srcs) if a_)
            as_of, label = (dated[-1], None) if dated else (None, None)
        seen, slist = set(), []
        for s in srcs:
            a, lb = iso_as_of(s.get("source_as_of"))
            k = (s.get("url"), a, lb)
            if k in seen:
                continue
            seen.add(k)
            slist.append({"url": s.get("url"), "file": s.get("file"), "retrieved": s.get("retrieved"),
                          "source_as_of": a, "source_as_of_label": lb})
        retrieved = max((s.get("retrieved") for s in srcs if s.get("retrieved")), default=None)
        out.append({"key": key, "dataset": key, "title": prov.get("title"), "publisher": prov.get("publisher"),
                    "url": primary_url, "retrieved": prim.get("retrieved") or retrieved,
                    "source_as_of": as_of, "source_as_of_label": label,
                    "source_as_of_basis": "the source_as_of of %s" % ("the dataset page's first file"
                                                                      if prov.get("source_url") else "sources[0]"),
                    "sources": slist, "licence_short": licence_short(key, prov), "refresh": prov.get("refresh"),
                    "provenance": "data/public/provenance/%s.json" % os.path.basename(p)})
    return out


def _plural(n, one, many=None):
    return "%s %s" % ("{:,}".format(n), one if n == 1 else (many or one + "s"))


PUBLISHED_RULE_TEXT = (
    "Business names only. A row's name is published when (1) it has a legal form (LLC, INC, CORP, CO, COMPANY, LTD, LP, "
    "LLP, PLLC, PC, PLC, GMBH, BANK, ASSOCIATION, PARTNERSHIP and the like, also spaced or dotted forms such as L.L.C., "
    "S.A. DE C.V. and CREDIT UNION; short forms such as N.A., AG or S.A. only as the last word and with no given name), "
    "except when its only legal form is '& CO' or 'AND COMPANY' after two to four words that are not common words, one "
    "of them a given name (a person's full name followed by '& CO.'), which is left out; or (2) it starts with a firm "
    "on a short known-firm list (firms named after their founders, such as JOHN DEERE); or (3) it has an industry word "
    "(TRUCKING, AVIATION, SERVICES and the like), none of its other words is a given name, it is not a surname plus "
    "given name or initials, it has no JR or SR, and every word that is not an industry or business word, AND, &, OF or "
    "THE, a US state name or code, a compass word (NORTH, WESTERN, ...) or a number is a common English word or a 2-4 "
    "letter all-caps acronym written without dots that is not a given name or surname; a single letter, dotted "
    "initials (J., R.D., J.B.), or SONS, DAUGHTERS, BROTHERS or BROS after a word that is not a common word reject the "
    "name; or (4) its own source lists it as a government body or public institution and it has an industry or "
    "government word. Common English words are data/public/fetch/common_words.txt: the lowercase-only entries of the "
    "system word list (/usr/share/dict/words, 2 to 13 letters), minus every word that is a capitalised entry of the "
    "system proper-names list (/usr/share/dict/propernames) and minus the screen's given names (FAA registrant given "
    "names, except ordinary words such as BLUE or ROCK that the build lists as word-like); plural -S, -ES and -IES "
    "forms of a listed word count as common words. Given names and surnames are counted from the FAA registry. Only the "
    "legal name counts for rules (1) to (4) (not text after DBA, C/O or ATTN, or in brackets), and HTML entities are "
    "decoded first. Text after a name's last legal form (such as a person's name with SOLE MBR or OWNER) is judged "
    "as its own part. Multi-party names are split and judged part by part, and one person-shaped part leaves the whole "
    "row out (no cleaned name is kept): a value is split at a role label in brackets or used as a role ((EPC), (OC), "
    "(co-borrower), 'EPC FOR', 'EPC TO'), at C/O or ATTN, at a semicolon, at AND, & or / between two parts of two or more words each "
    "(not when the second part starts with an industry or business word, so ACME TRUCKING AND EXCAVATING LLC is one "
    "party, and not between initials such as L & W), and after a comma; other bracketed text is read as a part too. A "
    "part is person-shaped when it does not pass on its own and reads as a person's name: a given name with a surname "
    "or initials, initials with a surname, FIRST & FIRST LAST, or (split at a role label) any part with no business "
    "word; a trailing professional suffix (P.E., CPA, ESQ, MD, DDS, PHD, RN, AIA) is read with the name before it. "
    "Firms named after their founders pass only through the known-firm list. CO in CO-PARTNERS is not a legal form, and "
    "a partnership whose only legal form is PARTNERSHIP is left out when its name is a person's. A "
    "'FIRST LAST LLC' is a legal entity and is published; 'FIRST LAST', 'FIRST LAST DBA X', 'FIRST LAST TRUCKING', "
    "'X. Y. TRANSPORT', 'FIRST S. & SONS TRUCKING' and 'FIRST LAST & CO.' are not. Trade names (every dba column) are "
    "never treated as legal entities: one is kept only when it passes (2) or (3), with any legal-form word in it "
    "ignored, and is blanked otherwise; a trade name made of 1-3 letter initials, then one word that is a given name, "
    "a surname or a word in no word list, then an industry word (MJ SURNAME LOGISTICS) is blanked too, while initials "
    "with an industry word only (JB TRUCKING) stay. Other name columns (parent names) and name lists follow (1) to (3). Streets "
    "start at the street number (such as 1810, 12A, N1234, PO BOX 5, RR 2, HWY 10 or SUITE 200). The web files get "
    "the same screen (privacy.web_files).")


def write_index(built, db, report, omit_texts, meta, stale_acq, scr, acq, base_gz, pub_path, index_path, n_tests):
    old = json.load(open(INDEX_PATH)) if os.path.exists(INDEX_PATH) else {}
    old_about = {t.get("name"): t.get("about") for t in old.get("tables") or []}
    pub = sqlite3.connect(pub_path)
    tables = []                                  # exactly the tables in the published file
    for (t,) in pub.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
        about = TABLE_ABOUT.get(t) or old_about.get(t)
        r = report.get(t, {})
        tables.append({"name": t, "rows": pub.execute('SELECT count(*) FROM "%s"' % t).fetchone()[0],
                       "rows_local": r.get("rows_local"), "about": about, "columns": table_cols(pub, t)})
    ms = [dict(zip(("dataset_a", "dataset_b", "method", "band", "merged", "links"), row))
          for row in pub.execute("SELECT * FROM match_stats ORDER BY merged DESC, dataset_a, dataset_b, method, band")]
    pub.close()
    summary = collections.OrderedDict()
    for m in ms:
        k = "%s %s" % ("merged" if m["merged"] else "candidate", m["method"])
        summary[k] = summary.get(k, 0) + m["links"]

    indiv = {t: r["individual_rows"] for t, r in report.items() if r.get("individual_rows")}
    n_ind = sum(indiv.values())
    n_mail = sum(scr["emails_removed"].values())
    n_nb = sum(scr["names_not_read_as_a_business"].values())
    by_basis = dict(meta.get("person_rows_flagged") or meta.get("person_rows_not_read") or {})
    by_basis.update(meta.get("person_child_rows") or {})
    reasons = collections.Counter()
    for k, v in scr["reasons"].items():
        reasons[k.split("|", 1)[1]] += v
    audit = scr.get("audit") or {}
    a_tot = collections.Counter()
    for v in audit.values():
        a_tot.update({k: x for k, x in v.items() if k != "kind"})
    web = scr.get("web") or {}
    web_rep = collections.OrderedDict((f, dict(w["report"])) for f, w in web.items())
    w_tot = collections.Counter()
    w_aud = collections.Counter()
    for f, r in web_rep.items():
        w_tot.update({"rows_read_this_publish": r.get("rows_before", 0), "rows_listed": r.get("rows_after", 0)})
        w_tot.update({k: r.get(k, 0) for k in WEB_COUNT_KEYS})
        for col, a in r["audit"].items():
            if not col.endswith(".lender_name"):
                w_aud.update({k: x for k, x in a.items() if k != "kind"})

    def tsum(key, t):
        return sum(v for k, v in scr[key].items() if k.split(".")[0] == t)
    per_table = collections.OrderedDict()
    for t in sorted(report):
        r = report.get(t, {})
        row = collections.OrderedDict([
            ("rows_local", r.get("rows_local")), ("rows_published", r.get("rows_published")),
            ("individual_rows", r.get("individual_rows", 0)),
            ("name_judgements", dict(sorted((k.split("|", 1)[1], v) for k, v in scr["reasons"].items()
                                            if k.split("|", 1)[0] == t))),
            ("names_not_read_as_a_business", scr["names_not_read_as_a_business"].get(t, 0)),
            ("government_coded_rows", scr["gov_coded_rows"].get(t, 0)),
            ("trade_names_not_read_as_a_trade_name", tsum("dba_not_read_as_a_trade_name", t)),
            ("other_names_not_read_as_a_business", tsum("other_names_not_read_as_a_business", t)),
            ("name_list_entries_not_read_as_a_business", tsum("list_entries_not_read_as_a_business", t)),
            ("streets_not_starting_at_a_number", tsum("streets_not_starting_at_a_number", t)),
            ("emails_removed", tsum("emails_removed", t))])
        row = collections.OrderedDict((k, v) for k, v in row.items() if v not in (0, {}, None) or k.startswith("rows"))
        if len(row) > 2:
            per_table[t] = row

    people_text = (
        "Owner decision, 2026-12-09: registrant records are published as the publisher releases them, sole proprietors "
        "and individual registrants included (name, registered address, phone); nothing is left out, blanked or masked "
        "because a name reads as a person. %s carry individual = 1 (a person or sole proprietor, from the source's own "
        "flag or resolve.py's person-name reading); filter on individual = 0 for organisations only. Compliance and "
        "enforcement tables (names ending _diligence, faa_quarterly_enforcement) leave individuals out, and the "
        "screening list is not published. %s removed. Counts per table are in privacy.by_table."
        % (_plural(n_ind, "published row"), _plural(n_mail, "e-mail address was", "e-mail addresses were")))
    omit_texts = [people_text] + list(omit_texts)

    idx = collections.OrderedDict()
    idx["built"] = built
    idx["script"] = SCRIPT + " publish (entity resolution: data/public/fetch/resolve.py)"
    idx["note"] = ("Public records only; nothing invented (a value the source does not give is null). Registrant "
                   "records are published as the publisher releases them, persons and sole proprietors included; %s "
                   "carry individual = 1 (filter on individual = 0 for organisations only). The large registrant tables "
                   "are in a second file, atl_registry.sqlite.gz (registry_db), loaded on first use. E-mail addresses "
                   "are removed from every text value. The name allow-list now only counts: %s in the database do not "
                   "read as a business under it (privacy.by_table; an independent audit is in privacy.audit)."
                   % (_plural(n_ind, "published row"), _plural(n_nb, "name"))
                   + ("" if not acq else " The acquisition score in acq_targets is modelled (est.)."))
    idx["datasets"] = dataset_entries()
    idx["helper_sources"] = old.get("helper_sources") or []
    idx["tables"] = tables
    idx["published_db_omits"] = omit_texts
    idx["published_db_tables"] = {t: dict(r) for t, r in report.items()}
    idx["privacy"] = collections.OrderedDict([
        ("published", "Owner decision, 2026-12-09: registrant records (FAA registry, FMCSA census, SAM, USAspending, "
                      "SBA, GLEIF, state registries, FAA repair stations and the other datasets) are published as the "
                      "publisher releases them, including sole proprietors and individual registrants (name, registered "
                      "address, phone). Nothing is dropped, blanked or masked because a name reads as a person; rows "
                      "carry individual (0/1) so lists can be narrowed to organisations. Exceptions: compliance and "
                      "enforcement tables (names ending _diligence, faa_quarterly_enforcement, EPA facilities_diligence) "
                      "leave individuals out; screening_list (an exclusion list) is not published; no team roster, "
                      "leadership or officer names are added. E-mail addresses are removed from every text value."),
        ("individual", collections.OrderedDict([
            ("rule", "individual = 1 when the row's source flags a person, individual or sole proprietor (FAA "
                     "registrant type 1 or is_person, repair-station is_person_calc, FMCSA individual_flag, SAM "
                     "sole_proprietor, structure 2J or is_person, USAspending is_person or redacted_name, SBA business "
                     "type INDIVIDUAL or is_person_name, GLEIF SOLE_PROPRIETOR), or resolve.py reads the row's name "
                     "as a person's name or the row belongs to such a row (a person's awards, loans, aircraft). "
                     "entities.individual = 1 when every record merged into the entity reads as a person; "
                     "acq_targets.individual = 1 when any linked record or name of the scored entity does."),
            ("rows", n_ind), ("rows_by_table", dict(sorted(indiv.items())))])),
        ("allow_list", collections.OrderedDict([
            ("rule", PUBLISHED_RULE_TEXT),
            ("use", "Counts only since 2026-12-09: the rule above is read on every published name, trade name, name "
                    "list and street and the results are reported here; nothing is dropped, blanked or cut by it."),
            ("totals", collections.OrderedDict([
                ("names_judged", sum(scr["judged"].values())), ("names_not_read_as_a_business", n_nb),
                ("name_judgements", dict(reasons.most_common())),
                ("trade_names_not_read_as_a_trade_name", sum(scr["dba_not_read_as_a_trade_name"].values())),
                ("other_names_not_read_as_a_business", sum(scr["other_names_not_read_as_a_business"].values())),
                ("name_list_entries_not_read_as_a_business", sum(scr["list_entries_not_read_as_a_business"].values())),
                ("streets_not_starting_at_a_number", sum(scr["streets_not_starting_at_a_number"].values()))]))])),
        ("emails_removed", n_mail),
        ("by_table", per_table),
        ("web_files", collections.OrderedDict([
            ("rule", WEB_RULE_TEXT),
            ("not_read", "%s: airline names, airport names, per-state counts and the Sources list." % ", ".join(
                WEB_SKIP_FILES)),
            ("totals", collections.OrderedDict((k, w_tot.get(k, 0)) for k in ("rows_read_this_publish", "rows_listed")
                                               + WEB_COUNT_KEYS)),
            ("audit_totals", dict(sorted(w_aud.items()))),
            ("files", web_rep)])),
        ("acq_targets", collections.OrderedDict([
            ("individual_rows", (acq or {}).get("individual_rows", 0)),
            ("dup_of_cleared_entity_not_published", (acq or {}).get("fixes", {}).get("dup_of_cleared", 0))])),
        ("checks", collections.OrderedDict([
            ("self_test_cases_passed", n_tests),
            ("reports_not_gates", "The allow-list re-read and the audit are reports since 2026-12-09; publish still "
                                  "stops on a local path, the account name or an e-mail address in index.json, and on "
                                  "a file over its size limit.")])),
        ("audit", collections.OrderedDict([
            ("method", "Every value of every published name, trade name, other name, name list and street column is "
                       "read (not a sample), with its own test rather than the allow-list (given names are words that "
                       "are the second or third word of an individual FAA registrant at least twice; surnames are FAA "
                       "first words). It counts names that read like a person's, multi-party names and their "
                       "person-like parts, initials, non-dictionary words and acronyms next to industry words, legal "
                       "entities named like a person, and streets that do not start at a number. Since 2026-12-09 "
                       "persons are published, so these counts describe the data; they are not failures."),
            ("totals", dict(sorted(a_tot.items()))),
            ("columns", audit),
            ("note", "These counts are what the audit found in this build; they are not set to 0 by hand.")])),
        ("local_rows_by_source_and_basis", by_basis)])
    idx["local_full_db"] = "<cache>/stage/atl_public.sqlite, kept outside git (every staged row, every link)"
    idx["resolution"] = {"rules": meta.get("rules"), "checks": meta.get("checks"),
                         "entities": meta.get("entities"), "entities_with_parent": meta.get("entities_with_parent"),
                         "merged_records_by_band": meta.get("merged_records_by_band")}
    idx["match_stats"] = {"summary": summary, "pairs": ms}
    idx["size_budget"] = collections.OrderedDict([
        ("limit_bytes", GZ_MAX_BYTES), ("gz_bytes", db["bytes"]), ("gz_bytes_without_acq_targets", base_gz),
        ("columns_left_out_for_size", {t: c for t, c in SIZE_DROPS.items()}),
        ("acq_targets_cuts_tried", acq["tried"] if acq else []),
        ("note", "The gz must stay at or under limit_bytes (GitHub warns at 50 MB); publish stops without writing "
                 "anything when it would not. acq_targets takes the first cut in acq_targets_cuts_tried that fits. "
                 "acq_gz_bytes_est is measured on a copy holding only that cut, so it is an estimate (est.).")])
    if acq:
        a = collections.OrderedDict((k, v) for k, v in (old.get("acquisition") or {}).items()
                                    if k not in ("table", "published_table", "acq_targets_fingerprint"))
        label, where, thr, frank = acq["step"]
        facts_rule = ("every row has facts" if frank is None else "no facts column" if frank == 0 else
                      "facts only on add-on rows ranked %s or better in their segment (null on other rows; the "
                      "local database and the web file keep them)" % "{:,}".format(frank))
        a["table"] = ("acq_targets in the published gz: %s (%s). One row per scored entity and segment; score_est = 1 "
                      "(the score is modelled). name, city, state and zip5 are left out (join entities on entity_id), "
                      "and so are sources, ids and links. %s." % (
                          _plural(acq["rows"], "row"), label, facts_rule[0].upper() + facts_rule[1:]))
        a["published_table"] = collections.OrderedDict([
            ("rows", acq["rows"]), ("rows_local", acq["rows_local"]), ("cut", label), ("score_threshold", thr),
            ("facts", facts_rule), ("rows_with_facts", acq["facts_rows"]), ("columns", acq["columns"]),
            ("columns_left_out", [c for c in acq["local_columns"] if c not in acq["columns"]]),
            ("rows_left_out", collections.OrderedDict([
                ("outside_the_cut", acq["rows_local"] - acq["rows_in_cut_local"]),
                ("entity_not_published", acq["rows_in_cut_entity_not_published"])])),
            ("individual_rows", acq["individual_rows"]),
            ("fingerprint", acq["fingerprint"]),
            ("fingerprint_basis", "rows|total score|first 16 hex of sha256 over the sorted 'entity_id|segment|score' "
                                  "lines of the published acq_targets table"),
            ("fingerprint_local", (old.get("acquisition") or {}).get("acq_targets_fingerprint"))])
        idx["acquisition"] = a
    idx["db"] = db
    text = json.dumps(idx, indent=1, ensure_ascii=False)
    user = os.path.basename(HOME)
    problems = [p for p, hit in (("an absolute home-folder path", "/Users/" in text or HOME in text),
                                 ("the account user name", bool(user) and re.search(r"\b%s\b" % re.escape(user), text,
                                                                                    re.I)),
                                 ("an e-mail address", bool(EMAIL_RE.search(text)))) if hit]
    if problems:
        sys.exit("index.json would contain %s; nothing was written. Fix the provenance or resolution text."
                 % " and ".join(problems))
    with open(index_path + ".tmp", "w") as f:
        f.write(text + "\n")
    os.replace(index_path + ".tmp", index_path)
    log("wrote index.json (%d tables)" % len(tables))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    lp = sub.add_parser("load", help="load changed stage files into the local database")
    lp.add_argument("--rebuild", action="store_true", help="reload every stage table")
    pp = sub.add_parser("publish", help="write data/public/atl_public.sqlite.gz and data/public/index.json")
    pp.add_argument("--built", default=dt.date.today().isoformat(), help="build date for index.json (ISO)")
    pp.add_argument("--out-dir", help="write the gz, index.json and the work copy here instead (for a trial run)")
    pp.add_argument("--without-acq", action="store_true", help="publish even when acq_targets is stale (left out)")
    sub.add_parser("selftest", help="check the name allow-list and street rule on placeholder names and firm names")
    sub.add_parser("wordlist", help="rebuild fetch/common_words.txt from the system word lists (run only when the "
                                    "rule changes; the build reads the committed file)")
    sp = sub.add_parser("screen", help="read-only: count what the allow-list would change in a database")
    sp.add_argument("db", nargs="?", default=None, help="sqlite file (default: the local database)")
    args = ap.parse_args()
    if args.cmd == "load":
        conn = open_db()
        for ds, tbl, t, n in load_stage(conn, args.rebuild):
            log("%-45s %9d rows" % (t, n))
        conn.close()
    elif args.cmd == "selftest":
        print("name allow-list self-test: %d cases pass" % selftest())
    elif args.cmd == "wordlist":
        given = load_name_lists()[0]
        words = build_common_words(given)
        with open(COMMON_WORDS_PATH + ".tmp", "w", encoding="utf-8") as f:
            f.write("\n".join(words) + "\n")
        os.replace(COMMON_WORDS_PATH + ".tmp", COMMON_WORDS_PATH)
        print("wrote %s: %d words, %d bytes" % (os.path.basename(COMMON_WORDS_PATH), len(words),
                                                 os.path.getsize(COMMON_WORDS_PATH)))
    elif args.cmd == "screen":
        screen_report(args.db or DB_PATH)
    else:
        publish(args.built, args.out_dir, args.without_acq)


def screen_report(path):
    """Read-only counts of what the allow-list would drop, blank or cut, per table and column (no names printed)."""
    sc = name_screen()
    conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
        if t.startswith(SCREEN_SKIP) or t.startswith("_"):
            continue
        for c in table_cols(conn, t):
            vals = (v for (v,) in conn.execute('SELECT "%s" FROM "%s" WHERE "%s" IS NOT NULL' % (c, t, c)))
            if c == "name" or is_dba_col(c) or c in NAME_BLANK_COLS:
                n = collections.Counter(sc.judge(v, strict=is_dba_col(c))[1] for v in vals)
            elif is_street_col(c):
                n = collections.Counter(sc.clean_street(x)[1] for v in vals for x in (_json_list(v) or [v])
                                        if isinstance(x, str))
                n.pop(None, None)
            else:
                continue
            if n:
                print("%-40s %-22s %s" % (t, c, dict(n.most_common())))


if __name__ == "__main__":
    main()

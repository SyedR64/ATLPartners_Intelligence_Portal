# fedreg_cso_exhibitions: Culturally Significant Objects imported for exhibition (Federal Register)

Trigger feed: a museum that borrows works from abroad publishes a notice so the loan is immune from seizure. Fine
art and museum loans only. No person rows.

## Source (re-fetched 2026-12-09, no key, User-Agent `ATL-public-data/1.0`)

Federal Register API v1 documents search, `conditions[term]=Culturally Significant Objects`, notices from the State
Department and (before October 1999) the U.S. Information Agency, all years (1994 onward).

## What was kept

- Notices whose title says culturally significant / importation for exhibition, or whose abstract says "of cultural
  significance": 2,509 notices, 1994-01-10 to 2026-12-02 (28 unrelated hits dropped).
- Stage `notices`: one row per notice x venue, 3,326 rows, 217 KB gz. Columns: document_number, publication_date,
  venue_seq, venue_count, `name` (venue), name_key, city, state, open_date, close_date, notice_kind, exhibition,
  title, html_url. 2,147 rows have a venue; 1,604 have dates.
- Venues and dates are parsed from the abstract ("at the X Museum, City, State, from about <date> until about
  <date>"); Washington, D.C. is handled apart from Washington state.
- Web: the last 10 years (since 2016-12-09), 983 rows, 302 KB, newest first. `source_as_of` = 2026-12-02.

## Gaps

- Notices since about 2020 name venues but give no dates in the abstract; dates are in the body text.
- Pre-1998 abstracts are short and often carry no venue (name null).
- Lenders are not named.

## Scheduled refresh

Weekly: re-run; the API query returns the full history (about 2,500 notices) in a few pages of 1,000,
so a full rebuild is cheap.

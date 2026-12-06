# LawmakerLedger — notes for Claude

## What this is
A free, nonpartisan website with a page for every US state legislator (~7,400): who they are, what they do, and — added state by state — how they vote, who funds them and what they disclose. Owner: Eduardo (no coding experience; explain changes in plain English and keep requests small).

Full plan: "LawmakerLedger — Production Blueprint" (claude.ai doc). Roadmap: Phase 1 Foundations (Dec 2026) → Phase 2 nationwide profiles (Jan–Feb 2027) → Phase 3 first deep-data state (Mar–May 2027) → Grow → 2028 election year.

## Non-negotiable rules
- **Facts only, every fact sourced.** Every number links to the official record or dataset it came from.
- **Same rules for every legislator.** Never rate, grade, endorse, or label (no "corrupt", "conflict of interest"). Overlaps are shown as neutral side-by-side facts.
- **Donor data (decided 2026-12-03):** never name individual donors, never show their employers or addresses. Show totals, donor-type mix, gift-size bands, in-state share. Organizations (PACs, unions, companies, associations) are named exactly as filed. Always link the official filings. No bulk download of donor records.
- **Never guess a data match.** Unsure matches go to a review list.
- **Photos:** hotlink official government-site photos only (build_db.official_photo: .gov, .state.*.us, palegis.us, senate.mn, SD LRC blob; decided 2026-12-05); never news/campaign/party-caucus/Ballotpedia/Google images; don't copy them into the repo. Missing -> initials.
- **Never commit secrets** (API keys go in GitHub Actions secrets / Cloudflare settings).

## How it works
```
openstates/people (GitHub, public domain)
   └─ pipeline/build_db.py   → data/ledger.sqlite + site/src/data/*.json
   └─ pipeline/checks.py     → blocks publishing if data looks wrong
Open States events API (key: OPENSTATES_API_KEY)
   └─ pipeline/fetch_bills.py  → bills/sponsors/votes for deep-data states (STATES dict) → site/src/data/records/{state}.json
      (links ONLY on Open States person IDs; cache pipeline/cache/bills_{state}.json.gz kept in Actions cache;
       NEVER change the cache 'path:' list in nightly.yml -- it changes the cache version and drops the saved bills (happened 2026-12-04/05);
       nightly time is split evenly between states)
data.ny.gov (NY Board of Elections, Socrata: transactions e9ss-239a, filers 7x2g-h32p; optional NY_SOCRATA_APP_TOKEN)
   └─ pipeline/fetch_money.py → site/src/data/money/ny.json (aggregates only; orgs from schedules B/C, never Schedule A individuals)
      (cache pipeline/cache/money_ny.json in Actions cache; --no-fetch on code pushes; links legislators to committees by
       exact name rules only; unmatched → reports/ny_committee_review.md; manual links in pipeline/overrides/ny_committees.csv
       with columns legislator_slug,filer_id,action,note)
ethics.ny.gov (COELIG "Financial Disclosure Statements of Elected Officials", filtered by chamber + year)
   └─ pipeline/fetch_disclosures.py → site/src/data/disclosures/ny.json (LINKS ONLY to official statement PDFs, 2012-2025)
      (re-crawls weekly, else reuses committed pipeline/cache/fds_ny.json; site returns 429 if hit fast -> retries;
       match = full last name + first name/nickname; fixes in pipeline/overrides/ny_disclosures.csv (legislator_slug,url,action,note);
       review list reports/ny_disclosures_review.md; new year = add its filter ID to YEARS (auto-discovered too))
FLORIDA (2nd deep-data state, chosen 2026-12-04)
   └─ pipeline/fetch_money_fl.py → site/src/data/money/fl.json (Division of Elections contrib.exe CGI, tab-delimited;
      candidate account for CURRENT office+district, 2025-26; name match last+first/nickname/legal first names from ethics roster;
      same-account spelling variants combined; NO contributor-type field -> name org only with explicit markers (Inc/LLC/PAC/
      Assn/Union...) or occupation 'POLITICAL ORG.'/'LABOR UNION'; never P.A./Trust names; loans excluded; cache committed
      pipeline/cache/money_fl.json (aggregates only); review reports/fl_money_review.md; overrides pipeline/overrides/fl_money.csv)
   └─ pipeline/fetch_disclosures_fl.py → site/src/data/disclosures/fl.json (Commission on Ethics EFDMS public JSON API;
      members = org Senate / House Of Representatives, suborg 'Elected Constitutional Officer' (org IDs per form year via
      autocomplete); match last+first name, else unique last name in chamber (closed member list); Form 6 PDFs are generated
      text (2022+): publish ONLY net worth exactly as stated + filing links; never asset descriptions/addresses (forms contain
      home addresses); filers' own arithmetic often differs from listed sums -> sums kept in cache for review only;
      weekly re-check; parsed PDFs cached by filing id in committed pipeline/cache/fds_fl.json)
   └─ votes: fetch_bills.py STATES['fl'] sessions 2025, 2026 (checked 2026-12-05: ~1,950 bills/session, 99-100% of voter rows linked to person IDs); bill links = Open States source URL (House/Senate numbers overlap); backfill ~200 pages over 1-2 nights
   └─ pipeline/fetch_events.py → pipeline/cache/events_raw.json (committed nightly) + site/src/data/events.json
      (links events to committees/people by exact ID or exact committee name only; reuses cache if the API fails;
       on code pushes it reuses the cache instead of refetching)
site/ (Astro static site)    → npm run build → site/dist (+ Pagefind search index)
   └─ pipeline/check_site.py → every legislator has a page with a title
.github/workflows/nightly.yml runs all of the above daily, then deploys to Cloudflare
   (pushes reuse saved data; put [fetch] in a commit message to force a full Open States fetch on that push;
    GitHub often starts the 09:17 UTC schedule hours late -- don't cancel a 'schedule' run thinking it's a duplicate)
```

## Commands
```bash
git clone --depth 1 https://github.com/openstates/people.git ../people   # source data
cd pipeline && python build_db.py --people ../../people --out ../data --site-data ../site/src/data && cd ..
python pipeline/checks.py
cd site && npm install && npm run build && cd ..
python pipeline/check_site.py
cd site && npx astro preview      # look at it locally: http://localhost:4321
```

## Page addresses (permanent — don't change without redirects)
- `/` home · `/{state}/` state · `/{state}/{chamber}/` chamber (senate, house, assembly, legislature, council)
- `/{state}/{name-slug}/` legislator (duplicate names get `-hd12` / `-sd4`)
- `/{state}/{name-slug}/votes/` full voting record + sponsored bills (deep-data states only)
- `/{state}/calendar/` + `/{state}/calendar.ics` upcoming hearings (only states with >=3 upcoming events)
- `/api/{state}.json` data for "Find my legislators"
- `/about/`, `/methodology/`, `/corrections/`, `/search/`, `/privacy/`, `/terms/`, `/sources/`

## SEO (2026-12-05)
- Titles: name (party), state + short chamber + district; switch to state code if > 60 chars; ' | LawmakerLedger' only if title <= 42 chars.
- Descriptions <= 158 chars (Base.astro clips as a safety net); full-data profiles list what's on the page (voting record, donors, disclosures).
- BreadcrumbList JSON-LD on state/chamber/profile/votes/calendar pages (crumbs prop on Base); Person JSON-LD on profiles; WebSite + SearchAction on home.
- Default share image site/public/og.png (1200x630); profiles use the official photo (twitter 'summary').
- Sitemap: lastmod = build date; /search/ and 404 excluded; /search/ is noindex.

## Legal pages (2026-12-05) -- keep them TRUE
- Operator: Eduardo Lopez, New York; governing law New York; contact corrections@lawmakerledger.com.
- Privacy Policy promises: no accounts, no tracking/ad cookies, no analytics, nothing stored in browsers by our code; address in "Find my legislators" goes browser -> Census only; outside connections = Google Fonts, Census geocoder, legislature photo hotlinks, Cloudflare hosting; correction emails used only to reply, deleted when no longer needed; never name individual donors / show addresses.
- BEFORE adding analytics, ads, new third-party scripts/fonts, newsletters or forms: update /privacy/ (and effective date) first; ads/analytics will also need a cookie-consent banner.
- /sources/ lists every data source + license (Open States public domain/CC0; Census public domain; state agencies). Add new states/sources there.

## Pre-launch QA (2026-12-05)
- Put [qa] in a commit message: nightly.yml runs pipeline/qa_site.py (internal links, titles, every photo, 15 outside links per website) and prints reports/site_qa.md in the run log (artifact download is blocked from Claude's workspace).
- Result: 0 broken internal links/titles. Many state sites refuse GitHub's servers (403/429/cert-chain errors) but work in browsers; broken photos fall back to initials.
- Data-feed (API) links are dropped/rewritten (build_db.page_link, fetch_bills.public_link): NY Senate API vote links -> public nysenate.gov bill pages.
- fetch_events.py stops after 20 min or when Open States says the allowance is used up (the 2026-12-05 scheduled run stalled 6 h and was killed); unrefreshed states keep saved events.
- Non-government photos (~1,300: Ballotpedia, news, campaign/party-caucus sites, Google thumbnails) DROPPED 2026-12-05 (Eduardo: official only). 5,487 of 7,416 had photos; then pipeline/fetch_photos.py (runs after build_db, weekly, cache pipeline/cache/photos.json committed, keyed by person ID; [photos] in a commit message refetches) added NH 242/406 (each member's own gc.nh.gov page, name must appear on the page; ~40% of NH House have no photo on the state site = 'nophoto') and IN 150/150 (iga.in.gov list matched chamber+district+exact last name; iga.in.gov refuses GitHub's servers -> saved official list pipeline/cache/in_roster.json, refresh it from a browser when a new session/members start, e.g. Nov 2026 election winners). OK/LA/MI added 2026-12-05 from pipeline/overrides/official_photos.csv (state,chamber,district,last_name,photo_url,official_page,checked; checked by hand in a browser because those sites refuse GitHub; applied by fetch_photos.apply_checked, match chamber+district+last name, 'Alonso'='Alonso Sandoval' allowed): LA 141/141, MI 135/148, OK 124/146 (OK House photo host = the House's CloudFront CDN). Remaining gaps: SD, VT, CT, NJ, ME. OK House site already lists Nov-2026 winners while Open States still has ~20 departed OK members -> stale roster (see 'Known gaps').

## Known gaps / decisions
- Roster freshness depends on Open States: on 2026-12-05 the OK House site listed ~20 new members (sworn in after the Nov 2026 election) that Open States hadn't updated yet; those seats still show the previous member. Members-elect elsewhere start in Jan.
- Members-elect are hidden until their term starts (pipeline skips future start dates).
- 795 legislators have earlier service without a start date → shown as "since before …" and "N+" years.
- "Find my legislators" uses the US Census geocoder (JSONP, browser → Census directly). Districts with non-numeric names may not auto-match; page falls back to the state list.
- Cloudflare free plan: 20,000 files max. Currently ~15,100 (half are Pagefind search files). Adding bill pages will need the paid plan or fewer search fragments.
- Corrections email corrections@lawmakerledger.com: Cloudflare Email Routing set up 2026-12-04, forwards to the owner's Gmail (catch-all off). MX records live.

- Events calendar: Open States event data is uneven (reports/events_coverage.md, 2026-12-02). Strong history: AK, CT, IN, NJ, SD, UT, WV, WI. Upcoming schedules now: AZ, VA, WA, NH, CO, MT, OH, AR, MN. Near-empty: PA, NY, TX, CA, FL, IL, GA, NC. Built 2026-12-02: 21 states live. Open States sends UTC times (converted to capitol time; midnight = date only). Committee IDs are usually missing, so matching uses exact full name or exact core name (House/Senate/Committee wording stripped), unique within state+chamber. AZ excluded (feed is the Capitol building's general events, not hearings). Shows calendar only where data exists; big states need their official legislature calendars scraped individually. OPENSTATES_API_KEY secret is set in GitHub.

## Next up
1. ~~Deploy to Cloudflare + connect GitHub~~ (code on GitHub: elopez8090/lawmakerledger; Cloudflare secrets added 2026-12-02). lawmakerledger.com live 2026-12-02 (www works too). Plural lawmakersledger.com not owned (optional buy). Email Routing for corrections@ done 2026-12-04; Search Console + sitemap done.
2. First deep-data state: NEW YORK (chosen 2026-12-02). Sources:
   - Bills, Senate votes, Senate committee agendas + calendars: NY Senate Open Legislation API (free key; 10 req/s, 4 concurrent; /api/3). Needs secret NY_OPENLEG_API_KEY.
   - VOTES: Open Leg has Senate votes only. Open States has BOTH chambers (Assembly roll calls with all 150 voters linked to ocd-person IDs, sourced to nyassembly.gov) -> we use Open States for bills, sponsors and votes (pipeline/fetch_bills.py). 2025-26 session = 25,552 bills. Fetch walks bills by updated_at with a saved full-precision cursor (220 pages/night), then checks held count vs API total and re-walks if short (paging by first_action date skipped bills: 4,000 fetched -> 2,830 unique). Cache in GitHub Actions cache (not git). Spot-checked 2026-12-02: Senate A1191 40-20 and Assembly S1327 100-39 match official records.
   - Campaign finance: NYS Board of Elections bulk CSV (publicreporting.elections.ny.gov) / data.ny.gov dataset e9ss-239a; filer file Commcand.zip maps filer IDs. Known: CSV totals sometimes differ from the BOE website summaries.
   - Financial disclosures LIVE (2026-12-03): links only. Tested 24 statements: ~all are image scans (~20 pages, no text layer, empty form fields; 2 had poor OCR). So NO figures are extracted (would need OCR of ~55k pages + human checks). 2,959 statements; all 212 linked; 10 name variants/typos fixed by hand (e.g. 'Sempolinski, Joesph', 'Novakhov, Michael' for Misha). State site gaps: Senate 2021-2022 mostly missing, 2023 partial.
   - Money LIVE (2026-12-03): 2026 cycle (2025-2026). Committees count if own-committee type with 2025-26 money AND (BOE official candidate->committee link in pipeline/overrides/ny_committees.csv, copied from publicreporting.elections.ny.gov Candidate search 'Disclosure Reported By' -- needs a real browser, site errors intermittently -- plus PCFB matching-funds payment notices (pcfb.ny.gov PDFs list candidate/office/district/filer ID; pipeline/probe_pcfb.py); or first+last name in committee name). Surname-only rule REMOVED (it attached e.g. 'Judy Kim for Supreme Court' to Ron Kim). Shared party/multi-candidate committees (IDC, DSA For The Many, Get Organized Bk, county GOP...) excluded. Gounardes $432,515.10 matches raw data. Changing overrides forces a refetch on push.
3. Florida (2026-12-04): money 121/155 (verified Arrington $44,100/50 and Alvarez $270,267.70/292 exactly vs DOE); disclosures 151/155 linked, 144 with net worth (4 missing = March 2026 special-election members, first filing due July 2027). Votes added 2026-12-05 (backfilling; after first fetch 476 bills / 381 roll calls / 145 legislators). Verified: Arrington Nay on CS/HB 1609, 26-10, 05/02/2025 = official Senate roll call. Open States daily allowance is tight: NY nightly bills+events can use it up; bulk session CSVs need a logged-in Open States account.

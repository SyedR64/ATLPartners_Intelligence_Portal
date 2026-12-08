# ATL Partners OS

One operating system for ATL Partners and its five companies, on Broad Sky OS's shell: a side menu, a view for every role
("Viewing as"), Sources / Method / as-of in the header, ⌘K search, light and dark, a role agent and Ask.

---

## Folder layout

```
├── app.html            ← The shell (hash router #/module/view): rail, header, Sources / Method / as-of, ⌘K, Ask
├── agent.html          ← The role agent (framed in the shell at #/home/agent)
├── index.html          ← Forwards to app.html#/home/overview; old #home, #globe, #aa…#sl[?q=] addresses map to the new ones
├── modules/            ← One file per menu item: registry.js (menu, who sees what), home.js, aa/ar/tr/sk/sl.js (Overview + tool),
│                         company-links.js (the company page shape), embed.js (frames a page), copy.js (labels, est./sample chips)
├── assets/
│   ├── system.css      ← The one design system (Broad Sky OS tokens, ATL steel blue): light by default, plus dark
│   ├── app.css, core.js, frame.js, session.js, components.js ← the shell: router, rail, header, roles, UI helpers
│   ├── chat.js/.css, backend.js ← Ask: grounded answers from the data in the browser; hosted Claude at same-origin /api when live
│   ├── agent*.js/.css  ← The role agent (agent.html)
│   ├── theme.js        ← The tools' theme switch (same saved choice as the shell, light by default), embed mode, map tiles
│   ├── globe.js/.css   ← The globe: every company's places, tours, satellite / night lights / weather
│   └── runtime.json    ← Where Ask calls its backend: "/api", rewritten by vercel.json to atl-ask
├── data/atl.json       ← The five tools' records in one file (built, not hand-edited)
├── data/manifest.json, data/agent/{catalog,prepared}.json ← built by scripts/build_data.py: datasets with as-of dates, 20 roles
├── scripts/build_data.py
├── backend/            ← Ask's hosted Claude service (its own Vercel project; see backend/README.md)
└── tools/
    ├── aero-accessories.html     Aero Accessories · Part 145 MRO Acquisition Intelligence
    ├── arrive-logistics.html     Arrive Logistics · Carrier Universe & Target Accounts
    ├── trident-solutions.html    Trident Solutions · Defense Program & Contract Pipeline
    ├── skymark-rampmaster.html   SkyMark + Rampmaster · Airport Fueling Territory
    └── sky-leasing.html          SKY Leasing · Fleet & Airline Health Dashboard
```

**After a tool's data changes:** run `python3 scripts/build_data.py` and commit `data/atl.json`, `backend/atl.json`, `data/manifest.json` and `data/agent/`.

**Ask with Claude:** the backend is the `atl-ask` Vercel project (Root Directory `backend`). It answers only once
`ANTHROPIC_API_KEY` is set on that project and it is redeployed; until then Ask answers from the data only.
To try a backend without committing: open the portal with `?backend=https://…` (`?backend=off` clears it). On localhost the
portal skips `/api` unless `?backend=` names one.

---

## Where it's served

**https://atlpartners-agent.vercel.app** is the one address: the Vercel project `atlpartners-desk` (repo root,
static, no build step; every push to `main` deploys it).

- **Ask** calls `/api/…` on that same address. `vercel.json` rewrites it to the backend project `atl-ask`
  (`assets/runtime.json` → `"chatEndpoint": "/api"`), so the browser only ever talks to the portal's own domain.
- **Old addresses forward** there, keeping path, query and hash: `atlpartners-desk.vercel.app` by a 308 in
  `vercel.json`, and `syedr64.github.io/ATLPartners_Intelligence_Portal/…` by a one-line script at the top of
  `index.html` and each tool page. GitHub Pages stays on only as that forwarder.

## Deploy to GitHub Pages

> **Repo name:** The playbook body hard-codes tool URLs under
> `https://syedr64.github.io/ATLPartners_Intelligence_Portal/`. To keep those
> links live, the GitHub repo hosting this content must be named
> **`ATLPartners_Intelligence_Portal`** (case-sensitive). If a different name
> is used, update the five `link(...)` targets in `generate_atl_partners.js`
> (Appendix E plus each `4A–4E` tool line) and regenerate the `.docx`.

### Option A — Repo root (simplest)

1. Copy `pages_portfolio/` contents to the **root** of a new repo named
   `ATLPartners_Intelligence_Portal` (so `index.html` is at `/`).
2. Repo → Settings → Pages → Source: **Deploy from branch** → `main` → `/` (root).
3. Push. Pages builds in about 60 seconds.

### Option B — `/docs` subfolder (existing repo)

Place the contents in a `/docs` folder and point Pages at `main /docs`.

### Option C — `gh-pages` branch

Orphan a `gh-pages` branch, copy the contents, push, and point Pages at that branch.

---

## Notes

- **No build step for the site.** Plain HTML, CSS and ES modules. No npm, no bundler. The globe loads MapLibre from a CDN.
- **Lazy loading.** A tool loads when first opened; the globe and its map library load when the Globe is first opened.
- **Mobile RAM saver.** At 900px and narrower, tools in the background are unloaded after 8 s.
- **Full-screen button** on every header strip opens the tool directly in a new tab.
- **Illustrative only.** All revenue opportunity figures and scoring are illustrative planning proxies, not forecasts.

---

## Customisation quick-reference

| What | Where |
|---|---|
| Change the accent | `--sys-brand` / `--sys-accent` in `assets/system.css` (light and dark blocks) |
| Change a company colour | `[data-co="aa"]` … `[data-co="sl"]` in `assets/system.css` |
| Add a sixth tool | A `modules/<id>.js` calling `companyModule()` (see `modules/aa.js`), its entry in `modules/registry.js`, its records and roles in `scripts/build_data.py`; the tool loads `../assets/system.css` and `../assets/theme.js` |
| Add a page | A module in `modules/` and its id in `RAIL` and `LEVELS` in `modules/registry.js` |
| Ask's model | `ATL_MODEL` on the backend's Vercel project (default `claude-opus-5-5`) |
| Restyle one tool | its `<style id="atl-console">` block, after the tool's own styles |
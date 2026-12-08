# ATL Ask backend

A small FastAPI app that answers the portal's questions with Claude. It speaks the same protocol as Broad Sky OS, so the portal's shared front end (`assets/backend.js`, `chat.js`, `agent.js`, `agent-cards.js`) works unchanged.

Claude answers only from ATL's own data in `atl.json` (written by `scripts/build_data.py` with `data/atl.json`; re-run it after a tool page's data changes and commit both files):

- **Reported firm facts** through the `firm_facts` tool: assets under management, funds, portfolio companies and deals, each with its source and date. Figures are never in the prompt; they come only from this tool, numbered as sources.
- **The five company tools' sample data** through `query_portfolio` (filter, sort, count, group) and `show_view` (a ranked bar chart, optionally a map). Every answer from these is labelled sample data.
- **Drafts** through `draft_note`: a card the person can edit and approve. Nothing is ever sent.

## Files

| File | |
|---|---|
| `app.py` | Routes, request checks, rate limit, the model loop and the event stream. |
| `portfolio.py` | The data: query engine over the five datasets, the reported firm facts with sources, prompt digests. |
| `workspace.py` | Roles on the company agent page: which apps and tools each role gets, connected apps, cards. Mirrors `data/agent/catalog.json`; a test fails when they drift. |
| `tests/` | pytest (no key or network: Claude is a scripted fake) and `wire_check.py`, which drives `/chat` and compares the events with what `assets/backend.js` parses. |

## Endpoints

- `GET /health[?deep=1]` returns `{ok, model, version, db, llm, llm_state, model_state, kv, log, kb, homes, directory, workspace, site}`. `llm` is false without a key (or when the key fails); storage flags are all false. `deep=1` also checks the key with one tiny request, at most once per 10 minutes per instance.
- `GET /stats` returns `{ok, version, model, generated_at, llm, llm_state, model_state, db: false}`.
- `POST /chat` takes `{persona, question, messages: [{role, content}], context: [{title, text, href}], mode?: "chat"|"voice", workspace?: {role, connected: [app ids]}}` and returns `text/event-stream` of `data: {json}` events:
  - `meta {model, version, fallback?}` first (again with `fallback: true` if a fallback model takes over),
  - `sources {sources: [{n, title, url, publisher, date, kind}]}` whenever the numbered list grows,
  - `status {text}` and `thinking {text}` while it works, `text {text}` as the answer streams, `card {kind, id, ...}` for charts, maps and drafts,
  - then `done {stop_reason, model, steps, mode, usage}`, or `error {code, message}` on a failure or refusal.
  - Lines starting with `:` are keep-alive comments every 10 seconds; skip them.
- Storage the portal calls only when `/health` says it is there; this backend keeps none: `GET /prepared` 404 `no_prepared`, `POST /log` 202 `{ok: true, saved: false}`, `POST /feedback`, `POST /thread`, `GET /thread/<id>` 503 `no_database`, `POST /site-brief` 404 `no_site`.
- Errors before the stream starts are JSON `{ok: false, error, message, retryAfter?, scope?}` (no key: 503 `no_key`; too many questions: 429 `rate_limited` with `Retry-After`; bad input or an unknown role: 400).

On the company agent page `persona` is `ag-<role id>` and `workspace.role` is that role id. The role decides the tools: firm roles read the firm record and every company tool, company roles read only their own tool (CEOs also the firm record), and a disconnected app is answered with a request to connect it.

Limits: question 2,000 characters, page context 12,000 characters in up to 16 items, the last 12 earlier turns (each cut to 4,000 characters), 128 KB per request, 20 questions per visitor per 10 minutes (kept in memory, so per serverless instance). An answer makes at most 5 model calls (the last must answer) of up to 16,000 output tokens, within 150 seconds. Voice mode: 2 calls, 3,000 tokens, low effort.

The portal calls this backend same-origin through its `/api` rewrite (Vercel passes the visitor's address in `X-Real-IP`, which the rate limit uses). CORS allows the portal at `https://atlpartners-agent.vercel.app` and `https://atlpartners-desk.vercel.app`, the old address `https://syedr64.github.io`, `http://localhost:8790` and `http://127.0.0.1:8790`; POSTs from any other origin are refused.

## Environment variables

| Name | Default | |
|---|---|---|
| `ANTHROPIC_API_KEY` | (unset) | **Secret.** Without it `/health` says `"llm": false` and `/chat` answers 503. |
| `ATL_MODEL` | `claude-opus-5-5` | The Claude model. |
| `ATL_EFFORT` | `medium` | Optional: `low`, `medium`, `high`, `xhigh` or `max`. Field roles and voice always use `low`. |
| `RL_PER_10MIN` | `20` | Optional: questions per visitor per 10 minutes. |

## Run locally

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt   # Python 3.10 or newer
.venv/bin/python -m pytest -q tests                                      # no key or network needed: Claude is mocked
.venv/bin/python tests/wire_check.py                                     # the event stream against assets/backend.js
export ANTHROPIC_API_KEY=...                                             # optional; without it /chat answers 503
.venv/bin/uvicorn app:app --port 8787
curl localhost:8787/health
curl -N localhost:8787/chat -H 'Origin: http://localhost:8790' -H 'Content-Type: application/json' \
  -d '{"question":"Which airports should SkyMark pursue first?","context":[{"title":"SkyMark","text":"","href":"app.html#/sk"}]}'
```

Serve the portal on port 8790 (for example `python3 -m http.server 8790` from the repository root) so the browser's origin is allowed.

## Deploy on Vercel

1. Vercel dashboard → **Add New → Project** → import the `ATLPartners_Intelligence_Portal` GitHub repository.
2. **Root Directory**: `backend`. Framework preset: **FastAPI** (or **Other**; either way Vercel finds the FastAPI `app` in `app.py` and installs `requirements.txt`). Leave the build and output settings empty.
3. **Environment Variables**: add `ANTHROPIC_API_KEY` (Production and Preview); add `ATL_MODEL` only to change the model.
4. **Deploy**. Then check `https://<project>.vercel.app/health` shows `"llm": true`.
5. The portal reaches it through its `/api` rewrite (or an absolute `chatEndpoint` in the page's runtime config).

`vercel.json` gives the function 300 seconds and leaves the tests out of the bundle. Its `ignoreCommand` skips a build when nothing under `backend/` changed, so portal-only commits do not redeploy the backend. Changing an environment variable needs a redeploy (Deployments → ⋯ → Redeploy).

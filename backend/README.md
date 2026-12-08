# ATL Ask backend

A small FastAPI app that answers the portal's **Ask** questions with Claude. The portal (GitHub Pages) answers what it can from the data in the browser and sends open questions here. Answers are grounded in `atl.json`, this folder's copy of the portal data: the system prompt carries a digest of it, and Claude calls a `query_portfolio` tool (filter, sort, count, group, run here on the server) before it states a figure. All of the data is illustrative model data, and the assistant says so.

`atl.json` is written by `scripts/build_data.py` (with `data/atl.json`). Re-run it after a tool page's data changes, then commit both files.

## Endpoints

- `GET /health` returns `{"ok": true, "llm": <ANTHROPIC_API_KEY is set>, "model": "claude-opus-5-5"}`.
- `POST /chat` takes `{"question": "...", "messages": [{"role": "user"|"assistant", "content": "..."}], "context": {"view": "...", "screen": "..."}}` and returns `text/event-stream`:
  - `data: {"type":"text","text":"..."}` as the answer streams, then `data: {"type":"done"}`.
  - A failure mid-answer ends the stream with `data: {"type":"error","message":"..."}`.
  - A failure before the answer starts is an HTTP error with JSON `{"error": code, "message": sentence}` (no key: 503 `no_key`; too many questions: 429 `rate_limited` with `Retry-After`).
  - Lines starting with `:` are keep-alive comments; skip them.

Limits: question 2,000 characters, `screen` 12,000 characters, the last 12 earlier turns (each cut to 4,000 characters), 64 KB per request, 20 questions per visitor per 10 minutes (kept in memory, so per serverless instance). Each model call is capped at 8,000 output tokens, with at most 4 query rounds and 150 seconds per answer.

The portal calls this backend same-origin through its `/api` rewrite (Vercel passes the visitor's address in `X-Real-IP`, which the rate limit uses). CORS allows the portal at `https://atlpartners-agent.vercel.app` and `https://atlpartners-desk.vercel.app`, the old address `https://syedr64.github.io`, `http://localhost:8790` and `http://127.0.0.1:8790`; `POST /chat` from any other origin is refused.

## Environment variables

| Name | Default | |
|---|---|---|
| `ANTHROPIC_API_KEY` | (unset) | **Secret.** Without it `/health` says `"llm": false` and `/chat` answers 503. |
| `ATL_MODEL` | `claude-opus-5-5` | The Claude model. |
| `ATL_EFFORT` | `medium` | Optional: `low`, `medium`, `high`, `xhigh` or `max`. |
| `RL_PER_10MIN` | `20` | Optional: questions per visitor per 10 minutes. |

## Run locally

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt   # Python 3.10 or newer
.venv/bin/python -m pytest -q                                            # no key or network needed: Claude is mocked
export ANTHROPIC_API_KEY=...                                             # optional; without it /chat answers 503
.venv/bin/uvicorn app:app --port 8787
curl localhost:8787/health
curl -N localhost:8787/chat -H 'Origin: http://localhost:8790' -H 'Content-Type: application/json' \
  -d '{"question":"Which airports should SkyMark pursue first?","context":{"view":"skymark","screen":""}}'
```

Serve the portal on port 8790 (for example `python3 -m http.server 8790` from the repository root) so the browser's origin is allowed.

## Deploy on Vercel

1. Vercel dashboard → **Add New → Project** → import the `ATLPartners_Intelligence_Portal` GitHub repository.
2. **Root Directory**: `backend`. Framework preset: **FastAPI** (or **Other**; either way Vercel finds the FastAPI `app` in `app.py` and installs `requirements.txt`). Leave the build and output settings empty.
3. **Environment Variables**: add `ANTHROPIC_API_KEY` (Production and Preview); add `ATL_MODEL` only to change the model.
4. **Deploy**. Then check `https://<project>.vercel.app/health` shows `"llm": true`.
5. Give the portal's Ask widget that address as its backend URL.

`vercel.json` gives the function 300 seconds and leaves the tests out of the bundle. Its `ignoreCommand` skips a build when nothing under `backend/` changed, so portal-only commits do not redeploy the backend. Changing an environment variable needs a redeploy (Deployments → ⋯ → Redeploy).

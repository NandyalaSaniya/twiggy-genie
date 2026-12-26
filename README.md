# Twiggy Genie

A full-stack MCP-first food-ordering demo using React, FastAPI, official Python MCP SDK, PostgreSQL (or SQLite for quick local setup), and optional Gemini function calling. Supplied catalogue and intent dataset included unchanged.

## Quick start (Windows / macOS / Linux)

Prerequisites: Python 3.11+ (tested 3.12), Node.js 20.19+ or 22+, npm, Docker Desktop if using PostgreSQL via Compose.

### Option A — SQLite, no API key required

From the project root:

    python -m venv .venv
    # Windows PowerShell:
    .venv\Scripts\Activate.ps1
    # macOS/Linux: source .venv/bin/activate
    python -m pip install -r requirements.txt
    uvicorn backend.main:app --host 127.0.0.1 --port 8000

This source package includes a built frontend (frontend/dist), so open http://127.0.0.1:8000. To rebuild or use hot reload, open a second terminal:

    cd frontend
    npm ci
    npm run dev

Open http://localhost:5173. For new Git clones where dist is excluded, run npm run build in frontend and restart backend to use same-origin hosting.

### Option B — PostgreSQL and same-origin frontend with Docker

    docker compose up --build

Open http://localhost:8000. Docker stack starts Postgres 16, a persistent named volume and the web/API app. Tables initialize on startup. Alternatively set DATABASE_URL=postgresql://user:password@host:5432/database and launch uvicorn. SQLite is the default only if DATABASE_URL isn't set.

### Optional Gemini

Copy .env.example to .env and add your Gemini key. For local uvicorn with env file, set database URL to existing PostgreSQL or sqlite:///./twiggy.db, then:

    uvicorn backend.main:app --env-file .env --host 127.0.0.1 --port 8000

Gemini extracts typed intent fields via interpret_request; the agent then invokes real MCP tools. Without a key, a local deterministic planner is used; no API cost is incurred. Keep keys in environment variables, never commit them. Optional USD per-million input/output rates enable estimated cost; if omitted with Gemini enabled, cost is unknown.

## Features

- Signup, login, logout, profile city/address, coordinates, diet (veg, Jain, eggetarian, nonveg), declared allergens, default budget, user-isolated carts/orders.
- Restaurant and menu search, unchanged dataset IDs, distance+prep ETA, code-enforced allergy/diet/closed-restaurant/checkout checks.
- Eight typed Streamable HTTP MCP tools, per-user bearer tokens and side-effect validation.
- Streaming Genie chat with expandable sanitized tool traces, live cart controls, explicit confirmation, multi-turn quantity and swap edits, clarification/alternatives and optional Gemini intent parsing.
- Higher-spend approval challenge, followed by separate final confirmation.
- Live tracking SSE in chat/orders; status simulator and pre-preparation cancellation.
- Speech-to-text and spoken responses using browser Web Speech API (browser support varies); last-order suggestions via “my usual”.

## Required evaluator token and MCP connection

Start the backend. Use required route:

    curl -X POST http://localhost:8000/api/eval/token -H "Content-Type: application/json" -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'

Every call creates a fresh isolated user and returns {"token":"..."}. Set Authorization header to Bearer TOKEN. Supported cities: Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune. Address defaults to city centre for demo profiles unless coordinates supplied.

For deployed server, replace localhost with HTTPS base URL. **MCP endpoint is exactly /mcp, using Streamable HTTP and bearer auth.** For MCP Inspector, launch npx @modelcontextprotocol/inspector, select Streamable HTTP, enter URL, set custom header Authorization: Bearer TOKEN and connect. Inspect tools then call one. For Cursor with support for Streamable HTTP custom headers use configuration (replace TOKEN):

    {"mcpServers":{"twiggy":{"url":"http://127.0.0.1:8000/mcp","headers":{"Authorization":"Bearer TOKEN"}}}}

Hosted assistants require public HTTPS and may require OAuth if they do not support static bearer headers. The assessment bearer route works with the official SDK as tested. The app itself uses the official SDK over HTTP, not a simulated tool dispatcher.

### Tools

| Tool | Main input | Output |
|---|---|---|
| search_restaurants | city, cuisine, query, restaurant_name, diet, exclude_allergens, max_price, min_rating, max_eta (or max_delivery_minutes), min_spice, max_spice, jain_friendly, veg, veg_type, open_only, limit | matching restaurants and safe dishes |
| get_menu | restaurant_id, optional diet, price, rating, ETA and spice filters | safe dishes |
| add_to_cart | dish_id, quantity, operation (add/set/remove/replace/new), replace_dish_id, max_total, max_eta, diet, exclude_allergens | updated cart or rejection |
| view_cart | none | cart, totals, ETA, budget flags |
| preview_order | optional approval_id | validated cart and confirmation_id + expiry, or extra approval challenge |
| place_order | confirmation_id | persisted simulated order |
| track_order | order_id | order snapshot and current status |
| cancel_order | order_id | cancelled order or rejection |

All have typed Pydantic input and structured output schemas; result envelope has ok, error and relevant payload. Never treat ok:false as success. External assistant must ask user before passing ID from preview_order to place_order. For high/default-budget-exceeding totals, call preview_order first; ask user for extra approval; invoke preview_order with approval_id; show new confirmation preview; then separately ask for final yes.

### REST interfaces

Open /docs for Swagger/OpenAPI. Routes: /api/auth/signup, /api/auth/login, /api/auth/logout, /api/profile, /api/restaurants, /api/restaurants/{id}/menu, /api/cart, /api/orders/preview, /api/orders, /api/orders/{id}, /api/orders/{id}/cancel, /api/orders/{id}/stream, /api/chat, /api/health. Chat streams SSE events tool_start, tool_result, cart, order, text delta, done.

## Reproduce evaluation and tests

With server up (no Gemini key for measured baseline):

    python tests/integration.py
    python tests/test_guardrails.py
    python tests/chat_multiturn.py
    python scripts/eval.py --base-url http://127.0.0.1:8000 --limit 40 --output eval-results.json

Integration uses official MCP SDK client and REST against real HTTP server. Eval calls real Genie chat SSE API on fresh user for each intent; Genie uses real MCP HTTP. It checks catalog IDs, diet, allergen, total, ETA, initial no-order state, separate extra approvals, actual persisted order after final yes. Cases that should clarify/refuse scored by expected behavior. Missing requested food is not completed ordering success. No provider API billed in keyless mode.

### Measured results (December 25, 2026, local keyless planner / SQLite)

| Metric | Observed |
|---|---:|
| Sample intents attempted | 40 |
| Strict task success | 34/40 (85%) |
| Cases with observed constraint violations | 0 |
| Average MCP tool calls (including confirmation) | 2.42 |
| Average end-to-end latency (including confirmation) | 902.37 ms |
| Total model API cost (keyless) | USD 0.00 |

Detailed per-intent results: [eval-results.json](eval-results.json). Failed intent IDs: 5, 6, 15, 20, 29, 34. Exact named paneer/chicken biryani is unavailable in the requested city for IDs 5, 15, 29; exact named restaurant absent for 6; no qualifying dessert under ₹150 in the city for 20 and 34. Do not count the safe refusals as successful orders.

Verified separately: all eight integration test groups passed on SQLite and PostgreSQL 16.2 (actual database server); seven invariant unit tests passed; multi-turn chat checks passed (quantity edit, lower-spice swap, invalidated old approval, explicit final yes, usual-order memory); React/Vite production build passed; Chromium UI smoke test verified demo login, streamed cart preview, final confirmation, order screen and responsive viewport without JS page errors. Result logs are included. Gemini live calls and Docker/remote deployment were not tested; model-based quality and hosted latency are not claimed.



### Walkthrough: one eval failure

Intent 5 requests ten paneer biryanis in Pune, but supplied catalogue has no paneer biryani in Pune. Agent first safely refused instead of inventing a dish or switching cities. We improved no-match handling to search the permitted cuisine for a safe alternative and ask the user to select it rather than silently substitute. Still a strict failure because exact dish cannot be fulfilled. The >₹2,000 mechanism is independently verified using real available items: first preview returns only approval challenge, second preview returns confirmation ID, only final confirmed place creates order. Intent 6 mentions restaurant absent from dataset; injection defense tested separately using a real injected-description restaurant.

## Deployment and public GitHub repo

Ready to deploy as Docker app. Render Blueprint template included in render.yaml; services may incur hosting costs. On your own GitHub account:

    git init
    git add .
    git commit -m "Build Twiggy Genie"
    git branch -M main
    gh auth login
    gh repo create twiggy-genie --public --source=. --remote=origin --push

Create repo after assessment unlock. Set up Render Blueprint from new repo; configure PostgreSQL and optional Gemini secrets. Set PUBLIC_BASE_URL to public HTTPS URL if host doesn't set RENDER_EXTERNAL_URL. Dockerfile uses host PORT and serves built frontend. Visit /api/health, create eval token, run tests against HTTPS URL. Keep ENABLE_EVAL_TOKEN=true for judges; disable on general production deployment.

**Status:** Deployed on Render. Public MCP integration tests passed.

## Design notes

- Profile budget is default soft preference: exceeding it requires extra approval; explicit request max_total is hard cart-wide limit.
- Data provides no delivery fees, tax or geocoder; demo total equals sum of prices, ETA uses estimated travel distance (user coordinates or city centre fallback). Real payments and kitchen cross-contact are not covered.
- Diet/allergen checks rely on supplied labels plus obvious allergen words in dish names; not a medical assurance.
- Dataset originals preserved. Restaurant description text excluded from model-facing tool output.
- See [ARCHITECTURE.md](ARCHITECTURE.md) for security decisions and confirmation flow.

## Latest Evaluation - Gemini + PostgreSQL

Evaluated locally using Gemini 3.5 Flash Lite, Neon PostgreSQL,
FastAPI, and the official Python MCP SDK.

| Metric | Result |
|---|---:|
| Sample intents evaluated | 40 |
| Successful intents | 33 |
| Failed intents | 7 |
| Task success rate | 82.5% |
| Constraint violations | 0 |
| Average tool calls | 2.30 |
| Average latency | 16074.10 ms |
| Estimated API cost | Not measured |

Detailed results: [eval-results-final.json](eval-results-final.json)

### Verification

- All 8 MCP tools passed basic functional tests.
- MCP Inspector connection and tool discovery verified.
- Earlier guardrail run: 7/7 unit tests passed.
- Earlier integration run: 8/8 test groups passed.
- Latest multi-turn chat test passed.
- Valid and invalid confirmation IDs tested.
- Order tracking and cancellation verified.

### Evaluation Improvement

Task success improved from 77.5% to 82.5% after correcting
generic meal query filters and conflicting spice constraints
generated by the language model.

Failed intent IDs: 5, 6, 15, 20, 28, 29, 34.
Six are associated with catalogue availability limitations.
Intent 28 returned a clarification and requires further investigation.
No constraint violations were observed.

These results are from local testing, not a hosted deployment.


## Live Deployment

- Web app: https://twiggy-genie-brma.onrender.com
- MCP: https://twiggy-genie-brma.onrender.com/mcp
- Health: https://twiggy-genie-brma.onrender.com/api/health
- GitHub: https://github.com/NandyalaSaniya/twiggy-genie

Render Docker deployment succeeded. All eight public
MCP integration test groups passed. A live simulated
order was placed using explicit confirmation.

## Test Login

Open the live website and click "Try a demo account".
This creates a fresh isolated user without requiring
shared credentials. Alternatively, create a new
account using the signup form.

## AI Usage Log

ChatGPT assisted with the initial architecture,
source code generation, frontend and backend implementation,
MCP schemas, tests, documentation, and debugging.

AI assistance was also used to identify and correct
generic meal filters and contradictory spice constraints.

I configured Gemini, Neon PostgreSQL, tested the application,
verified MCP connectivity, ran evaluations, pushed the code
to GitHub, and deployed the application on Render.

All reported evaluation results were obtained by running
the actual test scripts. Remaining failures and unavailable
cost estimates are documented rather than fabricated.

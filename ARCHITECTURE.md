# Twiggy Genie — architecture

## Request paths

    Genie React web app -- bearer + SSE --> FastAPI chat
        --> bounded planner / optional Gemini function call
        --> real official MCP HTTP client
                                      |
    External MCP clients -- bearer --> /mcp (official Python MCP SDK)
                                      |
                          Commerce invariants
                            /       |        \
                     JSON catalog  User DB   Order simulator
                  (original IDs)   Postgres  --> SSE to UI

The API exposes REST commerce operations and MCP tools as adapters over the **same** commerce implementation. Genie does not call commerce functions for mutations; it initializes a remote SDK client and executes MCP tools through /mcp on each turn. The server uses stateless Streamable HTTP JSON responses so independent workers do not need MCP session affinity; every request supplies bearer authentication.

## Data model

- Immutable catalogue: 120 restaurants and 3,000 dishes loaded from the original dataset at startup and indexed by stable IDs; city and restaurant joins are held in memory. CSV and JSON originals remain unchanged.
- users(id, email unique, password_hash, state) stores identity plus the per-user commerce aggregate (profile, cart keyed by dish ID, constraint snapshot, revision, pending challenge/confirmation, order snapshots and chat approval). One aggregate per user minimizes partial writes; future scaling could normalize user profile, cart, order, and line items into separate tables.
- tokens(digest primary key, user_id foreign key, expires) stores only SHA-256 token digests; random high-entropy opaque secrets expire after seven days. Logout revokes the presented token. Passwords use random salt and scrypt.
- Each mutation locks the user row with PostgreSQL SELECT ... FOR UPDATE (SQLite local development uses BEGIN IMMEDIATE). Checkout validates and consumes the confirmation atomically with order creation. A replay cannot create another order.
- User ID comes from the verified token, never from a client tool argument.

## Safety mechanics

1. Search and menus apply profile diet/allergens plus narrower request constraints. An allow-list of structured restaurant fields means injected descriptions never enter the model context/tool output. Dish-name obvious allergen indicators supplement declared labels; this does not verify unlisted ingredients or kitchen cross-contact.
2. Every mutation, preview and place validates diet, explicit allergens, city, restaurant openness, quantity and persisted explicit max_total/max_eta. The profile budget is soft with extra approval; exceeding an explicit max_total is blocked outright.
3. ETA = preparation + ceil(haversine distance × road factor 1.25 / 28 km/h × 60) + 3 min dispatch. User coordinates are optional; default city centre is not a geocoded address. Multi-item ETA is maximum item estimate, assuming parallel prep. No delivery fee/tax is in the dataset: demo total equals subtotal.
4. Cart/profile changes bump revision and invalidate previous challenges/confirmations. Preview generates random 256-bit confirmation ID with five-minute expiry. Over ₹2,000 or above profile budget, preview initially returns separate random approval_id. Client asks for extra approval, calls preview again with challenge, presents updated total and separately asks for final yes. ID is scoped to the user, revision, expiry and consumed on place.
5. External MCP clients must show the preview and obtain user consent; the server cannot independently verify a human typed yes in an unrelated client. It guarantees preview and challenge mechanics, not client-side human attestation. In Genie only an explicit confirmation turn submits the server-held ID; unrelated turns clear pending approvals. UI traces redact IDs.
6. Order snapshots freeze totals and address. Status computed from persisted creation time: PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED. Clock step defaults to 12 seconds, cancellation allowed only before PREPARING. SSE emits state on change, avoiding restart-sensitive timers.

## Agent decision policy

The local planner supports English food requests, exact dishes/cuisines, explicit time, spend, spice, diet, quantity and allergen clauses. Optional Gemini function-calling extracts **intent only** into restricted parameters; it cannot invoke a write tool or approve. Deterministic extraction overrides model suggestions where explicit constraints are recognized. Filters are sent to MCP, results ranked by rating/price/ETA, menu checked again before add/preview. Unambiguous edits use set quantity, remove or atomic replacement. Missing cart or ambiguous preferences trigger a question. Unavailable exact items yield an alternative suggestion without automatic substitution. “Usual” references last order via track_order and revalidates before preview; multi-item usual asks which item.

The planner favors asking over inventing unavailable food. Gemini is optional; no secret is required for local deterministic/evaluation runs. Multi-turn state is durable via cart and pending IDs; broader language understanding depends on model. No real payment or ordering happens.

## Failure modes and production next steps

- Dataset coverage is uneven; some intents specify unavailable restaurants or dishes. Safe refusal is not counted as completed order under strict eval scoring.
- Deploy HTTPS; set PUBLIC_BASE_URL if not provided by host, disable ENABLE_EVAL_TOKEN after the contest, configure CORS/origin allow-list for a separate UI, add rate limiting, secret rotation, audit logs and monitoring. The contest bearer token contract is distinct from OAuth for hosted consumer assistants.
- The model is optimized for a small catalogue; future add indexed relational catalog/cart-line tables, geographic serviceability, audited profile changes and idempotency keys. No guarantee of clinical allergen safety beyond declared data.
- Frontend sessionStorage holds the demo bearer to survive refresh; use HttpOnly first-party auth sessions and CSRF defenses in production.

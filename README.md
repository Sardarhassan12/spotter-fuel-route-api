# Spotter fuel route API

A Django REST API that takes a start and finish inside the contiguous United States and
returns the driving route, the cheapest set of fuel stops for a vehicle with a 500-mile
range at 10 mpg, and what the fuel costs. Prices come from the supplied OPIS price file;
the route comes from **one** call to a free routing API.

```http
POST /api/v1/fuel-plans
{"start": "Chicago, IL", "finish": "Los Angeles, CA"}
```

```text
2,028.7 mi · 5 stops · $634.46 total fuel ($486.94 bought at stops) · 1 routing call · ~0.4-1.5 s cold, ~7 ms cached
```

## Contents

- [Quick start](#quick-start) (Linux, macOS, Windows)
- [API](#api)
- [How it works](#how-it-works)
- [Design decisions](#design-decisions)
- [Known data limits: the West Coast and the Canadian border](#known-data-limits-the-west-coast-and-the-canadian-border)
- [Security and privacy](#security-and-privacy)
- [Testing and quality gates](#testing-and-quality-gates)
- [Production next steps](#production-next-steps)
- [Data licensing](#data-licensing)

## Quick start

Requires [uv](https://docs.astral.sh/uv/) (it installs Python 3.13 for you). No API key is
needed to run: without one the app routes through the public OSRM demo server and says so
in every response (`warnings: ["provider_fallback_osrm"]`).

**Linux / macOS**

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh     # once
uv sync
uv run python manage.py migrate
uv run python manage.py load_gazetteer               # Census places, ~20 s, once
uv run python manage.py import_stations              # the OPIS CSV in data/raw/, ~2 s
uv run python manage.py runserver
```

**Windows (PowerShell)**

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"   # once
uv sync
uv run python manage.py migrate
uv run python manage.py load_gazetteer
uv run python manage.py import_stations
uv run python manage.py runserver
```

Then `curl http://127.0.0.1:8000/readyz` should report about 6,600 stations, and the
Postman collection in [`docs/postman/`](docs/postman) runs the whole demo (import the
collection and the `Spotter local` environment, then run the folders in order).

Configuration is environment-driven; [`.env.example`](.env.example) documents every
variable with a safe local default. Copy it to `.env` to change anything.

### Database: SQLite by default, PostgreSQL optional

- **Quick setup: SQLite.** Nothing to install. The database is `db.sqlite3` in the project
  root, and the quick-start commands above create and fill it.
- **PostgreSQL or another database:** copy [`.env.example`](.env.example) to `.env` and set
  `DATABASE_URL` there, for example
  `DATABASE_URL=postgres://user:password@localhost:5432/spotter`. Settings read it in
  [`config/settings/base.py`](config/settings/base.py) with `env.db("DATABASE_URL")`.
- PostgreSQL also needs a driver, which is not a project dependency:
  `uv add "psycopg[binary]"` records it in `pyproject.toml`.
- Then run `migrate`, `load_gazetteer` and `import_stations` exactly as above.

### Fuel-price CSV

- The fuel-price file Spotter supplied is included at `data/raw/fuel-prices-for-be-assessment.csv`.
- `uv run python manage.py import_stations` loads that file into the database by default.
  To load a different file, pass its path:
  `uv run python manage.py import_stations path/to/file.csv`.
- The tests use the small `data/sample/stations_sample.csv`, not the full file.

### Routing provider: OpenRouteService or OSRM

| `ORS_API_KEY` | Provider used | Notes |
|---|---|---|
| set | [OpenRouteService](https://openrouteservice.org) (`driving-car`) | Free key at [account.heigit.org](https://account.heigit.org); 2,000 requests/day, 40/min. The app keeps its own budget (35/min, 1,900/day) so it answers 429/503 before ORS does. |
| empty | [OSRM public demo](https://router.project-osrm.org) | Zero setup for reviewers. Fine for a demo, not for production traffic; flagged with `provider_fallback_osrm`. |

Both sit behind one `RoutingProvider` port (`providers/ports.py`), so the planner never
knows which vendor answered. `ROUTING_PROVIDER=ors|osrm` forces one.

## API

| Method and path | Purpose |
|---|---|
| `POST /api/v1/fuel-plans` | Plan a trip. Body: `start`, `finish` (each `"City, ST"`, a bare city name or `{"lat", "lng"}`) and optional `options.start_fuel_miles` (0 to 500, default a full tank), `options.corridor_miles` (1 to 10, default 2) and `options.strict` (default `false`; `true` answers 422 at a coverage gap instead of estimating a stop). |
| `GET /api/v1/fuel-plans/{plan_id}` | Fetch a recently computed plan (24 h cache). |
| `GET /maps/{token}` | The route and stops on a Leaflet map. The plan response links to it as `map_url`. |
| `GET`/`HEAD /healthz`, `/readyz` | Liveness; readiness (503 until stations are imported). |

Locations accept `"Chicago, IL"`, `"Chicago IL"`, `"Chicago, Illinois"`,
`"Chicago, IL 60601"`, `"Chicago, IL, USA"`, coordinates, or a bare `"Chicago"`. A bare
name is taken when one state clearly owns it: the only match, or an incorporated city with
at least 3x the land area of the next state's (the Census Gazetteer has no population).
The response then sets `start.state_assumed` and warns `start_state_assumed`. Closer
calls (`"Springfield"`, `"Kansas City"`) return `ambiguous_location` with `"City, ST"`
candidates. A ZIP code on its own is not supported and says so.

**Response (abridged, Dallas to Atlanta)**

```jsonc
{
  "plan_id": "fp_4cf27c3bca44e721366455f4",
  "start": {"label": "Dallas, TX", "state_assumed": false},
  "route": {
    "distance_miles": 778.5, "duration_hours": 14.07,
    "geometry": {"type": "LineString", "coordinates": [[-96.77, 32.79], "..."]},
    "polyline": "}jcgE~ksmQ...", "bbox": [-96.77, 32.27, -84.42, 33.78],
    "outside_usa_miles": 0.0, "via_points": []
  },
  "fuel_stops": [{
    "sequence": 1, "kind": "listed",
    "station": {"opis_id": 64558, "name": "MR FUEL #1203", "address": "I-20, EXIT 129",
                "city": "Meridian", "state": "MS"},
    "mile_marker": 492.6, "distance_from_route_miles": 1.5,
    "price_per_gallon": "2.812", "gallons": "29.100", "cost": "81.84",
    "alternatives": [{"name": "TA MERIDIAN TRAVEL CENTER", "price_per_gallon": "2.912"}]
  }],
  "coverage_gaps": [],
  "totals": {
    "total_fuel_cost_usd": "222.40",       // every gallon the trip burns (the brief's total)
    "purchased_fuel_cost_usd": "81.84",    // what you pay at the stops
    "start_tank": {"gallons": "50.000", "price_per_gallon": "2.864",
                   "price_basis": "origin_station", "value_usd": "143.20"},
    "end_tank": {"gallons": "0.940", "price_per_gallon": "2.812", "value_usd": "2.64"},
    "gallons_used": "78.160", "gallons_purchased": "29.100", "stops": 1,
    "estimated_fuel_cost_usd": "0.00", "includes_estimates": false
  },
  "map_url": "/maps/.eJxFzUEK...",
  "warnings": ["provider_fallback_osrm"],
  "meta": {"provider": "osrm", "routing_api_calls": 1, "cache_hit": false,
           "timings_ms": {"geocode": 2.8, "route": 196.2, "corridor": 4.8, "optimize": 21.1}}
}
```

Money is a decimal string, never a float. Each stop is rounded to the cent and
`purchased_fuel_cost_usd` is their sum; `total_fuel_cost_usd` is exactly
`start_tank.value_usd + purchased_fuel_cost_usd - end_tank.value_usd`, so the numbers add up.

**How the total is priced.** 1,000 miles at 10 mpg burns 100 gallons whoever paid for
them, so the headline prices all of it. The starting tank (full unless
`start_fuel_miles` says otherwise) is valued at the cheapest station within 25 route miles
of the start, as if you had filled up there (`price_basis: origin_station`); failing
that at the first stop's price, then the corridor median, then the file's median. Fuel left
at the finish is the last fuel bought, so it is credited at the last stop's price.
Responses are gzipped for clients that send `Accept-Encoding: gzip`.

**Errors** are [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457) `application/problem+json`
with a stable `code` and the `request_id` that appears in the logs:

| Status | `code` | When |
|---|---|---|
| 400 | `invalid_json` | Not a JSON object, or NaN/Infinity |
| 413 / 415 | `body_too_large` / `unsupported_media_type` | Over 16 KB; not JSON |
| 422 | `validation_error` | Unknown field, bool or string where a number belongs, option out of range |
| 422 | `location_not_found`, `ambiguous_location`, `location_outside_usa` | Cannot place the start or finish (ambiguous answers list up to 5 candidates) |
| 422 | `no_feasible_plan` | Only with `options.strict: true`: the price file has no reachable station across some stretch; lists every gap, the route, a map link and the warnings |
| 422 | `route_leaves_usa` | The route still runs more than 10 miles through Canada or Mexico after one detour through a US waypoint |
| 422 | `insufficient_start_fuel` | The starting fuel cannot reach the first station; names it |
| 422 | `no_route`, `no_road_near_location`, `route_too_long` | The router cannot route it |
| 401 | `invalid_api_key` | Only when `API_KEYS` is configured |
| 404 | `plan_not_found` | Unknown or expired `plan_id` |
| 429 | `rate_limited` | Per-client rate limit (30/min by default) |
| 502 / 503 | `routing_bad_response`, `routing_unavailable`, `upstream_budget_exhausted`, `data_not_loaded` | Upstream trouble or no prices loaded; `Retry-After` where it helps |

## How it works

```mermaid
flowchart LR
  R[POST /fuel-plans] --> V[Strict serializer]
  V --> G[Geocode offline<br/>Census Gazetteer in SQLite]
  G --> C{Route cache}
  C -- miss --> P[RoutingProvider<br/>ORS or OSRM: 1 call,<br/>2 if it left the US]
  C -- hit --> K
  P --> K[Corridor search<br/>KD-tree over stations]
  K --> O[Safe DP optimiser<br/>1-mile fuel grid]
  O --> B[Presenter: Decimal totals,<br/>signed map link]
```

1. **Import, once, offline.** `import_stations` reads the CSV, rejects bad rows with a
   reason, merges duplicates and gives every station a position from the Census
   Gazetteer (8,151 rows = 7,505 loaded + 26 merged + 620 rejected, mostly Canadian;
   6,621 positioned US stations). Cities the Gazetteer cannot place were resolved once
   with Nominatim and the answers are committed in `data/reference/nominatim_cache.json`,
   so no request ever geocodes a station at run time.
2. **Geocode the request offline** against the same Gazetteer table, then check the point
   against the Census 1:5M contiguous-US outline (Toronto, Tijuana, lakes, the ocean,
   Alaska and Hawaii are rejected; Key West and Point Roberts are accepted).
3. **Route with one call.** The route is simplified (about 2,600 points coast to coast)
   and cached by rounded endpoints, behind a single-flight lock and an upstream call
   budget. A repeat or a different option on the same trip makes zero calls. If the route
   spends more than 10 miles in Canada or Mexico (OSRM has no border avoidance), a second
   call routes through a US waypoint (`engine/border.py`); that is the only case with two.
4. **Find stations near the route** with a KD-tree on unit vectors. Each station is
   accepted within `corridor_miles` plus its own position uncertainty and gets a mile
   marker and a detour estimate. A station the route passes twice is two candidates.
5. **Optimise** with a dynamic program over a 1-mile fuel grid (`engine/optimizer.py`).
   Where a stretch has no reachable listed station, stand-in stops priced far above any
   real price are added inside the gap, so the plan buys only the shortfall there.
6. **Present**: Decimal money, per-stop alternatives, a GeoJSON line and an encoded
   polyline, and a signed `map_url`.

### Code layout

The code is split by responsibility, with dependencies pointing inwards:

```text
engine/      Pure algorithms: geometry, US outline, corridor search, optimiser.
             No Django, no I/O; fully unit and property tested.
providers/   Routing adapters (ORS, OSRM) behind the RoutingProvider port. HTTP only.
apps/stations/  Data: normalised schema, CSV and Gazetteer importers, the station index.
apps/planner/   The use case: services.plan_trip() orchestrates; api/ is the DRF layer;
                presenters.py owns the response shape; views.py serves the map.
common/      Request ids, JSON logging, stage timers, health checks.
config/      Settings split into base / dev / test / prod, all from the environment.
```

The database is SQLite, normalised to BCNF ([ERD](docs/db/erd.md)): `state`, `place` (Gazetteer), `locality`,
`station`, `price_observation`, `import_batch` and `rejected_row`. Invariants live in the
database as `CHECK` and partial `UNIQUE` constraints (price bounds, one current batch,
reconciled row counts), not only in Python.

## Design decisions

**A DP instead of the textbook greedy.** The classic "buy just enough to reach the next
cheaper station" rule is optimal only if stations sit exactly on the route. The price file
has no coordinates, so stations are placed at their city, which can be miles from the
real pump. Greedy ends every leg with an empty tank, and in simulation with realistic
position error it ran dry on 71 to 99% of long trips. The DP budgets each leg's distance
plus the detour and a position margin at both ends, so a plan never relies on luck. That
costs 2 to 6% over the optimistic figure and runs in 3 to 120 ms. Greedy is kept as a
test oracle, and property tests check the DP against an exact LP solved with SciPy.

**Offline geocoding.** Geocoding thousands of station cities per request would break the
"fast, few API calls" requirement and the free tiers' terms. Positions are computed once
at import from public Census data, with a recorded confidence; low-confidence cities are
never offered as stops.

**One routing call, cached.** Endpoints are rounded to 2 decimals (about 1 km) for the cache
key, so near-identical requests share a route. Plan ids are an HMAC of the resolved
request, the price batch and the algorithm version, so a re-import never serves old prices.

**Best effort, labelled.** When a stretch has no reachable listed station, the plan still
comes back: the shortfall is bought at an `"kind": "estimated"` stop priced like the
nearest listed station, the stretch is listed in `coverage_gaps` and drawn on the map,
`totals.includes_estimates` is true and the warnings say `coverage_gaps_estimated`. It
never widens the corridor to pretend a pump 25 miles away is on the road. Clients that
would rather fail get the old 422 with `options.strict: true`.

**One headline cost.** `total_fuel_cost_usd` prices every gallon burned, so Chicago to
Denver (1,003 miles, about 100 gallons) shows $301.68 rather than the $149.64 bought at
the two stops; `purchased_fuel_cost_usd` keeps the pump spend for a driver who set off
with a full tank.

**Assumptions** (also returned in every response): 500-mile range, 10 mpg, a full tank at
the start unless `start_fuel_miles` says otherwise, no reserve, the file's lowest price per
station, and unknown fuel type and price date because the file has neither.

## Known data limits: the West Coast and the Canadian border

The price file has only **8 stations in California**, all in the Imperial and Coachella
valleys; the nearest to Los Angeles is 123 miles away. So:

- Los Angeles to Seattle has an 877-mile stretch with no listed station. The plan buys
  38.1 gallons at one estimated stop near mile 475 and fills up for real at Halsey, OR,
  with the gap and the estimate flagged; `options.strict: true` returns
  `422 no_feasible_plan` instead.
- San Francisco to Los Angeles (381 miles) needs no stop at all.
- Chicago to Los Angeles works on listed stations only: the last stop is in Moapa, NV.

OSRM has no border avoidance, so Detroit to Buffalo, and any route that follows it, is
first routed through Ontario. The planner spots more than 10 miles in Canada or Mexico
(Natural Earth outlines, so bridges over US water do not count) and routes once more
through a US waypoint south of Lake Erie: `meta.routing_api_calls: 2`, the waypoint in
`route.via_points` and a `route_rerouted_inside_usa` warning.

## Security and privacy

Mapped to the OWASP API Security Top 10 (2023). The threat model is an anonymous client
spending our routing quota and rendering a map page; there are no accounts or stored
user data.

- **Resource consumption (API4/API6):** per-client throttle with `NUM_PROXIES` set from
  `TRUSTED_PROXY_COUNT` (DRF's default trusts any `X-Forwarded-For`, which lets a client
  dodge the limit); a global upstream budget; 16 KB body cap; 200-character strings;
  connect and read timeouts; bounded cache sizes.
- **Input (API3/API8):** strict serializers reject unknown fields, booleans and strings
  as numbers, NaN, control characters and coordinates outside the US outline. User input is
  never echoed back or logged raw.
- **Object access (API1):** plan ids are 96-bit HMACs and map links are signed and expire
  after 7 days, so neither can be enumerated or forged. An optional `X-API-Key`
  (`API_KEYS`, constant-time compare) closes the demo.
- **Compression:** JSON is gzipped. BREACH needs a secret reflected next to attacker
  input in one compressed body; there are no cookies, sessions or CSRF tokens here.
- **Map page:** a nonce-based CSP, `textContent` for every station string (Leaflet popups
  would otherwise render markup), `Referrer-Policy`, `X-Content-Type-Options`, no inline
  handlers; Leaflet 1.9.4 is vendored rather than loaded from a CDN.
- **SSRF (API7) and misconfiguration (API8):** outbound URLs come only from settings;
  prod settings refuse to start without a real secret, force HTTPS and HSTS, and refuse
  an in-memory cache with more than one worker.
- **Privacy:** coordinates are rounded to about 1 km before they reach cache keys, tokens
  or logs, map URLs are kept out of access logs, and nothing is stored per user. The
  service is US-only and does not target EU or UK users, so GDPR does not apply as
  scoped; the minimal handling above is consistent with CCPA/CPRA.

## Testing and quality gates

```bash
uv run pytest --cov            # unit, property, database, adapter, integration, adversarial
uv run ruff check . && uv run ruff format --check .
uv run mypy .                  # strict
```

- **Unit:** geometry, corridor search, optimiser cases, CSV parsing and name keys.
- **Property (Hypothesis):** greedy equals the exact LP; the DP is never cheaper than
  the LP and within grid error of it; DP plans never run dry when stations move within
  their margins.
- **Database:** every constraint rejects a bad row; imports are atomic and idempotent.
- **Adapters:** ORS and OSRM parsing and error mapping with `respx`; no network in tests.
- **Integration:** the HTTP contract end to end with a fake provider, including caching,
  throttling, budgets and every error code.
- **Adversarial** (`pytest -m adversarial`): one named test per failure mode found while
  break-testing the design (see `tests/adversarial/`).

CI (`.github/workflows/ci.yml`) runs lint, strict typing, tests with a coverage floor,
`bandit`, `pip-audit` and `manage.py check --deploy` on every push and pull request.

## Production next steps

- **Redis** for the cache (`CACHE_URL=redis://...`): shares the throttle, the upstream
  budget and the single-flight lock across gunicorn workers (`uv sync --extra server`).
- **PostgreSQL + PostGIS** for the station index once data outgrows a file, and a
  container image (multi-stage uv build, non-root gunicorn).
- **Better station positions:** geocode each address (or use OPIS's own coordinates),
  which would shrink the safety margins and cut cost by a few percent.
- **More price data** on the West Coast, and a dated, typed feed (diesel vs gasoline).
- **Per-client API keys** with quotas, hashed at rest; OpenAPI docs; metrics and tracing on
  the stage timers that already exist.

## Data licensing

- `data/raw/fuel-prices-for-be-assessment.csv` is OPIS price data supplied by Spotter for
  this assessment. It is included in this repository so the project runs out of the box.
- Census Gazetteer files and the 1:5M cartographic boundary are US government works in the
  public domain. The Canada and Mexico outline (`neighbours_50m.geojson`) is cut from
  Natural Earth 1:50M admin-0 countries, also public domain.
- Route geometry is © OpenStreetMap contributors (ODbL), via OpenRouteService or OSRM; map
  tiles come from tile.openstreetmap.org under its usage policy, with attribution on the
  page. Nominatim answers in the cache are likewise ODbL.
- Leaflet 1.9.4 is BSD-2-Clause; its licence ships next to the vendored files.

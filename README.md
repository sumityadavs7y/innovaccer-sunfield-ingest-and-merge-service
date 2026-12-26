# Sunfield ingest-and-merge service

Loads synthetic member and claims exports into tenant-scoped golden member records, and serves
a lookup, search and worklist API for care managers. Built with FastAPI, SQLAlchemy and
PostgreSQL 16, run with Docker Compose.

## Status

- Working: ingest with dedupe and replay safety, identity resolution, merge by event time,
  claim gap closures, eligibility, priority worklist, the API, structured logs, the admin
  status page, the dead-letter list, a merge audit trail, and `/metrics`.
- Deployed to the EC2 host on every push to `main`. The service is on port 80 (HTTP, which
  redirects to HTTPS) and port 443 (HTTPS, self-signed). Each deploy loads the export files.
- The live API refuses every call with 401 until the `API_TOKENS` GitHub secret is set.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| POST | `/v1/members/lookup` | One member. JSON body `{"member_id": "SYN-M-..."}`; 404 if unknown |
| GET | `/v1/members` | Search. Optional `care_manager`, `open_gap` (GSD or CBP), `limit` (1 to 200), `offset` |
| GET | `/v1/worklist?care_manager=` | Ranked outreach list for one care manager (required) |
| GET | `/v1/worklist/today?care_manager=` | Today's 20 for one care manager, with `as_of` (the data's snapshot date) |
| GET | `/admin` | Counts, dead letters by reason and recent ingest runs, as HTML |
| GET | `/admin/status` | The same data as JSON |
| GET | `/admin/audit?limit=` | Recent golden member changes: field and fingerprints, never values |
| GET | `/admin/dead-letters?limit=` | Rejected rows for review: reason, position and file. No payloads |
| GET | `/metrics` | Prometheus text: request counts by route template, and tenant gauges. Counts only |
| GET | `/health` | Liveness: the process is up |
| GET | `/ready` | Readiness: the database answers (503 if not) |

Calls to `/v1/*` need `Authorization: Bearer <token>`. A missing or wrong token gets 401.
Every valid token reads the default tenant (`TENANT_ID`). A caller cannot choose a tenant.

Member IDs are never put in URL paths, so they stay out of access logs.

A phone number is returned only when the member is eligible for outreach.

The `/admin` pages, `/admin/*` JSON endpoints and `/metrics` need no token, because they show
counts only. See Security.

## Run locally with Docker

```bash
cp .env.example .env
```

Then edit `.env`:

- `DB_PASSWORD`: any value using only letters, digits, `.`, `_`, `~` and `-`. Other characters
  break `DATABASE_URL`, which Compose builds without escaping the password.
- `LOCAL_API_TOKEN`: any long random string. Add this line yourself, because `.env.example`
  does not have it. The dev file turns it into the API token for local calls.
- `API_TOKENS` is not needed locally. The dev file sets it from `LOCAL_API_TOKEN`.

Start the stack with the dev file, which reloads the app when a file changes:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build
```

Load the exports once. The job runs migrations, then ingests the files in `data/`:

```bash
docker compose --profile ingest run --rm --build ingest
```

It prints one JSON line with counts and status. A second run changes nothing, because files
and rows that are already loaded are skipped.

Check the service. The certificate is self-signed, so `-k` skips its check:

```bash
TOKEN=$(grep '^LOCAL_API_TOKEN=' .env | cut -d= -f2-)
curl -k -H "Authorization: Bearer $TOKEN" "https://localhost/v1/members?limit=5"
curl -k -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"member_id": "SYN-M-645076"}' "https://localhost/v1/members/lookup"
curl -k -H "Authorization: Bearer $TOKEN" "https://localhost/v1/worklist?care_manager=Chandra%20P."
```

Admin pages: https://localhost/admin (accept the self-signed certificate warning).

To run the production setup locally, use the base file alone with `docker compose up -d --build`.
It needs `certs/server.crt` and `certs/server.key` in the repo folder. Create them with the
command under HTTPS below, using `localhost` as the name.

## Run without Docker

Requires Python 3.12 and a PostgreSQL database.

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
export DATABASE_URL=postgresql+psycopg://hello:hello@localhost:5432/hello
export API_TOKENS='["local-dev-token-0123456789abcdef"]'
alembic upgrade head
python -m sunfield ingest
uvicorn sunfield.api.app:app --reload
```

## Configuration

| Variable | Default | Notes |
|---|---|---|
| `DATABASE_URL` | none | SQLAlchemy URL. Compose builds it from `DB_*` |
| `TENANT_ID` | `sunfield` | The one tenant this deployment serves |
| `DATA_DIR` | `data` | Folder of export files for ingest |
| `API_TOKENS` | `[]` | JSON list of bearer tokens. Empty means no one can call the API |
| `APP_ENV` | `development` | `production` turns off `/docs` |
| `RUN_MIGRATIONS` | `true` | The container runs `alembic upgrade head` before it serves |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | Compose sets `*` so nginx's forwarded headers are trusted |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD` | `hello` | Used by Compose for the PostgreSQL container |
| `LOCAL_API_TOKEN` | none | Local dev only, read by `docker-compose.dev.yml` |
| `MEASURE_YEAR_END` | GSD and CBP on 2026-12-31 | JSON of year-end dates per measure. Update each measure year |
| `WINDOW_DAYS` | `30` | A gap counts as in-window when its measure ends within this many days of the snapshot |
| `IN_WINDOW_WEIGHT` | `1.5` | Weight of an in-window gap in Today's 20 |
| `TODAY_WEIGHTING` | `true` | Set `false` to count every gap as 1 in Today's 20 |
| `NEVER_CONTACTED_WEEKS` | `52` | Staleness used for members never contacted |

Secrets stay in `.env` (git-ignored) or the server's environment. Nothing secret is committed.

## Deploy to EC2

`.github/workflows/ci-deploy.yml` runs on every push and pull request:

1. **Lint and test** against a PostgreSQL service container.
2. **Build** the image, so a broken Dockerfile fails before deploy.
3. **Deploy** on pushes to `main`, or a manual run of the workflow from `main`. A manual run from any other branch does not deploy. The job copies the repo to the server, writes the
   server's `.env`, makes the HTTPS certificate if it is missing, runs
   `docker compose up -d --build --remove-orphans`, and waits for `/health` on port 80.
   It then checks `/ready` over HTTPS on port 443, which fails if the database is down, and
   runs the ingest job. Deploys are queued, never cancelled midway.

### GitHub configuration

Create an environment named `production`, then add:

| Type | Name | Value |
|---|---|---|
| Secret | `EC2_HOST` | Public IP or DNS name of the server |
| Secret | `EC2_USER` | SSH user, for example `ubuntu` |
| Secret | `EC2_SSH_PRIVATE_KEY` | Full PEM contents of a deploy key |
| Secret | `DB_PASSWORD` | Strong PostgreSQL password, using only letters, digits, `.`, `_`, `~` and `-`. The deploy rejects other characters, because the password goes unescaped into `DATABASE_URL` |
| Secret | `API_TOKENS` | JSON list of bearer tokens, for example `["<long random token>"]` |
| Variable | `EC2_APP_DIR` | Optional, defaults to `/opt/hello` |
| Variable | `DB_NAME` | Optional, defaults to `hello` |
| Variable | `DB_USER` | Optional, defaults to `hello` |

The server needs Docker with the Compose plugin and an SSH login for the deploy user. The EC2
security group must allow inbound ports 80 and 443.

## HTTPS

nginx serves HTTPS on port 443 with a self-signed certificate. Port 80 keeps `/health` for the
deploy check and redirects everything else to HTTPS.

- The deploy creates the certificate on the server in `certs/`, only if it does not exist.
  It is for the server's IP or DNS name, valid for 825 days.
- The key stays out of git (`certs/` is ignored) and out of the Docker image.
- To replace it, delete `certs/` on the server and redeploy, or put a trusted certificate there.
- Clients must skip the certificate check (`curl -k`). In Postman, turn off SSL certificate
  verification. Browsers show a warning that has to be accepted.

To make a certificate by hand:

```bash
mkdir -p certs && openssl req -x509 -newkey rsa:2048 -nodes -days 825 \
  -keyout certs/server.key -out certs/server.crt \
  -subj "/CN=localhost" -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"
chmod 600 certs/server.key
```

## Logs and monitoring

- **Logs** are one JSON object per line on stdout. Each request logs its method, route
  template, status and duration. Ingest logs its run ID and counts. The query string, body,
  headers and token are never logged. Only allowlisted fields are written, and text that
  looks like a member ID or phone number is dropped. Uvicorn's raw-URL access log is off.
- **`/metrics`** gives request counts by route template and status, plus gauges for golden
  members, eligible members, dead letters and whether the latest ingest failed. Request counts
  are kept in one process, so run one worker per container. They reset when the container
  restarts.

## Today's 20

`GET /v1/worklist/today?care_manager=` returns up to 20 members for one care manager, most
urgent first. Each item has `rank`, `score` and `member`, and the response has `as_of`.

- **Today** is the data's snapshot date, not the server clock. `as_of` shows which snapshot the
  list is built from. A newer export works after a rerun of ingest, with no manual step.
- **Score** = risk tier × weighted gaps + staleness weeks. Higher tier ranks higher (4 is the
  highest, confirmed by the plan owner).
- **Weighted gaps:** each open gap counts 1. A gap whose measure year ends within `WINDOW_DAYS`
  of the snapshot counts `IN_WINDOW_WEIGHT`. Days are counted from the snapshot to each
  measure's own year-end.
- **Staleness** is weeks since the last contact, counted from the snapshot. A member never
  contacted counts as `NEVER_CONTACTED_WEEKS` in the score. Their place on the list comes from
  the order above, not from this value.
- **Order:** never-contacted members first, as on the existing ranked list. Then by score, then golden key.
- **Exclusions** are the same as the worklist: only eligible members with an open gap.
- The existing `/v1/worklist` and golden-record endpoints are unchanged.

## Merge audit trail and dead letters

- **Audit trail:** every new golden member and every changed field writes a `merge_audit` row.
  It records the field, the snapshot it came from, and a SHA-256 fingerprint of the value
  before and after. No values are stored. `/admin/audit` lists the recent rows.
- **Dead letters:** rejected rows are stored with their reason and payload. `/admin/dead-letters`
  lists them without payloads, for review.

## Migrations

Schema changes go through Alembic only. The container runs `alembic upgrade head` before it
serves, so a schema change ships with the code that needs it. A failed migration stops the
container instead of serving against a half-migrated database.

| Revision | Change |
|---|---|
| 0001 | Creates `greetings`, left by the old hello app |
| 0002 | Sunfield schema |
| 0003 | Identity link rule |
| 0004 | Idempotent ingest: unique constraints and run counters |
| 0005 | Gap closures |
| 0006 | Outreach eligibility |
| 0007 | Drops `greetings`. Its downgrade recreates the table |
| 0008 | Merge audit trail |

The audit trail starts with 0008. Members loaded before it have no creation entries, and only
later changes are recorded.

## Security

- The container runs as an unprivileged user.
- Only nginx is published to the host, on ports 80 and 443. The service and the database are
  on an internal network.
- The `/admin` pages, `/admin/*` JSON endpoints and `/metrics` need no token. They show counts,
  reason codes and fingerprints only, but anyone who can reach the server can read them.
- `/docs` is off, and the 404 page is the default.
- Compose caps each container's log file size.

## Tests

```bash
ruff check . && ruff format --check .
pytest -q
```

Without `TEST_DATABASE_URL`, tests run on a local SQLite file. To run on PostgreSQL:

```bash
TEST_DATABASE_URL=postgresql+psycopg://hello:hello@localhost:55432/hello_test pytest -q
```

200 tests pass on SQLite and on PostgreSQL 16. The tenant isolation tests load a second
tenant and check every endpoint, admin page and metric.

## How the data is handled

- **Files are identified by SHA-256 of their bytes.** Unchanged files are skipped on reruns.
- **Rows are identified by content hash.** An observation is unique per tenant, snapshot and
  content, so a replayed page adds nothing.
- **Merge by event time.** For each member, the newest snapshot supplies the ordinary fields.
  Contact fields come from the latest contact time. Revoked consent and a reported death are
  sticky: once set, a later export cannot clear them.
- **Identity** links each source member ID to a golden key derived from the tenant and that
  ID. Two people with the same name stay separate.
- **Claims** close a gap only if the claim is GSD or CBP and its service date is after the
  member's snapshot. The earliest qualifying claim is stored.
- **Eligibility**: alive, consent granted, and a valid phone that no other member in the
  tenant shares.
- **Priority**: higher risk tier first, then more open gaps, then never-contacted or oldest
  contact, then the golden key as a stable tie-break.

## Data issues found in the export

- **5 members have invalid phone numbers** and are dead-lettered with reason `invalid_phone`,
  so they are not in the golden set. The admin page shows the count.
- **3 members have a reported death date.** They are never eligible for outreach.
- **Consent is not yet known for many members.** Unknown consent is treated as not eligible.
  Revoked consent is kept as revoked.
- **Phones are shared.** 72 of the 107 accepted members share one of 32 phone numbers. Each
  is blocked from outreach as `phone_shared_needs_review` until someone confirms the number.
- **Four claims close open gaps**, which reduces the open gap count for accepted members from
  155 to 151.

## Assumptions

- **One tenant per deployment.** The tenant comes from config, never from the caller.
- **The API token scheme is our design.** The brief does not specify caller authentication.
  Any valid token reads the default tenant.
- **Risk tier 4 is the highest.** This is assumed and needs confirming. It sets priority order.
- **A shared phone blocks outreach** rather than only raising a flag.
- **Revoked consent and death are sticky** across later exports.
- **Claims close a gap only after the snapshot** and only for GSD or CBP.
- **Data comes from files, not the live vendor API.** The vendor's `POST /v1/outcomes` is not
  implemented in the export, so outcomes are not ingested. A `wrong_number` outcome would need
  its own rule, which is not decided.
- **The admin pages and `/metrics` are public.** Browsers cannot send the API token. They show
  counts only, but they should sit behind the network boundary.

## Cuts

- No Kubernetes manifest. The brief only welcomes one, and Compose covers the local stack.
- No trusted certificate. HTTPS uses a self-signed certificate until a domain is set up.
- Dead-letter review is a read-only list. Marking rows as reviewed would need write access,
  which the admin page does not have. Bad rows cannot be fixed and re-ingested from the API.
- No live vendor API client, and no ingest trigger endpoint. Ingest runs from the command line
  and on each deploy.
- No queue or batch loader. The current design loads files directly.
- No rate limiting, and no backups of the PostgreSQL volume.

## Change note: Today's 20

**What changed:** added `GET /v1/worklist/today`: up to 20 members per manager. Never-
contacted members come first, as on the existing list, then by risk tier times weighted gaps
plus staleness. Gaps whose measure ends within 30 days of snapshot count 1.5. Weighting can be turned off with `TODAY_WEIGHTING=false`. Today is
the snapshot date (14 December 2026), shown as `as_of`. Other endpoints are unchanged.

**Deferred:** excluding recent contacts (outcomes not stored), yearly year-end
updates, and a fresher export.

**Risks:** both measures fall inside the window, so 1.5 applies to every gap today. Andre
expects little reshuffling. The 52-week value only affects the displayed
score (an assumption, set in config). `metadata.json` does not state the
risk-tier direction; Andre confirmed 4 is highest.

## Architecture note: 5M records per tenant

Today one process reads whole files, keeps seen hashes in memory, and resolves identities
across the tenant in one transaction. That fits `data/`, not 5M records.

**Streaming in bounded memory.** Each export page becomes one job on a durable queue (SQS, or
a PostgreSQL table with row locks). A worker parses the page incrementally, so only one batch
of about 1,000 rows is in memory. Each batch is validated, inserted with `ON CONFLICT DO
NOTHING` on the content-hash constraints, and committed. Dedupe then rests on the database,
not on a set in memory, so a replayed batch adds nothing and memory stays flat whatever the
file size.

**Backpressure.** Workers take a job only with spare capacity. Vendor fetches stay under 5
requests per second, and a 429 with `Retry-After` pauses the consumer. Past a queue-depth limit,
ingest pauses and `/admin` reports degraded.

**Identity and merge in chunks.** Identity resolution works on one slice of golden keys at a
time, not every observation for the tenant. Each slice commits separately, so a crash replays
one slice.

**Reads and partitions.** Lookup uses the golden key and member ID indexes. Worklist and search
need a partial index on eligible members with open gaps. Observations and claims are partitioned
by tenant.

**What PostgreSQL gives up.** One primary takes all writes, so write throughput grows with
bigger hardware or more partitions, not by adding nodes. Ad hoc analytics across tenants are
slower than in a warehouse. Writes to one member must be serialised, which limits parallelism per
member. In return we get transactions, unique constraints that make
replay safe, and one store to run.

Not built yet: the queue, batched writes, chunked identity and partitions. The current code is
tested only at the size of the export in `data/`.

## AI usage

**Tools:** Claude Code, using Claude models. Claude wrote the code, the tests, the deploy
configuration and this README, working from the brief and the stage plan.

**What I did myself:** planned the 18 stages and made every scope and design decision: tenancy,
token access, shared-phone blocking, the risk-tier direction, the deploy host, HTTPS and the
stretch items. I tested the running service and reported the failures that led to each fix. No
second engineer has reviewed the code.

## Layout

```
sunfield/
  api/          the HTTP layer: app.py (factory and middleware), members.py (the /v1 API),
                admin.py (status pages), metrics.py (Prometheus text)
  domain/       the rules. validation and merge are pure functions. identity, claims,
                eligibility and priority read or write the tables through a session
  db/           engine.py (engine, sessions), models.py (tables), queries.py (shared helpers)
  ingest.py     loads the export files and records each run
  settings.py   all configuration, from environment variables and .env
  logging_setup.py  JSON logs with the PHI allowlist
  __main__.py   the command line: python -m sunfield ingest
alembic/        migrations
data/           synthetic export files
deploy/         container entrypoint and nginx config (HTTP and HTTPS)
docs/           the build brief
tests/          the tests, in folders that mirror sunfield/:
                domain/  the rules (validation, merge, identity, claims, eligibility, priority)
                api/     the HTTP endpoints, admin, metrics, logs, tenant isolation, settings
                db/      the schema and migrations
                ingest/  the export loader, replay, and the command line
                conftest.py (database and client fixtures), factories.py (test data builders)
.github/        CI and deploy workflow
```

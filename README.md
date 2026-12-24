# hello-fastapi

A small FastAPI service backed by PostgreSQL, built to production standards:
migrations, health and readiness probes, a non-root container, CI with a
PostgreSQL service, and automatic deployment on every push to `main`.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/` | Hello world |
| GET | `/health` | Liveness: the process is up (no database call) |
| GET | `/ready` | Readiness: the database answers (503 if not) |
| POST | `/greetings` | Store a name. Body: `{"name": "Ada"}` |
| GET | `/greetings?limit=20` | Latest greetings, newest first (limit 1 to 100) |
| GET | `/docs` | Swagger UI (disabled when `APP_ENV=production`) |

## Run locally with Docker

```bash
cp .env.example .env          # then edit DB_PASSWORD
docker compose up --build
curl http://localhost/
```

## Run locally without Docker

Requires Python 3.12 and a PostgreSQL database.

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
alembic upgrade head
uvicorn app.main:app --reload
```

## Tests and lint

```bash
ruff check . && ruff format --check .
pytest -q
```

Tests run against PostgreSQL in CI. To run them against your own database:

```bash
TEST_DATABASE_URL=postgresql+psycopg://hello:hello@localhost:5432/hello_test pytest -q
```

Without `TEST_DATABASE_URL`, tests use a local SQLite file (`test.db`). That is fine for
quick checks, but CI is the source of truth because production uses PostgreSQL.

## Configuration

All configuration comes from environment variables (see `.env.example`):

| Variable | Default | Notes |
|---|---|---|
| `APP_ENV` | `development` | `development`, `test` or `production` |
| `DATABASE_URL` | local Postgres | SQLAlchemy URL |
| `LOG_LEVEL` | `INFO` | |
| `RUN_MIGRATIONS` | `true` | Set `false` to skip migrations on start |

Secrets are never committed. Production values are written on the server during deploy.

## Database migrations

Schema changes go through Alembic only. The app never calls `create_all` in production.

```bash
alembic revision -m "describe the change"   # then edit the new file
alembic upgrade head
```

The container runs `alembic upgrade head` before it starts serving, so a schema change
ships with the code that needs it. If a migration fails, the container exits and restarts
instead of serving against a half-migrated database.

## CI/CD

`.github/workflows/ci-deploy.yml`:

1. **Lint and test** on every push and pull request. Tests run against a PostgreSQL service container.
2. **Build** the Docker image to catch Dockerfile breakage before deploy.
3. **Deploy** on pushes to `main` only. The job SSHes to the EC2 host, syncs the repo,
   runs `docker compose up -d --build`, and waits for `/health` and `/ready` to pass.

Deploys to `main` are queued, never cancelled midway, so a deploy cannot be left half-applied.

### Required GitHub configuration

Create an environment named `production`, then add:

| Type | Name | Value |
|---|---|---|
| Secret | `EC2_HOST` | Public IP or DNS name of the server |
| Secret | `EC2_USER` | SSH user, for example `ubuntu` |
| Secret | `EC2_SSH_PRIVATE_KEY` | Full PEM contents of a deploy key |
| Secret | `DB_PASSWORD` | Strong PostgreSQL password |
| Variable | `EC2_APP_DIR` | Optional, defaults to `/opt/hello` |
| Variable | `DB_NAME` | Optional, defaults to `hello` |
| Variable | `DB_USER` | Optional, defaults to `hello` |

The server needs Docker with the Compose plugin, and an SSH login for the deploy user.

## Security notes

- The container runs as an unprivileged user.
- Only nginx is published to the host. The app and database are on an internal network.
- `/docs` is off in production, and the 404 page is the default.
- Logs go to stdout with no request bodies, so no personal data is logged.
- Compose caps each container's log file size.
- Port 80 serves HTTP. Add TLS at the load balancer or certificate step before real traffic.

## Layout

```
app/           FastAPI app, settings, database, models, schemas
alembic/       migrations
deploy/        container entrypoint and nginx config
tests/         API tests
.github/       CI and deploy workflow
```

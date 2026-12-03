# FastAPI + MySQL + SQLAlchemy 2.0 Lab (NetPulse)

This folder holds the working code for the lab workbook
**FastAPI_MySQL_SQLAlchemy_Cheatsheet_And_Lab-v2.docx**. Every step in the document was run on
Ubuntu 24.04 against a real local MySQL 8.0 server, plus an SQLite fallback.

## Description

The lab builds a small async **network device inventory API** with:

- **FastAPI**: async REST endpoints with Pydantic v2 request and response schemas.
- **SQLAlchemy 2.0 (async)**: typed `Mapped[]` models and `select()` statements in place of the old `session.query()`.
- **MySQL 8.0** through the `aiomysql` async driver. If no MySQL URL is set, it uses **SQLite** through `aiosqlite`, so it runs with no setup.
- **Pytest integration tests** that use `httpx.AsyncClient`, `ASGITransport` and `dependency_overrides`.

### Concepts demonstrated

| Concept | Where |
|---|---|
| Atomic multi-table transaction (`async with db.begin()`) | `POST /devices` |
| `await db.flush()` to get an auto-increment ID before commit | `POST /devices` |
| `IntegrityError` → `409 Conflict` with automatic rollback | `POST /devices` (duplicate hostname) |
| Eager loading with `selectinload` (avoids N+1 queries and `MissingGreenlet`) | `GET /devices` |
| Changing state and recording an audit event in one transaction | `PATCH /devices/{id}/status` |
| `404 Not Found` handling | `PATCH /devices/{id}/status` |
| MySQL connection pooling (`pool_pre_ping`, `pool_recycle`) | Engine setup |
| `expire_on_commit=False` for async-safe access after commit | Session factory |

### Data model

```mermaid
erDiagram
    device_nodes ||--o{ alert_events : has
    device_nodes {
        int id PK
        varchar(128) hostname UK
        varchar(45) ip_address
        varchar(32) status
        datetime created_at
    }
    alert_events {
        int id PK
        int device_id FK
        varchar(16) severity
        varchar(512) message
    }
```

## Folder contents

| File | Purpose |
|---|---|
| `fastapi_sqlalchemy_lab.py` | The FastAPI application (database setup, models, schemas, lifespan, endpoints) |
| `test_fastapi_sqlalchemy.py` | Pytest integration suite (4 tests) |
| `requirements.txt` | Python dependencies for the lab |
| `pytest.ini` | Sets the pytest-asyncio fixture loop scope (silences a deprecation warning) |
| `FastAPI_MySQL_SQLAlchemy_Cheatsheet_And_Lab-v2.docx` | The original lab workbook |

## Fixes applied to the workbook code

The code in the document has two bugs. Both are fixed in `fastapi_sqlalchemy_lab.py`:

1. **Transactions left open after a request.** The re-query in `POST` and the query in `GET` ran outside
   `db.begin()`, so SQLAlchemy started a transaction automatically and never closed it. The next request
   that called `db.begin()` on the same session failed with *"A transaction is already begun"*. The tests
   share one session across requests, so they hit this. Each read is now wrapped in its own
   `async with db.begin():` block.
2. **`PATCH` response was missing the new WARNING alert.** The alert was added with
   `db.add(AlertEvent(device_id=...))`, which does not update the `node.alerts` list that was already
   loaded. The response showed 1 alert, but the test expects 2. The alert is now added with
   `node.alerts.append(AlertEvent(...))`.

---

## Step-by-step setup and commands

All commands run from the `FastApi/` folder unless stated otherwise.

### Step 1: Create the virtual environment and install dependencies

```bash
cd FastApi
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

> `cryptography` is needed because MySQL 8 uses the `caching_sha2_password` authentication method by default.

### Step 2: Install and start MySQL

**Option A: Local MySQL server (used here)**

```bash
sudo apt-get update
sudo apt-get install -y mysql-server
sudo systemctl enable --now mysql
systemctl is-active mysql        # -> active
```

**Option B: Docker (alternative)**

```bash
docker run -d --name netpulse-mysql \
  -e MYSQL_ROOT_PASSWORD=rootpass \
  -e MYSQL_DATABASE=netpulse_db \
  -e MYSQL_USER=netpulse_user \
  -e MYSQL_PASSWORD=netpulse_pass \
  -p 3306:3306 \
  mysql:8.0 --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci
```

### Step 3: Create the databases and user (local MySQL only)

The user is created for both `localhost` and `127.0.0.1`, because the connection URLs use `127.0.0.1`.

```bash
sudo mysql -u root -e "
CREATE DATABASE IF NOT EXISTS netpulse_db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE DATABASE IF NOT EXISTS netpulse_test_db CHARACTER SET utf8mb4;
CREATE USER IF NOT EXISTS 'netpulse_user'@'localhost' IDENTIFIED BY 'netpulse_pass';
CREATE USER IF NOT EXISTS 'netpulse_user'@'127.0.0.1' IDENTIFIED BY 'netpulse_pass';
GRANT ALL PRIVILEGES ON netpulse_db.* TO 'netpulse_user'@'localhost';
GRANT ALL PRIVILEGES ON netpulse_test_db.* TO 'netpulse_user'@'localhost';
GRANT ALL PRIVILEGES ON netpulse_db.* TO 'netpulse_user'@'127.0.0.1';
GRANT ALL PRIVILEGES ON netpulse_test_db.* TO 'netpulse_user'@'127.0.0.1';
FLUSH PRIVILEGES;"

# Verify the login
mysql -h 127.0.0.1 -u netpulse_user -pnetpulse_pass -e "SHOW DATABASES;"
```

> These are lab-only credentials. Use your own strong password anywhere other than a local lab.

### Step 4: Export `DATABASE_URL` and check the connection

```bash
export DATABASE_URL="mysql+aiomysql://netpulse_user:netpulse_pass@127.0.0.1:3306/netpulse_db?charset=utf8mb4"

python -c "import asyncio, os; from sqlalchemy.ext.asyncio import create_async_engine; from sqlalchemy import text;
async def check():
    eng = create_async_engine(os.environ['DATABASE_URL'])
    async with eng.connect() as c:
        print('MySQL Connected ->', (await c.execute(text('SELECT VERSION()'))).scalar())
    await eng.dispose()
asyncio.run(check())"
```

Expected output: `MySQL Connected -> 8.0.x`

> If `DATABASE_URL` is **not** set, the app uses SQLite (`./netpulse_lab.db`) and needs no MySQL.

### Step 5: Start the API server

```bash
uvicorn fastapi_sqlalchemy_lab:app --host 0.0.0.0 --port 8000 --reload
```

The tables `device_nodes` and `alert_events` are created automatically on startup.
Interactive docs: <http://localhost:8000/docs>

> If you see `Command 'uvicorn' not found`, the virtual environment isn't active in this terminal. Run
> `source .venv/bin/activate` and export `DATABASE_URL` again (Step 4).

### Step 6: Curl walkthrough (run in a second terminal)

```bash
# 1. Onboard a device -> 201 Created + INFO alert
curl -X POST http://127.0.0.1:8000/devices \
  -H "Content-Type: application/json" \
  -d '{"hostname": "edge-sw-01", "ip_address": "192.168.10.1"}'

# 2. Same request again -> 409 Conflict (IntegrityError, rolled back)
curl -X POST http://127.0.0.1:8000/devices \
  -H "Content-Type: application/json" \
  -d '{"hostname": "edge-sw-01", "ip_address": "192.168.10.1"}'

# 3. Change status -> 200 OK + WARNING alert added
curl -X PATCH "http://127.0.0.1:8000/devices/1/status?new_status=MAINTENANCE"

# 4. List devices with eagerly loaded alerts -> 200 OK
curl http://127.0.0.1:8000/devices

# 5. Unknown device -> 404 Not Found
curl -X PATCH "http://127.0.0.1:8000/devices/9999/status?new_status=OFFLINE"
```

Check the rows directly in MySQL:

```bash
mysql -h 127.0.0.1 -u netpulse_user -pnetpulse_pass netpulse_db \
  -e "SELECT * FROM device_nodes; SELECT * FROM alert_events;"
```

### Step 7: Run the automated tests

```bash
# Against isolated SQLite (no MySQL needed)
pytest test_fastapi_sqlalchemy.py -v

# Against the dedicated MySQL test database
export TEST_DATABASE_URL="mysql+aiomysql://netpulse_user:netpulse_pass@127.0.0.1:3306/netpulse_test_db?charset=utf8mb4"
pytest test_fastapi_sqlalchemy.py -v
```

| Test | Checks |
|---|---|
| `test_onboard_device_creates_node_and_initial_alert` | 201, status `ACTIVE`, 1 INFO alert |
| `test_duplicate_hostname_returns_409_and_rolls_back_atomically` | 409 and no orphaned alert row |
| `test_update_status_appends_warning_alert_and_lists_devices` | 200, `MAINTENANCE`, 2 alerts, list has 1 device |
| `test_update_nonexistent_device_returns_404` | 404 |

### Step 8: Experiments from Section 05

Try each change, restart the server, and repeat the curl calls. Undo the change afterwards.

| Experiment | Change | Observed result |
|---|---|---|
| 1 | `expire_on_commit=False` → `True` in `AsyncSessionLocal` | `POST`, `PATCH`, `GET` all return **500** with `sqlalchemy.exc.MissingGreenlet`. Committing expires the objects, and serializing the response then tries to reload them without an `await`. |
| 2 | Remove `.options(selectinload(DeviceNode.alerts))` from `GET /devices` | `GET /devices` returns **500** with `MissingGreenlet`. Pydantic accesses `alerts`, which triggers a lazy load that async SQLAlchemy can't run. |

> The pytest suite **does not** catch these experiments. Its fixture uses its own session factory with
> `expire_on_commit=False` and shares one session across requests, so the related objects are already
> loaded. Use a live server to see the errors.

---

## Results

| Step | Result |
|---|---|
| Install dependencies | Done |
| MySQL connection check | `MySQL Connected -> 8.0.46` |
| Tables created on startup | `device_nodes`, `alert_events` |
| Pytest (SQLite) | **4 passed** |
| Pytest (MySQL) | **4 passed** |
| Curl walkthrough | 201 → 409 → 200 → 200 → 404 |
| Experiments 1 & 2 | `MissingGreenlet` reproduced, as the document describes |

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `MissingGreenlet` after commit | Lazy or expired attribute accessed in async code | `expire_on_commit=False` + `selectinload(...)` |
| `MySQL server has gone away` | Idle pooled connection closed by MySQL | `pool_pre_ping=True`, `pool_recycle=1800` |
| `'cryptography' package is required` | MySQL 8 `caching_sha2_password` auth | `pip install cryptography` |
| `VARCHAR requires a length` | MySQL DDL needs sized strings | Use `String(128)`, `String(512)`, etc. |
| `Access denied for user 'netpulse_user'@'127.0.0.1'` | User only created for `localhost` | Create and grant the user for `127.0.0.1` too (Step 3) |
| `Command 'uvicorn' not found` | Virtual environment not active | `source .venv/bin/activate` |
| `Address already in use` on port 8000 | Another server is running | Stop it with Ctrl+C, or use `--port 8001` |

## Stop and clean up

```bash
# Stop the API: press Ctrl+C in the uvicorn terminal

# Remove local SQLite files (if created)
rm -f netpulse_lab.db test_netpulse.db

# Stop MySQL (optional)
sudo systemctl stop mysql
```

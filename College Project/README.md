# PyScale

A Redis-inspired cache server built in Python for a college backend-engineering project. It demonstrates an asynchronous TCP server, binary-safe RESP2 command handling, TTL/LRU storage, optional append-only recovery, cache-aside fill leases, a terminal client, and automated tests.

**Current scope:** one authoritative process. Storage is volatile by default, or recoverable when `--aof-path` is configured. Phase 3 includes token-bucket limits, hash/list/set structures, Pub/Sub, optional password authentication, a FastAPI management dashboard, Docker deployment files, and a repeatable load generator. Phase 2/3 automated coverage and the full regression suite pass. Docker runtime could not be exercised because Docker is unavailable in the verification environment. Performance has not been characterized; this project makes no requests-per-second claim. Phase 4 remains optional advanced work.

## Quick start

Use Python 3.12 or later. Open a terminal in the project directory containing this README. The server and client use only the Python standard library, so you can run them without installing packages.

Start the server:

```powershell
python -m pyscale.server
```

In another terminal in the same directory:

```powershell
python -m pyscale.client PING
python -m pyscale.client SET name Chitransh
python -m pyscale.client GET name
python -m pyscale.client DELETE name
python -m pyscale.client SET session active EX 60 NX
python -m pyscale.client TTL session
```

Expected replies are `PONG`, `OK`, the stored value, and a deletion count of `1`, respectively. The client formats replies for terminal display; the wire replies are RESP2.

Start the interactive client with no command:

```powershell
python -m pyscale.client
```

Example session:

```text
PING
SET greeting "hello college"
GET greeting
EXISTS greeting missing
DEL greeting
QUIT
```

Interactive input uses shell-style quoting. `QUIT` and `EXIT` close the local client; they are not server commands. Text typed into the CLI is UTF-8 encoded. Arbitrary binary keys and values are supported by the wire protocol, not by the interactive input syntax.

The server binds to `127.0.0.1:6380` by default. See all startup options with:

```powershell
python -m pyscale.server --help
python -m pyscale.client --help
```

If port 6380 is already in use, select another port on both programs. Press Ctrl+C in the server terminal to stop it.

## Supported commands

Command names are case-insensitive ASCII. Keys and values are case-sensitive byte strings.

| Command | Result | Example |
| --- | --- | --- |
| `PING` | Simple string `PONG` | `PING` |
| `PING message` | Bulk string containing the message | `PING hello` |
| `SET key value` | Simple string `OK`; creates or replaces a value | `SET name Chitransh` |
| `SET key value [NX\|XX] [EX seconds]` | Conditional/expiring write; null when its condition is false | `SET session active NX EX 60` |
| `GET key` | Bulk string, or null when absent | `GET name` |
| `DEL key [key ...]` | Number of keys actually deleted | `DEL name greeting` |
| `DELETE key [key ...]` | Alias for `DEL` | `DELETE name` |
| `EXISTS key [key ...]` | Number of supplied key occurrences that exist | `EXISTS name missing` |
| `MSET key value [key value ...]` | Atomically validates and stores all pairs | `MSET a 1 b 2` |
| `MGET key [key ...]` | Ordered array of values and nulls | `MGET a missing b` |
| `INCR key` / `DECR key` | Signed 64-bit counter update | `INCR visits` |
| `INCRBY key amount` | Signed 64-bit counter update by amount | `INCRBY score 10` |
| `EXPIRE key seconds` | Set expiry; non-positive seconds delete immediately | `EXPIRE session 60` |
| `TTL key` | Remaining seconds; `-1` persistent, `-2` absent | `TTL session` |
| `PERSIST key` | Remove an existing expiry | `PERSIST session` |
| `LEASE.GET key milliseconds` | Tagged `VALUE`, `LEASE`, or `RETRY` array | `LEASE.GET profile:1 1000` |
| `LEASE.SET key token value EX seconds` | `OK` for a current fill token, otherwise `STALE` | application helper use |
| `INFO` | Bulk-string counters and storage statistics | `INFO` |
| `HSET` / `HGET` / `HDEL` / `HGETALL` / `HLEN` | Hash fields | `HSET user:1 name Anya` |
| `LPUSH` / `RPUSH` / `LPOP` / `RPOP` / `LRANGE` / `LLEN` | Ordered list operations | `RPUSH jobs task-1 task-2` |
| `SADD` / `SREM` / `SMEMBERS` / `SCARD` / `SISMEMBER` | Unique set members | `SADD tags python backend` |
| `RATE.LIMIT id capacity refill_per_second [cost]` | `[ALLOWED|DENIED, remaining_milli_tokens, retry_ms]` | `RATE.LIMIT user:7 10 2` |
| `PUBLISH channel message` | Number of subscribers enqueued | `PUBLISH events hello` |
| `SUBSCRIBE channel [channel ...]` | Per-connection subscribe acknowledgements; receives pushed frames | `SUBSCRIBE events` |

Collection payloads count toward the configured in-memory byte limit and are persisted as typed values. `GET` on a collection key returns a `WRONGTYPE` error. Pub/Sub uses bounded per-subscriber queues; when a slow subscriber queue is full, new messages are dropped and `pubsub_dropped_messages` increases. Pub/Sub messages are transient and are not persisted.

The rate limiter is single-process and keyed by the identity argument supplied by the caller. If identities come from an untrusted application request, the application must authenticate/derive them itself; this is not a distributed limiter or a substitute for API-gateway protection.

`DEL a a` counts an existing key once. `EXISTS a a` counts twice when `a` exists. Empty values and missing keys remain distinct. A normal replacement `SET` clears the old TTL; counter operations preserve it.

## Durability and bounded memory

Enable append-only recovery explicitly:

```powershell
python -m pyscale.server --aof-path .\data\pyscale.aof --durability everysec
```

`always` fsyncs every acknowledged mutation, `everysec` flushes during periodic maintenance, and `os` relies on operating-system buffering. AOF records are versioned, checksummed, binary-safe, and compacted automatically after `--aof-compact-bytes`. Recovery rejects corrupt complete records and safely removes only an incomplete final record.

Memory can be bounded with `--max-items` and/or `--max-memory-bytes`. Choose `--eviction-policy noeviction` for atomic OOM errors or `--eviction-policy allkeys-lru` to evict the least recently accessed keys. `memory_bytes` counts key plus value payload bytes, not total Python process RSS.

## Database cache-aside example

`pyscale.cache_aside.CacheAside` connects application code to any async database loader without coupling PyScale to MongoDB or PostgreSQL. `entity_cache_key()` isolates namespace, entity ID, and permission/view. Authorization runs before cache access, database writes commit before invalidation, and generation-bound leases prevent stampedes and slow stale fills. Cached product prices are display hints only; checkout must use `authoritative_checkout()` with a database transaction callback that revalidates price and stock.

For an executable reference database flow, `pyscale.products.SQLiteProductRepository` stores prices as integer paise and checks displayed price plus stock in one SQLite `BEGIN IMMEDIATE` transaction. `ProductService` connects that repository to PyScale cache-aside reads and database-first price invalidation. Checkout returns `price_changed` with the current DB price and does not decrement stock; the caller can ask the user to confirm the new amount before retrying. Convert rupees using `rupees_to_paise("199.99")`; float inputs are rejected.

`INFO` includes active, total, and rejected connection counts and bounded command-handler latency histogram buckets. These latencies exclude network transfer and persistence waiting, so they should not be reported as end-to-end request latency.

## Protocol and concurrency

Requests are nonempty RESP2 arrays of non-null bulk strings. Replies use simple strings, bulk strings, null bulk strings, integers, or error frames. Inline commands and RESP3 are outside this milestone's protocol.

The parser accepts requests fragmented across TCP packets and multiple requests in a single stream. Clients can pipeline commands without waiting for each reply; replies on each connection stay in request order. Pipelining does not create a transaction. Other clients can issue commands between commands in a pipeline.

Each storage operation executes synchronously on one asyncio event loop, so a command does not yield halfway through a mutation. Running several independent server processes creates several independent stores; it does not scale a shared dataset.

## Limits and local operation

Default configurable limits:

| Resource | Default |
| --- | --- |
| Bulk-string payload | 1 MiB |
| Entire encoded request | 4 MiB |
| Arguments per command, including command name | 1,024 |
| Protocol header, including its CRLF terminator | 128 bytes |
| Concurrent connections | 128 |
| Request-read timeout | 30 seconds |
| Reply-drain timeout | 30 seconds |

Storage is unbounded unless `--max-items` or `--max-memory-bytes` is set. Admission, storage, persistence, cleanup, and timeout settings are configurable through `--help`.

Use the project on localhost for development and demonstrations. Authentication is optional and uses one shared password; there are no per-user ACLs or TLS. This educational server has not been prepared for exposure to an untrusted network.

## Phase 3 operator tools

Install the optional management dependencies and configure a 16-character-or-longer password before starting a remotely reachable TCP server:

```powershell
python -m pip install -e ".[management]"
$env:PYSCALE_PASSWORD = "replace-with-a-long-local-demo-secret"
python -m pyscale.management --host 127.0.0.1 --port 8000 --tcp-host 127.0.0.1 --tcp-port 6380 --aof-path .\data\pyscale.aof
```

Open `http://127.0.0.1:8000/` for the live dashboard. JSON health/statistics/configuration endpoints are `/health/live`, `/health/ready`, `/stats`, `/metrics`, and `/config`; config output only reports whether authentication is enabled. The CLI client reads `PYSCALE_PASSWORD` and authenticates on connect.

Run the local container with Docker Compose (binds published ports to localhost and requires `PYSCALE_PASSWORD`):

```powershell
$env:PYSCALE_PASSWORD = "replace-with-a-long-local-demo-secret"
docker compose up --build
```

Run a measured SET+GET benchmark against an already running server:

```powershell
python load_test.py --connections 32 --duration 15 --warmup 2 --payload-bytes 128 --output .\benchmark-result.json
```

The report includes machine/runtime details, payload, concurrency, duration, successful throughput, latency percentiles, and errors. It measures client-observed SET+GET pair latency and must not be compared with an unlike workload or presented as a universal performance claim.

## Development and verification

Optional environment setup on Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev,management]"
```

The development + management install supplies pytest, Ruff, FastAPI, and Uvicorn, and registers `pyscale-server`, `pyscale-cli`, and `pyscale-management` entry points. Module commands remain available when running from the project directory.

```powershell
python -m pytest
python -m ruff check .
python -m ruff format --check .
```

Tests cover protocol parsing, command behavior, TTL/LRU limits, leases, cache-aside races, persistence/recovery, real loopback TCP connections, concurrent counters/clients, and CLI behavior. See [testing.md](docs/testing.md) for the verification contract and [memory.md](docs/memory.md) for the latest recorded run. Passing correctness tests does not establish a throughput target.

## Project documents

| Document | Purpose |
| --- | --- |
| [PRD.md](docs/PRD.md) | User needs, scope, acceptance criteria |
| [Agents.md](docs/Agents.md) | Contributor workflow |
| [TRD.md](docs/TRD.md) | Technical contracts and limits |
| [UI-UX.md](docs/UI-UX.md) | CLI experience and future interface scope |
| [design.md](docs/design.md) | Behavior and implementation principles |
| [architecture.md](docs/architecture.md) | Component responsibilities and data flow |
| [rules.md](docs/rules.md) | Project conventions |
| [memory.md](docs/memory.md) | Completed work and verification history |
| [descission.md](docs/descission.md) | Technical choices, alternatives, and reasons |
| [testing.md](docs/testing.md) | Test strategy and acceptance checks |

## Next milestones

Phase 3 and its available test gates are complete. Optional Phase 4 work includes sorted sets, distributed locks, snapshots, replication, and sharding; PyScale does not claim full Redis compatibility or production-grade distributed behavior.

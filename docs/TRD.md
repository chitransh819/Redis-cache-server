# PyScale Technical Requirements Document

## 1. Runtime and Tooling

- Python 3.12+
- `asyncio` for TCP networking and cooperative concurrency
- FastAPI for the planned management HTTP API; it is not a core-server dependency
- Pytest and `pytest-asyncio` for automated testing
- Ruff for linting and formatting
- Mypy for static type checking
- Locust for application-level load tests
- Docker and Docker Compose for reproducible execution

The core runtime currently uses the Python standard library. Development dependency versions are pinned in `pyproject.toml`.

## 2. Repository Layout

```text
pyscale/
  __init__.py
  server.py
  client.py
  protocol.py
  commands.py
  storage.py
  clock.py
  persistence.py
  cache_aside.py
  money.py
  products.py
  metrics.py
  ratelimit.py
  management.py
load_test.py
Dockerfile
docker-compose.yml
tests/
docs/
pyproject.toml
README.md
```

## 3. Protocol Requirements

- The wire protocol must be binary-safe and length-prefixed.
- Requests are arrays of byte strings.
- Responses support simple strings, errors, integers, bulk strings, nulls, and arrays.
- Parsing must support fragmented TCP reads and multiple pipelined requests in one read.
- Configurable limits must reject oversized frames, excessive array lengths, and deeply nested input.
- Protocol errors must return an error where possible and must not crash the process.

The MVP may implement a documented RESP2-compatible subset to simplify interoperability.

## 4. Storage Requirements

- Core key/value state remains in process memory.
- Values and keys are stored as bytes at the core boundary.
- Metadata tracks expiration and LRU access.
- All mutations occur through the storage service rather than direct dictionary access.
- Time must be injected or abstracted for deterministic TTL tests.
- Operations that require read-modify-write semantics must be atomic within the event loop.

## 5. Concurrency Requirements

- Use one event loop per server process for the MVP.
- No blocking disk or CPU-heavy work may run directly on the event loop.
- Connection handlers must isolate client failures.
- Shared state mutation must not cross `await` points unless explicitly protected.
- Backpressure must be applied using stream drain behavior and request-size limits.

## 6. Persistence Requirements

- Mutations are encoded as complete, checksummed records in an append-only file.
- Recovery replays valid records in order.
- A partially written final record is ignored and reported.
- Durability mode is configurable: always, interval, or operating-system managed.
- File I/O strategy must be benchmarked before being placed on the request path.

## 7. Rate-Limiter Requirements

- Token-bucket state contains capacity, available tokens, refill rate, and last-refill time.
- Decisions use monotonic time for elapsed-duration calculations.
- Operations return allowed, remaining, and retry-after values.
- Inputs must be validated to reject negative capacity, refill, or cost.

## 7A. Cache-Aside and Lease Requirements

- Entity keys are constructed by the application from an application namespace, entity type, and immutable identifier; for example, `college:profile:42` and `shop:product:55`.
- A cache miss may issue one short-lived opaque lease token for that key and generation. Concurrent miss callers do not receive independent fill permission.
- A lease fill supplies the key, token, value, and TTL. PyScale stores the value only if the token is unexpired and its generation has not been invalidated.
- Deleting or invalidating a key advances its generation and revokes any outstanding fill lease so an older database response cannot repopulate stale state.
- Lease tokens must be unguessable, have bounded lifetime, be usable once, and never be logged.
- `LEASE.GET key milliseconds` returns `[VALUE, value]`, `[LEASE, opaque-token]`, or `[RETRY, milliseconds]`.
- `LEASE.SET key token value EX seconds` returns `OK` when stored or `STALE` when the token is invalid, expired, reused, wrong-key, or old-generation.
- Clients denied a fill lease receive retry guidance and must use bounded backoff rather than query the database immediately.
- Database writes happen before cache invalidation. If the database transaction fails, the existing cache entry is not invalidated by that failed write.
- Financial checkout, inventory reservation, and other critical writes revalidate authoritative database state; cache values are hints for read performance.
- Product prices are integer paise in the reference SQLite adapter. The adapter uses a `BEGIN IMMEDIATE` transaction to check the expected displayed price and stock and returns `price_changed`, `not_found`, `out_of_stock`, or `success`.
- Connection totals and command execution latency are recorded in bounded histograms and exposed in `INFO`. Latency is handler execution time, not end-to-end network latency.

## 8. Management API Requirements

- `GET /health/live`
- `GET /health/ready`
- `GET /stats`
- `GET /metrics`
- `GET /config` with secrets redacted
- Management API binds to localhost by default.
- Mutating administration routes require authentication when introduced.

Phase 3 implementation provides read-only health/stats/config endpoints and an HTML dashboard. The TCP protocol has optional shared-password AUTH. Authentication is not per-user ACL, transport encryption, or protection from a compromised local operator.

## 8A. Typed structures, Pub/Sub, and rate limiting

- Hashes, lists, and sets are binary-safe typed values with WRONGTYPE protection.
- Typed collection state is included in version-2 AOF records; version-1 string records remain readable.
- Pub/Sub queues are bounded per connection; queue overflow drops new messages and increments a metric. Messages are transient.
- Token buckets are monotonic-time, bounded, single-process state. Application-provided identity must already be authenticated.

## 9. Configuration

Configuration is loaded from environment variables and optional command-line flags. Required settings include host, TCP port, management port, maximum clients, request-size limit, item/memory limit, eviction policy, persistence path, and durability mode.

## 10. Error Handling

- User errors return stable protocol error codes/messages.
- Unexpected exceptions are logged with a request or connection identifier.
- Stored values and secrets are excluded from logs.
- One failed client must not terminate the server.

## 11. Performance Requirements

- Establish a single-client baseline before concurrent testing.
- Measure P50, P95, and P99 latency alongside throughput and errors.
- Separate protocol-only, cache-hit, cache-miss, persistence, and rate-limit benchmarks.
- Load generation should run outside the server process.
- Benchmark reports must state CPU, RAM, OS, Python version, payload, duration, connections, and test tool.

No fixed RPS target will be treated as achieved until independently reproduced.

`load_test.py` is the standard-library asyncio persistent-client generator for a SET+GET payload-check workload. It reports actual client-observed pair latency, successful operation throughput, errors, concurrency, payload, duration, and machine/runtime information. It is a simple baseline, not an application-mix simulator.

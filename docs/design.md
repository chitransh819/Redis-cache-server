# PyScale Software Design

## 1. Design Principles

- Correctness before optimization.
- Small components with explicit contracts.
- Binary-safe core interfaces.
- Deterministic behavior that is easy to test.
- Measured performance rather than assumed performance.
- Educational clarity without deliberately inefficient design.

## 2. Core Components

### TCP server

Accepts connections, applies connection limits, reads bytes, invokes the protocol parser, dispatches commands, and writes encoded responses.

### Protocol codec

Transforms incoming frames into command argument arrays and transforms typed results into response frames. It contains no storage logic.

### Command registry

Maps normalized command names to handlers and stores metadata such as arity, mutability, and authentication requirements.

### Storage engine

Owns values, expiration metadata, and LRU metadata. It provides atomic operations instead of exposing its dictionaries.

### Expiration manager

Combines lazy expiration on access with limited periodic sampling. Cleanup work is bounded to avoid long event-loop pauses.

### Eviction manager

Enforces item and payload-byte limits. `noeviction` rejects an over-limit write atomically; `allkeys-lru` uses exact access order for this educational single-process engine. Payload accounting excludes Python object overhead and is not process RSS.

### Persistence engine

Serializes final changed-key states into versioned checksummed JSON-lines records, restores state on startup, rejects corrupt complete records, truncates a partial tail, and atomically compacts the log.

### Rate-limiter engine

Implements token buckets as a dedicated domain component so it can be tested independently of networking.

### Lease manager

Owns short-lived opaque fill tokens and per-key generations. On a miss, it grants one client permission to fetch the database record. A matching lease fill can populate the cache once. Invalidation advances the generation, so a database response started before an update cannot restore an older value afterward.

### Metrics registry

Maintains counters, gauges, and latency observations without containing command behavior.

The server tracks accepted/rejected/active connections, dropped Pub/Sub messages, and a bounded per-command handler-latency histogram. It does not retain raw samples or claim end-to-end network latency. Optional HTTP stats expose aggregate counts only; credentials and stored values are not returned.

### Typed data structures

Entries carry a type tag (`string`, `hash`, `list`, or `set`). Collection contents use a deterministic JSON/base64 representation inside the existing bytes-accounted storage entry and a versioned AOF type field. Commands reject cross-type access with `WRONGTYPE`. This keeps TTL, LRU, limits, invalidation generations, and persistence within one storage owner.

### Pub/Sub and authentication

Each subscribed TCP connection has a bounded outgoing queue. Publishers enqueue without waiting on slow subscribers; on overflow a message is dropped and counted. Pub/Sub is transient and process-local. Optional TCP AUTH uses one shared environment-configured password and constant-time comparison; it is not a per-user ACL system.

## 3. Request Flow

```text
TCP bytes
  -> frame parser
  -> command validation
  -> command handler
  -> storage/rate-limit operation
  -> persistence for successful mutation
  -> metrics update
  -> response encoder
  -> TCP bytes
```

## 4. Internal Result Types

Handlers should return explicit response types such as simple string, bulk bytes, integer, array, null, or error. Handlers must not manually assemble wire-format bytes.

## 5. Expiration Semantics

- Expiration timestamps use a wall-clock representation when persistence must survive restarts.
- Monotonic time is used for process-local elapsed-time calculations such as rate limiting.
- `GET` and related operations remove an expired key before returning null.
- `TTL` returns a documented sentinel for missing and non-expiring keys.
- Updating a value clears its TTL unless the command explicitly preserves it.

## 6. Atomicity

Commands execute synchronously against in-process state and must not yield midway through a logical mutation. Persistence scheduling occurs only after the in-memory operation succeeds. Durability mode determines whether the response waits for disk confirmation.

## 7. Extensibility

- Add commands by registering handlers rather than editing one large conditional block.
- Keep protocol versioning independent from command implementation.
- Hide persistence behind an interface so append-only and snapshot strategies can coexist.
- Hide time behind a clock abstraction for tests.
- Avoid exposing Python-specific serialized objects on the network or disk.

## 8. Security Design

- Bind locally by default.
- Limit request sizes, connection counts, and command arity.
- Do not use `pickle` for network or persistence data.
- Redact values and credentials from logs.
- Use constant-time secret comparison when authentication is added.
- Document that TLS and authentication are required before untrusted-network use.

## 9. Application Cache-Aside Semantics

- Cache keys include namespace, entity identity, and representation/view: `college:profile:{user_id}:public` and `shop:product:{product_id}:public`.
- Reads follow cache hit, or lease-protected database load on a miss.
- Application writes commit the database first and invalidate the cache afterward.
- Every cached entity has a TTL as a recovery bound for lost invalidation events.
- Values whose representation depends on the requester include the representation or permission scope in the key, or are not cached as shared objects.
- Price shown on browsing pages may be cached. Price charged at checkout is read and validated from the authoritative database transaction.
- The SQLite reference repository stores paise as integers and atomically checks the displayed amount and stock before decrementing inventory. A changed amount returns `price_changed` and reserves nothing.
- If multiple services can update the database, a transactional outbox or change-data-capture consumer will publish invalidations; this is later integration work.

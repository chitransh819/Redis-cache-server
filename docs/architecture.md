# PyScale Architecture

## 1. System Context

```text
Application / CLI / Load Tester
              |
              | binary TCP protocol
              v
       PyScale TCP Server
          |           |
          |           +---- Append-Only Persistence File
          |           +---- Server Metrics (INFO counters/histograms)
          |           +---- Pub/Sub (bounded per-subscriber queues)
          |
          +---- In-Memory Storage + TTL + LRU + Fill Leases
              
Operator / Dashboard
              |
              | HTTP
              v
       FastAPI Management API + Dashboard ---- Metrics Registry
```

## 2. Deployment Units

### MVP

- One PyScale process.
- One optional FastAPI task in the same process, managing the TCP server lifecycle.
- One local persistence volume.
- Optional sample FastAPI application and load generator.

### Later distributed version

- Primary PyScale node receiving writes.
- Replica nodes applying an ordered mutation stream.
- Optional gateway/client routing layer.
- Replication and sharding are not part of MVP acceptance.

## 3. Architectural Boundaries

- Transport handles connections and bytes.
- Protocol handles frame grammar.
- Commands handle validation and orchestration.
- Storage owns data and metadata.
- Persistence owns disk representation and recovery.
- Rate limiting owns token-bucket policy and bounded per-identity state.
- Observability reads metrics without reading secret values.
- Management exposes operational state but cannot bypass storage invariants.

## 4. Data Ownership

The storage engine is the sole authority for keys, values, expiration, and eviction metadata. Persistence is a recovery mechanism, not a second live database. The metrics registry owns aggregate measurements only.

Hash/list/set values are tagged entries in the same authoritative storage engine, so TTL, eviction, memory accounting, and typed AOF recovery apply uniformly. Pub/Sub is process-local and transient; bounded queues isolate publishers from slow subscribers. The management API is read-only and observes state through snapshots. Optional AUTH gates TCP commands with one shared secret; it does not supply per-user identity for rate limiting.

## 5. Failure Model

- Client disconnect: cancel only that connection handler.
- Malformed request: return a protocol error or close the unsafe connection.
- Command failure: return an error without mutating state.
- Persistence write failure: behavior depends on durability policy and must be visible in health status.
- Unexpected server exception: log it, protect other connections where possible, and fail readiness if correctness is uncertain.
- Partial final log record: ignore during recovery and issue a warning.

## 6. Scaling Model

The MVP scales one process through asynchronous I/O and efficient command execution. Multiple independent workers cannot safely share ordinary Python dictionaries. Horizontal scaling therefore requires an explicit replication or sharding design and will not be simulated by merely starting more processes.

## 7. Trust Boundaries

- The TCP port accepts potentially malformed input.
- The management API is operator-only and local by default.
- The persistence directory must not be writable by untrusted users.
- Benchmark clients are separate from production-style clients and must not affect reported server metrics unexpectedly.

## 8. Database Integration Flow

```text
User request
    |
    v
Application service ---- LEASE.GET namespace:{entity}:{id}:{view} ----> PyScale
    |                                                    hit | lease | retry
    |                                                  |
    +---- authorized query by the same entity ID ----> Primary database
    |                                                  |
    +---- LEASE.SET key token value EX ttl ----------> PyScale
    |
    v
Response

Admin update -> commit primary database -> invalidate entity key in PyScale
Checkout     -> authoritative database transaction -> validate price and stock
```

PyScale is not directly connected to a database. The implemented `cache_aside.py` helper leaves database queries, authorization, serialization, and transactions in the application while coordinating leases and invalidation. A later database-specific integration may consume an outbox or change-data-capture stream for updates made outside the application.

The reference `products.py` application adapter uses SQLite as the authoritative product store. Its blocking database calls run in worker threads. Checkout obtains a write transaction, compares the displayed integer-paise price to the current database price, checks available stock, and decrements stock only when both checks pass. A mismatch returns the current database price as `price_changed` without reserving stock.

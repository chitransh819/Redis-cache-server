# PyScale Product Requirements Document

## 1. Product Summary

PyScale is a high-performance, Redis-inspired in-memory key-value server written in Python. It is a college project intended to demonstrate backend engineering skills including asynchronous networking, protocol design, concurrency, caching, expiration, persistence, rate limiting, observability, testing, and performance analysis.

PyScale is an educational implementation, not a drop-in production replacement for Redis.

### Current implementation status

Phase 1 is implemented. Phase 2 includes TTL/LRU limits, optional AOF recovery/compaction, `INFO` counters, generation-safe leases, a database-agnostic cache-aside helper, integer-paise money handling, a SQLite product transaction adapter, price-change results, and connection/command-latency metrics; focused money/checkout/metrics tests now pass. Phase 3 includes token buckets, hashes/lists/sets, Pub/Sub, optional shared-password TCP authentication, FastAPI management/dashboard, Docker files, and a load generator. Focused Phase 3 tests and the full regression suite pass. Docker configuration is statically checked, but Docker runtime could not be exercised because the verification environment has no Docker executable. Phase 4 remains optional.

## 2. Problem Statement

Backend applications repeatedly fetch the same data from databases and can become slow or unavailable during traffic spikes. PyScale provides a low-latency cache and centralized rate limiter that applications can access over TCP.

## 3. Goals

- Build the storage server ourselves using Python and `asyncio`.
- Support multiple concurrent TCP clients.
- Provide useful Redis-like key-value commands.
- Support key expiration and bounded-memory eviction.
- Recover persisted data after a restart.
- Protect APIs with a token-bucket rate limiter.
- Expose operational metrics and a management API.
- Produce repeatable benchmarks with honest hardware and test details.
- Maintain clean documentation and automated tests.

## 4. Non-Goals for the MVP

- Full Redis command compatibility.
- Redis Cluster compatibility.
- Multi-region deployment.
- Strong distributed consistency.
- Running one million requests per second on ordinary hardware.
- Supporting every Redis data type.
- Production-grade security certification.

## 5. Target Users

- Backend developers who need a local cache for demonstrations.
- Students learning networking and distributed-system concepts.
- Evaluators reviewing the implementation and benchmark evidence.

## 6. MVP Functional Requirements

### TCP server

- Listen on a configurable host and port.
- Handle multiple clients concurrently with `asyncio`.
- Parse requests without one client blocking other clients.
- Return consistent success and error responses.
- Close connections cleanly during shutdown.

### Commands

- `PING [message]`
- `SET key value [EX seconds]`
- `SET key value [NX|XX] [EX seconds]`
- `GET key`
- `DELETE key [key ...]`
- `EXISTS key [key ...]`
- `INCR key`
- `DECR key`
- `INCRBY key amount`
- `MSET key value [key value ...]`
- `MGET key [key ...]`
- `EXPIRE key seconds`
- `TTL key`
- `PERSIST key`
- `LEASE.GET key milliseconds`
- `LEASE.SET key token value EX seconds`
- `INFO`

### Storage

- Store byte-safe keys and values in memory.
- Expired keys must never be returned.
- Support lazy expiration and periodic cleanup.
- Enforce configurable memory or item limits.
- Evict least-recently-used entries when the configured limit is reached.

### Persistence

- Append mutating operations to an append-only file.
- Restore state from the log during startup.
- Avoid replaying incomplete or corrupt trailing records.
- Provide a safe atomic compaction mechanism.

### Rate limiting

- Implement token-bucket rate limiting.
- Accept a client/resource identifier, capacity, and refill rate.
- Return allowed/denied state, remaining tokens, and retry information.
- Make each rate-limit decision atomic inside one server process.

### Database cache integration and leases

- Treat the application database as the source of truth and PyScale as a derived cache.
- Cache each entity under a namespaced identity key such as `cache:profile:{user_id}` or `cache:product:{product_id}`; never reuse one global `profile` or `price` key for unrelated records.
- Support cache-aside reads: read PyScale first, fetch the database only on a miss, then cache the database result with a bounded TTL.
- Require write paths to commit the database change before invalidating the corresponding cache key.
- Provide a lease-token workflow so one client loads a missing hot key while other clients wait/retry, preventing a cache stampede.
- Accept a lease fill only when its short-lived token and key generation are still current, preventing a late database response from restoring stale data after invalidation.
- Never use a cached product price as the final payment authority. Checkout must re-read and validate price and stock in the authoritative database transaction.
- Represent prices as integer paise and reject float-based amounts at the money-conversion boundary.
- Provide a reference SQLite product repository that checks displayed price and reserves stock atomically; return a price-changed result without charging when the authoritative value differs.

### Management and observability

- FastAPI management service for health, statistics, and configuration visibility.
- Metrics for commands, errors, active connections, cache hits/misses, latency, memory estimate, expired keys, and evictions.
- No management endpoint may expose stored values by default.

## 7. Future Requirements

- Snapshot persistence.
- Primary-replica synchronization.
- TLS and per-user ACLs.
- Distributed locks and sorted sets.
- Consistent-hashing sharding.
- Web monitoring dashboard.
- Additional data types such as lists and sets.
- Sharding with consistent hashing.
- Change-data-capture or transactional-outbox invalidation when records can be updated outside the main application service.

## 8. Quality Requirements

- Python 3.12 or newer.
- Type hints on public interfaces.
- Unit and integration tests for all commands.
- No known data corruption during clean restart tests.
- Graceful handling of invalid commands and malformed requests.
- Benchmark output must include machine specifications, concurrency, duration, payload size, error rate, throughput, and latency percentiles.

## 9. MVP Acceptance Criteria

- A user can start the server and connect with the supplied CLI client.
- Every MVP command has success, error, and edge-case tests.
- At least 100 concurrent test clients can access the server without corrupted responses.
- TTL behavior is verified using controllable time in tests.
- A restart restores non-expired persisted keys.
- Rate limiting behaves correctly under concurrent requests.
- The repository includes setup instructions and a repeatable benchmark command.
- The project never advertises a throughput result that was not measured.

## 10. Demonstration Scenario

A sample FastAPI product endpoint will first read from a simulated slow data source and then from PyScale. The demonstration will compare latency and throughput before and after caching, show TTL expiration, trigger rate limiting, restart the server to demonstrate recovery, and display metrics.

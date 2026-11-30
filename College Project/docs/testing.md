# PyScale Testing Strategy

## 1. Objectives

- Prove command correctness and error behavior.
- Detect parser bugs caused by fragmented or pipelined TCP input.
- Verify concurrency without relying on timing luck.
- Validate TTL, eviction, persistence, and rate-limit invariants.
- Detect resource leaks and regressions.
- Produce reproducible performance evidence.

## 2. Test Layers

### Unit tests

Test components without opening network ports:

- Protocol encoding and incremental parsing.
- Command validation and arity.
- Storage operations.
- TTL semantics using a fake clock.
- LRU metadata and eviction.
- Token-bucket calculations using a fake monotonic clock.
- Persistence record encoding, checksums, and replay.
- Metrics counters and latency aggregation.
- Exact rupees-to-paise conversion and invalid fractional-paisa inputs.
- SQLite checkout price-change behavior and concurrent stock reservation.

### Integration tests

Start a real server on an operating-system-assigned port and test:

- Connection and clean shutdown.
- Every supported command over TCP.
- Fragmented frames.
- Pipelined commands.
- Multiple concurrent clients.
- Invalid commands and malformed input.
- Request and connection limits.
- Connection totals and command-latency metrics in `INFO`.
- Restart and persistence recovery.
- Management health and metrics endpoints.

### End-to-end tests

- Restart PyScale and validate recovered AOF state (implemented).
- Demonstrate concurrent cache misses produce one lease-protected load (implemented with the database-agnostic helper fixture).
- Prove invalidation rejects a slow stale fill and authorization runs before cache hits (implemented).
- Run PyScale with a future sample FastAPI application (planned).
- Verify future rate-limited clients receive expected denial and retry information (planned).

### Load and performance tests

- Single connection, sequential requests.
- Many connections with fixed concurrency.
- Pipelined requests.
- Read-heavy, write-heavy, mixed, TTL-heavy, and rate-limit workloads.
- Persistence modes tested separately.
- Sustained run and short burst run.

## 3. Required Command Cases

Every command should cover:

- Valid request.
- Missing and excessive arguments.
- Missing keys.
- Empty and binary-safe values where applicable.
- Numeric boundaries and invalid integers.
- Expired keys.
- Interaction with persistence and metrics when applicable.

## 4. Concurrency and Reliability Cases

- Many clients incrementing the same key produce the expected final value.
- Simultaneous expiration and reads never return expired data.
- Disconnecting during a partial request does not affect other clients.
- Slow readers cannot cause unbounded output buffering.
- A failed persistence write is visible and follows configured durability behavior.
- Cancellation during shutdown does not create corrupt complete records.
- Many simultaneous misses for one key grant one active fill lease and cause only one database load in the integration fixture.
- A lease token is single-use, expires on schedule, cannot fill a different key, and is rejected after invalidation.
- A slow loader that read an old database value before an admin update cannot restore it after the cache key is invalidated.
- Separate profile and product IDs never collide in the cache keyspace.
- A checkout integration test ignores a stale display cache value and charges only the database-validated price.

## 5. Persistence Cases

- Empty log startup.
- Replay multiple mutations in order.
- Restore TTL using persisted absolute expiration.
- Ignore a partial trailing record.
- Detect checksum mismatch.
- Do not restore already expired keys as live entries.
- Later: compaction produces equivalent recovered state.

## 6. Performance Test Reporting

Every published result must include:

- CPU model and core count.
- RAM and operating system.
- Python and PyScale versions.
- Server and load-generator placement.
- Command mix and payload sizes.
- Number of connections and pipeline depth.
- Warm-up and measurement duration.
- Requests per second.
- P50, P95, and P99 latency.
- Error count and percentage.
- Persistence and durability settings.

## 7. Test Quality Rules

- Do not use real sleeps when a fake clock can make the test deterministic.
- Allocate temporary ports rather than assuming a fixed port is free.
- Keep unit tests independent of external services.
- Seed randomized and property-based tests and report the seed on failure.
- A performance change is not necessarily a correctness regression; track the two separately.
- Flaky tests must be fixed or quarantined with a documented reason, never repeatedly retried to conceal failure.

## 8. Initial Quality Gate

Before merging an MVP feature:

1. Formatter and linter pass.
2. Type checking passes for the affected package.
3. Unit tests pass.
4. Relevant integration tests pass.
5. Documentation is updated.
6. `docs/memory.md` contains the completed work entry.
7. New technical decisions appear in `docs/descission.md`.

## 9. Phase 3 Acceptance Cases

To run management API tests as well as the core suite, install both optional groups with `python -m pip install -e ".[dev,management]"`. The management API remains an optional runtime dependency for the core server.

Phase 3 acceptance coverage is in `tests/test_phase3.py`: structures (wrong types, binary values, TTL, memory bounds and typed AOF recovery/compaction), token refill/retry/bucket bounds, Pub/Sub channels/unsubscribe/cleanup/backpressure, AUTH valid/invalid/pre-auth behavior, FastAPI health/stats/config secret redaction, deployment configuration assertions, and load-report metadata/percentiles/error accounting. `tests/test_phase2_money_products.py` covers exact money conversion, authoritative concurrent stock reservation, stale-price rejection, cache invalidation, and INFO connection/latency metrics. On 2026-10-18 the full suite passed with 138 tests and 86 subtests, plus Ruff lint/format and AST syntax validation. Docker build/Compose runtime validation remains environment-dependent; Docker was not installed in the verification environment. Do not report a benchmark result unless a meaningful benchmark run is recorded with its machine and workload metadata.

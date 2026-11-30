# PyScale Work Memory

This is the chronological project work log. It must be updated after every completed work item. It records facts about completed work, not speculative plans.

## Entry Template

### YYYY-MM-DD — Work item

**Completed**

- What was changed.

**Verification**

- Tests, reviews, or commands used to verify the work.

**Files affected**

- Important files created or modified.

**Known limitations / next work**

- Remaining limitations or logical follow-up work.

---

## 2026-10-01 — Documentation foundation

**Completed**

- Created the initial documentation set for PyScale.
- Defined product scope, MVP commands, acceptance criteria, technical requirements, UI/UX direction, software design, architecture, engineering rules, decision-record format, and testing strategy.
- Added mandatory instructions for future agents to update this work log after every completed work item.

**Verification**

- Reviewed the documents for consistent naming, MVP scope, component boundaries, and cross-references.
- Confirmed planned functionality is described as planned rather than implemented.

**Files affected**

- `docs/PRD.md`
- `docs/Agents.md`
- `docs/TRD.md`
- `docs/UI-UX.md`
- `docs/design.md`
- `docs/architecture.md`
- `docs/rules.md`
- `docs/memory.md`
- `docs/descission.md`
- `docs/testing.md`

**Known limitations / next work**

- No application code has been implemented yet.
- Dependency versions and final persistence record format will be selected during project scaffolding.
- The next recommended work item is repository scaffolding plus the protocol codec and its unit tests.

---

## 2026-10-03 — Phase 1 implementation and final project relocation

**Completed**

- Implemented the Phase 1 PyScale TCP server, RESP2 parser and encoder, in-memory byte store, command dispatcher, asynchronous client, interactive and one-shot CLI, configuration, packaging metadata, and automated tests.
- Added `PING`, `SET`, `GET`, `DEL`/`DELETE`, and `EXISTS` commands.
- Added fragmented and pipelined request handling, concurrent client handling, request and connection limits, timeouts, command errors, protocol errors, and graceful cleanup.
- Merged the implementation into `C:\Users\chitransh.s\Downloads\Projects\College Project` while retaining this destination documentation set as the project's authoritative specification.

**Verification**

- Before final relocation, the complete suite passed with 95 tests and 86 subtests.
- Ruff lint and format checks passed.
- From the requested Downloads location, the complete suite passed with 95 tests and 86 subtests in 6.65 seconds. Ruff lint and format checks also passed in cache-disabled mode.

**Files affected**

- `pyscale/`
- `tests/`
- `pyproject.toml`
- `README.md`
- `AGENTS.md`
- `docs/Agents.md`
- `docs/memory.md`
- `docs/descission.md`

**Known limitations / next work**

- Phase 1 storage is volatile and belongs to one server process.
- TTL, persistence, LRU eviction, rate limiting, Pub/Sub, management APIs, dashboards, authentication, TLS, replication, and measured performance remain later milestones.
- The next implementation milestone is expiration and conditional `SET` behavior, guided by the PRD, TRD, architecture, rules, decisions, and testing documents in this folder.

---

## 2026-10-03 — Database cache-aside and lease design

**Completed**

- Defined identity-based cache keys for profiles and products.
- Defined database-authoritative cache-aside reads, database-first cache invalidation, bounded TTLs, and checkout price revalidation.
- Added a planned generation-validated lease token workflow to prevent cache stampedes and stale fills from slow database reads.
- Added future outbox/change-data-capture invalidation for updates made outside the application service.

**Verification**

- Reviewed the design against the current Phase 1 command boundary and documented all lease behavior as planned rather than implemented.
- Added required race, token, key-isolation, and checkout-authority test cases to the testing strategy.

**Files affected**

- `docs/PRD.md`
- `docs/TRD.md`
- `docs/design.md`
- `docs/architecture.md`
- `docs/testing.md`
- `docs/descission.md`
- `docs/memory.md`

**Known limitations / next work**

- Lease commands and database integration helpers are not implemented yet.
- Finalize the exact `LEASE.GET` and `LEASE.SET` RESP responses before implementation.
- Phase 2 must first add TTL and invalidation generation support required by safe leases.

---

## 2026-10-03 — Status-aware phases roadmap

**Completed**

- Compared `phases.txt` with the actual command registry, source code, and verified tests.
- Marked Phase 1 as partially implemented instead of complete.
- Preserved all original Phase 1 commitments and separated implemented foundation features from pending `SET` options, multi-key commands, counters, and expiration.
- Expanded Phase 2 with database cache-aside integration, identity-based keys, authorization-aware caching, database-first invalidation, TTL bounds, generation-validated lease tokens, stampede protection, external-writer invalidation, and authoritative checkout validation.
- Retained the existing memory-management, durability, metrics, backend-engineering, and optional advanced roadmap.

**Verification**

- Verified implemented command names directly against `pyscale/commands.py`.
- Used the latest recorded test baseline of 95 passing tests and 86 passing subtests; no application code changed in this documentation work item.
- Reviewed roadmap language so planned features are not represented as implemented.

**Files affected**

- `phases.txt`
- `docs/descission.md`
- `docs/memory.md`

**Known limitations / next work**

- Phase 1 remains incomplete.
- The next coding work should implement the pending Phase 1 features in small tested slices, starting with the clock/expiration model and `SET EX`, `EXPIRE`, `TTL`, and `PERSIST`.

---

## 2026-10-03 — Advanced storage, expiration, limits, metrics, and leases

**Completed**

- Implemented `SET EX/NX/XX`, `MSET`, `MGET`, `INCR`, `DECR`, `INCRBY`, `EXPIRE`, `TTL`, and `PERSIST` with signed 64-bit validation and atomic error behavior.
- Added lazy expiration, a deterministic fake clock, item/payload-memory limits, `noeviction` and `allkeys-lru` policies, and bounded background-cleanup primitives.
- Finalized and implemented `LEASE.GET` and generation-validated, single-use `LEASE.SET` responses.
- Added storage/command metrics and the `INFO` command.

**Verification**

- `python -m pytest tests\\test_storage_commands.py tests\\test_phase2_storage.py -q -p no:cacheprovider` passed: 46 tests.
- Ruff formatting was applied to the changed Python and test files.

**Files affected**

- `pyscale/clock.py`
- `pyscale/storage.py`
- `pyscale/commands.py`
- `tests/test_storage_commands.py`
- `tests/test_server.py`
- `tests/test_phase2_storage.py`

**Known limitations / next work**

- Append-only persistence and restart recovery are not implemented yet.
- The server does not yet run periodic expiry cleanup or expose the new storage limits through CLI configuration.
- Database cache-aside helpers and their integration tests remain next.

---

## 2026-10-03 — AOF recovery and server maintenance

**Completed**

- Added a versioned, checksummed, binary-safe JSON-lines append-only file with `always`, `everysec`, and OS-buffered durability modes.
- Added startup replay, absolute-TTL recovery, safe truncation of a partial trailing record, checksum failure detection, and atomic compaction.
- Kept disk reads, writes, flushes, fsync, and compaction off the asyncio event loop.
- Added server CLI/configuration for limits, eviction, expiry cleanup, AOF path, durability, and compaction threshold; added bounded periodic expiry cleanup.

**Verification**

- `python -m pytest tests\\test_persistence.py tests\\test_cache_aside.py tests\\test_phase2_storage.py -q -p no:cacheprovider` passed: 19 tests.
- The persistence suite includes a real server restart/recovery test.
- Ruff lint passed for `pyscale` and `tests` after import correction.

**Files affected**

- `pyscale/persistence.py`
- `pyscale/server.py`
- `pyscale/storage.py`
- `tests/test_persistence.py`
- `tests/test_server.py`

**Known limitations / next work**

- Persistence stores final per-key mutation states rather than original client command frames.
- AOF is optional and disabled unless `--aof-path` is supplied.
- Documentation and full-suite verification remain before handoff.

---

## 2026-10-03 — Database cache-aside integration helper

**Completed**

- Added escaped identity/view cache-key construction, authorization-before-cache access, lease-coordinated loading, bounded retry, database-first invalidation, and a database-authoritative checkout boundary.
- Added concurrency tests proving one database load for simultaneous misses and a race test proving invalidation rejects a slow stale fill.
- Added tests for ID/view isolation, authorization on hits, database-first event order, and ignoring a stale display price at checkout.

**Verification**

- Cache-aside tests passed as part of the 19-test Phase 2 targeted suite.
- Ruff lint passed for the helper and tests.

**Files affected**

- `pyscale/cache_aside.py`
- `tests/test_cache_aside.py`

**Known limitations / next work**

- The helper is database-agnostic and intentionally does not include a MongoDB/PostgreSQL driver.
- External writers still need an application outbox or CDC consumer to call invalidation.
- Full documentation alignment and complete regression testing remain.

---

## 2026-10-03 — Phase 1 completion and Phase 2 partial implementation verification

**Completed**

- Added real-TCP coverage for advanced commands, lease responses, metrics, and 500 concurrent atomic increments.
- Ensured persistence records LRU eviction side effects as well as the requested write, so evicted keys do not reappear after restart.
- Updated `README.md`, `phases.txt`, PRD, TRD, design, architecture, and testing documentation to distinguish implemented work from remaining Phase 2/3 features.
- Marked Phase 1 implemented and Phase 2 partially implemented. Remaining Phase 2 work is concrete minor-unit money enforcement, a real product database transaction adapter with price/stock locking and explicit price-change response, plus connection/latency metrics.

**Verification**

- Complete suite: `python -m pytest -q -p no:cacheprovider` passed with 123 tests and 86 subtests in 16.97 seconds.
- `python -m ruff check .` passed after import ordering was corrected.
- `python -m ruff format --check .` passed for all 16 Python files.
- `python -m compileall -q pyscale` passed.

**Files affected**

- `pyscale/`
- `tests/`
- `README.md`
- `phases.txt`
- `docs/PRD.md`
- `docs/TRD.md`
- `docs/design.md`
- `docs/architecture.md`
- `docs/testing.md`
- `docs/memory.md`
- `docs/descission.md`

**Known limitations / next work**

- Phase 2 is not complete: connection/latency metrics and the concrete payment/database policy items above remain.
- Rate limiting, data structures, Pub/Sub, management API/dashboard, authentication, Docker, benchmarks, and distributed features remain Phase 3/4 work.
- No throughput claim has been measured.

---

## 2026-10-03 — Delivery to requested College Project folder

**Completed**

- Synced the verified implementation, tests, roadmap, README, and authoritative `docs` updates into `C:\\Users\\chitransh.s\\Downloads\\Projects\\College Project` without deleting unrelated destination files.
- Excluded Python bytecode and tool cache directories from the delivered project sync.

**Verification**

- From the requested Downloads project root, `python -m ruff check .` passed.
- From the requested Downloads project root, `python -m ruff format --check .` passed for all 16 Python files.
- From the requested Downloads project root, `python -m pytest -q -p no:cacheprovider` passed with 123 tests and 86 subtests in 22.42 seconds.

**Files affected**

- `C:\\Users\\chitransh.s\\Downloads\\Projects\\College Project`

**Known limitations / next work**

- The remaining roadmap limitations are unchanged from the preceding entry.

---

## 2026-10-13 — Implement remaining Phase 2 money, checkout, and metrics behavior

**Completed**

- Added exact rupees-to-paise and paise-to-rupees helpers; float money inputs and sub-paisa amounts are rejected.
- Added a SQLite product repository with integer-paise prices and an authoritative `BEGIN IMMEDIATE` checkout that checks current price and stock and decrements inventory atomically.
- Added explicit `price_changed`, `not_found`, `out_of_stock`, and `success` checkout results. Price mismatch returns the current database price and leaves stock unchanged.
- Added `ProductService` to combine cache-aside product reads, database-first admin price updates/invalidation, and authoritative checkout.
- Added active/total/rejected connection counts and bounded per-command handler latency histograms to `INFO`.
- Updated roadmap and product/technical/design documentation. Phase 2 code requirements are implemented, with new targeted automated coverage still pending.

**Verification**

- `python -m ruff check pyscale` passed.
- `python -m ruff format --check pyscale` passed for all 12 source modules.
- The latest full test baseline remains 123 tests and 86 subtests from 2026-10-03. Tests were not run for this work item; the roadmap records coverage for new money, checkout, and connection/latency metrics as pending.

**Files affected**

- `pyscale/money.py`
- `pyscale/products.py`
- `pyscale/metrics.py`
- `pyscale/commands.py`
- `pyscale/server.py`
- `README.md`
- `phases.txt`
- `docs/PRD.md`
- `docs/TRD.md`
- `docs/architecture.md`
- `docs/design.md`
- `docs/testing.md`
- `docs/descission.md`
- `docs/memory.md`

**Known limitations / next work**

- Add and run focused automated tests for money parsing, concurrent SQLite checkout, price-change/no-stock-decrement behavior, ProductService cache invalidation, and INFO connection/latency fields before marking every Phase 2 item `[x]`.
- SQLite is a local demonstration adapter. It does not handle payment capture, refunds, currency conversion, or distributed database deployments.
- Connection and command handler metrics are not end-to-end request latency and do not provide exact percentiles.

---

## 2026-10-14 — Implement Phase 3 backend engineering features

**Completed**

- Added a bounded, monotonic-clock token-bucket limiter exposed through `RATE.LIMIT` with allowed/denied, remaining milli-tokens, and retry milliseconds.
- Added binary-safe hash, list, and set commands using typed storage entries and `WRONGTYPE` protection. Updated AOF records to version 2 with type tags while retaining version-1 string recovery.
- Added TCP Pub/Sub with per-subscriber bounded queues, unsubscribe/cleanup behavior, dropped-message metrics, and an `AsyncClient` subscription/read API.
- Added optional shared-password TCP AUTH using constant-time comparison and environment-based configuration; the client reads the same environment variable and authenticates on connect.
- Added optional FastAPI/Uvicorn management endpoints (`/health/live`, `/health/ready`, `/stats`, `/metrics`, `/config`) and a polling dashboard. Configuration output does not disclose the password.
- Added a non-root Docker image and Compose setup with localhost-only host ports, required environment secret, and named AOF data volume.
- Added `load_test.py`, a persistent asyncio SET+GET payload-check workload reporting machine/runtime details, successful and attempted operations, throughput, P50/P95/P99 pair latency, errors, and error percentage. No benchmark was run and no performance result is claimed.
- Updated Phase 3 status, usage guidance, requirements, architecture/design, UI/UX, and decision records. Phase 4 remains optional.

**Verification**

- Ruff lint passed with `python -m ruff check --no-cache .` after fixes.
- Ruff formatting check passed with `python -m ruff format --check --no-cache .` after the final documentation/code adjustments.
- Parsed all source Python files and the benchmark script with `ast.parse` (read-only syntax validation).
- Automated tests were not added or run in this work item; current development instructions prohibit doing so unless requested. The previous verified full-suite baseline is from 2026-10-03 and does not cover Phase 3 or the latest Phase 2 additions.
- Docker build, management API runtime, Pub/Sub integration, and load generation were not executed. The Downloads project folder denies writes to generated cache directories, so checks were run without Ruff caches and without writing bytecode.

**Files affected**

- `pyscale/storage.py`, `pyscale/persistence.py`, `pyscale/commands.py`, `pyscale/ratelimit.py`, `pyscale/server.py`, `pyscale/client.py`, `pyscale/metrics.py`, `pyscale/management.py`
- `pyproject.toml`, `Dockerfile`, `.dockerignore`, `docker-compose.yml`, `load_test.py`
- `README.md`, `phases.txt`, `docs/PRD.md`, `docs/TRD.md`, `docs/UI-UX.md`, `docs/design.md`, `docs/architecture.md`, `docs/testing.md`, `docs/descission.md`, `docs/memory.md`

**Known limitations / next work**

- Phase 3 is implemented in code but remains `[~]` pending focused tests and runtime verification; Phase 2 targeted coverage also remains pending.
- Auth uses one shared password; no TLS or user ACL. Rate limiting is per caller-supplied identity and local to one process. Pub/Sub is transient and may drop messages for slow subscribers.
- The load generator is a simple SET+GET workload, not a production traffic model. Optional RAM reporting requires `psutil`; without it RAM is explicitly unavailable.
- Next: add/run Phase 2 and Phase 3 test coverage, then build/run Compose locally and record an honest benchmark with complete machine/workload metadata.

---

## 2026-10-18 — Complete Phase 2/3 automated acceptance coverage

**Completed**

- Added Phase 3 tests for binary-safe hash/list/set commands, wrong-type errors, expiration and bounded-memory failures; typed collection AOF recovery/compaction and version-1 string log compatibility; token refill/retry/input validation/bucket bound; Pub/Sub multi-channel publish/unsubscribe/cleanup and queue overflow; password-auth valid/invalid/pre-auth behavior; management API health, stats, dashboard, and secret redaction; deployment configuration invariants; and load report metadata/percentile/error fields.
- Added Phase 2 regression coverage for exact rupees/paise conversion, float/fraction rejection, concurrent SQLite stock reservation, stale-price checkout rejection without decrementing stock, ProductService cache invalidation, and `INFO` connection/latency counters.
- Fixed a Phase 3 TCP regression found by the original suite: RESP null (`None`) is a real response frame, so subscription response suppression now uses an explicit flag instead of skipping every `None` result. Fixed CLI argument compatibility for callers that supply a Namespace without the newer optional password field. Added a Python `AsyncClient.unsubscribe()` helper.
- Updated Phase 2 and Phase 3 roadmap markers and acceptance docs based on the passing coverage.

**Verification**

- Full suite passed: `python -m pytest -q -p no:cacheprovider` — **138 passed, 86 subtests passed**.
- Ruff lint passed: `python -m ruff check --no-cache .`.
- Ruff formatting passed: `python -m ruff format --check --no-cache .` (24 files).
- AST syntax validation parsed 24 Python files across `pyscale/`, `tests/`, and `load_test.py`.
- Phase 3 tests include an 80 ms local loopback load-generator smoke workload; this is functional validation only, not a publishable performance benchmark.
- Docker configuration invariants are covered with static tests. Docker is not installed in this environment, so image build and Compose startup could not be exercised.
- The project directory requires elevated write access for persistence/SQLite test fixtures and Ruff formatting; test execution completed with that scoped access. Docker runtime remains the only Phase 3 environment-level check unavailable here.

**Files affected**

- `pyscale/server.py`, `pyscale/client.py`
- `tests/test_phase3.py`, `tests/test_phase2_money_products.py`
- `phases.txt`, `README.md`, `docs/PRD.md`, `docs/testing.md`, `docs/memory.md`

**Known limitations / next work**

- Phase 2 and Phase 3 code and automated test gates are complete. Docker runtime validation should be performed on a host with Docker installed; static Dockerfile/Compose configuration assertions pass here.
- No real-world throughput result is claimed. Run `load_test.py` under a documented workload/hardware setup before including numbers in a presentation.
- Phase 4 features (sorted sets, locks, snapshots, replication, and sharding) remain optional and unimplemented.

**Delivery**

- Synced the implementation and updated documentation to `C:\\Users\\chitransh.s\\Downloads\\Projects\\College Project`, the project's requested location.
- Removed temporary SQLite files created during the initial check attempt; no generated database files are part of the project deliverable.

# PyScale Decision Log

The filename `descission.md` is retained because it was explicitly requested. This document records architectural and technical decisions. New decisions are appended; old decisions are not silently rewritten. Replaced decisions should be marked superseded and linked to the replacement.

## Decision Entry Template

### DEC-XXX: Title

- **Date:** YYYY-MM-DD
- **Status:** Proposed | Accepted | Superseded
- **Context:** What required a decision?
- **Decision:** What was selected?
- **Reasons:** Why was it selected?
- **Alternatives considered:** What else was evaluated?
- **Consequences:** What benefits, limitations, and future work follow?

---

## DEC-001: Use Python 3.12+

- **Date:** 2026-10-01
- **Status:** Accepted
- **Context:** The project is intended to showcase modern Python backend engineering.
- **Decision:** Use Python 3.12 or newer.
- **Reasons:** Modern typing and asyncio support, strong ecosystem, and alignment with the learning objective.
- **Alternatives considered:** Go and Rust would likely offer higher raw throughput but would not meet the Python-focused objective.
- **Consequences:** Performance must be measured honestly, and CPU-heavy work may require process isolation or native components in future versions.

## DEC-002: Use asyncio for the core TCP server

- **Date:** 2026-10-01
- **Status:** Accepted
- **Context:** The server needs many concurrent, mostly I/O-bound connections.
- **Decision:** Build the TCP transport using the Python standard library's `asyncio` streams initially.
- **Reasons:** It demonstrates asynchronous Python directly, avoids a framework in the core server, and provides backpressure primitives.
- **Alternatives considered:** Thread-per-connection, multiprocessing, Twisted, and raw selector APIs.
- **Consequences:** Blocking work must be kept off the event loop, and multi-core scaling will require an explicit architecture.

## DEC-003: Use a documented RESP2-compatible subset

- **Date:** 2026-10-01
- **Status:** Accepted for MVP design
- **Context:** A robust, binary-safe framing format is required for TCP requests and responses.
- **Decision:** Implement the subset of RESP2 needed by PyScale commands and document any incompatibilities.
- **Reasons:** Length-prefixed messages handle arbitrary bytes and fragmented network reads, while existing Redis clients can potentially aid testing.
- **Alternatives considered:** Newline-delimited text, JSON lines, MessagePack, and a custom binary protocol.
- **Consequences:** The parser requires careful incremental tests. The project must not claim complete Redis compatibility.

## DEC-004: Keep primary data in process memory

- **Date:** 2026-10-01
- **Status:** Accepted
- **Context:** PyScale is an in-memory cache and should not depend on an external database for normal reads and writes.
- **Decision:** Use purpose-owned in-process Python data structures behind a storage-engine interface.
- **Reasons:** Low latency, educational visibility, and independence from Redis, MongoDB, or PostgreSQL.
- **Alternatives considered:** MongoDB, PostgreSQL, SQLite, and Redis as the live data store.
- **Consequences:** One process owns authoritative live state. Horizontal scaling requires future replication or sharding rather than shared dictionaries.

## DEC-005: Use append-only persistence before snapshots

- **Date:** 2026-10-01
- **Status:** Accepted for MVP design
- **Context:** The server should recover state after restart while keeping the first persistence design understandable.
- **Decision:** Record successful mutations in a versioned append-only log and replay it at startup.
- **Reasons:** It is easier to reason about and test incrementally than a full snapshot-plus-log design.
- **Alternatives considered:** No persistence, periodic JSON snapshots, SQLite, and MongoDB.
- **Consequences:** Log size grows until compaction is added, and durability settings affect latency.

## DEC-006: Use FastAPI only for management HTTP endpoints

- **Date:** 2026-10-01
- **Status:** Accepted
- **Context:** Operators need familiar HTTP health, statistics, and metrics endpoints, while the core project must demonstrate direct networking.
- **Decision:** Use FastAPI for the management plane, not the key-value data plane.
- **Reasons:** Clear API documentation and validation without hiding the TCP server implementation.
- **Alternatives considered:** Flask, Django, and implementing HTTP manually.
- **Consequences:** FastAPI becomes a dependency, but storage and protocol code must remain usable without it.

## DEC-007: Do not use MongoDB in the initial architecture

- **Date:** 2026-10-01
- **Status:** Accepted
- **Context:** A database choice was needed for persisted state and operational metadata.
- **Decision:** Do not introduce MongoDB for the MVP.
- **Reasons:** The project's purpose is to implement the cache and persistence engine. MongoDB would hide those learning outcomes and add operational complexity without a current requirement for document queries.
- **Alternatives considered:** MongoDB for values or metrics, PostgreSQL, and SQLite.
- **Consequences:** Persistence and recovery are project-owned. A separate database can be reconsidered if a future dashboard requires durable user accounts or benchmark history.

## DEC-008: Use pytest-based testing

- **Date:** 2026-10-01
- **Status:** Accepted
- **Context:** The project needs deterministic unit, integration, and concurrency tests.
- **Decision:** Use Pytest with async support and small custom test helpers.
- **Reasons:** Readable parametrization, fixtures, async ecosystem, and widespread Python usage.
- **Alternatives considered:** `unittest` and ad hoc scripts.
- **Consequences:** Test dependencies must be pinned, and tests must not depend on execution order.

## DEC-009: Phase 1 implementation boundary

- **Date:** 2026-10-03
- **Status:** Accepted
- **Context:** The complete product roadmap includes expiration, eviction, persistence, rate limiting, Pub/Sub, monitoring, and distribution, but the first executable milestone needs a precise reviewable boundary.
- **Decision:** Phase 1 implements an asyncio TCP server, a bounded binary-safe RESP2 subset, volatile in-process byte storage, a persistent asynchronous client, and `PING`, `SET`, `GET`, `DEL`/`DELETE`, and `EXISTS`. It supports fragmented and pipelined requests, concurrent clients, timeouts, resource limits, and graceful shutdown. Later roadmap features remain planned.
- **Reasons:** A small dependable server establishes the networking, protocol, state, and testing foundation required by every later feature.
- **Alternatives considered:** Implement TTL, persistence, Pub/Sub, dashboards, and replication in the first milestone; expose an HTTP-only API instead of building the storage protocol.
- **Consequences:** Phase 1 data disappears on restart and is local to one process. Passing concurrency tests does not establish a throughput benchmark or distributed operation.

## DEC-010: Final project location and documentation authority

- **Date:** 2026-10-03
- **Status:** Accepted
- **Context:** The project was initially implemented in the Codex workspace, while the user requires the final project in their Downloads projects directory, which already contains the approved documentation set.
- **Decision:** Use `C:\Users\chitransh.s\Downloads\Projects\College Project` as the only project root. Preserve and update its `docs` directory as the authoritative source for product requirements, technical requirements, architecture, rules, memory, decisions, UI/UX, design, and testing strategy.
- **Reasons:** One project root prevents code and documentation from diverging and places the project in the user's requested development directory.
- **Alternatives considered:** Keep a second copy in the Codex workspace; overwrite the existing destination documentation with a separate version; nest the project under an additional `pyscale` directory.
- **Consequences:** Future work must begin by reading the destination project's root `AGENTS.md` and relevant `docs` files. The temporary Codex workspace copy is removed only after destination verification succeeds.

## DEC-011: Cache-aside integration with generation-validated leases

- **Date:** 2026-10-03
- **Status:** Accepted for Phase 2 design
- **Context:** Applications need separate cached profiles/products, bounded staleness after database updates, protection from many clients loading the same missing key, and protection from a slow old database read overwriting a newer invalidation.
- **Decision:** The application uses identity-based namespaced keys and treats its database as authoritative. Reads use cache-aside with TTL. Writes commit the database first, then invalidate the entity key. PyScale will add a short-lived, opaque, single-use fill lease tied to the key's generation. Invalidation advances that generation, making pre-update tokens invalid. Checkout always revalidates price and stock in the primary database transaction.
- **Reasons:** Identity keys isolate records. TTL bounds missed invalidations. Database-first invalidation avoids caching an uncommitted write. A generation-validated lease prevents cache stampedes and the stale-set race where a slow loader restores old data after an update.
- **Alternatives considered:** One global `profile` or `price` key; TTL alone; an ordinary distributed lock without stale-fill rejection; updating the cache before the database; using cache price as payment authority; coupling PyScale directly to one database product.
- **Consequences:** The application must construct keys and perform database access. Lease state consumes bounded memory and requires deterministic expiry tests. The proposed `LEASE.GET`/`LEASE.SET` wire contract remains to be finalized before code implementation. External database writers eventually require an outbox or change-data-capture invalidation path.

## DEC-012: Make phases.txt the status-aware delivery roadmap

- **Date:** 2026-10-03
- **Status:** Accepted
- **Context:** The original phase list described planned features without distinguishing implemented work from pending work. This made the partial Phase 1 implementation appear complete and did not contain the newly agreed database cache-aside and lease requirements.
- **Decision:** Keep the original Phase 1 commitments, explicitly mark their implementation status, retain Phase 2 cache/durability work, and add database integration, namespaced keys, invalidation, generation-validated leases, and payment-authority requirements to Phase 2. Use `[x]`, `[~]`, and `[ ]` markers and update them only with test evidence.
- **Reasons:** A status-aware roadmap makes the actual project state reviewable and prevents planned functionality from being presented as implemented.
- **Alternatives considered:** Move unfinished Phase 1 items silently into Phase 2; mark Phase 1 complete because its networking foundation works; replace the original roadmap with only the currently implemented commands.
- **Consequences:** Phase 1 remains officially incomplete until advanced string operations, counters, expiration commands, lazy expiry, and their tests pass. `phases.txt` must be updated alongside `memory.md` whenever a roadmap item changes status.

## DEC-013: Use lazy TTL, payload accounting, and bounded allkeys LRU

- **Date:** 2026-10-03
- **Status:** Accepted
- **Context:** Phase 1 requires deterministic expiration and Phase 2 requires bounded memory with a clear eviction contract.
- **Decision:** Store absolute wall-clock expiry timestamps, remove expired keys lazily on access and through a bounded periodic cleanup hook, and inject a clock for tests. Account memory as key bytes plus value bytes. Support `noeviction` and exact access-ordered `allkeys-lru`; reject a write atomically when it cannot fit.
- **Reasons:** The contract is understandable, deterministic, and uses only standard-library data structures. Payload accounting is stable across Python versions even though it is not total process RSS.
- **Alternatives considered:** Per-key timer tasks, approximate sampled LRU, Python object-size accounting, and unbounded storage.
- **Consequences:** `memory_bytes` is an educational payload metric rather than total RAM. Cleanup work is bounded and expired entries can remain physically allocated until access or a cleanup cycle.

## DEC-014: Finalize the custom lease wire contract

- **Date:** 2026-10-03
- **Status:** Accepted
- **Context:** Safe cache-aside filling needs one loader, retry guidance, cache-hit delivery, and rejection of a stale database result.
- **Decision:** `LEASE.GET key milliseconds` returns `[VALUE, value]`, `[LEASE, opaque-token]`, or `[RETRY, milliseconds]` as a RESP array. `LEASE.SET key token value EX seconds` returns `OK` or `STALE`. Tokens are random, short-lived, single-use, bound to one key and its invalidation generation, and never logged.
- **Reasons:** Tagged arrays are binary safe, explicit for clients, and can carry retry duration without another round trip. Generation binding closes the invalidate-while-loading race.
- **Alternatives considered:** A lock-only command, nil responses with implicit meaning, client-generated tokens, and TTL-only stampede protection.
- **Consequences:** These commands are PyScale extensions rather than Redis compatibility claims. Applications must apply bounded retry/backoff and treat `STALE` as a rejected fill.

## DEC-015: Persist checksummed final key states in a versioned AOF

- **Date:** 2026-10-03
- **Status:** Accepted
- **Context:** Restart recovery must preserve binary keys/values and absolute expiration, detect corruption, avoid pickle, and keep blocking disk work off the event loop.
- **Decision:** Append one canonical JSON-lines envelope per changed key. Each version-1 record stores base64 key/value bytes, operation, optional absolute expiry, and a SHA-256 checksum. Disk operations run through `asyncio.to_thread`. Recovery truncates only an incomplete final line, rejects corrupt complete records, and compaction fsyncs a temporary file before atomic replacement.
- **Reasons:** Final-state records make every supported mutation recoverable without re-executing custom lease logic. JSON/base64 is inspectable and safe for untrusted durable data; checksums distinguish corruption from a crash-truncated tail.
- **Alternatives considered:** Logging original RESP commands, pickle, SQLite, snapshots only, and synchronous writes on the event loop.
- **Consequences:** The log can contain repeated states until compaction. Payloads are larger than a custom binary format. `always` durability has higher latency, while `everysec` and OS-buffered modes accept documented loss windows.

## DEC-016: Keep database integration generic and authorization outside cached values

- **Date:** 2026-10-03
- **Status:** Accepted
- **Context:** The project needs to demonstrate real database caching without coupling the cache server to MongoDB or returning private data merely because it is cached.
- **Decision:** Provide a database-agnostic async cache-aside helper. Applications build escaped namespace/entity/ID/view keys, run authorization before every cache lookup, load from their authoritative database only while holding a PyScale fill lease, commit database writes before invalidation, and run checkout price/stock work entirely in the database transaction.
- **Reasons:** This works with PostgreSQL, MongoDB, or another primary store while preserving identity separation, access control, stale-fill rejection, and financial correctness.
- **Alternatives considered:** Embedding a database driver in PyScale, globally shared profile/price keys, caching authorization decisions indefinitely, and accepting cached display price during payment.
- **Consequences:** Application code remains responsible for serialization, database transactions, permissions, TTL selection, and external-writer outbox/CDC delivery.

## DEC-017: Declare Phase 1 complete and Phase 2 partial

- **Date:** 2026-10-03
- **Status:** Accepted
- **Context:** Advanced strings, deterministic TTL, real-TCP operation, limits, LRU, AOF recovery, metrics, leases, and cache-aside races now have implementation and automated evidence, while several payment-policy and observability items remain.
- **Decision:** Mark every Phase 1 roadmap item implemented. Mark Phase 2 partially implemented and preserve item-level `[x]`, `[~]`, and `[ ]` status rather than declaring the whole phase complete.
- **Reasons:** The full suite passes with 123 tests and 86 subtests, including real TCP and concurrency behavior. Honest partial status prevents a generic checkout callback or design-only outbox guidance from being presented as a concrete production database/payment implementation.
- **Alternatives considered:** Leave Phase 1 marked partial despite completed requirements; declare Phase 2 complete based on infrastructure features alone; move unfinished policy work silently to Phase 3.
- **Consequences:** College demonstrations can accurately showcase the implemented backend-engineering features. Completion of Phase 2 still requires the explicitly unmarked/partial roadmap items and their tests.

## DEC-018: Use integer paise and SQLite for the reference product checkout

- **Date:** 2026-10-13
- **Status:** Accepted
- **Context:** The Phase 2 demonstration needs to show that a cached product price cannot authorize a payment and that concurrent checkouts cannot oversell inventory.
- **Decision:** Represent prices as integer paise. Provide a standard-library SQLite repository whose checkout uses `BEGIN IMMEDIATE`, compares the displayed paise amount to the current database value, checks stock, and decrements stock in the same transaction. A mismatch returns `price_changed` and makes no stock change. Expose the repository through an async facade that moves blocking SQLite work to worker threads.
- **Reasons:** SQLite requires no external service or runtime dependency and is suitable for a local college demo. Integer minor units avoid binary floating-point money errors. The write transaction serializes stock checks and updates.
- **Alternatives considered:** MongoDB/PostgreSQL drivers, floats for rupees, and treating cache contents as the payment authority.
- **Consequences:** The adapter demonstrates an authoritative transaction but does not claim to be a payment processor. Production deployments may replace the repository with a database-specific implementation. The latest behavior still needs targeted automated coverage before roadmap completion.

## DEC-019: Keep operational latency metrics bounded and label their scope

- **Date:** 2026-10-13
- **Status:** Accepted
- **Context:** Operators need basic connection and latency visibility without unbounded memory growth or a false claim that handler time represents full network latency.
- **Decision:** Count active, accepted, and rejected TCP connections. Record per-command execution latency into fixed millisecond histogram buckets plus count, sum, and max aggregates. Expose these fields in `INFO` and retain no individual samples.
- **Reasons:** Fixed buckets keep memory bounded regardless of request volume and identify the measured interval clearly.
- **Alternatives considered:** Retaining every sample for later percentile calculation, adding a new monitoring dependency, and reporting command execution time as request latency.
- **Consequences:** Histograms describe synchronous command-handler execution only; they exclude parsing, network transfer, persistence waits, and client-observed end-to-end latency. Percentiles require bucket estimation or an external metrics collector.

## DEC-020: Implement Phase 3 as bounded single-process backend features

- **Date:** 2026-10-14
- **Status:** Accepted
- **Context:** The recommended backend-engineering milestone needs rate limiting, Redis-inspired data structures, Pub/Sub, management visibility, optional authentication, deployment, and repeatable performance measurement without undermining the existing storage/persistence boundaries.
- **Decision:** Keep token buckets and Pub/Sub process-local and bounded; represent hash/list/set data as typed entries owned by `MemoryStore`; store typed values in version-2 AOF records while accepting version-1 records as strings; make FastAPI/Uvicorn optional dependencies; gate TCP commands with an optional shared password sourced from an environment variable; provide localhost-bound Compose ports and a separate asyncio SET+GET benchmark script.
- **Reasons:** The core server remains usable with the standard library, all key types share TTL/eviction/accounting/persistence ownership, and optional operator dependencies do not affect the core import path. Bounded queues and bucket maps limit state growth. Environment secrets avoid placing a password in command-line history.
- **Alternatives considered:** Introduce a database or external Redis; add a mandatory web framework; use one untyped serialized blob with no type checks; synchronously write to all Pub/Sub clients; treat rate-limit identity as a cryptographically verified user; claim distributed semantics; publish an unmeasured RPS target.
- **Consequences:** Pub/Sub, rate limits, and auth are educational single-process/shared-secret mechanisms, not production ACL/distributed services. Slow subscriber messages may be dropped. Version-1 AOF compatibility must be retained. New behavior still requires focused automated coverage and runtime validation before the roadmap can mark Phase 3 complete. Phase 4 remains optional and is not included in this implementation.

## DEC-021: Distinguish suppressed Pub/Sub replies from RESP null values

- **Date:** 2026-10-18
- **Status:** Accepted
- **Context:** Pub/Sub subscribe/unsubscribe writes acknowledgement frames directly, but the existing protocol uses Python `None` to represent a valid RESP null bulk reply (for example, a failed conditional `SET NX`).
- **Decision:** Keep the response value unchanged and use a separate explicit `suppress_response` flag only for commands whose acknowledgements were already emitted.
- **Reasons:** Protocol values should retain their existing meaning; transport control flow must not overload a valid protocol datum.
- **Alternatives considered:** Replace `None` with a new public sentinel across the protocol, encode subscription acknowledgements through the regular reply path, or skip all `None` responses.
- **Consequences:** Ordinary missing/null replies remain wire-compatible while Pub/Sub can emit its own connection-level acknowledgements. Regression coverage now checks both the legacy conditional-write behavior and Pub/Sub lifecycle.

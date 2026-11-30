# PyScale Project Rules

## Engineering Rules

1. Correctness comes before performance optimization.
2. The cache engine must be implemented by this project; do not use Redis internally.
3. Core commands must not depend on FastAPI.
4. Blocking I/O must not run directly on the event loop.
5. Every behavior change requires relevant automated tests.
6. Public Python interfaces use type hints.
7. Protocol and persistence formats must be documented and versioned.
8. Never use `pickle` for untrusted or durable data.
9. Avoid adding a dependency when the standard library provides a clear solution.
10. Pin third-party dependency versions used by builds and tests.

## Performance Rules

1. Never publish invented, estimated, or cherry-picked throughput as measured performance.
2. Record hardware, OS, Python version, payload, connections, duration, warm-up, and errors.
3. Report latency percentiles as well as requests per second.
4. Read and validate complete responses during load tests.
5. Compare equivalent workloads.
6. Preserve raw benchmark output where practical.

## Git and Change Rules

1. Keep commits focused and descriptive.
2. Do not commit secrets, local environments, cache folders, logs, or benchmark dumps that are too large.
3. Do not overwrite unrelated user changes.
4. Update documentation in the same change as the behavior it describes.

## Documentation Rules

1. Update `docs/memory.md` after every completed work item.
2. Record every material decision in `docs/descission.md`.
3. Update the PRD when scope or acceptance criteria change.
4. Update architecture and design documents when component boundaries change.
5. Mark planned functionality clearly; do not document it as already implemented.

## Security Rules

1. Bind services to localhost unless remote access is explicitly configured.
2. Never log stored values, tokens, passwords, or full credentials.
3. Validate lengths, numeric ranges, and command arity before execution.
4. Set connection and request limits.
5. Do not advertise the MVP for exposure to the public internet.

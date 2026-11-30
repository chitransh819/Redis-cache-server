# PyScale UI/UX Specification

## 1. Interfaces

PyScale has three user interfaces:

1. A command-line client for developers.
2. An optional HTTP management API for operations.
3. A local monitoring dashboard polling aggregate server statistics.

The TCP storage server itself is a machine interface and does not require a graphical UI.

## 2. CLI Experience

Example session:

```text
$ pyscale-cli --host 127.0.0.1 --port 6380
127.0.0.1:6380> SET student "backend engineer" EX 60
OK
127.0.0.1:6380> GET student
"backend engineer"
127.0.0.1:6380> TTL student
54
```

Requirements:

- Show the connected address in the prompt.
- Provide command history and keyboard-friendly editing where practical.
- Distinguish strings, integers, nulls, arrays, and errors.
- Print connection failures with a useful recovery suggestion.
- Never print a Python traceback for normal user errors.
- Support a non-interactive mode for scripts.

## 3. Dashboard Information Architecture

### Overview

- Server status and uptime
- Current requests per second
- P50/P95/P99 latency
- Active client connections
- Memory usage and configured limit
- Cache hit rate
- Error rate

### Keys

- Total keys
- Expiring versus persistent keys
- Expiration and eviction rate
- Key inspection is disabled by default to avoid leaking data

### Rate limiting

- Allowed and rejected requests
- Rejection rate by resource
- Remaining capacity trends

### Persistence

- Persistence mode
- Last successful flush
- Append-only log size
- Recovery warnings

### Benchmark

- Test duration and concurrency
- Throughput
- Latency percentiles
- Error rate
- Hardware and payload details

## 4. Visual Direction

- Developer-tool aesthetic with a dark neutral background.
- Status colors: green for healthy, amber for degraded, red for failed.
- Color must not be the only status indicator; always include text or icons.
- Use monospace type only for keys, commands, identifiers, and metrics.
- Prefer readable charts with units and clearly labeled time ranges.
- Avoid decorative animation that competes with operational data.

## 5. Responsive and Accessible Behavior

- Dashboard supports laptop and classroom-projector widths first.
- Keyboard navigation for all controls.
- Visible focus indicators.
- Sufficient color contrast.
- Charts provide textual summaries.
- Do not update live metrics so quickly that values become unreadable.

## 6. Empty, Loading, and Error States

- Empty metrics: explain that traffic has not yet been received.
- Disconnected dashboard: preserve the last value, label it stale, and retry with backoff.
- Partial failure: display unaffected panels normally.
- Invalid configuration: identify the field and expected format.

The implemented dashboard focuses on health and aggregate counters. It intentionally does not inspect keys or display values, credentials, or per-user secret data. Current request throughput and client-observed latency percentiles are produced by the separate load generator, not inferred from internal command-handler histograms.

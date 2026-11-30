# Agent Working Instructions

These instructions apply to any AI coding agent working on PyScale.

## Before Work

1. Read `docs/PRD.md`, `docs/TRD.md`, `docs/architecture.md`, `docs/rules.md`, `docs/descission.md`, and the latest entries in `docs/memory.md`.
2. Inspect the current repository and tests before changing code.
3. Preserve user-authored changes and avoid unrelated rewrites.

## During Work

- Keep changes limited to the requested task and the approved MVP scope.
- Prefer the Python standard library for the core storage and protocol engine.
- Keep networking, protocol parsing, command execution, storage, persistence, and metrics separated.
- Add or update tests with behavior changes.
- Use type hints and concise docstrings where they clarify contracts.
- Never fabricate benchmark numbers or claim Redis compatibility without evidence.
- Do not silently change architecture, persistence format, protocol, or dependencies.
- Add every material technical or product decision to `docs/descission.md`.

## After Every Completed Work Item

Update `docs/memory.md` with:

- Date and work item.
- What changed.
- Tests or verification performed.
- Known limitations or follow-up work.
- Important files affected.

This update is mandatory even when the completed work only changes documentation.

## Decision Logging

Update `docs/descission.md` when choosing or changing:

- A language, framework, database, dependency, or tool.
- A protocol or persistence format.
- An architectural boundary or design pattern.
- A security or performance trade-off.
- A testing or deployment strategy.

Each entry must record context, decision, reasons, alternatives, and consequences.

## Completion Checklist

- Requested behavior is implemented.
- Relevant tests pass.
- Documentation matches actual behavior.
- `docs/memory.md` is updated.
- New decisions are recorded in `docs/descission.md`.
- Final response identifies verification performed and remaining limitations.

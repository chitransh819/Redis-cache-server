# PyScale agent instructions

These instructions apply to this project and its descendants.

1. Before changing code, read `docs/Agents.md`, `docs/rules.md`, `docs/memory.md`, and `docs/descission.md`. Read the relevant requirements and test contract for the feature being changed.
2. Implement the authorized milestone. Label future work clearly and preserve existing user changes.
3. Update `docs/memory.md` after every completed work item. Record what changed, why, verification actually performed, known limitations, and the next step. Never mark a test as passed before running it.
4. Record each substantive technical decision in `docs/descission.md`: context, choice, alternatives, reasoning, and consequences. Update or supersede an entry if the decision changes.
5. Keep README, PRD, TRD, and testing expectations aligned with implemented behavior. Do not describe planned features as implemented.
6. Run the relevant tests for behavior changes and run the configured lint and format checks before handoff. Report unavailable or failing checks honestly.

`docs/descission.md` is the canonical decision-log filename; preserve its spelling and avoid parallel decision logs. `docs/UI-UX.md` is the filesystem-safe name for the requested UI/UX document.

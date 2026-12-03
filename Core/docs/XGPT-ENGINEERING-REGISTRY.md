# XGPT OS — Engineering Registry (human-readable index)

The **authoritative, machine-readable registry** is
`Core/docs/XGPT-ENGINEERING-REGISTRY.json`. This file is only an index so the
registry is discoverable by name; it deliberately does not duplicate task
states, evidence, or percentages, which would create a second source of truth.

Query the live registry (read-only):

```bash
python3 Core/scripts/xgpt_engineering.py status
python3 Core/scripts/xgpt_engineering.py roadmap
python3 Core/scripts/xgpt_engineering.py next
python3 Core/scripts/xgpt_engineering.py resume
python3 Core/scripts/xgpt_engineering.py audit
```

State machine:

`NOT_STARTED → DISCOVERED → PLANNED → IMPLEMENTING → TESTING → VERIFIED`

Additional states: `BLOCKED`, `NEEDS_APPROVAL`, `FAILED`, `DEFERRED`, `REGRESSION`.

A criterion is `VERIFIED` only with evidence from a command actually run at the
current revision. Historical results are recorded in
`Core/docs/XGPT-VERIFICATION-LOG.md` and never substituted for current evidence.

Only externally gated criteria remain open: live provider credentials, an
authorized physical device mutation (the read-only Shizuku bridge is verified),
live-database deployment approval, authorized install run, physical-phone visual
review, and commit/push approval.

---
description: Show XGPT workstreams, tasks, dependencies, and blockers
---

Show the master roadmap from the engineering registry and reconcile it with the
live repository. Do not invent percentages.

!`python3 Core/scripts/xgpt_engineering.py roadmap`

For each workstream, state what is implemented, what is tested, what is verified,
and what is externally blocked. Flag any task whose recorded state no longer
matches the source. Keep the registry as the single source of truth.

---
description: Select and execute the next eligible XGPT engineering task
---

Continue the autonomous engineering loop. Read `AGENTS.md`, the product
constitution, architecture, security invariants, and the registry. Select the
highest-value eligible task whose dependencies and permissions are satisfied.

!`python3 Core/scripts/xgpt_engineering.py next`

Then:

1. Reproduce or confirm the current gap from source and tests.
2. Write bounded acceptance criteria.
3. Implement the smallest safe change.
4. Add regression tests.
5. Run targeted tests, then broader tests and static checks.
6. Inspect the diff and confirm security invariants.
7. Update the registry and verification log with exact evidence.
8. Mark VERIFIED only with observed results, then select the next task.

Do not stop after the first task; continue through safe, bounded work until the
budget ends or a real approval boundary/blocker is reached. Report in Persian
with exact commands and exit codes.

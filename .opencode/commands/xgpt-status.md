---
description: XGPT verified health and evidence-based progress
---

Report the real, evidence-based health of XGPT in Persian. Do not use optimistic
phase labels. Progress must come from verified acceptance criteria.

!`python3 Core/scripts/xgpt_engineering.py status`

Also inspect:

!`git diff --check; echo "diff-check-exit=$?"`

If any recorded state looks stale, inspect the live source and tests before
reporting. Never mark implemented-but-untested work as VERIFIED.

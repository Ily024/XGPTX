---
description: Read-only XGPT architecture and security audit
---

Perform a read-only audit. Do not edit files, run migrations, or execute device
actions. Identify duplicate runtimes, duplicate dashboards, parallel databases,
dead routes, disconnected capabilities, and security-boundary drift.

!`python3 Core/scripts/xgpt_engineering.py audit`

!`git status --short`

Then inspect the relevant source and tests for anything suspicious. Report in
Persian: confirmed findings with file paths and evidence, risks, and any
recommended bounded fixes. Do not implement during this command unless the user
explicitly asks.

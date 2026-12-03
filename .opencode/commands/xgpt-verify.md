---
description: Run XGPT verification and record exact evidence
---

Run the applicable verification gates from `AGENTS.md` section 4. Record the
exact command and exit code for each. Never report a check as passed without
observing it.

From `Core/`:

```bash
.venv/bin/python -m pytest tests/ -q
.venv/bin/python -m pyflakes xgpt_os tests
```

From `Core/frontend/`:

```bash
npm test
npm run lint
npm run typecheck
```

From the repository root:

```bash
git diff --check
```

If a gate cannot run, record it as unavailable with the reason. Then append the
observed results to `Core/docs/XGPT-VERIFICATION-LOG.md` and update the
registry. A test result from an older revision is not proof for the current one.

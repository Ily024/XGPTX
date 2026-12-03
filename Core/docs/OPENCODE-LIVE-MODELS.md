# OpenCode terminal — live responsive model menu (`Ctrl+X M`)

This is an **OpenCode-side** customization, not a second XGPT dashboard and not
an XGPT-to-OpenCode shell integration. XGPT itself still never shells into
OpenCode (see `Core/xgpt_os/opencode.py`).

## Files

- `~/.config/opencode/plugins/xgpt-live-models/tui.ts` — local OpenCode TUI
  plugin. It registers a high-priority global command bound to `<leader>m`
  (default leader = `ctrl+x`, so `Ctrl+X M`) and a slash command
  `/xgpt-models`.
- `~/.config/opencode/cli.json` — explicitly loads the TUI part with
  `plugins: ["./plugins/xgpt-live-models"]` and sets
  `keybinds["model.list"] = "none"` so the old static model dialog cannot
  compete with the new binding. Backups are written to
  `/data/data/com.termux/files/usr/tmp/opencode/cli.json.before-xgpt-*`.

**The TUI loads plugins at startup.** After changing this file, quit OpenCode
and run `opencode` again; `opencode reload` alone only refreshes the server.

The command palette (`Ctrl+P`) now lists it as **Ai Router — مدلهای پاسخگو
(زنده)**. `Ctrl+X` is only the leader key — press `M` after it. A fallback
binding `Ctrl+Alt+M` is also registered for terminals that do not deliver the
leader chord.

## Behavior

Every time `Ctrl+X M` is pressed:

1. `GET /api/model` lists OpenCode's models; paid and unknown-priced models are
   dropped before any generation (price `0/0`, `:free` or `-free` names).
2. Up to 24 free models are probed concurrently (8 workers, 8s hard timeout)
   with one stateless `POST /api/experimental/generate/text` request each.
3. Only models returning HTTP 200 with non-empty, readable text are kept.
   Rate-limited (429), unauthenticated (401/403), stale (404) and upstream
   failures (502/503) are discarded — they are never shown as usable.
4. A selection dialog lists the survivors ordered by measured latency, with
   rank, HTTP status, latency, speed category (سریع/متوسط/کند), capabilities,
   provider and context window. `Ctrl+R` re-probes live. Choosing one switches
   the active session via `POST /api/session/{id}/model`.
5. When nothing responds, the dialog reports the exact reason counts
   (`محدودیت سهمیه`, `احراز هویت/مجوز`, `تایمآوت`, …) instead of showing a stale
   catalog or pretending a model works.

No API key, credential, response body or header is printed or stored by the
plugin. It only calls the local OpenCode server through its typed client.

## Verification observed on 2026-11-26

- `opencode --version` → `v2.3.2`.
- `opencode plugin list` → local plugin path
  `~/.config/opencode/plugins/xgpt-live-models` (discovered).
- `tsc --noEmit --skipLibCheck --target es2022 --module esnext --moduleResolution bundler`
  on `tui.ts` → only the expected `Cannot find module '@opencode/plugin/tui'`
  error; OpenCode resolves that import at runtime, so this is not a defect.
- `opencode reload` → `Configuration reloaded`, exit 0.
- Real TUI verification with a pseudo-terminal: started `opencode`, sent
  `Ctrl+X` then `m`, and captured the screen. Before the keys: **0** occurrences
  of `Ai Router`; after the keys: the dialog title
  `Ai Router — تشخیص زنده` and the honest empty-result message appeared. This
  proves the plugin loads, the binding wins, and the menu opens.
- Live probe of all 35 free OpenCode models through the same endpoint → **0
  responsive**: 25 auth/permission failures, 9 rate-limit failures and 1 read
  timeout. The menu reports `از 35 مدل بررسیشده: 25 احراز هویت/مجوز · ۹ محدودیت
  سهمیه · ۱ تایمآوت` rather than pretending a model works. This is current
  device/provider state, not a code failure.

## Rollback

1. Remove `~/.config/opencode/plugins/xgpt-live-models/` and restore the saved
   `cli.json` backup from `/data/data/com.termux/files/usr/tmp/opencode/`.
2. Or run `opencode reload` after restoring: the built-in `<leader>m` dialog
   returns immediately.

No XGPT source, database, or git state was changed by this integration.

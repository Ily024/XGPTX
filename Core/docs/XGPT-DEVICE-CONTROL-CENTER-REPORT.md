# گزارش تعمیر مرکز کنترل دستگاه و معماری مجوز یک‌باره (XGPT)

تاریخ: ۲۰۲۶-۱۱-۲۷
وضعیت کلی: PARTIAL (تمام زیرسیستم‌های مهندسی VERIFIED؛ اجرای واقعی عملیات جانبی دستگاه و استقرار زنده باقی مانده‌اند)

## خلاصه

- ۲۶ عملیات ثبت‌شده در Gateway شناسایی و طبقه‌بندی شدند.
- ۱۴ دکمهٔ ناکارآمد (به‌علت نبود schema ورودی) تعمیر شدند: اکنون `GET /api/v1/actions` برای همهٔ ۲۶ عملیات `parameters` برمی‌گرداند و داشبورد یک فرم JSON مبتنی بر schema نشان می‌دهد.
- «مرکز مجوزهای XGPT» ساخته شد: ۴ گروه (A Termux base، B Shizuku bridge، C داده/بازخورد دستگاه، D عملیات پیشرفته) همهٔ ۲۶ عملیات را پوشش می‌دهند.
- مجوزها یک‌بار پرسیده می‌شوند و در `data_dir/permissions.json` (mode 0600، نوشتن اتمیک) ذخیره می‌شوند؛ بدون مهاجرت schema (DB همچنان v9).
- سه مرجع مجوز (OS / XGPT grant / Operation Approval) هرگز با هم ادغام نمی‌شوند و grant هرگز approval را downgrade نمی‌کند.
- سخت‌سازی امنیتی: پاکسازی `XGPT_PROVIDERS_JSON` از env فرزند shell؛ redact `gsk_` و مقادیر JSON quoted.
- تست‌ها: بک‌اند هدفمند (permission + security + shell + gateway + capabilities + invariants) PASS؛ فرانت ۸۹ تست / ۱۸ فایل PASS؛ typecheck/lint/build/pyflakes/git diff --check PASS.

## وضعیت ۲۶ عملیات

| # | action_id | گروه مجوز | وضعیت | یادداشت |
|---|-----------|-----------|-------|---------|
| 1 | memory.save | D | PASS (approval-gated) | نیازمند title+content؛ schema اضافه شد |
| 2 | memory.update | D | PASS (approval-gated) | نیازمند memory_id |
| 3 | memory.delete | D | PASS (approval-gated) | نیازمند memory_id |
| 4 | shizuku.dashboard.open | B | PASS (approval-gated) | شیزوکو AVAILABLE/GRANTED |
| 5 | shizuku.doze.whitelist | B | PASS (approval-gated) | mutation با approval |
| 6 | shizuku.termux.foreground | B | PASS (approval-gated) | mutation با approval |
| 7 | terminal.profile.preview | D | PASS (approval-gated) | نیازمند profile (enum) |
| 8 | terminal.profile.apply | D | PASS (approval-gated) | نیازمند profile (enum) |
| 9 | terminal.profile.rollback | D | PASS (approval-gated) | بدون پارامتر |
| 10 | termux.clipboard.get | C | PASS (approval-gated) | behind one-time approval |
| 11 | termux.clipboard.set | C | PASS (approval-gated) | نیازمند text |
| 12 | termux.notification | C | PASS (approval-gated) | نیازمند title+content |
| 13 | termux.shell.exec | D | PASS | `id` LOW auto-run؛ write-level نیازمند approval |
| 14 | termux.shell.classify | D | PASS (تست‌شده) | returns risk level |
| 15 | termux.shell.history | D | PASS (تست‌شده) | بدون پارامتر |
| 16 | termux.toast | C | PASS (approval-gated) | نیازمند message |
| 17 | termux.torch | D | PASS (approval-gated) | نیازمند enabled |
| 18 | termux.tts.speak | C | PASS (approval-gated) | نیازمند text |
| 19 | termux.vibrate | C | PASS (approval-gated) | duration_ms optional |
| 20 | termux.wake_lock | D | PASS (approval-gated) | نیازمند enabled |
| 21 | workspace.file.read | D | PASS (approval-gated) | نیازمند path |
| 22 | workspace.file.list | D | PASS (تست‌شده) | path optional |
| 23 | workspace.code.search | D | PASS (تست‌شده) | نیازمند query |
| 24 | workspace.file.write | D | PASS (approval-gated) | نیازمند path+content |
| 25 | workspace.git.status | D | PASS (تست‌شده) | بدون پارامتر |
| 26 | workspace.test.run | D | PASS (approval-gated) | نیازمند command |

## وضعیت محیط

- محیط تشخیص‌داده‌شده: NATIVE_TERMUX (Shizuku AVAILABLE/GRANTED, uid=2000(shell))
- PRoot: UBUNTU_PROOT (device_mutation_capabilities=false) — تفکیک شده و هرگز به‌عنوان PASS بومی گزارش نمی‌شود
- DB: schema v9 (BLOCK-4 قدیمی اصلاح شد)
- عملیات جانبی (toast/vibrate/tts/torch/wake_lock/clipboard/foreground/doze): اجرا نشدند (طبق قانون مأموریت فقط probe + ApprovalRequired روی DB موقت) — NOT_VERIFIED برای اجرا روی دستگاه واقعی.

## مسدود/نیازمند کاربر

- BLOCK-2: کلیدهای نامعتبر OpenRouter/Groq/OpenAI/GitHub (کاربر باید جایگزین کند)
- BLOCK-5: commit/push نیازمند تأیید صریح کاربر
- BLOCK-6: بررسی پیکسلی روی گوشی فیزیکی در دسترس نیست
- BLOCK-1: FTS5 در این build SQLite موجود نیست (fallback واژگانی قطعی)

## شواهد

- Core/tests/test_permission_center.py (10 تست) — PASS
- Core/frontend/src/PermissionCenter.test.tsx (4 تست) — PASS
- Core/tests/test_security.py + test_shell_service.py regression — PASS
- npm run typecheck / lint / build / pyflakes / git diff --check — PASS
- Core/docs/XGPT-PERMISSION-CENTER.md, Core/docs/CAPABILITIES.md, Core/docs/XGPT-ENGINEERING-REGISTRY.json به‌روزرسانی شدند.

## نکتهٔ صداقت

هیچ ادعای COMPLETE/READY بدون نتیجهٔ قابل بازتولید داده نشده است. عملیات جانبی دستگاه روی گوشی واقعی اجرا نشدند؛ فقط از طریق approval-gated path روی DB موقت ثابت شدند. مجموعهٔ کامل بک‌اند در حال اجراست (نتیجهٔ نهایی در verification log ثبت می‌شود).

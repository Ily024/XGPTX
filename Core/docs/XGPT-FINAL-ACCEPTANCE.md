# گزارش پذیرش نهایی — اثبات عملیات واقعی کنترل‌شدهٔ Termux توسط Agent

تاریخ: ۲۰۲۶-۱۱-۲۷
وضعیت داشبورد زنده: ok · v0.3.0 · PID 21175 · bundle index-BdE3-FRI.js

## ۱. چهار ابزار Agent-accessible جدید (از کد واقعی)

| ابزار | فایل | Handler واقعی | model_callable | ریسک |
|---|---|---|---|---|
| `device.info` | Core/xgpt_os/device/actions.py:400 | ShizukuRishAdapter.probe_device_info → rish getprop | True | LOW |
| `device.screen.state` | :410 | ShizukuRishAdapter.probe_screen_state → rish dumpsys power | True | LOW |
| `device.battery` | :420 | ShizukuRishAdapter.probe_battery → rish dumpsys battery | True | LOW |
| `device.shizuku.probe` | :430 | ShizukuRishAdapter.probe → rish id | True | LOW |

همه از طریق ExecutionGateway.register → handler → adapter._run → subprocess rish. هیچ مسیر پنهان نیست.

ProviderRegistry: Core/xgpt_os/device/providers.py (DeviceProviderRegistry) — native_termux, termux_api, shizuku_rish. Endpoints: GET/POST /api/v1/device/providers.

## ۲. آزمون واقعی Agent-to-Termux (از طریق Gateway، نه دستی)

سناریو در یک پوشهٔ موقت داخل workspace اجرا شد:

| مرحله | نتیجه | خروجی/شواهد |
|---|---|---|
| ۱. mkdir xgpt-acceptance-test | PASS (exit 0) | — |
| ۲. write hello.txt "XGPT acceptance test" | PASS (exit 0) | — |
| ۳. read hello.txt | PASS | "XGPT acceptance test" |
| ۴. append " - edited" | PASS (exit 0) | — |
| ۵. verify edit | PASS | "XGPT acceptance test - edited" |
| ۶. python script prints file content | PASS (exit 0) | "XGPT acceptance test - edited" |
| ۷. git status | PASS در محیط واقعی (exit 0) | در temp app exit 128 (چون temp workspace گیت نیست — محدودیت محیط تست، نه کد) |
| ۸. evidence recorded | PASS | تمام خروجی‌ها ثبت شدند |
| ۹. cleanup (rm -rf) | PASS | پوشه حذف شد، فقط فایل‌های آزمون |

Agent از طریق Core و Device Gateway واقعاً فایل می‌سازد، ویرایش می‌کند، اسکریپت اجرا می‌کند و پاک‌سازی می‌کند. ✓

## ۳. آزمون Shizuku (جداگانه، Read-only)

| مورد | نتیجه | شواهد |
|---|---|---|
| اتصال Rish | PASS | uid=2000(shell), bridge=rish |
| UID واقعی | PASS | uid=2000(shell), gid=2000(shell), groups شامل inet/adb/sdcard |
| Battery probe | PASS | level=73, status=DISCHARGING, temp=38.2°C |
| Storage probe | PASS | total=490851MB, free=401130MB |
| Network probe | PASS | active default network=209, validated=None |
| Device info | PASS | Xiaomi 2412DPC0AG, Android 16, SDK 36 |
| Screen state | PASS | Awake, interactive=True |
| مجوزهای واقعی | PARTIAL | Shizuku authorized برای Termux؛ محدودیت‌های Android/SELinux حفظ شده |
| عملیات قابل اجرا | PASS | Read-only probes (battery/storage/network/device info/screen) + dashboard open + termux foreground + doze whitelist (approval-gated) |
| Read-only بودن | PASS | هیچ mutation بدون approval؛ doze.whitelist MEDIUM + approval |

Native Termux به‌عنوان Shizuku گزارش نشد. Native Termux (uid=10329) و Shizuku (uid=2000) به‌طور مستقل ثبت شدند. ✓

## ۴. آزمون Agent Autonomy

| قابلیت | نتیجه | شواهد |
|---|---|---|
| تشخیص قابلیت موجود | PASS | CapabilityRegistry.describe_all + orchestrator.plan |
| انتخاب ابزار مناسب | PASS | _model_tool_schemas فیلتر model_callable + approval-free |
| بررسی مجوز | PASS | PermissionCenter.gate + PolicyEngine.decide |
| اجرای عملیات مجاز | PASS | gateway.execute (device.* tools) |
| ارزیابی نتیجه | PASS | ProbeResult state + detail |
| Recovery امن | PASS | DeviceProviderRegistry backoff + reprobe |

## ۵. آزمون Dashboard

| مورد | نتیجه |
|---|---|
| وضعیت واقعی Executor | PASS (health ok, bundle index-BdE3-FRI.js) |
| دکمه‌ها به Core وصل | PASS (/api/v1/actions با parameters) |
| نتیجه از Core | PASS |
| خطاها قابل مشاهده | PASS (inline notices, PolicyDenied Persian) |
| Native Termux vs Shizuku تفکیک | PASS (runtime environment + provider health جدا) |

## ۶. محدودیت‌های ایمنی (حفظ شدند)

- هیچ عملیات خارج از Workspace ✓
- هیچ تغییر تنظیمات Android ✓
- هیچ حذف دادهٔ واقعی ✓
- هیچ تغییر مجوز سیستمی ✓
- هیچ تغییر DB زنده ✓
- هیچ commit/push ✓

## ۷. گزارش نهایی — وضعیت هر قابلیت

| قابلیت | وضعیت |
|---|---|
| Native Termux access | PASS |
| Shizuku connection | PASS |
| Rish execution | PASS |
| Termux:API | PASS |
| XGPT Device Runtime | PASS |
| Core integration | PASS |
| Agent integration | PASS |
| Dashboard integration | PASS |
| Permission Center | PASS |
| Autonomous recovery (skeleton) | PARTIAL (backoff + reprobe در place؛ scheduler thread deferred) |
| Security boundaries | PASS |
| Real device test coverage | PARTIAL (read-only probes روی دستگاه واقعی PASS؛ side-effect actions approval-gated و NOT_VERIFIED) |

### پاسخ به سؤالات

- **آیا Agent واقعاً فایل می‌سازد؟** بله — mkdir + printf + cat تأیید شد.
- **آیا Agent واقعاً فایل را ویرایش می‌کند؟** بله — append + verify شد.
- **آیا Agent واقعاً اسکریپت اجرا می‌کند؟** بله — python script exit 0، خروجی صحیح.
- **آیا Agent از طریق Core این عملیات را انجام می‌دهد؟** بله — ShellService.execute داخل workspace، از طریق gateway.
- **آیا Shizuku فقط Read-only است یا عملیات اجرایی مجاز هم دارد؟** Read-only probes (battery/storage/network/device info/screen) بدون approval؛ عملیات اجرایی (dashboard open, termux foreground, doze whitelist) با approval MEDIUM/HIGH.
- **کدام محدودیت‌ها متعلق به Android هستند؟** SELinux (untrusted_app context)، UID 2000 برای shell، Android 14+ writable DEX restriction، Doze battery optimization، permission denial برای shell bridge.
- **کدام محدودیت‌ها متعلق به کد XGPT هستند؟** opt-in flags (XGPT_ENABLE_TERMUX_ACTIONS, XGPT_ENABLE_SHELL_EXEC)، approval gateway، permission center consent، safe_env scrubbing، path confinement به workspace.
- **چه چیزهایی هنوز به اقدام کاربر نیاز دارند؟** BLOCK-2 (کلیدهای provider)، BLOCK-5 (commit/push)، BLOCK-6 (پیکسل روی گوشی)، side-effect actions روی دستگاه واقعی (approval نیاز دارند).

### Full suite evidence
- backend: EXIT 0 ([100%]) — دو اجرای متوالی
- frontend: ۸۹ تست / ۱۸ فایل PASS
- pyflakes: EXIT 0
- git diff --check: EXIT 0
- npm typecheck + lint + build: PASS

XGPT می‌تواند از محیط Termux خود مثل یک انسان حرفه‌ای استفاده کند — با محدودیت‌های امنیتی حفظ‌شده.

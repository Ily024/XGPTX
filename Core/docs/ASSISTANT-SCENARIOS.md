# سناریوهای دستیار فارسی XGPT OS

**وضعیت کلی:** `PARTIALLY_IMPLEMENTED`  
**تاریخ:** ۲۰۲۶-۱۱-۲۵  
**محیط:** Termux/Android — Core `0.3.0`، داشبورد `127.0.0.1:41813`، OpenCode `41814`

## معنای وضعیتها

- `VERIFIED`: رفتار Core با شواهد واقعی آزمون شده است.
- `SIMULATED`: مسیر Core واقعاً اجرا شده، ولی پاسخ آداپتور یا مدل توسط فیک جایگزین شده است؛ بنابراین نتیجهٔ فیزیکی دستگاه/سرویس اثبات نمیشود.
- `NOT_TESTED`: روی دستگاه واقعی یا سرویس خارجی آزمون نشده است.

هیچ سناریویی با `PASS` عمومی علامتگذاری نشده و هیچ هشداری سرکوب نشده است.

## فرمانها و خروجیهای واقعی

```text
cd Core
.venv/bin/python -m pytest tests/test_assistant_scenarios.py -p no:warnings --tb=short -v
collected 15 items
tests/test_assistant_scenarios.py ............... [100%]
15 passed in 9.29s
```

شمارش‌های این بخش به‌صورت جاافتاده قدیمی بودند (۳۲۰/۴۳). مبنای فعلی:
`Core/docs/XGPT-VERIFICATION-LOG.md` (تاریخ‌دار) و
`Core/docs/XGPT-ENGINEERING-REGISTRY.json` — دروازهٔ کامل backend و frontend
با شمارش روز در لاگ راستی‌آزمایی ثبت می‌شود.

```text
.venv/bin/python -m pyflakes xgpt_os tests scripts
(خروجی خالی / تمیز)

git diff --check
(clean)
```

## ۱۶ سناریو

| # | سناریو | وضعیت | شواهد و محدودیت صادقانه |
|---|---|---|---|
| ۱ | سلام و صحبت معمولی یک عملیات دستگاه نشود | `VERIFIED` | `general.chat`، بدون `actions` و بدون ورود به Autopilot. |
| ۲ | «گوشیم رو بررسی کن» به گزارش فارسی مبتنی بر شواهد تبدیل شود | `SIMULATED` | مسیر واقعی `device.inspect` اجرا شد و گزارش شامل «باتری: 68٪» بود؛ پاسخ کاوشگرها تزریق شد. هیچ شناسهٔ خام کاوشگر و هیچ درگاه خصوصی در پیام نبود. |
| ۳ | پرسش وضعیت باتری یک تغییر دستگاه ایجاد نکند | `VERIFIED` | «چعیبی باتری…» → `device.inspect` با `actions=[]`؛ «بهینه باتری…» → `device.optimize` که فقط پیشنهاد تأیید یک‌بارمصرف می‌سازد و هیچ mutation اجرا نمی‌کند. |
| ۴ | ممیزی پروژه، الگوی ثابت نباشد | `VERIFIED` | Autopilot از self-audit واقعی Core استفاده کرد؛ گزارش شامل «ممیزی سلامت پروژه» و «خودآزمایی» و مقدار `verified` واقعی بود. |
| ۵ | تغییر پروفایل ترمینال تا تأیید دقیق متوقف بماند | `VERIFIED` | طرح `requires_approval=True` و سیاست تصمیم `REQUIRE_APPROVAL` داد؛ بدون اجرا. |
| ۶ | تأیید نوشتهشده در چت همان ماموریت را ادامه دهد | `SIMULATED` | نشانی دقیق `/missions/{id}/approve-tool` با `resumed=True`، ماموریت `completed` و بدون «No pending tool call». پاسخ مدل توسط فیک تأمین شد. |
| ۷ | رد کردن، غیرقابل بازگشت و بدون اجرا باشد | `VERIFIED` | ماموریت `cancelled`، تأیید دوباره قابل مصرف نبود و هیچ پیام `tool` ذخیره نشد. |
| ۸ | مدل قابلیت، پنج وضعیت و فیلدهای کامل داشته باشد | `VERIFIED` | `/assistant/capability-model` در زنده ۱۸ قابلیت با ده فیلد الزامی و فقط پنج وضعیت مجاز برگرداند. |
| ۹ | افتادن Termux:API به Shizuku با شواهد واقعی ثبت شود | `SIMULATED` | منطق fallback واقعی `probe_kind=shizuku-fallback`، `transport=shizuku` و `primary_transport=termux-api` ثبت کرد؛ نتایج probe تزریق شد. |
| ۱۰ | مسیر `AUTH_FAILED` انتخاب نشود | `SIMULATED` | با تزریق وضعیت سلامت مصنوعی، `candidates()` خالی ماند؛ اعتبار واقعی سرویس آزمون نشد. |
| ۱۱ | شکست OpenCode هرگز «متصل» گزارش نشود | `VERIFIED` | گزارش `NO_SERVICE_STATE`، `health_state=UNKNOWN` و `legacy_port_41814.reachable=false`. بررسی زنده 또한 `curl` روی ۴۱۸۱۴ کد `000` داد. |
| ۱۲ | تاریخچهٔ گفتگو در Core/SQLite بماند | `VERIFIED` | پس از بازگشایی دوبارهٔ دیتابیس، همان دو پیام به ترتیب بازیابی شدند؛ هیچ ذخیرهٔ محلی مرورگری دخیل نبود. |
| ۱۳ | توقف Runtime ماموریتها را بدون حذف، `interrupted` کند | `VERIFIED` | `interrupt_running_missions()` ماموریت را `interrupted` کرد و متن درخواست باقی ماند. این **راهاندازی مجدد فرایند پایتون** است، نه ریبوت اندروید. |
| ۱۴ | حافظه اختیاری باشد و مدل نتواند آنرا بنویسد | `VERIFIED` | ابزار `memory.save` ثبت نشده و پیام سیستم حافظه را «untrusted reference» معرفی میکند. |
| ۱۵ | ثوابت ایمنی در نشانی ابزارها اعمال شود | `VERIFIED` | `workspace.file.write` و `workspace.test.run` فاقد `model_callable` و دارای تأیید تکمصرف بودند؛ `termux.shell.exec` در فهرست ابزار مدل نبود. |
| ۱۶ | چت معمولی زمینهٔ «درستش کن» را پاک نکند | `VERIFIED` | دنبالهٔ واقعی «گوشیم رو بررسی کن» ← «چت مدل» ← «درستش کن» در همان مکالمه آزمون شد؛ زمینه `device.inspect` باقی ماند و نیت به `device.diagnose` تبدیل شد (`context_used=True`). |

## شواهد زنده پس از راهاندازی مجدد کنترلشده

> تاریخچهٔ این بخش مربوط به ۲۰۲۶-۱۱-۲۵ است (PID پایین همان اجرای تاریخی است،
> نه وضعیت فعلی). مبنای روزِ شمارش‌ها و شواهد:
> `Core/docs/XGPT-VERIFICATION-LOG.md`.

فرمان:

```text
XGPT_UPDATE_CHECK=0 Xgpt backup
Verified backup: …/backups/xgpt-20261125-045532.sqlite3

XGPT_UPDATE_CHECK=0 Xgpt restart --daemon --no-browser
Termux wake-lock acquired (prevents Android Doze sleep).
Starting the local XGPT runtime…
XGPT is running in background (PID 20353).
```

- `/api/v1/health`: `status=ok`، `version=0.3.0`، `pid=20353`، `port=41813`.
  بلافاصله پس از restart یک بار وضعیت «not responding» موقتی دیده شد؛ فرایند زنده
  بود و لاگ «Application startup complete» داشت و در بررسی بعدی سلامت `ok` تأیید
  شد. آن وضعیت موقتی بهعنوان موفقیت ثبت نشد.
- `scripts/live_smoke.py`: **19/19 passed**، شامل مدل قابلیت دستیار، طرح بدون اجرا و بررسی فقطخواندنی امن (`verified=True`، ۸ کاوشگر، صفر درگاه خصوصی).
- دیتابیس: `integrity_check=ok`، `foreign_key_violations=0`؛ گفتگوها ۱۰۷، پیامها ۲۱۲، ماموریتها ۹۸، رویدادها ۸۴۴۵، تأییدها ۱۱۴، بررسیهای قابلیت ۲۱، گرهها ۱۶۲۶، یالها ۳۵۲۲. هیچ جدولی پاک یا کوتاه نشد.
- خودآزمایی زنده: `DEGRADED` با امتیاز `80` و دو هشدار صادقانه:
  - `capabilities:degraded` — ۱ قابلیت در وضعیت `DEGRADED` (`termux_api.location.read`)؛
  - `missions:recent-failures` — ۱۲ ماموریت ناموفق/مسدود در پنجرهٔ ۲۴ ساعت اخیر.
  هشدار `check:providers` در این چرخهٔ تازه دیده نشد، ولی هیچ هشداری سرکوب یا پنهان نشد.
- قفل انتشار: با پیشفرض جدید، بدون تنظیم صریح `XGPT_UPDATE_CHECK=1` هیچ commit/push
  خودکاری انجام نمیشود؛ اسکریپت بوت اندروید هم صریحاً `XGPT_UPDATE_CHECK=0` را تنظیم
  میکند. تغییرات فعلی عمداً بدون commit باقی ماندهاند تا بازبینی شوند.

## موارد `NOT_TESTED` / `BLOCKED`

- `NOT_TESTED`: ریبوت فیزیکی اندروید و بازیابی ماموریت پس از آن؛ فقط راهاندازی مجدد فرایند XGPT آزمون شد.
- `NOT_TESTED`: دیالوگهای مجوز Termux:API و دوربین/مکان/اعلانها روی گوشی هدف.
  سرویس خواندنی Shizuku در ۲۰۲۶-۱۱-۲۷ زنده آزمون شد (`uid=2000(shell)`)، ولی
  تغییر تنظیمات دستگاه همچنان فقط با تأیید تکمصرف مجاز است.
- `BLOCKED`: مسیر متصل OpenCode؛ سرویس ۴۱۸۱۴ در دسترس نیست (`000`). حالت شکست بهدرستی `UNKNOWN` گزارش شد.
- `NOT_TESTED`: ارائهدهندهٔ واقعی با اعتبار معتبر؛ آزمونها فقط رفتار دروازه را با فیک بررسی کردند.

## نتیجهٔ صادقانه

دستیار فارسی، مدل یکپارچهٔ قابلیت، مسیر تأیید در چت و حفاظت از دادهها در Core و داشبورد پیاده و آزمون شدند. به دلیل عدم آزمون روی دستگاه فیزیکی و عدم اتصال OpenCode، وضعیت کلی `PARTIALLY_IMPLEMENTED` باقی میماند و نباید بهعنوان تأیید کامل دستگاه معرفی شود.

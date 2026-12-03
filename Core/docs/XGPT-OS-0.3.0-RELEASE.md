# XGPT OS v0.3.0 — عاری از توهم، قابل تأیید

تاریخ: ۲۰۲۶-۱۱-۲۳ (UTC) · نوع انتشار: ارتقای جراحی‌شده (Clean-slate رد شد)

## ۱. تشخیصی که قبل از تغییر انجام شد

| بررسی | نتیجهٔ واقعی |
|---|---|
| `xgpt --no-browser` | سرور سالم بالا آمد (exit 0)، ولی آدرس داشبورد و کد جفتسازی در stdoutِ pipe **گم میشد** (Flush نشده بود). |
| `xgpt doctor` | تمام importها سالم، ۹ ابزار Termux:API موجود، ولی **۰ provider تنظیمشده** → دستیار فاقد «مغز» بود. |
| `python -m pytest -q` | **۳ تست شکست خورده**: ۲ تست لانچر (Monkeypatch سراسری `subprocess.Popen` با `subprocess.run` داخلی در Termux تداخل میکرد) و ۱ تست self-heal (لانچر فرض میکرد `python3` حتماً در `PATH` است). |
| `git status` | Areas کاری تمیز، تغییری از کاربر پاک نشد. |

## ۲. تغییرات اعمالشده

1. **رفع باگ خروجی:** چاپ آدرس داشبورد و کد جفتسازی با `flush=True` انجام میشود؛ در ترمینم/ADB/blut هم بلافاصله دیده میشود.
2. **کشف خودکار مدل (بدون افشای سری):** ماژول新 `xgpt_os/providers/discovery.py` تنها *وجود* متغیرهای `GITHUB_TOKEN`، `GROQ_API_KEY`، `OPENROUTER_API_KEY`، `OPENAI_API_KEY` و یک provider سفارشی (`XGPT_CUSTOM_PROVIDER_*`) را بررسی میکند. مقدار کلید هرگز در `.env`، لاگ، Git، API یا مرورگر نوشته نمیشود؛ فقط *نام* متغیر در تنظیمات ذخیره میگردد. `XGPT_PROVIDERS_JSON` صریح همیشه بر آن اولویت دارد.
3. **دستور جدید:** `Xgpt provider detect` —گزارش وضعیت صرفاً (SET / not set) بدون نمایش مقادیر.
4. **Self-heal مقاومتر:** لانچر POSIX اکنون در مسیر حداقلی `PATH` نیز باید system-python را از `PREFIX`، مسیرهای استاندارد و مسیر نهایی پیدا کند. تست مربوطه با محیط جداگانه (`PATH=/usr/local/bin:/usr/bin:/bin`) اکنون میگذرد.
5. **تستها:** ۵ تست جدید برای کشف خودکار؛ ۲ تست شکننده لانچر ایزوله شدند. نتیجه: **۶۴/۶۴ تست سبز**.
6. **نسخه:** ۰٫۳٫۰ در runtime، installer، pyproject، PWA و bootstrap هماهنگ شد. `Xgpt verify` fingerprint	new = `19f51da4716f98d0`، Smoke Test PASSED.

## ۳. وضعیت صادقانه (آنچه ادعا نمیشود)

- در محیط فعلی **هیچ کلیدی تنظیم نشده است**؛ بنابراین `Configured LLMs: 0` طبیعی است. تا زمانی که کاربر یک متغیر credential را export نکند، هیچ مدلی پاسخ نخواهد داد — هیچ راه میانبری وجود ندارد.
- «پرمیومتر از ChatGPT» یک ادعای قابل اثبات نیست و توسط این کد تضمین نمیشود؛ کیفیت پاسخ کاملاً به مدل انتخابی کاربر بستگی دارد.
- ماژول Kotlin companion (Shizuku / Accessibility) به عنوان **پایه** وجود دارد ولی به Core وصل نشده و APKای ساخته نشده است. ادعای «اپ اندروید کامل» نمیشود.
- تغییرات به صورت جراحی)، روی معماری موجود اعمال شد؛ فایلهای بیربط بازنویسی نشدند تا ریسک شکست در Termux کم بماند.

## ۴. نحوهٔ فعالسازی مغز

```sh
export GITHUB_TOKEN='...'        # یا GROQ_API_KEY / OPENROUTER_API_KEY / OPENAI_API_KEY
Xgpt provider detect             # بررسی بدون نمایش کلید
Xgpt restart                     # بارگیری مجدد تنظیمات
Xgpt doctor                      # Configured LLMs: 1 provider(s)
```

> یادداشت 2026-11-28: سرویس GitHub Models توسط GitHub بازنشسته شد؛ برای مدلهای
> رایگان از Kilo، OpenRouter Free یا Unorouter در تب مدلها استفاده کنید.

سپس از داشبورد (`Xgpt`) وارد شوید و مکالمه را آغاز کنید. تمام درخواستها از طریق همان Core policy و Execution Gateway عبور میکنند.

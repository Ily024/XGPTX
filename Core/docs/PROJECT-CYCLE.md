# XGPT OS — چرخهٔ کامل پروژه (قابل کپی برای Gemini)

> وضعیت: معماری پیادهشده و تأییدشده در محل. آپدیت ایمن Git و نقشه دانش Core هر دو با تستهای کامل backend/frontend، pyflakes و smoke زنده بررسی شدند. این سند برای بازبینی معماری توسط Gemini است، نه اجازهٔ تغییر قیدهای امنیتی.

## نمودار Mermaid

```mermaid
flowchart LR
  U["کاربر / ترمینال"] --> XG["Xgpt CLI"]
  XG --> UC{"XGPT_UPDATE_CHECK=1 صریح؟"}
  UC -->|پیشفرض: خیر| SKIP["ادامه بدون sync"]
  UC -->|فعال| LOCAL{"تغییر محلی جدید هست؟"}
  LOCAL -->|بله| SAFE{"مسیر امن و کوچک است؟"}
  SAFE -->|خیر| WARN["هشدار: مسیر حساس/بزرگ"]
  SAFE -->|بله| COMMIT["commit محلی<br/>بدون پرسش"]
  LOCAL -->|خیر| FETCH
  COMMIT --> FETCH["fetch + compare origin/current-branch"]
  FETCH --> DIVERGED{"شاخه diverged است؟"}
  DIVERGED -->|بله| AHEAD_WARN["هشدار: reconcile کنید"]
  DIVERGED -->|خیر| AHEAD{"کامیت محلی جلوتر است؟"}
  AHEAD -->|بله| PUSH["push به origin/current-branch"]
  AHEAD -->|خیر| BEHIND{"کامیت جدید هست؟"}
  PUSH --> BEHIND
  BEHIND -->|خیر| SKIP
  BEHIND -->|بله| MERGE["merge --ff-only<br/>بدون پرسش"]
  MERGE --> VERIFY_UP["Installer + verify + pytest"]
  VERIFY_UP -->|خطا| ROLLBACK["rollback به HEAD قبلی"]
  VERIFY_UP -->|موفق| RESTART["restart runtime"]

  SKIP --> DASH["Dashboard PWA"]
  WARN --> DASH
  AHEAD_WARN --> DASH
  ROLLBACK --> DASH
  RESTART --> DASH
  DASH --> API["FastAPI loopback<br/>session + CSRF"]

  API --> CONV["Core Conversations / SQLite<br/>message history + stable pointer"]
  CONV --> INT["IntentEngine<br/>fa normalize + bounded fuzzy"]
  INT --> ACT{"intent"}
  ACT -->|conversation_act| NAT["پاسخ محاورهای طبیعی<br/>no tools / no autopilot"]
  ACT -->|autonomous allowlist| AP["Autopilot"]
  ACT -->|tool.run| TL["Model tool loop"]
  ACT -->|plan| PL["Plan only<br/>no execution"]

  AP --> EVID["Evidence probes<br/>device / terminal / project"]
  TL --> GATE{"PolicyDecision"}
  PL --> GATE
  EVID --> GATE
  GATE -->|ALLOW| EXEC["ExecutionGateway<br/>typed ActionSpec allowlist"]
  GATE -->|REQUIRE_APPROVAL| APR["Single-use approval<br/>exact params + expiry"]
  APR -->|approve| EXEC
  APR -->|deny| DENY["mission_denied + audit"]
  GATE -->|DENY| STOP["توقف + tool_result صادق"]

  EXEC --> DEV["Device / Terminal / Workspace"]
  DEV --> AUDIT["SQLite Audit"]
  EXEC --> CHECK["Verification<br/>ادعا فقط با شاهد همان اجرا"]
  CHECK --> SSE["SSE events + durable history"]
  SSE --> DASH

  API --> MEM["Explicit user memory<br/>source + confidence + audit"]
  MEM --> KG["KnowledgeGraph<br/>nodes: file/symbol/test/decision/memory<br/>edges: defines/imports/tests/informs/mentions"]
  SRC["Allowlisted source files"] --> KG
  AUDIT --> KG
  KG --> SEARCH["Bounded ranking search"]
  SEARCH --> DASH

  API --> DIAG["Diagnostics + SelfAudit"]
  DIAG --> FIX["Allowlisted repairs only"]
  FIX --> AUDIT
  DIAG --> DASH

  API --> OC["Read-only OpenCode adapter<br/>loopback + PID check + no secrets"]
  API --> PROV["Provider router<br/>fallback + no credentials in UI"]
  PROV --> MODEL["Model output = untrusted"]
  MODEL --> INT

  GATE -.-> INV["Invariants:<br/>no model authorization<br/>no hidden actions<br/>no fake success<br/>Core owns conversation"]
```

## پرامپت آماده برای Gemini

```text
برای پروژه XGPT OS یک نقشهٔ مهندسی حرفهای از «چرخهٔ کامل» طراحی کن که دقیقاً مطابق نمودار Mermaid زیر باشد. هدف، بررسی معماری و پیشنهاد بهبود است، نه نوشتن کد مخرب و نه حذف قیدهای امنیتی.

قیدهای غیرقابل نقض:
- Core تنها مرجع گفتگو، حافظه، مجوز و ممیزی است.
- خروجی مدل، تاریخچه و حافظه هیچ مجوزی نمیدهند و صرفاً متن غیرقابلاعتمادند.
- تمام تغییرات از ExecutionGateway و ActionSpec تایپشده با policy/approval/audit میگذرند.
- کارت تأیید فقط از `pending_tool` زنده Core خوانده میشود؛ رویدادها تنها شاهد ممیزیاند و مجوز نمیدهند.
- تجهیزات، ترمینال و فایلها فقط برای اقدامات مجاز و قابل بازگشت قابل دسترساند.
- آپدیت Git فقط با بررسی شاخه فعلی، commit/push ایمن تغییرات محلی، نبودن divergence، verification و rollback امن است؛ مسیر حساس یا شاخهٔ diverged هشدار میدهد و هیچ اقدامی نمیکند.
- نقشه دانش باید deterministic، محدود، مبتنی بر شواهد محلی و عاری از اسرار باشد.
- موفقیت فقط با شاهد همان اجرا ادعا میشود؛ self-check نمیتواند هشدارها را پنهان کند.

از من میخواهم:
1. گپهای معماری و ریسکهای امنیتی را شناسایی کن.
2. ترتیب پیادهسازی مرحلهای را پیشنهاد بده.
3. تستهای لازم برای هر مرحله را فهرست کن.
4. هر پیشنهاد را با «چرا / چگونه / چگونه اثبات میشود» توضیح بده.
```
